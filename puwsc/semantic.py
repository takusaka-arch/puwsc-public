"""Resolve and replay UI Automation controls. No mouse or keyboard injection."""
from contextlib import contextmanager
import re
import sys

from .inputops import ForegroundDenied, activate_window
from .dpi import physical_pixels

KINDS = {
    "Button": ("invoke", "legacy"),
    "MenuItem": ("expand", "invoke", "legacy"),
    "CheckBox": ("toggle",),
    "RadioButton": ("select",),
}
PATTERNS = {
    "invoke": ("Invoke", "Invoke"),
    "expand": ("ExpandCollapse", "Expand"),
    "toggle": ("Toggle", "Toggle"),
    "select": ("SelectionItem", "Select"),
    "legacy": ("LegacyIAccessible", "DoDefaultAction"),
}


@contextmanager
def windows_com():
    if "pythoncom" not in sys.modules and "comtypes" not in sys.modules:
        sys.coinit_flags = 0
    import pywinauto  # Sets the COM model before loading comtypes.
    import comtypes
    comtypes.CoInitializeEx(0)
    try:
        with physical_pixels():
            yield
    finally:
        comtypes.CoUninitialize()


def selector_options(info):
    kind = info.control_type
    aid = info.automation_id

    def valid(value):
        # Do not generate strings which the JSON compiler will interpolate.
        return bool(value and value.strip() and "${" not in value and len(value) <= 256)

    if valid(aid):
        yield {"type": kind, "id": aid}
    name = info.name
    if valid(name):
        if valid(aid):
            yield {"type": kind, "id": aid, "name": name}
        yield {"type": kind, "name": name}


def matches(info, target, pid):
    return (info.process_id == pid and info.control_type == target["type"]
            and ("id" not in target or info.automation_id == target["id"])
            and ("name" not in target or info.name == target["name"]))


def menu_access_key(value):
    """Accept a single exposed alphanumeric mnemonic, never an accelerator chord."""
    match = re.fullmatch(r"(?:Alt\s*\+\s*)?([A-Za-z0-9])", (value or "").strip(), re.I)
    return match[1].upper() if match else ""


def unique_menu_key(items, *, point=None, key=None):
    """Resolve one enabled item; a shared mnemonic is not a safe action."""
    if point is not None:
        x, y = point
        hits = [entry for entry in items if entry[1][0] <= x < entry[1][2] and entry[1][1] <= y < entry[1][3]]
        if len(hits) != 1 or not hits[0][0]:
            return ""
        key = hits[0][0]
    return key if key and sum(entry[0] == key for entry in items) == 1 else ""


