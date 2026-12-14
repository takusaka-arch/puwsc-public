import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from puwsc import demo
from puwsc.core import PlanError, execute, validate
from puwsc.script import format_script, format_steps, load_workflow, parse_script
from puwsc.uws import read_uws


def without_locations(value):
    if isinstance(value, list):
        return [without_locations(x) for x in value]
    if isinstance(value, dict):
        return {k: without_locations(v) for k, v in value.items() if k != "source_line"}
    return value


class TextWorkflow(unittest.TestCase):
    def test_readable_desktop_with_no_coordinates_and_append(self):
        steps = [{"op": "app.window", "title": "（無題） - 秀丸", "class_name": "Hidemaru32Class", "scope": "desktop"},
                 {"op": "app.action", "target": {"name": "検索(S)", "type": "MenuItem"}, "action": "invoke"},
                 {"op": "app.window", "title": "検索", "scope": "same_process"},
                 {"op": "app.click", "target": {"name": "実行", "type": "Button", "id": "1"}}]
        text = '// 手書きのコメント\n' + format_steps(steps[:2])
        text += format_steps(steps[2:])
        self.assertIn('WINDOW("（無題） - 秀丸", class_name="Hidemaru32Class", scope="desktop")', text)
        self.assertIn('CLICK("実行", type="Button", id="1")', text)
        self.assertNotIn('"op"', text)
        self.assertEqual(without_locations(validate(parse_script(text))), steps)
        seen = []
        class Desktop:
            def __init__(self, *_):
                pass
            def run(self, step, _):
                seen.append(step)
        execute(parse_script(text), Event(), lambda _: None, ".", desk_factory=Desktop)
        self.assertEqual(without_locations(seen), steps)

    def test_examples_and_browser_plan_round_trip(self):
        paths = list(Path("examples").glob("*.json")) + list(Path("examples").glob("*.uws"))
        self.assertTrue(paths)
        plans = [load_workflow(p) for p in paths] + [demo.plan("http://127.0.0.1:9123/")]
        for plan in plans:
            with self.subTest(plan=plan.get("name")):
                portable = parse_script(format_script(plan))
                self.assertEqual(without_locations(portable), without_locations(plan))
                self.assertEqual(without_locations(validate(portable)), without_locations(validate(plan)))

    def test_call_and_select_saved_as_commands(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "child.uws").write_text('SELECT PARAM_STR[0]\nCASE "a"\nEXITEXIT 17\nDEFAULT\nEXITEXIT 18\nSELEND')
            parent = root / "main.uws"
            parent.write_text('CALL child("a")')
            source = format_script(read_uws(parent))
            portable = root / "main.puws"
            portable.write_text(source, encoding="utf-8")
            (root / "child.uws").unlink()
            self.assertIn('CASE(["\\"a\\""])', source)
            self.assertEqual(execute(load_workflow(portable), Event(), lambda _:None, root), 17)

    def test_quoted_delimiters_and_line_errors(self):
        sample = 'WEB_GOTO("http://localhost:1234/") // comment'
        self.assertEqual(parse_script(sample)["steps"][0]["url"], "http://localhost:1234/")
        text = format_script({"version": 1, "steps": [{"op": "manual.pause", "message": 'a"b\\c\nx'}]})
        self.assertEqual(parse_script(text)["steps"][0]["message"], 'a"b\\c\nx')
        for snippet in ('CLICK(__import__("os"))', 'CLICK(name="a", name="b")',
                        'SLEEP(1) SLEEP(2)', 'SLEEP(0, source_line=99)', 'END()', 'IF_FILE_EXISTS("x")',
                        'UNKNOWN()', 'BROWSER_OPEN("edge", persistent=1e999)'):
            with self.subTest(snippet=snippet), self.assertRaisesRegex(PlanError, "2 行"):
                parse_script("// header\n" + snippet)
        with self.assertRaisesRegex(PlanError, "元ファイル 3 行"):
            validate(parse_script('PUWSC(1)\n\nCLICK("未指定")'))

    def test_json_still_supported(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "old.json"
            plan = {"version":1,"steps":[{"op":"sleep","seconds":0}]}
            p.write_text(json.dumps(plan), encoding="utf-8")
            self.assertEqual(load_workflow(p), plan)
