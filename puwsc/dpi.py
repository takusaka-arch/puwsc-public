"""Keep Tk on the Windows system scaling; use physical pixels off the UI thread."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as wt
import sys


def configure_ui_dpi():
    """Call before Tk creates any windows, and before importing pywinauto."""
    if sys.platform == "win32":
        # Explicit system awareness also prevents libraries from changing the
        # process setting later. Tk sizes its fonts from the system DPI.
        user = c.WinDLL("user32")
        user.SetProcessDPIAware()


@contextmanager
def physical_pixels():
    user = c.WinDLL("user32", use_last_error=True)
    set_context = user.SetThreadDpiAwarenessContext
    set_context.argtypes = (wt.HANDLE,)
    set_context.restype = wt.HANDLE
    # Per-monitor aware v2; confined to this worker, never used for Tk.
    previous = set_context(c.c_void_p(-4))
    try:
        yield
    finally:
        if previous:
            set_context(previous)


def dpi_context():
    """Expose the current thread's awareness for the Windows regression test."""
    user = c.WinDLL("user32")
    get = user.GetThreadDpiAwarenessContext
    get.restype = wt.HANDLE
    return get()


def scaled_px(widget, px):
    """Scale fixed-pixel Tk layout sizes along with its point-sized fonts."""
    return round(px * widget.winfo_fpixels("1i") / 96)
