from contextlib import nullcontext
import sys
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText

from . import demo
from .core import Stopped, execute, read_bytes, validate
from .flow import walk_steps
from .script import HEADER, TEXT_EXT, format_script, format_steps, load_workflow, parse_script
from .uws import decode_uws, read_uws
from .picker import open_picker
from .dpi import configure_ui_dpi, scaled_px
from .line_numbers import attach_line_numbers
from .recorder_gui import open_form_recorder, open_recorder, open_point_picker

def main(log_file=None, log_level="info"):
    """log_file: 実行ログの書き出し先（None なら既定フォルダに日時_スクリプト名.log、False なら書かない）。"""
    configure_ui_dpi()
    root = tk.Tk()
    root.title("puwsc - Windows向けRPA試作")
    width, height = scaled_px(root, 1060), scaled_px(root, 670)
    root.geometry(f"{width}x{height}")
    root.minsize(scaled_px(root, 720), scaled_px(root, 470))
    status = tk.StringVar(value="1行に1命令を書けます。スクリプトを開くか、ブラウザを試してください。")
    base = Path.cwd()
    uws_source = None
    opened = {"name": None}  # stem of the file in the editor, for the run log's file name
    server = None
    worker = None
    helper_dialog = None
    canceled = Event()
    messages = Queue()
    running = {"line": None, "active": False}  # UWSC run: line of the script that runs now

    bar = ttk.Frame(root, padding=(10, 8))
    bar.pack(fill="x")
    controls = ttk.Frame(root, padding=(10, 0))
    controls.pack(fill="x")
    ttk.Label(root, textvariable=status, padding=(10, 2)).pack(fill="x")
    pane = ttk.Panedwindow(root, orient="vertical")
    pane.pack(fill="both", expand=True, padx=10, pady=(0,10))
    source = ScrolledText(pane, wrap="none", undo=True)
    logs = ScrolledText(pane, wrap="word", height=8, state="disabled")
    gutter = attach_line_numbers(source)
    pane.add(source, weight=3)
    pane.add(logs, weight=1)

    def append(message):
        logs.configure(state="normal")
        logs.insert("end", message + "\n")
        logs.see("end")
        logs.configure(state="disabled")

    def put(text, *, readonly=False):
        gutter.clear()
        source.configure(state="normal")
        source.delete("1.0", "end")
        source.insert("1.0", text)
        source.edit_reset()
        if readonly:
            source.configure(state="disabled")

    def call(fn):
        if helper_dialog is not None and helper_dialog.winfo_exists():
            helper_dialog.lift()
            return
        try:
            fn()
        except (OSError, ValueError) as e:
            messagebox.showerror("puwsc", str(e), parent=root)

    def editor_controls():
        for button in editable_only:
            button.configure(state="normal" if uws_source is None else "disabled")

    def editor_is_uwsc():
        if uws_source is not None:
            return True
        from .uwsc.analyze import looks_like_puws
        return not looks_like_puws(source.get("1.0", "end-1c"))

    def uwsc_report():
        from .uwsc.analyze import analyze_file, analyze_source
        if uws_source is not None:
            return analyze_file(uws_source[0])[1]
        return analyze_source(source.get("1.0", "end-1c"), base)[1]

    def current_plan():
        if uws_source is not None:
            path, data = uws_source
            return read_uws(path, source_bytes=data)
        return parse_script(source.get("1.0", "end-1c"))

    def open_file():
        nonlocal base, uws_source
        path = filedialog.askopenfilename(filetypes=[("スクリプト・旧手順", "*.puws *.uws *.json"), ("すべて", "*.*")])
        if not path:
            return
        f = Path(path)
        opened["name"] = f.stem
        suffix = f.suffix.casefold()
        if suffix == ".uws":
            f = f.resolve()
            data = read_bytes(f)
            put(decode_uws(data), readonly=True)
            uws_source = (f, data)
            base = f.parent
            editor_controls()
            status.set(f"UWSC原文: {f.name}（読み取り専用）。「実行」でUWSC互換モードのまま実行します。")
            return
        if suffix == TEXT_EXT:
            text = read_bytes(f).decode("utf-8-sig")
            put(text)
            status.set(f"開きました: {f.name}")
        else:
            payload = load_workflow(f)
            put(format_script(payload))
            rows = list(walk_steps(payload["steps"]))
            n = sum(x["op"] == "unsupported" for x in rows)
            manual_count = sum(x["op"] == "manual.pause" for x in rows)
            status.set(f"スクリプトに変換（未対応 {n} 行、手動ログイン待ち {manual_count} 箇所）。元ファイルは未変更です。")
        base = f.parent
        uws_source = None
        editor_controls()

    def save_file():
        nonlocal base
        text = source.get("1.0", "end-1c")
        if editor_is_uwsc():
            # UWSC text is kept as a .uws file (UTF-8 with BOM, which UWSC also reads).
            from .uwsc.parser import parse as parse_uwsc
            parse_uwsc(text)
            path = filedialog.asksaveasfilename(defaultextension=".uws", filetypes=[("UWSC スクリプト", "*.uws")])
            if path:
                f = Path(path)
                if f.suffix.casefold() != ".uws":
                    raise ValueError(".uwsを指定してください。")
                body = text.replace("\r\n", "\n").rstrip("\n") + "\n"
                # Written as bytes so Windows does not turn CRLF into CR CR LF.
                f.write_bytes(("\ufeff" + body.replace("\n", "\r\n")).encode("utf-8"))
                base = f.parent
                status.set(f"保存済み: {f.name}")
            return
        parse_script(text)
        path = filedialog.asksaveasfilename(defaultextension=TEXT_EXT,
                                            filetypes=[("puwsc スクリプト", "*.puws")])
        if path:
            f = Path(path)
            if f.suffix.casefold() != TEXT_EXT:
                raise ValueError(".puwsを指定してください。")
            if base.resolve() != f.parent.resolve():
                if not messagebox.askokcancel("保存先の確認", "相対パスを参照する基準フォルダが、保存先に変わります。新しい場所に保存しますか？", parent=root):
                    return
            f.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
            base = f.parent
            status.set(f"保存済み: {f.name}")

    def check():
        if editor_is_uwsc():
            from .uwsc.analyze import format_report
            append(format_report(uwsc_report()))
            return
        rs = validate(current_plan())
        append(f"事前チェック合格: {len(rs)} 手順。まだ実行していません。")

    def sample():
        nonlocal server, base, uws_source
        if server is None:
            server, demo_url = demo.serve()
        else:
            demo_url = f"http://127.0.0.1:{server.server_port}/"
        put(format_script(demo.plan(demo_url, combo.get())))
        uws_source = None
        base = Path.cwd()
        editor_controls()
        status.set("サンプルを読み込みました。「実行」で、このPC内の検証用ページを操作します。")

    def insert_steps(steps):
        text = source.get("1.0", "end-1c")
        parse_script(text)
        suffix = format_steps(steps)
        addition = ("" if not text or text.endswith("\n") else "\n") + suffix
        parse_script(text + addition)
        source.edit_separator()
        source.insert("end-1c", addition)
        source.edit_separator()
        status.set(f"末尾に {len(steps)} 命令を追加しました。「事前チェック」で確認してください。")

    def pick():
        nonlocal helper_dialog
        helper_dialog = open_point_picker(root, insert_steps, lambda: open_picker(root, insert_steps))

    def insert_recorded(items):
        """Recorded clicks become UWSC unless the editor already holds puwsc commands."""
        from .uwsc.recorded import is_blank_editor, to_uwsc
        text = source.get("1.0", "end-1c")
        blank = is_blank_editor(text)
        if not blank and not editor_is_uwsc():
            return False
        if uws_source is not None:
            return False  # an opened .uws is read-only
        script = to_uwsc(items)
        source.edit_separator()
        if blank:
            source.delete("1.0", "end")
            source.insert("1.0", script)
        else:
            source.insert("end-1c", ("" if text.endswith("\n") else "\n") + script)
        source.edit_separator()
        status.set(f"録画した {len(items)} 件の操作をUWSCとして追加しました。「事前チェック」で確認してください。")
        return True

    def record():
        nonlocal helper_dialog
        helper_dialog = open_recorder(root, insert_steps, insert_recorded)

    def run_uwsc(path=None):
        nonlocal worker
        from .uwsc.analyze import format_report
        report = uwsc_report()
        text = None if path is not None else source.get("1.0", "end-1c")
        directory = base
        note = "" if not report["unsupported"] else "\n\n" + format_report(report)
        name = path.name if path is not None else "エディターのスクリプト"
        if not messagebox.askokcancel(
                "実行前の確認",
                f"{name} をUWSC互換モードで実行します。元のUWSCと同じく、キー入力・DOSCMD・ファイル操作などを制限なしで行います。"
                "実行中はマウスやキーボードを操作しないでください。" + note, parent=root):
            return
        channel = combo.get() or None
        level = current_log_level()
        canceled.clear()
        status.set("実行中（UWSC互換モード）")
        gutter.clear()
        # The highlighted line must match the text that runs, so the editor is locked while running.
        source.configure(state="disabled")
        running.update(line=None, active=True)

        def on_line(no):
            running["line"] = no
        stop_btn.configure(state="normal")
        for btn in locked:
            btn.configure(state="disabled")

        def work():
            from .uwsc import run_uws, run_uws_source
            from .uwsc.runtime import Stopped as UwscStopped
            try:
                ctx = nullcontext()
                if sys.platform == "win32":
                    # COM (Excel など) needs the worker thread to be initialised.
                    from .semantic import windows_com
                    ctx = windows_com()
                with ctx:
                    if path is not None:
                        code = run_uws(path, log=lambda m: messages.put(str(m)), cancel=canceled, browser=channel,
                                       log_file=log_file, log_level=level, on_log_open=announce_log,
                                       on_line=on_line)
                    else:
                        code = run_uws_source(text, directory, log=lambda m: messages.put(str(m)),
                                              cancel=canceled, browser=channel, log_file=log_file,
                                              name=opened["name"] or "editor",
                                              log_level=level, on_log_open=announce_log, on_line=on_line)
                if code:
                    messages.put(f"終了コード: {code}")
                messages.put(("完了", True))
            except UwscStopped:
                messages.put(("停止しました。完了済みの操作は取り消されません。", False))
            except Exception as e:
                messages.put((str(e), False, getattr(e, "line", None) or running["line"] or None))
        worker = Thread(target=work, daemon=True)
        worker.start()

    def record_form():
        nonlocal helper_dialog
        helper_dialog = open_form_recorder(root, insert_steps)

    def current_log_level():
        from .uwsc.runlog import normalize_level
        value = level_combo.get()
        return normalize_level(value if isinstance(value, str) else log_level)

    def announce_log(path):
        messages.put(f"実行ログ: {path}")

    def run():
        nonlocal worker
        if uws_source is not None:
            return run_uwsc(uws_source[0])
        if editor_is_uwsc():
            return run_uwsc()
        plan = current_plan()
        steps = validate(plan)
        warning = ("\n\n強制終了を含みます。対象アプリの未保存のデータは失われることがあります。"
                   if any(s["op"] == "app.terminate" for s in walk_steps(steps)) else "")
        if not messagebox.askokcancel("実行前の確認", f"{len(steps)} 個の最上位の手順を実行します。分岐・繰り返しでは手順数が変わります。指定したアプリやページに変更を加えることがあります。" + warning, parent=root):
            return
        canceled.clear()
        status.set("実行中")
        stop_btn.configure(state="normal")
        for btn in locked:
            btn.configure(state="disabled")
        directory = base
        level = current_log_level()
        name = opened["name"] or "editor"
        def ask_manual(message):
            prompt = Event()
            answer = []
            messages.put(("manual", message, prompt, answer))
            while not prompt.wait(.15):
                if canceled.is_set():
                    return False
            return bool(answer and answer[0] and not canceled.is_set())

        def work():
            try:
                ctx = nullcontext()
                if sys.platform == "win32":
                    from .semantic import windows_com
                    ctx = windows_com()
                from .uwsc import open_runlog
                with ctx, open_runlog(name, log_file, level) as runlog:
                    def out(message):
                        messages.put(message)
                        if runlog and isinstance(message, str):
                            runlog.info(message)
                    if runlog:
                        announce_log(runlog.path)
                        runlog.info(f"開始: {opened['name'] or '(エディタ)'}")
                    try:
                        code = execute(plan, canceled, out, directory, manual=ask_manual)
                    except Stopped:
                        if runlog:
                            runlog.warn("ユーザーが中止しました")
                        raise
                    except Exception as e:
                        if runlog:
                            runlog.error(f"エラーで停止: {e}")
                        raise
                    if runlog:
                        runlog.info(f"終了コード: {code}  所要時間 {runlog.elapsed():.1f} 秒")
                    if code:
                        messages.put(f"終了コード: {code}")
                messages.put(("完了", True))
            except Stopped:
                messages.put(("停止しました。完了済みの操作は取り消されません。", False))
            except Exception as e:
                messages.put((str(e), False))
        worker = Thread(target=work, daemon=True)
        worker.start()

    def stop():
        if worker is not None and worker.is_alive():
            canceled.set()
            status.set("停止待ち（現在の操作が返ってから停止）")

    def pump():
        if running["active"] and running["line"]:
            gutter.set_current(running["line"])
            status.set(f"実行中（UWSC互換モード） {running['line']}行目")
        try:
            while True:
                msg = messages.get_nowait()
                if isinstance(msg, tuple) and len(msg) == 4 and msg[0] == "manual":
                    _, text, prompt, answer = msg
                    status.set("手動操作待ち")
                    # Non-modal prompt: switching to another desktop app remains possible.
                    wait = tk.Toplevel(root)
                    wait.title("手動操作待ち")
                    ttk.Label(wait, text=text, wraplength=440, padding=12).pack(fill="x")
                    row = ttk.Frame(wait, padding=8); row.pack(fill="x")
                    def finish(ok, w=wait, ev=prompt, result=answer):
                        if w.winfo_exists():
                            w.destroy()
                        result.append(ok)
                        ev.set()
                        if ok:
                            status.set("実行中")
                    def monitor(w=wait, done=finish, ev=prompt):
                        if w.winfo_exists():
                            if canceled.is_set() and not ev.is_set():
                                done(False)
                            else:
                                w.after(100,monitor)
                    ttk.Button(row,text="続行",command=lambda f=finish:f(True)).pack(side="left")
                    ttk.Button(row,text="中止",command=lambda f=finish:f(False)).pack(side="left")
                    wait.protocol("WM_DELETE_WINDOW",lambda f=finish:f(False))
                    wait.after(100,monitor)
                elif isinstance(msg, tuple):
                    status.set("完了" if msg[1] else "停止")
                    if not msg[1]:
                        append(msg[0])
                    if running["active"]:
                        running["active"] = False
                        if msg[1]:
                            gutter.clear()
                        elif len(msg) > 2 and msg[2]:
                            gutter.set_error(msg[2])
                            status.set(f"エラーで停止（{msg[2]}行目）")
                        elif running["line"]:
                            gutter.set_current(running["line"])
                            status.set(f"停止（{running['line']}行目）")
                        source.configure(state="disabled" if uws_source is not None else "normal")
                    stop_btn.configure(state="disabled")
                    for btn in locked:
                        btn.configure(state="normal")
                    editor_controls()
                else:
                    append(msg)
        except Empty:
            pass
        root.after(80, pump)

    def closing():
        if helper_dialog is not None and helper_dialog.winfo_exists():
            helper_dialog.lift()
            return
        if worker is not None and worker.is_alive():
            stop()
            return
        if server is not None:
            server.shutdown()
            server.server_close()
        root.destroy()

    put(HEADER + "PUWSC(1)\n\n")
    locked = []
    editable_only = []
    for title, action in (("スクリプトを開く", open_file), ("スクリプトを保存", save_file), ("事前チェック", check), ("実行", run), ("画面から追加", pick), ("操作を録画", record), ("フォーム送信を録画", record_form), ("ブラウザを試す", sample)):
        row = controls if action in (pick, record, record_form, sample) else bar
        btn = ttk.Button(row, text=title, command=lambda f=action: call(f))
        btn.pack(side="left", padx=(0, 4))
        locked.append(btn)
        if action in (save_file, pick, record, record_form):
            editable_only.append(btn)
    combo = ttk.Combobox(controls, values=["edge", "chrome"], width=8, state="readonly")
    combo.current(0)
    combo.pack(side="left", padx=(0, 4))
    ttk.Label(controls, text="ログ").pack(side="left", padx=(8, 2))
    levels = ["error", "warn", "info", "debug"]
    level_combo = ttk.Combobox(controls, values=levels, width=6, state="readonly")
    level_combo.current(levels.index(log_level) if log_level in levels else 2)
    level_combo.pack(side="left", padx=(0, 4))
    stop_btn = ttk.Button(bar, text="停止", state="disabled", command=stop)
    stop_btn.pack(side="right")
    root.protocol("WM_DELETE_WINDOW", closing)
    root.after(80, pump)
    root.mainloop()
