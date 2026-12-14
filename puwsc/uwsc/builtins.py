"""UWSC built-in functions.

Pure functions (strings, math, time, files, arrays) live here. Functions that
touch the desktop, processes or dialogs delegate to the runtime's host so they
can be tested with a fake host on any OS.
"""
import datetime as _dt
import math
import os
from pathlib import Path
import random
import re
import shutil
import unicodedata

from .constants import CONSTANTS
from .values import EMPTY, HashTable, UwscRuntimeError, norm_num, to_int, to_num, to_str, truth

HASH_CASECARE = CONSTANTS["HASH_CASECARE"]
HASH_SORT = CONSTANTS["HASH_SORT"]

BUILTINS = {}


def builtin(*names, raw=False, bare=False):
    def deco(fn):
        fn.raw = raw
        fn.bare = bare
        for n in names:
            BUILTINS[n.upper()] = fn
        return fn
    return deco


def arg(args, i, default=EMPTY):
    if i < len(args) and args[i] is not EMPTY:
        return args[i]
    return default


# ------------------------------------------------------------------ strings
@builtin("LENGTH")
def _length(rt, a):
    v = arg(a, 0, "")
    if isinstance(v, (list, HashTable)):
        return len(v)
    return len(to_str(v))


@builtin("LENGTHB")
def _lengthb(rt, a):
    return len(to_str(arg(a, 0, "")).encode("cp932", "replace"))


@builtin("COPY")
def _copy(rt, a):
    s = to_str(arg(a, 0, ""))
    start = to_int(arg(a, 1, 1))
    if start < 1:
        start = 1
    if len(a) > 2 and a[2] is not EMPTY:
        return s[start - 1:start - 1 + max(0, to_int(a[2]))]
    return s[start - 1:]


@builtin("POS")
def _pos(rt, a):
    sub, s = to_str(arg(a, 0, "")), to_str(arg(a, 1, ""))
    nth = to_int(arg(a, 2, 1))
    if not sub:
        return 0
    if not rt.samestr:
        sub, s = sub.upper(), s.upper()
    if nth >= 0:
        idx = -1
        for _ in range(max(nth, 1)):
            idx = s.find(sub, idx + 1)
            if idx < 0:
                return 0
        return idx + 1
    end = len(s)
    idx = -1
    for _ in range(-nth):
        idx = s.rfind(sub, 0, end)
        if idx < 0:
            return 0
        end = idx + len(sub) - 1
    return idx + 1


@builtin("REPLACE", "CHGMOJ")
def _replace(rt, a):
    s, old, new = to_str(arg(a, 0, "")), to_str(arg(a, 1, "")), to_str(arg(a, 2, ""))
    if truth(arg(a, 3, False)):
        return re.sub(old, new.replace("$", "\\"), s)
    if not old:
        return s
    if rt.samestr:
        return s.replace(old, new)
    return re.sub(re.escape(old), lambda m: new, s, flags=re.IGNORECASE)


@builtin("BETWEENSTR")
def _between(rt, a):
    s = to_str(arg(a, 0, ""))
    start = arg(a, 1, EMPTY)
    end = arg(a, 2, EMPTY)
    nth = to_int(arg(a, 3, 1))
    pos = 0
    results = []
    while True:
        if start is EMPTY or to_str(start) == "":
            i = pos
        else:
            i = s.find(to_str(start), pos)
            if i < 0:
                break
            i += len(to_str(start))
        if end is EMPTY or to_str(end) == "":
            j = len(s)
        else:
            j = s.find(to_str(end), i)
            if j < 0:
                break
        results.append(s[i:j])
        pos = j + (len(to_str(end)) if end is not EMPTY else 0)
        if pos >= len(s) or start is EMPTY:
            break
    if not results:
        return ""
    if nth > 0:
        return results[nth - 1] if nth <= len(results) else ""
    return results[nth] if -nth <= len(results) else ""


@builtin("TRIM")
def _trim(rt, a):
    s = to_str(arg(a, 0, ""))
    chars = arg(a, 1, EMPTY)
    if chars is EMPTY or chars is False:
        return s.strip(" \t\r\n\u3000\0")
    if chars is True:
        return s.strip()
    return s.strip(to_str(chars))


@builtin("CHR")
def _chr(rt, a):
    return chr(to_int(arg(a, 0, 0)))


@builtin("ASC")
def _asc(rt, a):
    s = to_str(arg(a, 0, ""))
    return ord(s[0]) if s else 0


@builtin("CHRB")
def _chrb(rt, a):
    return bytes([to_int(arg(a, 0, 0)) & 0xFF]).decode("cp932", "replace")


