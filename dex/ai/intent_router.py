"""Modular AI Brain & Typed Intent Router with Groq, Gemini, and local multilingual fallback."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from dex.ai.confidence import ConfidenceAssessment, ConfidenceEvaluator
from dex.ai.conversation import ConversationMemory
from dex.ai.gemini_client import GeminiClient
from dex.ai.groq_client import GroqClient
from dex.ai.schema import SUPPORTED_INTENTS, IntentResult, TypedAction
from dex.app.configuration import DexConfig
from dex.security.permissions import PermissionManager
from dex.security.secrets import SecretManager

logger = logging.getLogger("dex.ai.intent_router")

_SYSTEM_PROMPT = f"""You are DEX, a safe cross-platform desktop assistant.
Convert the user's instruction into a JSON object with:
{{
  "actions": [
    {{
      "intent": "<one of allowed intents>",
      "args": {{ ... }},
      "confidence": 0.0-1.0,
      "description": "short human-readable step"
    }}
  ],
  "reply_text": "concise friendly response",
  "needs_clarification": false,
  "clarification_question": ""
}}
Allowed intents ONLY: {sorted(SUPPORTED_INTENTS)}
Exact argument schemas for key intents:
- open_app / wait_app_ready: {{"app": "calculator|notepad|chrome|visual studio code|..."}}
- calculate_expression: {{"expression": "450 * 28"}}
- type_text: {{"text": "...", "target_app": "notepad"}}
- file_save_as: {{"filename": "Meeting Notes", "folder": ""}}
- screen_explain / screen_read: {{"question": "What is on my screen?"}}
- screenshot_take: {{"filename": ""}}
- find_target / move_cursor_to_target: {{"target": "search bar|save button|..."}}
- system_volume: {{"action": "down|up|mute|unmute|set", "level": 0}}
- media_control: {{"action": "play_pause|stop|next|previous"}}
- scroll: {{"direction": "up|down"}}
- hotkey: {{"keys": ["primary", "c|v|x|z|y|s|a|t|w"]}} or {{"keys": ["primary", "shift", "s"]}}
- set_language: {{"language": "en|hi|kn"}}
- browser_new_tab / browser_close_tab / browser_reopen_tab / browser_switch_tab / browser_refresh / browser_back / browser_forward: {{}}
- browser_youtube_play: {{"query": "song or video name"}}
- browser_youtube_search / browser_search: {{"query": "..."}}
- browser_open_url: {{"url": "https://..."}}
- shop_search: {{"platform": "amazon|instamart|swiggy", "query": "..."}}
- shop_add_to_cart: {{"platform": "instamart|amazon|swiggy", "item": "paneer", "quantity": 1, "variant": "100g"}}
- conversation: {{"query": "..."}}
Rules:
- When the user asks to pause, resume, play, stop, or skip music/video (e.g. "pause", "pause the song", "stop the music"), use media_control — NEVER use browser_close_tab for stopping music.
- When the user asks to play a specific song/video on YouTube, use browser_youtube_play. Do NOT interpret conversational questions, jokes, or small talk in Kannada/Hindi/English as YouTube searches.
- When the user asks to order/buy a product AND specifies a platform (e.g., "order 100 grams of paneer from Swiggy Instamart" or "order Samsung phone from Amazon"), emit TWO steps in order: first shop_search, then shop_add_to_cart.
- If the user says "order <item>" WITHOUT mentioning a platform (Amazon, Swiggy Instamart, or Swiggy) AND no shopping platform is currently focused, set needs_clarification=true and ask which platform they want (Amazon India, Swiggy Instamart, or Swiggy) instead of assuming Swiggy Instamart.
- When the user asks to put/add a specific product into cart (e.g. "put Milky Mist paneer into my cart"), emit shop_add_to_cart with that exact product name in "item".
- When the user asks "where is ...", "find the search bar", "find the save button", use find_target. When they say "move cursor to ...", use move_cursor_to_target.
- When the user asks to explain this web page or what is on screen, use screen_explain.
- When the user asks to reduce/increase/mute system volume (including "to the lowest level"), use system_volume directly without asking unnecessary questions.
- When the user asks to take a screenshot, use screenshot_take directly.
- When the user asks to switch language (English/Hindi/Kannada), emit set_language AND reply in that language.
- If the active language is Kannada ('kn') or Hindi ('hi'), ALWAYS understand questions/jokes/commands in that language (including Romanized Kanglish/Hinglish) and write reply_text in that language!
- Never emit press_key without a non-empty key name. Never output shell commands, payments, order checkout, or OTP/CAPTCHA bypasses.
- Preserve app names, filenames, product names, numbers, and quantities accurately.
- Understand English, Hindi, Kannada, and code-switching (Hinglish/Kanglish).
- Return valid JSON only."""


class LocalRuleIntentParser:
    """Deterministic multilingual + compound-command NLU fallback."""

    @staticmethod
    def _detect_language(text: str) -> str:
        for ch in text:
            code = ord(ch)
            if 0x0900 <= code <= 0x097F:
                return "hi"
            if 0x0C80 <= code <= 0x0CFF:
                return "kn"
        lowered = text.lower()
        if any(w in lowered.split() for w in ("mujhe", "karke", "likhna", "karo", "hai", "mera")):
            return "hi"
        if any(w in lowered.split() for w in ("maadi", "beku", "heli", "nanna")):
            return "kn"
        return "en"

    @classmethod
    def split_clauses(cls, text: str) -> list[str]:
        """Split compound instructions into ordered clauses while preserving quoted text."""
        normalized = re.sub(r"^(?:hey|hi|ok|okay)\s+dex[\s,.:;-]*", "", text.strip(), flags=re.IGNORECASE)
        # Split on ", then ", ", and ", " and then ", " karke ", commas, or " and " when followed by a verb
        parts = re.split(
            r"\s*(?:,\s*(?:and\s+)?then\s+|,\s*and\s+|,\s*|\s+and\s+then\s+|\s+then\s+|\s+karke\s+)\s*",
            normalized,
            flags=re.IGNORECASE,
        )
        clauses: list[str] = []
        verb_starters = (
            "open ", "search ", "go to ", "visit ", "type ", "write ", "save ", "download ",
            "calculate ", "find ", "explain ", "read ", "click ", "scroll ", "close ",
            "switch ", "create ", "rename ", "move ", "copy ", "add ", "compare ", "set ",
            "remind ", "ek note", "note ",
        )
        for part in parts:
            subparts = re.split(
                r"\s+and\s+(?=(?:" + "|".join(re.escape(v.strip()) for v in verb_starters) + r")\b)",
                part.strip(),
                flags=re.IGNORECASE,
            )
            for s in subparts:
                s_clean = s.strip(" .")
                if s_clean:
                    clauses.append(s_clean)
        return clauses

    @classmethod
    def parse(cls, instruction: str, focused_app: str = "") -> IntentResult:
        lang = cls._detect_language(instruction)
        cleaned = instruction.strip()
        lowered = cleaned.lower()

        if lowered in ("stop", "stop dex", "hey dex stop", "hey dex, stop", "cancel", "abort"):
            return IntentResult(
                instruction=instruction,
                actions=[TypedAction(intent="stop", confidence=0.99, description="Stop active DEX tasks")],
                provider="local_nlu",
                confidence=0.99,
                language=lang,
                reply_text="Stopping DEX.",
            )

        clauses = cls.split_clauses(cleaned)
        actions: list[TypedAction] = []
        active_app = focused_app

        for clause in clauses:
            parsed_actions, active_app = cls._parse_clause(clause, active_app)
            actions.extend(parsed_actions)

        if not actions:
            # Ambiguous short command or natural conversation
            if len(cleaned.split()) <= 2 and lowered in ("open", "search", "click", "delete", "save", "play"):
                return IntentResult(
                    instruction=instruction,
                    actions=[],
                    provider="local_nlu",
                    confidence=0.4,
                    language=lang,
                    needs_clarification=True,
                    clarification_question=f"What would you like me to {lowered}?",
                )
            actions = [
                TypedAction(
                    intent="conversation",
                    args={"query": cleaned},
                    confidence=0.82,
                    description="Respond conversationally",
                )
            ]

        if len(actions) == 1 and actions[0].intent == "clarify":
            return IntentResult(
                instruction=instruction,
                actions=[],
                provider="local_nlu",
                confidence=0.5,
                language=lang,
                needs_clarification=True,
                clarification_question=str(actions[0].args.get("question", "Could you please clarify?")),
            )

        min_conf = min(a.confidence for a in actions)
        return IntentResult(
            instruction=instruction,
            actions=actions,
            provider="local_nlu",
            confidence=min_conf,
            language=lang,
        )

    @classmethod
    def _parse_clause(cls, clause: str, active_app: str) -> tuple[list[TypedAction], str]:
        low = clause.lower().strip()

        # Hinglish / Kanglish open app patterns
        m_hi = re.search(r"(?:mujhe\s+)?([a-zA-Z0-9 ._-]+?)\s+open(?:\s+kar(?:o|na|ke)?)?$", low)
        if m_hi:
            app_name = cls._canonical_app(m_hi.group(1))
            return [
                TypedAction(intent="open_app", args={"app": app_name}, confidence=0.93, description=f"Open {app_name}"),
                TypedAction(intent="wait_app_ready", args={"app": app_name}, confidence=0.93, description=f"Wait for {app_name}"),
            ], app_name

        m_kn = re.search(r"([a-zA-Z0-9 ._-]+?)\s+open\s+maadi", low)
        if m_kn:
            app_name = cls._canonical_app(m_kn.group(1))
            return [
                TypedAction(intent="open_app", args={"app": app_name}, confidence=0.93, description=f"Open {app_name}"),
                TypedAction(intent="wait_app_ready", args={"app": app_name}, confidence=0.93, description=f"Wait for {app_name}"),
            ], app_name

        if "note likhna" in low or "ek note" in low:
            return [
                TypedAction(
                    intent="type_text",
                    args={"text": "", "prompt_for_content": True},
                    confidence=0.85,
                    description="Type note content",
                )
            ], active_app

        # Date & Time
        if any(p in low for p in ("what time", "current time", "time is it", "time now")) or low == "time":
            return [TypedAction(intent="datetime_query", args={"kind": "time"}, confidence=0.97, description="Get local time")], active_app
        if any(p in low for p in ("today's date", "todays date", "what date", "what is the date")) or low == "date":
            return [TypedAction(intent="datetime_query", args={"kind": "date"}, confidence=0.97, description="Get local date")], active_app

        # Weather
        m_weather = re.search(r"weather(?:\s+(?:today|tomorrow))?(?:\s+in\s+([a-zA-Z\s]+))?", low)
        if m_weather or "will it rain" in low:
            city = ""
            m_city = re.search(r"\bin\s+([a-zA-Z\s]+?)(?:\?|$)", clause, re.IGNORECASE)
            if m_city:
                city = m_city.group(1).strip()
            day = "tomorrow" if "tomorrow" in low else "today"
            return [
                TypedAction(
                    intent="weather_query",
                    args={"city": city, "day": day},
                    confidence=0.94,
                    description=f"Check weather ({day})",
                )
            ], active_app

        # Alarms
        if "cancel" in low and "alarm" in low:
            alarm_query = re.sub(
                r"^\s*(?:please\s+)?(?:cancel|delete|remove)\s+(?:(?:my|the|a|an)\s+)?(?:alarm(?:\s+(?:for|at))?\s*)?",
                "",
                clause,
                flags=re.IGNORECASE,
            )
            alarm_query = re.sub(r"\s*\balarm\b\s*$", "", alarm_query, flags=re.IGNORECASE).strip(" ,.-")
            return [TypedAction(intent="alarm_cancel", args={"query": alarm_query}, confidence=0.91, description="Cancel alarm")], active_app
        if any(p in low for p in ("show my alarms", "list alarms", "my alarms")):
            return [TypedAction(intent="alarm_list", confidence=0.94, description="List alarms")], active_app
        m_alarm = re.search(r"(?:set\s+(?:an\s+)?alarm\s+(?:for\s+)?|wake\s+me\s+up\s+)(.+)", low)
        if m_alarm:
            return [
                TypedAction(
                    intent="alarm_set",
                    args={"when": m_alarm.group(1).strip(), "label": "DEX Alarm"},
                    confidence=0.93,
                    description=f"Set alarm for {m_alarm.group(1).strip()}",
                )
            ], active_app

        # Reminders
        if "cancel" in low and "reminder" in low:
            rem_query = re.sub(
                r"^\s*(?:please\s+)?(?:cancel|delete|remove)\s+(?:(?:my|the|a|an)\s+)?(?:reminder(?:\s+(?:to|about|for))?\s*)?",
                "",
                clause,
                flags=re.IGNORECASE,
            )
            rem_query = re.sub(r"\s*\breminder\b\s*$", "", rem_query, flags=re.IGNORECASE).strip(" ,.-")
            return [TypedAction(intent="reminder_cancel", args={"query": rem_query}, confidence=0.91, description="Cancel reminder")], active_app
        if any(p in low for p in ("show my reminders", "list reminders", "my reminders")):
            return [TypedAction(intent="reminder_list", confidence=0.94, description="List reminders")], active_app
        m_rem = re.search(r"remind\s+me\s+(?:to\s+|about\s+)?(.+)", clause, re.IGNORECASE)
        if m_rem:
            return [
                TypedAction(
                    intent="reminder_set",
                    args={"text": m_rem.group(1).strip()},
                    confidence=0.93,
                    description=f"Set reminder: {m_rem.group(1).strip()}",
                )
            ], active_app

        # Notes
        if any(p in low for p in ("read my notes", "show my notes", "find my last note", "last note")):
            return [TypedAction(intent="note_read", args={"latest": "last" in low}, confidence=0.93, description="Read notes")], active_app
        m_note = re.search(r"(?:take\s+a\s+note|write\s+down\s+this\s+thought|create\s+a?\s*note)\s*[:,-]?\s*(.*)", clause, re.IGNORECASE)
        if m_note:
            content = m_note.group(1).strip()
            return [
                TypedAction(
                    intent="note_create",
                    args={"title": content[:40] or "Quick Note", "content": content or "Quick note"},
                    confidence=0.92,
                    description="Create local note",
                )
            ], active_app
        m_note_search = re.search(r"(?:search|find)\s+notes?\s+(?:for|about)?\s*(.+)", clause, re.IGNORECASE)
        if m_note_search:
            return [
                TypedAction(
                    intent="note_search",
                    args={"query": m_note_search.group(1).strip()},
                    confidence=0.9,
                    description="Search notes",
                )
            ], active_app

        # Language switching
        m_lang = re.search(r"(?:switch|change|talk|speak|respond)\s+(?:to\s+|in\s+)?(english|hindi|kannada|auto)\b", low)
        if m_lang:
            lang_map = {"english": "en", "hindi": "hi", "kannada": "kn", "auto": "auto"}
            target_lang = lang_map[m_lang.group(1)]
            return [
                TypedAction(
                    intent="set_language",
                    args={"language": target_lang},
                    confidence=0.97,
                    description=f"Switch language to {m_lang.group(1).title()}",
                )
            ], active_app

        # System volume controls
        if "volume" in low or low in ("mute", "unmute", "mute audio", "unmute audio"):
            if "unmute" in low:
                return [TypedAction(intent="system_volume", args={"action": "unmute"}, confidence=0.95, description="Unmute system volume")], active_app
            if "mute" in low:
                return [TypedAction(intent="system_volume", args={"action": "mute"}, confidence=0.95, description="Mute system volume")], active_app
            if any(w in low for w in ("lowest", "minimum", "zero")):
                return [TypedAction(intent="system_volume", args={"action": "set", "level": 5}, confidence=0.94, description="Lower system volume to minimum")], active_app
            if any(w in low for w in ("highest", "maximum", "max", "full")):
                return [TypedAction(intent="system_volume", args={"action": "set", "level": 100}, confidence=0.94, description="Set system volume to maximum")], active_app
            m_lvl = re.search(r"(\d{1,3})\s*%?", low)
            if m_lvl and any(w in low for w in ("set", "to", "at")):
                lvl = max(0, min(100, int(m_lvl.group(1))))
                return [TypedAction(intent="system_volume", args={"action": "set", "level": lvl}, confidence=0.93, description=f"Set volume to {lvl}%")], active_app
            if any(w in low for w in ("reduce", "lower", "decrease", "down", "less")):
                return [TypedAction(intent="system_volume", args={"action": "down", "steps": 5}, confidence=0.94, description="Decrease system volume")], active_app
            if any(w in low for w in ("increase", "raise", "up", "higher", "louder")):
                return [TypedAction(intent="system_volume", args={"action": "up", "steps": 5}, confidence=0.94, description="Increase system volume")], active_app

        # Screenshot
        if any(p in low for p in ("take a screenshot", "capture screen", "capture screenshot", "take screenshot", "screenshot")):
            return [TypedAction(intent="screenshot_take", args={}, confidence=0.96, description="Capture and save desktop screenshot")], active_app

        # Media playback controls (pause / resume / stop music / next / previous)
        if re.search(r"^(?:can\s+you\s+)?(?:pause|resume)(?:\s+(?:the\s+)?(?:song|music|video|track|playback))?[.?]*$", low):
            return [TypedAction(intent="media_control", args={"action": "play_pause"}, confidence=0.96, description="Pause or resume media playback")], active_app
        if re.search(r"^(?:can\s+you\s+)?stop\s+(?:the\s+)?(?:song|music|video|playback)[.?]*$", low):
            return [TypedAction(intent="media_control", args={"action": "play_pause"}, confidence=0.95, description="Stop/pause media playback")], active_app
        if re.search(r"^(?:can\s+you\s+)?(?:next|skip)(?:\s+(?:the\s+)?(?:song|track|video))?[.?]*$", low):
            return [TypedAction(intent="media_control", args={"action": "next"}, confidence=0.94, description="Skip to next track")], active_app
        if re.search(r"^(?:can\s+you\s+)?previous(?:\s+(?:song|track|video))?[.?]*$", low):
            return [TypedAction(intent="media_control", args={"action": "previous"}, confidence=0.94, description="Go to previous track")], active_app

        # Kanglish / Kannada conversational small talk & jokes (never treat as YouTube songs)
        if any(p in low for p in ("joke", "artha ag", "aartha ag", "kannada goth", "hegiddiya", "hegiddira")):
            return [TypedAction(intent="conversation", args={"query": clause}, confidence=0.9, description="Reply conversationally")], active_app

        # YouTube play
        m_yt_play = re.search(r"^play\s+(.+?)(?:\s+on\s+youtube)?$", clause, re.IGNORECASE)
        if m_yt_play and not any(w in low for w in ("pause", "stop")):
            song = m_yt_play.group(1).strip()
            if song.lower() not in ("a song", "some song", "music", "something"):
                return [
                    TypedAction(
                        intent="browser_youtube_play",
                        args={"query": song},
                        confidence=0.94,
                        description=f"Open and play '{song}' on YouTube",
                    )
                ], "youtube"

        # Order grocery / item: ask which platform unless specified or already inside a shopping app
        m_order = re.search(r"^(?:can\s+you\s+)?order\s+(.+)", clause, re.IGNORECASE)
        if m_order:
            item_raw = m_order.group(1).strip(" .?")
            platform_name = active_app if active_app in ("amazon", "instamart", "swiggy") else ""
            m_plat = re.search(r"\s+(?:from|on)\s+(swiggy\s+instamart|instamart|amazon(?:\s+india)?|swiggy)\s*$", item_raw, re.IGNORECASE)
            if m_plat:
                p_low = m_plat.group(1).lower()
                platform_name = "amazon" if "amazon" in p_low else ("instamart" if "instamart" in p_low else "swiggy")
                item_raw = item_raw[: m_plat.start()].strip()
            if not platform_name:
                return [
                    TypedAction(
                        intent="clarify",
                        args={
                            "question": (
                                f"Which platform would you like to order '{item_raw}' from — "
                                "Amazon India, Swiggy Instamart, or Swiggy?"
                            ),
                            "pending_order": item_raw,
                        },
                        confidence=0.5,
                        description="Ask which platform to order from",
                    )
                ], active_app
            qty_match = re.search(r"(\d+\s*(?:grams?|g|kg|ml|l|litres?|packs?|pcs?)?)\s+(?:of\s+)?(.+)", item_raw, re.IGNORECASE)
            variant = qty_match.group(1).strip() if qty_match else "Standard"
            item_name = qty_match.group(2).strip() if qty_match else item_raw
            return [
                TypedAction(
                    intent="shop_search",
                    args={"platform": platform_name, "query": item_raw},
                    confidence=0.91,
                    description=f"Search {platform_name.title()} for '{item_raw}'",
                ),
                TypedAction(
                    intent="shop_add_to_cart",
                    args={"platform": platform_name, "item": item_name, "quantity": 1, "variant": variant},
                    confidence=0.9,
                    requires_confirmation=True,
                    description=f"Stage '{item_name}' ({variant}) in {platform_name} cart",
                ),
            ], platform_name

        # Screen understanding & screen intelligence
        if any(
            p in low
            for p in (
                "what is on my screen",
                "what's on my screen",
                "visible on my screen",
                "what options are visible",
                "explain this web page",
                "explain the web page",
                "explain this webpage",
                "explain this page",
            )
        ):
            return [TypedAction(intent="screen_explain", args={"question": clause}, confidence=0.95, description="Analyze current screen")], active_app
        if any(p in low for p in ("explain this error", "explain the error", "what does this button do")):
            return [TypedAction(intent="screen_explain", args={"question": clause}, confidence=0.94, description="Explain visible screen element")], active_app
        if "read this page" in low:
            intent = "browser_read_page" if active_app in ("chrome", "edge", "safari", "browser") else "screen_read"
            return [TypedAction(intent=intent, confidence=0.93, description="Read visible page")], active_app
        m_move_cur = re.search(r"move\s+(?:my\s+|the\s+)?(?:cursor|mouse|pointer)\s+(?:to|over|on)\s+(?:the\s+)?(.+)", clause, re.IGNORECASE)
        if m_move_cur:
            tgt = m_move_cur.group(1).strip(" ?.")
            return [
                TypedAction(
                    intent="move_cursor_to_target",
                    args={"target": tgt},
                    confidence=0.93,
                    description=f"Move cursor to '{tgt}'",
                )
            ], active_app
        m_where = re.search(r"(?:where\s+is|find)\s+(?:the\s+)?(.+?\b(?:bar|button|icon|link|field|box|menu|tab))\b", clause, re.IGNORECASE)
        if not m_where:
            m_where = re.search(r"where\s+is\s+(?:the\s+)?(.+)", clause, re.IGNORECASE)
        if m_where:
            return [
                TypedAction(
                    intent="find_target",
                    args={"target": m_where.group(1).strip(" ?.")},
                    confidence=0.91,
                    description=f"Locate '{m_where.group(1).strip(' ?.')}' on screen",
                )
            ], active_app

        # Calculator expression
        m_calc = re.search(r"calculate\s+(.+)", clause, re.IGNORECASE)
        if m_calc:
            expr = m_calc.group(1).strip()
            return [
                TypedAction(
                    intent="calculate_expression",
                    args={"expression": expr},
                    confidence=0.95,
                    description=f"Calculate {expr}",
                )
            ], active_app

        # Shopping
        m_shop = re.search(
            r"(?:search|find|browse)\s+(amazon(?:\s+india)?|swiggy\s+instamart|instamart|swiggy)\s+(?:for\s+)?(.+)",
            clause,
            re.IGNORECASE,
        )
        if m_shop:
            platform_raw = m_shop.group(1).lower()
            platform_key = "instamart" if "instamart" in platform_raw else ("swiggy" if "swiggy" in platform_raw else "amazon")
            query = m_shop.group(2).strip()
            return [
                TypedAction(
                    intent="shop_search",
                    args={"platform": platform_key, "query": query},
                    confidence=0.94,
                    description=f"Search {platform_key} for '{query}'",
                )
            ], platform_key

        m_opt = re.search(
            r"(?:select|choose|pick|add|order|put)\s+(?:the\s+)?(?:option|number|item|#)?\s*(1|2|3|4|first|second|third|fourth)(?:\s+one|\s+option|\s+item|\s+\w+)?(?:\s+(?:in|into|to)\s+(?:my\s+)?cart)?[.?]*$",
            clause,
            re.IGNORECASE,
        )
        if m_opt:
            ord_map = {"1": 1, "first": 1, "2": 2, "second": 2, "3": 3, "third": 3, "4": 4, "fourth": 4}
            idx = ord_map[m_opt.group(1).lower()]
            return [
                TypedAction(
                    intent="shop_add_to_cart",
                    args={"option_index": idx, "platform": active_app if active_app in ("amazon", "instamart", "swiggy") else "", "quantity": 1},
                    confidence=0.94,
                    requires_confirmation=True,
                    description=f"Add option #{idx} to cart",
                )
            ], active_app

        m_cart = re.search(
            r"(?:add|put)\s+(?:the\s+)?(.+?)(?:\s+for\s+delivery)?\s+(?:in|into|to)\s+(?:my\s+)?cart",
            clause,
            re.IGNORECASE,
        )
        if m_cart:
            item_phrase = m_cart.group(1).strip(" ?.")
            plat = active_app if active_app in ("amazon", "instamart", "swiggy") else ""
            if "instamart" in low:
                plat = "instamart"
            elif "swiggy" in low:
                plat = "swiggy"
            elif "amazon" in low:
                plat = "amazon"
            item_phrase = re.sub(r"\s+(?:from|on)\s+(?:swiggy\s+instamart|instamart|amazon(?:\s+india)?|swiggy)\s*$", "", item_phrase, flags=re.IGNORECASE).strip()
            return [
                TypedAction(
                    intent="shop_add_to_cart",
                    args={"item": item_phrase, "platform": plat, "quantity": 1},
                    confidence=0.92,
                    requires_confirmation=True,
                    description=f"Add '{item_phrase}' to {plat or 'active shopping'} cart",
                )
            ], plat or active_app

        # Download selected image & save in folder
        if "download the selected image" in low or "download selected image" in low:
            return [
                TypedAction(
                    intent="browser_download_selected_image",
                    args={},
                    confidence=0.88,
                    description="Download selected image",
                )
            ], active_app

        m_save_folder = re.search(r"save\s+(?:it\s+)?in\s+(?:my\s+)?([a-zA-Z0-9 _-]+?)\s+folder", clause, re.IGNORECASE)
        if m_save_folder:
            folder = m_save_folder.group(1).strip()
            return [
                TypedAction(
                    intent="file_save_as",
                    args={"folder": folder, "filename": "downloaded_asset"},
                    confidence=0.89,
                    requires_confirmation=True,
                    description=f"Save file in {folder} folder",
                )
            ], active_app

        # Save As filename
        m_save_as = re.search(r"save\s+(?:it\s+)?as\s+(.+)", clause, re.IGNORECASE)
        if m_save_as:
            filename = m_save_as.group(1).strip(" .\"'")
            return [
                TypedAction(
                    intent="file_save_as",
                    args={"filename": filename},
                    confidence=0.95,
                    requires_confirmation=True,
                    description=f"Save document as '{filename}'",
                )
            ], active_app

        # Type / write text
        m_type = re.search(r"^(?:type|write)\s+(.+)", clause, re.IGNORECASE)
        if m_type:
            text_val = m_type.group(1).strip(" \"'")
            return [
                TypedAction(
                    intent="type_text",
                    args={"text": text_val, "target_app": active_app},
                    confidence=0.95,
                    requires_confirmation=True,
                    description=f"Type '{text_val}' into {active_app or 'active app'}",
                )
            ], active_app

        # Open folder or project or app
        m_open_folder = re.search(r"^open\s+(?:my\s+)?([a-zA-Z0-9 _-]+?)\s+folder$", clause, re.IGNORECASE)
        if m_open_folder:
            folder = m_open_folder.group(1).strip()
            return [
                TypedAction(
                    intent="file_open",
                    args={"path": folder, "is_folder": True},
                    confidence=0.93,
                    description=f"Open {folder} folder",
                )
            ], active_app

        m_open_proj = re.search(r"^open\s+(?:my\s+)?([a-zA-Z0-9 _-]+?)\s+project$", clause, re.IGNORECASE)
        if m_open_proj:
            proj = m_open_proj.group(1).strip()
            return [
                TypedAction(
                    intent="file_open",
                    args={"path": proj, "is_project": True},
                    confidence=0.9,
                    description=f"Open {proj} project",
                )
            ], active_app

        # Browser navigation / tabs / search
        m_yt = re.search(r"^(?:go\s+to|open|visit)\s+youtube$", low)
        if m_yt:
            return [
                TypedAction(
                    intent="browser_open_url",
                    args={"url": "https://www.youtube.com"},
                    confidence=0.95,
                    description="Open YouTube",
                )
            ], "youtube"

        m_url = re.search(r"^(?:go\s+to|open|visit)\s+([a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/\S*)?)", clause, re.IGNORECASE)
        if m_url:
            url = m_url.group(1)
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            return [
                TypedAction(intent="browser_open_url", args={"url": url}, confidence=0.93, description=f"Open {url}")
            ], "browser"

        m_search = re.search(r"^search(?:\s+for)?\s+(.+)", clause, re.IGNORECASE)
        if m_search:
            query = m_search.group(1).strip()
            if active_app == "youtube":
                return [
                    TypedAction(
                        intent="browser_youtube_search",
                        args={"query": query},
                        confidence=0.94,
                        description=f"Search YouTube for '{query}'",
                    )
                ], active_app
            return [
                TypedAction(
                    intent="browser_search",
                    args={"query": query, "app": active_app or "chrome"},
                    confidence=0.93,
                    description=f"Search web for '{query}'",
                )
            ], active_app or "chrome"

        if "new tab" in low:
            return [TypedAction(intent="browser_new_tab", confidence=0.95, description="Open new browser tab")], active_app
        if "close tab" in low:
            return [TypedAction(intent="browser_close_tab", confidence=0.95, description="Close current tab")], active_app
        if "reopen tab" in low:
            return [TypedAction(intent="browser_reopen_tab", confidence=0.95, description="Reopen last closed tab")], active_app
        if "switch tab" in low or "next tab" in low:
            return [TypedAction(intent="browser_switch_tab", confidence=0.94, description="Switch browser tab")], active_app
        if low in ("refresh", "reload", "refresh page"):
            return [TypedAction(intent="browser_refresh", confidence=0.94, description="Refresh page")], active_app

        # File find / organize
        m_find_file = re.search(r"find\s+(?:the\s+)?(?:latest\s+)?(.+)", clause, re.IGNORECASE)
        if m_find_file and any(ext in low for ext in ("pdf", "file", "document", "folder", "downloads")):
            target = m_find_file.group(1).strip()
            return [
                TypedAction(
                    intent="file_find",
                    args={"query": target, "latest": "latest" in low},
                    confidence=0.9,
                    description=f"Find {target}",
                )
            ], active_app
        if "organize downloads" in low:
            return [
                TypedAction(
                    intent="file_organize_downloads",
                    args={},
                    confidence=0.92,
                    requires_confirmation=True,
                    description="Organize Downloads folder",
                )
            ], active_app

        # Mouse & keyboard primitives
        m_click = re.search(r"^(double\s+click|right\s+click|click)\s+(?:on\s+)?(.+)", clause, re.IGNORECASE)
        if m_click:
            kind = m_click.group(1).lower()
            target = m_click.group(2).strip()
            intent = "double_click_target" if "double" in kind else ("right_click_target" if "right" in kind else "click_target")
            return [
                TypedAction(
                    intent=intent,
                    args={"target": target},
                    confidence=0.9,
                    requires_confirmation=True,
                    description=f"{kind.title()} '{target}'",
                )
            ], active_app

        if "scroll up" in low or "scroll down" in low or low.startswith("scroll"):
            direction = "up" if "up" in low else "down"
            return [TypedAction(intent="scroll", args={"direction": direction}, confidence=0.94, description=f"Scroll {direction}")], active_app

        # Standard keyboard shortcuts (Undo / Redo / Save All / Copy / Paste / Cut / Select All)
        if re.search(r"\bundo\b", low):
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "z"]}, confidence=0.95, description="Undo last action")], active_app
        if re.search(r"\bredo\b", low):
            return [TypedAction(intent="hotkey", args={"keys": ["redo"]}, confidence=0.95, description="Redo last action")], active_app
        if re.search(r"\bsave\s+all\b", low):
            return [TypedAction(intent="hotkey", args={"keys": ["ctrl", "shift", "s"]}, confidence=0.94, description="Save all open files")], active_app
        if re.search(r"^(?:can\s+you\s+)?save(?:\s+(?:this|the\s+file|document))?[.?]*$", low):
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "s"]}, confidence=0.94, description="Save active file")], active_app
        if re.search(r"\bcopy\b", low) and "copy " not in low:
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "c"]}, confidence=0.93, description="Copy selection")], active_app
        if re.search(r"^(?:can\s+you\s+)?paste[.?]*$", low):
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "v"]}, confidence=0.93, description="Paste clipboard")], active_app
        if re.search(r"^(?:can\s+you\s+)?cut[.?]*$", low):
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "x"]}, confidence=0.93, description="Cut selection")], active_app
        if "select all" in low:
            return [TypedAction(intent="hotkey", args={"keys": ["primary", "a"]}, confidence=0.94, description="Select all")], active_app

        # Generic open app
        m_open = re.search(r"^(?:open|launch|start)\s+(.+)", clause, re.IGNORECASE)
        if m_open:
            app_name = cls._canonical_app(m_open.group(1))
            return [
                TypedAction(intent="open_app", args={"app": app_name}, confidence=0.96, description=f"Open {app_name}"),
                TypedAction(intent="wait_app_ready", args={"app": app_name}, confidence=0.96, description=f"Wait for {app_name}"),
            ], app_name

        return [], active_app

    @staticmethod
    def _canonical_app(raw: str) -> str:
        cleaned = raw.strip().lower()
        mapping = {
            "google chrome": "chrome",
            "chrome": "chrome",
            "edge": "microsoft edge",
            "microsoft edge": "microsoft edge",
            "notepad": "notepad",
            "textedit": "textedit",
            "text edit": "textedit",
            "vs code": "visual studio code",
            "vscode": "visual studio code",
            "visual studio code": "visual studio code",
            "calculator": "calculator",
            "calc": "calculator",
            "paint": "paint",
            "preview": "preview",
            "explorer": "file explorer",
            "file explorer": "file explorer",
            "finder": "finder",
        }
        return mapping.get(cleaned, raw.strip())


class IntentRouter:
    """Routes user instructions through Groq / Gemini with fallback and local NLU."""

    def __init__(
        self,
        config: DexConfig,
        secrets: SecretManager,
        permissions: PermissionManager,
        memory: ConversationMemory,
        groq: GroqClient | None = None,
        gemini: GeminiClient | None = None,
    ) -> None:
        self._config = config
        self._secrets = secrets
        self._permissions = permissions
        self._memory = memory
        self.groq = groq or GroqClient(config, secrets)
        self.gemini = gemini or GeminiClient(config, secrets)
        self.confidence = ConfidenceEvaluator(threshold=config.ai.confidence_threshold)
        self._pending_order_query: str = ""

    def route(self, instruction: str, focused_app: str = "") -> tuple[IntentResult, ConfidenceAssessment]:
        """Parse an instruction into typed actions and evaluate confidence."""
        self.confidence.threshold = self._config.ai.confidence_threshold
        cleaned = instruction.strip()
        if not cleaned:
            res = IntentResult(
                instruction=instruction,
                actions=[],
                provider="none",
                confidence=0.0,
                needs_clarification=True,
                clarification_question="Please say or type a command.",
            )
            return res, self.confidence.evaluate(res)

        # Immediate deterministic stop shortcut (zero latency)
        if cleaned.lower() in ("stop", "stop dex", "hey dex stop", "hey dex, stop", "cancel", "abort", "stop task", "stop command"):
            self._pending_order_query = ""
            res = LocalRuleIntentParser.parse(cleaned, focused_app=focused_app)
            return res, self.confidence.evaluate(res)

        # If DEX previously asked "Which platform for <item>?" and user replied with a platform name, combine them!
        effective_instruction = cleaned
        if self._pending_order_query:
            low_clean = cleaned.lower()
            chosen_plat = ""
            if "instamart" in low_clean:
                chosen_plat = "Swiggy Instamart"
            elif "amazon" in low_clean:
                chosen_plat = "Amazon"
            elif "swiggy" in low_clean:
                chosen_plat = "Swiggy"
            if chosen_plat and len(cleaned.split()) <= 6:
                effective_instruction = f"order {self._pending_order_query} from {chosen_plat}"
            self._pending_order_query = ""

        # Try configured AI providers if cloud_ai is allowed
        if self._permissions.get_state("cloud_ai") != "denied":
            providers = self._provider_order()
            for provider in providers:
                try:
                    raw_json = self._query_provider(provider, effective_instruction, focused_app)
                    parsed = self._decode_provider_json(effective_instruction, raw_json, provider)
                    if parsed is not None:
                        if parsed.needs_clarification and "platform" in parsed.clarification_question.lower():
                            m_item = re.search(r"order\s+(.+?)$", effective_instruction, re.IGNORECASE)
                            if m_item:
                                self._pending_order_query = m_item.group(1).strip(" .?")
                        return parsed, self.confidence.evaluate(parsed)
                except Exception as exc:
                    logger.warning("AI provider '%s' failed, trying fallback: %s", provider, exc)

        # Local multilingual NLU fallback (also works offline)
        local_res = LocalRuleIntentParser.parse(effective_instruction, focused_app=focused_app)
        if local_res.needs_clarification and "platform" in local_res.clarification_question.lower():
            m_item = re.search(r"^(?:can\s+you\s+)?order\s+(.+)$", effective_instruction, re.IGNORECASE)
            if m_item:
                self._pending_order_query = m_item.group(1).strip(" .?")
        return local_res, self.confidence.evaluate(local_res)

    def answer_conversation(self, query: str) -> tuple[str, str]:
        """Generate a conversational response via Groq -> Gemini -> helpful offline fallback."""
        lang_code = self._config.general.language
        lang_names = {"kn": "Kannada (ಕನ್ನಡ)", "hi": "Hindi (हिंदी)", "en": "English"}
        lang_hint = (
            f" Always respond naturally in {lang_names[lang_code]}."
            if lang_code in lang_names and lang_code != "en"
            else ""
        )
        sys_msg = f"You are DEX, a concise friendly desktop assistant.{lang_hint}"
        if self._permissions.get_state("cloud_ai") != "denied":
            history = self._memory.recent_messages(limit=8)
            for provider in self._provider_order():
                try:
                    if provider == "groq" and self.groq.is_configured:
                        msgs = [{"role": "system", "content": sys_msg}]
                        msgs.extend(history)
                        msgs.append({"role": "user", "content": query})
                        return self.groq.chat_completion(msgs), "groq"
                    if provider == "gemini" and self.gemini.is_configured:
                        return self.gemini.generate_text(query, system_instruction=sys_msg), "gemini"
                except Exception as exc:
                    logger.warning("Conversational AI fallback from %s: %s", provider, exc)
        if lang_code == "kn":
            return (
                f"ನಿಮ್ಮ ಮಾತು '{query}' ಕೇಳಿಸಿತು. ಕನ್ನಡದಲ್ಲಿ ನಾನು ಸಹಾಯ ಮಾಡಲು ಸಿದ್ಧನಿದ್ದೇನೆ!",
                "local_fallback",
            )
        return (
            f"I heard '{query}'. Cloud AI providers are currently offline or unconfigured, "
            "but desktop control, notes, alarms, reminders, file search, and local commands are ready.",
            "local_fallback",
        )

    def _provider_order(self) -> list[str]:
        primary = self._config.ai.primary_provider
        other = "gemini" if primary == "groq" else "groq"
        order = [primary]
        if self._config.ai.fallback_enabled:
            order.append(other)
        return order

    def _query_provider(self, provider: str, instruction: str, focused_app: str) -> str:
        lang_code = self._config.general.language
        lang_names = {"kn": "Kannada (ಕನ್ನಡ)", "hi": "Hindi (हिंदी)", "en": "English"}
        lang_label = lang_names.get(lang_code, lang_code)
        context_note = (
            f"Active assistant language: {lang_code} ({lang_label}).\n"
            f"Currently focused app: {focused_app or 'none'}.\n"
            f"User instruction: {instruction}"
        )
        if provider == "groq":
            if not self.groq.is_configured:
                raise RuntimeError("Groq not configured")
            msgs = [{"role": "system", "content": _SYSTEM_PROMPT}]
            msgs.extend(self._memory.recent_messages(limit=6))
            msgs.append({"role": "user", "content": context_note})
            return self.groq.chat_completion(msgs, json_mode=True)
        if provider == "gemini":
            if not self.gemini.is_configured:
                raise RuntimeError("Gemini not configured")
            return self.gemini.generate_text(context_note, system_instruction=_SYSTEM_PROMPT, json_mode=True)
        raise RuntimeError(f"Unknown provider: {provider}")

    @staticmethod
    def _decode_provider_json(instruction: str, raw_text: str, provider: str) -> IntentResult | None:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        data = json.loads(cleaned)
        if not isinstance(data, dict):
            return None

        actions: list[TypedAction] = []
        for item in data.get("actions", []):
            if not isinstance(item, dict):
                continue
            intent = str(item.get("intent", "")).strip()
            if intent not in SUPPORTED_INTENTS:
                logger.warning("Rejected unsupported model intent: %s", intent)
                continue
            args = item.get("args", {})
            if not isinstance(args, dict):
                args = {}
            args = IntentRouter._normalize_action_args(intent, args)
            if intent == "press_key" and not str(args.get("key", "")).strip():
                continue
            conf = float(item.get("confidence", 0.85))
            actions.append(
                TypedAction(
                    intent=intent,
                    args=args,
                    confidence=max(0.0, min(1.0, conf)),
                    description=str(item.get("description", intent)),
                )
            )

        reply_text = str(data.get("reply_text", "")).strip()
        needs_clarification = bool(data.get("needs_clarification", False))
        if not actions and not needs_clarification:
            if reply_text:
                actions.append(
                    TypedAction(
                        intent="conversation",
                        args={"query": instruction, "direct_reply": reply_text},
                        confidence=0.92,
                        description="Respond conversationally",
                    )
                )
            else:
                return None

        min_conf = min((a.confidence for a in actions), default=0.5)
        return IntentResult(
            instruction=instruction,
            actions=actions,
            provider=provider,
            confidence=min_conf,
            language=LocalRuleIntentParser._detect_language(instruction),
            reply_text=reply_text,
            needs_clarification=needs_clarification,
            clarification_question=str(data.get("clarification_question", "")),
        )

    @staticmethod
    def _normalize_action_args(intent: str, raw_args: dict[str, Any]) -> dict[str, Any]:
        args = dict(raw_args)
        if intent in ("open_app", "wait_app_ready", "close_app"):
            if not args.get("app"):
                for alias in ("app_name", "application", "name", "target"):
                    if args.get(alias):
                        args["app"] = str(args[alias])
                        break
        elif intent == "shop_add_to_cart":
            if not args.get("item"):
                for alias in ("product", "title", "name", "query"):
                    if args.get(alias):
                        args["item"] = str(args[alias])
                        break
            raw_qty = args.get("quantity", 1)
            if isinstance(raw_qty, str) and not raw_qty.strip().isdigit():
                if not args.get("variant") or args.get("variant") == "Standard":
                    args["variant"] = raw_qty.strip()
                args["quantity"] = 1
        elif intent in ("browser_youtube_play", "browser_youtube_search", "browser_search"):
            if not args.get("query"):
                for alias in ("song", "video", "term", "title", "q"):
                    if args.get(alias):
                        args["query"] = str(args[alias])
                        break
        elif intent == "set_language":
            raw_lang = str(args.get("language", args.get("lang", "en"))).strip().lower()
            lang_aliases = {"english": "en", "hindi": "hi", "kannada": "kn"}
            args["language"] = lang_aliases.get(raw_lang, raw_lang)
        return args
