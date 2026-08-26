# The whole system, in plain English

This is the no-jargon companion to the technical docs. Every section here has a technical
counterpart, linked at the end of the section, so the two can be read side by side.

| Plain English (this file) | Technical counterpart |
|---|---|
| What the system does | [PRD.md](PRD.md) |
| How a report is read, step by step | [PIPELINE.md](PIPELINE.md) |
| What "accurate" means and where we stand | [ACCURACY.md](ACCURACY.md) |
| Choices we made and why | [DECISIONS.md](DECISIONS.md) |
| What the real reports did to it | [REAL_REPORT_FINDINGS.md](REAL_REPORT_FINDINGS.md) |

---

## 1. What this thing actually does

A clinic scans a paper lab report. It's a picture — no text a computer can select or copy.
You hand that picture to this service, and it hands back a clean, structured list:

> Hemoglobin, 12.00, g/dl, normal range on the report is 14–18 for a man, **outside the
> range**, found on page 6, line 5.

That's the whole job. It reads paper and turns it into data.

**It does not draw any medical conclusions.** It doesn't say "this patient is diabetic" or
suggest treatment. It reports what's printed and whether each number sits inside the range
printed beside it. A doctor does the rest.

**It shows nothing on screen.** It returns data (JSON) that your existing clinic app displays
however it likes. There *is* a small dashboard and a chat window in this repo, but those exist
only so we can test — they aren't what a doctor sees.

**Everything runs on your own machine.** No part of a patient's report is sent to Google,
Microsoft, OpenAI, or anyone else. This isn't a preference; it's written into the project
requirements three times over, because sending a patient's medical data to another company's
servers is a privacy decision nobody here can make alone. It also means the running cost per
report is zero, forever.

## 2. A few medical words you'll keep seeing

You don't need to know medicine to work on this, but these five words appear constantly.

- **Analyte** — one thing being measured. Hemoglobin is an analyte. Cholesterol is an analyte.
  Think "one row on the report".
- **Reference range** — the "normal" band printed next to a result, like `14-18`. Anything
  inside it is unremarkable; outside it is worth a doctor's attention.
- **Qualitative result** — a result that's a word instead of a number: `Nil`, `Absent`,
  `Present +++`. Urine tests are full of these.
- **Panel** or **profile** — a group of related tests printed together, like a "lipid profile"
  (the fats in your blood) or a "complete blood count".
- **Pathology report** — the lab-test kind of report, the kind we handle. As opposed to the
  device printouts (treadmill tests, ultrasound scans), which are out of scope for now.

Two more that show up in the code because the reports print them:

- **Hemoglobin** — the protein in blood that carries oxygen. Low means possible anaemia.
- **eGFR** — an estimate of how well the kidneys are filtering. Higher is better.

## 3. How a report gets read, step by step

Picture a nine-page scanned report going through a small assembly line.

**Step 1 — Split into pages, one at a time.**
Each page is handled completely separately. This sounds like a detail but it's the single most
important safety property in the system. We used to read the whole document in one go, and on a
29-page report the reading software ran out of memory partway through and returned **nothing at
all for the last eleven pages** — while the result still looked complete. A doctor would have
seen a tidy set of results with no hint that a third of the report was never read. Now every
page is listed in the response with its own status, so if a page fails, it says so by name.

**Step 2 — Read the picture into text.**
Software called Docling looks at the page image and figures out where the text is, then reads
the characters. Two settings here are load-bearing and must not be casually changed:

- We force it to read the **whole page** as an image. Without this it reads nothing at all from
  these scans, because it assumes it can find selectable text and there isn't any.
- We tell it to use the **English** character model. Its default is the Chinese one, which
  misreads Latin digits — it turned `134.00` into `134.001` and `- 145` into `一 145`. Switching
  to English made every value exact *and* ran three times faster.

**Step 3 — Decide what each line is.**
This is where the interesting judgement happens. A line like

```
HEMOGLOBIN            12.00 g/dl.        12-14 (F) 14-18 (M)
```

