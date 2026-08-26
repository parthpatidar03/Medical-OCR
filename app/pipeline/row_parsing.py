"""Decides what a printed line *is*, and parses result lines into their parts.

This is the routing seam. Docling's own table/text label turned out not to be usable for
routing: on the real lab reports the same template is classified as a `TableItem` on some
pages and as loose text items on others, so five of nine pathology pages -- including the
complete blood count -- never reached the table pipeline. Routing therefore keys on the
*shape of the content*: a line that resolves to `name value [unit] [printed range]`, or to
`name : qualitative-result`, is a result row whichever Docling label it arrived under.

Everything else is classified explicitly -- page scaffolding, section headers, column
headers, prose, or unreadable noise -- so that nothing is dropped without a recorded
reason.
"""

import re
from dataclasses import dataclass

from app.pipeline import printed_ranges

Classification = str  # "result" | "section_header" | "column_header" | "scaffolding" | "prose" | "noise"

# A value token is a whole whitespace-delimited token that is entirely numeric, with an
# optional attached percent sign. Requiring the whole token keeps names that merely
# contain a digit ("Fib-4", "HBA1c", "M.C.V.") from being read as values.
_VALUE_TOKEN_RE = re.compile(r"^([+-]?\d+(?:[.,]\d+)?)\s*(%)?$")

# Parenthesised digit-only groups are a second presentation of the same value (the
# differential count prints "64 %( 4736 )"), not part of the unit.
_DIGIT_ONLY_PARENS_RE = re.compile(r"\(\s*[\d.,\s+%-]*\)")

_RANGE_START_RE = re.compile(
    r"(?<![\d.])[+-]?\d+(?:[.,]\d+)?\s*(?:-|–|—|to)\s*[+-]?\d+(?:[.,]\d+)?(?![\d.])"
    r"|(?:below|upto|up\s*to|less\s*than|under|more\s*than|greater\s*than|above|over)\s*[+-]?\d"
    r"|(?:<|>|≤|≥|<=|>=)\s*[+-]?\d"
    r"|(?:\bmale\b|\bfemale\b|\badult\b)",
    re.IGNORECASE,
)

# Qualitative results seen across the corpus: urine chemistry/microscopy, peripheral
# smear, and the neuropathy studies all report these instead of a number.
_QUALITATIVE_RE = re.compile(
    r"^(?:"
    r"nil|absent|present(?:\s*\++)?|\+{1,4}|negative|positive|normal|abnormal|"
    r"not\s+seen|none|trace|traces|adequate|reactive|non[-\s]?reactive|clear|"
    r"pale\s+yellow|yellow|straw|turbid|occasional|few|plenty|sterile|no\s+growth"
    r")\b",
    re.IGNORECASE,
)

# Per-page furniture on every report page. These carry no result and are dropped with a
# reason rather than fed to either pipeline.
#
# The header band is a special case: its fields sit at the same printed height, so line
# assembly correctly merges them into one line ("Name Age/Sex File No. Date ID
# 04-08-2026 203 (PKG)"). A line is therefore scaffolding when it consists of *nothing
# but* these fields -- matched repeatedly rather than once -- otherwise the trailing file
# number would be read as a result value.
_SCAFFOLDING_FIELD = (
    r"(?:"
    r"name|age\s*/\s*sex|age|sex|file\s*no\.?|date|id|ref(?:erred)?\s*by|"
    r"reg(?:istration)?\s*no\.?|patient\s*name|sample\s*(?:type|collected)|"
    r"report(?:ed)?\s*(?:on|date)?|printed\s*on|page\s*\d+(?:\s*of\s*\d+)?|"
    r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,4}\s*\(\s*\w+\s*\)|"
    r"lab\s*no\.?|barcode|signature|authori[sz]ed\s*signatory|end\s*of\s*report"
    r")"
)
_SCAFFOLDING_RE = re.compile(rf"^(?:{_SCAFFOLDING_FIELD}\s*[:.\-]?\s*)+$", re.IGNORECASE)

