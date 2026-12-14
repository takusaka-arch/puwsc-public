"""Read-only selector picker: no typing, clicking, or screenshots."""
from collections import Counter
from itertools import islice
from queue import Empty, Queue
import sys
from threading import Thread

from .dpi import scaled_px

MAX_DEPTH = 12
MAX_NODES = 1000
UIA_TYPES = {
    "Button": "app.click", "CheckBox": "app.check", "RadioButton": "app.check",
    "Edit": "app.fill", "ComboBox": "app.select", "List": "app.select",
}
WIN32_CLASSES = {
    "Button": "app.click", "Edit": "app.fill", "ComboBox": "app.select", "ListBox": "app.select",
}

def windows(backend):
    from pywinauto import Desktop
    return [(w.handle, w.window_text()) for w in Desktop(backend=backend).windows(visible_only=True)
            if w.handle and w.window_text().strip()]

def enumerate_controls(backend, handle):
    from pywinauto import Desktop
    top = Desktop(backend=backend).window(handle=handle).wrapper_object()
    rows = []
    # Runtime resolution still refuses ambiguity, including controls outside this scan.
    controls = top.descendants(depth=MAX_DEPTH)
    if len(controls) > MAX_NODES:
        raise ValueError("項目が多すぎます。対象アプリで、操作したい小さい画面だけを開いてください。")
    for ctrl in islice(controls, MAX_NODES):
        info = ctrl.element_info
        if backend == "uia":
            kind = info.control_type
            raw_id = info.automation_id
            suggested = UIA_TYPES.get(kind)
        else:
            kind = info.class_name
            raw_id = info.control_id
            suggested = WIN32_CLASSES.get(kind)
        identifier = str(raw_id) if raw_id not in (None, "", 0, -1) else ""
        # Read the name and identifiers only, not the content of edit fields.
        name = "" if backend == "win32" and kind == "Edit" else (info.name or "")
        rows.append((name, identifier, kind, suggested))
    return selectors(rows)

def selectors(rows):
    """Return only usable, unique combinations from the visible scan results."""
    combos = Counter()
    def options(name, identifier, kind):
        opts = []
        if identifier and kind:
            opts.append({"id": identifier, "type": kind})
        if identifier and name and kind:
            opts.append({"id": identifier, "name": name, "type": kind})
        if name and kind:
            opts.append({"name": name, "type": kind})
        return opts
    for name, identifier, kind, _ in rows:
        combos.update(tuple(d.items()) for d in options(name, identifier, kind))
    out = []
    for name, identifier, kind, op in rows:
        if op is None:
            continue
        unique = next((d for d in options(name, identifier, kind) if combos[tuple(d.items())] == 1), None)
        if unique:
            out.append((name, identifier, kind, op, unique))
    return out

