"""Measures extraction accuracy against the hand-transcribed answer key.

"Accuracy" for this product means **faithful reproduction of what is printed on the
report** -- no swapped units, no misread digits, no substituted reference ranges. It does
not mean agreeing with a clinician about whether a value is healthy. So this tool measures
four things separately, because a single percentage would hide which one is broken:

1. **Row recall**  -- of the rows printed on the page, how many came out at all.
2. **Field fidelity** -- of the rows that came out, how many have the test name, observed
   value and unit character-for-character right.
3. **Range fidelity** -- of the rows that print a reference range, how many show *that*
   range rather than a substituted one or none.
4. **Secondary values** -- the bracketed absolute counts (`64 % ( 4736 )`) that are printed
   on the page and must not be dropped.

Usage -- against a saved response:

    uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json --response run.json

Usage -- driving a running API (needs `uv run uvicorn app.main:app`):

    uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json \
        --api http://localhost:8000 --sex male
"""

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# OCR renders the micro sign (U+00B5) and Greek mu (U+03BC) interchangeably, and reports
# print the same unit with and without a trailing period. Neither is a transcription error,
# so both are normalized away before comparing.
_MU = {"μ": "µ"}
_PUNCT_RE = re.compile(r"[\s.\-_/():;,]+")


def _norm_name(text: str | None) -> str:
    if not text:
        return ""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return _PUNCT_RE.sub("", folded)


def _norm_unit(text: str | None) -> str:
    if not text:
        return ""
    folded = unicodedata.normalize("NFKC", text).casefold().strip()
    for greek, micro in _MU.items():
        folded = folded.replace(greek, micro)
    return _PUNCT_RE.sub("", folded)


def _norm_space(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def _norm_tight(text: str | None) -> str:
    """Whitespace-free comparison, for range text.

    Whether OCR emits `24 - 30` or `24- 30`, `35-40 (F)` or `35-40(F)`, the range it
    captured is the range the paper prints. Spacing inside a range carries no meaning here,
    so counting it as a mismatch would report a fidelity failure that does not exist.
    """
    if not text:
        return ""
    return "".join(unicodedata.normalize("NFKC", text).split()).casefold()


@dataclass
class Tally:
    report: str
    pages_on_paper: int = 0
    pages_reported: int = 0
    pages_failed: list[int] = field(default_factory=list)

    rows_on_paper: int = 0
    rows_extracted: int = 0
    rows_matched: int = 0
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)

    name_exact: int = 0
    name_partial: list[str] = field(default_factory=list)

    value_exact: int = 0
    value_wrong: list[str] = field(default_factory=list)
    unit_checked: int = 0
    unit_exact: int = 0
    unit_wrong: list[str] = field(default_factory=list)

    ranges_on_paper: int = 0
    range_reproduced: int = 0
    range_used: int = 0
    range_substituted: list[str] = field(default_factory=list)
    range_missed: list[str] = field(default_factory=list)
    range_text_differs: list[str] = field(default_factory=list)

    secondary_on_paper: int = 0
    secondary_captured: int = 0
    secondary_lost: list[str] = field(default_factory=list)


def _key(page: int, name: str | None, unit: str | None) -> tuple[int, str, str]:
    return (page, _norm_name(name), _norm_unit(unit))


