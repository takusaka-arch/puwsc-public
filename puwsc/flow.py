"""Bounded structured flow; no eval, arbitrary expressions or user code."""
from contextlib import nullcontext
from pathlib import Path
import re

from .core import PlanError, Stopped, _replace, _validate_flat, _bounded
from .fileops import FileSession
from .pointersteps import ARGUMENTS, POINT_KEYS
from .uwsexpr import IDENT, compile_expr, evaluate, integer, truth, same

UWS_LOOPS = {"uws.for", "uws.each", "uws.while", "uws.repeat"}
UWS_SCHEMA = {
    "uws.for": {"var", "start", "end", "stride", "body"},
    "uws.each": {"var", "expr", "body"},
    "uws.while": {"expr", "body"},
    "uws.repeat": {"expr", "body"},
    "uws.if": {"expr", "then", "else"},
    "uws.set": {"var", "expr"},
    "uws.print": {"expr"}, "uws.sleep": {"expr"}, "uws.click": {"expr"}, "uws.send": {"expr"},
    "uws.break": {"levels"}, "uws.continue": {"levels"},
    "uws.select": {"expr", "cases", "else"},
    "uws.call": {"file", "args", "body"},
    "uws.def": {"name", "params", "function", "body"},
    "uws.invoke": {"name", "args"},
    "uws.window_action": {"expr"}, "uws.file": {"expr"}, "uws.btn": {"kind", "args"},
    "uws.exit": set(), "uws.halt": {"expr"},
}


