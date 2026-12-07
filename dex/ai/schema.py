"""Typed action schema and intent routing contracts for DEX."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SUPPORTED_INTENTS: frozenset[str] = frozenset(
    {
        # Lifecycle & safety
        "stop",
        "clarify",
        "conversation",
        "set_language",
        # Desktop apps & focus
        "open_app",
        "close_app",
        "wait_app_ready",
        # Screen & accessibility understanding
        "screen_explain",
        "screen_read",
        "screenshot_take",
        "find_target",
        # System controls
        "system_volume",
        "media_control",
        # Mouse & keyboard
        "move_cursor_to_target",
        "click_target",
        "double_click_target",
        "right_click_target",
        "type_text",
        "press_key",
        "hotkey",
        "scroll",
        "calculate_expression",
        # Browser control
        "browser_open_url",
        "browser_search",
        "browser_youtube_search",
        "browser_youtube_play",
        "browser_new_tab",
        "browser_close_tab",
        "browser_reopen_tab",
        "browser_switch_tab",
        "browser_refresh",
        "browser_back",
        "browser_forward",
        "browser_find_in_page",
        "browser_read_page",
        "browser_download_selected_image",
        # Productivity
        "note_create",
        "note_read",
        "note_search",
        "note_delete",
        "note_export",
        "alarm_set",
        "alarm_cancel",
        "alarm_list",
        "reminder_set",
        "reminder_cancel",
        "reminder_list",
        "weather_query",
        "datetime_query",
        # Safe file operations
        "file_open",
        "file_find",
        "file_search_folders",
        "file_create_folder",
        "file_rename",
        "file_move",
        "file_copy",
        "file_organize_downloads",
        "file_save_as",
        # Shopping (never auto-checkout/pay)
        "shop_search",
        "shop_compare",
        "shop_select_variant",
        "shop_add_to_cart",
    }
)

SENSITIVE_INTENTS: frozenset[str] = frozenset(
    {
        "click_target",
        "double_click_target",
        "right_click_target",
        "type_text",
        "file_save_as",
        "file_move",
        "file_rename",
        "file_organize_downloads",
        "shop_add_to_cart",
        "note_delete",
    }
)


@dataclass(slots=True)
class TypedAction:
    """Strictly typed action selected by AI or local NLU — never arbitrary shell code."""

    intent: str
    args: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.9
    requires_confirmation: bool = False
    description: str = ""
    reversible: bool = True

    def __post_init__(self) -> None:
        if self.intent not in SUPPORTED_INTENTS:
            raise ValueError(f"Unsupported or disallowed intent: {self.intent}")
        if self.intent in SENSITIVE_INTENTS:
            self.requires_confirmation = True
            self.reversible = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            **self.args,
            "confidence": self.confidence,
            "requires_confirmation": self.requires_confirmation,
            "description": self.description,
        }


@dataclass(slots=True)
class IntentResult:
    """Output of the AI Intent Router for a user utterance."""

    instruction: str
    actions: list[TypedAction]
    provider: str
    confidence: float
    language: str = "en"
    reply_text: str = ""
    needs_clarification: bool = False
    clarification_question: str = ""
