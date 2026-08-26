"""Tests for the two repairs that restore printed content OCR or TableFormer mangled.

Same seam justification as [test_row_parsing.py](test_row_parsing.py) and D11/D9 in
docs/DECISIONS.md: these are pure functions over a long tail of printed shapes, and reaching
them only through a PDF costs an OCR round trip per assertion.

Both repairs are only ever allowed to *recover* something that is printed. Neither may invent
content, and the tests below are mostly about pinning down that boundary.

Every case reproduces a shape observed in the real corpus with invented values, so no patient
data enters the repository.
"""

import pytest

from app.pipeline import conclusions, line_rows, table_extraction
from app.pipeline.units import repair_printed_unit


class TestConclusions:
    """Printed prose is reproduced, never reworded. `label` and `kind` are metadata about the
    text; the text itself always comes back whole."""

    @pytest.mark.parametrize(
        "text,label",
        [
            ("IMPRESSION - NEGATIVE FOR INDUCIBLE MYOCARDIAL ISCHEMIA", "IMPRESSION"),
            ("FINDINGS: There is a nodular opacity in the right upper lobe.", "FINDINGS"),
            ("Advice : Repeat after three months.", "Advice"),
        ],
    )
    def test_printed_conclusion_headings_are_recognised(self, text, label):
        result = conclusions.extract(text)
        assert result.kind == "conclusion"
        assert result.label == label
        assert result.text == text

    def test_commentary_headings_are_marked_as_notes(self):
        text = "Remark : Above values are Recommended for diabetes population - ADA 2021"
        result = conclusions.extract(text)
        assert result.kind == "note"
        assert result.label == "Remark"
        assert result.text == text

    @pytest.mark.parametrize(
        "text",
        [
            # A real abnormal finding printed with no heading and no test name to attach it to.
            # A heuristic that kept only headed prose would have discarded it.
            "There is Lymphocytosis (High Lymphocytes)",
            "The heart size is within normal limits.",
        ],
    )
    def test_unheaded_prose_is_still_reproduced(self, text):
        result = conclusions.extract(text)
        assert result.kind == "other"
        assert result.label is None
        assert result.text == text

    def test_text_is_never_shortened_or_reworded(self):
        text = (
            "FINDINGS: There is a 2.5 cm nodular opacity in the right upper lobe, suspicious "
            "for malignancy. Recommendation is made for a dedicated CT chest."
        )
        assert conclusions.extract(text).text == text

    def test_a_bare_heading_with_no_body_is_not_a_conclusion(self):
        """`IMPRESSION` alone carries nothing; treating it as a conclusion would surface an
        empty finding."""
        assert conclusions.extract("IMPRESSION :").kind == "other"


class TestUnitRepair:
    @pytest.mark.parametrize(
        "printed,expected",
        [
            # RapidOCR reads the letter l as the digit 1.
            ("mil1./Cu.mm.", "mill./Cu.mm."),
            ("IU/1", "IU/l"),
        ],
    )
    def test_known_misreadings_are_restored(self, printed, expected):
        assert repair_printed_unit(printed) == expected

    @pytest.mark.parametrize(
        "unit",
        [
            None,
            "",
            "%",
            "g/dl.",
            "fL",
            "Pg",
            "mg/dl",
            "mEq/L",
            "Thousands/Cu.mm.",
            # Digits that genuinely belong to the unit must survive untouched.
            "x10^3/uL",
            "x10^6/uL",
            "mL/min/1.73m2",
        ],
    )
    def test_legitimate_units_are_left_alone(self, unit):
        assert repair_printed_unit(unit) == unit

    def test_a_repair_that_is_not_a_known_unit_is_refused(self):
        """The guard that stops this inventing units. `1` here sits where a letter could go, but
        `qq/zz` is not a unit this module recognises, so the original is returned unchanged."""
        assert repair_printed_unit("qq/1") == "qq/1"


class _Cell:
    """Minimal stand-in for a Docling table cell."""

    def __init__(self, text: str):
        self.text = text
        self.column_header = False
        self.bbox = None