def compile_plan(plan):
    if not isinstance(plan, dict) or set(plan) - {"version", "name", "vars", "steps"}:
        raise PlanError("version、name、vars、stepsを持つJSONを指定してください。")
    # Validate the common header even when there are only flow instructions.
    header = {k: v for k, v in plan.items() if k != "steps"}
    _validate_flat({**header, "steps": [{"op": "sleep", "seconds": 0}]})
    variables = plan.get("vars", {})
    count = 0

    def definitions(group):
        found = {}
        if isinstance(group, list):
            for s in group:
                if not isinstance(s, dict) or s.get("op") != "uws.def":
                    continue
                name, at = s.get("name"), s.get("source_line", "?")
                if not isinstance(name, str) or not re.fullmatch(IDENT, name):
                    raise PlanError(f"元ファイル {at} 行: 関数名が無効です。")
                name = name.lower()
                if name in found:
                    raise PlanError(f"元ファイル {at} 行: 同名の関数が複数あります。")
                found[name] = s
        return found

    def block(group, scope, env, address="", depth=0, allow_empty=False, loops=0, routines=None, routine=None, top=False):
        nonlocal count
        if depth > 8 or not isinstance(group, list) or len(group) > 1000 or (not group and not allow_empty):
            raise PlanError(f"{address or 'steps'}: 手順は1〜1000件、入れ子は8段までです。")
        routines = definitions(group) if top else (routines or {})
        pure_functions = {n: d.get("params", []) for n, d in routines.items() if d.get("function") is True}
        out = []
        for i, step in enumerate(group, 1):
            here = f"{address}.{i}" if address else str(i)
            count += 1
            if count > 1000:
                raise PlanError("繰り返しを展開した手順が1,000件を超えています。")
            if not isinstance(step, dict):
                raise PlanError(f"手順 {here}: オブジェクトを指定してください。")
            op = step.get("op")
            ln = step.get("source_line")
            if type(ln) is int and ln > 0:
                here += f"（元ファイル {ln} 行）"
            try:
                if routine == "function" and op not in {"uws.set", "uws.for", "uws.each", "uws.while",
                        "uws.repeat", "uws.if", "uws.select", "uws.exit", "uws.break", "uws.continue"}:
                    raise PlanError("FUNCTION内は値の計算と制御命令に対応します。画面操作はPROCEDUREを使ってください。")
                if op == "uws.include":
                    raise PlanError("CALLを含む場合は元の .uws ファイルを開いてください。")
                if isinstance(op, str) and op in UWS_SCHEMA:
                    if set(step) - {"op", "source_line", "within_launch"} != UWS_SCHEMA[op]:
                        raise PlanError("制御命令に必要な項目が一致しません。")
                    if op in {"uws.click", "uws.btn"} and not scope[0]:
                        raise PlanError("先にapp.windowが必要です。")
                    if type(step.get("within_launch", False)) is not bool:
                        raise PlanError("within_launchは真偽値で指定してください。")
                    cooked = dict(step)
                    if "source_line" in step and (type(ln) is not int or ln < 1):
                        raise PlanError("source_lineは正の整数を指定してください。")
                    if "var" in cooked:
                        name = cooked["var"]
                        if not isinstance(name, str) or not re.fullmatch(IDENT, name) or name.lower() in {"true", "false", "not", "and", "or", "xor", "mod"}:
                            raise PlanError("制御変数に有効な名前を指定してください。")
                        cooked["var"] = name.lower()
                    for key in ("expr", "start", "end", "stride"):
                        if key in cooked:
                            cooked[key] = compile_expr(cooked[key], allow_send=(op == "uws.send"),
                                                   allow_window_action=(op == "uws.window_action"), functions=pure_functions)
                    if op == "uws.file" and (cooked["expr"][0] != "file" or cooked["expr"][1] not in {"fput", "fclose"}):
                        raise PlanError("FPUTまたはFCLOSEを指定してください。")
                    if op == "uws.for" and cooked["stride"] == ("lit", 0):
                        raise PlanError("STEPに0は指定できません。")
                    if "levels" in cooked:
                        if type(cooked["levels"]) is not int or not 1 <= cooked["levels"] <= loops:
                            raise PlanError("ループの外、または存在しない階層には移動できません。")
                    if op in UWS_LOOPS:
                        cooked["body"], after = block(cooked["body"], scope, env, here + ".body",
                                                      depth + 1, True, loops + 1, routines, routine)
                        # Later iterations might run after a window reset.
                        if not all(a or not b for a, b in zip(after, scope)):
                            cooked["body"], _ = block(step["body"], tuple(a and b for a, b in zip(after, scope)),
                                                       env, here + ".body", depth + 1, True, loops + 1, routines, routine)
                        scope = tuple(a and b for a, b in zip(after, scope))
                    if op == "uws.if":
                        cooked["then"], yes = block(step["then"], scope, env, here + ".then", depth + 1, True, loops, routines, routine)
                        cooked["else"], no = block(step["else"], scope, env, here + ".else", depth + 1, True, loops, routines, routine)
                        scope = tuple(a and b for a, b in zip(yes, no))
                    def expressions(values, min_count=0):
                        if not isinstance(values, list) or not min_count <= len(values) <= 32:
                            raise PlanError("式の一覧は最大32項目です。")
                        return [compile_expr(x, functions=pure_functions) for x in values]
                    if op == "uws.btn":
                        kind = step["kind"]
                        args = step["args"]
                        if not isinstance(kind, str) or not isinstance(args, list) or (
                                len(args) not in ARGUMENTS.get(kind, {})):
                            raise PlanError("BTNのボタンと引数の指定を確認してください。")
                        cooked["args"] = expressions(args, 1)
                    if op == "uws.select":
                        cases = step["cases"]
                        if not isinstance(cases, list) or not 1 <= len(cases) <= 32:
                            raise PlanError("CASEは1〜32件を指定してください。")
                        scopes, compiled = [], []
                        for i, case in enumerate(cases, 1):
                            if (not isinstance(case, dict) or case.get("op") != "uws.case"
                                    or set(case) - {"within_launch", "source_line", "op", "args", "body"}
                                    or not {"body", "args"} <= set(case)):
                                raise PlanError("CASEの指定を確認してください。")
                            if type(case.get("within_launch", False)) is not bool:
                                raise PlanError("CASEのwithin_launchは真偽値で指定してください。")
                            body, cs = block(case["body"], scope, env, f"{here}.case{i}", depth + 1,
                                             True, loops, routines, routine)
                            scopes.append(cs)
                            try:
                                compiled.append({**case, "args": expressions(case["args"], 1), "body": body})
                            except ValueError as exc:
                                raise PlanError(f"CASE（元ファイル {case.get('source_line', '?')} 行）: {exc}") from exc
                        cooked["else"], ds = block(step["else"], scope, env, here + ".default", depth + 1,
                                                   True, loops, routines, routine)
                        cooked["cases"] = compiled
                        scope = tuple(all(bits) for bits in zip(*scopes, ds))
                    if op == "uws.def":
                        params = step["params"]
                        if not top or type(step["function"]) is not bool or not isinstance(params, list) or len(params) > 32 or any(
                                not isinstance(x, str) or not re.fullmatch(IDENT, x) or x.casefold() in {"result", "param_str"}
                                for x in params):
                            raise PlanError("関数は最上位で、引数は通常の変数名で指定してください。")
                        cooked["name"] = step["name"].lower()
                        cooked["params"] = [x.lower() for x in params]
                        if len(set(cooked["params"])) != len(params):
                            raise PlanError("同名の引数があります。")
                        mode = "function" if step["function"] else "procedure"
                        cooked["body"], _ = block(step["body"], (False, False), env, here + ".body", depth + 1,
                                                  True, 0, routines, mode)
                    if op == "uws.invoke":
                        name = step["name"]
                        definition = routines.get(name.lower()) if isinstance(name, str) else None
                        cooked["args"] = expressions(step["args"])
                        if not definition or definition.get("function") is not False:
                            raise PlanError("対応していない命令、または未定義の手続きです。")
                        if not isinstance(definition.get("params"), list) or len(definition["params"]) != len(cooked["args"]):
                            raise PlanError("手続きの引数の数が違います。")
                        cooked["name"] = name.lower()
                        scope = (False, False)
                    if op == "uws.call":
                        if not isinstance(step["file"], str) or not step["file"]:
                            raise PlanError("CALLにはファイル名が必要です。")
                        cooked["args"] = expressions(step["args"])
                        try:
                            cooked["body"], _ = block(step["body"], (False, False), env, here + ".call",
                                                      depth + 1, True, top=True)
                        except ValueError as exc:
                            wrapped = PlanError(f"CALL {step['file']}: {exc}")
                            wrapped.has_flow_location = True
                            raise wrapped from exc
                        scope = (False, False)
                    if op == "uws.exit" and routine is None:
                        raise PlanError("EXITは関数または手続きの中で使用してください。")
                    out.append(cooked)
                elif op == "if.file_exists":
                    if set(step) - {"op", "path", "then", "else", "source_line"} or "then" not in step:
                        raise PlanError("if.file_existsにはpath、then、任意のelseを指定してください。")
                    path = _replace(step.get("path"), env)
                    if not isinstance(path, str) or not path.strip():
                        raise PlanError("pathを文字列で指定してください。")
                    yes, y_scope = block(step["then"], scope, env, here + ".then", depth + 1, True, loops, routines, routine)
                    no, n_scope = block(step.get("else", []), scope, env, here + ".else", depth + 1, True, loops, routines, routine)
                    scope = tuple(a and b for a, b in zip(y_scope, n_scope))
                    out.append({"op": op, "path": path, "then": yes, "else": no})
                elif op == "for.each":
                    if set(step) - {"source_line"} != {"op", "var", "items", "steps"}:
                        raise PlanError("for.eachにはvar、items、stepsを指定してください。")
                    name, items = step["var"], step["items"]
                    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII) or name in env:
                        raise PlanError("varには未使用の英数字名を指定してください。")
                    if not isinstance(items, list) or not 1 <= len(items) <= 100 or any(not isinstance(x, str) for x in items):
                        raise PlanError("itemsには1〜100件の文字列を指定してください。")
                    for n, item in enumerate(items, 1):
                        steps, scope = block(step["steps"], scope, {**env, name: _replace(item, env)}, f"{here}[{n}]", depth + 1, False, loops, routines, routine)
                        out.extend(steps)
                else:
                    cooked = _replace(step, env)
                    steps, scope = _validate_flat({"version": 1, "steps": [cooked]}, scope, expand=False)
                    out.extend(steps)
            except (TypeError, ValueError) as exc:
                if getattr(exc, "has_flow_location", False):
                    raise
                error = PlanError(f"手順 {here}: {exc}")
                error.has_flow_location = True
                raise error from exc
        return out, scope
    return block(plan.get("steps"), (False, False), variables, top=True)[0]

