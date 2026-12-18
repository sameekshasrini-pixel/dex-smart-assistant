# DEX — Personal AI Desktop Assistant

**DEX** is a cross-platform (**Windows 10/11** and **macOS 13+**), voice-first personal AI desktop assistant built with **Python 3.12+** and **PySide6**. It combines wake-word voice control, multilingual speech & AI reasoning (English, Hindi, Kannada), screen intelligence, desktop/browser automation, local productivity tools, and an interactive, checkout-safe shopping assistant.

---

## Key Features

### 1. Voice Control & Multilingual Support (English, Hindi, Kannada)
- **Wake-Word & Push-to-Talk:** Say **`"Hey DEX"`** (with phonetic tolerance), click **Hold to Talk**, or type commands directly in the Dashboard.
- **Hybrid Speech-to-Text (STT):** Uses local `faster-whisper` alongside cloud STT (**Groq `whisper-large-v3-turbo`** & **Google Gemini Multimodal Audio**) for accurate English, Hindi (`हिंदी`), Kannada (`ಕನ್ನಡ`), and code-switched speech.
- **Voice Output (TTS):** Supports **Fish Audio** (with custom voice `reference_id` + free `s2.1-pro-free` fallback), **Edge TTS** (`en-IN`, `hi-IN`, `kn-IN`), and OS native speech, reading full multi-sentence responses aloud without 2-line cutoffs.
- **Audio Hygiene:** Noise-floor calibration, VAD endpointing, and acoustic echo suppression so DEX does not trigger on its own voice.

### 2. Interactive Checkout-Safe Shopping Assistant
- **Platform Selection & Memory:** If you say `"Order Samsung phone"` without naming a site, DEX asks whether you want **Amazon India**, **Swiggy Instamart**, or **Swiggy**, remembers your item, and proceeds when you reply (`"Amazon"`).
- **Search -> Show Options -> Pick -> Add to Cart:**
  - **Amazon India:** Drives Chrome/Edge via Playwright, searches products, lists options with prices, and clicks **Add to Cart**.
  - **Swiggy Instamart & Swiggy:** Drives your signed-in Chrome browser (DPI-aware UIA + Gemini Vision), searches your item (e.g., `carrots`, `paneer`), lists visible options, lets you pick (`"select option 2"` / item name), clicks **`ADD` / `+`**, and automatically handles pack-size/customization popups.
- **Strict Safety Boundary:** Always asks confirmation before adding to cart and **strictly blocks automated checkout or payment**.

### 3. Computer Use, Calculator & Screen Intelligence
- **Real Calculator Automation:** Opens/focuses Calculator and sends real keypad inputs so calculations (e.g., `"Open Calculator and calculate 50 + 50"`) appear in Calculator's History.
- **Screen Reading & Visual Targeting:** `"What is on my screen?"` or `"Explain this web page"` captures the desktop (using Gemini Vision + Accessibility fallback). `"Find the search bar"`, `"Where is the save button?"`, `"Move cursor to ..."`, and confirmed `"Click ..."` work across DPI-scaled screens.
- **Screenshots:** `"Take a screenshot"` saves PNG files directly into your OS `Pictures/Screenshots` folder (respecting Windows OneDrive Known Folders).

### 4. Media, Browser & Keyboard Controls
- **Media Playback:** `"Play Chikni Chameli on YouTube"`, `"Pause the song"`, `"Stop the music"`, `"Next song"`, `"Previous song"` (uses hardware media keys instead of closing browser tabs).
- **System Volume:** `"Increase my volume"`, `"Reduce my volume to the lowest level"`, `"Set volume to 50%"`, `"Mute"`.
- **Browser & Editing Shortcuts:** `"New tab"`, `"Close tab"`, `"Reopen tab"`, `"Next tab"`, `"Refresh"`, `"Go back"`, `"Scroll down"`, `"Scroll up"`, `"Undo"`, `"Redo"`, `"Copy"`, `"Paste"`, `"Cut"`, `"Select all"`, `"Save"`, `"Save all"`, and `"Open Notepad, type ..."`.

### 5. Local Productivity & Safe File Operations
- Persistent SQLite-backed **Notes**, **Alarms**, **Reminders**, **Weather**, and **Date/Time** queries.
- **Safe File Ops:** `"Find the latest pdf in Downloads"` and confirmed `"Organize Downloads"`.

### 6. Built-In Safety & Control
- **Stop Any Running Task Instantly:** Click **`STOP DEX (Ctrl+Shift+X)`**, click the **`×`** button on the floating top overlay, press **`Ctrl+Shift+X`**, or say **`"Stop DEX"`**.
- **Dry-Run Mode:** Toggle **`Dry-Run: On` / `Dry-Run: Off`** on the Dashboard to preview planned steps safely without executing OS/browser actions.
- **Permissions & Audit Log:** Granular per-capability gates (`cloud_ai`, `cloud_speech`, `screen_capture`, `keyboard_mouse`, `browser_automation`, `shopping_cart`, etc.) and redacted audit logging.

---

## Prerequisites (Another Laptop)

- **OS:** Windows 10/11 or macOS 13+
- **Python:** Python **3.12+** installed and added to `PATH`
- **Browser:** **Google Chrome** or **Microsoft Edge** installed
- **Microphone & Speakers:** Required for voice wake-word and TTS replies (text commands work without a mic)
- **API Keys (Optional but Recommended):**
  - **Groq API Key** (`GROQ_API_KEY`) — fast intent routing & Whisper cloud STT
  - **Google Gemini API Key** (`GEMINI_API_KEY`) — screen vision, UI targeting, Kannada STT, and AI fallback
  - **Fish Audio API Key** (`FISH_AUDIO_API_KEY`, optional) — custom neural TTS voices (otherwise Edge TTS works free with no key)
  - **OpenWeather API Key** (`OPENWEATHER_API_KEY`, optional) — live weather queries

