"""Loads the last-resort general reference ranges from `data/general_ranges.md`.

Third and last authority, consulted only when the report prints no usable range **and** the
clinic file has no entry. See D14 in docs/DECISIONS.md and the file's own preamble.

The file is a Markdown table on purpose: the owner asked for something he can open and edit
without touching code. Code does the comparing, though — asking a language model to check whether
12.0 sits inside 13–17 would be slower, cost money and occasionally be wrong, for a job that is
one line of arithmetic.

Three kinds of entry, because one `low`/`high` pair cannot honestly express every test:

- `range`  — an ordinary band, judged normally.
- `staged` — reported in named bands (`eGFR`, `HbA1c`). The band is *named*, never converted into
  a normal/abnormal verdict, for the same reason a printed ladder is not: every value sits inside
  its own band, so a bounds-derived verdict would always say "normal" and mean nothing.
- `none`   — there is no reliable general range, so the row goes to a human. This is an answer,
  not a missing row. It is the correct entry wherever cutoffs genuinely differ between assays and
  publications, and it is what stops this file from becoming a place where numbers get invented.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from app.pipeline.printed_ranges import Tier

Kind = str  # "range" | "staged" | "none"

_ROW_RE = re.compile(r"^\s*\|(?P<cells>.+)\|\s*$")
_SEPARATOR_RE = re.compile(r"^[\s|:-]+$")
_NUM = r"[+-]?\d+(?:\.\d+)?"
_BAND_RE = re.compile(
    rf"^(?P<label>[^:]+):\s*(?:(?P<op><|>|<=|>=)\s*(?P<single>{_NUM})|(?P<low>{_NUM})\s*-\s*(?P<high>{_NUM}))$"
)


@dataclass(frozen=True)
class GeneralRange:
    test: str
    kind: Kind
    unit: str | None
    low: float | None
    high: float | None
    bands: tuple[Tier, ...]
    why: str | None

    @property
    def judgeable(self) -> bool:
        """False for `none` entries and for a `range` entry with no bounds at all."""
        if self.kind == "none":
            return False
        if self.kind == "staged":
            return bool(self.bands)
        return self.low is not None or self.high is not None


def _optional_float(raw: str) -> float | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_bands(raw: str) -> tuple[Tier, ...]:
    bands: list[Tier] = []
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = _BAND_RE.match(chunk)
        if not match:
            continue
        label = " ".join(match.group("label").split())
        if match.group("single") is not None:
            bound = float(match.group("single"))
            if match.group("op").startswith("<"):
                bands.append(Tier(label=label, low=None, high=bound))
            else:
                bands.append(Tier(label=label, low=bound, high=None))
        else:
            bands.append(Tier(label=label, low=float(match.group("low")), high=float(match.group("high"))))
    return tuple(bands)


def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def load(path: Path) -> dict[str, GeneralRange]:
    """Parses the Markdown table into entries keyed by normalized test name.

    Returns an empty mapping when the file is absent: the general fallback is optional, and its
    absence must degrade to "no general range" rather than breaking a report.
    """
    if not path.exists():
        return {}

    entries: dict[str, GeneralRange] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _ROW_RE.match(line)
        if not match or _SEPARATOR_RE.match(line):
            continue
        cells = [cell.strip() for cell in match.group("cells").split("|")]
        if len(cells) < 6:
            continue
        test, kind = cells[0], cells[1].lower()
        # Skip the header row and anything whose kind is not one we understand, rather than
        # guessing at a malformed line.
        if kind not in ("range", "staged", "none"):
            continue
        entry = GeneralRange(
            test=test,
            kind=kind,
            unit=cells[2] or None,
            low=_optional_float(cells[3]),
            high=_optional_float(cells[4]),
            bands=_parse_bands(cells[5]),
            why=(cells[6] if len(cells) > 6 else "") or None,
        )
        entries[_normalize(test)] = entry
    return entries


def lookup(entries: dict[str, GeneralRange], *names: str | None) -> GeneralRange | None:
    """Finds an entry by exact normalized name against any of `names`.

    Exact matching only -- no similarity, no nearest neighbour. A fuzzy match here would inherit
    the open-set failure that made `NAME_MATCH_FLOOR` necessary (docs/REAL_REPORT_FINDINGS.md
    6.4), except with a range nobody has ratified attached to it. If the name is not in the file,
    the row has no general range, which is the correct outcome.
    """
    for name in names:
        if not name:
            continue
        entry = entries.get(_normalize(name))
        if entry is not None:
            return entry
    return None
