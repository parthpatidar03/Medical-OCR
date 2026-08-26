"""Answers questions about an analyzed report by quoting it, never by composing prose.

This backs the chat panel in [dashboard/app.py](../dashboard/app.py), which exists so a
human can interrogate a result set while testing. The doctor-facing product is the JSON
response; per the PRD this service renders nothing.

**No model runs here, and nothing is generated.** Every figure in an answer is copied out of
the analyzed response, and every answer carries the page and line it came from. That is the
only chat design compatible with the owner's rule -- only state what is a word-for-word match,
otherwise say you cannot judge it. A language model asked "what is the hemoglobin?" can produce
a plausible wrong number; a dictionary lookup cannot.

Matching a question to a test is deliberately dumb: normalized token overlap against the test
name as printed, the canonical name it matched, and the section heading. It is not trying to
understand the question. When nothing scores well enough it says so rather than answering the
nearest thing it found -- the same open-set problem that made `NAME_MATCH_FLOOR` necessary
(docs/REAL_REPORT_FINDINGS.md §6.4) applies just as much to a chat box.
"""

import re
from dataclasses import dataclass, field

# Words that carry no signal about *which* test is being asked about.
_STOPWORDS = frozenset(
    """
    a an and are as at be by can could do does for from get give had has have how i in is it
    its me my of on or please show tell that the their there these this to told was were what
    whats when where which who whose why will with you your value values result results
    reading readings level levels report test tests patient
    """.split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Below this share of the question's meaningful words matching a row, the question is treated as
# unanswerable rather than answered with the closest row found.
MATCH_FLOOR = 0.5

_ABNORMAL_INTENT = re.compile(
    r"\b(abnormal|out of range|outside|flagged|flag|problem|problems|wrong|concern|concerns|"
    r"critical|high|low|notable|worry|worrying|issue|issues)\b",
    re.IGNORECASE,
)
_REVIEW_INTENT = re.compile(
    r"\b(uncertain|unmatched|review|unsure|unknown|could ?n.?t|cannot|can.?t judge|no range)\b",
    re.IGNORECASE,
)
_PAGE_INTENT = re.compile(r"\b(page|pages|failed|fail|convert|converted|coverage)\b", re.IGNORECASE)
_DROPPED_INTENT = re.compile(r"\b(dropped|discarded|ignored|skipped|left out|not used)\b", re.IGNORECASE)
_NARRATIVE_INTENT = re.compile(
    r"\b(impression|conclusion|note|notes|narrative|comment|comments|remark|remarks|prose|text)\b",
    re.IGNORECASE,
)
_OVERVIEW_INTENT = re.compile(
    r"\b(summary|summarise|summarize|overview|everything|all|how many|count|counts)\b", re.IGNORECASE
)


@dataclass
class Answer:
    text: str
    # Rows or pages the answer was built from, so the UI can link back to the source.
    citations: list[dict] = field(default_factory=list)
    # False when the question could not be answered from the report. The caller should show the
    # text as-is; it explains what is missing rather than guessing.
    answered: bool = False


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1}


def _row_tokens(row: dict) -> set[str]:
    return (
        _tokens(row.get("raw_test_name"))
        | _tokens(row.get("matched_canonical_name"))
        | _tokens(row.get("section"))
    )


def _where(source: dict) -> str:
    page = source.get("page")
    if source.get("table_index") is not None:
        return f"page {page}, table {source['table_index']} row {source['row_index']}"
    if source.get("line_index") is not None:
        return f"page {page}, line {source['line_index']}"
    return f"page {page}"


def describe_row(row: dict) -> str:
    """One row, quoted. Every figure here is copied from the response."""
    parts = [f"**{row['raw_test_name']}** — {row['raw_value_text']}"]
    unit = row.get("printed_unit_text") or row.get("raw_unit_text")
    if unit:
        parts[0] += f" {unit}"
    if row.get("secondary_value_text"):
        parts[0] += f" ({row['secondary_value_text']})"

    printed = row.get("printed_range_text")
    if printed:
        parts.append(f"Range printed on the report: `{printed}`")

    if row.get("matched_tier"):
        parts.append(
            f"The report prints bands rather than one range; its own bands place this in "
            f"**{row['matched_tier']}**"
        )

    reference = row.get("reference_range")
    if reference:
        source = reference.get("source")
        if source == "report":
            parts.append(f"Judged against the report's own range → **{row['flag']}**")
        else:
            low, high = reference.get("low"), reference.get("high")
            parts.append(
                f"Judged against the {source} range {low}–{high} → **{row['flag']}**"
                + (" (the report printed no usable range)" if not printed else "")
            )
    else:
        parts.append(f"**{row['flag']}** — no range was available to judge this")

    clinic = row.get("clinic_range")
    if clinic and reference and reference.get("source") != "clinic":
        parts.append(f"The clinic file says {clinic.get('low')}–{clinic.get('high')} for this test")

    if row.get("status") == "uncertain":
        parts.append("Marked **uncertain** — needs a human check")
    if row.get("reason"):
        parts.append(f"_{row['reason']}_")
    parts.append(f"Source: {_where(row['source'])}")
    return "\n\n".join(parts)


def _rows_matching(question: str, rows: list[dict]) -> list[dict]:
    asked = _tokens(question)
    if not asked:
        return []
    scored = []
    for row in rows:
        overlap = asked & _row_tokens(row)
        if overlap:
            scored.append((len(overlap) / len(asked), len(overlap), row))
    if not scored:
        return []
    best = max(score for score, _n, _row in scored)
    if best < MATCH_FLOOR:
        return []
    return [row for score, _n, row in sorted(scored, key=lambda s: (-s[0], -s[1])) if score == best]


