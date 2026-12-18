"""Tests for Phase 6 Productivity Suite and Phase 7 Checkout-Safe Shopping Assistant."""

from __future__ import annotations

from pathlib import Path

import pytest

from dex.app.lifecycle import DexLifecycle


def test_productivity_persistence_across_restart_and_safe_files(tmp_path: Path) -> None:
    lc1 = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc1.startup()
    lc1.submit_text_command("Take a note Buy sketchbooks and markers")
    lc1.submit_text_command("Set an alarm for 7 AM")
    lc1.submit_text_command("Remind me to submit the report tomorrow at 10 AM")
    lc1.shutdown()

    # Restart DEX on same data_dir and verify persistence
    lc2 = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc2.startup()
    try:
        latest = lc2.notes.get_latest()
        assert latest is not None and "sketchbooks" in latest.content
        assert len(lc2.alarms.list_alarms()) == 1
        rems = lc2.reminders.list_reminders()
        assert len(rems) == 1
        assert rems[0].message == "submit the report"

        # Non-matching cancel queries must return False without deleting unrelated items
        assert lc2.alarms.cancel_alarm(query="nonexistent") is False
        assert len(lc2.alarms.list_alarms()) == 1
        assert lc2.reminders.cancel_reminder(query="nonexistent") is False
        assert len(lc2.reminders.list_reminders()) == 1

        ok_cancel_rem = lc2.reminders.cancel_reminder(query="submit the report")
        assert ok_cancel_rem is True
        assert len(lc2.reminders.list_reminders()) == 0

        # Word-boundary 'at' stripping must preserve leading/trailing 'a' and 't' letters
        r_med = lc2.reminders.create_from_text("take medicine in 10 minutes")
        assert r_med.message == "take medicine"
        r_at = lc2.reminders.create_from_text("submit the report at 10 AM")
        assert r_at.message == "submit the report"

        # Safe file operations & organize downloads
        dl = tmp_path / "Downloads"
        dl.mkdir()
        (dl / "brief.pdf").write_text("pdf", encoding="utf-8")
        (dl / "render.png").write_bytes(b"png")
        counts = lc2.files.organize_downloads(dl)
        assert counts["Documents"] == 1
        assert counts["Images"] == 1
        assert (dl / "Documents" / "brief.pdf").exists()
    finally:
        lc2.shutdown()


