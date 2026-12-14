"""Tokenizer for UWSC source text.

UWSC is line oriented: one statement per line, `//` comments, double or
single quoted strings without backslash escapes (`<#CR>` style escapes are
expanded at evaluation time), `$FF` hexadecimal numbers and keyword
operators such as AND / OR / MOD.
"""
from dataclasses import dataclass
import re


class UwscSyntaxError(ValueError):
    def __init__(self, message, line=None):
        self.line = line
        super().__init__(f"{line}行目: {message}" if line else message)


@dataclass
class Token:
    kind: str   # num, str, name, op, end
    value: object
    line: int

    def is_op(self, *ops):
        return self.kind == "op" and self.value in ops

    def is_word(self, *words):
        return self.kind == "name" and self.value.upper() in words


_NUMBER = re.compile(r"\d+\.\d*|\.\d+|\d+")
_HEX = re.compile(r"\$[0-9A-Fa-f]+")
_NAME = re.compile(r"[A-Za-z_\u0080-￿][A-Za-z0-9_\u0080-￿]*")
_OPS = ("<>", "<=", ">=", "==", "!=", ":=", "+=", "-=", "*=", "/=", "&&", "||",
        "=", "<", ">", "+", "-", "*", "/", "(", ")", "[", "]", ",", ".", "!", "?", ":", "&", "|")
# Ideographic space is whitespace in UWSC source outside strings.
_SPACE = " \t\r　"


def strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif line.startswith("//", i):
            return line[:i]
    return line


def tokenize_line(text, line):
    tokens, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch in _SPACE:
            i += 1
            continue
        if text.startswith("//", i):
            break
        if ch in "\"'":
            end = text.find(ch, i + 1)
            if end < 0:
                raise UwscSyntaxError("文字列の閉じ引用符がありません", line)
            tokens.append(Token("str", text[i + 1:end], line))
            i = end + 1
            continue
        if m := _HEX.match(text, i):
            tokens.append(Token("num", int(m.group()[1:], 16), line))
            i = m.end()
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            m = _NUMBER.match(text, i)
            s = m.group()
            tokens.append(Token("num", float(s) if "." in s else int(s), line))
            i = m.end()
            continue
        if m := _NAME.match(text, i):
            tokens.append(Token("name", m.group(), line))
            i = m.end()
            continue
        for op in _OPS:
            if text.startswith(op, i):
                tokens.append(Token("op", op, line))
                i += len(op)
                break
        else:
            raise UwscSyntaxError(f"解釈できない文字 {ch!r}", line)
    tokens.append(Token("end", None, line))
    return tokens


def logical_lines(source):
    """Yield (line_number, text) without comments, keeping TEXTBLOCK bodies raw."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        text = strip_comment(raw).strip(_SPACE)
        head = text.split(None, 1)
        if head and head[0].upper() == "TEXTBLOCK":
            start = i + 1
            body = []
            i += 1
            while i < len(lines) and strip_comment(lines[i]).strip(_SPACE).upper() != "ENDTEXTBLOCK":
                body.append(lines[i])
                i += 1
            if i >= len(lines):
                raise UwscSyntaxError("ENDTEXTBLOCK がありません", start)
            yield start, ("TEXTBLOCK", head[1].strip() if len(head) > 1 else "", "\r\n".join(body))
            i += 1
            continue
        if text:
            yield i + 1, text
        i += 1
