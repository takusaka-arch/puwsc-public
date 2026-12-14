"""Integration test for an interactive Windows desktop, not a real business app."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from unittest.mock import patch
import time
import uuid

from pywinauto import Desktop, mouse
from puwsc.core import execute, validate
from puwsc.inputops import ForegroundDenied
from puwsc.recording import Recorder, choices, encode_actions, pick_under_pointer
from puwsc.semantic import SemanticDesktop


def until(fn, message, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.08)
    raise AssertionError(message)


def run(exe=None):
    title = "puwsc fixture " + uuid.uuid4().hex[:10]
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "observed.txt"
        script = Path(__file__).with_name("fixtures") / "record-target.ps1"
        proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                 "-STA", "-File", str(script), str(state), title])
        title_b = title + " second"
        state_b = Path(tmp) / "observed-b.txt"
        proc_b = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                   "-STA", "-File", str(script), str(state_b), title_b])
        recorder = None
        try:
            selected = until(lambda: next((r for r in choices() if r.title == title), None), "Fixture did not open")
            window = Desktop(backend="uia").window(handle=selected.handle).wrapper_object()
            other = until(lambda: next((r for r in choices() if r.title == title_b), None), "Second fixture did not open")
            window_b = Desktop(backend="uia").window(handle=other.handle).wrapper_object()
            desk = SemanticDesktop()
            desk.w.SetWindowPos(selected.handle, 0, 30, 140, 0, 0, 0x0015)
            desk.w.SetWindowPos(other.handle, 0, 440, 140, 0, 0, 0x0015)
            window.set_focus()
            recorder = Recorder()
            recorder.start()
            assert recorder.ready.wait(8), recorder.error

            def user_click(wrapper):
                point = wrapper.rectangle().mid_point()
                x, y = point.x, point.y
                print("Fixture click", wrapper.element_info.name, (x, y), flush=True)
                mouse.move(coords=(x, y))
                mouse.press(coords=(x, y))
                time.sleep(.4)   # allow the UIA query before the button release
                mouse.release(coords=(x, y))
                recorded = recorder.results.get(timeout=8)
                assert recorded is not None, f"Could not identify {wrapper.element_info.control_type}"
                return recorded

            def named(name, kind, target_window=selected):
                target = {"type": kind, "name": name}
                return until(lambda: next((desk.wrapper(i) for pop in (False, True)
                                           for i in desk.candidates(target_window.handle, target, pop)), None),
                             f"Could not find {name}")

            steps = [user_click(named("Fixture button", "Button"))]
            steps.append(user_click(named("Fixture File", "MenuItem")))
            steps.append(user_click(named("Fixture action", "MenuItem")))
            window_b.set_focus()
            steps.append(user_click(named("Fixture button", "Button", other)))
            window.set_focus()
            steps.append(user_click(named("Fixture button", "Button")))
            recorder.finish()
            assert recorder.done.wait(5)
            assert not recorder.error, recorder.error
            plan = {"version": 1, "steps": encode_actions(steps)}
            assert [s["title"] for s in plan["steps"] if s["op"] == "app.window"] == [title, title_b, title], plan
            point = named("Fixture button", "Button", other).rectangle().mid_point()
            mouse.move(coords=(point.x, point.y))
            preview = pick_under_pointer()
            assert preview and preview[0]["title"] == title_b and preview[-1]["op"] == "app.action", preview
            print(json.dumps(validate(plan), ensure_ascii=True, indent=2), flush=True)
            until(lambda: state.exists() and state.read_text().split() == ["button", "menu", "button"]
                  and state_b.exists() and state_b.read_text().split() == ["button"],
                  "Physical clicks did not produce the expected actions; picker must not click")
            state.unlink()
            state_b.unlink()
            # Moving the window must not invalidate the recording.
            x, y = window.rectangle().left, window.rectangle().top
            desk.w.SetWindowPos(selected.handle, 0, x+25, y+18, 0, 0, 0x0015)
            if exe:
                workflow = Path(tmp) / "recording.json"
                workflow.write_text(json.dumps(plan), encoding="utf-8")
                completed = subprocess.run([str(Path(exe).resolve()), "--run", str(workflow)], timeout=30)
                if completed.returncode != 0:
                    print("Partial replay effects:", [p.read_text().split() if p.exists() else [] for p in (state, state_b)], flush=True)
                    # A second run affects only this synthetic fixture. Its
                    # console traceback shows where the frozen run stopped.
                    execute(plan, Event(), print, tmp)
                    completed.check_returncode()
            else:
                execute(plan, Event(), print, tmp)
            until(lambda: state.exists() and state.read_text().split() == ["button", "menu", "button"]
                  and state_b.exists() and state_b.read_text().split() == ["button"],
                  "Replayed operations did not produce the expected actions")
            state.unlink()
            state_b.unlink()
            # The exact provider on the fixture still works when Windows
            # refuses the optional foreground request.
            with patch("puwsc.semantic.activate_window", side_effect=ForegroundDenied("test refusal")):
                execute(plan, Event(), print, tmp)
            until(lambda: state.exists() and state.read_text().split() == ["button", "menu", "button"]
                  and state_b.exists() and state_b.read_text().split() == ["button"],
                  "UIA fallback did not replay the synthetic menu exactly once")
        finally:
            if recorder:
                recorder.finish()
            for p in (proc, proc_b):
                p.terminate()
                p.wait(timeout=10)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else None)
