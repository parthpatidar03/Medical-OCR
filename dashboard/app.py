"""Streamlit dashboard for manually testing the /v1/reports/analyze endpoint.

This is not part of the service itself and does not replace the client application,
which per the PRD is the system of record for how doctors see this data. It exists
purely as a developer/QA tool: upload a report PDF, see the same structured JSON the
client application would receive, rendered so a human can sanity-check it.

Run alongside the API (from the repo root):
    uv run uvicorn app.main:app
    uv run --group dashboard streamlit run dashboard/app.py
"""

import os
import sys
from pathlib import Path

import requests
import streamlit as st

# Streamlit runs this file as a script, so the repo root is not on the path by default and
# `app.qa` would not import. The QA lookup is deliberately shared with the service rather than
# reimplemented here, so that what the chat says and what the JSON says can never drift apart.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import qa  # noqa: E402  (must follow the sys.path fix above)

DEFAULT_API_BASE_URL = os.environ.get("MEDOCR_API_BASE_URL", "http://localhost:8000")

FLAG_ICONS = {
    "normal": "🟢",
    "abnormal": "🟠",
    "critical": "🔴",
    "unmatched": "⚪",
}

st.set_page_config(page_title="Medical Report OCR — Test Dashboard", layout="wide")
st.title("Medical Report OCR & Comprehension — Test Dashboard")
st.caption(
    "Internal testing tool only. This is not the doctor-facing UI — the client "
    "application owns real rendering and traceability display, per the PRD."
)

with st.sidebar:
    st.header("Request")
    api_base_url = st.text_input("API base URL", value=DEFAULT_API_BASE_URL)
    clinic_id = st.text_input("Clinic ID", value="demo-clinic")
    # Several printed ranges are sex-specific and the reports have the patient block
    # redacted, so without this those rows are refused rather than guessed.
    sex = st.selectbox("Patient sex (optional)", ["(not supplied)", "male", "female"])
    uploaded_file = st.file_uploader("Report PDF", type=["pdf"])
    submitted = st.button("Analyze", type="primary", disabled=uploaded_file is None)

if "response" not in st.session_state:
    st.session_state.response = None

if submitted and uploaded_file is not None:
    with st.spinner("Analyzing report — the first request after server startup may be slow while models load..."):
        try:
            form = {"clinic_id": clinic_id}
            if sex != "(not supplied)":
                form["sex"] = sex
            resp = requests.post(
                f"{api_base_url}/v1/reports/analyze",
                data=form,
                files={"file": (uploaded_file.name, uploaded_file.getvalue(), "application/pdf")},
                timeout=1800,
            )
            resp.raise_for_status()
            st.session_state.response = resp.json()
        except requests.exceptions.RequestException as exc:
            st.session_state.response = None
            st.error(f"Request failed: {exc}")

data = st.session_state.response

if data is None:
    st.info("Upload a report PDF and click Analyze to see results here.")
    st.stop()

st.subheader("Report")
pages = data.get("pages", [])
failed_pages = [p for p in pages if p["status"] != "ok"]

col1, col2, col3, col4 = st.columns(4)
col1.metric("Clinic ID", data["clinic_id"])
col2.metric("Report ID", data["report_id"][:8] + "…")
col3.metric("Pages read", f"{len(pages) - len(failed_pages)}/{len(pages)}")
col4.metric("Warnings", len(data["warnings"]))

# Page accounting is the first thing to check: a result set that looks complete while a
# page failed to convert is the most dangerous output this service can produce.
if failed_pages:
    st.error(
        f"{len(failed_pages)} page(s) failed to convert and contributed no results: "
        + ", ".join(str(p["page"]) for p in failed_pages)
    )

if data["warnings"]:
    with st.expander(f"⚠️ {len(data['warnings'])} warning(s)", expanded=True):
        for warning in data["warnings"]:
            st.warning(warning)

if pages:
    with st.expander("Per-page accounting"):
        st.dataframe(
            [
                {
                    "page": p["page"],
                    "status": p["status"],
                    "results": p["result_count"],
                    "dropped lines": p["dropped_line_count"],
                    "error": p["error"] or "",
                }
                for p in pages
            ],
            hide_index=True,
        )

st.divider()
st.subheader("Ask about this report")
st.caption(
    "Answers are looked up from the extracted data and quoted back with their page and line. "
    "No model writes any of it — ask about something the report doesn't contain and it says so "
    "rather than guessing. This is a testing aid; the JSON below is the real output."
)

if "chat" not in st.session_state:
    st.session_state.chat = []

with st.expander("Things you can ask", expanded=not st.session_state.chat):
    st.markdown(
        "- `what is the hemoglobin?` — or any test name printed on the report\n"
        "- `what came back abnormal?`\n"
        "- `what needs review?`\n"
        "- `which pages were read?`\n"
        "- `what was dropped?`\n"
        "- `what prose did the report print?`\n"
        "- `give me an overview`"
    )

