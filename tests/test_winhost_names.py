"""CLKITEM name matching (Windows only: winhost needs pywin32)."""
import sys
import unittest


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Names(unittest.TestCase):
    def test_access_keys_and_ellipsis(self):
        from puwsc.uwsc.winhost import _loose_matches, _name_matches
        label = "プリンタの設定(&E)..."
        self.assertTrue(_name_matches(label, "プリンタの設定(&E)...", False))   # as recorded
        self.assertTrue(_name_matches(label, "プリンタの設定(E)...", False))    # as UWSC scripts write it
        self.assertTrue(_loose_matches(label, "プリンタの設定"))
        self.assertTrue(_name_matches("いいえ(&N)", "いいえ(N)", False))
        self.assertTrue(_name_matches("A && B", "A & B", False))
        self.assertFalse(_name_matches("いいえ(&N)", "はい(Y)", False))

    def test_access_key_of_a_menu_item(self):
        from puwsc.uwsc.winhost import _mnemonic
        self.assertEqual(_mnemonic("印刷(P)..."), "P")
        self.assertEqual(_mnemonic("印刷(&p)..."), "P")
        self.assertEqual(_mnemonic("&Print"), "P")
        self.assertEqual(_mnemonic("印刷"), "")


    def test_popup_mnemonic_checks_actual_foreground_before_dispatch(self):
        from unittest import mock
        from puwsc.uwsc import winhost
        from puwsc.uwsc.values import UwscRuntimeError
        host = winhost.WindowsHost()
        hwnd, popup, other = 100, 200, 300
        api = mock.Mock()
        api.count.return_value = 1
        api.raw_text.return_value = ""
        api.describe.return_value = ""
        with (mock.patch.object(host, "_menu_api", return_value=api),
              mock.patch.object(host, "_open_popups", return_value=[popup]),
              mock.patch("puwsc.native_menu.popup_menu_of", return_value=500),
              mock.patch.object(winhost.win32gui, "IsWindowVisible", return_value=True) as visible,
              mock.patch.object(winhost.win32process, "GetWindowThreadProcessId", return_value=(2, 3)),
              mock.patch.object(winhost.win32gui, "GetForegroundWindow", return_value=hwnd) as fg,
              mock.patch.object(winhost, "_send_inputs") as send):
            self.assertTrue(host._click_in_open_popup(hwnd, "印刷(P)...", False, by_key=True))
            self.assertEqual(send.call_args.args[0].u.ki.wVk, ord("P"))
            send.reset_mock()

            # Even another window in the same process/thread is not this target.
            fg.return_value = other
            with self.assertRaisesRegex(UwscRuntimeError, "キーは送信していません"):
                host._click_in_open_popup(hwnd, "印刷(P)...", False, by_key=True)
            send.assert_not_called()

            fg.return_value = hwnd
            visible.return_value = False
            with self.assertRaises(UwscRuntimeError):
                host._click_in_open_popup(hwnd, "印刷(P)...", False, by_key=True)
            send.assert_not_called()


    def test_recorded_key_only_stops_if_access_key_is_no_longer_exposed(self):
        from unittest import mock
        from puwsc.uwsc import winhost
        from puwsc.uwsc.values import UwscRuntimeError
        host = winhost.WindowsHost()
        desk = mock.Mock()
        with (mock.patch.object(host, "_open_popups", return_value=[200]),
              mock.patch.object(host, "_require_popup_foreground") as guard,
              mock.patch("puwsc.semantic.SemanticDesktop", return_value=desk),
              mock.patch.object(winhost, "_send_inputs") as send):
            desk.popup_access_key.return_value = ""
            with self.assertRaisesRegex(UwscRuntimeError, "キーは送信していません"):
                host.menu_key(100, "S")
            send.assert_not_called()
            guard.reset_mock()
            desk.popup_access_key.return_value = "S"
            self.assertTrue(host.menu_key(100, "S"))
            desk.popup_access_key.assert_called_with(100, 200, key="S")
            self.assertEqual(guard.call_count, 2)
            self.assertEqual(send.call_args.args[0].u.ki.wVk, ord("S"))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class MissingOrigin(unittest.TestCase):
    def test_no_click_on_the_screen_after_mouseorg_of_a_missing_window(self):
        from unittest import mock
        from puwsc.uwsc import winhost
        host = winhost.WindowsHost()
        warnings = []
        host.warn = warnings.append
        with mock.patch.object(winhost.win32api, "SetCursorPos") as move, \
                mock.patch.object(winhost, "_send_inputs") as send:
            host.mouseorg(-1, 0)
            host.btn(winhost.C["LEFT"], winhost.C["CLICK"], 511, 117, 0)
            host.mmv(10, 10, 0)
            move.assert_not_called()
            send.assert_not_called()
            host.mouseorg(0, 0)
            host.btn(winhost.C["LEFT"], winhost.C["CLICK"], 1, 1, 0)
            move.assert_called_once_with((1, 1))
        self.assertEqual(len(warnings), 3)
        self.assertIn("MOUSEORG", warnings[0])


if __name__ == "__main__":
    unittest.main()
