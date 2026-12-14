"""Run logs: default file name, --log append, levels, CLI wiring."""
from datetime import datetime
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from puwsc.uwsc import run_uws, run_uws_source
from puwsc.uwsc.runlog import RunLog, default_log_path, log_dir
from puwsc.uwsc.runtime import Stopped, UwscRuntimeError, UwscSyntaxError

from test_uwsc_engine import FakeHost

STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[(ERROR|WARN |INFO |DEBUG)\] ", re.M)


class WarnHost(FakeHost):
    def clkitem(self, wid, name, flags, check, num):
        self.warn(f"CLKITEM: 「{name}」が見つかりませんでした")
        return False


class RunLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"PUWSC_LOG_DIR": str(self.dir / "logs")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def script(self, text, name="作業.uws"):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_default_path_is_datetime_and_script_name(self):
        path = default_log_path("保守 ツール", datetime(2026, 12, 13, 9, 5, 7))
        self.assertEqual(path, self.dir / "logs" / "20261213_090507_保守_ツール.log")
        with patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\u\AppData\Local"}), \
                patch.dict(os.environ, {"PUWSC_LOG_DIR": ""}), patch("sys.platform", "win32"):
            self.assertEqual(log_dir(), Path(r"C:\Users\u\AppData\Local") / "puwsc" / "logs")

    def test_run_writes_default_log_with_start_print_and_exit(self):
        out, opened = [], []
        code = run_uws(self.script('PRINT "こんにちは"\nEXITEXIT 3'), host=FakeHost(), log=out.append,
                       params=["a"], on_log_open=opened.append)
        self.assertEqual(code, 3)
        files = list((self.dir / "logs").glob("*_作業.log"))
        self.assertEqual(files, opened)
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("[INFO ] 開始:", text)
        self.assertIn("引数: ['a']", text)
        self.assertIn("[INFO ] 1行目: こんにちは", text)
        self.assertIn("[INFO ] 終了コード: 3", text)
        self.assertNotIn("[DEBUG]", text)
        self.assertTrue(all(STAMP.match(line) for line in text.splitlines()), text)
        self.assertEqual(out, ["こんにちは"])

    def test_named_log_file_is_appended(self):
        log = self.dir / "sub" / "run.log"
        log.parent.mkdir()
        log.write_text("前回\n", encoding="utf-8")
        path = self.script('PRINT 1')
        run_uws(path, host=FakeHost(), log=lambda m: None, log_file=log)
        run_uws(path, host=FakeHost(), log=lambda m: None, log_file=log)
        text = log.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("前回\n"))
        self.assertEqual(text.count("開始:"), 2)
        self.assertFalse((self.dir / "logs").exists(), "named log must replace the default one")

    def test_levels(self):
        src = 'FUNCTION twice(n)\n  RESULT = n * 2\nFEND\nx = twice(4)\nCLKITEM(0, "無い", CLK_BTN)\nPRINT x\n'
        texts = {}
        for level in ("error", "warn", "info", "debug"):
            log = self.dir / f"{level}.log"
            run_uws(self.script(src), host=WarnHost(), log=lambda m: None, log_file=log, log_level=level)
            texts[level] = log.read_text(encoding="utf-8")
        self.assertEqual(texts["error"], "")
        self.assertIn("[WARN ] 5行目: CLKITEM: 「無い」が見つかりませんでした", texts["warn"])
        self.assertNotIn("[INFO ]", texts["warn"])
        self.assertIn("[INFO ] 6行目: 8", texts["info"])
        self.assertNotIn("[DEBUG]", texts["info"])
        debug = texts["debug"]
        self.assertIn("[DEBUG] 4行目 [MAIN] x = twice(4)", debug)
        self.assertIn("関数 twice を呼び出し: N=4", debug)
        self.assertIn("[DEBUG] 2行目 [twice] RESULT = n * 2", debug)
        self.assertIn('CLKITEM(0, \'無い\', 1) = False', debug)

    def test_line_numbers_in_output_and_current_line(self):
        out, lines = [], []
        src = 'x = 1\nPRINT "a"\nCLKITEM(0, "無い", CLK_BTN)\nFUNCTION f()\n  CLKITEM(0, "関数内", CLK_BTN)\nFEND\nf()\n'
        run_uws_source(src, ".", host=WarnHost(), log=out.append, log_file=False, on_line=lines.append)
        self.assertEqual(out, ["a", "3行目: CLKITEM: 「無い」が見つかりませんでした",
                               "5行目: CLKITEM: 「関数内」が見つかりませんでした"])
        self.assertEqual(lines, [1, 2, 3, 7, 5])

    def test_called_file_lines_are_named(self):
        (self.dir / "sub.uws").write_text('PRINT "s"\nCLKITEM(0, "無い", CLK_BTN)\nx = NOSUCHFUNC()\n', encoding="utf-8")
        out, lines = [], []
        log = self.dir / "call.log"
        with self.assertRaises(UwscRuntimeError) as cm:
            run_uws(self.script('PRINT "m"\nCALL sub.uws\n'), host=WarnHost(), log=out.append, log_file=log,
                    on_line=lines.append)
        self.assertEqual(lines, [1, 2])
        self.assertIn("sub.uws 2行目: CLKITEM", out[-1])
        self.assertRegex(str(cm.exception), r"^2行目: sub.uws 3行目: .*NOSUCHFUNC")
        text = log.read_text(encoding="utf-8")
        self.assertIn("[INFO ] sub.uws 1行目: s", text)
        self.assertIn("[WARN ] sub.uws 2行目: CLKITEM", text)

    def test_errors_and_stop_are_logged(self):
        log = self.dir / "err.log"
        with self.assertRaises(UwscRuntimeError):
            run_uws(self.script('x = 1\ny = NOSUCHFUNC(x)'), host=FakeHost(), log=lambda m: None, log_file=log,
                    log_level="error")
        text = log.read_text(encoding="utf-8")
        self.assertRegex(text, r"\[ERROR\] エラーで停止: .*2.*NOSUCHFUNC")
        with self.assertRaises(UwscSyntaxError):
            run_uws(self.script('IF 1 THEN\nx = 1'), host=FakeHost(), log=lambda m: None, log_file=log,
                    log_level="error")
        self.assertIn("[ERROR] 読み込みエラー", log.read_text(encoding="utf-8"))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Stopped):
            run_uws(self.script('PRINT 1'), host=FakeHost(), log=lambda m: None, cancel=cancel,
                    log_file=log, log_level="warn")
        self.assertIn("ユーザーが中止しました", log.read_text(encoding="utf-8"))

    def test_editor_text_and_no_log(self):
        opened = []
        run_uws_source('PRINT 1', ".", host=FakeHost(), log=lambda m: None, on_log_open=opened.append)
        self.assertRegex(opened[0].name, r"^\d{8}_\d{6}_editor\.log$")
        self.assertIn("開始: (エディタ)", opened[0].read_text(encoding="utf-8"))
        run_uws_source('PRINT 1', ".", host=FakeHost(), log=lambda m: None, log_file=False)
        self.assertEqual(len(list((self.dir / "logs").iterdir())), 1)

    def test_cli_options(self):
        from puwsc import main as cli
        path = self.script('PRINT "cli"\nEXITEXIT 5', name="cli.uws")
        log = self.dir / "cli.log"
        with patch("sys.argv", ["puwsc", "--log", str(log), "--log-level", "debug", "--run", str(path)]), \
                patch("puwsc.uwsc.default_host", FakeHost), patch("builtins.print"):
            self.assertEqual(cli.main(), 5)
        text = log.read_text(encoding="utf-8")
        self.assertIn("[INFO ] 1行目: cli", text)
        self.assertIn("[DEBUG] 1行目 [MAIN] PRINT \"cli\"", text)
        with patch("sys.argv", ["puwsc", "--no-log", "--run", str(path)]), \
                patch("puwsc.uwsc.default_host", FakeHost), patch("builtins.print"):
            self.assertEqual(cli.main(), 5)
        self.assertFalse((self.dir / "logs").exists())

    def test_runlog_multiline(self):
        rl = RunLog(self.dir / "m.log", "info")
        rl.info("一行目\r\n二行目")
        rl.debug("出ない")
        rl.close()
        lines = (self.dir / "m.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1], "    二行目")


if __name__ == "__main__":
    unittest.main()
