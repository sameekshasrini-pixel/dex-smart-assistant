"""Cross-platform browser control via Playwright (when installed) + OS/keyboard fallback."""

from __future__ import annotations

import logging
import urllib.request
import webbrowser

from dex.app.configuration import DexConfig
from dex.browser.website_search import (
    PageLink,
    build_search_url,
    build_youtube_search_url,
    extract_first_youtube_video_id,
    extract_links_and_buttons,
    extract_visible_text,
)
from dex.computer.apps import AppManager
from dex.computer.keyboard import KeyboardController
from dex.computer.mouse import MouseController
from dex.security.permissions import PermissionManager

logger = logging.getLogger("dex.browser.controller")


class BrowserController:
    """Controls desktop browsers safely while respecting browser_automation permissions."""

    def __init__(
        self,
        config: DexConfig,
        permissions: PermissionManager,
        apps: AppManager,
        keyboard: KeyboardController,
        mouse: MouseController,
        simulate: bool = False,
    ) -> None:
        self._config = config
        self._permissions = permissions
        self._apps = apps
        self._keyboard = keyboard
        self._mouse = mouse
        self.simulate = simulate
        self.history: list[str] = []
        self.current_url: str = ""
        self._playwright_page: object | None = None

    def _ensure_permitted(self) -> None:
        if self._permissions.get_state("browser_automation") == "denied":
            raise PermissionError("Browser automation permission is denied in Permissions Centre.")

    def open_browser(self, browser_name: str | None = None) -> tuple[bool, str]:
        self._ensure_permitted()
        target = browser_name or self._config.browser.default_browser
        if target == "default":
            target = "chrome"
        ok, msg = self._apps.launch(target)
        if ok:
            self.history.append(f"open_browser:{target}")
        return ok, msg

    def open_url(self, url: str) -> tuple[bool, str]:
        self._ensure_permitted()
        cleaned = url.strip()
        if not cleaned.startswith(("http://", "https://")):
            cleaned = f"https://{cleaned}"
        self.current_url = cleaned
        self.history.append(f"open_url:{cleaned}")
        self._apps.set_focused_app("chrome")
        if self.simulate:
            return True, f"Opened {cleaned}"
        try:
            webbrowser.open(cleaned, new=2)
            return True, f"Opened {cleaned}"
        except Exception as exc:
            return False, f"Could not open URL '{cleaned}': {exc}"

    def search_web(self, query: str) -> tuple[bool, str]:
        url = build_search_url(query, engine=self._config.browser.search_engine)
        ok, _ = self.open_url(url)
        return ok, f"Searched {self._config.browser.search_engine} for '{query}'."

    def search_youtube(self, query: str) -> tuple[bool, str]:
        url = build_youtube_search_url(query)
        ok, _ = self.open_url(url)
        return ok, f"Searched YouTube for '{query}'."

    def play_youtube(self, query: str) -> tuple[bool, str]:
        """Resolve the top YouTube result for `query` and open the watch URL to play it."""
        self._ensure_permitted()
        search_url = build_youtube_search_url(query)
        video_url = ""
        if not self.simulate:
            try:
                req = urllib.request.Request(
                    search_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DEX-Assistant/1.0"},
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                vid = extract_first_youtube_video_id(html)
                if vid:
                    video_url = f"https://www.youtube.com/watch?v={vid}&autoplay=1"
            except Exception as exc:
                logger.debug("YouTube top-video lookup failed, opening search page: %s", exc)

        if video_url:
            ok, _ = self.open_url(video_url)
            return ok, f"Playing '{query}' on YouTube ({video_url})."
        ok, _ = self.open_url(search_url)
        return ok, f"Opened YouTube search for '{query}'."

    def _focus_browser(self) -> None:
        if self.simulate:
            return
        import time

        target = self._config.browser.default_browser
        candidates = ["chrome", "microsoft edge"] if target in ("default", "chrome") else [target, "chrome", "microsoft edge"]
        for app in candidates:
            if self._apps.focus_app(app):
                time.sleep(0.15)
                return

    def new_tab(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.new_tab()
        self.history.append("new_tab")
        return "Opened a new browser tab."

    def close_tab(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.close_tab()
        self.history.append("close_tab")
        return "Closed the current tab."

    def reopen_tab(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.reopen_tab()
        self.history.append("reopen_tab")
        return "Reopened the last closed tab."

    def switch_tab(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.switch_tab()
        self.history.append("switch_tab")
        return "Switched browser tab."

    def refresh(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.refresh()
        self.history.append("refresh")
        return "Refreshed the current page."

    def back(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.hotkey("alt", "left")
        self.history.append("back")
        return "Navigated back."

    def forward(self) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.hotkey("alt", "right")
        self.history.append("forward")
        return "Navigated forward."

    def find_in_page(self, term: str) -> str:
        self._ensure_permitted()
        self._focus_browser()
        self._keyboard.find_in_page()
        if term:
            self._keyboard.type_text(term)
        self.history.append(f"find_in_page:{term}")
        return f"Searching page for '{term}'."

    def scroll(self, direction: str = "down") -> str:
        self._ensure_permitted()
        clicks = 5 if direction.lower() == "up" else -5
        self._mouse.scroll(clicks)
        self.history.append(f"scroll:{direction}")
        return f"Scrolled {direction}."

    def read_visible_page(self, url: str | None = None) -> str:
        self._ensure_permitted()
        target_url = url or self.current_url
        if not target_url:
            return "No active browser URL is tracked to read."
        if self.simulate:
            return f"Previewed visible content for {target_url}."
        try:
            req = urllib.request.Request(target_url, headers={"User-Agent": "DEX-Assistant/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            return extract_visible_text(html) or "Page loaded, no readable text found."
        except Exception as exc:
            return f"Could not read page '{target_url}': {exc}"

    def find_buttons_and_links(self, url: str | None = None) -> list[PageLink]:
        self._ensure_permitted()
        target_url = url or self.current_url
        if not target_url or self.simulate:
            return []
        try:
            req = urllib.request.Request(target_url, headers={"User-Agent": "DEX-Assistant/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            return extract_links_and_buttons(html)
        except Exception:
            return []