for role, message in st.session_state.chat:
    with st.chat_message(role):
        st.markdown(message)

if question := st.chat_input("Ask about a test, or what came back abnormal…"):
    reply = qa.answer(question, data)
    st.session_state.chat.append(("user", question))
    st.session_state.chat.append(("assistant", reply.text))
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        st.markdown(reply.text)
        if not reply.answered:
            st.caption("Nothing in the report matched, so nothing was answered.")

st.divider()
st.subheader(f"Table Results ({len(data['table_results'])})")

if not data["table_results"]:
    st.caption("No table rows extracted.")
else:
    for row in data["table_results"]:
        icon = FLAG_ICONS.get(row["flag"], "⚪")
        status_badge = "🔎 uncertain" if row["status"] == "uncertain" else "✓ ok"
        matched = row["matched_canonical_name"] or "_unmatched_"
        rr = row["reference_range"]
        # Which authority produced the flag is load-bearing, so it goes in the header.
        authority = f" · range from **{rr['source']}**" if rr else ""
        header = (
            f"{icon} **{row['raw_test_name']}** → {matched} — "
            f"{row['flag'].upper()} ({status_badge}){authority}"
        )

        with st.expander(header):
            c1, c2 = st.columns(2)
            with c1:
                unit = row.get("printed_unit_text") or row["raw_unit_text"] or ""
                st.write("**Value as printed:**", row["raw_value_text"], unit)
                if row.get("secondary_value_text"):
                    st.write("**Second printed figure:**", f"({row['secondary_value_text']})")
                if row.get("printed_unit_text") and row["printed_unit_text"] != row["raw_unit_text"]:
                    st.caption(f"OCR read the unit as `{row['raw_unit_text']}`; restored to `{unit}`")
                st.write("**Value kind:**", row.get("value_kind", "numeric"))
                st.write("**Parsed value:**", row["value"])
                st.write("**Normalized:**", row["normalized_value"], row["normalized_unit"] or "")
                if row.get("section"):
                    st.write("**Report section:**", row["section"])
            with c2:
                # The range printed on the report comes first: it is what the doctor can see on
                # the page, whichever authority produced the flag.
                if row.get("printed_range_text"):
                    st.write("**Printed on the report:**", f"`{row['printed_range_text']}`")
                if row.get("matched_tier"):
                    st.write("**Report's own band:**", f"**{row['matched_tier']}**")
                    st.caption("Reported as printed; no normal/abnormal verdict is derived from a band label.")
                if rr:
                    low = "−∞" if rr["low"] is None else rr["low"]
                    high = "∞" if rr["high"] is None else rr["high"]
                    st.write("**Judged against:**", f"{low}–{high} (from **{rr['source']}**)")
                    if rr["critical_low"] is not None or rr["critical_high"] is not None:
                        st.write("**Critical range:**", f"≤{rr['critical_low']} or ≥{rr['critical_high']}")
                cr = row.get("clinic_range")
                if cr and (not rr or rr.get("source") != "clinic"):
                    st.caption(f"Clinic file says {cr['low']}–{cr['high']} for this test (not used for the flag)")
                st.write("**Confidence:**", f"{row['confidence']:.2f}")
                source = row["source"]
                if source.get("table_index") is not None:
                    where = f"table {source['table_index']}, row {source['row_index']}"
                else:
                    where = f"line {source.get('line_index')}"
                st.write("**Source:**", f"page {source['page']}, {where}")
            if row.get("reason"):
                st.info(row["reason"])

st.divider()
st.subheader(f"Narrative Results ({len(data['narrative_results'])})")

if not data["narrative_results"]:
    st.caption("No narrative text extracted.")
else:
    # Nothing here is summarized or reworded -- it is the page's own prose, copied. A
    # conclusion the report printed itself is the clinically useful part, so it opens expanded.
    KIND_ICONS = {"conclusion": "📌", "note": "📝", "other": "📄"}
    for item in data["narrative_results"]:
        kind = item.get("kind", "other")
        label = f" — **{item['label']}**" if item.get("label") else ""
        source = item["source"]
        header = f"{KIND_ICONS.get(kind, '📄')} Page {source['page']} · {kind}{label}"

        with st.expander(header, expanded=kind == "conclusion"):
            st.write(item["text"])
            st.caption(
                f"Reproduced verbatim from page {source['page']}, paragraph {source['paragraph_index']}"
            )

st.divider()
dropped = data.get("dropped_lines", [])
st.subheader(f"Dropped Lines ({len(dropped)})")
st.caption(
    "Printed lines that carried no result, with the reason each was not used. Nothing "
    "leaves the pipeline unaccounted for — scan this for content that should have been "
    "extracted."
)
if dropped:
    st.dataframe(
        [
            {
                "page": d["source"]["page"],
                "reason": d["reason"],
                "text": d["text"],
            }
            for d in dropped
        ],
        hide_index=True,
        use_container_width=True,
    )

st.divider()
with st.expander("Raw JSON response"):
    st.json(data)
