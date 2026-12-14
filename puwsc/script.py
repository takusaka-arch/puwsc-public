"""Readable one-command-per-line puwsc documents, without executing Python."""
import ast
import json
import math
from pathlib import Path
import re

from .core import LIMIT, OPS, WEB_KEYS, WIN_KEYS, PlanError, load, read_bytes
from .flow import UWS_SCHEMA
from .uws import read_uws

TEXT_EXT = ".puws"
COMMANDS = {op: op.removeprefix("app.").replace(".", "_").upper()
            for op in (*OPS, *UWS_SCHEMA, "unsupported")}
COMMANDS["manual.pause"] = "PAUSE"
OPS_FOR = {cmd: op for op, cmd in COMMANDS.items()}
POSITIONAL = {
    "app.start": ("path",), "app.terminate": ("name",), "app.window": ("title",), "app.menu": ("path_labels",), "app.menu_key": ("key",),
    "app.action": ("name",), "app.click": ("name",), "app.fill": ("name", "value"),
    "app.select": ("name", "value"), "app.check": ("name",), "app.wait": ("name",),
    "app.keys": ("keys",), "app.foreground_keys": ("keys",), "app.wait_focused_text": ("value", "interval"),
    "app.click_at": ("x", "y"), "app.drag": ("x", "y", "to_x", "to_y"),
    "app.pointer": ("button",), "browser.open": ("channel",), "web.goto": ("url",),
    "file.wait": ("path",), "manual.pause": ("message",), "sleep": ("seconds",),
    "if.file_exists": ("path",), "for.each": ("var", "items"),
    "uws.if": ("expr",), "uws.select": ("expr",), "uws.case": ("args",),
    "uws.for": ("var", "start", "end", "stride"), "uws.each": ("var", "expr"),
    "uws.while": ("expr",), "uws.repeat": ("expr",), "uws.call": ("file",),
}
BRANCH = {"if.file_exists", "uws.if"}
BLOCKS = {
    **{op: "then" for op in BRANCH},
    "for.each": "steps", "uws.for": "body", "uws.each": "body", "uws.while": "body",
    "uws.repeat": "body", "uws.call": "body", "uws.def": "body",
}
OPS_FOR.update({"IF_FILE_EXISTS": "if.file_exists", "FOR_EACH": "for.each"})
COMMANDS.update({v: k for k, v in OPS_FOR.items()})
FLAT_TARGET = {op: (WEB_KEYS if op.startswith("web.") else WIN_KEYS)
               for op, (required, _) in OPS.items() if "target" in required}
IDENT = re.compile(r"[A-Za-z_]\w*\Z", re.ASCII)
SKIP_FIELDS = {"op", "source_line"}
HEADER = "// puwsc: 1行に1命令。// はコメント。\n"


def _uncomment(line):
    quote = None
    escaped = False
    for i, ch in enumerate(line):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in {"'", '"'}:
            quote = ch
        elif ch == "/" and line[i:i+2] == "//":
            return line[:i].strip()
    return line.strip()


def _scalar(value):
    if type(value) is float and not math.isfinite(value):
        raise ValueError("有限の数値を指定してください。")
    if type(value) not in {str, int, float, bool}:
        raise ValueError("引数は文字列、数値、真偽値またはその配列で指定してください。")
    if isinstance(value, str) and any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        raise ValueError("不正なUnicode文字は指定できません。")
    return value


def _literal(node, allow_list=True):
    if isinstance(node, ast.Constant):
        return _scalar(node.value)
    if isinstance(node, ast.Name) and node.id.casefold() in {"true", "false"}:
        return node.id.casefold() == "true"
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub))
            and isinstance(node.operand, ast.Constant) and type(node.operand.value) in {int, float}):
        return _scalar(-node.operand.value if isinstance(node.op, ast.USub) else node.operand.value)
    if allow_list and isinstance(node, ast.List) and len(node.elts) <= 1000:
        return [_literal(item, False) for item in node.elts]
    raise ValueError("引数はリテラルのみです。変数の置換は文字列の中に ${名前} と書きます。")


