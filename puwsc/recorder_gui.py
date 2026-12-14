"""Visible, opt-in recording and read-only pick under the cursor."""
import sys
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk

from .browser_recording import BrowserRecorder, page_steps
from .recording import Recorder, encode_actions, pick_under_pointer
from .dpi import scaled_px


def open_recorder(root, insert, insert_recorded=None):
    """insert_recorded(items) may take the raw recording (to write UWSC); it returns False to decline."""
    if sys.platform != "win32":
        messagebox.showinfo("puwsc", "操作録画はWindows専用です。", parent=root)
        return None
    dialog = tk.Toplevel(root)
    dialog.title("Windowsアプリの操作を録画")
    dialog.geometry(f"{scaled_px(dialog, 670)}x{scaled_px(dialog, 310)}")
    dialog.transient(root)
    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill="both", expand=True)
    wrap = scaled_px(dialog, 620)
    ttk.Label(frame, text="ウィンドウの選択は不要です。録画開始後に対象アプリを普段どおり左クリックしてください。", wraplength=wrap).pack(anchor="w")
    ttk.Label(frame, text="録画中は別のアプリへのクリックも対象です。キー入力や画面画像は記録しません。ログインや機密画面ではいったん録画を止めてください。", wraplength=wrap).pack(anchor="w", pady=(4, 10))
    browser = tk.BooleanVar(value=False)
    mode_btn = ttk.Checkbutton(frame, variable=browser, text="Edge / Chrome のページ移動を録画（左クリック録画とは別モード）")
    mode_btn.pack(anchor="w")
    ttk.Label(frame, text="ブラウザーモードは前面の表示先URLを記録します。ログイン・機密ページでは使わないでください。", wraplength=wrap).pack(anchor="w")
    status = tk.StringVar(value="「録画開始」を押してください。")
    ttk.Label(frame, textvariable=status, wraplength=wrap).pack(anchor="w", pady=8)
    bar = ttk.Frame(frame)
    bar.pack(fill="x", side="bottom")
    items = []
    ignored = 0
    recorder = None
    browser_result = False

    def start():
        nonlocal recorder, ignored, browser_result
        browser_result = browser.get()
        items.clear()
        ignored = 0
        add_btn.configure(state="disabled")
        start_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        status.set("録画を準備しています…")
        mode_btn.configure(state="disabled")
        recorder = BrowserRecorder() if browser_result else Recorder()
        recorder.start()

    def stop():
        if recorder:
            recorder.finish()
            status.set("録画終了を待っています…")
            stop_btn.configure(state="disabled")

    def add():
        if not items or recorder is not None:
            return
        if ignored and not messagebox.askokcancel("未記録の操作あり",
                f"{ignored} 件の操作を識別できませんでした。記録できた操作だけを追加しますか？", parent=dialog):
            return
        try:
            if browser_result or insert_recorded is None or not insert_recorded(list(items)):
                insert(page_steps(items) if browser_result else encode_actions(items))
        except ValueError as exc:
            status.set(str(exc))
        else:
            dialog.destroy()

    def close():
        if recorder:
            recorder.finish()
        dialog.destroy()

    def pump():
        nonlocal recorder, ignored
        if recorder:
            while not recorder.results.empty():
                item = recorder.results.get_nowait()
                if item:
                    items.append(item)
                else:
                    ignored += 1
            if isinstance(recorder, BrowserRecorder):
                if recorder.done.is_set():
                    status.set(recorder.error or (
                        f"録画終了。ページ移動 {len(items)} 件。追加後にURLを確認してください。" if items
                        else "録画終了。ページ移動が見つかりませんでした。公開URLを開いて、表示後少し待ってください。"))
                    recorder = None
                    add_btn.configure(state="normal" if items else "disabled")
                    start_btn.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    mode_btn.configure(state="normal")
                elif recorder.ready.is_set() and not recorder.stopped.is_set():
                    status.set(f"録画中 ● Edge / Chrome の前面ページ移動 {len(items)} 件。")
                dialog.after(75, pump)
                return
            estimated = getattr(recorder, "estimated", 0)
            count = (f"クリック検出 {recorder.detected} 件／記録 {len(items)} 件"
                     + (f"（うち位置で記録 {estimated} 件）" if estimated else "") + f"／識別できず {ignored} 件")
            if recorder.done.is_set():
                if recorder.error or recorder.overflow.is_set():
                    items.clear()
                    status.set(recorder.error or "操作が集中したため録画を破棄しました。")
                elif not recorder.detected:
                    status.set("録画終了。クリックが検出されませんでした。対象アプリを左クリックして試してください。")
                else:
                    status.set(f"録画終了。{count}。")
                recorder = None
                add_btn.configure(state="normal" if items else "disabled")
                start_btn.configure(state="normal")
                stop_btn.configure(state="disabled")
                mode_btn.configure(state="normal")
            elif recorder.ready.is_set() and not recorder.stopped.is_set():
                status.set(f"録画中 ●  {count}。止めるには puwsc に戻って「録画停止」。")
        dialog.after(75, pump)

    start_btn = ttk.Button(bar, text="録画開始", command=start)
    start_btn.pack(side="left", padx=(0, 5))
    stop_btn = ttk.Button(bar, text="録画停止", state="disabled", command=stop)
    stop_btn.pack(side="left")
    add_btn = ttk.Button(bar, text="手順に追加", state="disabled", command=add)
    add_btn.pack(side="right")
    ttk.Button(bar, text="閉じる", command=close).pack(side="right", padx=5)
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.after(75, pump)
    return dialog