class _Jump(Exception):
    def __init__(self, mode, levels):
        self.mode = mode
        self.levels = levels


class _Return(Exception):
    pass


class ScriptHalt(Exception):
    def __init__(self, code):
        self.code = code


def selected_steps(steps, base, cancel, log, control=None, call_scope=nullcontext):
    budget = 1000
    fs = None

    def tick():
        nonlocal budget
        if cancel.is_set():
            raise Stopped()
        budget -= 1
        if budget < 0:
            raise PlanError("実行中の手順・ループ回数が合計1,000件を超えました。")

    def file_call(op, args):
        nonlocal fs
        tick()
        if fs is None:
            fs = FileSession(base)
        handler = {"fopen": fs.open, "fget": fs.get, "fput": fs.put,
                   "fclose": fs.close, "getdir": fs.listing}[op]
        return handler(*args)

    def run(group, variables, defs, call_depth=0):
        if call_depth > 8:
            raise PlanError("関数・手続き・CALLの呼び出しは8段までです。")
        def pure_call(name, args):
            definition = defs[name]
            if len(args) != len(definition["params"]):
                raise ValueError("関数の引数の数が違います。")
            local = dict(zip(definition["params"], args))
            try:
                for _ in run(definition["body"], local, defs, call_depth + 1):
                    raise ValueError("FUNCTION内で外部の操作は実行できません。")
            except _Return:
                pass
            if "result" not in local:
                raise ValueError("FUNCTIONのRESULTが未設定です。")
            return local["result"]

        for s in group:
            op = s["op"]
            try:
                tick()
                def surface(op, target, index, mode, value):
                    tick()
                    if control is None:
                        raise ValueError("対象アプリに接続できません。")
                    return control(op, target, index, mode, value, s.get("within_launch", False))
                def val(key):
                    return evaluate(s[key], variables, surface, items=(op == "uws.each"), invoke=pure_call, file_call=file_call)
                if op == "if.file_exists":
                    yes = (Path(base) / s["path"]).is_file()
                    log("条件: ファイルが" + ("ある" if yes else "ない"))
                    yield from run(s["then"] if yes else s["else"], variables, defs, call_depth)
                elif op == "uws.if":
                    yield from run(s["then"] if truth(val("expr")) else s["else"], variables, defs, call_depth)
                elif op == "uws.select":
                    key = val("expr")
                    match = s["else"]
                    for case in s["cases"]:
                        def case_surface(op, target, index, mode, value):
                            tick()
                            return control(op, target, index, mode, value, case.get("within_launch", False))
                        if any(same(key, evaluate(e, variables, case_surface, invoke=pure_call, file_call=file_call)) for e in case["args"]):
                            match = case["body"]
                            break
                    yield from run(match, variables, defs, call_depth)
                elif op == "uws.call":
                    args = [evaluate(a, variables, surface, invoke=pure_call, file_call=file_call) for a in s["args"]]
                    if any(type(v) not in (str, int, float, bool) for v in args):
                        raise ValueError("CALLの引数は文字列、数値、真偽値を指定してください。")
                    sub = s["body"]
                    try:
                        with call_scope():
                            yield from run(sub, {"param_str": tuple(map(str, args))},
                                           {d["name"]: d for d in sub if d["op"] == "uws.def"}, call_depth + 1)
                    except (ValueError, RuntimeError) as exc:
                        raise PlanError(f"CALL {s['file']}: {exc}") from exc
                elif op == "uws.def":
                    continue
                elif op == "uws.invoke":
                    definition = defs[s["name"]]
                    args = [evaluate(a, variables, surface, invoke=pure_call, file_call=file_call) for a in s["args"]]
                    try:
                        yield from run(definition["body"], dict(zip(definition["params"], args)), defs, call_depth + 1)
                    except _Return:
                        pass
                elif op == "uws.exit":
                    raise _Return()
                elif op == "uws.halt":
                    code = integer(val("expr"))
                    if not 0 <= code <= 255:
                        raise ValueError("終了コードは0〜255を指定してください。")
                    raise ScriptHalt(code)
                elif op == "uws.set":
                    variables[s["var"]] = val("expr")
                elif op == "uws.print":
                    value = val("expr")
                    if type(value) not in (str, int, float, bool):
                        raise ValueError("PRINTは数値、文字列、真偽値に対応します。")
                    log(str(value))
                elif op in {"uws.send", "uws.window_action", "uws.file"}:
                    val("expr")
                elif op == "uws.btn":
                    kind = s["kind"]
                    keys = ARGUMENTS[kind][len(s["args"])]
                    step = {"op": "app.drag" if kind.startswith("drag-") else "app.pointer",
                            "button": kind.removeprefix("drag-"), "space": "screen"}
                    for key, expr in zip(keys, s["args"]):
                        value = evaluate(expr, variables, surface, invoke=pure_call, file_call=file_call)
                        step[key] = integer(value) if key in (*POINT_KEYS, "notches") else value
                    if "source_line" in s:
                        step["source_line"] = s["source_line"]
                    yield _validate_flat({"version": 1, "steps": [step]}, (True, False), expand=False)[0][0]
                elif op == "uws.click":
                    label = val("expr")
                    if not isinstance(label, str) or not label.strip():
                        raise ValueError("CLKITEMのボタン名は空でない文字列が必要です。")
                    yield {"op": "app.click", "target": {"type": "Button", "name": label},
                           "source_line": s.get("source_line")}
                elif op == "uws.sleep":
                    seconds = val("expr")
                    if not _bounded(seconds, 0, 120):
                        raise ValueError("SLEEPは0〜120秒です。")
                    yield {"op": "sleep", "seconds": seconds, "source_line": s.get("source_line")}
                elif op in {"uws.break", "uws.continue"}:
                    raise _Jump(op, s["levels"])
                elif op in UWS_LOOPS:
                    def iteration():
                        tick()
                        try:
                            yield from run(s["body"], variables, defs, call_depth)
                        except _Jump as jump:
                            if jump.levels > 1:
                                jump.levels -= 1
                                raise
                            return jump.mode == "uws.break"
                        return False
                    if op in {"uws.for", "uws.each"}:
                        if op == "uws.for":
                            start, end, stride = (integer(val(k)) for k in ("start", "end", "stride"))
                            if not stride:
                                raise ValueError("STEPに0は指定できません。")
                            items = range(start, end + (1 if stride > 0 else -1), stride)
                        else:
                            items = val("expr")
                            if not isinstance(items, tuple):
                                raise ValueError("FOR INには配列を指定してください。")
                        for item in items:
                            variables[s["var"]] = item
                            if (yield from iteration()):
                                break
                    elif op == "uws.while":
                        while truth(val("expr")):
                            if (yield from iteration()):
                                break
                    else:
                        while True:
                            if (yield from iteration()) or truth(val("expr")):
                                break
                else:
                    yield s
            except (ValueError, OSError, RuntimeError) as exc:
                line = s.get("source_line")
                if line is not None and not getattr(exc, "has_uws_line", False):
                    decorated = PlanError(f"元ファイル {line} 行: {exc}")
                    decorated.has_uws_line = True
                    raise decorated from exc
                raise
    yield from run(steps, {}, {d["name"]: d for d in steps if d["op"] == "uws.def"})


def walk_steps(steps):
    for step in steps:
        yield step
        for key in ("then", "else", "body", "cases"):
            yield from walk_steps(step.get(key, []))


def contains_pause(steps):
    return any(s["op"] == "manual.pause" for s in walk_steps(steps))
