"""UWSC-compatible interpreter: language core and host calls (no Windows needed)."""
from pathlib import Path
import tempfile
import threading
import unittest

from puwsc.uwsc.analyze import analyze_file
from puwsc.uwsc.host import Host
from puwsc.uwsc.parser import parse
from puwsc.uwsc.runtime import Interpreter, Stopped, UwscRuntimeError, UwscSyntaxError

FIXTURES = Path(__file__).parent / "fixtures"


class FakeHost(Host):
    name = "fake"

    def __init__(self, items=(), ok_after=2):
        super().__init__()
        self.calls = []
        self.items = list(items)
        self.ok_after = ok_after
        self.windows = {}

    def sleep(self, seconds):
        self.calls.append(("sleep", seconds))

    def exec(self, cmd, sync, rect):
        self.calls.append(("exec", cmd))
        return 1

    def getid(self, title, cls, wait):
        wid = self.windows.setdefault(title, len(self.windows) + 2)
        self.calls.append(("getid", title, cls))
        return wid

    def clkitem(self, wid, name, flags, check, num):
        self.calls.append(("clkitem", wid, name, flags))
        return True

    def kbd(self, key, mode, ms):
        self.calls.append(("kbd", key, mode, ms))

    def getitem(self, wid, kind, num, disabled):
        self.calls.append(("getitem", wid, kind, num))
        return list(self.items)

    def getstr(self, wid, num, kind, mouse):
        self.calls.append(("getstr", wid, num))
        self.ok_after -= 1
        return "OK" if self.ok_after <= 0 else "処理中"

    def doscmd(self, cmd, dontwait, show, unicode):
        self.calls.append(("doscmd", cmd))
        return ""


def run(source, host=None, **kw):
    out = []
    rt = Interpreter(parse(source), host or FakeHost(), log=out.append, **kw)
    code = rt.run()
    return out, code, rt


class LanguageTests(unittest.TestCase):
    def test_loops_branches_and_functions(self):
        out, code, _ = run("""
PUBLIC total = 0
DIM a[] = 3, 1, 2
FOR i = 0 TO LENGTH(a) - 1
  total = total + a[i]
NEXT
IFB total = 6 THEN
  PRINT "six"
ELSEIF total > 6
  PRINT "big"
ELSE
  PRINT "small"
ENDIF
IF total <> 6 THEN PRINT "no" ELSE PRINT "yes"
n = 0
WHILE TRUE
  n = n + 1
  IF n MOD 2 = 0 THEN CONTINUE
  IF n > 7 THEN BREAK
WEND
REPEAT
  n = n - 3
UNTIL n < 0
PRINT n
SELECT add(2)
  CASE 4, 12
    PRINT "twelve"
  DEFAULT
    PRINT "dflt"
SELEND
v = 1
bump(v)
PRINT "v=<#v>"
EXITEXIT 3
PRINT "unreachable"

FUNCTION add(x, y = 10)
  RESULT = x + y
FEND
PROCEDURE bump(VAR p)
  p = p + total
FEND
""")
        self.assertEqual(out, ["six", "yes", "-3", "twelve", "v=7"])
        self.assertEqual(code, 3)

    def test_nested_break_and_for_in(self):
        out, _, _ = run("""
FOR i = 1 TO 3
  FOR j = 1 TO 3
    IF j = 2 THEN CONTINUE 2
    IF i = 3 THEN BREAK 2
    PRINT i + ":" + j
  NEXT
NEXT
FOR s IN SPLIT("x,y", ",")
  PRINT s
NEXT
""")
        self.assertEqual(out, ["1:1", "2:1", "x", "y"])

    def test_strings_and_values(self):
        out, _, _ = run("""
PRINT COPY("abcdef", 2, 3)
PRINT POS("C", "abcabc", 2)
PRINT POS("c", "abcabc", -1)
PRINT REPLACE("aXbx", "x", "-")
PRINT BETWEENSTR("<a>1</a><a>2</a>", "<a>", "</a>", 2)
PRINT JOIN(SPLIT("a,b,,c", ","), "/")
PRINT "1" + 2
PRINT "3" * 2
PRINT 10 / 4
PRINT "abc" = "ABC"
PRINT FORMAT(3.14159, 8, 2) + "|" + FORMAT(5, 3, 0, "0")
PRINT TRIM("　 x ")
s = "a b  c"
PRINT TOKEN(" ", s) + "[" + s + "]"
PRINT "x<#TAB>y<#DBL>"
""")
        self.assertEqual(out, ["bcd", "6", "6", "a-b-", "2", "a/b//c", "12", "6", "2.5", "True",
                               "    3.14|005", "x", "a[b  c]", 'x\ty"'])

    def test_option_samestr_and_explicit(self):
        out, _, _ = run('OPTION SAMESTR\nPRINT "abc" = "ABC"')
        self.assertEqual(out, ["False"])
        with self.assertRaises(UwscRuntimeError):
            run("OPTION EXPLICIT\nx = 1")

    def test_hash_try_textblock(self):
        out, _, _ = run("""
HASHTBL h
h["Key"] = 10
PRINT h["KEY"] + " " + h["key", HASH_EXISTS] + " " + h[0, HASH_KEY]
TRY
  z = 1 / 0
EXCEPT
  PRINT "caught"
FINALLY
  PRINT "finally"
ENDTRY
TEXTBLOCK tb
line1
line2
ENDTEXTBLOCK
PRINT LENGTH(tb)
""")
        self.assertEqual(out, ["10 True Key", "caught", "finally", "12"])

    def test_arrays_resize_and_bounds(self):
        out, _, _ = run("DIM a[2]\na[2] = 5\nRESIZE(a, 4)\nPRINT LENGTH(a) + ':' + a[2]")
        self.assertEqual(out, ["5:5"])
        with self.assertRaises(UwscRuntimeError) as cm:
            run("DIM a[1]\na[5] = 1")
        self.assertIn("2行目", str(cm.exception))

    def test_syntax_errors_name_the_line(self):
        with self.assertRaises(UwscSyntaxError) as cm:
            parse("x = 1\nFOR i = 1 TO 3\nPRINT i\n")
        self.assertIn("NEXT", str(cm.exception))
        with self.assertRaises(UwscSyntaxError):
            parse("WEND")

    def test_unknown_function_stops_at_its_line(self):
        with self.assertRaises(UwscRuntimeError) as cm:
            run("x = 1\nFOOBAR(1)")
        self.assertIn("2行目", str(cm.exception))
        self.assertIn("FOOBAR", str(cm.exception))

    def test_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(Stopped):
            run("PRINT 1", cancel=ev)

    def test_call_runs_another_script(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "child.uws").write_text('PRINT "child " + PARAM_STR[0]\nPUBLIC shared = 5', encoding="cp932")
            main = Path(d, "main.uws")
            main.write_text('CALL child.uws("arg")\nPRINT shared', encoding="utf-8")
            out = []
            from puwsc.uwsc.runtime import run_file
            run_file(main, FakeHost(), log=out.append)
            self.assertEqual(out, ["child arg", "5"])

    def test_files_and_ini(self):
        with tempfile.TemporaryDirectory() as d:
            out = []
            src = Path(d, "f.uws")
            src.write_text("""
fid = FOPEN("out.csv", F_WRITE)
FPUT(fid, "a,b")
FPUT(fid, "c,d")
FCLOSE(fid)
fid = FOPEN("out.csv", F_READ)
PRINT FGET(fid, -1) + " " + FGET(fid, 2, 2)
FCLOSE(fid)
WRITEINI("sec", "key", "値", "x.ini")
PRINT READINI("sec", "key", "x.ini")
PRINT FOPEN("out.csv", F_EXISTS)
PRINT DELETEFILE("out.csv")
PRINT FOPEN("out.csv", F_EXISTS)
""", encoding="utf-8")
            from puwsc.uwsc.runtime import run_file
            run_file(src, FakeHost(), log=out.append)
            self.assertEqual(out, ["2 d", "値", "True", "True", "False"])


