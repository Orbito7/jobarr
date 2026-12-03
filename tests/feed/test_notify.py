import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobarr.feed import notify

ROW = {"ats": "greenhouse", "company": "acme", "job_id": "1", "title": "T", "url": "u",
       "company_name": "Acme", "location": "X", "first_seen": "now"}


@pytest.fixture
def hook(monkeypatch):
    monkeypatch.setattr(notify.time, "sleep", lambda _s: None)
    monkeypatch.delenv("FEED_WEBHOOK", raising=False)
    codes = {"code": 204}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(codes["code"])
            self.send_header("Content-Length", "0")
            self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield codes, f"http://127.0.0.1:{httpd.server_address[1]}/hook"
    httpd.shutdown()
    httpd.server_close()


def test_a_204_webhook_marks_the_row_sent(hook):
    _codes, url = hook
    assert notify.notify(url, [ROW]) == [("greenhouse", "acme", "1")]


def test_a_4xx_or_5xx_leaves_the_row_unsent(hook):
    codes, url = hook
    for code in (429, 500):
        codes["code"] = code
        assert notify.notify(url, [ROW]) == []
