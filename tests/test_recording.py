import unittest
from types import SimpleNamespace
from threading import Event

from puwsc.core import PlanError, Stopped, validate
from puwsc.inputops import ForegroundDenied, activate_window
from puwsc.recording import Window, encode_actions, eligible_title
from puwsc.semantic import SemanticDesktop, matches, selector_options


class RecordedScripts(unittest.TestCase):
    def fixture(self, step):
        return {"version": 1, "steps": Window(1234, "Example", "ExampleClass", 22).plan([step])}

    def test_semantic_script_does_not_save_hwnd_or_coordinates(self):
        plan = self.fixture({"op": "app.action", "target": {"type": "Button", "id": "7"}, "action": "invoke"})
        steps = validate(plan)
        self.assertEqual([s["op"] for s in steps], ["app.window", "app.action"])
        for step in steps:
            self.assertFalse({"handle", "pid", "x", "y"} & set(step))

    def test_window_instructions_follow_clicks_across_multiple_apps(self):
        a = Window(1, "First", "A", 11)
        b = Window(2, "Second", "B", 22)
        action = {"op": "app.action", "target": {"type": "Button", "id": "x"}, "action": "invoke"}
        steps = encode_actions([(a, action), (a, action), (b, action), (a, action)])
        self.assertEqual([step["title"] for step in steps if step["op"] == "app.window"],
                         ["First", "Second", "First"])
        self.assertEqual(len(validate({"version": 1, "steps": steps})), 7)

    def test_known_login_titles_are_not_recorded(self):
        self.assertFalse(eligible_title("ログオン"))
        self.assertFalse(eligible_title("Login to test"))
        self.assertTrue(eligible_title("Document"))

    def test_only_explicit_semantic_patterns_allowed(self):
        for action, kind, popup in [("select", "Button", False), ("invoke", "Edit", False),
                                    ("invoke", "Button", True), ("invoke", "MenuItem", "yes")]:
            with self.subTest(action=action, kind=kind, popup=popup), self.assertRaises(PlanError):
                validate(self.fixture({"op": "app.action", "target": {"type": kind, "name": "A"},
                                       "action": action, "popup": popup}))

    def test_selector_prefers_stable_id_and_never_interpolates_labels(self):
        info = SimpleNamespace(control_type="Button", automation_id="7", name="${fake}", process_id=2)
        choices = list(selector_options(info))
        self.assertEqual(choices, [{"type": "Button", "id": "7"}])
        self.assertTrue(matches(info, choices[0], 2))
        self.assertFalse(matches(info, choices[0], 3))

    def test_semantic_button_replay_does_not_take_focus_from_another_app(self):
        desktop = SemanticDesktop.__new__(SemanticDesktop)
        desktop.w = SimpleNamespace()  # Foreground APIs intentionally unavailable.
        desktop.candidates = lambda *_: [object()]
        desktop.wrapper = lambda _: SimpleNamespace(is_enabled=lambda: True)
        clicked = []
        desktop.interface = lambda *_: SimpleNamespace(Invoke=lambda: clicked.append(True))
        desktop.replay(SimpleNamespace(handle=42),
                       {"op": "app.action", "target": {"type": "Button", "id": "toggle"},
                        "action": "invoke"}, .1, Event())
        self.assertEqual(clicked, [True])

    def test_top_level_menu_invokes_once_even_when_foreground_is_denied(self):
        desktop = SemanticDesktop.__new__(SemanticDesktop)
        desktop.w = SimpleNamespace(GetAncestor=lambda *_: 42, GetForegroundWindow=lambda: 7)
        window = SimpleNamespace(handle=42, set_focus=lambda: None)
        candidate = object()
        desktop.candidates = lambda *_: [candidate]
        desktop.wrapper = lambda _: SimpleNamespace(is_enabled=lambda: True)
        calls = []

        def invoke():
            calls.append("menu")

        desktop.interface = lambda *_: SimpleNamespace(Invoke=invoke)
        step = {"op": "app.action", "target": {"type": "MenuItem", "name": "Search"}, "action": "invoke"}
        with self.assertRaises(ForegroundDenied):
            activate_window(window, desktop.w)
        desktop.replay(window, step, .1, Event())
        self.assertEqual(calls, ["menu"])

        def fail():
            calls.append("failed")
            raise OSError("provider")
        desktop.interface = lambda *_: SimpleNamespace(Invoke=fail)
        with self.assertRaisesRegex(RuntimeError, "メニューの直接操作も失敗"):
            desktop.replay(window, step, .1, Event())
        self.assertEqual(calls, ["menu", "failed"])

    def test_replay_calls_pattern_and_refuses_ambiguity_or_cancellation(self):
        d = SemanticDesktop.__new__(SemanticDesktop)
        el = object()
        invoked = []
        d.w = SimpleNamespace(GetAncestor=lambda *_: 42, GetForegroundWindow=lambda: 42)
        d.wrapper = lambda _: SimpleNamespace(is_enabled=lambda: True)
        d.candidates = lambda *_: [el]
        d.interface = lambda *_: SimpleNamespace(Invoke=lambda: invoked.append("invoked"))
        step = {"op": "app.action", "target": {"type": "MenuItem", "name": "Open"},
                "action": "invoke", "popup": True}
        window = SimpleNamespace(handle=42)
        d.replay(window, step, .1, Event())
        self.assertEqual(invoked, ["invoked"])
        d.candidates = lambda *_: [el, el]
        with self.assertRaisesRegex(RuntimeError, "複数"):
            d.replay(window, step, .1, Event())
        stop = Event()
        stop.set()
        with self.assertRaises(Stopped):
            d.replay(window, step, .1, stop)
        self.assertEqual(invoked, ["invoked"])
