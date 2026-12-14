"""Internet Explorer automation for UWSC scripts, carried out on Edge / Chrome.

UWSC drove IE through COM ("InternetExplorer.Application") and the IE*
functions. This module gives scripts an object that behaves like that COM
object, backed by a Chromium-based browser over the DevTools protocol:

* `ie.Navigate(url)`, `ie.Visible`, `ie.Busy`, `ie.ReadyState`, `ie.Quit()` ...
* `ie.document...` – property and method access is forwarded to the live
  DOM, case-insensitively like COM (`ie.Document.GetElementById("q").Value`).
* IEGETDATA / IESETDATA / IELINK / IEGETSRC / IEGETFRAME and the BR*
  equivalents work on every frame of the page.

The browser is started with its own puwsc profile and a DevTools port. A
visible browser stays open when the script ends, as IE did; a hidden one is
closed.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

from .values import EMPTY, UwscRuntimeError, to_int, to_str, truth

IE_PROGIDS = {"INTERNETEXPLORER.APPLICATION", "INTERNETEXPLORER.APPLICATION.1"}

_RESOLVE = """(o, n) => {
  if (o === null || o === undefined) return n;
  try { if (n in o) return n; } catch (e) { return n; }
  const l = n.toLowerCase();
  for (let p = o; p; p = Object.getPrototypeOf(p)) {
    for (const k of Object.getOwnPropertyNames(p)) if (k.toLowerCase() === l) return k;
  }
  return n;
}"""

_GET = f"([o, n]) => {{ const r = {_RESOLVE}; return o[r(o, n)]; }}"
_SET = f"([o, n, v]) => {{ const r = {_RESOLVE}; o[r(o, n)] = v; }}"
_CALL = f"""([o, n, args]) => {{
  const r = {_RESOLVE};
  const k = r(o, n);
  const f = o[k];
  if (typeof f === 'function') return f.apply(o, args);
  if (f !== null && f !== undefined && args.length) {{
    if (typeof f.namedItem === 'function' && typeof args[0] === 'string') {{
      const x = f.namedItem(args[0]); if (x) return x;
    }}
    if (typeof f.item === 'function') return f.item(args[0]);
    return f[args[0]];
  }}
  return f;
}}"""
_INDEX = """([o, k]) => {
  if (o !== null && typeof o.item === 'function') {
    if (typeof k === 'string' && typeof o.namedItem === 'function') { const x = o.namedItem(k); if (x) return x; }
    return o.item(k);
  }
  return o[k];
}"""
_KIND = """v => (v === null || v === undefined) ? {k: 'null'}
  : (typeof v === 'object' || typeof v === 'function' || (typeof v === 'undefined')) ? {k: 'obj'}
  : {k: 'prim', v: v}"""

_FIND = """([name, val, tag]) => {
  const lower = s => (s || '').toLowerCase();
  let els;
  if (tag) {
    els = Array.from(document.getElementsByTagName(tag));
  } else if (name) {
    const all = Array.from(document.querySelectorAll('[name], [id]')).filter(e => !/^(I?FRAME|META|FORM)$/.test(e.tagName));
    els = all.filter(e => e.getAttribute('name') === name || e.id === name);
    if (!els.length) els = all.filter(e => lower(e.getAttribute('name')) === lower(name) || lower(e.id) === lower(name));
  } else {
    els = Array.from(document.querySelectorAll('input, button, select, textarea, a'));
  }
  if (val !== null) {
    const want = String(val).trim();
    els = els.filter(e => [e.value, e.innerText, e.getAttribute('value'), e.getAttribute('alt'), e.title]
      .some(x => x !== null && x !== undefined && String(x).trim() === want));
  }
  return els;
}"""

_READ = """e => {
  const t = (e.tagName || '').toLowerCase();
  const type = (e.type || '').toLowerCase();
  if (t === 'input' && (type === 'checkbox' || type === 'radio')) return e.checked;
  if (t === 'select') {
    const s = Array.from(e.options).filter(o => o.selected).map(o => o.text);
    return s.join('\\t');
  }
  if (t === 'input' || t === 'textarea') return e.value;
  return e.innerText;
}"""

_LINKS = """([text, exact]) => Array.from(document.querySelectorAll('a, area')).filter(a => {
  const labels = [a.innerText, a.getAttribute('alt'), a.title]
    .concat(Array.from(a.querySelectorAll('img')).map(i => i.alt));
  return labels.some(x => x && (exact ? x.trim() === text : x.indexOf(text) >= 0));
})"""


def _profile_dir(channel):
    override = os.environ.get("PUWSC_BROWSER_PROFILE")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), ".cache")
    return Path(base) / "puwsc" / "uwsc-browser" / channel


def _find_executable(channel, pw=None):
    override = os.environ.get("PUWSC_BROWSER_PATH")
    if override:
        return override
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rel = {"edge": r"Microsoft\Edge\Application\msedge.exe",
               "chrome": r"Google\Chrome\Application\chrome.exe"}.get(channel)
        if rel:
            for root in roots:
                if root and os.path.isfile(os.path.join(root, rel)):
                    return os.path.join(root, rel)
    else:
        names = {"edge": ["microsoft-edge", "microsoft-edge-stable"],
                 "chrome": ["google-chrome", "google-chrome-stable"]}.get(channel, [])
        for n in names:
            if shutil.which(n):
                return shutil.which(n)
    if channel in ("edge", "chrome") and sys.platform == "win32":
        raise UwscRuntimeError(f"{'Edge' if channel == 'edge' else 'Chrome'} が見つかりません。インストールを確認してください")
    # Development and CI on Linux: the Chromium that Playwright installed.
    if pw is not None:
        return pw.chromium.executable_path
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        return p.chromium.executable_path


class BrowserSession:
    """One Chromium-based browser process driven like IE."""

    def __init__(self, rt, channel, visible):
        self.rt = rt
        self.channel = channel
        self.visible = visible
        self.pw = None
        self.browser = None
        self.page = None
        self.proc = None
        self.pending = False
        self.pending_since = 0.0
        self.headless = False
        self.closed = False
        self.attach_title = None

    # ---------------------------------------------------------- lifecycle
    def ensure(self):
        if self.page is not None:
            return self.page
        if self.closed:
            raise UwscRuntimeError("ブラウザは Quit 済みです")
        from playwright.sync_api import sync_playwright
        self.headless = not self.visible and os.environ.get("PUWSC_BROWSER_SHOW") != "1"
        if os.environ.get("PUWSC_HEADLESS") == "1":
            self.headless = True
        profile = _profile_dir(self.channel + ("-hidden" if self.headless else ""))
        profile.mkdir(parents=True, exist_ok=True)
        self.pw = sync_playwright().start()
        port = self._running_port(profile)
        if port is None:
            if self.attach_title is not None:
                self.pw.stop()
                self.pw = None
                raise UwscRuntimeError("操作できる起動中のブラウザがありません（GETACTIVEOLEOBJ）")
            port = self._launch(profile)
        self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
        if self.attach_title is not None:
            pages = [pg for pg in context.pages if self.attach_title.upper() in (pg.title() or "").upper()]
            if not pages:
                raise UwscRuntimeError(f"タイトルに「{self.attach_title}」を含むページがありません")
            self.page = pages[0]
        else:
            self.page = context.new_page()
        self._watch(self.page)
        return self.page

    def _running_port(self, profile):
        f = profile / "DevToolsActivePort"
        if not f.exists():
            return None
        try:
            port = int(f.read_text().split()[0])
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return port
        except (OSError, ValueError, IndexError):
            try:
                f.unlink()
            except OSError:
                pass
            return None

    def _launch(self, profile):
        exe = _find_executable(self.channel, self.pw)
        args = [exe, "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
                "--no-default-browser-check", "--disable-features=Translate", "--disable-background-networking",
                "--disable-component-update", "--disable-sync", "about:blank"]
        if self.headless:
            args.insert(1, "--headless=new")
        if sys.platform != "win32":
            # Same as Playwright's default on Linux, where user namespaces are often restricted.
            args.insert(1, "--no-sandbox")
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        log = open(profile / "puwsc-browser.log", "wb")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=log, creationflags=flags)
        log.close()
        deadline = time.monotonic() + 30
        f = profile / "DevToolsActivePort"
        while time.monotonic() < deadline:
            if f.exists():
                try:
                    return int(f.read_text().split()[0])
                except (OSError, ValueError, IndexError):
                    pass  # Edge may still be writing (and locking) the file on Windows
            if self.proc.poll() is not None:
                try:
                    tail = (profile / "puwsc-browser.log").read_text(errors="replace").strip()[-800:]
                except OSError:
                    tail = ""
                raise UwscRuntimeError(f"ブラウザを起動できませんでした: {exe}\n{tail}")
            time.sleep(0.1)
        raise UwscRuntimeError("ブラウザの起動を待ちきれませんでした")

    def _watch(self, page):
        def on_request(req):
            try:
                if req.is_navigation_request() and req.frame == page.main_frame:
                    self.pending = True
                    self.pending_since = time.monotonic()
            except Exception:
                pass

        def on_done(*_):
            self.pending = False

        def on_failed(req):
            try:
                if req.is_navigation_request() and req.frame == page.main_frame:
                    self.pending = False
            except Exception:
                pass

        def on_dialog(dialog):
            self.rt.log(f"[ブラウザのダイアログ] {dialog.message}")
            try:
                dialog.accept()
            except Exception:
                pass

        page.on("request", on_request)
        page.on("load", on_done)
        page.on("requestfailed", on_failed)
        page.on("dialog", on_dialog)

    def finish(self):
        if self.pw is None:
            return
        try:
            if self.headless and not self.closed:
                self._close_browser()
        finally:
            try:
                self.pw.stop()
            except Exception:
                pass
            self.pw = self.browser = self.page = None

    def _close_browser(self):
        try:
            self.browser.new_browser_cdp_session().send("Browser.close")
        except Exception:
            pass
        if self.proc is not None:
            try:
                self.proc.wait(5)
            except Exception:
                self.proc.kill()

    def quit(self):
        if self.page is not None:
            self._close_browser()
        self.closed = True
        if self.pw is not None:
            try:
                self.pw.stop()
            except Exception:
                pass
        self.pw = self.browser = self.page = None

    # -------------------------------------------------------- navigation
    def pump(self, ms=0):
        try:
            self.page.wait_for_timeout(ms)
        except Exception:
            pass

    def busy(self):
        if self.page is None:
            return False
        self.pump()
        if self.pending and time.monotonic() - self.pending_since > 120:
            self.pending = False
        if self.pending:
            return True
        try:
            return self.page.evaluate("document.readyState") != "complete"
        except Exception:
            return True

    def wait_idle(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.rt.check_cancel()
            if not self.busy():
                return
            self.pump(100)

    def after_action(self):
        """A click may start a navigation; wait for it like IE's Busy loop would."""
        for _ in range(6):
            if self.pending:
                break
            self.pump(50)
        if self.pending:
            self.wait_idle()

    def goto(self, url):
        page = self.ensure()
        url = to_str(url)
        if "://" not in url and not url.startswith(("about:", "data:", "file:")):
            path = Path(url)
            url = path.resolve().as_uri() if path.exists() else "http://" + url
        self.pending = True
        self.pending_since = time.monotonic()
        try:
            page.goto(url, wait_until="load", timeout=120000)
        except Exception as e:
            self.pending = False
            raise UwscRuntimeError(f"ページを開けませんでした: {url} ({e})")
        self.pending = False

    # ------------------------------------------------------------ values
    def wrap(self, handle):
        kind = handle.evaluate(_KIND)
        if kind["k"] == "null":
            return EMPTY
        if kind["k"] == "prim":
            v = kind["v"]
            if isinstance(v, float) and v.is_integer():
                return int(v)
            return v
        return JSRef(self, handle)

    @staticmethod
    def to_js(v):
        if v is EMPTY or v is None:
            return None
        if isinstance(v, JSRef):
            return v.handle
        if isinstance(v, BrowserApp):
            return None
        if isinstance(v, list):
            return [BrowserSession.to_js(x) for x in v]
        return v

    def document(self, frame=None):
        frame = frame or self.ensure().main_frame
        return JSRef(self, frame.evaluate_handle("document"))

    # --------------------------------------------- IE* style functions
    def _elements(self, name, val, tag):
        out = []
        for frame in self.ensure().frames:
            try:
                arr = frame.evaluate_handle(_FIND, [name or "", None if val is EMPTY else to_str(val), tag])
            except Exception:
                continue
            props = arr.get_properties()
            for i in range(len(props)):
                el = props[str(i)].as_element()
                if el is not None:
                    out.append(el)
        return out

    def getdata(self, name, value, num):
        tag = None
        if to_str(name).upper().startswith("TAG="):
            tag = to_str(name)[4:]
            if value is not EMPTY and not isinstance(value, str):
                num, value = to_int(value), EMPTY
            name = ""
        els = self._elements(to_str(name), value, tag)
        if not 0 < num <= len(els):
            return EMPTY
        v = els[num - 1].evaluate(_READ)
        return v

    def setdata(self, data, name, value, num):
        tag = None
        if to_str(name).upper().startswith("TAG="):
            tag = to_str(name)[4:]
            name = ""
        els = self._elements(to_str(name), value, tag)
        if not 0 < num <= len(els):
            self.rt.warn(f"IESETDATA: 「{to_str(name) or to_str(value)}」が見つかりません")
            return False
        el = els[num - 1]
        info = el.evaluate("e => [(e.tagName||'').toLowerCase(), (e.type||'').toLowerCase()]")
        tagname, typ = info
        try:
            if tagname == "textarea" or (tagname == "input" and typ not in (
                    "checkbox", "radio", "submit", "button", "image", "reset", "file")):
                try:
                    el.fill(to_str(data), timeout=5000)
                except Exception:
                    el.evaluate("""(e, v) => { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true}));
                                   e.dispatchEvent(new Event('change', {bubbles: true})); }""", to_str(data))
                return True
            if tagname == "input" and typ == "checkbox":
                want = truth(data)
                if el.evaluate("e => e.checked") != want:
                    self._click(el)
                return True
            if tagname == "input" and typ == "radio":
                if truth(data):
                    self._click(el)
                return True
            if tagname == "input" and typ == "file":
                el.set_input_files(to_str(data))
                return True
            if tagname == "select":
                if isinstance(data, (int, float)) and not isinstance(data, bool):
                    el.select_option(index=int(data))
                else:
                    try:
                        el.select_option(label=to_str(data), timeout=5000)
                    except Exception:
                        el.select_option(value=to_str(data), timeout=5000)
                return True
            if truth(data):
                self._click(el)
            return True
        finally:
            self.after_action()

    def _click(self, el):
        try:
            el.click(timeout=5000)
        except Exception:
            el.evaluate("e => e.click()")

    def link(self, text, num, exact):
        found = []
        for frame in self.ensure().frames:
            try:
                arr = frame.evaluate_handle(_LINKS, [text, exact])
            except Exception:
                continue
            props = arr.get_properties()
            for i in range(len(props)):
                el = props[str(i)].as_element()
                if el is not None:
                    found.append(el)
        if not 0 < num <= len(found):
            return False
        self._click(found[num - 1])
        self.after_action()
        return True

    def getsrc(self, tag, num):
        tag = to_str(tag)
        if tag.upper().startswith("TAG="):
            tag = tag[4:]
        n = 0
        for frame in self.ensure().frames:
            try:
                htmls = frame.evaluate("t => Array.from(document.getElementsByTagName(t)).map(e => e.outerHTML)", tag)
            except Exception:
                continue
            if n + len(htmls) >= num:
                return htmls[num - n - 1]
            n += len(htmls)
        return ""

    def frame_document(self, num):
        frames = self.ensure().main_frame.child_frames
        if not 0 < num <= len(frames):
            return EMPTY, "", len(frames)
        f = frames[num - 1]
        return self.document(f), f.name, len(frames)


