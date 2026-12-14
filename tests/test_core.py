from copy import deepcopy
from pathlib import Path
from threading import Event
import tempfile
import unittest

from puwsc.core import PlanError, Stopped, execute, parse, validate
from puwsc.demo import plan
from puwsc.uws import convert

class CoreTests(unittest.TestCase):
    def test_one_engine_two_plans(self):
        for name in ["タク", "Sakai"]:
            p = plan("http://127.0.0.1/")
            p["vars"]["your_name"] = name
            ops = []
            class Fake:
                def run(self, s, timeout):
                    ops.append(s)
                def close(self):
                    ops.append("close")
            execute(p, Event(), lambda _: None, Path.cwd(), web_factory=Fake)
            self.assertEqual(ops[2]["value"], name)
            self.assertEqual(ops[-1], "close")

    def test_cancels_on_unknown_action_before_touching_any_backend(self):
        def forbidden():
            raise AssertionError("opened browser")
        p = plan("http://127.0.0.1/")
        p["steps"].append({"op": "unsupported", "source_line": 90})
        with self.assertRaisesRegex(PlanError, "90 行"):
            execute(p, Event(), print, ".", web_factory=forbidden)

    def test_stops_on_failed_step_without_executing_the_next(self):
        ops = []
        class Fake:
            def run(self, s, _):
                ops.append(s["op"])
                if len(ops) == 2:
                    raise TimeoutError()
            def close(self):
                ops.append("close")
        with self.assertRaisesRegex(RuntimeError, "手順 2"):
            execute(plan("http://127.0.0.1/"), Event(), lambda s: None, ".", web_factory=Fake)
        self.assertEqual(ops, ["browser.open", "web.goto", "close"])

    def test_cancels_and_does_not_open_browser(self):
        stop = Event()
        stop.set()
        with self.assertRaises(Stopped):
            execute(plan("http://127.0.0.1/"), stop, print, ".")

    def test_bad_desktop_selector_and_unselected_window(self):
        p = {"version": 1, "steps": [{"op": "app.click", "target": {"type": "Button"}}]}
        with self.assertRaises(PlanError):
            validate(p)
        p["steps"].insert(0, {"op": "app.window", "title": "アプリ"})
        with self.assertRaisesRegex(PlanError, "nameまたはid"):
            validate(p)

    def test_non_web_url_disallowed(self):
        with self.assertRaises(PlanError):
            validate(plan("file:///C:/hello"))

    def test_invalid_json_and_non_decimal_numbers(self):
        with self.assertRaises(PlanError):
            parse('{"version":1,"version":1}')
        with self.assertRaises(PlanError):
            validate(parse('{"version":1,"steps":[{"op":"sleep","seconds":NaN}]}'))

    def test_file_wait_uses_workflow_directory(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/"x.csv").touch()
            execute({"version":1,"steps":[{"op":"file.wait","path":"x.csv","timeout":0.1}]},
                    Event(), lambda _: None, d)

    def test_uws_utf8_and_cp932(self):
        s = '''// test
EXEC("notepad.exe")
win = GETID("売上管理") // exact title
CLKITEM(WIN, "集計", CLK_BTN)
SLEEP(.2)'''
        for encoding in ["utf-8", "utf-8-sig", "cp932", "utf-16"]:
            out = convert(s.encode(encoding))
            self.assertEqual([x["op"] for x in out["steps"]],
                             ["app.start", "app.window", "app.click", "uws.sleep"])
            self.assertEqual(out["steps"][2]["target"]["name"], "集計")
            self.assertEqual(validate(out)[-1]["source_line"], 5)

    def test_import_does_not_guess_getid_flags(self):
        for text in ['x=GETID("アプリ","class",2)', 'BTN(LEFT,CLICK,10,20)', 'IEGETDATA(ie,"id")']:
            self.assertEqual(convert(text.encode())["steps"][0]["op"], "unsupported")
        with self.assertRaisesRegex(PlanError, "元の .uws"):
            validate(convert(b"CALL other.uws"))

    def test_reuse_imported_window_aliases(self):
        out = convert(b'x=GETID("A")\ny=GETID("B")\nCLKITEM(x, "Run")')
        self.assertEqual([s.get("title") for s in out["steps"][:3]], ["A","B","A"])
        validate(out)