class SampleScriptTests(unittest.TestCase):
    def test_maintenance_sample_runs_as_written(self):
        path = FIXTURES / "maintenance-sample.uws"
        _, report = analyze_file(path)
        self.assertEqual(report["unsupported"], [])
        host = FakeHost(items=["装置A", "装置B", "装置C"], ok_after=3)
        from puwsc.uwsc.runtime import run_file
        self.assertEqual(run_file(path, host, log=lambda m: None), 0)
        calls = [c for c in host.calls if c[0] != "sleep"]
        self.assertEqual(calls[0], ("exec", r"C:\Vendor App\MAINT\MAINT.exe"))
        self.assertEqual([c for c in calls[1:5]], [("kbd", 0x30, 0, 100)] * 4)
        clicks = [(c[2]) for c in calls if c[0] == "clkitem"]
        self.assertEqual(clicks[:2], ["実　行", "一括処理"])
        self.assertEqual(clicks[2:8], ["装置A", "追　加　>>", "装置B", "追　加　>>", "装置C", "追　加　>>"])
        self.assertIn(("kbd", 0x10, 1, 625), calls)
        self.assertEqual(sum(1 for c in calls if c[0] == "getstr"), 3)
        self.assertEqual(calls[-1], ("doscmd", "taskkill /im MAINT.exe /f"))
        sleeps = [c[1] for c in host.calls if c[0] == "sleep"]
        self.assertEqual(sleeps.count(3), 2)


if __name__ == "__main__":
    unittest.main()


class EditorTextTests(unittest.TestCase):
    def test_puws_or_uwsc_detection(self):
        from puwsc.uwsc.analyze import looks_like_puws
        self.assertTrue(looks_like_puws("// puwsc\nPUWSC(1)\nSLEEP(1)"))
        self.assertTrue(looks_like_puws(""))
        self.assertFalse(looks_like_puws('id = EXEC("C:\\Program Files\\x.exe")'))

    def test_run_text_without_a_file(self):
        from puwsc.uwsc import run_uws_source
        out = []
        self.assertEqual(run_uws_source('PRINT "a" + 1\nEXITEXIT 4', ".", host=FakeHost(), log=out.append, log_file=False), 4)
        self.assertEqual(out, ["a1"])