def _context_gone(e):
    text = str(e)
    return "Execution context was destroyed" in text or "Target closed" in text or "navigat" in text.lower()


class JSRef:
    """A live DOM / JavaScript object, accessed like a COM object."""

    def __init__(self, session, handle):
        self.session = session
        self.handle = handle

    def _page(self):
        return self.session.ensure()

    def uwsc_get(self, name):
        h = self._page().evaluate_handle(_GET, [self.handle, name])
        return self.session.wrap(h)

    def uwsc_set(self, name, value):
        self._page().evaluate(_SET, [self.handle, name, BrowserSession.to_js(value)])

    def uwsc_call(self, name, args):
        navigating = name.lower() in ("click", "submit", "navigate")
        try:
            h = self._page().evaluate_handle(_CALL, [self.handle, name, [BrowserSession.to_js(a) for a in args]])
            result = self.session.wrap(h)
        except Exception as e:
            # click() / submit() may replace the page before the result comes back.
            if not (navigating and _context_gone(e)):
                raise
            result = EMPTY
        if navigating:
            self.session.after_action()
        return result

    def uwsc_index(self, key):
        h = self._page().evaluate_handle(_INDEX, [self.handle, BrowserSession.to_js(key)])
        return self.session.wrap(h)

    def uwsc_iter(self):
        arr = self.handle.evaluate_handle("o => Array.from(o)")
        props = arr.get_properties()
        return [self.session.wrap(props[str(i)]) for i in range(len(props))]

    def __str__(self):
        try:
            return to_str(self.handle.evaluate("o => String(o)"))
        except Exception:
            return ""


