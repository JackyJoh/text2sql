"""Tests for model.py, against a fake llama-server (tests/fake_server.py), so no GPU."""
import pytest
import requests

from fake_server import FakeServer
from text2sql.model import call_model, count_tokens


@pytest.fixture
def server():
    s = FakeServer()
    yield s
    s.close()


def test_returns_the_generated_text(server):
    out = call_model("-- top 5\n", url=server.url)
    assert out.text == "SELECT 1;"
    assert out.tokens == 7
    assert out.tok_per_sec == 50.0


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


def test_streaming_reports_text_so_far():
    s = FakeServer(reply="Returns the names.")
    try:
        seen = []
        out = call_model("x", url=s.url, on_text=seen.append)
        assert seen == ["Returns", "Returns the", "Returns the names."]
        assert (out.text, out.tokens, out.tok_per_sec) == ("Returns the names.", 7, 50.0)
        _, body = s.requests[0]
        assert body["stream"] is True
    finally:
        s.close()


def test_no_callback_means_no_streaming(server):
    call_model("x", url=server.url)
    _, body = server.requests[0]
    assert "stream" not in body


def test_count_tokens():
    s = FakeServer(n_tokens=42)
    try:
        assert count_tokens("SELECT 1;", url=s.url) == 42
        path, body = s.requests[0]
        assert path == "/tokenize"
        assert body["content"] == "SELECT 1;"
    finally:
        s.close()
