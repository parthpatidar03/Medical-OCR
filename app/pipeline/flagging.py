"""Deterministic range comparison and confidence/status computation.

`flag` is one of normal/abnormal/critical/unmatched. "unmatched" means nothing
trustworthy can be said about the value -- no range from any authority, or a value that
isn't readable as a number. `status` is "uncertain" whenever the item needs manual
review.

**Which authority judged the row, and why, is part of the output.** They are tried in this
order, and `reference_range.source` names the one that produced the flag:

1. **The range printed on the report** (D2, reversed 2026-08-19). Showing a doctor a range that
   is not on the page in front of them is the worst thing this system can do.
2. **The clinic's own file**, when the report prints none and the unit converts.
3. **The report's own bands**, where it prints a ladder rather than one range. The band is named,
   never turned into a verdict.
4. **The authored general table** (`data/general_ranges.md`), which is not clinically ratified,
   so it is always `uncertain` and can never produce `critical`.

Critical thresholds only ever come from the clinic -- no report prints them -- and may only
*escalate* a verdict, never soften one.

Behaviours here that exist specifically to avoid confident wrong answers:

- **No best-effort comparison across unknown units.** A white cell count printed as
  `7400 /Cu.mm.` against a canonical range of `4.0-11.0 x10^3/uL` used to be compared
  number-to-number and came back `critical` on a perfectly normal count. If the unit
  cannot be converted, the range is not used at all.
- **Sex-dependent printed ranges are refused** unless the patient's sex is known, since
  picking a branch would silently apply the wrong one.
- **Bands that overlap in value cannot be selected by value.** Creatinine's block is keyed on
  age, so 0.76 sits in several of its bands at once.
- **A band never becomes a verdict.** Every value sits inside whichever band contains it, so a
  bounds-derived flag would always read "normal" and mean nothing.
"""

from dataclasses import dataclass

from app import general_ranges
from app.config import CONFIDENCE_UNCERTAIN_THRESHOLD
from app.pipeline import printed_ranges, units
from app.pipeline.rows import RawResultRow
from app.reference_data import CanonicalTest

# Docling doesn't expose per-cell OCR confidence, so extraction confidence is always 1.0
# for now; this is the seam to plug in a real per-cell score if a future OCR backend
# provides one.
EXTRACTION_CONFIDENCE = 1.0

# Qualitative results carry their meaning in a small, standard vocabulary shared across
# urine chemistry, microscopy and peripheral smears. A clinic can override any test's
# expected value in its reference file; this vocabulary is the fallback so that
# "Sugar: Present +++" on a diabetic's urine report is flagged rather than dropped.
QUALITATIVE_NORMAL = {
    "nil",
    "absent",
    "negative",
    "none",
    "normal",
    "not seen",
    "no abnormality seen",
    "adequate",
    "clear",
    "sterile",
    "no growth",
    "non reactive",
    "non-reactive",
    "nonreactive",
}

QUALITATIVE_ABNORMAL_PREFIXES = (
    "present",
    "positive",
    "abnormal",
    "reactive",
    "seen",
    "+",
)


@dataclass
class FlaggingResult:
    value: float | None
    normalized_value: float | None
    normalized_unit: str | None
    reference_range: dict | None
    flag: str
    confidence: float
    status: str
    reason: str | None = None
    # The range as printed on the report, verbatim, whether or not it was the authority used
    # for the flag. Always populated when the report printed one, so the output reproduces
    # the paper even where another authority produced the verdict.
    printed_range_text: str | None = None
    # The clinic's range for this test, when it has one, so it stays visible when the
    # report's own range was used instead.
    clinic_range: dict | None = None
    # For a printed range written as labelled bands rather than one pair of bounds, the band this
    # value falls in, verbatim ("Low Risk"). Reported, never turned into a flag.
    matched_tier: str | None = None


