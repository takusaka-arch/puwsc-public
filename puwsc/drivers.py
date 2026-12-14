"""The two backends; only import platform packages when called."""
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys
import time

from .core import Stopped
from .inputops import activate_window, check_point, drag, key_sequence, match_window, send_owned_foreground_key

class DesktopDriver:
    def __init__(self, base, cancel):
        if sys.platform != "win32":
            raise RuntimeError("Windowsアプリの操作はWindowsで実行してください。")
        self.base, self.cancel = Path(base), cancel
        self.proc = self.window = None
        self.selected_pid = None
        self.backend = "uia"

    def _wait(self, spec, timeout):
        from pywinauto.findwindows import ElementNotFoundError
        deadline = time.monotonic() + timeout
        while True:
            if self.cancel.is_set():
                raise Stopped()
            try:
                ctrl = spec.wrapper_object()
                if ctrl.is_visible() and ctrl.is_enabled():
                    return ctrl
            except ElementNotFoundError:
                pass    # Don't catch ambiguity; don't choose a control arbitrarily.
            if time.monotonic() >= deadline:
                raise TimeoutError("対象が見つからないか、使用可能になりませんでした。")
            if self.cancel.wait(.15):
                raise Stopped()

    def run(self, s, timeout):
        op = s["op"]
        if op == "app.terminate":
            proc = self.proc
            if proc is None or PureWindowsPath(proc.args[0]).name.casefold() != s["name"].casefold():
                raise ValueError("この手順で最後に起動したプロセスと実行ファイル名が一致しません。")
            if self.cancel.is_set():
                raise Stopped()
            if proc.poll() is None:
                proc.kill()  # Windows: the original Popen handle, never a PID or name lookup.
                proc.wait(timeout=timeout)
            self.proc = self.window = self.selected_pid = None
            return
        if op == "app.foreground_keys":
            import win32gui
            import win32process
            from pywinauto import keyboard
            from pywinauto.uia_defines import IUIA
            send_owned_foreground_key(
                self.proc, win32gui, lambda hwnd: win32process.GetWindowThreadProcessId(hwnd)[1],
                lambda: IUIA().iuia.GetFocusedElement(), keyboard.send_keys, self.cancel, s)
            return
        from pywinauto import Desktop
        if op == "app.start":
            p = self.base / s["path"]
            exe = str(p) if p.is_file() else shutil.which(s["path"])
            if not exe or Path(exe).suffix.lower() != ".exe":
                raise ValueError("実行ファイル (.exe) が見つかりません。")
            self.proc = subprocess.Popen([exe, *s.get("args", [])], cwd=self.base, shell=False)
            self.backend, self.window = s.get("backend", "uia"), None
            self.selected_pid = None
        elif op == "app.window":
            self.backend = s.get("backend", self.backend)
            desktop = Desktop(backend=self.backend)
            criteria = {}
            scope = s.get("scope", "process")
            if scope == "same_process":
                if not self.selected_pid:
                    raise RuntimeError("先に呼び出し元のウィンドウを指定してください。")
                criteria["process"] = self.selected_pid
            elif scope == "process" and self.proc is not None:
                criteria["process"] = self.proc.pid
            cls = s.get("class_name", "")
            partial = s.get("title_match") == "uws"
            if cls or partial:
                deadline = time.monotonic() + timeout
                handle = None
                while handle is None:
                    if self.cancel.is_set():
                        raise Stopped()
                    candidates = [(w.handle, w.window_text(), w.element_info.class_name or "")
                                  for w in desktop.windows(visible_only=True, **criteria) if w.handle]
                    handle = match_window(candidates, s["title"], cls, partial)
                    if handle is not None:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("指定のウィンドウが見つかりませんでした。")
                    if self.cancel.wait(.15):
                        raise Stopped()
                self.window = desktop.window(handle=handle)
            else:
                self.window = desktop.window(title=s["title"], **criteria)
            selected = self._wait(self.window, timeout)
            self.selected_pid = selected.element_info.process_id
        elif op == "app.menu_key":
            from .uwsc.winhost import WindowsHost
            window = self._wait(self.window, timeout)
            if self.cancel.is_set():
                raise Stopped()
            WindowsHost().menu_key(window.handle, s["key"])
        elif op == "app.menu":
            from .native_menu import post_command
            window = self._wait(self.window, timeout)
            post_command(window.handle, s["path_labels"], self.cancel)
        elif op == "app.action":
            from .semantic import SemanticDesktop
            window = self._wait(self.window, timeout)
            SemanticDesktop().replay(window, s, timeout, self.cancel)
        elif op == "app.list_each":
            from .listops import for_items
            if self.backend != "uia":
                raise ValueError("一覧操作はUIAで対象ウィンドウを指定してください。")
            root = self._wait(self.window, timeout)
            def fetch():
                lists = [x for x in root.descendants(control_type="List")
                         if x.is_visible() and x.is_enabled() and
                         ("list_id" not in s or x.element_info.automation_id == s["list_id"])]
                if len(lists) != 1:
                    raise ValueError("一覧を一つに特定できません。list_idで対象を指定してください。")
                return [(item.window_text(), item)
                        for item in lists[0].children(control_type="ListItem")]
            # Resolve the button before touching the list; resolve again before each action.
            self._wait(self.window.child_window(**self._criteria(s["target"])), timeout)
            for_items(fetch, lambda left: self.run({"op": "app.click", "target": s["target"]}, left),
                      self.cancel, timeout)
        elif op == "app.wait_focused_text":
            import win32gui
            import win32process
            from .listops import wait_value
            root = self._wait(self.window, timeout)
            tid, pid = win32process.GetWindowThreadProcessId(root.handle)
            def current_text():
                # Read only focus on the selected HWND's own GUI thread and root.
                if not win32gui.IsWindow(root.handle):
                    raise RuntimeError("完了を確認する前に対象ウィンドウが閉じました。")
                from .listops import focused_hwnd
                hwnd = focused_hwnd(tid, root.handle)
                if (not hwnd or hwnd == root.handle or
                        win32gui.GetAncestor(hwnd, 2) != root.handle or
                        win32process.GetWindowThreadProcessId(hwnd)[1] != pid):
                    return None
                from pywinauto import Desktop
                from pywinauto.findwindows import ElementNotFoundError
                try:
                    el = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
                    if getattr(el.element_info, "control_type", "") == "Edit":
                        return el.get_value()
                    return el.window_text()
                except ElementNotFoundError:
                    return None
            wait_value(current_text, s["value"], s["interval"], timeout, self.cancel)
        elif op in {"app.keys", "app.click_at", "app.drag", "app.activate", "app.pointer"}:
            self._direct(s, timeout)
        else:
            criteria = self._criteria(s["target"])
            el = self._wait(self.window.child_window(**criteria), timeout)
            if self.cancel.is_set():
                raise Stopped()
            if op == "app.wait":
                return
            if op == "app.click":
                el.invoke() if self.backend == "uia" else el.click()
            elif op == "app.fill":
                el.set_edit_text(s["value"])
            elif op == "app.select":
                el.select(s["value"])
            elif op == "app.check":
                if self.backend == "uia":
                    if el.element_info.control_type == "RadioButton":
                        el.select()
                    else:
                        state = el.get_toggle_state()
                        if state == 0:
                            el.toggle()
                        elif state != 1:
                            raise RuntimeError("チェック状態が不定です。")
                else:
                    el.check()

    def control(self, op, target, index, mode, value, within_launch):
        """Bind each command to its own verified root, without changing playback focus."""
        import win32gui
        import win32process
        from pywinauto import Desktop
        from pywinauto.findwindows import ElementNotFoundError
        from .listops import focused_hwnd
        from .uwscontrols import AUTH, ITEM_TYPES, TEXT_TYPES

        title, cls = target
        if within_launch and (self.proc is None or self.proc.poll() is not None):
            raise RuntimeError("スクリプトが起動した対象アプリが見つかりません。")
        if op in {"status", "ctrlwin", "chkbtn"}:
            from . import windowops
            match = windowops.resolve(target, self.proc.pid if within_launch else None,
                                      win32gui, win32process, self.cancel,
                                      missing_ok=op == "status" and mode == "st_isid")
            if match is None:
                return False
            hwnd, pid, verify = match
            if AUTH.search(win32gui.GetWindowText(hwnd)):
                raise ValueError("認証画面は操作しません。")
            if op == "status":
                verify()
                return windowops.status(win32gui, hwnd, pid, mode)
            if op == "ctrlwin":
                import win32con
                return windowops.change(win32gui, win32con, hwnd, mode, verify, self.cancel)
            verify()
            root = self._wait(Desktop(backend="uia").window(handle=hwnd), 5)
            verify()
            return windowops.check_button(root, value, index, self.cancel)
        if not -1 <= index <= 200 or (op != "getitem" and index < 0):
            raise ValueError("対象番号の指定に対応していません。")
        if op == "getitem" and not index:
            raise ValueError("GETITEMの番号は-1または1以上を指定してください。")
        previous = self.window, self.selected_pid, self.backend
        try:
            self.run({"op": "app.window", "title": title, "backend": "uia",
                      "scope": "process" if within_launch else "desktop",
                      "title_match": "uws" if cls else "exact",
                      **({"class_name": cls} if cls else {})}, 5)
            root = self._wait(self.window, 5)
        finally:
            self.window, self.selected_pid, self.backend = previous
        if AUTH.search(root.window_text()):
            raise ValueError("認証画面は操作しません。")

        def check():
            if self.cancel.is_set():
                raise Stopped()

        def ordered(controls):
            keyed = []
            for el in controls:
                check()
                if el.is_visible() and el.is_enabled():
                    r = el.rectangle()
                    keyed.append(((r.top, r.left), el))
            keyed.sort(key=lambda item: item[0])
            # Ties are ambiguous for an ordinal of overlapping controls.
            if index > 0 and len({p for p, _ in keyed}) != len(keyed):
                raise RuntimeError("同じ位置に複数の部品があり、番号で特定できません。")
            return [el for _, el in keyed]

        if op == "getitem":
            group = ordered([el for kind in ITEM_TYPES[mode] for el in root.descendants(control_type=kind)])
            if mode in {"itm_list", "itm_tab"}:
                if index > 0:
                    group = group[index-1:index]
                elif len(group) > 1:
                    raise RuntimeError("一覧またはタブが複数あります。番号で指定してください。")
                item_kind = "ListItem" if mode == "itm_list" else "TabItem"
                items = []
                for container in group:
                    found = container.descendants(control_type=item_kind)
                    if not found and container.element_info.control_type == "ComboBox":
                        raise RuntimeError("コンボボックスが一覧を公開していません。")
                    items.extend(found)
            else:
                items = group if index == -1 else group[index-1:index]
            if len(items) > 1000:
                raise RuntimeError("GETITEMは1,000項目までです。")
            names = []
            for el in items:
                check()
                names.append(el.window_text())
            return tuple(names)

        kind = TEXT_TYPES[mode] if op == "getstr" else "Edit"
        if index:
            matches = ordered(root.descendants(control_type=kind))
            el = matches[index-1] if index <= len(matches) else None
        else:
            tid, pid = win32process.GetWindowThreadProcessId(root.handle)
            hwnd = focused_hwnd(tid, root.handle)
            el = None
            if (hwnd and hwnd != root.handle and win32gui.GetAncestor(hwnd, 2) == root.handle
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == pid):
                try:
                    control = Desktop(backend="uia").window(handle=hwnd).wrapper_object()
                except ElementNotFoundError:
                    pass
                else:
                    if control.element_info.control_type == kind:
                        el = control
        if el is None:
            if op == "getstr":
                return ""
            raise RuntimeError("入力欄を特定できません。文字は入力していません。")
        if not el.is_visible() or not el.is_enabled():
            raise RuntimeError("対象の部品を使用できません。")
        check()
        # UIA's password property is checked before requesting or setting any value.
        if el.element_info.element.CurrentIsPassword:
            raise RuntimeError("パスワード欄の値の読み書きは行いません。")
        if op == "getstr":
            return el.iface_value.CurrentValue if kind == "Edit" else el.window_text()
        field = el.iface_value
        if field.CurrentIsReadOnly:
            raise RuntimeError("読み取り専用の入力欄です。")
        result = value if mode else field.CurrentValue + value
        if len(result) > 32768:
            raise ValueError("入力後の文字数が32,768文字を超えます。")
        check()
        field.SetValue(result)

    def _criteria(self, source):
        id_key = "auto_id" if self.backend == "uia" else "control_id"
        criteria = {}
        if "id" in source:
            criteria[id_key] = source["id"] if self.backend == "uia" else int(source["id"])
        if "name" in source:
            criteria["title"] = source["name"]
        if "type" in source:
            criteria["control_type" if self.backend == "uia" else "class_name"] = source["type"]
        return criteria

    def _direct(self, step, timeout):
        import win32gui
        from pywinauto import keyboard, mouse

        window = self._wait(self.window, timeout)
        if self.cancel.wait(step.get("delay_ms", 0) / 1000):
            raise Stopped()
        if step["op"] in {"app.pointer", "app.drag", "app.click_at"}:
            from .uwscontrols import AUTH
            if AUTH.search(window.window_text()):
                raise ValueError("認証画面にはポインター操作を送りません。")
        hwnd = activate_window(window, win32gui)
        if step["op"] == "app.activate":
            if any(k in step for k in ("x","y","width","height")):
                r = window.rectangle()
                win32gui.SetWindowPos(hwnd, 0, step.get("x", r.left), step.get("y", r.top),
                                      step.get("width", r.width()), step.get("height", r.height()),
                                      0x0004 | 0x0010)  # keep z-order and activation
        elif step["op"] == "app.keys":
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("対象以外のウィンドウが前面にあります。キーは送りませんでした。")
            if self.cancel.is_set():
                raise Stopped()
            keyboard.send_keys(key_sequence(step["keys"]), pause=0.03, vk_packet=False)
        elif step["op"] == "app.drag":
            drag(mouse, win32gui, window, hwnd, self.cancel, step)
        elif step["op"] == "app.pointer":
            from .inputops import pointer
            pointer(mouse, win32gui, window, hwnd, self.cancel, step)
        else:
            screen = check_point(window, hwnd, win32gui, step["x"], step["y"], step.get("space", "window"))
            if self.cancel.is_set():
                raise Stopped()
            mouse.click(button=step.get("button", "left"), coords=screen)

