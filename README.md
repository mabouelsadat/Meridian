# Meridian Capital — Positions Feed Ingestion

A small CLI service that ingests Meridian's nightly positions export,
validates/normalizes it into a canonical model, and safely re-runs without
duplicating or silently overwriting data. Built for the Tangible FDE
take-home assignment.

## Quick start

No third-party dependencies — Python 3.9+ standard library only.

```bash
cd meridian
python3 src/ingest.py sample_data/sample-positions-feed.csv
```

That's it. It will:

1. Create a SQLite store at `data/positions.db` (created on first run).
2. Print a short, grouped summary to the console — rejected rows first
   (need action), then warnings, then a one-line rollup of auto-corrected
   formatting fixes. Colored when your terminal supports it.
3. Write the full per-row detail (every issue, every field) as JSON + plain
   text to `reports/`.

Want the full detail printed to the console too, instead of just saved to
file? `python3 src/ingest.py <csv> --verbose`. Piping to a file or another
program auto-disables color; force it off yourself with `--no-color`.

Run it again with the same file — output should show `store_action: UNCHANGED`
for every previously-accepted row (idempotent re-run, no dupes):

```bash
python3 src/ingest.py sample_data/sample-positions-feed.csv
```

Run the tests (also stdlib-only, no pytest needed since this sandbox has no
network access to install it — swap in real pytest if you have it):

```bash
python3 tests/run_tests.py
```

### CLI options

```
python3 src/ingest.py <csv_file> [--db PATH] [--report-dir DIR] [--expected-funds N] [--verbose] [--no-color]
```

- `--db`: SQLite file path (default `data/positions.db`)
- `--report-dir`: where reports get written (default `reports/`)
- `--expected-funds`: batch-level sanity check against the fund count Dana
  told us to expect (default 5, per her notes — "the five funds in this
  sample"). Set to `0` to disable.
- `--verbose`: print the full per-row detail report to the console (same
  content as the saved `.txt` file) instead of the short grouped summary.
- `--no-color`: disable ANSI colors in console output.

A sample report from the provided feed is already committed at
`reports/validation_report_sample-positions-feed.csv_*.{json,txt}` so you can
read the output without running anything.

## Project layout

```
src/
  models.py     canonical Position dataclass, Issue/Severity types
  normalize.py  pure functions: date/currency/fund-name/number normalization
  validate.py   per-row validation rules (reject/warn/auto-correct)
  store.py      SQLite persistence + idempotent upsert + audit history
  ingest.py     CLI: orchestrates parse -> validate -> dedupe -> store -> report
tests/
  test_normalize.py, test_validate.py   unit tests
  run_tests.py                          dependency-free runner
sample_data/    the provided sample feed
reports/        generated validation reports (sample committed)
data/           SQLite store (created on run)
```

## Design decisions

1. **Reject vs warn vs auto-correct, decided rule-by-rule against Dana's
   notes, not vibes.** E.g. blank `commitment` → auto-correct to 0 _and_
   warn (she said to do exactly that). `Closed` + nonzero NAV → reject (she
   called that a bug to flag, not ingest). Every rule in `validate.py` cites
   which note justifies it — an uncited rule is my judgment call, flagged
   as such.

2. **`source_row_id` is the hard requirement.** Missing it → reject, no
   exceptions — it's the stable key Meridian's compliance team needs for
   the audit trail (requirement #1). No key, nothing safe to dedupe against.

3. **In-file duplicate `source_row_id` ≠ cross-file re-delivery.** Dana's
   "latest file wins" describes _cross-file_ corrections, which I can order
   by ingestion run. But `src-1007` appears twice **in one file** with
   different NAVs and no per-row timestamp — no principled way to pick a
   winner, so both are rejected pending manual resolution. Exact duplicates
   (identical content) are deduplicated automatically.

4. **Cross-file corrections use "latest run wins," never silently.** Every
   version is preserved in an append-only `position_history` table; the
   `positions` table is just the current-state pointer. Idempotency is
   content-based, not just ID-based — a byte-identical re-delivery is a
   true no-op (`UNCHANGED`), not a spurious history entry.

5. **Fund-name → share-class split is structural, and we're answering
   Dana's open question in the email, not citing an instruction she never
   gave.** She flagged the appended format and asked what we'd prefer — she
   didn't tell us to split it. The split itself is still the right call for
   our canonical model, but the code/report now describe it as "into the
   canonical `share_class` field," and the email explicitly states our
   preference back to her.

6. **Date parsing refuses to guess on genuine ambiguity.** I normalize
   `MM/DD/YYYY` and `DD-Mon-YYYY` where the sample data is unambiguous
   (day > 12). A slash date where both day and month are ≤ 12 gets
   rejected, not assumed — guessing wrong on a financial as-of date is
   worse than asking.

7. **Non-USD currency warns; blank currency rejects — different problems.**
   EUR (`src-1016`) is a valid, present value flagged for a product
   decision on FX scope. Blank (`src-1019`) has no value to trust: "almost
   always USD" is a frequency statement, not an instruction for what blank
   means, and this file proves the population isn't 100% USD. Defaulting
   would be an unsupported guess, so it's rejected instead.

8. **A batch-level check compares accepted funds against what Dana told us
   to expect** (5 funds). The sample actually contains 6, which surfaces a
   real discrepancy worth asking about rather than silently ingesting
   whatever showed up.

9. **Financial fields use `Decimal`, not `float`, end to end.** Commitment
   and NAV are parsed with `decimal.Decimal` (never via `float()`), stored
   in SQLite as exact decimal strings, and compared with `.quantize()` for
   idempotency checks. Binary floating point can silently misrepresent
   money; for a system holding LP positions, that's not a corner to cut
   even in a 2-hour exercise.

10. **Report is both machine-readable (JSON) and human-readable (text/
    console).** JSON is what a webhook/summary generator would consume; the
    console/text version is what I'd paste into the email to Dana.