class BrowserApp:
    """Stands in for InternetExplorer.Application / a BROWSERCONTROL object."""

    _IGNORED = {"top", "left", "width", "height", "silent", "statusbar", "toolbar", "menubar",
                "addressbar", "fullscreen", "theatermode", "resizable", "registerasbrowser",
                "registerasdroptarget", "offline"}

    def __init__(self, rt, channel, visible=False):
        self.rt = rt
        self.session = BrowserSession(rt, channel, visible)
        rt.on_finish(self.session.finish)

    def uwsc_get(self, name):
        n = name.lower()
        s = self.session
        if n == "visible":
            return s.visible
        if n == "busy":
            return s.busy()
        if n == "readystate":
            return 4 if not s.busy() else 3
        if n == "document":
            return s.document()
        if n == "locationurl":
            return s.ensure().url
        if n == "locationname":
            return s.ensure().title()
        if n in ("name", "fullname"):
            return "Microsoft Edge" if s.channel == "edge" else "Google Chrome"
        if n == "hwnd":
            return 0
        if n in self._IGNORED or n == "statustext":
            return 0 if n not in ("statustext",) else ""
        # Anything else is looked up on the page's window object.
        return JSRef(s, s.ensure().evaluate_handle("window")).uwsc_get(name)

    def uwsc_set(self, name, value):
        n = name.lower()
        if n == "visible":
            want = truth(value)
            if self.session.page is not None and self.session.headless and want:
                self.rt.warn("ブラウザは非表示で起動済みのため、表示に切り替えられません")
            self.session.visible = want
            return
        if n in self._IGNORED or n == "statustext":
            return
        raise UwscRuntimeError(f"ブラウザの {name} は設定できません")

    def uwsc_call(self, name, args):
        n = name.lower()
        s = self.session
        if n in ("navigate", "navigate2"):
            s.goto(args[0] if args else "about:blank")
            return EMPTY
        if n == "quit":
            s.quit()
            return EMPTY
        if n == "goback":
            s.ensure().go_back(wait_until="load")
            return EMPTY
        if n == "goforward":
            s.ensure().go_forward(wait_until="load")
            return EMPTY
        if n in ("refresh", "refresh2"):
            s.ensure().reload(wait_until="load")
            return EMPTY
        if n == "stop":
            return EMPTY
        if n in ("execwb", "putproperty", "showbrowserbar"):
            self.rt.warn(f"ブラウザの {name} は無視しました")
            return EMPTY
        if n == "getproperty":
            return EMPTY
        return JSRef(s, s.ensure().evaluate_handle("window")).uwsc_call(name, args)

    def uwsc_index(self, key):
        raise UwscRuntimeError("ブラウザのオブジェクトに添字は使えません")

    def uwsc_iter(self):
        raise UwscRuntimeError("ブラウザのオブジェクトは FOR IN で列挙できません")


def require_browser(obj):
    if not isinstance(obj, BrowserApp):
        raise UwscRuntimeError("IE 系関数には CREATEOLEOBJ(\"InternetExplorer.Application\") などで作ったブラウザを指定してください")
    return obj.session


def default_channel():
    env = os.environ.get("PUWSC_BROWSER", "").lower()
    if env in ("edge", "chrome", "chromium"):
        return env
    return "edge" if sys.platform == "win32" else "chromium"

