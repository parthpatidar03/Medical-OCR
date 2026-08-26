# What the real reports do to the current pipeline

Measured on 2026-08-14 against the six PDFs in `Reports/` (gitignored — they are real
patient reports). Everything below is an observed result from running the real pipeline,
not an inference from reading the code.

> **Status as of 2026-08-17.** §1–§3 are kept as the original record. The open problems in
> §3 and the decisions in §4 have since been settled and built — see
> [DECISIONS.md](DECISIONS.md) for what was chosen and why, and **§6 below** for the
> re-measured results. The headline changes: all 116 pages across the six reports now
> convert (was: 11 of 29 silently lost), the complete blood count and the other
> text-classified pages now extract, and the false `critical` on a normal white cell count
> is gone. Device-report field extraction remains deliberately out of scope (POC is
> text-based pathology).

## 1. What the reports actually are

Three patients, two PDFs each.

**`*_path.pdf` — pathology (8–10 pages each).** Image-only scans, no text layer. One
consistent lab template, monospace, patient identifiers blacked out. Page layout is a
three-column *borderless, whitespace-aligned* block:

```
Investigation            Observed value        Reference Range
TRIGLYCERIDES            263.00 mg/dl.             Below 150
```

Sections seen: LIPID PROFILE, CALCIUM & ELECTROLYTE PROFILE, BLOOD EXAMINATION,
COMPLETE BLOOD COUNT, URINE EXAMINATION, DIABETIC NEPHROPATHY SCREENING, PERIPHERAL
SMEAR, RETICULOCYTE COUNT, THYROID FUNCTION TEST, liver/renal panel with Fib-4 and eGFR.

**`*_inv.pdf` — investigations (21–38 pages each).** Born-digital device printouts, one
device per page-group, each with its own form layout and graphs: arterial stiffness
(baPWV/ABI), treadmill stress test, echocardiography + M-mode table, whole-abdomen
sonography (pure narrative), foot pressure mapping, biothesiometry / hot / cold /
monofilament neuropathy studies, cardiac autonomic function, DEXA bone density and body
composition.

Their embedded text layer is unusable: the device fonts produce glyph corruption
(`R䉲a.` for `R Bra.`, `Ver.F3AE.2.5.00㈮1.04`) and the reading order is scrambled — all
field labels in one block, then all values in another. So these must be treated as
scans too, not as digital text.

## 2. Bugs found and fixed

**The pipeline returned nothing at all for every scanned report.** Docling's default
only OCRs regions it already believes are bitmaps; for these image-only pages that
yielded 0 text items and 4 tables with 0 rows across 9 pages. Fixed by
`force_full_page_ocr` (`MEDOCR_OCR_FORCE_FULL_PAGE`).

**OCR was running the Chinese recognition model.** Docling's `RapidOcrOptions` default is
`lang=["chinese"]`, which mis-read Latin digits and emitted full-width punctuation:
`134.001 mEq/L` for `134.00`, `一 145` for `- 145`, `2.121` for `2.12`, `NCEP 202o` for
`NCEP 2020`. Switching to `lang=["english"]` made every value, unit and printed range on
the sampled pages *exact*, and ran 3× faster (21s vs 62s for two pages). The English
models are ONNX-only in RapidOCR, so `onnxruntime` is now a dependency.

After both fixes, extraction quality on the pages Docling treats as tables is excellent —
including awkward ranges like `upto 5 : 1`, `More than 40 (M) More than 50 (F)`, and the
age-stratified creatinine block.

## 3. Open problems that need a decision

### 3.1 Pages are silently lost

On the 29-page device report, pages 19–29 failed with `Stage preprocess failed ...
std::bad_alloc` and produced **no output at all**. The response contained results for
pages 1–18 with no warning that 11 pages had been dropped. This directly violates the
PRD's "nothing is silently dropped" invariant, and it is the most dangerous class of bug
in this product: a doctor sees a clean result set and has no way to know a third of the
report was never read.

The cause is cumulative, not a bad page. Failures begin at page 11 — the report's first
A3-sized page — and then *every* remaining page fails, including ordinary A4 ones.
Setting `page_batch_size = 1` changes nothing. But converting each of those same pages as
a single-page document succeeds every time, A3 page included (4–9 s per page, 0 errors),
so this is memory accumulated across pages inside one `convert()` call rather than any
page the model can't handle.

