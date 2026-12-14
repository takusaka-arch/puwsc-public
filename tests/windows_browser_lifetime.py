"""Ensure a replay browser survives the packaged CLI and only explicit closes it."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import win32gui as w


def find_title(title):
    found = []
    def collect(hwnd, _):
        if w.IsWindowVisible(hwnd) and title in w.GetWindowText(hwnd) and w.GetClassName(hwnd) == "Chrome_WidgetWin_1":
            found.append(hwnd)
        return True
    w.EnumWindows(collect, None)
    return found


def check(exe):
    token = "PuwscLifetime" + uuid4().hex[:12]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<title>{token}{self.path[1:]}</title><p>Fixture</p>".encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with TemporaryDirectory() as folder:
            script = Path(folder) / "browser.puws"
            def run(path, close=False):
                source = f'BROWSER_OPEN("edge", timeout=30)\nWEB_GOTO("http://127.0.0.1:{server.server_port}/{path}")\n'
                if close:
                    source += "BROWSER_CLOSE()\n"
                script.write_text(source, encoding="utf-8")
                subprocess.run([str(exe), "--run", str(script)], timeout=90, check=True)

            run("keep")
            deadline = monotonic() + 7
            while not find_title(token + "keep") and monotonic() < deadline:
                sleep(.1)
            assert find_title(token + "keep"), "Replay browser closed when the runner exited"
            run("explicit", close=True)
            assert not find_title(token + "explicit"), "Explicit close did not close its own browser"
            assert find_title(token + "keep"), "Explicit close also closed a previous retained window"
    finally:
        for hwnd in find_title(token):
            w.PostMessage(hwnd, 0x10, 0, 0)
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
