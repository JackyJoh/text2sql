"""Model configs: the shipped models load, the 400M gets its stand-in markers, and a user's own
JSON file works."""
import json

import pytest

from text2sql.build import build
from text2sql.config import load_model_config, load_models, main
from text2sql.inputs import PromptInput


def test_shipped_models_load():
    for name in ("qwen2.5-coder-3b-sql", "cecil-400m-sql"):
        assert load_model_config(name).context == 2048


def test_400m_prompt_uses_its_markers():
    t = load_model_config("cecil-400m-sql").tokens
    p = PromptInput(repo_name="shop", dialect="sqlite", schema_ddl="CREATE TABLE t (x int);",
                    current_path="query.sql", prefix="-- ", suffix="\nSELECT x FROM t;\n")
    assert build(p, t) == (
        "<repo_name>shop\n"
        "<file_sep>schema.sql\n-- dialect: sqlite\nCREATE TABLE t (x int);\n"
        "<file_sep>query.sql\n"
        "<issue_start>-- <issue_comment>\nSELECT x FROM t;\n<issue_closed>"
    )


def test_unknown_name_lists_known_ones():
    with pytest.raises(KeyError, match="cecil-400m-sql"):
        load_model_config("gpt-5")


def test_users_own_file(tmp_path):
    path = tmp_path / "mine.json"
    path.write_text(json.dumps({"my-model": {"context": 4096, "tokens": {
        "repo_name": "<R>", "file_sep": "<F>", "fim_prefix": "<P>", "fim_suffix": "<S>",
        "fim_middle": "<M>"}}}))
    cfg = load_model_config("my-model", path)
    assert cfg.context == 4096
    assert cfg.tokens.fim_middle == "<M>"
    assert list(load_models(path)) == ["qwen2.5-coder-3b-sql", "cecil-400m-sql", "my-model"]   # shipped ones stay


@pytest.mark.parametrize("text, message", [
    ("{oops", "can't read"),
    ("[]", "keyed by name"),
    ('{"mine": {"context": 2048}}', "'mine'.*tokens"),
    ('{"mine": {"context": 2048, "tokens": {"repo_name": "<R>"}}}', "'mine'.*file_sep"),
])
def test_bad_file_says_what_is_wrong(tmp_path, text, message):
    path = tmp_path / "mine.json"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        load_models(path)


def test_prints_the_names_for_the_extension(capsys, tmp_path):
    main([])
    assert json.loads(capsys.readouterr().out) == ["qwen2.5-coder-3b-sql", "cecil-400m-sql"]
    with pytest.raises(SystemExit, match="can't read"):
        main(["--models-file", str(tmp_path / "missing.json")])


def test_own_file_can_change_one_field_of_a_shipped_model(tmp_path):
    path = tmp_path / "mine.json"
    path.write_text('{"cecil-400m-sql": {"path": "models/cecil.gguf"}}')
    cfg = load_model_config("cecil-400m-sql", path)
    assert cfg.path == str(tmp_path / "models" / "cecil.gguf")   # relative to the JSON file
    assert cfg.tokens == load_model_config("cecil-400m-sql").tokens
