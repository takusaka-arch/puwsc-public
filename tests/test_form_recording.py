from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from threading import Thread
from urllib.parse import parse_qs
import unittest

from puwsc.core import validate
from puwsc.form_recording import form_steps, install, validated_capture
from puwsc.script import format_steps, parse_script


class ValidationTests(unittest.TestCase):
    def test_form_values_are_literal_and_no_submit_is_generated(self):
        url = "https://example.com/form"
        fields = [{"selector": 'input[id="subject"]', "value": '日本語 "A"'}]
        self.assertIsNone(validated_capture(url, "https://different.example/form", fields))
        self.assertIsNone(validated_capture(url, url, fields * 2))
        self.assertIsNone(validated_capture(url, url, [{"selector": 'input[type="password"]', "value": "x"}]))
        capture = validated_capture(url, url, fields)
        steps = validate(parse_script(format_steps(form_steps("edge", capture))))
        self.assertEqual([step["op"] for step in steps], ["browser.open", "web.goto", "web.fill"])
        self.assertEqual(steps[-1]["value"], '日本語 "A"')


@unittest.skipUnless(os.environ.get("PUWSC_BROWSER_TESTS") == "1" or os.environ.get("PUWSC_FORM_EDGE") == "1",
                     "requires a real Chromium / Edge browser")
class BrowserFormTests(unittest.TestCase):
    def test_posted_value_only_and_form_replay_does_not_post_again(self):
        from playwright.sync_api import sync_playwright

        posts = []
        class Handler(BaseHTTPRequestHandler):
            def page(self, content):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(content.encode())

            def do_GET(self):
                if self.path == "/protected":
                    return self.page('<form method="post"><input id="subject" name="subject">'
                                     '<input type="password" name="secret"><button>Submit</button></form>')
                return self.page('<form method="post"><input id="subject" name="subject">'
                                 '<textarea id="details" name="details"></textarea>'
                                 '<input type="hidden" name="serverToken" value="fixture-private">'
                                 '<input disabled name="ignored" value="ignore"><button>Submit</button></form>')

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                posts.append(parse_qs(self.rfile.read(length).decode(), keep_blank_values=True))
                self.page("<p>Submitted</p>")

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/form"
        launcher = {}
        if os.environ.get("PUWSC_FORM_EDGE") == "1":
            launcher["channel"] = "msedge"
        elif os.environ.get("PUWSC_CHROMIUM"):
            launcher["executable_path"] = os.environ["PUWSC_CHROMIUM"]
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, **launcher)
                context = browser.new_context()
                page = context.new_page()
                captured = []
                install(context, page, url, captured.append)
                page.goto(url.replace("/form", "/protected"))
                page.locator("#subject").fill("login demo")
                page.locator('[name="secret"]').fill("fixture-secret")
                page.get_by_role("button").click()
                self.assertEqual(captured, [])
                self.assertEqual(len(posts), 1)

                page.goto(url)
                subject = page.locator("#subject")
                subject.press_sequentially("draftX")
                subject.press("Backspace")
                page.locator("#details").fill("一行目\n二行目")
                self.assertEqual(captured, [])
                page.get_by_role("button").click()
                for _ in range(30):
                    if captured:
                        break
                    page.wait_for_timeout(50)
                self.assertEqual(posts[-1]["subject"], ["draft"])
                self.assertEqual(captured, [(url, [('input[id="subject"]', "draft"),
                                                   ('textarea[id="details"]', "一行目\n二行目")])])
                page.goto(url)
                steps = form_steps("edge", captured[0])
                for step in steps[2:]:
                    page.locator(step["target"]["css"]).fill(step["value"])
                self.assertEqual(page.locator("#subject").input_value(), "draft")
                self.assertEqual(len(posts), 2)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
