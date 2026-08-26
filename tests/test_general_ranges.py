"""Tests for the last-resort general range table.

This is the only authority in the system that nobody has ratified -- not the reporting lab, not
the clinic. So the tests here are mostly about the limits placed on it: it is always uncertain,
it never produces `critical`, it refuses rather than converting across an unknown unit, it names
a stage instead of inventing a verdict, and an entry may declare that no reliable range exists.
"""

from pathlib import Path

import pytest

from app import general_ranges
from app.config import GENERAL_RANGES_FILE_PATH
from app.pipeline.printed_ranges import match_tier


@pytest.fixture(scope="module")
def table():
    return general_ranges.load(GENERAL_RANGES_FILE_PATH)


class TestLoading:
    def test_the_shipped_table_parses(self, table):
        assert len(table) > 10

    def test_a_missing_file_is_not_an_error(self, tmp_path):
        """The general table is optional: its absence must degrade to "no general range" rather
        than failing every report."""
        assert general_ranges.load(tmp_path / "nope.md") == {}

    def test_lookup_is_exact_not_fuzzy(self, table):
        """A fuzzy match here would inherit the open-set failure that forced NAME_MATCH_FLOOR up,
        except with an unratified range attached."""
        assert general_ranges.lookup(table, "eGFR") is not None
        assert general_ranges.lookup(table, "eGF") is None
        assert general_ranges.lookup(table, "glomerular filtration") is None

    def test_lookup_ignores_case_and_punctuation(self, table):
        assert general_ranges.lookup(table, "e-g-f-r") is not None
        assert general_ranges.lookup(table, "HOMA2IR") is not None

    def test_lookup_tries_each_name_given(self, table):
        assert general_ranges.lookup(table, "not a test", "Sodium") is not None


class TestKinds:
    def test_a_plain_range_entry_is_judgeable(self, table):
        entry = general_ranges.lookup(table, "Sodium")
        assert entry.kind == "range"
        assert (entry.low, entry.high) == (135.0, 145.0)
        assert entry.judgeable

    @pytest.mark.parametrize("name", ["HOMA 2 IR", "B %", "S %", "ESR"])
    def test_an_entry_may_declare_that_no_reliable_range_exists(self, table, name):
        """`none` is an answer, not a gap. It is what stops this file becoming a place where
        numbers get invented for tests whose cutoffs genuinely disagree between sources."""
        entry = general_ranges.lookup(table, name)
        assert entry.kind == "none"
        assert entry.judgeable is False
        assert entry.why, "a refusal must say why"

    def test_staged_entries_carry_named_bands(self, table):
        entry = general_ranges.lookup(table, "eGFR")
        assert entry.kind == "staged"
        assert entry.judgeable
        assert len(entry.bands) >= 5
        assert all(b.label for b in entry.bands)

    @pytest.mark.parametrize(
        "value,label",
        [(95.0, "Normal or high"), (81.7, "Mildly decreased"), (50.0, "Mildly to moderately decreased"),
         (35.0, "Moderately to severely decreased"), (20.0, "Severely decreased"), (10.0, "Kidney failure")],
    )
    def test_a_staged_value_lands_in_the_right_band(self, table, value, label):
        entry = general_ranges.lookup(table, "eGFR")
        assert match_tier(value, list(entry.bands)).label == label

    @pytest.mark.parametrize("value,label", [(25.0, "Normal"), (120.0, "Moderately increased"), (400.0, "Severely increased")])
    def test_albumin_creatinine_ratio_is_staged(self, table, value, label):
        entry = general_ranges.lookup(table, "Urinary Albumin Excretion")
        assert match_tier(value, list(entry.bands)).label == label


class TestBandParsing:
    def test_open_ended_and_closed_bands_both_parse(self):
        bands = general_ranges._parse_bands("Low:<1.3; Middle:1.3-2.62; High:>2.62")
        assert [(b.label, b.low, b.high) for b in bands] == [
            ("Low", None, 1.3), ("Middle", 1.3, 2.62), ("High", 2.62, None)
        ]

    def test_a_malformed_band_is_skipped_not_guessed_at(self):
        bands = general_ranges._parse_bands("Fine:<10; nonsense here; Bad:>20")
        assert [b.label for b in bands] == ["Fine", "Bad"]