# The signing pathologist's block sits at the foot of each page and contains a
# registration number, so it parses as "name value" unless it is recognised as furniture.
_SIGNATURE_RE = re.compile(
    r"\bdr\.|\bm\.?d\.?\b|\bmbbs\b|\bproprietor\b|\bpathologist\b|\bconsultant\b|"
    r"\breg\.?\s*(?:no\.?)?\s*\d|\bd\.?p\.?b\.?\b",
    re.IGNORECASE,
)

# Interpretation legends print one tier per line under a single test ("Border Line 4.0 -
# 10.0" beneath the PSA result). They look exactly like result rows, so they are matched
# by name and dropped as legend text rather than reported as findings.
_LEGEND_NAME_RE = re.compile(
    r"^(?:border\s*line|borderline|normal|abnormal|high|low|very\s+high|very\s+low|"
    r"desirable|optimal|near\s+optimal|above\s+optimal|high\s+risk|low\s+risk|"
    r"intermediate(?:\s+risk)?|moderate|severe|mild|equivocal|suspicious|positive|"
    r"negative|male|female|adult|children|child)$",
    re.IGNORECASE,
)

# Trailing words in the pre-range text that are ordinary English, not units: the PSA row
# prints "0.28 ng/ml. Normal Below 4.0", where "Normal" is the first legend tier.
_ENGLISH_WORD_RE = re.compile(r"^[A-Z][a-z]{2,}\.?$")

# The label of the *first* tier sits before the first number, so the range detector starts
# after it: "0.28 ng/ml. Normal Below 4.0" splits into unit "ng/ml. Normal" and range
# "Below 4.0", losing the word that says what band 4.0 is the top of. A tier label trailing
# the pre-range text is moved back onto the front of the range, where it was printed.
_TRAILING_TIER_LABEL_RE = re.compile(
    r"(?:\b(?:border\s*line|borderline|normal|abnormal|very\s+high|very\s+low|high\s*risk|"
    r"low\s*risk|intermediate(?:\s*risk)?|near\s*optimal|above\s*optimal|desirable|optimal|"
    r"moderate|severe|mild|equivocal|suspicious|high|low)\s*:?\s*)+$",
    re.IGNORECASE,
)

# Every token a reference range is allowed to be made of: figures, the words that join or
# bound them, the sex/age qualifiers that key a band, and the tier labels that name one.
# Used as a *whitelist* -- a line qualifies as a continuation of the range above it only
# when nothing outside this vocabulary is left over, so a test name or a sentence can never
# be mistaken for range text.
_RANGE_VOCABULARY_RE = re.compile(
    r"\d+(?:[.,]\d+)?"
    r"|[-–—:;,.()/%<>≤≥=+]"
    r"|\b(?:to|below|upto|up|less|greater|more|than|under|above|over|and|or)\b"
    r"|\b(?:m|f|male|female|males|females|adult|adults|child|children|infant|infants|"
    r"newborn|neonate|day|days|week|weeks|wk|wks|month|months|mth|mths|year|years|yr|yrs)\b"
    r"|\b(?:border|borderline|line|normal|abnormal|desirable|optimal|near|intermediate|"
    r"risk|moderate|severe|mild|equivocal|suspicious|positive|negative|high|low|very|"
    r"deficient|insufficient|sufficient|excess|toxic|therapeutic|target)\b"
    r"|\s+",
    re.IGNORECASE,
)

# A continuation is a fragment, not a paragraph. Both limits are well above the longest
# band printed anywhere in the corpus ("Adult : Male 0.6 to 1.2" is 23 characters).
MAX_RANGE_CONTINUATION_CHARS = 80
MAX_RANGE_CONTINUATION_WORDS = 10


