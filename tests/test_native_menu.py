import unittest

from puwsc.core import PlanError, validate
from puwsc.native_menu import label, popup_path, resolve_command
from puwsc.recording import Window, encode_actions


class FakeMenu:
    menus = {1: [("検索", 2, None), ("ウィンドウ", 0, 6)],
             2: [("検索", 0, 42), ("検索の強調", 0, 43)]}

    def root(self, _):
        return 1

    def count(self, menu):
        return len(self.menus[menu])

    def text(self, menu, pos):
        return self.menus[menu][pos][0]

    def sub(self, menu, pos):
        return self.menus[menu][pos][1]

    def command(self, menu, pos):
        return self.menus[menu][pos][2]

    def visible_popup(self, menu):
        return menu == 2

    def enabled(self, menu, pos):
        return self.text(menu, pos) != "検索の強調"

    def by_position(self, _):
        return False

    def contains_point(self, hwnd, menu, pos, point):
        return (menu, pos) == (2, 0)


class NativeMenu(unittest.TestCase):
    def test_strips_mnemonic_and_ellipsis_but_preserves_literal_ampersand(self):
        self.assertEqual(label("検索(&F)...\tCtrl+F", mnemonic=True), "検索")
        self.assertEqual(label("A&&B", mnemonic=True), "A&B")
        self.assertEqual(label("A&B"), "A&B")

    def test_only_complete_and_enabled_exact_paths(self):
        api = FakeMenu()
        self.assertEqual(resolve_command(api, 1, ["検索", "検索"]), 42)
        for path in (["検索"], ["検索", "検索の強調"], ["検索", "検"], ["別", "検索"]):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                resolve_command(api, 1, path)
        api.menus = {1: [("検索", 2, None)], 2: [("検索", 0, 42), ("検索", 0, 5)]}
        with self.assertRaisesRegex(RuntimeError, "複数"):
            resolve_command(api, 1, ["検索", "検索"])

    def test_popup_records_full_path_and_replaces_redundant_heading(self):
        path = popup_path(FakeMenu(), 999, (0, 0))
        self.assertEqual(path, ["検索", "検索"])
        target = Window(99, "Editor", "Foo", 1)
        header = {"op": "app.action", "target": {"type": "MenuItem", "name": "検索(S)"}, "action": "invoke"}
        action = {"op": "app.menu", "path_labels": path}
        plan = {"version": 1, "steps": encode_actions([(target, header), (target, action)])}
        self.assertEqual([s["op"] for s in validate(plan)], ["app.window", "app.menu"])
        with self.assertRaises(PlanError):
            validate({"version": 1, "steps": target.plan([{"op": "app.menu", "path_labels": "検索"}])})

    def test_same_process_requires_a_selected_window(self):
        follow = {"op": "app.window", "title": "検索", "scope": "same_process"}
        with self.assertRaises(PlanError):
            validate({"version": 1, "steps": [follow]})
        self.assertEqual(len(validate({"version": 1, "steps":
                         [{"op": "app.window", "title": "Editor"}, follow]})), 2)
