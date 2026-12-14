"""An explicit, temporary recorder for clicks on the Windows apps the user operates."""
import ctypes as c
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import PureWindowsPath
from queue import Empty, Full, Queue
import os
from threading import Event, Thread
from types import SimpleNamespace
from time import monotonic

from .semantic import SemanticDesktop, windows_com
from .native_menu import MenuAPI, label as menu_label, popup_item_at, popup_path

MAX_CLICKS = 200
MAX_SECONDS = 600
AUTH_WORDS = ("ログイン", "ログオン", "サインイン", "login", "logon", "sign in", "認証情報", "資格情報", "windows security", "windows セキュリティ", "user account control", "ユーザー アカウント制御")


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    cls: str
    pid: int

    def plan(self, steps):
        return [{"op": "app.window", "title": self.title, "class_name": self.cls,
                 "scope": "desktop", "backend": "uia"}, *steps]


def choices():
    import win32gui as w
    import win32process as p
    rows = []
    def collect(hwnd, _):
        if not w.IsWindowVisible(hwnd):
            return True
        tid, pid = p.GetWindowThreadProcessId(hwnd)
        if pid == os.getpid():
            return True
        title = w.GetWindowText(hwnd)
        if (title.strip() and len(title) <= 250 and "${" not in title
                and not any(word in title.casefold() for word in AUTH_WORDS)):
            rows.append(Window(hwnd, title, w.GetClassName(hwnd), pid))
        return True
    w.EnumWindows(collect, None)
    return sorted(rows, key=lambda row: (row.title.casefold(), row.handle))


def eligible_title(title):
    return (title.strip() and len(title) <= 250 and "${" not in title
            and not any(word in title.casefold() for word in AUTH_WORDS))


def window_for(desk, hit, foreground):
    """Find the named root of an actual clicked HWND, not a guessed window title."""
    w = desk.w
    top = w.GetAncestor(hit, 2) if hit else 0
    if not top:
        return None
    tid, pid = desk.thread_process(top)
    if not pid or pid == os.getpid():
        return None
    title = w.GetWindowText(top)
    if title.strip():
        if not eligible_title(title) or not w.IsWindowVisible(top):
            return None
        return Window(top, title, w.GetClassName(top), pid)
    owner = w.GetAncestor(top, 3)
    # A menu may be a separate unnamed HWND: use its verified owner.
    # Unowned native menus can only belong to the foreground GUI thread.
    if owner == top:
        if not foreground or foreground == top or desk.thread_process(foreground) != (tid, pid):
            return None
        owner = foreground
    if not owner or desk.thread_process(owner)[1] != pid or not w.IsWindowVisible(owner):
        return None
    title = w.GetWindowText(owner)
    if not eligible_title(title):
        return None
    return Window(owner, title, w.GetClassName(owner), pid)


class _GuiThreadInfo(c.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND),
                ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND),
                ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]


def _field_kind(cls):
    u = cls.upper()
    if "COMBO" in u:
        return "combo"
    if "EDIT" in u or "TEXTBOX" in u or u == "TMEMO":
        return "edit"
    return ""


def _control_text(user, hwnd):
    """WM_GETTEXT: GetWindowText does not read an edit box of another process."""
    length = c.c_size_t()
    if not user.SendMessageTimeoutW(wt.HWND(hwnd), 0x000E, c.c_size_t(0), c.c_ssize_t(0), 0x0002, 200,
                                    c.byref(length)):
        return ""
    if not length.value or length.value > 4096:
        return ""
    buf = c.create_unicode_buffer(length.value + 1)
    done = c.c_size_t()
    if not user.SendMessageTimeoutW(wt.HWND(hwnd), 0x000D, c.c_size_t(length.value + 1),
                                    c.cast(buf, c.c_void_p), 0x0002, 200, c.byref(done)):
        return ""
    return buf.value


