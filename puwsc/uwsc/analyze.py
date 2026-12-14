"""Static check of a UWSC program: syntax plus functions puwsc does not have yet."""
from collections import Counter
from dataclasses import fields, is_dataclass
from pathlib import Path

from . import parser as P
from .builtins import BUILTINS
from .constants import CONSTANTS
from .runtime import read_source

_KNOWN_NAMES = {"TRUE", "FALSE", "EMPTY", "NULL", "NOTHING", "RESULT", "PARAM_STR", "ALL_ITEM_LIST",
                "ALL_WIN_ID", "GETDIR_FILES", "TRY_ERRLINE", "TRY_ERRMSG"}


def _walk_expr(node, out):
    if not isinstance(node, tuple) or not node:
        return
    kind = node[0]
    if kind == "call":
        out.append(node[1])
        for a in node[2]:
            _walk_expr(a, out)
        return
    for part in node[1:]:
        if isinstance(part, tuple):
            _walk_expr(part, out)
        elif isinstance(part, list):
            for p in part:
                _walk_expr(p, out)


def _walk(body, calls):
    for stmt in body:
        lines = []
        for f in fields(stmt):
            _collect(getattr(stmt, f.name), lines, calls)
        for name in lines:
            calls.append((stmt.line, name))


def _collect(value, names, calls):
    if isinstance(value, tuple) and value and not isinstance(value[0], str):
        for v in value:
            _collect(v, names, calls)
    elif isinstance(value, tuple):
        _walk_expr(value, names)
    elif isinstance(value, list):
        for v in value:
            if is_dataclass(v) and isinstance(v, P.Node):
                _walk([v], calls)
            else:
                _collect(v, names, calls)
    elif is_dataclass(value) and isinstance(value, P.Node):
        _walk([value], calls)


def analyze_program(program):
    calls = []
    _walk(program.body, calls)
    for fn in program.functions.values():
        _walk(fn.body, calls)
    unsupported = []
    used = Counter()
    for line, name in calls:
        key = name.upper()
        used[key] += 1
        if key not in BUILTINS and key not in program.functions:
            unsupported.append((line, name))
    return {"used": used, "unsupported": sorted(unsupported)}


def analyze_file(path):
    path = Path(path)
    program = P.parse(read_source(path), path)
    report = analyze_program(program)
    # CALLed scripts are checked too, relative to the caller.
    for stmt in _calls_of(program.body):
        target = path.parent / stmt.path
        if not target.suffix:
            target = target.with_suffix(".uws")
        if not target.exists():
            report["unsupported"].append((stmt.line, f"CALL {stmt.path}（ファイルなし）"))
    return program, report


def analyze_source(text, base_dir="."):
    """Same as analyze_file, for UWSC text typed into the editor."""
    base_dir = Path(base_dir)
    program = P.parse(text, None)
    report = analyze_program(program)
    for stmt in _calls_of(program.body):
        target = base_dir / stmt.path
        if not target.suffix:
            target = target.with_suffix(".uws")
        if not target.exists():
            report["unsupported"].append((stmt.line, f"CALL {stmt.path}（ファイルなし）"))
    return program, report


def looks_like_puws(text):
    """puwsc's own line format starts with PUWSC(1); anything else is UWSC."""
    from .lexer import strip_comment
    for raw in text.splitlines():
        line = strip_comment(raw).strip(" \t\r\u3000")
        if line:
            return line.upper().replace(" ", "").startswith("PUWSC(")
    return True


def _calls_of(body):
    for stmt in body:
        if isinstance(stmt, P.Call):
            yield stmt
        for f in fields(stmt):
            v = getattr(stmt, f.name)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, P.Node):
                        yield from _calls_of([item])
                    elif isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], list):
                        yield from _calls_of([x for x in item[1] if isinstance(x, P.Node)])


def format_report(report):
    if not report["unsupported"]:
        return "事前チェック合格: 未対応の関数はありません。まだ実行していません。"
    rows = [f"{line}行目: {name}" for line, name in report["unsupported"]]
    text = "未対応の関数・命令があります（実行するとその行で停止します）:\n" + "\n".join(rows)
    if {name.upper() for _, name in report["unsupported"]} & {"WINDOW", "ACTION", "MENU", "CLICK_AT"}:
        text += ("\n\nWINDOW / ACTION などは puwsc 形式の命令です。UWSC と混ぜて書くことはできません。"
                 "puwsc 形式で実行するには、最初の命令の行に PUWSC(1) を書いてください。")
    return text


__all__ = ["analyze_file", "analyze_program", "format_report", "CONSTANTS", "_KNOWN_NAMES"]
