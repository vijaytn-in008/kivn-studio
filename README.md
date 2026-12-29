# Kivn Studio

A **browser-first, multi-account, zero-mandatory-API-key**, semi-autonomous AI content production studio designed for low-resource hardware (Debian 13, Intel i3, 8 GB RAM).

> **Status:** Complete V2 pipeline implemented — **53/53 automated backend tests passing**, production React SPA built and served directly from FastAPI (`http://127.0.0.1:8000`). All local media, SQLite DB, and browser profiles stay strictly inside `storage/` (`0700`, gitignored).

---

## Key Features

### 1. Browser-First, Multi-Account Runtime (Zero API Keys)
- Runs **ChatGPT**, **Gemini**, **Claude**, **Google Flow**, **Google Flow Music**, and **YouTube Studio** through isolated persistent Playwright Chromium profiles (`storage/browser_profiles/acct_<key>/`, `0700`).
- **One profile active at a time** to protect 8 GB RAM; switching profiles flushes cookies cleanly to disk.
- Strict backend-enforced **site allowlists** (`HTTP 403` on disallowed sites), per-account roles (`yt_channel`, `script_writer`, `content_researcher`, `video_generator`, `music_generator`), and a 1-click **Free RAM** button.

### 2. Channel Brain & Reusable Assets (Strictly `channel_id`-Scoped)
- **Channel Bible**, **Visual Kit** (verbatim character lock, 5 base layout slots, environment/body/props/logo prompt slots + direct upload/replace/delete), **Domain Library**, **Voice Kit**, **Music Library**, **Memory**, and **Analytics** — completely isolated per channel.
- **Emotions & Expressions Pack:** 10 seeded monochrome plain-English character expression cards (`angry`, `sad`, `grief`, `relaxed_relief`, `high_dopamine`, `frustration`, `tired`, `little_happy`, `surprised`, `excitement`) with ChatGPT Images (`0 cr`) generation that auto-attaches your approved `front_standing` reference image.
- **Per-Task AI & Account Routing:** Choose Primary Agent, Primary Account, Fallbacks, and linked **YouTube Studio** creator account per stage (`research`, `creative`, `script`, `visual`, `thumbnail`, `video`, `music`, `seo`, `youtube`).
- **Bring Your Own Research Importer:** Paste text or upload `.md`, `.txt`, `.pdf`, `.docx`, or links; classify, resolve conflicts, and save only what you accept.
- **Viral Shorts Research Pipeline:** Browser-first YouTube Shorts research & synthesis (never fabricates unverified views/dates) with 1-click **Promote to Gate 1**.

### 3. Two-Gate Production Packet & Duplicate Prevention
- **Gate 1 (Pre-Generation):** Single review screen for concept, script, 4–6 scenes (`<= 48` Flow credit cap), `google_flow` / `0-credit` diagram / local meme mix, biomechanics, camera angle matrix, **per-scene `Emotion` & `Intensity` selectors**, narration-to-seconds timing fit (`2.3–2.5 wps + 0.35s` breath buffer), thumbnail prompt, SEO package, and mandatory safety checkbox.
- **Gate 2 (Post-Edit):** Rendered video preview, named automated QA badges, ChatGPT monochrome thumbnail preview, Physical Follow-Along Check, and YouTube Altered/Synthetic Content disclosure. Editing approved items automatically reopens the gate.
- **Duplicate & Already-Covered Prevention:** Injects an explicit **`ALREADY COVERED / PUBLISHED`** exclusion block before research runs, filters duplicate/already-published ideas during import, returns `HTTP 409 DUPLICATE_PROJECT` on duplicate create/promote, and provides safe 2-step **Delete Project**.

