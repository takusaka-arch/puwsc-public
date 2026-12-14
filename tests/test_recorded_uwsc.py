"""Recorded clicks become runnable UWSC; clicks UI Automation missed are kept by position."""
import unittest

from puwsc.recording import Window, encode_actions, fallback_action
from puwsc.uwsc.analyze import analyze_source, format_report
from puwsc.uwsc.recorded import is_blank_editor, to_uwsc

HIDE = Window(1, "(無題)(更新) - 秀丸", "Hidemaru32Class", 10)
PRINT = Window(2, "印刷", "#32770", 10)
SETUP = Window(3, "プリンターの設定", "#32770", 10)


class Fallback(unittest.TestCase):
    def snap(self, **kw):
        base = {"host": PRINT, "x": 260, "y": 30, "class": "Button", "popup": False,
                "ctrl_id": 1, "caption": "OK", "style": 1}
        return {**base, **kw}

    def test_push_button_keeps_id_and_caption(self):
        target, action = fallback_action(self.snap())
        self.assertEqual(target, PRINT)
        self.assertEqual(action["target"], {"type": "Button", "id": "1"})
        self.assertEqual(action["_rec"]["label"], "OK")

    def test_other_controls_and_popups_are_clicked_by_position(self):
        for snap in (self.snap(**{"class": "ComboLBox", "popup": True, "ctrl_id": 0}),
                     self.snap(**{"class": "DirectUIHWND"}),
                     self.snap(style=3),  # BS_AUTOCHECKBOX
                     self.snap(**{"class": "#32770", "ctrl_id": None})):
            _, action = fallback_action(snap)
            self.assertEqual(action["op"], "app.click_at")
            self.assertEqual((action["x"], action["y"], action["space"]), (260, 30, "window"))

    def test_typed_text_is_kept(self):
        _, action = fallback_action(self.snap(typed=(2, r"C:\Users\me\Desktop\a.pdf")))
        self.assertEqual(action["_rec"]["typed"], (2, r"C:\Users\me\Desktop\a.pdf"))
        _, action = fallback_action(self.snap(**{"class": "DirectUIHWND", "typed": (1, "x")}))
        self.assertEqual(action["_rec"]["typed"], (1, "x"))

    def test_click_in_unreadable_popup_menu_says_how_to_name_it(self):
        _, action = fallback_action(self.snap(**{"host": HIDE, "class": "#32768", "popup": True, "ctrl_id": None}))
        self.assertTrue(action["_rec"]["menu"])
        text = to_uwsc([(HIDE, action)])
        self.assertIn("BTN(LEFT, CLICK, 260, 30)", text)
        self.assertIn('CLKITEM(id, "印刷(P)...", CLK_MENU)', text)
        _, report = analyze_source(text, ".")
        self.assertEqual(report["unsupported"], [], format_report(report))

    def test_no_window(self):
        self.assertEqual(fallback_action(None), (None, None))

    def test_puws_output_drops_record_details(self):
        _, action = fallback_action(self.snap())
        steps = encode_actions([(PRINT, action)])
        self.assertNotIn("_rec", steps[1])


class AccessKey(unittest.TestCase):
    def test_key_only_action_uses_no_coordinates_in_both_formats(self):
        from puwsc.core import validate
        from puwsc.script import format_steps, parse_script
        for key in ("P", "S", "7"):
            items = [(HIDE, {"op": "app.menu_key", "key": key})]
            uwsc = to_uwsc(items)
            self.assertIn(f'CLKITEM(id, "({key})", CLK_MENU)', uwsc)
            self.assertNotIn("BTN(", uwsc)
            _, report = analyze_source(uwsc, ".")
            self.assertFalse(report["unsupported"])
            native = format_steps(encode_actions(items))
            self.assertIn(f'MENU_KEY("{key}")', native)
            self.assertEqual(validate(parse_script(native))[-1]["key"], key)

    def test_access_key_must_be_exposed_and_unique(self):
        from puwsc.semantic import menu_access_key, unique_menu_key
        self.assertEqual(menu_access_key("Alt+p"), "P")
        self.assertEqual(menu_access_key("s"), "S")
        self.assertEqual(menu_access_key("7"), "7")
        for unknown in ("", None, "Ctrl+P", "Alt+F,P", "印刷"):
            self.assertEqual(menu_access_key(unknown), "")
        entries = [("P", (0, 0, 20, 20)), ("S", (0, 20, 20, 40))]
        self.assertEqual(unique_menu_key(entries, point=(5, 30)), "S")
        self.assertFalse(unique_menu_key(entries + [("S", (0, 40, 20, 60))], point=(5, 30)))
        self.assertFalse(unique_menu_key(entries + [("", (0, 20, 20, 40))], point=(5, 30)))


