"""Unit normalization for lab values.

Scoped to the units that appear in data/reference_ranges.sample.csv. Two kinds of
conversion are supported:

- Generic mass/count conversions that don't depend on the substance (e.g. g/dL <-> g/L).
- Per-test conversions (e.g. mg/dL <-> mmol/L) whose factor depends on the molar mass
  of the specific analyte, so they're keyed by canonical test name.

Anything not covered here is left un-normalized and the caller marks the result uncertain
rather than silently guessing at a conversion.
"""

import re


# Unit spellings the real reports use, mapped onto the spelling the conversion tables
# know. Three separate problems are handled here:
#
# - Indian-lab convention: counts are printed per cubic millimetre rather than per
#   microlitre (numerically identical), and haemoglobin-era abbreviations like
#   "mill./Cu.mm." are still in use.
# - OCR artefacts that are stable and unambiguous: RapidOCR reads "mill." as "mil1." and
#   the letter L in "IU/L" as the digit 1. These are aliased rather than left to fail,
#   because failing means the row loses its range.
# - Typography: micro is printed as Greek mu, and units carry a trailing full stop.
_UNIT_ALIASES: dict[str, str] = {
    "/cu.mm": "/ul",
    "/cumm": "/ul",
    "cells/cu.mm": "/ul",
    "cells/cumm": "/ul",
    "thousands/cu.mm": "x10^3/ul",
    "thousand/cu.mm": "x10^3/ul",
    "thousands/cumm": "x10^3/ul",
    "lakhs/cu.mm": "x10^5/ul",
    "mill./cu.mm": "x10^6/ul",
    "mil1./cu.mm": "x10^6/ul",
    "mill/cu.mm": "x10^6/ul",
    "million/cu.mm": "x10^6/ul",
    "mil./cu.mm": "x10^6/ul",
    "iu/1": "u/l",
    "iu/l": "u/l",
    "u/1": "u/l",
    "ui/l": "u/l",
    "uiu/ml": "uiu/ml",
    "uiu/l": "uiu/ml",
    "gm/dl": "g/dl",
    "gms/dl": "g/dl",
    "gm%": "g/dl",
    "gm/l": "g/l",
    "mgs/dl": "mg/dl",
    "mg%": "mg/dl",
    "fl": "fl",
    "cumm": "/ul",
    # The albumin-to-creatinine ratio prints its unit as a sentence rather than a symbol.
    "ug.albumin/mgofcreatinine": "ug/mg",
    "ugalbumin/mgofcreatinine": "ug/mg",
    "mcg.albumin/mgofcreatinine": "ug/mg",
    "ug/mgcreatinine": "ug/mg",
}


# The digit 1 standing where the letter l belongs, and only there: it must follow a letter or
# a slash, and must not itself be part of a number. That leaves `x10^3/uL` (1 followed by a
# digit) and `mL/min/1.73m²` (1 followed by a decimal) untouched, while catching the `1` in
# `mil1.` and the trailing `1` in `IU/1`.
_OCR_L_AS_ONE_RE = re.compile(r"(?<=[A-Za-z/])1(?![\d.]*\d)")


def _known_units() -> set[str]:
    known = set(_UNIT_ALIASES.values()) | set(_UNIT_ALIASES.keys())
    for from_unit, to_unit in _GENERIC_CONVERSIONS:
        known.update({from_unit, to_unit})
    for _name, from_unit, to_unit in _PER_TEST_CONVERSIONS:
        known.update({from_unit, to_unit})
    return known


