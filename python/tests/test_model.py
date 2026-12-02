"""Tests for model.py. A fake llama-server runs in a background thread: it records each request
and answers like the real one, so these tests need no GPU."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from text2sql.model import call_model


class FakeServer:
    """Answers POST /completion with {"content": reply}. Records path and JSON body."""

    def __init__(self, reply="SELECT 1;", status=200):
        self.reply, self.status, self.requests = reply, status, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                out = json.dumps({"content": fake.reply, "stop_type": "eos"}).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args):  # keep test output quiet
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)  # port 0: any free port
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    s = FakeServer()
    yield s
    s.close()


def test_returns_the_generated_text(server):
    assert call_model("-- top 5\n", url=server.url) == "SELECT 1;"


def test_posts_to_completion(server):
    call_model("x", url=server.url)
    path, _ = server.requests[0]
    assert path == "/completion"


def test_request_body(server):
    call_model("<|fim_prefix|>SELECT <|fim_suffix|><|fim_middle|>", max_tokens=64,
               stop=[";"], url=server.url)
    _, body = server.requests[0]
    assert body["prompt"] == "<|fim_prefix|>SELECT <|fim_suffix|><|fim_middle|>"
    assert body["n_predict"] == 64
    assert body["temperature"] == 0
    assert body["stop"] == [";"]


def test_defaults(server):
    call_model("x", url=server.url)
    _, body = server.requests[0]
    assert body["n_predict"] == 256
    assert body["stop"] == []


def test_server_error_raises():
    s = FakeServer(status=500)
    try:
        with pytest.raises(requests.HTTPError):
            call_model("x", url=s.url)
    finally:
        s.close()
