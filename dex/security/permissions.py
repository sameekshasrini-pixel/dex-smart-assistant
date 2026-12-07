"""Granular capability permission registry and safety enforcement."""

from __future__ import annotations

from typing import Literal

from dex.security.audit_log import AuditLogger
from dex.storage.database import DatabaseManager
from dex.storage.models import PermissionRecord

PermissionState = Literal["granted", "denied", "ask"]

DEFAULT_CAPABILITIES: dict[str, tuple[PermissionState, str]] = {
    "microphone": ("ask", "Listen for 'Hey DEX' wake word and spoken commands"),
    "screen_capture": ("ask", "Capture desktop screenshots for visual understanding"),
    "accessibility": ("ask", "Inspect UI elements via Windows UIA / macOS Accessibility"),
    "keyboard_mouse": ("ask", "Perform confirmed mouse clicks and keyboard input"),
    "file_system": ("ask", "Create, rename, move, or organize local files"),
    "browser_automation": ("ask", "Control browser tabs and navigate websites"),
    "shopping_cart": ("ask", "Search products and stage items (never auto-checkout)"),
    "cloud_ai": ("granted", "Send command text/screenshots to configured AI providers (Groq/Gemini)"),
    "cloud_speech": ("ask", "Send audio to cloud speech-to-text when local STT is unavailable"),
}

RESTRICTED_OPERATIONS: frozenset[str] = frozenset(
    {
        "make_payment",
        "complete_purchase",
        "bypass_otp",
        "bypass_captcha",
        "arbitrary_shell_execution",
        "disable_security_software",
        "hidden_surveillance",
    }
)


class PermissionManager:
    """Tracks and enforces capability permissions with audit logging."""

    def __init__(self, db: DatabaseManager, audit: AuditLogger) -> None:
        self._db = db
        self._audit = audit
        self._seed_defaults()

    def _seed_defaults(self) -> None:
        existing = {p.capability for p in self._db.list_permissions()}
        for capability, (default_state, description) in DEFAULT_CAPABILITIES.items():
            if capability not in existing:
                self._db.upsert_permission(
                    PermissionRecord(
                        capability=capability,
                        state=default_state,
                        description=description,
                    )
                )

    def get_state(self, capability: str) -> PermissionState:
        """Return the current decision ('granted', 'denied', or 'ask') for a capability."""
        if capability in RESTRICTED_OPERATIONS:
            return "denied"
        record = self._db.get_permission(capability)
        if record is None:
            return "ask"
        return record.state  # type: ignore[return-value]

    def set_state(self, capability: str, state: PermissionState, actor: str = "user") -> None:
        """Update a capability permission and record an audit log entry."""
        if capability in RESTRICTED_OPERATIONS:
            self._audit.record(
                event_type="permission_change_blocked",
                actor=actor,
                target=capability,
                decision="blocked",
                details={"reason": "restricted_operation"},
            )
            raise ValueError(f"Capability '{capability}' is permanently restricted by safety policy.")

        if state not in ("granted", "denied", "ask"):
            raise ValueError(f"Invalid permission state: {state}")

        description = DEFAULT_CAPABILITIES.get(capability, ("ask", ""))[1]
        self._db.upsert_permission(
            PermissionRecord(
                capability=capability,
                state=state,
                description=description,
            )
        )
        self._audit.record(
            event_type="permission_updated",
            actor=actor,
            target=capability,
            decision=state,
        )

    def is_allowed(self, capability: str) -> bool:
        """Return True only when a capability is explicitly granted."""
        return self.get_state(capability) == "granted"

    def is_restricted(self, operation: str) -> bool:
        """Return True if an operation is unconditionally forbidden by safety policy."""
        return operation in RESTRICTED_OPERATIONS

    def list_all(self) -> list[PermissionRecord]:
        """Return all registered capability permission records."""
        return self._db.list_permissions()
