"""Exercise the packaged runner on a disposable native Win32 list."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import win32api
import win32con as wc
import win32gui as w
from puwsc.uws import convert, read_uws
from puwsc.script import format_script


def fixture(title, flag):
    inst = win32api.GetModuleHandle(None)
    completed = []
    pointer_events = []

    def proc(hwnd, msg, wp, lp):
        if msg == wc.WM_COMMAND and wp == 101:
            i = w.SendMessage(listbox, wc.LB_GETCURSEL, 0, 0)
            if i >= 0:
                completed.append(["A", "B", "C"][i])
            if len(completed) == 3:
                Path(flag).write_text("".join(completed) + ":" + w.GetWindowText(input_box), encoding="utf-8")
                w.SetWindowText(edit, "OK")
                w.SetFocus(edit)
            return 0
        if msg == wc.WM_MBUTTONUP:
            pointer_events.append("middle")
            Path(flag + ".pointer").write_text(",".join(pointer_events), encoding="utf-8")
            return 0
        if msg == wc.WM_MOUSEWHEEL:
            delta = (wp >> 16) & 0xffff
            pointer_events.append(str(delta if delta < 0x8000 else delta - 0x10000))
            Path(flag + ".pointer").write_text(",".join(pointer_events), encoding="utf-8")
            return 0
        if msg == wc.WM_DESTROY:
            w.PostQuitMessage(0)
            return 0
        return w.DefWindowProc(hwnd, msg, wp, lp)

    cls = w.WNDCLASS()
    cls.hInstance, cls.lpszClassName, cls.lpfnWndProc = inst, "PuwscBatchFixture", proc
    atom = w.RegisterClass(cls)
    root = w.CreateWindow(atom, title, wc.WS_OVERLAPPEDWINDOW, 100, 100, 450, 300, 0, 0, inst, None)
    style = wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_TABSTOP
    listbox = w.CreateWindow("ListBox", "", style | wc.LBS_NOTIFY, 10, 15, 180, 100, root, 100, inst, None)
    w.CreateWindow("Button", "Append", style, 200, 15, 100, 35, root, 101, inst, None)
    edit = w.CreateWindow("Edit", "Pending", style | wc.ES_READONLY, 200, 65, 100, 35, root, 102, inst, None)
    input_box = w.CreateWindow("Edit", "seed", style, 200, 110, 100, 35, root, 103, inst, None)
    w.CreateWindow("Edit", "", style | wc.ES_PASSWORD, 200, 150, 100, 35, root, 104, inst, None)
    for item in ["A", "B", "C"]:
        w.SendMessage(listbox, wc.LB_ADDSTRING, 0, item)
    check = w.CreateWindow("Button", "Diagnostics", style | wc.BS_AUTOCHECKBOX,
                           200, 180, 120, 30, root, 105, inst, None)
    w.SendMessage(check, wc.BM_SETCHECK, wc.BST_CHECKED, 0)
    w.ShowWindow(root, wc.SW_SHOW)
    w.UpdateWindow(root)
    w.PumpMessages()


def verify(exe):
    with tempfile.TemporaryDirectory() as d:
        flag = Path(d) / "done.txt"
        title = f"puwsc batch {uuid.uuid4().hex[:8]}"
        p = subprocess.Popen([sys.executable, __file__, "--fixture", title, str(flag)])
        try:
            for _ in range(240):
                if w.FindWindow("PuwscBatchFixture", title):
                    break
                if p.poll() is not None:
                    raise AssertionError("Fixture exited")
                time.sleep(.05)
            else:
                raise AssertionError("Fixture did not open")
            query_source = f"""
ID = GETID("{title}", "PuwscBatchFixture")
count = GETITEM(ID, ITM_LIST, -1)
IF count <> 3 THEN n = 1 / 0
IF ALL_ITEM_LIST[2] <> "C" THEN n = 1 / 0
IF GETSTR(ID, 2) <> "seed" THEN n = 1 / 0
SENDSTR(ID, "日本語", 2, TRUE)
SENDSTR(ID, "-OK", 2)
IF GETSTR(ID, 2) <> "日本語-OK" THEN n = 1 / 0
"""
            plan = convert(query_source.encode())
            plan["steps"].extend([
                {"op": "app.window", "title": title, "class_name": "PuwscBatchFixture", "scope": "desktop"},
                {"op": "app.list_each", "target": {"type": "Button", "name": "Append"}, "timeout": 6},
                {"op": "app.wait_focused_text", "value": "OK", "interval": .2, "timeout": 6}])
            f = Path(d) / "plan.json"
            f.write_text(json.dumps(plan), encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=25, check=True)
            assert flag.read_text(encoding="utf-8") == "ABC:日本語-OK"
            sub = Path(d) / "child.uws"
            sub.write_text('SELECT PARAM_STR[0]\nCASE "ok"\nEXITEXIT 17\nDEFAULT\nEXITEXIT 18\nSELEND', encoding="utf-8")
            parent = Path(d) / "main.uws"
            parent.write_text('CALL child("OK")\nEXITEXIT 19', encoding="utf-8")
            f.write_text(json.dumps(read_uws(parent)), encoding="utf-8")
            result = subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=20)
            assert result.returncode == 17
            for refused in ['x = GETSTR(ID, 3)', 'SENDSTR(ID, "BLOCK", 3, TRUE)']:
                guarded = convert((f'ID = GETID("{title}", "PuwscBatchFixture")\n' + refused).encode())
                f.write_text(json.dumps(guarded), encoding="utf-8")
                result = subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=20)
                assert result.returncode == 2
            hwnd = w.FindWindow("PuwscBatchFixture", title)
            x, y = w.ClientToScreen(hwnd, (350, 200))
            pointer_source = f"""
