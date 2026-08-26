"""The one row shape both extraction paths produce.

A result row can be found two ways -- inside a Docling `TableItem`, or by parsing a
printed line that Docling labelled as loose text -- and downstream stages must not care
which. Both paths therefore emit `RawResultRow`, carrying the provenance needed to point
a doctor back at the exact place on the page the value came from.
"""

from dataclasses import dataclass


@dataclass
class RawResultRow:
    raw_name: str
    raw_value_text: str
    value_kind: str  # "numeric" | "qualitative"
    raw_unit_text: str | None
    printed_range_text: str | None
    page: int
    origin: str  # "table" | "line"
    table_index: int | None = None
    row_index: int | None = None
    line_index: int | None = None
    bbox: list[float] | None = None
    section: str | None = None
    # The bracketed second figure printed beside the value ("64 % ( 4736 )"). On the paper, so
    # it must reach the response rather than being stripped away with the unit.
    secondary_value_text: str | None = None


@dataclass
class DroppedLine:
    """A printed line that carried no result, kept so nothing vanishes unaccounted for."""

    text: str
    reason: str  # the classification that caused the drop
    page: int
    line_index: int
    bbox: list[float] | None = None


@dataclass
class ProseBlock:
    """Consecutive prose lines rejoined into one paragraph.

    A printed paragraph arrives as one line per rendered row of text, so runs of adjacent
    prose lines are rejoined before being reported, ending wherever any non-prose line (a
    heading, a result row) interrupts them. Without this, a sentence spanning three printed
    lines would be reported as three unrelated fragments -- and a heading like `IMPRESSION`
    would be separated from the conclusion beneath it.
    """

    text: str
    page: int
    line_index: int
    bbox: list[float] | None = None
