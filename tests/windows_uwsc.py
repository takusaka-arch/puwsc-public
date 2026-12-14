"""Run a .uws written like a real maintenance script, as is, with the packaged EXE.

The fixture opens native #32770 dialogs. The script types a password with
KBD, presses buttons with CLKITEM, walks a list with GETITEM/ALL_ITEM_LIST,
waits with WHILE GETSTR(...,0) and finally ends the app with DOSCMD taskkill.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import win32gui as w

FIXTURE = Path(__file__).parent / "fixtures" / "uwsc_dialogs.py"


def find(title):
    hits = []
    w.EnumWindows(lambda h, _: hits.append(h) if w.GetWindowText(h) == title else None, None)
    return hits


def verify(exe):
    # First from source (console output shows the interpreter's log), then the packaged EXE.
    # The source run logs to the default folder, the EXE run to a file given with --log at debug level.
    import os
    logs = Path(os.environ["LOCALAPPDATA"]) / "puwsc" / "logs"
    before = set(logs.glob("*_maintenance.log")) if logs.exists() else set()
    run_once([sys.executable, "-m", "puwsc", "--run"], "source")
    created = set(logs.glob("*_maintenance.log")) - before
    assert len(created) == 1, f"default run log not created in {logs}: {created}"
    text = created.pop().read_text(encoding="utf-8")
    assert "[INFO ] 開始:" in text and "終了コード: 0" in text and "[DEBUG]" not in text, text
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "run.log"
        log.write_text("前回の内容\n", encoding="utf-8")
        run_once([str(Path(exe).resolve()), "--log", str(log), "--log-level", "debug", "--run"], "EXE")
        text = log.read_text(encoding="utf-8")
        assert text.startswith("前回の内容\n"), "log file must be appended to"
        for needle in ("[DEBUG]", "CLKITEM(", "DOSCMD(", "終了コード: 0"):
            assert needle in text, f"{needle} missing from debug log:\n{text}"
    print("Run logs (default folder and --log debug): OK")


def run_once(command, label):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    python = pythonw if pythonw.exists() else Path(sys.executable)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "result.txt"
        script = Path(d) / "maintenance.uws"
        source = f"""
// 実在の業務スクリプトと同じ書き方
winId = EXEC("{python} {FIXTURE} {out}")
KBD(VK_0, CLICK, 100)
KBD(VK_0, CLICK, 100)
KBD(VK_0, CLICK, 100)
KBD(VK_0, CLICK, 100)
CLKITEM(GETID("パスワードチェック","#32770"), "実　行", CLK_BTN)

DIM ID = GETID("制御装置一括処理","#32770", 10)
IF STATUS(ID, ST_CLASS) <> "#32770" THEN EXITEXIT 41

DIM cnt = GETITEM(ID, ITM_LIST, -1)
IF cnt <> 3 THEN EXITEXIT 42
KBD(VK_SHIFT, DOWN, 100)
FOR i = 0 TO cnt-1
    CLKITEM(ID, ALL_ITEM_LIST[i], CLK_LIST)
    CLKITEM(ID, "追　加　>>", CLK_BTN)
NEXT
KBD(VK_SHIFT, UP, 100)

CLKITEM(GETID("制御装置一括処理","#32770"), "OK", CLK_BTN)

//終了するまで待つ
DIM tries = 0
WHILE GETSTR(GETID("制御装置一括処理"),0) <> "OK"
  SLEEP(0.3)
  tries = tries + 1
  IF tries > 60 THEN EXITEXIT 43
WEND

pid = STATUS(ID, ST_PROCESS)
DOSCMD("taskkill /pid " + pid + " /f")
"""
        script.write_text(source, encoding="cp932")
        try:
            result = subprocess.run(command + [str(script)], timeout=90,
                                    cwd=Path(__file__).resolve().parent.parent)
            assert result.returncode == 0, f"{label}: exit code {result.returncode}"
            assert out.read_text(encoding="utf-8") == "0000:ABC", out.read_text(encoding="utf-8")
            for _ in range(50):
                if not find("制御装置一括処理"):
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("taskkill did not end the fixture")
        finally:
            for title in ("パスワードチェック", "制御装置一括処理"):
                for h in find(title):
                    w.PostMessage(h, 0x0010, 0, 0)
    print(f"UWSC-compatible run of the maintenance-style script ({label}): OK")


if __name__ == "__main__":
    verify(sys.argv[1])
