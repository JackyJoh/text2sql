"""Starting and stopping llama-server (serve.py), with fake_llama.py in its place."""
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from text2sql.config import ModelConfig, load_model_config
from text2sql.serve import is_healthy, llama_command, main

FAKE = str(Path(__file__).with_name("fake_llama.py"))
TOKENS = load_model_config("cecil-400m-sql").tokens


def model(**where):
    return ModelConfig(name="mine", context=2048, tokens=TOKENS, **where)


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(port, *extra, path="C:/models/mine.gguf"):
    """serve.run() in its own process, as the extension runs it, but with the fake program."""
    code = ("import sys; from text2sql.serve import run; from text2sql.config import load_model_config; "
            "from dataclasses import replace; "
            f"sys.exit(run({[sys.executable, FAKE, str(port), *extra]!r}, "
            f"replace(load_model_config('cecil-400m-sql'), path={path!r}), 'http://127.0.0.1:{port}'))")
    return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


# --- the command line ------------------------------------------------------------------------

def test_command_with_a_file(tmp_path):
    file = tmp_path / "mine.gguf"
    file.touch()
    assert llama_command("llama-server", model(path=str(file), hf="a/b"), "http://127.0.0.1:8080") == \
        ["llama-server", "-m", str(file), "-ngl", "99", "-c", "2048", "--host", "127.0.0.1", "--port", "8080"]


def test_command_with_a_download():
    assert llama_command("x", model(hf="a/b:Q8_0"), "http://localhost:9000")[1:3] == ["-hf", "a/b:Q8_0"]


@pytest.mark.parametrize("where, url, message", [
    ({"path": "C:/nope.gguf"}, "http://127.0.0.1:8080", "doesn't exist"),
    ({}, "http://127.0.0.1:8080", "needs a"),
    ({"hf": "a/b"}, "http://example.com:8080", "isn't on this computer"),
])
def test_command_problems(where, url, message):
    with pytest.raises(ValueError, match=message):
        llama_command("x", model(**where), url)


def test_problems_reach_the_extension(capsys):
    assert main(["--llama-server", "x", "--model", "nope"]) == 1
    said = json.loads(capsys.readouterr().out)
    assert said["state"] == "failed" and "nope" in said["message"]


# --- running it ------------------------------------------------------------------------------

def test_starts_and_stops_with_stdin(port):
    p = start(port)
    assert json.loads(p.stdout.readline()) == {"state": "starting", "download": False}
    assert json.loads(p.stdout.readline()) == {"state": "ready"}
    out, err = p.communicate(timeout=20)   # closes stdin
    assert (p.returncode, out) == (0, "")
    assert "fake llama output" in err
    assert is_healthy(f"http://127.0.0.1:{port}") is None   # it's really gone


def test_leaves_a_running_one_alone(port):
    theirs = subprocess.Popen([sys.executable, FAKE, str(port)], stdout=subprocess.PIPE)
    try:
        theirs.stdout.readline()
        for _ in range(100):
            if is_healthy(f"http://127.0.0.1:{port}") is not None:
                break
        out, _ = start(port).communicate(timeout=20)
        assert json.loads(out) == {"state": "in_use", "model": "theirs.gguf", "matches": False}
        assert theirs.poll() is None
    finally:
        theirs.kill()
        theirs.wait()


def test_crash_is_reported(port):
    p = start(port, "crash")
    lines = [json.loads(p.stdout.readline()) for _ in range(2)]
    p.communicate(timeout=20)
    assert lines[1] == {"state": "failed", "message": "llama-server stopped by itself (exit code 3)"}


def test_the_file_setup_downloaded(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr("text2sql.serve.run", lambda command, config, url: started.append(command) or 0)
    ours, theirs = tmp_path / "ours.gguf", tmp_path / "theirs.gguf"
    ours.touch(), theirs.touch()
    args = ["--llama-server", "x", "--model", "cecil-400m-sql", "--model-file", str(ours)]
    assert main(args) == 0 and started[-1][1:3] == ["-m", str(ours)]
    mine = tmp_path / "models.json"   # a path in the user's models file wins
    mine.write_text(json.dumps({"cecil-400m-sql": {"path": str(theirs)}}))
    assert main([*args, "--models-file", str(mine)]) == 0 and started[-1][1:3] == ["-m", str(theirs)]
