"""Run a playback browser in a helper that survives the script runner."""
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
from time import monotonic

LIMIT = 1_100_000
OPERATIONS = {"browser.open", "browser.close", "web.goto", "web.click", "web.fill",
              "web.select", "web.check", "web.wait"}


def send(sock, value):
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if len(data) >= LIMIT:
        raise ValueError("ブラウザー操作のデータが大きすぎます。")
    sock.sendall(data + b"\n")


def receive(stream):
    data = stream.readline(LIMIT)
    if not data:
        raise EOFError()
    if data[-1:] != b"\n":
        raise ValueError("ブラウザー操作の通信が不完全です。")
    return json.loads(data)


class PlaybackBrowser:
    """The only externally accessible connection is authenticated loopback IPC."""
    def __init__(self):
        self.sock = self.stream = None

    def _start(self):
        token = secrets.token_hex(32)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(4)
            listener.settimeout(.4)
            port = listener.getsockname()[1]
            argv = [sys.executable]
            if not getattr(sys, "frozen", False):
                argv += ["-m", "puwsc"]
            env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1",
                   "PUWSC_BROWSER_WORKER": f"{port}:{token}"}
            kwargs = {"creationflags": subprocess.DETACHED_PROCESS} if sys.platform == "win32" else {"start_new_session": True}
            worker = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
            deadline = monotonic() + 20
            while monotonic() < deadline and worker.poll() is None:
                try:
                    sock, _ = listener.accept()
                except TimeoutError:
                    continue
                sock.settimeout(1)
                stream = sock.makefile("rb")
                try:
                    ok = receive(stream)
                    if isinstance(ok, str) and hmac.compare_digest(ok, token):
                        self.sock, self.stream = sock, stream
                        return
                except (OSError, ValueError, EOFError):
                    pass
                stream.close()
                sock.close()
        raise RuntimeError("再生用ブラウザーの起動処理に接続できませんでした。")

    def run(self, step, timeout):
        op = step["op"]
        if op == "browser.open":
            self.close()   # Retain any previously opened browser.
            self._start()
        if self.sock is None:
            raise RuntimeError("先にBROWSER_OPENが必要です。")
        self.sock.settimeout(timeout + 15)
        try:
            send(self.sock, [step, timeout])
            reply = receive(self.stream)
        except (OSError, EOFError) as exc:
            raise RuntimeError("再生用ブラウザーとの接続が切れました。") from exc
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "ブラウザー操作を実行できませんでした。"))
        if op == "browser.close":
            self.close()

    def close(self):
        """Release control only. The helper leaves the window open."""
        if self.stream is not None:
            self.stream.close()
            self.sock.close()
            self.stream = self.sock = None


def _keep_visible(driver):
    """Pump Playwright's events until the user closes the replay window."""
    while driver.context is not None:
        try:
            pages = driver.context.pages
            if not pages:
                return
            pages[0].wait_for_timeout(300)
        except Exception:
            if not any(not p.is_closed() for p in driver.context.pages):
                return


def worker_main(spec):
    from .drivers import BrowserDriver
    if not re.fullmatch(r"[0-9]{1,5}:[0-9a-f]{64}", spec):
        return 2
    port, token = spec.split(":")
    if not 1 <= int(port) <= 65535:
        return 2
    driver = BrowserDriver()
    opened = False
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=10) as sock:
            send(sock, token)
            sock.settimeout(None)
            with sock.makefile("rb") as stream:
                while True:
                    step, timeout = receive(stream)
                    op = step["op"]
                    if (op not in OPERATIONS or type(timeout) not in (int, float)
                            or not .1 <= timeout <= 120 or (op == "browser.open") == opened):
                        raise ValueError("ブラウザー操作の順序または引数が不正です。")
                    try:
                        driver.run(step, timeout)
                    except Exception as exc:
                        send(sock, {"ok": False, "error": str(exc)[:1000]})
                        if not opened:
                            return 2
                    else:
                        opened = op != "browser.close"
                        send(sock, {"ok": True})
                        if not opened:
                            return 0
    except (OSError, EOFError, ValueError):
        if opened:
            _keep_visible(driver)
    finally:
        driver.close()
    return 0
