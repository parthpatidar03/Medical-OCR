"""Renders PDF pages to PNG images so a human (or a vision-capable agent) can read what
is actually printed, independently of the OCR engine.

This exists to build the ground-truth answer key in tests/ground_truth/. The whole point
is that the answer key must NOT be derived from the pipeline's own OCR output -- otherwise
it would confirm the pipeline's mistakes instead of catching them. Rendering the page and
reading it by eye is a genuinely independent channel.

    uv run python tools/render_page.py "Reports/1st path (1) (1).pdf" 1 3 --out-dir /tmp/gt
"""

import argparse
from pathlib import Path

import pypdfium2 as pdfium

# 2.5x gives ~1530x1980 for A4, which is legible for monospace lab print without producing
# needlessly large files.
DEFAULT_SCALE = 2.5


def render(pdf_path: Path, pages: list[int], out_dir: Path, scale: float = DEFAULT_SCALE) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(pdf_path))
    written: list[Path] = []
    try:
        for page_no in pages:
            if not 1 <= page_no <= len(document):
                raise SystemExit(f"{pdf_path.name} has {len(document)} pages; {page_no} is out of range")
            image = document[page_no - 1].render(scale=scale).to_pil()
            target = out_dir / f"{pdf_path.stem.replace(' ', '_')}_p{page_no:02d}.png"
            image.save(target)
            written.append(target)
            print(target)
    finally:
        document.close()
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("pages", nargs="*", type=int, help="1-based page numbers; omit for all pages")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--scale", type=float, default=DEFAULT_SCALE)
    args = parser.parse_args()

    pages = args.pages
    if not pages:
        document = pdfium.PdfDocument(str(args.pdf))
        try:
            pages = list(range(1, len(document) + 1))
        finally:
            document.close()

    render(args.pdf, pages, args.out_dir, args.scale)


if __name__ == "__main__":
    main()
