"""Fetch research documents, extract structured data and rank chunks."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from footnote_mcp import config as core
from footnote_mcp.extraction.files import _parse_document, web_parse_file
from footnote_mcp.extraction.html import (
    chunk_text,
    extract_content,
    filter_low_quality_chunks,
)
from footnote_mcp.extraction.tables import _table_to_rows
from footnote_mcp.infrastructure.browser import fetch as scrape_fetch
from footnote_mcp.infrastructure.fetch import fetch_document as fetch_page
from footnote_mcp.research.models import (
    _DOWNLOAD_HINTS,
    _ENUMERATION_CUE,
    _FILE_EXTENSIONS,
    FetchCall,
    ResearchRequirement,
    _norm,
    _url_identity,
)
from footnote_mcp.research.ranking import rerank_chunks


def _rank_documents(requirement: ResearchRequirement, documents: list[dict], limit: int, lang: str) -> list[dict]:
    if len(documents) <= 1:
        return [{**document, "document_relevance": 1.0} for document in documents[:limit]]
    pseudo_chunks = []
    for index, document in enumerate(documents):
        pseudo_chunks.append({
            "text": f"{document.get('title', '')}\n{document.get('snippet', '')}",
            "source_idx": index,
            "source_url": document.get("url", ""),
            "source_title": document.get("title", ""),
            "chunk_idx": 0,
        })
    ranked = rerank_chunks(requirement.text, pseudo_chunks, top_k=min(limit, len(pseudo_chunks)), lang=lang)
    return [{**documents[item["source_idx"]], "document_relevance": item.get("relevance", 0.0)} for item in ranked]


def _looks_enumerated(text: str) -> bool:
    """Detect a segment that presents a list rather than a single statement."""
    return bool(_ENUMERATION_CUE.search(str(text or "")))


def _parsed_file_chunks(parsed: dict, source_url: str) -> tuple[list[dict], int]:
    """Convert parsed files into addressable evidence segments, never whole-file blobs."""
    chunks: list[dict] = []
    row_count = 0
    extraction_type = parsed.get("file_type") or "file"
    for table_position, table in enumerate(parsed.get("tables") or [], 1):
        columns = [str(value) for value in table.get("columns") or []]
        rows = table.get("rows") or []
        table_index = int(table.get("table_index") or table_position)
        caption = str(table.get("caption") or table.get("sheet") or "").strip()
        context_text = "\n".join(filter(None, [caption, "HEADER: " + " | ".join(columns)]))
        complete_set = not bool(table.get("truncated"))
        for row_position, row in enumerate(rows, 1):
            cells = row if isinstance(row, dict) else {"value": row}
            cell_text = " | ".join(f"{column}: {cells.get(column, '')}" for column in columns) if columns else str(row)
            chunks.append({
                "segment_id": f"table-{table_index}-row-{row_position}",
                "text": cell_text,
                "context_text": context_text,
                "extraction_type": extraction_type,
                "provenance": {
                    "segment_type": "table_row", "table_index": table_index,
                    "row_index": row_position, "columns": columns, "cells": dict(cells),
                    "caption": caption,
                    "complete_set": complete_set, "enumeration": True,
                },
            })
        row_count += len(rows)
    for page in parsed.get("pages") or []:
        lines = [line.strip() for line in str(page.get("text") or "").splitlines() if line.strip()]
        page_number = int(page.get("page") or 0)
        page_header = " | ".join(lines[:3])
        for start in range(0, len(lines), 8):
            block = lines[start:start + 10]
            if not block:
                continue
            text = "\n".join(block)
            complete_set = bool(re.search(r"\b(absent|present|attendees?|members?)\b", text, re.I))
            chunks.append({
                "segment_id": f"page-{page_number}-lines-{start + 1}-{start + len(block)}",
                "text": text,
                "context_text": f"PAGE HEADER: {page_header}",
                "extraction_type": "pdf_text",
                "provenance": {
                    "segment_type": "pdf_lines", "page": page_number,
                    "line_start": start + 1, "line_end": start + len(block),
                    "page_header": page_header,
                    "complete_set": complete_set,
                    "enumeration": complete_set or _looks_enumerated(text),
                },
            })
    if "json" in parsed:
        text = json.dumps(parsed["json"], ensure_ascii=False)
        if text:
            chunks.append({
                "segment_id": "json-root", "text": text[: core.MAX_CONTENT_CHARS],
                "context_text": "JSON root", "extraction_type": "json",
                "provenance": {"segment_type": "json", "complete_set": len(text) <= core.MAX_CONTENT_CHARS},
            })
    return chunks, row_count


def _rank_download_links(soup: BeautifulSoup, base_url: str, query: str, limit: int = 12) -> list[dict]:
    query_terms = set(_norm(query).split())
    candidates = {}
    for anchor in soup.find_all("a", href=True):
        raw_href = str(anchor.get("href") or "").strip()
        if not raw_href or raw_href.lower().startswith(("javascript:", "mailto:", "#")):
            continue
        download_url = urljoin(base_url, raw_href)
        text = " ".join(anchor.get_text(" ", strip=True).split())
        path = urlparse(download_url).path.lower()
        haystack = f"{text} {path}".lower()
        if not (path.endswith(_FILE_EXTENSIONS) or any(hint in haystack for hint in _DOWNLOAD_HINTS)):
            continue
        candidate_terms = set(_norm(f"{text} {download_url}").split())
        overlap = len(query_terms & candidate_terms) / max(1, len(query_terms))
        score = overlap
        if "minute" in haystack:
            score += 1.0
        if "meeting" in haystack:
            score += 0.4
        if path.endswith(_FILE_EXTENSIONS):
            score += 0.2
        for token in query_terms:
            if (token.isdigit() or token in {"may", "june", "september", "october", "november"}) and token in haystack:
                score += 0.15
        current = candidates.get(download_url)
        item = {"url": download_url, "text": text, "score": round(score, 4)}
        if current is None or item["score"] > current["score"]:
            candidates[download_url] = item
    return sorted(candidates.values(), key=lambda item: (-item["score"], item["url"]))[:limit]


def fetch_research_document(
    document: dict,
    *,
    lang: str = "en",
    max_rows: int = 120,
    parse_downloads: bool = True,
    deadline: float | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Fetch text plus structured tables/files while preserving provenance."""
    url = str(document.get("url") or "")
    title = str(document.get("title") or url)
    file_url = urlparse(url).path.lower().endswith(_FILE_EXTENSIONS)
    scraped = {} if file_url else scrape_fetch(url, lang=lang, http_fn=fetch_page)
    fetched_url = scraped.get("final_url") or url
    binary = scraped.get("file")
    if binary or file_url:
        try:
            if binary:
                parsed = _parse_document(fetched_url, binary.data, binary.content_type, lang, max_rows, deadline)
            else:
                parsed = web_parse_file(url, lang=lang, max_rows=max_rows, deadline=deadline, timeout=timeout or 35.0)
        except Exception as exc:
            parsed = {"url": url, "error": f"file parser failed: {exc}"}
        chunks, row_count = _parsed_file_chunks(parsed, fetched_url)
        return {
            "url": fetched_url,
            "title": title,
            "success": bool(chunks),
            "text": "\n\n".join(item["text"] for item in chunks),
            "structured_file": True,
            "structured_chunks": chunks,
            "structured_rows": row_count,
            "downloads": [],
            **({"error": parsed.get("error")} if parsed.get("error") else {}),
        }

    html = scraped.get("html")
    pub_date = scraped.get("pub_date")
    error = scraped.get("error")
    if error or not html:
        return {"url": url, "title": title, "success": False, "error": error or "empty response"}
    text = extract_content(html, url=fetched_url) or ""
    soup = BeautifulSoup(html, "html.parser")
    structured_chunks = []
    structured_rows = 0
    for table_index, table in enumerate(soup.find_all("table")[:8], 1):
        parsed_table = _table_to_rows(table)
        original_count = len(parsed_table.get("rows", []))
        parsed_table["rows"] = parsed_table.get("rows", [])[:max_rows]
        parsed_table["table_index"] = table_index
        parsed_table["truncated"] = parsed_table.get("truncated", False) or original_count > len(parsed_table["rows"])
        table_chunks, count = _parsed_file_chunks(
            {"file_type": "html_table", "tables": [parsed_table]}, fetched_url
        )
        structured_chunks.extend(table_chunks)
        structured_rows += count

    query = " ".join(
        [
            *(str(value) for value in document.get("research_queries") or []),
            str(document.get("research_query") or ""),
            str(document.get("snippet") or ""),
            title,
        ]
    )
    download_candidates = []
    if parse_downloads:
        download_candidates = _rank_download_links(soup, fetched_url, query)
    downloads = [item["url"] for item in download_candidates]
    return {
        "url": fetched_url,
        "title": title,
        "success": bool(text or structured_chunks),
        "text": text[: core.MAX_CONTENT_CHARS],
        "structured_chunks": structured_chunks,
        "structured_rows": structured_rows,
        "downloads": downloads,
        "download_candidates": download_candidates,
        "published": str(pub_date) if pub_date else None,
    }


