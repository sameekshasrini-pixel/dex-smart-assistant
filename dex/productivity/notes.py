"""Local SQLite notes service supporting create, read, edit, search, delete, and export."""

from __future__ import annotations

from pathlib import Path

from dex.storage.database import DatabaseManager
from dex.storage.models import Note


class NotesService:
    """Manages local user notes stored in SQLite."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create(self, title: str, content: str, tags: str = "") -> Note:
        note = Note(title=title.strip() or "Untitled Note", content=content.strip(), tags=tags.strip())
        note.id = self._db.add_note(note)
        return note

    def list_notes(self, limit: int = 50) -> list[Note]:
        return self._db.list_notes(limit=limit)

    def get_latest(self) -> Note | None:
        notes = self._db.list_notes(limit=1)
        return notes[0] if notes else None

    def search(self, query: str) -> list[Note]:
        return self._db.list_notes(query=query)

    def update(self, note_id: int, title: str, content: str, tags: str = "") -> bool:
        return self._db.update_note(note_id, title, content, tags)

    def delete(self, note_id: int) -> bool:
        return self._db.delete_note(note_id)

    def export_markdown(self, dest_path: Path) -> Path:
        notes = self.list_notes(limit=500)
        lines = ["# DEX Notes Export", ""]
        for note in notes:
            lines.append(f"## {note.title}")
            lines.append(f"*Updated: {note.updated_at}*")
            if note.tags:
                lines.append(f"*Tags: {note.tags}*")
            lines.append("")
            lines.append(note.content)
            lines.append("")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text("\n".join(lines), encoding="utf-8")
        return dest_path
