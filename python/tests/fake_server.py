"""A fake llama-server for tests. It runs in a background thread, records each request, and
answers like the real one, so tests need no GPU or model file."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class FakeServer:
    """POST /completion answers {"content": reply}.
    POST /tokenize answers {"tokens": [...]}, a list n_tokens long.
    Records (path, JSON body) for every request in self.requests."""

    def __init__(self, reply="SELECT 1;", status=200, n_tokens=10):
        self.reply, self.status, self.n_tokens, self.requests = reply, status, n_tokens, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((self.path, body))
                if self.path == "/tokenize":
                    answer = {"tokens": list(range(fake.n_tokens))}
                else:
                    answer = {"content": fake.reply, "stop_type": "eos"}
                out = json.dumps(answer).encode()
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
