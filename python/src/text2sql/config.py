"""Per-model settings: which marker strings a model's prompts use, how long a prompt can be, and
where to get the model.

The two shipped models are in models.json next to this file. A user adds their own with a JSON
file shaped the same way; its models come on top of the shipped ones. For a shipped model it only
needs the fields that differ, such as where the file is on this computer:

    {"cecil-400m-sql": {"path": "C:/models/Cecil-400M-SQL-BF16.gguf"}}

"path" is a GGUF file (absolute, or relative to the JSON file). "hf" is a Hugging Face name, which
llama-server downloads by itself. If there's a path, hf isn't used.

The extension gets its list of models by running this file, which prints the names as JSON:

    python -m text2sql.config --models-file my_models.json

The markers differ because the 400M's tokenizer has no FIM tokens, so it was trained with
existing tokens standing in for them (see devlog.md, "400M markers").
"""
from __future__ import annotations

import argparse
import json
import sys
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
    path: str = ""
    hf: str = ""


def load_models(path: str | Path = SHIPPED) -> dict[str, ModelConfig]:
    """{name: config} for the shipped models, plus the ones in the JSON file at path. If a shipped
    model is in that file too, the fields there replace the shipped ones.

    Raises ValueError, saying what's wrong, if the file can't be read or isn't shaped right.
    """
    merged: dict[str, dict] = {}
    for file in dict.fromkeys([SHIPPED, Path(path)]):   # once, if path is the shipped file
        try:
            entries = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"can't read the models file {file}: {e}") from e
        if not isinstance(entries, dict):
            raise ValueError(f"{file} should be a JSON object of models, keyed by name")
        for name, e in entries.items():
            if not isinstance(e, dict):
                raise ValueError(f"model {name!r} in {file} should be a JSON object")
            if e.get("path"):
                e["path"] = str((file.parent / e["path"]).resolve())   # an absolute path stays as it is
            merged[name] = {**merged.get(name, {}), **e}

    models = {}
    for name, e in merged.items():
        try:
            models[name] = ModelConfig(name=name, context=e["context"], tokens=Tokens(**e["tokens"]),
                                       path=e.get("path", ""), hf=e.get("hf", ""))
        except (KeyError, TypeError) as error:
            raise ValueError(f"model {name!r} in {path} needs a \"context\" and five \"tokens\", "
                             f"like the ones in {SHIPPED}: {error}") from error
    return models


def load_model_config(name: str, path: str | Path = SHIPPED) -> ModelConfig:
    """Return the model called name: a shipped one, or one from the JSON file at path.

    Raises KeyError, listing the names that do exist, if there's no such model.
    """
    models = load_models(path)
    if name not in models:
        raise KeyError(f"no model {name!r}; found {sorted(models)}")
    return models[name]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m text2sql.config", description="print the model names as JSON")
    ap.add_argument("--models-file", default=str(SHIPPED), help="JSON of your own models")
    a = ap.parse_args(argv)
    try:
        print(json.dumps(list(load_models(a.models_file))))
    except ValueError as e:
        sys.exit(str(e))   # to stderr; the extension shows it


if __name__ == "__main__":
    main()
