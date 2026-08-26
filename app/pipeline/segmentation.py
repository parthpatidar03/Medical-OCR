"""Layout segmentation stage.

Docling runs a real deterministic layout-analysis model plus TableFormer for table
structure and OCR for image-only pages. This stage drives it and hands downstream stages
one bundle per page: the page's tables, and *all* of its text items.

Two things changed after measuring the real corpus, both recorded in
docs/DECISIONS.md:

**Conversion is per page, not per document.** A single `convert()` call over a 29-page
report exhausted memory partway through and returned nothing at all for every page after
the failure -- the response looked complete while a third of the report had never been
read. Converting one page per call bounds that blast radius to the page, costs no measured
extra time, and every page's outcome is recorded in `page_outcomes` so a failure is
reported rather than silently omitted.

**Text items are no longer filtered by label here.** Routing on Docling's label meant
five of nine pathology pages -- the complete blood count among them -- bypassed result
extraction entirely, because the same lab template is classified as a table on some pages
and as loose text on others. All text items now pass through, and
[row_parsing](row_parsing.py) decides what each printed line is by its content shape.
"""

import traceback
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.document import TableItem, TextItem

from app.config import OCR_FORCE_FULL_PAGE, OCR_LANG


@dataclass
class PageOutcome:
    page: int
    status: str  # "ok" | "failed"
    error: str | None = None


@dataclass
class SegmentedPage:
    page: int
    tables: list[TableItem] = field(default_factory=list)
    text_items: list[TextItem] = field(default_factory=list)


@dataclass
class SegmentedDocument:
    pages: list[SegmentedPage]
    page_outcomes: list[PageOutcome]

    @property
    def tables(self) -> list[TableItem]:
        return [table for page in self.pages for table in page.tables]

    @property
    def failed_pages(self) -> list[PageOutcome]:
        return [outcome for outcome in self.page_outcomes if outcome.status != "ok"]


def build_converter() -> DocumentConverter:
    pipeline_options = PdfPipelineOptions(do_ocr=True, do_table_structure=True)
    pipeline_options.ocr_options = RapidOcrOptions(
        force_full_page_ocr=OCR_FORCE_FULL_PAGE,
        lang=OCR_LANG,
    )
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)})


def count_pages(pdf_path: Path) -> int:
    document = pypdfium2.PdfDocument(str(pdf_path))
    try:
        return len(document)
    finally:
        document.close()


def segment_document(pdf_path: Path, converter: DocumentConverter) -> SegmentedDocument:
    total_pages = count_pages(pdf_path)
    pages: list[SegmentedPage] = []
    outcomes: list[PageOutcome] = []

    for page_no in range(1, total_pages + 1):
        try:
            result = converter.convert(pdf_path, page_range=(page_no, page_no))
        except Exception as exc:  # noqa: BLE001 - one page must not take the report down
            outcomes.append(
                PageOutcome(
                    page=page_no,
                    status="failed",
                    error=f"{type(exc).__name__}: {exc}".strip() or traceback.format_exc(limit=1),
                )
            )
            continue

        document = result.document
        pages.append(
            SegmentedPage(
                page=page_no,
                tables=list(document.tables),
                text_items=[item for item in document.texts if (item.text or "").strip()],
            )
        )
        outcomes.append(PageOutcome(page=page_no, status="ok"))

    return SegmentedDocument(pages=pages, page_outcomes=outcomes)
