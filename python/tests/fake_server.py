"""A fake llama-server for tests. It runs in a background thread, records each request, and
answers like the real one, so tests need no GPU or model file."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


TIMINGS = {"predicted_n": 7, "predicted_per_second": 50.0}


class FakeServer:
    """POST /completion answers {"content": reply, "timings": 7 tokens at 50 tok/s}.
    With "stream": true it answers like the real server streams: one "data: {...}" line per
    word of reply, then a last one with "stop": true and the timings.
    POST /tokenize answers {"tokens": [...]}, a list n_tokens long. n_tokens can also be a
    function from the text to a number, for tests where longer text must count as more.
    Records (path, JSON body) for every request in self.requests."""

    def __init__(self, reply="SELECT 1;", status=200, n_tokens=10):
        self.reply, self.status, self.n_tokens, self.requests = reply, status, n_tokens, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                if self.path == "/completion" and body.get("stream"):
                    self.stream()
                    return
                if self.path == "/tokenize":
                    n = fake.n_tokens(body["content"]) if callable(fake.n_tokens) else fake.n_tokens
                    answer = {"tokens": list(range(n))}
                else:
                    answer = {"content": fake.reply, "stop_type": "eos", "timings": TIMINGS}
                out = json.dumps(answer).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def stream(self):
                words = fake.reply.split(" ")
                pieces = [w if i == 0 else " " + w for i, w in enumerate(words)]
                events = [{"content": p, "stop": False} for p in pieces]
                events.append({"content": "", "stop": True, "timings": TIMINGS})
                out = b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)
                self.send_response(fake.status)
                self.send_header("Content-Type", "text/event-stream")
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
