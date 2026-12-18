"""Tests for Swiggy/Instamart add-to-cart Scenario 1 (customisation), Scenario 2 (direct add), and cart verification."""

from __future__ import annotations

from pathlib import Path

from dex.app.lifecycle import DexLifecycle
from dex.computer.accessibility import UIElement
from dex.computer.screen_capture import ScreenSnapshot


class _FakePlaywrightSwiggyPage:
    """Minimal stateful Playwright Page double modelling Swiggy add-to-cart DOM flows."""

    def __init__(
        self,
        *,
        has_customization: bool,
        option_kind: str = "plus_button",
        add_actually_updates_cart: bool = True,
        item_title: str = "Fresh Carrots",
    ) -> None:
        self.has_customization = has_customization
        self.option_kind = option_kind  # "plus_button" | "radio"
        self.add_actually_updates_cart = add_actually_updates_cart
        self.item_title = item_title
        self.url = "https://www.swiggy.com/instamart/search?query=test"
        self.events: list[str] = []
        self.modal_open = False
        self.options = [
            {"idx": 0, "kind": option_kind, "label": "500 g", "checked": False, "disabled": False},
            {"idx": 1, "kind": option_kind, "label": "1 kg", "checked": False, "disabled": False},
        ]
        self.card_has_stepper = False
        self.card_qty = 0
        self.cart_items: list[dict[str, object]] = []
        self.on_cart_page = False

    def wait_for_timeout(self, _ms: int) -> None:
        return None

    def is_closed(self) -> bool:
        return False

    def locator(self, _sel: str) -> object:
        class _HiddenLoc:
            @property
            def first(self) -> _HiddenLoc:
                return self

            def is_visible(self, timeout: int = 0) -> bool:
                return False

        return _HiddenLoc()

    def goto(self, url: str, **_kw: object) -> None:
        self.url = url
        if "/cart" in url:
            self.on_cart_page = True
            self.events.append("open_cart")

    def evaluate(self, script: str, arg: object = None) -> object:
        # 1. Initial ADD / '+' click on product card
        if "data-dex-target-card='1'" in script and "bestBtn.click()" in script:
            self.events.append("click_add_main")
            if self.has_customization:
                self.modal_open = True
            elif self.add_actually_updates_cart:
                self.card_has_stepper = True
                self.card_qty = 1
                self.cart_items = [{"title": self.item_title, "qty": 1}]
            return self.item_title

        # 2. UI state inspection (modal vs stepper vs cart count)
        if "modal_open: modalOpen" in script:
            return {
                "modal_open": self.modal_open,
                "card_has_stepper": self.card_has_stepper,
                "card_qty": self.card_qty,
                "cart_count": sum(int(i["qty"]) for i in self.cart_items) if self.cart_items else None,
            }

        # 3. Inspect modal options
        if "return { open: true, options, signature }" in script:
            if not self.modal_open:
                return {"open": False}
            return {
                "open": True,
                "options": [dict(o) for o in self.options],
                "signature": "Customise " + "|".join(f"{o['label']}:{o['checked']}" for o in self.options),
            }

        # 4. Select an option inside modal (either second '+' click or radio click)
        if "targetKind === 'plus_button'" in script:
            payload = dict(arg)  # type: ignore[arg-type]
            idx = int(payload["idx"])
            for o in self.options:
                o["checked"] = (int(o["idx"]) == idx)
            if payload.get("kind") == "plus_button":
                self.events.append(f"click_option_plus:{self.options[idx]['label']}")
            else:
                self.events.append(f"select_option:{self.options[idx]['label']}")
            return True

        # 5. Verify option is checked / incremented
        if "payload.kind === 'plus_button'" in script:
            payload = dict(arg)  # type: ignore[arg-type]
            idx = int(payload["idx"])
            return bool(self.options[idx]["checked"])

        # 6. Click Confirm / Add Item inside modal
        if "return { status: 'clicked', label };" in script:
            if not self.modal_open:
                return {"status": "no_modal"}
            # Real Swiggy refuses confirmation if no option is selected
            if not any(o["checked"] for o in self.options):
                return {"status": "disabled"}
            self.events.append("click_confirm")
            self.modal_open = False
            if self.add_actually_updates_cart:
                self.card_has_stepper = True
                self.card_qty = 1
                self.cart_items = [{"title": self.item_title, "qty": 1}]
            return {"status": "clicked", "label": "Add Item"}

        # 7. Modal signature poll after Confirm
        if "return m ? (m.innerText || '').trim().slice(0, 240) : '';" in script:
            return "" if not self.modal_open else "Customise"

        # 8. Cart snapshot inspection
        if "return { is_cart_page: isCartPage, items, empty_cart: emptyCart };" in script:
            self.events.append("verify_cart")
            return {
                "is_cart_page": self.on_cart_page,
                "items": list(self.cart_items),
                "empty_cart": self.on_cart_page and not self.cart_items,
            }

        return None


