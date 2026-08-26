"""Exercises the PRD's sole test seam: PDF in, structured JSON out.

Posts the synthetic scanned-report fixture through the real pipeline (real Docling
OCR, real SapBERT name matching) and checks the response against the fixture's known
ground truth. Model-backed stages are only ever observed through this seam, and nothing
here asserts which model produced a result.

The parser-level tests that used to be impossible to write live in
[test_row_parsing.py](test_row_parsing.py); see D9 in docs/DECISIONS.md for why that seam
was opened.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.fixtures.generate_sample_report import GROUND_TRUTH, generate

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "sample_report.pdf"


@pytest.fixture(scope="module")
def client():
    if not FIXTURE_PATH.exists():
        generate(FIXTURE_PATH)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def analyze_response(client):
    with open(FIXTURE_PATH, "rb") as f:
        response = client.post(
            "/v1/reports/analyze",
            data={"clinic_id": "demo-clinic"},
            files={"file": ("sample_report.pdf", f, "application/pdf")},
        )
    assert response.status_code == 200
    return response.json()


def _row(analyze_response: dict, raw_name: str) -> dict:
    return next(r for r in analyze_response["table_results"] if r["raw_test_name"] == raw_name)


def test_response_shape(analyze_response):
    assert analyze_response["clinic_id"] == "demo-clinic"
    assert isinstance(analyze_response["report_id"], str) and analyze_response["report_id"]
    assert len(analyze_response["table_results"]) >= len(GROUND_TRUTH)
    assert analyze_response["narrative_results"]


def test_every_row_has_confidence_and_status(analyze_response):
    for result in analyze_response["table_results"]:
        assert 0.0 <= result["confidence"] <= 1.0
        assert result["status"] in ("ok", "uncertain")


@pytest.mark.parametrize("raw_name,_value,_unit,expected_match,expected_flag", GROUND_TRUTH)
def test_ground_truth_rows(analyze_response, raw_name, _value, _unit, expected_match, expected_flag):
    result = _row(analyze_response, raw_name)
    assert result["matched_canonical_name"] == expected_match
    assert result["flag"] == expected_flag


def test_unmatched_item_is_marked_uncertain(analyze_response):
    vitamin_d = _row(analyze_response, "Vitamin D")
    assert vitamin_d["matched_canonical_name"] is None
    assert vitamin_d["flag"] == "unmatched"
    assert vitamin_d["status"] == "uncertain"
    # An unmatched row must say why, not just come back empty.
    assert vitamin_d["reason"]


def test_unit_conversion_applied(analyze_response):
    glucose = _row(analyze_response, "Fasting Glucose")
    assert glucose["normalized_unit"] == "mg/dL"
    assert glucose["normalized_value"] == pytest.approx(99.1, abs=0.5)


def test_every_row_has_source_traceability(analyze_response):
    for result in analyze_response["table_results"]:
        source = result["source"]
        assert source["page"] >= 1
        # A result is located either in a detected table or on a reassembled line.
        assert source["row_index"] is not None or source["line_index"] is not None


def test_every_page_is_accounted_for(analyze_response):
    """The response must never look complete while a page is missing from it."""
    pages = analyze_response["pages"]
    assert [p["page"] for p in pages] == [1, 2]
    for page in pages:
        assert page["status"] in ("ok", "failed")
        if page["status"] == "failed":
            assert page["error"]


def test_dropped_lines_carry_a_reason(analyze_response):
    for dropped in analyze_response["dropped_lines"]:
        assert dropped["text"].strip()
        assert dropped["reason"]
        assert dropped["source"]["page"] >= 1


def test_clinic_ranges_are_labelled_as_such(analyze_response):
    """Ranges must disclose which authority they came from."""
    hemoglobin = _row(analyze_response, "Hb")
    assert hemoglobin["reference_range"]["source"] == "clinic"


def test_no_flag_is_produced_across_an_unconverted_unit(analyze_response):
    """The false-critical path: a row whose unit could not be converted must not be
    compared against the clinic's numbers."""
    for result in analyze_response["table_results"]:
        range_ = result["reference_range"]
        if range_ is None or range_["source"] != "clinic":
            continue
        # A clinic-sourced range means normalization succeeded.
        assert result["normalized_value"] is not None
        assert result["normalized_unit"] is not None


def test_critical_flags_only_come_from_clinic_thresholds(analyze_response):
    for result in analyze_response["table_results"]:
        if result["flag"] != "critical":
            continue
        assert result["reference_range"] is not None
        assert result["reference_range"]["source"] == "clinic"


def test_every_narrative_result_is_a_verbatim_copy(analyze_response):
    for result in analyze_response["narrative_results"]:
        assert isinstance(result["text"], str) and result["text"].strip()
        assert result["kind"] in ("conclusion", "note", "other")
        # A verbatim copy has nothing to be uncertain about: nothing was inferred and no
        # wording was chosen.
        assert result["status"] == "ok"


def test_every_narrative_result_has_source_traceability(analyze_response):
    for result in analyze_response["narrative_results"]:
        assert result["source"]["page"] == 2
        assert result["source"]["paragraph_index"] >= 0


def test_narrative_text_is_reproduced_not_reworded(analyze_response):
    """The whole point of dropping the summarization model: the report's own words come back.

    A paraphrase would keep the gist and lose the wording, so this asserts on distinctive
    phrases that only survive verbatim copying.
    """
    narrative = " ".join(r["text"] for r in analyze_response["narrative_results"]).lower()
    for phrase in ("nodular opacity", "right upper lobe", "suspicious for malignancy"):
        assert phrase in narrative, f"expected the printed phrase {phrase!r} to be reproduced verbatim"


def test_a_printed_conclusion_heading_is_reported(analyze_response):
    """Where the report labels its own conclusion, that label is surfaced so a client can show
    conclusions first -- without the label ever replacing the text."""
    conclusions = [r for r in analyze_response["narrative_results"] if r["kind"] == "conclusion"]
    assert conclusions, "expected the FINDINGS block to be recognised as a printed conclusion"
    for result in conclusions:
        assert result["label"]
        # The label describes the text; it is never a substitute for it.
        assert result["label"].lower() in result["text"].lower()


def test_sex_must_be_valid_when_supplied(client):
    with open(FIXTURE_PATH, "rb") as f:
        response = client.post(
            "/v1/reports/analyze",
            data={"clinic_id": "demo-clinic", "sex": "unknown"},
            files={"file": ("sample_report.pdf", f, "application/pdf")},
        )
    assert response.status_code == 400
