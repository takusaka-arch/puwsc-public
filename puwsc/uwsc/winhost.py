"""Windows implementation of the UWSC host (compatibility mode).

Works like UWSC itself: desktop-wide window search, Win32 messages to
standard controls, real keyboard/mouse input with SendInput and processes
via CreateProcess / cmd.exe. UI Automation is only a fallback for controls
that are not native Win32 windows.
"""
import ctypes
from ctypes import wintypes
import os
import re
import subprocess
import time

import win32api
import win32con as wc
import win32gui
import win32process

from .constants import CONSTANTS as C
from .host import Host
from .values import EMPTY, UwscRuntimeError, to_int

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
             0x6F, 0x90, 0xA3, 0xA5}


def _send_inputs(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise UwscRuntimeError("キー・マウス入力を送れませんでした（画面ロック中や権限の高いアプリが前面の可能性があります）")


def _key_input(vk, up=False):
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0) | (KEYEVENTF_KEYUP if up else 0)
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


KEY_GAP = 0.03  # seconds between key events, like a person pressing a shortcut


def _type_keys(events, sleep=time.sleep):
    """Send key events one at a time with a short gap.

    All in one SendInput call, Ctrl went up within microseconds of V going
    down; apps that check the modifier state while they handle the key (or
    run their own post-paste processing) then see a different state than
    with a person's key press.
    """
    for i, ev in enumerate(events):
        if i:
            sleep(KEY_GAP)
        _send_inputs(ev)


def _unicode_input(ch, up=False):
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, ord(ch), flags, 0, 0)))


def _mouse_input(flags, data=0):
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _cls(hwnd):
    try:
        return win32gui.GetClassName(hwnd)
    except win32gui.error:
        return ""


def _text(hwnd):
    try:
        n = win32gui.SendMessageTimeout(hwnd, wc.WM_GETTEXTLENGTH, 0, 0, wc.SMTO_ABORTIFHUNG, 2000)[1]
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.SendMessageTimeoutW(wintypes.HWND(hwnd), wc.WM_GETTEXT, n + 1, buf, wc.SMTO_ABORTIFHUNG, 2000, None)
        return buf.value
    except win32gui.error:
        return ""


def _norm(name):
    return name.replace("&&", "\0").replace("&", "").replace("\0", "&")


_ACCEL = re.compile(r"\s*\(&?.\)\s*(?:\.\.\.|…)?\s*$")
_WS = re.compile(r"[\s\u3000]+")


def _name_matches(label, name, short):
    # Both sides drop the access-key "&": "プリンタの設定(&E)..." and "プリンタの設定(E)..." are the same item.
    # A literal "&" written in the name ("A & B") is kept as the first try.
    label = _norm(label)
    for want in dict.fromkeys((name, _norm(name))):
        if want and (label == want or (short and label.startswith(want))):
            return 1
    return 0


def _loose_matches(label, name):
    a = _WS.sub("", _ACCEL.sub("", _norm(label)))
    return bool(a) and any(a == _WS.sub("", _ACCEL.sub("", n)) for n in (name, _norm(name)))


_MNEMONIC = re.compile(r"\(&?([0-9A-Za-z])\)|&([0-9A-Za-z])")


def _mnemonic(name):
    """Access key of a menu item name: "印刷(P)..." / "印刷(&P)..." / "&Print" -> "P"."""
    m = _MNEMONIC.search(name or "")
    return (m.group(1) or m.group(2)).upper() if m else ""


def _kind_of(cls):
    u = cls.upper()
    if "COMBO" in u:
        return "combo"
    if "LISTBOX" in u:
        return "list"
    if "BUTTON" in u or u in ("TBITBTN", "TCHECKBOX", "TRADIOBUTTON", "TSPEEDBUTTON") \
            or u.startswith(("THUNDERRT6COMMANDBUTTON", "THUNDERRT6CHECKBOX", "THUNDERRT6OPTIONBUTTON",
                             "THUNDERCOMMANDBUTTON", "THUNDERCHECKBOX", "THUNDEROPTIONBUTTON")):
        return "button"
    if "EDIT" in u or "TEXTBOX" in u or "RICHEDIT" in u or u == "TMEMO":
        return "edit"
    if "STATIC" in u or u in ("TLABEL", "TSTATICTEXT"):
        return "static"
    if "SYSTABCONTROL32" in u or u == "TTABCONTROL" or u == "TPAGECONTROL":
        return "tab"
    if "SYSLISTVIEW32" in u:
        return "listview"
    if "SYSTREEVIEW32" in u:
        return "treeview"
    if "MSCTLS_STATUSBAR32" in u or u == "TSTATUSBAR":
        return "status"
    if "TOOLBARWINDOW32" in u:
        return "toolbar"
    return "other"