def test_swiggy_playwright_scenario1_customization_selects_option_before_confirm_and_verifies_cart(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.browser.simulate = False
        assert lc.shopping.playwright_session is not None
        fake_page = _FakePlaywrightSwiggyPage(
            has_customization=True,
            option_kind="plus_button",
            add_actually_updates_cart=True,
            item_title="Fresh Carrots",
        )
        lc.shopping.playwright_session._ensure_page = lambda: fake_page  # type: ignore[method-assign]

        ok, msg = lc.shopping.playwright_session._add_to_cart_sync("instamart", "carrots", quantity=1, variant="Standard")
        assert ok is True
        assert "Verified 'Fresh Carrots' (qty 1)" in msg
        assert "click_add_main" in fake_page.events
        assert "click_option_plus:500 g" in fake_page.events
        assert "click_confirm" in fake_page.events
        assert (
            fake_page.events.index("click_add_main")
            < fake_page.events.index("click_option_plus:500 g")
            < fake_page.events.index("click_confirm")
        )
    finally:
        lc.shutdown()


def test_swiggy_playwright_scenario2_no_customization_skips_confirm_and_verifies_cart(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.browser.simulate = False
        assert lc.shopping.playwright_session is not None
        fake_page = _FakePlaywrightSwiggyPage(has_customization=False, add_actually_updates_cart=True, item_title="Milky Mist Paneer")
        lc.shopping.playwright_session._ensure_page = lambda: fake_page  # type: ignore[method-assign]

        ok, msg = lc.shopping.playwright_session._add_to_cart_sync("instamart", "paneer", quantity=1)
        assert ok is True
        assert "Verified 'Milky Mist Paneer' (qty 1)" in msg
        assert fake_page.events.count("click_add_main") == 1
        assert "click_confirm" not in fake_page.events
        assert not any(e.startswith("click_option_plus:") or e.startswith("select_option:") for e in fake_page.events)
    finally:
        lc.shutdown()


def test_swiggy_playwright_cart_verification_failure_does_not_reclick_add(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        lc.browser.simulate = False
        assert lc.shopping.playwright_session is not None
        fake_page = _FakePlaywrightSwiggyPage(has_customization=False, add_actually_updates_cart=False, item_title="Milky Mist Paneer")
        lc.shopping.playwright_session._ensure_page = lambda: fake_page  # type: ignore[method-assign]
        lc.shopping._last_mode = "playwright"

        ok, msg = lc.shopping.stage_add_to_cart("instamart", "paneer", quantity=1, confirmed=True)
        assert ok is False
        assert "cart" in msg.lower()
        assert fake_page.events.count("click_add_main") == 1
        assert len(lc.shopping.staged_cart) == 0
    finally:
        lc.shutdown()


def test_swiggy_chrome_vision_scenario1_never_clicks_confirm_without_option_and_verifies_cart(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod
    from dex.computer.screen_capture import ScreenSnapshot

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]
        lc.browser.simulate = False
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        lc.capture.capture = lambda: ScreenSnapshot(  # type: ignore[method-assign]
            width=1000, height=1000, png_bytes=b"png", active_window="Instamart", layout_signature="sig"
        )
        lc.accessibility.set_mock_elements([UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40)])
        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")

        state = {"modal_calls": 0, "cart_opened": False}

        def fake_vision(_img: bytes, prompt: str, **_kw: object) -> str:
            low = prompt.lower()
            if "find the '+' or 'add'" in low:
                return '{"found": true, "x_1000": 600, "y_1000": 500}'
            if "modal/popup" in low:
                state["modal_calls"] += 1
                if state["modal_calls"] == 1:
                    # Simulate Vision returning confirm coords WITHOUT option coords!
                    return '{"popup_open": true, "has_options": true, "option_already_selected": false, "confirm_x_1000": 500, "confirm_y_1000": 800}'
                return '{"popup_open": false}'
            if "open customisation popup" in low:
                # Fallback option selection pass returns first available option
                return '{"found": true, "selected_label": "500 g", "opt_x_1000": 300, "opt_y_1000": 420}'
            if "verify the cart" in low:
                if not state["cart_opened"]:
                    state["cart_opened"] = True
                    return '{"cart_visible": false, "cart_open_x_1000": 850, "cart_open_y_1000": 900}'
                return '{"cart_visible": true, "in_cart": true, "matched_item": "Carrots", "quantity": 1}'
            return "{}"

        lc.router.gemini.analyze_image = fake_vision  # type: ignore[method-assign]
        lc.shopping._last_mode = "chrome_vision"

        ok, msg = lc.shopping.stage_add_to_cart("instamart", "Carrots", quantity=1, variant="Standard", confirmed=True)
        assert ok is True
        assert "Verified 'Carrots' (qty 1)" in msg

        clicks = [(a["x"], a["y"]) for a in lc.mouse.action_log if a.get("action") == "click"]
        # Sequence: Add (600,500) -> Option (300,420) -> Confirm (500,800) -> Open Cart (850,900)
        assert clicks == [(600, 500), (300, 420), (500, 800), (850, 900)]
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()


def test_swiggy_chrome_vision_scenario2_direct_add_and_cart_failure(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod
    from dex.computer.screen_capture import ScreenSnapshot

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]
        lc.browser.simulate = False
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        lc.capture.capture = lambda: ScreenSnapshot(  # type: ignore[method-assign]
            width=1000, height=1000, png_bytes=b"png", active_window="Instamart", layout_signature="sig"
        )
        lc.accessibility.set_mock_elements([UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40)])
        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")

        cart_flag = {"in_cart": True}

        def fake_vision(_img: bytes, prompt: str, **_kw: object) -> str:
            low = prompt.lower()
            if "find the '+' or 'add'" in low:
                return '{"found": true, "x_1000": 600, "y_1000": 500}'
            if "modal/popup" in low:
                return '{"popup_open": false}'
            if "verify the cart" in low:
                if cart_flag["in_cart"]:
                    return '{"cart_visible": true, "in_cart": true, "matched_item": "Paneer", "quantity": 1}'
                return '{"cart_visible": true, "in_cart": false, "matched_item": "", "quantity": 0}'
            return "{}"

        lc.router.gemini.analyze_image = fake_vision  # type: ignore[method-assign]
        lc.shopping._last_mode = "chrome_vision"

        # Scenario 2 success: clicks Add once, skips Confirm, verifies item in cart
        ok, msg = lc.shopping.stage_add_to_cart("instamart", "Paneer", quantity=1, confirmed=True)
        assert ok is True
        assert "Verified 'Paneer' (qty 1)" in msg
        clicks = [(a["x"], a["y"]) for a in lc.mouse.action_log if a.get("action") == "click"]
        assert clicks == [(600, 500)]

        # Cart verification failure: reports failure and never clicks '+' a second time
        lc.mouse.action_log.clear()
        lc.shopping.staged_cart.clear()
        cart_flag["in_cart"] = False
        ok_fail, msg_fail = lc.shopping.stage_add_to_cart("instamart", "Paneer", quantity=1, confirmed=True)
        assert ok_fail is False
        assert "not found" in msg_fail.lower()
        assert len(lc.shopping.staged_cart) == 0
        clicks_fail = [(a["x"], a["y"]) for a in lc.mouse.action_log if a.get("action") == "click"]
        assert clicks_fail == [(600, 500)]
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()


def test_swiggy_chrome_vision_refuses_confirm_when_no_option_selectable(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]
        lc.browser.simulate = False
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        lc.capture.capture = lambda: ScreenSnapshot(  # type: ignore[method-assign]
            width=1000, height=1000, png_bytes=b"png", active_window="Instamart", layout_signature="sig"
        )
        lc.accessibility.set_mock_elements([UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40)])
        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")

        def fake_vision(_img: bytes, prompt: str, **_kw: object) -> str:
            low = prompt.lower()
            if "find the '+' or 'add'" in low:
                return '{"found": true, "x_1000": 600, "y_1000": 500}'
            if "modal/popup" in low:
                return '{"popup_open": true, "has_options": true, "option_already_selected": false, "confirm_x_1000": 500, "confirm_y_1000": 800}'
            if "open customisation popup" in low:
                return '{"found": false}'
            return "{}"

        lc.router.gemini.analyze_image = fake_vision  # type: ignore[method-assign]
        lc.shopping._last_mode = "chrome_vision"

        ok, msg = lc.shopping.stage_add_to_cart("instamart", "Carrots", quantity=1, confirmed=True)
        assert ok is False
        assert "no valid option" in msg.lower()
        assert len(lc.shopping.staged_cart) == 0
        clicks = [(a["x"], a["y"]) for a in lc.mouse.action_log if a.get("action") == "click"]
        # Only Add (600,500) clicked; Confirm (500,800) must NOT be clicked
        assert clicks == [(600, 500)]
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()


