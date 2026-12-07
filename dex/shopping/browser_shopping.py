"""Live visible Playwright shopping automation (search bar -> results -> confirmed Add to Cart)."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dex.shopping.models import ProductOffer

logger = logging.getLogger("dex.shopping.browser_shopping")


def parse_price_inr(text: str) -> float | None:
    m = re.search(r"₹\s*([0-9][0-9,]*(?:\.\d{1,2})?)", text)
    if not m:
        m = re.search(r"\b([0-9][0-9,]{1,6})\b", text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


class PlaywrightShoppingSession:
    """Thread-affine persistent Playwright session driving visible Chrome/Edge shopping flows."""

    def __init__(self, profile_dir: Path, headless: bool = False) -> None:
        self._profile_dir = profile_dir
        self._headless = headless
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dex-playwright")
        self._pw: object | None = None
        self._context: object | None = None
        self._page: object | None = None

    def close(self) -> None:
        def _shutdown() -> None:
            try:
                if self._context is not None:
                    self._context.close()  # type: ignore[attr-defined]
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._context = None
            self._page = None
            self._pw = None

        try:
            self._executor.submit(_shutdown).result(timeout=4)
        except Exception:
            pass
        self._executor.shutdown(wait=False)

    def _ensure_page(self) -> object:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

        if self._page is not None:
            try:
                if not self._page.is_closed():  # type: ignore[attr-defined]
                    return self._page
            except Exception:
                self._page = None

        if self._pw is None:
            self._pw = sync_playwright().start()

        self._profile_dir.mkdir(parents=True, exist_ok=True)
        last_exc: Exception | None = None
        for channel in ("chrome", "msedge", None):
            try:
                kwargs: dict[str, object] = {
                    "user_data_dir": str(self._profile_dir),
                    "headless": self._headless,
                    "viewport": {"width": 1280, "height": 800},
                }
                if channel:
                    kwargs["channel"] = channel
                self._context = self._pw.chromium.launch_persistent_context(**kwargs)  # type: ignore[attr-defined]
                pages = self._context.pages  # type: ignore[attr-defined]
                self._page = pages[0] if pages else self._context.new_page()  # type: ignore[attr-defined]
                return self._page
            except Exception as exc:
                last_exc = exc
                logger.debug("Playwright channel '%s' failed: %s", channel, exc)
        raise RuntimeError(f"Could not launch Playwright browser: {last_exc}")

    def search_and_list(self, platform: str, query: str, city: str = "Bengaluru") -> list[ProductOffer]:
        return self._executor.submit(self._search_sync, platform, query, city).result(timeout=35)

    def add_to_cart(self, platform: str, query: str) -> tuple[bool, str]:
        return self._executor.submit(self._add_to_cart_sync, platform, query).result(timeout=35)

    def _search_sync(self, platform: str, query: str, city: str) -> list[ProductOffer]:
        page = self._ensure_page()
        plat = platform.strip().lower()

        if plat == "amazon":
            page.goto("https://www.amazon.in", wait_until="domcontentloaded", timeout=20000)  # type: ignore[attr-defined]
            search_box = page.locator("#twotabsearchtextbox, input[name='field-keywords']").first  # type: ignore[attr-defined]
            search_box.wait_for(state="visible", timeout=8000)
            search_box.click()
            search_box.fill(query)
            search_box.press("Enter")
            page.wait_for_load_state("domcontentloaded", timeout=15000)  # type: ignore[attr-defined]
            page.wait_for_timeout(1500)  # type: ignore[attr-defined]
            return self._extract_amazon_offers(page, query)

        if plat == "instamart":
            page.goto("https://www.swiggy.com/instamart", wait_until="domcontentloaded", timeout=20000)  # type: ignore[attr-defined]
            page.wait_for_timeout(1800)  # type: ignore[attr-defined]
            if self._is_swiggy_blocked(page):
                self._close_context_silently()
                return []
            self._ensure_swiggy_location(page, city)
            self._focus_and_type_swiggy_search(page, query)
            page.wait_for_timeout(2500)  # type: ignore[attr-defined]
            if self._is_swiggy_blocked(page):
                self._close_context_silently()
                return []
            return self._extract_swiggy_offers(page, "instamart", query, city)

        if plat == "swiggy":
            page.goto("https://www.swiggy.com", wait_until="domcontentloaded", timeout=20000)  # type: ignore[attr-defined]
            page.wait_for_timeout(1500)  # type: ignore[attr-defined]
            if self._is_swiggy_blocked(page):
                self._close_context_silently()
                return []
            self._ensure_swiggy_location(page, city)
            self._focus_and_type_swiggy_search(page, query)
            page.wait_for_timeout(2500)  # type: ignore[attr-defined]
            if self._is_swiggy_blocked(page):
                self._close_context_silently()
                return []
            return self._extract_swiggy_offers(page, "swiggy", query, city)

        return []

    def _close_context_silently(self) -> None:
        try:
            if self._context is not None:
                self._context.close()  # type: ignore[attr-defined]
        except Exception:
            pass
        self._context = None
        self._page = None

    @staticmethod
    def _is_swiggy_blocked(page: object) -> bool:
        try:
            body_txt = (page.inner_text("body", timeout=800) or "").lower()  # type: ignore[attr-defined]
            return any(
                phrase in body_txt
                for phrase in ("we'll be back shortly", "something went wrong", "temporary glitch")
            )
        except Exception:
            return False

    @staticmethod
    def _ensure_swiggy_location(page: object, city: str) -> None:
        loc_selectors = (
            "input[placeholder*='area' i]",
            "input[placeholder*='location' i]",
            "input[placeholder*='Enter your delivery' i]",
        )
        for sel in loc_selectors:
            loc = page.locator(sel).first  # type: ignore[attr-defined]
            try:
                if loc.is_visible(timeout=900):
                    loc.click()
                    loc.fill(city or "Bengaluru")
                    page.wait_for_timeout(1200)  # type: ignore[attr-defined]
                    # Select first location suggestion item below the input
                    sug = page.locator("[role='button']:has-text('India'), div[class*='suggestion' i], button:has-text('Bengaluru')").first  # type: ignore[attr-defined]
                    if sug.is_visible(timeout=1500):
                        sug.click()
                        page.wait_for_timeout(1500)  # type: ignore[attr-defined]
                    return
            except Exception:
                continue

    @staticmethod
    def _focus_and_type_swiggy_search(page: object, query: str) -> None:
        trigger_selectors = (
            "input[placeholder*='Search' i]",
            "input[type='search']",
            "[data-testid*='search' i]",
            "button:has-text('Search for')",
            "div:has-text('Search for') >> nth=0",
            "button:has-text('Search')",
            "a[href*='/search']",
        )
        for sel in trigger_selectors:
            loc = page.locator(sel).first  # type: ignore[attr-defined]
            try:
                if loc.is_visible(timeout=1200):
                    loc.click()
                    break
            except Exception:
                continue

        page.wait_for_timeout(600)  # type: ignore[attr-defined]
        input_loc = page.locator("input[placeholder*='Search' i], input[type='search'], input[type='text']").first  # type: ignore[attr-defined]
        input_loc.wait_for(state="visible", timeout=6000)
        input_loc.click()
        input_loc.fill("")
        input_loc.type(query, delay=35)
        input_loc.press("Enter")

    @staticmethod
    def _extract_amazon_offers(page: object, query: str) -> list[ProductOffer]:
        offers: list[ProductOffer] = []
        cards = page.locator("div[data-component-type='s-search-result']")  # type: ignore[attr-defined]
        count = min(4, cards.count())
        for i in range(count):
            card = cards.nth(i)
            try:
                title = card.locator("h2 span").first.inner_text(timeout=1500).strip()
            except Exception:
                continue
            price = None
            try:
                price_txt = card.locator(".a-price .a-offscreen").first.inner_text(timeout=1000)
                price = parse_price_inr(price_txt)
            except Exception:
                pass
            href = ""
            try:
                raw_href = card.locator("h2 a").first.get_attribute("href", timeout=1000) or ""
                if raw_href:
                    href = raw_href if raw_href.startswith("http") else f"https://www.amazon.in{raw_href}"
            except Exception:
                pass
            offers.append(
                ProductOffer(
                    platform="amazon",
                    title=title,
                    price_inr=price,
                    url=href or page.url,  # type: ignore[attr-defined]
                    variants=["Standard"],
                    specs={"query": query},
                )
            )
        return offers

    @staticmethod
    def _extract_swiggy_offers(page: object, platform: str, query: str, city: str) -> list[ProductOffer]:
        offers: list[ProductOffer] = []
        seen_titles: set[str] = set()
        # 1. DOM walker over visible cards that contain an INR price and an Add button
        try:
            dom_items = page.evaluate(  # type: ignore[attr-defined]
                """() => {
                    const out = [];
                    const nodes = document.querySelectorAll('div, li, article, section');
                    for (const el of nodes) {
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 120 || rect.height < 70 || rect.height > 420) continue;
                        const txt = (el.innerText || '').trim();
                        if (!txt || !txt.includes('₹') || txt.length > 350) continue;
                        const hasAdd = /\\bADD\\b/i.test(txt);
                        if (!hasAdd) continue;
                        out.push(txt);
                        if (out.length >= 20) break;
                    }
                    return out;
                }"""
            )
            for txt in dom_items or []:
                lines = [
                    ln.strip()
                    for ln in str(txt).splitlines()
                    if ln.strip() and ln.strip().lower() not in ("add", "+", "-", "ad")
                ]
                title = next(
                    (ln for ln in lines if not ln.startswith("₹") and not ln.endswith("% OFF") and len(ln) >= 3),
                    "",
                )
                if not title or title in seen_titles or len(title) > 120:
                    continue
                seen_titles.add(title)
                offers.append(
                    ProductOffer(
                        platform=platform,
                        title=title,
                        price_inr=parse_price_inr(str(txt)),
                        url=page.url,  # type: ignore[attr-defined]
                        variants=[ln for ln in lines if any(u in ln.lower() for u in ("g", "kg", "ml", "l", "pack"))][:2]
                        or ["Standard"],
                        specs={"city": city, "query": query},
                    )
                )
                if len(offers) >= 4:
                    return offers
        except Exception:
            pass

        selectors = (
            "[data-testid*='item-card' i]",
            "[data-testid*='product' i]",
            "div:has(button:has-text('ADD'))",
            "div:has(button:has-text('Add'))",
        )
        for sel in selectors:
            cards = page.locator(sel)  # type: ignore[attr-defined]
            count = min(12, cards.count())
            for i in range(count):
                try:
                    txt = cards.nth(i).inner_text(timeout=1000).strip()
                except Exception:
                    continue
                lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and ln.strip().lower() not in ("add", "+")]
                if not lines:
                    continue
                title = next((ln for ln in lines if not ln.startswith("₹") and len(ln) >= 3), "")
                if not title or title in seen_titles or len(title) > 120:
                    continue
                seen_titles.add(title)
                price = parse_price_inr(txt)
                offers.append(
                    ProductOffer(
                        platform=platform,
                        title=title,
                        price_inr=price,
                        url=page.url,  # type: ignore[attr-defined]
                        variants=[ln for ln in lines if any(u in ln.lower() for u in ("g", "kg", "ml", "l", "pack"))][:2] or ["Standard"],
                        specs={"city": city, "query": query},
                    )
                )
                if len(offers) >= 4:
                    return offers
        return offers

    def _add_to_cart_sync(self, platform: str, query: str) -> tuple[bool, str]:
        page = self._ensure_page()
        plat = platform.strip().lower()
        tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2]

        if plat == "amazon":
            cards = page.locator("div[data-component-type='s-search-result']")  # type: ignore[attr-defined]
            best_card = None
            best_score = -1
            card_count = min(10, cards.count())
            for i in range(card_count):
                card = cards.nth(i)
                try:
                    txt = card.inner_text(timeout=800).lower()
                except Exception:
                    continue
                score = sum(1 for tok in tokens if tok in txt)
                if score > best_score:
                    best_score = score
                    best_card = card

            # 1. Try inline 'Add to cart' button directly on the matching search card
            if best_card is not None:
                for inline_sel in (
                    "button[name='submit.addToCart']",
                    "button:has-text('Add to cart')",
                    "[aria-label*='Add to cart' i]",
                ):
                    btn = best_card.locator(inline_sel).first
                    try:
                        if btn.is_visible(timeout=1000):
                            btn.scroll_into_view_if_needed()
                            btn.click()
                            page.wait_for_timeout(1200)  # type: ignore[attr-defined]
                            return True, f"Clicked 'Add to Cart' on Amazon India search card for '{query}'."
                    except Exception:
                        continue

                # 2. Otherwise navigate to that matching product's detail page
                for link_sel in ("h2 a", "a.a-link-normal[href*='/dp/']", "a[href*='/dp/']"):
                    link = best_card.locator(link_sel).first
                    try:
                        href = link.get_attribute("href", timeout=1000)
                        if href:
                            url = href if href.startswith("http") else f"https://www.amazon.in{href}"
                            page.goto(url, wait_until="domcontentloaded", timeout=20000)  # type: ignore[attr-defined]
                            page.wait_for_timeout(1500)  # type: ignore[attr-defined]
                            break
                    except Exception:
                        continue

            for detail_sel in (
                "#add-to-cart-button",
                "input[name='submit.add-to-cart']",
                "#add-to-cart-button-ubb",
                "button:has-text('Add to Cart')",
                "button:has-text('Add to cart')",
            ):
                add_btn = page.locator(detail_sel).first  # type: ignore[attr-defined]
                try:
                    if add_btn.is_visible(timeout=2500):
                        add_btn.scroll_into_view_if_needed()
                        add_btn.click()
                        page.wait_for_timeout(1200)  # type: ignore[attr-defined]
                        return True, f"Clicked 'Add to Cart' on Amazon India for '{query}'."
                except Exception:
                    continue
            return False, f"Opened Amazon India page for '{query}', but no Add to Cart button was clickable."

        # Swiggy Instamart / Swiggy: match card containing query keywords (e.g. 'Milky Mist paneer') and click its ADD button
        try:
            clicked_title = page.evaluate(  # type: ignore[attr-defined]
                """(tokens) => {
                    const cards = Array.from(document.querySelectorAll('div, li, article, section'));
                    let bestBtn = null;
                    let bestScore = -1;
                    let bestTitle = '';
                    for (const card of cards) {
                        const rect = card.getBoundingClientRect();
                        if (rect.width < 110 || rect.height < 60 || rect.height > 440) continue;
                        const txt = (card.innerText || '').trim();
                        if (!txt || !/\\bADD\\b/i.test(txt)) continue;
                        const low = txt.toLowerCase();
                        let score = 0;
                        for (const t of tokens) {
                            if (low.includes(t)) score += 1;
                        }
                        if (tokens.length > 0 && score === 0) continue;
                        const btns = Array.from(card.querySelectorAll("button, [role='button'], div"));
                        const addEl = btns.find(b => {
                            const bt = (b.innerText || '').trim().toLowerCase();
                            return bt === 'add' || bt === '+ add' || bt === 'add +';
                        });
                        if (addEl && score > bestScore) {
                            bestScore = score;
                            bestBtn = addEl;
                            bestTitle = txt.split('\\n')[0] || '';
                        }
                    }
                    if (bestBtn) {
                        bestBtn.scrollIntoView({ block: 'center', behavior: 'instant' });
                        bestBtn.click();
                        return bestTitle || 'selected item';
                    }
                    return null;
                }""",
                tokens,
            )
            if clicked_title:
                page.wait_for_timeout(1000)  # type: ignore[attr-defined]
                return True, f"Clicked 'Add' on '{clicked_title}' in {plat.title()}."
        except Exception:
            pass

        add_selectors = (
            "button:has-text('ADD')",
            "button:has-text('Add')",
            "[role='button']:has-text('ADD')",
            "[data-testid*='add-button' i]",
            "[data-testid*='add' i] button",
        )
        for sel in add_selectors:
            btn = page.locator(sel).first  # type: ignore[attr-defined]
            try:
                if btn.is_visible(timeout=1800):
                    btn.scroll_into_view_if_needed()
                    btn.click()
                    page.wait_for_timeout(1000)  # type: ignore[attr-defined]
                    return True, f"Clicked 'Add' on {plat.title()} for '{query}'."
            except Exception:
                continue

        return (
            False,
            f"Opened {plat.title()} search for '{query}', but no Add button was clickable (location or login may be required first).",
        )
