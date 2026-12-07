"""Amazon India shopping search, comparison, variant inspection, and cart staging."""

from __future__ import annotations

import urllib.parse

from dex.browser.browser_controller import BrowserController
from dex.shopping.models import ProductOffer


class AmazonIndiaAssistant:
    """Assists with Amazon.in product discovery & comparison without bypassing security or paying."""

    BASE_URL = "https://www.amazon.in"

    def __init__(self, browser: BrowserController) -> None:
        self._browser = browser

    def build_search_url(self, query: str) -> str:
        return f"{self.BASE_URL}/s?k={urllib.parse.quote_plus(query.strip())}"

    def search(self, query: str, open_in_browser: bool = True) -> tuple[list[ProductOffer], str]:
        url = self.build_search_url(query)
        if open_in_browser:
            self._browser.open_url(url)
        sample = ProductOffer(
            platform="amazon",
            title=f"Amazon India search results for '{query}'",
            url=url,
            variants=["Standard"],
            specs={"marketplace": "amazon.in", "query": query},
        )
        return [sample], f"Opened Amazon India search for '{query}'."

    @staticmethod
    def compare(offers: list[ProductOffer]) -> str:
        if not offers:
            return "No Amazon products available to compare."
        lines = ["Amazon India Comparison:"]
        for idx, item in enumerate(offers, start=1):
            price = f"₹{item.price_inr:,.0f}" if item.price_inr is not None else "Check page"
            vars_str = ", ".join(item.variants) if item.variants else "Standard"
            lines.append(f"{idx}. {item.title} — {price} | Variants: {vars_str}")
        return "\n".join(lines)