def open_point_picker(root, insert, manual_picker):
    """Time-limited single pick; no global mouse or keyboard hook here."""
    if sys.platform != "win32":
        return manual_picker()
    dialog = tk.Toplevel(root)
    dialog.title("マウスで部品を指定")
    dialog.geometry(f"{scaled_px(dialog, 570)}x{scaled_px(dialog, 200)}")
    dialog.transient(root)
    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill="both", expand=True)
    status = tk.StringVar(value="「5秒後に取得」を押し、対象の部品にマウスを重ねます。クリックは不要です。")
    ttk.Label(frame, textvariable=status, wraplength=scaled_px(dialog, 530)).pack(fill="x")
    row = ttk.Frame(frame)
    row.pack(side="bottom", fill="x")
    preview = None
    q = Queue()

    def locate():
        nonlocal preview
        preview = None
        apply.configure(state="disabled")
        trigger.configure(state="disabled")
        manual.configure(state="disabled")

        def fetch():
            try:
                q.put(pick_under_pointer())
            except Exception:
                q.put(None)

        def poll():
            try:
                result = q.get_nowait()
            except Empty:
                dialog.after(75, poll)
                return
            nonlocal preview
            preview = result
            trigger.configure(state="normal")
            manual.configure(state="normal")
            if result:
                step = result[-1]
                selector = step.get("target", {})
                description = (" → ".join(step["path_labels"]) if step["op"] == "app.menu"
                               else selector.get("name") or selector.get("id"))
                status.set(f"取得: {result[0]['title']} / {description}。追加する前に確認してください。")
                apply.configure(state="normal")
            else:
                status.set("部品を識別できませんでした。もう一度試すか「一覧から選ぶ」を使ってください。")

        def tick(n):
            if n:
                status.set(f"{n}秒後にマウスの下の部品を取得します。クリックは不要です。")
                dialog.after(1000, lambda: tick(n - 1))
            else:
                status.set("部品を読み取っています…")
                Thread(target=fetch, daemon=True).start()
                dialog.after(75, poll)
        tick(5)

    def add():
        if preview:
            try:
                insert(preview)
            except ValueError as exc:
                status.set(str(exc))
            else:
                dialog.destroy()

    def advanced():
        dialog.destroy()
        manual_picker()

    trigger = ttk.Button(row, text="5秒後に取得", command=locate)
    trigger.pack(side="left")
    manual = ttk.Button(row, text="一覧から選ぶ", command=advanced)
    manual.pack(side="left", padx=6)
    apply = ttk.Button(row, text="手順に追加", command=add, state="disabled")
    apply.pack(side="right")
    ttk.Button(row, text="閉じる", command=dialog.destroy).pack(side="right", padx=6)
    return dialog


