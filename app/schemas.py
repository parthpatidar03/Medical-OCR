from typing import Literal

from pydantic import BaseModel

Flag = Literal["normal", "abnormal", "critical", "unmatched"]
Status = Literal["ok", "uncertain"]
ValueKind = Literal["numeric", "qualitative"]
NarrativeKind = Literal["conclusion", "note", "other"]
RangeSource = Literal["report", "clinic", "general"]
PageStatus = Literal["ok", "failed"]


class ReferenceRange(BaseModel):
    # A one-sided range is normal on real reports ("Below 150", "More than 40"), so both
    # bounds are optional.
    low: float | None = None
    high: float | None = None
    critical_low: float | None = None
    critical_high: float | None = None
    # Which authority produced this range. The report's own printed range is preferred; see
    # D2 in docs/DECISIONS.md, reversed 2026-08-19. Critical thresholds only ever come from
    # the clinic, because no report prints them.
    source: RangeSource = "report"
    # The range exactly as printed on the report, when that is the source.
    text: str | None = None


class SourceLocation(BaseModel):
    page: int
    table_index: int | None = None
    row_index: int | None = None
    paragraph_index: int | None = None
    # Index of the reassembled printed line, for results found outside a detected table.
    line_index: int | None = None
    bbox: list[float] | None = None


class PageResult(BaseModel):
    """Per-page conversion outcome, so a page that failed is named rather than omitted."""

    page: int
    status: PageStatus
    error: str | None = None
    result_count: int = 0
    dropped_line_count: int = 0


class DroppedLineResult(BaseModel):
    """A printed line that carried no result, with the reason it was not used."""

    text: str
    reason: str
    source: SourceLocation


class TableResult(BaseModel):
    raw_test_name: str
    matched_canonical_name: str | None
    raw_value_text: str
    value: float | None
    value_kind: ValueKind = "numeric"
    # Exactly what OCR produced, kept for traceability even when it misread a character.
    raw_unit_text: str | None
    # The unit as printed on the report. Identical to `raw_unit_text` except where OCR made a
    # stable, unambiguous misreading that could be restored to a unit already in the
    # vocabulary -- `IU/1` back to `IU/l`. Never applied to a value; a misread digit in a
    # measurement is surfaced, never guessed at.
    printed_unit_text: str | None = None
    # The bracketed second figure some rows print beside the value: the differential rows
    # print `64 % ( 4736 )`, a percentage and its absolute count. Both are on the paper.
    secondary_value_text: str | None = None
    normalized_value: float | None
    normalized_unit: str | None
    # The authority actually used to produce `flag`.
    reference_range: ReferenceRange | None
    # The range as printed on the report, verbatim, whether or not it produced the flag. The
    # output must reproduce what is on the paper even where another authority judged the row,
    # so a client can always show the doctor the range their report actually carries.
    printed_range_text: str | None = None
    # The clinic's range for this test when it declares one, so it stays visible rather than
    # disappearing whenever the report's own range takes precedence.
    clinic_range: ReferenceRange | None = None
    # Where the report prints labelled bands instead of one range (`Low Risk : < 1.3 ...`), the
    # band this value falls in, copied verbatim. Only set when the bands partition the value axis
    # so exactly one can contain the value. Never converted into a flag: every value sits inside
    # its own band, and reading a verdict out of a risk label is the clinician's call.
    matched_tier: str | None = None
    flag: Flag
    confidence: float
    status: Status
    # Why this row is flagged the way it is, when that needs explaining (unmatched rows,
    # assumed units, fallback ranges).
    reason: str | None = None
    # The report's own section heading above this row ("COMPLETE BLOOD COUNT").
    section: str | None = None
    source: SourceLocation


class NarrativeResult(BaseModel):
    """Printed prose, reproduced exactly as printed.

    This used to carry a model-written `summary`, a model-judged `clinically_notable` and the
    model's self-reported `confidence`. All three are gone: a summarizer rewords, and the rule
    is word-for-word or nothing. See `conclusions.py` for the measurement that settled it.
    """

    # The prose exactly as printed, heading included. Never reworded, never shortened.
    text: str
    # The heading this block was printed under (`IMPRESSION`, `Remark`), when it had one.
    label: str | None = None
    # `conclusion` for the report's own interpretation, `note` for supporting commentary,
    # `other` for prose printed under no heading. Metadata about `text`, never a substitute
    # for it -- a client should surface conclusions first, not discard the rest.
    kind: NarrativeKind = "other"
    status: Status = "ok"
    source: SourceLocation


class AnalyzeResponse(BaseModel):
    clinic_id: str
    report_id: str
    table_results: list[TableResult]
    narrative_results: list[NarrativeResult]
    pages: list[PageResult]
    dropped_lines: list[DroppedLineResult]
    warnings: list[str]
