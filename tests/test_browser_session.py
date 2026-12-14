from socket import socketpair
import unittest

from puwsc.browser_session import receive, send
from puwsc.core import PlanError, validate
from puwsc.script import parse_script


class BrowserSession(unittest.TestCase):
    def test_explicit_close_only_after_open(self):
        with self.assertRaisesRegex(PlanError, "BROWSER_OPEN"):
            validate(parse_script("BROWSER_CLOSE()"))
        with self.assertRaises(PlanError):
            validate(parse_script('BROWSER_OPEN("edge")\nBROWSER_CLOSE()\nWEB_GOTO("https://example.com/")'))
        steps = validate(parse_script('BROWSER_OPEN("edge")\nBROWSER_CLOSE()\nBROWSER_OPEN("chrome")'))
        self.assertEqual([s["op"] for s in steps], ["browser.open", "browser.close", "browser.open"])

    def test_local_message_round_trip(self):
        left, right = socketpair()
        with left, right, right.makefile("rb") as reader:
            value = [{"op": "web.fill", "value": "日本語\n2行目"}, 5]
            send(left, value)
            self.assertEqual(receive(reader), value)
