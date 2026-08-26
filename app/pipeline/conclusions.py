"""Narrative content, copied verbatim instead of summarized.

This replaces the local instruct model that used to paraphrase prose blocks. The reason is
the owner's accuracy rule: **only state something if it is a word-for-word match**, and a
summarizer's whole job is to reword. The two cannot both hold.

The measurement that settled it, on report 1 (see docs/ACCURACY.md): across nine pages the
model produced exactly two summaries and both were wrong, each at self-reported confidence
1.0 and each flagged clinically notable.

- `"The patient's blood glucose levels are recommended by both the American Diabetes
  Association 2021 and National Cholesterol Education Programme 2020."` -- a garbled reading
  of a guideline citation printed in the page footer. Not a finding at all.
- `"The urine was also examined for any abnormalities."` -- produced from the dangling column
  label `Urine also examined for`. Says nothing.

A confidence score that reads 1.0 while being wrong twice out of two is not a signal, so
there was nothing to salvage by tuning thresholds.

**What happens instead.** Printed prose is returned exactly as printed. Where the report
prints its own conclusion under a heading -- `IMPRESSION`, `ADVICE`, `REMARK` -- that heading
is reported alongside the text so a client can show conclusions prominently. The doctor who
wrote the conclusion already did the interpreting; nothing here rewrites it.

**Why every block is kept, not just the headed ones.** A heuristic that keeps only
conclusion-headed prose would have discarded `There is Lymphocytosis (High Lymphocytes)` from
report 2's smear page -- a genuine abnormal finding, printed with no heading and no test name
to attach it to. It survives only because prose is reproduced rather than filtered.
"""

import re
from dataclasses import dataclass

# Headings a report prints over its own interpretation. These carry the clinical payload, so a
# client should surface them first.
_CONCLUSION_HEADINGS = (
    "impression",
    "conclusion",
    "advice",
    "advise",
    "interpretation",
    "opinion",
    "summary",
    "recommendation",
    "recommendations",
    # On a radiology report FINDINGS carries the observations the impression is drawn from, so
    # it is clinical content rather than commentary about the report.
    "finding",
    "findings",
)

# Headings over supporting commentary: method statements, guideline citations, disclaimers.
_NOTE_HEADINGS = (
    "remark",
    "remarks",
    "note",
    "notes",
    "comment",
    "comments",
    "disclaimer",
    "method",
    "methodology",
    "technique",
    "history",
    "indication",
    "comparison",
    "instruction",
    "instructions",
)

_HEADING_RE = re.compile(
    r"^\s*(?P<label>[A-Za-z][A-Za-z /&-]{0,40}?)\s*[:\-–]\s*(?P<body>.*)$",
    re.DOTALL,
)

Kind = str  # "conclusion" | "note" | "other"


@dataclass(frozen=True)
class Conclusion:
    """One block of printed prose, reproduced exactly."""

    text: str
    label: str | None
    kind: Kind


def _classify_label(label: str) -> Kind | None:
    normalized = " ".join(label.split()).lower().rstrip("s")
    for heading in _CONCLUSION_HEADINGS:
        if normalized == heading.rstrip("s"):
            return "conclusion"
    for heading in _NOTE_HEADINGS:
        if normalized == heading.rstrip("s"):
            return "note"
    return None


def extract(text: str) -> Conclusion:
    """Reproduces one prose block, tagging the heading it was printed under.

    `text` is returned unchanged in every case, including the heading -- the point is that the
    output matches the page. `label` and `kind` are metadata *about* the text, never a
    replacement for it.
    """
    cleaned = " ".join(text.split())

    match = _HEADING_RE.match(cleaned)
    if match:
        kind = _classify_label(match.group("label"))
        if kind is not None and match.group("body").strip():
            return Conclusion(text=cleaned, label=" ".join(match.group("label").split()), kind=kind)

    return Conclusion(text=cleaned, label=None, kind="other")