def open_picker(root, insert):
    import tkinter as tk
    from tkinter import ttk, messagebox
    if sys.platform != "win32":
        messagebox.showinfo("puwsc", "画面の部品を探す機能はWindows専用です。", parent=root)
        return
    dlg = tk.Toplevel(root)
    dlg.title("画面から操作対象を選ぶ")
    dlg.geometry(f"{scaled_px(dlg, 720)}x{scaled_px(dlg, 460)}")
    dlg.transient(root)
    dlg.grab_set()
    ui = ttk.Frame(dlg, padding=10)
    ui.pack(fill="both", expand=True)
    ttk.Label(ui, text="ウィンドウを選び、操作する部品を一覧から選んでください。対象アプリは変更しません。").pack(anchor="w")
    status = tk.StringVar(value="最初に検索方式とウィンドウを選びます。")
    bar = ttk.Frame(ui)
    bar.pack(fill="x", pady=6)
    backend = ttk.Combobox(bar, state="readonly", values=["uia", "win32"], width=8)
    backend.current(0); backend.pack(side="left")
    wins = ttk.Combobox(bar, state="readonly", width=42)
    wins.pack(side="left", fill="x", expand=True, padx=5)
    res = ttk.Treeview(ui, columns=("name","id","type","op"), show="headings", selectmode="browse")
    for col, title, width in (("name","部品名",195),("id","ID",145),("type","種類",130),("op","操作",120)):
        res.heading(col, text=title); res.column(col, width=width)
    res.pack(fill="both", expand=True)
    ttk.Label(ui, textvariable=status).pack(anchor="w", pady=5)

    data = {"windows": [], "controls": [], "chosen": None, "running": False}
    q = Queue()
    def clear():
        for key in res.get_children():
            res.delete(key)
        data["chosen"] = None
    def work(task, fn):
        if data["running"]:
            return
        data["running"] = True
        status.set("読み取り中…")
        def run():
            try:
                q.put((task, fn(), None))
            except Exception as exc:
                q.put((task, None, str(exc)))
        Thread(target=run, daemon=True).start()

    def refresh(*_):
        if data["running"]:
            return
        clear()
        wins.set("")
        wins.configure(values=[])
        data["windows"] = []
        b = backend.get()
        own = {root.winfo_id(), dlg.winfo_id()}
        work(("windows", b), lambda: [x for x in windows(b) if x[0] not in own and not x[1].startswith("puwsc") and x[1] != dlg_title])
    dlg_title = "画面から操作対象を選ぶ"

    def inspect():
        index = wins.current()
        if index < 0 or not data["windows"]:
            status.set("先にウィンドウを選んでください。")
            return
        if data["running"]:
            return
        clear()
        handle,title = data["windows"][index]
        if sum(t == title for _, t in data["windows"]) != 1:
            status.set("同じタイトルの画面が複数あります。対象以外を閉じてから再検索してください。")
            return
        b = backend.get()
        work(("controls", b, title, handle), lambda: enumerate_controls(b,handle))

    def save_selected():
        if not res.selection() or not data["chosen"] or data["running"]:
            return
        b,title = data["chosen"]
        row = data["controls"][int(res.selection()[0])]
        _,_,_,op,target = row
        step = {"op": op, "target": target}
        if op in {"app.fill","app.select"}:
            step["value"] = ""
        try:
            insert([{"op":"app.window","title":title,"backend":b,"scope":"desktop"},step])
            dlg.destroy()
        except (ValueError, TypeError) as exc:
            status.set(str(exc))

    def pump():
        if not dlg.winfo_exists():
            return
        try:
            task, value, error = q.get_nowait()
            data["running"] = False
            if error:
                status.set(error)
            elif task[1] != backend.get():
                refresh()
            elif task[0] == "windows":
                data["windows"] = value
                wins.configure(values=[f"{title} ({hwnd})" for hwnd,title in value])
                if value:
                    wins.current(0)
                status.set("ウィンドウを選び「部品を表示」。" if value else "対象ウィンドウがありません。")
            elif wins.current() < 0 or task[3] != data["windows"][wins.current()][0]:
                status.set("ウィンドウが切り替わったので、もう一度「部品を表示」を押してください。")
            else:
                data["chosen"] = (task[1],task[2])
                data["controls"] = value
                for i,(n,identifier,kind,op,_) in enumerate(value):
                    res.insert("", "end", iid=str(i), values=(n,identifier,kind,op))
                status.set(f"操作対象の候補: {len(value)} 件。入力・選択の場合は追加後にvalueを設定します。")
        except Empty:
            pass
        dlg.after(80,pump)
    ttk.Button(bar,text="再検索",command=refresh).pack(side="left")
    ttk.Button(bar,text="部品を表示",command=inspect).pack(side="left")
    ttk.Button(ui,text="選んだ部品を手順に追加",command=save_selected).pack(anchor="e")
    wins.bind("<<ComboboxSelected>>",lambda _:clear() if not data["running"] else None)
    backend.bind("<<ComboboxSelected>>",refresh)
    refresh()
    dlg.after(80,pump)
