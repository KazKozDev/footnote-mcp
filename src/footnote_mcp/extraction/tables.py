"""Parse HTML tables, download links, spreadsheets and delimited data."""

from __future__ import annotations

import codecs
import csv
import io
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

# Bound both individual spans and the padded output of sparse tables.
_MAX_SPAN = 1000
_MAX_TABLE_CELLS = 250_000


def _unique_columns(header):
    """Keep actual names like sales_2 available when numbering repeated headers."""
    names = [str(value) if value not in (None, "") else "" for value in header]
    reserved = set(names)
    used = set()
    counts = {}
    columns = []
    for index, original in enumerate(names, 1):
        base = original or f"column_{index}"
        name = base
        while name in used or (name != original and name in reserved):
            counts[base] = counts.get(base, 1) + 1
            name = f"{base}_{counts[base]}"
        used.add(name)
        columns.append(name)
    return columns


def _span(cell, attr):
    raw = str(cell.get(attr, "1")).strip()
    if len(raw) > 4 or not raw.isdecimal():
        return 1
    value = int(raw)
    return value if 1 <= value <= _MAX_SPAN else 1


def _table_to_rows(table) -> dict:
    caption_el = table.find("caption")
    caption = caption_el.get_text(" ", strip=True) if caption_el else ""
    rows = []
    max_cols = 0
    truncated = False
    pending = {}
    group = None
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        if tr.parent is not group:
            group = tr.parent
            pending.clear()
        values = {col: text for col, (text, _) in pending.items()}
        pending = {col: (text, left - 1) for col, (text, left) in pending.items() if left > 1}
        col = 0
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = cell.get_text(" ", strip=True)
            height = _span(cell, "rowspan")
            for _ in range(_span(cell, "colspan")):
                while col in values:
                    col += 1
                if (col + 1) * (len(rows) + 1) > _MAX_TABLE_CELLS:
                    truncated = True
                    break
                values[col] = text
                if height > 1:
                    pending[col] = (text, height - 1)
                col += 1
            if truncated:
                break
        if truncated:
            break
        if values:
            width = max(values) + 1
            if max(max_cols, width) * (len(rows) + 1) > _MAX_TABLE_CELLS:
                truncated = True
                break
            max_cols = max(max_cols, width)
            rows.append([values.get(i, "") for i in range(width)])
    if not rows:
        return {"caption": caption, "columns": [], "rows": []}

    first = rows[0]
    header_like = table.find("th") is not None or len(set(first)) == len(first)
    if header_like:
        columns = _unique_columns(first + [""] * (max_cols - len(first)))
        data_rows = rows[1:]
    else:
        columns = [f"column_{idx + 1}" for idx in range(max_cols)]
        data_rows = rows

    normalized = []
    for row in data_rows:
        padded = row + [""] * (len(columns) - len(row))
        normalized.append({columns[idx]: padded[idx] for idx in range(len(columns))})
    result = {"caption": caption, "columns": columns, "rows": normalized}
    if truncated:
        result["truncated"] = True
    return result


def _html_tables(soup: BeautifulSoup, max_tables: int, max_rows: int) -> list[dict]:
    tables = []
    for idx, table in enumerate(soup.find_all("table"), 1):
        if len(tables) >= max_tables:
            break
        parsed = _table_to_rows(table)
        total_rows = len(parsed["rows"])
        if not total_rows:  # layout or legend, nothing to return
            continue
        parsed["table_index"] = idx
        parsed["rows"] = parsed["rows"][:max_rows]
        parsed["row_count"] = len(parsed["rows"])
        parsed["total_row_count"] = total_rows
        parsed["truncated"] = parsed.get("truncated", False) or total_rows > len(parsed["rows"])
        tables.append(parsed)

    return tables


def _download_links(soup: BeautifulSoup, fetched_url: str, max_links: int) -> list[dict]:
    exts = (".csv", ".tsv", ".xlsx", ".xls", ".pdf", ".json", ".xml")
    downloads = []
    for a in soup.find_all("a", href=True):
        href = urljoin(fetched_url, str(a["href"]))
        text = a.get_text(" ", strip=True)
        path = urlparse(href).path.lower()
        if path.endswith(exts) or any(token in text.lower() for token in ("csv", "xlsx", "excel", "pdf", "download")):
            downloads.append({"url": href, "text": text, "extension": Path(path).suffix.lower()})
        if len(downloads) >= max_links:
            break
    return downloads


def _charset_from_content_type(content_type: str) -> str:
    match = re.search(r"charset\s*=\s*\"?([^\";\s]+)", content_type or "", re.IGNORECASE)
    if not match:
        return ""
    label = match.group(1).strip().lower()
    # Browsers read these labels as windows-1252 (WHATWG encoding standard);
    # older Excel and government exports rely on that for characters like €.
    if label in {"iso-8859-1", "iso8859-1", "latin1", "us-ascii", "ascii"}:
        return "cp1252"
    try:
        return codecs.lookup(label).name
    except LookupError:
        return ""


