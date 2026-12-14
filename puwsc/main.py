from argparse import ArgumentParser
import os
from pathlib import Path
import sys
from threading import Event

from puwsc.core import execute, validate, Stopped
from puwsc.script import format_script, load_workflow

def run_puws(path, runlog):
    """Old puwsc script (.puws): same run log as .uws, with every message at INFO."""
    def log(message):
        print(message)
        if runlog:
            runlog.info(message)
    if runlog:
        runlog.info(f"開始: {path}")
    try:
        code = execute(load_workflow(path), Event(), log, path.parent)
    except BaseException as e:
        if runlog:
            runlog.error(f"エラーで停止: {e}")
        raise
    if runlog:
        runlog.info(f"終了コード: {code}  所要時間 {runlog.elapsed():.1f} 秒")
    return code


def main():
    worker = os.environ.pop("PUWSC_BROWSER_WORKER", None)
    if worker is not None:
        from puwsc.browser_session import worker_main
        return worker_main(worker)
    ap = ArgumentParser(prog="puwsc")
    choices = ap.add_mutually_exclusive_group()
    choices.add_argument("--check", metavar="SCRIPT")
    choices.add_argument("--run", metavar="SCRIPT")
    choices.add_argument("--import-uws", metavar="UWS")
    choices.add_argument("--to-script", metavar="SCRIPT")
    choices.add_argument("--self-test", metavar="RESULT_JSON")
    ap.add_argument("--channel", default="edge", choices=["edge","chrome"])
    ap.add_argument("--log", metavar="FILE", dest="log_file",
                    help="実行ログの書き出し先（追記）。省略時は %%LOCALAPPDATA%%\\puwsc\\logs\\日時_スクリプト名.log")
    ap.add_argument("--log-level", choices=["error", "warn", "info", "debug"],
                    default=os.environ.get("PUWSC_LOG_LEVEL", "info").lower(),
                    help="ログの詳しさ（既定 info。debug は実行した行と関数呼び出しも記録）")
    ap.add_argument("--no-log", action="store_true", help="実行ログを書き出さない")
    ap.add_argument("params", nargs="*", help="PARAM_STR に渡す引数（.uws の --run のみ）")
    args = ap.parse_args()
    from puwsc.uwsc.runlog import normalize_level
    args.log_level = normalize_level(args.log_level)
    log_file = False if args.no_log else (Path(args.log_file).resolve() if args.log_file else None)
    try:
        if args.self_test:
            from puwsc.selftest import run
            return run(Path(args.self_test).resolve(), args.channel)
        target = args.check or args.run
        if target and Path(target).suffix.casefold() == ".uws":
            # Existing UWSC scripts run as written on the UWSC-compatible interpreter.
            from puwsc.uwsc.analyze import analyze_file, format_report
            _, report = analyze_file(target)
            if args.check:
                print(format_report(report))
                return 1 if report["unsupported"] else 0
            from puwsc.uwsc import run_uws
            return run_uws(Path(target).resolve(), params=args.params,
                           log_file=log_file, log_level=args.log_level)
        if args.check:
            print(f"OK: {len(validate(load_workflow(args.check)))} steps")
        elif args.run:
            path = Path(args.run).resolve()
            from puwsc.uwsc import open_runlog
            with open_runlog(path.stem, log_file, args.log_level) as runlog:
                return run_puws(path, runlog)
        elif args.import_uws or args.to_script:
            print(format_script(load_workflow(args.import_uws or args.to_script)), end="")
        else:
            from puwsc.gui import main as gui_main
            gui_main(log_file=log_file, log_level=args.log_level)
    except Exception as e:
        from puwsc.uwsc.runtime import Stopped as UwscStopped, UwscRuntimeError, UwscSyntaxError
        if not isinstance(e, (ValueError, OSError, RuntimeError, Stopped, UwscStopped, UwscRuntimeError, UwscSyntaxError)):
            raise
        print(e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