def _command(line):
    try:
        expr = ast.parse(line, mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("命令(引数) の形式で1行に書いてください。") from exc
    if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Name) or not IDENT.fullmatch(expr.func.id):
        raise ValueError("命令(引数) の形式で1行に書いてください。")
    kw = {}
    for arg in expr.keywords:
        if arg.arg is None or arg.arg in kw or not IDENT.fullmatch(arg.arg):
            raise ValueError("引数名が重複しているか、指定できない名前です。")
        kw[arg.arg] = _literal(arg.value)
    return expr.func.id.upper(), [_literal(a) for a in expr.args], kw


def _bind(op, args, kw):
    names = POSITIONAL.get(op, ())
    if len(args) > len(names):
        raise ValueError("位置引数が多すぎます。追加の指定は名前=値で書いてください。")
    values = dict(zip(names, args))
    if values.keys() & kw.keys():
        raise ValueError("同じ引数を2回指定しています。")
    values.update(kw)
    if op in FLAT_TARGET:
        values["target"] = {key: values.pop(key) for key in tuple(values) if key in FLAT_TARGET[op]}
    # Block children and internal op metadata can never be supplied as arguments.
    if values.keys() & (SKIP_FIELDS | {"body", "steps", "then", "else", "cases"}):
        raise ValueError("この名前は引数に使えません。")
    return values


