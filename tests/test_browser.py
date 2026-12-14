import os
from threading import Event
import unittest

from puwsc.core import execute
from puwsc.demo import plan, serve
from puwsc.drivers import BrowserDriver

@unittest.skipUnless(os.environ.get("PUWSC_BROWSER_TESTS") == "1", "optional Chromium browser test")
class BrowserTests(unittest.TestCase):
    def run_demo(self, ambiguous=False):
        server, url = serve()
        class TestDriver(BrowserDriver):
            def __init__(self):
                super().__init__(headless=True, executable_path=os.environ.get("PUWSC_CHROMIUM", ""))
            def run(self, s, timeout):
                # In CI, use the Chromium that Playwright downloaded.
                if self.executable_path == "" and s["op"] == "browser.open":
                    from playwright.sync_api import sync_playwright
                    self.pw = sync_playwright().start()
                    self.browser = self.pw.chromium.launch(headless=True)
                    self.context = self.browser.new_context()
                    self.page = self.context.new_page()
                else:
                    super().run(s, timeout)
        try:
            p = plan(url)
            if ambiguous:
                p["steps"][5]["target"] = {"role": "button", "name": "同名"}
                with self.assertRaisesRegex(RuntimeError, "strict mode violation"):
                    execute(p, Event(), lambda _: None, ".", web_factory=TestDriver)
            else:
                result = []
                execute(p, Event(), result.append, ".", web_factory=TestDriver)
                self.assertEqual(result[-1], "完了")
        finally:
            server.shutdown()
            server.server_close()

    def test_complete_web_workflow(self):
        self.run_demo()

    def test_duplicate_elements_stop(self):
        self.run_demo(ambiguous=True)