class BrowserDriver:
    def __init__(self, *, headless=False, executable_path=None):
        self.pw = self.browser = self.context = self.page = None
        self.headless, self.executable_path = headless, executable_path

    def run(self, s, timeout):
        ms = int(timeout * 1000)
        op = s["op"]
        if op == "browser.close":
            self.close()
            return
        if op == "browser.open":
            from playwright.sync_api import sync_playwright
            self.close()
            self.pw = sync_playwright().start()
            channel = {"edge": "msedge", "chrome": "chrome"}[s["channel"]]
            options = {"timeout": ms, "headless": self.headless}
            # The alternate executable is used by our offline test only.
            if self.executable_path is None:
                options["channel"] = channel
            else:
                options["executable_path"] = self.executable_path
            if s.get("persistent"):
                base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "puwsc" / "profiles"
                self.context = self.pw.chromium.launch_persistent_context(base / channel, **options)
                self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
            else:
                self.browser = self.pw.chromium.launch(**options)
                self.context = self.browser.new_context()
                self.page = self.context.new_page()
            return
        if op == "web.goto":
            response = self.page.goto(s["url"], wait_until="domcontentloaded", timeout=ms)
            if response is not None and response.status >= 400:
                raise RuntimeError(f"ページを開けませんでした (HTTP {response.status})。")
            return
        loc = self._locator(s["target"])
        if op == "web.click":
            loc.click(timeout=ms)
        elif op == "web.fill":
            loc.fill(s["value"], timeout=ms)
        elif op == "web.select":
            loc.select_option(label=s["value"], timeout=ms)
        elif op == "web.check":
            loc.check(timeout=ms)
        elif op == "web.wait":
            loc.wait_for(state="visible", timeout=ms)

    def _locator(self, target):
        if "css" in target:
            return self.page.locator(target["css"])
        if "label" in target:
            return self.page.get_by_label(target["label"], exact=True)
        if "text" in target:
            return self.page.get_by_text(target["text"], exact=True)
        return (self.page.get_by_role(target["role"], name=target["name"], exact=True)
                if "name" in target else self.page.get_by_role(target["role"]))

    def close(self):
        for name, how in (("context", "close"), ("browser", "close"), ("pw", "stop")):
            obj = getattr(self, name)
            setattr(self, name, None)
            if obj is not None:
                try:
                    getattr(obj, how)()
                except Exception:
                    pass
        self.page = None