def is_range_continuation(text: str) -> bool:
    """True when a line carries nothing but a further band of a reference range.

    Reports print laddered ranges one band per line -- `14-18 (M)` under `12-14 (F)`,
    `Border Line 4.0 - 10.0` under `Normal Below 4.0`, `Female 0.5 to 1.1` at the foot of
    creatinine's age table. Read on its own each of those is unclassifiable: `14-18 (M)` has
    no lowercase letters so it reads as a section heading, and `Border Line 4.0 - 10.0` has
    four words so it reads as prose. Either way the band was lost from the range and turned
    up somewhere it did not belong.

    The test is a vocabulary whitelist rather than a pattern match: after the figures, the
    joining words, the sex/age qualifiers and the tier labels are removed, *nothing* may
    remain. A line with a test name, a unit or any ordinary English in it therefore cannot
    qualify, whatever shape its numbers are in. The caller supplies the other half of the
    guarantee -- see `line_rows`, which only ever *extends* a range that was already printed
    on the row above, so this can never conjure a range for a row that printed none.
    """
    cleaned = " ".join(text.split())
    if not cleaned or len(cleaned) > MAX_RANGE_CONTINUATION_CHARS:
        return False
    if len(cleaned.split()) > MAX_RANGE_CONTINUATION_WORDS:
        return False
    if not printed_ranges.looks_like_range(cleaned):
        return False
    return not _RANGE_VOCABULARY_RE.sub("", cleaned).strip()

# Lines that open with one of these are commentary about the report, not a result, even
# when a year or a guideline number makes them look numeric.
_PROSE_LEAD_RE = re.compile(
    r"^(?:remark|remarks|note|notes|comment|comments|advice|advise|interpretation|"
    r"impression|conclusion|disclaimer|method|methodology|instruction|finding|findings|"
    r"history|indication|technique|comparison|recommendation|summary)s?\b\s*:?",
    re.IGNORECASE,
)

# A qualitative result is a short verdict ("Nil", "Present +++", "Adequate and
# morphologicaly normal."), not a sentence. Radiology prose is also written `LABEL: text`
# ("FINDINGS: There is a 2.5 cm nodular opacity ..."), so without these two limits a whole
# paragraph would be captured as one test's qualitative value instead of reaching the
# narrative pipeline.
MAX_QUALITATIVE_WORDS = 12
_DIGIT_RE = re.compile(r"\d")

# The three-column header, printed on every lab page and sometimes classified by Docling
# as a section header.
_COLUMN_HEADER_RE = re.compile(
    r"^(?=.*\b(?:investigation|test|parameter)\b)(?=.*\b(?:observed|value|result)\b)",
    re.IGNORECASE,
)

_SECTION_HEADER_HINTS = (
    "profile",
    "examination",
    "count",
    "screening",
    "smear",
    "function test",
    "panel",
)

_LETTER_RE = re.compile(r"[A-Za-z]")

# A test name is a label, not a sentence. Anything longer than this is prose that happens
# to contain a number (a guideline year, a dosage) and must not become a result row.
MAX_NAME_WORDS = 8
MAX_NAME_CHARS = 80

# Continuation lines in the peripheral-smear block are printed with a leading colon
# (":Leucocyte Count is Normal"), which belongs to the layout, not the name.
_LEADING_PUNCT_RE = re.compile(r"^[\s:;.\-–]+")

# Copulas left at the end of a name once the qualitative tail is split off
# ("Leucocyte Count is" -> "Leucocyte Count").
_NAME_TAIL_STOPWORDS = ("is", "are", "was", "were", "of", "for")


@dataclass
class ParsedRow:
    name: str
    value_text: str
    value_kind: str  # "numeric" | "qualitative"
    unit_text: str | None
    printed_range_text: str | None
    # The second figure some rows print in brackets beside the value: the differential rows
    # print `64 % ( 4736 )`, a percentage and the absolute count it corresponds to. Both are
    # on the paper, so both must come out.
    secondary_value_text: str | None = None


