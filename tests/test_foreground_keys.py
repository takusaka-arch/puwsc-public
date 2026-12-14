from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from puwsc.core import PlanError, Stopped, validate
from puwsc.inputops import ForegroundDenied, send_owned_foreground_key
from puwsc.script import parse_script
from puwsc.uws import convert


class OwnedForeground(unittest.TestCase):
    def test_legacy_navigation_and_native_command(self):
        steps = validate(convert(br"""win = EXEC("C:\fixture.exe")
CLKITEM(GETID("Options", "#32770"), "Open", CLK_BTN)
KBD(VK_TAB, CLICK, 100)
KBD(VK_DOWN, CLICK, 100)
KBD(VK_ENTER, CLICK, 100)
"""))
        self.assertEqual([s["keys"] for s in steps[-3:]], ["TAB", "DOWN", "ENTER"])
        self.assertTrue(all(s["op"] == "app.foreground_keys" for s in steps[-3:]))
        self.assertEqual(validate(parse_script('FOREGROUND_KEYS("Tab")'))[0]["op"],
                         "app.foreground_keys")
        for src in ('KBD(VK_TAB, CLICK)', 'EXEC("fixture.exe")\nKBD(VK_0, CLICK)'):
            with self.assertRaises(PlanError):
                validate(convert(src.encode()))

    def test_send_only_to_verified_foreground_and_never_to_password(self):
        proc = Mock(pid=42)
        proc.poll.return_value = None
        win = Mock()
        win.GetForegroundWindow.return_value = 101
        win.GetWindowText.return_value = ""  # required to work even with no title
        window_pid = Mock(return_value=42)
        field = SimpleNamespace(CurrentProcessId=42, CurrentIsPassword=False)
        focus = Mock(return_value=field)
        send = Mock()
        cancel = Event()
        step = {"keys": "Tab", "delay_ms": 0}
        def run():
            send_owned_foreground_key(proc, win, window_pid, focus, send, cancel, step)
        run()
        send.assert_called_once_with("{TAB}", pause=0.03, vk_packet=False)

        send.reset_mock()
        window_pid.return_value = 99
        with self.assertRaises(ForegroundDenied):
            run()
        window_pid.return_value = 42
        win.GetForegroundWindow.side_effect = [101, 202]
        with self.assertRaises(ForegroundDenied):
            run()
        win.GetForegroundWindow.side_effect = None
        win.GetWindowText.return_value = "パスワードチェック"
        with self.assertRaises(ForegroundDenied):
            run()
        win.GetWindowText.return_value = ""
        field.CurrentIsPassword = True
        with self.assertRaises(ForegroundDenied):
            run()
        cancel.set()
        with self.assertRaises(Stopped):
            run()
        send.assert_not_called()
