# Changelog

Stage-by-stage record of what changed, why, and where to read more. Each stage is one
commit. The reasoning behind every decision is in [DECISIONS.md](DECISIONS.md) (D1–D9); the
measurements are in [REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) §6.

---

## Stage 1 — Extraction rework: per-page conversion and content-shape routing

Scope: `app/`. This is one interlocking change, so it is one commit — the routing seam and
the per-page seam both live in `analyze.py` and cannot be landed independently without
leaving the pipeline broken in between.

**New modules**

| File | Role |
|---|---|
| [line_assembly.py](../app/pipeline/line_assembly.py) | Rebuilds printed lines from Docling's per-region text items |
| [row_parsing.py](../app/pipeline/row_parsing.py) | Classifies each line; parses result lines into name/value/unit/range |
| [line_rows.py](../app/pipeline/line_rows.py) | Line classifications → result rows, prose blocks, accounted-for drops |
| [printed_ranges.py](../app/pipeline/printed_ranges.py) | Parses the range printed on the report; refuses ambiguous ones |
| [rows.py](../app/pipeline/rows.py) | `RawResultRow` / `ProseBlock` / `DroppedLine` — the shapes both paths share |

**Changed**

- [segmentation.py](../app/pipeline/segmentation.py) — converts **one page per `convert()`
  call**, returns a `PageOutcome` for every page, and no longer filters text items by
  Docling's label. (D1, D5)
- [table_extraction.py](../app/pipeline/table_extraction.py) — emits the shared
  `RawResultRow`; gained reference-range column detection, name carry-forward for dual-unit
  continuation rows, and `flatten_cells` so a table that yields no rows is still reportable.
- [flagging.py](../app/pipeline/flagging.py) — range authority order (clinic → printed →
  unmatched), qualitative evaluation, and a `reason` on every non-obvious outcome. **No
  longer compares a value against a clinic range across an unconvertible unit.** (D2, D3, D6)
- [units.py](../app/pipeline/units.py) — Indian-lab vocabulary (`/Cu.mm.`,
  `Thousands/Cu.mm.`, `mill./Cu.mm.`), stable OCR aliases (`mil1.`, `IU/1`), Greek mu and
  trailing full stops. (D6)
- [name_matching.py](../app/pipeline/name_matching.py) — normalized exact matching in front
  of the embedding search, so punctuated names (`M.C.V.`) match without weakening the floor.
- [config.py](../app/config.py) — `NAME_MATCH_FLOOR` **0.5 → 0.78**, set from the measured
  gap between true synonyms (≥0.812) and wrong matches (≤0.725).
- [schemas.py](../app/schemas.py) — added `pages[]`, `dropped_lines[]`, `value_kind`,
  `reason`, `section`, `reference_range.source`, `reference_range.text`,
  `SourceLocation.line_index`. `ReferenceRange.low`/`high` are now optional (one-sided
  ranges are normal on real reports).
- [reference_data.py](../app/reference_data.py) — optional `expected_qualitative` column;
  `low`/`high` optional so a clinic can list a qualitative-only test. (D3)
- [main.py](../app/main.py) — optional `sex` form field, validated. (D8)
- [analyze.py](../app/pipeline/analyze.py) — orchestrates the above; groups consecutive
  prose lines into paragraphs before summarizing.
- `pyproject.toml` — `pypdfium2` promoted to a direct dependency (used to count pages).

**Removed**

- `app/pipeline/narrative_extraction.py` — dead once routing moved to content shape. Its two
  jobs (provenance, dropping fragments under `NARRATIVE_MIN_CHARS`) are now done by
  `line_rows.py` and `analyze.py`.

**Measured effect**

