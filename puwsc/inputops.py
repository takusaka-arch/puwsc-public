"""Prepare direct input without a free-form keyboard DSL."""
import re

MODS = {"ctrl": "^", "alt": "%", "shift": "+"}
NAMED = {"ENTER", "TAB", "ESC", "SPACE", "BACKSPACE", "DELETE", "INSERT",
         "HOME", "END", "UP", "DOWN", "LEFT", "RIGHT", "PGUP", "PGDN"}

def key_sequence(keys):
    parts = [part.strip() for part in keys.split("+")]
    modifiers, key = [p.lower() for p in parts[:-1]], parts[-1].upper()
    if any(m not in MODS for m in modifiers) or len(set(modifiers)) != len(modifiers):
        raise ValueError("修飾キーはCtrl・Alt・Shiftのみです。例: Ctrl+S")
    if key in NAMED or re.fullmatch("F(?:[1-9]|1[0-2])", key):
        key = "{" + key + "}"
    elif re.fullmatch("[A-Z0-9]", key):
        key = key.lower()
    else:
        raise ValueError("キーを指定できません。例: Ctrl+S、Tab、F4")
    return "".join(MODS[m] for m in modifiers) + key

FOREGROUND_KEYS = frozenset({"TAB", "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "ESC",
                             "HOME", "END", "PGUP", "PGDN", "SPACE"})


def foreground_key_sequence(key):
    if key.upper() not in FOREGROUND_KEYS:
        raise ValueError("前面へのキー送信はTab・矢印・Enterなどの画面操作キーのみです。")
    return key_sequence(key)


def send_owned_foreground_key(proc, win32, process_id, focused, send, cancel, step):
    """Send one navigation key only into the live process launched by this run."""
    from .core import Stopped
    from .uwscontrols import AUTH
    sequence = foreground_key_sequence(step["keys"])
    if cancel.wait(step.get("delay_ms", 0) / 1000):
        raise Stopped()
    if proc is None or proc.poll() is not None:
        raise ForegroundDenied("この手順が起動したアプリが実行中ではありません。キーは送っていません。")
    message = "この手順が起動したアプリが前面にありません。キーは送っていません。"
    hwnd = win32.GetForegroundWindow()
    if not hwnd or process_id(hwnd) != proc.pid:
        raise ForegroundDenied(message)
    if AUTH.search(win32.GetWindowText(hwnd)):
        raise ForegroundDenied("認証画面にはキーを送りません。")
    element = focused()
    if element is None or element.CurrentProcessId != proc.pid:
        raise ForegroundDenied(message)
    if element.CurrentIsPassword:
        raise ForegroundDenied("パスワード欄にはキーを送りません。")
    if cancel.is_set():
        raise Stopped()
    if (proc.poll() is not None or win32.GetForegroundWindow() != hwnd or
            process_id(hwnd) != proc.pid):
        raise ForegroundDenied(message)
    send(sequence, pause=0.03, vk_packet=False)


class ForegroundDenied(RuntimeError):
    """Windows refused activation; direct mouse/keyboard input must not proceed."""


def activate_window(window, win32):
    hwnd = win32.GetAncestor(window.handle, 2)
    message = "対象ウィンドウを前面にできませんでした。入力は行っていません。"
    # Keep the child focused by Tab when the target already owns the foreground.
    if hwnd and win32.GetForegroundWindow() != hwnd:
        try:
            window.set_focus()
        except Exception as exc:
            raise ForegroundDenied(message) from exc
    if not hwnd or win32.GetForegroundWindow() != hwnd:
        raise ForegroundDenied(message)
    return hwnd


def check_point(window, hwnd, win32, x, y, space="window"):
    r = window.rectangle()
    if space == "screen":
        x, y = x - r.left, y - r.top
    if not (0 <= x < r.width() and 0 <= y < r.height()):
        raise ValueError("座標が対象ウィンドウの外です。")
    screen = (r.left + x, r.top + y)
    hit = win32.WindowFromPoint(screen)
    if not hit or win32.GetAncestor(hit, 2) != hwnd or win32.GetForegroundWindow() != hwnd:
        raise RuntimeError("座標に別の画面が重なっています。クリックは行っていません。")
    return screen


def match_window(candidates, title, class_name="", partial=False):
    filtered = [(hwnd, name) for hwnd, name, cls in candidates if not class_name or class_name.casefold() in cls.casefold()]
    exact = [hwnd for hwnd, name in filtered if name.casefold() == title.casefold()]
    matches = exact or ([hwnd for hwnd, name in filtered if title.casefold() in name.casefold()] if partial else [])
    if len(matches) > 1:
        raise RuntimeError("条件に合うウィンドウが複数あります。対象を絞ってください。")
    return matches[0] if matches else None

def pointer(mouse, win32, window, hwnd, cancel, step):
    from .core import Stopped
    space = step.get("space", "window")
    if "x" in step:
        screen = check_point(window, hwnd, win32, step["x"], step["y"], space)
    else:
        screen = check_point(window, hwnd, win32, *win32.GetCursorPos(), "screen")
    if cancel.is_set():
        raise Stopped()
    button = step["button"]
    if button == "touch":
        from .touch import tap
        def verify():
            if cancel.is_set():
                raise Stopped()
            check_point(window, hwnd, win32, *screen, "screen")
        tap(screen, verify)
    elif button == "wheel":
        mouse.move(coords=screen)
        if cancel.is_set():
            raise Stopped()
        check_point(window, hwnd, win32, *screen, "screen")
        mouse.scroll(coords=screen, wheel_dist=step["notches"])
    else:
        mouse.click(button=button, coords=screen)


def drag(mouse, win32, window, hwnd, cancel, step):
    from .core import Stopped
    button, space = step.get("button", "left"), step.get("space", "window")
    start = check_point(window, hwnd, win32, step["x"], step["y"], space)
    waypoints = []
    if "via_x" in step:
        waypoints.append((step["via_x"], step["via_y"], step["via_ms"]))
    waypoints.append((step["to_x"], step["to_y"], step.get("hold_ms", 0)))
    points = [check_point(window, hwnd, win32, x, y, space) for x, y, _ in waypoints]
    if cancel.is_set():
        raise Stopped()
    # Once down, always release, even if a waypoint becomes covered or we cancel.
    try:
        mouse.press(button=button, coords=start)
        last = start
        for (x, y, delay), point in zip(waypoints, points):
            if cancel.wait(delay / 1000):
                raise Stopped()
            if check_point(window, hwnd, win32, x, y, space) != point:
                raise RuntimeError("対象ウィンドウが移動したためドラッグを中止します。")
            if last != point:
                mouse.move(coords=point)
            last = point
    finally:
        mouse.release(button=button, coords=win32.GetCursorPos())
