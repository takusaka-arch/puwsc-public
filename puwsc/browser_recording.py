"""Opt-in recording of foreground browser document URLs, never keystrokes."""
from collections import deque
from pathlib import PureWindowsPath
from queue import Queue
from threading import Event, Thread
from time import monotonic
from urllib.parse import urlsplit

from .recording import MAX_CLICKS, MAX_SECONDS, eligible_title
from .semantic import SemanticDesktop, windows_com

PROCESSES = {"msedge.exe": "edge", "chrome.exe": "chrome"}
PRIVATE_TITLES = ("inprivate", "incognito", "シークレット", "プライベート")


def safe_url(value):
    # Skip the whole URL rather than stripping parameters and changing what it opens.
    if (not isinstance(value, str) or not value or len(value) > 2000
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or any(ch in value for ch in ("?", "#", "${", "\\"))):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in {"http", "https"} and parts.hostname and "@" not in parts.netloc:
            return value
    except ValueError:
        pass
    return None


def browser_channel(desk, hwnd):
    if not hwnd or desk.w.GetClassName(hwnd) != "Chrome_WidgetWin_1":
        return None
    import win32api
    _, pid = desk.thread_process(hwnd)
    proc = win32api.OpenProcess(0x1000, False, pid)
    try:
        path = desk.proc.GetModuleFileNameEx(proc, 0)
    finally:
        proc.Close()
    return PROCESSES.get(PureWindowsPath(path).name.casefold())


def document_url(desk, hwnd):
    title = desk.w.GetWindowText(hwnd)
    if not eligible_title(title) or any(word in title.casefold() for word in PRIVATE_TITLES):
        return None
    # Find topmost visible Document nodes only; don't read page fields or nested frames.
    queue = deque([(desk.element(hwnd), 0)])
    documents = []
    budget = 100
    while queue and budget:
        node, depth = queue.popleft()
        budget -= 1
        if node.control_type == "Document":
            if node.visible:
                documents.append(node)
                if len(documents) > 1:
                    return None
        elif depth < 10:
            queue.extend((child, depth + 1) for child in node.children()[:100])
    if queue or len(documents) != 1:
        return None
    element = documents[0].element
    for pattern in ("Value", "LegacyIAccessible"):
        try:
            value = desk.get_iface(element, pattern).CurrentValue
        except desk.no_pattern:
            continue
        if value:  # A present but excluded URL should not fall back to another value.
            return safe_url(value)
    return None


class PageChanges:
    def __init__(self, preexisting):
        self.preexisting = set(preexisting)
        self.last = {}
        self.pending = None

    def observe(self, identity, channel, url):
        # Only accept a settled URL read twice from the same foreground window.
        sample = (identity, channel, url)
        if sample != self.pending:
            self.pending = sample
            return None
        if identity is None:
            return None
        if identity not in self.last and identity in self.preexisting:
            self.last[identity] = url
        if self.last.get(identity) == url:
            return None
        self.last[identity] = url
        return (channel, url) if url is not None else None


def page_steps(items):
    active = None
    steps = []
    for channel, url in items:
        if channel != active:
            steps.append({"op": "browser.open", "channel": channel, "timeout": 30})
            active = channel
        steps.append({"op": "web.goto", "url": url, "timeout": 30})
    return steps


class BrowserRecorder:
    def __init__(self):
        self.results = Queue()
        self.ready = Event()
        self.done = Event()
        self.stopped = Event()
        self.error = None

    def start(self):
        Thread(target=self._watch, daemon=True).start()

    def finish(self):
        self.stopped.set()

    def _watch(self):
        try:
            with windows_com():
                self._capture(SemanticDesktop())
        except Exception:
            self.error = "ブラウザーのページ移動を確認できませんでした。"
        finally:
            self.stopped.set()
            self.done.set()

    def _capture(self, desk):
        w = desk.w
        existing = []
        def baseline(hwnd, _):
            if w.GetClassName(hwnd) == "Chrome_WidgetWin_1":
                existing.append((hwnd, desk.thread_process(hwnd)[1]))
            return True
        # Only window identity is read for background windows; no background URLs.
        w.EnumWindows(baseline, None)
        changes = PageChanges(existing)
        self.ready.set()
        end = monotonic() + MAX_SECONDS
        count = 0
        while not self.stopped.is_set() and monotonic() < end and count < MAX_CLICKS:
            try:
                hwnd = w.GetForegroundWindow()
                channel = browser_channel(desk, hwnd)
                identity = (hwnd, desk.thread_process(hwnd)[1]) if channel else None
                url = document_url(desk, hwnd) if channel else None
                if w.GetForegroundWindow() == hwnd and not self.stopped.is_set():
                    if item := changes.observe(identity, channel, url):
                        self.results.put(item)
                        count += 1
                else:
                    changes.observe(None, None, None)
            except Exception:
                changes.observe(None, None, None)  # Window may close during a read.
            self.stopped.wait(.22)
