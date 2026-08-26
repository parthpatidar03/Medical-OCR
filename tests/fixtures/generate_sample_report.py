"""Builds a synthetic *image-only* PDF (no text layer) so tests exercise the real OCR
path rather than Docling's programmatic-text shortcut. Ground truth values below cover
normal/abnormal/critical flags, a unit that needs conversion, and a name that shouldn't
match any canonical entry -- plus a second page of narrative radiology text: one
paragraph with a clearly notable finding and one clearly normal paragraph.
"""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

# (raw_test_name_on_report, raw_value, raw_unit, expected_matched_canonical_name, expected_flag)
GROUND_TRUTH = [
    ("Hb", "13.5", "g/dL", "Hemoglobin", "normal"),
    ("Total WBC Count", "15.2", "x10^3/uL", "Total Leukocyte Count", "abnormal"),
    ("Platelet Count", "10", "x10^3/uL", "Platelet Count", "critical"),
    ("Fasting Glucose", "5.5", "mmol/L", "Fasting Blood Glucose", "normal"),
    ("Creatinine", "1.0", "mg/dL", "Creatinine", "normal"),
    ("Vitamin D", "25", "ng/mL", None, "unmatched"),
]

NOTABLE_FINDING_TEXT = (
    "FINDINGS: There is a 2.5 cm nodular opacity in the right upper lobe, suspicious "
    "for malignancy. Recommendation is made for a dedicated CT chest for further "
    "characterization and an oncology referral."
)

NORMAL_FINDING_TEXT = (
    "The heart size is within normal limits. There is no pleural effusion or "
    "pneumothorax. The visualized osseous structures are unremarkable."
)

_FONT_CANDIDATES = [r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _render_table_image() -> Image.Image:
    width, height = 1700, 1200
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)

    title_font = _load_font(48)
    header_font = _load_font(36)
    cell_font = _load_font(34)

    draw.text((60, 40), "LAB REPORT - CBC / METABOLIC PANEL", fill="black", font=title_font)

    col_x = [60, 700, 1050, 1300]
    headers = ["Test", "Result", "Unit"]
    header_y = 160
    for x, header in zip(col_x, headers):
        draw.text((x, header_y), header, fill="black", font=header_font)
    draw.line((60, header_y + 60, 1640, header_y + 60), fill="black", width=3)

    row_y = header_y + 100
    row_height = 90
    for name, value, unit, _, _ in GROUND_TRUTH:
        draw.text((col_x[0], row_y), name, fill="black", font=cell_font)
        draw.text((col_x[1], row_y), value, fill="black", font=cell_font)
        draw.text((col_x[2], row_y), unit, fill="black", font=cell_font)
        row_y += row_height

    return image


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int, draw: ImageDraw.ImageDraw) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _render_narrative_image() -> Image.Image:
    width, height = 1700, 1200
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)

    title_font = _load_font(48)
    section_font = _load_font(38)
    body_font = _load_font(34)
    max_text_width = width - 120

    draw.text((60, 40), "RADIOLOGY REPORT - CHEST X-RAY", fill="black", font=title_font)

    y = 160
    draw.text((60, y), "IMPRESSION - NOTABLE", fill="black", font=section_font)
    y += 70
    for line in _wrap_text(NOTABLE_FINDING_TEXT, body_font, max_text_width, draw):
        draw.text((60, y), line, fill="black", font=body_font)
        y += 50

    y += 100
    draw.text((60, y), "IMPRESSION - ROUTINE", fill="black", font=section_font)
    y += 70
    for line in _wrap_text(NORMAL_FINDING_TEXT, body_font, max_text_width, draw):
        draw.text((60, y), line, fill="black", font=body_font)
        y += 50

    return image


def generate(output_path: Path) -> None:
    table_buffer = BytesIO()
    _render_table_image().save(table_buffer, format="PNG")
    table_buffer.seek(0)

    narrative_buffer = BytesIO()
    _render_narrative_image().save(narrative_buffer, format="PNG")
    narrative_buffer.seek(0)

    pdf_canvas = canvas.Canvas(str(output_path), pagesize=letter)
    page_width, page_height = letter

    pdf_canvas.drawImage(ImageReader(table_buffer), 0, 0, width=page_width, height=page_height)
    pdf_canvas.showPage()

    pdf_canvas.drawImage(ImageReader(narrative_buffer), 0, 0, width=page_width, height=page_height)
    pdf_canvas.showPage()

    pdf_canvas.save()


if __name__ == "__main__":
    output = Path(__file__).parent / "sample_report.pdf"
    generate(output)
    print(f"Wrote {output}")
