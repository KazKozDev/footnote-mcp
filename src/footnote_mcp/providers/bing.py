from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlencode, urlparse

from bs4 import BeautifulSoup

from footnote_mcp.infrastructure.logging import log
from footnote_mcp.providers.common import (
    _cached_search,
    _prepare_source_results,
    _provider_on_cooldown,
    _search_fetch,
    _start_provider_cooldown,
)


def _bing_unwrap_url(href):
    if "bing.com/ck/a" not in href:
        return href
    try:
        parsed = parse_qs(urlparse(href).query)
        if "u" in parsed:
            raw = parsed["u"][0]
            if raw.startswith("a1"):
                raw = raw[2:]
            decoded = base64.urlsafe_b64decode(raw).decode("utf-8", errors="ignore")
            if decoded.startswith("http"):
                return decoded
        if "r" in parsed and parsed["r"][0].startswith("http"):
            return parsed["r"][0]
    except Exception:
        pass
    return href


# Bing answers a natural-language question by matching a word in it rather than
# the topic: "how many countries use the euro" comes back as dictionary entries
# for MANY. Stripping the interrogative frame — and only the leading frame, so
# word order and every content word survive — asks the same question as
# keywords. Applied to Bing alone: it is the engine measured to need it.
_QUESTION_LEAD_WORDS = {
    "how", "what", "which", "who", "whom", "whose", "why", "where", "when",
    "is", "are", "was", "were", "do", "does", "did", "can", "could", "will",
    "would", "should", "has", "have", "had", "many", "much",
    "как", "какой", "какая", "какое", "какие", "сколько", "почему", "зачем",
    "кто", "что", "где", "когда", "чему", "чего",
}


def _strip_question_frame(query):
    """Drop the leading question words from a query, keeping the rest verbatim."""
    # An operator query is a precise instrument; never rewrite one.
    if any(marker in query for marker in ('"', "site:", "filetype:", "inurl:", "intitle:", " OR ")):
        return query
    # A leading "-" is the exclusion operator; a hyphen inside a word is not.
    if any(word.startswith("-") for word in query.split()):
        return query

    stripped = query.strip().rstrip("?").strip()
    words = stripped.split()
    index = 0
    while index < len(words) and words[index].lower() in _QUESTION_LEAD_WORDS:
        index += 1

    # Refuse to rewrite when the frame is the whole query, or when too little is
    # left to search for: a two-word remainder is a weaker query, not a better one.
    remainder = words[index:]
    if index == 0 or len(remainder) < 2:
        return query
    return " ".join(remainder)


@_cached_search("bing")
def search_bing(query, num=None, lang="en", debug=False):
    from footnote_mcp import config as core

    if num is None:
        num = core.NUM_PER_ENGINE

    if _provider_on_cooldown("bing"):
        return []

    sent = _strip_question_frame(query)
    if sent != query:
        log.debug("[BING] question reframed: %r -> %r", query, sent)
    params = {"q": sent, "count": min(num + 5, 30), "setlang": lang}
    if lang == "en":
        params["cc"] = "US"
        params["setmkt"] = "en-US"

    url = f"https://www.bing.com/search?{urlencode(params)}"
    if debug:
        log.debug("[BING] %s", url)

    html, refusal = _search_fetch("bing", url, lang, debug=debug)
    if refusal is not None:
        _start_provider_cooldown("bing", refusal)
        return []
    if not html:
        return []

    if debug:
        with open("debug_bing.html", "w", encoding="utf-8") as handle:
            handle.write(html)
        log.debug("[BING] %s bytes -> debug_bing.html", len(html))

    response_text = html.lower()
    if "one last step" in response_text and ("captcha" in response_text or "challenge" in response_text):
        log.warning("[BING] Blocked by anti-bot challenge for query %r", query)
        return []

    soup = BeautifulSoup(html, "html.parser")
    results = []
    seen = set()

    def _add(title, href, snippet=""):
        if not title or not href:
            return
        real_url = _bing_unwrap_url(href)
        if not real_url.startswith("http"):
            return
        host = urlparse(real_url).hostname or ""
        if host.endswith("bing.com") or host.endswith("microsoft.com"):
            return
        norm = real_url.split("?")[0].split("#")[0].rstrip("/").lower()
        if norm in seen:
            return
        seen.add(norm)
        results.append({"title": title.strip(), "url": real_url, "snippet": (snippet or "").strip()})

    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a") or li.select_one("a[href]")
        if not a or not a.get("href", ""):
            continue
        title = a.get_text(strip=True)
        link = a["href"]
        snippet = ""
        for sel in ["div.b_caption p", "p.b_lineclamp2", "p.b_lineclamp3", "p.b_lineclamp4", "div.b_caption .b_snippet"]:
            el = li.select_one(sel)
            if el:
                snippet = el.get_text(" ", strip=True)
                break
        if not snippet:
            cap = li.select_one("div.b_caption")
            if cap:
                snippet = cap.get_text(" ", strip=True)[:300]
        _add(title, link, snippet)

    if not results:
        for h2 in soup.select("h2"):
            a = h2.select_one("a[href]")
            if a and a.get("href", ""):
                _add(a.get_text(strip=True), a["href"])

    had_parsed_results = bool(results)
    results = _prepare_source_results(query, results, "bing")

    if not results and not had_parsed_results:
        log.warning("[BING] Parser returned 0 results for query %r; search markup may have changed", query)

    if debug:
        log.debug("[BING] %s results", len(results))
    return results[:num]
