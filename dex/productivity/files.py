"""Safe local file management respecting permissions and destructive-action confirmations."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from dex.platforms.base import PlatformAdapter
from dex.security.permissions import PermissionManager

DOWNLOAD_CATEGORIES: dict[str, tuple[str, ...]] = {
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".md", ".xlsx", ".csv", ".pptx"),
    "Images": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"),
    "Archives": (".zip", ".tar", ".gz", ".7z", ".rar"),
    "Videos": (".mp4", ".mkv", ".mov", ".avi", ".webm"),
    "Audio": (".mp3", ".wav", ".flac", ".m4a", ".ogg"),
    "Installers": (".exe", ".msi", ".dmg", ".pkg"),
}


class SafeFileManager:
    """Performs safe file discovery and organization without deleting/overwriting unconfirmed."""

    def __init__(self, platform: PlatformAdapter, permissions: PermissionManager) -> None:
        self._platform = platform
        self._permissions = permissions

    def _ensure_permitted(self) -> None:
        if self._permissions.get_state("file_system") == "denied":
            raise PermissionError("File system permission is denied in Permissions Centre.")

    def resolve_known_folder(self, name_or_path: str) -> Path:
        raw = name_or_path.strip()
        low = raw.lower()
        home = Path.home()
        known = {
            "downloads": home / "Downloads",
            "documents": home / "Documents",
            "desktop": home / "Desktop",
            "projects": home / "Projects",
            "pictures": home / "Pictures",
        }
        if low in known:
            return known[low]
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (home / p)

    def find_files(self, query: str, folder: str | None = None, latest: bool = False, limit: int = 10) -> list[Path]:
        self._ensure_permitted()
        root = self.resolve_known_folder(folder) if folder else Path.home() / "Downloads"
        if not root.exists():
            return []

        q_low = query.strip().lower()
        is_pdf = "pdf" in q_low
        matches: list[Path] = []
        for item in root.rglob("*"):
            if not item.is_file():
                continue
            if is_pdf and item.suffix.lower() == ".pdf":
                matches.append(item)
            elif q_low in ("*", "") or q_low in item.name.lower():
                matches.append(item)

        matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return matches[: (1 if latest and matches else limit)]

    def search_folders(self, query: str, root: Path | None = None, limit: int = 10) -> list[Path]:
        self._ensure_permitted()
        base = root or Path.home()
        q_low = query.strip().lower()
        found: list[Path] = []
        for child in base.iterdir():
            if child.is_dir() and q_low in child.name.lower():
                found.append(child)
                if len(found) >= limit:
                    break
        return found

    def open_path(self, path_or_name: str) -> tuple[bool, str]:
        self._ensure_permitted()
        target = self.resolve_known_folder(path_or_name)
        if not target.exists():
            # Try searching Downloads/Documents
            hits = self.find_files(path_or_name, folder="Downloads", limit=1)
            if hits:
                target = hits[0]
            else:
                return False, f"Path '{target}' does not exist."

        try:
            if sys.platform == "win32":
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)], shell=False)
            else:
                subprocess.Popen(["xdg-open", str(target)], shell=False)
            return True, f"Opened {target}."
        except Exception as exc:
            return False, f"Failed to open '{target}': {exc}"

    def create_folder(self, folder_path: str) -> Path:
        self._ensure_permitted()
        target = self.resolve_known_folder(folder_path)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def rename_file(self, src: Path, new_name: str, overwrite: bool = False) -> Path:
        self._ensure_permitted()
        dest = src.parent / new_name
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Destination '{dest}' already exists.")
        return src.rename(dest)

    def move_file(self, src: Path, dest_dir: Path, overwrite: bool = False) -> Path:
        self._ensure_permitted()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Destination '{dest}' already exists.")
        return Path(shutil.move(str(src), str(dest)))

    def copy_file(self, src: Path, dest_dir: Path, overwrite: bool = False) -> Path:
        self._ensure_permitted()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Destination '{dest}' already exists.")
        return Path(shutil.copy2(str(src), str(dest)))

    def organize_downloads(self, downloads_dir: Path | None = None) -> dict[str, int]:
        self._ensure_permitted()
        root = downloads_dir or (Path.home() / "Downloads")
        if not root.exists():
            return {}

        moved_counts: dict[str, int] = {}
        for item in list(root.iterdir()):
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lower()
            category = "Other"
            for cat, exts in DOWNLOAD_CATEGORIES.items():
                if ext in exts:
                    category = cat
                    break
            target_dir = root / category
            target_dir.mkdir(exist_ok=True)
            dest = target_dir / item.name
            if dest.exists():
                continue
            shutil.move(str(item), str(dest))
            moved_counts[category] = moved_counts.get(category, 0) + 1
        return moved_counts