def _parse_value(raw_value_text: str) -> float | None:
    try:
        return float(raw_value_text.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def _range_flag(
    value: float,
    low: float | None,
    high: float | None,
    critical_low: float | None,
    critical_high: float | None,
) -> str:
    if critical_low is not None and value <= critical_low:
        return "critical"
    if critical_high is not None and value >= critical_high:
        return "critical"
    if low is not None and value < low:
        return "abnormal"
    if high is not None and value > high:
        return "abnormal"
    return "normal"


def _clinic_range(canonical: CanonicalTest) -> dict:
    return {
        "low": canonical.low,
        "high": canonical.high,
        "critical_low": canonical.critical_low,
        "critical_high": canonical.critical_high,
        "source": "clinic",
        "text": None,
    }


def _canonical_has_range(canonical: CanonicalTest | None) -> bool:
    return canonical is not None and (canonical.low is not None or canonical.high is not None)


def _normalize_qualitative(text: str) -> str:
    return " ".join(text.strip().lower().replace(":", " ").split()).rstrip(".")


def _qualitative_flag(value_text: str, expected: str | None) -> tuple[str, str | None]:
    observed = _normalize_qualitative(value_text)
    if not observed:
        return "unmatched", "no qualitative value text"

    if expected:
        flag = "normal" if observed == _normalize_qualitative(expected) else "abnormal"
        return flag, f"compared against clinic-declared expected value {expected!r}"

    stripped_plus = observed.rstrip("+ ").strip()
    if observed in QUALITATIVE_NORMAL or stripped_plus in QUALITATIVE_NORMAL:
        return "normal", "standard qualitative vocabulary"
    if any(observed.startswith(prefix) for prefix in QUALITATIVE_ABNORMAL_PREFIXES):
        return "abnormal", "standard qualitative vocabulary"
    return "unmatched", "qualitative value not in the standard vocabulary"


def evaluate(
    row: RawResultRow,
    canonical: CanonicalTest | None,
    name_match_confidence: float,
    sex: str | None = None,
    general_table: dict[str, general_ranges.GeneralRange] | None = None,
) -> FlaggingResult:
    confidence = min(EXTRACTION_CONFIDENCE, name_match_confidence) if canonical is not None else name_match_confidence

    if row.value_kind == "qualitative":
        expected = canonical.expected_qualitative if canonical is not None else None
        flag, reason = _qualitative_flag(row.raw_value_text, expected)
        return FlaggingResult(
            value=None,
            normalized_value=None,
            normalized_unit=None,
            reference_range=None,
            flag=flag,
            confidence=confidence,
            # A qualitative call never comes from a numeric range, so it is always left
            # for review even when the vocabulary is unambiguous.
            status="uncertain",
            reason=reason,
        )

    value = _parse_value(row.raw_value_text)
    if value is None:
        return FlaggingResult(
            value=None,
            normalized_value=None,
            normalized_unit=None,
            reference_range=None,
            flag="unmatched",
            confidence=confidence,
            status="uncertain",
            reason="value text is not a number",
        )

    printed = printed_ranges.parse(row.printed_range_text, sex=sex)
    printed_text = printed.text if printed is not None else (" ".join((row.printed_range_text or "").split()) or None)
    clinic = _clinic_range(canonical) if _canonical_has_range(canonical) else None

    # Convert into the clinic's unit when possible. Needed to compare against the clinic
    # range, and -- even when the report supplies the range -- to apply the clinic's own
    # critical thresholds, which no report prints.
    unit_assumed = False
    normalization = None
    if _canonical_has_range(canonical):
        assert canonical is not None
        if row.raw_unit_text:
            normalization = units.normalize(value, row.raw_unit_text, canonical.unit, canonical.name)
        else:
            # No printed unit (ratios, percentages, indices): take the value as already
            # being in the canonical unit, but never call that certain.
            normalization = (value, canonical.unit)
            unit_assumed = True
    normalized_value, normalized_unit = normalization if normalization is not None else (None, None)

    # 1. The range printed on the report is the authority (see D2, reversed 2026-08-19).
    #
    # Two things follow from comparing against the printed range, and both are improvements
    # rather than side effects:
    #
    # * **No unit conversion is involved.** The value and the range come off the same page in
    #   the same unit, so `7400 /Cu.mm.` against `4000-11000` is a direct comparison. The
    #   entire class of bug where an unconvertible unit produced a wrong verdict cannot arise
    #   on this path.
    # * **The canonical name is not load-bearing.** The flag does not consult the clinic
    #   file, so a weak name match cannot make the verdict less trustworthy -- it only makes
    #   the *label* less certain. Confidence therefore reflects extraction, not the name
    #   match, which is why `Risk Ratio` no longer reports 0.46 confidence on a verdict read
    #   straight off the paper.
    if printed is not None and (printed.low is not None or printed.high is not None):
        flag = _range_flag(value, printed.low, printed.high, None, None)
        notes: list[str] = []
        status = "ok"

        # A block stratified by age as well as sex resolved to *an* age band, and on this template
        # that is the adult one -- because the sex markers happen to be printed on the adult line,
        # not because anything worked out how old the patient is. The age is redacted, so the
        # assumption is disclosed and the row is left reviewable rather than asserted.
        if printed.sex_specific and printed_ranges.has_age_bands(printed_text):
            notes.append(
                "the printed block is stratified by age as well as sex and the patient's age was "
                "not supplied; the adult band was used"
            )
            status = "uncertain"

        # The clinic's critical thresholds may *escalate* a verdict but never soften one, so
        # the clinic keeps its safety net without overriding the range the doctor can see.
        if normalized_value is not None and canonical is not None and not unit_assumed:
            if _range_flag(normalized_value, None, None, canonical.critical_low, canonical.critical_high) == "critical":
                flag = "critical"
                notes.append("escalated to critical by the clinic's own threshold")
        reason = "; ".join(notes) or None

        return FlaggingResult(
            value=value,
            normalized_value=normalized_value,
            normalized_unit=normalized_unit,
            reference_range={
                "low": printed.low,
                "high": printed.high,
                "critical_low": canonical.critical_low if canonical is not None else None,
                "critical_high": canonical.critical_high if canonical is not None else None,
                "source": "report",
                "text": printed.text,
            },
            flag=flag,
            confidence=EXTRACTION_CONFIDENCE,
            status=status,
            reason=reason,
            printed_range_text=printed_text,
            clinic_range=clinic,
        )

    # 2. The report printed no usable range, so fall back to the clinic file.
    if normalization is not None:
        assert canonical is not None
        flag = _range_flag(
            normalized_value, canonical.low, canonical.high, canonical.critical_low, canonical.critical_high
        )
        status = "uncertain" if (unit_assumed or confidence < CONFIDENCE_UNCERTAIN_THRESHOLD) else "ok"
        # Say *why* the printed range was not used. "Prints no usable range" would be wrong for a
        # sex-branched range that was refused for want of a `sex`, and wrong again for a tier
        # ladder that was reproduced but not reduced -- in both cases the report does print one.
        if printed is not None and printed.sex_specific:
            reasons = [
                f"the printed range {printed.text!r} depends on the patient's sex, which was not "
                "supplied, so the clinic's range was used instead"
            ]
        elif printed_text:
            reasons = [
                f"the printed range {printed_text!r} is not a single low-high pair, so the "
                "clinic's range was used instead"
            ]
        else:
            reasons = ["the report prints no range for this test; used the clinic's range"]
        if unit_assumed:
            reasons.append("unit not printed, so the value was assumed to already be in the clinic's unit")
        return FlaggingResult(
            value=value,
            normalized_value=normalized_value,
            normalized_unit=normalized_unit,
            reference_range=_clinic_range(canonical),
            flag=flag,
            confidence=confidence,
            status=status,
            reason="; ".join(reasons),
            printed_range_text=printed_text,
            clinic_range=clinic,
        )

    # 3. Neither authority produced a verdict. Before giving up, a multi-tier printed range can
    #    still say which of its own bands the value falls in.
    #
    #    The band is reported, but it does **not** become a flag. Every value sits inside
    #    whichever band contains it, so deriving normal/abnormal from the band's bounds would
    #    always say "normal" and mean nothing. Turning `Low Risk` into a verdict would also be
    #    interpreting a risk label, which is the clinician's call. So the label is reproduced and
    #    the row stays unjudged.
    matched_tier = None
    if printed is None and printed_text:
        tier = printed_ranges.match_tier(value, printed_ranges.parse_tiers(printed_text))
        if tier is not None:
            matched_tier = tier.label

    # 4. Last resort: the authored general file. Never produces `critical` and is always
    #    `uncertain`, because no clinic and no report has ratified it.
    general = (
        general_ranges.lookup(general_table, row.raw_name, canonical.name if canonical is not None else None)
        if general_table
        else None
    )
    if matched_tier is None and general is not None and general.judgeable:
        converted = value
        if general.unit:
            normalized = units.normalize(value, row.raw_unit_text or general.unit, general.unit, general.test)
            if normalized is None:
                return FlaggingResult(
                    value=value,
                    normalized_value=None,
                    normalized_unit=None,
                    reference_range=None,
                    flag="unmatched",
                    confidence=confidence,
                    status="uncertain",
                    reason=(
                        f"a general range exists for {general.test!r} in {general.unit!r} but this value is "
                        f"printed in {row.raw_unit_text!r}, which could not be converted; no comparison was made"
                    ),
                    printed_range_text=printed_text,
                    clinic_range=clinic,
                )
            converted = normalized[0]

        if general.kind == "staged":
            band = printed_ranges.match_tier(converted, list(general.bands))
            return FlaggingResult(
                value=value,
                normalized_value=converted if general.unit else None,
                normalized_unit=general.unit,
                reference_range=None,
                flag="unmatched",
                confidence=confidence,
                status="uncertain",
                reason=(
                    f"this test is reported in stages, not as a normal band; the general table places this value "
                    f"in {band.label!r}. No normal/abnormal verdict is derived from a stage name, and the general "
                    "table is not clinically ratified."
                    if band is not None
                    else f"{general.test!r} is staged in the general table but no stage contains this value"
                ),
                printed_range_text=printed_text,
                clinic_range=clinic,
                matched_tier=band.label if band is not None else None,
            )

        return FlaggingResult(
            value=value,
            normalized_value=converted if general.unit else None,
            normalized_unit=general.unit,
            reference_range={
                "low": general.low,
                "high": general.high,
                "critical_low": None,
                "critical_high": None,
                "source": "general",
                "text": None,
            },
            flag=_range_flag(converted, general.low, general.high, None, None),
            confidence=confidence,
            # Never "ok": nobody has ratified this range.
            status="uncertain",
            reason=(
                "neither the report nor the clinic file has a range for this test; used the general table, "
                "which is not clinically ratified"
            ),
            printed_range_text=printed_text,
            clinic_range=clinic,
        )

    if general is not None and not general.judgeable and matched_tier is None:
        return FlaggingResult(
            value=value,
            normalized_value=None,
            normalized_unit=None,
            reference_range=None,
            flag="unmatched",
            confidence=confidence,
            status="uncertain",
            reason=(
                f"there is no reliable general range for {general.test!r}, so this row is left for a human. "
                + (general.why or "")
            ).strip(),
            printed_range_text=printed_text,
            clinic_range=clinic,
        )

    if matched_tier is not None:
        return FlaggingResult(
            value=value,
            normalized_value=normalized_value,
            normalized_unit=normalized_unit,
            reference_range=None,
            flag="unmatched",
            confidence=EXTRACTION_CONFIDENCE,
            status="uncertain",
            reason=(
                f"the report prints bands rather than one range; its own bands place this value in "
                f"{matched_tier!r}. No normal/abnormal verdict is derived from a band label."
            ),
            printed_range_text=printed_text,
            clinic_range=clinic,
            matched_tier=matched_tier,
        )

    if printed is not None and printed.sex_specific:
        reason = f"the printed range {printed.text!r} depends on the patient's sex, which was not supplied"
    elif printed_text:
        reason = (
            f"the printed range {printed_text!r} is not a single low-high pair and its bands overlap in "
            "value, so the value cannot select one; the clinic file has no usable range either"
        )
    elif canonical is None:
        reason = "the report prints no range and no canonical name cleared the match floor"
    elif row.raw_unit_text:
        reason = f"unit {row.raw_unit_text!r} could not be converted to the clinic unit {canonical.unit!r}"
    else:
        reason = "no usable reference range from either the report or the clinic file"

    return FlaggingResult(
        value=value,
        normalized_value=None,
        normalized_unit=None,
        reference_range=None,
        flag="unmatched",
        confidence=confidence,
        status="uncertain",
        reason=reason,
        printed_range_text=printed_text,
        clinic_range=clinic,
    )


# `evaluate_narrative` used to combine extraction confidence with the summarization model's
# self-reported confidence. It is gone with the model: printed prose is now reproduced verbatim
# (see conclusions.py), and a verbatim copy has no confidence to combine -- nothing was inferred
# and no wording was chosen.
