"""IE automation in UWSC scripts, run on a Chromium-based browser."""
import functools
import http.server
import os
from pathlib import Path
import tempfile
import threading
import unittest

from puwsc.uwsc.parser import parse
from puwsc.uwsc.runtime import Interpreter
from puwsc.uwsc.host import Host

PAGES = Path(__file__).parent / "fixtures" / "ie"

SCRIPT = r'''
ie = CREATEOLEOBJ("InternetExplorer.Application")
ie.visible = TRUE
ie.navigate(URL)
BusyWait(ie)
PRINT ie.document.title
IESETDATA(ie, "検索語", "q")
IESETDATA(ie, "青", "color")
IESETDATA(ie, TRUE, "agree")
IESETDATA(ie, TRUE, "size", "M")
PRINT IEGETDATA(ie, "q") + "," + IEGETDATA(ie, "color") + "," + IEGETDATA(ie, "agree") + "," + IEGETDATA(ie, "size", "M")
ie.document.getElementById("note").value = "DOM"
PRINT ie.Document.GetElementById("note").Value
PRINT ie.document.all.item("q").value
PRINT ie.document.forms(0).elements.length
FOR a IN ie.document.getElementsByTagName("a")
  PRINT a.innerText
NEXT
PRINT IEGETDATA(ie, "TAG=H1", 1)
PRINT POS("<form", IEGETSRC(ie, "form", 1))
PRINT IEGETDATA(ie, "inner")
IESETDATA(ie, TRUE, "go")
BusyWait(ie)
PRINT ie.document.getElementById("out").innerText
PRINT IELINK(ie, "戻る")
BusyWait(ie)
PRINT ie.LocationName
PRINT IELINK(ie, "存在しない")
ie.document.links(0).click()
BusyWait(ie)
PRINT ie.document.body.innerText
ie.quit

PROCEDURE BusyWait(obj)
  SLEEP(0.1)
  REPEAT
    SLEEP(0.1)
  UNTIL !obj.busy AND obj.readystate = 4
FEND
'''


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipUnless(os.environ.get("PUWSC_BROWSER_TESTS") == "1", "set PUWSC_BROWSER_TESTS=1")
class IeOnChromiumTests(unittest.TestCase):
    def setUp(self):
        handler = functools.partial(QuietHandler, directory=str(PAGES))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.profile = tempfile.TemporaryDirectory()
        self.env = {k: os.environ.get(k) for k in ("PUWSC_BROWSER_PROFILE", "PUWSC_HEADLESS")}
        os.environ["PUWSC_BROWSER_PROFILE"] = self.profile.name
        os.environ.setdefault("PUWSC_HEADLESS", "1")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.profile.cleanup()

    def test_classic_ie_script(self):
        url = f"http://127.0.0.1:{self.server.server_address[1]}/index.html"
        out = []
        source = f'URL = "{url}"\n' + SCRIPT
        rt = Interpreter(parse(source), Host(), log=out.append, browser=os.environ.get("PUWSC_BROWSER"))
        self.assertEqual(rt.run(), 0)
        self.assertEqual(out, [
            "IE互換テスト",
            "検索語,青,True,True",
            "DOM",
            "検索語",
            "7",
            "次へ",
            "注文フォーム",
            "1",
            "フレーム内",
            "q=検索語&color=b&agree=1&size=M&note=DOM",
            "True",
            "IE互換テスト",
            "False",
            "page2",
        ])


if __name__ == "__main__":
    unittest.main()
