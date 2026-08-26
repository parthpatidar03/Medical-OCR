# Medical Report OCR & Comprehension Service

A locally-hosted backend that turns a scanned medical report PDF into structured,
source-traceable JSON: every lab value extracted, its test name normalized against a
clinic's own reference list, unit-converted, and flagged normal / abnormal / critical —
with narrative sections (radiology findings, discharge notes) reproduced verbatim rather
than summarized. Anything the pipeline isn't confident about is marked `uncertain` and
routed to manual review instead of being guessed at.

**Hard constraint that shapes the whole design:** fully local, open-source models only.
No third-party API calls, no patient data ever leaves the network. That's a compliance
requirement for the client, not a preference.

## What it contains

```
app/
  main.py              FastAPI app — POST /v1/reports/analyze
  pipeline/
    segmentation.py     Classifies each page region as table / paragraph / header
    table_extraction.py Structured OCR extraction of table regions
    line_assembly.py    Reassembles OCR text lines within a region
    row_parsing.py       Parses rows and routes them (numeric vs qualitative vs narrative)
    name_matching.py    SapBERT embedding match: raw test name -> clinic's canonical name
    units.py             Unit normalization before any range comparison
    printed_ranges.py   Extracts the reference range printed on the report itself
    flagging.py          Deterministic normal/abnormal/critical decision, with source authority
    conclusions.py       Verbatim narrative reproduction (see D12 in docs/DECISIONS.md)
  qa.py                  Lookup-based Q&A over an already-analyzed report; refuses rather than guessing
  schemas.py             Pydantic output contract
  config.py               All tunables, as env vars with the reasoning for each default
dashboard/
  app.py                  Streamlit QA tool: upload a PDF, see the same JSON the client would get
tools/
  measure_accuracy.py     Scores a response against a hand-transcribed answer key
  render_page.py           Renders a PDF page to an image, for building answer keys by eye
tests/
  ground_truth/            Hand-transcribed answer keys (test names/values only — no patient data)
docs/
  PRD.md                    Product requirements
  PIPELINE.md               How each stage works, file by file
  DECISIONS.md              Fifteen numbered design decisions (D1-D15) and why each was made
  ACCURACY.md                How accuracy is measured, and the current numbers (below)
  REAL_REPORT_FINDINGS.md     What running against real reports actually found, and how it changed the design
  CHANGELOG.md                 Chronological log of what shipped
data/
  reference_ranges.sample.csv  Example clinic reference-range file (the real one is clinic-supplied)
  general_ranges.md              Last-resort general ranges, used only when nothing clinic- or report-specific exists
```

`Reports/` (real patient PDFs used for measurement) is gitignored and never committed —
the device printouts carry unredacted patient names. The answer keys in
`tests/ground_truth/` are transcribed from those PDFs but contain no patient-identifying
fields, only test names and numbers.

## Results

Measured 2026-08-19 against all three real pathology reports (27 pages, 211 rows),
scored against a hand-transcribed answer key — not against the pipeline's own OCR
output, which would just confirm its own mistakes:

| | Result |
|---|---|
| Pages accounted for | 27 / 27 |
| Rows found | 210 / 211 — **99.5%** |
| Test name exact | 210 / 210 — **100%** |
| Observed value exact | 210 / 210 — **100%** |
| Unit exact | 115 / 115 — **100%** |
| Printed reference range reproduced | 117 / 121 — **96.7%** |
| Bracketed secondary figures kept | 15 / 15 — **100%** |

Every value, unit and test name across all 27 pages is character-for-character correct,
read from image-only scans. The five remaining gaps (one unextracted row, four printed
ranges not fully merged) are itemized with cause in
[docs/ACCURACY.md](docs/ACCURACY.md#the-five-outstanding-items).

The narrative-summarization model was removed after measurement showed it produced two
wrong summaries out of two, both at self-reported confidence 1.0 — a model that rewords
can't satisfy a word-for-word accuracy rule. Removing it also dropped API startup from
~90s to 16s and a 2-page analyze call from 69s to 28s. Printed prose is now reproduced
verbatim instead. Full reasoning in [docs/DECISIONS.md](docs/DECISIONS.md) (D12).

## Setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

This installs Docling (layout + OCR + table structure), the SapBERT test-name-matching
model, PyTorch, and FastAPI. Everything runs on CPU — no GPU is required, and hardware
is deliberately kept CPU-only so extraction stays deterministic (D7 in
[docs/DECISIONS.md](docs/DECISIONS.md)).

Run the API:

```bash
uv run uvicorn app.main:app
```

Point a clinic reference-range CSV at it (defaults to
`data/reference_ranges.sample.csv` if unset):

```bash
export MEDOCR_REFERENCE_FILE=/path/to/clinic_ranges.csv   # optional
```

Send a report:

```bash
curl -X POST http://localhost:8000/v1/reports/analyze \
  -F "clinic_id=demo" \
  -F "sex=male" \
  -F "file=@/path/to/report.pdf;type=application/pdf"
```

`sex` is optional but several printed ranges are sex-branched (`12-14 (F) 14-18 (M)`);
without it those rows are left unmatched rather than guessed, since the patient block is
redacted on every page.

Run the QA dashboard alongside it:

```bash
uv run --group dashboard streamlit run dashboard/app.py
```

## Testing

```bash
uv run pytest
```

To re-measure accuracy against the answer keys:

```bash
uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json \
    --api http://localhost:8000 --sex male --save-response run.json
```

## Further reading

- [docs/PRD.md](docs/PRD.md) — problem statement, user stories, scope
- [docs/PIPELINE.md](docs/PIPELINE.md) — how each pipeline stage works
- [docs/DECISIONS.md](docs/DECISIONS.md) — every non-obvious design decision and why
- [docs/ACCURACY.md](docs/ACCURACY.md) — full accuracy methodology and history
- [docs/REAL_REPORT_FINDINGS.md](docs/REAL_REPORT_FINDINGS.md) — what real reports broke and how the design responded
- [docs/CHANGELOG.md](docs/CHANGELOG.md) — chronological build log