def test_shopping_search_compare_cart_confirmation_and_no_payment(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="darwin", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        offers_amz, msg_amz = lc.shopping.search("amazon", "wireless mouse", open_in_browser=False)
        assert len(offers_amz) == 1
        assert "amazon.in/s?k=wireless+mouse" in offers_amz[0].url
        assert "Amazon India" in msg_amz

        offers_im, _ = lc.shopping.search("instamart", "milk", open_in_browser=False)
        assert "swiggy.com/instamart" in offers_im[0].url

        offers_sw, _ = lc.shopping.search("swiggy", "masala dosa", open_in_browser=False)
        assert "swiggy.com/search" in offers_sw[0].url

        comp = lc.shopping.compare_last()
        assert "masala dosa" in comp.lower()

        # Must ask before adding to cart
        ok_unconfirmed, prompt = lc.shopping.stage_add_to_cart("amazon", "Wireless Mouse", quantity=1, variant="Black", confirmed=False)
        assert ok_unconfirmed is False
        assert "Confirmation required" in prompt

        ok_confirmed, staged_msg = lc.shopping.stage_add_to_cart("amazon", "Wireless Mouse", quantity=1, variant="Black", confirmed=True)
        assert ok_confirmed is True
        assert len(lc.shopping.staged_cart) == 1
        assert "Checkout and payment are left to you" in staged_msg

        # Checkout / payment strictly prohibited
        with pytest.raises(PermissionError):
            lc.shopping.attempt_checkout_or_payment()
    finally:
        lc.shutdown()


def test_shopping_live_playwright_two_step_search_show_and_add_to_cart(tmp_path: Path) -> None:
    from dex.automation.task_planner import TaskStatus
    from dex.shopping.models import ProductOffer

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        # Simulate live browser automation path via mocked PlaywrightShoppingSession
        lc.browser.simulate = False
        assert lc.shopping.playwright_session is not None
        calls: list[tuple[str, object]] = []

        def fake_search(platform: str, query: str, city: str = "Bengaluru") -> list[ProductOffer]:
            calls.append(("search", (platform, query)))
            return [
                ProductOffer(
                    platform="Swiggy Instamart",
                    title="Amul Fresh Malai Paneer 100g",
                    price_inr=52.0,
                    rating="4.5",
                    url="https://www.swiggy.com/instamart/search?custom_back=true&query=paneer+100g",
                ),
                ProductOffer(
                    platform="Swiggy Instamart",
                    title="Milky Mist Paneer 100g",
                    price_inr=58.0,
                    rating="4.4",
                    url="https://www.swiggy.com/instamart/search?custom_back=true&query=paneer+100g",
                ),
            ]

        def fake_add(platform: str, title: str) -> tuple[bool, str]:
            calls.append(("add", (platform, title)))
            return True, "Clicked Add on 'Amul Fresh Malai Paneer 100g' (₹52) in Swiggy Instamart."

        lc.shopping.playwright_session.search_and_list = fake_search  # type: ignore[method-assign]
        lc.shopping.playwright_session.add_to_cart = fake_add  # type: ignore[method-assign]

        # Step 1: Order command runs shop_search (shows visible results), then pauses for Add-to-Cart confirmation
        reply, rec = lc.submit_text_command("Can you order 100 grams of paneer from Swiggy Instamart?")
        assert rec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "Amul Fresh Malai Paneer" in reply
        assert "₹52" in reply
        assert calls == [("search", ("instamart", "100 grams of paneer"))]

        # Step 2: Confirming clicks Add to Cart in the browser and never auto-checks out
        done = lc.resolve_pending_confirmation(True)
        assert done is not None
        final_reply, final_rec = done
        assert final_rec.status == TaskStatus.COMPLETED.value
        assert "Amul Fresh Malai Paneer" in final_reply
        assert "Checkout and payment are left to you" in final_reply
        assert len(calls) == 2 and calls[1][0] == "add"
    finally:
        lc.shutdown()


def test_instamart_chrome_vision_fallback_and_option_selection(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod
    from dex.automation.task_planner import TaskStatus
    from dex.computer.accessibility import UIElement

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]
        lc.browser.simulate = False
        lc.browser.open_url = lambda url: (lc.browser.history.append(f"open_url:{url}"), True, f"Opened {url}")[1:]  # type: ignore[method-assign]
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        assert lc.shopping.playwright_session is not None
        lc.shopping.playwright_session.search_and_list = lambda *a, **kw: []  # type: ignore[method-assign]

        lc.accessibility.set_mock_elements(
            [
                UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40),
                UIElement(name="ADD button for Ooty Carrot 500g", role="Button", x=620, y=420, width=60, height=30),
            ]
        )
        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")
        lc.router.gemini.generate_text = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("offline test"))  # type: ignore[method-assign]
        lc.router.gemini.analyze_image = (  # type: ignore[method-assign]
            lambda *_a, **_kw: '{"products": [{"title": "Fresh Carrot 500g", "price_inr": 32}, {"title": "Ooty Carrot 500g", "price_inr": 45}]}'
        )

        reply, rec = lc.submit_text_command("Can you order carrots from Swiggy Instamart?")
        assert rec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "Fresh Carrot 500g" in reply and "Ooty Carrot 500g" in reply
        assert any("carrots" in str(x) for x in lc.keyboard.action_log)

        # User picks option 2 ("Ooty Carrot 500g") and confirms
        pick_reply, pick_rec = lc.submit_text_command("select option 2")
        assert pick_rec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "Ooty Carrot 500g" in pick_reply

        done = lc.resolve_pending_confirmation(True)
        assert done is not None
        final_reply, final_rec = done
        assert final_rec.status == TaskStatus.COMPLETED.value
        assert "Ooty Carrot 500g" in final_reply
        assert any(a.get("action") == "click" and a.get("x") == 650 and a.get("y") == 435 for a in lc.mouse.action_log)
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()


