"""explain() against a fake llama-server (tests/fake_server.py), so no GPU."""
import pytest

from fake_server import FakeServer
from text2sql.config import load_model_config
from text2sql.explain import MAX_ANSWER_TOKENS, PromptTooLong, explain

QWEN = load_model_config("qwen2.5-coder-3b-sql")
SCHEMA = "CREATE TABLE customers (\n  id integer PRIMARY KEY,\n  country text\n);"


@pytest.fixture
def server():
    s = FakeServer(reply="  Returns the names of customers in DE.  ")
    yield s
    s.close()


def run(server, sql="SELECT name FROM customers WHERE country = 'DE'"):
    return explain(sql, SCHEMA, "app/reports.py", "sqlite", QWEN, url=server.url)


def test_returns_the_stripped_sentence(server):
    out = run(server)
    assert out.text == "Returns the names of customers in DE."
    assert (out.tokens, out.tok_per_sec) == (7, 50.0)   # passed through from llama-server


def test_counts_tokens_then_completes(server):
    run(server)
    assert [path for path, _ in server.requests] == ["/tokenize", "/completion"]


def test_prompt_shape(server):
    run(server)
    _, body = server.requests[1]
    assert body["prompt"].startswith("<|repo_name|>app/reports.py\n")
    assert body["prompt"].endswith(
        "<|file_sep|>app/reports.py\n<|fim_prefix|>-- <|fim_suffix|>\n"
        "SELECT name FROM customers WHERE country = 'DE';\n<|fim_middle|>")


def test_generation_settings(server):
    run(server)
    _, body = server.requests[1]
    assert body["n_predict"] == MAX_ANSWER_TOKENS
    assert body["stop"] == ["\n", "<|file_sep|>"]


@pytest.mark.parametrize("sql", ["SELECT 1;", "  SELECT 1 ;\n", "SELECT 1"])
def test_one_semicolon_at_the_end(server, sql):
    run(server, sql)
    _, body = server.requests[1]
    assert "\nSELECT 1;\n<|fim_middle|>" in body["prompt"]


def test_too_long_raises_before_generating():
    s = FakeServer(n_tokens=QWEN.context - MAX_ANSWER_TOKENS + 1)
    try:
        with pytest.raises(PromptTooLong):
            run(s)
        assert [path for path, _ in s.requests] == ["/tokenize"]
    finally:
        s.close()


def test_exactly_at_the_limit_is_fine():
    s = FakeServer(reply="ok", n_tokens=QWEN.context - MAX_ANSWER_TOKENS)
    try:
        assert run(s).text == "ok"
    finally:
        s.close()
