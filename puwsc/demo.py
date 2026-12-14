from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

PAGE = """<!doctype html><html lang=ja><meta charset=utf-8><title>puwsc 検証用</title>
<h1>puwsc 検証用フォーム</h1>
<label>名前 <input id="name"></label>
<label for="color">色</label> <select id="color"><option>赤</option><option>青</option></select>
<label><input type="radio" name="mode">テスト</label>
<button type="button" id="apply">反映</button>
<button type="button" class="ambiguous">同名</button><button type="button" class="ambiguous">同名</button>
<p id="done" role="status"></p>
<script>
document.querySelector('#apply').onclick = () => {
  document.querySelector('#done').textContent = '完了: ' +
   document.querySelector('#name').value + ' ' +
   document.querySelector('#color').value + ' ' +
   (document.querySelector('input[type=radio]').checked ? 'テスト' : '未選択');
};
</script></html>"""

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        payload = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass

def serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/"

def plan(url, channel="edge"):
    return {
        "version": 1, "name": "ブラウザのお試し", "vars": {"your_name": "テスト"},
        "steps": [
            {"op": "browser.open", "channel": channel},
            {"op": "web.goto", "url": url},
            {"op": "web.fill", "target": {"label": "名前"}, "value": "\u0024{your_name}"},
            {"op": "web.select", "target": {"label": "色"}, "value": "青"},
            {"op": "web.check", "target": {"role": "radio", "name": "テスト"}},
            {"op": "web.click", "target": {"role": "button", "name": "反映"}},
            {"op": "web.wait", "target": {"text": "完了: テスト 青 テスト"}},
        ],
    }
