"""Turns a Docling TableItem into result rows with source provenance.

Column roles (name / value / unit / reference range) are identified by header keyword
matching. Reports that don't expose a separate unit column have the unit split off the
value text by the same parser the text-line path uses, so a row means the same thing
whichever path found it.

Two shapes in the real corpus need explicit handling:

- **Reference-range column.** The lab prints its own range in a third column. It is
  captured here and used as a fallback authority when the clinic's file has no entry for
  the test (see docs/DECISIONS.md, D2).
- **Continuation rows.** `Total Calcium` prints `8.48 mg/dl` and `2.12 mmol/L` on two
  rows, the second with an empty name cell. The name carries forward rather than the row
  being dropped for having no name.
"""

from docling_core.types.doc.document import TableItem

from app.pipeline import printed_ranges, row_parsing
from app.pipeline.row_parsing import parse_result_line
from app.pipeline.rows import RawResultRow

_DIGIT_CHARS = set("0123456789")

NAME_HEADER_KEYWORDS = ["test", "investigation", "parameter", "component", "name"]
UNIT_HEADER_KEYWORDS = ["unit"]
VALUE_HEADER_KEYWORDS = ["value", "result", "observed", "reading"]
RANGE_HEADER_KEYWORDS = ["reference", "range", "normal value", "bio. ref"]


def _cell_text(cell) -> str:
    return cell.text.strip()


def _column_header_texts(grid: list[list]) -> tuple[list[str], int]:
    """Returns (header text per column, number of leading header rows)."""
    num_cols = len(grid[0]) if grid else 0
    headers = ["" for _ in range(num_cols)]
    num_header_rows = 0
    for row in grid:
        if not any(cell.column_header for cell in row):
            break
        num_header_rows += 1
        for j, cell in enumerate(row):
            text = _cell_text(cell)
            if text:
                headers[j] = f"{headers[j]} {text}".strip()
    return headers, num_header_rows


def _find_column(headers: list[str], keywords: list[str], exclude: set[int]) -> int | None:
    for idx, header in enumerate(headers):
        if idx in exclude:
            continue
        if any(kw in header.lower() for kw in keywords):
            return idx
    return None


def _split_value_and_unit(text: str) -> tuple[str, str | None, str | None, str | None]:
    """Splits a value cell into (value_text, unit, printed_range_text, secondary_value_text)."""
    parsed = parse_result_line(f"x {text}")
    if parsed is None:
        return text, None, None, None
    return parsed.value_text, parsed.unit_text, parsed.printed_range_text, parsed.secondary_value_text


def _resolve_by_shape(
    row: list, name_col: int, value_col: int | None, range_col: int | None
) -> tuple[int | None, int | None]:
    """Re-finds the value and range columns for one row by looking at what the cells contain.

    TableFormer sometimes emits a phantom extra column, which leaves the header labels and the
    data one column apart. On a real thyroid page the header read
    `Investigation | Observed value | Reference Range | ''` while every range sat in the
    *fourth* cell, and the TSH row's value sat in the third -- so ranges came back empty and
    the TSH row was dropped for having no value at all.

    The range is resolved first, as the rightmost range-shaped cell, because a range is far
    more recognisable than a value; the value is then the leftmost remaining cell carrying a
    digit. Re-resolution is triggered when the header-named range cell is empty **or does not
    look like a range at all** -- on the TSH row that cell held `63.20 μIU/ml.`, the value, and
    checking only for emptiness produced a row whose value and range were swapped. When no
    better candidate exists the header's choice is kept, so nothing is ever lost by trying.
    """
    texts = [_cell_text(cell) for cell in row]
    taken = {name_col}

    resolved_range = range_col
    header_range_text = texts[range_col] if range_col is not None and range_col < len(texts) else ""
    if not printed_ranges.looks_like_range(header_range_text):
        candidates = [
            idx for idx, text in enumerate(texts) if idx not in taken and printed_ranges.looks_like_range(text)
        ]
        if candidates:
            resolved_range = candidates[-1]
    if resolved_range is not None:
        taken.add(resolved_range)

    resolved_value = value_col
    if value_col is None or value_col >= len(texts) or not texts[value_col]:
        for idx, text in enumerate(texts):
            if idx in taken or not text:
                continue
            if _DIGIT_CHARS & set(text):
                resolved_value = idx
                break

    return resolved_value, resolved_range


def _bbox_to_list(bbox) -> list[float] | None:
    return [bbox.l, bbox.t, bbox.r, bbox.b] if bbox is not None else None