def repair_printed_unit(unit: str | None) -> str | None:
    """Restores a unit that OCR misread, so the reported unit matches what the paper prints.

    RapidOCR substitutes the digit `1` for the letter `l`, giving `mil1./Cu.mm.` for
    `mill./Cu.mm.` and `IU/1` for `IU/l`. The conversion tables already alias those spellings,
    so the *value* normalizes correctly -- but the unit shown to the doctor was still the
    misreading rather than what is on the page.

    A repair is accepted **only when the repaired spelling is a unit this module already
    recognises**, so this can never invent a unit that was not printed; it can only restore
    one that was. Nothing here is ever applied to a value: a misread digit in a measurement
    must be surfaced, never guessed at.
    """
    if not unit or "1" not in unit:
        return unit
    candidate = _OCR_L_AS_ONE_RE.sub("l", unit)
    if candidate == unit:
        return unit
    normalized = candidate.strip().lower().replace(" ", "").replace("µ", "u").replace("μ", "u").rstrip(".")
    return candidate if normalized in _known_units() else unit


# Superscripts are typography, not a different unit: `mL/min/1.73m²` and `mL/min/1.73m2` are
# the same thing, and a report prints whichever its font offers.
_SUPERSCRIPTS = str.maketrans({"²": "2", "³": "3", "¹": "1", "⁰": "0"})


def _norm_unit(unit: str) -> str:
    normalized = unit.strip().lower().replace(" ", "")
    # Micro sign and Greek mu both stand for "u" in unit names.
    normalized = normalized.replace("µ", "u").replace("μ", "u")
    normalized = normalized.translate(_SUPERSCRIPTS)
    # Units are printed with a trailing full stop ("g/dl.", "mg/dl.").
    normalized = normalized.rstrip(".")
    return _UNIT_ALIASES.get(normalized, normalized)


# (from_unit, to_unit) -> multiply-by factor. Both directions are derived automatically.
_GENERIC_CONVERSIONS: dict[tuple[str, str], float] = {
    ("g/l", "g/dl"): 0.1,
    ("x10^3/ul", "/ul"): 1000.0,
    ("x10^5/ul", "/ul"): 100_000.0,
    ("x10^6/ul", "/ul"): 1_000_000.0,
}

# (canonical_test_name, from_unit, to_unit) -> multiply-by factor.
_PER_TEST_CONVERSIONS: dict[tuple[str, str, str], float] = {
    ("fasting blood glucose", "mmol/l", "mg/dl"): 18.0182,
    ("total cholesterol", "mmol/l", "mg/dl"): 38.67,
    ("hdl cholesterol", "mmol/l", "mg/dl"): 38.67,
    ("ldl cholesterol", "mmol/l", "mg/dl"): 38.67,
    ("triglycerides", "mmol/l", "mg/dl"): 88.57,
    ("creatinine", "umol/l", "mg/dl"): 1 / 88.4,
    ("urea", "mmol/l", "mg/dl"): 2.8,
    ("uric acid", "umol/l", "mg/dl"): 1 / 59.48,
    ("total bilirubin", "umol/l", "mg/dl"): 1 / 17.1,
}


def _lookup_factor(table: dict, key: tuple, inverse_key: tuple) -> float | None:
    if key in table:
        return table[key]
    if inverse_key in table:
        return 1.0 / table[inverse_key]
    return None


def normalize(value: float, from_unit: str, canonical_unit: str, canonical_name: str) -> tuple[float, str] | None:
    """Convert `value` from `from_unit` to `canonical_unit`.

    Returns (normalized_value, canonical_unit) on success, or None if the conversion
    isn't known (caller should treat the item as uncertain rather than guess).
    """
    from_n = _norm_unit(from_unit)
    to_n = _norm_unit(canonical_unit)

    if from_n == to_n:
        return value, canonical_unit

    factor = _lookup_factor(_GENERIC_CONVERSIONS, (from_n, to_n), (to_n, from_n))
    if factor is None:
        name_n = canonical_name.strip().lower()
        factor = _lookup_factor(
            {(k[1], k[2]): v for k, v in _PER_TEST_CONVERSIONS.items() if k[0] == name_n},
            (from_n, to_n),
            (to_n, from_n),
        )

    if factor is None:
        return None

    return value * factor, canonical_unit