class SemanticDesktop:
    def __init__(self):
        import win32gui
        import win32process
        from pywinauto import Desktop
        from pywinauto.uia_defines import IUIA, get_elem_interface, NoPatternInterfaceError
        from pywinauto.uia_element_info import UIAElementInfo
        from pywinauto.controls.uiawrapper import UIAWrapper
        self.w, self.proc = win32gui, win32process
        self.desktop = Desktop(backend="uia")
        self.uia = IUIA().iuia
        self.element, self.wrapper = UIAElementInfo, UIAWrapper
        self.get_iface, self.no_pattern = get_elem_interface, NoPatternInterfaceError

    def thread_process(self, hwnd):
        return self.proc.GetWindowThreadProcessId(hwnd)

    def related(self, selected, other):
        """Top level popup only, never another document or dialog."""
        if not other or other == selected:
            return False
        w = self.w
        if w.GetForegroundWindow() not in (selected, other):
            return False
        tid, pid = self.thread_process(selected)
        otid, opid = self.thread_process(other)
        if pid != opid:
            return False
        cls = w.GetClassName(other)
        # Native menus need not have a GW_OWNER. Require the active GUI thread.
        if cls == "#32768":
            return tid == otid and w.GetForegroundWindow() == selected
        # Some WinForms dropdowns use an internal owner. They are still
        # scoped to the selected foreground GUI thread and expose a Menu.
        return (w.GetAncestor(other, 3) == selected or
                (tid == otid and w.GetForegroundWindow() == selected)) and self.element(other).control_type == "Menu"

    def menu_roots(self, selected, pid):
        for w in self.desktop.windows(process=pid, visible_only=True):
            if w.handle and self.related(selected, w.handle):
                yield w.element_info

    def candidates(self, selected, target, popup):
        pid = self.thread_process(selected)[1]
        roots = self.menu_roots(selected, pid) if popup else (self.element(selected),)
        result = []
        for root in roots:
            for info in root.descendants(control_type=target["type"]):
                if info.visible and matches(info, target, pid):
                    if not any(self.uia.CompareElements(info.element, i.element) for i in result):
                        result.append(info)
                    if len(result) > 1:
                        return result
        return result

    def interface(self, info, action):
        try:
            iface = self.get_iface(info.element, PATTERNS[action][0])
            if action == "expand" and iface.CurrentExpandCollapseState == 3:
                return None
            if action == "legacy" and not iface.CurrentDefaultAction:
                return None
            return iface
        except self.no_pattern:
            return None

    def hit(self, hwnd, hit, point):
        pid = self.thread_process(hwnd)[1]
        top = self.w.GetAncestor(hit, 2)
        outside = top != hwnd
        if outside and self.w.GetClassName(top) == "#32768" and self.related(hwnd, top):
            from .native_menu import MenuAPI, popup_path
            try:
                path = popup_path(MenuAPI(), hwnd, point)
            except (OSError, RuntimeError):
                path = None  # Try UI Automation for unsupported menu variants.
            if path:
                return {"op": "app.menu", "path_labels": path}
        from ctypes.wintypes import POINT
        info = self.element(self.uia.ElementFromPoint(POINT(*point)))
        kind = None
        for _ in range(7):
            if info is None or info.process_id != pid:
                kind = None
                break
            kind = info.control_type
            if kind in KINDS:
                break
            if kind not in ("Text", "Image"):
                break
            info = info.parent
        else:
            return None
        modes = (False, True) if kind == "MenuItem" else (False,)
        if kind in KINDS and (not outside or kind == "MenuItem"):
            step = self.step_for(hwnd, info, modes)
            if step is not None:
                return step
        # Older menu providers report the popup container at the click
        # rather than its item. Resolve from UIA item bounds *only* at
        # record time. Never accept a click on a different application's UI.
        if kind == "Menu" or outside:
            x, y = point
            roots = [self.element(hwnd), *self.menu_roots(hwnd, pid)]
            items = []
            for root in roots:
                for item in root.descendants(control_type="MenuItem"):
                    if item.process_id != pid or not item.visible:
                        continue
                    r = item.rectangle
                    if r.left <= x < r.right and r.top <= y < r.bottom and item not in items:
                        items.append(item)
            if len(items) == 1:
                return self.step_for(hwnd, items[0], (False, True))
        return None

    def popup_access_key(self, hwnd, popup, *, point=None, key=None):
        if (not popup or popup == hwnd or self.w.GetClassName(popup) != "#32768"
                or not self.w.IsWindowVisible(popup) or not self.related(hwnd, popup)):
            return ""
        pid = self.thread_process(hwnd)[1]
        items = self.element(popup).descendants(control_type="MenuItem")
        if not 1 <= len(items) <= 200:
            return ""
        visible = []
        for item in items:
            if item.process_id != pid or not item.visible or not self.wrapper(item).is_enabled():
                continue
            r = item.rectangle
            visible.append((menu_access_key(item.element.CurrentAccessKey), (r.left, r.top, r.right, r.bottom)))
        return unique_menu_key(visible, point=point, key=key)

    def step_for(self, hwnd, info, modes):
        if not self.wrapper(info).is_enabled():
            return None
        kind = info.control_type
        action = next((a for a in KINDS[kind] if self.interface(info, a) is not None), None)
        if not action:
            return None
        for popup in modes:
            for target in selector_options(info):
                found = self.candidates(hwnd, target, popup)
                if len(found) == 1 and self.uia.CompareElements(found[0].element, info.element):
                    step = {"op": "app.action", "target": target, "action": action}
                    if popup:
                        step["popup"] = True
                    return step
        return None

    def replay(self, window, step, timeout, cancel):
        import time
        from .core import Stopped
        hwnd = window.handle
        if cancel.is_set():
            raise Stopped()
        # UIA actions on ordinary controls address the element directly.
        # Moving Windows focus is not needed and may be denied when the
        # recording crosses application processes.
        foreground_denied = False
        if step["target"]["type"] == "MenuItem" and not step.get("popup"):
            # Some menu providers prefer being active, but the semantic
            # pattern still names one control if Windows denies activation.
            try:
                activate_window(window, self.w)
            except ForegroundDenied:
                foreground_denied = True
        deadline = time.monotonic() + timeout
        while not cancel.is_set():
            found = self.candidates(hwnd, step["target"], step.get("popup", False))
            if len(found) > 1:
                raise RuntimeError("対象の部品が複数あります。操作しませんでした。")
            if found and self.wrapper(found[0]).is_enabled():
                action = step["action"]
                iface = self.interface(found[0], action)
                if iface is None:
                    raise RuntimeError("部品が録画時と同じ操作に対応していません。")
                if cancel.is_set():
                    break
                if action != "expand" or iface.CurrentExpandCollapseState != 1:
                    try:
                        getattr(iface, PATTERNS[action][1])()
                    except Exception as exc:
                        # Do not retry a command that might have run before
                        # the accessibility provider returned an error.
                        if foreground_denied:
                            raise RuntimeError("対象を前面にできず、メニューの直接操作も失敗しました。"
                                               "対象アプリでメニュー項目を確認してください。") from exc
                        raise
                return
            if time.monotonic() >= deadline:
                if foreground_denied:
                    raise TimeoutError("対象を前面にできず、指定メニューも見つかりませんでした。"
                                       "対象アプリでメニュー項目を確認してください。")
                raise TimeoutError("録画した部品が見つからないか、使用できません。")
            cancel.wait(.1)
        raise Stopped()
