"""Recognize control-flow lines without interpreting automation commands."""
import re

from .uwsexpr import IDENT, lex, compile_expr

WORDS = re.compile(r'''"[^"]*"|'[^']*'|[A-Za-z_][A-Za-z_0-9]*''')
OPEN = {"uws.for", "uws.each", "uws.while", "uws.repeat", "uws.if"}


def divide(text, keyword):
    for m in WORDS.finditer(text):
        if m[0].casefold() == keyword.casefold():
            return text[:m.start()].strip(), text[m.end():].strip()
    return text.strip(), None


def inline(lines):
    for n, raw, line in lines:
        if m := re.fullmatch(r"IF\s+(.+)", line, re.I):
            expr, tail = divide(m[1], "then")
            if tail:
                yes, no = divide(tail, "else")
                if yes and (no is None or no):
                    yield n, raw, "IFB " + expr
                    yield n, yes, yes
                    if no is not None:
                        yield n, raw, "ELSE"
                        yield n, no, no
                    yield n, raw, "ENDIF"
                    continue
        yield n, raw, line


def split_args(text):
    if not text.strip():
        return []
    parts, depth, start = [], 0, 0
    for kind, token, left, right in lex(text):
        if kind != "symbol":
            continue
        if token in {"(", "["}:
            depth += 1
        elif token in {")", "]"}:
            depth -= 1
        elif token == "," and depth == 0:
            parts.append(text[start:left].strip())
            start = right
    parts.append(text[start:].strip())
    return parts


def recognize(line):
    if m := re.fullmatch(r"SELECT\s+(.+)", line, re.I):
        return {"op": "uws.select", "expr": m[1]}
    if m := re.fullmatch(r"CASE\s+(.+)", line, re.I):
        return {"op": "uws.case", "args": split_args(m[1])}
    if m := re.fullmatch(r"EXITEXIT(?:\s+(.+))?", line, re.I):
        return {"op": "uws.halt", "expr": m[1] or "0"}
    if line.upper() == "EXIT":
        return {"op": "uws.exit"}
    if m := re.fullmatch(rf"(PROCEDURE|FUNCTION)\s+({IDENT})\s*\(([^()]*)\)", line, re.I):
        params = [x.strip() for x in m[3].split(",")] if m[3].strip() else []
        return {"op": "uws.def", "name": m[2], "params": params, "function": m[1].upper() == "FUNCTION"}
    if m := re.fullmatch(r"""CALL\s+(?:"([^"]+)"|'([^']+)'|([^\s()]+))\s*(?:\((.*)\))?""", line, re.I):
        return {"op": "uws.include", "file": m[1] or m[2] or m[3], "args": split_args(m[4] or "")}
    if m := re.fullmatch(rf"({IDENT})\s*\((.*)\)", line, re.I):
        if m[1].upper() not in {"KBD", "BTN", "ACW", "GETID", "EXEC", "CLKITEM", "SLEEP", "SENDSTR", "GETSTR", "GETITEM", "DOSCMD"}:
            return {"op": "uws.invoke", "name": m[1], "args": split_args(m[2])}
    if m := re.fullmatch(rf"FOR\s+({IDENT})\s*=\s*(.+)", line, re.I):
        start, rest = divide(m[2], "to")
        if rest is not None:
            end, stride = divide(rest, "step")
            return {"op": "uws.for", "var": m[1], "start": start, "end": end,
                    "stride": "1" if stride is None else stride}
    if m := re.fullmatch(rf"FOR\s+({IDENT})\s+IN\s+(.+)", line, re.I):
        return {"op": "uws.each", "var": m[1], "expr": m[2]}
    if m := re.fullmatch(r"(WHILE|UNTIL)\s+(.+)", line, re.I):
        return {"op": "uws." + m[1].lower(), "expr": m[2]}
    if m := re.fullmatch(r"(IFB|IF|ELSEIF)\s+(.+)", line, re.I):
        cond, extra = divide(m[2], "then")
        if extra in (None, ""):
            return {"op": "uws.if" if m[1].lower() != "elseif" else "uws.elseif", "expr": cond}
    if line.upper() in {"NEXT", "REPEAT", "WEND", "ELSE", "ENDIF", "SELEND", "DEFAULT", "FEND"}:
        return {"op": "uws." + line.lower()}
    if m := re.fullmatch(r"(BREAK|CONTINUE)(?:\s+([1-8]))?", line, re.I):
        return {"op": "uws." + m[1].lower(), "levels": int(m[2] or 1)}
    if m := re.fullmatch(r"(SLEEP)\s*\((.+)\)|(?:\b(PRINT)\s+(.+))", line, re.I):
        return {"op": "uws.sleep" if m[1] else "uws.print", "expr": m[2] or m[4]}
    if m := re.fullmatch(rf"(?:DIM\s+)?({IDENT})(\s*\[\s*\])?\s*=\s*(.+)", line, re.I):
        expr = "[" + m[3] + "]" if m[2] else m[3]
        return {"op": "uws.set", "var": m[1], "expr": expr}
    return None