def test_order_asks_platform_handles_variant_popup_and_interrupts_stop(tmp_path: Path) -> None:
    import dex.shopping.shopping_manager as sm_mod
    from dex.automation.task_planner import TaskStatus
    from dex.computer.accessibility import UIElement
    from dex.computer.screen_capture import ScreenSnapshot

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    orig_sleep = sm_mod.time.sleep
    try:
        sm_mod.time.sleep = lambda _s: None  # type: ignore[assignment]

        # 1. Unspecified platform ("order Samsung phone") asks which platform instead of assuming Instamart
        q_reply, q_rec = lc.submit_text_command("Can you order Samsung phone?")
        assert q_rec.status == TaskStatus.PAUSED.value
        assert "amazon india" in q_reply.lower() and "swiggy instamart" in q_reply.lower()

        # User replies "Amazon" -> searches Amazon for "Samsung phone"
        amz_reply, amz_rec = lc.submit_text_command("Amazon")
        assert amz_rec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "amazon" in amz_reply.lower() and "samsung phone" in amz_reply.lower()
        lc.resolve_pending_confirmation(False)

        # 2. Instamart '+' opens variant popup with 2 options -> DEX selects option and clicks Add Item
        lc.browser.simulate = False
        lc.browser.open_url = lambda url: (True, f"Opened {url}")  # type: ignore[method-assign]
        lc.apps.focus_app = lambda _app: True  # type: ignore[method-assign]
        lc.capture.capture = lambda: ScreenSnapshot(  # type: ignore[method-assign]
            width=1920, height=1080, png_bytes=b"png", active_window="Instamart", layout_signature="sig"
        )
        assert lc.shopping.playwright_session is not None
        lc.shopping.playwright_session.search_and_list = lambda *a, **kw: []  # type: ignore[method-assign]
        lc.accessibility.set_mock_elements([UIElement(name="Search for groceries", role="Edit", x=400, y=140, width=300, height=40)])

        calls = {"n": 0}

        def fake_vision(_img: bytes, prompt: str, **_kw: object) -> str:
            calls["n"] += 1
            if "visible products" in prompt:
                return '{"products": [{"title": "Carrots", "price_inr": 40}]}'
            if "find the '+' or 'add'" in prompt.lower():
                return '{"found": true, "x_1000": 600, "y_1000": 500}'
            if "modal/popup" in prompt.lower():
                if calls["n"] <= 4:
                    return (
                        '{"popup_open": true, "selected_label": "500g", '
                        '"opt_x_1000": 500, "opt_y_1000": 450, "confirm_x_1000": 500, "confirm_y_1000": 700}'
                    )
                return '{"popup_open": false}'
            return "{}"

        lc.secrets.set_secret("GEMINI_API_KEY", "test_key")
        lc.router.gemini.generate_text = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("offline test"))  # type: ignore[method-assign]
        lc.router.gemini.analyze_image = fake_vision  # type: ignore[method-assign]

        r1, rec1 = lc.submit_text_command("Can you order carrots from Swiggy Instamart?")
        assert rec1.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        res_done = lc.resolve_pending_confirmation(True)
        assert res_done is not None and res_done[1].status == TaskStatus.COMPLETED.value
        assert "500g" in res_done[0]

        # 3. Interruptible shopping stop halts mid-flight immediately
        def stop_during_sleep(_s: float) -> None:
            lc.executor.request_stop()

        sm_mod.time.sleep = stop_during_sleep  # type: ignore[assignment]
        stop_reply, stop_rec = lc.submit_text_command("Can you order carrots from Swiggy Instamart?")
        assert stop_rec.status == TaskStatus.CANCELLED.value
        assert "stopped" in stop_reply.lower()
    finally:
        sm_mod.time.sleep = orig_sleep
        lc.shutdown()
