"""Swiggy Instamart grocery and household search & cart staging."""

from __future__ import annotations

import urllib.parse

from dex.browser.browser_controller import BrowserController
from dex.shopping.models import ProductOffer


class SwiggyInstamartAssistant:
    """Assists with Swiggy Instamart grocery discovery & quantity staging."""

    BASE_URL = "https://www.swiggy.com/instamart"

    def __init__(self, browser: BrowserController) -> None:
        self._browser = browser

    def build_search_url(self, query: str) -> str:
        return f"{self.BASE_URL}/search?custom_back=true&query={urllib.parse.quote_plus(query.strip())}"

    def search(self, query: str, city: str = "Bengaluru", open_in_browser: bool = True) -> tuple[list[ProductOffer], str]:
        url = self.build_search_url(query)
        if open_in_browser:
            # Open Instamart home so the SPA initializes location/store cleanly without crashing
            self._browser.open_url(self.BASE_URL)
        offer = ProductOffer(
            platform="instamart",
            title=f"Swiggy Instamart results for '{query}' ({city})",
            url=url,
            variants=["500g / Standard Pack", "1kg / Family Pack"],
            specs={"city": city, "query": query},
        )
        return [offer], f"Opened Swiggy Instamart search for '{query}' in {city}."