def compare(truth: dict, response: dict) -> Tally:
    tally = Tally(report=truth["report"])
    tally.pages_on_paper = truth["page_count"]

    pages = response.get("pages", [])
    tally.pages_reported = len(pages)
    tally.pages_failed = [p["page"] for p in pages if p.get("status") != "ok"]

    # Index the pipeline's rows by (page, name, unit). Unit is part of the key because the
    # calcium rows legitimately repeat one name twice with different units.
    produced: dict[tuple[int, str, str], dict] = {}
    for row in response.get("table_results", []):
        page = row["source"]["page"]
        produced[_key(page, row.get("raw_test_name"), row.get("raw_unit_text"))] = row
    tally.rows_extracted = len(response.get("table_results", []))

    consumed: set[tuple[int, str, str]] = set()

    for page in truth["pages"]:
        page_no = page["page"]
        for want in page["rows"]:
            tally.rows_on_paper += 1
            label = f"p{page_no} {want['name']}" + (f" [{want['unit']}]" if want.get("unit") else "")

            key = _key(page_no, want["name"], want.get("unit"))
            got = produced.get(key)
            exact_name = got is not None
            if got is None:
                # Fall back to a name-only match: a wrong unit is a field error, not a
                # missing row, and reporting it as missing would double-count it.
                candidates = [
                    (k, v)
                    for k, v in produced.items()
                    if k[0] == page_no and k[1] == _norm_name(want["name"]) and k not in consumed
                ]
                if candidates:
                    key, got = candidates[0]
                    exact_name = True
            if got is None:
                # A name truncated at a line break ("TSH (THYROID STIMULATING HORMONE)" for
                # "... (Ultra High Sensitive)") is a name-fidelity error, not a lost row.
                # Counting it as missing AND as an unexpected extra would penalise it twice
                # and hide that the value was read correctly.
                wanted = _norm_name(want["name"])
                prefixes = [
                    (k, v)
                    for k, v in produced.items()
                    if k[0] == page_no
                    and k not in consumed
                    and k[1]
                    and (wanted.startswith(k[1]) or k[1].startswith(wanted))
                ]
                if prefixes:
                    key, got = max(prefixes, key=lambda kv: len(kv[0][1]))
            if got is None:
                tally.missing.append(label)
                continue

            consumed.add(key)
            tally.rows_matched += 1
            if exact_name:
                tally.name_exact += 1
            else:
                tally.name_partial.append(f"{label}: paper {want['name']!r} -> got {got.get('raw_test_name')!r}")

            if _norm_space(got.get("raw_value_text")) == _norm_space(want["value"]):
                tally.value_exact += 1
            else:
                tally.value_wrong.append(f"{label}: paper {want['value']!r} -> got {got.get('raw_value_text')!r}")

            if want.get("unit"):
                tally.unit_checked += 1
                # Scored against the unit the response reports as printed, which is what a
                # client displays. `raw_unit_text` keeps the uncorrected OCR for traceability.
                reported = got.get("printed_unit_text") or got.get("raw_unit_text")
                if _norm_unit(reported) == _norm_unit(want["unit"]):
                    tally.unit_exact += 1
                else:
                    tally.unit_wrong.append(f"{label}: paper {want['unit']!r} -> got {reported!r}")

            _score_range(tally, label, want, got)
            _score_secondary(tally, label, want, got)

    for key, row in produced.items():
        if key not in consumed:
            tally.extra.append(f"p{key[0]} {row.get('raw_test_name')!r} = {row.get('raw_value_text')!r}")

    return tally


def _score_range(tally: Tally, label: str, want: dict, got: dict) -> None:
    """Scores two different things that must not be conflated.

    **Reproduced** -- is the paper's range text in the output at all? This is pure fidelity,
    and it is independent of the patient's sex.

    **Used** -- did the paper's range produce the flag? This legitimately depends on sex: a
    range printed as `35-40 (F) 40-52 (M)` cannot judge a patient whose sex was not supplied,
    and refusing it there is correct behaviour, not a failure. Rolling the two together would
    make a correct refusal look like a lost range.
    """
    printed = want.get("printed_range")
    if not printed:
        return
    tally.ranges_on_paper += 1

    reproduced = got.get("printed_range_text")
    if _norm_tight(reproduced) == _norm_tight(printed):
        tally.range_reproduced += 1
    elif reproduced:
        tally.range_text_differs.append(f"{label}: paper {printed!r} -> captured {reproduced!r}")
    else:
        tally.range_missed.append(f"{label}: paper prints {printed!r}, output carries no printed range")

    reference = got.get("reference_range")
    if reference and reference.get("source") == "report":
        tally.range_used += 1
    elif reference:
        tally.range_substituted.append(
            f"{label}: paper prints {printed!r}, flag came from "
            f"{reference.get('low')}-{reference.get('high')} in the {reference.get('source')} file"
        )


def _score_secondary(tally: Tally, label: str, want: dict, got: dict) -> None:
    if not want.get("secondary_value"):
        return
    tally.secondary_on_paper += 1
    if _norm_space(got.get("secondary_value_text")) == _norm_space(want["secondary_value"]):
        tally.secondary_captured += 1
    else:
        tally.secondary_lost.append(f"{label}: paper prints ( {want['secondary_value']} ), not in output")


def _pct(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:.1f}%" if whole else "n/a"


