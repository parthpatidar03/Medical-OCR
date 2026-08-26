"""Line-level tests for the routing and range parsers.

These cover [row_parsing](../app/pipeline/row_parsing.py) and
[printed_ranges](../app/pipeline/printed_ranges.py) directly, which is a deliberate
exception to "the API contract is the only test seam" -- the case for it is D9 in
docs/DECISIONS.md. Both are pure `str -> dataclass` functions whose inputs are a long tail
of printed shapes; reaching them only through a PDF costs an OCR round trip per assertion,
which in practice means the cases never get written.

Every line below reproduces a *shape* observed in the real corpus with invented values, so
no patient data enters the repository.
"""

import pytest

from app.pipeline import printed_ranges, row_parsing


class TestClassification:
    @pytest.mark.parametrize(
        "line",
        [
            "Name Age/Sex File No. Date ID 111 (PKG) 01-01-2020",
            "Name Date 01-01-2020",
            "Age/Sex ID 111 (PKG)",
            "File No.",
        ],
    )
    def test_header_furniture_is_scaffolding(self, line):
        """The header band shares one printed height, so it arrives as a single line; its
        trailing file number must not be read as a result value."""
        kind, parsed = row_parsing.classify(line)
        assert kind == "scaffolding"
        assert parsed is None

    @pytest.mark.parametrize(
        "line",
        [
            "Dr. A. Example M.D. Reg.:1234, Proprietor",
            "Reg.:1234, Proprietor",
        ],
    )
    def test_signature_block_is_scaffolding(self, line):
        assert row_parsing.classify(line)[0] == "scaffolding"

    def test_column_header_is_recognised(self):
        assert row_parsing.classify("Investigation Observed value Reference Range")[0] == "column_header"

    def test_commentary_is_prose_not_a_result(self):
        """A guideline year in a remark must not become a value."""
        kind, parsed = row_parsing.classify(
            "Remark : Above values are Recommended for diabetes population ADA 2021 "
            "(American Diabetics Association) NCEP 2020"
        )
        assert kind == "prose"
        assert parsed is None

    @pytest.mark.parametrize("line", ["2600", "240", "70's", "(Normal)"])
    def test_chart_labels_and_bare_annotations_are_noise(self, line):
        assert row_parsing.classify(line)[0] == "noise"

    def test_legend_tier_is_not_a_result(self):
        """Printed under a PSA result as its interpretation legend, not a finding."""
        assert row_parsing.classify("Border Line 4.0 - 10.0")[0] != "result"

    def test_section_header_is_recognised(self):
        assert row_parsing.classify("COMPLETE BLOOD COUNT", ["section_header"])[0] == "section_header"

    def test_all_caps_title_is_a_header_not_narrative(self):
        """Carries no hint word, but is plainly a title; if it reached the narrative
        pipeline it would cost an LLM call and produce a summary of a heading."""
        assert row_parsing.classify("LAB REPORT - CBC / METABOLIC PANEL")[0] == "section_header"

    def test_labelled_clinical_prose_is_not_a_qualitative_result(self):
        """Radiology prose is written `LABEL: text`, the same shape as "Protein : Nil".
        Without a length and digit limit the whole paragraph became one test's value."""
        kind, parsed = row_parsing.classify(
            "FINDINGS: There is a 2.5 cm nodular opacity in the right upper lobe, "
            "suspicious for malignancy."
        )
        assert kind == "prose"
        assert parsed is None

    def test_long_qualitative_verdict_is_still_a_result(self):
        """The counterweight to the test above: real smear verdicts are wordy."""
        parsed = row_parsing.parse_result_line(
            "RBCs : Are Normocytic Hypochromic Polychromatophilia not seen (No evidence of Hemolysis)"
        )
        assert parsed is not None
        assert parsed.value_kind == "qualitative"
        assert parsed.name == "RBCs"