def test_swiggy_chrome_vision_rejects_confirm_coords_returned_as_option(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]
        lc.browser.simulate = False
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        lc.capture.capture = lambda: ScreenSnapshot(  # type: ignore[method-assign]
            width=1000, height=1000, png_bytes=b"png", active_window="Instamart", layout_signature="sig"
        )
        lc.accessibility.set_mock_elements([UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40)])
        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")

        modal_calls = {"n": 0}

        def fake_vision(_img: bytes, prompt: str, **_kw: object) -> str:
            low = prompt.lower()
            if "find the '+' or 'add'" in low:
                return '{"found": true, "x_1000": 600, "y_1000": 500}'
            if "modal/popup" in low:
                modal_calls["n"] += 1
                if modal_calls["n"] == 1:
                    # Degenerate Vision output: opt == confirm coords
                    return '{"popup_open": true, "has_options": true, "opt_x_1000": 500, "opt_y_1000": 800, "confirm_x_1000": 500, "confirm_y_1000": 800}'
                return '{"popup_open": false}'
            if "open customisation popup" in low:
                return '{"found": true, "selected_label": "500 g", "opt_x_1000": 780, "opt_y_1000": 420}'
            if "verify the cart" in low:
                return '{"cart_visible": true, "in_cart": true, "matched_item": "Carrots", "quantity": 1}'
            return "{}"

        lc.router.gemini.analyze_image = fake_vision  # type: ignore[method-assign]
        lc.shopping._last_mode = "chrome_vision"

        ok, msg = lc.shopping.stage_add_to_cart("instamart", "Carrots", quantity=1, confirmed=True)
        assert ok is True
        assert "Verified 'Carrots' (qty 1)" in msg
        clicks = [(a["x"], a["y"]) for a in lc.mouse.action_log if a.get("action") == "click"]
        # Main '+' (600,500) -> Option '+' (780,420) -> Confirm (500,800)
        assert clicks == [(600, 500), (780, 420), (500, 800)]
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()