---

## Step-by-Step Setup & Installation

### Step 1: Clone the Repository
```bash
git clone <YOUR_GITHUB_REPO_URL>
cd dex
```

### Step 2: Create Virtual Environment & Install Dependencies

#### Windows (PowerShell)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
```
*(If PowerShell blocks `Activate.ps1`, you can run commands directly with `.\.venv\Scripts\python.exe` without activating.)*

#### macOS (Terminal)
```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
```

### Step 3: Configure API Keys (Two Options)

**Option A — Via `.env` file (recommended before first launch):**
```powershell
# Windows PowerShell
Copy-Item .env.example .env
```
```bash
# macOS / Linux
cp .env.example .env
```
Open `.env` and fill in your keys (`GROQ_API_KEY=...`, `GEMINI_API_KEY=...`, etc.). `.env` is ignored by `.gitignore` so your keys stay private.

**Option B — Inside the DEX UI:**
Launch DEX, open **Settings -> AI Providers**, paste your Groq / Gemini / Fish Audio / OpenWeather keys, and click **Save Settings** (stored securely in Windows Credential Manager / macOS Keychain via `keyring`).

---

## How to Run & Start Using DEX

### 1. Launch the Desktop App
From a standalone **Windows PowerShell** or **macOS Terminal**:
```powershell
# Windows
.\.venv\Scripts\python.exe -m dex.app.main
```
```bash
# macOS
python -m dex.app.main
```
*(On macOS, grant Microphone, Accessibility, and Screen Recording permissions when prompted in System Settings.)*

For a quick headless startup self-check (without opening GUI windows):
```bash
python -m dex.app.main --check
```

### 2. First-Time Checklist in the App
1. **Check Dry-Run Mode:** Make sure the Dashboard button reads **`Dry-Run: Off`** so actions execute for real.
2. **Arm the Microphone (optional):** Click **`Arm Microphone`** to start wake-word listening (`"Hey DEX"`), or click **`Hold to Talk`**, or type commands into the bottom command bar.
3. **First Shopping Run on Swiggy Instamart:** Keep Google Chrome signed in to Swiggy Instamart with your delivery location already set once.

### 3. Example Commands to Try
- **Calculator:** `"Open Calculator and calculate 50 + 50"`
- **Shopping (Platform Prompt):** `"Order Samsung phone"` -> reply `"Amazon"`
- **Shopping (Instamart Selection):** `"Can you order carrots from Swiggy Instamart?"` -> `"select option 2"` -> click **Approve**
- **Screen Vision:** `"What is on my screen?"` or `"Take a screenshot"`
- **Media & Browser:** `"Play Chikni Chameli on YouTube"`, `"Pause the song"`, `"New tab"`, `"Scroll down"`
- **Multilingual:** `"Can you switch to Kannada?"`, `"Switch to Hindi"`, `"Switch to English"`
- **Productivity:** `"Take a note: Buy groceries"`, `"Set an alarm for 7 AM"`, `"Remind me to submit the report tomorrow at 10 AM"`
- **Stop Anytime:** Click **`STOP DEX (Ctrl+Shift+X)`**, click **`×`** on the floating popup, press **`Ctrl+Shift+X`**, or say **`"Stop DEX"`**.

---

## Running Tests

```powershell
# Windows PowerShell (headless Qt)
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v
```
```bash
# macOS
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## Packaging (Windows & macOS)

Install PyInstaller in your virtual environment, then run the cross-platform build script using [`packaging/dex.spec`](packaging/dex.spec):

```powershell
# Windows (creates dist\DEX\DEX.exe; add --onefile for single-EXE dist\DEX.exe)
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe packaging\build.py --clean --check
```
```bash
# macOS (creates dist/DEX.app bundle with Privacy Info.plist entries)
python -m pip install pyinstaller
python packaging/build.py --clean --check
```

---

## Architecture & Security

```text
dex/
├── app/          # Entrypoint, lifecycle, configuration, secret-redacting logging
├── ui/           # PySide6 dark glassmorphism dashboard, settings, permissions, floating overlay
├── platforms/    # OS adapters, DPI-aware UIA / AX inspection, audio backends (Windows & macOS)
├── storage/      # Thread-safe SQLite database and task/conversation history
├── security/     # OS keyring secrets, permission gates, audit trail
├── voice/        # Wake word, VAD, AEC/gating, hybrid local/cloud STT, Fish/Edge/OS TTS
├── ai/           # Groq & Gemini clients, typed action schema, confidence & fallback router
├── computer/     # Screen capture, Gemini Vision, UIA/AX target detection, mouse/keyboard/system
├── automation/   # Multi-step task planner, executor, confirmations, recovery
├── browser/      # Browser tab/navigation controls & YouTube/web search
├── productivity/ # Notes, alarms, reminders, weather, safe file operations
└── shopping/     # Amazon India, Swiggy Instamart, Swiggy (checkout-safe)
```

- **No hardcoded secrets:** Keys live in OS keyring or your local `.env` and are automatically redacted from logs.
- **No arbitrary shell execution or auto-payment:** Only typed, allowlisted intents are executed, destructive/cart actions require explicit confirmation, and checkout/payment is strictly blocked.
