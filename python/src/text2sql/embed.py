"""Match a question to tables by meaning, with a small embedding model that runs on the CPU.

An embedding model turns text into a list of numbers (a vector), and texts that mean similar
things get similar vectors. So "revenue" can find a table with a "total" column, which word
matching can't.

    Embedder().similarities("revenue by month", ["orders: id, total", "logins: id, ip"])
        ->  one score per text, higher = closer

The model is snowflake-arctic-embed-s (Apache 2.0). Its files (about 34 MB) are downloaded from
Hugging Face the first time they're needed, then kept in the user's cache folder. The download is
the only network use: the schema and the question stay on this machine.

If anything goes wrong (no network, a package isn't installed), similarities() logs it and
returns None, and the caller uses word matching alone. That's also why onnxruntime, tokenizers,
and numpy are imported inside functions: the rest of the package works without them.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import tempfile
import threading
from pathlib import Path

import requests

log = logging.getLogger(__name__)

REPO = "Snowflake/snowflake-arctic-embed-s"
REVISION = "e596f507467533e48a2e17c007f0e1dacc837b33"   # a fixed commit, so the files can't change
MODEL_FILE = "onnx/model_int8.onnx"
MODEL_SHA256 = "f93ff225320628d2e88baf2a395cae791b0e3b27edf5c70bf7b312a4d3260c14"
# No hash for this one: we don't have a known-good value, so it relies on the fixed REVISION.
TOKENIZER_FILE = "tokenizer.json"

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "   # from the model card
MAX_TOKENS = 512   # the model's input limit; longer text is cut off

DOWNLOAD_TIMEOUT = 30.0    # my pick: seconds without any data before giving up, not for the whole file
CHUNK_BYTES = 1024 * 1024  # my pick: write the download to disk 1 MB at a time


class Embedder:
    """Loads the model when first used, and remembers the vector of every table text. Safe to use
    from several threads: one works while the others wait."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.model: Model | None = None
        self.failed = False
        self.vectors: dict[str, list[float]] = {}   # table text -> its vector

    def similarities(self, question: str, texts: list[str]) -> list[float] | None:
        """How close each text is to the question, from -1 to 1. None if the model can't be used."""
        with self.lock:
            if self.failed:
                return None   # don't make every question wait for another failed download
            try:
                if self.model is None:
                    self.model = load_model()
                for text in texts:
                    if text not in self.vectors:
                        self.vectors[text] = self.model.embed(text)
                wanted = self.model.embed(QUERY_PREFIX + question)   # only questions get the prefix
            except Exception:   # whatever went wrong, word matching still works
                log.warning("embedding model unavailable; using word matching until restart", exc_info=True)
                self.failed = True
                return None
            return [dot(wanted, self.vectors[text]) for text in texts]


class Model:
    """The tokenizer and the network: text in, vector out."""

    def __init__(self, tokenizer, session) -> None:
        self.tokenizer = tokenizer   # tokenizers.Tokenizer
        self.session = session       # onnxruntime.InferenceSession
        # UNTESTED against the real file. We ask it for its input and output names instead of
        # assuming them, and take the output shaped (texts, tokens, numbers): a vector per token.
        self.input_names = [i.name for i in session.get_inputs()]
        per_token = [o.name for o in session.get_outputs() if len(o.shape) == 3]
        if not per_token:
            raise ValueError("the embedding model has no output with one vector per token")
        self.output_name = per_token[0]

    def embed(self, text: str) -> list[float]:
        import numpy

        encoded = self.tokenizer.encode(text)
        # The inputs a BERT model can have, under their usual names.
        values = {"input_ids": encoded.ids, "attention_mask": encoded.attention_mask,
                  "token_type_ids": encoded.type_ids}
        inputs = {name: numpy.array([values[name]], dtype=numpy.int64) for name in self.input_names}
        [output] = self.session.run([self.output_name], inputs)
        # The first token is [CLS], whose vector stands for the whole text in this model.
        return normalize([float(x) for x in output[0][0]])


def load_model() -> Model:
    """Download the files if needed, then load them."""
    # First, so a missing package is noticed before downloading 34 MB.
    import numpy  # noqa: F401  (used in Model.embed)
    import onnxruntime
    from tokenizers import Tokenizer

    folder = cache_folder()
    model_path = download(MODEL_FILE, folder, MODEL_SHA256)
    tokenizer_path = download(TOKENIZER_FILE, folder)

    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_truncation(max_length=MAX_TOKENS)
    tokenizer.no_padding()   # we embed one text at a time, so there's nothing to pad to
    session = onnxruntime.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    return Model(tokenizer, session)


def cache_folder() -> Path:
    """Where the files are kept. The revision is in the path, so a new one downloads again."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "text2sql" / "snowflake-arctic-embed-s" / REVISION


def download(file: str, folder: Path, sha256: str | None = None) -> Path:
    """Get one file of the model repo into folder, unless it's already there. Returns its path.

    The data goes to a temporary file that's renamed at the end, so a file with the real name is
    always complete. Raises ValueError if the hash is wrong, requests errors if the network fails.
    """
    path = folder / Path(file).name
    if path.exists():
        return path

    folder.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{file}"
    log.info("downloading %s", url)
    # A new name each time, so two servers downloading at once don't write to the same file.
    handle, temp_name = tempfile.mkstemp(dir=folder, suffix=".part")
    temp = Path(temp_name)
    try:
        digest = hashlib.sha256()
        with os.fdopen(handle, "wb") as out, \
                requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as r:
            r.raise_for_status()
            for chunk in r.iter_content(CHUNK_BYTES):
                out.write(chunk)
                digest.update(chunk)
        if sha256 is not None and digest.hexdigest() != sha256:
            raise ValueError(f"{file} has the wrong hash: expected {sha256}, got {digest.hexdigest()}")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)   # already gone if the rename worked
    return path


def normalize(vector: list[float]) -> list[float]:
    """Scale to length 1, so a dot product is the cosine similarity."""
    length = math.sqrt(dot(vector, vector))
    return [x / length for x in vector]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