def _fetch_documents(
    documents: list[dict],
    *,
    lang: str,
    max_rows: int,
    structured_file_budget: int,
    fetch_fn: FetchCall,
    deadline: float,
    per_document_timeout: float = 25.0,
    per_file_timeout: float = 35.0,
) -> list[dict]:
    fetched = []
    if not documents or time.monotonic() >= deadline:
        return fetched
    pool = ThreadPoolExecutor(max_workers=min(core.FETCH_WORKERS, max(1, len(documents))))
    futures = {
        pool.submit(
            fetch_fn, document, lang=lang, max_rows=max_rows, parse_downloads=True,
            deadline=deadline, timeout=min(per_document_timeout, max(0.1, deadline - time.monotonic())),
        ): document
        for document in documents
    }
    done, unfinished = wait(futures, timeout=max(0.0, deadline - time.monotonic()))
    for future in done:
        document = futures[future]
        try:
            result = future.result()
        except Exception as exc:
            result = {"url": document.get("url", ""), "title": document.get("title", ""), "success": False, "error": str(exc)}
        result["requirements"] = list(document.get("requirements") or [])
        fetched.append(result)
    for future in unfinished:
        future.cancel()
    pool.shutdown(wait=False, cancel_futures=True)

    download_jobs = []
    for result in list(fetched):
        candidates = result.get("download_candidates") or [
            {"url": url, "text": "", "score": 0.0}
            for url in result.get("downloads") or []
        ]
        for candidate in candidates:
            download_jobs.append((float(candidate.get("score") or 0.0), candidate, result))
    download_jobs.sort(key=lambda item: (-item[0], item[1].get("url", "")))

    chosen: dict[str, tuple[dict, dict]] = {}
    selected_urls: dict[str, str] = {}
    download_requirements: dict[str, set[str]] = {}
    for _score, candidate, result in download_jobs:
        download_url = str(candidate.get("url") or "")
        if not download_url:
            continue
        identity = _url_identity(download_url)
        if identity not in selected_urls:
            if len(chosen) >= structured_file_budget:
                continue
            chosen[download_url] = (candidate, result)
            selected_urls[identity] = download_url
            download_requirements[download_url] = set()
        # A full file budget still permits more questions about an already selected file.
        download_requirements[selected_urls[identity]].update(result.get("requirements") or [])
    remaining = deadline - time.monotonic()
    if not chosen or remaining <= 0:
        return fetched
    # A large PDF can take longer to parse than there is time, so it must not hold up the rest.
    pool = ThreadPoolExecutor(max_workers=len(chosen))
    parsing = {
        url: pool.submit(
            web_parse_file, url, lang=lang, max_rows=max_rows, deadline=deadline,
            timeout=min(per_file_timeout, remaining),
        )
        for url in chosen
    }
    wait(parsing.values(), timeout=remaining)
    pool.shutdown(wait=False, cancel_futures=True)
    for download_url, (candidate, result) in chosen.items():
        try:
            parsed = parsing[download_url].result(timeout=0)
        except (TimeoutError, CancelledError):
            parsed = {"url": download_url, "error": "the file took too long to read"}
        except Exception as exc:
            parsed = {"url": download_url, "error": f"file parser failed: {exc}"}
        chunks, row_count = _parsed_file_chunks(parsed, download_url)
        fetched.append({
            "url": download_url,
            "title": " — ".join(filter(None, [
                str(result.get("title") or ""),
                str(candidate.get("text") or Path(urlparse(download_url).path).name or download_url),
            ])),
            "success": bool(chunks),
            "text": "\n\n".join(item["text"] for item in chunks),
            "structured_chunks": chunks,
            "structured_rows": row_count,
            "requirements": sorted(download_requirements[download_url]),
            "parent_url": result.get("url"),
            **({"error": parsed.get("error")} if parsed.get("error") else {}),
        })
    return fetched