def _guess_legacy_encoding(data: bytes) -> str:
    """Pick between the two legacy encodings older exports use most.

    Cyrillic text in windows-1251 is long runs of high bytes (every letter),
    while windows-1252 text has isolated high bytes among ASCII letters
    (Köln, Málaga). Runs of three or more high bytes point to cp1251.
    """
    run = 0
    for byte in data:
        run = run + 1 if byte >= 0x80 else 0
        if run >= 3:
            return "cp1251"
    return "cp1252"


def _decode_csv_text(data: bytes, content_type: str = "") -> str:
    # A byte-order mark is the file naming its own encoding; trust it first.
    for bom, encoding in (
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(encoding, errors="replace")
    # UTF-16 without a BOM (some Excel exports): ASCII characters carry a
    # NUL in every second byte, on one side or the other. Mostly non-ASCII
    # text (a long Cyrillic list) has few NULs, but they still all sit on
    # the same side, and plain UTF-8/legacy CSV text never contains a NUL
    # at all, so same-side NULs are enough on their own.
    if len(data) >= 4:
        even_nuls = sum(1 for byte in data[0::2] if byte == 0)
        odd_nuls = sum(1 for byte in data[1::2] if byte == 0)
        if odd_nuls >= 2 and even_nuls == 0:
            return data.decode("utf-16-le", errors="replace")
        if even_nuls >= 2 and odd_nuls == 0:
            return data.decode("utf-16-be", errors="replace")
    charset = _charset_from_content_type(content_type)
    if charset:
        try:
            return data.decode(charset)
        except (UnicodeDecodeError, LookupError):
            pass  # the header lied; fall through to detecting it ourselves
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # A mostly UTF-8 file with an isolated damaged byte: keep the valid
        # sequences and replace only the damage, instead of recoding the
        # whole file as a legacy encoding and mojibake-ing every value.
        # Legacy text fails this check because almost no byte sequence in
        # it is valid UTF-8, so replacements outnumber decoded letters.
        replaced = data.decode("utf-8-sig", errors="replace")
        replacements = replaced.count("\ufffd")
        decoded_letters = sum(1 for char in replaced if ord(char) > 127 and char != "\ufffd")
        if decoded_letters >= 4 and decoded_letters >= 4 * replacements:
            return replaced
        return data.decode(_guess_legacy_encoding(data), errors="replace")


def _parse_csv_bytes(data: bytes, max_rows: int, content_type: str = "") -> dict:
    text = _decode_csv_text(data, content_type)
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except Exception:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    reader.fieldnames = _unique_columns(reader.fieldnames or [])
    rows = []
    for row in reader:
        rows.append(dict(row))
        if len(rows) > max_rows:
            break
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    return {"tables": [{"table_index": 1, "columns": reader.fieldnames or [], "rows": rows, "row_count": len(rows), "truncated": truncated}]}


def _parse_xlsx_bytes(data: bytes, max_rows: int) -> dict:
    try:
        import openpyxl
    except ImportError:
        return {"error": "openpyxl is not installed; reinstall footnote-mcp to parse XLS/XLSX files"}

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    tables = []
    for sheet_index, sheet in enumerate(workbook.worksheets, 1):
        rows_iter = sheet.iter_rows(values_only=True)
        try:
            header = next(rows_iter)
        except StopIteration:
            continue
        columns = _unique_columns(header)
        rows = []
        for values in rows_iter:
            rows.append({columns[idx]: values[idx] if idx < len(values) else None for idx in range(len(columns))})
            if len(rows) > max_rows:
                break
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        tables.append({"table_index": sheet_index, "sheet": sheet.title, "columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated})
    return {"tables": tables}


def _parse_xls_bytes(data: bytes, max_rows: int) -> dict:
    try:
        import xlrd
    except ImportError:
        return {"error": "xlrd is not installed; reinstall footnote-mcp to parse legacy XLS files"}

    workbook = xlrd.open_workbook(file_contents=data)
    tables = []
    for sheet_index in range(workbook.nsheets):
        sheet = workbook.sheet_by_index(sheet_index)
        if sheet.nrows == 0:
            continue
        header = sheet.row_values(0)
        columns = _unique_columns(header)
        rows = []
        for row_idx in range(1, min(sheet.nrows, max_rows + 1)):
            values = sheet.row_values(row_idx)
            rows.append({columns[idx]: values[idx] if idx < len(values) else None for idx in range(len(columns))})
        tables.append(
            {
                "table_index": sheet_index + 1,
                "sheet": sheet.name,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "truncated": sheet.nrows > max_rows + 1,
            }
        )
    return {"tables": tables}
