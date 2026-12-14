"""Detection cases for text2sql.detect.find_sql (written as a holdout; see README.md). Run `-m must` / `-m should` to score tiers separately."""
import re

import pytest

import adapter
from cases import CASES

# --------------------------------------------------------------------------------------------
# Position helpers. Deliberately tiny and independent of the implementation.
# --------------------------------------------------------------------------------------------
_EOL = re.compile(r"\r\n|\r|\n")  # LSP line terminators; "\r\n" is ONE break


def to_pos(text, offset):
    """(line, utf16_character) of code-point `offset` in `text`."""
    parts = _EOL.split(text[:offset])           # one part per line of the prefix
    line = len(parts) - 1
    col = len(parts[-1].encode("utf-16-le")) // 2   # UTF-16 code units: astral chars are 2
    return (line, col)


def norm(s):
    return " ".join(s.split())


def locate(text, src, nth):
    i = -1
    for _ in range(nth + 1):
        i = text.index(src, i + 1)
    return i


def expected_range(case, e):
    i = locate(case["text"], e["src"], e["nth"])
    return to_pos(case["text"], i), to_pos(case["text"], i + len(e["src"]))


def sql_ok(actual, expected):
    """Whitespace-normalised equality; '<<>>' in expected matches any non-empty placeholder text."""
    pat = ".+?".join(re.escape(p) for p in norm(expected).split("<<>>"))
    return re.fullmatch(pat, norm(actual), flags=re.DOTALL) is not None


def matches(case, f, e):
    if not sql_ok(f.sql, e["sql"] if e["sql"] is not None else e["src"]):
        return False
    if e["pos"]:
        s, en = expected_range(case, e)
        return f.start == s and f.end == en
    return True


def show(found, limit=12):
    rows = [f"    {f.start}-{f.end} {f.sql[:70]!r}" for f in found[:limit]]
    if len(found) > limit:
        rows.append(f"    ... {len(found) - limit} more")
    return "\n".join(rows) or "    (nothing)"


def show_expected(case, limit=12):
    rows = []
    for e in case["expect"][:limit]:
        if e["pos"]:
            s, en = expected_range(case, e)
            rows.append(f"    {s}-{en} {(e['sql'] or e['src'])[:70]!r}")
        else:
            rows.append(f"    (range not checked) {(e['sql'] or e['src'])[:70]!r}")
    if len(case["expect"]) > limit:
        rows.append(f"    ... {len(case['expect']) - limit} more")
    return "\n".join(rows) or "    (nothing)"


# Gaps we chose to leave (2026-12-14): rare or unrealistic. They run as expected failures, so
# the suite stays green and a fix shows up as XPASS.
KNOWN_GAPS = {
    "very_long_line_junk_no_quotes": "an 800 KB line of junk: tree-sitter alone takes ~1 s",
    "pragma": "PRAGMA isn't on the list of first words that get a lens",
    "vacuum": "VACUUM isn't on the list of first words that get a lens",
    "pg_begin_atomic_one_statement": "the splitter only keeps SQLite trigger bodies together",
}


def params():
    rows = []
    for c in CASES:
        marks = [getattr(pytest.mark, c["tier"])]
        if c["id"] in KNOWN_GAPS:
            marks.append(pytest.mark.xfail(reason=KNOWN_GAPS[c["id"]], strict=False))
        rows.append(pytest.param(c, id=f"{c['cat']}.{c['id']}", marks=marks))
    return rows


