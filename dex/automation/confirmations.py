"""Confirmation policy evaluation and interactive confirmation request coordinator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from dex.ai.schema import TypedAction
from dex.app.configuration import DexConfig
from dex.security.permissions import PermissionManager

MESSAGING_APP_NAMES: frozenset[str] = frozenset(
    {"whatsapp", "slack", "teams", "discord", "telegram", "messages", "mail", "outlook", "gmail"}
)


@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    """Describes an exact sensitive action and target requiring user confirmation."""

    task_id: str
    step_index: int
    intent: str
    target: str
    prompt: str


class ConfirmationCoordinator:
    """Determines whether an action requires confirmation and resolves user approval."""

    def __init__(
        self,
        config: DexConfig,
        permissions: PermissionManager,
        callback: Callable[[ConfirmationRequest], bool] | None = None,
    ) -> None:
        self._config = config
        self._permissions = permissions
        self._callback = callback

    def set_callback(self, callback: Callable[[ConfirmationRequest], bool] | None) -> None:
        self._callback = callback

    def needs_confirmation(self, action: TypedAction) -> bool:
        intent = action.intent
        if intent in ("click_target", "double_click_target", "right_click_target"):
            return self._config.computer.confirm_clicks or self._permissions.get_state("keyboard_mouse") == "ask"
        if intent == "type_text":
            target_app = str(action.args.get("target_app", "")).lower()
            if any(m in target_app for m in MESSAGING_APP_NAMES):
                return self._config.computer.confirm_messaging_apps
            return self._config.computer.confirm_typing or self._permissions.get_state("keyboard_mouse") == "ask"
        if intent in ("file_save_as", "file_move", "file_rename", "file_organize_downloads"):
            return self._config.computer.confirm_file_destructive or self._permissions.get_state("file_system") == "ask"
        if intent == "shop_add_to_cart":
            return self._config.shopping.confirm_add_to_cart or self._permissions.get_state("shopping_cart") == "ask"
        if intent == "note_delete":
            return True
        return action.requires_confirmation

    def build_prompt(self, action: TypedAction) -> str:
        intent = action.intent
        args = action.args
        if intent == "type_text":
            preview = str(args.get("text", ""))[:80]
            app = args.get("target_app") or "the active application"
            return f"Confirm typing into {app}: \"{preview}\"?"
        if intent == "file_save_as":
            filename = args.get("filename", "document")
            folder = args.get("folder", "")
            loc = f" in '{folder}'" if folder else ""
            return f"Confirm saving file as '{filename}'{loc}?"
        if intent in ("click_target", "double_click_target", "right_click_target"):
            return f"Confirm {intent.replace('_', ' ')} on '{args.get('target', 'selected element')}'?"
        if intent == "shop_add_to_cart":
            item_label = args.get("item") or args.get("product") or args.get("title") or args.get("name") or "item"
            return (
                f"Confirm adding '{item_label}' "
                f"(qty={args.get('quantity', 1)}, variant={args.get('variant', 'Standard')}) "
                f"to {args.get('platform', 'shopping')} cart?"
            )
        if intent in ("file_move", "file_rename", "file_organize_downloads"):
            return f"Confirm file operation: {action.description or intent}?"
        return f"Confirm action: {action.description or intent}?"

    def request_confirmation(self, req: ConfirmationRequest) -> bool | None:
        """Return True/False immediately if callback exists, or None to pause for async UI decision."""
        if self._callback is None:
            return None
        return bool(self._callback(req))
