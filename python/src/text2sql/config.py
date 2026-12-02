"""Per-model settings: which marker strings a model's prompts use, and how long a prompt can be.

The two shipped models are in models.json next to this file. A user with their own model passes
the path to a JSON file shaped the same way (one entry, or several keyed by name).

The markers differ because the 400M's tokenizer has no FIM tokens, so it was trained with
existing tokens standing in for them (see devlog.md, "400M markers").
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

SHIPPED = Path(__file__).with_name("models.json")


@dataclass(frozen=True)
class Tokens:
    repo_name: str
    file_sep: str
    fim_prefix: str
    fim_suffix: str
    fim_middle: str


@dataclass(frozen=True)
class ModelConfig:
    name: str
    context: int    # most tokens a prompt plus its answer may use
    tokens: Tokens


def load_model_config(name: str, path: str | Path = SHIPPED) -> ModelConfig:
    """Return the entry called name from the JSON file at path (the shipped models by default).

    Raises KeyError, listing the names that do exist, if name isn't in the file.
    """
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    if name not in entries:
        raise KeyError(f"no model {name!r} in {path}; found {sorted(entries)}")
    e = entries[name]
    return ModelConfig(name=name, context=e["context"], tokens=Tokens(**e["tokens"]))
