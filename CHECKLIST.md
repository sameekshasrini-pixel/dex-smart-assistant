# DEX Development Checklist

## Phase 1 — Foundation
- [x] Project directory structure (`dex/`, `tests/`, `assets/`)
- [x] Typed configuration system covering all 10 settings domains
- [x] Secure credential manager (`keyring` + env fallback + secret redaction)
- [x] SQLite storage & schema migrations (settings, permissions, audit logs, history, productivity tables)
- [x] Cross-platform OS adapter (`platforms/base.py`, `windows/`, `macos/`)
- [x] Structured rotating logging with secret masking
- [x] Application lifecycle manager & emergency stop state
- [x] PySide6 Main Dashboard (identity, status indicators, conversation panel, task history, quick actions)
- [x] 10-page Settings interface wired to live config & secrets
- [x] Permissions Centre & Audit Log viewer
- [x] Floating translucent 9-state overlay foundation (always-on-top, non-focus-stealing, draggable)
- [x] `README.md`, `.env.example`, `requirements.txt`, `pyproject.toml`
- [x] Phase 1 acceptance tests executed & passing on local Python 3.12+ runtime

## Phase 2 — Voice System
- [x] Microphone enumeration, selection, and calibration
- [x] Silero VAD & speech endpoint detection
- [x] Speech gating & OS-isolated echo cancellation
- [x] "Hey DEX" local wake-word engine
- [x] Hybrid speech recognition (Faster-Whisper/Whisper.cpp local + cloud fallback)
- [x] English, Hindi, Kannada & code-switching support
- [x] Fish Audio, Edge TTS & OS TTS fallback
- [x] Live floating popup streaming integration
- [x] Phase 2 acceptance tests passing

## Phase 3 — AI Brain & Intent Engine
- [x] Groq client (`openai/gpt-oss-20b` configurable)
- [x] Google Gemini client & provider fallback
- [x] Typed action schema & intent router
- [x] Confidence thresholds & clarification workflow
- [x] Conversation memory
- [x] Phase 3 acceptance tests passing

## Phase 4 — Computer-Use Engine
- [x] Non-blocking screen capture
- [x] Gemini Vision screen understanding & visual target detection
- [x] Windows UIA & macOS Accessibility integration
- [x] Mouse & keyboard controls with OS modifiers
- [x] Installed app discovery & launcher
- [x] Browser controller & shortcuts
- [x] Phase 4 acceptance tests passing

## Phase 5 — Multi-Step Compound Automation
- [x] Compound command parser & TaskPlanner
- [x] Sequential TaskExecutor with app focus tracking
- [x] Confirmation checkpoints & recovery without duplicate work
- [x] Dry-run mode & global Stop ("Hey DEX, stop")
- [x] Phase 5 acceptance tests passing

## Phase 6 — Productivity Suite
- [x] Notes (CRUD, search, export)
- [x] Alarms & Reminders (persistent scheduler)
- [x] Weather & Date/Time
- [x] Safe File Operations with confirmations
- [x] Phase 6 acceptance tests passing

## Phase 7 — Shopping & Ordering Assistant
- [x] Amazon India search & comparison
- [x] Swiggy Instamart grocery search & comparison
- [x] Swiggy restaurant & dish search
- [x] Explicit cart confirmation gate (zero auto-checkout/payment)
- [x] Phase 7 acceptance tests passing

## Phase 8 — Polish & Release
- [x] UI/UX polish (confirmation overlay/banner, productivity view, thread-safe voice bridge)
- [x] Error recovery hardening
- [ ] Windows & macOS packaging (PyInstaller / macOS `.app` bundle)
- [ ] Cross-platform live hardware verification on physical macOS machine