| | Before | After |
|---|---|---|
| Pages converted, 29-page device report | 18 of 29 — pages 19–29 lost, unreported | **29 of 29** |
| Pages converted, all six reports | not previously completed end to end | **116 of 116** |
| Result rows, report 1 | 4 of 9 pages contributed | **76 rows, all 9 pages** |
| `7400 /Cu.mm.` white cell count | `flag: "critical"` | `flag: "normal"`, unit converted |
| `VLDL 68 mg/dl` (printed range `upto 40`) | `flag: "normal"` (borrowed LDL's range) | `flag: "abnormal"` |

---

## Stage 2 — Tests

- [tests/test_row_parsing.py](../tests/test_row_parsing.py) — **new.** 46 line-level cases
  over the parsers: header furniture, signature blocks, legend tiers, chart labels, prose vs
  qualitative, unit/range splitting, and every printed range shape including the ones that
  must be refused. Uses real *shapes* with invented values, so no patient data enters the
  repository. This is a new test seam and it is argued for explicitly in D9 rather than
  assumed.
- [tests/test_analyze_endpoint.py](../tests/test_analyze_endpoint.py) — updated for the new
  response shape, plus tests for the invariants that must not regress: every page accounted
  for, every dropped line carrying a reason, ranges disclosing their authority, `critical`
  only ever from clinic thresholds, and no clinic comparison across an unconverted unit.

Two real bugs were caught by these tests rather than by the corpus:

1. With `sex` supplied, the age-stratified creatinine range returned the **neonate** bounds
   (`0 - 1`) for an adult, because the sex-marker branch was evaluated before the ambiguity
   check. Reordered.
2. Radiology prose written `FINDINGS: There is a 2.5 cm nodular opacity ...` was captured as
   a *qualitative result row*, since it has the same `label : text` shape as
   `Protein : Nil`. Qualitative values are now capped at 12 words and rejected if they
   contain a digit — with a counterweight test that wordy smear verdicts still parse.

---

## Stage 3 — QA dashboard

[dashboard/app.py](../dashboard/app.py) surfaces the new contract: a pages-read metric and
per-page accounting table (an error banner when any page failed), the range authority on
every row header, the range text as printed, the `reason` line, `value_kind`, report
section, and a dropped-lines table. Also sends the optional `sex` field.

Still explicitly an internal QA tool, not the doctor-facing UI.

---

## Stage 4 — Documentation

- [DECISIONS.md](DECISIONS.md) — **new.** D1–D9: decision, the measurement that forced it,
  what was rejected, how to reverse it.
- [PIPELINE.md](PIPELINE.md) — **new.** Stage-by-stage walkthrough, the output contract, and
  the invariants that must not regress. Includes a table of parsing rules mapped to the
  exact printed line each one exists for.
- [REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) — added §6, the second measurement
  pass: page conversion, per-report extraction counts, the closed false-critical path, the
  name-matching score distribution, and **known misses** measured rather than assumed.
- [CHANGELOG.md](CHANGELOG.md) — this file.
- [../CLAUDE.md](../CLAUDE.md) — corrected: two stated architecture facts (one `convert()`
  per document; Docling's label as the routing seam) no longer held.
- [../INTERVIEW_BRIEF.md](../INTERVIEW_BRIEF.md) — banner marking the four parts now
  superseded, pointing at the current docs.

---

## Still open for the owner

- **Hardware (D7).** This machine is CPU-only. `Qwen2.5-1.5B` is both too slow for long
  reports and too weak to trust for clinical summarization. What will the target server have?
- **Golden test set (D8 in the original §4).** There is still no ground-truth set, so no
  accuracy figure exists — the row-level checks were read against the reports by eye. May the
  redacted pathology PDFs be committed as fixtures, or is the client's consent needed first?
  The device printouts cannot be committed either way; they carry unredacted patient names.
- **`SERUM B12 LEVEL` is not extracted** on 3rd path page 3 — TableFormer merged the value
  into the header cell. Currently visible in `dropped_lines`, not recovered.
- **Device reports (D4).** Converted and page-accounted, fields not extracted. POC scope.

---

## Stage 5 — Range fidelity: a printed range spanning several lines is collected whole

Scope: `app/pipeline/row_parsing.py`, `app/pipeline/line_rows.py`,
`app/pipeline/table_extraction.py`. Fixes the largest remaining range-fidelity gap found by
`tools/measure_accuracy.py` (D10): 4 of 121 printed ranges across the three pathology
reports were reproduced short. The fix has two halves — one per pipeline a row can come
from — because a range can be printed one band per line whether that page's rows arrived as
loose text or as a Docling `TableItem`.

- [row_parsing.py](../app/pipeline/row_parsing.py) — new `is_range_continuation`: a
  vocabulary-whitelist test for a fragment that is nothing but a further band of a
  reference range (figures, joiners, sex/age qualifiers, tier labels — nothing else). New
  `_TRAILING_TIER_LABEL_RE` moves a tier label (`Normal`, `Border Line`, …) that lands in
  the pre-range text back onto the front of the range it names, so `"... Normal Below 4.0"`
  keeps `Normal` as part of the printed range instead of losing it as an unrecognised unit
  word.
- [line_rows.py](../app/pipeline/line_rows.py) — `extract_rows` now tests both continuation
  rules (name and range) before classifying a *line* into any pipeline, anchored on the
  row's last *consumed* line rather than its own `line_index`, so a ladder spanning several
  lines (creatinine's five age bands) is collected in full while the row's `SourceLocation`
  still points at the result's own printed line.
- [table_extraction.py](../app/pipeline/table_extraction.py) — a nameless *table row* whose
  only content is a range-continuation fragment is merged into the row above it, checked
  before the existing dual-unit carry-forward logic so Total Calcium's genuine second-unit
  row (nameless, but with its own value) is never mistaken for a range band.

**Two real misclassifications fixed as one bug on the line-based path.** A band like
`14-18 (M)` has no lowercase letters, so it was read as a section header and then carried
forward onto every following row — on 3rd path page 7 this silently overwrote
`COMPLETE BLOOD COUNT` with `40-52 (M)` for seven rows. A band like `Border Line 4.0 - 10.0`
has four words, so it was read as prose and reported as a narrative finding rather than
completing the P.S.A. row it belonged to — the clinically material miss, since the paper's
borderline band (4.0–10.0) disappeared, leaving a value in that band looking plainly
abnormal instead of borderline. **On the table-based path** the same shape was simply
dropped: a row with no name and no value read as an empty row, which is how 2nd path's
creatinine table lost every band after the first.

**Measured effect:** 3rd path (line-based page) ranges reproduced 36/39 → 39/39. 2nd path
(table-based page, creatinine's 5-line ladder) 36/37 → 37/37 — this needed both halves; the
line-only fix alone left this report unchanged, which is what surfaced that the table path
had the identical bug. Full detail, the two safety properties (adjacency, no invented
ranges), and the rejected alternative are in
[D15](DECISIONS.md#d15--a-printed-range-spanning-several-lines-is-collected-whole).

New tests: `tests/test_extraction_repairs.py::TestRangeContinuation` (8 cases, built from
the real corpus's shapes with invented values) and one corrected assertion in
`tests/test_row_parsing.py` for the tier-label move.