Two things are needed regardless of anything else: a per-page conversion path, and
per-page accounting in the response so any page that failed is named. Per-page
conversion still honours the "OCR runs once per page" intent behind the current
single-`convert()` design, and measured the same speed.

### 3.2 Docling's table/text label is the wrong routing seam

Same lab, same template, same content shape — and Docling classified the pages
inconsistently:

| Page | Section | Docling verdict |
|---|---|---|
| 1 | Lipid profile | `TableItem`, 10×3, perfect |
| 2 | Calcium & electrolytes | `TableItem`, 11×3, perfect |
| 3 | Blood examination | `TableItem`, 6×3, perfect |
| 8 | Liver/renal panel | `TableItem`, 10×3, perfect |
| 4 | Urine examination | plain `text` items |
| 5 | Microalbumin | plain `text` items |
| **6** | **Complete blood count** | **plain `text` items** |
| 7 | Peripheral smear | plain `text` items |
| 9 | Thyroid function test | plain `text` items |

Five of nine pages — including the CBC, the single most-ordered panel — bypass the table
pipeline entirely and get routed to the narrative LLM instead.

The OCR text for those pages is perfectly parseable; it just isn't shaped as a table:

```
[text] HEMOGLOBIN 12.00 g/dl. 12-14(F) 14-18 (M)
[text] TOTAL LEUCOCYTE COUNT 7400 /Cu.mm. 4000-11000
[text] PLATELETS 314 Thousands/Cu.mm. 150-400
```

So the current architecture's central assumption — *Docling says table ⇒ table pipeline,
Docling says text ⇒ LLM* — does not hold on real lab reports. Whether a lab page becomes
a `TableItem` is effectively a coin flip of the layout model.

### 3.3 Reference ranges are printed on the report, and the clinic CSV cannot cover the reports

`data/reference_ranges.sample.csv` has 20 entries. The three pathology reports contain
roughly 60 distinct analytes, including derived ratios the clinic list will never carry
(`Triglycerides/HDL`, `LDL/HDL`, `Risk Ratio`, `Non HDL (calculated)`, `HOMA 2 IR`,
`Fib-4`, `eGFR`, `B %`, `S %`). Under the current design nearly every row comes back
`flag: "unmatched"`, which makes the output useless in practice.

Meanwhile the reports print their own range next to every value, and OCR reads it
correctly. The PRD explicitly forbids deriving ranges from the report, for a good
reason — but obeying that literally means shipping a system that flags almost nothing.

### 3.4 Unit mismatches produce false criticals

The CBC reports `TOTAL LEUCOCYTE COUNT 7400 /Cu.mm.`; the clinic CSV defines it as
`x10^3/uL, 4.0–11.0`. `/Cu.mm.` is not in `units.py`, so normalization returns `None`
and `flagging.evaluate` falls through to a "best-effort" comparison of the raw number
against the canonical range: 7400 vs a critical-high of 30 → **`flag: "critical"`** on a
perfectly normal white cell count. `status` is `"uncertain"`, but a red critical flag on
a normal value is worse than no flag at all. Same failure shape for
`Thousands/Cu.mm.`, `mill./Cu.mm.`, `Pg`, `IU/1`.

### 3.5 A third of the content is not numeric at all

Urine examination, peripheral smear, and the neuropathy studies report qualitative
results: `Nil`, `Absent`, `Present +++`, `Negative`, `Not Seen`,
`Are Normocytic Hypochromic`. The schema requires `value: float | None`, so all of these
land as `unmatched`. But `Sugar : Present +++` on a diabetic's urine report is exactly
the kind of abnormality this product exists to surface.

### 3.6 Other structural mismatches

- **Sex-specific ranges** are printed as `12-14 (F) 14-18 (M)`. Nothing in the pipeline
  knows the patient's sex, and nothing parses a two-branch range.
- **Dual-unit rows**: `Total Calcium` reports `8.48 mg/dl` *and* `2.12 mmol/L` on two
  lines under one name. The row model has no way to represent one test with two reported
  units.
