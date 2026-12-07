"""Search URL builders and lightweight HTML link/text extraction for browser automation."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PageLink:
    """Extracted link or button label from visible page HTML."""

    label: str
    href: str


def build_search_url(query: str, engine: str = "google") -> str:
    encoded = urllib.parse.quote_plus(query.strip())
    eng = engine.strip().lower()
    if eng == "bing":
        return f"https://www.bing.com/search?q={encoded}"
    if eng == "duckduckgo":
        return f"https://duckduckgo.com/?q={encoded}"
    return f"https://www.google.com/search?q={encoded}"


def build_youtube_search_url(query: str) -> str:
    encoded = urllib.parse.quote_plus(query.strip())
    return f"https://www.youtube.com/results?search_query={encoded}"


def extract_first_youtube_video_id(html: str) -> str | None:
    """Extract the first 11-char YouTube videoId from search results HTML."""
    m = re.search(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', html)
    return m.group(1) if m else None


def extract_visible_text(html: str, max_chars: int = 1200) -> str:
    """Strip tags and scripts from HTML to read visible page content."""
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


def extract_links_and_buttons(html: str, limit: int = 20) -> list[PageLink]:
    """Extract anchor links and button labels from HTML."""
    results: list[PageLink] = []
    for href, label in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, flags=re.IGNORECASE | re.DOTALL):
        text = re.sub(r"<[^>]+>", "", label).strip()
        if text:
            results.append(PageLink(label=text, href=href))
        if len(results) >= limit:
            break
    return results
