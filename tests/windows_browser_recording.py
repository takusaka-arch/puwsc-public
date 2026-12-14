"""Record a synthetic Edge navigation and replay it using packaged puwsc."""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

from puwsc.browser_recording import BrowserRecorder, page_steps
from puwsc.script import format_steps


def check(executable):
    import win32gui as w
    import win32process as proc
    from pywinauto import keyboard

    locations = (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
    edge = next((Path(p) / "Microsoft/Edge/Application/msedge.exe" for p in locations
                 if p and (Path(p) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
    assert edge is not None, "Edge was not installed on the Windows build runner"
    visits = []
    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            visits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>Puwsc Recorder Fixture</title><p>Fixture</p>")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with TemporaryDirectory() as tmp:
            source = BrowserRecorder()
            url = f"http://127.0.0.1:{server.server_port}/recording"
            source.start()
            assert source.ready.wait(8), "Recorder did not start"
            browser = subprocess.Popen([str(edge), "--no-first-run", "--no-default-browser-check",
                                        f"--user-data-dir={Path(tmp) / 'profile'}",
                                        "--new-window", "about:blank"])
            hwnd = None
            try:
                end = monotonic() + 20
                while monotonic() < end:
                    current = w.GetForegroundWindow()
                    if current and w.GetClassName(current) == "Chrome_WidgetWin_1" and proc.GetWindowThreadProcessId(current)[1] == browser.pid:
                        hwnd = current
                        break
                    sleep(.1)
                assert hwnd, "Disposable Edge window did not enter the foreground"
                keyboard.send_keys("^l", vk_packet=False)
                keyboard.send_keys(url + "{ENTER}", vk_packet=False)
                item = source.results.get(timeout=20)
                assert item == ("edge", url), f"Did not record the expected fixture navigation: {item!r}"
                source.finish()
                assert source.done.wait(7), "Recorder did not stop"
            finally:
                source.finish()
                if hwnd and w.IsWindow(hwnd):
                    w.PostMessage(hwnd, 0x10, 0, 0)
                try:
                    browser.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    browser.kill()
                    browser.wait(timeout=8)
            script = Path(tmp) / "recorded.puws"
            script.write_text(format_steps(page_steps([item]) + [{"op": "browser.close"}]), encoding="utf-8")
            subprocess.run([str(executable), "--run", str(script)], check=True, timeout=65)
            assert visits.count("/recording") >= 2, "The recording did not navigate during playback"
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
