"""Tree-walking interpreter for UWSC programs."""
import copy
from pathlib import Path
import re
import threading

from . import parser as P
from .lexer import UwscSyntaxError
from .runlog import short
from .values import (EMPTY, HashTable, UwscRuntimeError, compare, norm_num,
                     to_int, to_num, to_str, truth)


class Stopped(Exception):
    """The user cancelled the run."""


class _Break(Exception):
    def __init__(self, depth):
        self.depth = depth


class _Continue(Exception):
    def __init__(self, depth):
        self.depth = depth


class _Exit(Exception):
    pass


class ScriptExit(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(f"EXITEXIT {code}")


class UwscError(Exception):
    """Raised by builtins for errors catchable with TRY/EXCEPT."""


def read_source(path):
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp932")


class Frame:
    def __init__(self, name="MAIN"):
        self.name = name
        self.vars = {}
        self.consts = set()


_CONTROL = (_Break, _Continue, _Exit, ScriptExit, Stopped)
_EXPAND = re.compile(r"<#([^<>#\s]+)>")
_ESCAPES = {"CR": "\r\n", "TAB": "\t", "DBL": '"'}


class Interpreter:
    MAX_CALL_DEPTH = 256

    def __init__(self, program, host=None, *, base_dir=".", log=print, cancel=None, params=(), browser=None,
                 runlog=None, script_name=None, on_line=None):
        from .builtins import BUILTINS, CONSTANTS
        from .host import NullHost
        self.program = program
        self.root_program = program
        self.on_line = on_line  # called with each line number of the main script that starts running
        self.host = host or NullHost()
        self.base_dir = Path(base_dir)
        self.out = log
        self.runlog = runlog
        self.debug = bool(runlog and runlog.enabled("debug"))
        self.script_name = script_name or (str(program.path) if getattr(program, "path", None) else "(エディタ)")
        self.params = [str(p) for p in params]
        self.cancel = cancel or threading.Event()
        self.functions = dict(program.functions)
        self.builtins = BUILTINS
        self.constants = CONSTANTS
        self.samestr = "SAMESTR" in program.options
        self.explicit = "EXPLICIT" in program.options
        self.publics = Frame("PUBLIC")
        self.main = Frame()
        self.frame = self.main
        self.depth = 0
        self.line = None
        self.calls = []
        self.finishers = []
        from .browser import default_channel
        self.browser_channel = browser or default_channel()
        self.publics.vars["PARAM_STR"] = [str(p) for p in params]
        self.publics.vars["ALL_ITEM_LIST"] = []
        self.host.attach(self)

    # ------------------------------------------------------------ output
    def log(self, text):
        """Script output (PRINT, dialogs): shown to the user and written at INFO."""
        self.out(text)
        if self.runlog:
            self.runlog.info(f"{self.line_tag()}{text}")

    def warn(self, text):
        """Something did not work as the script expected; the run goes on."""
        tagged = f"{self.line_tag()}{text}"
        self.out(tagged)
        if self.runlog:
            self.runlog.warn(tagged)

    def trace(self, text):
        if self.debug:
            self.runlog.debug(text)

    def line_tag(self):
        """「12行目: 」, or 「sub.uws 3行目: 」 while a CALLed file runs."""
        if not self.line:
            return ""
        return f"{self.where()}{self.line}行目: "

    def where(self):
        if self.program is self.root_program or not getattr(self.program, "path", None):
            return ""
        return f"{Path(self.program.path).name} "

    def source_line(self, no):
        lines = getattr(self.program, "source_lines", None) or []
        return lines[no - 1].strip() if no and 0 < no <= len(lines) else ""

    # ------------------------------------------------------------ running
    def run(self):
        rl = self.runlog
        if rl:
            rl.info(f"開始: {self.script_name}")
            rl.info(f"引数: {self.params}  実行環境: {self.host.name}  ブラウザ: {self.browser_channel}"
                    f"  ログレベル: {rl.level_name}")
        code = 0
        try:
            self.exec_block(self.program.body)
        except ScriptExit as e:
            code = e.code
        except (_Break, _Continue, _Exit):
            code = 0
        except Stopped:
            if rl:
                rl.warn(f"{self.line_tag()}ユーザーが中止しました")
            raise
        except BaseException as e:
            if rl:
                rl.error(f"エラーで停止: {e}")
            raise
        finally:
            for fn in reversed(self.finishers):
                try:
                    fn()
                except Exception as e:
                    self.out(f"終了処理でエラー: {e}")
                    if rl:
                        rl.error(f"終了処理でエラー: {e}")
            self.host.finish()
            if rl:
                rl.info(f"終了: {self.script_name}  所要時間 {rl.elapsed():.1f} 秒")
        if rl:
            rl.info(f"終了コード: {code}")
        return code

    def on_finish(self, fn):
        self.finishers.append(fn)

    def check_cancel(self):
        if self.cancel.is_set():
            raise Stopped("中止しました")

    def exec_block(self, body):
        for stmt in body:
            self.exec(stmt)

    def exec(self, stmt):
        self.check_cancel()
        self.line = stmt.line
        if self.on_line is not None and self.program is self.root_program:
            self.on_line(stmt.line)
        if self.debug and type(stmt).__name__ not in ("Function",):
            self.runlog.debug(f"{self.where()}{stmt.line}行目 [{self.frame.name}] {self.source_line(stmt.line)}")
        try:
            getattr(self, "x_" + type(stmt).__name__)(stmt)
        except _CONTROL:
            raise
        except UwscRuntimeError as e:
            if e.line is None:
                raise UwscRuntimeError(e.raw, stmt.line) from e
            raise
        except UwscSyntaxError as e:
            raise UwscRuntimeError(str(e), stmt.line) from e
        except Exception as e:
            raise UwscRuntimeError(f"{type(e).__name__}: {e}", stmt.line) from e

    def x_ExprStmt(self, s):
        self.eval(s.expr, statement=True)

    def x_Print(self, s):
        self.log(" ".join(to_str(self.eval(e)) for e in s.exprs) if s.exprs else "")

    def x_TextBlock(self, s):
        if s.name:
            self.define(s.name, s.text, const=True)

    def x_Assign(self, s):
        value = self.eval(s.expr)
        if s.op != "=":
            value = self.binop(s.op[0], self.eval(s.target), value)
        self.assign(s.target, value)

    def x_Dim(self, s):
        frame = self.publics if s.kind in ("PUBLIC", "CONST") else self.frame
        for name, dims, init in s.items:
            if dims is not None:
                value = self.make_array(dims, init)
            else:
                value = EMPTY if init is None else self.copy_value(self.eval(init))
            key = name.upper()
            if key in frame.consts:
                raise UwscRuntimeError(f"定数 {name} は再定義できません")
            frame.vars[key] = value
            if s.kind == "CONST":
                frame.consts.add(key)

    def x_HashDecl(self, s):
        flags = to_int(self.eval(s.flags[0])) if s.flags else 0
        from .builtins import HASH_CASECARE, HASH_SORT
        table = HashTable(bool(flags & HASH_CASECARE), bool(flags & HASH_SORT))
        frame = self.publics if s.kind == "PUBLIC" else self.frame
        frame.vars[s.name.upper()] = table

    def make_array(self, dims, init):
        if init is not None:
            values = [self.copy_value(self.eval(e)) for e in init]
            size = None if dims[0] is None else to_int(self.eval(dims[0])) + 1
            if size is not None:
                values = (values + [EMPTY] * size)[:size]
            return values
        sizes = [0 if d is None else to_int(self.eval(d)) + 1 for d in dims]

        def build(level):
            if level == len(sizes):
                return EMPTY
            return [build(level + 1) for _ in range(max(sizes[level], 0))]
        return build(0)

    def x_If(self, s):
        for cond, body in s.branches:
            if truth(self.eval(cond)):
                self.exec_block(body)
                return
        self.exec_block(s.orelse)

    def x_Select(self, s):
        value = self.eval(s.expr)
        for values, body in s.cases:
            for v in values:
                cand = self.eval(v)
                # SELECT TRUE / CASE <condition> is a common UWSC idiom.
                if compare(value, cand, self.samestr) == 0:
                    self.exec_block(body)
                    return
        self.exec_block(s.default)

    def _loop_body(self, body):
        """Run a loop body; return 'break', 'continue' or None."""
        try:
            self.exec_block(body)
        except _Break as b:
            if b.depth > 1:
                b.depth -= 1
                raise
            return "break"
        except _Continue as c:
            if c.depth > 1:
                c.depth -= 1
                raise
        return None

    def x_For(self, s):
        start = to_num(self.eval(s.start))
        stop = to_num(self.eval(s.stop))
        step = to_num(self.eval(s.step))
        if step == 0:
            raise UwscRuntimeError("FOR の STEP に 0 は指定できません")
        i = start
        self.assign(s.var, i)
        while (i <= stop) if step > 0 else (i >= stop):
            if self._loop_body(s.body) == "break":
                return
            i = norm_num(to_num(self.eval(s.var)) + step)
            self.assign(s.var, i)

    def x_ForIn(self, s):
        coll = self.eval(s.expr)
        if isinstance(coll, HashTable):
            items = [coll.names.get(k, k) for k in coll.ordered_keys()]
        elif isinstance(coll, list):
            items = list(coll)
        elif isinstance(coll, str):
            items = list(coll)
        elif hasattr(coll, "uwsc_iter"):
            items = coll.uwsc_iter()
        else:
            items = list(self.host.iterate(coll))
        for item in items:
            self.assign(s.var, item)
            if self._loop_body(s.body) == "break":
                return

    def x_While(self, s):
        while truth(self.eval(s.cond)):
            if self._loop_body(s.body) == "break":
                return

    def x_Repeat(self, s):
        while True:
            if self._loop_body(s.body) == "break":
                return
            if truth(self.eval(s.cond)):
                return

    def x_Jump(self, s):
        depth = max(1, to_int(self.eval(s.depth)))
        raise (_Break if s.kind == "BREAK" else _Continue)(depth)

    def x_Exit(self, s):
        raise _Exit()

    def x_ExitExit(self, s):
        raise ScriptExit(to_int(self.eval(s.code)))

    def x_Try(self, s):
        try:
            try:
                self.exec_block(s.body)
            except _CONTROL:
                raise
            except Exception as e:
                if s.handler is None:
                    raise
                self.publics.vars["TRY_ERRLINE"] = f"{e.line or self.line}"
                self.publics.vars["TRY_ERRMSG"] = getattr(e, "raw", str(e))
                self.exec_block(s.handler)
        finally:
            if s.final is not None:
                self.exec_block(s.final)

    def x_Call(self, s):
        path = (self.base_dir / s.path)
        if not path.suffix:
            path = path.with_suffix(".uws")
        if not path.exists():
            raise UwscRuntimeError(f"CALL のファイルが見つかりません: {s.path}")
        args = [self.eval(a) for a in s.args]
        program = P.parse(read_source(path), path)
        for key, fn in program.functions.items():
            self.functions.setdefault(key, fn)
        saved_frame, saved_params = self.frame, self.publics.vars.get("PARAM_STR")
        saved_base, saved_program = self.base_dir, self.program
        self.trace(f"CALL {path} を実行します")
        self.program = program
        self.frame = Frame(f"CALL {s.path}")
        self.publics.vars["PARAM_STR"] = [to_str(a) for a in args]
        self.base_dir = path.parent
        try:
            self.exec_block(program.body)
        except _Exit:
            pass
        except UwscRuntimeError as e:
            # Name the CALLed file; the caller adds the CALL line of this script.
            raise UwscRuntimeError(f"{path.name} {e}") from e
        finally:
            self.frame, self.base_dir, self.program = saved_frame, saved_base, saved_program
            self.publics.vars["PARAM_STR"] = saved_params

    # ---------------------------------------------------------- variables
    def define(self, name, value, const=False, public=False):
        frame = self.publics if (const or public) else self.frame
        frame.vars[name.upper()] = value
        if const:
            frame.consts.add(name.upper())

    def lookup(self, name):
        key = name.upper()
        if key in self.frame.vars:
            return self.frame.vars[key]
        if key in self.publics.vars:
            return self.publics.vars[key]
        if key in self.constants:
            return self.constants[key]
        if key in ("TRUE",):
            return True
        if key in ("FALSE",):
            return False
        if key in ("EMPTY", "NULL", "NOTHING"):
            return EMPTY
        if key in self.builtins and getattr(self.builtins[key], "bare", False):
            return self.builtins[key](self, [])
        raise UwscRuntimeError(f"変数 {name} は定義されていません")

    def _frame_for(self, key):
        if key in self.frame.vars:
            return self.frame
        if key in self.publics.vars:
            return self.publics
        return self.frame

    def assign(self, target, value):
        kind = target[0]
        if kind == "var":
            key = target[1].upper()
            frame = self._frame_for(key)
            if key in frame.consts:
                raise UwscRuntimeError(f"定数 {target[1]} には代入できません")
            if key in self.constants and key not in frame.vars:
                raise UwscRuntimeError(f"組み込み定数 {target[1]} には代入できません")
            if self.explicit and key not in frame.vars and key != "RESULT":
                raise UwscRuntimeError(f"変数 {target[1]} が宣言されていません（OPTION EXPLICIT）")
            frame.vars[key] = self.copy_value(value)
        elif kind == "index":
            container = self.eval(target[1])
            idx = [self.eval(i) for i in target[2]]
            for k in idx[:-1]:
                container = self._get_index(container, k)
            self._set_index(container, idx[-1], self.copy_value(value))
        elif kind == "member":
            obj = self.eval(target[1])
            if hasattr(obj, "uwsc_set"):
                obj.uwsc_set(target[2], value)
            else:
                self.host.set_member(obj, target[2], value)
        else:
            raise UwscRuntimeError("代入できない左辺です")

    @staticmethod
    def copy_value(v):
        return copy.deepcopy(v) if isinstance(v, (list, HashTable)) else v

    def _get_index(self, container, key):
        if isinstance(container, HashTable):
            return container.get_item(key)
        if isinstance(container, list):
            i = to_int(key)
            if not 0 <= i < len(container):
                raise UwscRuntimeError(f"配列の範囲外です: [{i}]（要素数 {len(container)}）")
            return container[i]
        if isinstance(container, str):
            i = to_int(key)
            return container[i] if 0 <= i < len(container) else ""
        if hasattr(container, "uwsc_index"):
            return container.uwsc_index(key)
        return self.host.get_index(container, key)

    def _hash_op(self, table, key, op):
        keys = table.ordered_keys()
        if op == self.constants["HASH_EXISTS"]:
            return table.norm(key) in table
        if op == self.constants["HASH_REMOVE"]:
            return table.pop(table.norm(key), None) is not None
        if op == self.constants["HASH_REMOVEALL"]:
            table.clear()
            return True
        i = to_int(key)
        if not 0 <= i < len(keys):
            return EMPTY
        if op == self.constants["HASH_KEY"]:
            return table.names.get(keys[i], keys[i])
        if op == self.constants["HASH_VAL"]:
            return table[keys[i]]
        raise UwscRuntimeError("HASHTBL の未知の指定です")

    def _set_index(self, container, key, value):
        if isinstance(container, HashTable):
            container.set_item(key, value)
        elif isinstance(container, list):
            i = to_int(key)
            if not 0 <= i < len(container):
                raise UwscRuntimeError(f"配列の範囲外です: [{i}]（要素数 {len(container)}）")
            container[i] = value
        else:
            raise UwscRuntimeError("配列ではない値に添字で代入しました")

    # -------------------------------------------------------- expressions
    def expand(self, text):
        if "<#" not in text:
            return text

        def sub(m):
            name = m.group(1)
            if name.upper() in _ESCAPES:
                return _ESCAPES[name.upper()]
            try:
                return to_str(self.lookup(name))
            except UwscRuntimeError:
                return m.group(0)
        return _EXPAND.sub(sub, text)

    def eval(self, node, statement=False):
        kind = node[0]
        if kind == "num":
            return node[1]
        if kind == "str":
            return self.expand(node[1])
        if kind == "var":
            return self.lookup(node[1])
        if kind == "empty":
            return EMPTY
        if kind == "bin":
            op = node[1]
            if op == "ANDL":
                return truth(self.eval(node[2])) and truth(self.eval(node[3]))
            if op == "ORL":
                return truth(self.eval(node[2])) or truth(self.eval(node[3]))
            return self.binop(op, self.eval(node[2]), self.eval(node[3]))
        if kind == "not":
            v = self.eval(node[1])
            if isinstance(v, bool) or not isinstance(v, int):
                return not truth(v)
            return ~v if v not in (0, 1) else not v
        if kind == "neg":
            return norm_num(-to_num(self.eval(node[1])))
        if kind == "iif":
            return self.eval(node[2] if truth(self.eval(node[1])) else node[3])
        if kind == "index":
            container = self.eval(node[1])
            if isinstance(container, HashTable) and len(node[2]) == 2:
                return self._hash_op(container, self.eval(node[2][0]), to_int(self.eval(node[2][1])))
            for k in node[2]:
                container = self._get_index(container, self.eval(k))
            return container
        if kind == "call":
            return self.call(node[1], node[2], statement)
        if kind == "member":
            obj = self.eval(node[1])
            if hasattr(obj, "uwsc_get"):
                return obj.uwsc_get(node[2])
            return self.host.get_member(obj, node[2])
        if kind == "mcall":
            obj = self.eval(node[1])
            args = [self.eval(a) for a in node[3]]
            if hasattr(obj, "uwsc_call"):
                return obj.uwsc_call(node[2], args)
            return self.host.call_method(obj, node[2], args)
        raise UwscRuntimeError(f"未知の式 {kind}")

    def binop(self, op, a, b):
        if op == "+":
            if isinstance(a, str) or isinstance(b, str):
                return to_str(a) + to_str(b)
            return norm_num(to_num(a) + to_num(b))
        if op == "-":
            return norm_num(to_num(a) - to_num(b))
        if op == "*":
            return norm_num(to_num(a) * to_num(b))
        if op == "/":
            d = to_num(b)
            if d == 0:
                raise UwscRuntimeError("0 で割り算しました")
            return norm_num(to_num(a) / d)
        if op == "MOD":
            d = to_num(b)
            if d == 0:
                raise UwscRuntimeError("0 で割り算しました")
            x = to_num(a)
            r = abs(x) % abs(d)
            return norm_num(r if x >= 0 else -r)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            c = compare(a, b, self.samestr)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
        if op in ("AND", "OR", "XOR"):
            x, y = a, b
            if isinstance(x, bool) or isinstance(y, bool) or isinstance(x, str) or isinstance(y, str):
                tx, ty = truth(x), truth(y)
                if op == "AND":
                    return tx and ty
                if op == "OR":
                    return tx or ty
                return tx != ty
            x, y = to_int(x), to_int(y)
            return {"AND": x & y, "OR": x | y, "XOR": x ^ y}[op]
        raise UwscRuntimeError(f"未知の演算子 {op}")

    # -------------------------------------------------------------- calls
    def call(self, name, arg_nodes, statement=False):
        key = name.upper()
        fn = self.functions.get(key)
        if fn is not None:
            return self.call_user(fn, arg_nodes)
        builtin = self.builtins.get(key)
        if builtin is not None:
            if getattr(builtin, "raw", False):
                return builtin(self, arg_nodes)
            args = [self.eval(a) for a in arg_nodes]
            result = builtin(self, args)
            result = EMPTY if result is None else result
            if self.debug:
                self.runlog.debug(f"  {key}({', '.join(short(a, 80) for a in args)}) = {short(result)}")
            return result
        if not arg_nodes and statement:
            raise UwscRuntimeError(f"{name} は未対応の命令です")
        raise UwscRuntimeError(f"{name} は未対応の関数です")

    def call_user(self, fn, arg_nodes):
        if len(arg_nodes) > len(fn.params):
            raise UwscRuntimeError(f"{fn.name} の引数が多すぎます")
        if self.depth >= self.MAX_CALL_DEPTH:
            raise UwscRuntimeError("関数の呼び出しが深すぎます")
        frame = Frame(fn.name)
        refs = []
        for i, (pname, by_ref, is_array, default) in enumerate(fn.params):
            node = arg_nodes[i] if i < len(arg_nodes) else ("empty",)
            if node[0] == "empty":
                if default is None:
                    value = EMPTY
                else:
                    value = self.eval(default)
            else:
                value = self.eval(node)
                if by_ref and node[0] in ("var", "index"):
                    refs.append((pname.upper(), node))
                value = value if by_ref else self.copy_value(value)
            frame.vars[pname.upper()] = value
        if fn.returns:
            frame.vars["RESULT"] = EMPTY
        if self.debug:
            self.runlog.debug(f"  関数 {fn.name} を呼び出し: "
                              + ", ".join(f"{k}={short(v, 80)}" for k, v in frame.vars.items() if k != "RESULT"))
        saved = self.frame
        self.frame = frame
        self.depth += 1
        try:
            self.exec_block(fn.body)
        except _Exit:
            pass
        except (_Break, _Continue):
            pass
        finally:
            self.frame = saved
            self.depth -= 1
        for key, node in refs:
            self.assign(node, frame.vars.get(key, EMPTY))
        return frame.vars.get("RESULT", EMPTY) if fn.returns else EMPTY


def load(path):
    path = Path(path)
    return P.parse(read_source(path), path)


def run_file(path, host=None, *, log=print, cancel=None, params=(), browser=None, runlog=None, on_line=None):
    path = Path(path).resolve()
    try:
        program = load(path)
    except Exception as e:
        if runlog:
            runlog.info(f"開始: {path}")
            runlog.error(f"読み込みエラー: {e}")
        raise
    rt = Interpreter(program, host, base_dir=path.parent, log=log, cancel=cancel, params=params, browser=browser,
                     runlog=runlog, script_name=str(path), on_line=on_line)
    return rt.run()


__all__ = ["Interpreter", "load", "run_file", "Stopped", "ScriptExit",
           "UwscRuntimeError", "UwscSyntaxError", "UwscError"]