- **Differential counts** pack two numbers in one cell: `Neutrophils 64 % ( 4736 )` with
  range `40-75(1600-8250)`.
- **Multi-line names**: `TSH (THYROID STIMULATING HORMONE)` followed by a continuation
  line `(Ultra High Sensitive)`.
- **Graph axis labels become narrative blocks.** On device pages, most of the ~520 text
  items are chart tick labels (`2600`, `240`, `70's`, `800`). These are what currently get
  fed to the summarization model.
- **Per-paragraph summarization is the wrong granularity.** The device reports already
  contain the interpretation a doctor wants — "IMPRESSION-NEGATIVE FOR INDUCIBLE
  MYOCARDIAL ISCHEMIA", "Grade I Diastolic Dysfunction", "Moderate stiffness in arteries
  is suspected" — but summarizing each paragraph separately yields dozens of
  disconnected micro-summaries instead of one report-level view.
- **Throughput**: ~10 s per page for OCR on CPU. A 38-page device report is ~6 minutes
  before the LLM stage even starts, and Qwen2.5-1.5B on CPU over dozens of blocks makes
  that far worse.

## 4. Decisions the owner needs to make

Nothing in this section has been implemented. Each item lists the options and the
recommendation with its cost.

### D1 — What decides which pipeline a region goes to (§3.2)

- **(a) Route by content shape.** Keep one OCR pass and two pipelines, but decide the
  route by parsing the line: anything that resolves to *name + value [+ unit] [+ printed
  range]* becomes a result row, whichever Docling label it arrived under; connected prose
  goes to the narrative pipeline; scaffolding and chart tick labels are dropped with a
  recorded reason. **Recommended** — the OCR text is already accurate enough to parse
  deterministically, it makes extraction independent of a coin-flip layout guess, and it
  keeps the segmentation seam the PRD asks for.
- **(b) Keep routing by Docling's label.** No work, but ~55% of lab pages (CBC included)
  never reach the table pipeline.
- **(c) Local vision-language model per page** emitting structured JSON. Handles forms,
  borderless tables and graphs uniformly, but needs a GPU, introduces hallucination risk
  on numbers, and makes bbox-level traceability harder.

### D2 — Where reference ranges come from (§3.3)

- **(a) Clinic CSV only** (status quo, literal PRD). Almost every row returns `unmatched`.
- **(b) CSV first, printed on-report range as fallback**, with a new `range_source`
  field on every result (`"clinic"` / `"report"`) so the client app can show which
  authority was used. **Recommended** — it keeps the clinic as the source of truth where
  it has an opinion, stops the output being mostly empty, and stays honest by disclosing
  the provenance rather than hiding it.
- **(c) Always prefer the printed range.** Simplest, but silently overrides the clinic's
  own thresholds, which is the thing the PRD was protecting against.

### D3 — Qualitative results (§3.5)

- **(a) Extend the schema** with `value_text` and `value_kind: numeric | qualitative`, and
  let the clinic file declare the expected qualitative value per test so `Sugar: Present
  +++` flags abnormal against an expected `Nil`. **Recommended** — this is roughly a third
  of the content, and some of the most clinically loud content in the corpus.
- **(b) Send qualitative rows to the narrative pipeline** instead. Cheaper, but a 1.5B
  model deciding whether `Present +++` matters is a worse mechanism than a lookup.

### D4 — How much of the device reports to extract (§1, §3.6)

- **(a) Impression text only**: pull each device page's own conclusion ("IMPRESSION —
  NEGATIVE FOR INDUCIBLE MYOCARDIAL ISCHEMIA", "Grade I Diastolic Dysfunction") plus a
  small curated set of headline measurements per device type, and ignore the form
  scaffolding and graphs. **Recommended for phase 1** — highest clinical value per unit of
  work, and the device has already done the interpreting.
- **(b) Full field-level extraction** per device type. Eight-plus device layouts, each
  needing its own template; brittle against firmware/layout changes.
- **(c) Defer device reports entirely** and ship pathology first.

### D5 — Per-page conversion and page accounting (§3.1)

