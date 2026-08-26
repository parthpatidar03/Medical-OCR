# Pipeline, stage by stage

What happens between a PDF arriving at `POST /v1/reports/analyze` and JSON coming back.
Each stage lists its input, its output, and the decisions that shaped it (recorded in
[DECISIONS.md](DECISIONS.md)).

```
PDF
 │
 ├─ segmentation          per page: one convert() call → tables + all text items
 │                        + a PageOutcome for every page, converted or failed        [D5]
 │
 ├─ per page ─────────────────────────────────────────────────────────────────┐
 │   ├─ table_extraction  TableItem      → RawResultRow[]                     │
 │   └─ line_assembly     text items     → printed lines                      │  [D1]
 │       └─ row_parsing   line           → result | header | scaffolding |    │
 │                                          prose | noise                     │
 │           └─ line_rows result lines   → RawResultRow[]                     │
 │                        everything else → DroppedLine[] (with reason)       │
 │                                                                            │
 ├─ name_matching         raw name       → canonical name or None             │  [D2]
 ├─ units                 value + unit   → canonical unit or None             │  [D6]
 ├─ printed_ranges        printed text   → (low, high) or refusal             │  [D2/D8]
 ├─ flagging              row + ranges   → flag + confidence + status + reason │
 │                                                                            │
 └─ summarization         prose lines    → summary + notable + confidence  ───┘
```

Everything above is local and open-weight. No report data leaves the network — a
compliance requirement, not a preference.

---

## 1. Segmentation — [segmentation.py](../app/pipeline/segmentation.py)

**In:** a PDF path. **Out:** `SegmentedDocument` — a `SegmentedPage` per converted page
(its tables and *all* its text items) plus a `PageOutcome` for every page in the file.

Pages are counted with `pypdfium2` and converted **one page per `convert()` call**. A page
that raises is recorded as `status: "failed"` with the error and conversion continues
(D5). OCR settings that must not be reverted casually live in
[config.py](../app/config.py): `OCR_FORCE_FULL_PAGE` (without it Docling returns nothing
at all for image-only scans) and `OCR_LANG=english` (the RapidOCR default is the Chinese
model, which mis-reads Latin digits).

Text items are no longer filtered by Docling's label here — that filtering is what made
the CBC page unreachable (D1).

## 2a. Table extraction — [table_extraction.py](../app/pipeline/table_extraction.py)

**In:** a `TableItem`. **Out:** `RawResultRow[]`.

Column roles come from header keywords, now including a **reference-range column**. Two
real shapes are handled explicitly: **continuation rows**, where `Total Calcium` prints
`8.48 mg/dl` and `2.12 mmol/L` on two rows and the second has an empty name cell (the name
carries forward), and value cells that hold unit and range inline, which are split by the
same parser the text path uses. A table that yields no rows is reported as a dropped line
carrying its cell text, so its content stays reviewable.

## 2b. Line assembly — [line_assembly.py](../app/pipeline/line_assembly.py)

**In:** one page's text items. **Out:** printed lines, top to bottom.

Docling emits one item per detected region, so a printed line often arrives in pieces —
`Protein` and `: Nil` separately. Items whose bounding boxes overlap vertically by more
than `LINE_OVERLAP_RATIO` of the shorter box are one line, ordered by left edge. Measured
on the corpus, same-line fragments overlap by >0.8 and consecutive lines by <0.2, so the
0.5 default sits in a wide gap.

## 2c. Row parsing and routing — [row_parsing.py](../app/pipeline/row_parsing.py)

**In:** a printed line. **Out:** a classification, and for result lines the parsed parts.

This is the routing seam (D1). A line is a **result** when it parses as
`name value [unit] [printed range]` or `name : qualitative`. Everything else is labelled
and dropped with that label as the reason: `section_header` (also carried onto later rows
as `section`), `column_header`, `scaffolding`, `prose` (→ narrative pipeline), `noise`.

Parsing rules that exist because of specific real lines:

| Rule | Line it exists for |
|---|---|
| The value is a *whole* whitespace-delimited numeric token | `Fib-4 0.9769` — the `4` in the name must not be read as the value |
| A line opening with a number is not a result | chart tick labels on device pages |
| Digit-only parenthesised groups are not units | `Neutrophils 64 %( 4736 )` |
| Trailing plain-English words are not units | `0.28 ng/ml. Normal Below 4.0` — `Normal` is a legend tier |
| Names cap at 8 words, and `Remark:`-style openers are prose | `Remark : Above values are Recommended ... ADA 2021` |
| A whole line of header fields is scaffolding | `Name Age/Sex File No. Date ID 203 (PKG)` |
| Lines containing `Dr.` / `M.D.` / `Reg. no` are scaffolding | the signing pathologist's block |
| Legend tier names are not test names | `Border Line 4.0 - 10.0` under the PSA result |
| Leading colons are layout, not content | `:Leucocyte Count is Normal` |

