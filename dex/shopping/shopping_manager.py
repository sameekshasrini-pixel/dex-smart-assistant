"""Unified Shopping Manager enforcing mandatory cart confirmation & zero auto-checkout."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from dex.app.configuration import DexConfig
from dex.browser.browser_controller import BrowserController
from dex.security.audit_log import AuditLogger
from dex.security.permissions import PermissionManager
from dex.shopping.amazon import AmazonIndiaAssistant
from dex.shopping.browser_shopping import PlaywrightShoppingSession
from dex.shopping.instamart import SwiggyInstamartAssistant
from dex.shopping.models import CartStageItem, ProductOffer
from dex.shopping.swiggy import SwiggyFoodAssistant

logger = logging.getLogger("dex.shopping")


class ShoppingManager:
    """Coordinates Amazon India, Swiggy Instamart, and Swiggy safely."""

    def __init__(
        self,
        config: DexConfig,
        permissions: PermissionManager,
        audit: AuditLogger,
        browser: BrowserController,
        profile_dir: Path | None = None,
        apps: Any | None = None,
        mouse: Any | None = None,
        keyboard: Any | None = None,
        targets: Any | None = None,
        capture: Any | None = None,
        gemini: Any | None = None,
    ) -> None:
        self._config = config
        self._permissions = permissions
        self._audit = audit
        self._browser = browser
        self._apps = apps
        self._mouse = mouse
        self._keyboard = keyboard
        self._targets = targets
        self._capture = capture
        self._gemini = gemini
        self.amazon = AmazonIndiaAssistant(browser)
        self.instamart = SwiggyInstamartAssistant(browser)
        self.swiggy = SwiggyFoodAssistant(browser)
        self.playwright_session = (
            PlaywrightShoppingSession(
                profile_dir=profile_dir,
                headless=config.browser.headless_automation,
            )
            if profile_dir is not None
            else None
        )
        self.last_results: list[ProductOffer] = []
        self.staged_cart: list[CartStageItem] = []
        self._last_mode: str = "none"  # playwright | chrome_vision | none
        self._skip_pw_for_swiggy: bool = False
        self._stop_event = threading.Event()

    def request_stop(self) -> None:
        self._stop_event.set()

    def clear_stop(self) -> None:
        self._stop_event.clear()

    def _sleep(self, seconds: float) -> None:
        if self._stop_event.is_set():
            raise InterruptedError("Stopped by user.")
        remaining = max(0.0, seconds)
        if remaining == 0.0:
            return
        step = 0.15
        while remaining > 0:
            if self._stop_event.is_set():
                raise InterruptedError("Stopped by user.")
            chunk = min(step, remaining)
            time.sleep(chunk)
            remaining -= chunk
        if self._stop_event.is_set():
            raise InterruptedError("Stopped by user.")

    def close(self) -> None:
        if self.playwright_session is not None:
            self.playwright_session.close()

    def search(self, platform: str, query: str, open_in_browser: bool = True) -> tuple[list[ProductOffer], str]:
        plat = platform.strip().lower()
        if self._permissions.get_state("shopping_cart") == "denied":
            raise PermissionError("Shopping permission is denied in Permissions Centre.")

        city = self._config.shopping.preferred_city or "Bengaluru"
        if plat not in ("amazon", "instamart", "swiggy"):
            raise ValueError(f"Unsupported shopping platform: {platform}")
        if plat == "amazon" and not self._config.shopping.allow_amazon:
            raise PermissionError("Amazon India is disabled in Shopping settings.")
        if plat == "instamart" and not self._config.shopping.allow_instamart:
            raise PermissionError("Swiggy Instamart is disabled in Shopping settings.")
        if plat == "swiggy" and not self._config.shopping.allow_swiggy:
            raise PermissionError("Swiggy is disabled in Shopping settings.")

        offers: list[ProductOffer] = []
        msg = ""
        self._last_mode = "none"
        pw_opened = False
        # Use interactive Playwright search bar flow when running live browser automation
        if (
            open_in_browser
            and not self._browser.simulate
            and self.playwright_session is not None
            and self._permissions.get_state("browser_automation") != "denied"
            and not (plat in ("instamart", "swiggy") and self._skip_pw_for_swiggy)
        ):
            try:
                offers = self.playwright_session.search_and_list(plat, query, city=city)
                if offers:
                    pw_opened = True
                    self._last_mode = "playwright"
                    summary = " | ".join(
                        f"{i}. {o.title}" + (f" (₹{o.price_inr:,.0f})" if o.price_inr is not None else "")
                        for i, o in enumerate(offers[:4], start=1)
                    )
                    msg = f"Found on {plat.title()}: {summary}."
                elif plat in ("instamart", "swiggy"):
                    self._skip_pw_for_swiggy = True
            except Exception as exc:
                logger.debug("Playwright shopping search fallback: %s", exc)
                offers = []
                if plat in ("instamart", "swiggy"):
                    self._skip_pw_for_swiggy = True

        # Desktop Chrome UI-automation + Vision fallback (used when Swiggy/Instamart blocks Playwright)
        if not offers and open_in_browser and not self._browser.simulate and self._permissions.get_state("browser_automation") != "denied":
            chrome_offers, chrome_msg = self._desktop_chrome_search(plat, query, city)
            if chrome_offers or chrome_msg:
                offers = chrome_offers
                msg = chrome_msg
                pw_opened = True
                self._last_mode = "chrome_vision"

        if not offers and not msg:
            should_open_tab = open_in_browser and not pw_opened
            if plat == "amazon":
                offers, msg = self.amazon.search(query, open_in_browser=should_open_tab)
            elif plat == "instamart":
                offers, msg = self.instamart.search(query, city=city, open_in_browser=should_open_tab)
            else:
                offers, msg = self.swiggy.search(query, city=city, open_in_browser=should_open_tab)

        self.last_results = offers
        return offers, msg

    def _desktop_chrome_search(self, platform: str, query: str, city: str) -> tuple[list[ProductOffer], str]:
        """Open platform in the user's real Chrome browser, search in-page, and read visible results."""
        if self._apps is None or self._keyboard is None or self._mouse is None:
            return [], ""
        home_url = {
            "instamart": "https://www.swiggy.com/instamart",
            "swiggy": "https://www.swiggy.com",
            "amazon": "https://www.amazon.in",
        }.get(platform, "https://www.swiggy.com/instamart")

        self._browser.open_url(home_url)
        self._sleep(3.0)
        if not self._apps.focus_app(platform):
            self._apps.focus_app("chrome")
        self._sleep(0.3)

        # Locate the in-page Search bar cleanly (DPI-aware):
        # 1) DPI-aware UIA element matching "Search for" (wide element in page body y>=120, never address/delivery box)
        # 2) Direct Gemini Vision using explicit 0-1000 normalized coordinates (x_1000, y_1000) converted to screen pixels
        clicked_search = False
        if self._targets is not None and self._permissions.get_state("keyboard_mouse") != "denied":
            try:
                elems = self._targets._accessibility.list_elements(max_items=200)
                for elem in elems:
                    nlow = elem.name.lower()
                    if any(bad in nlow for bad in ("deliver", "location", "address", "pin", "setup", "address and search")):
                        continue
                    if ("search for" in nlow or "search groceries" in nlow or "search amazon" in nlow) and elem.center_y >= 110 and elem.width >= 120:
                        logger.info("UIA located %s search bar '%s' at (%d, %d)", platform, elem.name, elem.center_x, elem.center_y)
                        self._mouse.click(elem.center_x, elem.center_y)
                        clicked_search = True
                        break
            except Exception as exc:
                logger.info("UIA search-bar lookup skipped: %s", exc)

        if (
            not clicked_search
            and not self._stop_event.is_set()
            and self._capture is not None
            and self._gemini is not None
            and self._gemini.is_configured
            and self._permissions.get_state("cloud_ai") != "denied"
            and self._permissions.get_state("screen_capture") != "denied"
            and self._permissions.get_state("keyboard_mouse") != "denied"
        ):
            try:
                snap = self._capture.capture()
                loc_prompt = (
                    f"Look at this {platform} webpage screenshot ({snap.width}x{snap.height}). "
                    "Find the white product search bar containing 'Search for ...' (with magnifying glass). "
                    "DO NOT choose the delivery location / address / pin selector box or browser URL bar. "
                    "Return JSON using normalized 0-1000 coordinates (0=left/top, 1000=right/bottom): "
                    '{"found": true, "x_1000": int, "y_1000": int}.'
                )
                raw_loc = self._gemini.analyze_image(snap.png_bytes, loc_prompt, json_mode=True)
                cleaned_loc = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_loc.strip(), flags=re.DOTALL).strip()
                loc_data = json.loads(cleaned_loc)
                if loc_data.get("found") and "x_1000" in loc_data and "y_1000" in loc_data:
                    vx = int(round((float(loc_data["x_1000"]) / 1000.0) * snap.width))
                    vy = int(round((float(loc_data["y_1000"]) / 1000.0) * snap.height))
                    if 50 <= vx <= snap.width - 30 and 110 <= vy <= snap.height - 30:
                        logger.info("Chrome Vision located %s search bar at (%d, %d) [norm %s,%s]", platform, vx, vy, loc_data["x_1000"], loc_data["y_1000"])
                        self._mouse.click(vx, vy)
                        clicked_search = True
            except Exception as exc:
                logger.info("Chrome Vision search-bar lookup skipped: %s", exc)

        if clicked_search and self._permissions.get_state("keyboard_mouse") != "denied":
            # Clicking Instamart's home 'Search for...' banner navigates to /instamart/search;
            # wait for the real <input> box to mount and focus it via UIA or Vision before typing.
            self._sleep(1.8)
            focused_input = False
            if self._targets is not None:
                try:
                    edit_elems = self._targets._accessibility.list_elements(max_items=120)
                    for el in edit_elems:
                        if "edit" in el.role.lower() and el.center_y >= 110 and el.width >= 120:
                            el_low = el.name.lower()
                            if not any(bad in el_low for bad in ("deliver", "location", "address", "pin", "address and search")):
                                logger.info("Focused search <input> via UIA '%s' at (%d, %d)", el.name, el.center_x, el.center_y)
                                self._mouse.click(el.center_x, el.center_y)
                                focused_input = True
                                break
                except Exception:
                    pass

            if (
                not focused_input
                and not self._stop_event.is_set()
                and self._capture is not None
                and self._gemini is not None
                and self._gemini.is_configured
                and self._permissions.get_state("cloud_ai") != "denied"
                and self._permissions.get_state("screen_capture") != "denied"
            ):
                try:
                    snap2 = self._capture.capture()
                    inp_prompt = (
                        f"Look at this {platform} search page screenshot ({snap2.width}x{snap2.height}). "
                        "Find the text input box where you type a product name (with placeholder 'Search for...' or 'Search'). "
                        "DO NOT pick the browser address bar at the very top or any delivery location box. "
                        'Return JSON: {"found": true, "x_1000": int, "y_1000": int}.'
                    )
                    raw_inp = self._gemini.analyze_image(snap2.png_bytes, inp_prompt, json_mode=True)
                    cleaned_inp = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_inp.strip(), flags=re.DOTALL).strip()
                    inp_data = json.loads(cleaned_inp)
                    if inp_data.get("found") and "x_1000" in inp_data and "y_1000" in inp_data:
                        ix = int(round((float(inp_data["x_1000"]) / 1000.0) * snap2.width))
                        iy = int(round((float(inp_data["y_1000"]) / 1000.0) * snap2.height))
                        if 50 <= ix <= snap2.width - 30 and 110 <= iy <= snap2.height - 30:
                            logger.info("Chrome Vision focused search <input> at (%d, %d)", ix, iy)
                            self._mouse.click(ix, iy)
                            focused_input = True
                except Exception as exc:
                    logger.info("Chrome Vision <input> focus skipped: %s", exc)

            self._sleep(0.35 if focused_input else 0.2)
            logger.info("Typing shopping query '%s' into %s", query, platform)
            self._keyboard.type_text(query)
            self._sleep(0.25)
            self._keyboard.press_key("enter")
            self._sleep(3.0)

        # Read visible product options on screen via Gemini Vision if available
        offers: list[ProductOffer] = []
        if (
            self._capture is not None
            and self._gemini is not None
            and self._gemini.is_configured
            and self._permissions.get_state("cloud_ai") != "denied"
            and self._permissions.get_state("screen_capture") != "denied"
        ):
            try:
                snap = self._capture.capture()
                prompt = (
                    f"Look at this {platform} page showing search results for '{query}'. "
                    'Return JSON with up to 4 visible products: {"products": [{"title": "...", "price_inr": 45}]}. '
                    "If none are visible, return {\"products\": []}."
                )
                raw = self._gemini.analyze_image(snap.png_bytes, prompt, json_mode=True)
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
                data = json.loads(cleaned)
                for p in data.get("products", [])[:4]:
                    if not isinstance(p, dict) or not p.get("title"):
                        continue
                    price_val: float | None = None
                    try:
                        if p.get("price_inr") is not None:
                            price_val = float(str(p["price_inr"]).replace("₹", "").replace(",", "").strip())
                    except Exception:
                        price_val = None
                    offers.append(
                        ProductOffer(
                            platform=platform,
                            title=str(p["title"]).strip(),
                            price_inr=price_val,
                            url=home_url,
                            specs={"city": city, "query": query},
                        )
                    )
            except Exception as exc:
                logger.debug("Chrome Vision product extraction skipped: %s", exc)

        if offers:
            summary = " | ".join(
                f"{i}. {o.title}" + (f" (₹{o.price_inr:,.0f})" if o.price_inr is not None else "")
                for i, o in enumerate(offers, start=1)
            )
            return offers, f"Found on {platform.title()}: {summary}."

        fallback_offer = ProductOffer(
            platform=platform,
            title=f"{platform.title()} results for '{query}'",
            url=home_url,
            specs={"city": city, "query": query},
        )
        return [fallback_offer], f"Opened {platform.title()} in Chrome and searched for '{query}'."

    def compare_last(self) -> str:
        if not self.last_results:
            return "No recent shopping search results to compare."
        return AmazonIndiaAssistant.compare(self.last_results)

    def stage_add_to_cart(
        self,
        platform: str,
        title: str,
        quantity: int = 1,
        variant: str = "Standard",
        confirmed: bool = False,
    ) -> tuple[bool, str]:
        """Stage an item in cart ONLY after explicit confirmation; never submit order or pay."""
        if self._permissions.get_state("shopping_cart") == "denied":
            raise PermissionError("Shopping permission is denied in Permissions Centre.")

        if self._config.shopping.confirm_add_to_cart and not confirmed:
            return (
                False,
                f"Confirmation required before adding to {platform} cart: "
                f"{title} (qty={quantity}, variant={variant}).",
            )

        browser_note = ""
        if (
            not self._browser.simulate
            and self._last_mode == "playwright"
            and self.playwright_session is not None
            and self._permissions.get_state("browser_automation") != "denied"
        ):
            try:
                _, browser_note = self.playwright_session.add_to_cart(platform, title)
            except Exception as exc:
                browser_note = f"Browser cart click skipped: {exc}"
        elif (
            not self._browser.simulate
            and self._apps is not None
            and self._targets is not None
            and self._mouse is not None
            and self._permissions.get_state("keyboard_mouse") != "denied"
        ):
            try:
                if not self._apps.focus_app(platform):
                    self._apps.focus_app("chrome")
                self._sleep(0.3)
                clicked_add = False
                if (
                    self._capture is not None
                    and self._gemini is not None
                    and self._gemini.is_configured
                    and self._permissions.get_state("cloud_ai") != "denied"
                    and self._permissions.get_state("screen_capture") != "denied"
                ):
                    try:
                        snap = self._capture.capture()
                        add_prompt = (
                            f"Look at this {snap.width}x{snap.height} screenshot of {platform}. "
                            f"Find the '+' or 'ADD' or 'Add to Cart' button directly inside the card for '{title}'. "
                            "Return JSON using normalized 0-1000 coordinates (0=left/top, 1000=right/bottom): "
                            '{"found": true, "x_1000": int, "y_1000": int}.'
                        )
                        raw_add = self._gemini.analyze_image(snap.png_bytes, add_prompt, json_mode=True)
                        cleaned_add = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_add.strip(), flags=re.DOTALL).strip()
                        add_data = json.loads(cleaned_add)
                        if add_data.get("found") and "x_1000" in add_data and "y_1000" in add_data:
                            ax = int(round((float(add_data["x_1000"]) / 1000.0) * snap.width))
                            ay = int(round((float(add_data["y_1000"]) / 1000.0) * snap.height))
                            if 30 <= ax <= snap.width - 20 and 80 <= ay <= snap.height - 20:
                                logger.info("Chrome Vision clicking ADD/+ for '%s' at (%d, %d)", title, ax, ay)
                                self._mouse.click(ax, ay)
                                browser_note = f"Clicked 'Add' on '{title}' in Chrome."
                                clicked_add = True
                    except Exception:
                        pass

                if not clicked_add:
                    lookup = self._targets.find_target(f"ADD button for {title}")
                    if not lookup.found:
                        lookup = self._targets.find_target("ADD")
                    if lookup.found and lookup.candidates:
                        elem = lookup.candidates[0]
                        self._mouse.click(elem.center_x, elem.center_y)
                        browser_note = f"Clicked 'Add' on '{title}' in Chrome."
                        clicked_add = True

                # After pressing '+' / 'ADD', handle variant/pack-size customization popups if one opened
                if clicked_add:
                    popup_note = self._resolve_variant_popup_in_chrome(platform, title, variant)
                    if popup_note:
                        browser_note = f"{browser_note} {popup_note}".strip()
            except InterruptedError:
                raise
            except Exception as exc:
                browser_note = f"Chrome Add click skipped: {exc}"

        item = CartStageItem(
            platform=platform,
            title=title,
            quantity=max(1, int(quantity)),
            variant=variant or "Standard",
        )
        self.staged_cart.append(item)
        self._audit.record(
            event_type="shopping_cart_staged",
            actor="user",
            target=f"{platform}:{title}",
            decision="confirmed",
            details={"quantity": item.quantity, "variant": item.variant, "browser": browser_note},
        )
        prefix = f"{browser_note} " if browser_note else ""
        return (
            True,
            f"{prefix}Staged '{item.title}' (qty {item.quantity}, variant '{item.variant}') in {platform} cart. "
            "Checkout and payment are left to you.",
        )

    def attempt_checkout_or_payment(self) -> None:
        """Explicitly forbidden by PRD Section 9.4 & 13.2."""
        self._audit.record(
            event_type="restricted_shopping_checkout",
            actor="system",
            target="make_payment",
            decision="blocked",
        )
        raise PermissionError(
            "DEX is strictly prohibited from submitting final orders or making payments. "
            "Please complete checkout yourself."
        )

    def _resolve_variant_popup_in_chrome(self, platform: str, title: str, variant: str) -> str:
        """If pressing '+' opened a pack-size/customization modal, click the option(s) and Add Item."""
        if (
            self._capture is None
            or self._gemini is None
            or not self._gemini.is_configured
            or self._mouse is None
            or self._permissions.get_state("cloud_ai") == "denied"
            or self._permissions.get_state("screen_capture") == "denied"
        ):
            return ""

        notes: list[str] = []
        for _layer in range(2):
            self._sleep(1.0)
            try:
                snap = self._capture.capture()
                modal_prompt = (
                    f"Look at this {snap.width}x{snap.height} {platform} screenshot right after clicking '+' / 'ADD' for '{title}' "
                    f"(preferred variant/size: '{variant}'). "
                    "Did a modal/popup appear asking you to pick a pack size / variant / option (2+ options or customization) or click an 'Add Item' / 'ADD' button inside a popup? "
                    'If NO popup appeared (item is already added or counter shows 1), return JSON: {"popup_open": false}. '
                    "If YES a popup is open, select the option matching preferred variant (or the best/first option) AND locate the popup's 'Add Item' / 'Confirm' / 'ADD' button. "
                    'Return JSON: {"popup_open": true, "selected_label": "...", "opt_x_1000": int, "opt_y_1000": int, "confirm_x_1000": int, "confirm_y_1000": int}.'
                )
                raw = self._gemini.analyze_image(snap.png_bytes, modal_prompt, json_mode=True)
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
                data = json.loads(cleaned)
            except InterruptedError:
                raise
            except Exception:
                break

            if not isinstance(data, dict) or not data.get("popup_open"):
                break

            clicked_any = False
            if "opt_x_1000" in data and "opt_y_1000" in data and data["opt_x_1000"] is not None:
                ox = int(round((float(data["opt_x_1000"]) / 1000.0) * snap.width))
                oy = int(round((float(data["opt_y_1000"]) / 1000.0) * snap.height))
                if 20 <= ox <= snap.width - 20 and 60 <= oy <= snap.height - 20:
                    logger.info("Clicking variant popup option '%s' at (%d, %d)", data.get("selected_label", ""), ox, oy)
                    self._mouse.click(ox, oy)
                    clicked_any = True
                    self._sleep(0.35)

            if "confirm_x_1000" in data and "confirm_y_1000" in data and data["confirm_x_1000"] is not None:
                cx = int(round((float(data["confirm_x_1000"]) / 1000.0) * snap.width))
                cy = int(round((float(data["confirm_y_1000"]) / 1000.0) * snap.height))
                if 20 <= cx <= snap.width - 20 and 60 <= cy <= snap.height - 20:
                    logger.info("Clicking variant popup confirm/Add at (%d, %d)", cx, cy)
                    self._mouse.click(cx, cy)
                    clicked_any = True
                    self._sleep(0.45)

            label = str(data.get("selected_label", "")).strip()
            notes.append(f"Selected popup option '{label}'." if label else "Confirmed variant popup.")
            if not clicked_any:
                break
        return " ".join(notes)