is a result: a name, a value, a unit, and a normal range. A line like `Name  Date  04-08-2026`
is page furniture. A line like `Remark : Above values are Recommended for diabetes population`
is a note.

We decide by **the shape of the line itself**, not by what the reading software calls it. That
matters because the software's own labels were unreliable: on the same lab template it called
some pages "tables" and others "loose text", and five of nine pages — *including the complete
blood count, the most commonly ordered test panel there is* — were being sent down the wrong
path entirely.

Anything that isn't a result is still recorded, in a list called `dropped_lines`, along with
the reason it wasn't used. Nothing is ever thrown away silently. You can scan that list to
check whether something was missed.

**Step 4 — Work out if each value is in range.**
The range printed on the report wins. Plain code compares the number to it — no AI involved,
because comparing `12.00` to `14–18` is arithmetic, and arithmetic should be exact and free
rather than handed to a language model that might have an off day.

Only if the report prints no range at all do we fall back to the clinic's own list of ranges.
And if neither has an answer, the row comes back saying **"I can't judge this — a human should
look"** rather than guessing.

**Step 5 — Hand it all back.**
A single JSON response: every result row, every page's status, every dropped line with its
reason, and every warning.

*Technical: [PIPELINE.md](PIPELINE.md)*

## 4. What "accurate" means here — and why it's not one number

This is the most important idea in the project, and it's easy to get wrong.

There are **two completely different things** people mean by "accurate":

1. **Did we copy the paper correctly?** Is `12.00` really `12.00`? Is the unit really `g/dl`?
   This needs no medical knowledge at all — just careful eyes.
2. **Did we judge correctly whether the patient is fine?** Is `12.00` healthy? That needs a
   doctor.

**We are measuring number 1.** That's the deliberate choice: whatever is on the paper, the
system reproduces it exactly, without swapping units or misreading anything. Judging health is
the easier, secondary job, and mostly it's just comparing against the range the report already
prints.

This distinction changed the project's direction. Earlier work was chasing number 2, which is
why an old report said "78% of rows come back uncertain" as though it were a failure. Under the
definition we actually want, that's not a failure — it's the system being appropriately careful
about a *judgement*. Misreading a digit is the failure that matters.

The companion rule: **only state something if you're certain of it.** If confidence is lower,
say "I don't have reliable information to judge this" and send the row for human review. Making
up a plausible number or range is worse than returning nothing. Altering the data is never
acceptable.

### The four things we measure separately

A single "97% accurate" figure would hide *which* part is broken, so we report four:

1. **Did we find every row?** A whole test silently missing is the worst failure.
2. **Did we get the name, value and unit exactly right?** Character for character.
3. **Did we reproduce the range printed on the paper?**
4. **Did we keep the extra bracketed figures?** Some rows print two numbers, like
   `Neutrophils 64 % ( 4736 )`, and both are on the paper.

### How we know — the answer key

To score the system, something has to know the right answers. So every page of all three real
reports was **read by eye from the page images** and written down by hand — 27 pages, over 200
rows.

The critical part: the answer key was **not** built from the system's own reading. If it were,
it would just agree with the system's mistakes and prove nothing. It's an independent check.

**On patient privacy:** the report PDFs stay out of the code repository — the device printouts
still carry real patient names. Only the answer keys are stored, and they contain no name, age,
sex, file number, ID, date, or doctor's name. Just test names and numbers. So there was never
any consent question to resolve.

*Technical: [ACCURACY.md](ACCURACY.md), and the format rules in
[tests/ground_truth/SCHEMA.md](../tests/ground_truth/SCHEMA.md)*

## 5. Where it stands

Measured across all three real reports — 27 pages, 211 rows:

| | Before this work | Now |
|---|---|---|
| Pages accounted for | 27 of 27 | 27 of 27 |
| Rows found | — | **210 of 211** |
| Test names exactly right | — | **210 of 210 — all of them** |
| Values exactly right | — | **210 of 210 — all of them** |
| Units exactly right | — | **115 of 115 — all of them** |
| Range printed on paper reproduced | — | **117 of 121** |
| Bracketed extra figures kept | 0 of 15 | **15 of 15** |