## 3. Name matching — [name_matching.py](../app/pipeline/name_matching.py)

**In:** a raw test name. **Out:** a canonical name (or `None`) and a score.

Normalized exact match first (punctuation and case stripped, so `M.C.V.` meets `MCV`),
then SapBERT cosine similarity against the clinic's canonical names, floored at
`NAME_MATCH_FLOOR`. The floor is 0.78 because that is where the measured gap is: genuine
synonyms score ≥0.812, wrong matches ≤0.725. A name that clears neither is `None`, which
is safe rather than lossy — flagging then uses the report's own printed range.

## 4. Units — [units.py](../app/pipeline/units.py)

**In:** value, printed unit, canonical unit. **Out:** converted value, or `None`.

Generic conversions, per-analyte molar conversions, and the real-report vocabulary added
under D6 (`/Cu.mm.`, `Thousands/Cu.mm.`, `mill./Cu.mm.`, `IU/1`, Greek mu, trailing full
stops). `None` means *unknown*, and unknown now blocks the clinic comparison rather than
falling through to a raw-number guess.

## 5. Printed ranges — [printed_ranges.py](../app/pipeline/printed_ranges.py)

**In:** the range text printed beside the value. **Out:** `(low, high)` or a refusal.

Parses intervals (`70 - 100`), one-sided bounds (`Below 150`, `More than 40`, `upto 40`),
and sex-branched ranges. **Refuses** when more than one bound could apply
(age-stratified creatinine, Fib-4 risk tiers) and when a bound depends on a sex the caller
did not supply (D8). A refusal is not a failure — it is the correct answer when picking
one branch would be a confident guess.

## 6. Flagging — [flagging.py](../app/pipeline/flagging.py)

**In:** a row, its canonical test, the match score, optional sex. **Out:** flag,
confidence, status, and a `reason` when the outcome needs explaining.

Order of authority:

1. **Clinic range** — requires a confident name match *and* a convertible unit. Only this
   path can produce `critical`.
2. **Printed range** — used when the clinic has no usable range for the row. Never
   produces `critical`, always `status: "uncertain"`, and reports
   `reference_range.source: "report"` with the range text as printed (D2).
3. **`unmatched`** — no authority could supply a range, or the value text is not a number.
   Still returned, with a `reason`.

Qualitative rows are compared against the clinic's `expected_qualitative` when supplied,
otherwise a standard vocabulary, and are always left `uncertain` (D3).

## 7. Summarization — [summarization.py](../app/pipeline/summarization.py)

**In:** prose lines. **Out:** summary, `clinically_notable`, self-reported confidence.

Local `Qwen2.5-1.5B-Instruct` prompted to emit JSON. Output that does not parse is kept as
a best-effort summary at zero confidence and marked uncertain, never dropped. On CPU this
is the practical ceiling and it is too weak to trust for clinical summarization (D7).

---

## Output contract

Beyond `table_results` and `narrative_results`, the response now carries:

- **`pages[]`** — every page, its status, its result count, and its error if it failed.
  Read this before trusting a result set to be complete.
- **`dropped_lines[]`** — every printed line that carried no result, with the reason.
- **`reference_range.source`** — `"clinic"` or `"report"`, so the client can show which
  authority produced the flag; `reference_range.text` holds the printed range verbatim.
- **`reason`** — why a row is unmatched, why a unit was assumed, or which fallback applied.
- **`value_kind`** — `numeric` or `qualitative`.
- **`section`** — the report's own heading above the row (`COMPLETE BLOOD COUNT`).

Every result still carries a `SourceLocation` (page, plus table/row or line index, plus
bbox). Results found outside a detected table use `line_index`.

## Invariants that must not regress

- Nothing is dropped silently. A value is either a result, a dropped line with a reason, or
  a failed page named in `pages[]`.
- No flag is ever produced by comparing numbers across an unconverted unit.
- `critical` only ever comes from the clinic's own thresholds.
- A range that depends on unknown patient sex is refused, not guessed.
- Every result carries a source location.
- The service renders nothing; [dashboard/](../dashboard/) is an internal QA tool.
