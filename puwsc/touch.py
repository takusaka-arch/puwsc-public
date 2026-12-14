"""Single-finger tap using the Windows touch API, never a mouse fallback."""
import ctypes as c
import time


class _Point(c.Structure):
    _fields_ = [("x", c.c_int32), ("y", c.c_int32)]


class _Rect(c.Structure):
    _fields_ = [(name, c.c_int32) for name in ("left", "top", "right", "bottom")]


class _Pointer(c.Structure):
    _fields_ = ([(name, c.c_uint32) for name in ("type", "id", "frame", "flags")]
                + [("source", c.c_void_p), ("target", c.c_void_p)]
                + [(name, _Point) for name in ("position", "himetric", "raw", "raw_himetric")]
                + [("time", c.c_uint32), ("history", c.c_uint32), ("data", c.c_int32),
                   ("keys", c.c_uint32), ("performance", c.c_uint64), ("button_change", c.c_uint32)])


class _Touch(c.Structure):
    _fields_ = [("pointer", _Pointer), ("flags", c.c_uint32), ("mask", c.c_uint32),
                ("contact", _Rect), ("raw_contact", _Rect), ("orientation", c.c_uint32),
                ("pressure", c.c_uint32)]


_DOWN = 0x00010000 | 0x00000002 | 0x00000004
_UP = 0x00040000
_CANCELED = 0x00008000


def _api():
    user = c.WinDLL("user32", use_last_error=True)
    init = user.InitializeTouchInjection
    init.argtypes = [c.c_uint32, c.c_uint32]
    init.restype = c.c_int32
    inject = user.InjectTouchInput
    inject.argtypes = [c.c_uint32, c.POINTER(_Touch)]
    inject.restype = c.c_int32
    if not init(1, 3):  # One contact; never render touch feedback.
        raise RuntimeError(f"Windowsのタッチ入力を開始できません（{c.get_last_error()}）。")
    return inject


def tap(point, verify, api=_api, sleep=time.sleep, error_code=None):
    try:
        inject = api()
    except (OSError, AttributeError) as exc:
        raise RuntimeError("このWindows環境ではタッチ入力を利用できません。") from exc
    get_error = error_code or getattr(c, "get_last_error", lambda: 0)
    info = _Touch()
    info.pointer.type = 2  # PT_TOUCH
    info.pointer.id = 1
    info.pointer.position = _Point(*point)
    x, y = point
    info.mask = 1  # TOUCH_MASK_CONTACTAREA
    info.contact = _Rect(x-1, y-1, x+1, y+1)
    def frame(flags, check=False):
        info.pointer.flags = flags
        for _ in range(4):
            if check:
                verify()
            if inject(1, c.byref(info)):
                return
            code = get_error()
            if code != 21:  # ERROR_NOT_READY: retry after the minimum frame interval.
                break
            sleep(.012)
        raise RuntimeError(f"Windowsにタッチ入力を送れませんでした（{code}）。")
    frame(_DOWN, check=True)
    try:
        sleep(.035)
        frame(_UP, check=True)
    except BaseException:
        try:
            frame(_UP | _CANCELED)
        except RuntimeError:
            pass
        raise