On the first report alone, where we have a clean before-and-after:

| | Before | Now |
|---|---|---|
| Test names exactly right | 75 of 76 | **76 of 76** |
| Units exactly right | 40 of 43 | **43 of 43** |
| Range printed on paper reproduced | 27 of 45 | **45 of 45** |
| Bracketed extra figures kept | 0 of 5 | **5 of 5** |

**The headline: the reading was already excellent, and is now exact.** Every value, every unit
and every test name on all 27 pages is character-for-character correct — read from pictures,
including one where the scan smudged `mill.` into `mil1.`. Every problem was in what happened
*after* reading, and almost all of it is now fixed.

### What was actually wrong, and what fixed it

**The range shown wasn't the range on the paper (17 rows).** The system preferred the clinic's
own list over the range printed on the report. So where the report said hemoglobin's normal
band is 14–18 for a man, the doctor was shown 13–17. Not one of those numbers was on the page
in front of them. Now the printed range always wins, and the clinic's version is still included
alongside it so nothing is hidden.

Two nice things fell out of that change:

- **Unit conversion stopped being a risk.** When you compare a value to the range printed on
  the same page, both are in the same unit, so there's no conversion to get wrong. An old bug
  where a perfectly normal white-cell count was flagged as *critical* — because the value was
  in one unit and the range in another — simply cannot happen on that path any more.
- **A bad name match stopped poisoning good verdicts.** The system tries to match each printed
  test name to a known one. When the range comes off the paper, that matching isn't needed to
  judge the row — so a row like "Risk Ratio", which nothing in our list matches, no longer
  reports low confidence on a verdict that was read straight off the page.

**Numbers were being thrown away (5 rows).** `Neutrophils 64 % ( 4736 )` prints two figures and
we kept only the percentage. Now both come through. On two of those rows the scanner had lost
the opening bracket, leaving `00% 0 )` — we recover the number from that too, because the
number itself *was* read; only the bracket was lost.

**Three units were misread.** All three were the same mistake: the letter `l` read as the digit
`1`, turning `IU/l` into `IU/1`. We restore it — but only when the restored spelling is a unit
we already recognise, so this can never invent a unit that wasn't printed. This is never done
to a *value*: a misread digit in a measurement is reported, never guessed at.

**A test name was cut in half.** `TSH (THYROID STIMULATING HORMONE)` had `(Ultra High
Sensitive)` printed on the next line, and that line was being discarded. Now it's joined on.
The rule needs care: a bracketed phrase of two or more words under a name belongs to the name,
but a single bracketed word under a *value* is a comment on the value — the reticulocyte row
prints `(Normal)` beneath its number, and joining that produced the test name "Reticulocytes
(Normal)".

**A whole row vanished on one page, and a range moved column.** On one thyroid page the
table-reading software invented a phantom fourth column. The header said "Reference Range" was
column three, but every range actually sat in column four — and one row's value had shifted
across too, so that row was dropped for appearing to have no value. Now, when the cell the
header points at is empty *or* clearly isn't a range, we work out which column is which by
looking at what the cells contain.

### What's still not right

- **One test never gets extracted (`SERUM B12 LEVEL`).** On that page the table is only two
  lines tall — a heading, a big gap, then one line of data — and the table-reading software
  folds the data into the heading, leaving no data row. It shows up in the dropped list with a
  reason, so it's visible rather than missing, but we don't recover it.
- **Ranges printed as a ladder are now reported by band, not reduced to one pair.** `Fib-4`
  prints three steps — low risk under 1.3, middling to 2.62, high above. We say which step the
  value landed in, word for word ("Low Risk"), and deliberately stop there. Turning "Low Risk"
  into "normal" would be us making a medical judgement, and picking a single band as *the*
  normal range would be wrong.
- **Ranges that depend on age.** One row prints five different bands for newborns, infants,
  children and adults. We can't pick between them from the value alone, because a creatinine of
  0.76 sits inside several of them at once — they're separated by age, not by value, and the
  patient's age is blacked out. So the value is not allowed to choose. Where the patient's sex
  *is* supplied, the adult band gets used and the response says out loud that it assumed an
  adult. On two reports the last of those five printed lines also isn't merged in, so we capture
  four of the five.
