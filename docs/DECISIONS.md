# Decisions

One entry per architectural decision taken after measuring the real report corpus. Each
records what was chosen, the measurement that forced it, what was rejected, and how to
reverse it. The open questions these answer were raised in
[REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) §4; the numbers quoted here are all
from runs over the six client PDFs in `Reports/` (gitignored).

Scope note: the owner set the current target as **text-based pathology reports at POC
level**. The device printouts (`*_inv.pdf`, 21–38 pages of forms and graphs) are dumped
and page-accounted but their form fields are deliberately not extracted — see D4.

---

## D1 — Route by content shape, not by Docling's label

**Decided:** a printed line becomes a result row when it parses as
`name value [unit] [printed range]` or `name : qualitative-result`, whichever Docling
label it arrived under. Implemented in [row_parsing.py](../app/pipeline/row_parsing.py),
fed by [line_assembly.py](../app/pipeline/line_assembly.py).

**Why.** Routing on Docling's own table/text label does not survive the real corpus. On
one 9-page pathology report the same lab template was classified inconsistently — pages
1, 2, 3 and 8 became `TableItem`s, pages 4, 5, 6, 7 and 9 came back as loose text — so
five of nine pages, the complete blood count among them, bypassed result extraction and
were sent to the summarization model instead. Whether a lab page becomes a table is
effectively a coin flip of the layout model, and the same page can flip between runs.

The OCR text for those pages is exact and trivially parseable, so nothing is gained by
guessing:

```
HEMOGLOBIN 12.00 g/dl. 12-14(F) 14-18 (M)
TOTAL LEUCOCYTE COUNT 7400 /Cu.mm. 4000-11000
```

**Measured effect.** Previously only the four table-classified pages of report 1
contributed rows at all, and the CBC, urine, microalbumin, smear and thyroid pages
contributed none. Routing by content shape gives **76 result rows across all 9 pages**
(report 2: 66 across 8; report 3: 67 across 10).

**Two mechanisms make this work:**

1. *Line reassembly.* Docling emits one text item per detected region, and a single
   printed line often arrives split — `Protein` and `: Nil` as separate items. Items are
   regrouped by vertical overlap and ordered left to right before parsing.
2. *Explicit classification of everything else.* Every line is labelled `result`,
   `section_header`, `column_header`, `scaffolding`, `prose` or `noise`. Non-result lines
   come back in `dropped_lines` with the reason, so nothing leaves the pipeline
   unaccounted for.

**Rejected:** keeping Docling's label (leaves ~55% of lab pages unextracted); a local
vision-language model per page (needs a GPU this machine does not have, risks
hallucinated numbers, and weakens bbox traceability).

**To reverse:** filter `SegmentedPage.text_items` back down to TEXT/PARAGRAPH and delete
the `line_rows` call in [analyze.py](../app/pipeline/analyze.py).

---

## D2 — Reference ranges: the report's printed range wins

> **Reversed 2026-08-19 by the owner.** This entry previously read "clinic file first, the
> report's printed range as a disclosed fallback". That ordering was measured to be the
> single largest source of infidelity in the output and is no longer in force. The original
> reasoning is preserved at the bottom of this entry.

**Decided:** the range printed on the report is the authority. The clinic file is consulted
only where the report prints no usable range. Every row carries:

| Field | Meaning |
|---|---|
| `printed_range_text` | the report's range verbatim, **always**, whichever authority judged the row |
| `reference_range` | the authority that actually produced `flag`, with `source` naming it |
| `clinic_range` | the clinic's range when it declares one, so it never disappears |

**Why the reversal.** The owner's definition of accuracy is that the output reproduces what
is printed on the report (see [ACCURACY.md](ACCURACY.md)). Under the old ordering the
clinic file overrode the printed range on **17 of 45 ranged rows** in report 1, and ten of
those differed materially — so a doctor was shown numbers that were not on the page in
front of them:

| Row | Paper prints | Output showed |
|---|---|---|
| HEMOGLOBIN | `12-14 (F) 14-18 (M)` | 13.0–17.0 |
| R.B.C. COUNT | `3.5-5.5 (F) 4.5-6.5 (M)` | 4.5–5.9 |
| M.C.V. | `76-96` | 80.0–100.0 |
| M.C.H.C. | `30-35` | 32.0–36.0 |
| SGPT | `Male 0-40 Female 0-31` | 7.0–56.0 |
| SGOT | `5 - 34` | 5.0–40.0 |