def _rank_chunks_for_requirements(
    requirements: list[ResearchRequirement],
    fetched: list[dict],
    *,
    lang: str,
    top_k: int,
    deadline: float | None = None,
) -> dict[str, list[dict]]:
    all_chunks = []
    for source_idx, document in enumerate(fetched):
        if not document.get("success"):
            continue
        structured_items = document.get("structured_chunks") or []
        path = urlparse(str(document.get("url") or "")).path.lower()
        structured_file = bool(structured_items) and (
            document.get("structured_file") or document.get("parent_url") or path.endswith(_FILE_EXTENSIONS)
        )
        # File fetchers expose text as a join of the same addressable rows/pages.
        # Do not duplicate that content through the generic chunker.
        document_text = "" if structured_file else str(document.get("text") or "").strip()
        raw_chunks = chunk_text(document_text, lang=lang)
        if not raw_chunks and document_text:
            raw_chunks = [document_text]
        text_chunks = filter_low_quality_chunks(raw_chunks) or raw_chunks
        for chunk_idx, text in enumerate(text_chunks):
            all_chunks.append({
                "segment_id": f"text-{chunk_idx}",
                "text": text,
                "context_text": str(document.get("title") or ""),
                "source_idx": source_idx,
                "source_url": document.get("url", ""),
                "source_title": document.get("title", ""),
                "chunk_idx": chunk_idx,
                "extraction_type": "text",
                "requirements": list(document.get("requirements") or []),
                "provenance": {
                    "segment_type": "text_chunk", "chunk_index": chunk_idx,
                    "complete_set": False, "enumeration": _looks_enumerated(text),
                },
            })
        for extra_idx, item in enumerate(structured_items, len(text_chunks)):
            all_chunks.append({
                "text": item.get("text", ""),
                "context_text": item.get("context_text", ""),
                "segment_id": item.get("segment_id", f"structured-{extra_idx}"),
                "source_idx": source_idx,
                "source_url": document.get("url", ""),
                "source_title": document.get("title", ""),
                "chunk_idx": extra_idx,
                "extraction_type": item.get("extraction_type", "structured"),
                "requirements": list(document.get("requirements") or []),
                "provenance": dict(item.get("provenance") or {}),
            })
    ranked: dict[str, list[dict]] = {}
    for requirement in requirements:
        if deadline is not None and time.monotonic() >= deadline:
            ranked[requirement.id] = []
            continue
        eligible = []
        query_terms = set(_norm(requirement.text).split())
        for chunk in all_chunks:
            if requirement.id not in chunk["requirements"]:
                continue
            # A title is shared by every page. Prefer matches in the passage itself,
            # then its local context (e.g. table headers), then the document title.
            body = query_terms & set(_norm(chunk["text"]).split())
            context = (query_terms - body) & set(_norm(chunk["context_text"]).split())
            title = (query_terms - body - context) & set(_norm(chunk["source_title"]).split())
            score = (len(body) + 0.5 * len(context) + 0.25 * len(title)) / max(1, len(query_terms))
            eligible.append({**chunk, "lexical_requirement_score": score})
        # Structured files can contribute thousands of rows. A cheap requirement-specific
        # pass bounds semantic reranking without reintroducing a fixed final chunk cap.
        prefilter_limit = max(top_k * 8, 120)
        eligible = sorted(
            eligible,
            key=lambda item: (-item["lexical_requirement_score"], item["source_idx"], item["chunk_idx"]),
        )[:prefilter_limit]
        remaining = deadline - time.monotonic() if deadline is not None else None
        if len(eligible) > 64 or (remaining is not None and remaining < 5.0):
            ranked[requirement.id] = eligible[:top_k]
        else:
            ranked[requirement.id] = rerank_chunks(
                requirement.text, eligible, top_k=min(top_k, len(eligible)), lang=lang
            )
    return ranked
