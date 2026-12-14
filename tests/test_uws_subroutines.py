import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from puwsc.core import PlanError, execute, validate
from puwsc.uws import convert, read_uws


def run(plan, base="."):
    log = []
    code = execute(plan, Event(), log.append, base)
    return code, log


class Subroutines(unittest.TestCase):
    def test_select_only_one_branch_and_default(self):
        code, log = run(convert(b'''
n = "B"
SELECT n
  CASE "a", "b"
    PRINT "match"
  CASE "b"
    PRINT "wrong"
  DEFAULT
    PRINT "no"
SELEND
SELECT TRUE
  CASE 2 > 3
    PRINT "wrong"
  DEFAULT
    PRINT "default"
SELEND
'''))
        self.assertEqual(code, 0)
        self.assertEqual(log, ["match", "default", "完了"])

    def test_procedure_and_function_exit(self):
        code, log = run(convert(b'''
work(2)
PRINT Triple(5)
PRINT "after"
PROCEDURE work(n)
   IF n = 2 THEN EXIT
   PRINT "wrong"
FEND
FUNCTION Triple(n)
   RESULT = n * 3
   EXIT
   RESULT = 0
FEND
'''))
        self.assertEqual(code, 0)
        self.assertEqual(log, ["15", "after", "完了"])

    def test_exitexit_in_nested_branch(self):
        code, log = run(convert(b'''
helper()
PRINT "wrong"
PROCEDURE helper()
   FOR i = 1 TO 2
      IF i = 2 THEN EXITEXIT 7
      PRINT i
   NEXT
FEND
'''))
        self.assertEqual(code, 7)
        self.assertEqual(log, ["1", "EXITEXITで手順を終了しました（終了コード 7）。"])

    def test_call_embeds_source_and_parameters(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / " main.uws").write_text('CALL "sub/f n"("Hello", 2)\nPRINT "end"', encoding="utf-8")
            (base / "sub").mkdir()
            (base / "sub/f n.uws").write_text('PRINT PARAM_STR[0] + PARAM_STR[1]', encoding="utf-8")
            plan = read_uws(base / " main.uws")
            (base / "sub/f n.uws").unlink()
            self.assertEqual(run(plan, base), (0, ["Hello2", "end", "完了"]))

    def test_call_keeps_caller_desktop_binding(self):
        sessions, seen = [], []
        class Desk:
            def __init__(self, *_):
                sessions.append(self)
            def run(self, s, timeout):
                seen.append((self, s.get("title")))
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "main.uws").write_text('id = GETID("Parent")\nCALL child\nCLKITEM(id, "Go", CLK_BTN)', encoding="utf-8")
            (base / "child.uws").write_text('id = GETID("Child")', encoding="utf-8")
            execute(read_uws(base / "main.uws"), Event(), lambda _: None, base, desk_factory=Desk)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(seen[:3], [(sessions[0], "Parent"), (sessions[1], "Child"), (sessions[0], "Parent")])

    def test_missing_bad_called_script_cannot_run(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            main = base / "main.uws"
            for line, objection in [('CALL missing', '開けません'), ('CALL ..\\side', '相対パス'),
                                    ('CALL main', '循環'), ('CALL other', 'other.uws')]:
                main.write_text(line, encoding="utf-8")
                (base / "other.uws").write_text('GETID("invalid")', encoding="utf-8")
                with self.subTest(line=line), self.assertRaisesRegex(PlanError, objection):
                    validate(read_uws(main))

    def test_bad_blocks_and_exit_outside_procedure(self):
        for text in [b'EXIT', b'SELECT 9\nDEFAULT\nSELEND', b'SELECT 1\nCASE 1\nPRINT 9',
                     b'PRINT f(9,9)\nFUNCTION f(n)\nRESULT = n\nFEND',
                     b'FOO()\nPROCEDURE foo(VAR arg)\nEXIT\nFEND']:
            with self.subTest(text=text), self.assertRaisesRegex(PlanError, "元ファイル"):
                validate(convert(text))
