import unittest
from threading import Event
from tempfile import TemporaryDirectory

from puwsc.core import PlanError, Stopped, execute, validate
from puwsc.uws import convert


def run(source, desk_factory=None, manual=None):
    output = []
    with TemporaryDirectory() as home:
        execute(convert(source.encode()), Event(), output.append, home,
                desk_factory=desk_factory, manual=manual)
    return [x for x in output if not x.startswith("手順 ") and x != "完了"]


class Loops(unittest.TestCase):
    def test_ranges_and_arrays(self):
        self.assertEqual(run('''
DIM items[] = "A", "B", "C"
For i = LENGTH(items) - 1 TO 0 STEP -1
  PRINT items[i]
NEXT
FOR item IN items
  PRINT item
NEXT
FOR i = 4 TO 4
  PRINT i
NEXT
FOR i = 5 TO 4
  PRINT "No"
NEXT
'''), list("CBAABC") + ["4"])

    def test_repeat_while_and_if(self):
        self.assertEqual(run('''
DIM n = 0
WHILE n > 0
  PRINT "Never"
WEND
REPEAT
  n = n + 1
  IF n = 1 THEN PRINT "once else not code"
  IFB n = 3
    PRINT "done then not code"
  ELSEIF n = 2
    PRINT "middle"
  ELSE
    PRINT "other"
  ENDIF
UNTIL n >= 3
IF n <> 3 THEN PRINT "bad" ELSE PRINT "ok"
'''), ["once else not code", "other", "middle", "done then not code", "ok"])

    def test_nested_break_and_continue(self):
        self.assertEqual(run('''
FOR i = 1 TO 4
  FOR j = 1 TO 3
    IF i = 4 THEN BREAK 2
    IF j < 2 THEN CONTINUE
    IF i = 2 THEN CONTINUE 2
    PRINT i * 10 + j
  NEXT
NEXT
'''), ["12", "13", "32", "33"])

    def test_increasing_while_and_arithmetic(self):
        self.assertEqual(run('''
DIM a = 0
WHILE NOT a >= 4
  a = a + 1
  IF a MOD 2 = 0 AND (a > 0 OR missing) THEN PRINT a
WEND
'''), ["2", "4"])

    def test_existing_app_calls_can_be_repeated(self):
        actions = []
        class Desk:
            def __init__(self, *_):
                pass
            def run(self, s, _):
                actions.append(s)
        run('''
DIM win = GETID("Sample")
FOR label IN ["Go", "Next"]
  CLKITEM(win, label, CLK_BTN)
NEXT
''', desk_factory=Desk)
        self.assertEqual([s["op"] for s in actions],
                         ["app.window", "app.window", "app.click", "app.window", "app.click"])
        self.assertEqual([s["target"]["name"] for s in actions if "target" in s], ["Go", "Next"])

    def test_bad_branch_is_rejected_before_first_app_command(self):
        entered = []
        with self.assertRaisesRegex(PlanError, r"元ファイル 2 行"):
            run('EXEC("demo.exe")\nIF FALSE THEN\nIFB FALSE\nENDIF', desk_factory=lambda *_: entered.append(True))
        self.assertEqual(entered, [])
        with self.assertRaisesRegex(PlanError, r"元ファイル 3 行"):
            run('EXEC("demo.exe")\nIFB FALSE\nDOSCMD("unapproved")\nENDIF',
                desk_factory=lambda *_: entered.append(True))
        self.assertEqual(entered, [])

    def test_unbounded_and_malformed_work_stop(self):
        for source in ["WHILE TRUE\nWEND", "FOR i = 2 TO 5 STEP 0\nNEXT",
                       "REPEAT\nNEXT", "BREAK", "WHILE Random(2) = 1\nWEND",
                       "IFB TRUE\nPRINT 1"]:
            with self.subTest(source=source), self.assertRaisesRegex(PlanError, "元ファイル"):
                run(source)

    def test_cancel_can_interrupt_a_dynamic_loop(self):
        cancel = Event()
        with TemporaryDirectory() as home, self.assertRaises(Stopped):
            def log(line):
                if line == "ready":
                    cancel.set()
            execute(convert(b'WHILE TRUE\nPRINT "ready"\nSLEEP(120)\nWEND'), cancel, log, home)

    def test_validation_rejects_non_literals_and_file_operations_in_expressions(self):
        plan = {"version": 1, "steps": [{"op": "uws.print", "expr": 'OPEN("local")', "source_line": 4}]}
        with self.assertRaisesRegex(PlanError, r"4 行"):
            validate(plan)
