"""Conversation memory manager backed by SQLite."""

from __future__ import annotations

from dex.app.configuration import DexConfig
from dex.storage.database import DatabaseManager
from dex.storage.models import ConversationMessage


class ConversationMemory:
    """Maintains sliding conversation history in SQLite while respecting privacy settings."""

    def __init__(self, db: DatabaseManager, config: DexConfig, max_turns: int = 12) -> None:
        self._db = db
        self._config = config
        self._max_turns = max_turns
        self._ephemeral_history: list[dict[str, str]] = []

    def add_turn(self, role: str, content: str, language: str = "en", source: str = "text") -> None:
        cleaned = content.strip()
        if not cleaned:
            return
        self._ephemeral_history.append({"role": role, "content": cleaned})
        if len(self._ephemeral_history) > self._max_turns * 2:
            self._ephemeral_history = self._ephemeral_history[-self._max_turns * 2 :]

        if self._config.privacy.store_conversation_history:
            self._db.add_message(
                ConversationMessage(
                    role=role,
                    content=cleaned,
                    language=language,
                    source=source,
                )
            )

    def recent_messages(self, limit: int | None = None) -> list[dict[str, str]]:
        count = limit or self._max_turns
        if self._config.privacy.store_conversation_history:
            rows = self._db.list_messages(limit=count)
            return [{"role": r.role, "content": r.content} for r in rows]
        return list(self._ephemeral_history[-count:])

    def clear(self) -> None:
        self._ephemeral_history.clear()
        self._db.clear_conversation_history()
