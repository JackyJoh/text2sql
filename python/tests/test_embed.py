"""The embedder. Nothing here downloads anything, except the last test, which is skipped unless
you ask for it (PowerShell, from python/):

    $env:TEXT2SQL_REAL_MODEL = "1"; python -m pytest tests/test_embed.py -q
"""
import hashlib
import os
from types import SimpleNamespace

import pytest
import requests

from text2sql import embed
from text2sql.embed import QUERY_PREFIX, Embedder, Model, cache_folder, download
from text2sql.select_tables import rank_tables, read_tables

DATA = b"pretend this is a model"
GOOD_HASH = hashlib.sha256(DATA).hexdigest()


class FakeResponse:
    """What requests.get returns. If broken, the connection drops after the first chunk."""

    def __init__(self, broken=False):
        self.broken = broken

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield DATA[:5]
        if self.broken:
            raise requests.ConnectionError("dropped")
        yield DATA[5:]


@pytest.fixture
def web(monkeypatch):
    """Stands in for Hugging Face: records the URLs asked for."""
    fake = SimpleNamespace(urls=[], broken=False)

    def get(url, stream, timeout):
        fake.urls.append(url)
        return FakeResponse(fake.broken)

    monkeypatch.setattr(embed.requests, "get", get)
    return fake


def test_download_once(web, tmp_path):
    folder = tmp_path / "new" / "folder"
    path = download("onnx/model.onnx", folder, GOOD_HASH)
    assert path == folder / "model.onnx"
    assert path.read_bytes() == DATA
    download("onnx/model.onnx", folder, GOOD_HASH)
    assert web.urls == [f"https://huggingface.co/{embed.REPO}/resolve/{embed.REVISION}/onnx/model.onnx"]


def test_wrong_hash_leaves_no_file(web, tmp_path):
    with pytest.raises(ValueError, match="wrong hash"):
        download("model.onnx", tmp_path, "0" * 64)
    assert list(tmp_path.iterdir()) == []


def test_half_a_download_leaves_no_file(web, tmp_path):
    web.broken = True
    with pytest.raises(requests.ConnectionError):
        download("model.onnx", tmp_path, GOOD_HASH)
    assert list(tmp_path.iterdir()) == []


def test_cache_folder_is_per_revision():
    assert cache_folder().name == embed.REVISION


class FakeModel:
    """Vector = (has "total" or "revenue", has anything else). Records what it was given."""

    def __init__(self):
        self.seen = []

    def embed(self, text):
        self.seen.append(text)
        return [1.0, 0.0] if "total" in text or "revenue" in text else [0.0, 1.0]


def test_tables_are_embedded_once_and_only_the_question_gets_the_prefix(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(embed, "load_model", lambda: model)
    e = Embedder()
    assert e.similarities("revenue", ["total", "ip"]) == [1.0, 0.0]
    assert e.similarities("revenue again", ["total", "ip"]) == [1.0, 0.0]
    assert model.seen == ["total", "ip", QUERY_PREFIX + "revenue", QUERY_PREFIX + "revenue again"]


@pytest.mark.parametrize("error", [requests.ConnectionError("offline"), ImportError("no onnxruntime"),
                                   ValueError("wrong hash")])
def test_failure_is_logged_once_and_falls_back_to_words(monkeypatch, caplog, error):
    def fail():
        raise error

    monkeypatch.setattr(embed, "load_model", fail)
    tables = read_tables("CREATE TABLE logins (ip text); CREATE TABLE orders (total int);")
    e = Embedder()
    for _ in range(2):
        assert rank_tables(tables, text="orders", embedder=e) == rank_tables(tables, text="orders")
    assert len(caplog.records) == 1


def test_model_reads_names_from_the_file_and_takes_the_first_token():
    """Model against a fake session. The real file's names and shapes are only checked below."""
    numpy = pytest.importorskip("numpy")

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

        def get_outputs(self):
            return [SimpleNamespace(name="pooled", shape=["batch", 2]),
                    SimpleNamespace(name="per_token", shape=["batch", "tokens", 2])]

        def run(self, outputs, inputs):
            assert outputs == ["per_token"]
            assert set(inputs) == {"input_ids", "attention_mask"}
            assert inputs["input_ids"].tolist() == [[101, 7, 102]]
            return [numpy.array([[[3.0, 4.0], [9.0, 9.0], [9.0, 9.0]]])]

    encoded = SimpleNamespace(ids=[101, 7, 102], attention_mask=[1, 1, 1], type_ids=[0, 0, 0])
    tokenizer = SimpleNamespace(encode=lambda text: encoded)
    assert Model(tokenizer, Session()).embed("hi") == pytest.approx([0.6, 0.8])   # length 1


@pytest.mark.skipif(os.environ.get("TEXT2SQL_REAL_MODEL") != "1",
                    reason="downloads 34 MB; set TEXT2SQL_REAL_MODEL=1 to run")
def test_real_model_links_revenue_to_orders():
    tables = read_tables("""CREATE TABLE logins (id int, ip text, browser text);
                            CREATE TABLE office_plants (id int, species text, watered_on text);
                            CREATE TABLE orders (id int, customer_id int, total numeric);""")
    e = Embedder()
    ranked = rank_tables(tables, text="revenue", embedder=e)
    assert not e.failed, "the model didn't load; see the log above"
    assert len(e.vectors[next(iter(e.vectors))]) == 384
    assert ranked[0].name == "orders"
