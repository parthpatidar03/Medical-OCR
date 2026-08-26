import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from app import general_ranges
from app.config import GENERAL_RANGES_FILE_PATH, REFERENCE_FILE_PATH
from app.pipeline.analyze import analyze_report
from app.pipeline.name_matching import NameMatcher
from app.pipeline.segmentation import build_converter
from app.reference_data import load_reference_ranges
from app.schemas import AnalyzeResponse

_state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    canonical_tests = load_reference_ranges(REFERENCE_FILE_PATH)
    _state["canonical_tests"] = canonical_tests
    _state["converter"] = build_converter()
    _state["name_matcher"] = NameMatcher([t.name for t in canonical_tests])
    _state["general_table"] = general_ranges.load(GENERAL_RANGES_FILE_PATH)
    yield
    _state.clear()


app = FastAPI(title="Medical Report OCR & Comprehension Service", lifespan=lifespan)


@app.post("/v1/reports/analyze", response_model=AnalyzeResponse)
async def analyze(
    clinic_id: str = Form(...),
    file: UploadFile = File(...),
    # Optional: several lab ranges are printed per sex ("12-14(F) 14-18 (M)") and the
    # reports have the patient block redacted, so the caller is the only place the sex
    # can come from. Without it, those rows are left unmatched rather than guessed.
    sex: str | None = Form(default=None),
) -> AnalyzeResponse:
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only application/pdf uploads are supported.")
    if sex is not None and sex.strip().lower() not in ("male", "female", ""):
        raise HTTPException(status_code=400, detail="sex must be 'male' or 'female' when provided.")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(await file.read())
        tmp_path = Path(tmp.name)

    try:
        return analyze_report(
            pdf_path=tmp_path,
            clinic_id=clinic_id,
            converter=_state["converter"],
            name_matcher=_state["name_matcher"],
            canonical_tests=_state["canonical_tests"],
            sex=(sex.strip().lower() or None) if sex else None,
            general_table=_state["general_table"],
        )
    finally:
        tmp_path.unlink(missing_ok=True)