def typed_field(w, user, host, hit, thread_process):
    """(number, text) of the input box that had the keyboard focus when the click came.

    Keys are not recorded, but what was typed is still in the box at the next
    click (ファイル名 → 保存). The number counts visible edit/combo controls
    the way SENDSTR does. Password boxes are never read.
    """
    info = _GuiThreadInfo(cbSize=c.sizeof(_GuiThreadInfo))
    if not user.GetGUIThreadInfo(thread_process(host)[0], c.byref(info)):
        return None
    focus = info.hwndFocus or 0
    if not focus or focus == hit or not w.IsChild(host, focus):
        return None
    cls = w.GetClassName(focus)
    if not _field_kind(cls):
        return None
    if _field_kind(cls) == "edit" and user.GetWindowLongW(focus, -16) & 0x0020:  # ES_PASSWORD
        return None
    if _field_kind(cls) == "edit":
        # Only what the user typed: a box left as the dialog filled it (印刷の余白 "20")
        # comes back the same way when the script runs.
        changed = c.c_size_t()
        if user.SendMessageTimeoutW(wt.HWND(focus), 0x00B8, c.c_size_t(0), c.c_ssize_t(0), 0x0002, 200,
                                    c.byref(changed)) and not changed.value:  # EM_GETMODIFY
            return None
    text = _control_text(user, focus)
    if not text:
        return None
    fields = []
    w.EnumChildWindows(host, lambda h, _: fields.append(h) or True, None)
    fields = [h for h in fields if w.IsWindowVisible(h) and _field_kind(w.GetClassName(h))]
    if focus not in fields:
        return None
    return fields.index(focus) + 1, text


def snapshot(w, user, hit, point, foreground, own_pid, thread_process):
    """Cheap Win32 facts read in the mouse hook at button-down, before the click closes anything.

    UI Automation is queried later and often finds nothing when the click
    closes its dialog or popup (OK, 保存, a menu item, a combo box list).
    """
    top = w.GetAncestor(hit, 2)
    pid = thread_process(hit)[1]
    if not top or not pid or pid == own_pid:
        return None
    host = None
    for cand in (top, w.GetWindow(top, 4), foreground):  # GW_OWNER
        if not cand or not w.IsWindowVisible(cand) or thread_process(cand)[1] != pid:
            continue
        title = w.GetWindowText(cand)
        if eligible_title(title):
            host = Window(cand, title, w.GetClassName(cand), pid)
            break
    if host is None:
        return None
    left, top_y, _, _ = w.GetWindowRect(host.handle)
    snap = {"host": host, "x": point[0] - left, "y": point[1] - top_y,
            "class": w.GetClassName(hit), "popup": top != host.handle}
    if hit != top:
        snap["ctrl_id"] = user.GetDlgCtrlID(hit)
        snap["caption"] = w.GetWindowText(hit)
        snap["style"] = user.GetWindowLongW(hit, -16) & 0xFFFFFFFF
    try:
        typed = typed_field(w, user, host.handle, hit, thread_process)
    except Exception:
        typed = None
    if typed:
        snap["typed"] = typed
    return snap


TASKBAR_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
TASKBAR_APP_CLASSES = {"tasklistbutton", "taskbar.tasklistbutton", "tasklistbuttonautomationpeer",
                       "taskbar.tasklistbuttonautomationpeer", "mstasklistwclass"}
SHELL_EXES = {"explorer.exe", "applicationframehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
              "shellexperiencehost.exe", "runtimebroker.exe", "systemsettings.exe",
              "consent.exe", "taskmgr.exe", "textinputhost.exe"}


def is_taskbar_app_button(desk, shell_pid, point):
    # The taskbar also contains Start, Search, the system tray and the desktop button.
    # Don't attribute launches from these surfaces to a pinned application button.
    info = desk.element(desk.uia.ElementFromPoint(wt.POINT(*point)))
    for _ in range(6):
        if info is None or info.process_id != shell_pid:
            return False
        if info.control_type in ("Button", "ListItem") and (
                info.class_name.casefold() in TASKBAR_APP_CLASSES
                or info.automation_id.casefold().startswith("appid:")):
            return True
        info = info.parent
    return False


