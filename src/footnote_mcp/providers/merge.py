from __future__ import annotations


def _normalize_url(url):
    url = url.split("?")[0].split("#")[0]
    url = url.replace("https://", "").replace("http://", "")
    url = url.replace("www.", "")
    return url.rstrip("/").lower()


def _merge_engine_results(engine_results, num=20):
    """Merge any set of prepared providers into one deduplicated ranking."""
    merged = {}
    engine_weights = {"wiby": 0.65, "marginalia": 0.75}

    for engine_name, results in engine_results.items():
        engine_weight = engine_weights.get(engine_name, 1.0)
        for rank, result in enumerate(results, 1):
            norm = _normalize_url(result["url"])
            position_score = engine_weight / rank
            if norm in merged:
                if engine_name not in merged[norm]["engines"]:
                    merged[norm]["score"] += position_score
                    merged[norm]["engines"].add(engine_name)
                if len(result["snippet"]) > len(merged[norm]["snippet"]):
                    merged[norm]["snippet"] = result["snippet"]
                if len(result["title"]) > len(merged[norm]["title"]):
                    merged[norm]["title"] = result["title"]
                if result.get("attribution"):
                    merged[norm]["attributions"].add(result["attribution"])
                if result.get("license"):
                    merged[norm]["licenses"].add(result["license"])
                merged[norm]["published"] = merged[norm]["published"] or result.get("published")
            else:
                merged[norm] = {
                    "title": result["title"],
                    "url": result["url"],
                    "snippet": result["snippet"],
                    "score": position_score,
                    "engines": {engine_name},
                    "attributions": {result["attribution"]} if result.get("attribution") else set(),
                    "licenses": {result["license"]} if result.get("license") else set(),
                    "published": result.get("published"),
                }

    # Agreement bonus: +30% per extra engine that also returned the URL.
    for entry in merged.values():
        overlap = len(entry["engines"]) - 1
        if overlap > 0:
            entry["score"] *= 1.0 + 0.3 * overlap

    ranked = sorted(merged.values(), key=lambda x: x["score"], reverse=True)
    output = []
    for entry in ranked[:num]:
        item = {
            "title": entry["title"],
            "url": entry["url"],
            "snippet": entry["snippet"],
            "score": round(entry["score"], 3),
            "engines": sorted(entry["engines"]),
        }
        if entry["published"]:
            item["published"] = entry["published"]
        if entry["attributions"]:
            item["attributions"] = sorted(entry["attributions"])
        if entry["licenses"]:
            item["licenses"] = sorted(entry["licenses"])
        output.append(item)
    return output


# ── Keyed API search providers (reliable; used before scraping when a key is set) ──
