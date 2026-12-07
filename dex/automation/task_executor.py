"""Sequential multi-step TaskExecutor with dry-run, confirmations, recovery, and emergency stop."""

from __future__ import annotations

import ast
import logging
import operator
import re
import threading
import time
from pathlib import Path
from typing import Callable

from dex.ai.intent_router import IntentRouter
from dex.app.configuration import DexConfig
from dex.automation.confirmations import ConfirmationCoordinator, ConfirmationRequest
from dex.automation.models import TaskPlan, TaskStatus, TaskStep
from dex.automation.recovery import TaskRecoveryManager
from dex.browser.browser_controller import BrowserController
from dex.computer.apps import AppManager
from dex.computer.keyboard import KeyboardController
from dex.computer.mouse import MouseController
from dex.computer.screen_vision import ScreenVisionAnalyzer
from dex.computer.system_controls import adjust_system_volume, save_desktop_screenshot
from dex.computer.target_detection import TargetDetector
from dex.productivity.alarms import AlarmsService
from dex.productivity.files import SafeFileManager
from dex.productivity.notes import NotesService
from dex.productivity.reminders import RemindersService
from dex.productivity.weather import DateTimeService, WeatherService
from dex.security.audit_log import AuditLogger
from dex.security.permissions import PermissionManager
from dex.shopping.shopping_manager import ShoppingManager
from dex.storage.database import DatabaseManager

logger = logging.getLogger("dex.automation.executor")

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def normalize_math_text(expression: str) -> str:
    """Convert spoken arithmetic into calculator-ready symbolic form."""
    normalized = expression.lower().strip()
    replacements = (
        (r"\bmultiplied\s+by\b|\btimes\b|\bx\b", "*"),
        (r"(?<=\d)\s+by\s+(?=\d)", "*"),
        (r"\bdivided\s+by\b|\bover\b", "/"),
        (r"\bplus\b", "+"),
        (r"\bminus\b", "-"),
        (r"\bmodulo\b|\bmod\b", "%"),
    )
    for pattern, sym in replacements:
        normalized = re.sub(pattern, f" {sym} ", normalized)
    return re.sub(r"[^0-9+\-*/().%\s]", "", normalized).strip()


def safe_eval_math(expression: str) -> float:
    """Safely evaluate spoken or symbolic arithmetic without arbitrary Python eval."""
    cleaned = normalize_math_text(expression)
    if not cleaned:
        raise ValueError(f"Could not parse math expression: '{expression}'")

    node = ast.parse(cleaned, mode="eval").body

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_OPS:
            return float(_SAFE_OPS[type(n.op)](_eval(n.left), _eval(n.right)))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SAFE_OPS:
            return float(_SAFE_OPS[type(n.op)](_eval(n.operand)))
        raise ValueError(f"Unsupported arithmetic node: {type(n).__name__}")

    return _eval(node)