class TestNumericRows:
    def test_name_value_unit_and_range(self):
        parsed = row_parsing.parse_result_line("HEMOGLOBIN 11.10 g/dl. 12-14(F) 14-18 (M)")
        assert parsed is not None
        assert parsed.name == "HEMOGLOBIN"
        assert parsed.value_text == "11.10"
        assert parsed.unit_text == "g/dl."
        assert parsed.printed_range_text == "12-14(F) 14-18 (M)"

    def test_unit_with_slash_survives(self):
        parsed = row_parsing.parse_result_line("TOTAL LEUCOCYTE COUNT 8100 /Cu.mm. 4000-11000")
        assert parsed.unit_text == "/Cu.mm."
        assert parsed.value_text == "8100"

    def test_digit_containing_name_is_not_read_as_the_value(self):
        """"Fib-4" contains a digit; the value is the first standalone numeric token."""
        parsed = row_parsing.parse_result_line("Fib-4 1.2345 Low Risk : < 1.3")
        assert parsed.name == "Fib-4"
        assert parsed.value_text == "1.2345"

    def test_ocr_digit_inside_unit_survives(self):
        """RapidOCR reads "mill." as "mil1."; the unit must not be truncated at the digit."""
        parsed = row_parsing.parse_result_line("R.B.C. COUNT 5.10 mil1./Cu.mm. 3.5-5.5 (F) 4.5-6.5 (M)")
        assert parsed.name == "R.B.C. COUNT"
        assert parsed.unit_text == "mil1./Cu.mm."

    def test_absolute_count_in_parens_is_not_the_unit(self):
        parsed = row_parsing.parse_result_line("Neutrophils 58 %( 4100 ) 40-75(1600-8250)")
        assert parsed.value_text == "58"
        assert parsed.unit_text == "%"

    def test_percent_attached_to_value(self):
        parsed = row_parsing.parse_result_line("HBA1c (Glycated HB) 7.10% 4.0-6.0")
        assert parsed.value_text == "7.10"
        assert parsed.unit_text == "%"
        assert parsed.printed_range_text == "4.0-6.0"

    def test_legend_word_belongs_to_the_range_not_the_unit(self):
        """"Normal" names the band that "Below 4.0" bounds, so it is part of the printed range.

        It sits before the first figure, so the range detector starts after it and it lands in
        the pre-range text alongside the unit. Dropping it there was faithful about the unit but
        lost a word the report printed; it is moved back onto the front of the range instead.
        """
        parsed = row_parsing.parse_result_line("P.S.A. (PROSTATIC SPECIFIC ANTIGEN) 0.50 ng/ml. Normal Below 4.0")
        assert parsed.unit_text == "ng/ml."
        assert parsed.printed_range_text == "Normal Below 4.0"

    def test_multi_word_unit_without_a_range(self):
        parsed = row_parsing.parse_result_line("Urinary Albumin Excretion 31.00 ug. albumin/mg of creatinine.")
        assert parsed.value_text == "31.00"
        assert parsed.unit_text == "ug. albumin/mg of creatinine."
        assert parsed.printed_range_text is None

    def test_punctuated_abbreviation_keeps_its_dots(self):
        """The dots matter: "M.C.V." meets canonical "MCV" via normalized exact match."""
        assert row_parsing.parse_result_line("M.C.V. 88.00 fL 76-96").name == "M.C.V."


class TestQualitativeRows:
    @pytest.mark.parametrize(
        "line,name,value",
        [
            ("Protein : Nil", "Protein", "Nil"),
            ("Sugar : Present +++", "Sugar", "Present +++"),
            ("IMMATURE CELLS : Not Seen", "IMMATURE CELLS", "Not Seen"),
            (":Leucocyte Count is Normal", "Leucocyte Count", "Normal"),
            ("Macroalbuminurea Negative", "Macroalbuminurea", "Negative"),
        ],
    )
    def test_qualitative_shapes(self, line, name, value):
        parsed = row_parsing.parse_result_line(line)
        assert parsed is not None
        assert parsed.value_kind == "qualitative"
        assert parsed.name == name
        assert parsed.value_text == value


