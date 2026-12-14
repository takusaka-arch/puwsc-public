"""Strict, versioned JSON workflows and deterministic execution."""
from contextlib import contextmanager
import json
import math
import re
import time
from pathlib import Path

from .inputops import foreground_key_sequence, key_sequence
from .semantic import KINDS
from .native_menu import valid_path
from .pointersteps import BUTTONS, POINT_KEYS

LIMIT = 1_000_000
OPS = {
    "app.start": ({"path"}, {"args", "backend"}),
    "app.terminate": ({"name"}, set()),
    "app.window": ({"title"}, {"backend", "scope", "title_match", "class_name"}),
    "app.activate": (set(), {"x", "y", "width", "height", "delay_ms"}),
    "app.menu": ({"path_labels"}, set()),
    "app.menu_key": ({"key"}, set()),
    "app.action": ({"target", "action"}, {"popup"}),
    "app.click": ({"target"}, set()),
    "app.fill": ({"target", "value"}, set()),
    "app.select": ({"target", "value"}, set()),
    "app.check": ({"target"}, set()),
    "app.wait": ({"target"}, set()),
    "app.list_each": ({"target"}, {"list_id"}),
    "app.wait_focused_text": ({"value", "interval"}, set()),
    "app.keys": ({"keys"}, {"delay_ms"}),
    "app.foreground_keys": ({"keys"}, {"delay_ms"}),
    "app.click_at": ({"x", "y"}, {"button", "space", "delay_ms"}),
    "app.drag": ({"x", "y", "to_x", "to_y"}, {"button", "space", "delay_ms", "hold_ms", "via_x", "via_y", "via_ms"}),
    "app.pointer": ({"button"}, {"x", "y", "space", "delay_ms", "notches"}),
    "manual.pause": ({"message"}, set()),
    "browser.close": (set(), set()),
    "browser.open": ({"channel"}, {"persistent"}),
    "web.goto": ({"url"}, set()),
    "web.click": ({"target"}, set()),
    "web.fill": ({"target", "value"}, set()),
    "web.select": ({"target", "value"}, set()),
    "web.check": ({"target"}, set()),
    "web.wait": ({"target"}, set()),
    "file.wait": ({"path"}, set()),
    "sleep": ({"seconds"}, set()),
}
VAR = re.compile(r"\$\{([A-Za-z_]\w*)\}", re.ASCII)
WIN_KEYS = {"name", "id", "type"}
WEB_KEYS = {"css", "role", "name", "label", "text"}

class PlanError(ValueError):
    pass

class Stopped(Exception):
    pass

def read_bytes(path):
    with Path(path).open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise PlanError("ファイルは1 MBまでです。")
    return data

def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise PlanError(f"JSONに重複したキーがあります: {k}")
        out[k] = v
    return out

def parse(text):
    try:
        return json.loads(text, object_pairs_hook=_pairs)
    except (ValueError, RecursionError) as exc:
        raise PlanError(f"JSONを読み込めません: {exc}") from exc

def load(path):
    return parse(read_bytes(path).decode("utf-8-sig"))

