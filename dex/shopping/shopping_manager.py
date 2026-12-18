"""Unified Shopping Manager enforcing mandatory cart confirmation & zero auto-checkout."""

from __future__ import annotations

import inspect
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
                add_fn = self.playwright_session.add_to_cart
                sig = inspect.signature(add_fn)
                kwargs: dict[str, Any] = {}
                if "quantity" in sig.parameters:
                    kwargs["quantity"] = max(1, int(quantity))
                if "variant" in sig.parameters:
                    kwargs["variant"] = variant
                add_ok, browser_note = add_fn(platform, title, **kwargs)
            except InterruptedError:
                raise
            except Exception as exc:
                add_ok = False
                browser_note = f"Browser cart click failed: {exc}"
            if not add_ok:
                self._audit.record(
                    event_type="shopping_cart_failed",
                    actor="system",
                    target=f"{platform}:{title}",
                    decision="failed",
                    details={"quantity": max(1, int(quantity)), "variant": variant, "reason": browser_note},
                )
                return False, browser_note or f"Failed to add '{title}' to {platform} cart."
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
                    except InterruptedError:
                        raise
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

                if not clicked_add:
                    return False, f"Could not find or click 'Add' for '{title}' in {platform}."

                # Wait for page response and handle Scenario 1 (customisation popup) vs Scenario 2 (direct add)
                popup_ok, popup_note = self._resolve_variant_popup_in_chrome(platform, title, variant)
                if popup_note:
                    browser_note = f"{browser_note} {popup_note}".strip()
                if not popup_ok:
                    self._audit.record(
                        event_type="shopping_cart_failed",
                        actor="system",
                        target=f"{platform}:{title}",
                        decision="failed",
                        details={"quantity": max(1, int(quantity)), "variant": variant, "reason": popup_note},
                    )
                    return False, browser_note

                # Verify that the requested item and quantity are actually in the cart
                cart_ok, cart_note = self._verify_cart_in_chrome(platform, title, max(1, int(quantity)))
                if cart_note:
                    browser_note = f"{browser_note} {cart_note}".strip()
                if not cart_ok:
                    self._audit.record(
                        event_type="shopping_cart_failed",
                        actor="system",
                        target=f"{platform}:{title}",
                        decision="failed",
                        details={"quantity": max(1, int(quantity)), "variant": variant, "reason": cart_note},
                    )
                    return False, browser_note
            except InterruptedError:
                raise
            except Exception as exc:
                return False, f"Chrome Add action failed: {exc}"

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

    @staticmethod
    def _norm_to_px(x_1000: Any, y_1000: Any, width: int, height: int) -> tuple[int, int] | None:
        if x_1000 is None or y_1000 is None:
            return None
        try:
            px = int(round((float(x_1000) / 1000.0) * width))
            py = int(round((float(y_1000) / 1000.0) * height))
        except (TypeError, ValueError):
            return None
        if 20 <= px <= width - 20 and 60 <= py <= height - 20:
            return px, py
        return None

    def _select_popup_option_in_chrome(
        self,
        platform: str,
        title: str,
        variant: str,
        snap: Any,
    ) -> tuple[bool, str]:
        """Fallback lookup to explicitly select a customisation option before clicking Confirm."""
        if self._targets is not None:
            try:
                elems = self._targets._accessibility.list_elements(max_items=120)
                pref = "" if variant.strip().lower() in ("", "standard") else variant.strip().lower()
                # Prefer option '+' / 'ADD' buttons inside the customisation pop-up (excluding bottom Confirm/Add Item CTA)
                plus_opts = [
                    e
                    for e in elems
                    if e.center_y >= 100
                    and e.name.strip().lower() in ("+", "add", "+ add", "add +")
                    and "button" in e.role.lower()
                ]
                radio_opts = [
                    e
                    for e in elems
                    if any(r in e.role.lower() for r in ("radio", "checkbox", "option"))
                    and e.center_y >= 100
                ]
                candidates = radio_opts or plus_opts
                if candidates:
                    chosen = next((e for e in candidates if pref and pref in e.name.lower()), candidates[0])
                    logger.info("UIA selecting customisation option '%s' at (%d, %d)", chosen.name, chosen.center_x, chosen.center_y)
                    self._mouse.click(chosen.center_x, chosen.center_y)
                    self._sleep(0.35)
                    return True, chosen.name
            except InterruptedError:
                raise
            except Exception:
                pass

        if self._gemini is None or not self._gemini.is_configured:
            return False, ""

        opt_prompt = (
            f"Look at this {snap.width}x{snap.height} {platform} screenshot with an open customisation popup for '{title}'. "
            f"Find the '+' / 'ADD' button (or radio/checkbox) next to the option matching '{variant}' (or the FIRST available option if none matches). "
            "Do NOT return the Confirm / Add Item / Done button coordinates at the bottom of the popup. "
            'Return JSON: {"found": true, "selected_label": "...", "opt_x_1000": int, "opt_y_1000": int}.'
        )
        try:
            raw = self._gemini.analyze_image(snap.png_bytes, opt_prompt, json_mode=True)
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
            odata = json.loads(cleaned)
        except InterruptedError:
            raise
        except Exception:
            return False, ""

        if not isinstance(odata, dict) or not odata.get("found"):
            return False, ""
        coords = self._norm_to_px(odata.get("opt_x_1000"), odata.get("opt_y_1000"), snap.width, snap.height)
        if coords is None:
            return False, ""
        label = str(odata.get("selected_label", "")).strip()
        logger.info("Chrome Vision selecting popup option '%s' at (%d, %d)", label, coords[0], coords[1])
        self._mouse.click(coords[0], coords[1])
        self._sleep(0.4)
        return True, label

    def _resolve_variant_popup_in_chrome(self, platform: str, title: str, variant: str) -> tuple[bool, str]:
        """Detect Scenario 1 (customisation popup) vs Scenario 2 (direct add); select option BEFORE Confirm."""
        if (
            self._capture is None
            or self._gemini is None
            or not self._gemini.is_configured
            or self._mouse is None
            or self._permissions.get_state("cloud_ai") == "denied"
            or self._permissions.get_state("screen_capture") == "denied"
        ):
            return True, ""

        notes: list[str] = []
        # Wait briefly for page to respond after clicking '+'
        self._sleep(0.6)

        for _layer in range(3):
            try:
                snap = self._capture.capture()
                modal_prompt = (
                    f"Look at this {snap.width}x{snap.height} {platform} screenshot right after clicking '+' / 'ADD' for '{title}' "
                    f"(preferred variant/size: '{variant}'). "
                    "Did a modal/popup appear asking you to pick a pack size / variant / customisation option (2+ options or customization) or click an 'Add Item' / 'ADD' button inside a popup? "
                    'If NO popup appeared (item is already added or counter shows 1 without a popup), return JSON: {"popup_open": false}. '
                    "If YES a popup is open: Swiggy customisation popups typically have a '+' / 'ADD' button (or radio/checkbox) next to each option AND a separate 'Confirm' / 'Add Item' button. "
                    "Locate the '+' / option button next to the preferred variant (or the FIRST available option) in opt_x_1000/opt_y_1000, AND locate the separate 'Confirm' / 'Add Item' button in confirm_x_1000/confirm_y_1000 (these must NOT be the same button). "
                    'Return JSON: {"popup_open": true, "has_options": true, "option_already_selected": false, "selected_label": "...", "opt_x_1000": int, "opt_y_1000": int, "confirm_x_1000": int, "confirm_y_1000": int}.'
                )
                raw = self._gemini.analyze_image(snap.png_bytes, modal_prompt, json_mode=True)
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
                data = json.loads(cleaned)
            except InterruptedError:
                raise
            except Exception:
                return True, " ".join(notes)

            if not isinstance(data, dict) or not data.get("popup_open"):
                # Scenario 2 on layer 0 (no popup), or popup closed cleanly after Confirm
                return True, " ".join(notes)

            # Scenario 1: A customisation modal/popup IS open.
            has_options = bool(data.get("has_options", True))
            already_selected = bool(data.get("option_already_selected", False))
            label = str(data.get("selected_label", "")).strip()
            opt_coords = self._norm_to_px(data.get("opt_x_1000"), data.get("opt_y_1000"), snap.width, snap.height)
            confirm_coords = self._norm_to_px(data.get("confirm_x_1000"), data.get("confirm_y_1000"), snap.width, snap.height)
            if (
                has_options
                and opt_coords is not None
                and confirm_coords is not None
                and abs(opt_coords[0] - confirm_coords[0]) <= 12
                and abs(opt_coords[1] - confirm_coords[1]) <= 12
            ):
                # Reject degenerate coordinates where option == Confirm button
                opt_coords = None

            option_selected = False
            if opt_coords is not None:
                logger.info("Clicking variant popup option '%s' at (%d, %d)", label, opt_coords[0], opt_coords[1])
                self._mouse.click(opt_coords[0], opt_coords[1])
                option_selected = True
                self._sleep(0.4)
            elif has_options and not already_selected:
                # Never skip directly to Confirm when options are required but opt coords were missing
                opt_ok, fallback_label = self._select_popup_option_in_chrome(platform, title, variant, snap)
                if not opt_ok:
                    return False, f"Customisation popup opened for '{title}', but no valid option could be selected."
                option_selected = True
                if fallback_label:
                    label = fallback_label
            elif already_selected or not has_options:
                option_selected = True

            if not option_selected:
                return False, f"Customisation popup opened for '{title}', but option selection did not complete."

            # Locate Confirm button (re-query if missing after option selection)
            if confirm_coords is None:
                try:
                    snap_after = self._capture.capture()
                    c_prompt = (
                        f"Look at this {snap_after.width}x{snap_after.height} {platform} screenshot after selecting customisation option '{label}'. "
                        "Locate the popup's 'Add Item' / 'Confirm' / 'Continue' / 'ADD' button. "
                        'Return JSON: {"found": true, "confirm_x_1000": int, "confirm_y_1000": int}.'
                    )
                    raw_c = self._gemini.analyze_image(snap_after.png_bytes, c_prompt, json_mode=True)
                    cleaned_c = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_c.strip(), flags=re.DOTALL).strip()
                    cdata = json.loads(cleaned_c)
                    if isinstance(cdata, dict) and cdata.get("found"):
                        confirm_coords = self._norm_to_px(
                            cdata.get("confirm_x_1000"),
                            cdata.get("confirm_y_1000"),
                            snap_after.width,
                            snap_after.height,
                        )
                except InterruptedError:
                    raise
                except Exception:
                    confirm_coords = None

            if confirm_coords is None:
                return False, f"Selected customisation option '{label or title}', but Confirm button was not found."

            logger.info("Clicking variant popup confirm/Add at (%d, %d)", confirm_coords[0], confirm_coords[1])
            self._mouse.click(confirm_coords[0], confirm_coords[1])
            notes.append(f"Selected popup option '{label}'." if label else "Confirmed variant popup.")
            # Wait for confirmation action to process before checking whether popup closed or next step opened
            self._sleep(0.6)

        return False, f"Customisation popup for '{title}' did not close after confirmation."

    def _verify_cart_in_chrome(self, platform: str, title: str, quantity: int) -> tuple[bool, str]:
        """Verify that the requested item and quantity are actually present in the Chrome Swiggy cart."""
        if (
            self._capture is None
            or self._gemini is None
            or not self._gemini.is_configured
            or self._mouse is None
            or self._permissions.get_state("cloud_ai") == "denied"
            or self._permissions.get_state("screen_capture") == "denied"
        ):
            return True, ""

        for attempt in range(2):
            try:
                snap = self._capture.capture()
                cart_prompt = (
                    f"Look at this {snap.width}x{snap.height} {platform} screenshot to verify the cart for '{title}' (expected quantity: {quantity}). "
                    f"If cart items are visible on screen (in a cart drawer, cart bar, or cart page), check whether '{title}' is in the cart and read its quantity. "
                    "If the cart items are NOT yet visible and there is a 'View Cart' / cart icon button, return cart_open_x_1000 and cart_open_y_1000 so DEX can open the cart. "
                    'Return JSON: {"cart_visible": bool, "in_cart": bool, "matched_item": "...", "quantity": int, "cart_open_x_1000": int|null, "cart_open_y_1000": int|null}.'
                )
                raw = self._gemini.analyze_image(snap.png_bytes, cart_prompt, json_mode=True)
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()
                data = json.loads(cleaned)
            except InterruptedError:
                raise
            except Exception:
                return True, ""

            if not isinstance(data, dict) or not any(k in data for k in ("in_cart", "cart_visible", "verified")):
                return True, ""

            if data.get("cart_visible") is False and attempt == 0:
                open_coords = self._norm_to_px(
                    data.get("cart_open_x_1000"),
                    data.get("cart_open_y_1000"),
                    snap.width,
                    snap.height,
                )
                if open_coords is not None:
                    logger.info("Opening %s cart at (%d, %d) to verify item", platform, open_coords[0], open_coords[1])
                    self._mouse.click(open_coords[0], open_coords[1])
                    self._sleep(1.0)
                    continue

            if data.get("in_cart") is False or data.get("verified") is False:
                return False, f"Cart verification failed: '{title}' was not found in {platform} cart."

            raw_qty = data.get("quantity")
            if raw_qty is not None:
                try:
                    actual_qty = int(raw_qty)
                except (TypeError, ValueError):
                    actual_qty = 0
                if actual_qty < quantity:
                    return (
                        False,
                        f"Cart verification failed: '{title}' quantity in {platform} cart is {actual_qty}, expected {quantity}.",
                    )

            matched = str(data.get("matched_item") or title).strip()
            qty_out = int(raw_qty) if isinstance(raw_qty, (int, float)) and int(raw_qty) > 0 else quantity
            return True, f"Verified '{matched}' (qty {qty_out}) in {platform} cart."

        return False, f"Could not verify '{title}' in {platform} cart."
