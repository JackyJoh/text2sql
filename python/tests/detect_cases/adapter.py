"""The ONLY module that imports the implementation.

If the import fails, every test that needs it FAILS with a clear message (it never skips).
"""
import time
from dataclasses import dataclass

import pytest

try:
    from text2sql.detect import find_sql as _impl
    _IMPORT_ERROR = None
except BaseException as exc:  # noqa: BLE001 - we want to report any import-time failure
    _impl = None
    _IMPORT_ERROR = exc


@dataclass(frozen=True)
class Found:
    sql: str
    start: tuple
    end: tuple


def _pos(value, what, idx):
    try:
        t = tuple(value)
    except TypeError:
        t = None
    ok = (t is not None and len(t) == 2
          and all(isinstance(v, int) and not isinstance(v, bool) for v in t))
    if not ok:
        pytest.fail(f"result[{idx}].{what} must be (line, character) of ints, got {value!r}", pytrace=False)
    return t


def find_sql_timed(text, language):
    """Call the implementation; return (list[Found], seconds spent inside the implementation)."""
    if _impl is None:
        pytest.fail(
            "CANNOT IMPORT the implementation: `from text2sql.detect import find_sql` failed with "
            f"{type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}",
            pytrace=False,
        )
    t0 = time.perf_counter()
    raw = _impl(text, language)
    secs = time.perf_counter() - t0
    if not isinstance(raw, list):
        pytest.fail(f"find_sql must return a list, got {type(raw).__name__}", pytrace=False)
    out = []
    for i, item in enumerate(raw):
        for attr in ("sql", "start", "end"):
            if not hasattr(item, attr):
                pytest.fail(f"result[{i}] has no attribute .{attr}: {item!r}", pytrace=False)
        if not isinstance(item.sql, str):
            pytest.fail(f"result[{i}].sql must be str, got {type(item.sql).__name__}", pytrace=False)
        out.append(Found(item.sql, _pos(item.start, "start", i), _pos(item.end, "end", i)))
    return out, secs


def find_sql(text, language):
    return find_sql_timed(text, language)[0]
