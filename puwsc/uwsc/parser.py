"""Parse UWSC source into a small AST that the runtime interprets."""
from dataclasses import dataclass, field

from .lexer import UwscSyntaxError, logical_lines, tokenize_line


# ----------------------------------------------------------------- AST nodes
@dataclass
class Node:
    line: int


@dataclass
class Assign(Node):
    target: tuple
    op: str
    expr: tuple


@dataclass
class ExprStmt(Node):
    expr: tuple


@dataclass
class Dim(Node):
    kind: str            # DIM / PUBLIC / CONST
    items: list          # (name, dims or None, init expr / list of exprs / None)


@dataclass
class HashDecl(Node):
    kind: str
    name: str
    flags: tuple


@dataclass
class If(Node):
    branches: list       # [(cond, body)]
    orelse: list


@dataclass
class Select(Node):
    expr: tuple
    cases: list          # [(values, body)]
    default: list


@dataclass
class For(Node):
    var: tuple
    start: tuple
    stop: tuple
    step: tuple
    body: list


@dataclass
class ForIn(Node):
    var: tuple
    expr: tuple
    body: list


@dataclass
class While(Node):
    cond: tuple
    body: list


@dataclass
class Repeat(Node):
    body: list
    cond: tuple


@dataclass
class Jump(Node):
    kind: str            # BREAK / CONTINUE
    depth: tuple


@dataclass
class Exit(Node):
    pass


@dataclass
class ExitExit(Node):
    code: tuple


@dataclass
class Print(Node):
    exprs: list


@dataclass
class Call(Node):
    path: str
    args: list


@dataclass
class Try(Node):
    body: list
    handler: list
    final: list


@dataclass
class TextBlock(Node):
    name: str
    text: str


@dataclass
class Option(Node):
    words: list


@dataclass
class Function:
    name: str
    params: list         # (name, by_ref, is_array, default expr or None)
    body: list
    returns: bool
    line: int


@dataclass
class Program:
    body: list
    functions: dict = field(default_factory=dict)
    options: set = field(default_factory=set)
    source_lines: list = field(default_factory=list)
    path: object = None


# ------------------------------------------------------------- token stream
class Stream:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    @property
    def peek(self):
        return self.t[self.i]

    def next(self):
        tok = self.t[self.i]
        if tok.kind != "end":
            self.i += 1
        return tok

    def at_end(self):
        return self.peek.kind == "end"

    def accept_op(self, *ops):
        if self.peek.is_op(*ops):
            return self.next()
        return None

    def accept_word(self, *words):
        if self.peek.is_word(*words):
            return self.next()
        return None

    def expect_op(self, op):
        tok = self.next()
        if not tok.is_op(op):
            raise UwscSyntaxError(f"'{op}' が必要です", tok.line)
        return tok

    def expect_name(self):
        tok = self.next()
        if tok.kind != "name":
            raise UwscSyntaxError("名前が必要です", tok.line)
        return tok.value

    def expect_end(self):
        if not self.at_end():
            raise UwscSyntaxError(f"余分な記述があります: {self.peek.value}", self.peek.line)


_OR = ("OR", "XOR", "ORL")
_AND = ("AND", "ANDL")
_CMP = ("=", "==", "<>", "!=", "<", ">", "<=", ">=")
RESERVED = {"THEN", "ELSE", "TO", "STEP", "IN", "AND", "OR", "XOR", "NOT", "MOD", "ANDL", "ORL"}


def parse_expr(s):
    return _ternary(s)


def _ternary(s):
    cond = _or(s)
    if s.accept_op("?"):
        a = _ternary(s)
        s.expect_op(":")
        b = _ternary(s)
        return ("iif", cond, a, b)
    return cond


def _or(s):
    left = _and(s)
    while True:
        if tok := s.accept_word(*_OR):
            left = ("bin", tok.value.upper(), left, _and(s))
        elif s.accept_op("||"):
            left = ("bin", "ORL", left, _and(s))
        else:
            return left


def _and(s):
    left = _cmp(s)
    while True:
        if tok := s.accept_word(*_AND):
            left = ("bin", tok.value.upper(), left, _cmp(s))
        elif s.accept_op("&&"):
            left = ("bin", "ANDL", left, _cmp(s))
        else:
            return left


def _cmp(s):
    left = _add(s)
    while tok := s.accept_op(*_CMP):
        op = {"==": "=", "!=": "<>"}.get(tok.value, tok.value)
        left = ("bin", op, left, _add(s))
    return left