def open_form_recorder(root, insert):
    from .form_recording import FormRecorder, form_steps

    if sys.platform != "win32":
        messagebox.showinfo("puwsc", "フォーム録画はWindows専用です。", parent=root)
        return None
    dialog = tk.Toplevel(root)
    dialog.title("フォーム送信時の文字列を録画")
    dialog.transient(root)
    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill="both", expand=True)
    wrap = scaled_px(dialog, 580)
    ttk.Label(frame, text="専用ブラウザーでフォームを開きます。通常のPOST送信1回分の最終値だけを記録します。"
                         "入力途中やパスワードは記録しません。機密情報は入力しないでください。", wraplength=wrap).pack(anchor="w")
    url = ttk.Entry(frame, width=65)
    url.pack(fill="x", pady=(8, 4))
    combo = ttk.Combobox(frame, values=["edge", "chrome"], state="readonly", width=10)
    combo.current(0)
    combo.pack(anchor="w")
    status = tk.StringVar(value="フォームのURLを入力して「録画用ブラウザーを開く」を押してください。")
    ttk.Label(frame, textvariable=status, wraplength=wrap).pack(anchor="w", pady=8)
    controls = ttk.Frame(frame)
    controls.pack(fill="x")
    recorder = None

    def start():
        nonlocal recorder
        try:
            recorder = FormRecorder(url.get().strip(), combo.get())
        except ValueError as exc:
            status.set(str(exc))
            return
        start_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        url.configure(state="disabled")
        combo.configure(state="disabled")
        status.set("録画用ブラウザーを開いています…")
        recorder.start()

    def stop():
        if recorder is not None:
            recorder.stop.set()
            stop_btn.configure(state="disabled")
            status.set("終了しています…")

    def close():
        stop()
        dialog.destroy()

    def add():
        if recorder is None or not recorder.done.is_set() or recorder.result is None:
            return
        try:
            insert(form_steps(recorder.channel, recorder.result))
        except ValueError as exc:
            status.set(str(exc))
            return
        dialog.destroy()

    def pump():
        if recorder is not None:
            if recorder.done.is_set():
                stop_btn.configure(state="disabled")
                if recorder.result is not None:
                    add_btn.configure(state="normal")
                    status.set("録画終了。「手順に追加」で入力結果を表示します。保存する前に内容を確認してください。")
                else:
                    status.set(recorder.error or "対象のPOST送信を記録できませんでした。")
                    start_btn.configure(state="normal")
                    url.configure(state="normal")
                    combo.configure(state="readonly")
            elif recorder.result is not None and not recorder.stop.is_set():
                status.set(f"送信時の文字列を {len(recorder.result[1])} 欄記録しました。結果画面を確認してから「録画停止」を押してください。")
            elif recorder.ready.is_set() and not recorder.stop.is_set():
                status.set("録画中 ● 専用ブラウザーでフォームに入力し、送信してください。")
        dialog.after(100, pump)

    start_btn = ttk.Button(controls, text="録画用ブラウザーを開く", command=start)
    start_btn.pack(side="left", padx=(0, 4))
    stop_btn = ttk.Button(controls, text="録画停止", command=stop, state="disabled")
    stop_btn.pack(side="left", padx=(0, 4))
    add_btn = ttk.Button(controls, text="手順に追加", command=add, state="disabled")
    add_btn.pack(side="right")
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.after(100, pump)
    url.focus_set()
    return dialog
