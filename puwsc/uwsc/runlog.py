"""Run logs: one appendable text file per run (or a file the user names)."""
from datetime import datetime
import os
from pathlib import Path
import re
import sys
import threading
import time

LEVELS = {"error": 40, "warn": 30, "info": 20, "debug": 10}
_LABEL = {40: "ERROR", 30: "WARN ", 20: "INFO ", 10: "DEBUG"}


def log_dir():
    override = os.environ.get("PUWSC_LOG_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "puwsc" / "logs"
    return Path.home() / ".local" / "share" / "puwsc" / "logs"


def default_log_path(script_name, now=None):
    """%LOCALAPPDATA%\\puwsc\\logs\\YYYYMMDD_HHMMSS_<script>.log"""
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", str(script_name)).strip("._") or "script"
    return log_dir() / f"{stamp}_{name}.log"


def normalize_level(level):
    level = str(level or "info").strip().lower()
    return level if level in LEVELS else "info"


class RunLog:
    """Appends timestamped lines; every line is flushed so a crash keeps the log."""

    def __init__(self, path, level="info"):
        self.path = Path(path)
        self.level_name = normalize_level(level)
        self.level = LEVELS[self.level_name]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "a", encoding="utf-8")
        self._lock = threading.Lock()
        self.started = time.monotonic()

    def enabled(self, level):
        return LEVELS[level] >= self.level

    def write(self, level, message):
        if not self.enabled(level) or self._f is None:
            return
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        lines = str(message).replace("\r\n", "\n").split("\n")
        text = f"{stamp} [{_LABEL[LEVELS[level]]}] {lines[0]}\n" + "".join(f"    {x}\n" for x in lines[1:])
        with self._lock:
            self._f.write(text)
            self._f.flush()

    def error(self, message):
        self.write("error", message)

    def warn(self, message):
        self.write("warn", message)

    def info(self, message):
        self.write("info", message)

    def debug(self, message):
        self.write("debug", message)

    def elapsed(self):
        return time.monotonic() - self.started

    def close(self):
        with self._lock:
            if self._f is not None:
                self._f.close()
                self._f = None


def short(value, limit=200):
    """Compact repr of a value for DEBUG lines."""
    from .values import EMPTY
    if value is EMPTY:
        text = "EMPTY"
    elif isinstance(value, str):
        text = repr(value)
    elif isinstance(value, list):
        text = "[" + ", ".join(short(v, 40) for v in value[:10]) + (", …" if len(value) > 10 else "") + "]"
    else:
        text = str(value) if isinstance(value, (int, float, bool)) else f"<{type(value).__name__}>"
    return text if len(text) <= limit else text[:limit] + "…"
