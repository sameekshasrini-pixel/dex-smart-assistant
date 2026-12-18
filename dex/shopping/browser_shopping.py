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

    def add_to_cart(
        self,
        platform: str,
        query: str,
        quantity: int = 1,
        variant: str = "Standard",
    ) -> tuple[bool, str]:
        return self._executor.submit(
            self._add_to_cart_sync,
            platform,
            query,
            max(1, int(quantity)),
            variant,
        ).result(timeout=45)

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

    @staticmethod
    def _tokenize_query(query: str) -> list[str]:
        tokens: list[str] = []
        for raw in re.findall(r"[a-zA-Z0-9]+", query.lower()):
            if len(raw) < 2:
                continue
            tokens.append(raw)
            if len(raw) > 3 and raw.endswith("s") and not raw.endswith("ss"):
                tokens.append(raw[:-1])
        return list(dict.fromkeys(tokens))

    @staticmethod
    def _inspect_swiggy_ui_state(page: object) -> dict[str, object]:
        """Inspect whether a Swiggy customization modal is open, target card shows a stepper, or cart count changed."""
        try:
            state = page.evaluate(  # type: ignore[attr-defined]
                """() => {
                    const isVisible = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 10 && r.height > 10;
                    };
                    const modalSelectors = [
                        "[role='dialog']",
                        "[aria-modal='true']",
                        "[data-testid*='modal' i]",
                        "[data-testid*='custom' i]",
                        "[class*='modal' i]",
                        "[class*='BottomSheet' i]",
                    ];
                    let modalOpen = false;
                    const seen = new Set();
                    for (const sel of modalSelectors) {
                        for (const el of document.querySelectorAll(sel)) {
                            if (seen.has(el) || !isVisible(el)) continue;
                            seen.add(el);
                            const r = el.getBoundingClientRect();
                            if (r.width < 180 || r.height < 100) continue;
                            const txt = (el.innerText || '').toLowerCase();
                            const hasRadios = el.querySelectorAll("input[type='radio'], input[type='checkbox'], [role='radio'], [role='checkbox']").length > 0;
                            const hasOptionPlus = Array.from(el.querySelectorAll("button, [role='button']")).some(b => {
                                if (!isVisible(b)) return false;
                                const bt = (b.innerText || '').trim().toLowerCase();
                                return bt === '+' || bt === 'add' || bt === '+ add' || bt === 'add +';
                            });
                            const hasCta = /add item|add to cart|confirm|continue|apply|done|customi/i.test(txt);
                            if (hasRadios || hasOptionPlus || hasCta) {
                                modalOpen = true;
                                break;
                            }
                        }
                        if (modalOpen) break;
                    }

                    let cardHasStepper = false;
                    let cardQty = 0;
                    const card = document.querySelector("[data-dex-target-card='1']");
                    if (card && isVisible(card)) {
                        const btns = Array.from(card.querySelectorAll("button, [role='button'], div, span"))
                            .filter(isVisible)
                            .map(b => (b.innerText || '').trim());
                        const hasPlus = btns.some(t => t === '+');
                        const hasMinus = btns.some(t => t === '-' || t === '−');
                        const qtyStr = btns.find(t => /^\\d{1,2}$/.test(t));
                        if ((hasPlus && hasMinus) || qtyStr) {
                            cardHasStepper = true;
                            cardQty = qtyStr ? parseInt(qtyStr, 10) : 1;
                        }
                    }

                    let cartCount = null;
                    const cartEls = document.querySelectorAll("[href*='/cart'], [data-testid*='cart' i], button, a, div");
                    for (const el of cartEls) {
                        if (!isVisible(el)) continue;
                        const txt = (el.innerText || '').trim();
                        if (!txt || txt.length > 80) continue;
                        const m = txt.match(/\\b(\\d{1,2})\\s+items?\\b/i) || txt.match(/view\\s+cart\\s*\\(?(\\d{1,2})\\)?/i);
                        if (m) {
                            cartCount = parseInt(m[1], 10);
                            break;
                        }
                    }
                    return {
                        modal_open: modalOpen,
                        card_has_stepper: cardHasStepper,
                        card_qty: cardQty,
                        cart_count: cartCount,
                    };
                }"""
            )
            if isinstance(state, dict):
                return state
        except Exception:
            pass
        return {"modal_open": False, "card_has_stepper": False, "card_qty": 0, "cart_count": None}

    def _wait_for_swiggy_add_response(
        self,
        page: object,
        prev_cart_count: int | None,
        timeout_ms: int = 3500,
    ) -> str:
        """Wait using Playwright state checks for Scenario 1 ('modal') vs Scenario 2 ('direct')."""
        if hasattr(page, "wait_for_function"):
            try:
                page.wait_for_function(  # type: ignore[attr-defined]
                    """(prevCount) => {
                        const isVisible = (el) => {
                            if (!el) return false;
                            const st = window.getComputedStyle(el);
                            if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                            const r = el.getBoundingClientRect();
                            return r.width > 10 && r.height > 10;
                        };
                        const modalSels = "[role='dialog'], [aria-modal='true'], [data-testid*='modal' i], [data-testid*='custom' i], [class*='modal' i], [class*='BottomSheet' i]";
                        for (const el of document.querySelectorAll(modalSels)) {
                            if (!isVisible(el)) continue;
                            const r = el.getBoundingClientRect();
                            if (r.width >= 180 && r.height >= 100) return true;
                        }
                        const card = document.querySelector("[data-dex-target-card='1']");
                        if (card && isVisible(card)) {
                            const btns = Array.from(card.querySelectorAll("button, [role='button'], div, span")).filter(isVisible).map(b => (b.innerText || '').trim());
                            if ((btns.some(t => t === '+') && btns.some(t => t === '-' || t === '−')) || btns.some(t => /^\\d{1,2}$/.test(t))) {
                                return true;
                            }
                        }
                        for (const el of document.querySelectorAll("[href*='/cart'], [data-testid*='cart' i], button, a, div")) {
                            if (!isVisible(el)) continue;
                            const txt = (el.innerText || '').trim();
                            if (!txt || txt.length > 80) continue;
                            const m = txt.match(/\\b(\\d{1,2})\\s+items?\\b/i) || txt.match(/view\\s+cart\\s*\\(?(\\d{1,2})\\)?/i);
                            if (m) {
                                const c = parseInt(m[1], 10);
                                if (c > 0 && (prevCount === null || c > prevCount)) return true;
                            }
                        }
                        return false;
                    }""",
                    arg=prev_cart_count,
                    timeout=timeout_ms,
                )
            except Exception:
                pass

        elapsed = 0
        step_ms = 150
        while elapsed <= timeout_ms:
            state = self._inspect_swiggy_ui_state(page)
            if state.get("modal_open"):
                return "modal"
            cart_count = state.get("cart_count")
            cart_increased = (
                isinstance(cart_count, int)
                and (prev_cart_count is None or cart_count > prev_cart_count)
                and cart_count > 0
            )
            if state.get("card_has_stepper") or cart_increased:
                # Brief settle check to ensure a delayed customization modal doesn't open right after
                page.wait_for_timeout(180)  # type: ignore[attr-defined]
                if self._inspect_swiggy_ui_state(page).get("modal_open"):
                    return "modal"
                return "direct"
            page.wait_for_timeout(step_ms)  # type: ignore[attr-defined]
            elapsed += step_ms
        return "unknown"

    def _resolve_swiggy_customization_modal(
        self,
        page: object,
        variant: str = "Standard",
    ) -> tuple[bool, str]:
        """Select a valid option in Swiggy's customisation pop-up (second '+' or radio) BEFORE clicking Confirm."""
        pref = "" if variant.strip().lower() in ("", "standard") else variant.strip().lower()
        selected_notes: list[str] = []

        for _step in range(4):
            modal_info = page.evaluate(  # type: ignore[attr-defined]
                """(pref) => {
                    const isVisible = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 10 && r.height > 10;
                    };
                    const modalSelectors = [
                        "[role='dialog']",
                        "[aria-modal='true']",
                        "[data-testid*='modal' i]",
                        "[data-testid*='custom' i]",
                        "[class*='modal' i]",
                        "[class*='BottomSheet' i]",
                    ];
                    let modal = null;
                    for (const sel of modalSelectors) {
                        for (const el of document.querySelectorAll(sel)) {
                            if (!isVisible(el)) continue;
                            const r = el.getBoundingClientRect();
                            if (r.width < 180 || r.height < 100) continue;
                            const txt = (el.innerText || '').toLowerCase();
                            const hasRadios = el.querySelectorAll("input[type='radio'], input[type='checkbox'], [role='radio'], [role='checkbox']").length > 0;
                            const hasPlus = Array.from(el.querySelectorAll("button, [role='button']")).some(b => {
                                if (!isVisible(b)) return false;
                                const bt = (b.innerText || '').trim().toLowerCase();
                                return bt === '+' || bt === 'add' || bt === '+ add' || bt === 'add +';
                            });
                            const hasCta = /add item|add to cart|confirm|continue|apply|done|customi/i.test(txt);
                            if (hasRadios || hasPlus || hasCta) {
                                modal = el;
                                break;
                            }
                        }
                        if (modal) break;
                    }
                    if (!modal) return { open: false };

                    const options = [];
                    // 1. Detect option rows that have their own '+' / 'ADD' button inside the pop-up
                    const plusBtns = Array.from(modal.querySelectorAll("button, [role='button'], div, span")).filter(b => {
                        if (!isVisible(b)) return false;
                        if (b.tagName !== 'BUTTON' && b.getAttribute('role') !== 'button' && b.querySelector("button, [role='button']")) return false;
                        const bt = (b.innerText || '').trim().toLowerCase();
                        if (/^(add item|add to cart|confirm|continue|next|apply|done|close|cancel)/.test(bt)) return false;
                        const aria = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                        return bt === '+' || bt === 'add' || bt === '+ add' || bt === 'add +' || (/^(add|plus|increase)/.test(aria) && !/cart|item/.test(aria));
                    });
                    for (let i = 0; i < plusBtns.length; i++) {
                        const btn = plusBtns[i];
                        let row = btn.parentElement;
                        for (let up = 0; up < 4 && row && row !== modal; up++) {
                            const innerPlus = Array.from(row.querySelectorAll("button, [role='button']")).filter(x => {
                                const xt = (x.innerText || '').trim().toLowerCase();
                                return xt === '+' || xt === 'add' || xt === '+ add' || xt === 'add +';
                            });
                            if (innerPlus.length > 1) {
                                row = btn.parentElement;
                                break;
                            }
                            const rt = (row.innerText || '').trim();
                            if (rt && rt.length > 3 && !/^[-+−\\d\\s]+$/.test(rt)) break;
                            row = row.parentElement;
                        }
                        const rowEl = row || btn;
                        const rowTxt = (rowEl.innerText || btn.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
                        const rowBtns = Array.from(rowEl.querySelectorAll("button, [role='button'], span, div")).filter(isVisible).map(x => (x.innerText || '').trim());
                        const checked = rowBtns.some(t => /^\\d{1,2}$/.test(t) && parseInt(t, 10) > 0) && rowBtns.some(t => t === '-' || t === '−');
                        const disabled = Boolean(btn.disabled || btn.getAttribute('aria-disabled') === 'true');
                        options.push({ idx: i, kind: 'plus_button', label: rowTxt || ('Option ' + (i + 1)), checked, disabled });
                    }

                    // 2. Also detect radio / checkbox customisation controls if present
                    const optNodes = Array.from(modal.querySelectorAll(
                        "input[type='radio'], input[type='checkbox'], [role='radio'], [role='checkbox']"
                    ));
                    for (let i = 0; i < optNodes.length; i++) {
                        const node = optNodes[i];
                        const row = node.closest("label, [role='radio'], [role='checkbox'], li, div") || node;
                        if (!isVisible(row) && !isVisible(node)) continue;
                        const disabled = Boolean(node.disabled || node.getAttribute('aria-disabled') === 'true');
                        const checked = Boolean(node.checked || node.getAttribute('aria-checked') === 'true');
                        const label = ((row.innerText || node.getAttribute('aria-label') || '') + '').trim().replace(/\\s+/g, ' ');
                        options.push({ idx: i, kind: 'radio', label, checked, disabled });
                    }
                    const signature = (modal.innerText || '').trim().slice(0, 240);
                    return { open: true, options, signature };
                }""",
                pref,
            )
            if not isinstance(modal_info, dict) or not modal_info.get("open"):
                return True, "; ".join(selected_notes)

            options = modal_info.get("options") or []
            prev_sig = str(modal_info.get("signature") or "")

            if options:
                enabled_opts = [o for o in options if not o.get("disabled")]
                if not enabled_opts:
                    return False, "Customization modal appeared, but no enabled option was available."

                # Prefer option '+' buttons when present (Swiggy two-'+' customisation flow)
                plus_opts = [o for o in enabled_opts if o.get("kind") == "plus_button"]
                pool = plus_opts or enabled_opts

                chosen = None
                if pref:
                    pref_tokens = self._tokenize_query(pref)
                    chosen = next(
                        (
                            o
                            for o in pool
                            if all(tok in str(o.get("label", "")).lower() for tok in pref_tokens)
                        ),
                        None,
                    )
                if chosen is None:
                    chosen = pool[0]

                chosen_idx = int(chosen["idx"])
                chosen_kind = str(chosen.get("kind") or "radio")
                chosen_label = str(chosen.get("label") or "Option 1")

                sel_ok = page.evaluate(  # type: ignore[attr-defined]
                    """(payload) => {
                        const targetIdx = payload.idx;
                        const targetKind = payload.kind;
                        const isVisible = (el) => {
                            if (!el) return false;
                            const st = window.getComputedStyle(el);
                            return st.display !== 'none' && st.visibility !== 'hidden';
                        };
                        const modalSelectors = [
                            "[role='dialog']", "[aria-modal='true']", "[data-testid*='modal' i]",
                            "[data-testid*='custom' i]", "[class*='modal' i]", "[class*='BottomSheet' i]"
                        ];
                        let modal = null;
                        for (const sel of modalSelectors) {
                            for (const el of document.querySelectorAll(sel)) {
                                if (isVisible(el) && el.getBoundingClientRect().width >= 180) {
                                    modal = el;
                                    break;
                                }
                            }
                            if (modal) break;
                        }
                        if (!modal) return false;
                        if (targetKind === 'plus_button') {
                            const plusBtns = Array.from(modal.querySelectorAll("button, [role='button'], div, span")).filter(b => {
                                if (!isVisible(b)) return false;
                                if (b.tagName !== 'BUTTON' && b.getAttribute('role') !== 'button' && b.querySelector("button, [role='button']")) return false;
                                const bt = (b.innerText || '').trim().toLowerCase();
                                if (/^(add item|add to cart|confirm|continue|next|apply|done|close|cancel)/.test(bt)) return false;
                                const aria = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                                return bt === '+' || bt === 'add' || bt === '+ add' || bt === 'add +' || (/^(add|plus|increase)/.test(aria) && !/cart|item/.test(aria));
                            });
                            const btn = plusBtns[targetIdx];
                            if (!btn) return false;
                            btn.scrollIntoView({ block: 'center', behavior: 'instant' });
                            btn.click();
                            return true;
                        }
                        const optNodes = Array.from(modal.querySelectorAll(
                            "input[type='radio'], input[type='checkbox'], [role='radio'], [role='checkbox']"
                        ));
                        const node = optNodes[targetIdx];
                        if (!node) return false;
                        const target = node.closest("label, [role='radio'], [role='checkbox']") || node;
                        target.scrollIntoView({ block: 'center', behavior: 'instant' });
                        const already = Boolean(node.checked || node.getAttribute('aria-checked') === 'true');
                        if (!already) {
                            target.click();
                        }
                        return true;
                    }""",
                    {"idx": chosen_idx, "kind": chosen_kind},
                )
                if not sel_ok:
                    return False, "Customization modal appeared, but option could not be clicked."

                # Wait until option selection/increment takes effect BEFORE looking for/clicking Confirm
                option_verified = False
                for _ in range(12):
                    checked_state = page.evaluate(  # type: ignore[attr-defined]
                        """(payload) => {
                            const modal = document.querySelector("[role='dialog'], [aria-modal='true'], [data-testid*='modal' i], [class*='modal' i], [class*='BottomSheet' i]");
                            if (!modal) return false;
                            if (payload.kind === 'plus_button') {
                                const sig = (modal.innerText || '').trim().slice(0, 240);
                                if (sig !== payload.prevSig) return true;
                                const hasStepper = Array.from(modal.querySelectorAll("button, [role='button'], span, div"))
                                    .some(x => (x.innerText || '').trim() === '-' || (x.innerText || '').trim() === '−');
                                return hasStepper;
                            }
                            const optNodes = Array.from(modal.querySelectorAll(
                                "input[type='radio'], input[type='checkbox'], [role='radio'], [role='checkbox']"
                            ));
                            const node = optNodes[payload.idx];
                            return Boolean(node && (node.checked || node.getAttribute('aria-checked') === 'true'));
                        }""",
                        {"idx": chosen_idx, "kind": chosen_kind, "prevSig": prev_sig},
                    )
                    if checked_state:
                        option_verified = True
                        break
                    page.wait_for_timeout(120)  # type: ignore[attr-defined]

                if not option_verified:
                    return False, f"Customization modal option '{chosen_label}' did not become selected; did not click Confirm."
                selected_notes.append(chosen_label)

            # Only AFTER option selection is verified, wait for an enabled Confirm / Add Item button and click it
            clicked_confirm = False
            for _ in range(15):
                confirm_res = page.evaluate(  # type: ignore[attr-defined]
                    """() => {
                        const isVisible = (el) => {
                            if (!el) return false;
                            const st = window.getComputedStyle(el);
                            if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                            const r = el.getBoundingClientRect();
                            return r.width > 20 && r.height > 15;
                        };
                        const modalSelectors = [
                            "[role='dialog']", "[aria-modal='true']", "[data-testid*='modal' i]",
                            "[data-testid*='custom' i]", "[class*='modal' i]", "[class*='BottomSheet' i]"
                        ];
                        let modal = null;
                        for (const sel of modalSelectors) {
                            for (const el of document.querySelectorAll(sel)) {
                                if (isVisible(el) && el.getBoundingClientRect().width >= 180) {
                                    modal = el;
                                    break;
                                }
                            }
                            if (modal) break;
                        }
                        if (!modal) return { status: 'no_modal' };
                        const btns = Array.from(modal.querySelectorAll("button, [role='button']"));
                        const cta = btns.find(b => {
                            if (!isVisible(b)) return false;
                            const txt = (b.innerText || '').trim().toLowerCase();
                            return /^(add item|add to cart|confirm|continue|next|apply|done|add)/.test(txt);
                        });
                        if (!cta) return { status: 'missing' };
                        const disabled = Boolean(cta.disabled || cta.getAttribute('aria-disabled') === 'true');
                        if (disabled) return { status: 'disabled' };
                        const label = (cta.innerText || '').trim();
                        cta.scrollIntoView({ block: 'center', behavior: 'instant' });
                        cta.click();
                        return { status: 'clicked', label };
                    }"""
                )
                if isinstance(confirm_res, dict) and confirm_res.get("status") == "clicked":
                    clicked_confirm = True
                    break
                if isinstance(confirm_res, dict) and confirm_res.get("status") == "no_modal":
                    return True, "; ".join(selected_notes)
                page.wait_for_timeout(120)  # type: ignore[attr-defined]

            if not clicked_confirm:
                return False, "Selected customization option, but Confirm button was missing or disabled."

            # Wait for modal to close OR transition to next customization step
            progressed = False
            for _ in range(20):
                page.wait_for_timeout(150)  # type: ignore[attr-defined]
                cur = self._inspect_swiggy_ui_state(page)
                if not cur.get("modal_open"):
                    return True, "; ".join(selected_notes)
                new_sig = page.evaluate(  # type: ignore[attr-defined]
                    """() => {
                        const m = document.querySelector("[role='dialog'], [aria-modal='true'], [data-testid*='modal' i], [class*='modal' i], [class*='BottomSheet' i]");
                        return m ? (m.innerText || '').trim().slice(0, 240) : '';
                    }"""
                )
                if new_sig and str(new_sig) != prev_sig:
                    progressed = True
                    break
            if not progressed:
                return False, "Clicked Confirm on customization modal, but confirmation did not complete."

        return False, "Customization modal exceeded maximum steps without closing."

    def _verify_swiggy_cart(
        self,
        page: object,
        plat: str,
        query: str,
        expected_quantity: int = 1,
    ) -> tuple[bool, str]:
        """Open/inspect the Swiggy cart and verify the requested item and quantity are actually present."""
        tokens = self._tokenize_query(query)

        def _read_cart_snapshot() -> dict[str, object]:
            res = page.evaluate(  # type: ignore[attr-defined]
                """() => {
                    const isVisible = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 10 && r.height > 10;
                    };
                    const bodyTxt = (document.body ? document.body.innerText : '') || '';
                    const isCartPage = /\\/cart/i.test(window.location.pathname || '');
                    const cartContainers = Array.from(document.querySelectorAll(
                        "[data-testid*='cart' i], [class*='cart' i], [aria-label*='cart' i], aside"
                    )).filter(el => isVisible(el) && el.getBoundingClientRect().height >= 120);

                    const searchRoots = isCartPage ? [document.body] : cartContainers;
                    const items = [];
                    const seen = new Set();
                    for (const root of searchRoots) {
                        if (!root) continue;
                        const rows = root.querySelectorAll("div, li, article");
                        for (const row of rows) {
                            if (!isVisible(row)) continue;
                            const r = row.getBoundingClientRect();
                            if (r.width < 120 || r.height < 28 || r.height > 260) continue;
                            const txt = (row.innerText || '').trim();
                            if (!txt || txt.length > 260) continue;
                            const btns = Array.from(row.querySelectorAll("button, [role='button'], div, span"))
                                .filter(isVisible)
                                .map(b => (b.innerText || '').trim());
                            const hasPlus = btns.some(t => t === '+');
                            const hasMinus = btns.some(t => t === '-' || t === '−');
                            const qtyTok = btns.find(t => /^\\d{1,2}$/.test(t));
                            if (!(hasPlus && hasMinus && qtyTok)) continue;
                            const lines = txt.split('\\n').map(s => s.trim()).filter(s => s && !/^[-+−\\d₹.,\\s]+$/.test(s));
                            const title = lines[0] || txt;
                            const key = title.toLowerCase() + '|' + qtyTok;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            items.push({ title, qty: parseInt(qtyTok, 10) });
                        }
                    }
                    const emptyCart = /your cart is empty|cart is empty|good food is always cooking/i.test(bodyTxt);
                    return { is_cart_page: isCartPage, items, empty_cart: emptyCart };
                }"""
            )
            return res if isinstance(res, dict) else {"is_cart_page": False, "items": [], "empty_cart": False}

        snap = _read_cart_snapshot()
        items = snap.get("items") or []
        if not items and not snap.get("is_cart_page"):
            # Navigate to / open the cart drawer or page to inspect actual cart contents
            opened_cart = False
            for sel in (
                "[data-testid*='cart' i]",
                "a[href*='/cart']",
                "button:has-text('View Cart')",
                "a:has-text('View Cart')",
                "button:has-text('Cart')",
                "a:has-text('Cart')",
            ):
                loc = page.locator(sel).first  # type: ignore[attr-defined]
                try:
                    if loc.is_visible(timeout=800):
                        loc.click()
                        opened_cart = True
                        break
                except Exception:
                    continue
            if not opened_cart:
                cart_url = "https://www.swiggy.com/instamart/cart" if plat == "instamart" else "https://www.swiggy.com/cart"
                try:
                    page.goto(cart_url, wait_until="domcontentloaded", timeout=15000)  # type: ignore[attr-defined]
                    opened_cart = True
                except Exception:
                    pass
            if opened_cart:
                for _ in range(20):
                    snap = _read_cart_snapshot()
                    items = snap.get("items") or []
                    if items or snap.get("empty_cart"):
                        break
                    page.wait_for_timeout(200)  # type: ignore[attr-defined]

        if snap.get("empty_cart") and not items:
            return False, f"Cart verification failed: {plat.title()} cart is empty after attempting to add '{query}'."

        best_match: dict[str, object] | None = None
        best_score = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            it_title = str(it.get("title", "")).lower()
            score = sum(1 for tok in tokens if tok in it_title)
            if score > best_score:
                best_score = score
                best_match = it

        if best_match is None or (tokens and best_score == 0):
            return False, f"Cart verification failed: '{query}' was not found in {plat.title()} cart."

        actual_qty = int(best_match.get("qty") or 0)
        matched_title = str(best_match.get("title") or query)
        if actual_qty < expected_quantity:
            return (
                False,
                f"Cart verification failed: '{matched_title}' quantity in {plat.title()} cart is {actual_qty}, expected {expected_quantity}.",
            )
        return True, f"Verified '{matched_title}' (qty {actual_qty}) in {plat.title()} cart."

    def _add_to_cart_sync(
        self,
        platform: str,
        query: str,
        quantity: int = 1,
        variant: str = "Standard",
    ) -> tuple[bool, str]:
        page = self._ensure_page()
        plat = platform.strip().lower()
        tokens = self._tokenize_query(query)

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

        # Swiggy Instamart / Swiggy: match card containing query keywords, click ADD/+, handle customisation, and verify cart
        prev_state = self._inspect_swiggy_ui_state(page)
        prev_cart_count = prev_state.get("cart_count") if isinstance(prev_state.get("cart_count"), int) else None

        clicked_title: str | None = None
        try:
            clicked_title = page.evaluate(  # type: ignore[attr-defined]
                """(tokens) => {
                    document.querySelectorAll("[data-dex-target-card='1']").forEach(el => el.removeAttribute('data-dex-target-card'));
                    const cards = Array.from(document.querySelectorAll('div, li, article, section'));
                    let bestCard = null;
                    let bestBtn = null;
                    let bestScore = -1;
                    let bestTitle = '';
                    for (const card of cards) {
                        const rect = card.getBoundingClientRect();
                        if (rect.width < 110 || rect.height < 60 || rect.height > 440) continue;
                        const txt = (card.innerText || '').trim();
                        if (!txt || !/(\\bADD\\b|\\+)/i.test(txt)) continue;
                        const low = txt.toLowerCase();
                        let score = 0;
                        for (const t of tokens) {
                            if (low.includes(t)) score += 1;
                        }
                        if (tokens.length > 0 && score === 0) continue;
                        const btns = Array.from(card.querySelectorAll("button, [role='button'], div"));
                        const addEl = btns.find(b => {
                            const bt = (b.innerText || '').trim().toLowerCase();
                            return bt === 'add' || bt === '+ add' || bt === 'add +' || bt === '+';
                        });
                        if (addEl && score > bestScore) {
                            bestScore = score;
                            bestCard = card;
                            bestBtn = addEl;
                            bestTitle = txt.split('\\n')[0] || '';
                        }
                    }
                    if (bestBtn && bestCard) {
                        bestCard.setAttribute('data-dex-target-card', '1');
                        bestBtn.scrollIntoView({ block: 'center', behavior: 'instant' });
                        bestBtn.click();
                        return bestTitle || 'selected item';
                    }
                    return null;
                }""",
                tokens,
            )
        except Exception:
            clicked_title = None

        if not clicked_title:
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
                        clicked_title = query
                        break
                except Exception:
                    continue

        if not clicked_title:
            return (
                False,
                f"Opened {plat.title()} search for '{query}', but no Add button was clickable (location or login may be required first).",
            )

        # Wait dynamically for either Scenario 1 (customisation modal) or Scenario 2 (direct cart addition)
        response_kind = self._wait_for_swiggy_add_response(page, prev_cart_count=prev_cart_count)
        modal_note = ""
        if response_kind == "modal":
            modal_ok, modal_note = self._resolve_swiggy_customization_modal(page, variant=variant)
            if not modal_ok:
                return False, modal_note

        # Handle requested quantity > 1 via the target card's '+' stepper (without blindly clicking on failure)
        if quantity > 1:
            current_state = self._inspect_swiggy_ui_state(page)
            cur_qty = int(current_state.get("card_qty") or 1)
            while cur_qty < quantity:
                inc_clicked = page.evaluate(  # type: ignore[attr-defined]
                    """() => {
                        const card = document.querySelector("[data-dex-target-card='1']");
                        if (!card) return false;
                        const plus = Array.from(card.querySelectorAll("button, [role='button'], div"))
                            .find(b => (b.innerText || '').trim() === '+');
                        if (!plus) return false;
                        plus.click();
                        return true;
                    }"""
                )
                if not inc_clicked:
                    break
                step_kind = self._wait_for_swiggy_add_response(page, prev_cart_count=None, timeout_ms=2000)
                if step_kind == "modal":
                    modal_ok, step_note = self._resolve_swiggy_customization_modal(page, variant=variant)
                    if not modal_ok:
                        return False, step_note
                    if step_note:
                        modal_note = f"{modal_note}; {step_note}".strip("; ")
                cur_qty += 1

        # Verify in the cart that the item and quantity are actually present
        cart_ok, cart_note = self._verify_swiggy_cart(page, plat=plat, query=clicked_title or query, expected_quantity=quantity)
        if not cart_ok:
            return False, cart_note

        extra = f" Selected customisation: {modal_note}." if modal_note else ""
        return True, f"Added '{clicked_title}' in {plat.title()}.{extra} {cart_note}".strip()