def _resolve(cells: list[str], name_col: int = 0, value_col: int | None = 1, range_col: int | None = 2):
    value_idx, range_idx = table_extraction._resolve_by_shape(
        [_Cell(text) for text in cells], name_col, value_col, range_col
    )
    return (
        cells[value_idx] if value_idx is not None and value_idx < len(cells) else None,
        cells[range_idx] if range_idx is not None and range_idx < len(cells) else None,
    )


class TestColumnResolution:
    """TableFormer emitted a phantom fourth column on a real thyroid page, leaving the header
    labels and the data one column apart. The header read
    `Investigation | Observed value | Reference Range | ''` while every range sat in the fourth
    cell -- and one row's value sat in the third, so that row was dropped for having no value.
    """

    def test_range_shifted_one_column_right_is_found(self):
        assert _resolve(["ANTI TPO (ANTI MICROSOMAL)", "2.00 Iu/mL", "", "Below 12"]) == (
            "2.00 Iu/mL",
            "Below 12",
        )

    def test_value_and_range_both_shifted_are_not_swapped(self):
        """The regression guard. Re-resolving only when the header cell is *empty* left this row
        with value and range exchanged, because the cell the header called "Reference Range"
        held `63.20 uIU/ml.` -- non-empty, but not a range."""
        assert _resolve(["TSH (...)", "", "63.20 uIU/ml.", "0.3 - 5.0"]) == (
            "63.20 uIU/ml.",
            "0.3 - 5.0",
        )

    @pytest.mark.parametrize(
        "cells,value,printed_range",
        [
            (["TRIGLYCERIDES", "263.00 mg/dl.", "Below 150"], "263.00 mg/dl.", "Below 150"),
            (
                ["HEMOGLOBIN", "12.00 g/dl.", "12-14 (F) 14-18 (M)"],
                "12.00 g/dl.",
                "12-14 (F) 14-18 (M)",
            ),
            (["M.C.H.C.", "33.33 g/dl.", "30-35"], "33.33 g/dl.", "30-35"),
        ],
    )
    def test_ordinary_three_column_rows_are_untouched(self, cells, value, printed_range):
        assert _resolve(cells) == (value, printed_range)

    @pytest.mark.parametrize(
        "cells",
        [
            ["B %", "40.90", ""],
            ["HOMA 2 IR", "2.43", ""],
            # A unit carrying digits must not be mistaken for the range.
            ["eGFR", "81.7 mL/min/1.73m2", ""],
        ],
    )
    def test_rows_printing_no_range_keep_their_value(self, cells):
        value, printed_range = _resolve(cells)
        assert value == cells[1]
        assert not printed_range

    def test_tiered_range_is_recognised_as_a_range(self):
        """`looks_like_range` is looser than `parse` on purpose: a tier ladder cannot be reduced
        to one pair of bounds, but it is still unmistakably the range column."""
        value, printed_range = _resolve(
            ["Fib-4", "0.9769", "Low Risk : < 1.3 Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62"]
        )
        assert value == "0.9769"
        assert printed_range.startswith("Low Risk")


class _Bbox:
    def __init__(self, top: float):
        self.l, self.r = 0.0, 100.0
        self.t, self.b = top, top - 8.0


class _Prov:
    def __init__(self, top: float):
        self.bbox = _Bbox(top)


class _TextItem:
    """Minimal stand-in for a Docling text item: one printed line, placed vertically."""

    def __init__(self, text: str, top: float, label: str = "text"):
        self.text = text
        self.prov = [_Prov(top)]
        self.label = label


def _page(lines: list[str]) -> tuple[list, list, list]:
    """Runs a page of printed lines through the line pipeline, top line first."""
    items = [_TextItem(text, top=1000.0 - index * 20.0) for index, text in enumerate(lines)]
    return line_rows.extract_rows(items, page=1)