@builtin("ASCB")
def _ascb(rt, a):
    b = to_str(arg(a, 0, "")).encode("cp932", "replace")
    return b[0] if b else 0


@builtin("STRCONV")
def _strconv(rt, a):
    s = to_str(arg(a, 0, ""))
    mode = to_int(arg(a, 1, 0))
    C = CONSTANTS
    if mode & C["SC_UPPERCASE"]:
        s = s.upper()
    if mode & C["SC_LOWERCASE"]:
        s = s.lower()
    if mode & C["SC_FULLWIDTH"]:
        s = "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else ("\u3000" if c == " " else c) for c in s)
    if mode & C["SC_HALFWIDTH"]:
        s = unicodedata.normalize("NFKC", s)
    if mode & C["SC_KATAKANA"]:
        s = "".join(chr(ord(c) + 0x60) if "\u3041" <= c <= "\u3096" else c for c in s)
    if mode & C["SC_HIRAGANA"]:
        s = "".join(chr(ord(c) - 0x60) if "\u30a1" <= c <= "\u30f6" else c for c in s)
    return s


@builtin("FORMAT")
def _format(rt, a):
    v = arg(a, 0, "")
    width = to_int(arg(a, 1, 0))
    digits = arg(a, 2, EMPTY)
    fill = to_str(arg(a, 3, " "))[:1] or " "
    if digits is not EMPTY:
        d = to_int(digits)
        if d == -1:
            s = format(to_int(v), "X")
        elif d == -2:
            s = format(to_int(v), "x")
        elif d == -3:
            s = format(to_int(v), "b")
        else:
            s = f"{to_num(v):.{max(d, 0)}f}"
    else:
        s = to_str(v)
    if width > 0:
        return s.rjust(width, fill)
    if width < 0:
        return s.ljust(-width, fill)
    return s


