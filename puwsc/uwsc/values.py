"""UWSC value semantics: loose typing, EMPTY, case-insensitive strings."""
import math


class _Empty:
    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self):
        return "EMPTY"

    def __str__(self):
        return ""

    def __bool__(self):
        return False


EMPTY = _Empty()


class UwscRuntimeError(ValueError):
    def __init__(self, message, line=None):
        self.line = line
        self.raw = message
        super().__init__(f"{line}行目: {message}" if line else message)


class HashTable(dict):
    """HASHTBL: insertion ordered, case-insensitive keys unless HASH_CASECARE."""

    def __init__(self, casecare=False, sort=False):
        super().__init__()
        self.casecare = casecare
        self.sort = sort
        self.names = {}

    def norm(self, key):
        key = to_str(key)
        return key if self.casecare else key.upper()

    def get_item(self, key):
        return self.get(self.norm(key), EMPTY)

    def set_item(self, key, value):
        k = self.norm(key)
        self.names.setdefault(k, to_str(key))
        self[k] = value

    def ordered_keys(self):
        keys = list(self.keys())
        return sorted(keys) if self.sort else keys


def is_number_text(s):
    try:
        float(s.strip())
        return bool(s.strip())
    except (ValueError, AttributeError):
        return False


def to_num(v, line=None):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    if v is EMPTY or v is None:
        return 0
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return 0
        if s.startswith("$"):
            try:
                return int(s[1:], 16)
            except ValueError:
                pass
        try:
            return int(s)
        except ValueError:
            try:
                return float(s)
            except ValueError:
                raise UwscRuntimeError(f"数値に変換できません: {v!r}", line)
    raise UwscRuntimeError(f"数値として使えない値です: {type(v).__name__}", line)


def to_int(v, line=None):
    n = to_num(v, line)
    return int(n) if isinstance(n, int) else int(math.trunc(n))


def norm_num(n):
    if isinstance(n, float) and n.is_integer() and abs(n) < 2**53:
        return int(n)
    return n


def to_str(v):
    if v is True:
        return "True"
    if v is False:
        return "False"
    if v is EMPTY or v is None:
        return ""
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return repr(v)
    if isinstance(v, list):
        return ""
    return str(v)


def truth(v):
    if isinstance(v, str):
        s = v.strip()
        if s.upper() == "TRUE":
            return True
        if s.upper() == "FALSE" or not s:
            return False
        return to_num(s) != 0 if is_number_text(s) else True
    if v is EMPTY or v is None:
        return False
    if isinstance(v, (list, dict)):
        return True
    return bool(v)


def compare(a, b, samestr=False):
    """Return -1/0/1 using UWSC comparison rules."""
    if isinstance(a, str) and isinstance(b, str):
        x, y = (a, b) if samestr else (a.upper(), b.upper())
    elif isinstance(a, str) or isinstance(b, str):
        s = a if isinstance(a, str) else b
        if is_number_text(s) or s == "":
            x, y = to_num(a), to_num(b)
        else:
            x, y = to_str(a), to_str(b)
            if not samestr:
                x, y = x.upper(), y.upper()
    else:
        x, y = to_num(a), to_num(b)
    return (x > y) - (x < y)
