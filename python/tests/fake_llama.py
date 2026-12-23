"""Stands in for the llama-server program in test_serve.py: python fake_llama.py PORT [crash].
/health says "loading" (503) twice, then 200, like the real one. No model is involved."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

asked = 0


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        global asked
        asked += 1
        status, body = (200 if asked > 2 else 503), {}
        if self.path == "/props":
            status, body = 200, {"model_path": "..\\models\\theirs.gguf"}
        out = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if "crash" in sys.argv:
        sys.exit(3)
    print("fake llama output", flush=True)
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
