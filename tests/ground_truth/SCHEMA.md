# The answer key: format and rules

These files record **what is actually printed on the real pathology reports**, read by eye
from rendered page images. They are the measuring stick for extraction accuracy: the
pipeline's output is compared against them, so they must never be produced from the
pipeline's own OCR output — that would confirm its mistakes instead of catching them.

Render pages with:

```bash
uv run python tools/render_page.py "Reports/1st path (1) (1).pdf" --out-dir <scratch>
```

## Never record patient-identifying data

The PDFs stay out of git (see `.gitignore`); these JSON files go in. So they must contain
**no** patient name, age, sex, file number, ID, collection/report date, referring doctor,
or signing pathologist name and registration number. The reports have the patient block
blacked out anyway, but the date, ID and signatory are legible — leave all of them out.

Record the *test data* only. If a page is nothing but a header and a signature, record it
with an empty `rows` list.

## Transcribe exactly, do not tidy up

The point of the exercise is fidelity, so copy characters as printed:

- Keep trailing punctuation in units: `mg/dl.`, `/Cu.mm.`, `mill./Cu.mm.`, `ng/ml.`
- Keep leading zeros in values: `03`, `00` — do not write `3` or `0`
- Keep the printed range's own spacing and wording: `Below 150`, `upto 5 : 1`,
  `More than 40 (M) More than 50 (F)`, `12-14 (F) 14-18 (M)`, `40-75(1600-8250)`
- A range printed across two lines is one range: `12-14 (F)` above `14-18 (M)` becomes
  `"12-14 (F) 14-18 (M)"`
- If a field is genuinely absent on the paper, use `null` — never invent it. Several rows
  (`B %`, `S %`, `HOMA 2 IR`) really do print no range and no unit.
- If you cannot read a character with certainty, put the whole row in `unreadable` with a
  note instead of guessing.

## Shape

```json
{
  "report": "1st_path",
  "page_count": 9,
  "pages": [
    {
      "page": 6,
      "section": "COMPLETE BLOOD COUNT",
      "rows": [
        {
          "name": "HEMOGLOBIN",
          "kind": "numeric",
          "value": "12.00",
          "unit": "g/dl.",
          "secondary_value": null,
          "secondary_unit": null,
          "printed_range": "12-14 (F) 14-18 (M)"
        },
        {
          "name": "Neutrophils",
          "kind": "numeric",
          "value": "64",
          "unit": "%",
          "secondary_value": "4736",
          "secondary_unit": null,
          "printed_range": "40-75(1600-8250)"
        },
        {
          "name": "Sugar",
          "kind": "qualitative",
          "value": "Nil",
          "unit": null,
          "secondary_value": null,
          "secondary_unit": null,
          "printed_range": null
        }
      ],
      "prose": [],
      "unreadable": [],
      "notes": null
    }
  ]
}
```

### Field meanings

| Field | Meaning |
|---|---|
| `section` | The page's own printed heading, spaced as printed (`COMPLETE BLOOD COUNT`). `null` if the page has none. A page with sub-headings records the sub-heading on each row's `section_override`. |
| `kind` | `numeric` when the observed value is a number; `qualitative` when it is a word verdict (`Nil`, `Absent`, `Present +++`, `Not Seen`, `Are Normocytic Hypochromic`). |
| `value` | The observed value, as printed, as a **string** so `03` and `12.00` survive. |
| `unit` | Unit as printed, or `null` when none is printed. |
| `secondary_value` | The second number some rows print in brackets — the differential counts print `64 % ( 4736 )`. The bracketed figure goes here. `null` when there isn't one. |
| `printed_range` | The reference range as printed, or `null` when the page prints none for that row. |
| `prose` | Verbatim sentences that are not result rows — notes, method statements, guideline citations, and any `IMPRESSION` / `ADVICE` conclusion text. Copy word for word. |
| `unreadable` | Anything on the page you could not transcribe with certainty. Each entry: `{"text": "<best guess>", "why": "<what was ambiguous>"}`. |
| `notes` | Free text about layout oddities worth knowing (a value merged into a header, a name split across two lines). |

### Rows printed twice in different units

`Total Calcium` prints `8.48 mg/dl` and `2.12 mmol/L` on consecutive lines under one name.
Record these as **two rows with the same `name`**, each with its own unit and its own
printed range. Do not merge them.

### Row or prose: decide per line, not per block

The peripheral-smear page prints a block of colon-led lines under one `* WBCs` bullet, and
they are not all the same kind of thing. Judge **each line on its own**:

| Printed line | Recorded as | Why |
|---|---|---|
| `:Toxix Granules : Absent` | row — `Toxix Granules` / `Absent` | name and verdict, explicit |
| `:Leucocyte Count is Normal` | row — `Leucocyte Count` / `Normal` | name and verdict, joined by "is" |
| `:There is Lymphocytosis (High Lymphocytes)` | **prose**, verbatim | no test name; naming it would be fabrication |

Applying one rule per line is what keeps the three keys comparable — the same rule
legitimately produces rows for some lines and prose for others, because the lines differ.
Deciding once for the whole block forces you either to invent a name or to delete the word
"is", and both are tampering.

A value cell that continues onto a second printed line with no name and no colon (`RBCs`
prints `Are Normocytic Hypochromic` above `Polychromatophilia not seen (No evidence of
Hemolysis)`) is **one value**, joined with a single space — not a second row and not prose.

A lone annotation stacked under a value, such as `(Normal)` beneath the reticulocyte figure,
is neither a result nor narrative. Describe it in `notes`; do not record it as prose or as a
value.

### Names split across lines

`TSH (THYROID STIMULATING HORMONE)` is followed by `(Ultra High Sensitive)` on the next
line. Record the full name as printed across both lines, joined with a single space, and
mention it in `notes`.