def nest(steps):
    """Build blocks; mispaired markers leave an explicitly unexecutable plan."""
    ends = {"uws.next", "uws.wend", "uws.until", "uws.else", "uws.elseif", "uws.endif", "uws.case", "uws.default", "uws.selend", "uws.fend"}
    i = 0
    def take():
        nonlocal i
        s = steps[i]
        i += 1
        return s
    def fail(s, why):
        raise ValueError(why, s["source_line"])
    def peek():
        return steps[i]["op"] if i < len(steps) else ""
    def require(origin, op):
        if peek() != op:
            fail(origin, f"{op[4:].upper()} が見つかりません。")
        return take()
    def parse(depth):
        if depth > 8:
            fail(steps[i-1], "制御構文の入れ子は8段までです。")
        out = []
        while i < len(steps) and peek() not in ends:
            s = take()
            op = s["op"]
            if op == "uws.select":
                s["cases"] = []
                if peek() != "uws.case":
                    fail(s, "SELECTにはCASEが必要です。")
                while peek() == "uws.case":
                    branch = take()
                    branch["body"] = parse(depth + 1)
                    s["cases"].append(branch)
                s["else"] = []
                if peek() == "uws.default":
                    take()
                    s["else"] = parse(depth + 1)
                require(s, "uws.selend")
            elif op == "uws.def":
                if depth:
                    fail(s, "関数や手続きの定義は最上位に置いてください。")
                s["body"] = parse(depth + 1)
                require(s, "uws.fend")
            elif op == "uws.if":
                head = s
                while True:
                    s["then"] = parse(depth + 1)
                    s["else"] = []
                    if peek() != "uws.elseif":
                        break
                    branch = take()
                    branch["op"] = "uws.if"
                    s["else"] = [branch]
                    s = branch
                if peek() == "uws.else":
                    take()
                    s["else"] = parse(depth + 1)
                require(head, "uws.endif")
                s = head
            elif op in OPEN:
                s["body"] = parse(depth + 1)
                end = {"uws.for": "uws.next", "uws.each": "uws.next",
                       "uws.while": "uws.wend", "uws.repeat": "uws.until"}[op]
                close = require(s, end)
                if op == "uws.repeat":
                    try:
                        compile_expr(close["expr"], allow_unknown=True)
                    except ValueError as exc:
                        fail(close, str(exc))
                    s["expr"] = close["expr"]
                    if close.get("within_launch"):
                        s["within_launch"] = True
            out.append(s)
        return out
    try:
        result = parse(0)
        if i < len(steps):
            fail(steps[i], "対応する開始行がありません。")
        return result
    except ValueError as exc:
        why, line = exc.args
        return [{"op": "unsupported", "reason": why, "source_line": line}]