def _replace(value, variables):
    if isinstance(value, str):
        def sub(m):
            if m[1] not in variables:
                raise PlanError(f"変数「{m[1]}」が未定義です。")
            return variables[m[1]]
        return VAR.sub(sub, value)
    if isinstance(value, list):
        return [_replace(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: _replace(v, variables) for k, v in value.items()}
    return value

def _validate_flat(plan, scope=(False, False), expand=True):
    if not isinstance(plan, dict) or set(plan) - {"version", "name", "vars", "steps"}:
        raise PlanError("version、name、vars、stepsを持つJSONを指定してください。")
    if type(plan.get("version")) is not int or plan["version"] != 1:
        raise PlanError("versionは1を指定してください。")
    if "name" in plan and not isinstance(plan["name"], str):
        raise PlanError("nameは文字列で指定してください。")
    variables = plan.get("vars", {})
    if not isinstance(variables, dict) or any(not re.fullmatch(r"[A-Za-z_]\w*", k, re.ASCII) or not isinstance(v, str) for k, v in variables.items()):
        raise PlanError("varsには英数字の変数名と、文字列の値を指定してください。")
    steps = plan.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 1000:
        raise PlanError("stepsは1〜1000件を指定してください。")
    compiler_errors, ready = [], []
    have_window, have_browser = scope
    for i, s in enumerate(steps, 1):
        at = f"手順 {i}"
        if isinstance(s, dict) and type(s.get("source_line")) is int and s["source_line"] > 0:
            at += f"（元ファイル {s['source_line']} 行）"
        try:
            if not isinstance(s, dict) or not isinstance(s.get("op"), str):
                raise PlanError("opが必要です。")
            op = s["op"]
            if op == "unsupported":
                reason = s.get("reason")
                raise PlanError(reason if isinstance(reason, str) else "変換できていません。内容を確認して対応命令に置き換えてください。")
            if op not in OPS:
                raise PlanError(f"未対応の操作: {op}")
            required, optional = OPS[op]
            if required - set(s):
                raise PlanError("必須項目が不足: " + ", ".join(sorted(required - set(s))))
            if set(s) - required - optional - {"op", "timeout", "source_line"}:
                raise PlanError("未定義の項目があります。")
            if "source_line" in s and (type(s["source_line"]) is not int or s["source_line"] < 1):
                raise PlanError("source_lineは正の整数を指定してください。")
            s = _replace(s, variables) if expand else s
            for key in ("path", "title", "channel", "backend", "scope", "url", "value", "keys", "button", "space", "title_match", "class_name", "message", "list_id"):
                if key in s and (not isinstance(s[key], str) or (key != "value" and not s[key].strip())):
                    raise PlanError(f"{key}に文字列を指定してください。")
            if "args" in s and (not isinstance(s["args"], list) or any(not isinstance(a, str) for a in s["args"])):
                raise PlanError("argsは文字列の配列です。")
            if "persistent" in s and not isinstance(s["persistent"], bool):
                raise PlanError("persistentは true または false です。")
            if "timeout" in s and not _bounded(s["timeout"], 0.1, 120):
                raise PlanError("timeoutは0.1〜120秒です。")
            if op == "app.list_each" and s["target"].get("type") != "Button":
                raise PlanError("app.list_eachのtargetは実行ボタンを指定してください。")
            if "interval" in s and not _bounded(s["interval"], 0.1, 30):
                raise PlanError("intervalは0.1〜30秒です。")
            if op == "app.wait_focused_text" and not s["value"].strip():
                raise PlanError("待機する文字列は空にできません。")
            if "seconds" in s and not _bounded(s["seconds"], 0, 120):
                raise PlanError("secondsは0〜120秒です。")
            if s.get("backend", "uia") not in {"uia", "win32"}:
                raise PlanError("backendにはuiaかwin32を指定してください。")
            if s.get("scope", "process") not in {"process", "desktop", "same_process"}:
                raise PlanError("scopeにはprocess、desktop、same_processを指定してください。")
            if s.get("scope") == "same_process" and not have_window:
                raise PlanError("same_processには前のapp.windowが必要です。")
            if op == "app.menu_key" and (not isinstance(s["key"], str) or not re.fullmatch(r"[A-Z0-9]", s["key"])):
                raise PlanError("MENU_KEY のキーは英大文字または数字1文字です。")
            if op == "app.menu" and not valid_path(s["path_labels"]):
                raise PlanError("path_labelsにはメニューから実行項目までの名前を配列で指定してください。")
            if op == "app.keys":
                key_sequence(s["keys"])
            elif op == "app.foreground_keys":
                foreground_key_sequence(s["keys"])
            if s.get("title_match", "exact") not in {"exact", "uws"}:
                raise PlanError("title_matchはexactまたはuwsを指定します。")
            if op in {"app.click_at", "app.drag", "app.activate", "app.pointer"}:
                space = s.get("space", "window")
                if space not in {"screen", "window"}:
                    raise PlanError("spaceはscreenかwindowを指定します。")
                low = 0 if space == "window" and op != "app.activate" else -32768
                for k in (*POINT_KEYS, "width", "height"):
                    if k in s and (type(s[k]) is not int or not (1 if k in {"width", "height"} else low) <= s[k] <= 32767):
                        raise PlanError(f"{k}が有効な整数範囲にありません。")
                allowed = BUTTONS | ({"wheel", "touch"} if op == "app.pointer" else set())
                if s.get("button", "left") not in allowed:
                    raise PlanError("未対応のポインターボタンです。")
            if op == "app.pointer":
                if ("x" in s) != ("y" in s):
                    raise PlanError("xとyは一緒に指定してください。")
                if s["button"] == "wheel":
                    if type(s.get("notches")) is not int or not -120 <= s["notches"] <= 120 or s["notches"] == 0:
                        raise PlanError("ホイールには±1〜120ノッチを指定してください。")
                elif "notches" in s:
                    raise PlanError("ノッチ数はホイールだけに指定できます。")
            if op == "app.drag" and len({"via_x", "via_y", "via_ms"} & set(s)) not in (0, 3):
                raise PlanError("ドラッグ中の移動はvia_x、via_y、via_msをまとめて指定してください。")
            for k in ("delay_ms", "hold_ms", "via_ms"):
                if k in s and not _bounded(s[k], 0, 120000):
                    raise PlanError(f"{k}は0〜120000ミリ秒です。")
            if op == "browser.open":
                if s["channel"] not in {"edge", "chrome"}:
                    raise PlanError("channelにはedgeかchromeを指定してください。")
                have_browser = True
            if op == "browser.close":
                if not have_browser:
                    raise PlanError("先にBROWSER_OPENが必要です。")
                have_browser = False
            if op == "web.goto":
                from urllib.parse import urlparse
                try:
                    url = urlparse(s["url"])
                except ValueError as exc:
                    raise PlanError("URLの形式が正しくありません。") from exc
                if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
                    raise PlanError("ユーザー情報を含まないhttp / https URLを指定してください。")
            if op.startswith("web.") and not have_browser:
                raise PlanError("先にbrowser.openが必要です。")
            if op == "app.start":
                have_window = False
            elif op == "app.terminate":
                if (not isinstance(s["name"], str) or
                        not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+[.]exe', s["name"], re.I)):
                    raise PlanError("TERMINATEには拡張子付きの実行ファイル名だけを指定してください。")
                have_window = False
            elif op == "app.window":
                have_window = True
            elif op.startswith("app.") and op != "app.foreground_keys" and not have_window:
                raise PlanError("先にapp.windowが必要です。")
            if "target" in s:
                target = s["target"]
                if not isinstance(target, dict) or not target or any(not isinstance(v, str) or not v.strip() for v in target.values()):
                    raise PlanError("targetを空でない文字列値を持つオブジェクトで指定してください。")
                if op == "app.action":
                    kind = target.get("type")
                    if s["action"] not in KINDS.get(kind, ()):
                        raise PlanError("この部品の録画操作には対応していません。")
                    if type(s.get("popup", False)) is not bool or (s.get("popup") and kind != "MenuItem"):
                        raise PlanError("popupはメニュー項目だけで使える真偽値です。")
                keys = set(target)
                if op.startswith("app.") and (keys - WIN_KEYS or not keys & {"name", "id"}):
                    raise PlanError("ウィンドウ要素にはnameまたはidと、必要ならtypeを指定してください。")
                if op.startswith("web.") and (keys - WEB_KEYS or keys not in ({"css"}, {"label"}, {"text"}, {"role"}, {"role", "name"})):
                    raise PlanError("Web要素はcss、label、text、またはrole＋任意のnameから一つを指定してください。")
            ready.append(s)
        except (TypeError, ValueError) as exc:
            compiler_errors.append(f"{at}: {exc}")
    if compiler_errors:
        raise PlanError("\n".join(compiler_errors))
    return ready, (have_window, have_browser)

def _bounded(n, lo, hi):
    return type(n) in (int, float) and lo <= n <= hi and math.isfinite(n)

def validate(plan):
    from .flow import compile_plan
    return compile_plan(plan)

def execute(plan, cancel, log, base, desk_factory=None, web_factory=None, manual=None):
    steps = validate(plan)  # No actions at all until every step has passed validation.
    from .flow import ScriptHalt, contains_pause, selected_steps
    if manual is None and contains_pause(steps):
        raise PlanError("手動確認を含む手順はpuwscの画面から実行してください。")
    from .drivers import DesktopDriver
    from .browser_session import PlaybackBrowser
    desk = web = None
    def desktop():
        nonlocal desk
        desk = desk or (desk_factory or DesktopDriver)(base, cancel)
        return desk
    def control(*args):
        return desktop().control(*args)
    @contextmanager
    def call_scope():
        nonlocal desk
        previous, desk = desk, None
        try:
            yield
        finally:
            desk = previous
    try:
        for i, s in enumerate(selected_steps(steps, base, cancel, log, control, call_scope), 1):
            if cancel.is_set():
                raise Stopped()
            op, timeout = s["op"], s.get("timeout", 10)
            log(f"手順 {i}  {op}")
            try:
                if op.startswith("app."):
                    desktop().run(s, timeout)
                elif op.startswith(("web.", "browser.")):
                    web = web or (web_factory or PlaybackBrowser)()
                    web.run(s, timeout)
                elif op == "manual.pause":
                    if not manual(s["message"]):
                        raise Stopped()
                elif op == "sleep":
                    if cancel.wait(s["seconds"]):
                        raise Stopped()
                elif op == "file.wait":
                    p = Path(base) / s["path"]
                    deadline = time.monotonic() + timeout
                    while not p.is_file():
                        if time.monotonic() >= deadline:
                            raise TimeoutError("ファイルが現れませんでした。")
                        if cancel.wait(0.1):
                            raise Stopped()
            except Stopped:
                raise
            except Exception as exc:
                detail = ("入力できませんでした。" if op in {"app.fill", "web.fill"} else str(exc))
                origin = s.get("source_line")
                origin_label = f"、元ファイル {origin} 行" if origin else ""
                raise RuntimeError(f"手順 {i}（{op}{origin_label}）で停止しました: {detail}") from exc
        if cancel.is_set():
            raise Stopped()
        log("完了")
        return 0
    except ScriptHalt as stop:
        log(f"EXITEXITで手順を終了しました（終了コード {stop.code}）。")
        return stop.code
    finally:
        if web is not None:
            web.close()