- **Ranges that depend on sex, when sex isn't supplied.** `35-40 (F) 40-52 (M)` cannot judge a
  patient whose sex we weren't told. There's an optional field for it; without it, those rows
  correctly decline to judge. On one report only the first branch of two such ranges is
  captured at all.

### One limitation the numbers don't show

Our promise that "nothing is thrown away silently" covers everything the reading step
**hands over** — every scrap becomes a result, a piece of narrative, or a dropped line with a
reason. It cannot cover text the reader never saw in the first place.

You can see this on the synthetic test page: it prints three sentences and the reader returned
only the last fragment of the third. Two printed lines were never read, so nothing downstream
could possibly report them. On the real reports this is rare — 210 of 211 rows — and it is
precisely why the answer key was written from the *page images* rather than from the reader's
output. A key built from the reader's output would have scored that page a perfect 100% while
two lines sat unread.

## 5b. When the report prints no range at all

Six rows on the first report carry a number but no range beside it. Your instruction was that in
that case I'm free to supply one. There's now a file for exactly this:
[data/general_ranges.md](../data/general_ranges.md) — a plain table you can open and edit.

It sits **last** in the order of authority: the report's printed range first, then the clinic's
file, then the report's own bands, then this. And because nobody has signed it off, anything
judged from it is **always** marked "needs a human check" and can never be flagged critical.

The important part is that it has **three** kinds of entry, not one:

| Kind | What it means |
|---|---|
| a normal band | an ordinary low-to-high range, compared as usual |
| a set of stages | the value is reported as *which stage it falls in*, by name |
| **"no reliable range"** | an explicit admission — this row goes to a human |

That third kind is the one that matters, and it's why I pushed back on writing 200–300 rows of
numbers. Some tests genuinely don't have one agreed normal range — different labs and different
published guidelines disagree. Writing a number down anyway would be exactly the "making up
data" you said was unacceptable. So the file is allowed to say "I don't know this one, and here's
why", and that text comes through to the doctor.

Here's what those six rows do now:

| Row | Before | Now |
|---|---|---|
| `eGFR` 81.7 (kidney function) | no range, no comment | **Mildly decreased** |
| `Urinary Albumin Excretion` 25.0 | no range, no comment | **Normal** |
| `Fib-4` 0.9769 (liver) | no range, no comment | **Low Risk**, from the report's own ladder |
| `HOMA 2 IR`, `B %`, `S %` | "no canonical name matched" | an explicit refusal, with the reason |

The `eGFR` one is the one to notice. Mildly reduced kidney function in a patient whose HbA1c is
8.4 is exactly the kind of thing this product exists to surface, and until now it came back
completely blank.

**Please have a clinician check that file** before this is used on real patients. Every row in it
is marked `unratified` for that reason.

## 6. The AI summary, and why it's gone

Long stretches of prose — an ultrasound description, say — were being fed to a small local AI
model to summarise. On the first report it produced exactly two summaries and **both were
wrong**, each while reporting itself as 100% confident:

- One was a garbled version of a copyright-ish footnote about medical guidelines. Not a finding
  at all.
- The other, "The urine was also examined for any abnormalities", came from a dangling column
  label. It says nothing.

Both were marked as clinically important. So the model's own confidence score is worthless —
it claimed certainty and was wrong twice out of two.

More fundamentally: a summariser **rewords** things, and our rule is word-for-word or nothing.
Those two are incompatible.

The replacement, now built, is simply **copying**. Every piece of printed prose comes back
exactly as printed. Where the report prints its own conclusion under a heading — "IMPRESSION",
"FINDINGS", "ADVICE" — that heading comes along too, so your app can show conclusions first.
The doctor who wrote the conclusion already did the interpreting; we don't need a model to
rewrite it worse.

The speed-up is not small:

| | With the summariser | Without |
|---|---|---|
| Service startup | about 90 seconds | **16 seconds** |
| Reading the 2-page test file | 69 seconds | **28 seconds** |
| Model files on disk | 3.1 GB extra | none |