Convert page by page so one page cannot poison the rest, and add a `pages[]` block to the
response recording each page's status and, on failure, why. **Recommended** — measured as
no slower, and without it the service can silently omit a third of a report.
This does change the "one `convert()` call per document" line in CLAUDE.md, which is why
it is here rather than already done.

### D6 — Stop best-effort flagging on unconvertible units (§3.4)

When a unit can't be normalized, return `flag: "unmatched"` instead of comparing the raw
number against a canonical range, and extend `units.py` with the Indian-lab unit
vocabulary (`/Cu.mm.`, `Thousands/Cu.mm.`, `mill./Cu.mm.`, `IU/1` → `IU/L`, `Pg`).
**Recommended** — a false `critical` on a normal white cell count is the worst output this
system can produce, and it is currently reachable on a real report.

### D7 — Hardware, and therefore the summarization model (§3.6)

What GPU (if any) does the target server have? Qwen2.5-1.5B on CPU is both too slow for
20–40 page reports and too weak to trust for clinical summarization. If a 24 GB-class GPU
is available, a quantized 7–8B instruct model becomes viable, and option D1(c) becomes
worth reconsidering as a fallback path. This is the open item the PRD already flagged.

### D8 — Golden test set versus PHI (§4)

The pathology PDFs are already redacted; the device printouts are not. Proposal: commit
ground-truth JSON for all six reports, keep every PDF out of the repo, and have the
accuracy tests skip when the local files are absent. Separate question for the owner: may
the redacted pathology PDFs be committed as fixtures, or is the client's consent needed
first?

## 5. Test-suite reality gap

The only fixture is a synthetic ruled-table PDF whose content was written to match the
20-row sample CSV. It passes while the product returns nothing for real reports. Any
accuracy claim needs a golden set built from these real reports — which cannot be
committed, since the device printouts carry unredacted patient names.

## 6. Second measurement pass — 2026-08-17

Same six PDFs, same machine, after building the decisions in [DECISIONS.md](DECISIONS.md).
Machine: `torch 2.13.0+cpu`, `cuda False`, 16 GB RAM, 16 cores.

### 6.1 Page conversion is now complete

Converting one page per `convert()` call, every page of every report converts:

| Report | Pages | Converted | Was |
|---|---|---|---|
| 1st path | 9 | 9 | 9 |
| 2nd path | 8 | 8 | 8 |
| 3rd path | 10 | 10 | 10 |
| 3rd inv | 29 | **29** | 18 — pages 19–29 lost to `std::bad_alloc`, unreported |
| 1st inv | 21 | **21** | not previously completed |
| 2nd inv | 38 | **38** | not previously completed |
| | **116** | **116** | |

Cost is 4–8 s per page after warm-up (occasional 20–25 s on dense device pages with many
tables), which matches the previous per-document rate. Per-page conversion is not slower.

### 6.2 Extraction on the pathology reports

| Report | Pages | Result rows | normal | abnormal | unmatched | clinic range | report range | dropped lines |
|---|---|---|---|---|---|---|---|---|
| 1st path | 9 | 76 | 48 | 19 | 9 | 17 | 26 | 42 |
| 2nd path | 8 | 66 | 45 | 10 | 11 | 17 | 15 | 36 |
| 3rd path | 10 | 67 | 51 | 9 | 7 | 17 | 19 | 52 |

`critical` count is zero across all three, which matches the reports. Every page appears in
`pages[]`; every non-result line appears in `dropped_lines[]` with its reason. Rows using
neither range authority are the qualitative ones, which compare against a vocabulary rather
than numeric bounds.

All three runs above supply no `sex`, so every sex-branched printed range is refused;
supplying it does not change the row count, only how many of those ranges resolve. Counts
were taken with the summarization model stubbed out — extraction figures are unaffected by
that, and narrative blocks are counted but not generated.

### 6.3 The false-critical path is closed

`TOTAL LEUCOCYTE COUNT 7400 /Cu.mm.` — previously `flag: "critical"` against a canonical
critical-high of 30 — now converts to `7.4 x10^3/uL` and flags **normal** against the
clinic's own `4.0–11.0`. No comparison is made across an unconvertible unit anywhere.

### 6.4 Name matching was silently wrong, and is the finding worth reading