def _clean_unit(text: str) -> str | None:
    without_counts = _DIGIT_ONLY_PARENS_RE.sub(" ", text)
    cleaned = without_counts.strip().strip("()[]{},;:").strip()
    tokens = cleaned.split()
    # Drop trailing plain-English words: they are legend tiers printed between the value
    # and the range, not part of the unit.
    while len(tokens) > 1 and _ENGLISH_WORD_RE.match(tokens[-1]):
        tokens.pop()
    if len(tokens) == 1 and _ENGLISH_WORD_RE.match(tokens[0]) and "/" not in tokens[0]:
        return None
    cleaned = " ".join(tokens)
    if not cleaned:
        return None
    # A leftover bare number is not a unit.
    if not re.search(r"[A-Za-z%/^]", cleaned):
        return None
    return cleaned


_SECONDARY_VALUE_RE = re.compile(r"^[\d.,]+$")

# OCR drops the opening bracket on the narrow ones, reading `00 % ( 0 )` as `00% 0 )`. The
# number itself was read; only the bracket was lost, so recovering it restores what is printed
# rather than inventing anything. A bare number followed by a stray closing bracket has no
# other meaning in the value column.
_ORPHAN_CLOSE_RE = re.compile(r"(?<![\d.])([\d.,]+)\s*\)")


def _extract_secondary(text: str) -> tuple[str | None, str]:
    """Pulls the bracketed second figure out of the value column.

    `Neutrophils 64 % ( 4736 )` reports one result as two numbers -- a percentage and the
    absolute count. Both are printed, so dropping the bracketed one loses data that is on the
    paper. Only a bracket holding nothing but a number is taken; `(Direct)` and
    `(calculated)` are part of the test name and are left alone.
    """
    match = _DIGIT_ONLY_PARENS_RE.search(text)
    if match:
        inner = match.group(0).strip("()").strip()
        if inner and _SECONDARY_VALUE_RE.match(inner):
            return inner, f"{text[: match.start()]} {text[match.end() :]}"

    orphan = _ORPHAN_CLOSE_RE.search(text)
    if orphan:
        return orphan.group(1), f"{text[: orphan.start()]} {text[orphan.end() :]}"

    return None, text


def _split_unit_and_range(
    remainder: str, unit_from_value: str | None
) -> tuple[str | None, str | None, str | None]:
    match = _RANGE_START_RE.search(remainder)
    if match:
        before, range_text = remainder[: match.start()], remainder[match.start() :].strip()
        # "ng/ml. Normal" + "Below 4.0" -> "ng/ml." + "Normal Below 4.0".
        label = _TRAILING_TIER_LABEL_RE.search(before)
        if label:
            range_text = f"{before[label.start():].strip()} {range_text}".strip()
            before = before[: label.start()]
    else:
        before, range_text = remainder, None

    # Taken from the pre-range text only. The printed range packs its own bracketed pair
    # ("40-75(1600-8250)"), which belongs to the range and must not be read as the value's
    # second figure.
    secondary, before = _extract_secondary(before)

    unit = unit_from_value or _clean_unit(before)
    return unit, (range_text or None), secondary


def _clean_name(raw: str) -> str:
    name = " ".join(raw.split()).strip(" \t:;")
    words = name.split()
    while words and words[-1].lower() in _NAME_TAIL_STOPWORDS:
        words.pop()
    return " ".join(words)


def _is_plausible_name(name: str) -> bool:
    return (
        bool(name)
        and _LETTER_RE.search(name) is not None
        and ":" not in name
        and len(name) <= MAX_NAME_CHARS
        and len(name.split()) <= MAX_NAME_WORDS
        and not _LEGEND_NAME_RE.match(name)
        and not _SIGNATURE_RE.search(name)
    )


