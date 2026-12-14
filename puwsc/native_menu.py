"""Read and dispatch standard Win32 menu commands by label, never by coordinates."""
import ctypes as c
from ctypes import wintypes as w
import re
from time import monotonic

MAX_ITEMS = 512
MAX_DEPTH = 6
BY_POSITION = 0x0400
DISABLED = 0x0003
MNS_NOTIFYBYPOS = 0x08000000


def label(text, *, mnemonic=False):
    text = text.split("\t", 1)[0].strip()
    # A single & marks a mnemonic; && stands for a real ampersand.
    if mnemonic:
        text = re.sub(r"&&|&", lambda m: "&" if m[0] == "&&" else "", text)
    text = re.sub(r"(?:\.\.\.|…)+$", "", text).rstrip()
    text = re.sub(r"[（(][A-Za-z][）)]$", "", text).rstrip()
    return re.sub(r"(?:\.\.\.|…)+$", "", text).strip()


def valid_path(path):
    return (isinstance(path, list) and 1 <= len(path) <= MAX_DEPTH
            and all(isinstance(x, str) and len(x) <= 256 and label(x) for x in path))


class MENUINFO(c.Structure):
    _fields_ = [("cbSize", w.DWORD), ("fMask", w.DWORD), ("dwStyle", w.DWORD),
                ("cyMax", w.UINT), ("hbrBack", w.HBRUSH), ("dwContextHelpID", w.DWORD),
                ("dwMenuData", c.c_size_t)]


class MENUITEMINFOW(c.Structure):
    _fields_ = [("cbSize", w.UINT), ("fMask", w.UINT), ("fType", w.UINT), ("fState", w.UINT),
                ("wID", w.UINT), ("hSubMenu", w.HMENU), ("hbmpChecked", w.HBITMAP),
                ("hbmpUnchecked", w.HBITMAP), ("dwItemData", c.c_size_t), ("dwTypeData", w.LPWSTR),
                ("cch", w.UINT), ("hbmpItem", w.HBITMAP)]


MIIM_FTYPE, MIIM_DATA = 0x100, 0x20
MFT_OWNERDRAW = 0x100
MSAA_MENU_SIG = 0xAA0DF00D


class OwnerDrawnText:
    """Text of owner-drawn menu items (秀丸): GetMenuString has nothing, but such
    apps usually put an MSAAMENUINFO {signature, length, text pointer} in the
    item data for screen readers. It lives in the app's memory, so read it there."""

    def __init__(self, pid):
        self.pid = pid
        self.k = c.WinDLL("kernel32", use_last_error=True)
        self.k.OpenProcess.restype = w.HANDLE
        self.k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
        self.k.ReadProcessMemory.argtypes = (w.HANDLE, c.c_void_p, c.c_void_p, c.c_size_t,
                                             c.POINTER(c.c_size_t))
        self.k.CloseHandle.argtypes = (w.HANDLE,)
        self.k.IsWow64Process.argtypes = (w.HANDLE, c.POINTER(w.BOOL))
        self.handle = self.k.OpenProcess(0x0010 | 0x1000, False, pid)  # VM_READ | QUERY_LIMITED_INFORMATION
        wow = w.BOOL()
        self.ptr = 4 if self.handle and self.k.IsWow64Process(self.handle, c.byref(wow)) and wow.value else \
            c.sizeof(c.c_void_p)

    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle = None

    def read(self, address, size):
        if not self.handle or not address or size <= 0:
            return b""
        buf = c.create_string_buffer(size)
        got = c.c_size_t()
        if not self.k.ReadProcessMemory(self.handle, c.c_void_p(address), buf, size, c.byref(got)):
            return b""
        return buf.raw[:got.value]

    def text(self, data):
        head = self.read(data, 8 + self.ptr)
        if len(head) < 8 + self.ptr:
            return ""
        sig = int.from_bytes(head[0:4], "little")
        cch = int.from_bytes(head[4:8], "little")
        if sig != MSAA_MENU_SIG or not 0 < cch < 512:
            return ""
        # 64-bit: the pointer is 8-aligned right after the two DWORDs.
        ptr = int.from_bytes(head[8:8 + self.ptr], "little")
        raw = self.read(ptr, cch * 2)
        return raw.decode("utf-16-le", "replace").split("\0", 1)[0]


