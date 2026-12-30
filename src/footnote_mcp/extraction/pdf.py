"""Extract PDF text and tables with optional OCR."""

from __future__ import annotations

import io
import time


def _remaining_timeout(timeout: float, deadline: float | None) -> float:
    if deadline is None:
        return max(0.1, timeout)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("file parsing deadline exhausted")
    return max(0.1, min(timeout, remaining))


# ISO 639-1 codes -> tesseract traineddata names for the languages OCR is asked about.
_TESSERACT_LANGS = {
    "en": "eng",
    "ru": "rus",
    "uk": "ukr",
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "pt": "por",
    "zh": "chi_sim",
    "ja": "jpn",
}


def _tesseract_lang(lang: str) -> str:
    code = _TESSERACT_LANGS.get((lang or "en").split("-")[0].lower(), "eng")
    return code if code == "eng" else f"{code}+eng"


# Share of the font size that separates two words. The library default is a fixed
# distance, which glues words together in tightly set documents.
_WORD_GAP_RATIO = 0.15


def _parse_pdf_bytes(data: bytes, max_rows: int, lang: str = "en", deadline: float | None = None) -> dict:
    try:
        import pdfplumber

        tables = []
        pages = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page_index, page in enumerate(pdf.pages[:10], 1):
                _remaining_timeout(30.0, deadline)
                text = page.extract_text(x_tolerance_ratio=_WORD_GAP_RATIO) or ""
                pages.append({"page": page_index, "text": text[:4000]})
                for raw_table in page.extract_tables({"text_x_tolerance_ratio": _WORD_GAP_RATIO}) or []:
                    if not raw_table:
                        continue
                    header = raw_table[0] or []
                    columns = [str(value).strip() if value not in (None, "") else f"column_{idx + 1}" for idx, value in enumerate(header)]
                    rows = []
                    for raw_row in raw_table[1 : max_rows + 1]:
                        row_values = raw_row or []
                        rows.append({columns[idx]: row_values[idx] if idx < len(row_values) else "" for idx in range(len(columns))})
                    tables.append(
                        {
                            "table_index": len(tables) + 1,
                            "page": page_index,
                            "columns": columns,
                            "rows": rows,
                            "row_count": len(rows),
                            "truncated": len(raw_table) > max_rows + 1,
                        }
                    )
        if not any(page.get("text") for page in pages):
            ocr = _ocr_pdf_bytes(data, max_pages=8, lang=lang, deadline=deadline)
            if ocr.get("pages"):
                pages = ocr["pages"]
        return {"pages": pages, "page_count": len(pages), "tables": tables}
    except ImportError:
        pass

    try:
        from pypdf import PdfReader
    except ImportError:
        return {"error": "pypdf is not installed; reinstall footnote-mcp to parse PDF text"}

    reader = PdfReader(io.BytesIO(data))
    pages = []
    rows = []
    for idx, page in enumerate(reader.pages[:10], 1):
        _remaining_timeout(30.0, deadline)
        text = page.extract_text() or ""
        pages.append({"page": idx, "text": text[:4000]})
        for line_number, line in enumerate(text.splitlines()[:max_rows], 1):
            if line.strip():
                rows.append({"page": idx, "line_number": line_number, "text": line.strip()})
    if not any(page.get("text") for page in pages):
        ocr = _ocr_pdf_bytes(data, max_pages=8, lang=lang, deadline=deadline)
        if ocr.get("pages"):
            pages = ocr["pages"]
            rows = []
            for page in pages:
                for line_number, line in enumerate(page.get("text", "").splitlines()[:max_rows], 1):
                    if line.strip():
                        rows.append({"page": page["page"], "line_number": line_number, "text": line.strip()})
    return {
        "pages": pages,
        "page_count": len(reader.pages),
        "tables": [
            {
                "table_index": 1,
                "columns": ["page", "line_number", "text"],
                "rows": rows[:max_rows],
                "row_count": min(len(rows), max_rows),
                "fallback": "pdf_text_lines",
            }
        ],
    }


def _ocr_pdf_bytes(data: bytes, max_pages: int = 8, lang: str = "en", deadline: float | None = None) -> dict:
    try:
        import pdfplumber
        import pytesseract
    except ImportError:
        return {"ocr_available": False, "pages": [], "reason": "pdfplumber or pytesseract is not installed"}

    pages = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page_index, page in enumerate(pdf.pages[:max_pages], 1):
                timeout = _remaining_timeout(20.0, deadline)
                image = page.to_image(resolution=200).original
                text = pytesseract.image_to_string(
                    image, lang=_tesseract_lang(lang), timeout=max(1, int(timeout)),
                ) or ""
                pages.append({"page": page_index, "text": text[:4000], "extraction": "ocr"})
        return {"ocr_available": True, "pages": pages}
    except Exception as exc:
        return {"ocr_available": False, "pages": [], "reason": str(exc)}
