"""Exercise a real native menu and its dialog without activating or clicking it."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import sys
import uuid

import win32gui
from puwsc.native_menu import MenuAPI, resolve_command


def wait_for(fn):
    until = time.monotonic() + 12
    while time.monotonic() < until:
        value = fn()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError("Native fixture did not appear")


def run(exe):
    title = f"puwsc native menu {uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as tmp:
        flag = Path(tmp) / "native.txt"
        fixture = Path(__file__).with_name("fixtures") / "native_menu_target.py"
        proc = subprocess.Popen([sys.executable, str(fixture), title, str(flag)])
        try:
            hwnd = wait_for(lambda: win32gui.FindWindow("PuwscNativeFixture", title))
            assert resolve_command(MenuAPI(), hwnd, ["検索", "検索"]) == 4101
            plan = {"version": 1, "steps": [
                {"op": "app.window", "title": title, "backend": "win32", "scope": "desktop"},
                {"op": "app.menu", "path_labels": ["検索", "検索"]},
                {"op": "app.window", "title": title + " dialog", "scope": "same_process"}
            ]}
            file = Path(tmp) / "menu.json"
            file.write_text(json.dumps(plan), encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--run", str(file)], timeout=30, check=True)
            assert flag.read_text() == "opened"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    run(sys.argv[1])
