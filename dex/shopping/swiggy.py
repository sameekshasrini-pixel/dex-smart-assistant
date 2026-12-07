"""Swiggy restaurant and prepared food search & menu comparison."""

from __future__ import annotations

import urllib.parse

from dex.browser.browser_controller import BrowserController
from dex.shopping.models import ProductOffer


class SwiggyFoodAssistant:
    """Assists with Swiggy restaurant & dish discovery without auto-checkout."""

    BASE_URL = "https://www.swiggy.com"

    def __init__(self, browser: BrowserController) -> None:
        self._browser = browser

    def build_search_url(self, query: str) -> str:
        return f"{self.BASE_URL}/search?query={urllib.parse.quote_plus(query.strip())}"

    def search(self, query: str, city: str = "Bengaluru", open_in_browser: bool = True) -> tuple[list[ProductOffer], str]:
        url = self.build_search_url(query)
        if open_in_browser:
            # Open Swiggy home cleanly so the SPA initializes location/store state
            self._browser.open_url(self.BASE_URL)
        offer = ProductOffer(
            platform="swiggy",
            title=f"Swiggy food search for '{query}' ({city})",
            url=url,
            variants=["Regular", "Combo"],
            specs={"city": city, "query": query},
        )
        return [offer], f"Opened Swiggy search for '{query}' in {city}."