class TaskbarLaunch(unittest.TestCase):
    def test_does_not_try_to_select_window_before_launch(self):
        from puwsc.core import validate
        path = r"C:\Tools\Fixture.exe"
        launch = (HIDE, {"op": "app.start", "path": path})
        click = (HIDE, {"op": "app.action", "target": {"type": "Button", "name": "実行"}, "action": "invoke"})
        script = to_uwsc([launch, click], header=False)
        self.assertTrue(script.startswith(f'EXEC("{path}")\nid = GETID('), script)
        _, report = analyze_source(script, ".")
        self.assertFalse(report["unsupported"])
        steps = validate({"version": 1, "steps": encode_actions([launch, click])})
        self.assertEqual([s["op"] for s in steps], ["app.start", "app.window", "app.action"])

    def test_fresh_window_requires_a_new_process_and_stable_foreground(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from puwsc.recording import fresh_taskbar_window
        w = Mock()
        w.GetForegroundWindow.return_value = 12
        w.IsWindowVisible.return_value = True
        w.GetWindowText.return_value = "Fixture"
        w.GetClassName.return_value = "#32770"
        process = Mock()
        process.GetModuleFileNameEx.return_value = r"C:\Tools\Fixture.exe"
        desk = SimpleNamespace(w=w, proc=process, thread_process=lambda h: (42, 500))
        api = Mock()
        with patch.dict("sys.modules", {"win32api": api}):
            self.assertIsNone(fresh_taskbar_window(desk, {500}))
            api.OpenProcess.assert_not_called()
            target, action = fresh_taskbar_window(desk, {10})
            self.assertEqual(target.pid, 500)
            self.assertEqual(action["path"], r"C:\Tools\Fixture.exe")
            api.OpenProcess.return_value.Close.assert_called_once()
            w.GetForegroundWindow.side_effect = [12, 13]
            self.assertIsNone(fresh_taskbar_window(desk, {10}))

    def test_skip_non_executables_and_shell_processes(self):
        from puwsc.recording import app_launch_path
        self.assertEqual(app_launch_path(r"C:\Folder Space\Fixture.exe"), r"C:\Folder Space\Fixture.exe")
        for bad in (r"C:\Windows\explorer.exe", r"C:\Windows\SystemApps\Widget.exe",
                    r"\\server\share\Fixture.exe", r".\Fixture.exe", r"C:\Tools\Fixture.lnk"):
            self.assertFalse(app_launch_path(bad), bad)


class ToUwsc(unittest.TestCase):
    def items(self):
        return [
            (HIDE, {"op": "app.action", "target": {"type": "MenuItem", "name": "ファイル(F)"}, "action": "invoke"}),
            (HIDE, {"op": "app.click_at", "x": 40, "y": 190, "space": "window", "_rec": {"x": 40, "y": 190}}),
            (PRINT, {"op": "app.action", "target": {"type": "Button", "id": "1024"}, "action": "invoke",
                     "_rec": {"x": 5, "y": 6, "label": "プリンタの設定(&E)"}}),
            (SETUP, {"op": "app.click_at", "x": 300, "y": 52, "space": "window"}),
            (SETUP, {"op": "app.action", "target": {"type": "Button", "id": "1"}, "action": "invoke",
                     "_rec": {"x": 200, "y": 260, "label": "OK"}}),
            (HIDE, {"op": "app.menu", "path_labels": ["ファイル(F)", "保存して終了(E)"]}),
        ]

    def test_script(self):
        text = to_uwsc(self.items())
        self.assertIn('id = GETID("秀丸", "Hidemaru32Class", 10)', text)
        # The menu header is opened by position because the item after it was recorded by position.
        self.assertNotIn('CLKITEM(id, "ファイル(F)"', text)
        self.assertIn("BTN(LEFT, CLICK, 40, 190)", text)
        self.assertIn('id = GETID("印刷", "#32770", 10)\nFOR _w1 = 1 TO 50\n  IF CHKBTN(id, "プリンタの設定(E)") >= 0 THEN BREAK\n'
                      '  SLEEP(0.2)\n  id = GETID("印刷", "#32770", 10)\nNEXT\nCLKITEM(id, "プリンタの設定(E)", CLK_BTN)', text)
        self.assertIn("MOUSEORG(id)\nBTN(LEFT, CLICK, 300, 52)\nMOUSEORG(0)", text)
        self.assertIn('CLKITEM(id, "OK", CLK_BTN)', text)
        self.assertIn('CLKITEM(id, "保存して終了(E)", CLK_MENU)', text)
        _, report = analyze_source(text, ".")
        self.assertEqual(report["unsupported"], [], format_report(report))

    def test_menu_by_name_when_not_followed_by_a_position_click(self):
        text = to_uwsc([(HIDE, {"op": "app.action", "target": {"type": "MenuItem", "name": "ファイル(F)"},
                                "action": "invoke"})])
        self.assertIn('CLKITEM(id, "ファイル(F)", CLK_MENU)', text)

    def test_quotes_and_blank_editor(self):
        w = Window(4, 'say "hi"', "#32770", 1)
        self.assertIn('GETID("say <#DBL>hi<#DBL>"', to_uwsc([(w, {"op": "app.click_at", "x": 1, "y": 2})]))
        self.assertTrue(is_blank_editor("// puwsc: 1行に1命令。// はコメント。\nPUWSC(1)\n\n"))
        self.assertTrue(is_blank_editor(""))
        self.assertFalse(is_blank_editor("PUWSC(1)\nSLEEP(1)"))
        self.assertFalse(is_blank_editor("x = 1"))

    def test_puwsc_commands_in_uwsc_get_a_hint(self):
        _, report = analyze_source('WINDOW("a", class_name="b")\nACTION(action="invoke", type="Button", id="1")\n', ".")
        self.assertIn("PUWSC(1)", format_report(report))


if __name__ == "__main__":
    unittest.main()


class RunsInInterpreter(unittest.TestCase):
    def test_waits_for_the_window_that_has_the_button(self):
        from puwsc.uwsc.parser import parse
        from puwsc.uwsc.runtime import Interpreter
        from test_uwsc_engine import FakeHost

        class Host(FakeHost):
            checks = 0

            def chkbtn(self, wid, name, num):
                self.checks += 1
                self.calls.append(("chkbtn", name))
                return -1 if self.checks < 3 else 0   # the printing dialog first, then the save prompt

        dialog = Window(5, "秀丸エディタ", "#32770", 10)
        items = [(dialog, {"op": "app.action", "target": {"type": "Button", "id": "7"}, "action": "invoke",
                           "_rec": {"x": 1, "y": 2, "label": "いいえ(&N)"}})]
        host = Host()
        Interpreter(parse(to_uwsc(items)), host, log=lambda m: None).run()
        self.assertEqual([c for c in host.calls if c[0] == "chkbtn"], [("chkbtn", "いいえ(N)")] * 3)
        self.assertEqual(host.calls[-1][0], "clkitem")
        self.assertEqual(host.calls[-1][2], "いいえ(N)")


class TypedText(unittest.TestCase):
    SAVE = Window(4, "印刷結果を名前を付けて保存", "#32770", 10)

    def test_sendstr_before_the_click_once_per_text(self):
        path = r'C:\Users\me\Desktop\a "b".pdf'
        items = [(self.SAVE, {"op": "app.click_at", "x": 400, "y": 600, "space": "window",
                              "_rec": {"x": 400, "y": 600, "typed": (1, path)}}),
                 (self.SAVE, {"op": "app.action", "target": {"type": "Button", "id": "1"}, "action": "invoke",
                              "_rec": {"x": 500, "y": 650, "label": "保存(&S)", "typed": (1, path)}})]
        text = to_uwsc(items)
        line = 'SENDSTR(id, "C:\\Users\\me\\Desktop\\a <#DBL>b<#DBL>.pdf", 1, TRUE)'
        self.assertEqual(text.count(line), 1)
        self.assertLess(text.index(line), text.index('CLKITEM(id, "保存(S)", CLK_BTN)'))


class PopupMenuByName(unittest.TestCase):
    def items(self):
        return [(HIDE, {"op": "app.action", "target": {"type": "MenuItem", "name": "ファイル(F)"}, "action": "invoke"}),
                (HIDE, {"op": "app.menu", "path_labels": ["印刷(&P)..."], "_popup": True})]

    def test_menu_header_then_item_by_name(self):
        text = to_uwsc(self.items())
        self.assertIn('CLKITEM(id, "ファイル(F)", CLK_MENU)', text)
        self.assertIn('CLKITEM(id, "印刷(P)...", CLK_MENU)', text)
        self.assertNotIn("BTN(", text)
        self.assertLess(text.index("ファイル(F)"), text.index("印刷(P)"))

    def test_puws_output_drops_private_keys(self):
        steps = encode_actions(self.items())
        self.assertTrue(all(not k.startswith("_") for step in steps for k in step))