def _isnum(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


@builtin("VAL")
def _val(rt, a):
    s = arg(a, 0, "")
    try:
        return to_num(s)
    except UwscRuntimeError:
        return arg(a, 1, -999999)


@builtin("CHKNUM")
def _chknum(rt, a):
    v = arg(a, 0, "")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return True
    return isinstance(v, str) and _isnum(v.strip())


@builtin("ISEMPTY")
def _isempty(rt, a):
    return arg(a, 0, EMPTY) is EMPTY


@builtin("VARTYPE")
def _vartype(rt, a):
    v = arg(a, 0, EMPTY)
    if v is EMPTY:
        return 0
    if isinstance(v, bool):
        return 11
    if isinstance(v, int):
        return 3
    if isinstance(v, float):
        return 5
    if isinstance(v, str):
        return 8
    if isinstance(v, list):
        return 0x2000 | 12
    return 9


@builtin("STRTONUM")
def _strtonum(rt, a):
    return int(to_str(arg(a, 0, "0")).strip(), to_int(arg(a, 1, 10)))


@builtin("SPLIT")
def _split(rt, a):
    s = to_str(arg(a, 0, ""))
    sep = to_str(arg(a, 1, " "))
    skip_empty = truth(arg(a, 2, False))
    parts = s.split(sep) if sep else list(s)
    if skip_empty:
        parts = [p for p in parts if p != ""]
    if truth(arg(a, 3, False)):
        return [to_num(p) if p.strip() else 0 for p in parts]
    return parts


@builtin("JOIN")
def _join(rt, a):
    arr = arg(a, 0, [])
    sep = to_str(arg(a, 1, " "))
    if not isinstance(arr, list):
        raise UwscRuntimeError("JOIN には配列を指定してください")
    start = to_int(arg(a, 3, 0))
    end = arg(a, 4, EMPTY)
    end = len(arr) - 1 if end is EMPTY else to_int(end)
    items = arr[start:end + 1]
    if truth(arg(a, 2, False)):
        items = [x for x in items if x is not EMPTY and to_str(x) != ""]
    return sep.join(to_str(x) for x in items)


@builtin("TOKEN", raw=True)
def _token(rt, nodes):
    """TOKEN(区切り文字, VAR 文字列, 区切り方法, ダブルクォート) – cuts the token off the variable."""
    seps = to_str(rt.eval(nodes[0]))
    s = to_str(rt.eval(nodes[1]))
    mode = truth(rt.eval(nodes[2])) if len(nodes) > 2 and nodes[2][0] != "empty" else False
    idx = -1
    for i, ch in enumerate(s):
        if ch in seps:
            idx = i
            break
    if idx < 0:
        token, rest = s, ""
    else:
        token = s[:idx]
        j = idx + 1
        if not mode:
            while j < len(s) and s[j] in seps:
                j += 1
        rest = s[j:]
    if nodes[1][0] in ("var", "index"):
        rt.assign(nodes[1], rest)
    return token


@builtin("RESIZE", raw=True)
def _resize(rt, nodes):
    arr = rt.eval(nodes[0])
    if not isinstance(arr, list):
        raise UwscRuntimeError("RESIZE には配列を指定してください")
    if len(nodes) < 2 or nodes[1][0] == "empty":
        return len(arr) - 1
    size = to_int(rt.eval(nodes[1])) + 1
    if size < len(arr):
        del arr[size:]
    else:
        arr.extend([EMPTY] * (size - len(arr)))
    return size - 1


@builtin("SETCLEAR", raw=True)
def _setclear(rt, nodes):
    arr = rt.eval(nodes[0])
    value = rt.eval(nodes[1]) if len(nodes) > 1 else EMPTY
    for i in range(len(arr)):
        arr[i] = value


@builtin("QSORT", raw=True)
def _qsort(rt, nodes):
    arr = rt.eval(nodes[0])
    order = to_int(rt.eval(nodes[1])) if len(nodes) > 1 and nodes[1][0] != "empty" else 0
    reverse = order in (1, 3, 5)

    def key(v):
        return (0, to_num(v), "") if isinstance(v, (int, float)) else (1, 0, to_str(v).upper())
    arr.sort(key=key, reverse=reverse)


@builtin("CALCARRAY")
def _calcarray(rt, a):
    arr = [to_num(x) for x in arg(a, 0, []) if x is not EMPTY]
    mode = to_int(arg(a, 1, 1))
    if not arr:
        return 0
    return norm_num({1: sum(arr), 2: min(arr), 3: max(arr), 4: sum(arr) / len(arr)}.get(mode, sum(arr)))


@builtin("SLICE")
def _slice(rt, a):
    arr = arg(a, 0, [])
    start = to_int(arg(a, 1, 0))
    end = arg(a, 2, EMPTY)
    end = len(arr) - 1 if end is EMPTY else to_int(end)
    return list(arr[start:end + 1])


# ------------------------------------------------------------------- math
@builtin("ABS")
def _abs(rt, a):
    return abs(to_num(arg(a, 0, 0)))


@builtin("INT")
def _int(rt, a):
    return to_int(arg(a, 0, 0))


@builtin("CEIL")
def _ceil(rt, a):
    return math.ceil(to_num(arg(a, 0, 0)))


@builtin("ROUND")
def _round(rt, a):
    v = to_num(arg(a, 0, 0))
    d = to_int(arg(a, 1, 0))
    factor = 10 ** (-d) if d <= 0 else 10 ** d
    # UWSC rounds half away from zero; negative d means digits after the point.
    if d <= 0:
        f = 10 ** (-d)
        r = math.floor(abs(v) * f + 0.5) / f
    else:
        f = 10 ** d
        r = math.floor(abs(v) / f + 0.5) * f
    del factor
    return norm_num(r if v >= 0 else -r)


@builtin("SQRT")
def _sqrt(rt, a):
    return norm_num(math.sqrt(to_num(arg(a, 0, 0))))


@builtin("POWER")
def _power(rt, a):
    return norm_num(to_num(arg(a, 0, 0)) ** to_num(arg(a, 1, 1)))


@builtin("RANDOM")
def _random(rt, a):
    n = to_int(arg(a, 0, 1))
    return random.randrange(n) if n > 0 else 0


@builtin("LOG")
def _log(rt, a):
    return math.log(to_num(arg(a, 0, 1)))


@builtin("EXP")
def _exp(rt, a):
    return math.exp(to_num(arg(a, 0, 0)))


@builtin("SIN")
def _sin(rt, a):
    return math.sin(to_num(arg(a, 0, 0)))


@builtin("COS")
def _cos(rt, a):
    return math.cos(to_num(arg(a, 0, 0)))


@builtin("TAN")
def _tan(rt, a):
    return math.tan(to_num(arg(a, 0, 0)))


@builtin("ARCTAN")
def _arctan(rt, a):
    return math.atan(to_num(arg(a, 0, 0)))


@builtin("IIF", raw=True)
def _iif(rt, nodes):
    return rt.eval(nodes[1] if truth(rt.eval(nodes[0])) else nodes[2])


@builtin("EVAL")
def _eval(rt, a):
    from .lexer import tokenize_line
    from .parser import Stream, parse_expr
    s = Stream(tokenize_line(to_str(arg(a, 0, "")), rt.line))
    node = parse_expr(s)
    s.expect_end()
    return rt.eval(node)


# ------------------------------------------------------------------- time
_EPOCH = _dt.datetime(2000, 1, 1)


def _set_time(rt, t):
    pv = rt.publics.vars
    pv["G_TIME_YY"] = t.year
    pv["G_TIME_MM"] = t.month
    pv["G_TIME_DD"] = t.day
    pv["G_TIME_HH"] = t.hour
    pv["G_TIME_NN"] = t.minute
    pv["G_TIME_SS"] = t.second
    pv["G_TIME_ZZ"] = t.microsecond // 1000
    pv["G_TIME_WW"] = (t.weekday() + 1) % 7
    pv["G_TIME_YY2"] = f"{t.year % 100:02d}"
    pv["G_TIME_MM2"] = f"{t.month:02d}"
    pv["G_TIME_DD2"] = f"{t.day:02d}"
    pv["G_TIME_HH2"] = f"{t.hour:02d}"
    pv["G_TIME_NN2"] = f"{t.minute:02d}"
    pv["G_TIME_SS2"] = f"{t.second:02d}"
    pv["G_TIME_ZZ2"] = f"{t.microsecond // 1000:03d}"
    pv["G_TIME_YY4"] = f"{t.year:04d}"


def _parse_date(s):
    s = to_str(s).strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d", "%Y%m%d%H%M%S", "%Y%m%d", "%Y.%m.%d", "%H:%M:%S"):
        try:
            return _dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise UwscRuntimeError(f"日時として解釈できません: {s}")


@builtin("GETTIME")
def _gettime(rt, a):
    offset_days = to_num(arg(a, 0, 0))
    base = arg(a, 1, EMPTY)
    t = _parse_date(base) if base is not EMPTY and to_str(base) else _dt.datetime.now()
    t = t + _dt.timedelta(days=offset_days, seconds=to_num(arg(a, 2, 0)))
    _set_time(rt, t)
    return int((t - _EPOCH).total_seconds())


@builtin("GETTICKCOUNT", "GETTICK")
def _tick(rt, a):
    import time
    return int(time.monotonic() * 1000)


# ------------------------------------------------------------------ hashes
@builtin("HASHTBL")
def _hashtbl(rt, a):
    flags = to_int(arg(a, 0, 0))
    return HashTable(bool(flags & HASH_CASECARE), bool(flags & HASH_SORT))


# ------------------------------------------------------------ flow / misc
@builtin("SLEEP")
def _sleep(rt, a):
    sec = to_num(arg(a, 0, 0))
    if sec > 0:
        rt.host.sleep(sec)


@builtin("PRINT")
def _print(rt, a):
    rt.log(" ".join(to_str(x) for x in a))


@builtin("LOGPRINT")
def _logprint(rt, a):
    # UWSC shows/hides its log window; puwsc always logs, so only record the call.
    rt.trace(f"LOGPRINT({', '.join(to_str(x) for x in a)})")


@builtin("FUKIDASI", "BALLOON")
def _balloon(rt, a):
    text = to_str(arg(a, 0, ""))
    if text:
        rt.log(f"[吹き出し] {text}")


@builtin("BEEP", "SOUND", "SPEAK")
def _beep(rt, a):
    pass


@builtin("MSGBOX")
def _msgbox(rt, a):
    return rt.host.msgbox(to_str(arg(a, 0, "")), to_int(arg(a, 1, CONSTANTS["BTN_OK"])))


@builtin("INPUT")
def _input(rt, a):
    return rt.host.input(to_str(arg(a, 0, "")), to_str(arg(a, 1, "")), truth(arg(a, 2, False)))


@builtin("SLCTBOX")
def _slctbox(rt, a):
    items = []
    for v in a[3:]:
        items.extend(v if isinstance(v, list) else [v])
    return rt.host.slctbox(to_int(arg(a, 0, 1)), to_num(arg(a, 1, 0)), to_str(arg(a, 2, "")),
                           [to_str(x) for x in items if x is not EMPTY])


@builtin("GETENV", "ENVIRON")
def _getenv(rt, a):
    return os.environ.get(to_str(arg(a, 0, "")), "")


@builtin("PARAM_STR", bare=True)
def _param_str(rt, a):
    return rt.publics.vars["PARAM_STR"]


@builtin("GET_UWSC_PRO", bare=True)
def _pro(rt, a):
    return False


@builtin("GET_UWSC_VER", bare=True)
def _ver(rt, a):
    return "5.3.0 (puwsc)"


@builtin("GET_CUR_DIR", bare=True)
def _cur_dir(rt, a):
    return os.getcwd()


@builtin("GET_UWSC_DIR", "GET_UWSC_PATH", bare=True)
def _uwsc_dir(rt, a):
    return str(rt.base_dir)


@builtin("GET_UWSC_NAME", bare=True)
def _uwsc_name(rt, a):
    path = getattr(rt.program, "path", None)
    return Path(path).name if path else ""


@builtin("GET_WIN_DIR", bare=True)
def _win_dir(rt, a):
    return os.environ.get("WINDIR", r"C:\Windows")


@builtin("GET_SYS_DIR", bare=True)
def _sys_dir(rt, a):
    return os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32")


@builtin("GET_APPDATA_DIR", bare=True)
def _appdata(rt, a):
    return os.environ.get("APPDATA", "")


@builtin("GET_TEMP_DIR", bare=True)
def _temp(rt, a):
    import tempfile
    return tempfile.gettempdir()


@builtin("G_SCREEN_W", bare=True)
def _screen_w(rt, a):
    return rt.host.screen_size()[0]


@builtin("G_SCREEN_H", bare=True)
def _screen_h(rt, a):
    return rt.host.screen_size()[1]


@builtin("G_MOUSE_X", bare=True)
def _mouse_x(rt, a):
    return rt.host.mouse_pos()[0]


@builtin("G_MOUSE_Y", bare=True)
def _mouse_y(rt, a):
    return rt.host.mouse_pos()[1]


# --------------------------------------------------- windows & input (host)
@builtin("EXEC")
def _exec(rt, a):
    return rt.host.exec(to_str(arg(a, 0, "")), truth(arg(a, 1, False)),
                        [arg(a, i) for i in range(2, 6)])


@builtin("SHEXEC")
def _shexec(rt, a):
    return rt.host.shexec(to_str(arg(a, 0, "")), to_str(arg(a, 1, "")))


@builtin("DOSCMD")
def _doscmd(rt, a):
    return rt.host.doscmd(to_str(arg(a, 0, "")), truth(arg(a, 1, False)),
                          truth(arg(a, 2, False)), truth(arg(a, 3, False)))


@builtin("POWERSHELL")
def _powershell(rt, a):
    return rt.host.powershell(to_str(arg(a, 0, "")), truth(arg(a, 1, False)),
                              truth(arg(a, 2, False)), truth(arg(a, 3, False)))


@builtin("GETID")
def _getid(rt, a):
    title = arg(a, 0, "")
    return rt.host.getid(to_str(title), to_str(arg(a, 1, "")), to_num(arg(a, 2, 1)))


@builtin("IDTOHND", "HNDTOID")
def _idtohnd(rt, a):
    return rt.host.id_convert(to_int(arg(a, 0, 0)), rt.line)


@builtin("ACW")
def _acw(rt, a):
    rt.host.acw(to_int(arg(a, 0, 0)), [arg(a, i) for i in range(1, 5)], to_num(arg(a, 5, 0)))


@builtin("CLKITEM")
def _clkitem(rt, a):
    return rt.host.clkitem(to_int(arg(a, 0, 0)), to_str(arg(a, 1, "")),
                           to_int(arg(a, 2, 0)), truth(arg(a, 3, True)), to_int(arg(a, 4, 1)))


@builtin("KBD")
def _kbd(rt, a):
    key = arg(a, 0, 0)
    rt.host.kbd(key if isinstance(key, str) else to_int(key), to_int(arg(a, 1, 0)), to_num(arg(a, 2, 0)))


@builtin("SCKEY")
def _sckey(rt, a):
    keys = [k for k in a[1:] if k is not EMPTY]
    rt.host.sckey(to_int(arg(a, 0, 0)), [k if isinstance(k, str) else to_int(k) for k in keys])


@builtin("SENDSTR")
def _sendstr(rt, a):
    rt.host.sendstr(to_int(arg(a, 0, 0)), to_str(arg(a, 1, "")), to_int(arg(a, 2, 0)),
                    truth(arg(a, 3, False)), truth(arg(a, 4, False)))


@builtin("GETSTR")
def _getstr(rt, a):
    return rt.host.getstr(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 1)), to_int(arg(a, 2, 0)),
                          truth(arg(a, 3, False)))