def render(tally: Tally, verbose: bool) -> str:
    lines: list[str] = []
    add = lines.append

    add(f"{tally.report} — accuracy against the hand-transcribed answer key")
    add("")
    add(f"  pages on paper       {tally.pages_on_paper}")
    add(f"  pages accounted for  {tally.pages_reported}")
    if tally.pages_failed:
        add(f"  pages FAILED         {tally.pages_failed}")
    add("")
    add("  1. row recall")
    add(f"     rows on paper     {tally.rows_on_paper}")
    add(f"     rows extracted    {tally.rows_extracted}")
    add(f"     matched           {tally.rows_matched}  ({_pct(tally.rows_matched, tally.rows_on_paper)})")
    add(f"     missing           {len(tally.missing)}")
    add(f"     unexpected extra  {len(tally.extra)}")
    add("")
    add("  2. field fidelity (of matched rows)")
    add(f"     name exact        {tally.name_exact}/{tally.rows_matched}  ({_pct(tally.name_exact, tally.rows_matched)})")
    add(f"     value exact       {tally.value_exact}/{tally.rows_matched}  ({_pct(tally.value_exact, tally.rows_matched)})")
    add(f"     unit exact        {tally.unit_exact}/{tally.unit_checked}  ({_pct(tally.unit_exact, tally.unit_checked)})")
    add("")
    add("  3. range fidelity (rows that print a range)")
    add(f"     ranges on paper   {tally.ranges_on_paper}")
    add(
        f"     reproduced        {tally.range_reproduced}  "
        f"({_pct(tally.range_reproduced, tally.ranges_on_paper)})   <- paper's text is in the output"
    )
    add(
        f"     used for the flag {tally.range_used}  "
        f"({_pct(tally.range_used, tally.ranges_on_paper)})   <- sex-dependent ones need `sex`"
    )
    add(f"     substituted       {len(tally.range_substituted)}   <- another authority judged it")
    add(f"     captured wrong    {len(tally.range_text_differs)}")
    add(f"     not carried       {len(tally.range_missed)}")
    add("")
    add("  4. bracketed secondary values")
    add(f"     on paper          {tally.secondary_on_paper}")
    add(f"     captured          {tally.secondary_captured}")
    add(f"     lost              {len(tally.secondary_lost)}")

    sections = [
        ("rows missing from the output", tally.missing),
        ("rows in the output that are not on the paper", tally.extra),
        ("test names not captured in full", tally.name_partial),
        ("values read wrong", tally.value_wrong),
        ("units read wrong", tally.unit_wrong),
        ("ranges substituted for another authority", tally.range_substituted),
        ("ranges captured but not matching the paper", tally.range_text_differs),
        ("ranges printed on the paper but absent from the output", tally.range_missed),
        ("bracketed values dropped", tally.secondary_lost),
    ]
    for title, items in sections:
        if not items:
            continue
        add("")
        add(f"  {title} ({len(items)}):")
        shown = items if verbose else items[:12]
        for item in shown:
            add(f"     - {item}")
        if len(items) > len(shown):
            add(f"     ... and {len(items) - len(shown)} more (use --verbose)")

    return "\n".join(lines)


def fetch_from_api(base_url: str, pdf_path: Path, clinic_id: str, sex: str | None) -> dict:
    import requests  # imported lazily so the saved-response path needs no HTTP client

    form = {"clinic_id": clinic_id}
    if sex:
        form["sex"] = sex
    with open(pdf_path, "rb") as handle:
        reply = requests.post(
            f"{base_url.rstrip('/')}/v1/reports/analyze",
            data=form,
            files={"file": (pdf_path.name, handle.read(), "application/pdf")},
            timeout=3600,
        )
    reply.raise_for_status()
    return reply.json()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path, help="a tests/ground_truth/*.json answer key")
    parser.add_argument("--response", type=Path, help="a saved analyze response to score")
    parser.add_argument("--api", help="base URL of a running API to call instead")
    parser.add_argument("--pdf", type=Path, help="PDF to send; defaults to the answer key's source_pdf")
    parser.add_argument("--clinic-id", default="accuracy-harness")
    parser.add_argument("--sex", choices=["male", "female"])
    parser.add_argument("--save-response", type=Path, help="write the API response here for re-scoring")
    parser.add_argument("--verbose", action="store_true", help="list every discrepancy, not just the first few")
    args = parser.parse_args()

    truth = json.loads(args.truth.read_text(encoding="utf-8"))

    if args.response:
        response = json.loads(args.response.read_text(encoding="utf-8"))
    elif args.api:
        pdf_path = args.pdf or Path(truth["source_pdf"])
        if not pdf_path.exists():
            print(f"PDF not found: {pdf_path}", file=sys.stderr)
            return 2
        response = fetch_from_api(args.api, pdf_path, args.clinic_id, args.sex)
        if args.save_response:
            args.save_response.write_text(json.dumps(response, indent=2), encoding="utf-8")
    else:
        print("Pass either --response <saved.json> or --api <base-url>.", file=sys.stderr)
        return 2

    print(render(compare(truth, response), args.verbose))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
