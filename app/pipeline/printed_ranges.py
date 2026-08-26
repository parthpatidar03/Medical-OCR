"""Parses the reference range that the report prints next to each value.

The real lab reports print their own range in a small, closed set of shapes, all of which
OCR reads exactly:

    70 - 100            Below 150           upto 40         Up To 140
    4000-11000          More than 40 (M) More than 50 (F)   0.3 - 5.0
    12-14(F) 14-18 (M)  Male 3.5 - 7.2 Female 2.5 - 6.2     < 1.3

This module turns those into (low, high) bounds. It deliberately parses only these
shapes: anything it does not recognise returns None so the caller can fall back to the
clinic's own range or mark the row unmatched, rather than inventing a bound.

Sex-qualified ranges return the branch matching `sex` when one is given, and None when
the report offers two branches and the patient's sex is unknown -- guessing a branch
would produce a confidently wrong flag.
"""

import re
from dataclasses import dataclass

_NUM = r"[+-]?\d+(?:[.,]\d+)?"

# "12-14", "0.3 - 5.0", "1 - 12", "3.5-5.5"
_INTERVAL_RE = re.compile(rf"(?<![\d.])({_NUM})\s*(?:-|–|—|to)\s*({_NUM})(?![\d.])", re.IGNORECASE)

_UPPER_ONLY_RE = re.compile(
    rf"(?:below|upto|up\s*to|less\s*than|under|<|≤|<=)\s*({_NUM})", re.IGNORECASE
)
_LOWER_ONLY_RE = re.compile(
    rf"(?:more\s*than|greater\s*than|above|over|>|≥|>=)\s*({_NUM})", re.IGNORECASE
)

_MALE_MARKER_RE = re.compile(r"\bmale\b|\(\s*m\s*\)", re.IGNORECASE)
_FEMALE_MARKER_RE = re.compile(r"\bfemale\b|\(\s*f\s*\)", re.IGNORECASE)

# A printed range is worth parsing only if it contains a digit at all.
_HAS_DIGIT_RE = re.compile(r"\d")

# Parenthesised groups holding only digits/ranges are a second presentation of the same
# result, not a second range: the differential count prints "40-75(1600-8250)" as percent
# range plus absolute-count range. They are stripped before counting how many distinct
# bounds a range text offers.
_DIGIT_ONLY_PARENS_RE = re.compile(r"\(\s*[\d.,\s+%-]*\)")


@dataclass(frozen=True)
class PrintedRange:
    low: float | None
    high: float | None
    text: str
    sex_specific: bool = False


@dataclass(frozen=True)
class Tier:
    """One labelled band of a multi-tier printed range."""

    label: str
    low: float | None
    high: float | None


# "Low Risk : < 1.3", "Border Line 4.0 - 10.0", "Adult : Male 0.6 to 1.2", "1 - 12 Month 0.1 to 0.8"
_TIER_RE = re.compile(
    rf"(?P<label>[A-Za-z][A-Za-z0-9 .()/&-]{{1,40}}?)\s*:?\s*"
    rf"(?P<bounds>(?:below|upto|up\s*to|less\s*than|under|more\s*than|greater\s*than|above|over|<|>|≤|≥|<=|>=)?"
    rf"\s*{_NUM}(?:\s*(?:-|–|—|to)\s*{_NUM})?)",
    re.IGNORECASE,
)


def parse_tiers(text: str | None) -> list[Tier]:
    """Splits a multi-tier printed range into its labelled bands.

    Reports print two shapes that both look like several ranges at once:

        Low Risk : < 1.3   Intermediate Risk : 1.3 - 2.62   High Risk : > 2.62
        0 - 1 Month 0.0 to 0.1   1 - 12 Month 0.1 to 0.8   Adult : Male 0.6 to 1.2

    `parse` refuses both, because reducing either to one pair of bounds would be a guess. This
    returns the bands instead, so the text can be reported band by band without any bound being
    chosen on the reader's behalf.
    """
    if not text:
        return []
    cleaned = " ".join(text.split())
    stripped = _DIGIT_ONLY_PARENS_RE.sub(" ", cleaned)

    tiers: list[Tier] = []
    for match in _TIER_RE.finditer(stripped):
        label = " ".join(match.group("label").split()).strip(" :-")
        if not label:
            continue
        low, high = _parse_single(match.group("bounds"))
        if low is None and high is None:
            continue
        tiers.append(Tier(label=label, low=low, high=high))
    return tiers


def _overlaps(a: Tier, b: Tier) -> bool:
    a_low = a.low if a.low is not None else float("-inf")
    a_high = a.high if a.high is not None else float("inf")
    b_low = b.low if b.low is not None else float("-inf")
    b_high = b.high if b.high is not None else float("inf")
    # Bands that merely share an endpoint ("< 1.3" then "1.3 - 2.62") are contiguous, not
    # overlapping -- the reports write ladders that way.
    return a_low < b_high and b_low < a_high