@builtin("GETITEM")
def _getitem(rt, a):
    items = rt.host.getitem(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)), to_int(arg(a, 2, 1)),
                            truth(arg(a, 3, False)))
    rt.publics.vars["ALL_ITEM_LIST"] = list(items)
    return len(items)


@builtin("STATUS")
def _status(rt, a):
    kinds = [to_int(k) for k in a[1:] if k is not EMPTY]
    return rt.host.status(to_int(arg(a, 0, 0)), kinds)


@builtin("CTRLWIN")
def _ctrlwin(rt, a):
    rt.host.ctrlwin(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)))


@builtin("CHKBTN")
def _chkbtn(rt, a):
    return rt.host.chkbtn(to_int(arg(a, 0, 0)), to_str(arg(a, 1, "")), to_int(arg(a, 2, 1)))


@builtin("BTN")
def _btn(rt, a):
    rt.host.btn(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)), arg(a, 2), arg(a, 3), to_num(arg(a, 4, 0)))


@builtin("MMV")
def _mmv(rt, a):
    rt.host.mmv(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)), to_num(arg(a, 2, 0)))


@builtin("GETKEYSTATE")
def _getkeystate(rt, a):
    return rt.host.getkeystate(to_int(arg(a, 0, 0)))


@builtin("GETALLWIN")
def _getallwin(rt, a):
    ids = rt.host.getallwin(to_int(arg(a, 0, 0)) if a and a[0] is not EMPTY else None)
    rt.publics.vars["ALL_WIN_ID"] = list(ids)
    return len(ids)