def _add(s):
    left = _mul(s)
    while tok := s.accept_op("+", "-"):
        left = ("bin", tok.value, left, _mul(s))
    return left


def _mul(s):
    left = _unary(s)
    while True:
        if tok := s.accept_op("*", "/"):
            left = ("bin", tok.value, left, _unary(s))
        elif s.accept_word("MOD"):
            left = ("bin", "MOD", left, _unary(s))
        else:
            return left


def _unary(s):
    if s.accept_word("NOT") or s.accept_op("!"):
        return ("not", _unary(s))
    if s.accept_op("-"):
        return ("neg", _unary(s))
    if s.accept_op("+"):
        return _unary(s)
    return _postfix(s)


def _args(s):
    args = []
    if s.accept_op(")"):
        return args
    while True:
        if s.peek.is_op(",", ")"):
            args.append(("empty",))
        else:
            args.append(parse_expr(s))
        if s.accept_op(")"):
            return args
        s.expect_op(",")


def _postfix(s):
    node = _primary(s)
    while True:
        if s.accept_op("["):
            idx = [] if s.peek.is_op("]") else [parse_expr(s)]
            while s.accept_op(","):
                idx.append(parse_expr(s))
            s.expect_op("]")
            node = ("index", node, idx)
        elif s.peek.is_op("(") and node[0] in ("var", "member"):
            s.next()
            args = _args(s)
            node = ("call", node[1], args) if node[0] == "var" else ("mcall", node[1], node[2], args)
        elif s.accept_op("."):
            node = ("member", node, s.expect_name())
        else:
            return node


def _primary(s):
    tok = s.next()
    if tok.kind == "num":
        return ("num", tok.value)
    if tok.kind == "str":
        return ("str", tok.value)
    if tok.kind == "name":
        return ("var", tok.value)
    if tok.is_op("("):
        e = parse_expr(s)
        s.expect_op(")")
        return e
    if tok.kind == "end":
        raise UwscSyntaxError("式が途中で終わっています", tok.line)
    raise UwscSyntaxError(f"式の中に '{tok.value}' は使えません", tok.line)


# ------------------------------------------------------------ statements
_BLOCK_ENDS = {"ENDIF", "ELSEIF", "ELSE", "NEXT", "WEND", "UNTIL", "SELEND", "CASE",
               "DEFAULT", "FEND", "EXCEPT", "FINALLY", "ENDTRY", "ENDWITH"}


