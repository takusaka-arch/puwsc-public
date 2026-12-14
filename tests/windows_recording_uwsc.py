"""Quick clicks that close their dialog are still recorded, and the recording runs as UWSC.

A person's click is short (down/up within ~50 ms): when the button closes its
dialog, UI Automation has nothing left to read. The recorder keeps what it saw
at button-down (control ID, caption, position) and the GUI writes UWSC.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from pywinauto import mouse
import win32gui as w

from puwsc.recording import Recorder
from puwsc.uwsc.recorded import to_uwsc

FIXTURE = Path(__file__).parent / "fixtures" / "uwsc_dialogs.py"


def until(fn, message, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.08)
    raise AssertionError(message)


def find(title):
    hits = []
    w.EnumWindows(lambda h, _: hits.append(h) if w.GetWindowText(h) == title and w.IsWindowVisible(h) else None, None)
    return hits[0] if hits else 0


def quick_click(x, y):
    mouse.move(coords=(x, y))
    time.sleep(.15)
    mouse.press(coords=(x, y))
    time.sleep(.03)
    mouse.release(coords=(x, y))


def center(hwnd):
    l, t, r, b = w.GetWindowRect(hwnd)
    return (l + r) // 2, (t + b) // 2


def close_all():
    for title in ("パスワードチェック", "制御装置一括処理"):
        h = find(title)
        if h:
            w.PostMessage(h, 0x0010, 0, 0)


def main(exe):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    python = pythonw if pythonw.exists() else Path(sys.executable)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "recorded.txt"
        proc = subprocess.Popen([str(python), str(FIXTURE), str(out)])
        recorder = Recorder()
        try:
            pw = until(lambda: find("パスワードチェック"), "password dialog did not open")
            w.SetForegroundWindow(pw)
            recorder.start()
            assert recorder.ready.wait(8), recorder.error
            quick_click(*center(w.GetDlgItem(pw, 102)))          # 実　行: closes this dialog at once
            batch = until(lambda: find("制御装置一括処理"), "batch dialog did not open")
            time.sleep(.5)
            lst = w.GetDlgItem(batch, 201)
            l, t, r, _ = w.GetWindowRect(lst)
            quick_click((l + r) // 2, t + 8)                       # first list row: by position
            quick_click(*center(w.GetDlgItem(batch, 202)))         # 追　加　>>
            quick_click(*center(w.GetDlgItem(batch, 1)))           # OK
            until(lambda: out.exists(), "fixture did not write its result")
            recorder.finish()
            assert recorder.done.wait(5) and not recorder.error, recorder.error
            items = []
            while not recorder.results.empty():
                items.append(recorder.results.get_nowait())
            assert len(items) == 4 and all(items), items
            first = items[0][1]
            assert first["op"] == "app.action" and first["target"].get("id") == "102", first
            assert items[1][1]["op"] == "app.click_at", items[1]
            print("Recorded 4 quick clicks:", [a["op"] for _, a in items], flush=True)
        finally:
            recorder.finish()
            close_all()
            proc.wait(timeout=10)
        out.unlink()
        script = Path(d) / "recorded.uws"
        text = f'EXEC("{python} {FIXTURE} {out}")\n' + to_uwsc(items)
        print(text, flush=True)
        script.write_text(text, encoding="utf-8-sig")
        try:
            result = subprocess.run([str(Path(exe).resolve()), "--log-level", "debug", "--run", str(script)], timeout=90)
            assert result.returncode == 0, f"exit code {result.returncode}"
            until(lambda: out.exists() and out.read_text(encoding="utf-8") == ":A",
                  f"replay result {out.read_text(encoding='utf-8') if out.exists() else None!r}")
        finally:
            close_all()
    print("Quick clicks recorded and replayed as UWSC: OK")


if __name__ == "__main__":
    main(sys.argv[1])
