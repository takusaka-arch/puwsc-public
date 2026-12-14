from threading import Event
import unittest
from unittest.mock import Mock, patch

from puwsc.core import PlanError, Stopped, validate
from puwsc.drivers import DesktopDriver
from puwsc.script import parse_script
from puwsc.uws import convert


class Terminate(unittest.TestCase):
    def test_two_script_formats(self):
        expected = {"op": "app.terminate", "name": "Sample Tool.exe"}
        for plan in (parse_script('TERMINATE("Sample Tool.exe")'),
                     convert(b'TERMINATE("Sample Tool.exe")')):
            [step] = validate(plan)
            step.pop("source_line", None)
            self.assertEqual(step, expected)
        for name in ('"*.exe"', '"folder/app.exe"', '"other:app.exe"', '"1234"'):
            with self.assertRaises(PlanError):
                validate(parse_script(f'TERMINATE({name})'))
        with self.assertRaises(PlanError):
            validate(convert(b'DOSCMD("taskkill /im Sample.exe /f")'))

    def test_only_original_process_handle_even_if_requested_name_matches(self):
        with patch("puwsc.drivers.sys.platform", "win32"):
            driver = DesktopDriver(".", Event())
        proc = Mock(args=[r"C:\\Tools\\Fixture.exe"], pid=238)
        proc.poll.return_value = None
        step = {"op": "app.terminate", "name": "FIXTURE.exe"}
        with self.assertRaises(ValueError):
            driver.run(step, 2)
        driver.proc = proc
        with self.assertRaises(ValueError):
            driver.run({**step, "name": "Other.exe"}, 2)
        driver.cancel.set()
        with self.assertRaises(Stopped):
            driver.run(step, 2)
        proc.kill.assert_not_called()
        driver.cancel.clear()
        driver.run(step, 2)
        proc.kill.assert_called_once_with()
        proc.wait.assert_called_once_with(timeout=2)
        self.assertIsNone(driver.proc)
        with self.assertRaises(ValueError):
            driver.run(step, 2)

    def test_already_exited_process_never_signaled(self):
        with patch("puwsc.drivers.sys.platform", "win32"):
            driver = DesktopDriver(".", Event())
        proc = Mock(args=["Fixture.exe"])
        proc.poll.return_value = 0
        driver.proc = proc
        driver.run({"op": "app.terminate", "name": "Fixture.exe"}, 2)
        proc.kill.assert_not_called()