class TestPrintedRanges:
    @pytest.mark.parametrize(
        "text,low,high",
        [
            ("70 - 100", 70.0, 100.0),
            ("4000-11000", 4000.0, 11000.0),
            ("0.5 - 2.0", 0.5, 2.0),
            ("24- 30", 24.0, 30.0),
            ("Below 150", None, 150.0),
            ("upto 40", None, 40.0),
            ("Up To 140", None, 140.0),
            ("upto 5 : 1", None, 5.0),
            ("40-75(1600-8250)", 40.0, 75.0),
        ],
    )
    def test_bounds(self, text, low, high):
        parsed = printed_ranges.parse(text)
        assert parsed is not None
        assert parsed.low == low
        assert parsed.high == high

    @pytest.mark.parametrize(
        "text",
        [
            "0 - 1 Month 0.0 to 0.1 1 - 12 Month 0.1 to 0.8 Adult : Male 0.6 to 1.2",
            "Low Risk : < 1.3 Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62",
        ],
    )
    def test_ambiguous_ranges_are_refused(self, text):
        """Several bounds that apply under different conditions: picking one would be a
        confident guess."""
        assert printed_ranges.parse(text) is None

    def test_sex_branch_is_selected_when_sex_is_known(self):
        parsed = printed_ranges.parse("12-14(F) 14-18 (M)", sex="male")
        assert (parsed.low, parsed.high) == (14.0, 18.0)
        parsed = printed_ranges.parse("Male 3.5 - 7.2 Female 2.5 - 6.2", sex="female")
        assert (parsed.low, parsed.high) == (2.5, 6.2)

    def test_sex_branch_is_refused_when_sex_is_unknown(self):
        parsed = printed_ranges.parse("12-14(F) 14-18 (M)")
        assert parsed.sex_specific is True
        assert parsed.low is None and parsed.high is None

    def test_single_printed_branch_is_still_sex_dependent(self):
        """OCR sometimes captures only one branch; it is no less sex-specific for that."""
        parsed = printed_ranges.parse("35-40(F)")
        assert parsed.low is None and parsed.high is None
        assert printed_ranges.parse("35-40(F)", sex="female").low == 35.0

    @pytest.mark.parametrize(
        "text,sex,low,high",
        [
            # Bound after the marker.
            ("Male 0-40 Female 0-31", "male", 0.0, 40.0),
            ("Male 0-40 Female 0-31", "female", 0.0, 31.0),
            ("Male 3.5 - 7.2 Female 2.5 - 6.2", "male", 3.5, 7.2),
            # Bound before the marker.
            ("12-14 (F) 14-18 (M)", "male", 14.0, 18.0),
            ("12-14 (F) 14-18 (M)", "female", 12.0, 14.0),
            ("3.5-5.5 (F) 4.5-6.5 (M)", "male", 4.5, 6.5),
            ("35-40 (F) 40-52 (M)", "male", 40.0, 52.0),
            # Bound before the marker, and one-sided in both branches. This is the shape that
            # broke: the text following "(M)" is "More than 50", which reads as a bound, so
            # choosing the layout per marker gave the male branch the female bound and called
            # an HDL of 43 abnormal against 50.
            ("More than 40 (M) More than 50 (F)", "male", 40.0, None),
            ("More than 40 (M) More than 50 (F)", "female", 50.0, None),
        ],
    )
    def test_sex_branch_layout_is_chosen_for_the_whole_string(self, text, sex, low, high):
        parsed = printed_ranges.parse(text, sex=sex)
        assert parsed is not None
        assert (parsed.low, parsed.high) == (low, high)

    @pytest.mark.parametrize(
        "text",
        [
            "Below 12",
            "0.7- 1.50",
            "0.3 - 5.0",
            "12-14 (F) 14-18 (M)",
            # Looser than parse(): these are refused as bounds but are still range-shaped, and
            # telling a range column from a value column is a different question.
            "Low Risk : < 1.3 Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62",
            "0 - 1 Month 0.0 to 0.1 Adult : Male 0.6 to 1.2",
        ],
    )
    def test_looks_like_range_accepts_range_shapes(self, text):
        assert printed_ranges.looks_like_range(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            None,
            "",
            "63.20 uIU/ml.",
            "2.00 Iu/mL",
            "81.7 mL/min/1.73m2",
            "Nil",
            "Adequate and morphologicaly normal.",
        ],
    )
    def test_looks_like_range_rejects_values_and_verdicts(self, text):
        """A value column must never be mistaken for a range column -- including units that
        contain digits of their own."""
        assert printed_ranges.looks_like_range(text) is False