The original `NAME_MATCH_FLOOR = 0.5` let every unlisted analyte match its nearest listed
neighbour and inherit that test's reference range. The consequence was not a bad label but
a bad *flag*:

| Row | Matched to | Flag given | Printed range | Correct flag |
|---|---|---|---|---|
| `VLDL 68.00 mg/dl.` | LDL Cholesterol | **normal** | upto 40 | abnormal |
| `Non HDL (calculated) 181.00` | HDL Cholesterol | abnormal (0.4–60) | upto 130 | abnormal |
| `Triglycerides/HDL 6.12` | Triglycerides | **normal** (0–150) | Below 4 | abnormal |
| `HBA1c (Glycated HB) 8.40 %` | Hemoglobin | abnormal by luck | 4.0–6.0 | abnormal |
| `Total Calcium 2.12 mmol/L` | Total Cholesterol | normal by luck | 2.10–2.60 | normal |
| `RDW 14 %` | Creatinine | — | 11.5–14.5 | normal |

Measured score distribution over the corpus (best cosine similarity, SapBERT CLS):

- Genuine synonyms: `Haemoglobin` 0.985, `Fasting Glucose` 0.957, `Total WBC Count` 0.952,
  `Hb` 0.926, `WBC` 0.858, `SGPT` 0.846, `HGB` **0.812** (lowest true match).
- Wrong matches: `LDL/HDL` **0.725** (highest false match), `Reticulocytes` 0.711,
  `Triglycerides/HDL` 0.658, `HBA1c` 0.651, `Urobilinogen` 0.638, `Non HDL` 0.634,
  `VLDL` 0.615, `RDW` 0.559, `Total Calcium` 0.550, `P.C.V.` 0.535.

So a clean gap exists between 0.725 and 0.812, and the floor now sits in it at 0.78.

Two things worth recording about how this was found:

- **The margin to the runner-up does not work as a discriminator**, though it looks like it
  should. `M.C.H.C.` → MCHC is a correct match with the *smallest* margin measured (0.015),
  below `VLDL` → LDL Cholesterol (0.030). Correct matches that score low do so because the
  printed name is punctuated, and are recovered by normalized exact matching instead.
- **The root cause is structural, not a bad threshold.** Matching ~60 report analytes into a
  20-name clinic file is an open-set problem answered by a closed-set argmax; argmax always
  returns something. Raising the floor is the mitigation. The real fix, if the clinic file
  stays small, is that an unlisted analyte must be *allowed to be unlisted* — which is what
  the printed-range fallback provides.

### 6.5 Known misses, measured

- **`SERUM B12 LEVEL 203.00 pg/ml` (3rd path, page 3) is not extracted.** TableFormer
  merged the value into the header cell (`Observed value.203.00 pg/ml`) and put the range in
  a second row, leaving no data row, while the test name sat outside the table as a text
  item. One analyte lost. It is now visible in `dropped_lines` with reason
  `table_yielded_no_rows` rather than silently absent, but it is not recovered.
- **Sex-dependent ranges are refused, not resolved.** `P.C.V. 36 %` against a printed
  `35-40(F)` is refused for a male patient (correctly — that is the female branch, and OCR
  did not capture the male one). Rows like this stay unmatched unless `sex` is supplied and
  the printed branch matches.
- **`SGPT` scores 0.846**, below neither test cleanly: normalized exact match fails
  (`sgpt` vs `sgptalt`) and it clears the 0.78 floor, so it matches. `PLASMA GLUCOSE`
  (0.592) and `GLUCOSE(POSTPRANDIAL)` (0.717) do not match, and are flagged from their
  printed ranges instead — correctly, but without clinic critical thresholds.
- **Continuation-line names are lost.** `TSH (THYROID STIMULATING HORMONE)` is followed by
  `(Ultra High Sensitive)` on the next printed line; that qualifier is dropped as noise.
- **Device-report content is not extracted** (D4, scope).

### 6.6 What is still unmeasured

There is still no golden ground-truth set, so none of the above is a precision/recall
figure — the row-level checks above were read against the reports by eye. §5 stands: an
accuracy claim needs the golden set, and the device printouts still carry unredacted
patient names, so the PDFs cannot be committed (D8 in the original §4 list, still open for
the owner).
