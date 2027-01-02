"""Source classification."""

from __future__ import annotations

from urllib.parse import urlparse


def classify_source(url: str, status_code: int | None = None, content_type: str = "", text_sample: str = "") -> dict:
    host = (urlparse(url).hostname or "").lower()
    path = urlparse(url).path.lower()
    source_type = "aggregator"
    reasons = []
    # Government domains, matched on whole host labels below so lookalikes
    # such as gov.uk.example.com or notgov.uk do not count. Most countries
    # put their government under a second-level label (gov.uk, gouv.fr),
    # not a bare .gov.
    official_suffixes = (
        "docs.python.org",
        "gov",
        "int",
        "mil",
        "gov.uk",
        "gov.au",
        "gov.in",
        "nic.in",
        "govt.nz",
        "gouv.fr",
        "europa.eu",
        "gc.ca",
        "canada.ca",
        "gov.br",
        "gob.mx",
        "gob.es",
        "go.jp",
        "go.kr",
        "gov.sg",
        "gov.za",
        "gov.pl",
        "gov.ie",
        "gov.gr",
        "gov.cn",
        "gov.hk",
        "gov.tw",
    )
    forum_hosts = ("reddit.", "stackoverflow.", "quora.", "forum", "bitcointalk")
    blog_markers = ("blog", "medium.com", "substack.com", "wordpress", "blogspot")

    if any(host == suffix or host.endswith(f".{suffix}") for suffix in official_suffixes):
        source_type = "official"
        reasons.append("official domain")
    elif host == "arxiv.org" or host.endswith(".arxiv.org"):
        source_type = "paper"
        reasons.append("arXiv preprint repository")
    elif any(marker in host for marker in forum_hosts):
        source_type = "forum"
        reasons.append("forum/community host")
    elif any(marker in host or marker in path for marker in blog_markers):
        source_type = "blog"
        reasons.append("blog-like host/path")
    if status_code and status_code >= 400:
        source_type = "blocked" if status_code in (401, 403, 429) else "error"
        reasons.append(f"HTTP {status_code}")
    if "javascript" in text_sample.lower() and "enable" in text_sample.lower():
        source_type = "interactive"
        reasons.append("requires JavaScript")
    return {"url": url, "host": host, "source_type": source_type, "reasons": reasons}
