"""Send a prompt to llama-server and return what the model wrote.

llama-server is a separate program that loads a GGUF onto the GPU and listens for HTTP
requests. Whichever GGUF it was started with is "the model". It tokenizes the prompt itself,
so you send a plain string.

Tests: tests/test_model.py (a fake server, no GPU).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import requests

DEFAULT_URL = "http://127.0.0.1:8080"


@dataclass(frozen=True)
class Completion:
    """What the model wrote, plus llama-server's own count of how it went."""
    text: str
    tokens: int          # tokens the model generated
    tok_per_sec: float   # generation speed (prompt reading not included)


def call_model(prompt: str, max_tokens: int = 256, stop: list[str] | None = None,
               url: str = DEFAULT_URL, timeout: float = 120.0,
               on_text: Callable[[str], None] | None = None) -> Completion:
    """POST to {url}/completion and return what the model generated.

    Request body (JSON):
        prompt       the prompt string (from build())
        n_predict    max_tokens
        temperature  0 (always pick the most likely token, so runs repeat exactly)
        stop         the stop list, or [] when stop is None
        stream       true only when on_text is given

    Returns the response's "content" field, with the token count and speed from its
    "timings" field (predicted_n, predicted_per_second). Raises requests.HTTPError on an
    error status. timeout is in seconds, so a hung server doesn't block the caller forever.

    on_text, if given, is called with the text so far each time the model writes more. The
    server then streams: it answers as a series of lines "data: {json}", one per token, each
    with that token's "content", and a last one with "stop": true and the "timings".
    """
    model_prompt = {
        "prompt" : prompt,
        "n_predict" : max_tokens,
        "temperature" : 0, # deterministic responses
        "stop" : stop or []
    }

    if on_text is None:
        r= requests.post(url = f"{url}/completion", json= model_prompt, timeout= timeout)
        r.raise_for_status()
        body = r.json()
        return _completion(body["content"], body.get("timings", {}))

    model_prompt["stream"] = True
    text, timings = "", {}
    with requests.post(f"{url}/completion", json=model_prompt, timeout=timeout, stream=True) as r:
        r.raise_for_status()
        for line in r.iter_lines():          # bytes; blank lines separate the events
            if not line.startswith(b"data: "):
                continue
            chunk = json.loads(line[len(b"data: "):])
            if chunk.get("content"):
                text += chunk["content"]
                on_text(text)
            if chunk.get("stop"):
                timings = chunk.get("timings", {})
                break
    return _completion(text, timings)


def _completion(text: str, timings: dict) -> Completion:
    return Completion(text=text, tokens=timings.get("predicted_n", 0),
                      tok_per_sec=timings.get("predicted_per_second", 0.0))


def count_tokens(text: str, url: str = DEFAULT_URL, timeout: float = 30.0) -> int:
    """How many tokens text is for the loaded model, asked of the server's own tokenizer.

    POST {url}/tokenize with {"content": text}; the answer is {"tokens": [ids...]}.
    Exact for whichever model the server loaded, so no tokenizer is needed on this side.
    """
    r = requests.post(f"{url}/tokenize", json={"content": text}, timeout=timeout)
    r.raise_for_status()
    return len(r.json()["tokens"])
