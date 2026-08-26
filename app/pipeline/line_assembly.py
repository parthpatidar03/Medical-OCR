"""Rebuilds visual text lines from Docling's per-region text items.

Docling emits one `TextItem` per detected text region, and on the real reports a single
printed line arrives split across several of them: the borderless three-column lab layout
yields `Protein` and `: Nil` as separate items, while other pages return the whole line
(`HEMOGLOBIN 12.00 g/dl. 12-14(F) 14-18 (M)`) as one item. Downstream parsing needs the
printed line, not Docling's region split, so items are regrouped by vertical position and
ordered left to right.

Grouping is on the y-axis only: two items belong to the same line when their bounding
boxes overlap vertically by more than `LINE_OVERLAP_RATIO` of the shorter box. That
tolerates the small baseline jitter OCR produces without merging adjacent printed lines.
"""

from dataclasses import dataclass, field

from docling_core.types.doc.document import TextItem

# Fraction of the shorter box's height that must overlap for two items to count as the
# same printed line. Measured against the real corpus: same-line fragments overlap by
# >0.8, consecutive lines by <0.2, so anything in the middle of that gap works.
LINE_OVERLAP_RATIO = 0.5


@dataclass
class AssembledLine:
    text: str
    page: int
    line_index: int
    bbox: list[float] | None
    labels: list[str] = field(default_factory=list)
    items: list[TextItem] = field(default_factory=list)


def _vertical_span(item: TextItem) -> tuple[float, float] | None:
    """Returns (bottom, top) in Docling's bottom-left origin coordinates."""
    if not item.prov:
        return None
    bbox = item.prov[0].bbox
    return (min(bbox.t, bbox.b), max(bbox.t, bbox.b))


def _horizontal_start(item: TextItem) -> float:
    return item.prov[0].bbox.l if item.prov else 0.0


def _overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    overlap = min(a[1], b[1]) - max(a[0], b[0])
    if overlap <= 0:
        return False
    shorter = min(a[1] - a[0], b[1] - b[0])
    return shorter <= 0 or (overlap / shorter) >= LINE_OVERLAP_RATIO


def _union_bbox(items: list[TextItem]) -> list[float] | None:
    boxes = [item.prov[0].bbox for item in items if item.prov]
    if not boxes:
        return None
    return [
        min(b.l for b in boxes),
        max(b.t for b in boxes),
        max(b.r for b in boxes),
        min(b.b for b in boxes),
    ]


def assemble_lines(text_items: list[TextItem], page: int) -> list[AssembledLine]:
    """Regroups one page's text items into printed lines, top to bottom."""
    positioned = [(item, _vertical_span(item)) for item in text_items if (item.text or "").strip()]

    groups: list[list[TextItem]] = []
    spans: list[tuple[float, float]] = []
    for item, span in positioned:
        if span is None:
            # No provenance: it cannot be placed on a line, so it stands alone rather
            # than being silently attached to whichever group happens to be open.
            groups.append([item])
            spans.append((-1.0, -1.0))
            continue
        for idx, existing in enumerate(spans):
            if existing != (-1.0, -1.0) and _overlaps(span, existing):
                groups[idx].append(item)
                lo = min(existing[0], span[0])
                hi = max(existing[1], span[1])
                spans[idx] = (lo, hi)
                break
        else:
            groups.append([item])
            spans.append(span)

    ordered = sorted(
        zip(groups, spans),
        key=lambda pair: (-pair[1][1], _horizontal_start(pair[0][0])),
    )

    lines: list[AssembledLine] = []
    for line_index, (items, _span) in enumerate(ordered):
        ordered_items = sorted(items, key=_horizontal_start)
        text = " ".join((item.text or "").strip() for item in ordered_items).strip()
        text = " ".join(text.split())
        if not text:
            continue
        lines.append(
            AssembledLine(
                text=text,
                page=page,
                line_index=line_index,
                bbox=_union_bbox(ordered_items),
                labels=[str(item.label) for item in ordered_items],
                items=ordered_items,
            )
        )
    return lines