@builtin("GETCTLHND")
def _getctlhnd(rt, a):
    return rt.host.getctlhnd(to_int(arg(a, 0, 0)), to_str(arg(a, 1, "")), to_int(arg(a, 2, 1)))


@builtin("MOUSEORG")
def _mouseorg(rt, a):
    rt.host.mouseorg(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)))


@builtin("PEEKCOLOR")
def _peekcolor(rt, a):
    return rt.host.peekcolor(to_int(arg(a, 0, 0)), to_int(arg(a, 1, 0)))


@builtin("CREATEOLEOBJ")
def _createoleobj(rt, a):
    name = to_str(arg(a, 0, ""))
    from .browser import IE_PROGIDS, BrowserApp
    if name.upper() in IE_PROGIDS:
        # IE is gone: the same COM-style object drives Edge / Chrome.
        return BrowserApp(rt, rt.browser_channel)
    return rt.host.createoleobj(name)


@builtin("GETACTIVEOLEOBJ")
def _getactiveoleobj(rt, a):
    name = to_str(arg(a, 0, ""))
    from .browser import IE_PROGIDS, BrowserApp
    if name.upper() in IE_PROGIDS:
        app = BrowserApp(rt, rt.browser_channel, visible=True)
        app.session.attach_title = to_str(arg(a, 1, ""))
        app.session.ensure()
        return app
    return rt.host.getactiveoleobj(name)


