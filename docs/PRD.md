# PRD: Medical Report OCR & Comprehension Service

## Problem Statement

Doctors receive medical reports (lab panels like CBC/lipid profile/KFT/LFT/thyroid, and narrative reports like X-ray/radiology findings or discharge summaries) as scanned PDFs. Reading every report in full to find the handful of values or findings that actually need attention is slow and error-prone — an abnormal value or a concerning phrase buried in a dense table or a long paragraph is easy to miss under time pressure. Doctors need the important parts of a report surfaced to them directly, without having to read the whole document first, while still being able to trust that nothing was hidden or silently missed.

## Solution

A locally-hosted, open-source-only backend service that a client's existing clinic application calls with a scanned report PDF, and which returns a structured, source-traceable analysis:

- **Tabular data** (lab panels): OCR extracts each test name, value, and unit; each test name is normalized against a clinic-provided canonical reference list (~100–150 entries) using a small local medical NER model; the value is compared against that entry's defined range and deterministically flagged (e.g. normal / red-zone).
- **Narrative text** (radiology findings, discharge notes): a local open-weight LLM produces a concise summary highlighting anything clinically notable.
- Every flag and every summary claim is traceable back to the exact table cell or paragraph it came from, and anything the system can't confidently extract, match, or interpret is explicitly marked "uncertain — verify manually" rather than omitted or guessed at.
- The service never renders anything to the doctor itself — it returns structured JSON that the client's existing application displays, keeping the two systems decoupled.

Phase 1 covers text extraction and comprehension only — no interpretation of raw imaging (X-ray/CT/MRI films). Everything runs on a locally hosted server, using open-source models only, with no third-party API calls and no report data leaving the network.

## User Stories

1. As a doctor, I want the report's abnormal values highlighted, so that I can focus on what needs attention instead of reading every row of a lab panel.
2. As a doctor, I want a concise summary of narrative findings (e.g. X-ray report text), so that I don't have to read the full paragraph to know if something is concerning.
3. As a doctor, I want every flagged value linked back to exactly where it appeared in the source report, so that I can verify it myself before acting on it.
4. As a doctor, I want every AI-generated summary sentence traceable to the source text it was derived from, so that I never have to blindly trust a paraphrase.
5. As a doctor, I want to be told explicitly when the system is uncertain about an extracted value or a summarized finding, so that I know exactly what to double-check myself.
6. As a doctor, I want the original full report text always available alongside the AI output, so that the AI is assistance, not a replacement for reading the report.
7. As a doctor, I want test values compared against my clinic's own defined reference ranges, so that flags reflect the ranges we actually use rather than a generic default.
8. As a doctor, I want a test named "Hb", "HGB", or "Haemoglobin" on different lab printouts to all be recognized as the same test, so that flagging works regardless of which lab's format I'm looking at.
9. As a doctor, I want to know when a test on a report couldn't be matched to any known reference range, so that I know to check it manually instead of assuming it was silently fine.
10. As clinic staff, I want to submit a scanned report PDF and receive a structured analysis back, so that I can pass the result on to the doctor without manual data entry.
11. As clinic staff, I want the system to handle a report containing both tables and narrative paragraphs in a single PDF, so that I don't have to split or pre-sort documents before submitting them.
12. As the client application, I want a single well-defined request-response API (PDF in, structured JSON out), so that I can integrate this service without needing to understand its internal pipeline.
13. As the client application, I want the response to include per-item confidence, so that I can choose how to visually distinguish high-confidence flags from ones that need manual review.
14. As the company operating this service, I want patient/report data scoped by a clinic identifier from day one, so that a single-clinic deployment today can become a multi-tenant deployment later without a data-model rewrite.
15. As the company operating this service, I want all processing (OCR, entity matching, summarization) to run on infrastructure we host, using open-source models, so that no patient data or report content is sent to a third-party API.
16. As a developer extending this system, I want the reference-range list to be a swappable input (a file/table the clinic provides), so that different clinics can supply their own ranges without code changes.
17. As a developer extending this system, I want table-region and narrative-region processing to be clearly separated pipelines behind one segmentation step, so that adding a new report type or model later doesn't require touching the other pipeline.
18. As a developer testing this system, I want to validate correctness by feeding a report PDF into the API and checking the returned JSON against the report's real values, so that accuracy can be verified without instrumenting internal pipeline stages.

## Implementation Decisions

