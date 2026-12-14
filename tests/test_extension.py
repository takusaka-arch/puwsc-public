from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
from unittest import TestCase

from puwsc.core import PlanError, execute, validate
from puwsc.inputops import activate_window, check_point, key_sequence
from puwsc.picker import selectors
from puwsc.uws import convert

def p(*steps):
    return {"version": 1, "steps": list(steps)}

class FlowTests(TestCase):
    def test_file_guard_with_loop_and_scoped_variable(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "one.txt").touch()
            inputs = {"op":"for.each","var":"f","items":["one.txt","two.txt"],"steps":[
                {"op":"if.file_exists","path":"\u0024{f}","then":[{"op":"file.wait","path":"\u0024{f}","timeout":0.1}],
                 "else":[{"op":"sleep","seconds":0}]}]}
            logs = []
            execute(p(inputs), Event(), logs.append, d)
            self.assertEqual([x for x in logs if x.startswith("条件")], ["条件: ファイルがある","条件: ファイルがない"])
            self.assertIn("file.wait", logs[1])
            self.assertIn("sleep", logs[3])

    def test_validates_unselected_branch_and_keeps_window_scope(self):
        with self.assertRaisesRegex(PlanError, r"手順 1.*"):
            validate(p({"op":"if.file_exists","path":"absent","then":[{"op":"foo"}]}))
        validate(p({"op":"app.window","title":"Test"},
                   {"op":"for.each","var":"k","items":["Tab","Enter"],"steps":[{"op":"app.keys","keys":"\u0024{k}"}]}))
        with self.assertRaisesRegex(PlanError, "先にapp.window"):
            validate(p({"op":"if.file_exists","path":"test","then":[{"op":"app.window","title":"Test"}]},
                       {"op":"app.keys","keys":"Tab"}))

    def test_total_expansion_is_bounded(self):
        loops={"op":"for.each","var":"i","items":["x"]*100,"steps":[
            {"op":"for.each","var":"j","items":["x"]*100,"steps":[{"op":"sleep","seconds":0}]}]}
        with self.assertRaisesRegex(PlanError, "1,000"):
            validate(p(loops))

    def test_selection_and_coordinates_are_validated(self):
        with self.assertRaises(PlanError):
            validate(p({"op":"app.window","title":"Test"},{"op":"app.keys","keys":"Win+L"}))
        with self.assertRaises(PlanError):
            validate(p({"op":"app.window","title":"Test"},{"op":"app.click_at","x":-2,"y":1}))
        self.assertEqual(key_sequence("Ctrl+Shift+X"), "^+x")
        self.assertEqual(key_sequence("Enter"), "{ENTER}")

class PickerTests(TestCase):
    def test_prefers_stable_id_and_never_guesses_duplicate(self):
        rows = [("保存","save","Button","app.click"),("同名","","Button","app.click"),
                ("同名","","Button","app.click"),("色","","ComboBox","app.select")]
        out = selectors(rows)
        self.assertEqual([x[4] for x in out], [{"id":"save","type":"Button"},{"name":"色","type":"ComboBox"}])

    def test_does_not_confuse_uwsc_button_for_edit_control(self):
        steps = convert(b'win = GETID("Main")\nCLKITEM(win, "Run", CLK_BTN)')["steps"]
        self.assertEqual(steps[-1]["target"]["type"], "Button")

class InputGuards(TestCase):
    def test_focus_bounds_and_overlapping_window(self):
        rect = SimpleNamespace(left=100,top=50,width=lambda:200,height=lambda:110)
        window = SimpleNamespace(handle=8,set_focus=lambda:None,rectangle=lambda:rect)
        foreground, under = [8], [9]
        native = SimpleNamespace(GetAncestor=lambda h,_:8 if h in {8,9} else 5,
                                 GetForegroundWindow=lambda:foreground[0],WindowFromPoint=lambda _:under[0])
        self.assertEqual(activate_window(window,native),8)
        self.assertEqual(check_point(window,8,native,10,20),(110,70))
        with self.assertRaises(ValueError):
            check_point(window,8,native,200,20)
        under[0]=11
        with self.assertRaises(RuntimeError):
            check_point(window,8,native,10,20)
        foreground[0]=11
        with self.assertRaises(RuntimeError):
            activate_window(window,native)
