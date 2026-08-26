# How accuracy is measured, and what it currently is

## What "accuracy" means here

Accuracy for this product means **the output reproduces what is printed on the report** —
no swapped units, no misread digits, no substituted reference ranges, nothing invented.
It does **not** mean agreeing with a clinician about whether a value is healthy.

That distinction was settled by the owner on 2026-08-19 and it changes what is worth
measuring. The pipeline returning `status: "uncertain"` on most rows is not an accuracy
failure — it is the system being appropriately cautious about a judgement. Reading `12.00`
as `12.00` is the thing that must be right, every time.

The accompanying rule: **only assert something if it is a word-for-word match.** Where
confidence is lower, say so and route the row to human review. Inventing a plausible value
or range is worse than returning nothing. Tampering with the data is not acceptable.

This closes the PRD's open item *"how extraction/flagging/summarization accuracy will be
measured and signed off"*.

## Why one percentage would be useless

A single "95% accurate" number would hide which of four independent things is broken, so
the harness reports them separately:

| # | Rate | Question it answers | What failure looks like |
|---|---|---|---|
| 1 | **Row recall** | Of the rows printed on the page, how many came out at all? | A whole test silently absent |
| 2 | **Field fidelity** | Of the rows that came out, are name, value and unit character-for-character right? | `mill./Cu.mm.` read as `mil1./Cu.mm.` |
| 3 | **Range fidelity** | Of the rows that print a reference range, how many show *that* range? | Paper says 14–18, output says 13–17 |
| 4 | **Secondary values** | Are the bracketed absolute counts kept? | `64 % ( 4736 )` loses the 4736 |

## The answer key

`tests/ground_truth/*.json` records what is actually printed on the three real pathology
reports, **transcribed by eye from rendered page images** — deliberately *not* from the
pipeline's own OCR output, which would confirm its mistakes instead of catching them.
Render pages with `tools/render_page.py`; the format and transcription rules are in
[tests/ground_truth/SCHEMA.md](../tests/ground_truth/SCHEMA.md).

**On patient data (this closes D8).** The PDFs stay out of git, exactly as
`.gitignore` already requires — the device printouts carry unredacted names. The answer
keys are committed instead, and they contain **no** patient name, age, sex, file number,
ID, date, referring doctor, or signing pathologist. Only test names and numbers. So no
consent question arises and nothing sensitive enters the history. Tests that need a PDF
skip themselves when `Reports/` is absent.

## Running it

```bash
# against a running API
uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json \
    --api http://localhost:8000 --sex male --save-response run.json

# re-score a saved response without re-running OCR (fast)
uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json --response run.json --verbose
```

Two comparisons are deliberately lenient, because being strict there would report failures
that do not exist:

- **Unit and name matching** ignores case, spacing and punctuation, and treats the micro
  sign `µ` and Greek mu `μ` as equal. OCR picks either for `µIU/ml.`; neither is an error.
- **Range text** is compared with whitespace removed. `24 - 30` and `24- 30` are the same
  range; spacing inside a range carries no meaning.

A test name captured only up to a line break is scored as a *name fidelity* error, not as a
missing row plus an unexpected extra — double-counting it would hide that the value was
read correctly.

## Current — all three pathology reports, 2026-08-19

27 pages, 211 rows. Measured with **no `sex` supplied**, which is the honest default since the
patient block is redacted on every page.

| | `1st_path` | `2nd_path` | `3rd_path` | total |
|---|---|---|---|---|
| Pages accounted for | 9/9 | 8/8 | 10/10 | **27/27** |
| Rows found | 76/76 | 67/67 | 67/68 | **210/211 — 99.5%** |
| Test name exact | 76/76 | 67/67 | 67/67 | **210/210 — 100%** |
| **Observed value exact** | 76/76 | 67/67 | 67/67 | **210/210 — 100%** |
| Unit exact | 43/43 | 35/35 | 37/37 | **115/115 — 100%** |
| Printed range reproduced | 45/45 | 36/37 | 36/39 | **117/121 — 96.7%** |
| Bracketed figures kept | 5/5 | 5/5 | 5/5 | **15/15 — 100%** |

**Every value, every unit and every test name on all 27 pages is now character-for-character
correct**, read from image-only scans. One row and four printed ranges are outstanding.

### The five outstanding items

- **`SERUM B12 LEVEL` (`3rd_path` p3) is not extracted.** The table region is two text lines
  tall — a header row, an oversized gap, then one data line — so TableFormer folds the data
  into the header cell and leaves no data row. It appears in `dropped_lines` with reason
  `table_yielded_no_rows`, so it is visible rather than absent, but it is not recovered.
- **`CREATININE`'s five-line age table is captured as four lines** (`2nd_path`, `3rd_path`) —
  the trailing `Female 0.5 to 1.1` is not merged. The range is multi-tier and refused for
  flagging either way, so this costs range *text* fidelity only.
- **`HEMOGLOBIN` and `P.C.V.` on `3rd_path` p7 capture only the first branch** (`12-14(F)`,
  `35-40(F)`) — the second printed line of the range is not merged into the first on that
  report's line spacing.
- **`P.S.A.` (`3rd_path` p4) captures `Below 4.0` of `Normal Below 4.0 Border Line 4.0 - 10.0`.**
  The interpretation legend printed beneath is recognised as legend text, not range text.

### `used for the flag` is a separate number, and lower on purpose

Of the 121 printed ranges, 96 produced the flag. The shortfall is **not** a failure:

- **18 rows print a sex-branched range** (`12-14 (F) 14-18 (M)`, `Male 0-40 Female 0-31`) and
  no `sex` was supplied, so they are refused and the clinic file judges them instead. Supplying
  `sex=male` on `1st_path` moves its number from 37/45 to 44/45.
