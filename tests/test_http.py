"""jobarr.http against a local server on 127.0.0.1. No outside network."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobarr import http


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if self.path == "/ok.json":
            self._send(200, b'{"a": 1}')
        elif self.path == "/text":
            self._send(200, "héllo".encode(), "text/plain; charset=utf-8")
        elif self.path == "/429":
            self._send(429, b"slow down")
        elif self.path == "/slow":
            time.sleep(2)
            self._send(200, b"{}")
        elif self.path == "/ua":
            self._send(200, json.dumps({"ua": self.headers.get("User-Agent")}).encode())
        elif self.path == "/bad.json":
            self._send(200, b"<html>")
        elif self.path == "/204":
            self._send(204)
        else:
            self._send(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        if self.path == "/204":
            self._send(204)
        elif self.path == "/429":
            self._send(429, b"no")
        elif self.path == "/echo":
            self._send(200, json.dumps({"body": json.loads(body),
                                        "ctype": self.headers.get("Content-Type"),
                                        "ref": self.headers.get("Referer")}).encode())
        else:
            self._send(404)


class _Server:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}{path}"


@pytest.fixture
def server():
    s = _Server()
    yield s
    s.httpd.shutdown()
    s.httpd.server_close()


def test_get_json_ok(server):
    assert http.get_json(server.url("/ok.json")) == {"a": 1}


def test_get_text_decodes(server):
    assert http.get_text(server.url("/text")) == "héllo"


def test_non_200_keeps_the_poll_wording(server):
    with pytest.raises(RuntimeError, match=r"^HTTP 429 fetching workday/td$"):
        http.get_json(server.url("/429"), context="workday/td")


def test_http_error_has_status(server):
    with pytest.raises(http.HttpError) as e:
        http.get_json(server.url("/429"))
    assert e.value.status == 429 and isinstance(e.value, RuntimeError)


def test_204_is_not_ok_for_get(server):
    with pytest.raises(http.HttpError) as e:
        http.get_text(server.url("/204"))
    assert e.value.status == 204


def test_post_json_sends_json_and_reads_json(server):
    out = http.post_json(server.url("/echo"), {"x": [1, 2]}, headers={"Referer": "r"})
    assert out == {"body": {"x": [1, 2]}, "ctype": "application/json", "ref": "r"}


def test_post_json_204_returns_none(server):
    assert http.post_json(server.url("/204"), {}) is None


def test_post_json_non_2xx_raises(server):
    with pytest.raises(http.HttpError) as e:
        http.post_json(server.url("/429"), {}, context="hook")
    assert e.value.status == 429 and str(e.value) == "HTTP 429 fetching hook"


def test_timeout_is_a_runtimeerror(server):
    with pytest.raises(RuntimeError, match="/slow"):
        http.get_text(server.url("/slow"), timeout=0.5)


def test_connection_refused_is_a_runtimeerror(server):
    url = server.url("/ok.json")
    server.httpd.shutdown()
    server.httpd.server_close()
    with pytest.raises(RuntimeError, match="^lbl: "):
        http.get_json(url, context="lbl")


def test_bad_json_is_a_runtimeerror(server):
    with pytest.raises(RuntimeError, match="not JSON"):
        http.get_json(server.url("/bad.json"), context="lbl")


def test_user_agent_names_jobarr(server):
    ua = http.get_json(server.url("/ua"))["ua"]
    assert ua.endswith("jobarr/0.2") and ua == http.USER_AGENT