class TaskExecutor:
    """Executes structured TaskPlans safely across all DEX subsystems."""

    def __init__(
        self,
        config: DexConfig,
        db: DatabaseManager,
        audit: AuditLogger,
        permissions: PermissionManager,
        confirmations: ConfirmationCoordinator,
        router: IntentRouter,
        apps: AppManager,
        mouse: MouseController,
        keyboard: KeyboardController,
        vision: ScreenVisionAnalyzer,
        targets: TargetDetector,
        browser: BrowserController,
        notes: NotesService,
        alarms: AlarmsService,
        reminders: RemindersService,
        weather: WeatherService,
        files: SafeFileManager,
        shopping: ShoppingManager,
        on_step_progress: Callable[[TaskPlan, TaskStep], None] | None = None,
    ) -> None:
        self._config = config
        self._db = db
        self._audit = audit
        self._permissions = permissions
        self._confirmations = confirmations
        self._router = router
        self._apps = apps
        self._mouse = mouse
        self._keyboard = keyboard
        self._vision = vision
        self._targets = targets
        self._browser = browser
        self._notes = notes
        self._alarms = alarms
        self._reminders = reminders
        self._weather = weather
        self._files = files
        self._shopping = shopping
        self._on_step_progress = on_step_progress

        self._stop_event = threading.Event()
        self.active_plan: TaskPlan | None = None
        self.pending_confirmation: ConfirmationRequest | None = None

    def request_stop(self) -> None:
        self._stop_event.set()
        self._shopping.request_stop()
        if self.active_plan is not None and self.active_plan.status in (
            TaskStatus.RUNNING,
            TaskStatus.WAITING_FOR_CONFIRMATION,
            TaskStatus.PAUSED,
        ):
            self.active_plan.status = TaskStatus.CANCELLED
            self.active_plan.result = "Cancelled by user stop command."
            self._persist(self.active_plan)
        self.pending_confirmation = None

    def clear_stop(self) -> None:
        self._stop_event.clear()
        self._shopping.clear_stop()

    def execute(self, plan: TaskPlan, start_index: int = 0) -> TaskPlan:
        """Execute a TaskPlan from `start_index`, respecting dry-run, confirmations, and stop."""
        self.active_plan = plan
        self.pending_confirmation = None

        if plan.dry_run:
            plan.status = TaskStatus.COMPLETED
            for step in plan.steps:
                step.status = "completed"
                step.result = f"[Dry-Run] Would execute {step.action.intent} ({step.action.description})"
            plan.current_step = len(plan.steps)
            plan.result = (
                f"[Dry-Run Mode] Planned {len(plan.steps)} step(s): "
                + "; ".join(s.action.description or s.action.intent for s in plan.steps)
            )
            self._persist(plan)
            return plan

        plan.status = TaskStatus.RUNNING
        self._persist(plan)

        outputs: list[str] = []
        for step in plan.steps:
            if step.step_index < start_index or step.status == "completed":
                if step.result:
                    outputs.append(step.result)
                continue

            if self._stop_event.is_set():
                plan.status = TaskStatus.CANCELLED
                plan.result = "Task stopped by user."
                self._persist(plan)
                return plan

            plan.current_step = step.step_index
            if step.requires_confirmation and not step.confirmed:
                if step.action.intent == "shop_add_to_cart":
                    opt_idx = int(step.action.args.get("option_index", 0) or 0)
                    if opt_idx >= 1 and len(self._shopping.last_results) >= opt_idx:
                        chosen = self._shopping.last_results[opt_idx - 1]
                        step.action.args["item"] = chosen.title
                        if chosen.platform:
                            step.action.args["platform"] = chosen.platform
                        step.confirmation_prompt = self._confirmations.build_prompt(step.action)
                req = ConfirmationRequest(
                    task_id=plan.task_id,
                    step_index=step.step_index,
                    intent=step.action.intent,
                    target=str(step.action.args.get("target") or step.action.args.get("filename") or step.action.intent),
                    prompt=step.confirmation_prompt or self._confirmations.build_prompt(step.action),
                )
                decision = self._confirmations.request_confirmation(req)
                if decision is None:
                    # Pause and wait for UI confirmation, keeping prior step findings visible
                    step.status = "waiting_confirmation"
                    plan.status = TaskStatus.WAITING_FOR_CONFIRMATION
                    prior = " ".join(outputs).strip()
                    plan.result = f"{prior} — {req.prompt}" if prior else req.prompt
                    self.pending_confirmation = req
                    self._persist(plan)
                    return plan
                if not decision:
                    step.status = "skipped"
                    step.error = "Denied by user."
                    self._audit.record(
                        event_type="confirmation_denied",
                        actor="user",
                        target=req.target,
                        decision="denied",
                        details={"intent": req.intent},
                    )
                    plan.status = TaskStatus.CANCELLED
                    plan.result = f"Cancelled at step {step.step_index + 1}: user declined '{req.prompt}'."
                    self._persist(plan)
                    return plan
                step.confirmed = True
                self._audit.record(
                    event_type="confirmation_approved",
                    actor="user",
                    target=req.target,
                    decision="confirmed",
                    details={"intent": req.intent},
                )

            step.status = "running"
            if self._on_step_progress:
                self._on_step_progress(plan, step)

            try:
                res_text = self._execute_step(step)
                step.status = "completed"
                step.result = res_text
                if res_text:
                    outputs.append(res_text)
            except InterruptedError:
                plan.status = TaskStatus.CANCELLED
                plan.result = "Task stopped by user."
                self._persist(plan)
                return plan
            except Exception as exc:
                logger.warning("Step %d (%s) failed: %s", step.step_index, step.action.intent, exc)
                TaskRecoveryManager.mark_step_failed(plan, step.step_index, str(exc))
                self._persist(plan)
                return plan

        plan.current_step = len(plan.steps)
        plan.status = TaskStatus.COMPLETED
        plan.result = " ".join(outputs).strip() or "Action completed."
        self._persist(plan)
        return plan

    def resolve_pending_confirmation(self, approved: bool) -> TaskPlan | None:
        """Resume or cancel a task paused in WAITING_FOR_CONFIRMATION."""
        plan = self.active_plan
        req = self.pending_confirmation
        if plan is None or req is None:
            return None
        self.pending_confirmation = None
        step = plan.steps[req.step_index]
        if not approved:
            step.status = "skipped"
            step.error = "Declined by user."
            self._audit.record(
                event_type="confirmation_denied",
                actor="user",
                target=req.target,
                decision="denied",
                details={"intent": req.intent},
            )
            plan.status = TaskStatus.CANCELLED
            plan.result = f"Cancelled: user declined '{req.prompt}'."
            self._persist(plan)
            return plan

        step.confirmed = True
        self._audit.record(
            event_type="confirmation_approved",
            actor="user",
            target=req.target,
            decision="confirmed",
            details={"intent": req.intent},
        )
        return self.execute(plan, start_index=req.step_index)

    def retry_failed_plan(self, plan: TaskPlan) -> TaskPlan:
        """Resume a failed task from the failed step without re-running completed steps."""
        resume_idx = TaskRecoveryManager.prepare_resume(plan)
        plan.retry_count += 1
        return self.execute(plan, start_index=resume_idx)

    def _execute_step(self, step: TaskStep) -> str:
        intent = step.action.intent
        args = step.action.args

        if intent == "stop":
            self.request_stop()
            return "Emergency stop activated."

        if intent == "open_app":
            app = str(args.get("app") or args.get("app_name") or args.get("application") or args.get("name") or "")
            ok, msg = self._apps.launch(app)
            if not ok:
                raise RuntimeError(msg)
            return msg

        if intent == "wait_app_ready":
            app = str(args.get("app") or args.get("app_name") or args.get("application") or args.get("name") or "")
            self._apps.wait_until_ready(app)
            return f"{app or 'Application'} is ready."

        if intent == "set_language":
            lang = str(args.get("language", "en")).strip().lower()
            if lang not in ("en", "hi", "kn", "auto"):
                lang = "en"
            self._config.general.language = "en" if lang == "auto" else lang
            self._config.voice.recognition_language = lang
            self._db.set_setting("dex_config_v1", self._config.to_dict())
            names = {
                "en": "Switched to English.",
                "hi": "हिंदी भाषा सक्रिय कर दी गई है। अब आप हिंदी में बात कर सकते हैं।",
                "kn": "ಕನ್ನಡ ಭಾಷೆಗೆ ಬದಲಾಯಿಸಲಾಗಿದೆ. ಈಗ ನೀವು ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡಬಹುದು.",
                "auto": "Switched language detection to Auto (English/Hindi/Kannada).",
            }
            return names.get(lang, f"Language switched to {lang}.")

        if intent == "system_volume":
            action = str(args.get("action", "down"))
            raw_lvl = args.get("level")
            level = int(raw_lvl) if raw_lvl is not None and str(raw_lvl).strip().isdigit() else None
            steps = int(args.get("steps", 5))
            return adjust_system_volume(
                self._apps._platform.os_name,
                action=action,
                level=level,
                steps=steps,
                simulate=self._keyboard.simulate,
            )

        if intent == "screenshot_take":
            if self._permissions.get_state("screen_capture") == "denied":
                raise PermissionError("Screen capture permission is denied in Permissions Centre.")
            fname = str(args.get("filename", ""))
            out_dir = Path(str(args["output_dir"])) if args.get("output_dir") else None
            saved = save_desktop_screenshot(self._targets._capture, filename=fname, output_dir=out_dir)
            return f"Screenshot saved to {saved}."

        if intent == "close_app":
            self._keyboard.hotkey("alt", "f4") if self._apps._platform.os_name == "windows" else self._keyboard.hotkey("primary", "q")
            return "Requested application close."

        if intent in ("screen_explain", "screen_read"):
            question = str(args.get("question", "What is on my screen?"))
            exp = self._vision.explain_screen(question)
            return exp.summary

        if intent == "media_control":
            action = str(args.get("action", "play_pause")).strip().lower()
            key_map = {
                "play_pause": "media_play_pause",
                "pause": "media_play_pause",
                "play": "media_play_pause",
                "resume": "media_play_pause",
                "stop": "media_stop",
                "next": "media_next",
                "previous": "media_prev",
                "prev": "media_prev",
            }
            media_key = key_map.get(action, "media_play_pause")
            self._keyboard.press_key(media_key)
            label_map = {
                "media_play_pause": "Toggled media play/pause.",
                "media_stop": "Stopped media playback.",
                "media_next": "Skipped to next track.",
                "media_prev": "Went to previous track.",
            }
            return label_map.get(media_key, "Controlled media playback.")

        if intent == "find_target":
            target = str(args.get("target", ""))
            lookup = self._targets.find_target(target)
            if not lookup.found:
                raise RuntimeError(lookup.message)
            return lookup.message

        if intent == "move_cursor_to_target":
            target = str(args.get("target", ""))
            lookup = self._targets.find_target(target)
            if not lookup.found:
                raise RuntimeError(lookup.message)
            elem = lookup.candidates[0]
            self._mouse.move(elem.center_x, elem.center_y)
            return f"Moved cursor to '{elem.name}' at ({elem.center_x}, {elem.center_y})."

        if intent in ("click_target", "double_click_target", "right_click_target"):
            target = str(args.get("target", ""))
            lookup = self._targets.find_target(target)
            if not lookup.found:
                raise RuntimeError(lookup.message)
            if lookup.ambiguous:
                names = ", ".join(c.name for c in lookup.candidates[:4])
                raise RuntimeError(f"Multiple targets match '{target}': {names}. Please specify.")
            elem = lookup.candidates[0]
            sig = None if self._mouse.simulate else lookup.layout_signature
            if intent == "double_click_target":
                self._mouse.double_click(elem.center_x, elem.center_y, expected_layout_signature=sig)
            elif intent == "right_click_target":
                self._mouse.right_click(elem.center_x, elem.center_y, expected_layout_signature=sig)
            else:
                self._mouse.click(elem.center_x, elem.center_y, expected_layout_signature=sig)
            return f"Clicked '{elem.name}'."

        if intent == "type_text":
            text = str(args.get("text", ""))
            target_app = str(args.get("target_app") or self._apps.get_focused_app() or "")
            if target_app:
                self._apps.focus_app(target_app)
                if not self._keyboard.simulate:
                    time.sleep(0.35)
            self._keyboard.type_text(text)
            return f"Typed '{text}'."

        if intent == "press_key":
            key = str(args.get("key", "")).strip()
            if not key:
                raise RuntimeError("No key specified to press.")
            self._keyboard.press_key(key)
            return f"Pressed {key}."

        if intent == "hotkey":
            keys = [str(k) for k in args.get("keys", []) if str(k).strip()]
            if not keys:
                raise RuntimeError("No hotkey specified.")
            if keys == ["redo"]:
                used = self._keyboard.redo()
            else:
                used = self._keyboard.hotkey(*keys)
            return f"Pressed {'+'.join(used)}."

        if intent == "scroll":
            direction = str(args.get("direction", "down"))
            self._mouse.scroll(5 if direction == "up" else -5)
            return f"Scrolled {direction}."

        if intent == "calculate_expression":
            expr = str(args.get("expression", ""))
            calc_keys = normalize_math_text(expr).replace(" ", "")
            val = safe_eval_math(expr)
            formatted = int(val) if val.is_integer() else round(val, 6)
            if calc_keys and not self._keyboard.simulate:
                if not self._apps.focus_app("calculator"):
                    self._apps.launch("calculator")
                    self._apps.wait_until_ready("calculator", timeout_sec=3.0)
                time.sleep(0.45)
                self._apps.focus_app("calculator")
                time.sleep(0.15)
                self._keyboard.press_key("escape")
                time.sleep(0.08)
                op_map = {"+": "add", "-": "subtract", "*": "multiply", "/": "divide", ".": "decimal"}
                if all(ch.isdigit() or ch in op_map or ch in ("(", ")") for ch in calc_keys):
                    for ch in calc_keys:
                        self._keyboard.press_key(op_map.get(ch, ch))
                        time.sleep(0.03)
                else:
                    self._keyboard.type_text(calc_keys)
                time.sleep(0.08)
                self._keyboard.press_key("enter")
            return f"Result: {formatted}"

        # Browser
        if intent == "browser_open_url":
            _, msg = self._browser.open_url(str(args.get("url", "")))
            return msg
        if intent == "browser_search":
            _, msg = self._browser.search_web(str(args.get("query", "")))
            return msg
        if intent == "browser_youtube_search":
            _, msg = self._browser.search_youtube(str(args.get("query", "")))
            return msg
        if intent == "browser_youtube_play":
            _, msg = self._browser.play_youtube(str(args.get("query", "")))
            return msg
        if intent == "browser_new_tab":
            return self._browser.new_tab()
        if intent == "browser_close_tab":
            return self._browser.close_tab()
        if intent == "browser_reopen_tab":
            return self._browser.reopen_tab()
        if intent == "browser_switch_tab":
            return self._browser.switch_tab()
        if intent == "browser_refresh":
            return self._browser.refresh()
        if intent == "browser_back":
            return self._browser.back()
        if intent == "browser_forward":
            return self._browser.forward()
        if intent == "browser_find_in_page":
            return self._browser.find_in_page(str(args.get("term", "")))
        if intent == "browser_read_page":
            return self._browser.read_visible_page()
        if intent == "browser_download_selected_image":
            self._keyboard.save()
            return "Triggered image download."

        # Productivity
        if intent == "datetime_query":
            return DateTimeService.current_date_text() if args.get("kind") == "date" else DateTimeService.current_time_text()
        if intent == "weather_query":
            return self._weather.get_weather(str(args.get("city", "")), str(args.get("day", "today")))
        if intent == "note_create":
            note = self._notes.create(str(args.get("title", "Quick Note")), str(args.get("content", "")))
            return f"Saved note '{note.title}'."
        if intent == "note_read":
            if args.get("latest"):
                latest = self._notes.get_latest()
                return f"Latest note '{latest.title}': {latest.content}" if latest else "You have no saved notes yet."
            notes = self._notes.list_notes(limit=5)
            if not notes:
                return "You have no saved notes yet."
            return "Notes: " + "; ".join(f"{n.title}: {n.content[:60]}" for n in notes)
        if intent == "note_search":
            hits = self._notes.search(str(args.get("query", "")))
            return f"Found {len(hits)} note(s)." if hits else "No matching notes found."
        if intent == "note_delete":
            nid = int(args.get("note_id", 0))
            return "Deleted note." if self._notes.delete(nid) else "Note not found."
        if intent == "note_export":
            dest = Path(str(args.get("path", Path.home() / "Documents" / "dex_notes.md")))
            out = self._notes.export_markdown(dest)
            return f"Exported notes to {out}."
        if intent == "alarm_set":
            alarm = self._alarms.set_alarm(str(args.get("when", "7 am")), str(args.get("label", "DEX Alarm")))
            return f"Alarm set for {alarm.trigger_time}."
        if intent == "alarm_cancel":
            ok = self._alarms.cancel_alarm(query=str(args.get("query", "")))
            return "Alarm cancelled." if ok else "No active alarm matched."
        if intent == "alarm_list":
            alarms = self._alarms.list_alarms(only_enabled=True)
            return f"You have {len(alarms)} active alarm(s)." if alarms else "No active alarms."
        if intent == "reminder_set":
            rem = self._reminders.create_from_text(str(args.get("text", "Reminder")))
            return f"Reminder saved for {rem.remind_at}: {rem.message}."
        if intent == "reminder_cancel":
            ok = self._reminders.cancel_reminder(query=str(args.get("query", "")))
            return "Reminder cancelled." if ok else "No active reminder matched."
        if intent == "reminder_list":
            rems = self._reminders.list_reminders()
            if not rems:
                return "You have no pending reminders."
            return "Reminders: " + "; ".join(f"{r.message} ({r.remind_at})" for r in rems[:5])

        # Files
        if intent == "file_open":
            ok, msg = self._files.open_path(str(args.get("path", "")))
            if not ok:
                raise RuntimeError(msg)
            return msg
        if intent == "file_find":
            hits = self._files.find_files(
                str(args.get("query", "")),
                folder=args.get("folder"),
                latest=bool(args.get("latest", False)),
            )
            if not hits:
                return "No matching files found."
            return "Found file(s): " + ", ".join(str(p) for p in hits)
        if intent == "file_search_folders":
            hits = self._files.search_folders(str(args.get("query", "")))
            return "Found folders: " + ", ".join(str(p) for p in hits) if hits else "No matching folders found."
        if intent == "file_create_folder":
            created = self._files.create_folder(str(args.get("path", "New Folder")))
            return f"Created folder {created}."
        if intent == "file_rename":
            res = self._files.rename_file(Path(str(args["src"])), str(args["new_name"]))
            return f"Renamed to {res}."
        if intent == "file_move":
            res = self._files.move_file(Path(str(args["src"])), Path(str(args["dest_dir"])))
            return f"Moved to {res}."
        if intent == "file_copy":
            res = self._files.copy_file(Path(str(args["src"])), Path(str(args["dest_dir"])))
            return f"Copied to {res}."
        if intent == "file_organize_downloads":
            counts = self._files.organize_downloads()
            return f"Organized Downloads: {counts or 'already clean'}."
        if intent == "file_save_as":
            filename = str(args.get("filename", "Meeting Notes"))
            folder = str(args.get("folder", ""))
            target_app = str(args.get("target_app") or self._apps.get_focused_app() or "")
            if target_app:
                self._apps.focus_app(target_app)
                if not self._keyboard.simulate:
                    time.sleep(0.35)
            self._keyboard.save_as()
            if not self._keyboard.simulate:
                time.sleep(0.45)
            target_str = str(self._files.resolve_known_folder(folder) / filename) if folder else filename
            self._keyboard.type_text(target_str)
            if not self._keyboard.simulate:
                time.sleep(0.15)
            self._keyboard.press_key("enter")
            return f"Saved as '{target_str}'."

        # Shopping
        if intent == "shop_search":
            _, msg = self._shopping.search(str(args.get("platform", "amazon")), str(args.get("query", "")))
            return msg
        if intent == "shop_compare":
            return self._shopping.compare_last()
        if intent == "shop_add_to_cart":
            opt_idx = int(args.get("option_index", 0) or 0)
            if opt_idx >= 1 and len(self._shopping.last_results) >= opt_idx:
                chosen = self._shopping.last_results[opt_idx - 1]
                args = dict(args)
                args["item"] = chosen.title
                if chosen.platform:
                    args["platform"] = chosen.platform
            raw_plat = str(args.get("platform") or "").strip().lower()
            if not raw_plat and self._shopping.last_results:
                raw_plat = self._shopping.last_results[0].platform.strip().lower()
            platform_name = raw_plat or "instamart"
            item_name = str(args.get("item") or args.get("product") or args.get("title") or args.get("name") or "Selected Item")
            raw_qty = args.get("quantity", 1)
            variant = str(args.get("variant", "Standard"))
            if isinstance(raw_qty, (int, float)):
                qty_int = max(1, int(raw_qty))
            else:
                s_qty = str(raw_qty).strip()
                if s_qty.isdigit():
                    qty_int = max(1, int(s_qty))
                else:
                    if variant == "Standard" and s_qty:
                        variant = s_qty
                    qty_int = 1
            if not self._browser.simulate and self._permissions.get_state("browser_automation") != "denied" and not self._shopping.last_results:
                search_q = f"{item_name} {variant}".strip() if variant != "Standard" else item_name
                self._shopping.search(platform_name, search_q, open_in_browser=True)
            ok, msg = self._shopping.stage_add_to_cart(
                platform=platform_name,
                title=item_name,
                quantity=qty_int,
                variant=variant,
                confirmed=step.confirmed,
            )
            if not ok:
                raise RuntimeError(msg)
            return msg

        if intent == "conversation":
            direct = str(args.get("direct_reply", "")).strip()
            if direct:
                return direct
            reply, _ = self._router.answer_conversation(str(args.get("query", "")))
            return reply

        raise RuntimeError(f"Unhandled intent: {intent}")

    def _persist(self, plan: TaskPlan) -> None:
        if self._config.privacy.store_task_history:
            self._db.upsert_task(plan.to_task_record())