class TestRangeContinuation:
    """Laddered ranges are printed one band per line, and each band after the first arrived as a
    line of its own with no test name and no value on it.

    Read alone those lines are unclassifiable, and they were being misfiled rather than dropped:
    `14-18 (M)` has no lowercase letters, so it was taken for a section heading and then pinned
    onto every row beneath it, and `Border Line 4.0 - 10.0` has four words, so it was taken for
    prose and reported as a narrative finding. Either way the band vanished from the range.

    Shapes below are the real corpus's, with invented values.
    """

    def test_second_sex_band_completes_the_range(self):
        rows, _prose, _dropped = _page(
            [
                "COMPLETE BLOOD COUNT",
                "HEMOGLOBIN 12.60 g/dl. 12-14(F)",
                "14-18 (M)",
                "TOTAL LEUCOCYTE COUNT 9200 /Cu.mm. 4000-11000",
            ]
        )
        assert [row.raw_name for row in rows] == ["HEMOGLOBIN", "TOTAL LEUCOCYTE COUNT"]
        assert rows[0].printed_range_text == "12-14(F) 14-18 (M)"

    def test_a_band_line_is_not_mistaken_for_a_section_heading(self):
        """The damaging half of the old behaviour: the band became the section carried onto every
        following row, so seven rows on the blood-count page were labelled `40-52 (M)`."""
        rows, _prose, _dropped = _page(
            [
                "COMPLETE BLOOD COUNT",
                "P.C.V. 36 % 35-40 (F)",
                "40-52 (M)",
                "M.C.V. 90.00 fL 76-96",
                "M.C.H. 31.50 Pg 27-32",
            ]
        )
        assert all(row.section == "COMPLETE BLOOD COUNT" for row in rows)

    def test_tier_band_is_not_reported_as_narrative(self):
        rows, prose, _dropped = _page(
            [
                "P.S.A. (PROSTATIC SPECIFIC ANTIGEN) 0.28 ng/ml. Normal Below 4.0",
                "Border Line 4.0 - 10.0",
            ]
        )
        assert rows[0].printed_range_text == "Normal Below 4.0 Border Line 4.0 - 10.0"
        assert prose == []

    def test_a_ladder_spanning_several_lines_is_collected_whole(self):
        """Creatinine prints five bands. Anchoring on the row's own line caught only the first
        continuation, so the last band was still lost."""
        rows, _prose, _dropped = _page(
            [
                "CREATININE 0.99 mg/dl. 0 - 1 Month 0.0 to 0.1",
                "1 - 12 Month 0.1 to 0.8",
                "1 - 16 Years 0.2 to 1.0",
                "Adult : Male 0.6 to 1.2",
                "Female 0.5 to 1.1",
            ]
        )
        assert len(rows) == 1
        assert rows[0].printed_range_text == (
            "0 - 1 Month 0.0 to 0.1 1 - 12 Month 0.1 to 0.8 1 - 16 Years 0.2 to 1.0 "
            "Adult : Male 0.6 to 1.2 Female 0.5 to 1.1"
        )

    def test_the_row_still_points_at_its_own_printed_line(self):
        """Continuations must not move the `SourceLocation`: it names where the *result* is
        printed, and the client app uses it to show the doctor the right line."""
        rows, _prose, _dropped = _page(
            [
                "HEMOGLOBIN 12.60 g/dl. 12-14(F)",
                "14-18 (M)",
            ]
        )
        assert rows[0].line_index == 0

    def test_a_range_is_never_invented_for_a_row_that_printed_none(self):
        """The safety boundary. `B %` prints no range at all, so a band-shaped line beneath it is
        not evidence of one -- it belongs to whatever follows, and is dropped with a reason."""
        rows, _prose, dropped = _page(
            [
                "B % 40.90",
                "14-18 (M)",
            ]
        )
        assert rows[0].printed_range_text is None
        assert any("14-18" in line.text for line in dropped)

    def test_a_real_row_beneath_a_row_is_not_swallowed(self):
        rows, _prose, _dropped = _page(
            [
                "HEMOGLOBIN 12.60 g/dl. 12-14(F)",
                "PLATELETS 176 Thousands/Cu.mm. 150-400",
            ]
        )
        assert [row.raw_name for row in rows] == ["HEMOGLOBIN", "PLATELETS"]
        assert rows[0].printed_range_text == "12-14(F)"

    def test_a_band_further_down_the_page_does_not_reach_back(self):
        rows, _prose, dropped = _page(
            [
                "HEMOGLOBIN 12.60 g/dl. 12-14(F)",
                "COMPLETE BLOOD COUNT",
                "14-18 (M)",
            ]
        )
        assert rows[0].printed_range_text == "12-14(F)"
        assert any("14-18" in line.text for line in dropped)