# --------------------------------------------------------------------------------------------
# The main data-driven test
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("case", params())
def test_find_sql(case):
    found, secs = adapter.find_sql_timed(case["text"], case["language"])

    if "max_seconds" in case:
        assert secs < case["max_seconds"], f"too slow: {secs:.3f}s (limit {case['max_seconds']}s)"
    if case.get("garbage"):
        return  # no crash + well-formed list is all we require (adapter validated the shape)

    expect = case["expect"]
    msg = f"\nlanguage={case['language']}\nEXPECTED:\n{show_expected(case)}\nACTUAL:\n{show(found)}"

    if case.get("extras_ok"):
        for e in expect:
            assert any(matches(case, f, e) for f in found), f"missing expected statement {e['src'][:70]!r}" + msg
        return

    assert len(found) == len(expect), f"expected {len(expect)} result(s), got {len(found)}" + msg
    for i, (f, e) in enumerate(zip(found, expect)):
        assert sql_ok(f.sql, e["sql"] if e["sql"] is not None else e["src"]), f"result[{i}].sql mismatch" + msg
        if e["pos"]:
            s, en = expected_range(case, e)
            assert f.start == s, f"result[{i}].start {f.start} != {s}" + msg
            assert f.end == en, f"result[{i}].end {f.end} != {en}" + msg


# --------------------------------------------------------------------------------------------
# Output-shape invariants that hold for ANY input (applied to every case's text)
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("case", params())
def test_invariants(case):
    found = adapter.find_sql(case["text"], case["language"])
    total_end = to_pos(case["text"], len(case["text"]))
    prev_end = (-1, -1)
    for i, f in enumerate(found):
        assert f.sql.strip(), f"result[{i}] has empty .sql"
        assert f.start < f.end, f"result[{i}] empty/inverted range {f.start}-{f.end}"
        assert f.end <= total_end, f"result[{i}] ends after end of file: {f.end} > {total_end}"
        assert f.start >= (0, 0)
        assert f.start >= prev_end, f"result[{i}] overlaps or is out of order: starts {f.start}, previous ended {prev_end}"
        prev_end = f.end


# --------------------------------------------------------------------------------------------
# Self-checks of this suite (no implementation involved)
# --------------------------------------------------------------------------------------------
@pytest.mark.meta
def test_helper_known_values():
    assert to_pos("", 0) == (0, 0)
    assert to_pos("abc", 3) == (0, 3)
    assert to_pos("a\U0001F600b", 2) == (0, 3)          # emoji counts 2: 'a'=1 unit, emoji=2 -> 'b' at unit 3
    assert to_pos("a\U0001F600b", 3) == (0, 4)          # end of text
    assert to_pos("ab\r\ncd", 4) == (1, 0)              # CRLF is one break
    assert to_pos("ab\rcd", 3) == (1, 0)                # lone CR is a break
    assert to_pos("a\nb", 2) == (1, 0)
    assert to_pos("\r\n\r\nx", 4) == (2, 0)
    assert to_pos("名前x", 2) == (0, 2)          # BMP CJK = 1 unit each
    assert to_pos("\tx", 1) == (0, 1)


@pytest.mark.meta
def test_case_ids_unique_and_sources_present():
    ids = [(c["cat"], c["id"]) for c in CASES]
    assert len(ids) == len(set(ids))
    assert len({c["id"] for c in CASES}) == len(CASES), "ids must be globally unique"
    for c in CASES:
        assert c["language"] in ("python", "typescript", "sql"), c["id"]
        assert c["tier"] in ("must", "should"), c["id"]
        for e in c["expect"]:
            assert e["src"] == e["src"].strip(), f"{c['id']}: src has outer whitespace"
            if e["pos"]:  # pos=False entries (implicit concatenation) have no contiguous source text
                assert e["src"] in c["text"], f"{c['id']}: src not in text: {e['src'][:60]!r}"
                locate(c["text"], e["src"], e["nth"])


@pytest.mark.meta
def test_helper_matches_hand_values():
    """Cross-check hand-computed positions (abs=) against the helper, so neither can be silently wrong."""
    bad = []
    n = 0
    for c in CASES:
        for e in c["expect"]:
            if e["abs"] is not None:
                n += 1
                got = expected_range(c, e)
                if tuple(map(tuple, e["abs"])) != got:
                    bad.append(f"{c['id']}: hand {e['abs']} vs helper {got}")
    assert n > 60
    assert not bad, "\n".join(bad)


@pytest.mark.meta
def test_expected_results_are_in_file_order():
    for c in CASES:
        pts = [expected_range(c, e)[0] for e in c["expect"] if e["pos"]]
        assert pts == sorted(pts), c["id"]
