"""Small, non-executable expression language for imported UWSC control flow."""
import math
import operator
import re

from .fileops import FILE_FUNCS, OPEN_MODES

from .uwscontrols import CONSTS, FUNCS, ITEM_TYPES, TEXT_TYPES, AUTH, WINDOW_STATUS, WINDOW_ACTIONS

IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
TOKEN = re.compile(
    r'''(?P<string>"[^"\r\n]*"|'[^'\r\n]*')|(?P<number>\d+(?:\.\d+)?|\.\d+)|'''
    rf'''(?P<ident>{IDENT})|(?P<symbol><>|<=|>=|[+\-*/=<>(),\[\]])''', re.ASCII)
INFIX = {"or": 1, "xor": 2, "and": 3, "=": 4, "<>": 4, "<": 4, ">": 4,
         "<=": 4, ">=": 4, "+": 5, "-": 5, "*": 6, "/": 6, "mod": 6}
ARITH = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
COMPARE = {"=": operator.eq, "<>": operator.ne, "<": operator.lt,
           ">": operator.gt, "<=": operator.le, ">=": operator.ge}
MAX_INT = 2**53 - 1


def lex(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 1024:
        raise ValueError("式は1〜1,024文字で指定してください。")
    pos, result = 0, []
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        match = TOKEN.match(text, pos)
        if not match:
            raise ValueError("式に未対応の文字があります。")
        raw = match[0]
        result.append((match.lastgroup, raw, pos, match.end()))
        pos = match.end()
        if len(result) > 128:
            raise ValueError("式が複雑すぎます。")
    return result


def compile_expr(text, *, allow_send=False, allow_window_action=False, functions=(), allow_unknown=False):
    tokens = [(kind, raw, raw.casefold()) for kind, raw, *_ in lex(text)]
    i = 0
    def peek():
        return tokens[i][2] if i < len(tokens) else ""
    def pop():
        nonlocal i
        if i >= len(tokens):
            raise ValueError("式が途中で終わっています。")
        item = tokens[i]
        i += 1
        return item
    def need(key):
        if pop()[2] != key:
            raise ValueError(f"式に {key} が必要です。")
    def expr(min_prec=1, depth=0):
        if depth > 16:
            raise ValueError("式の入れ子が深すぎます。")
        kind, raw, low = pop()
        if kind == "number":
            node = ("lit", number(float(raw) if "." in raw else int(raw)))
        elif kind == "string":
            node = ("lit", raw[1:-1])
        elif low in {"true", "false"}:
            node = ("lit", low == "true")
        elif low in {"+", "-", "not"}:
            node = ("unary", low, expr(4 if low == "not" else 7, depth + 1))
        elif low == "(":
            node = expr(1, depth + 1)
            need(")")
        elif low == "[":
            items = []
            if peek() != "]":
                items.append(expr(1, depth + 1))
                while peek() == ",":
                    pop()
                    items.append(expr(1, depth + 1))
            need("]")
            node = ("array", tuple(items))
        elif kind == "ident":
            if peek() == "(":

                pop()
                args = []
                if peek() != ")":
                    args.append(expr(1, depth + 1))
                    while peek() == ",":
                        pop()
                        args.append(expr(1, depth + 1))
                need(")")
                node = call(low, args)
            elif low in CONSTS:
                node = ("const", low)
            else:
                node = ("var", low)
        else:
            raise ValueError("式の値を解釈できません。")
        while peek() == "[":
            pop()
            node = ("index", node, expr(1, depth + 1))
            need("]")
        while (prec := INFIX.get(peek(), 0)) >= min_prec:
            _, _, op = pop()
            node = ("bin", op, node, expr(prec + 1, depth + 1))
        return node
    def call(name, args):
        def lit(i, fallback):
            return args[i] if i < len(args) else ("lit", fallback)
        if name in FILE_FUNCS:
            def symbolic(node, names):
                return ("lit", node[1]) if node[0] == "var" and node[1] in names else node
            def whole(node, fallback=-1):
                return node[0] == "lit" and type(node[1]) is int and node[1] == fallback
            if name == "fopen" and 1 <= len(args) <= 2:
                mode = symbolic(lit(1, "f_read"), OPEN_MODES)
                if mode == ("bin", "or", ("var", "f_read"), ("var", "f_write")) or mode == (
                        "bin", "or", ("var", "f_write"), ("var", "f_read")):
                    mode = ("lit", "rw")
                if mode[0] == "lit" and mode[1] in OPEN_MODES | {"rw"}:
                    return ("file", name, (args[0], mode))
            if name == "fget" and 2 <= len(args) <= 3:
                line = symbolic(args[1], {"f_alltext", "f_linecount"})
                if line not in {("lit", "f_alltext"), ("lit", "f_linecount")} or whole(lit(2, 0), 0):
                    return ("file", name, (args[0], line, lit(2, 0)))
            if name == "fput" and 2 <= len(args) <= 4 and whole(lit(3, 0), 0):
                return ("file", name, (args[0], args[1], symbolic(lit(2, 0), {"f_alltext"})))
            if name == "fclose" and 1 <= len(args) <= 2 and lit(1, False)[0] == "lit" and type(lit(1, False)[1]) is bool:
                return ("file", name, (args[0], lit(1, False)))
            if name == "getdir" and 1 <= len(args) <= 4 and lit(2, False)[0] == "lit" and lit(2, False)[1] is False and whole(lit(3, 0), 0):
                return ("file", name, (args[0], lit(1, "")))
            raise ValueError(f"{name.upper()} のこの引数形式には対応していません。")
        if name not in FUNCS | {"length", "getid"}:
            if name in functions and (not isinstance(functions[name], list) or len(functions[name]) != len(args)):
                raise ValueError("関数の引数の数が違います。")
            if name in functions or allow_unknown:
                return ("function", name, tuple(args))
            raise ValueError(f"式に未対応の関数 {name} があります。")
        if name == "length" and len(args) == 1:
            return ("length", args[0])
        if name == "getid" and 1 <= len(args) <= 2 and all(
                x[0] == "lit" and isinstance(x[1], str) and x[1].strip() for x in args):
            return ("window", args[0][1], args[1][1] if len(args) == 2 else None)
        if not args or args[0][0] != "window":
            raise ValueError("対象はGETID（またはGETIDで指定した変数）で明示してください。")
        target = args[0][1:]
        if AUTH.search(target[0]):
            raise ValueError("ログインや認証画面の読み書きは変換しません。")
        if name == "getstr" and 1 <= len(args) <= 3:
            kind = args[2] if len(args) > 2 else ("const", "str_edit")
            if kind[0] == "const" and kind[1] in TEXT_TYPES:
                return ("query", name, target, lit(1, 0), kind[1])
        if name == "getitem" and 2 <= len(args) <= 3:
            kind = args[1]
            if kind[0] == "const" and kind[1] in ITEM_TYPES:
                return ("query", name, target, lit(2, -1), kind[1])
        if name == "status" and len(args) == 2 and args[1][0] == "var" and args[1][1] in WINDOW_STATUS:
            return ("query", name, target, ("lit", 0), args[1][1])
        if name == "chkbtn" and 2 <= len(args) <= 4 and (len(args) < 4 or args[3] == ("lit", False)):
            return ("check_button", target, args[1], (args[2] if len(args) >= 3 else None))
        if name == "ctrlwin" and allow_window_action and len(args) == 2 and args[1][0] == "var" and args[1][1] in WINDOW_ACTIONS:
            return ("window_action", target, args[1][1])
        if name == "sendstr" and allow_send and 2 <= len(args) <= 4:
            mode = lit(3, False)
            if mode[0] == "lit" and type(mode[1]) is bool:
                return ("send", target, args[1], lit(2, 0), mode[1])
        raise ValueError(f"{name.upper()} のこの引数形式には対応していません。")

    node = expr()
    def check(n, at_root=False):
        kind = n[0]
        if kind in {"window", "const"} or (kind in {"send", "window_action"} and not at_root):
            raise ValueError("GETID、定数、SENDSTRの使用位置が正しくありません。")
        if kind == "bin":
            check(n[2]); check(n[3])
        elif kind in {"array", "function", "file"}:
            for item in n[-1]:
                check(item)
        elif kind == "index":
            check(n[1]); check(n[2])
        elif kind in {"unary", "length", "query"}:
            check(n[-2] if kind == "query" else n[-1])
        elif kind in {"send", "check_button"}:
            check(n[2])
            if n[3] is not None:
                check(n[3])
    if allow_send and node[0] != "send":
        raise ValueError("SENDSTRを指定してください。")
    if allow_window_action and node[0] != "window_action":
        raise ValueError("CTRLWINを指定してください。")
    check(node, at_root=True)
    if i != len(tokens):
        raise ValueError("式に未対応の記法があります。")
    return node


def number(v):
    if type(v) not in (int, float) or not -MAX_INT <= v <= MAX_INT or not math.isfinite(v):
        raise ValueError("範囲内の数値が必要です。")
    return v


def integer(v):
    v = number(v)
    if int(v) != v:
        raise ValueError("整数が必要です。")
    return int(v)


def truth(v):
    if type(v) is bool:
        return v
    return bool(number(v))


def evaluate(node, variables, surface=None, *, items=False, invoke=None, file_call=None):
    def walk(n):
        kind, *args = n
        if kind in {"query", "send", "check_button", "window_action"}:
            if surface is None:
                raise ValueError("対象アプリに接続できません。")
            if kind == "window_action":
                target, action = args
                return surface("ctrlwin", target, 0, action, None)
            if kind == "check_button":
                target, label, ordinal = args
                name = walk(label)
                if not isinstance(name, str) or not name.strip() or len(name) > 512:
                    raise ValueError("CHKBTNに有効なボタン名を指定してください。")
                index = 0 if ordinal is None else integer(walk(ordinal))
                if ordinal is not None and not 1 <= index <= 200:
                    raise ValueError("CHKBTNの番号は1〜200を指定してください。")
                return surface("chkbtn", target, index, "name", name)
            if kind == "send":
                target, text, index, replace = args
                value = walk(text)
                if not isinstance(value, str) or len(value) > 4096 or "\\x00" in value:
                    raise ValueError("SENDSTRは4,096文字までの通常の文字列を指定してください。")
                surface("sendstr", target, integer(walk(index)), replace, value)
                return None
            op, target, index, mode = args
            value = surface(op, target, integer(walk(index)), mode, None)
            if op == "getitem":
                variables["all_item_list"] = value
                return value if items and n is node else len(value)
            return value
        if kind == "file":
            if file_call is None:
                raise ValueError("ファイル操作を実行できません。")
            op, expressions = args
            values = [walk(x) for x in expressions]
            if op in {"fget", "fput", "fclose"}:
                values[0] = integer(values[0])
            flags = {"fget": ("f_alltext", "f_linecount"), "fput": ("f_alltext",)}
            if op in flags:
                idx = 1 if op == "fget" else 2
                # Mode constants must be in the source, not dynamically supplied as strings.
                if expressions[idx] not in [("lit", c) for c in flags[op]]:
                    values[idx] = integer(values[idx])
            if op == "fget":
                values[2] = integer(values[2])
            result = file_call(op, values)
            if op == "getdir":
                variables["getdir_files"] = result
                return result if items and n is node else len(result)
            return result
        if kind == "function":
            if invoke is None:
                raise ValueError("この式ではユーザー関数を呼び出せません。")
            return invoke(args[0], [walk(x) for x in args[1]])
        if kind == "lit":
            return args[0]
        if kind == "var":
            if args[0] not in variables:
                raise ValueError(f"変数 {args[0]} が未定義です。")
            return variables[args[0]]
        if kind == "array":
            return tuple(walk(x) for x in args[0])
        if kind == "index":
            val, idx = walk(args[0]), integer(walk(args[1]))
            if not isinstance(val, tuple) or not 0 <= idx < len(val):
                raise ValueError("配列の添字が範囲外です。")
            return val[idx]
        if kind == "length":
            v = walk(args[0])
            if not isinstance(v, (tuple, str)):
                raise ValueError("LENGTHには配列か文字列が必要です。")
            return len(v)
        if kind == "unary":
            op, e = args
            v = walk(e)
            return not truth(v) if op == "not" else number(v) * (-1 if op == "-" else 1)
        op, left, right = args
        a = walk(left)
        if op == "and":
            return truth(a) and truth(walk(right))
        if op == "or":
            return truth(a) or truth(walk(right))
        b = walk(right)
        if op == "xor":
            return truth(a) != truth(b)
        if op in COMPARE:
            if isinstance(a, str) and isinstance(b, str):
                return COMPARE[op](a.casefold(), b.casefold())
            if type(a) is bool and type(b) is bool and op in {"=", "<>"}:
                return COMPARE[op](a, b)
            return COMPARE[op](number(a), number(b))
        if op == "+" and isinstance(a, str) and isinstance(b, str):
            if len(a) + len(b) > 4096:
                raise ValueError("文字列は4,096文字までです。")
            return a + b
        try:
            if op == "mod":
                aa, bb = integer(a), integer(b)
                remainder = abs(aa) % abs(bb)
                return -remainder if aa < 0 else remainder
            return number(ARITH[op](number(a), number(b)))
        except ZeroDivisionError:
            raise ValueError("0では割れません。") from None
    return walk(node)


def same(a, b):
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    return type(a) in (int, float) and type(b) in (int, float) and a == b
