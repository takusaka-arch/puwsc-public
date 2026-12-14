"""Exercise the packaged exe with disposable processes only."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    executable = Path(sys.argv[1]).resolve()
    python = Path(sys.executable).resolve()
    sleeper = ["-c", "import time; time.sleep(90)"]
    with TemporaryDirectory() as folder, subprocess.Popen([str(python), *sleeper]) as peer:
        try:
            marker = Path(folder) / "started.txt"
            script = Path(folder) / "kill-own.puws"
            worker = ["-c", "import os,time; from pathlib import Path; "
                      "p=Path('pid.tmp'); p.write_text(str(os.getpid()), encoding='ascii'); p.replace('started.txt'); time.sleep(90)"]
            script.write_text(
                f"START({json.dumps(str(python), ensure_ascii=False)}, args={json.dumps(worker)})\n"
                'FILE_WAIT("started.txt")\n'
                f"TERMINATE({json.dumps(python.name)})\n",
                encoding="utf-8",
            )
            subprocess.run([str(executable), "--run", str(script)], check=True, timeout=30)
            assert marker.is_file(), "puwsc did not start its own fixture"
            assert int(marker.read_text()) != peer.pid, "unexpected fixture PID"
            assert peer.poll() is None, "same-name process started outside puwsc was killed"
        finally:
            if peer.poll() is None:
                peer.kill()
            peer.wait(timeout=10)


if __name__ == "__main__":
    main()
