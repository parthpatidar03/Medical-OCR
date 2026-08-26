"""Tests for the chat lookup.

The property that matters most is the negative one: a question the report cannot answer must
come back unanswered, not answered with the nearest row. That is the same open-set trap that
made `NAME_MATCH_FLOOR` necessary -- argmax always returns something -- and a chat box is more
tempting to a doctor than a JSON field, so it matters more here, not less.

The fixtures below are hand-built response dicts. No PDF, no models, no OCR: `qa` is a pure
function over the response shape.
"""

import pytest

from app import qa


def _row(
    name,
    value,
    flag,
    *,
    unit="g/dl.",
    printed_range="12-14 (F) 14-18 (M)",
    source_kind="report",
    canonical=None,
    section="COMPLETE BLOOD COUNT",
    status="ok",
    page=6,
    line=5,
    secondary=None,
    reason=None,
):
    reference = None
    if source_kind is not None:
        reference = {"low": 14.0, "high": 18.0, "critical_low": None, "critical_high": None,
                     "source": source_kind, "text": printed_range}
    return {
        "raw_test_name": name,
        "matched_canonical_name": canonical,
        "raw_value_text": value,
        "value": None,
        "value_kind": "numeric",
        "raw_unit_text": unit,
        "printed_unit_text": unit,
        "secondary_value_text": secondary,
        "normalized_value": None,
        "normalized_unit": None,
        "reference_range": reference,
        "printed_range_text": printed_range,
        "clinic_range": None,
        "flag": flag,
        "confidence": 1.0,
        "status": status,
        "reason": reason,
        "section": section,
        "source": {"page": page, "table_index": None, "row_index": None,
                   "paragraph_index": None, "line_index": line, "bbox": None},
    }


@pytest.fixture
def response():
    return {
        "clinic_id": "test",
        "report_id": "r1",
        "table_results": [
            _row("HEMOGLOBIN", "12.00", "abnormal", canonical="Hemoglobin"),
            _row("PLATELETS", "314", "normal", unit="Thousands/Cu.mm.", printed_range="150-400", line=18),
            _row("Neutrophils", "64", "normal", unit="%", printed_range="40-75(1600-8250)",
                 line=8, secondary="4736"),
            _row("eGFR", "81.7", "unmatched", unit="mL/min/1.73m2", printed_range=None,
                 source_kind=None, status="uncertain", page=8, line=12,
                 reason="the report prints no range and no canonical name cleared the match floor"),
        ],
        "narrative_results": [
            {"text": "IMPRESSION: No acute abnormality.", "label": "IMPRESSION",
             "kind": "conclusion", "status": "ok",
             "source": {"page": 2, "paragraph_index": 0, "line_index": 3, "bbox": None}},
        ],
        "pages": [
            {"page": 6, "status": "ok", "error": None, "result_count": 3, "dropped_line_count": 2},
            {"page": 8, "status": "failed", "error": "std::bad_alloc", "result_count": 0,
             "dropped_line_count": 0},
        ],
        "dropped_lines": [
            {"text": "Name Date 04-08-2026", "reason": "scaffolding",
             "source": {"page": 6, "line_index": 0, "bbox": None}},
        ],
        "warnings": [],
    }


class TestNamedTestLookup:
    def test_a_named_test_is_quoted_with_its_source(self, response):
        result = qa.answer("what is the hemoglobin?", response)
        assert result.answered
        assert "12.00" in result.text
        assert "12-14 (F) 14-18 (M)" in result.text
        assert "page 6, line 5" in result.text

    def test_the_bracketed_second_figure_is_included(self, response):
        result = qa.answer("neutrophils", response)
        assert result.answered
        assert "4736" in result.text

    def test_a_named_test_beats_a_general_intent_word(self, response):
        """"is the hemoglobin abnormal?" is a question about hemoglobin, not a request for every
        abnormal row."""
        result = qa.answer("is the hemoglobin abnormal?", response)
        assert result.answered
        assert "HEMOGLOBIN" in result.text
        assert "PLATELETS" not in result.text

    def test_a_row_with_no_range_says_so_rather_than_inventing_one(self, response):
        result = qa.answer("egfr", response)
        assert result.answered
        assert "no range" in result.text.lower()


class TestRefusal:
    @pytest.mark.parametrize(
        "question",
        [
            "what is the vitamin D?",
            "what is the patient's cholesterol?",
            "how is the thyroid?",
        ],
    )
    def test_a_test_not_on_the_report_is_refused(self, response, question):
        """The property that matters: no nearest-match answering."""
        result = qa.answer(question, response)
        assert result.answered is False
        # It must not quote an unrelated row's figures at the user.
        assert "12.00" not in result.text
        assert "314" not in result.text

    def test_the_refusal_lists_what_is_actually_available(self, response):
        result = qa.answer("what is the vitamin D?", response)
        assert "HEMOGLOBIN" in result.text
        assert "eGFR" in result.text

    def test_an_empty_question_is_not_an_answer(self, response):
        assert qa.answer("   ", response).answered is False


class TestIntents:
    def test_abnormal_rows_are_listed(self, response):
        result = qa.answer("what came back abnormal?", response)
        assert result.answered
        assert "HEMOGLOBIN" in result.text
        assert "PLATELETS" not in result.text

    def test_rows_needing_review_are_listed(self, response):
        result = qa.answer("what needs review?", response)
        assert result.answered
        assert "eGFR" in result.text

    def test_a_failed_page_is_reported_by_name(self, response):
        result = qa.answer("which pages were read?", response)
        assert result.answered
        assert "1 of 2 pages" in result.text
        assert "page 8" in result.text and "bad_alloc" in result.text

    def test_dropped_lines_are_reported_with_reasons(self, response):
        result = qa.answer("what was dropped?", response)
        assert result.answered
        assert "scaffolding" in result.text

    def test_prose_is_quoted_verbatim(self, response):
        result = qa.answer("what does the impression say?", response)
        assert result.answered
        assert "IMPRESSION: No acute abnormality." in result.text

    def test_overview_counts_everything(self, response):
        result = qa.answer("give me an overview", response)
        assert result.answered
        assert "4 results" in result.text


class TestNothingIsInvented:
    def test_every_number_in_an_answer_comes_from_the_response(self, response):
        """A weak guarantee stated strongly: the describe path only ever interpolates fields, so
        a figure that is not in the row cannot appear. This pins the contract."""
        for row in response["table_results"]:
            text = qa.describe_row(row)
            assert row["raw_value_text"] in text
            if row["printed_range_text"]:
                assert row["printed_range_text"] in text
            assert str(row["source"]["page"]) in text