def app_launch_path(path):
    p = PureWindowsPath(path)
    parts = {part.casefold() for part in p.parts}
    if (p.is_absolute() and len(p.drive) == 2 and p.drive[1:] == ":"
            and p.suffix.casefold() == ".exe" and p.name.casefold() not in SHELL_EXES
            and not {"systemapps", "windowsapps"} & parts
            and not any(c in path for c in ('"', "${", "<#", "\r", "\n"))):
        return str(p)
    return ""


def fresh_taskbar_window(desk, existing):
    import win32api
    w = desk.w
    hwnd = w.GetForegroundWindow()
    if not hwnd or not w.IsWindowVisible(hwnd):
        return None
    _, pid = desk.thread_process(hwnd)
    if not pid or pid in existing or pid == os.getpid():
        return None
    title = w.GetWindowText(hwnd)
    cls = w.GetClassName(hwnd)
    if cls in TASKBAR_CLASSES or not eligible_title(title):
        return None
    proc = win32api.OpenProcess(0x1000, False, pid)
    try:
        path = app_launch_path(desk.proc.GetModuleFileNameEx(proc, 0))
    finally:
        proc.Close()
    if not path or hwnd != w.GetForegroundWindow():
        return None
    return Window(hwnd, title, cls, pid), {"op": "app.start", "path": path}


def fallback_action(snap):
    """An action from the button-down snapshot when UI Automation could not name the target.

    Push buttons in dialogs keep their control ID and caption; everything else
    (menus, combo box lists, file dialogs, title bar buttons) becomes a click
    at the same place relative to the window.
    """
    if not snap:
        return None, None
    rec = {"x": snap["x"], "y": snap["y"]}
    if snap.get("typed"):
        rec["typed"] = snap["typed"]
    cid = snap.get("ctrl_id") or 0
    if (snap["class"].casefold() == "button" and not snap["popup"] and 0 < cid < 0x10000
            and snap.get("style", 0) & 0xF in (0, 1)):  # BS_PUSHBUTTON / BS_DEFPUSHBUTTON
        rec["label"] = snap.get("caption", "")
        return snap["host"], {"op": "app.action", "target": {"type": "Button", "id": str(cid)},
                              "action": "invoke", "_rec": rec}
    rec["coord"] = True
    if snap["class"] == "#32768":
        rec["menu"] = True
    return snap["host"], {"op": "app.click_at", "x": snap["x"], "y": snap["y"], "space": "window", "_rec": rec}


def encode_actions(items):
    steps = []
    previous = None
    for target, action in items:
        action = {k: v for k, v in action.items() if not k.startswith("_")}
        if action["op"] == "app.start":
            steps.append(action)
            previous = None
            continue
        if target != previous:
            steps.extend(target.plan([action]))
        else:
            prior = steps[-1]
            # A named native menu command already includes its header;
            # replaying a captured header first would open it unnecessarily.
            if (action["op"] == "app.menu" and prior["op"] == "app.action"
                    and prior["target"].get("type") == "MenuItem"
                    and not prior.get("popup")
                    and menu_label(prior["target"].get("name", "")) == action["path_labels"][0]):
                steps[-1] = action
            else:
                steps.append(action)
        previous = target
    return steps


def pick_under_pointer():
    """Read one semantic action without sending input to the target app."""
    with windows_com():
        desk = SemanticDesktop()
        w = desk.w
        point = w.GetCursorPos()
        hit = w.WindowFromPoint(point)
        target = window_for(desk, hit, w.GetForegroundWindow())
        if not target:
            return None
        action = desk.hit(target.handle, hit, point)
        if action is not None:
            return encode_actions([(target, action)])
    return None