def table_bbox(table: TableItem) -> list[float] | None:
    return _bbox_to_list(table.prov[0].bbox) if table.prov else None


def flatten_cells(table: TableItem) -> str:
    """All of a table's cell text as one string, for reporting a table that yielded no rows."""
    grid = table.data.grid or []
    cells = [_cell_text(cell) for row in grid for cell in row]
    return " | ".join(cell for cell in cells if cell)


def extract_rows(table: TableItem, table_index: int, section: str | None = None) -> list[RawResultRow]:
    grid = table.data.grid
    if not grid:
        return []

    headers, num_header_rows = _column_header_texts(grid)

    name_col = _find_column(headers, NAME_HEADER_KEYWORDS, exclude=set())
    if name_col is None:
        name_col = 0

    unit_col = _find_column(headers, UNIT_HEADER_KEYWORDS, exclude={name_col})
    range_col = _find_column(headers, RANGE_HEADER_KEYWORDS, exclude={name_col} | ({unit_col} if unit_col is not None else set()))

    value_exclude = {name_col}
    if unit_col is not None:
        value_exclude.add(unit_col)
    if range_col is not None:
        value_exclude.add(range_col)
    value_col = _find_column(headers, VALUE_HEADER_KEYWORDS, exclude=value_exclude)
    if value_col is None:
        remaining = [i for i in range(len(headers)) if i not in value_exclude]
        value_col = remaining[0] if remaining else None

    page = table.prov[0].page_no if table.prov else -1
    table_bbox = table.prov[0].bbox if table.prov else None

    rows: list[RawResultRow] = []
    carried_name: str | None = None
    for row_idx, row in enumerate(grid[num_header_rows:]):
        if name_col >= len(row):
            continue

        raw_name = _cell_text(row[name_col])

        # A nameless row whose only content is a further band of the range printed on the
        # row above (creatinine's age table prints five bands, one per row) is a
        # continuation of that range, not a droppable empty row. Checked before the
        # dual-unit carry-forward below, because this row has nothing to carry forward --
        # unlike Total Calcium's second-unit row, it has no value of its own.
        #
        # Only a row that *already* carries a printed range is extended, so a band can
        # never be invented for a row that printed none -- same safety property as the
        # line-based path in line_rows.py.
        if not raw_name and rows and rows[-1].printed_range_text:
            row_text = " ".join(_cell_text(cell) for cell in row if _cell_text(cell))
            if row_text and row_parsing.is_range_continuation(row_text):
                rows[-1].printed_range_text = f"{rows[-1].printed_range_text} {row_text}"
                continue

        if raw_name:
            carried_name = raw_name
        else:
            # Continuation row of a dual-unit result: same test, second unit.
            raw_name = carried_name or ""
        if not raw_name:
            continue

        # Column roles are resolved per row, because a phantom column can leave the header
        # labels and the data one column apart for some rows and not others.
        row_value_col, row_range_col = _resolve_by_shape(row, name_col, value_col, range_col)
        if row_value_col is None or row_value_col >= len(row):
            continue

        value_cell = row[row_value_col]
        raw_value_full = _cell_text(value_cell)
        if not raw_value_full:
            continue

        printed_range_text = (
            _cell_text(row[row_range_col]) if row_range_col is not None and row_range_col < len(row) else None
        )

        if unit_col is not None and unit_col < len(row):
            raw_value_text: str | None = raw_value_full
            raw_unit_text = _cell_text(row[unit_col]) or None
            inline_range = None
            secondary_value_text = None
        else:
            raw_value_text, raw_unit_text, inline_range, secondary_value_text = _split_value_and_unit(raw_value_full)

        value_kind = "numeric"
        if raw_value_text is None or not any(ch.isdigit() for ch in raw_value_text):
            # Qualitative cell ("Absent", "Not Seen"): keep the cell text as the value.
            raw_value_text = raw_value_full
            raw_unit_text = None
            value_kind = "qualitative"
            secondary_value_text = None

        rows.append(
            RawResultRow(
                raw_name=raw_name,
                raw_value_text=raw_value_text,
                value_kind=value_kind,
                raw_unit_text=raw_unit_text,
                printed_range_text=printed_range_text or inline_range,
                secondary_value_text=secondary_value_text,
                page=page,
                origin="table",
                table_index=table_index,
                row_index=row_idx,
                bbox=_bbox_to_list(value_cell.bbox) or _bbox_to_list(table_bbox),
                section=section,
            )
        )

    return rows
