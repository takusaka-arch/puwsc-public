"""A Win32 menu whose leaf opens a second, owned window."""
from pathlib import Path
import sys
import win32api as a
import win32con as k
import win32gui as g

title, found = sys.argv[1:]
instance = a.GetModuleHandle(None)


def on_command(hwnd, _, wp, lp):
    if a.LOWORD(wp) == 4101 and not lp:
        dlg = g.CreateWindow("STATIC", title + " dialog", k.WS_OVERLAPPEDWINDOW | k.WS_VISIBLE,
                             540, 170, 260, 160, hwnd, None, instance, None)
        if dlg:
            Path(found).write_text("opened", encoding="utf-8")
    return 0


klass = g.WNDCLASS()
klass.hInstance = instance
klass.lpszClassName = "PuwscNativeFixture"
klass.lpfnWndProc = {k.WM_COMMAND: on_command}
g.RegisterClass(klass)
bar, popup = g.CreateMenu(), g.CreatePopupMenu()
g.AppendMenu(popup, k.MF_STRING, 4101, "検索(&F)...\tCtrl+F")
g.AppendMenu(popup, k.MF_STRING, 4102, "検索の強調")
g.AppendMenu(bar, k.MF_POPUP, popup, "検索(&S)")
hwnd = g.CreateWindow(klass.lpszClassName, title, k.WS_OVERLAPPEDWINDOW | k.WS_VISIBLE,
                      80, 140, 370, 220, 0, bar, instance, None)
g.UpdateWindow(hwnd)
g.PumpMessages()
