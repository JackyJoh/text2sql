"""Send a prompt to llama-server and return what the model wrote.

llama-server is a separate program that loads a GGUF onto the GPU and listens for HTTP
requests. Whichever GGUF it was started with is "the model". It tokenizes the prompt itself,
so you send a plain string.

Tests: tests/test_model.py (a fake server, no GPU).
"""
from __future__ import annotations

import requests

DEFAULT_URL = "http://127.0.0.1:8080"


def call_model(prompt: str, max_tokens: int = 256, stop: list[str] | None = None,
               url: str = DEFAULT_URL, timeout: float = 120.0) -> str:
    """POST to {url}/completion and return the generated text.

    Request body (JSON):
        prompt       the prompt string (from build())
        n_predict    max_tokens
        temperature  0 (always pick the most likely token, so runs repeat exactly)
        stop         the stop list, or [] when stop is None

    Returns the response's "content" field. Raises requests.HTTPError on an error status.
    timeout is in seconds, so a hung server doesn't block the caller forever.
    """
    model_prompt = {
        "prompt" : prompt,
        "n_predict" : max_tokens,
        "temperature" : 0, # deterministic responses
        "stop" : stop or []
    }


    r= requests.post(url = f"{url}/completion", json= model_prompt, timeout= timeout)
    r.raise_for_status()
    return r.json()["content"]


def count_tokens(text: str, url: str = DEFAULT_URL, timeout: float = 30.0) -> int:
    """How many tokens text is for the loaded model, asked of the server's own tokenizer.

    POST {url}/tokenize with {"content": text}; the answer is {"tokens": [ids...]}.
    Exact for whichever model the server loaded, so no tokenizer is needed on this side.
    """
    r = requests.post(f"{url}/tokenize", json={"content": text}, timeout=timeout)
    r.raise_for_status()
    return len(r.json()["tokens"])
