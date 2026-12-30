r"""Extracted text must read as the page does.

trafilatura >= 2.3 backslash-escapes Markdown characters in prose. Quotes are
matched against this text, so `web\_read` or `\[1\]` would misquote the source.
"""

import pytest

from footnote_mcp.extraction.html import _unescape_markdown, extract_content

FILLER = "Enough ordinary words follow here for the extractor to keep this paragraph as real content."


@pytest.mark.parametrize(
    ("escaped", "expected"),
    [
        (r"web\_read cites \[1\], 2\*3, \~5 and a \< b", "web_read cites [1], 2*3, ~5 and a < b"),
        (r"a literal \\\_ keeps its backslash", r"a literal \_ keeps its backslash"),
        (r"1\. Not a list", "1. Not a list"),
        (r"- 2024\) nested marker", "- 2024) nested marker"),
        (r"\# Not a heading", "# Not a heading"),
        (r"C:\temp\new stays", r"C:\temp\new stays"),
        (r"| a \| b | c |", r"| a \| b | c |"),
        (r"code `a\_b` but prose a\_b", r"code `a\_b` but prose a_b"),
        (r"\`tick\_ed\`", "`tick_ed`"),
        ("```\nre\\[0\\]\n\\# x\n```\n\nx\\_y", "```\nre\\[0\\]\n\\# x\n```\n\nx_y"),
        (r"math $a\_1$ but a\_1", r"math $a\_1$ but a_1"),
    ],
)
def test_unescape_markdown(escaped, expected):
    assert _unescape_markdown(escaped) == expected


def test_extract_content_returns_the_page_wording():
    html = (
        f"<html><body><article><h1>Title</h1><p>The web_read tool is described in [1]. {FILLER}</p>"
        f"<p>1984. That was the year. {FILLER}</p>"
        r"<pre><code>re.sub(r'\_', x)</code></pre>"
        f"<p>{FILLER}</p></article></body></html>"
    )

    text = extract_content(html)

    assert "The web_read tool is described in [1]." in text
    assert "1984. That was the year." in text
    assert r"re.sub(r'\_', x)" in text