class MenuAPI:
    def __init__(self):
        user = c.WinDLL("user32", use_last_error=True)
        def bind(name, result, *args):
            func = getattr(user, name)
            func.restype, func.argtypes = result, args
            return func
        self.root = bind("GetMenu", w.HMENU, w.HWND)
        self.count = bind("GetMenuItemCount", c.c_int, w.HMENU)
        self.sub = bind("GetSubMenu", w.HMENU, w.HMENU, c.c_int)
        self.get_state = bind("GetMenuState", w.UINT, w.HMENU, w.UINT, w.UINT)
        self.command = bind("GetMenuItemID", w.UINT, w.HMENU, c.c_int)
        self.read_label = bind("GetMenuStringW", c.c_int, w.HMENU, w.UINT, w.LPWSTR, c.c_int, w.UINT)
        self.read_info = bind("GetMenuInfo", w.BOOL, w.HMENU, c.POINTER(MENUINFO))
        self.read_rect = bind("GetMenuItemRect", w.BOOL, w.HWND, w.HMENU, w.UINT, c.POINTER(w.RECT))
        self.post = bind("PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.read_item = bind("GetMenuItemInfoW", w.BOOL, w.HMENU, w.UINT, w.BOOL, c.POINTER(MENUITEMINFOW))
        self.owner = None  # OwnerDrawnText of the app whose menus are read

    def use_process(self, pid):
        if self.owner is not None and self.owner.pid == pid:
            return
        if self.owner is not None:
            self.owner.close()
        self.owner = OwnerDrawnText(pid) if pid else None

    def item_info(self, menu, i):
        info = MENUITEMINFOW(cbSize=c.sizeof(MENUITEMINFOW), fMask=MIIM_FTYPE | MIIM_DATA)
        if not self.read_item(menu, i, True, c.byref(info)):
            return None
        return info

    def describe(self, menu, i):
        """One line for debug logs: what Windows says about the item."""
        info = self.item_info(menu, i)
        if info is None:
            return f"{i}: 情報なし"
        line = f"{i}: 種類 0x{info.fType:x} データ 0x{info.dwItemData:x} 文字 「{self.raw_text(menu, i)}」"
        if self.owner is not None and info.dwItemData:
            dump = self.owner.read(info.dwItemData, 32)
            line += f" 先頭 {dump.hex(' ')}" if dump else " 先頭 読めない"
        return line

    def raw_text(self, menu, i):
        buf = c.create_unicode_buffer(512)
        if self.read_label(menu, i, buf, len(buf), BY_POSITION) and buf.value:
            return buf.value
        if self.owner is not None:
            info = self.item_info(menu, i)
            if info is not None and info.dwItemData:
                return self.owner.text(info.dwItemData)
        return ""

    def text(self, menu, i):
        return label(self.raw_text(menu, i), mnemonic=True)

    def enabled(self, menu, i):
        state = self.get_state(menu, i, BY_POSITION)
        return state != 0xffffffff and not state & DISABLED

    def by_position(self, menu):
        info = MENUINFO(cbSize=c.sizeof(MENUINFO), fMask=0x10)
        if not self.read_info(menu, c.byref(info)):
            raise RuntimeError("標準メニューの形式を確認できませんでした。")
        return bool(info.dwStyle & MNS_NOTIFYBYPOS)

    def visible_popup(self, menu):
        rect = w.RECT()
        return bool(self.read_rect(None, menu, 0, c.byref(rect))
                    and rect.left < rect.right and rect.top < rect.bottom)

    def contains_point(self, hwnd, menu, i, point):
        rect = w.RECT()
        if not self.read_rect(hwnd, menu, i, c.byref(rect)):
            return False
        x, y = point
        return rect.left <= x < rect.right and rect.top <= y < rect.bottom


def resolve_command(api, hwnd, path):
    menu = api.root(hwnd)
    if not menu:
        raise RuntimeError("対象ウィンドウに標準のWin32メニューバーがありません。")
    for depth, expected in enumerate(path):
        n = api.count(menu)
        if not 0 <= n <= MAX_ITEMS:
            raise RuntimeError("メニューの項目数が有効範囲外です。")
        hits = [i for i in range(n) if api.text(menu, i) == label(expected)]
        if len(hits) != 1:
            raise RuntimeError(f"メニュー項目「{expected}」が見つからないか複数あります。")
        i = hits[0]
        if not api.enabled(menu, i):
            raise RuntimeError(f"メニュー項目「{expected}」が無効です。")
        if api.by_position(menu):
            raise RuntimeError("この方式のWin32メニューは未対応です。")
        child = api.sub(menu, i)
        if depth + 1 == len(path):
            if child:
                raise RuntimeError("メニュー見出しではなく、実行する最後の項目まで指定してください。")
            cmd = api.command(menu, i)
            if not 1 <= cmd <= 0xffff:
                raise RuntimeError("有効なメニューコマンドを取得できませんでした。")
            return cmd
        if not child:
            raise RuntimeError(f"「{expected}」にサブメニューがありません。")
        menu = child
    raise RuntimeError("メニューの経路が空です。")


def post_command(hwnd, path, cancel):
    from .core import Stopped
    if cancel.is_set():
        raise Stopped()
    api = MenuAPI()
    command = resolve_command(api, hwnd, path)
    if cancel.is_set():
        raise Stopped()
    # A modal dialog can run its own message loop; do not wait for it to
    # close before the next script step can find it.
    if not api.post(hwnd, 0x0111, command, 0):
        raise RuntimeError("メニューコマンドを送れませんでした。対象アプリの権限を確認してください。")


def popup_path(api, hwnd, point, budget=.035):
    """Capture only from a visible standard popup; caller verifies its owner."""
    root = api.root(hwnd)
    if not root:
        return None
    seen = set()
    hits = []
    remaining = MAX_ITEMS
    deadline = monotonic() + budget

    def scan(menu, parents):
        nonlocal remaining
        if menu in seen or len(parents) >= MAX_DEPTH or remaining <= 0 or monotonic() >= deadline:
            return
        seen.add(menu)
        n = api.count(menu)
        if not 0 <= n <= remaining:
            remaining = 0
            return
        remaining -= n
        for i in range(n):
            if monotonic() >= deadline:
                return
            text = api.text(menu, i)
            if not text:
                continue
            path = [*parents, text]
            child = api.sub(menu, i)
            if child:
                if api.visible_popup(child):
                    scan(child, path)
            elif parents and api.contains_point(None, menu, i, point) and api.enabled(menu, i):
                hits.append(path)
    scan(root, [])
    if remaining <= 0 or len(hits) != 1 or monotonic() >= deadline:
        return None
    path = hits[0]
    if not valid_path(path) or any("${" in part for part in path):
        return None
    return path


MN_GETHMENU = 0x01E1


def popup_menu_of(popup):
    """HMENU shown by an open popup menu window (#32768), or 0."""
    user = c.WinDLL("user32", use_last_error=True)
    result = c.c_size_t()
    if not user.SendMessageTimeoutW(w.HWND(popup), MN_GETHMENU, c.c_size_t(0), c.c_ssize_t(0), 0x0002, 200,
                                    c.byref(result)):
        return 0
    return result.value


def popup_item_at(api, popup, point):
    """Label of the item under the point in an open popup menu ("印刷(&P)...").

    Some apps (秀丸) have no menu reachable from GetMenu and UI Automation
    shows no names inside the popup, but the popup window still holds a
    standard HMENU whose item text Windows can read.
    """
    menu = popup_menu_of(popup)
    if not menu:
        return ""
    n = api.count(menu)
    if not 0 < n <= MAX_ITEMS:
        return ""
    for i in range(n):
        if api.contains_point(None, menu, i, point):
            if api.sub(menu, i) or not api.enabled(menu, i):
                return ""
            text = api.raw_text(menu, i).split("\t", 1)[0].strip()
            return text if label(text, mnemonic=True) and "${" not in text else ""
    return ""
