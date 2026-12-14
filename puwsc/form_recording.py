"""Record only the submitted textual entries of a native POST navigation."""
import json
import re
from time import monotonic
from threading import Event, Thread
from urllib.parse import urlsplit

from .browser_recording import safe_url
from .drivers import BrowserDriver

BINDING = "__puwscCapturePostedText"
KEY = r"[A-Za-z_][A-Za-z0-9_-]{0,79}"
SELECTOR = re.compile(rf'(?:input|textarea)\[(?:id|name)="{KEY}"\]')
LIMIT = 40
MAX_VALUE = 4000
INSTRUMENT = r"""
(() => {
  const origin = new URL(__INITIAL__).origin;
  if (window.top !== window || location.origin !== origin) return;
  const deliver = window.__puwscCapturePostedText;
  const safeKey = /^[A-Za-z_][A-Za-z0-9_-]{0,79}$/;
  const secret = /pass(?:word|code)?|(^|[^a-z])pin([^a-z]|$)|otp|token|secret|auth|login|sign.?in|credential|user.?name|credit|card|cv[cv]|account.?num|csrf|パスワード|暗証|認証|ログイン/i;
  let pending = null;
  document.addEventListener('submit', event => {
    if (!event.isTrusted || !(event.target instanceof HTMLFormElement)) return;
    pending = event;
    setTimeout(() => { if (pending === event) pending = null; }, 0);
  }, true);
  window.addEventListener('formdata', event => {
    const submission = pending;
    if (!event.isTrusted || !submission || submission.target !== event.target ||
        submission.defaultPrevented || !event.formData || location.origin !== origin ||
        secret.test(location.pathname) || secret.test(document.title)) return;
    const form = submission.target;
    const button = submission.submitter;
    const method = button?.hasAttribute('formmethod') ? button.formMethod : form.method;
    const target = button?.hasAttribute('formtarget') ? button.formTarget
      : (form.target || document.querySelector('base[target]')?.target || '_self');
    const action = button?.hasAttribute('formaction') ? button.formAction : form.action;
    const destination = new URL(action || location.href, location.href);
    if (method.toLowerCase() !== 'post' || !['', '_self'].includes(target.toLowerCase()) ||
        destination.origin !== origin || destination.search || destination.hash ||
        secret.test(destination.pathname)) return;
    const fields = Array.from(form.elements);
    const auth = fields.some(el => el.type === 'password' ||
      /password|one-time-code|username|cc-/i.test(el.autocomplete || ''));
    if (auth || fields.length > 150) return;
    const output = [];
    for (const el of fields) {
      const tag = el.tagName.toLowerCase();
      if (!(tag === 'textarea' || (tag === 'input' && ['text', 'search'].includes(el.type))) ||
          !el.name || el.matches(':disabled') || el.readOnly || !el.getClientRects().length ||
          secret.test([el.id, el.name, el.getAttribute('aria-label'), el.placeholder,
                       ...Array.from(el.labels || [], label => label.textContent)].join(' ')) ||
          !safeKey.test(el.name) || fields.filter(other => other.name === el.name).length !== 1) continue;
      const posted = event.formData.getAll(el.name);
      if (posted.length !== 1 || typeof posted[0] !== 'string' || posted[0].length > 4000 ||
          posted[0].includes('${') || posted[0].includes('\u0000')) continue;
      const id = safeKey.test(el.id) && document.querySelectorAll('[id="' + el.id + '"]').length === 1;
      const selector = tag + '[' + (id ? 'id="' + el.id : 'name="' + el.name) + '"]';
      if (document.querySelectorAll(selector).length === 1) {
        output.push({selector, value: posted[0]});
      }
      if (output.length === 40) break;
    }
    if (output.length) {
      deliver(location.href, destination.href, output).catch(() => {});
    }
  });
})();
"""


def script_for(url):
    return INSTRUMENT.replace("__INITIAL__", json.dumps(url), 1)


def site(url):
    p = urlsplit(url)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


def validated_capture(initial, url, rows):
    if not safe_url(url) or not isinstance(rows, list) or not 1 <= len(rows) <= LIMIT:
        return None
    try:
        if site(initial) != site(url):
            return None
    except ValueError:
        return None
    accepted = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"selector", "value"}:
            return None
        selector, value = row["selector"], row["value"]
        if (not isinstance(selector, str) or not SELECTOR.fullmatch(selector)
                or not isinstance(value, str) or len(value) > MAX_VALUE
                or "${" in value or "\x00" in value
                or any(sel == selector for sel, _ in accepted)):
            return None
        accepted.append((selector, value))
    return url, accepted


def form_steps(channel, capture):
    url, fields = capture
    return [{"op": "browser.open", "channel": channel, "timeout": 30},
            {"op": "web.goto", "url": url, "timeout": 30},
            *({"op": "web.fill", "target": {"css": selector}, "value": value}
              for selector, value in fields)]


def install(context, page, url, save):
    posted = {}
    collected = {}
    saved = False

    def reconcile():
        nonlocal saved
        if saved:
            return
        now = monotonic()
        for entries in (posted, collected):
            for dest, item in list(entries.items()):
                if now - item[0] > 3:
                    del entries[dest]
        for dest in posted.keys() & collected.keys():
            saved = True
            save(collected[dest][1])
            posted.clear()
            collected.clear()
            break

    def collect(source, form_url, destination, rows):
        if (saved or source["page"] != page or source["frame"] != page.main_frame
                or not safe_url(destination)):
            return
        try:
            if site(url) != site(destination):
                return
        except ValueError:
            return
        if capture := validated_capture(url, form_url, rows):
            collected[destination] = monotonic(), capture
            reconcile()

    def request(req):
        # Correlate a native page POST without reading its body, necessarily
        # excluding fetch, XHR, constructed FormData alone and requests from iframes.
        if saved or req.method != "POST" or not req.is_navigation_request():
            return
        try:
            if req.frame != page.main_frame or not safe_url(req.url) or site(url) != site(req.url):
                return
        except Exception:
            return
        posted[req.url] = monotonic(), None
        reconcile()

    context.expose_binding(BINDING, collect)
    context.add_init_script(script=script_for(url))
    page.on("request", request)


class FormRecorder:
    def __init__(self, url, channel):
        if not safe_url(url):
            raise ValueError("パラメーターや認証情報を含まない http / https URL を指定してください。")
        try:
            site(url)
        except ValueError as exc:
            raise ValueError("URLのポート番号を確認してください。") from exc
        self.url, self.channel = url, channel
        self.stop = Event()
        self.ready = Event()
        self.done = Event()
        self.result = None
        self.error = None

    def start(self):
        Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        driver = BrowserDriver()
        def save(capture):
            if self.result is None and not self.stop.is_set():
                self.result = capture
        try:
            driver.run({"op": "browser.open", "channel": self.channel}, 30)
            page = driver.page
            install(driver.context, page, self.url, save)
            driver.run({"op": "web.goto", "url": self.url}, 30)
            self.ready.set()
            for _ in range(2400):
                if self.stop.is_set() or page.is_closed():
                    break
                page.wait_for_timeout(250)
        except Exception:
            if self.result is None and not self.stop.is_set():
                self.error = "録画用ブラウザーを起動または継続できませんでした。URLとブラウザーを確認してください。"
        finally:
            try:
                driver.close()
            finally:
                self.done.set()
