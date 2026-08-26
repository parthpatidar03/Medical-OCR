# General reference ranges — last-resort fallback

**This file is not clinically ratified.** Every row is marked `unratified` and a clinician
should review it before this service is used on real patients. It exists because the owner
decided (2026-08-19) that where a report prints no range of its own and the clinic file has no
entry, a general range may be supplied rather than leaving the row unjudged.

## Where this sits in the order of authority

1. **The range printed on the report** — always preferred. See D2 in [../docs/DECISIONS.md](../docs/DECISIONS.md).
2. **The clinic's own file** — [reference_ranges.sample.csv](reference_ranges.sample.csv).
3. **This file** — only when neither of the above can judge the row.

Anything flagged from this file is **always** returned `status: "uncertain"` and can never
produce `critical`, because no clinic and no report has vouched for it.

## The three kinds of entry, and why there are three

A single `low`/`high` pair cannot honestly express every test, and forcing one would produce a
confidently wrong range. So an entry declares its `kind`:

- **`range`** — an ordinary two-sided or one-sided band. Judged normally.
- **`staged`** — the test is reported in bands rather than as normal-or-not. The band the value
  falls in is **reported by name**, and no normal/abnormal verdict is derived from it, exactly as
  with a ladder printed on the report. Writing `eGFR` as "60–90" would be wrong in both
  directions: 89 is not healthy-normal and 95 is not abnormal-high.
- **`none`** — **there is no reliable general range and the row must go to a human.** This is a
  real answer, not a gap. It is the honest entry for tests whose cutoffs genuinely differ between
  assays, laboratories and published guidelines, and where a made-up number would be worse than
  an admission. Refusing here is the point of the file having three kinds.

## Format

Pipe table. `bands` uses `label:bounds` separated by `;`, where bounds accept `<n`, `>n` or
`n-n`. Blank cells are empty, not zero. `unit` is the unit the bounds are expressed in — a value
in another unit is **not** converted against this file, it is refused.

| test | kind | unit | low | high | bands | why |
|---|---|---|---|---|---|---|
| eGFR | staged | mL/min/1.73m2 | | | Normal or high:>90; Mildly decreased:60-89; Mildly to moderately decreased:45-59; Moderately to severely decreased:30-44; Severely decreased:15-29; Kidney failure:<15 | Reported in stages, not as a normal band. Stage boundaries are widely published and stable; which stage matters clinically is the doctor's call. |
| Urinary Albumin Excretion | staged | ug/mg | | | Normal:<30; Moderately increased:30-300; Severely increased:>300 | Albumin-to-creatinine ratio. Staged, and the stage names carry the meaning. |
| HOMA 2 IR | none | | | | | An output of the HOMA2 calculator. Cutoffs differ by population, assay and publication; there is no single accepted normal value. Must go to a human. |
| B % | none | | | | | HOMA2 beta-cell function, expressed as a percentage of a reference population. Not a measurement with a general normal band. Must go to a human. |
| S % | none | | | | | HOMA2 insulin sensitivity, expressed as a percentage of a reference population. Same reason as B %. Must go to a human. |
| Fib-4 | staged | | | | Low risk:<1.3; Intermediate risk:1.3-2.62; High risk:>2.62 | Liver fibrosis score. Staged, and the published cutoffs shift above age 65 — which is why this is a fallback only, and why the report's own printed ladder is preferred when present. |
| Total Protein | range | g/dL | 6.0 | 8.3 | | unratified |
| Albumin | range | g/dL | 3.5 | 5.0 | | unratified |
| Globulin | range | g/dL | 2.0 | 3.5 | | unratified |
| Total Bilirubin | range | mg/dL | 0.1 | 1.2 | | unratified |
| Direct Bilirubin | range | mg/dL | 0.0 | 0.3 | | unratified |
| Alkaline Phosphatase | range | U/L | 44 | 147 | | unratified. Genuinely higher in children and adolescents; this is the adult band. |
| GGT | range | U/L | 8 | 61 | | unratified |
| Urea | range | mg/dL | 7 | 20 | | unratified |
| BUN | range | mg/dL | 7 | 20 | | unratified |
| Sodium | range | mEq/L | 135 | 145 | | unratified |
| Potassium | range | mEq/L | 3.5 | 5.0 | | unratified |
| Chloride | range | mEq/L | 98 | 107 | | unratified |
| Bicarbonate | range | mEq/L | 22 | 29 | | unratified |
| Total Calcium | range | mg/dL | 8.5 | 10.2 | | unratified |
| Phosphorus | range | mg/dL | 2.5 | 4.5 | | unratified |
| Magnesium | range | mg/dL | 1.7 | 2.2 | | unratified |
| RDW | range | % | 11.5 | 14.5 | | unratified |
| ESR | none | | | | | Rises with age and differs by sex, and the common formulas disagree. Must go to a human. |
| HbA1c | staged | % | | | Normal:<5.7; Prediabetes:5.7-6.4; Diabetes:>6.4 | Staged by widely published thresholds; the stage names carry the meaning. |
