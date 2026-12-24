"""ask(), against a fake llama-server (fake_server.py), so no GPU."""
import pytest

import fake_server
from fake_server import FakeServer
from text2sql.ask import MAX_ANSWER_TOKENS, ask, example_questions
from text2sql.config import load_model_config
from text2sql.select_tables import PromptTooLong, read_tables

QWEN = load_model_config("qwen2.5-coder-3b-sql")
SCHEMA = "CREATE TABLE customers (\n  name text,\n  country text\n);"
GOOD = "SELECT c.name\nFROM customers c\nWHERE c.country = 'US';"


@pytest.fixture
def server():
    s = FakeServer(reply=GOOD)
    yield s
    s.close()


def answer(server, question="US customers", ddl=SCHEMA, **more):
    return ask(question, ddl, "sqlite", QWEN, server.url, read_tables(ddl), **more)


def test_returns_the_query_and_stats(server):
    a = answer(server)
    assert (a.sql, a.problem, a.tokens, a.tok_per_sec) == (GOOD, "", 7, 50.0)


def test_prompt_and_settings(server):
    answer(server, "  US customers\n by name ")
    path, body = server.requests[-1]
    assert path == "/completion"
    assert body["prompt"] == (
        f"<|repo_name|>app\n<|file_sep|>schema.sql\n-- dialect: sqlite\n{SCHEMA}\n"
        "<|file_sep|>query.sql\n<|fim_prefix|>-- US customers by name\n<|fim_suffix|><|fim_middle|>")
    assert body["n_predict"] == MAX_ANSWER_TOKENS
    assert body["stop"] == ["<|file_sep|>"]


def test_empty_question_never_calls_the_model(server):
    with pytest.raises(ValueError, match="empty"):
        answer(server, " \n ")
    assert server.requests == []


@pytest.mark.parametrize("reply, sql", [
    ("SELECT name FROM customers", "SELECT name\nFROM customers;"),
    (GOOD + "\n\nSELECT 2;", GOOD),
    ("SELECT name || '; ' FROM customers;", "SELECT name || '; '\nFROM customers;"),
])
def test_keeps_one_whole_statement(server, reply, sql):
    server.reply = reply
    a = answer(server)
    assert (a.sql, a.problem) == (sql, "")


@pytest.mark.parametrize("reply, problem", [
    ("", "didn't write a query"),
    ("SELECT name FROM customers WHERE (;", "valid SQL"),
    ("SELECT name FROM custmers;", "Not in your schema: custmers."),
    ("SELECT c.nme FROM customers c;", "Not in your schema: nme."),
    ("WITH us AS (SELECT name FROM customers) SELECT name, COUNT(*) AS n FROM us GROUP BY name;", ""),
])
def test_problems(server, reply, problem):
    server.reply = reply
    a = answer(server)
    assert problem in a.problem and bool(problem) == bool(a.problem)


@pytest.mark.parametrize("reply, cut_off", [("SELECT name FROM customers", True), (GOOD + " SELECT", False)])
def test_running_out_of_tokens(server, monkeypatch, reply, cut_off):
    monkeypatch.setitem(fake_server.TIMINGS, "predicted_n", MAX_ANSWER_TOKENS)
    server.reply = reply
    a = answer(server)
    assert (a.cut_off, "too long" in a.problem) == (cut_off, cut_off)


# --- a schema that doesn't fit ---------------------------------------------------------------

BIG = "\n".join(f"CREATE TABLE t{i} (\n  a{i} text\n);" for i in range(300)) + "\n" + SCHEMA


class FakeEmbedder:
    """Says the customers table is closest to every question."""

    def similarities(self, question, texts):
        return [1.0 if "customers" in text else 0.0 for text in texts]


@pytest.mark.parametrize("question, embedder", [
    ("customers in the US", None), ("who buys from us", FakeEmbedder()),
])
def test_big_schema_keeps_the_table_the_question_needs(question, embedder):
    s = FakeServer(reply=GOOD, n_tokens=lambda text: len(text) // 3)
    try:
        assert answer(s, question, BIG, embedder=embedder).problem == ""
        prompt = s.requests[-1][1]["prompt"]
        assert "CREATE TABLE customers" in prompt
        assert len(prompt) // 3 <= QWEN.context - MAX_ANSWER_TOKENS
    finally:
        s.close()


def test_too_long():
    s = FakeServer(n_tokens=QWEN.context)
    try:
        with pytest.raises(PromptTooLong):
            answer(s)
    finally:
        s.close()


def test_the_query_so_far(server):
    seen = []
    a = answer(server, on_sql=seen.append)
    assert a.sql == GOOD and a.tokens == 7
    assert seen[-1] == GOOD.removesuffix(";") and "SELECT c.name\nFROM customers" in seen
    assert not any(";" in sql for sql in seen)


def test_example_questions():
    shop = SCHEMA + "\nCREATE TABLE orders (id int, customer_id int REFERENCES customers(id), created_at date);"
    assert example_questions(read_tables(shop)) == ["how many customers", "orders per customer", "latest 5 orders"]
    assert example_questions(read_tables("CREATE TABLE tv_show (id int);")) == ["how many tv shows"]
    movies = "CREATE TABLE movies (id int);\nCREATE TABLE ratings (movie_id int REFERENCES movies(id));"
    assert example_questions(read_tables(movies))[1] == "ratings per movie"
    assert example_questions(()) == []