- **Multi-tier ranges are reproduced but not reduced** — `Fib-4`'s three risk bands and
  creatinine's five age bands. Choosing one band would be a confident guess.

Both behaviours are D2/D8 working as intended. This is why range fidelity is reported as
*reproduced* (sex-independent) and *used* (sex-dependent) rather than one figure.

### A limitation the row counts do not capture

The "nothing is silently dropped" invariant covers everything the pipeline **receives** from
OCR — every text item becomes a result, a narrative block, or a `dropped_lines` entry with a
reason. It does not and cannot cover text OCR never read at all.

On the synthetic fixture this is visible: page 2 prints `The heart size is within normal
limits. There is no pleural effusion or pneumothorax. The visualized osseous structures are
unremarkable.` and OCR returns only `osseous structures are unremarkable.` — two printed lines
were never seen, so nothing downstream could report them. On the real reports OCR recall is far
better (210 of 211 rows), which is the whole reason this harness compares against the **paper**
rather than against OCR output. An answer key built from OCR would have scored that page 100%.

---

## Baseline — `1st_path`, 2026-08-19, before any fixes

9 pages, 76 rows on paper. Measured with `sex=male` supplied.

| Measure | Result | |
|---|---|---|
| Pages accounted for | 9 / 9 | ✅ |
| **Rows found** | **76 / 76 — 100%** | ✅ |
| Test name exact | 75 / 76 — 98.7% | 1 error |
| **Observed value exact** | **76 / 76 — 100%** | ✅ |
| Unit exact | 40 / 43 — 93.0% | 3 errors |
| **Shows the paper's range** | **27 / 45 — 60%** | 18 wrong |
| Bracketed counts kept | 0 / 5 — 0% | ✅ none kept |

**The reading is already excellent; the reference ranges are not.** Every observed value on
all nine pages was read exactly right, including from image-only scans. All the damage is
downstream of OCR.

### Every defect the baseline found

**Ranges substituted from the clinic file (17 rows).** The clinic file was preferred over
the range printed on the report, so the doctor is shown numbers that are not on the paper in
front of them. Ten of the seventeen differ materially:

| Row | Paper prints | Output showed |
|---|---|---|
| HEMOGLOBIN | `12-14 (F) 14-18 (M)` | 13.0–17.0 |
| R.B.C. COUNT | `3.5-5.5 (F) 4.5-6.5 (M)` | 4.5–5.9 |
| M.C.V. | `76-96` | 80.0–100.0 |
| M.C.H. | `27-32` | 27.0–33.0 |
| M.C.H.C. | `30-35` | 32.0–36.0 |
| PLATELETS | `150-400` | 150.0–450.0 |
| SGPT | `Male 0-40 Female 0-31` | 7.0–56.0 |
| SGOT | `5 - 34` | 5.0–40.0 |
| CREATININE | age-stratified, `Adult : Male 0.6 to 1.2` | 0.6–1.3 |
| HDL Cholesterol (Direct) | `More than 40 (M) More than 50 (F)` | 40.0–60.0 |

The other seven (`TRIGLYCERIDES`, `CHOLESTEROL`, `LDL`, `TOTAL LEUCOCYTE COUNT`,
`GLUCOSE (FASTING)`, `URIC ACID`, and `TSH` on page 9) happen to agree numerically, so they
are substitutions without visible consequence — this time.

**A printed range missed entirely (1 row).** `Fib-4` prints a three-tier risk ladder
(`Low Risk : < 1.3`, `Intermediate Risk : 1.3 - 2.62`, `High Risk : > 2.62`) and the output
carried no range at all. `CREATININE` prints a five-row age-stratified table, the last two
rows split by sex. Neither shape fits a single low–high pair, which is why the parser
skipped one and the clinic file masked the other.

**Bracketed absolute counts dropped (5 rows).** The five differential rows each print two
numbers — `Neutrophils 64 % ( 4736 )` — and only the percentage survives. Five figures that
are on the paper are absent from the output.

**Units misread (3 rows), all the same OCR confusion.** Lowercase `l` read as digit `1`:
`mill./Cu.mm.` → `mil1./Cu.mm.`, and `IU/l` → `IU/1` twice. One systematic substitution,
not three unrelated errors.

**A test name truncated at a line break (1 row).** `TSH (THYROID STIMULATING HORMONE)`
lost its second line, `(Ultra High Sensitive)`.

### Rows correctly reported as having no range

Five numeric rows genuinely print no reference range — `B %`, `S %`, `HOMA 2 IR`,
`Urinary Albumin Excretion`, `eGFR`. Returning "no range" for these is **correct
behaviour**, not a miss, and was verified against the page images.

### Not an accuracy finding, but measured here

The narrative summariser produced two summaries across the nine pages and both were wrong,
each at self-reported confidence 1.0. One was a garbled restatement of a guideline citation
printed in the page footer (`Remark : Above values are Recommended for diabetes
population - ADA 2021 ...`); the other, `"The urine was also examined for any
abnormalities."`, came from the dangling column label `Urine also examined for` on page 5.
Both were flagged clinically notable.

A model that rewords cannot satisfy a word-for-word rule, and a confidence score reading 1.0
while wrong twice out of two is not a signal to tune. **It has since been removed** in favour
of verbatim copying — see D12 in [DECISIONS.md](DECISIONS.md). Side effects worth recording:

| | with the summariser | without |
|---|---|---|
| API startup | ~90 s | **16 s** |
| Analyze, 2-page fixture | 69 s | **28 s** |
| Model weights on disk | +3.1 GB | — |
