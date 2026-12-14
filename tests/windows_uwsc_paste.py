"""EXEC waits until the launched app takes input; debug logs say what Ctrl+V pasted and where.

Run with the packaged EXE: text in the clipboard must arrive in the slow-starting
window, and the debug log must hold the full text; an image in the clipboard
must be logged as an image.
"""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

import win32clipboard as cb
import win32con as wc

FIXTURE = Path(__file__).parent / "fixtures" / "paste_target.py"
TEXT = "貼り付けテスト\r\n2行目の文字"


def set_clipboard(fmt, data):
    for _ in range(20):
        try:
            cb.OpenClipboard()
            break
        except Exception:
            time.sleep(0.1)
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(fmt, data)
    finally:
        cb.CloseClipboard()


def tiny_dib():
    header = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 16, 0, 0, 0, 0)
    return header + b"\xff\x00\x00" * 2 + b"\x00\x00" + b"\x00\xff\x00" * 2 + b"\x00\x00"


def run(exe, d, label, body="SCKEY(id, VK_CTRL, VK_V)\r\n"):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    python = pythonw if pythonw.exists() else Path(sys.executable)
    out = Path(d) / f"{label}.txt"
    log = Path(d) / f"{label}.log"
    script = Path(d) / f"{label}.uws"
    script.write_text(f'id = EXEC("{python} {FIXTURE} {out}")\r\n{body}SLEEP(1)\r\n', encoding="utf-8-sig")
    result = subprocess.run([str(Path(exe).resolve()), "--log", str(log), "--log-level", "debug", "--run", str(script)],
                            timeout=60)
    assert result.returncode == 0, f"{label}: exit code {result.returncode}"
    time.sleep(0.5)
    state = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"text": None}
    return state, log.read_text(encoding="utf-8")


def main(exe):
    # The test windows keep saving their state for a few seconds after a run ends.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        set_clipboard(wc.CF_UNICODETEXT, TEXT)
        state, log = run(exe, d, "text")
        assert "入力待ちになりました" in log and "貼り付けテスト" in log, log
        assert state["text"] == TEXT.replace("\r\n", "\n"), f"pasted {state!r}\n{log}"
        assert state["insert"] == state["end"], f"cursor not at the end after paste: {state}\n{log}"
        for needle in ("SCKEY: 送信先 「貼り付け先テスト」", "テキスト 15 文字:", "    2行目の文字"):
            assert needle in log, f"{needle} missing:\n{log}"
        print("EXEC waited for the slow window and Ctrl+V pasted the text: OK")
        # The user's script: paste, select all, copy, then paste over the selection.
        set_clipboard(wc.CF_UNICODETEXT, TEXT)
        body = ("SCKEY(id, VK_CTRL, VK_V)\r\nSCKEY(id, VK_CTRL, VK_A)\r\nSCKEY(id, VK_CTRL, VK_C)\r\nSLEEP(0.3)\r\n"
                "str = GETSTR(0)\r\nSLEEP(0.5)\r\nSCKEY(id, VK_CTRL, VK_V)\r\n")
        state, log = run(exe, d, "replace", body)
        assert state["text"] == TEXT.replace("\r\n", "\n"), f"replace-paste: {state!r}\n{log}"
        assert state["insert"] == state["end"], f"cursor not at the end after replacing paste: {state}\n{log}"
        assert "送信後のカーソル" in log, log
        print("Select all, copy and paste over the selection leaves the cursor at the end: OK")
        set_clipboard(wc.CF_DIB, tiny_dib())
        state, log = run(exe, d, "image")
        assert "貼り付けたクリップボードの内容: 画像 2×2" in log, log
        assert state["text"] == "", repr(state)
        print("Image in the clipboard is logged as an image: OK")


if __name__ == "__main__":
    main(sys.argv[1])