class Recorder:
    def __init__(self):
        self.events = Queue(maxsize=64)
        self.results = Queue()
        self.done = Event()
        self.stopped = Event()
        self.ready = Event()
        self.error = None
        self.detected = 0
        self.estimated = 0
        self.overflow = Event()

    def start(self):
        Thread(target=self._watch, daemon=True).start()

    def finish(self):
        self.stopped.set()

    def _watch(self):
        try:
            with windows_com():
                self._capture()
        except Exception:
            self.error = "録画を開始または継続できませんでした。対象画面と権限を確認してください。"
        finally:
            self.stopped.set()
            self.done.set()

    def _capture(self):
        desk = SemanticDesktop()
        w = desk.w
        hook = Thread(target=self._listen, args=(w, desk.proc), daemon=True)
        hook.start()
        pending = None
        launch = None
        sample = None
        seen = 0
        end = monotonic() + MAX_SECONDS

        def settle_launch(final=False):
            nonlocal launch, sample
            if launch is None:
                return
            existing, deadline = launch
            try:
                current = fresh_taskbar_window(desk, existing)
            except Exception:
                current = None
            if current and current == sample:
                self.results.put(current)
                launch = None
            elif final or monotonic() >= deadline:
                self.results.put(None)
                launch = None
            sample = current if launch else None

        while monotonic() < end and seen < MAX_CLICKS:
            if (self.stopped.is_set() or not hook.is_alive()) and self.events.empty():
                break
            try:
                down, hit, point, foreground, when, native, snap = self.events.get(timeout=.06)
            except Empty:
                settle_launch()
                continue
            if down:
                settle_launch(final=True)
                self.detected += 1
                action = target = None
                if snap and "taskbar_before" in snap:
                    try:
                        if monotonic() - when < .3 and is_taskbar_app_button(desk, snap["shell_pid"], point):
                            action = {"_taskbar_before": snap["taskbar_before"]}
                    except Exception:
                        pass
                    pending = (point, None, action)
                    continue
                if native:
                    target, action = native
                elif monotonic() - when < .3:
                    try:
                        target = window_for(desk, hit, foreground)
                        if target:
                            try:
                                action = desk.hit(target.handle, hit, point)
                            except Exception:
                                action = None
                            named = action and (action.get("path_labels") or action.get("target", {}).get("name"))
                            if not named:
                                popup = w.GetAncestor(hit, 2)
                                key = desk.popup_access_key(target.handle, popup, point=point)
                                if key:
                                    action = {"op": "app.menu_key", "key": key}
                    except Exception:
                        pass  # UI can close before Windows exposes the selector.
                if action is None and snap:
                    target, action = fallback_action(snap)
                    if action is not None and action["op"] == "app.click_at":
                        self.estimated += 1
                elif action is not None and snap and target == snap["host"]:
                    rec = {"x": snap["x"], "y": snap["y"], "label": snap.get("caption", "")}
                    if snap.get("typed"):
                        rec["typed"] = snap["typed"]
                    action = {**action, "_rec": rec}
                pending = (point, target, action)
            elif pending is not None:
                old, target, action = pending
                pending = None
                seen += 1
                short = max(abs(a - b) for a, b in zip(old, point)) <= 4
                if short and action and "_taskbar_before" in action:
                    launch = (action["_taskbar_before"], monotonic() + 3.5)
                else:
                    self.results.put((target, action) if target and action and short else None)
        settle_launch(final=True)
        self.stopped.set()
        hook.join(1.5)

    def _listen(self, w, proc):
        try:
            self._hook(w, proc)
        except Exception:
            self.error = "Windowsのクリック検出を開始できませんでした。"
        finally:
            if not self.stopped.is_set() and not self.error:
                self.error = "クリック検出が途中で終了しました。"

    def _hook(self, w, proc):
        class Mouse(c.Structure):
            _fields_ = [("pt", wt.POINT), ("mouse_data", wt.DWORD), ("flags", wt.DWORD),
                        ("time", wt.DWORD), ("extra_info", c.c_size_t)]
        visitor = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, wt.WPARAM, wt.LPARAM)
        user = c.WinDLL("user32", use_last_error=True)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        user.SetWindowsHookExW.argtypes = (c.c_int, visitor, wt.HINSTANCE, wt.DWORD)
        user.SetWindowsHookExW.restype = wt.HHOOK
        user.CallNextHookEx.argtypes = (wt.HHOOK, c.c_int, wt.WPARAM, wt.LPARAM)
        user.CallNextHookEx.restype = c.c_ssize_t
        user.UnhookWindowsHookEx.argtypes = (wt.HHOOK,)
        kernel.GetModuleHandleW.argtypes = (wt.LPCWSTR,)
        kernel.GetModuleHandleW.restype = wt.HMODULE
        user.PeekMessageW.argtypes = (c.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
        user.SetThreadDpiAwarenessContext.argtypes = (wt.HANDLE,)
        user.SetThreadDpiAwarenessContext.restype = wt.HANDLE
        user.GetDlgCtrlID.argtypes = (wt.HWND,)
        user.GetWindowLongW.argtypes = (wt.HWND, c.c_int)
        user.GetGUIThreadInfo.argtypes = (wt.DWORD, c.c_void_p)
        # The low-level hook reports physical pixels; only this hit-test thread
        # changes its DPI context. No coordinates are kept in the JSON.
        user.SetThreadDpiAwarenessContext(c.c_void_p(-4))
        own_pid = os.getpid()
        native_api = MenuAPI()
        identity = SimpleNamespace(w=w, thread_process=proc.GetWindowThreadProcessId)
        holding = False

        @visitor
        def observe(code, message, ptr):
            nonlocal holding
            try:
                if code == 0 and message in (0x0201, 0x0202) and not self.stopped.is_set():
                    e = c.cast(ptr, c.POINTER(Mouse)).contents
                    point = (e.pt.x, e.pt.y)
                    if message == 0x0201:
                        hit = w.WindowFromPoint(point)
                        holding = bool(hit and proc.GetWindowThreadProcessId(hit)[1] != own_pid)
                        if holding:
                            foreground = w.GetForegroundWindow()
                            when = monotonic()
                            native = None
                            top = w.GetAncestor(hit, 2)
                            if top and w.GetClassName(top) == "#32768":
                                try:
                                    target = window_for(identity, hit, foreground)
                                    if target and target.handle != top:
                                        native_api.use_process(target.pid)
                                        path = popup_path(native_api, target.handle, point)
                                        if path:
                                            native = (target, {"op": "app.menu", "path_labels": path})
                                        else:
                                            # No menu bar HMENU (秀丸): read the item from the open popup.
                                            item = popup_item_at(native_api, top, point)
                                            if item:
                                                native = (target, {"op": "app.menu", "path_labels": [item],
                                                                   "_popup": True})
                                except (OSError, RuntimeError):
                                    pass
                            snap = None
                            if top and w.GetClassName(top) in TASKBAR_CLASSES:
                                snap = {"taskbar_before": frozenset(proc.EnumProcesses()),
                                        "shell_pid": proc.GetWindowThreadProcessId(top)[1]}
                            elif native is None:
                                try:
                                    snap = snapshot(w, user, hit, point, foreground, own_pid,
                                                    proc.GetWindowThreadProcessId)
                                except Exception:
                                    snap = None
                            self.events.put_nowait((True, hit, point, foreground, when, native, snap))
                    elif holding:
                        holding = False
                        self.events.put_nowait((False, 0, point, 0, monotonic(), None, None))
            except Full:
                self.overflow.set()
                self.stopped.set()
            except Exception:
                holding = False
            return user.CallNextHookEx(None, code, message, ptr)

        handle = user.SetWindowsHookExW(14, observe, kernel.GetModuleHandleW(None), 0)
        if not handle:
            self.error = "Windowsがマウス録画の開始を許可しませんでした。"
            return
        self.ready.set()
        try:
            msg = wt.MSG()
            while not self.stopped.is_set():
                if user.PeekMessageW(c.byref(msg), None, 0, 0, 1) and msg.message == 0x12:
                    break
                self.stopped.wait(.008)
        finally:
            user.UnhookWindowsHookEx(handle)