def match_tier(value: float, tiers: list[Tier]) -> Tier | None:
    """Returns the band `value` falls in, or None when the bands cannot decide.

    A ladder whose bands partition the value axis -- Fib-4's `< 1.3 / 1.3 - 2.62 / > 2.62` --
    identifies exactly one band for any value, so reporting it states what the report already
    says. A block whose bands **overlap in value** cannot: creatinine prints `1 - 16 Years 0.2 to
    1.0` and `Adult : Male 0.6 to 1.2`, and 0.76 sits in both, because those bands are keyed on
    the patient's age rather than on the value. Overlap is therefore the test for whether the
    value is allowed to select a band at all -- without it, a creatinine of 0.76 would be
    labelled with whichever age band happened to be matched first.
    """
    if len(tiers) < 2:
        return None
    for index, tier in enumerate(tiers):
        for other in tiers[index + 1 :]:
            if _overlaps(tier, other):
                return None

    for tier in tiers:
        low = tier.low if tier.low is not None else float("-inf")
        high = tier.high if tier.high is not None else float("inf")
        if low <= value <= high:
            return tier
    return None


def _to_float(raw: str) -> float | None:
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def _has_bound(text: str) -> bool:
    return bool(_INTERVAL_RE.search(text) or _UPPER_ONLY_RE.search(text) or _LOWER_ONLY_RE.search(text))


def _sex_branches(text: str) -> list[tuple[str, str]]:
    """Splits a two-branch sex-specific range into [(sex, branch_text), ...].

    Reports use both printed orders -- a leading marker ("Male 3.5 - 7.2 Female 2.5 - 6.2")
    and a trailing one ("12-14 (F) 14-18 (M)") -- and the choice must be made **for the
    string as a whole**, not marker by marker.

    Deciding per marker gets `More than 40 (M) More than 50 (F)` wrong: the text following
    `(M)` is "More than 50", which does contain a bound, so a per-marker rule hands the
    *female* bound to the male branch and calls an HDL of 43 abnormal against 50. Both
    layouts are therefore tried whole, and a layout is only accepted when **every** branch it
    produces carries a bound. On that string the leading reading leaves `(F)` with nothing, so
    only the trailing reading survives; on `Male 0-40 Female 0-31` it is the other way round.
    """
    markers = [(m.start(), m.end(), "male") for m in _MALE_MARKER_RE.finditer(text)]
    markers += [(m.start(), m.end(), "female") for m in _FEMALE_MARKER_RE.finditer(text)]
    # "female" also matches the \bmale\b-free part of "Female", so drop male markers that
    # sit inside a female marker span.
    female_spans = [(s, e) for s, e, sex in markers if sex == "female"]
    markers = [
        (s, e, sex)
        for s, e, sex in markers
        if sex == "female" or not any(fs <= s and e <= fe for fs, fe in female_spans)
    ]
    markers.sort()
    if len({sex for _s, _e, sex in markers}) < 2:
        return []

    # Marker label first, bound after it.
    leading = [
        (sex, text[end : markers[idx + 1][0] if idx + 1 < len(markers) else len(text)])
        for idx, (_start, end, sex) in enumerate(markers)
    ]
    # Bound first, marker label after it.
    trailing = [
        (sex, text[markers[idx - 1][1] if idx > 0 else 0 : start])
        for idx, (start, _end, sex) in enumerate(markers)
    ]

    for candidate in (leading, trailing):
        if all(_has_bound(branch) for _sex, branch in candidate):
            return candidate
    return []


def _parse_single(text: str) -> tuple[float | None, float | None]:
    interval = _INTERVAL_RE.search(text)
    if interval:
        low, high = _to_float(interval.group(1)), _to_float(interval.group(2))
        if low is not None and high is not None and low <= high:
            return low, high

    upper = _UPPER_ONLY_RE.search(text)
    if upper:
        high = _to_float(upper.group(1))
        if high is not None:
            return None, high

    lower = _LOWER_ONLY_RE.search(text)
    if lower:
        low = _to_float(lower.group(1))
        if low is not None:
            return low, None

    return None, None


def _is_ambiguous(text: str) -> bool:
    """True when the printed text offers more than one candidate range.

    The age-stratified creatinine block ("0 - 1 Month 0.0 to 0.1 1 - 12 Month 0.1 to
    0.8 ... Adult : Male 0.6 to 1.2") and the Fib-4 risk tiers ("Low Risk : < 1.3
    Intermediate Risk : 1.3 - 2.62 High Risk : > 2.62") both print several bounds that
    apply under different conditions. Picking one would produce a confident wrong flag,
    so these are refused and the row is left to the clinic range or marked unmatched.
    """
    stripped = _DIGIT_ONLY_PARENS_RE.sub(" ", text)
    matches = len(_INTERVAL_RE.findall(stripped))
    matches += len(_UPPER_ONLY_RE.findall(stripped))
    matches += len(_LOWER_ONLY_RE.findall(stripped))
    return matches > 1