def _parse_numeric(text: str) -> ParsedRow | None:
    tokens = text.split()
    for idx, token in enumerate(tokens):
        if idx == 0:
            # A line that opens with a number is a chart tick label or a numbered list
            # item, not "name value".
            continue
        match = _VALUE_TOKEN_RE.match(token)
        if not match:
            continue
        name = _clean_name(" ".join(tokens[:idx]))
        if not _is_plausible_name(name):
            return None
        value_text = match.group(1)
        unit_from_value = "%" if match.group(2) else None
        remainder = " ".join(tokens[idx + 1 :])
        unit, range_text, secondary = _split_unit_and_range(remainder, unit_from_value)
        return ParsedRow(
            name=name,
            value_text=value_text,
            value_kind="numeric",
            unit_text=unit,
            printed_range_text=range_text,
            secondary_value_text=secondary,
        )
    return None


def _is_qualitative_verdict(text: str) -> bool:
    return bool(text) and len(text.split()) <= MAX_QUALITATIVE_WORDS and not _DIGIT_RE.search(text)


def _parse_qualitative(text: str) -> ParsedRow | None:
    if ":" in text:
        name, _, rest = text.partition(":")
        name, rest = _clean_name(name), rest.strip()
        if _is_plausible_name(name) and _is_qualitative_verdict(rest):
            return ParsedRow(
                name=name,
                value_text=rest,
                value_kind="qualitative",
                unit_text=None,
                printed_range_text=None,
            )
        return None

    # No colon: accept "Macroalbuminurea Negative" only when the tail is a known
    # qualitative result, so arbitrary prose is not mistaken for a result row.
    tokens = text.split()
    for split_at in range(1, len(tokens)):
        tail = " ".join(tokens[split_at:])
        if _QUALITATIVE_RE.match(tail):
            name = _clean_name(" ".join(tokens[:split_at]))
            if _is_plausible_name(name):
                return ParsedRow(
                    name=name,
                    value_text=tail,
                    value_kind="qualitative",
                    unit_text=None,
                    printed_range_text=None,
                )
            return None
    return None


def parse_result_line(text: str) -> ParsedRow | None:
    """Parses a line into a result row, or returns None if it isn't one."""
    cleaned = _LEADING_PUNCT_RE.sub("", " ".join(text.split()))
    if not cleaned or _PROSE_LEAD_RE.match(cleaned):
        return None
    return _parse_numeric(cleaned) or _parse_qualitative(cleaned)


def classify(text: str, labels: list[str] | None = None) -> tuple[Classification, ParsedRow | None]:
    """Classifies a printed line and, for result lines, returns its parsed parts."""
    cleaned = _LEADING_PUNCT_RE.sub("", " ".join(text.split()))
    if not cleaned:
        return "noise", None

    if _SCAFFOLDING_RE.match(cleaned) or _SIGNATURE_RE.search(cleaned):
        return "scaffolding", None
    if _COLUMN_HEADER_RE.match(cleaned):
        return "column_header", None

    parsed = parse_result_line(cleaned)
    if parsed is not None:
        return "result", parsed

    # Not a result row. Anything without letters is OCR noise or a chart tick label.
    if not _LETTER_RE.search(cleaned):
        return "noise", None

    lowered = cleaned.lower()
    words = cleaned.split()
    is_section_label = (labels is not None and "section_header" in labels) or any(
        hint in lowered for hint in _SECTION_HEADER_HINTS
    )
    # Headings and report titles on these templates are printed in full caps, which is a
    # more reliable signal than the keyword hints ("LAB REPORT - CBC / METABOLIC PANEL"
    # carries no hint word yet is plainly a title).
    if (is_section_label or cleaned.isupper()) and len(words) <= 8:
        return "section_header", None

    if len(words) >= 4:
        return "prose", None
    return "noise", None


def printed_range_for(parsed: ParsedRow, sex: str | None = None) -> printed_ranges.PrintedRange | None:
    return printed_ranges.parse(parsed.printed_range_text, sex=sex)
