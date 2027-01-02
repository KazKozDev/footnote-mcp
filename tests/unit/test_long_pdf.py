import io
import sys

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from footnote_mcp.extraction.pdf import _parse_pdf_bytes
from footnote_mcp.tools import read


def _report():
    writer = PdfWriter()
    for _ in range(10):
        writer.add_blank_page(width=600, height=800)
    page = writer.add_blank_page(width=600, height=800)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 8 Tf 20 780 Td 10 TL " + b"(" + b"A" * 80 + b") Tj T* "
                    + (b"(" + b"B" * 80 + b") Tj T* ") * 50 + b"(Appendix) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


@pytest.mark.parametrize("fallback", [False, True])
def test_long_report(monkeypatch, fallback):
    if fallback:
        monkeypatch.setitem(sys.modules, "pdfplumber", None)
    result = _parse_pdf_bytes(_report(), max_rows=2)
    assert result["page_count"] == len(result["pages"]) == 11
    assert result["pages"][-1]["text"].index("Appendix") > 4000


def test_read_continues_from_cached_text(monkeypatch):
    cache = {}
    monkeypatch.setattr(read, "_read_cache", cache.get)
    monkeypatch.setattr(read, "_write_cache", lambda url, payload: cache.update({url: payload}))
    monkeypatch.setattr(read, "scrape_fetch", lambda *a, **kw: {"html": "%PDF-1.7"})
    text = "a" * 12000 + "Appendix"
    monkeypatch.setattr(read, "web_parse_file", lambda *a, **kw: {"pages": [{"text": text}]})
    url = "https://example.org/report.pdf"
    first = read.web_read(url)
    second = read.web_read(url, offset=first["next_offset"])
    assert second["cached"] and second["text"] == "Appendix"
    assert first["text"] + second["text"] == text
    assert "next_offset" not in second


def test_mixed_pdf_reads_late_scan(monkeypatch):
    import pytesseract
    from pdfplumber.page import Page

    monkeypatch.setattr(Page, "images", property(lambda page: [1] if page.page_number == 10 else []))
    monkeypatch.setattr(pytesseract, "image_to_string", lambda *a, **kw: "x" * 4100 + "scan")
    parsed = _parse_pdf_bytes(_report(), max_rows=2)
    assert parsed["pages"][9] == {"page": 10, "text": "x" * 4100 + "scan", "extraction": "ocr"}
    assert "Appendix" in parsed["pages"][10]["text"]


@pytest.mark.parametrize("research", [False, True])
def test_extensionless_pdf_downloaded_once(monkeypatch, tmp_path, research):
    from types import SimpleNamespace

    from footnote_mcp.extraction import files
    from footnote_mcp.infrastructure import cache, fetch
    from footnote_mcp.research import documents

    url = "https://example.org/report?id=2"
    data = _report()
    calls = []

    def download(address, *args, **kwargs):
        calls.append(address)
        return SimpleNamespace(status_code=200, url=url, content=data, text=data.decode(errors="replace"),
                               headers={"content-type": "application/octet-stream"})

    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setenv("FOOTNOTE_SOURCE_CACHE", str(tmp_path))
    monkeypatch.setattr(fetch, "_get", download)
    monkeypatch.setattr(files, "_get", download)
    if research:
        result = documents.fetch_research_document({"url": url})
        assert any(c["provenance"]["page"] == 11 and "Appendix" in c["text"]
                   for c in result["structured_chunks"])
    else:
        assert "Appendix" in read.web_read(url)["text"]
        assert read.web_read(url)["cached"]
    assert calls == [url]