**We keep every piece of prose, not just the ones with a heading.** That matters because of one
finding: the second report prints **"There is Lymphocytosis (High Lymphocytes)"** on its
blood-smear page — a genuine abnormal result, printed with no heading and no test name to attach
it to. Any rule that kept only nicely-labelled conclusions would have thrown it away. It
survives because prose is reproduced rather than filtered.

What we genuinely give up is real summarising of long prose — squeezing a page-long ultrasound
description into three lines. Nothing in the current scope needs that: the lab reports contain
two prose blocks across nine pages, and the machine printouts that *do* contain long narrative
are out of scope for now. If you ever want it, it should be something you switch on
deliberately, never the default.

## 7. The chat window

Ultimately this plugs into an existing clinic product, so **JSON is the real output** and the
chat is a testing tool. It lives in the dashboard, at the bottom of the page after you analyse
a report.

It works by **looking things up, not by writing prose**. Ask "what's the hemoglobin?" and it
finds that row and quotes it back — the exact value, the unit, the range printed on the report,
the verdict, and the page and line it came from:

> **HEMOGLOBIN** — 12.00 g/dl.
>
> Range printed on the report: `12-14(F) 14-18 (M)`
>
> Judged against the clinic range 13.0–17.0 → **abnormal**
>
> _the printed range depends on the patient's sex, which was not supplied, so the clinic's
> range was used instead_
>
> Source: page 6, line 5

Notice it tells you which range it used *and* which one is on the paper, and why they differ.

You can also ask what came back abnormal, what needs a human check, which pages were read, what
was dropped and why, what prose the report printed, or for an overview.

**Ask about something the report doesn't contain and it refuses.** It won't answer with the
nearest thing it found — it tells you what the report actually contains instead. That's the
single most important property, and it's the one most of its tests are about. It's the same trap
as the test-name matching: a lookup that always returns *something* will confidently return
nonsense, and a chat box is far more persuasive to a doctor than a JSON field, so it matters
more here rather than less.

**No model is involved at all.** No number in an answer is generated; every one is copied out of
the extracted data. That's the only chat design compatible with the word-for-word rule — a
language model asked "what's the hemoglobin?" can produce a plausible wrong number, and a
dictionary lookup cannot. It also means the chat costs nothing to run and answers instantly.

The lookup lives in `app/qa.py`, shared with the service rather than reimplemented in the
dashboard, so what the chat says and what the JSON says can never drift apart.

## 8. Decisions worth knowing about

Each of these was made because a measurement forced it, and each is reversible if the reasoning
turns out wrong. The full record with the evidence is in [DECISIONS.md](DECISIONS.md).

| Decision | Why |
|---|---|
| One page at a time | A single big read lost 11 pages of 29 and reported success |
| Judge lines by shape, not by the reader's label | The label sent 5 of 9 pages, including the blood count, down the wrong path |
| The printed range wins | Showing a doctor a range that isn't on their page is the worst thing this can do |
| Never compare across a unit we couldn't convert | It once flagged a normal white-cell count as critical |
| Refuse a range that needs unknown sex or age | Guessing the branch produces a confidently wrong verdict |
| Device printouts are out of scope for now | Eight-plus different machine layouts; the lab reports come first |
| Everything local | Patient data must not leave the clinic's network |

## 9. Running it

```bash
uv sync --all-groups                                        # install
uv run uvicorn app.main:app                                 # the service, on port 8000
uv run --group dashboard streamlit run dashboard/app.py     # the test dashboard, on 8501
uv run pytest                                               # the tests
```

The first start downloads a few gigabytes of models and is slow. On this machine the model
cache lives on the `E:` drive because `C:` is nearly full — if models fail to load, check disk
space before suspecting the network.

To score accuracy against the answer key:

```bash
uv run python tools/measure_accuracy.py tests/ground_truth/1st_path.json \
    --api http://localhost:8000 --sex male --verbose
```

Reading roughly 5–10 seconds per page, so a nine-page report takes a minute or two.