# ---------------------------------------------- IE functions on Edge/Chrome
def _session(a):
    from .browser import require_browser
    return require_browser(arg(a, 0, None))


@builtin("IEGETDATA", "BRGETDATA")
def _iegetdata(rt, a):
    return _session(a).getdata(arg(a, 1, ""), arg(a, 2, EMPTY), to_int(arg(a, 3, 1)))


@builtin("IESETDATA", "BRSETDATA")
def _iesetdata(rt, a):
    return _session(a).setdata(arg(a, 1, ""), arg(a, 2, ""), arg(a, 3, EMPTY), to_int(arg(a, 4, 1)))


@builtin("IELINK", "BRLINK")
def _ielink(rt, a):
    return _session(a).link(to_str(arg(a, 1, "")), to_int(arg(a, 2, 1)), truth(arg(a, 3, False)))


@builtin("IEGETSRC", "BRGETSRC")
def _iegetsrc(rt, a):
    return _session(a).getsrc(arg(a, 1, "HTML"), to_int(arg(a, 2, 1)))


@builtin("IEGETFRAME", raw=True)
def _iegetframe(rt, nodes):
    from .browser import require_browser
    session = require_browser(rt.eval(nodes[0]))
    num = to_int(rt.eval(nodes[1])) if len(nodes) > 1 and nodes[1][0] != "empty" else 0
    doc, name, count = session.frame_document(num)
    if len(nodes) > 2 and nodes[2][0] in ("var", "index"):
        rt.assign(nodes[2], name)
    if len(nodes) > 3 and nodes[3][0] in ("var", "index"):
        rt.assign(nodes[3], count)
    return doc if num else count


@builtin("BROWSERCONTROL")
def _browsercontrol(rt, a):
    from .browser import BrowserApp
    kind = to_int(arg(a, 0, CONSTANTS["BC_CHROME"]))
    channel = "edge" if kind == CONSTANTS["BC_MSEDGE"] else "chrome"
    if rt.browser_channel == "chromium":
        channel = "chromium"
    app = BrowserApp(rt, channel, visible=True)
    app.session.ensure()
    return app


@builtin("BRGETOBJ", "IEGETOBJ")
def _brgetobj(rt, a):
    return _session(a).document()


