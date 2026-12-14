"""Packaged Windows smoke test, with output independent of a console."""
import json
from pathlib import Path
from threading import Event

from .core import execute, validate
from .demo import plan, serve
from .drivers import BrowserDriver
from .dpi import configure_ui_dpi, dpi_context
from .uws import convert

def run(result_file, channel="edge"):
    result = {"ok": False, "log": []}
    try:
        configure_ui_dpi()
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        root.update_idletasks()
        try:
            awareness = dpi_context()
            initial_scale = float(root.tk.call("tk", "scaling"))
            from pywinauto import Desktop
            from .picker import selectors
            Desktop(backend="uia")
            if awareness != dpi_context() or initial_scale != float(root.tk.call("tk", "scaling")):
                raise RuntimeError("Windowsの画面倍率が操作ライブラリの読み込み時に変わりました。")
            result["log"].append("Windows DPI context and Tk scaling stay stable: OK")
        finally:
            root.destroy()
        if len(selectors([("OK","test","Button","app.click")])) != 1:
            raise RuntimeError("部品の抽出に失敗しました。")
        imported = validate(convert(b"""ACW(GETID("Demo", "ExampleClass"), 0, 0)
KBD(VK_TAB, CLICK, 50)
BTN(LEFT, DOWN, 12, 20, 0)
BTN(LEFT, UP, 18, 25, 0)
"""))
        if [s["op"] for s in imported] != ["app.window", "app.activate", "app.keys", "app.drag"]:
            raise RuntimeError(".uwsの変換テストに失敗しました。")
        result["log"].append("UWSC input conversion: OK")
        server, url = serve()
        try:
            steps = plan(url, channel)
            steps["steps"] = [
                {"op":"if.file_exists","path":"__puwsc_selftest_missing__","then":[],
                 "else":[{"op":"for.each","var":"test","items":["A","B"],"steps":[{"op":"sleep","seconds":0}]}]},
                *steps["steps"],
            ]
            steps["steps"][1]["timeout"] = 35
            execute(steps, Event(), result["log"].append, result_file.parent,
                    web_factory=lambda: BrowserDriver(headless=True))
            result["ok"] = True
        finally:
            server.shutdown()
            server.server_close()
    except Exception as exc:
        result["error"] = str(exc)
    result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 2
