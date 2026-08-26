"""Orchestrates both pipelines from one per-page segmentation pass.

Per page:

- Every detected table becomes result rows (`table_extraction`).
- Every remaining printed line is classified by content shape (`line_rows`): result lines
  become rows on the same footing as table rows, and everything else is recorded as a
  dropped line with its reason.
- Lines classified as prose go to the narrative pipeline.

Result rows then run the shared path: name matching -> unit normalization -> flagging.
Nothing is discarded without appearing either in `table_results` or in `dropped_lines`,
and every page appears in `pages` whether it converted or not.
"""

import uuid
from pathlib import Path

from docling.document_converter import DocumentConverter

from app.config import NARRATIVE_MIN_CHARS
from app.pipeline import conclusions, flagging, line_rows, row_parsing, table_extraction, units
from app.pipeline.line_assembly import assemble_lines
from app.pipeline.name_matching import NameMatcher
from app.pipeline.rows import DroppedLine, ProseBlock, RawResultRow
from app.pipeline.segmentation import segment_document
from app.reference_data import CanonicalTest
from app.schemas import (
    AnalyzeResponse,
    DroppedLineResult,
    NarrativeResult,
    PageResult,
    ReferenceRange,
    SourceLocation,
    TableResult,
)


def _section_for_table(text_items, page: int) -> str | None:
    """The last section heading printed above the tables on this page."""
    for line in assemble_lines(text_items, page):
        kind, _parsed = row_parsing.classify(line.text, line.labels)
        if kind == "section_header":
            return line.text
    return None


def _source_for(row: RawResultRow) -> SourceLocation:
    return SourceLocation(
        page=row.page,
        table_index=row.table_index,
        row_index=row.row_index,
        line_index=row.line_index,
        bbox=row.bbox,
    )


def analyze_report(
    pdf_path: Path,
    clinic_id: str,
    converter: DocumentConverter,
    name_matcher: NameMatcher,
    canonical_tests: list[CanonicalTest],
    sex: str | None = None,
    general_table: dict | None = None,
) -> AnalyzeResponse:
    canonical_by_name = {t.name: t for t in canonical_tests}
    warnings: list[str] = []

    segmented = segment_document(pdf_path, converter)

    rows: list[RawResultRow] = []
    dropped: list[DroppedLine] = []
    prose_blocks: list[ProseBlock] = []
    per_page_counts: dict[int, tuple[int, int]] = {}

    for page in segmented.pages:
        page_rows: list[RawResultRow] = []
        section = _section_for_table(page.text_items, page.page)

        for table_index, table in enumerate(page.tables):
            table_rows = table_extraction.extract_rows(table, table_index, section=section)
            if not table_rows:
                # A table that produced nothing must still be visible. TableFormer
                # occasionally merges a one-result table's value into its header cell
                # ("Observed value.203.00 pg/ml"), which leaves no data row to read; the
                # cell text is surfaced as a dropped line so the content is reviewable
                # rather than silently absent.
                warnings.append(f"Table {table_index} on page {page.page} yielded no rows.")
                dropped.append(
                    DroppedLine(
                        text=table_extraction.flatten_cells(table),
                        reason="table_yielded_no_rows",
                        page=page.page,
                        line_index=-1,
                        bbox=table_extraction.table_bbox(table),
                    )
                )
            page_rows.extend(table_rows)

        line_result_rows, page_prose, page_dropped = line_rows.extract_rows(page.text_items, page.page)
        page_rows.extend(line_result_rows)

        # Prose blocks are the narrative pipeline's input. A block too short to be meaningful
        # narrative is accounted for as a dropped line rather than returned as content.
        for block in page_prose:
            if len(block.text) >= NARRATIVE_MIN_CHARS:
                prose_blocks.append(block)
            else:
                dropped.append(
                    DroppedLine(
                        text=block.text,
                        reason="prose_below_min_chars",
                        page=block.page,
                        line_index=block.line_index,
                        bbox=block.bbox,
                    )
                )

        dropped.extend(page_dropped)
        rows.extend(page_rows)
        per_page_counts[page.page] = (len(page_rows), len(page_dropped))

    if not rows:
        warnings.append("No result rows were extracted from this document.")
    for failure in segmented.failed_pages:
        warnings.append(f"Page {failure.page} could not be converted and contributed no results: {failure.error}")

    table_results: list[TableResult] = []
    for row in rows:
        matched_name, match_confidence = name_matcher.match(row.raw_name)
        canonical = canonical_by_name.get(matched_name) if matched_name else None
        result = flagging.evaluate(row, canonical, match_confidence, sex=sex, general_table=general_table)

        table_results.append(
            TableResult(
                raw_test_name=row.raw_name,
                matched_canonical_name=matched_name,
                raw_value_text=row.raw_value_text,
                value=result.value,
                value_kind=row.value_kind,
                raw_unit_text=row.raw_unit_text,
                printed_unit_text=units.repair_printed_unit(row.raw_unit_text),
                secondary_value_text=row.secondary_value_text,
                normalized_value=result.normalized_value,
                normalized_unit=result.normalized_unit,
                reference_range=ReferenceRange(**result.reference_range) if result.reference_range else None,
                printed_range_text=result.printed_range_text,
                clinic_range=ReferenceRange(**result.clinic_range) if result.clinic_range else None,
                matched_tier=result.matched_tier,
                flag=result.flag,
                confidence=result.confidence,
                status=result.status,
                reason=result.reason,
                section=row.section,
                source=_source_for(row),
            )
        )

    narrative_results: list[NarrativeResult] = []
    for index, line in enumerate(prose_blocks):
        printed = conclusions.extract(line.text)

        narrative_results.append(
            NarrativeResult(
                text=printed.text,
                label=printed.label,
                kind=printed.kind,
                # A verbatim copy has nothing to be uncertain about: no claim was inferred and
                # no wording was chosen. Whether the *content* is clinically important is the
                # doctor's call, which is exactly what this pipeline no longer pretends to make.
                status="ok",
                source=SourceLocation(
                    page=line.page,
                    paragraph_index=index,
                    line_index=line.line_index,
                    bbox=line.bbox,
                ),
            )
        )

    pages = [
        PageResult(
            page=outcome.page,
            status=outcome.status,
            error=outcome.error,
            result_count=per_page_counts.get(outcome.page, (0, 0))[0],
            dropped_line_count=per_page_counts.get(outcome.page, (0, 0))[1],
        )
        for outcome in segmented.page_outcomes
    ]

    return AnalyzeResponse(
        clinic_id=clinic_id,
        report_id=str(uuid.uuid4()),
        table_results=table_results,
        narrative_results=narrative_results,
        pages=pages,
        dropped_lines=[
            DroppedLineResult(
                text=line.text,
                reason=line.reason,
                source=SourceLocation(page=line.page, line_index=line.line_index, bbox=line.bbox),
            )
            for line in dropped
        ],
        warnings=warnings,
    )
