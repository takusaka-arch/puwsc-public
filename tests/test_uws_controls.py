import json
import unittest
from tempfile import TemporaryDirectory
from threading import Event

from puwsc.core import PlanError, execute, validate
from puwsc.uws import convert


class UwsControls(unittest.TestCase):
    def run_source(self, source):
        calls, log = [], []
        class Desk:
            def __init__(self, *_):
                pass
            def run(self, step, timeout):
                calls.append(step["op"])
            def control(self, op, target, index, mode, value, within_launch):
                calls.append((op, target, index, mode, value, within_launch))
                return ("項目A", "項目B") if op == "getitem" else "ready"
        with TemporaryDirectory() as tmp:
            execute(convert(source.encode()), Event(), log.append, tmp, desk_factory=Desk)
        return calls, log

    def test_getitem_count_array_and_for_in(self):
        calls, log = self.run_source('''
win = GETID("Demo","#32770")
DIM cnt = GETITEM(win, ITM_LIST, -1)
IF cnt = 2 THEN PRINT ALL_ITEM_LIST[1]
FOR label IN GETITEM(win, ITM_BTN)
  PRINT label
NEXT
''')
        self.assertEqual(calls, ['app.window', ('getitem', ('Demo','#32770'), -1, 'itm_list', None, False),
                                 ('getitem', ('Demo','#32770'), -1, 'itm_btn', None, False)])
        self.assertEqual(log.count("項目A"), 1)
        self.assertEqual(log.count("項目B"), 2)

    def test_getstr_and_sendstr_in_control_blocks(self):
        calls, log = self.run_source('''
win = EXEC("demo.exe")
id = GETID("Demo")
IFB GETSTR(id, 2, STR_STATIC) = "ready"
   SENDSTR(id, "日" + "本", 2, TRUE)
ENDIF
SENDSTR(GETID("Demo"), "追記")
REPEAT
  PRINT "once"
UNTIL GETSTR(id) = "READY"
''')
        self.assertIn(('getstr', ('Demo',None), 2, 'str_static', None, True), calls)
        self.assertIn(('sendstr', ('Demo',None), 2, True, '日本', True), calls)
        self.assertIn(('sendstr', ('Demo',None), 0, False, '追記', True), calls)
        self.assertIn(('getstr', ('Demo',None), 0, 'str_edit', None, True), calls)
        self.assertEqual(log.count("once"), 1)

    def test_unsupported_forms_and_auth_fields_not_copied(self):
        bad = ['SENDSTR(0, "do not export")',
               'SENDSTR(GETID("パスワードチェック"), "do not export", 1, TRUE)',
               'SENDSTR(GETID("Demo"), "do not export", 1, 2)',
               'value = GETSTR(GETID("Demo"), 1, STR_STATUS)',
               'count = GETITEM(GETID("Demo"), ITM_TREEVIEW)',
               'x = GETSTR(0)', 'x = SENDSTR(GETID("Demo"), "do not export")']
        for source in bad:
            with self.subTest(source=source):
                plan = convert(source.encode())
                self.assertNotIn("do not export", json.dumps(plan))
                with self.assertRaisesRegex(PlanError, "元ファイル 1 行"):
                    validate(plan)

    def test_window_commands_in_flow(self):
        calls, log = self.run_source('''
win = EXEC("demo.exe")
id = GETID("Demo", "Fixture")
STATUS_TITLE = STATUS(id, ST_TITLE)
IF STATUS_TITLE = "ready" THEN CTRLWIN(id, MAX)
IF CHKBTN(id, "Enable") = "ready" THEN CTRLWIN(id, NORMAL)
PRINT CHKBTN(id, "Other", 2, FALSE)
''')
        self.assertEqual(calls, ["app.start", "app.window",
            ("status", ("Demo", "Fixture"), 0, "st_title", None, True),
            ("ctrlwin", ("Demo", "Fixture"), 0, "max", None, True),
            ("chkbtn", ("Demo", "Fixture"), 0, "name", "Enable", True),
            ("ctrlwin", ("Demo", "Fixture"), 0, "normal", None, True),
            ("chkbtn", ("Demo", "Fixture"), 2, "name", "Other", True)])

    def test_window_commands_reject_unsupported_or_guessed_targets(self):
        for source in ('CTRLWIN(GETID("Demo"), CLOSE2)',
                       'x = CTRLWIN(GETID("Demo"), CLOSE)',
                       'CTRLWIN(0, MIN)',
                       'CTRLWIN(GETID("パスワードチェック"), CLOSE)',
                       'x = STATUS(GETID("Demo"), ST_BUSY)',
                       'x = CHKBTN(GETID("Demo"), "A", 1, TRUE)'):
            with self.subTest(source=source), self.assertRaisesRegex(PlanError, "元ファイル 1 行"):
                validate(convert(source.encode()))

    def test_explicit_button_ordinal_zero_does_not_act_as_omitted(self):
        with self.assertRaisesRegex(PlanError, "番号"):
            self.run_source('x = CHKBTN(GETID("Demo"), "A", 0)')