**Measured effect.** Range fidelity on report 1 went 27/45 (60%) → 45/45 (100% reproduced,
44/45 used for the flag; the holdout is Fib-4's tier ladder). Substitutions went 17 → 0.

**Two properties fall out of the new ordering, both improvements.**

1. **No unit conversion is involved.** Value and printed range come off the same page in the
   same unit, so `7400 /Cu.mm.` against `4000-11000` is a direct comparison. The failure mode
   D6 exists to prevent is unreachable on this path.
2. **The canonical name is not load-bearing.** The flag never consults the clinic file, so a
   weak name match degrades only the *label*, not the verdict. Confidence on these rows is
   therefore extraction confidence, not the name-match score — `Risk Ratio` no longer reports
   0.46 confidence on a verdict read straight off the paper.

**What the clinic keeps.** Critical thresholds. No report prints them, so where the clinic
declares one and the unit converts, it may **escalate** a verdict to `critical` — never
soften one. The clinic's safety net survives without overriding what the doctor can see.

**Ambiguous printed ranges are still refused, not guessed** — but their text is now always
reproduced, which it previously was not:

- age-stratified: `0 - 1 Month 0.0 to 0.1 ... Adult : Male 0.6 to 1.2 Female 0.5 to 1.1`
- risk tiers: `Low Risk : < 1.3 Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62`

A parenthesised digit-only group is not a second range — `40-75(1600-8250)` is a percent
range plus its absolute count.

**Bug this reversal exposed.** With the printed range now load-bearing, `HDL 43.00` against
`More than 40 (M) More than 50 (F)` began flagging abnormal. `_sex_branches` chose the
leading- or trailing-marker layout *per marker* rather than for the whole string, so the text
after `(M)` was "More than 50" and the male branch inherited the female bound. Both layouts
are now tried whole and accepted only when every branch carries a bound. The bug predated the
reversal; the clinic range had been masking it.

**Rejected:** clinic-only (returns `unmatched` for nearly every row — the clinic file holds
20 entries against roughly 60 analytes in the corpus); clinic-first with report fallback (the
reversed position above).

**To reverse:** swap the two branches at the top of the numeric path in
[flagging.py](../app/pipeline/flagging.py). The response fields need no change, since both
authorities are already exposed on every row.

<details>
<summary>Original reasoning, superseded</summary>

The clinic file was treated as the source of truth because the PRD says ranges are
"sourced from a clinic-provided master file … not extracted from the report itself". The
printed range was added as a disclosed fallback because clinic-only flagging left nearly
every row unflagged: 20 clinic entries against ~60 analytes, including derived values a
clinic list will never carry (`Triglycerides/HDL`, `Risk Ratio`, `Non HDL (calculated)`,
`HOMA 2 IR`, `Fib-4`, `eGFR`, `B %`, `S %`). Report-sourced ranges never set `critical` and
always carried `status: "uncertain"`, on the grounds that the clinic had not vouched for
them. What this missed is that the *clinic* has not vouched for the patient's actual report
either — and the printed range is the one the reporting lab stands behind for that
instrument and that population.

</details>

---

## D3 — Qualitative results are first-class

**Decided:** rows carry `value_kind: "numeric" | "qualitative"`, and a qualitative result
is flagged against the clinic's declared expected value when the reference file supplies
one (new optional `expected_qualitative` column), otherwise against a standard
qualitative vocabulary in [flagging.py](../app/pipeline/flagging.py).

**Why.** About a third of the pathology content is not numeric: urine chemistry and
microscopy, peripheral smear, and neuropathy studies report `Nil`, `Absent`,
`Present +++`, `Negative`, `Not Seen`, `Are Normocytic Hypochromic`. The old schema
required `value: float | None`, so all of it landed as `unmatched` — including
`Sugar : Present ++++` on a diabetic's urine report, which is exactly the kind of finding
this product exists to surface. Report 2 alone carries `Protein : Present +`,
`Sugar : Present ++++` and `Macroalbuminurea : Positive+`.

Qualitative rows always come back `status: "uncertain"`: the vocabulary is a clinical
convention, not a clinic-authored rule, so a human confirms.

**Rejected:** sending qualitative rows to the narrative LLM — a 1.5B model deciding
whether `Present +++` matters is a worse mechanism than a lookup, and it would lose the
row's identity as a result for that named test.

---

## D4 — Device reports: page-accounted, not field-extracted (POC scope)

**Decided:** the `*_inv.pdf` device printouts are converted and every page is accounted
for, but their form fields are not extracted and their graphs are not interpreted. Chart
tick labels are classified as `noise` and dropped with a reason rather than summarized.

**Why.** Owner scope call: text-based pathology first, at POC level. The device reports
are eight-plus distinct form layouts, each needing its own template, and most of their
~520 text items per page are chart axis labels (`2600`, `240`, `70's`). Their embedded
text layer is unusable independently — glyph corruption (`R䉲a.` for `R Bra.`) and
scrambled reading order — so they must be treated as scans.

**When this is picked up,** the recommended first step remains impression-text only: each
device page prints its own conclusion (`IMPRESSION-NEGATIVE FOR INDUCIBLE MYOCARDIAL
ISCHEMIA`, `Grade I Diastolic Dysfunction`, `Moderate stiffness in arteries is
suspected`), which is the highest-value content per unit of work because the device has
already done the interpreting.

---

## D5 — Convert one page per `convert()` call, and account for every page

**Decided:** [segmentation.py](../app/pipeline/segmentation.py) counts the pages, converts
each one on its own, and returns a `PageOutcome` per page. The response carries a
`pages[]` block naming each page's status, its result count, and on failure the error.

**Why.** This is the most dangerous class of bug in this product. A single `convert()` over
the 29-page device report died with `Stage preprocess failed ... std::bad_alloc` partway
through and returned **no output at all for pages 19–29** — the response looked complete
while a third of the report had never been read. A doctor would have no way to know.

The cause was cumulative memory inside one `convert()` call, not a bad page: converting
those same pages individually succeeded every time.

**Measured effect.** All six reports, page by page: **116 of 116 pages converted, zero
failures** (9, 8, 10, 29, 21, 38). The previously-lost 11 pages all convert. Cost is
4–8 s per page after warm-up, matching the old per-document rate, so this is not slower.

**This supersedes** the "one `convert()` call per document" line that was in
[CLAUDE.md](../CLAUDE.md); that file has been updated.

**To reverse:** replace the loop in `segment_document` with a single
`converter.convert(pdf_path)` and drop `pages[]` from the response — but note that a
failing page then silently removes every page after it.

---

## D6 — Never compare a value across a unit that could not be converted

**Decided:** if a unit cannot be normalized to the clinic's unit, the clinic range is not
used at all. The row falls back to the printed range (D2), or comes back `unmatched`.
[units.py](../app/pipeline/units.py) also grew the vocabulary the real reports use.

**Why.** The old code fell through to a "best-effort" comparison of the raw number against
the canonical range. `TOTAL LEUCOCYTE COUNT 7400 /Cu.mm.` against a canonical
`4.0–11.0 x10^3/uL` compared 7400 to a critical-high of 30 and returned
**`flag: "critical"` on a perfectly normal white cell count**. A red critical flag on a
normal value is worse than no flag at all. The same shape was reachable via
`Thousands/Cu.mm.`, `mill./Cu.mm.`, `Pg` and `IU/1`.

**Unit vocabulary added,** in three groups:

- Indian-lab convention: `/Cu.mm.` → `/uL`, `Thousands/Cu.mm.` → `x10^3/uL`,
  `mill./Cu.mm.` → `x10^6/uL`.
- Stable OCR artefacts: `mil1.` for `mill.`, `IU/1` for `IU/L`. Aliased deliberately —
  leaving them to fail means the row loses its range.
- Typography: Greek mu → `u`, trailing full stops stripped (`g/dl.` → `g/dl`).

**Measured effect.** `7400 /Cu.mm.` now converts to `7.4 x10^3/uL` and flags **normal**
against the clinic range. No `critical` flag is produced anywhere in the corpus, which
matches the reports themselves.

---

## D7 — Hardware: CPU only, so extraction stays deterministic

**Measured:** this machine reports `torch 2.13.0+cpu`, `cuda False`, 16 GB RAM, 16 cores.
OCR runs 4–8 s per page.

**Consequence for the design:** value extraction is deterministic parsing, not model
generation. That is the right call on its own merits here — the OCR text is exact, a
parser is auditable, and every value keeps a bbox — but the absence of a GPU also removes
the vision-language option (D1) and keeps `Qwen2.5-1.5B` as the only narrative model that
runs at tolerable speed. It remains too weak to trust for clinical summarization; a
quantized 7–8B instruct model needs a 24 GB-class GPU. **Still an open question for the
owner: what will the target server have?**

---

## D8 — Sex-dependent ranges are refused unless the caller supplies the sex

**Decided:** `POST /v1/reports/analyze` accepts an optional `sex` form field
(`male`/`female`). Without it, a printed range that depends on sex is not used at all.

**Why.** Several ranges are printed per sex — `12-14 (F) 14-18 (M)`,
`Male 3.5 - 7.2 Female 2.5 - 6.2` — and the patient block on these reports is redacted, so
the report itself cannot supply the sex. Report 3's haemoglobin row OCRs as `12-14(F)`
alone; applying that to a male patient would call a male-range-low haemoglobin normal.
Guessing a branch produces a confidently wrong flag, which is the failure mode this
service must not have.

A refused range is reported: the row's `reason` says the printed range depends on a sex
the report does not expose.

---

## D9 — A unit-test seam for the line parser (proposed, not assumed)

[CLAUDE.md](../CLAUDE.md) says the API contract is the only test seam and that any new
seam should be proposed explicitly rather than added ad hoc. This proposes one.

**Ask:** allow direct tests of [row_parsing.py](../app/pipeline/row_parsing.py) and
[printed_ranges.py](../app/pipeline/printed_ranges.py) over recorded OCR line strings.

**Why.** These two are pure `str -> dataclass` functions carrying most of the extraction
correctness, and their inputs are a long tail of printed shapes (`upto 5 : 1`,
`64 %( 4736 )`, `More than 40 (M) More than 50 (F)`, `mil1./Cu.mm.`). Reaching them only
through a PDF means a 40-second OCR round trip per assertion and a fixture PDF that has to
be regenerated to add a case, which in practice means the cases do not get added. Testing
them directly costs milliseconds and does not weaken the API-contract test, which stays
the acceptance gate.

**Not asked for:** unit tests of the model-backed stages. Name matching and summarization
should still only be observed through the API, and no test should assert which model
produced a result.

---

## D10 — Accuracy is measured against a hand-transcribed answer key, and D8 is dissolved

**Decided:** `tests/ground_truth/*.json` records what is printed on the three real pathology
reports, transcribed **by eye from rendered page images** rather than from the pipeline's own
OCR. `tools/render_page.py` produces the images; `tools/measure_accuracy.py` scores a response
against a key. Format and transcription rules: [SCHEMA.md](../tests/ground_truth/SCHEMA.md).

**Why by eye.** An answer key derived from the pipeline's OCR would agree with the pipeline's
mistakes and prove nothing. Reading the page image is a genuinely independent channel, which is
the whole point of having a key.

**Why four rates and not one percentage.** A single figure hides which of these is broken —
row recall, field fidelity (name/value/unit character-for-character), range fidelity, and
retention of bracketed secondary figures. The first baseline made the case: values were already
100% correct while ranges were 60%, and one number would have averaged that into something
meaningless.

**Two comparisons are deliberately lenient**, because strictness there would report failures
that do not exist. Units and names ignore case, spacing and punctuation and treat `µ`/`μ` as
equal; range text is compared with whitespace removed, so `24 - 30` and `24- 30` match. A name
truncated at a line break is scored as a field error, not as a missing row *plus* an unexpected
extra.

**Reproduced vs used.** Range fidelity is reported as two separate numbers. *Reproduced* asks
whether the paper's range text is in the output at all — pure fidelity, independent of patient
sex. *Used* asks whether it produced the flag, which legitimately depends on sex, since
`35-40 (F) 40-52 (M)` cannot judge a patient whose sex was not supplied. Rolling them together
made a correct refusal look like a lost range.

**This dissolves D8** (open in [REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) §4: may the
redacted pathology PDFs be committed?). No consent decision is needed. The PDFs stay
gitignored; the committed keys carry no patient name, age, sex, file number, ID, date,
referring doctor or signatory — only test names and numbers, verified by sweep. Tests needing a
PDF skip when `Reports/` is absent. This also closes the PRD's open item on how accuracy would
be measured and signed off.

**To reverse:** delete the keys and the harness. Nothing in `app/` depends on them.

---

## D11 — The output reproduces the page, including what OCR fumbled

**Decided:** four targeted repairs, each restoring something that is printed on the paper but
was absent from the output. All four only ever *recover* printed content; none invents any.

**1. Bracketed secondary figures are kept.** The differential rows print one result as two
numbers — `Neutrophils 64 % ( 4736 )`, a percentage and its absolute count — and only the
percentage survived. Now `secondary_value_text` carries the bracketed figure. Only a bracket
containing nothing but a number is taken, so `(Direct)` and `(calculated)` remain part of the
test name.

OCR loses the opening bracket on the narrow ones, reading `00 % ( 0 )` as `00% 0 )`. A bare
number followed by a stray closing bracket in the value column has no other meaning, so that
is recovered too — the number *was* read; only the bracket was not. Measured 0/5 → 5/5.

**2. Units are repaired against the known vocabulary.** RapidOCR reads the letter `l` as the
digit `1`, giving `mil1./Cu.mm.` and `IU/1`. `units.py` already aliased those for *conversion*,
so values normalized correctly, but the unit shown was still the misreading.
`repair_printed_unit` restores it into `printed_unit_text`, accepting a repair **only when the
result is a unit the module already recognises** — so it can never invent a unit, only restore
one. `raw_unit_text` keeps the uncorrected OCR for traceability. Never applied to a value: a
misread digit in a measurement is surfaced, never guessed at. Measured 40/43 → 43/43.

**3. Names continue onto the next printed line.** `TSH (THYROID STIMULATING HORMONE)` is
followed by `(Ultra High Sensitive)`, previously dropped as noise. A bracketed phrase on the
line immediately below a result row now joins that row's name — but **only when it has two or
more words**, because a single bracketed word beneath a *value* annotates the value: the
reticulocyte row prints `(Normal)` under its figure, and appending that produced the test name
"Reticulocytes (Normal)".

**4. Table column roles are resolved by cell shape when the header disagrees.** TableFormer
emitted a phantom fourth column on a thyroid page:

```
['Investigation', 'Observed value', 'Reference Range', '']
['ANTI TPO (ANTI MICROSOMAL)', '2.00 Iu/mL', '',  'Below 12']
['TSH (...) (Ultra High Sensitive)', '', '63.20 μIU/ml.', '0.3 - 5.0']
```

Every range sat one column right of where the header said, and the TSH row's value had shifted
too, so that row was dropped for appearing to have no value. `_resolve_by_shape` re-finds the
range as the rightmost range-shaped cell and the value as the leftmost remaining cell with a
digit, per row. Re-resolution triggers when the header-named range cell is empty **or does not
look like a range** — checking only for emptiness produced a TSH row whose value and range were
swapped, since that cell held `63.20 μIU/ml.`. When no better candidate exists the header's
choice is kept, so trying never loses anything. Recovered report 2 from 66/67 rows to 67/67 and
its two unreproduced ranges to zero.

`printed_ranges.looks_like_range` backs this and is deliberately looser than `parse`: it
accepts multi-tier text like Fib-4's ladder, because the question is which *column* the text
belongs in, not whether one comparison can be made from it.

**To reverse:** each is independent. Drop `secondary_value_text` from the row dataclasses; stop
calling `repair_printed_unit` in [analyze.py](../app/pipeline/analyze.py); delete
`_is_name_continuation` in [line_rows.py](../app/pipeline/line_rows.py); or have
`_resolve_by_shape` return its inputs unchanged.

---

## D12 — The narrative model is removed; printed prose is copied verbatim

**Decided:** `app/pipeline/summarization.py` is deleted along with the Qwen2.5-1.5B dependency.
[conclusions.py](../app/pipeline/conclusions.py) reproduces printed prose exactly as printed,
tagging the heading it sat under. `NarrativeResult` loses `summary`, `clinically_notable` and
`confidence`, and gains `text`, `label` and `kind`.

**Why.** The owner's rule is: only state something if it is a word-for-word match; otherwise say
so and route to human review. A summarizer's entire function is to reword, so the two cannot
both hold. That is a principled argument, and the measurement agreed with it — across nine pages
of report 1 the model produced exactly two summaries and **both were wrong**, each at
self-reported confidence 1.0, each flagged clinically notable:

- `"The patient's blood glucose levels are recommended by both the American Diabetes
  Association 2021 and National Cholesterol Education Programme 2020."` — a garbled reading of
  the guideline citation in the page footer. Not a finding.
- `"The urine was also examined for any abnormalities."` — generated from the dangling column
  label `Urine also examined for`. Says nothing.

A confidence signal that reads 1.0 while being wrong twice out of two cannot be fixed by moving
`CONFIDENCE_UNCERTAIN_THRESHOLD`. There was nothing to tune.

**Measured side effects.** API startup ~90 s → **16 s**; analyze on the 2-page fixture 69 s →
**28 s**; 3.1 GB of weights no longer downloaded or held in memory. On CPU-only hardware (D7)
this is the difference between a usable service and a slow one.

**Every prose block is kept, not just the headed ones.** A filter that kept only
conclusion-headed prose would have discarded `There is Lymphocytosis (High Lymphocytes)` from
report 2's smear page — a genuine abnormal finding, printed under no heading with no test name
to attach it to. `kind` distinguishes `conclusion` (the report's own interpretation) from `note`
(commentary, method statements, guideline citations) and `other` (unheaded prose), so a client
can surface conclusions first **without discarding the rest**. `label` and `kind` are metadata
*about* `text` and never replace it.

**This amends the PRD**, which specifies "Narrative pipeline: extracted paragraph text → local
LLM summarization, producing a concise, clinically-relevant summary", and lists a narrative
comprehension model among the technical decisions. The narrative *pipeline* survives — the
segmentation seam, the prose blocks, the source traceability and the two-pipeline shape are all
unchanged. Only the paraphrasing step is gone. The PRD text should be updated to match.

**What is genuinely lost.** True summarisation of long prose — an ultrasound narrative
compressed to three lines. Nothing in the current scope needs it: the pathology reports carry
two prose blocks across nine pages, and the device printouts that do contain long narrative are
out of scope under D4. If it is ever wanted, it belongs behind an explicit opt-in and must not
be the default path, because the default must satisfy the word-for-word rule.

**Rejected:** keeping the model but forcing every result to `status: "uncertain"` (stops the
false confidence but still hands the doctor reworded text, and still costs 3 GB and 40 seconds);
raising `NARRATIVE_MIN_CHARS` to filter the junk inputs (both bad summaries came from blocks
that would have passed any reasonable threshold — one was a long citation, the other a 23-character
label).

**To reverse:** restore `summarization.py` from git history, re-add `Summarizer()` to the
lifespan in [main.py](../app/main.py) and the `summarizer` parameter to `analyze_report`, and
restore the three model-derived fields on `NarrativeResult`.

---

## D13 — The chat answers by lookup, and refuses rather than approximating

**Decided:** [app/qa.py](../app/qa.py) answers questions about an analyzed response by quoting
it. No model runs, nothing is generated, and every figure in an answer is interpolated from a
field of the response together with its `SourceLocation`. The UI is a panel in
[dashboard/app.py](../dashboard/app.py); the lookup is shared with the service rather than
reimplemented there, so what the chat says and what the JSON says cannot drift apart.

**Why the owner asked for it, and what it is not.** The chat is a testing and demo aid. The
deliverable is the JSON, which drops into the client's existing product — so the chat must never
become a second, differently-behaved answer path. Per the PRD this service still renders nothing.

**Why no model.** The rule is: only state what is a word-for-word match. A model asked "what is
the hemoglobin?" can produce a plausible wrong number; a dictionary lookup cannot. Removing the
model also makes answers instant and free, which matters given the owner's cost constraint.

**The load-bearing property is the refusal.** `MATCH_FLOOR = 0.5` on normalized token overlap,
and below it the question is unanswerable rather than answered with the best row found. This is
the same open-set problem that forced `NAME_MATCH_FLOOR` up from 0.5 to 0.78
([REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) §6.4): argmax always returns something. It
matters *more* in a chat box than in a JSON field, because prose reads as authoritative — "the
hemoglobin is 12.00" in answer to a question about vitamin D would be believed. Most of
[test_qa.py](../tests/test_qa.py) is about this rather than about the happy path.

**A named test outranks an intent keyword.** "is the hemoglobin abnormal?" is a question about
hemoglobin, not a request for every abnormal row, even though it contains "abnormal".

**Reasons are now specific about why a printed range was not used.** The clinic-fallback path
used to say "the report prints no usable range for this test", which is wrong twice over: for a
sex-branched range refused for want of a `sex`, and for a tier ladder reproduced but not
reduced. In both cases the report *does* print a range. The chat surfaced this immediately,
which is a decent argument for having built it.

**Rejected:** a local instruct model constrained to quote only from the retrieved rows (still
lets a model choose wording around clinical figures, still costs seconds per answer, and the
constraint is unenforceable); reusing SapBERT for question→test matching (the response already
carries both the printed and canonical names, so overlap on those covers the synonyms that
matter without loading a model into the dashboard process).

**To reverse:** delete `app/qa.py`, `tests/test_qa.py` and the chat panel in the dashboard.
Nothing in the service depends on any of them.

---

## D14 — A general range table as the last authority, with an explicit "no reliable range"

**Decided:** [data/general_ranges.md](../data/general_ranges.md) supplies a range where **neither**
the report nor the clinic file can judge a row. Loaded by
[app/general_ranges.py](../app/general_ranges.py). A Markdown table on purpose — the owner asked
for something he can open and edit without touching code. Code does the comparing; asking a model
whether 12.0 sits inside 13–17 would be slower, cost money, and occasionally be wrong.

**Order of authority is now:** printed range → clinic file → the report's own printed bands →
this table → refuse with a reason.

**Why.** The owner's instruction (2026-08-19): "if the report does not mention a normal range you
are free to decide what the normal range is". Measured, that is a small job — of the 50 rows on
report 1 carrying a number, 44 already print a range, so this table is a backstop for six rows,
not the main engine.

**It is not clinically ratified, and the code treats it that way.** Anything flagged from it is
**always** `status: "uncertain"` and can **never** produce `critical`. Every row in the file is
marked `unratified`. A clinician should review it before clinical use.

**Three kinds of entry, because one low/high pair cannot honestly express every test.**

| kind | behaviour |
|---|---|
| `range` | ordinary band, judged normally |
| `staged` | the band the value falls in is **named**; no verdict is derived from it |
| `none` | **there is no reliable general range — the row goes to a human** |

`none` is the load-bearing one. It is the honest entry wherever cutoffs genuinely differ between
assays, laboratories and publications, and it is what stops this file becoming a place where
numbers get invented. The corpus needed it three times: `HOMA 2 IR`, `B %` and `S %` are outputs
of the HOMA2 calculator expressed against a reference population, with no single accepted normal
value. Each `none` entry must say why, and that text reaches the response.

`staged` exists for the same reason a printed ladder is not reduced to one pair: writing `eGFR`
as "60–90" would be wrong in both directions, since 89 is not healthy-normal and 95 is not
abnormally high. Reporting "Mildly decreased" states what the staging says without judging it.

**Measured effect on report 1.** The six rows the paper leaves unranged now come back as:
`eGFR 81.7` → **Mildly decreased**; `Urinary Albumin Excretion 25.0` → **Normal**;
`Fib-4 0.9769` → **Low Risk** (from the report's *own* printed ladder, which outranks this file);
and `HOMA 2 IR`, `B %`, `S %` → an explicit refusal naming the reason. `eGFR` is the row that
matters most here: mildly reduced kidney function in a patient with HbA1c 8.4, and it was
previously returned with no range and no comment at all.

**Unit handling refuses rather than approximating.** A general entry declares the unit its bounds
are in, and a value printed in another unit is converted through `units.py` or **not compared at
all**. Building this surfaced two unit-spelling gaps, both now aliased: the superscript in
`mL/min/1.73m²` (typography, not a different unit — superscript digits are now normalized), and
`ug. albumin/mg of creatinine.`, which prints its unit as a sentence.

**Rejected:** authoring the 200–300 entries the owner suggested (most would be unverifiable
padding for analytes the corpus never contains; the file is seeded with what the corpus needs plus
a small conservative set, and is designed to grow); forcing every test into `low`/`high` (produces
a confidently wrong range for staged measures); fuzzy name lookup against the table (inherits the
open-set failure that forced `NAME_MATCH_FLOOR` from 0.5 to 0.78, except with an unratified range
attached — lookup is exact-after-normalization only).

**To reverse:** point `MEDOCR_GENERAL_RANGES_FILE` at a nonexistent path. An absent file degrades
to "no general range" rather than failing a report, so the fallback can be switched off without a
code change.

## D15 — A printed range spanning several lines is collected whole

**Decided:** [row_parsing.py](../app/pipeline/row_parsing.py) gained
`is_range_continuation`, tested from **both** places a row can come from — the shared
predicate stops the same fragment being handled twice, inconsistently:

- [line_rows.py](../app/pipeline/line_rows.py) tests it before classifying a printed *line*
  into any pipeline. A line that is nothing but a further band of the range printed on the
  row directly above it — whitelisted against a vocabulary of figures, joining words,
  sex/age qualifiers and tier labels, with nothing left over — is appended to that row's
  `printed_range_text` instead of being classified on its own.
- [table_extraction.py](../app/pipeline/table_extraction.py) tests it on a nameless table
  *row* whose only non-empty cell is that same kind of fragment, before the existing
  dual-unit carry-forward logic gets to it. A range printed inside a table is not always
  confined to one cell — creatinine's age bands are one row per band — and a row with no
  name and no value of its own was being read as an empty row and dropped, exactly the
  table-pipeline counterpart of the line-pipeline bug.

**Why.** Measured on all three pathology reports (D10): 4 of 121 printed ranges were
reproduced short, all four for the same reason — reports print a laddered range one band
per line, and every band after the first was misclassified rather than merely dropped,
because read in isolation it doesn't look like a range at all:

- `14-18 (M)` has no lowercase letters, so `cleaned.isupper()` was true and it was read as
  a **section header** — then carried forward onto every row printed after it. On 3rd
  path page 7 this pinned `40-52 (M)` onto seven rows below R.B.C. Count as their
  section, silently overwriting `COMPLETE BLOOD COUNT`.
- `Border Line 4.0 - 10.0` has four words with no digit-only shape `_parse_numeric`
  accepts, so it fell through to the `len(words) >= 4` rule and was reported as a
  **narrative finding** — P.S.A.'s risk band appearing in `narrative_results` instead of
  completing the row it belonged to.

The P.S.A. case matters clinically, not just textually: the paper prints a borderline band
of 4.0–10.0, and losing it means a value in that band reads as plainly abnormal rather than
borderline.

**A second, smaller instance of the same shape:** `_TRAILING_TIER_LABEL_RE` moves a tier
label (`Normal`, `Border Line`, …) that lands in the *pre-range* text back onto the front of
the range it names. `"0.28 ng/ml. Normal Below 4.0"` was splitting into unit `ng/ml. Normal`
— read as extra English words and dropped by `_ENGLISH_WORD_RE` — and range `Below 4.0`. The
range printed on the paper is `Normal Below 4.0`; the word `Normal` says what 4.0 is the top
of, so removing it left an unlabelled bound.

**Why a vocabulary whitelist rather than another pattern.** Every fix so far in this class
(D6, D9, D11) has been "add one more pattern for one more printed shape" and the corpus kept
finding a new shape. A whitelist inverts the risk: a continuation line is accepted when
*nothing outside* figures, range joiners, sex/age words and tier labels remains, so a test
name, a unit, or a sentence can never be swallowed by construction, rather than by
enumerating every string that must be excluded.

**Two safety properties, both load-bearing:**

1. **Adjacency.** A line only extends the row whose *last consumed line* sits immediately
   above it — tracked as `anchor` in `line_rows.extract_rows`, separately from the row's
   `SourceLocation.line_index`. This lets a five-line ladder (creatinine's age bands) be
   collected in full while the row still points at the line the result itself was printed
   on, which is what the client app uses to show the doctor the right line. The table path
   gets the equivalent guarantee for free — a continuation row is only ever merged into
   `rows[-1]`, the most recently emitted row, which is always the row immediately above it
   in the same table.
2. **No invention.** A continuation is only ever appended to a row that **already** carries
   a printed range. `B %` and `HOMA 2 IR` print no range at all; a band-shaped line beneath
   them is not evidence of one and is left to fall through to the next line's own
   classification (or, in a table, to the ordinary dual-unit/empty-row handling), dropped
   with its ordinary reason if it doesn't belong to anything. The table path additionally
   checks the row carries no value of its own before treating it as a range band, so Total
   Calcium's genuine second-unit row (nameless, but with its own value) is never mistaken
   for one.

**Measured effect.** 3rd path (line-pipeline page): ranges reproduced 36/39 → 39/39,
`captured wrong` 3 → 0. 2nd path (creatinine's 5-line ladder, table-pipeline page): the
line-only fix alone did not move this report's number, because this report's creatinine
table is a real `TableItem`, not text lines — measuring against a live server after only the
`line_rows.py` half was live is what surfaced that the table path needed the identical fix.
With both halves in: 2nd path 36/37 → 37/37, `captured wrong` 1 → 0. 1st path was already
45/45 and is unaffected. Section-label bleed onto the seven rows following R.B.C. Count on
3rd path page 7 (listed as an open item in [build-progress]) is resolved as a side effect,
since the mislabelled line no longer reaches the section-header branch at all.

**Rejected:** teaching `printed_ranges.parse` to accept multi-line input directly — it would
have to guess where one printed range ends and the next row's own line begins, which is
exactly the ambiguity `is_range_continuation`'s adjacency-plus-vocabulary test exists to
resolve without guessing.