class TestTiers:
    FIB4 = "Low Risk : < 1.3 Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62"
    CREATININE = (
        "0 - 1 Month 0.0 to 0.1 1 - 12 Month 0.1 to 0.8 1 - 16 Years 0.2 to 1.0 "
        "Adult : Male 0.6 to 1.2 Female 0.5 to 1.1"
    )
    PSA = "Normal Below 4.0 Border Line 4.0 - 10.0"

    def test_a_risk_ladder_splits_into_its_bands(self):
        tiers = printed_ranges.parse_tiers(self.FIB4)
        assert [t.label for t in tiers] == ["Low Risk", "Intermediate Risk", "High Risk"]
        assert (tiers[0].low, tiers[0].high) == (None, 1.3)
        assert (tiers[2].low, tiers[2].high) == (2.62, None)

    @pytest.mark.parametrize(
        "value,label",
        [(0.9769, "Low Risk"), (1.29, "Low Risk"), (2.0, "Intermediate Risk"), (3.0, "High Risk")],
    )
    def test_a_value_selects_its_band_when_the_bands_partition_the_axis(self, value, label):
        assert printed_ranges.match_tier(value, printed_ranges.parse_tiers(self.FIB4)).label == label

    def test_bands_keyed_on_age_refuse_to_be_selected_by_value(self):
        """The load-bearing refusal. Creatinine's bands are keyed on the patient's age, so they
        overlap in value -- 0.76 sits in both `1 - 16 Years 0.2 to 1.0` and
        `Adult : Male 0.6 to 1.2`. Picking whichever matched first would label an adult's result
        with a child's band."""
        tiers = printed_ranges.parse_tiers(self.CREATININE)
        assert len(tiers) >= 4
        assert printed_ranges.match_tier(0.76, tiers) is None

    def test_a_two_band_legend_still_resolves(self):
        assert printed_ranges.match_tier(0.28, printed_ranges.parse_tiers(self.PSA)).label == "Normal"

    @pytest.mark.parametrize("text", [None, "", "70 - 100", "Below 150"])
    def test_a_single_range_is_not_a_ladder(self, text):
        assert printed_ranges.match_tier(1.0, printed_ranges.parse_tiers(text)) is None


class TestSecondaryValues:
    @pytest.mark.parametrize(
        "line,value,secondary,printed_range",
        [
            ("Neutrophils 64 %( 4736) 40-75(1600-8250)", "64", "4736", "40-75(1600-8250)"),
            ("Eosinophils 03 % ( 222 ) 0-6(30-350)", "03", "222", "0-6(30-350)"),
            # OCR drops the opening bracket on the narrow ones. The number was read; only the
            # bracket was not, so recovering it restores what is printed.
            ("Monocytes 00% 0 ) 0-10(80-1100)", "00", "0", "0-10(80-1100)"),
            ("Basophils 00% 0 ) 0-1(0-40)", "00", "0", "0-1(0-40)"),
        ],
    )
    def test_bracketed_absolute_count_is_kept(self, line, value, secondary, printed_range):
        parsed = row_parsing.parse_result_line(line)
        assert parsed is not None
        assert parsed.value_text == value
        assert parsed.secondary_value_text == secondary
        assert parsed.printed_range_text == printed_range

    @pytest.mark.parametrize(
        "line,name",
        [
            ("HDL Cholesterol (Direct) 43.00 mg/dl. More than 40 (M)", "HDL Cholesterol (Direct)"),
            ("Non HDL (calculated) 181.00 mg/dl. upto 130", "Non HDL (calculated)"),
        ],
    )
    def test_word_brackets_stay_part_of_the_name(self, line, name):
        """Only a bracket holding nothing but a number is a secondary value."""
        parsed = row_parsing.parse_result_line(line)
        assert parsed is not None
        assert parsed.name == name
        assert parsed.secondary_value_text is None

    def test_text_without_a_bound_is_not_a_range(self):
        assert printed_ranges.parse("") is None
        assert printed_ranges.parse("Not Applicable") is None
