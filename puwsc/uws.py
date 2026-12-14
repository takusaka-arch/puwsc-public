"""Parse a subset of UWSC into puwsc execution steps."""
import codecs
from pathlib import Path
import re

from .core import read_bytes
from .uwsstructure import inline, nest, recognize, split_args
from .pointersteps import parse_btn, parse_mmv
from .uwsexpr import compile_expr
from .uwscontrols import explicit_windows, AUTH as _AUTH

def decode_uws(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp932")

def _without_comment(line):
    quote = None
    for i, char in enumerate(line):
        if quote:
            if char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif line[i:i+2] == "//":
            return line[:i].strip()
    return line.strip()

_Q = r"""(?:"([^"]*)"|'([^']*)')"""
def _arg(match, i=1):
    return match[i] if match[i] is not None else match[i+1]

_GETID = r"GETID\s*\(\s*" + _Q + r"(?:\s*,\s*" + _Q + r")?\s*\)"
_BTN = re.compile(r"BTN\s*\(\s*(LEFT|RIGHT)\s*,\s*(CLICK|DOWN|UP|[012])\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*(?:,\s*(\d+(?:\.\d+)?))?\s*\)", re.I)
_ALIASES = {"RETURN": "ENTER", "ESCAPE": "ESC", "BACK": "BACKSPACE", "PRIOR": "PGUP", "NEXT": "PGDN"}
_ID = r"[a-z_]\w*"

_CLICK_IN = re.compile(r"CLKITEM\s*\(\s*" + _GETID +
                       r"\s*,\s*" + _Q + r"\s*,\s*CLK_BTN\s*\)", re.I)
_KBD_START = re.compile(r"KBD\s*\(", re.I)
_LIST = re.compile(r"(?:DIM\s+)?(" + _ID + r")\s*=\s*GETITEM\s*\(\s*(" + _ID +
                   r")\s*,\s*ITM_LIST\s*,\s*-1\s*\)", re.I)
_SHIFT_DOWN = re.compile(r"KBD\s*\(\s*VK_SHIFT\s*,\s*DOWN\s*,\s*\d+\s*\)", re.I)
_WAIT = re.compile(r"WHILE\s+GETSTR\s*\(\s*" + _GETID +
                   r"\s*,\s*0\s*\)\s*<>\s*" + _Q, re.I)
_SLEEP = re.compile(r"SLEEP\s*\(\s*(\d+(?:\.\d+)?)\s*\)", re.I)

def list_block(head, tail):
    # Recognize only the literal count -> select each by name -> invoke button idiom.
    count, obj = map(re.escape, head.groups())
    start = 1 if tail and _SHIFT_DOWN.fullmatch(tail[0]) else 0
    group = tail[start:start+4]
    if len(group) != 4:
        return None
    f = re.fullmatch(r"FOR\s+(" + _ID + r")\s*=\s*0\s+TO\s+" + count + r"\s*-\s*1", group[0], re.I)
    if not f or not re.fullmatch(
        r"CLKITEM\s*\(\s*" + obj + r"\s*,\s*ALL_ITEM_LIST\s*\[\s*" + re.escape(f[1]) +
        r"\s*\]\s*,\s*CLK_LIST\s*\)", group[1], re.I):
        return None
    b = re.fullmatch(r"CLKITEM\s*\(\s*" + obj + r"\s*,\s*" + _Q +
                     r"\s*,\s*CLK_BTN\s*\)", group[2], re.I)
    if not b or group[3].casefold() != "next":
        return None
    return start + 4, _arg(b)

def getid(match, start):
    title = _arg(match, start)
    cls = _arg(match, start + 2)
    return title, cls

def prepare_acw(tail):
    if tail is None:
        return {}
    parts = [x.strip() for x in tail.split(",")]
    if not 1 <= len(parts) <= 5:
        return None
    result = {}
    for key, value in zip(("x", "y", "width", "height", "delay_ms"), parts):
        if not value:
            continue
        if key == "delay_ms" and re.fullmatch(r"\d+(?:\.\d+)?",value) and float(value) <= 120000:
            result[key] = float(value)
        elif key != "delay_ms" and re.fullmatch(r"-?\d{1,5}",value):
            val = int(value)
            if not (1 if key in {"width", "height"} else -32768) <= val <= 32767:
                return None
            result[key] = val
        else:
            return None
    return result

def mouse_step(line):
    m = _BTN.fullmatch(line)
    if not m:
        return None
    button, state, x, y, delay = m.groups()
    if len(x) > 6 or len(y) > 6:
        return None
    x, y, delay = int(x), int(y), float(delay or 0)
    if not -32768 <= x <= 32767 or not -32768 <= y <= 32767 or delay > 120000:
        return None
    state = {"0": "CLICK", "1": "DOWN", "2": "UP"}.get(state, state.upper())
    return button.lower(), state, x, y, delay

def convert(data, name="UWSCから変換"):
    steps, symbols = [], {}
    current, armed, authentication = None, False, False
    lines = [(index, raw, _without_comment(raw)) for index, raw in enumerate(decode_uws(data).splitlines(), 1)]
    lines = [(n, raw, line) for n, raw, line in lines if line]
    lines = list(inline(lines))
    declarations = {m[1].casefold() for _, _, row in lines
                     if (m := re.match(r"(?:PROCEDURE|FUNCTION)\s+(" + _ID + r")\s*\(", row, re.I))}
    pos = 0
    launched = False
    started = False
    branched = False
    flow_depth = 0
    while pos < len(lines):
        index, raw, line = lines[pos]
        pos += 1
        def emit(op, **kw):
            steps.append({"op": op, **kw, "source_line": index})
        def window(target):
            nonlocal current, armed, authentication
            title, cls = target
            current, armed = target, False
            is_auth = bool(_AUTH.search(title))
            if is_auth:
                if not authentication:
                    emit("manual.pause", message="ログインは別のアプリで手動で済ませ、次に操作する画面を開いてから「続行」を押してください。")
            else:
                kw = {"class_name": cls} if cls else {}
                emit("app.window", title=title, scope="process" if launched else "desktop", backend="uia", title_match="uws" if cls else "exact", **kw)
            authentication = is_auth

        if m := re.fullmatch(r"(?:(?:DIM\s+)?(" + _ID + r")\s*=\s*)?EXEC\s*\(\s*" +
                            _Q + r"\s*\)", line, re.I):
            arg = _arg(m, 2)
            if flow_depth:
                emit("unsupported", reason="制御ブロック内のEXECは未対応です。")
                continue
            if Path(arg).suffix.lower() == ".exe" and not authentication:
                emit("app.start", path=arg)
                launched = bool(m[1])
                started = True
                symbols.clear()
                current, armed = None, False
                continue
        if (started and not armed and _KBD_START.match(line) and
                (pos == 1 or not _KBD_START.match(lines[pos-2][2]))):
            end = pos
            while end < len(lines) and _KBD_START.match(lines[end][2]):
                end += 1
            upcoming = _CLICK_IN.fullmatch(lines[end][2]) if end < len(lines) else None
            if upcoming and _AUTH.search(_arg(upcoming)):
                window(getid(upcoming, 1))
                pos = end + 1
                continue
        if m := _CLICK_IN.fullmatch(line):
            target = getid(m, 1)
            if target[0] and _arg(m, 5):
                window(target)
                if not authentication:
                    emit("app.click", target={"name": _arg(m, 5), "type": "Button"})
                continue
        if m := re.fullmatch(r"(?:DIM\s+)?(" + _ID + r")\s*=\s*" + _GETID, line, re.I):
            target = getid(m, 2)
            if flow_depth:
                emit("unsupported", reason="制御ブロック内のGETID変数定義は未対応です。CLKITEM内で画面を指定してください。")
                continue
            if target[0]:
                symbols[m[1].casefold()] = target
                window(target)
                continue
        m = re.fullmatch(r"ACW\s*\(\s*" + _GETID + r"\s*(?:,\s*([^()]*))?\)", line, re.I)
        v = None if m else re.fullmatch(r"ACW\s*\(\s*(" + _ID + r"|0)\s*(?:,\s*([^()]*))?\)", line, re.I)
        if m or v:
            target = getid(m, 1) if m else current if v[1] == "0" else symbols.get(v[1].casefold())
            geo = prepare_acw(m[5] if m else v[2])
            if target and target[0] and geo is not None:
                # Retain UWSC's unique exact-then-partial title lookup for ACW.
                window(target)
                if not authentication:
                    steps[-1]["title_match"] = "uws"
                    emit("app.activate", **geo)
                    armed = True
                continue
        if authentication:
            # Do not export old login input, even to the 'original' diagnostic.
            # Any unexplained commands block execution instead of being skipped.
            if re.match(r"(?:KBD|BTN|SLEEP)\s*\(",line,re.I):
                continue
            emit("unsupported", reason="ログイン周辺の未対応命令です。ログイン後の画面を指定し直してください。")
            continue
        if m := re.fullmatch(r"TERMINATE\s*\(\s*" + _Q + r"\s*\)", line, re.I):
            emit("app.terminate", name=_arg(m))
            current, armed, launched, started = None, False, False, False
            symbols.clear()
            continue
        if m := _LIST.fullmatch(line):
            target = symbols.get(m[2].casefold())
            block = list_block(m, [row[2] for row in lines[pos:pos+5]])
            if target and block:
                if target != current:
                    window(target)
                emit("app.list_each", target={"name": block[1], "type": "Button"},
                     timeout=120)
                pos += block[0]
                continue
        if (m := _WAIT.fullmatch(line)) and pos + 1 < len(lines):
            tick = _SLEEP.fullmatch(lines[pos][2])
            target = getid(m, 1)
            if (target[0] and not _AUTH.search(target[0]) and _arg(m, 5)
                    and tick and 0.1 <= float(tick[1]) <= 30 and lines[pos+1][2].casefold() == "wend"):
                window(target)
                emit("app.wait_focused_text", value=_arg(m, 5), interval=float(tick[1]), timeout=120)
                pos += 2
                continue
        if m := re.fullmatch(r"CLKITEM\s*\(\s*(" + _ID + r")\s*,\s*" + _Q + r"(?:\s*,\s*(CLK_BTN))?\s*\)", line, re.I):
            target = symbols.get(m[1].casefold())
            if target and not _AUTH.search(target[0]):
                if target != current or branched:
                    window(target)
                selector = {"name": _arg(m, 2)}
                if m[4]:
                    selector["type"] = "Button"
                emit("app.click", target=selector)
                continue
        if m := re.fullmatch(r"CLKITEM\s*\(\s*(" + _ID +
                             r")\s*,\s*(.+)\s*,\s*CLK_BTN\s*\)", line, re.I):
            target = symbols.get(m[1].casefold())
            if target and not _AUTH.search(target[0]):
                try:
                    expr = explicit_windows(m[2], symbols)
                    compile_expr(expr, allow_unknown=True)
                except ValueError as exc:
                    emit("unsupported", reason=str(exc))
                    continue
                if target != current or branched:
                    window(target)
                emit("uws.click", expr=expr, **({"within_launch": True} if launched else {}))
                continue
        if m := re.fullmatch(r"KBD\s*\(\s*VK_([a-z0-9]+)\s*(?:,\s*(?:CLICK|0)\s*(?:,\s*(\d+(?:\.\d+)?))?)?\s*\)", line, re.I):
            if armed or started:
                from .inputops import foreground_key_sequence, key_sequence
                key, delay = _ALIASES.get(m[1].upper(),m[1].upper()), float(m[2] or 0)
                try:
                    (key_sequence if armed else foreground_key_sequence)(key)
                except ValueError:
                    pass
                else:
                    if delay <= 120000:
                        op = "app.keys" if armed else "app.foreground_keys"
                        emit(op, keys=key, delay_ms=delay)
                        continue
        mouse = mouse_step(line)
        if armed and mouse:
            button, state, x, y, delay = mouse
            if state == "CLICK":
                emit("app.click_at", x=x, y=y, button=button, space="screen", delay_ms=delay)
                continue
            following = mouse_step(lines[pos][2]) if pos < len(lines) else None
            if state == "DOWN" and following and following[0] == button and following[1] == "UP":
                emit("app.drag", x=x, y=y, to_x=following[2], to_y=following[3], button=button,
                     space="screen", delay_ms=delay, hold_ms=following[4])
                pos += 1
                continue
        if re.match(r"BTN\s*\(", line, re.I):
            try:
                if current is None and not branched:
                    raise ValueError("BTNの前に対象ウィンドウを指定してください。")
                parsed = parse_btn(line, split_args)
                if parsed is None:
                    raise ValueError("BTNの引数を確認してください。")
                button, state, xy, delay = parsed
                consumed = 0
                if button == "wheel":
                    kind, args = button, [state, *xy, delay]
                elif state == "click":
                    kind, args = button, [*xy, delay]
                elif state == "down" and xy and button != "touch":
                    next_pos = pos
                    via = parse_mmv(lines[next_pos][2], split_args) if next_pos < len(lines) else None
                    if via:
                        next_pos += 1
                    up = parse_btn(lines[next_pos][2], split_args) if next_pos < len(lines) else None
                    if up is None or up[:2] != (button, "up") or not up[2]:
                        raise ValueError("BTNのDOWNは同じボタンのUPと組にし、両方の座標を指定してください。")
                    kind, args = "drag-" + button, [*xy, *up[2], delay, up[3], *(via or ())]
                    consumed = next_pos - pos + 1
                else:
                    raise ValueError("単独のDOWN/UPやタッチの長押しには対応していません。")
                args = [explicit_windows(x, symbols) for x in args]
                for x in args:
                    compile_expr(x, allow_unknown=True)
            except ValueError as exc:
                emit("unsupported", reason=str(exc))
            else:
                emit("uws.btn", kind=kind, args=args, **({"within_launch": True} if launched else {}))
                pos += consumed
            continue
        if m := re.fullmatch(r"SLEEP\s*\(\s*(\d+(?:\.\d+)?)\s*\)", line, re.I):
            secs = float(m[1])
            if 0 <= secs <= 120:
                emit("sleep", seconds=secs)
                continue
        if re.match(r"(?:FPUT|FCLOSE)\s*\(", line, re.I):
            try:
                compile_expr(line, allow_unknown=True)
            except ValueError as exc:
                emit("unsupported", reason=str(exc))
            else:
                emit("uws.file", expr=line)
            continue
        if re.match(r"CTRLWIN\s*\(", line, re.I):
            expr = explicit_windows(line, symbols)
            try:
                compile_expr(expr, allow_window_action=True)
            except ValueError as exc:
                emit("unsupported", reason=str(exc))
            else:
                emit("uws.window_action", expr=expr, **({"within_launch": True} if launched else {}))
                # A previously armed raw-input target is no longer guaranteed to be foreground.
                armed = False
            continue
        if re.match(r"SENDSTR\s*\(", line, re.I):
            expr = explicit_windows(line, symbols)
            try:
                compile_expr(expr, allow_send=True, allow_unknown=True)
            except ValueError as exc:
                emit("unsupported", reason=str(exc))
            else:
                emit("uws.send", expr=expr, **({"within_launch": True} if launched else {}))
            continue
        try:
            node = recognize(line)
        except ValueError as exc:
            emit("unsupported", reason=str(exc))
            continue
        if node:
            op = node["op"]
            if op == "uws.invoke" and node["name"].casefold() not in declarations:
                emit("unsupported", reason="未対応の命令、または未定義の手続きです。")
                continue
            if op in {"uws.for", "uws.each", "uws.while", "uws.repeat", "uws.if", "uws.select", "uws.def"}:
                flow_depth += 1
            if op in {"uws.next", "uws.wend", "uws.until", "uws.endif", "uws.selend", "uws.fend"}:
                flow_depth = max(0, flow_depth - 1)
            if op not in {"uws.print", "uws.sleep", "uws.set"}:
                # Across control-flow edges the previous focus is not guaranteed.
                branched, armed, current = True, False, None
            try:
                for key in ("expr", "start", "end", "stride"):
                    if key in node:
                        node[key] = explicit_windows(node[key], symbols)
                        compile_expr(node[key], allow_unknown=True)
                if "args" in node:
                    node["args"] = [explicit_windows(x, symbols) for x in node["args"]]
                if "var" in node:
                    symbols.pop(node["var"].casefold(), None)
                if op == "uws.def":
                    for param in node["params"]:
                        symbols.pop(param.casefold(), None)
                if launched and any(k in node for k in ("expr", "start", "end", "stride", "args")):
                    node["within_launch"] = True
            except ValueError as exc:
                # Keep the structure intact so a nested error points to its own line.
                if op in {"uws.for", "uws.each", "uws.while", "uws.until", "uws.if", "uws.elseif", "uws.select", "uws.case"}:
                    emit(op, **{k: v for k, v in node.items() if k != "op"})
                else:
                    emit("unsupported", reason=str(exc))
                continue
            emit(op, **{k: v for k, v in node.items() if k != "op"})
            continue
        reason = ("先にACWで対象画面を指定し、対応するキーまたは座標を確認してください。" if re.match(r"(?:KBD|BTN)\s*\(", line, re.I) else "未対応の書式です。内容を確認して対応命令に置き換えてください。")
        if _KBD_START.match(line) or _AUTH.search(line):
            emit("unsupported", reason=reason)
        else:
            emit("unsupported", original=raw.rstrip(), reason=reason)
        symbols.clear()
        current, armed = None, False
    return {"version": 1, "name": name, "steps": nest(steps)}

def read_uws(path, *, source_bytes=None):
    from .uwsinclude import load_tree
    path = Path(path).resolve()

    def read(candidate):
        if source_bytes is not None and candidate == path:
            return source_bytes
        return read_bytes(candidate)

    return load_tree(path, read, convert)
