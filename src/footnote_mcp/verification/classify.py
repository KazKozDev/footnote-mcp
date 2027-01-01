"""Source classification."""

from __future__ import annotations

from urllib.parse import urlparse


def classify_source(url: str, status_code: int | None = None, content_type: str = "", text_sample: str = "") -> dict:
    host = (urlparse(url).hostname or "").lower()
    path = urlparse(url).path.lower()
    source_type = "aggregator"
    reasons = []
    official_domains = ("gov.uk", "gov.au", "gouv.fr", "europa.eu")
    forum_hosts = ("reddit.", "stackoverflow.", "quora.", "forum", "bitcointalk")
    blog_markers = ("blog", "medium.com", "substack.com", "wordpress", "blogspot")

    if host.endswith((".gov", ".int")) or any(host == d or host.endswith("." + d) for d in official_domains):
        source_type = "official"
        reasons.append("official domain")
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