### 4. Kokoro Audio-First, Flow Music & Multi-Track FFmpeg Editor
- **Audio-First Pipeline:** On Gate 1 approval, Kokoro TTS runs sequentially on CPU (`am_onyx`, `am_michael`, `am_fenrir`, `am_adam`), cleans numbers/pronunciations, caches per-scene WAVs, adjusts speed safely, and writes `timing.json`.
- **Silent Flow Queue:** Automatically strips speech cues from Flow prompts when Kokoro narrates, injects plain-English emotion cues + approved emotion portrait references, tracks active vs wait time, captures Playwright/Downloads files safely (`.crdownload` guard, magic-byte image vs video routing), and prevents duplicate/wrong-clip browser caching (`Cache-Control: no-store`).
- **Google Flow Music Add-On:** Opens Flow Music with an instrumental prompt for manual generation and auto-captures tracks into the reusable Music Library.
- **Configurable FFmpeg Engine & Visual Timeline Editor:** Per-channel `editing_profile_json` and `audio_profile_json`, `crop_fill`/`brand_frame`/`blur_bg`/`split_stack`, optional `hue=s=0` greyscale inserts, editorial Pillow top HUD bar with non-overlapping logo masthead, `sidechaincompress` ducking + `-14 LUFS` normalization, sharp `1080×1920` `.ass` captions, smooth `setpts` clip-to-narration sync, top preview monitor, trim/split/duplicate, and lossless HD PNG frame export.

### 5. Private-First YouTube Publishing & Analytics Loop
- Chained **`Approve Public Publish & Open Studio`** gate (consent + exact `PUBLISH PUBLIC` phrase) opens your linked `youtube_main` YouTube Studio account with MP4, thumbnail, title, description, audience setting, and tags filled in — **stopping safely before YouTube's final Publish click**.
- Includes **`Open & Upload in YouTube Studio`** and **`Revert to UPLOAD_READY`** controls on approved projects, plus real nullable Analytics snapshots (manual entry / CSV import, zero fabricated metrics) and Knowledge Base learning loop.

---

## Quick Start

### 1. Backend Setup
```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cp .env.example .env   # optional; defaults work out of the box
```

### 2. Frontend Build (recommended on 8 GB RAM)
Serving the built SPA directly from FastAPI avoids keeping a Vite dev server in memory:
```bash
cd frontend
npm install
npm run build
cd ..
```

### 3. Run Kivn Studio
```bash
./scripts/start.sh
```
Open **http://127.0.0.1:8000** in your browser.

### 4. One-Time Manual Account Login
1. Go to **Browser Sessions** and create/configure your isolated accounts (e.g., `primary`, `fall_back_account`, `youtube_main`).
2. Click **Launch Profile**, sign in manually to ChatGPT, Gemini, Claude, Google Flow, Google Flow Music, and YouTube Studio.
3. Click **Verify** on each row. Cookies persist strictly inside `storage/browser_profiles/` (gitignored).

### 5. Running Tests
```bash
.venv/bin/pytest -q backend/tests
```
Latest verified run: **`53 passed, 1 warning`**.

---

## Directory Layout
- `backend/app/` — FastAPI routes, SQLAlchemy models, `brain_service.py`, `packet_service.py`, `audio_first_service.py`, `inbox_service.py`, modular adapters (`chatgpt`, `gemini`, `claude`, `google_flow`, `flow_music`, `youtube_studio`, `youtube_research`, `image_gen`, `tts`, `video_editor`).
- `backend/tests/` — Automated backend & E2E test suites (`53 passed`).
- `frontend/src/` — React 18 + Vite 6 + TypeScript (**Obsidian Studio** design system).
- `docs/` — [pending-log.md](docs/pending-log.md), [manual-test-log.md](docs/manual-test-log.md), [architecture.md](docs/architecture.md), [database-schema.md](docs/database-schema.md), [user-guide.md](docs/user-guide.md).
- `scripts/` — Startup script (`start.sh`).
- `storage/` — *(gitignored, `0700`)* SQLite DB, persistent Chromium profiles, renders, audio cache, and uploaded assets.

## Safety & Privacy Rules
- Zero mandatory API keys and zero CLI AI tools.
- Never stores passwords or bypasses CAPTCHAs/2FA/rate limits.
- Human approval required at Gate 1, Gate 2, and YouTube Studio's final **Publish** click.
- Single-worker sequential execution (`concurrency=1`) with RAM guardrails for 8 GB systems.