# Age qualifiers printed inside a range block. Their presence means the block is stratified by
# age as well as by whatever else it splits on.
_AGE_BAND_RE = re.compile(
    r"\b(month|months|year|years|yr|yrs|adult|adults|child|children|infant|infants|neonate|"
    r"neonates|newborn|newborns|paediatric|pediatric)\b",
    re.IGNORECASE,
)


def has_age_bands(text: str | None) -> bool:
    """True when a printed range is stratified by age.

    `CREATININE` prints five bands -- `0 - 1 Month`, `1 - 12 Month`, `1 - 16 Years`, then
    `Adult : Male` and `Female`. Only the last two carry sex markers, so selecting the male
    branch happens to return the adult bounds on this template. That is the right answer for an
    adult, but it is the *printed order* that makes it so, not anything the code reasoned about,
    and the patient's age is redacted. The caller uses this to disclose the assumption rather
    than let it pass silently.
    """
    return bool(text and _AGE_BAND_RE.search(text))


def looks_like_range(text: str | None) -> bool:
    """True when text is shaped like a reference range, whether or not it can be reduced to
    one pair of bounds.

    Deliberately looser than `parse`, which refuses multi-tier text like Fib-4's risk ladder
    and creatinine's age bands. For telling a *range column* from a *value column* those still
    count as ranges -- the question is which column the text belongs in, not whether a single
    comparison can be made from it.
    """
    if not text:
        return False
    cleaned = " ".join(text.split())
    if not _HAS_DIGIT_RE.search(cleaned):
        return False
    stripped = _DIGIT_ONLY_PARENS_RE.sub(" ", cleaned)
    return bool(
        _INTERVAL_RE.search(stripped)
        or _UPPER_ONLY_RE.search(stripped)
        or _LOWER_ONLY_RE.search(stripped)
        or _MALE_MARKER_RE.search(stripped)
        or _FEMALE_MARKER_RE.search(stripped)
    )


def parse(text: str | None, sex: str | None = None) -> PrintedRange | None:
    """Parses a printed reference range. Returns None when no bound can be read.

    `sex` selects a branch of a two-branch range ("male"/"female"); with two branches and
    no sex, this returns None rather than guessing.
    """
    if not text:
        return None
    cleaned = " ".join(text.split())
    if not cleaned or not _HAS_DIGIT_RE.search(cleaned):
        return None

    branches = _sex_branches(cleaned)

    # Ambiguity is checked before the single-marker path below, not after: the
    # age-stratified creatinine block ends in "Adult : Male 0.6 to 1.2", so treating its
    # lone "Male" as a sex branch would hand back the *neonate* bounds (0 - 1) for an adult
    # male. Two genuine sex branches are handled above and are not ambiguous.
    if not branches and _is_ambiguous(cleaned):
        return None

    # A single printed branch is just as sex-dependent as two. Report 3's haemoglobin row
    # OCRs as "12-14(F)" alone; applying it to a patient whose sex is unknown would call a
    # male-range-low haemoglobin normal. Refuse unless the sex is known and matches.
    if not branches and (_MALE_MARKER_RE.search(cleaned) or _FEMALE_MARKER_RE.search(cleaned)):
        wanted = (sex or "").strip().lower()
        marker_sex = "female" if _FEMALE_MARKER_RE.search(cleaned) else "male"
        if wanted != marker_sex:
            return PrintedRange(low=None, high=None, text=cleaned, sex_specific=True)
        low, high = _parse_single(cleaned)
        if low is None and high is None:
            return PrintedRange(low=None, high=None, text=cleaned, sex_specific=True)
        return PrintedRange(low=low, high=high, text=cleaned, sex_specific=True)
    if branches:
        wanted = (sex or "").strip().lower()
        matching = [branch for branch_sex, branch in branches if branch_sex == wanted]
        if not matching:
            # Two printed branches, unknown patient sex: refuse rather than pick one.
            return PrintedRange(low=None, high=None, text=cleaned, sex_specific=True)
        low, high = _parse_single(matching[0])
        if low is None and high is None:
            return PrintedRange(low=None, high=None, text=cleaned, sex_specific=True)
        return PrintedRange(low=low, high=high, text=cleaned, sex_specific=True)

    low, high = _parse_single(cleaned)
    if low is None and high is None:
        return None
    return PrintedRange(low=low, high=high, text=cleaned)