def parse_script(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > LIMIT:
        raise PlanError("手順ファイルは1 MBまでです。")
    plan = {"version": 1, "steps": []}
    stack = []
    current = plan["steps"]
    version_seen = False
    count = 0
    for n, raw in enumerate(text.split("\n"), 1):
        line = _uncomment(raw)
        if not line:
            continue
        try:
            cmd, args, kw = _command(line)
            if cmd in {"PUWSC", "NAME", "VAR"}:
                if stack or plan["steps"] or kw:
                    raise ValueError("PUWSC、NAME、VARは操作手順より前に置いてください。")
                if cmd == "PUWSC" and len(args) == 1 and type(args[0]) is int and args[0] == 1 and not version_seen:
                    version_seen = True
                elif cmd == "NAME" and len(args) == 1 and isinstance(args[0], str) and "name" not in plan:
                    plan["name"] = args[0]
                elif (cmd == "VAR" and len(args) == 2 and all(isinstance(x, str) for x in args)
                      and IDENT.fullmatch(args[0]) and args[0] not in plan.get("vars", {})):
                    plan.setdefault("vars", {})[args[0]] = args[1]
                else:
                    raise ValueError("ヘッダーの指定が重複しているか無効です。")
                continue
            if cmd == "END":
                if not stack or args or kw:
                    raise ValueError("END()に対応するブロックがありません。")
                _, current, _ = stack.pop()
                continue
            count += 1
            if count > 1000:
                raise ValueError("手順は1,000件までです。")
            if cmd in {"ELSE", "CASE", "DEFAULT"}:
                if not stack:
                    raise ValueError("分岐ブロックの外には書けません。")
                block, parent, sections = stack[-1]
                if cmd == "ELSE" and block["op"] in BRANCH and not args and not kw and not sections:
                    sections.add(cmd)
                    current = block["else"]
                elif cmd == "CASE" and block["op"] == "uws.select" and "DEFAULT" not in sections:
                    case = {"op":"uws.case", **_bind("uws.case", args, kw), "body":[], "source_line":n}
                    block["cases"].append(case)
                    current = case["body"]
                elif cmd == "DEFAULT" and block["op"] == "uws.select" and not args and not kw and cmd not in sections:
                    sections.add(cmd)
                    current = block["else"]
                else:
                    raise ValueError("分岐の書き方または順番を確認してください。")
                continue
            op = OPS_FOR.get(cmd)
            if op is None:
                raise ValueError(f"未対応の命令: {cmd}")
            if current is None:
                raise ValueError("UWS_SELECTの直後にCASE()かDEFAULT()を指定してください。")
            step = {"op": op, **_bind(op, args, kw), "source_line": n}
            current.append(step)
            if op in BLOCKS or op == "uws.select":
                if len(stack) >= 8:
                    raise ValueError("入れ子は8段までです。")
                stack.append((step, current, set()))
                if op == "uws.select":
                    step["cases"], step["else"] = [], []
                    current = None
                else:
                    if op in BRANCH:
                        step["else"] = []
                    current = step[BLOCKS[op]] = []
        except (ValueError, RecursionError) as exc:
            raise PlanError(f"{n} 行: {exc}") from exc
    if stack:
        raise PlanError(f"{stack[-1][0]['source_line']} 行: ブロックをEND()で閉じてください。")
    return plan


def _value(value):
    if isinstance(value, list):
        if len(value) > 1000:
            raise PlanError("配列が大きすぎます。")
        return "[" + ", ".join(_value(_scalar(item)) for item in value) + "]"
    _scalar(value)
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    # JSON string escaping is also accepted by the literal-only Python parser.
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _format(cmd, args=(), kw=None):
    fields = [_value(value) for value in args]
    for key, value in (kw or {}).items():
        if not IDENT.fullmatch(key):
            raise PlanError(f"引数名をスクリプトにできません: {key}")
        fields.append(f"{key}={_value(value)}")
    return f"{cmd}({', '.join(fields)})"


def format_steps(steps):
    lines = []
    count = 0
    def one(step, cmd, indent, omit=()):
        op = step["op"]
        options = {k:v for k,v in step.items() if k not in SKIP_FIELDS and k not in omit}
        if op in FLAT_TARGET and "target" in options:
            target = options.pop("target")
            if (not isinstance(target, dict) or set(target) & options.keys()
                    or not set(target) <= FLAT_TARGET[op]):
                raise PlanError("対象の指定をスクリプトに変換できません。")
            options.update(target)
        args = []
        for k in POSITIONAL.get(op, ()):
            if k not in options:
                break
            args.append(options.pop(k))
        lines.append("    " * indent + _format(cmd, args, options))
    def mark(cmd, depth):
        lines.append("    " * depth + cmd + "()")
    def walk(group, depth):
        nonlocal count
        if not isinstance(group, list) or depth > 8:
            raise PlanError("手順の配列または入れ子を確認してください。")
        for step in group:
            count += 1
            if count > 1000 or not isinstance(step, dict):
                raise PlanError("手順は1,000件までです。")
            op = step.get("op")
            if not isinstance(op, str) or op not in COMMANDS:
                raise PlanError(f"スクリプトに変換できない命令: {op}")
            if op == "uws.select":
                one(step, COMMANDS[op], depth, {"cases", "else"})
                for case in step.get("cases", []):
                    if not isinstance(case, dict) or case.get("op") != "uws.case":
                        raise PlanError("CASEの指定を確認してください。")
                    one(case, "CASE", depth + 1, {"body"})
                    walk(case.get("body", []), depth + 1)
                if step.get("else"):
                    mark("DEFAULT", depth + 1)
                    walk(step["else"], depth + 1)
                mark("END", depth)
            elif op in BLOCKS:
                key = BLOCKS[op]
                one(step, COMMANDS[op], depth, {key, "else"} if op in BRANCH else {key})
                walk(step.get(key, []), depth + 1)
                if op in BRANCH and step.get("else"):
                    mark("ELSE", depth)
                    walk(step["else"], depth + 1)
                mark("END", depth)
            else:
                one(step, COMMANDS[op], depth)
    walk(steps, 0)
    return "\n".join(lines) + ("\n" if lines else "")


def format_script(plan):
    if (not isinstance(plan, dict) or type(plan.get("version")) is not int
            or plan["version"] != 1 or set(plan) - {"version", "name", "vars", "steps"}
            or not isinstance(plan.get("vars", {}), dict)):
        raise PlanError("version: 1 の手順ファイルを指定してください。")
    text = HEADER + "PUWSC(1)\n"
    if "name" in plan:
        text += _format("NAME", [plan["name"]]) + "\n"
    for key, value in plan.get("vars", {}).items():
        text += _format("VAR", [key, value]) + "\n"
    return text + "\n" + format_steps(plan.get("steps"))


def load_workflow(path):
    path = Path(path)
    suffix = path.suffix.casefold()
    if suffix == ".uws":
        return read_uws(path)
    if suffix == ".json":
        return load(path)
    if suffix == TEXT_EXT:
        return parse_script(read_bytes(path).decode("utf-8-sig"))
    raise PlanError(".puws、.uws、.json の手順ファイルを指定してください。")
