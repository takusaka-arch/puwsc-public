"""Coordinate-free list iteration and bounded condition waits."""
from time import monotonic
from .core import Stopped


def for_items(fetch, confirm, cancel, timeout):
    deadline = monotonic() + timeout
    def check():
        if cancel.is_set():
            raise Stopped()
        if monotonic() >= deadline:
            raise TimeoutError("一覧操作が制限時間を超えました。")
    def snapshot():
        check()
        pairs = fetch()
        if len(pairs) > 100:
            raise ValueError("一覧の項目が100件を超えています。")
        names = [text for text, item in pairs]
        if not names or any(not text.strip() for text in names) or len(set(names)) != len(names):
            raise ValueError("一覧が空か、項目名が空または重複しています。操作しませんでした。")
        return dict(pairs)
    names = list(snapshot())
    done = set()
    for name in names:
        items = snapshot()
        if name not in items or set(items) - set(names) or (set(names) - set(items)) - done:
            raise RuntimeError("処理中に一覧が変わりました。以降の操作を停止しました。")
        items[name].select()
        check()
        if not items[name].is_selected():
            raise RuntimeError("選択を確認できませんでした。")
        confirm(max(0.01, deadline - monotonic()))
        done.add(name)


def wait_value(read, expected, interval, timeout, cancel):
    deadline = monotonic() + timeout
    while not cancel.is_set():
        if read() == expected:
            return
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("完了表示を制限時間内に確認できませんでした。")
        if cancel.wait(min(interval, remaining)):
            break
    raise Stopped()


def focused_hwnd(tid, root):
    import ctypes as c
    from ctypes import wintypes as w

    class GuiThreadInfo(c.Structure):
        _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD),
                    ("active", w.HWND), ("focus", w.HWND), ("capture", w.HWND),
                    ("menu_owner", w.HWND), ("move_size", w.HWND), ("caret", w.HWND),
                    ("caret_rect", w.RECT)]

    info = GuiThreadInfo()
    info.cbSize = c.sizeof(info)
    api = c.WinDLL("user32", use_last_error=True).GetGUIThreadInfo
    api.argtypes = [w.DWORD, c.POINTER(GuiThreadInfo)]
    api.restype = w.BOOL
    if api(tid, c.byref(info)) and info.active == root:
        return info.focus
    return None