- **Scope (phase 1)**: text-based report analysis only. No interpretation of raw X-ray/CT/MRI image files — only the text of reports (including radiologists' written findings). Raw imaging interpretation is an explicit future phase, contingent on phase-1 extraction proving accurate.
- **Report types in scope**: both tabular/numeric reports (CBC, lipid profile, LFT, KFT, thyroid panel, etc.) and narrative reports (radiology findings, discharge summaries), including single PDFs that mix both.
- **Pipeline architecture**: a single deterministic **layout segmentation stage** runs first on each page, classifying regions as table / paragraph / header. Each region is then routed to exactly one of two pipelines:
  - **Table pipeline**: structured OCR extraction (test name, value, unit) → test-name normalization against the canonical reference list via a local medical NER model → deterministic comparison against the matched entry's range → flag (e.g. normal / abnormal / critical) with a confidence score.
  - **Narrative pipeline**: extracted paragraph text → local LLM summarization, producing a concise, clinically-relevant summary.
- **OCR / table extraction**: local, open-source, layout-aware extraction (e.g. Docling or PaddleOCR's PP-Structure) as the primary path; a vision-language model (e.g. Qwen2.5-VL) as a fallback for scans the structured extractor can't parse cleanly.
- **Narrative comprehension model**: a general-purpose open-weight LLM (e.g. Qwen2.5-Instruct or a distilled DeepSeek-R1), quantized, sized to whatever hardware tier is ultimately provisioned. A general strong model is preferred over a niche medical fine-tune for the summarization task itself.
- **Test-name normalization**: a local, small, purpose-built medical NER model (OpenMed) maps OCR-extracted test names (including abbreviations and phrasing variants) to entries in the clinic-provided canonical reference list. This replaces a hand-maintained alias/synonym table.
- **Reference ranges**: sourced from a clinic-provided master file (~100–150 defined entries), not extracted from the report itself. The matching/flagging logic treats this file as the source of truth. Values are unit-normalized before comparison against a range.
- **Unmatched/uncertain handling**: any test value that can't be confidently matched to a canonical reference entry, and any narrative content the summarization model is not confident about, is surfaced in the output as explicitly unmatched/uncertain rather than omitted or flagged with false confidence.
- **Trust/safety model**: the system never returns a summary or flag set without also preserving a traceable link back to the exact source location (table cell or paragraph) it was derived from. This is a hard constraint on the output contract, not just a UI convention — the client application depends on this data being present to render it faithfully.
- **Output contract**: a single request-response API. Request: a scanned report PDF. Response: structured JSON containing extracted table values with matched canonical name, unit-normalized value, flag status, and confidence; narrative summaries with source traceability and confidence; and any unmatched/uncertain items called out explicitly. The service does not render UI or store presentation state — the client's existing application owns display.
- **Tenancy**: single-tenant usage for the first client, but every persisted record (reports, patients, results) carries a clinic/tenant identifier from the start, so onward multi-tenant SaaS deployment does not require a data-model migration. Multi-tenant infrastructure (tenant admin, billing, isolation hardening) is explicitly not built until a second clinic is actually onboarded.
- **Deployment**: locally hosted on infrastructure owned by the operating company/clinic (not per-doctor machines, not a public cloud API). All models (OCR, NER, LLM) run locally; no report content or patient data is sent to any third-party service. Hardware sizing (GPU tier) is deferred until model selection is finalized and validated against real report samples.

## Testing Decisions

- **Primary seam**: the API contract itself (PDF request in, structured JSON response out). Tests submit a real or representative report PDF and assert on the shape and correctness of the returned JSON — matched test names, flag correctness against known values, presence of confidence scores, and correct marking of unmatched/uncertain items.
- Internal pipeline stages (layout segmentation, table extraction, narrative summarization, entity normalization) are implementation detail behind that one seam and are not independently unit-tested by default. If a specific internal stage proves to need isolated testing (e.g. OCR accuracy needs measuring independent of downstream flagging), that seam should be proposed and agreed explicitly before tests are written against it, rather than added ad hoc.
- Accuracy validation against real report samples (with known ground-truth values) should happen before this is trusted on live clinical reports; the exact validation dataset/process is not yet defined and is called out as an open item below.
- No test should assert against implementation internals (which model produced a result, internal function calls) — only against the documented output contract.

## Out of Scope

- Interpretation of raw imaging files (X-ray/CT/MRI images) — phase 1 is report text only.
- Multi-tenant infrastructure (tenant administration, billing, per-tenant isolation hardening) — designed for, not built, until a second clinic is onboarded.
- Any use of paid/cloud AI APIs — all models must run locally and be open-source.
- UI/rendering of results — owned entirely by the client's existing application, not this service.
- Automated diagnosis or treatment recommendations — the system flags and summarizes; it does not draw clinical conclusions.
- Reference range extraction from the report itself — ranges come only from the clinic-provided master file in phase 1.

## Further Notes

- **Open item — client app display capability**: it's not yet confirmed whether the client's existing application can render confidence-gated flags and source traceability the way this spec requires. This should be confirmed before the output contract is finalized, since the safety model (Q4 of the design discussion: never present AI output without traceability) depends on the consuming application actually surfacing it.
- **Open item — build order**: which report type (tabular vs narrative) gets built and validated first as a tracer-bullet slice has not been decided.
- **Open item — accuracy validation process**: how extraction/flagging/summarization accuracy will be measured and signed off before clinical use has not been decided.
- **Open item — hardware sizing**: GPU tier for the local server is intentionally deferred until model selection is validated against real report samples; entry estimate discussed was a single 24GB-VRAM-class GPU, to be confirmed.
- Issue tracker integration was not set up for this repo at spec time (`/setup-matt-pocock-skills` has not been run) — this document exists as a standalone file rather than a published, labeled ticket.