class _GridCell(_Cell):
    def __init__(self, text: str, column_header: bool = False):
        super().__init__(text)
        self.column_header = column_header


class _TableProv:
    def __init__(self, page_no: int):
        self.page_no = page_no
        self.bbox = None


class _TableData:
    def __init__(self, grid: list[list[_GridCell]]):
        self.grid = grid


class _FakeTable:
    """Minimal stand-in for a Docling TableItem: a grid of cells plus page provenance."""

    def __init__(self, grid: list[list[_GridCell]], page: int = 1):
        self.data = _TableData(grid)
        self.prov = [_TableProv(page)]


def _header_row(*texts: str) -> list[_GridCell]:
    return [_GridCell(text, column_header=True) for text in texts]


def _data_row(*texts: str) -> list[_GridCell]:
    return [_GridCell(text) for text in texts]


class TestTableRangeContinuation:
    """The table-pipeline counterpart to TestRangeContinuation: a row printed with no test name
    and no value of its own, carrying only a further band of the range above it. Real shape --
    2nd path page 8's creatinine table prints five age bands, one per row, and only the first
    continuation row was being merged; the rest were silently dropped for having no value."""

    def test_further_bands_are_merged_into_the_row_above(self):
        table = _FakeTable(
            [
                _header_row("Investigation", "Observed value", "Reference Range"),
                _data_row("CREATININE", "0.99 mg/dl.", "0 - 1 Month 0.0 to 0.1"),
                _data_row("", "", "1 - 12 Month 0.1 to 0.8"),
                _data_row("", "", "1 - 16 Years 0.2 to 1.0"),
                _data_row("", "", "Adult : Male 0.6 to 1.2"),
                _data_row("", "", "Female 0.5 to 1.1"),
            ]
        )
        rows = table_extraction.extract_rows(table, table_index=0)
        assert len(rows) == 1
        assert rows[0].printed_range_text == (
            "0 - 1 Month 0.0 to 0.1 1 - 12 Month 0.1 to 0.8 1 - 16 Years 0.2 to 1.0 "
            "Adult : Male 0.6 to 1.2 Female 0.5 to 1.1"
        )

    def test_a_genuine_dual_unit_continuation_row_is_not_mistaken_for_a_range_band(self):
        """Total Calcium prints its second unit on a nameless row that DOES carry its own
        value. That row must still become its own result, not be swallowed as a range band."""
        table = _FakeTable(
            [
                _header_row("Investigation", "Observed value", "Reference Range"),
                _data_row("Total Calcium", "8.48 mg/dl", "8.5-10.5"),
                _data_row("", "2.12 mmol/L", ""),
            ]
        )
        rows = table_extraction.extract_rows(table, table_index=0)
        assert len(rows) == 2
        assert rows[1].raw_name == "Total Calcium"
        assert rows[1].raw_value_text == "2.12"

    def test_a_band_row_is_not_invented_for_a_row_that_printed_no_range(self):
        table = _FakeTable(
            [
                _header_row("Investigation", "Observed value", "Reference Range"),
                _data_row("B %", "40.90", ""),
                _data_row("", "", "14-18 (M)"),
            ]
        )
        rows = table_extraction.extract_rows(table, table_index=0)
        assert len(rows) == 1
        assert rows[0].printed_range_text is None
