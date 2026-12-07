"""Tests for Phase 5 Multi-Step Compound Automation, Confirmations, Dry-Run, and Recovery."""

from __future__ import annotations

from pathlib import Path

from dex.app.lifecycle import DexLifecycle
from dex.automation.models import TaskStatus


def test_compound_notepad_confirmation_approve_and_decline(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        # Without callback, pauses at first sensitive step (type_text)
        reply1, rec1 = lc.submit_text_command("Open Notepad, type Meeting Summary and save it as Meeting Notes")
        assert rec1.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "Meeting Summary" in reply1

        # Approve typing -> pauses at second sensitive step (save as)
        res2 = lc.resolve_pending_confirmation(True)
        assert res2 is not None
        reply2, rec2 = res2
        assert rec2.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "Meeting Notes" in reply2

        # Approve saving -> completes
        focused_calls: list[str] = []
        orig_focus = lc.apps.focus_app

        def spy_focus(app_name: str) -> bool:
            focused_calls.append(app_name)
            return orig_focus(app_name)

        lc.apps.focus_app = spy_focus  # type: ignore[method-assign]
        res3 = lc.resolve_pending_confirmation(True)
        assert res3 is not None
        reply3, rec3 = res3
        assert rec3.status == TaskStatus.COMPLETED.value
        assert "Meeting Notes" in reply3
        assert "notepad" in focused_calls
        assert any(a.get("text") == "Meeting Summary" for a in lc.keyboard.action_log)

        # Decline test
        _, rec_dec = lc.submit_text_command("Open Notepad, type Secret Draft")
        assert rec_dec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        res_no = lc.resolve_pending_confirmation(False)
        assert res_no is not None
        assert res_no[1].status == TaskStatus.CANCELLED.value
    finally:
        lc.shutdown()


def test_calculator_dry_run_recovery_and_stop(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        reply, rec = lc.submit_text_command("Open Calculator and calculate 450 multiplied by 28")
        assert rec.status == TaskStatus.COMPLETED.value
        assert "12600" in reply

        # Dry-run mode previews steps without side effects
        lc.config.general.dry_run_mode = True
        before_actions = len(lc.keyboard.action_log)
        dry_reply, dry_rec = lc.submit_text_command("Open Notepad, type Test Line")
        assert dry_rec.dry_run is True
        assert "[Dry-Run Mode]" in dry_reply
        assert len(lc.keyboard.action_log) == before_actions
        lc.config.general.dry_run_mode = False

        # Recovery preserves completed steps and does not repeat open_app
        intent_res, _ = lc.router.route("Open Chrome, click Missing Button")
        plan = lc.planner.create_plan(intent_res)
        plan.steps[2].confirmed = True
        lc.accessibility.set_mock_elements([])
        failed_plan = lc.executor.execute(plan)
        assert failed_plan.status == TaskStatus.FAILED
        assert failed_plan.steps[0].status == "completed"
        launches_before_retry = len(lc.apps.launched_history)

        from dex.computer.accessibility import UIElement

        lc.accessibility.set_mock_elements([UIElement(name="Missing Button", role="Button", x=10, y=10, width=50, height=20)])
        resumed = lc.executor.retry_failed_plan(failed_plan)
        assert resumed.status == TaskStatus.COMPLETED
        assert len(lc.apps.launched_history) == launches_before_retry  # did NOT re-run open_app!
    finally:
        lc.shutdown()


def test_language_switch_volume_screenshot_youtube_play_and_paneer_order(tmp_path: Path) -> None:
    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        # Language switching updates both general and voice recognition language
        reply_kn, rec_kn = lc.submit_text_command("Can you switch to Kannada?")
        assert rec_kn.status == TaskStatus.COMPLETED.value
        assert lc.config.general.language == "kn"
        assert lc.config.voice.recognition_language == "kn"
        assert "ಕನ್ನಡ" in reply_kn

        # Volume control
        reply_vol, rec_vol = lc.submit_text_command("Reduce my volume to the lowest level.")
        assert rec_vol.status == TaskStatus.COMPLETED.value
        assert "5%" in reply_vol

        # Screenshot save
        shot_intent, _ = lc.router.route("Can you take a screenshot?")
        shot_intent.actions[0].args["output_dir"] = str(tmp_path / "shots")
        shot_plan = lc.planner.create_plan(shot_intent)
        shot_exec = lc.executor.execute(shot_plan)
        assert shot_exec.status == TaskStatus.COMPLETED
        assert list((tmp_path / "shots").glob("dex_screenshot_*.png"))

        # YouTube play
        reply_yt, rec_yt = lc.submit_text_command("hey dex play Chikni Chameli")
        assert rec_yt.status == TaskStatus.COMPLETED.value
        assert "Chikni Chameli" in reply_yt

        # Order without platform asks which platform first; replying "Swiggy Instamart" remembers the item and proceeds
        ask_ord, ask_rec = lc.submit_text_command("Can you order 100 grams of paneer?")
        assert ask_rec.status == TaskStatus.PAUSED.value
        assert "platform" in ask_ord.lower()

        reply_ord, rec_ord = lc.submit_text_command("Swiggy Instamart")
        assert rec_ord.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "paneer" in reply_ord.lower()
        res_done = lc.resolve_pending_confirmation(True)
        assert res_done is not None and res_done[1].status == TaskStatus.COMPLETED.value

        # Regression: stale executor stop flag never blocks a new command
        lc.executor.request_stop()
        reply_after_stop, rec_after_stop = lc.submit_text_command("Switch to Hindi")
        assert rec_after_stop.status == TaskStatus.COMPLETED.value
        assert lc.config.general.language == "hi"
        assert "हिंदी" in reply_after_stop
    finally:
        lc.shutdown()


def test_calculator_real_keystroke_typing_when_live(tmp_path: Path) -> None:
    from dex.automation.task_executor import normalize_math_text

    assert normalize_math_text("50 + 50") == "50 + 50"
    assert normalize_math_text("200 by 20") == "200 * 20"

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        typed: list[tuple[str, str]] = []
        focused: list[str] = []

        lc.keyboard.simulate = False
        lc.apps.focus_app = lambda name: focused.append(name) or True  # type: ignore[method-assign]
        lc.keyboard.type_text = lambda txt: typed.append(("type", txt))  # type: ignore[method-assign]
        lc.keyboard.press_key = lambda key: typed.append(("key", key))  # type: ignore[method-assign]

        reply, rec = lc.submit_text_command("Open Calculator and calculate 50 + 50")
        assert rec.status == TaskStatus.COMPLETED.value
        assert "100" in reply
        assert "calculator" in focused
        assert ("key", "escape") in typed
        assert ("key", "5") in typed and ("key", "add") in typed
        assert ("key", "enter") in typed
    finally:
        lc.shutdown()


def test_media_keyboard_cursor_shopping_and_concise_tts(tmp_path: Path) -> None:
    from dex.computer.accessibility import UIElement
    from dex.computer.system_controls import resolve_screenshots_dir
    from dex.voice.speech_output import format_response_for_length

    assert resolve_screenshots_dir().name == "Screenshots"

    long_screen_desc = (
        "You are viewing the DEX Desktop Assistant alongside VS Code. "
        "The left panel shows open files and search tools. "
        "The center pane contains Python modules for voice transcription, calculator input, and browser automation. "
        "A floating overlay at the top indicates DEX is ready for voice commands."
    )
    assert format_response_for_length(long_screen_desc, "concise") == long_screen_desc

    lc = DexLifecycle(data_dir=tmp_path, platform_override="win32", use_keyring=False, simulate_os_actions=True)
    lc.startup()
    try:
        # Media controls (never close tabs on stop/pause music)
        p_reply, p_rec = lc.submit_text_command("Can you pause the song?")
        assert p_rec.status == TaskStatus.COMPLETED.value
        assert "play/pause" in p_reply.lower()
        assert lc.keyboard.action_log[-1] == {"action": "press_key", "key": "media_play_pause"}

        s_reply, s_rec = lc.submit_text_command("Stop the music.")
        assert s_rec.status == TaskStatus.COMPLETED.value
        assert "close_tab" not in str(lc.keyboard.action_log[-1])

        # Scroll & Keyboard shortcuts & Tab controls
        assert lc.submit_text_command("scroll down")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("scroll up")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("new tab")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("undo")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("redo")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("save all")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("copy")[1].status == TaskStatus.COMPLETED.value
        assert lc.submit_text_command("paste")[1].status == TaskStatus.COMPLETED.value

        # Screen intelligence: find target & move cursor to target
        lc.accessibility.set_mock_elements([UIElement(name="Search Bar", role="Edit", x=100, y=50, width=200, height=30)])
        loc_reply, loc_rec = lc.submit_text_command("Find the search bar")
        assert loc_rec.status == TaskStatus.COMPLETED.value
        assert "(200, 65)" in loc_reply

        cur_reply, cur_rec = lc.submit_text_command("Move cursor to the search bar")
        assert cur_rec.status == TaskStatus.COMPLETED.value
        assert "Moved cursor to 'Search Bar'" in cur_reply
        assert lc.mouse.action_log[-1] == {"action": "move", "x": 200, "y": 65}

        # Specific item follow-up into cart
        cart_reply, cart_rec = lc.submit_text_command("Can you put the Milky Mist paneer for delivery into my cart?")
        assert cart_rec.status == TaskStatus.WAITING_FOR_CONFIRMATION.value
        assert "milky mist paneer" in cart_reply.lower()

        # Kanglish small talk should never open YouTube
        lc.submit_text_command("Switch to Kannada")
        kn_reply, kn_rec = lc.submit_text_command("Nange ondu joke helu")
        assert kn_rec.status == TaskStatus.COMPLETED.value
        assert "youtube.com" not in kn_reply.lower()
    finally:
        lc.shutdown()
