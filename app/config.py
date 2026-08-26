import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

REFERENCE_FILE_PATH = Path(
    os.environ.get("MEDOCR_REFERENCE_FILE", REPO_ROOT / "data" / "reference_ranges.sample.csv")
)

# Last-resort general ranges, consulted only when neither the report nor the clinic file can
# judge a row. Not clinically ratified, so anything flagged from it is always "uncertain" and
# never "critical". Point this elsewhere, or at a nonexistent path, to switch it off entirely --
# an absent file degrades to "no general range" rather than failing a report.
GENERAL_RANGES_FILE_PATH = Path(
    os.environ.get("MEDOCR_GENERAL_RANGES_FILE", REPO_ROOT / "data" / "general_ranges.md")
)

# Real reports arrive as image-only scans and as device printouts whose embedded text
# layer is glyph-corrupted, so OCR must run over the whole rendered page. Without this,
# Docling only OCRs regions it already believes are bitmaps and returns nothing at all
# for these scans.
OCR_FORCE_FULL_PAGE = os.environ.get("MEDOCR_OCR_FORCE_FULL_PAGE", "1") == "1"

# Docling's RapidOCR default is the Chinese PP-OCRv4 model, which mis-reads Latin digits
# and emits full-width punctuation on English lab reports.
OCR_LANG = [lang.strip() for lang in os.environ.get("MEDOCR_OCR_LANG", "english").split(",") if lang.strip()]

NAME_MATCH_MODEL = os.environ.get("MEDOCR_NAME_MATCH_MODEL", "cambridgeltl/SapBERT-from-PubMedBERT-fulltext")

# Below this cosine similarity, a raw test name is treated as unmatched rather than a
# weak/wrong match. Set from measurement on the real corpus, not by intuition: at the old
# 0.5 every unlisted analyte matched its nearest listed neighbour and inherited that test's
# reference range, which flagged `VLDL 68 mg/dl` normal against LDL's 0-100 when its own
# printed range is "upto 40".
#
# Measured on the corpus there is a clean gap: every genuine synonym scores at or above
# 0.812 ("HGB" -> Hemoglobin; "Hb" 0.926, "Total WBC Count" 0.952, "Fasting Glucose"
# 0.957) while every wrong match scores at or below 0.725 ("LDL/HDL" -> LDL Cholesterol
# 0.725, "HBA1c" -> Hemoglobin 0.651, "VLDL" -> LDL Cholesterol 0.615). This sits in that
# gap. Correct matches that score low because the printed name is punctuated ("M.C.V.",
# "R.B.C. COUNT") are recovered by normalized exact matching in name_matching.py, not by
# lowering this floor. Full distribution in docs/REAL_REPORT_FINDINGS.md.
NAME_MATCH_FLOOR = float(os.environ.get("MEDOCR_NAME_MATCH_FLOOR", "0.78"))

# Below this combined confidence, a matched item is still marked "uncertain" for manual review.
CONFIDENCE_UNCERTAIN_THRESHOLD = float(os.environ.get("MEDOCR_CONFIDENCE_UNCERTAIN_THRESHOLD", "0.75"))

# There is no narrative model any more. `MEDOCR_NARRATIVE_MODEL` and
# `MEDOCR_NARRATIVE_MAX_NEW_TOKENS` are gone with it: printed prose is reproduced verbatim
# rather than summarized, because a summarizer rewords and the rule is word-for-word or
# nothing. See app/pipeline/conclusions.py for the measurement behind that, and D12 in
# docs/DECISIONS.md.

# Printed prose shorter than this (post-strip) is recorded as a dropped line rather than
# returned as narrative -- it is page furniture rather than content. Nothing is discarded
# either way; the drop carries its reason.
NARRATIVE_MIN_CHARS = int(os.environ.get("MEDOCR_NARRATIVE_MIN_CHARS", "20"))