def _flagged(rows: list[dict]) -> list[dict]:
    order = {"critical": 0, "abnormal": 1}
    flagged = [r for r in rows if r.get("flag") in order]
    return sorted(flagged, key=lambda r: (order[r["flag"]], r["source"]["page"]))


def answer(question: str, response: dict) -> Answer:
    """Answers `question` from `response`, or explains why it cannot."""
    asked = (question or "").strip()
    if not asked:
        return Answer(text="Ask me about a test on this report, or what came back abnormal.")

    rows = response.get("table_results", [])

    # A named test wins over a general intent: "is the hemoglobin abnormal?" is a question about
    # hemoglobin, even though it contains the word "abnormal".
    matches = _rows_matching(asked, rows)
    if matches:
        header = (
            f"Found {len(matches)} rows matching that:" if len(matches) > 1 else "Here is what the report says:"
        )
        return Answer(
            text=header + "\n\n" + "\n\n---\n\n".join(describe_row(r) for r in matches),
            citations=[r["source"] for r in matches],
            answered=True,
        )

    if _ABNORMAL_INTENT.search(asked):
        flagged = _flagged(rows)
        if not flagged:
            return Answer(
                text="Nothing on this report came back abnormal or critical. "
                f"{len(rows)} rows were extracted and all of them sat inside their range.",
                answered=True,
            )
        return Answer(
            text=f"{len(flagged)} rows are outside their range:\n\n"
            + "\n\n---\n\n".join(describe_row(r) for r in flagged),
            citations=[r["source"] for r in flagged],
            answered=True,
        )

    if _REVIEW_INTENT.search(asked):
        needs = [r for r in rows if r.get("status") == "uncertain" or r.get("flag") == "unmatched"]
        if not needs:
            return Answer(text="Every extracted row was judged against a range. Nothing needs review.", answered=True)
        lines = [
            f"- **{r['raw_test_name']}** {r['raw_value_text']} — {r.get('reason') or r['flag']} ({_where(r['source'])})"
            for r in needs
        ]
        return Answer(
            text=f"{len(needs)} rows need a human check:\n\n" + "\n".join(lines),
            citations=[r["source"] for r in needs],
            answered=True,
        )

    if _PAGE_INTENT.search(asked):
        pages = response.get("pages", [])
        failed = [p for p in pages if p.get("status") != "ok"]
        text = f"{len(pages) - len(failed)} of {len(pages)} pages were read."
        if failed:
            text += "\n\nThese failed and contributed nothing:\n" + "\n".join(
                f"- page {p['page']}: {p.get('error')}" for p in failed
            )
        else:
            text += " None failed."
        text += "\n\n" + "\n".join(
            f"- page {p['page']}: {p['result_count']} results, {p['dropped_line_count']} lines dropped"
            for p in pages
        )
        return Answer(text=text, answered=True)

    if _DROPPED_INTENT.search(asked):
        dropped = response.get("dropped_lines", [])
        if not dropped:
            return Answer(text="No printed lines were dropped.", answered=True)
        by_reason: dict[str, int] = {}
        for line in dropped:
            by_reason[line["reason"]] = by_reason.get(line["reason"], 0) + 1
        breakdown = "\n".join(f"- {reason}: {count}" for reason, count in sorted(by_reason.items()))
        sample = "\n".join(
            f"- `{line['text'][:90]}` — {line['reason']} (page {line['source']['page']})" for line in dropped[:10]
        )
        return Answer(
            text=f"{len(dropped)} printed lines carried no result. By reason:\n\n{breakdown}\n\nFirst few:\n\n{sample}",
            answered=True,
        )

    if _NARRATIVE_INTENT.search(asked):
        narrative = response.get("narrative_results", [])
        if not narrative:
            return Answer(text="This report has no prose blocks — it is all result rows.", answered=True)
        blocks = [
            f"**{n.get('label') or n.get('kind')}** (page {n['source']['page']}):\n\n> {n['text']}" for n in narrative
        ]
        return Answer(
            text="Printed prose, reproduced exactly as printed:\n\n" + "\n\n".join(blocks),
            citations=[n["source"] for n in narrative],
            answered=True,
        )

    if _OVERVIEW_INTENT.search(asked):
        pages = response.get("pages", [])
        flags: dict[str, int] = {}
        for row in rows:
            flags[row["flag"]] = flags.get(row["flag"], 0) + 1
        breakdown = ", ".join(f"{count} {flag}" for flag, count in sorted(flags.items())) or "none"
        return Answer(
            text=(
                f"{len(rows)} results across {len(pages)} pages: {breakdown}. "
                f"{len(response.get('narrative_results', []))} prose blocks, "
                f"{len(response.get('dropped_lines', []))} lines dropped with a reason, "
                f"{len(response.get('warnings', []))} warnings."
            ),
            answered=True,
        )

    available = sorted({r["raw_test_name"] for r in rows})
    listing = ", ".join(available[:25]) + ("…" if len(available) > 25 else "")
    return Answer(
        text=(
            "I don't have anything in this report that matches that, so I'd rather say so than "
            "guess at the nearest thing.\n\n"
            f"The report contains these tests: {listing}\n\n"
            "You can also ask what came back abnormal, what needs review, which pages were read, "
            "what was dropped, or what prose the report printed."
        ),
        answered=False,
    )
