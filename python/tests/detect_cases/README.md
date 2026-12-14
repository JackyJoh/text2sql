# Detection cases: SQL lens detection

Tests `text2sql.detect.find_sql` (see CONTRACT.md). Written as a holdout before detect.py
existed, by an agent that never saw the code, then moved here as regression tests. Gaps we chose
to leave are listed in `KNOWN_GAPS` in `test_detect_cases.py` and run as expected failures.

## Run

From the repo root, with the venv active:

```
python -m pytest python/tests/detect_cases -q
python -m pytest python/tests/detect_cases -m must -q      # clear-cut tier
python -m pytest python/tests/detect_cases -m should -q    # judgment-call tier
python -m pytest python/tests/detect_cases -m meta -q      # self-checks of the suite
```

Selecting by category: `-k "positions"`, `-k "splitter"`, `-k "non_sql"`, ... (test ids are `category.case_id`).
If `text2sql.detect.find_sql` cannot be imported, every `must`/`should` test FAILS with "CANNOT IMPORT the implementation" (never skips).

## Layout

- `adapter.py`: the only file that imports the implementation; validates the result shape.
- `cases.py`: data-driven cases. Expected ranges are computed from the source text by an independent UTF-16 helper in
  `test_detect_cases.py` (`to_pos`); ~100 hand-computed positions (`abs=`) are cross-checked against it by the `meta` tests.
- `test_detect_cases.py`: `test_find_sql` (expected results), `test_invariants` (ordered, non-overlapping, non-empty, in-file), meta checks.

## Tiers

- `must`: unambiguous under CONTRACT.md. A correct implementation passes 100%.
- `should`: judgment calls (what counts as SQL, placeholders, `BEGIN..END` blocks, tags, markers, hard prose). Reasoning is in
  comments above each case in `cases.py`. Report the two tiers separately.

## Manual check (VS Code)

1. Launch the Extension Development Host (F5 in the extension).
2. Open `manual/demo.py`, `manual/demo.ts`, `manual/demo.sql` in that window.
3. Every `lens expected above` comment must have an Explain lens on the line right below it, and the lens must sit on the
   first line of the statement. Every `no lens here` marker must have none. Click a lens on a multi-line query and confirm
   the highlighted range starts at `SELECT` and ends before the `;`.
4. Edit a file while a lens is shown (type half a statement, leave a string unterminated): intact lenses elsewhere must stay.