# ------------------------------------------------------------------- files
class _FileHandle:
    def __init__(self, path, mode, encoding, lines, newline):
        self.path = path
        self.mode = mode
        self.encoding = encoding
        self.lines = lines
        self.newline = newline
        self.dirty = False


def _resolve(rt, p):
    path = Path(to_str(p))
    return path if path.is_absolute() else rt.base_dir / path


def _read_text(path):
    data = path.read_bytes()
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp932"), "cp932"


@builtin("FOPEN")
def _fopen(rt, a):
    C = CONSTANTS
    path = _resolve(rt, arg(a, 0, ""))
    mode = to_int(arg(a, 1, C["F_READ"]))
    if mode & C["F_EXISTS"]:
        s = to_str(arg(a, 0, ""))
        return path.is_dir() if s.endswith(("\\", "/")) else path.exists()
    encoding = "cp932"
    lines = []
    newline = "\r\n"
    if path.exists() and (mode & C["F_READ"] or not mode & (C["F_WRITE"] | C["F_WRITE1"] | C["F_WRITE8"] | C["F_WRITE8B"] | C["F_WRITE16"])
                          or mode & C["F_READ"]):
        text, encoding = _read_text(path)
        lines = text.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
    elif not path.exists() and not mode & (C["F_WRITE"] | C["F_WRITE1"] | C["F_WRITE8"] | C["F_WRITE8B"] | C["F_WRITE16"]):
        return -1
    if mode & C["F_WRITE1"]:
        encoding = "cp932"
    elif mode & C["F_WRITE8"]:
        encoding = "utf-8"
    elif mode & C["F_WRITE8B"]:
        encoding = "utf-8-sig"
    elif mode & C["F_WRITE16"]:
        encoding = "utf-16"
    elif mode & C["F_WRITE"] and not (mode & C["F_READ"] and path.exists()):
        encoding = "cp932"
    handles = rt.__dict__.setdefault("_files", {})
    fid = max(handles, default=0) + 1
    handles[fid] = _FileHandle(path, mode, encoding, lines, newline)
    if mode & C["F_WRITE"] and not mode & C["F_READ"]:
        handles[fid].lines = []
        handles[fid].dirty = True
    return fid


def _handle(rt, fid):
    h = rt.__dict__.get("_files", {}).get(to_int(fid))
    if h is None:
        raise UwscRuntimeError("FOPEN していないファイルIDです")
    return h


def _csv_split(line, tab=False):
    import csv
    return next(csv.reader([line], delimiter="\t" if tab else ","), [""])


@builtin("FGET")
def _fget(rt, a):
    C = CONSTANTS
    h = _handle(rt, arg(a, 0, 0))
    row = to_int(arg(a, 1, 1))
    if row == C["F_LINECOUNT"]:
        return len(h.lines)
    if row == C["F_ALLTEXT"]:
        return "\r\n".join(h.lines)
    if not 1 <= row <= len(h.lines):
        return ""
    line = h.lines[row - 1]
    col = to_int(arg(a, 2, 0))
    if col <= 0:
        return line
    cells = _csv_split(line, bool(h.mode & C["F_TAB"]))
    return cells[col - 1] if col <= len(cells) else ""


@builtin("FPUT")
def _fput(rt, a):
    C = CONSTANTS
    h = _handle(rt, arg(a, 0, 0))
    value = to_str(arg(a, 1, ""))
    row = to_int(arg(a, 2, 0))
    col = to_int(arg(a, 3, 0))
    h.dirty = True
    if row == C["F_ALLTEXT"]:
        h.lines = value.replace("\r\n", "\n").split("\n")
        return
    if row == 0:
        h.lines.append(value)
        return
    while len(h.lines) < row:
        h.lines.append("")
    if col > 0:
        sep = "\t" if h.mode & C["F_TAB"] else ","
        cells = _csv_split(h.lines[row - 1], sep == "\t") if h.lines[row - 1] else []
        while len(cells) < col:
            cells.append("")
        cells[col - 1] = value
        h.lines[row - 1] = sep.join(cells)
    else:
        h.lines[row - 1] = value


@builtin("FDELLINE")
def _fdelline(rt, a):
    h = _handle(rt, arg(a, 0, 0))
    row = to_int(arg(a, 1, 0))
    if 1 <= row <= len(h.lines):
        del h.lines[row - 1]
        h.dirty = True