class Parser:
    def __init__(self, source, path=None):
        self.path = path
        self.lines = []
        for no, text in logical_lines(source):
            if isinstance(text, tuple):
                self.lines.append((no, text))
            else:
                self.lines.append((no, tokenize_line(text, no)))
        self.pos = 0
        self.program = Program([], path=path)
        self.program.source_lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def parse(self):
        body = self.block(set())
        if self.pos < len(self.lines):
            no, toks = self.lines[self.pos]
            raise UwscSyntaxError(f"対応する開始がない {toks[0].value}", no)
        self.program.body = body
        return self.program

    # Returns body; stops (without consuming) at a line whose first word is in `ends`.
    def block(self, ends):
        body = []
        while self.pos < len(self.lines):
            no, toks = self.lines[self.pos]
            if not isinstance(toks, tuple) and toks[0].kind == "name":
                word = toks[0].value.upper()
                if word in ends:
                    return body
                if word in _BLOCK_ENDS:
                    raise UwscSyntaxError(f"対応する開始がない {word}", no)
            self.pos += 1
            stmt = self.statement(no, toks)
            if stmt is not None:
                body.append(stmt)
        if ends:
            raise UwscSyntaxError(f"{' / '.join(sorted(ends))} がありません", self.lines[-1][0] if self.lines else None)
        return body

    def closing(self, word):
        no, toks = self.lines[self.pos]
        self.pos += 1
        s = Stream(toks)
        s.next()
        return no, s

    def statement(self, no, toks):
        if isinstance(toks, tuple):
            _, name, text = toks
            return TextBlock(no, name, text)
        s = Stream(toks)
        first = s.peek
        word = first.value.upper() if first.kind == "name" else None
        handler = getattr(self, f"st_{word.lower()}", None) if word and word.isascii() else None
        if handler and not (s.t[1].is_op("=", ":=", "+=", "-=", "*=", "/=", "[") and word not in ("IF", "WHILE", "UNTIL")):
            s.next()
            return handler(no, s)
        stmt = self.simple(no, s)
        s.expect_end()
        return stmt

    def simple(self, no, s, stop_else=False):
        if s.accept_word("PRINT"):
            exprs = []
            if not s.at_end() and not (stop_else and s.peek.is_word("ELSE")):
                exprs.append(parse_expr(s))
                while s.accept_op(","):
                    exprs.append(parse_expr(s))
            return Print(no, exprs)
        for word in ("BREAK", "CONTINUE"):
            if s.accept_word(word):
                depth = ("num", 1) if s.at_end() or s.peek.is_word("ELSE") else parse_expr(s)
                return Jump(no, word, depth)
        if s.accept_word("EXIT"):
            return Exit(no)
        if s.accept_word("EXITEXIT"):
            return ExitExit(no, ("num", 0) if s.at_end() or s.peek.is_word("ELSE") else parse_expr(s))
        target = _postfix(s)
        if op := s.accept_op("=", ":=", "+=", "-=", "*=", "/="):
            if target[0] not in ("var", "index", "member"):
                raise UwscSyntaxError("代入できない左辺です", no)
            return Assign(no, target, {"=": "=", ":=": "="}.get(op.value, op.value), parse_expr(s))
        if target[0] not in ("call", "mcall"):
            if target[0] == "var" and not s.at_end() and not s.peek.is_word("ELSE"):
                raise UwscSyntaxError(f"{target[1]} の後ろが解釈できません", no)
            if target[0] == "var":
                # A bare name is a call of a procedure without arguments.
                target = ("call", target[1], [])
        return ExprStmt(no, target)

    # ---- declarations
    def st_option(self, no, s):
        words = []
        while not s.at_end():
            tok = s.next()
            if tok.kind == "name":
                words.append(tok.value.upper())
        self.program.options.update(words)
        return None

    def _decl(self, no, s, kind):
        items = []
        while True:
            name = s.expect_name()
            dims = None
            if s.peek.is_op("["):
                dims = []
                while s.accept_op("["):
                    dims.append(None if s.peek.is_op("]") else parse_expr(s))
                    while s.accept_op(","):
                        dims.append(parse_expr(s))
                    s.expect_op("]")
            init = None
            if s.accept_op("="):
                if dims is not None:
                    init = [parse_expr(s)]
                    while s.accept_op(","):
                        init.append(parse_expr(s))
                    items.append((name, dims, init))
                    break
                init = parse_expr(s)
            items.append((name, dims, init))
            if not s.accept_op(","):
                break
        s.expect_end()
        return Dim(no, kind, items)

    def st_dim(self, no, s):
        return self._decl(no, s, "DIM")

    def st_public(self, no, s):
        return self._decl(no, s, "PUBLIC")

    def st_const(self, no, s):
        return self._decl(no, s, "CONST")

    def st_hashtbl(self, no, s, kind="DIM"):
        name = s.expect_name()
        flags = ()
        if s.accept_op(","):
            flags = (parse_expr(s),)
        s.expect_end()
        return HashDecl(no, kind, name, flags)

    # ---- control flow
    def st_if(self, no, s):
        cond = parse_expr(s)
        s.accept_word("THEN")
        if s.at_end():
            return self._ifblock(no, cond)
        then = self.simple(no, s, stop_else=True)
        orelse = []
        if s.accept_word("ELSE"):
            orelse = [self.simple(no, s)]
        s.expect_end()
        return If(no, [(cond, [then])], orelse)

    def st_ifb(self, no, s):
        cond = parse_expr(s)
        s.accept_word("THEN")
        s.expect_end()
        return self._ifblock(no, cond)

    def _ifblock(self, no, cond):
        branches, orelse = [], []
        body = self.block({"ELSEIF", "ELSE", "ENDIF"})
        branches.append((cond, body))
        while True:
            lno, s = self.closing(None)
            word = s.t[0].value.upper()
            if word == "ELSEIF":
                c = parse_expr(s)
                s.accept_word("THEN")
                s.expect_end()
                branches.append((c, self.block({"ELSEIF", "ELSE", "ENDIF"})))
            elif word == "ELSE":
                if not s.at_end():
                    # "ELSE IF" on one line is not UWSC; reject explicitly.
                    raise UwscSyntaxError("ELSE の後ろに記述があります", lno)
                orelse = self.block({"ENDIF"})
                self.closing(None)
                return If(no, branches, orelse)
            else:
                return If(no, branches, orelse)

    def st_select(self, no, s):
        expr = parse_expr(s)
        s.expect_end()
        # Lines before the first CASE are ignored by UWSC; we require none.
        lead = self.block({"CASE", "DEFAULT", "SELEND"})
        if lead:
            raise UwscSyntaxError("SELECT と最初の CASE の間に命令があります", no)
        cases, default = [], []
        while True:
            lno, s2 = self.closing(None)
            word = s2.t[0].value.upper()
            if word == "CASE":
                values = [parse_expr(s2)]
                while s2.accept_op(","):
                    values.append(parse_expr(s2))
                s2.expect_end()
                cases.append((values, self.block({"CASE", "DEFAULT", "SELEND"})))
            elif word == "DEFAULT":
                default = self.block({"CASE", "DEFAULT", "SELEND"})
            else:
                return Select(no, expr, cases, default)

    def st_for(self, no, s):
        var = _postfix(s)
        if s.accept_word("IN"):
            expr = parse_expr(s)
            s.expect_end()
            body = self.block({"NEXT"})
            self.closing(None)
            return ForIn(no, var, expr, body)
        if not s.accept_op("=", ":="):
            raise UwscSyntaxError("FOR の = がありません", no)
        start = parse_expr(s)
        if not s.accept_word("TO"):
            raise UwscSyntaxError("FOR の TO がありません", no)
        stop = parse_expr(s)
        step = parse_expr(s) if s.accept_word("STEP") else ("num", 1)
        s.expect_end()
        body = self.block({"NEXT"})
        self.closing(None)
        return For(no, var, start, stop, step, body)

    def st_while(self, no, s):
        cond = parse_expr(s)
        s.expect_end()
        body = self.block({"WEND"})
        self.closing(None)
        return While(no, cond, body)

    def st_repeat(self, no, s):
        s.expect_end()
        body = self.block({"UNTIL"})
        lno, s2 = self.closing(None)
        cond = parse_expr(s2)
        s2.expect_end()
        return Repeat(no, body, cond)

    def st_try(self, no, s):
        s.expect_end()
        body = self.block({"EXCEPT", "FINALLY", "ENDTRY"})
        handler, final = None, None
        while True:
            lno, s2 = self.closing(None)
            word = s2.t[0].value.upper()
            if word == "EXCEPT":
                handler = self.block({"FINALLY", "ENDTRY"})
            elif word == "FINALLY":
                final = self.block({"EXCEPT", "ENDTRY"})
            else:
                return Try(no, body, handler, final)

    def st_call(self, no, s):
        # CALL file.uws(args) – the path is written without quotes.
        parts = []
        while not s.at_end() and not s.peek.is_op("("):
            tok = s.next()
            parts.append(str(tok.value))
        path = "".join(parts)
        args = []
        if s.accept_op("("):
            args = _args(s)
        s.expect_end()
        if not path:
            raise UwscSyntaxError("CALL のファイル名がありません", no)
        return Call(no, path, args)

    def _func(self, no, s, returns):
        name = s.expect_name()
        params = []
        if s.accept_op("("):
            if not s.accept_op(")"):
                while True:
                    by_ref = bool(s.accept_word("VAR"))
                    pname = s.expect_name()
                    is_array = False
                    while s.accept_op("["):
                        s.expect_op("]")
                        is_array = True
                    default = parse_expr(s) if s.accept_op("=") else None
                    params.append((pname, by_ref, is_array, default))
                    if s.accept_op(")"):
                        break
                    s.expect_op(",")
        s.expect_end()
        body = self.block({"FEND"})
        self.closing(None)
        key = name.upper()
        if key in self.program.functions:
            raise UwscSyntaxError(f"{name} が二重に定義されています", no)
        self.program.functions[key] = Function(name, params, body, returns, no)
        return None

    def st_function(self, no, s):
        return self._func(no, s, True)

    def st_procedure(self, no, s):
        return self._func(no, s, False)

    def st_with(self, no, s):
        raise UwscSyntaxError("WITH 構文はまだ対応していません", no)

    def st_thread(self, no, s):
        raise UwscSyntaxError("THREAD はまだ対応していません", no)


def parse(source, path=None):
    return Parser(source, path).parse()
