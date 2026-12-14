import json
from threading import Event
import unittest

from puwsc.core import PlanError, Stopped, validate
from puwsc.listops import for_items, wait_value
from puwsc.uws import convert

FIXTURE = """
win = EXEC("C:\\demo\\fixture.exe")
KBD(VK_X, CLICK, 100)
CLKITEM(GETID("パスワードチェック", "#32770"), "実 行", CLK_BTN)
CLKITEM(GETID("項目選択", "#32770"), "一括処理", CLK_BTN)
DIM ID = GETID("一括処理", "#32770")
DIM cnt = GETITEM(ID, ITM_LIST, -1)
KBD(VK_SHIFT, DOWN, 625)
FOR i = 0 TO cnt-1
  CLKITEM(ID, ALL_ITEM_LIST[i], CLK_LIST)
  CLKITEM(ID, "追加 >>", CLK_BTN)
NEXT
WHILE GETSTR(GETID("一括処理"), 0) <> "OK"
  SLEEP(3)
WEND
"""

class BatchImport(unittest.TestCase):
    def test_workflow(self):
        plan = convert(FIXTURE.encode())
        ops = validate(plan)
        self.assertEqual([s["op"] for s in ops], [
            "app.start", "manual.pause", "app.window", "app.click", "app.window",
            "app.list_each", "app.window", "app.wait_focused_text"])
        self.assertEqual(ops[2]["scope"], "process")
        self.assertEqual(ops[5]["target"], {"name":"追加 >>", "type":"Button"})
        self.assertEqual(ops[-1]["interval"], 3)
        self.assertEqual(ops[-1]["value"], "OK")
        saved = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("VK_X", saved)
        self.assertNotIn("VK_SHIFT", saved)

    def test_force_quit_or_other_loop_stays_blocked(self):
        with self.assertRaises(PlanError):
            validate(convert((FIXTURE + 'DOSCMD("taskkill /im fixture.exe /f")').encode()))
        with self.assertRaises(PlanError):
            validate(convert(FIXTURE.replace("ALL_ITEM_LIST[i]", "ALL_ITEM_LIST[j]").encode()))
        with self.assertRaises(PlanError):
            validate(convert(FIXTURE.replace('WEND', 'NEXT').encode()))

    def test_unsafe_unbound_keys_not_exposed(self):
        plan = convert(b"KBD(VK_X,CLICK,100)")
        self.assertNotIn("VK_X", json.dumps(plan))
        with self.assertRaises(PlanError):
            validate(plan)

class Item:
    def __init__(self, name, state):
        self.name, self.state = name, state
    def select(self):
        self.state[:] = [self.name]
    def is_selected(self):
        return self.state == [self.name]

class ListRun(unittest.TestCase):
    def test_select_then_confirm_with_shrinking_list(self):
        names, state, output = ["A", "B", "C"], [], []
        def add(_):
            output.append(state[0])
            names.remove(state[0])
        for_items(lambda: [(n, Item(n, state)) for n in names], add, Event(), 1)
        self.assertEqual(output, ["A", "B", "C"])

    def test_duplicate_and_unexpected_change_stop(self):
        state = []
        with self.assertRaises(ValueError):
            for_items(lambda: [("A", Item("A", state))] * 2, lambda _: self.fail(), Event(), 1)
        names = ["A", "B"]
        with self.assertRaises(RuntimeError):
            for_items(lambda: [(n, Item(n, state)) for n in names],
                      lambda _: names.append("C"), Event(), 1)
        self.assertEqual(state, ["A"])

    def test_wait_matches_exactly_and_stops(self):
        vals = iter(["Not OK", "OK"])
        wait_value(lambda: next(vals), "OK", .001, 1, Event())
        with self.assertRaises(TimeoutError):
            wait_value(lambda: "Not OK", "OK", .001, .003, Event())
        stopped = Event()
        stopped.set()
        with self.assertRaises(Stopped):
            wait_value(lambda: "OK", "OK", .001, .1, stopped)
