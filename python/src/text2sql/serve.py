"""Start llama-server with the chosen model, and stop it when the editor goes away.

The extension runs this in the background:

    python -m text2sql.serve --llama-server C:/llama/llama-server.exe --model cecil-400m-sql

It prints one JSON line on stdout whenever something changes:

    {"state": "starting", "download": true}    download: the first time, llama-server fetches the model
    {"state": "ready"}
    {"state": "in_use", "model": "x.gguf", "matches": false}   something else is on that port already
    {"state": "failed", "message": "..."}

llama-server's own output goes to stderr.

It stops when its stdin closes. That happens when the extension asks for it, and also when VS Code
crashes, so llama-server never stays behind holding GPU memory. A llama-server that someone else
started is left alone.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from text2sql.config import SHIPPED, ModelConfig, load_model_config
from text2sql.model import DEFAULT_URL

POLL_SECONDS = 0.25
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def report(state: str, **more: object) -> None:
    print(json.dumps({"state": state, **more}), flush=True)


def llama_command(exe: str, config: ModelConfig, url: str) -> list[str]:
    """The command line for llama-server. Raises ValueError if this model or address can't be started."""
    address = urlsplit(url)
    if address.hostname not in LOCAL_HOSTS:
        raise ValueError(f"{url} isn't on this computer, so llama-server can't be started there")
    if config.path:
        if not Path(config.path).is_file():
            raise ValueError(f"the file for {config.name} doesn't exist: {config.path}")
        source = ["-m", config.path]
    elif config.hf:
        source = ["-hf", config.hf]   # downloaded once, then kept in Hugging Face's cache folder
    else:
        raise ValueError(f"{config.name} needs a \"path\" or an \"hf\" in the models file")
    return [exe, *source, "-ngl", "99", "-c", str(config.context),   # 99: every layer on the GPU
            "--host", address.hostname, "--port", str(address.port or 80)]


def is_healthy(url: str) -> bool | None:
    """True: a server is up and its model is loaded. False: it's there but still loading.
    None: nothing is listening."""
    try:
        return requests.get(f"{url}/health", timeout=2).ok
    except requests.ConnectionError:   # also when connecting times out
        return None
    except requests.RequestException:
        return False


def loaded_model(url: str) -> str | None:
    """The file name of the model a running llama-server has, or None if it doesn't say."""
    try:
        path = requests.get(f"{url}/props", timeout=2).json()["model_path"]
        return path.replace("\\", "/").rsplit("/", 1)[-1]
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return None


def run(command: list[str], config: ModelConfig, url: str) -> int:
    """Start command and stay until it ends or stdin closes. Returns the exit code."""
    if is_healthy(url) is not None:
        found = loaded_model(url)
        wanted = Path(config.path).name if config.path else None
        report("in_use", model=found, matches=found == wanted if found and wanted else None)
        return 0

    report("starting", download=not config.path)
    try:
        llama = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sys.stderr)
    except OSError as e:
        report("failed", message=f"can't run {command[0]}: {e}")
        return 1

    stopping = threading.Event()

    def stop_when_stdin_closes() -> None:
        sys.stdin.buffer.read()
        stopping.set()
        llama.terminate()

    threading.Thread(target=stop_when_stdin_closes, daemon=True).start()

    while llama.poll() is None and not is_healthy(url):
        time.sleep(POLL_SECONDS)
    if llama.poll() is None:
        report("ready")
    code = llama.wait()
    if stopping.is_set():
        return 0
    report("failed", message=f"llama-server stopped by itself (exit code {code})")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m text2sql.serve", description="run llama-server for the editor")
    ap.add_argument("--llama-server", required=True, help="the llama-server program")
    ap.add_argument("--model", required=True, help="model config name")
    ap.add_argument("--models-file", default=str(SHIPPED), help="JSON of your own models")
    ap.add_argument("--model-file", default="", help="the GGUF file, if the models file doesn't give a path")
    ap.add_argument("--url", default=DEFAULT_URL, help="where it should listen")
    a = ap.parse_args(argv)
    url = a.url.rstrip("/")
    try:
        config = load_model_config(a.model, a.models_file)
        if a.model_file and not config.path:
            config = dataclasses.replace(config, path=a.model_file)
        command = llama_command(a.llama_server, config, url)
    except (ValueError, KeyError) as e:
        report("failed", message=str(e.args[0]))
        return 1
    return run(command, config, url)


if __name__ == "__main__":
    sys.exit(main())