@builtin("FCLOSE")
def _fclose(rt, a):
    C = CONSTANTS
    handles = rt.__dict__.get("_files", {})
    fid = to_int(arg(a, 0, 0))
    h = handles.pop(fid, None)
    if h is None:
        return False
    if h.dirty and h.mode & (C["F_WRITE"] | C["F_WRITE1"] | C["F_WRITE8"] | C["F_WRITE8B"] | C["F_WRITE16"]):
        text = "\r\n".join(h.lines)
        if h.lines and not (h.mode & C["F_NOCR"]):
            text += "\r\n"
        h.path.write_bytes(text.encode(h.encoding, "replace"))
    return True


@builtin("DELETEFILE")
def _deletefile(rt, a):
    import glob
    pattern = str(_resolve(rt, arg(a, 0, "")))
    ok = False
    for p in glob.glob(pattern):
        try:
            os.remove(p)
            ok = True
        except OSError:
            return False
    return ok


@builtin("COPYFILE")
def _copyfile(rt, a):
    try:
        shutil.copy2(_resolve(rt, arg(a, 0, "")), _resolve(rt, arg(a, 1, "")))
        return True
    except OSError:
        return False


@builtin("MOVEFILE")
def _movefile(rt, a):
    try:
        shutil.move(str(_resolve(rt, arg(a, 0, ""))), str(_resolve(rt, arg(a, 1, ""))))
        return True
    except OSError:
        return False


@builtin("CREATEFOLDER")
def _createfolder(rt, a):
    try:
        _resolve(rt, arg(a, 0, "")).mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


@builtin("DELETEFOLDER")
def _deletefolder(rt, a):
    try:
        shutil.rmtree(_resolve(rt, arg(a, 0, "")))
        return True
    except OSError:
        return False


@builtin("GETDIR")
def _getdir(rt, a):
    import fnmatch
    folder = _resolve(rt, arg(a, 0, "."))
    pattern = to_str(arg(a, 1, "*")) or "*"
    want_dirs = pattern.endswith("\\")
    pattern = pattern.rstrip("\\") or "*"
    names = []
    try:
        for entry in sorted(os.scandir(folder), key=lambda e: e.name.upper()):
            if entry.is_dir() != want_dirs:
                continue
            if not truth(arg(a, 2, False)) and entry.name.startswith("."):
                continue
            if fnmatch.fnmatch(entry.name.upper(), pattern.upper()):
                names.append(entry.name)
    except OSError:
        return -1
    rt.publics.vars["GETDIR_FILES"] = names
    return len(names)


@builtin("READINI")
def _readini(rt, a):
    section, key = to_str(arg(a, 0, "")), arg(a, 1, EMPTY)
    path = _resolve(rt, arg(a, 2, ""))
    if not path.exists():
        return ""
    text, _ = _read_text(path)
    current = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1]
        elif current is not None and current.upper() == section.upper() and "=" in s:
            k, v = s.split("=", 1)
            if key is not EMPTY and k.strip().upper() == to_str(key).upper():
                return v.strip()
    return ""


@builtin("WRITEINI")
def _writeini(rt, a):
    section, key, value = to_str(arg(a, 0, "")), to_str(arg(a, 1, "")), to_str(arg(a, 2, ""))
    path = _resolve(rt, arg(a, 3, ""))
    lines, enc = ([], "cp932")
    if path.exists():
        text, enc = _read_text(path)
        lines = text.splitlines()
    out, current, done, seen = [], None, False, False
    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if current is not None and current.upper() == section.upper() and not done:
                out.append(f"{key}={value}")
                done = True
            current = s[1:-1]
            seen = seen or current.upper() == section.upper()
        elif current is not None and current.upper() == section.upper() and "=" in s \
                and s.split("=", 1)[0].strip().upper() == key.upper():
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        if not seen:
            out.append(f"[{section}]")
        out.append(f"{key}={value}")
    path.write_bytes(("\r\n".join(out) + "\r\n").encode(enc if enc != "utf-8-sig" else "utf-8-sig", "replace"))


@builtin("DELETEINI")
def _deleteini(rt, a):
    section, key = to_str(arg(a, 0, "")), arg(a, 1, EMPTY)
    path = _resolve(rt, arg(a, 2, ""))
    if not path.exists():
        return
    text, enc = _read_text(path)
    out, current = [], None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1]
            if key is EMPTY and current.upper() == section.upper():
                continue
        if current is not None and current.upper() == section.upper():
            if key is EMPTY:
                continue
            if "=" in s and s.split("=", 1)[0].strip().upper() == to_str(key).upper():
                continue
        out.append(line)
    path.write_bytes(("\r\n".join(out) + "\r\n").encode(enc, "replace"))


# Clipboard: GETSTR(0) / SENDSTR(0, ...) are routed by the host.

CONSTANTS = dict(CONSTANTS)
