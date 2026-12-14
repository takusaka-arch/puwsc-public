"""Handle-based native window state operations, with explicit target matching."""
import time

from .core import Stopped
from .inputops import match_window


def resolve(target, pid, gui, process, cancel, *, timeout=5, missing_ok=False):
    title, cls = target
    deadline = time.monotonic() + (0 if missing_ok else timeout)
    while not cancel.is_set():
        found = []
        def collect(hwnd, _):
            if pid is not None and process.GetWindowThreadProcessId(hwnd)[1] != pid:
                return
            name = gui.GetWindowText(hwnd)
            if name:
                found.append((hwnd, name, gui.GetClassName(hwnd)))
        gui.EnumWindows(collect, None)
        hwnd = match_window(found, title, cls or "", partial=bool(cls))
        if hwnd:
            identity = next(row for row in found if row[0] == hwnd)
            tidpid = process.GetWindowThreadProcessId(hwnd)
            def verify():
                if cancel.is_set():
                    raise Stopped()
                if (not gui.IsWindow(hwnd) or gui.GetAncestor(hwnd, 2) != hwnd
                        or process.GetWindowThreadProcessId(hwnd) != tidpid
                        or (pid is not None and tidpid[1] != pid)
                        or (hwnd, gui.GetWindowText(hwnd), gui.GetClassName(hwnd)) != identity):
                    raise RuntimeError("特定したウィンドウが変化しました。操作は行っていません。")
            verify()
            return hwnd, tidpid[1], verify
        if time.monotonic() >= deadline:
            if missing_ok:
                return None
            raise TimeoutError("指定のウィンドウが見つかりませんでした。")
        cancel.wait(.1)
    raise Stopped()


def status(gui, hwnd, pid, mode):
    if mode in {"st_title", "st_class", "st_icon", "st_visible"}:
        method = {"st_title": "GetWindowText", "st_class": "GetClassName",
                  "st_icon": "IsIconic", "st_visible": "IsWindowVisible"}[mode]
        value = getattr(gui, method)(hwnd)
        return bool(value) if mode in {"st_icon", "st_visible"} else value
    if mode == "st_maximized":
        return gui.GetWindowPlacement(hwnd)[1] == 3  # SW_SHOWMAXIMIZED
    if mode == "st_process":
        return pid
    if mode == "st_active":
        return gui.GetForegroundWindow() == hwnd
    if mode == "st_isid":
        return True
    if mode in {"st_x", "st_y", "st_width", "st_height"}:
        l, t, r, b = gui.GetWindowRect(hwnd)
        return {"st_x": l, "st_y": t, "st_width": r-l, "st_height": b-t}[mode]
    if mode in {"st_clx", "st_cly"}:
        x, y = gui.ClientToScreen(hwnd, (0, 0))
        return x if mode == "st_clx" else y
    if mode in {"st_clwidth", "st_clheight"}:
        l, t, r, b = gui.GetClientRect(hwnd)
        return r-l if mode == "st_clwidth" else b-t
    raise ValueError("未対応のSTATUS項目です。")


def change(gui, const, hwnd, action, verify, cancel):
    if action == "close":
        verify()
        gui.PostMessage(hwnd, const.WM_CLOSE, 0, 0)
        return  # The target may open a save confirmation; do not dismiss it.
    if action in {"topmost", "notopmost", "topnoactv"}:
        insert = {"topmost": const.HWND_TOPMOST, "notopmost": const.HWND_NOTOPMOST,
                  "topnoactv": const.HWND_TOP}[action]
        verify()
        gui.SetWindowPos(hwnd, insert, 0, 0, 0, 0,
                         const.SWP_NOMOVE | const.SWP_NOSIZE | const.SWP_NOACTIVATE | const.SWP_ASYNCWINDOWPOS)
        return
    if action == "activate":
        if gui.IsIconic(hwnd):
            change(gui, const, hwnd, "normal", verify, cancel)
        verify()
        if gui.GetForegroundWindow() != hwnd:
            try:
                gui.SetForegroundWindow(hwnd)
            except Exception as exc:
                raise RuntimeError("対象ウィンドウを前面にできませんでした。") from exc
        if gui.GetForegroundWindow() != hwnd:
            raise RuntimeError("対象ウィンドウを前面にできませんでした。")
        return
    from ctypes import WinDLL, wintypes
    show = WinDLL("user32", use_last_error=True).ShowWindowAsync
    show.argtypes = [wintypes.HWND, wintypes.INT]
    show.restype = wintypes.BOOL
    code = {"min": const.SW_SHOWMINNOACTIVE, "max": const.SW_SHOWMAXIMIZED,
            "normal": const.SW_SHOWNORMAL, "show": const.SW_SHOWNA, "hide": const.SW_HIDE}[action]
    def reached():
        if action == "hide":
            return not gui.IsWindowVisible(hwnd)
        if not gui.IsWindowVisible(hwnd):
            return False
        if action == "min":
            return bool(gui.IsIconic(hwnd))
        if action == "max":
            return gui.GetWindowPlacement(hwnd)[1] == const.SW_SHOWMAXIMIZED
        if action == "normal":
            return not gui.IsIconic(hwnd) and gui.GetWindowPlacement(hwnd)[1] != const.SW_SHOWMAXIMIZED
        return True
    verify()
    if reached():
        return
    if not show(hwnd, code):
        raise RuntimeError("ウィンドウに状態の変更を要求できませんでした。")
    deadline = time.monotonic() + 2
    while True:
        verify()
        if reached():
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("ウィンドウが指定の状態に変わりませんでした。")
        cancel.wait(.05)


def check_button(root, label, index, cancel):
    matches = []
    for kind in ("Button", "CheckBox", "RadioButton"):
        for el in root.descendants(control_type=kind, title=label):
            if cancel.is_set():
                raise Stopped()
            if el.is_visible() and el.window_text() == label:
                matches.append(el)
    if index:
        def pos(el):
            r = el.rectangle()
            return r.top, r.left
        points = [(pos(el), el) for el in matches]
        if len({point for point, _ in points}) != len(points):
            raise RuntimeError("同じ位置に同名のボタンがあり、番号で特定できません。")
        matches = [el for _, el in sorted(points, key=lambda item: item[0])][index-1:index]
    elif len(matches) > 1:
        raise RuntimeError("同名のボタンが複数あります。番号で対象を指定してください。")
    if not matches or not matches[0].is_enabled():
        return -1
    el = matches[0]
    kind = el.element_info.control_type
    if kind == "CheckBox":
        return int(el.get_toggle_state())
    if kind == "RadioButton":
        return int(el.is_selected())
    return 0