ACW(GETID("{title}", "PuwscBatchFixture"))
x = {x}
y = {y}
BTN(MIDDLE, CLICK, x, y)
BTN(WHEEL, -2, x, y)
BTN(WHEEL, 1, x, y)
"""
            f.write_text(json.dumps(convert(pointer_source.encode())), encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=25, check=True)
            pointer_flag = Path(str(flag) + ".pointer")
            for _ in range(40):
                if pointer_flag.exists() and pointer_flag.read_text(encoding="utf-8") == "middle,-240,120":
                    break
                time.sleep(.05)
            else:
                raise AssertionError("Pointer events missing: " + (pointer_flag.read_text() if pointer_flag.exists() else "none"))
            window_source = f"""
ID = GETID("{title}", "PuwscBatchFixture")
IF STATUS(ID, ST_CLASS) <> "PuwscBatchFixture" THEN EXITEXIT 31
IF STATUS(ID, ST_TITLE) <> "{title}" THEN EXITEXIT 32
IF CHKBTN(ID, "Diagnostics") <> 1 THEN EXITEXIT 33
IF CHKBTN(ID, "Missing") <> -1 THEN EXITEXIT 34
CTRLWIN(ID, MAX)
IF NOT STATUS(ID, ST_MAXIMIZED) THEN EXITEXIT 35
CTRLWIN(ID, MIN)
IF NOT STATUS(ID, ST_ICON) THEN EXITEXIT 36
CTRLWIN(ID, NORMAL)
IF STATUS(ID, ST_ICON) OR STATUS(ID, ST_MAXIMIZED) THEN EXITEXIT 37
CTRLWIN(ID, HIDE)
IF STATUS(ID, ST_VISIBLE) THEN EXITEXIT 38
CTRLWIN(ID, SHOW)
IF NOT STATUS(ID, ST_VISIBLE) THEN EXITEXIT 39
CTRLWIN(ID, CLOSE)
WHILE STATUS(ID, ST_ISID)
    SLEEP(0.1)
WEND
"""
            f.write_text(json.dumps(convert(window_source.encode())), encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=25, check=True)
            assert p.wait(timeout=10) == 0
            (Path(d) / "files-test").mkdir()
            (Path(d) / "files-test" / "a2.csv").write_bytes("名前,値\r\n".encode("cp932"))
            (Path(d) / "files-test" / "a10.csv").write_bytes("次,値\r\n".encode("utf-16"))
            source = """
IF NOT FOPEN("files-test/a2.csv", F_EXISTS) THEN EXITEXIT 40
n = GETDIR("files-test", "*.csv")
IF n <> 2 OR GETDIR_FILES[0] <> "a2.csv" THEN EXITEXIT 41
id = FOPEN("files-test/a2.csv", F_READ)
IF FGET(id, F_LINECOUNT) <> 1 OR FGET(id, 1, 1) <> "名前" THEN EXITEXIT 42
FCLOSE(id)
id = FOPEN("files-test/result.txt", F_WRITE8B)
FPUT(id, "確認済み")
FCLOSE(id)
id = FOPEN("files-test/result.txt", F_READ OR F_WRITE)
FPUT(id, "追加")
IF FGET(id, F_LINECOUNT) <> 2 THEN EXITEXIT 43
FCLOSE(id)
"""
            f.write_text(json.dumps(convert(source.encode())), encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--run", str(f)], timeout=25, check=True)
            assert (Path(d) / "files-test" / "result.txt").read_bytes() == "確認済み\r\n追加\r\n".encode("utf-8-sig")
            commands = Path(d) / "one-line.puws"
            commands.write_text(
                '// 手書きのコマンドで、JSONを使わずに実行する\n'
                'PUWSC(1)\n'
                'IF_FILE_EXISTS("files-test/result.txt")\n'
                '    FILE_WAIT("files-test/result.txt", timeout=1)\n'
                'ELSE()\n'
                '    UWS_HALT(expr="70")\n'
                'END()\n', encoding="utf-8")
            subprocess.run([str(Path(exe).resolve()), "--check", str(commands)], timeout=15, check=True)
            subprocess.run([str(Path(exe).resolve()), "--run", str(commands)], timeout=15, check=True)
            commands.write_text(format_script(convert(b"EXITEXIT 73")), encoding="utf-8")
            result = subprocess.run([str(Path(exe).resolve()), "--run", str(commands)], timeout=15)
            assert result.returncode == 73
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=10)


if __name__ == "__main__":
    if sys.argv[1] == "--fixture":
        fixture(*sys.argv[2:])
    else:
        verify(sys.argv[1])
