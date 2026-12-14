"""The environment a UWSC program talks to (desktop, processes, dialogs, COM).

`Host` implements what is portable (sleep with cancel, logging, processes
via subprocess) and refuses the rest with a clear message. The Windows
implementation lives in `winhost.py`.
"""
import subprocess
import sys
import time

from .values import UwscRuntimeError


class Host:
    name = "generic"

    def __init__(self):
        self.rt = None

    def attach(self, rt):
        self.rt = rt

    def finish(self):
        pass

    def log(self, text):
        if self.rt is not None:
            self.rt.log(text)

    def warn(self, text):
        if self.rt is not None:
            self.rt.warn(text)

    def unsupported(self, what):
        raise UwscRuntimeError(f"{what} はこの環境（{self.name}）では使えません。Windows で実行してください")

    # ---- timing
    def sleep(self, seconds):
        cancel = self.rt.cancel if self.rt else None
        if cancel is None:
            time.sleep(seconds)
            return
        if cancel.wait(seconds):
            from .runtime import Stopped
            raise Stopped("中止しました")

    # ---- dialogs (CLI defaults: log and take the default answer)
    def msgbox(self, text, buttons):
        self.log(f"[MSGBOX] {text}")
        from .constants import CONSTANTS
        for name in ("BTN_OK", "BTN_YES", "BTN_RETRY", "BTN_IGNORE"):
            if buttons & CONSTANTS[name]:
                return CONSTANTS[name]
        return CONSTANTS["BTN_OK"]

    def input(self, message, default, mask):
        self.log(f"[INPUT] {message} -> {default!r}")
        return default

    def slctbox(self, kind, timeout, message, items):
        self.log(f"[SLCTBOX] {message}: {items}")
        return -1

    # ---- processes
    def doscmd(self, cmd, dontwait, show, unicode):
        if sys.platform == "win32":
            args = ["cmd.exe", "/U" if unicode else "/A", "/C", cmd]
        else:
            args = ["/bin/sh", "-c", cmd]
        return self._run(args, dontwait, "utf-16-le" if unicode else None)

    def powershell(self, cmd, dontwait, show, unicode):
        exe = "powershell.exe" if sys.platform == "win32" else "pwsh"
        return self._run([exe, "-NoProfile", "-Command", cmd], dontwait, None)

    def _run(self, args, dontwait, encoding):
        if dontwait:
            subprocess.Popen(args)
            return ""
        proc = subprocess.run(args, capture_output=True)
        data = proc.stdout + proc.stderr
        for enc in ([encoding] if encoding else []) + ["utf-8", "cp932"]:
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", "replace")

    def exec(self, cmd, sync, rect):
        self.unsupported("EXEC")

    def shexec(self, path, params):
        self.unsupported("SHEXEC")

    # ---- windows and input
    def getid(self, title, cls, wait):
        self.unsupported("GETID")

    def id_convert(self, value, line):
        self.unsupported("IDTOHND")

    def acw(self, wid, rect, wait):
        self.unsupported("ACW")

    def clkitem(self, wid, name, flags, check, num):
        self.unsupported("CLKITEM")

    def kbd(self, key, mode, ms):
        self.unsupported("KBD")

    def sckey(self, wid, keys):
        self.unsupported("SCKEY")

    def sendstr(self, wid, text, num, replace, uia):
        self.unsupported("SENDSTR")

    def getstr(self, wid, num, kind, mouse):
        self.unsupported("GETSTR")

    def getitem(self, wid, kind, num, disabled):
        self.unsupported("GETITEM")

    def status(self, wid, kinds):
        self.unsupported("STATUS")

    def ctrlwin(self, wid, cmd):
        self.unsupported("CTRLWIN")

    def chkbtn(self, wid, name, num):
        self.unsupported("CHKBTN")

    def btn(self, button, mode, x, y, ms):
        self.unsupported("BTN")

    def mmv(self, x, y, ms):
        self.unsupported("MMV")

    def mouseorg(self, wid, mode):
        self.unsupported("MOUSEORG")

    def getkeystate(self, key):
        self.unsupported("GETKEYSTATE")

    def getallwin(self, wid):
        self.unsupported("GETALLWIN")

    def getctlhnd(self, wid, name, num):
        self.unsupported("GETCTLHND")

    def peekcolor(self, x, y):
        self.unsupported("PEEKCOLOR")

    def screen_size(self):
        return (0, 0)

    def mouse_pos(self):
        return (0, 0)

    # ---- COM objects
    def createoleobj(self, name):
        self.unsupported("CREATEOLEOBJ")

    def getactiveoleobj(self, name):
        self.unsupported("GETACTIVEOLEOBJ")

    def get_member(self, obj, name):
        self.unsupported(f".{name}")

    def set_member(self, obj, name, value):
        self.unsupported(f".{name}")

    def call_method(self, obj, name, args):
        self.unsupported(f".{name}()")

    def get_index(self, obj, key):
        raise UwscRuntimeError("配列ではない値に添字を付けました")

    def iterate(self, obj):
        raise UwscRuntimeError("FOR IN に使えない値です")


class NullHost(Host):
    pass
