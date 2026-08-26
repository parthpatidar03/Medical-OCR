import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CanonicalTest:
    name: str
    unit: str
    # A clinic may declare a one-sided range, or none at all for a qualitative test.
    low: float | None
    high: float | None
    critical_low: float | None
    critical_high: float | None
    # Optional: the value a qualitative test is expected to report ("Nil", "Absent"), so
    # the clinic rather than a built-in vocabulary decides what counts as normal.
    expected_qualitative: str | None = None


def _parse_optional_float(raw: str | None) -> float | None:
    raw = (raw or "").strip()
    return float(raw) if raw else None


def _parse_optional_str(raw: str | None) -> str | None:
    raw = (raw or "").strip()
    return raw or None


def load_reference_ranges(path: Path) -> list[CanonicalTest]:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return [
            CanonicalTest(
                name=row["canonical_name"].strip(),
                unit=row["unit"].strip(),
                low=_parse_optional_float(row.get("low")),
                high=_parse_optional_float(row.get("high")),
                critical_low=_parse_optional_float(row.get("critical_low")),
                critical_high=_parse_optional_float(row.get("critical_high")),
                expected_qualitative=_parse_optional_str(row.get("expected_qualitative")),
            )
            for row in reader
        ]
