"""Turns one page's text items into result rows, prose blocks, and accounted-for drops.

This is the text-side counterpart to [table_extraction](table_extraction.py). Items are
first reassembled into printed lines, then each line is classified: result lines become
`RawResultRow`s, runs of prose lines are rejoined into `ProseBlock`s for the narrative
pipeline, section headers update the section carried onto later rows, and everything else
is returned as a `DroppedLine` naming why it was dropped -- so the response can account for
every line on the page instead of quietly discarding it.
"""

import re

from docling_core.types.doc.document import TextItem

from app.pipeline import row_parsing
from app.pipeline.line_assembly import AssembledLine, assemble_lines
from app.pipeline.rows import DroppedLine, ProseBlock, RawResultRow

# A parenthesised qualifier printed on its own line, directly under the row it belongs to.
# `TSH (THYROID STIMULATING HORMONE)` is followed by `(Ultra High Sensitive)`, which is part of
# the test's printed name -- previously dropped as noise, losing half the name. Digits and
# nested brackets are excluded so a bracketed measurement can never be swallowed this way.
#
# **Two or more words is required**, because a single parenthesised word beneath a value is a
# verdict about that value, not part of the name: the reticulocyte row prints `1.10 %` with
# `(Normal)` on the line below, and appending that produced the test name
# "Reticulocytes (Normal)". A multi-word parenthetical under a name qualifies the name; a
# one-word one annotates the result.
_NAME_CONTINUATION_RE = re.compile(r"^\(\s*[^()\d]{2,60}\s*\)$")


def _is_name_continuation(text: str) -> bool:
    if not _NAME_CONTINUATION_RE.match(text):
        return False
    return len(text.strip("() ").split()) >= 2


def _follows_last_row(rows: list[RawResultRow], anchor: int | None, line: AssembledLine) -> bool:
    """True when `line` is printed directly beneath the most recent result row's last line.

    Both continuation rules below rely on adjacency: a fragment belongs to the row above it
    only if it was printed immediately under it. Anything further down the page is a line of
    its own, whatever its shape.
    """
    return bool(rows) and anchor is not None and line.line_index == anchor + 1


def _flush(run: list[AssembledLine]) -> ProseBlock | None:
    if not run:
        return None
    boxes = [line.bbox for line in run if line.bbox]
    bbox = (
        [
            min(b[0] for b in boxes),
            max(b[1] for b in boxes),
            max(b[2] for b in boxes),
            min(b[3] for b in boxes),
        ]
        if boxes
        else None
    )
    return ProseBlock(
        text=" ".join(line.text for line in run),
        page=run[0].page,
        line_index=run[0].line_index,
        bbox=bbox,
    )


def extract_rows(
    text_items: list[TextItem], page: int
) -> tuple[list[RawResultRow], list[ProseBlock], list[DroppedLine]]:
    rows: list[RawResultRow] = []
    prose_blocks: list[ProseBlock] = []
    dropped: list[DroppedLine] = []
    section: str | None = None
    prose_run: list[AssembledLine] = []
    # The last line consumed by the most recent result row -- its own line, or the last
    # continuation line appended to it. Tracked separately from the row's `line_index` so a
    # ladder printed across several lines keeps being collected, while the row's recorded
    # `SourceLocation` still points at the line the result itself was printed on.
    anchor: int | None = None

    def end_prose_run() -> None:
        block = _flush(prose_run)
        if block is not None:
            prose_blocks.append(block)
        prose_run.clear()

    for line in assemble_lines(text_items, page):
        kind, parsed = row_parsing.classify(line.text, line.labels)

        # Continuations are tested before the line is classified into a pipeline, because a
        # band read on its own is *mis*classified rather than merely unclassified: `14-18 (M)`
        # carries no lowercase letters so it reads as a section heading, which then gets pinned
        # onto every row beneath it, and `Border Line 4.0 - 10.0` has four words so it reads as
        # prose and is reported as a narrative finding. Both are the same printed range as the
        # row above, so neither is a line of its own.
        #
        # Adjacency is to the row's last consumed line, so a ladder printed across five lines is
        # collected whole. Only a row that *already* carries a printed range is extended -- that
        # is the safety property: a band can be added to a ladder the report printed, never
        # invented for a row that printed no range at all.
        if kind != "result" and _follows_last_row(rows, anchor, line):
            if _is_name_continuation(line.text.strip()):
                rows[-1].raw_name = f"{rows[-1].raw_name} {line.text.strip()}"
                anchor = line.line_index
                continue
            if rows[-1].printed_range_text and row_parsing.is_range_continuation(line.text):
                rows[-1].printed_range_text = f"{rows[-1].printed_range_text} {' '.join(line.text.split())}"
                anchor = line.line_index
                continue

        if kind == "prose":
            prose_run.append(line)
            continue

        end_prose_run()

        if kind != "result" or parsed is None:
            if kind == "section_header":
                section = line.text
            dropped.append(
                DroppedLine(text=line.text, reason=kind, page=page, line_index=line.line_index, bbox=line.bbox)
            )
            continue

        rows.append(
            RawResultRow(
                raw_name=parsed.name,
                raw_value_text=parsed.value_text,
                value_kind=parsed.value_kind,
                raw_unit_text=parsed.unit_text,
                printed_range_text=parsed.printed_range_text,
                secondary_value_text=parsed.secondary_value_text,
                page=page,
                origin="line",
                line_index=line.line_index,
                bbox=line.bbox,
                section=section,
            )
        )
        anchor = line.line_index

    end_prose_run()
    return rows, prose_blocks, dropped
