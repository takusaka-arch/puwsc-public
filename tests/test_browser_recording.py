import unittest

from puwsc.browser_recording import PageChanges, page_steps, safe_url
from puwsc.core import validate
from puwsc.script import format_steps, parse_script


class BrowserRecording(unittest.TestCase):
    def test_baseline_and_single_channel_open(self):
        p = PageChanges({(22, 42)})
        self.assertIsNone(p.observe((22, 42), "edge", "https://example.com/old"))
        self.assertIsNone(p.observe((22, 42), "edge", "https://example.com/old"))
        self.assertIsNone(p.observe((22, 42), "edge", "https://example.com/first"))
        first = p.observe((22, 42), "edge", "https://example.com/first")
        self.assertIsNone(p.observe((22, 42), "edge", "https://example.com/first"))
        self.assertIsNone(p.observe((25, 43), "edge", "https://example.com/next"))
        second = p.observe((25, 43), "edge", "https://example.com/next")
        ops = validate(parse_script(format_steps(page_steps([first, second]))))
        self.assertEqual([s["op"] for s in ops], ["browser.open", "web.goto", "web.goto"])
        self.assertEqual([s.get("url") for s in ops[1:]],
                         ["https://example.com/first", "https://example.com/next"])

    def test_no_urls_with_credentials_or_parameters(self):
        values = ("https://alice:pass@example.com/", "https://example.com/?token=private",
                  "https://example.com/#code=private", "edge://settings/", "about:blank",
                  "https://exa mple.com/", "https://example.com/${secret}", "example.com")
        for value in values:
            self.assertIsNone(safe_url(value), value)
        self.assertEqual(safe_url("http://127.0.0.1:41517/fixture"),
                         "http://127.0.0.1:41517/fixture")