class WindowsHost(Host):
    name = "Windows"
    PROCESS_WINDOW_TIMEOUT = 10
    ACTIVATE_SETTLE = 0.15

    def __init__(self):
        super().__init__()
        self.ids = {}          # id -> hwnd
        self.hwnds = {}        # hwnd -> id
        self.next_id = 1
        self.held_keys = []
        self.held_buttons = []
        self.mouse_origin = (0, 0)
        self.origin_missing = None  # MOUSEORG named a window that does not exist
        self.processes = []

    def finish(self):
        # Never leave a key or mouse button logically pressed after the run.
        for vk in reversed(self.held_keys):
            try:
                _send_inputs(_key_input(vk, up=True))
            except UwscRuntimeError:
                pass
        self.held_keys.clear()

    # ------------------------------------------------------------ ids
    def _id_for(self, hwnd):
        if not hwnd:
            return -1
        if hwnd in self.hwnds:
            return self.hwnds[hwnd]
        wid = self.next_id
        self.next_id += 1
        self.ids[wid] = hwnd
        self.hwnds[hwnd] = wid
        return wid

    def hwnd(self, wid, required=True):
        if wid == 0:
            return win32gui.GetForegroundWindow()
        hwnd = self.ids.get(wid)
        if hwnd and win32gui.IsWindow(hwnd):
            return hwnd
        if required:
            return None
        return hwnd

    def id_convert(self, value, line):
        # IDTOHND(id) returns the handle; HNDTOID(handle) returns an id.
        if value in self.ids:
            return self.ids[value]
        if win32gui.IsWindow(value):
            return self._id_for(value)
        return 0

    # --------------------------------------------------------- windows
    @staticmethod
    def _toplevels(visible_only=True):
        out = []

        def cb(h, _):
            if not visible_only or win32gui.IsWindowVisible(h):
                out.append(h)
            return True
        win32gui.EnumWindows(cb, None)
        return out

    @staticmethod
    def _children(hwnd):
        out = []

        def cb(h, _):
            out.append(h)
            return True
        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except win32gui.error:
            pass
        return out

    def _find_window(self, title, cls):
        exact, partial = [], []
        tu, cu = title.upper(), cls.upper()
        for h in self._toplevels():
            t = win32gui.GetWindowText(h)
            c = _cls(h)
            if cu and cu not in c.upper():
                continue
            if not tu:
                if t or cu:
                    exact.append(h)
                continue
            if t.upper() == tu:
                exact.append(h)
            elif tu in t.upper():
                partial.append(h)
        found = exact or partial
        return found[0] if found else 0

    def getid(self, title, cls, wait):
        special = {"__ACTIVE__": win32gui.GetForegroundWindow,
                   "__FROMPOINT__": lambda: win32gui.GetAncestor(win32gui.WindowFromPoint(win32api.GetCursorPos()), wc.GA_ROOT),
                   "__FROMPOINTOBJ__": lambda: win32gui.WindowFromPoint(win32api.GetCursorPos()),
                   "__THISUWSC__": lambda: 0, "__LOGPRINT__": lambda: 0, "__BALLOON__": lambda: 0,
                   "__FUNC__": lambda: 0, "__FORM__": lambda: 0}
        if title in special:
            return self._id_for(special[title]())
        deadline = None if wait < 0 else time.monotonic() + wait
        while True:
            h = self._find_window(title, cls)
            if h:
                return self._id_for(h)
            if deadline is not None and time.monotonic() >= deadline:
                return -1
            self.sleep(0.1)

    def activate(self, hwnd):
        if not hwnd:
            return False
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, wc.SW_RESTORE)
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        try:
            win32gui.SetForegroundWindow(hwnd)
        except win32gui.error:
            pass
        if win32gui.GetForegroundWindow() != hwnd:
            # The ALT trick lets a background process take the foreground.
            _send_inputs(_key_input(0x12), _key_input(0x12, up=True))
            try:
                win32gui.SetForegroundWindow(hwnd)
            except win32gui.error:
                pass
        if win32gui.GetForegroundWindow() != hwnd:
            fg = win32gui.GetForegroundWindow()
            cur = win32api.GetCurrentThreadId()
            fg_thread = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
            if fg_thread and fg_thread != cur:
                user32.AttachThreadInput(cur, fg_thread, True)
                try:
                    win32gui.BringWindowToTop(hwnd)
                    try:
                        win32gui.SetForegroundWindow(hwnd)
                    except win32gui.error:
                        pass
                finally:
                    user32.AttachThreadInput(cur, fg_thread, False)
        return win32gui.GetForegroundWindow() == hwnd

    def acw(self, wid, rect, wait):
        if wait:
            self.sleep(wait)
        hwnd = self.hwnd(wid)
        if not hwnd:
            self.warn(f"ACW: ウィンドウ ID {wid} が見つかりません")
            return
        if any(v is not EMPTY for v in rect):
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            x = l if rect[0] is EMPTY else to_int(rect[0])
            y = t if rect[1] is EMPTY else to_int(rect[1])
            w = r - l if rect[2] is EMPTY else to_int(rect[2])
            h = b - t if rect[3] is EMPTY else to_int(rect[3])
            win32gui.MoveWindow(hwnd, x, y, w, h, True)
        self.activate(hwnd)

    # -------------------------------------------------------- processes
    def exec(self, cmd, sync, rect):
        cmd = cmd.strip()
        exe = self._exe_of(cmd)
        cwd = os.path.dirname(exe) if exe and os.path.isfile(exe) else None
        before = set(self._toplevels())
        try:
            proc = subprocess.Popen(cmd, cwd=cwd)
        except OSError:
            try:
                win32api.ShellExecute(0, "open", cmd, None, cwd, wc.SW_SHOWNORMAL)
                return -1
            except Exception as e:
                raise UwscRuntimeError(f"EXEC で起動できませんでした: {cmd} ({e})")
        self.processes.append(proc)
        self.trace(f"EXEC: プロセス {proc.pid} を起動しました: {cmd}")
        if sync:
            while proc.poll() is None:
                self.sleep(0.1)
            self.trace(f"EXEC: 終了コード {proc.returncode}")
            return proc.returncode
        started = time.monotonic()
        try:
            import win32event
            win32event.WaitForInputIdle(int(proc._handle), self.PROCESS_WINDOW_TIMEOUT * 1000)
        except Exception:
            pass
        deadline = started + self.PROCESS_WINDOW_TIMEOUT
        hwnd = 0
        while time.monotonic() < deadline:
            hwnd = self._process_window(proc.pid)
            if hwnd:
                break
            if proc.poll() is not None:
                # Launchers and single-instance apps hand over to another process:
                # wait for a window that was not there before the launch.
                hwnd = self._new_window(before)
                if hwnd:
                    break
            self.sleep(0.1)
        if not hwnd:
            fg = win32gui.GetForegroundWindow()
            self.warn(f"EXEC: {self.PROCESS_WINDOW_TIMEOUT} 秒待っても起動したアプリのウィンドウが見つからないため、"
                      f"前面のウィンドウ（{self.describe(fg)}）を返します")
            return self._id_for(fg) if fg else -1
        ready = self._wait_ready(hwnd, deadline)
        if any(v is not EMPTY for v in rect):
            self.acw(self._id_for(hwnd), rect, 0)
        else:
            self.activate(hwnd)
        front = win32gui.GetForegroundWindow() == hwnd
        if not front:
            self.warn(f"EXEC: 起動したウィンドウ（{self.describe(hwnd)}）を前面にできませんでした")
        self.trace(f"EXEC: {time.monotonic() - started:.2f} 秒で入力待ちになりました（{self.describe(hwnd)}"
                   f"{'' if ready else '、応答待ちのまま時間切れ'}{'、前面' if front else ''}）")
        return self._id_for(hwnd)

    def _new_window(self, before):
        own = os.getpid()
        for h in self._toplevels():
            if h in before or win32process.GetWindowThreadProcessId(h)[1] == own:
                continue
            if not win32gui.GetWindow(h, wc.GW_OWNER) and (win32gui.GetWindowText(h) or _cls(h) == "#32770"):
                return h
        return 0

    def _wait_ready(self, hwnd, deadline):
        """Like UWSC, return once the window is shown and takes input.

        An app can answer once while it starts and then stay busy loading, and
        keys sent then are lost. So the window must answer twice in a row,
        STABLE seconds apart, each time within RESPONSIVE seconds.
        """
        STABLE, RESPONSIVE = 0.3, 250
        answered = 0
        while time.monotonic() < deadline:
            if not win32gui.IsWindow(hwnd):
                return False
            ok = False
            if win32gui.IsWindowVisible(hwnd) and not user32.IsHungAppWindow(wintypes.HWND(hwnd)):
                result = ctypes.c_size_t()
                ok = bool(user32.SendMessageTimeoutW(wintypes.HWND(hwnd), 0, ctypes.c_size_t(0), ctypes.c_ssize_t(0),
                                                     0x0002, RESPONSIVE, ctypes.byref(result)))  # WM_NULL
            answered = answered + 1 if ok else 0
            if answered >= 2:
                self._input_idle(win32process.GetWindowThreadProcessId(hwnd)[1], deadline)
                return True
            self.sleep(STABLE if ok else 0.1)
        return False

    @staticmethod
    def _input_idle(pid, deadline):
        try:
            import win32event
            handle = win32api.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        except Exception:
            return
        try:
            win32event.WaitForInputIdle(int(handle), max(0, int((deadline - time.monotonic()) * 1000)))
        except Exception:
            pass
        finally:
            handle.Close()

    def describe(self, hwnd):
        """「タイトル」(クラス, PID n) for logs."""
        if not hwnd or not win32gui.IsWindow(hwnd):
            return "ウィンドウなし"
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        except Exception:
            pid = "?"
        wid = self.hwnds.get(hwnd)
        return f"「{win32gui.GetWindowText(hwnd)}」 クラス {_cls(hwnd)}, PID {pid}" + (f", ID {wid}" if wid else "")

    def trace(self, text):
        if self.rt is not None and getattr(self.rt, "debug", False):
            self.rt.trace(text)

    def _exe_of(self, cmd):
        if cmd.startswith('"'):
            end = cmd.find('"', 1)
            return cmd[1:end] if end > 0 else cmd[1:]
        # CreateProcess tries "C:\Program Files\x.exe args" piece by piece.
        parts = cmd.split(" ")
        for i in range(len(parts), 0, -1):
            cand = " ".join(parts[:i])
            if os.path.isfile(cand) or os.path.isfile(cand + ".exe"):
                return cand if os.path.isfile(cand) else cand + ".exe"
        return parts[0]

    def _process_window(self, pid):
        fg = win32gui.GetForegroundWindow()
        if fg and win32process.GetWindowThreadProcessId(fg)[1] == pid:
            return fg
        for h in self._toplevels():
            if win32process.GetWindowThreadProcessId(h)[1] == pid and not win32gui.GetWindow(h, wc.GW_OWNER) \
                    and (win32gui.GetWindowText(h) or _cls(h) == "#32770"):
                return h
        for h in self._toplevels():
            if win32process.GetWindowThreadProcessId(h)[1] == pid:
                return h
        return 0

    def shexec(self, path, params):
        try:
            win32api.ShellExecute(0, "open", path, params or None, None, wc.SW_SHOWNORMAL)
            return True
        except Exception:
            return False

    def _run(self, args, dontwait, encoding):
        if dontwait:
            subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
            return ""
        proc = subprocess.run(args, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        data = proc.stdout + proc.stderr
        for enc in ([encoding] if encoding else []) + ["cp932", "utf-8"]:
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("cp932", "replace")

    # ---------------------------------------------------------- controls
    def _controls(self, hwnd, kinds):
        return [h for h in self._children(hwnd) if _kind_of(_cls(h)) in kinds]

    def _visible(self, h):
        return win32gui.IsWindowVisible(h)

    def _find_item_windows(self, hwnd, name, flags, num):
        """Return (control, kind, index) for the num-th match of name."""
        all_kinds = not (flags & (C["CLK_BTN"] | C["CLK_LIST"] | C["CLK_TAB"] | C["CLK_MENU"] |
                                  C["CLK_TREEVIEW"] | C["CLK_LISTVIEW"] | C["CLK_TOOLBAR"] | C["CLK_LINK"]))
        short = bool(flags & C["CLK_SHORT"])
        want = set()
        if all_kinds or flags & C["CLK_BTN"]:
            want.add("button")
        if all_kinds or flags & C["CLK_LIST"]:
            want.update({"list", "combo"})
        if all_kinds or flags & C["CLK_TAB"]:
            want.add("tab")
        children = [h for h in self._children(hwnd) if self._visible(h)]
        if flags & C["CLK_FROMLAST"]:
            children.reverse()
        for strict in (True, False):
            hits = []
            for h in children:
                kind = _kind_of(_cls(h))
                if kind not in want:
                    continue
                if kind == "button":
                    label = _text(h)
                    if (_name_matches(label, name, short) if strict else _loose_matches(label, name)):
                        hits.append((h, kind, -1))
                elif kind in ("list", "combo"):
                    for i, item in enumerate(self._list_items(h, kind)):
                        if (_name_matches(item, name, short) if strict else _loose_matches(item, name)):
                            hits.append((h, kind, i))
                elif kind == "tab":
                    for i, item in enumerate(self._tab_items(h)):
                        if (_name_matches(item, name, short) if strict else _loose_matches(item, name)):
                            hits.append((h, kind, i))
            if len(hits) >= num:
                if not strict:
                    self.log(f"CLKITEM: 「{name}」は空白・アクセスキーを無視して一致した項目を使います")
                return hits[num - 1]
        return None

    def _list_items(self, h, kind):
        count_msg, len_msg, text_msg = ((wc.LB_GETCOUNT, wc.LB_GETTEXTLEN, wc.LB_GETTEXT) if kind == "list"
                                        else (wc.CB_GETCOUNT, wc.CB_GETLBTEXTLEN, wc.CB_GETLBTEXT))
        n = win32gui.SendMessage(h, count_msg, 0, 0)
        items = []
        for i in range(max(n, 0)):
            length = win32gui.SendMessage(h, len_msg, i, 0)
            buf = ctypes.create_unicode_buffer(max(length, 0) + 2)
            user32.SendMessageW(h, text_msg, i, buf)
            items.append(buf.value)
        return items

    def _tab_items(self, h):
        try:
            from pywinauto.controls.common_controls import TabControlWrapper
            return list(TabControlWrapper(h).texts()[1:])
        except Exception:
            return []

    @staticmethod
    def _send(hwnd, msg, wp=0, lp=0, timeout=1000):
        """Send and wait briefly: keeps clicks in order, but a modal dialog opened
        by the click cannot block the script (the message is still processed)."""
        result = wintypes.DWORD()
        user32.SendMessageTimeoutW(wintypes.HWND(hwnd), msg, ctypes.c_size_t(wp & (2**64 - 1)), ctypes.c_ssize_t(lp),
                                   wc.SMTO_NORMAL | wc.SMTO_ABORTIFHUNG, timeout, ctypes.byref(result))
        return result.value

    def _notify(self, ctrl, code):
        parent = win32gui.GetParent(ctrl)
        cid = win32gui.GetDlgCtrlID(ctrl)
        self._send(parent, wc.WM_COMMAND, (code << 16) | (cid & 0xFFFF), ctrl)

    def clkitem(self, wid, name, flags, check, num):
        hwnd = self.hwnd(wid)
        if not hwnd:
            self.warn(f"CLKITEM: ウィンドウ ID {wid} が見つからないため「{name}」を押せませんでした")
            return False
        if flags & C["CLK_MENU"] and (match := re.fullmatch(r"\(([0-9A-Za-z])\)", name)):
            return self.menu_key(hwnd, match[1].upper())
        if not flags & C["CLK_BACK"]:
            self.activate(hwnd)
        kind_bits = flags & (C["CLK_BTN"] | C["CLK_LIST"] | C["CLK_TAB"] | C["CLK_MENU"] | C["CLK_TREEVIEW"]
                             | C["CLK_LISTVIEW"] | C["CLK_TOOLBAR"] | C["CLK_LINK"])
        hit = None
        if kind_bits != C["CLK_MENU"]:
            hit = self._find_item_windows(hwnd, name, flags, max(num, 1))
        if hit is None and (not kind_bits or kind_bits & C["CLK_MENU"]):
            if self._click_menu(hwnd, name, bool(flags & C["CLK_SHORT"])):
                return True
            if kind_bits & C["CLK_MENU"] and self._click_popup_menu(hwnd, name, bool(flags & C["CLK_SHORT"])):
                return True
            if kind_bits & C["CLK_MENU"]:
                self._trace_menus(hwnd)
        if hit is None:
            if self._click_uia(hwnd, name, flags, num):
                return True
            self.warn(f"CLKITEM: 「{name}」が見つかりませんでした")
            return False
        ctrl, kind, index = hit
        if not win32gui.IsWindowEnabled(ctrl):
            self.warn(f"CLKITEM: 「{name}」は無効になっています")
            return False
        mouse = flags & (C["CLK_LEFTCLK"] | C["CLK_RIGHTCLK"] | C["CLK_DBLCLK"] | C["CLK_MUSMOVE"])
        if kind == "button":
            style = win32gui.GetWindowLong(ctrl, wc.GWL_STYLE) & 0xF
            checkable = style in (wc.BS_CHECKBOX, wc.BS_AUTOCHECKBOX, wc.BS_3STATE, wc.BS_AUTO3STATE,
                                  wc.BS_RADIOBUTTON, wc.BS_AUTORADIOBUTTON)
            if checkable:
                state = win32gui.SendMessage(ctrl, wc.BM_GETCHECK, 0, 0)
                if bool(state == wc.BST_CHECKED) == bool(check) and style not in (wc.BS_RADIOBUTTON, wc.BS_AUTORADIOBUTTON):
                    return True
            if mouse:
                self._mouse_click_control(ctrl, flags)
            elif flags & C["CLK_BACK"]:
                self._notify(ctrl, wc.BN_CLICKED)
            else:
                self._send(ctrl, wc.BM_CLICK)
            return True
        if kind == "list":
            style = win32gui.GetWindowLong(ctrl, wc.GWL_STYLE)
            if style & (wc.LBS_MULTIPLESEL | wc.LBS_EXTENDEDSEL):
                if not check:
                    win32gui.SendMessage(ctrl, wc.LB_SETSEL, False, index)
                else:
                    win32gui.SendMessage(ctrl, wc.LB_SETSEL, False, -1)
                    win32gui.SendMessage(ctrl, wc.LB_SETSEL, True, index)
                win32gui.SendMessage(ctrl, wc.LB_SETCARETINDEX, index, 0)
            else:
                win32gui.SendMessage(ctrl, wc.LB_SETCURSEL, index, 0)
            self._notify(ctrl, wc.LBN_SELCHANGE)
            if flags & C["CLK_DBLCLK"]:
                self._notify(ctrl, wc.LBN_DBLCLK)
            return True
        if kind == "combo":
            win32gui.SendMessage(ctrl, wc.CB_SETCURSEL, index, 0)
            self._notify(ctrl, wc.CBN_SELCHANGE)
            return True
        if kind == "tab":
            try:
                from pywinauto.controls.common_controls import TabControlWrapper
                TabControlWrapper(ctrl).select(index)
                return True
            except Exception:
                return False
        return False

    def _menu_api(self, hwnd):
        from ..native_menu import MenuAPI
        api = MenuAPI()
        api.use_process(win32process.GetWindowThreadProcessId(hwnd)[1])
        return api

    def _click_menu(self, hwnd, name, short):
        menu = win32gui.GetMenu(hwnd)
        if not menu:
            return False
        api = self._menu_api(hwnd)

        def search(m):
            try:
                n = win32gui.GetMenuItemCount(m)
            except win32gui.error:
                return None
            for i in range(n):
                label = api.raw_text(m, i).split("\t")[0]
                sub = win32gui.GetSubMenu(m, i)
                if sub:
                    found = search(sub)
                    if found is not None:
                        return found
                elif _name_matches(label, name, short) or _loose_matches(label, name):
                    return win32gui.GetMenuItemID(m, i)
            return None
        cmd = search(menu)
        if cmd is None or cmd < 0:
            return False
        win32gui.PostMessage(hwnd, wc.WM_COMMAND, cmd, 0)
        return True

    def _trace_menus(self, hwnd):
        """debug log: what Windows reports about the menu bar items, to see why a name was not found."""
        if not (self.rt is not None and getattr(self.rt, "debug", False)):
            return
        try:
            api = self._menu_api(hwnd)
            menu = win32gui.GetMenu(hwnd)
            n = api.count(menu) if menu else -1
            self.trace(f"CLKITEM: メニューバー HMENU 0x{menu or 0:x} 項目数 {n}")
            for i in range(max(0, min(n, 40))):
                self.trace("  " + api.describe(menu, i))
                sub = api.sub(menu, i)
                if sub and i == 0:
                    for j in range(max(0, min(api.count(sub), 40))):
                        self.trace("    " + api.describe(sub, j))
        except Exception as e:
            self.trace(f"CLKITEM: メニューを調べられませんでした: {e!r}")

    def _open_popups(self, hwnd):
        tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        return [h for h in self._toplevels() if _cls(h) == "#32768" and win32gui.IsWindowVisible(h)
                and win32process.GetWindowThreadProcessId(h)[0] == tid]

    @staticmethod
    def _require_popup_foreground(hwnd, popup):
        # Global input must never be sent merely because this thread still has a
        # visible menu: the user may have switched apps since the menu lookup.
        message = "CLKITEM: 対象メニューが前面にありません。キーは送信していません。"
        try:
            if (not win32gui.IsWindowVisible(popup)
                    or win32process.GetWindowThreadProcessId(popup)[0] != win32process.GetWindowThreadProcessId(hwnd)[0]):
                raise UwscRuntimeError(message)
            fg = win32gui.GetForegroundWindow()
            if fg == hwnd:
                return
            if (fg == popup and win32gui.GetAncestor(popup, 3) == hwnd
                    and win32gui.GetForegroundWindow() == popup):  # GA_ROOTOWNER
                return
        except win32gui.error as exc:
            raise UwscRuntimeError(message) from exc
        raise UwscRuntimeError(message)

    def menu_key(self, hwnd, key):
        """Replay a recorded key-only item; do not activate or guess another menu."""
        from ..semantic import SemanticDesktop
        desk = SemanticDesktop()
        message = f"CLKITEM: 開いている対象メニューでアクセスキー {key} を特定できません。キーは送信していません。"
        popups = self._open_popups(hwnd)
        if len(popups) != 1:
            raise UwscRuntimeError(message)
        popup = popups[0]
        self._require_popup_foreground(hwnd, popup)
        if desk.popup_access_key(hwnd, popup, key=key) != key:
            raise UwscRuntimeError(message)
        self._require_popup_foreground(hwnd, popup)
        vk = ord(key)
        _send_inputs(_key_input(vk), _key_input(vk, up=True))
        return True

    def _click_in_open_popup(self, hwnd, name, short, by_key=False):
        """Click the named item of a popup menu that is already open.

        by_key: when no item of the popup has readable text (秀丸 draws its
        menus itself and keeps the text inside its own process), press the
        item's access key ("印刷(P)..." -> P) as a person would. Only for a
        popup the script opened itself, so the key cannot reach another menu.
        """
        from ..native_menu import popup_menu_of
        api = self._menu_api(hwnd)
        for popup in self._open_popups(hwnd):
            menu = popup_menu_of(popup)
            n = api.count(menu) if menu else 0
            self.trace(f"CLKITEM: 開いているメニュー HMENU 0x{menu or 0:x} 項目数 {n}")
            for i in range(max(0, min(n, 40))):
                self.trace("  " + api.describe(menu, i))
            readable = False
            for i in range(max(0, min(n, 512))):
                text = api.raw_text(menu, i).split("\t", 1)[0].strip()
                readable = readable or bool(text)
                if not text or not (_name_matches(text, name, short) or _loose_matches(text, name)):
                    continue
                rect = wintypes.RECT()
                if not api.read_rect(None, menu, i, ctypes.byref(rect)):
                    continue
                win32api.SetCursorPos(((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2))
                self.sleep(0.05)
                _send_inputs(_mouse_input(0x0002))
                _send_inputs(_mouse_input(0x0004))
                self.trace(f"CLKITEM: 開いているメニューの「{text}」を押しました")
                return True
            key = _mnemonic(name)
            if by_key and n > 0 and not readable and key:
                vk = ord(key)
                self._require_popup_foreground(hwnd, popup)
                _send_inputs(_key_input(vk), _key_input(vk, up=True))
                self.trace(f"CLKITEM: メニューの文字が読めないため、アクセスキー {key} を押しました")
                return True
        return False

    def _click_popup_menu(self, hwnd, name, short):
        """Menus that exist only while open (秀丸: GetMenu has no items, and UI Automation
        shows no names inside the popup): use the open popup, or open each menu bar
        item in turn and read the popup's own HMENU."""
        if self._click_in_open_popup(hwnd, name, short, by_key=True):
            return True
        try:
            from pywinauto import Desktop
            win = Desktop(backend="uia").window(handle=hwnd)
            bars = [e for e in win.descendants(control_type="MenuBar")
                    if e.window_text() not in ("システム", "System")]
            tops = [e for bar in bars for e in bar.children(control_type="MenuItem")]
        except Exception:
            return False
        for top in tops:
            try:
                top.expand()
            except Exception:
                try:
                    top.invoke()
                except Exception:
                    continue
            deadline = time.monotonic() + 1.0
            while not self._open_popups(hwnd) and time.monotonic() < deadline:
                self.sleep(0.05)
            if self._click_in_open_popup(hwnd, name, short):
                return True
            for _ in range(2):
                popups = self._open_popups(hwnd)
                if not popups:
                    break
                self._require_popup_foreground(hwnd, popups[0])
                _send_inputs(_key_input(0x1B), _key_input(0x1B, up=True))
            self.sleep(0.1)
        return False

    def _click_uia(self, hwnd, name, flags, num):
        try:
            from pywinauto import Desktop
            win = Desktop(backend="uia").window(handle=hwnd)
            hits = [e for e in win.descendants() if _name_matches(e.window_text(), name, bool(flags & C["CLK_SHORT"]))
                    or _loose_matches(e.window_text(), name)]
        except Exception:
            return False
        if len(hits) < max(num, 1):
            return False
        el = hits[max(num, 1) - 1]
        for action in ("invoke", "select", "toggle", "click_input"):
            fn = getattr(el, action, None)
            if fn is None:
                continue
            try:
                fn()
                return True
            except Exception:
                continue
        return False

    def _mouse_click_control(self, ctrl, flags):
        l, t, r, b = win32gui.GetWindowRect(ctrl)
        win32api.SetCursorPos(((l + r) // 2, (t + b) // 2))
        if flags & C["CLK_MUSMOVE"] and not flags & (C["CLK_LEFTCLK"] | C["CLK_RIGHTCLK"] | C["CLK_DBLCLK"]):
            self._send(ctrl, wc.BM_CLICK)
            return
        down, up = (0x0008, 0x0010) if flags & C["CLK_RIGHTCLK"] else (0x0002, 0x0004)
        times = 2 if flags & C["CLK_DBLCLK"] else 1
        for _ in range(times):
            _send_inputs(_mouse_input(down), _mouse_input(up))

    def chkbtn(self, wid, name, num):
        hwnd = self.hwnd(wid)
        if not hwnd:
            return -1
        hit = self._find_item_windows(hwnd, name, C["CLK_BTN"], max(num, 1))
        if hit is None or not win32gui.IsWindowEnabled(hit[0]):
            return -1
        state = win32gui.SendMessage(hit[0], wc.BM_GETCHECK, 0, 0)
        return {wc.BST_CHECKED: 1, wc.BST_INDETERMINATE: 2}.get(state, 0)

    # ------------------------------------------------------------- text
    def _focused(self, hwnd):
        tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if user32.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndFocus:
            return info.hwndFocus
        return 0

    def _nth(self, hwnd, kinds, num):
        if num == 0:
            f = self._focused(hwnd)
            if f and _kind_of(_cls(f)) == "other" and _kind_of(_cls(win32gui.GetParent(f))) == "combo":
                f = win32gui.GetParent(f)
            ok = f and (f == hwnd or win32gui.IsChild(hwnd, f)) and _kind_of(_cls(f)) in kinds
            return f if ok else 0
        ctrls = [h for h in self._controls(hwnd, kinds) if self._visible(h)]
        if num < 0:
            ctrls.reverse()
            num = -num
        return ctrls[num - 1] if 0 < num <= len(ctrls) else 0

    def getstr(self, wid, num, kind, mouse):
        if wid == 0:
            return self._clipboard()
        hwnd = self.hwnd(wid)
        if not hwnd:
            return ""
        kinds = {C["STR_EDIT"]: {"edit", "combo"}, C["STR_STATIC"]: {"static"},
                 C["STR_STATUS"]: {"status"}}.get(kind, {"edit"})
        if kind == C["STR_STATUS"]:
            ctrl = self._nth(hwnd, kinds, max(num, 1))
            if not ctrl:
                return ""
            try:
                from pywinauto.controls.common_controls import StatusBarWrapper
                texts = StatusBarWrapper(ctrl).texts()[1:]
                return "\t".join(texts)
            except Exception:
                return _text(ctrl)
        ctrl = self._nth(hwnd, kinds, num)
        if not ctrl:
            if kind in (C["STR_ACC_EDIT"], C["STR_ACC_STATIC"], C["STR_UIA"]):
                return self._uia_text(hwnd, num)
            return ""
        return _text(ctrl)

    def _uia_text(self, hwnd, num):
        try:
            from pywinauto import Desktop
            win = Desktop(backend="uia").window(handle=hwnd)
            texts = [e.window_text() for e in win.descendants() if e.window_text()]
            return texts[num - 1] if 0 < num <= len(texts) else ""
        except Exception:
            return ""

    def sendstr(self, wid, text, num, replace, uia):
        if wid == 0:
            self._set_clipboard(text)
            return
        hwnd = self.hwnd(wid)
        if not hwnd:
            self.warn(f"SENDSTR: ウィンドウ ID {wid} が見つかりません")
            return
        ctrl = self._nth(hwnd, {"edit", "combo"}, num) if num else (self._nth(hwnd, {"edit", "combo"}, 0)
                                                                   or self._nth(hwnd, {"edit", "combo"}, 1))
        if not ctrl:
            self.warn("SENDSTR: 入力欄が見つかりません")
            return
        if _kind_of(_cls(ctrl)) == "combo":
            edit = win32gui.FindWindowEx(ctrl, 0, "Edit", None)
            ctrl = edit or ctrl
        if replace:
            user32.SendMessageW(ctrl, wc.WM_SETTEXT, 0, ctypes.c_wchar_p(text))
        else:
            n = win32gui.SendMessage(ctrl, wc.WM_GETTEXTLENGTH, 0, 0)
            win32gui.SendMessage(ctrl, wc.EM_SETSEL, n, n)
            user32.SendMessageW(ctrl, wc.EM_REPLACESEL, 1, ctypes.c_wchar_p(text))
        self._notify(ctrl, wc.EN_CHANGE)

    def getitem(self, wid, kind, num, disabled):
        hwnd = self.hwnd(wid)
        if not hwnd:
            return []
        items = []
        children = [h for h in self._children(hwnd) if self._visible(h)]
        if kind & C["ITM_BTN"]:
            items += [_norm(_text(h)) for h in children if _kind_of(_cls(h)) == "button"
                      and (disabled or win32gui.IsWindowEnabled(h))]
        if kind & C["ITM_LIST"]:
            lists = [h for h in children if _kind_of(_cls(h)) in ("list", "combo")]
            if num > 0:
                lists = lists[num - 1:num]
            for h in lists:
                items += self._list_items(h, _kind_of(_cls(h)))
        if kind & C["ITM_TAB"]:
            for h in children:
                if _kind_of(_cls(h)) == "tab":
                    items += self._tab_items(h)
        if kind & C["ITM_EDIT"]:
            items += [_text(h) for h in children if _kind_of(_cls(h)) == "edit"]
        if kind & C["ITM_STATIC"]:
            items += [_text(h) for h in children if _kind_of(_cls(h)) == "static" and _text(h)]
        if kind & C["ITM_MENU"]:
            items += self._menu_items(win32gui.GetMenu(hwnd), self._menu_api(hwnd))
        if kind & (C["ITM_LISTVIEW"] | C["ITM_TREEVIEW"] | C["ITM_ACCCLK"] | C["ITM_ACCTXT"]) and not items:
            try:
                from pywinauto import Desktop
                win = Desktop(backend="uia").window(handle=hwnd)
                items += [e.window_text() for e in win.descendants() if e.window_text()]
            except Exception:
                pass
        return items

    def _menu_items(self, menu, api):
        out = []
        if not menu:
            return out
        try:
            n = win32gui.GetMenuItemCount(menu)
        except win32gui.error:
            return out
        for i in range(n):
            text = api.raw_text(menu, i)
            if text:
                out.append(_norm(text.split("\t")[0]))
            sub = win32gui.GetSubMenu(menu, i)
            if sub:
                out += self._menu_items(sub, api)
        return out

    # ---------------------------------------------------- window status
    def status(self, wid, kinds):
        hwnd = self.hwnd(wid)
        if not kinds:
            kinds = [C["ST_TITLE"]]
        if kinds == [C["ST_ALL"]]:
            kinds = list(range(0, 22))
        values = [self._status1(hwnd, k) for k in kinds]
        return values[0] if len(values) == 1 else values

    def _status1(self, hwnd, k):
        if k == C["ST_ISID"]:
            return bool(hwnd)
        if not hwnd:
            return EMPTY if k not in (C["ST_VISIBLE"], C["ST_ACTIVE"], C["ST_MAXIMIZED"], C["ST_ICON"], C["ST_BUSY"]) else False
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if k == C["ST_TITLE"]:
            return win32gui.GetWindowText(hwnd)
        if k == C["ST_CLASS"]:
            return _cls(hwnd)
        if k in (C["ST_X"], C["ST_Y"], C["ST_WIDTH"], C["ST_HEIGHT"]):
            return {C["ST_X"]: l, C["ST_Y"]: t, C["ST_WIDTH"]: r - l, C["ST_HEIGHT"]: b - t}[k]
        if k in (C["ST_CLX"], C["ST_CLY"], C["ST_CLWIDTH"], C["ST_CLHEIGHT"]):
            cl, ct, cr, cb = win32gui.GetClientRect(hwnd)
            x, y = win32gui.ClientToScreen(hwnd, (0, 0))
            return {C["ST_CLX"]: x, C["ST_CLY"]: y, C["ST_CLWIDTH"]: cr, C["ST_CLHEIGHT"]: cb}[k]
        if k == C["ST_PARENT"]:
            return self._id_for(win32gui.GetParent(hwnd)) if win32gui.GetParent(hwnd) else 0
        if k == C["ST_ICON"]:
            return bool(win32gui.IsIconic(hwnd))
        if k == C["ST_MAXIMIZED"]:
            return bool(user32.IsZoomed(hwnd))
        if k == C["ST_VISIBLE"]:
            return bool(win32gui.IsWindowVisible(hwnd))
        if k == C["ST_ACTIVE"]:
            return win32gui.GetForegroundWindow() == hwnd
        if k == C["ST_BUSY"]:
            return bool(user32.IsHungAppWindow(hwnd))
        if k == C["ST_PROCESS"]:
            return win32process.GetWindowThreadProcessId(hwnd)[1]
        if k == C["ST_PATH"]:
            try:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                h = win32api.OpenProcess(0x1000, False, pid)
                try:
                    return win32process.GetModuleFileNameEx(h, 0)
                finally:
                    win32api.CloseHandle(h)
            except Exception:
                return ""
        if k == C["ST_HWND"]:
            return hwnd
        if k == C["ST_WIN64"]:
            return True
        return EMPTY

    def ctrlwin(self, wid, cmd):
        hwnd = self.hwnd(wid)
        if not hwnd:
            return
        if cmd == C["CLOSE"]:
            win32gui.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)
        elif cmd == C["CLOSE2"]:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            h = win32api.OpenProcess(wc.PROCESS_TERMINATE, False, pid)
            try:
                win32api.TerminateProcess(h, 1)
            finally:
                win32api.CloseHandle(h)
        elif cmd == C["ACTIVATE"]:
            self.activate(hwnd)
        elif cmd in (C["HIDE"], C["SHOW"], C["MIN"], C["MAX"], C["NORMAL"]):
            win32gui.ShowWindow(hwnd, {C["HIDE"]: wc.SW_HIDE, C["SHOW"]: wc.SW_SHOW, C["MIN"]: wc.SW_MINIMIZE,
                                       C["MAX"]: wc.SW_MAXIMIZE, C["NORMAL"]: wc.SW_RESTORE}[cmd])
        elif cmd in (C["TOPMOST"], C["NOTOPMOST"], C["TOPNOACTV"]):
            after = wc.HWND_NOTOPMOST if cmd == C["NOTOPMOST"] else wc.HWND_TOPMOST
            flags = wc.SWP_NOMOVE | wc.SWP_NOSIZE | (wc.SWP_NOACTIVATE if cmd == C["TOPNOACTV"] else 0)
            win32gui.SetWindowPos(hwnd, after, 0, 0, 0, 0, flags)
            if cmd == C["TOPNOACTV"]:
                win32gui.SetWindowPos(hwnd, wc.HWND_NOTOPMOST, 0, 0, 0, 0, flags)

    def getallwin(self, wid):
        if wid:
            hwnd = self.hwnd(wid)
            return [self._id_for(h) for h in self._children(hwnd)] if hwnd else []
        return [self._id_for(h) for h in self._toplevels()]

    def getctlhnd(self, wid, name, num):
        hwnd = self.hwnd(wid)
        if not hwnd:
            return 0
        hits = [h for h in self._children(hwnd) if _name_matches(_text(h), name, False)
                or _cls(h).upper() == name.upper()]
        return hits[num - 1] if 0 < num <= len(hits) else 0

    # ------------------------------------------------------------ input
    def kbd(self, key, mode, ms):
        if (self.rt is not None and getattr(self.rt, "debug", False) and not isinstance(key, str)
                and mode != C["UP"] and self._is_paste(self.held_keys, key & 0xFF)):
            self.trace(f"KBD: 貼り付け先 {self.describe(win32gui.GetForegroundWindow())}")
            self.trace(f"KBD: 貼り付けたクリップボードの内容: {self.describe_clipboard()}")
        if isinstance(key, str):
            for ch in key:
                _send_inputs(_unicode_input(ch), _unicode_input(ch, up=True))
        else:
            vk = key & 0xFF
            if mode == C["DOWN"]:
                _send_inputs(_key_input(vk))
                if vk not in self.held_keys:
                    self.held_keys.append(vk)
            elif mode == C["UP"]:
                _send_inputs(_key_input(vk, up=True))
                if vk in self.held_keys:
                    self.held_keys.remove(vk)
            else:
                _type_keys([_key_input(vk), _key_input(vk, up=True)], self.sleep)
        if ms:
            self.sleep(ms / 1000)

    def sckey(self, wid, keys):
        target = 0
        if wid:
            hwnd = self.hwnd(wid)
            if hwnd:
                target = hwnd
                was_front = win32gui.GetForegroundWindow() == hwnd
                if self.activate(hwnd) and not was_front:
                    # A window that has just come to the front can drop the first key
                    # (秀丸: Ctrl+P / the first letter was lost). Let it finish activating.
                    self.settle(hwnd)
                    self.sleep(self.ACTIVATE_SETTLE)
                elif win32gui.GetForegroundWindow() != hwnd:
                    self.warn(f"SCKEY: ウィンドウ（{self.describe(hwnd)}）を前面にできないまま、前面の"
                              f"（{self.describe(win32gui.GetForegroundWindow())}）にキーを送ります")
            else:
                self.warn(f"SCKEY: ウィンドウ ID {wid} が見つからないため、前面のウィンドウにキーを送ります")
        debug = self.rt is not None and getattr(self.rt, "debug", False)
        fg = win32gui.GetForegroundWindow()
        mods = [k for k in keys[:-1]]
        last = keys[-1] if keys else None
        mod_vks = [k & 0xFF for k in mods if not isinstance(k, str)]
        if isinstance(last, str):
            last_vk = user32.VkKeyScanW(ord(last[0])) & 0xFF if last else 0
        else:
            last_vk = last & 0xFF if last is not None else 0
        if debug:
            self.trace(f"SCKEY: 送信先 {self.describe(fg)}" + ("" if not target or fg == target else "（指定と異なる）"))
            self.trace(f"SCKEY: 送信前のカーソル {self.caret(fg)}")
            if self._is_paste(mod_vks, last_vk):
                self.trace(f"SCKEY: 貼り付けたクリップボードの内容: {self.describe_clipboard()}")
        events = [_key_input(vk) for vk in mod_vks]
        if last_vk:
            events += [_key_input(last_vk), _key_input(last_vk, up=True)]
        events += [_key_input(vk, up=True) for vk in reversed(mod_vks)]
        _type_keys(events, self.sleep)
        self.settle(fg)
        if debug:
            self.trace(f"SCKEY: 送信後のカーソル {self.caret(fg)}")

    def settle(self, hwnd, timeout=3.0):
        """Wait until the window has handled the keys sent to it (answers twice in a row)."""
        if not hwnd:
            return
        deadline = time.monotonic() + timeout
        answered = 0
        while time.monotonic() < deadline and answered < 2:
            result = ctypes.c_size_t()
            ok = win32gui.IsWindow(hwnd) and user32.SendMessageTimeoutW(
                wintypes.HWND(hwnd), 0, ctypes.c_size_t(0), ctypes.c_ssize_t(0), 0x0002, 250, ctypes.byref(result))
            answered = answered + 1 if ok else 0
            self.sleep(0.05)

    def caret(self, hwnd):
        """Caret of the window's thread: control and position (client coordinates), for debug logs."""
        if not hwnd:
            return "不明"
        try:
            tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        except Exception:
            return "不明"
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return "不明"
        if not info.hwndCaret:
            focus = info.hwndFocus
            return f"キャレットなし（フォーカス {_cls(focus) if focus else 'なし'}）"
        r = info.rcCaret
        text = f"x={r.left}, y={r.top}（{_cls(info.hwndCaret)}）"
        if _cls(info.hwndCaret).upper() in ("EDIT", "RICHEDIT20W", "RICHEDIT50W"):
            start, end = wintypes.DWORD(), wintypes.DWORD()
            user32.SendMessageTimeoutW(wintypes.HWND(info.hwndCaret), 0x00B0, ctypes.byref(start), ctypes.byref(end),
                                       0x0002, 500, None)  # EM_GETSEL
            length = win32gui.SendMessageTimeout(info.hwndCaret, wc.WM_GETTEXTLENGTH, 0, 0, wc.SMTO_ABORTIFHUNG, 500)[1]
            text += f" 選択 {start.value}～{end.value} / 全 {length} 文字"
        return text

    def _cursor(self, x, y):
        ox, oy = self.mouse_origin
        if x is EMPTY and y is EMPTY:
            return win32api.GetCursorPos()
        cx, cy = win32api.GetCursorPos()
        return (cx if x is EMPTY else to_int(x) + ox, cy if y is EMPTY else to_int(y) + oy)

    def _origin_lost(self, name):
        """After MOUSEORG(-1) the coordinates mean a window that is not there:
        clicking them on the screen would hit whatever happens to be at that place."""
        if self.origin_missing is None:
            return False
        self.warn(f"{name}: MOUSEORG のウィンドウ ID {self.origin_missing} が見つからなかったため、"
                  "画面の別の場所を押さないようにこの操作を飛ばしました")
        return True

    def btn(self, button, mode, x, y, ms):
        if (x is not EMPTY or y is not EMPTY) and self._origin_lost("BTN"):
            return
        pos = self._cursor(x, y)
        win32api.SetCursorPos(pos)
        if button in (C["WHEEL"], C["WHEEL2"]):
            flag = 0x0800 if button == C["WHEEL"] else 0x01000
            _send_inputs(_mouse_input(flag, -mode * 120 if button == C["WHEEL"] else mode * 120))
        else:
            down, up = {C["LEFT"]: (0x0002, 0x0004), C["RIGHT"]: (0x0008, 0x0010),
                        C["MIDDLE"]: (0x0020, 0x0040)}.get(button, (0x0002, 0x0004))
            if mode == C["DOWN"]:
                _send_inputs(_mouse_input(down))
            elif mode == C["UP"]:
                _send_inputs(_mouse_input(up))
            else:
                _send_inputs(_mouse_input(down), _mouse_input(up))
        if ms:
            self.sleep(ms / 1000)

    def mmv(self, x, y, ms):
        if self._origin_lost("MMV"):
            return
        ox, oy = self.mouse_origin
        win32api.SetCursorPos((x + ox, y + oy))
        if ms:
            self.sleep(ms / 1000)

    def mouseorg(self, wid, mode):
        hwnd = self.hwnd(wid) if wid else 0
        self.origin_missing = None
        if not hwnd:
            self.mouse_origin = (0, 0)
            if wid:
                self.origin_missing = wid
                self.warn(f"MOUSEORG: ウィンドウ ID {wid} が見つかりません。MOUSEORG(0) までの位置指定のクリックは行いません")
            return
        if mode == 1:
            self.mouse_origin = win32gui.ClientToScreen(hwnd, (0, 0))
        else:
            self.mouse_origin = win32gui.GetWindowRect(hwnd)[:2]

    def getkeystate(self, key):
        return bool(win32api.GetAsyncKeyState(key & 0xFF) & 0x8000)

    def peekcolor(self, x, y):
        dc = win32gui.GetDC(0)
        try:
            return win32gui.GetPixel(dc, x, y)
        finally:
            win32gui.ReleaseDC(0, dc)

    def screen_size(self):
        return (win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))

    def mouse_pos(self):
        return win32api.GetCursorPos()

    # -------------------------------------------------------- clipboard
    def _clipboard(self):
        import win32clipboard as cb
        for _ in range(10):
            try:
                cb.OpenClipboard()
                break
            except Exception:
                time.sleep(0.05)
        else:
            return ""
        try:
            if cb.IsClipboardFormatAvailable(wc.CF_UNICODETEXT):
                return cb.GetClipboardData(wc.CF_UNICODETEXT)
            return ""
        finally:
            cb.CloseClipboard()

    @staticmethod
    def _is_paste(mods, vk):
        """Ctrl+V or Shift+Insert."""
        ctrl = any(m in (0x11, 0xA2, 0xA3) for m in mods)
        shift = any(m in (0x10, 0xA0, 0xA1) for m in mods)
        return (ctrl and vk == 0x56) or (shift and vk == 0x2D)

    def describe_clipboard(self):
        """What a paste would insert: text in full, or the kind of data (画像, ファイル…)."""
        import win32clipboard as cb
        for _ in range(10):
            try:
                cb.OpenClipboard()
                break
            except Exception:
                time.sleep(0.05)
        else:
            return "（クリップボードを開けませんでした）"
        try:
            formats, f = [], 0
            while True:
                f = cb.EnumClipboardFormats(f)
                if not f:
                    break
                formats.append(f)
            if not formats:
                return "空"
            if wc.CF_UNICODETEXT in formats:
                text = cb.GetClipboardData(wc.CF_UNICODETEXT)
                return f"テキスト {len(text)} 文字:\n{text}"
            if wc.CF_HDROP in formats:
                files = cb.GetClipboardData(wc.CF_HDROP)
                return f"ファイル {len(files)} 個（テキストなし）:\n" + "\n".join(files)
            if any(x in formats for x in (wc.CF_DIB, 17, wc.CF_BITMAP)):  # 17 = CF_DIBV5
                size = ""
                try:
                    import struct
                    data = cb.GetClipboardData(wc.CF_DIB if wc.CF_DIB in formats else 17)
                    w, h = struct.unpack_from("<ii", data, 4)
                    size = f" {w}×{abs(h)}"
                except Exception:
                    pass
                return f"画像{size}（テキストなし。テキストしか受け付けない貼り付け先には貼れません）"
            names = []
            for x in formats:
                try:
                    names.append(cb.GetClipboardFormatName(x))
                except Exception:
                    names.append(str(x))
            return "テキスト以外のデータ（形式: " + ", ".join(names) + "）"
        finally:
            cb.CloseClipboard()

    def _set_clipboard(self, text):
        import win32clipboard as cb
        cb.OpenClipboard()
        try:
            cb.EmptyClipboard()
            cb.SetClipboardText(text, wc.CF_UNICODETEXT)
        finally:
            cb.CloseClipboard()

    # ---------------------------------------------------------- dialogs
    def msgbox(self, text, buttons):
        flags = wc.MB_OK
        if buttons & C["BTN_YES"] and buttons & C["BTN_NO"]:
            flags = wc.MB_YESNOCANCEL if buttons & C["BTN_CANCEL"] else wc.MB_YESNO
        elif buttons & C["BTN_OK"] and buttons & C["BTN_CANCEL"]:
            flags = wc.MB_OKCANCEL
        elif buttons & C["BTN_RETRY"] and buttons & C["BTN_CANCEL"]:
            flags = wc.MB_RETRYCANCEL
        elif buttons & C["BTN_ABORT"]:
            flags = wc.MB_ABORTRETRYIGNORE
        result = win32api.MessageBox(0, text, "puwsc", flags | wc.MB_SETFOREGROUND | wc.MB_TOPMOST)
        return {wc.IDOK: C["BTN_OK"], wc.IDCANCEL: C["BTN_CANCEL"], wc.IDYES: C["BTN_YES"], wc.IDNO: C["BTN_NO"],
                wc.IDABORT: C["BTN_ABORT"], wc.IDRETRY: C["BTN_RETRY"], wc.IDIGNORE: C["BTN_IGNORE"]}.get(result, 0)

    def input(self, message, default, mask):
        try:
            import tkinter as tk
            from tkinter import simpledialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            try:
                value = simpledialog.askstring("puwsc", message, initialvalue=default, show="*" if mask else None,
                                               parent=root)
            finally:
                root.destroy()
            return EMPTY if value is None else value
        except Exception:
            return super().input(message, default, mask)

    # -------------------------------------------------------------- COM
    def createoleobj(self, name):
        import win32com.client
        return _com(win32com.client.Dispatch(name))

    def getactiveoleobj(self, name):
        import win32com.client
        try:
            return _com(win32com.client.GetActiveObject(name))
        except Exception as e:
            raise UwscRuntimeError(f"起動中の {name} が見つかりません ({e})")

    def get_member(self, obj, name):
        try:
            return _com(getattr(obj, name))
        except Exception as e:
            raise UwscRuntimeError(f".{name} を取得できません ({e})")

    def set_member(self, obj, name, value):
        try:
            setattr(obj, name, _to_com(value))
        except Exception as e:
            raise UwscRuntimeError(f".{name} に代入できません ({e})")

    def call_method(self, obj, name, args):
        try:
            attr = getattr(obj, name)
            if callable(attr):
                return _com(attr(*[_to_com(a) for a in args if a is not EMPTY]))
            # Parameterized property such as Range("A1") or Cells(1, 1).
            return _com(attr[tuple(_to_com(a) for a in args)] if len(args) > 1 else attr[_to_com(args[0])])
        except UwscRuntimeError:
            raise
        except Exception as e:
            raise UwscRuntimeError(f".{name}() を実行できません ({e})")

    def get_index(self, obj, key):
        try:
            return _com(obj.Item(_to_com(key)))
        except Exception:
            try:
                return _com(obj[_to_com(key)])
            except Exception as e:
                raise UwscRuntimeError(f"添字で参照できません ({e})")

    def iterate(self, obj):
        try:
            return [_com(x) for x in obj]
        except Exception as e:
            raise UwscRuntimeError(f"FOR IN で列挙できません ({e})")


def _com(v):
    if isinstance(v, tuple):
        return [_com(x) for x in v]
    if v is None:
        return EMPTY
    return v


def _to_com(v):
    if v is EMPTY:
        return None
    if isinstance(v, list):
        return tuple(_to_com(x) for x in v)
    return v


__all__ = ["WindowsHost"]
