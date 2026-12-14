"""UWSC-compatible interpreter: runs existing .uws scripts as written."""
from contextlib import contextmanager


def default_host():
    import sys
    if sys.platform == "win32":
        from .winhost import WindowsHost
        return WindowsHost()
    from .host import NullHost
    return NullHost()


@contextmanager
def open_runlog(script_name, log_file=None, log_level="info"):
    """Open the run log: `log_file` if given, else %LOCALAPPDATA%\\puwsc\\logs\\<日時>_<名前>.log.

    `log_file=False` turns logging off. Files are always appended to.
    """
    if log_file is False:
        yield None
        return
    from .runlog import RunLog, default_log_path
    runlog = RunLog(log_file or default_log_path(script_name), log_level)
    try:
        yield runlog
    finally:
        runlog.close()


def run_uws(path, *, log=print, cancel=None, params=(), host=None, browser=None,
            log_file=None, log_level="info", on_log_open=None, on_line=None):
    from pathlib import Path
    from .runtime import run_file
    with open_runlog(Path(path).stem, log_file, log_level) as runlog:
        if runlog and on_log_open:
            on_log_open(runlog.path)
        return run_file(path, host or default_host(), log=log, cancel=cancel, params=params, browser=browser,
                        runlog=runlog, on_line=on_line)


def run_uws_source(text, base_dir, *, log=print, cancel=None, params=(), host=None, browser=None,
                   log_file=None, log_level="info", name="editor", on_log_open=None, on_line=None):
    """Run UWSC text that is not saved in a file (the GUI editor)."""
    from .parser import parse
    from .runtime import Interpreter
    with open_runlog(name, log_file, log_level) as runlog:
        if runlog and on_log_open:
            on_log_open(runlog.path)
        try:
            program = parse(text, None)
        except Exception as e:
            if runlog:
                runlog.info("開始: (エディタ)")
                runlog.error(f"読み込みエラー: {e}")
            raise
        rt = Interpreter(program, host or default_host(), base_dir=base_dir, log=log, cancel=cancel,
                         params=params, browser=browser, runlog=runlog, script_name="(エディタ)", on_line=on_line)
        return rt.run()
