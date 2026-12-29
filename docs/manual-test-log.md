# Kivn Studio — Manual Visual Test Log & How-to-Use Guide

> **Updated after every completed milestone alongside [pending-log.md](pending-log.md).**
> **Current build:** Through **V2 Phase 4 (Kokoro Audio-First, Flow Music & Paper-Sketchbook Auto-Edit)** • **Automated tests:** `41/41 passed` • **Dashboard:** `http://127.0.0.1:8000` • **Git:** disabled (`no .git`).

---

## How Kivn Studio Works (Quick Mental Model)

1. **Zero API Keys, Browser-First:** AI and publishing tasks run inside your own authenticated websites (`chatgpt.com`, `gemini.google.com`, `claude.ai`, `flow.google.com`, `studio.youtube.com`) via persistent Chromium profiles on disk.
2. **One Profile at a Time (8 GB RAM Safe):** Switching from `Account 1 — Primary` to `Account-2 calkith yt channel` cleanly **closes Window 1** (all cookies stay saved on disk!) and opens Window 2. You **do not** sign out or re-login each time.
3. **Hard Backend Guardrails:**
   - Unchecked sites on an account return **HTTP `403`** (impossible to bypass accidentally).
   - **`YT Channel`** role allows **only 1 account** at a time (HTTP `409` unless explicitly reassigned).
   - **5 human approval gates** return **HTTP `409`** until signed by a human.
   - Calisthenics scripts require ticking the **form-verification checkbox**.
   - Flow scenes **never** become `COMPLETED` until an actual clip passes **`ffprobe`**.
   - RAM guardrail warns at **82%** and defers heavy tasks at **92%**.
4. **Local Privacy:** Everything lives in `storage/` with `0700` permissions (user-only). Zero external CDNs, zero telemetry, zero Git repo.

---

## Visual Manual Test Checklist

Use this checklist in your browser at **`http://127.0.0.1:8000`**. Mark `[x]` as you verify each item.

### A. Workstation Shell & Navigation (Obsidian Studio)
- [ ] **Colors & layout:** Background is deep Obsidian (`#090A0C`), panels are Carbon/Graphite (`#101216`/`#171A1F`), accent is restrained Ice Blue (`#8299B5`), text is crisp Ivory (`#F1F0ED`). No broken wrapping or cut-off buttons on your laptop screen.
- [ ] **Collapsible sidebar:** Click the `<` arrow beside `KIVN STUDIO`. Refresh the page — collapsed state stays remembered. Click `>` to expand.
- [ ] **Command Palette (`Ctrl+K`):** Press `Ctrl+K`, type `manual` or `flow`, navigate with `↑`/`↓`, press `Enter` to jump, press `Esc` to close.
- [ ] **Quick Create (`+ New`):** Click `+ New` in the top-right bar and confirm all 5 menu actions open the right screen.
- [ ] **Breadcrumbs & Recent Projects:** Open a project workspace → confirm topbar shows `Kivn Studio / Projects / <Title> / <Tab>` and the project appears under **RECENT** in the sidebar.
- [ ] **Operations Manual:** Go to **Settings → Operations Manual** and confirm all 6 reference cards display clearly.

### B. Multi-Account Profiles, Roles & Site Allowlists
- [ ] **Open `Browser Sessions`:** Confirm both `Account 1 — Primary` (`primary`) and `Account-2 calkith yt channel` (`youtube_main`) are listed.
- [ ] **Role editing (Singleton check):**
  1. Click **Edit** on `youtube_main` → check **YT Channel (1 account max)**, uncheck the other 3 roles → **Save Changes**.
  2. Confirm `YT Channel (1 max)` amber badge appears on `youtube_main`.
  3. Try clicking **Edit** on `primary` → check **YT Channel** → click **Save Changes** *without* ticking the reassign checkbox → confirm warning blocks reassignment (**HTTP 409**).
- [ ] **Allowlist enforcement:** Confirm `YouTube Studio` is **unchecked** on `primary` and **only `YouTube Studio`** is checked on `youtube_main`.
- [ ] **Default route star:** On `primary`, click **`☆`** beside **Claude** if you want it marked **`★ Default`**.
- [ ] **Per-row Verify (`↻`) button:** On any allowed site row, click the **`↻`** button beside the **Open** icon → verify it checks that single site and updates the badge.
- [ ] **Screenshot viewer:** Click the camera icon on a verified service row in the bottom **Persistent Authenticated Browser** section → confirm screenshot modal opens cleanly.
- [ ] **Persistence check (no re-login):** Click **Launch Profile** on `primary`, confirm your tabs are still signed in → then click **Launch Profile** on `youtube_main`, confirm YouTube Studio opens already signed in (`Channel dashboard - YouTube Studio`) without re-entering credentials!
- [ ] **Free RAM button:** Go to **Overview → System Status** → click **Free RAM** while Chromium is open → confirm browser closes cleanly, logins remain saved, and a toast shows `RAM before % → after %`.

### C. Channels (Fresh Setup, Edit, Linked Account, Delete)
- [ ] **View channels:** Go to **Settings → Channels** → confirm `Daily Form Lab (Draft Placeholder)` and `Calkith Training` appear with accurate project/idea counts.
- [ ] **Edit & Link YT Account:** Click **Edit** on **`Calkith Training`** → choose **`Account-2 calkith yt channel (youtube_main)`** in **Linked YT Account** → add `@handle` if ready → **Save Changes**.
- [ ] **Open Studio (Linked only):** Click **Open Studio** on `Calkith Training` → verify YouTube Studio opens strictly in `youtube_main`.
- [ ] **Safe Delete:** Optionally click **Delete** on the placeholder `Daily Form Lab` channel → confirm the two-step warning shows project/idea count and explains that disk files in `storage/channels/` are preserved.

### D. Prompt 2 — Content Intelligence (Research, Ideas, Scripts & Reviews)
- [ ] **Research Brief:** Open **Projects → Research Briefs** → create a brief with topic, source URL, beginner problems, and hooks → verify it appears in the saved list with timestamp.
- [ ] **Permitted URL Fetch:** Enter a public `https://` article URL and click **Fetch** → confirm summary excerpt populates without bypassing logins/CAPTCHAs.
- [ ] **Creative Director:** Open **Projects → Ideas & Creative Direction** → click **Build Prompt from Research** → click **Copy** (or **Run in ChatGPT Browser**) → paste JSON response and click **Import Scored Concepts** → confirm `RECOMMENDED` badge and 6-factor scores appear.
- [ ] **Promote Idea:** Click **Promote** on any idea → confirm a new project is created and appears under **Deliverables**.
- [ ] **Scriptwriter & Version Diff:** Open a project workspace → **Script** tab:
  1. Click **Build Scriptwriter Prompt** → Copy or **Run in ChatGPT Browser**.
  2. Save a script version (paste JSON or fill fields) → verify new `v1` appears.
  3. Click **Edit (New Version)**, modify the hook, save → verify `v2` is created and `v1` stays intact.
  4. Use **Compare Script Versions** (`v1 vs v2`) → verify unified diff displays exact changed lines.
- [ ] **Safety Gate:** On a calisthenics script, try clicking **Approve Script** *without* checking the form-verification checkbox → confirm warning blocks approval. Tick the checkbox → **Approve Script** → confirm stage advances to `SCRIPT_APPROVED` and artifact is saved under `storage/projects/<id>/scripts/`.
- [ ] **Reject with Instructions:** On a draft/reviewed script, enter feedback and click **Reject** → confirm project returns to `SCRIPT_DRAFT`.

### E. Prompt 3 — Visual Direction & Reusable Assets Library
- [ ] **Create Consistency Profile:** Go to **Asset Library** → fill Name + Type (`Character Profile`) + Description + keep **Preserve as reusable** checked → **Save Consistency Profile**.
- [ ] **Upload Reference Image:** Choose a real `.png`/`.jpg` file + name → **Upload Reference Asset** → confirm **live image thumbnail** renders inside the asset card.
- [ ] **Approve / Reject / Replace:** Click **Approve** (badge turns green `APPROVED`), try **Reject**, then use **Replace** with another image → confirm version increments (`v2`) and resets to `PENDING`.
- [ ] **Visual Director Shot List:** Open a project workspace → **Visual assets** tab → click **Build Shot-List Prompt** → confirm your approved reusable asset UID (e.g. `ASSET-CHAR-...`) is automatically injected into the prompt!
- [ ] **Import Shot List / Manual Scene:** Add a manual scene or paste JSON shot list → confirm it appears in the **Scene Breakdown** table and writes `storage/projects/<id>/visual_plans/visual_plan.md`.

### F. Prompt 4 — Google Flow Production Adapter
- [ ] **Open `Production` tab** inside a project workspace with at least 1 scene.
- [ ] **Export Manual Pack:** Click **Export Manual Pack** → confirm toast shows `storage/projects/<id>/flow_clips/flow_manual_pack.md`.
- [ ] **Copy Prompt & Prepare in Flow:** Click **Copy Prompt** or **Prepare in Flow** → confirm Chromium opens `flow.google.com` using your routed `video_generator` account (`primary`), pauses cleanly at `READY_TO_GENERATE` (never spends credits automatically!).
- [ ] **Corrupt clip test:** Upload a random non-video text file renamed `.mp4` using **Import Clip** → confirm **FAILED ffprobe** toast and scene is **NOT** marked `COMPLETED`.
- [ ] **Valid clip test:** Upload a real `.mp4` video clip → confirm **`VERIFIED`** badge, resolution/duration readout, inline **`<video controls>`** playback, and scene flips to **`COMPLETED`**.
- [ ] **Edit Tag / Move & Delete Clip:** Click **Edit Tag / Move** on any imported clip → reassign to another scene, rename its **Clip Tag / Source Label**, or change **Status Tag** (e.g., `WRONG_CLIP` excludes it from FFmpeg rendering). Click **Delete → Confirm Delete** on a wrong clip → confirm the clip card and disk file disappear and the scene status updates cleanly.

### G. Prompt 5 — FFmpeg Editing, Automated QA & Human Review Player
- [ ] **Open `Editing` tab** inside a project with verified clips.
- [ ] **Import Voiceover / Music:** Upload an `.mp3`/`.wav` file → confirm audio duration & codec toast appear (long silence warnings flagged cleanly).
- [ ] **Captions:** Click **Auto-Generate Draft SRT** (or upload `.srt`/`.vtt`) → confirm `Captions attached` badge appears.
- [ ] **Render Video:** Select preset (`720×1280 Fast Draft for i3` or `1080×1920 Full HD`), optional title overlay, click **Render Video (FFmpeg)** → confirm rendered resolution, duration, and QA summary toast appear, and project moves to `HUMAN_REVIEW` (never directly to publishing!).
- [ ] **Watch & QA Report (`Quality assurance` tab):** Confirm rendered vertical 9:16 MP4 plays smoothly inside the `<video controls>` player, QA table shows real `PASS`/`WARNING`/`FAIL` statuses (with manual visual checks honestly marked `WARNING`), and test **Request Revision** or **Approve Final Video → SEO_READY**.

### H. Prompt 6 — YouTube Channel Identity & Publishing (Private-First)
- [ ] **Settings → Channels:** Review the **3 YouTube Channel Identity Directions** (Direction A recommended) + 8-step setup checklist. No changes are made to YouTube until you decide.
- [ ] **Project Workspace → `Publishing` tab:**
  1. Click **Build SEO Prompt** → copy to ChatGPT.
  2. Fill Title, Description, Tags, Playlist, Audience Declaration → click **Save Metadata**.
  3. Upload a thumbnail image (`.png`/`.jpg`) → verify live preview renders.
  4. Confirm Visibility dropdown locks **Public** until the gate is explicitly signed.
  5. Click **Approve SEO Package → UPLOAD_READY** → verify visibility stays **`private`**.
  6. Click **Export Upload Pack** → verify toast confirms `storage/projects/<id>/exports/youtube_upload_pack.md`.
  7. Test **Prepare Private Draft in Studio** → confirms YouTube Studio opens strictly via your **linked YT account** (`youtube_main`).
  8. Verify **Mandatory Public Publish Gate** blocks wrong phrases (`HTTP 409`) and only unlocks when checkbox + exact phrase **`PUBLISH PUBLIC`** are entered.

### I. Prompt 7 — Analytics & Learning Loop
- [ ] **Honest Empty State:** Open **Analytics** → confirm KPI cards show `—` (never fabricated numbers) when no rows exist.
- [ ] **Manual Snapshot / CSV Import:** Enter a real snapshot (leaving unavailable fields blank — stored as `null`) or upload a YouTube Studio `.csv` export → confirm KPIs and snapshot table update accurately.
- [ ] **Open Studio:** Click **Open Studio** → opens YouTube Studio strictly via your linked YT account (`youtube_main`).
- [ ] **Learning Loop:** Click **Build Learning Prompt** → copy to Claude/Gemini/ChatGPT → save an approved **Observation** or **Hypothesis** to the editable **Channel Knowledge Base**.

### J. Prompt 8 — Quick Topic-Only Research & 20-Idea Batch
- [ ] Open **Projects → Research Briefs** → top panel **Quick Topic-Only Research & Competitor Ideas**.
- [ ] Type a single sentence (e.g., *"Research competitors in beginner calisthenics, why viewers watch them, and suggest 20 Short ideas"*), select count **`20`** and target service (`ChatGPT` / `Gemini` / `Claude`).
- [ ] Click **Build Quick Prompt** → **Copy** (or **Run in ChatGPT**) → paste response → click **Save as Research Brief** or **Import Ideas Batch (up to 20)** → verify all ideas appear under **Ideas & Creative Direction**.

### L. Brand Assets (Logo / Intro / Outro / Delivery / Tone), Auto-Summaries, Auto-Thumbnail & Content Calendar
- [ ] **New asset types & channel tags (`Asset Library`):** Open the Asset Type dropdown and confirm `Channel Logo`, `Intro Card (Image / Video)`, `Outro / End Card (Image / Video)`, `Content Delivery Style`, `Tone of Voice`, and `Channel Blueprint (Research)` are all present.
- [ ] **Channel attribution & filter:** Confirm every asset card shows `Channel: <name>`, pick a channel when creating/uploading an asset, and filter by channel.
- [ ] **Video Intro/Outro preview:** Upload an `.mp4`/`.mov`/`.webm` intro or outro card (up to 60 MB) and confirm the inline `<video controls>` preview plays inside the card.
- [ ] **Plain-English Summary cards:** On `Projects → Research Briefs` (Quick Research), click **Summarize Output** on pasted JSON/Markdown and confirm a crisp summary card renders above the box. On a script version card, confirm the **Summary** box appears above raw `reviewer_notes`. On blueprint/delivery/tone assets, click **Summarize**.
- [ ] **Auto-branding in FFmpeg (`Project Workspace → Editing`):** Approve a `channel_logo`, `intro_card`, and/or `outro_card` for the channel → confirm the `Logo` / `Intro` / `Outro` badges turn green in the **Editing** tab with **Apply channel logo, intro & outro automatically** checked by default → render and verify the intro, corner logo watermark, and outro appear in the output MP4.
- [ ] **Auto-Generate Thumbnail Draft (`Project Workspace → Publishing`):** Click **Auto-Generate Thumbnail Draft** → confirm a PNG thumbnail preview appears with bold title text and your approved channel logo composited top-right.
- [ ] **Weekly / Monthly / Yearly Content Calendar (`Publishing Calendar`):** Switch between **Week**, **Month**, and **Year** views, test `<` / `Today` / `>`, pick **Plan This Week (1–7 Videos)** with optional topics (one per line) to create scheduled slots + sequential queued tasks, and reschedule any slot using the inline date picker.

### M. Long-Form 16:9 Adaptive Editing, Stock Footage, Reference Clips & Disclaimers
- [ ] **Adaptive 16:9 presets (`Project Workspace → Editing`):** Open a `long` project and confirm the Editing tab defaults to `YouTube Long-Form 1280×720 (Fast Draft 16:9 for i3)` (and `1920×1080` is selectable). Short projects stay 9:16 by default.
- [ ] **Start Disclaimer Card:** Toggle **Insert start Disclaimer & Attribution card**, adjust text/duration, render, and verify the clean Obsidian disclaimer frame plays before main clips and QA `aspect_ratio` checks 16:9 (`PASS`).
- [ ] **Stock Footage & Reference Clips (`Asset Library`):** Choose `Stock Footage (B-Roll / Licensed)` or `Reference Clip (Movie / Show Excerpt)` → confirm **Source URL** and **License / rights note** inputs appear (and `Reference Clip` shows the Fair Use / Content ID reminder).
- [ ] **One-click Credits & Disclaimer (`Project Workspace → Publishing`):** Click **Insert Disclaimer & Credits** → verify the disclaimer and stock/clip credits append into **Description** (clicking again does not duplicate).
- [ ] **Token-efficient Long-Form Research & Mixed Calendar:** In **Quick Research**, pick **Long-Form (16:9)** and verify the compact prompt asks for `chapters` + `stock_queries`. In **Publishing Calendar → Plan This Week**, pick **Mixed (Shorts + 16:9 Long-Form)** and verify both `9:16 Short` and `16:9 Long` slots are created.

### N. System & Safety Sanity Check
- [ ] **Overview Approval Centre:** Confirm gate-blocked projects show amber left border, **Approve → ...**, **Request Revision**, and **Open Workspace**.
- [ ] **Execution Logs:** Go to **Execution Logs** → test filter dropdown (`ALL` / `INFO` / `WARNING` / `ERROR`).
- [ ] **RAM / CPU:** Check **Overview → System Status** shows live RAM/CPU/Disk values (`Free RAM` works cleanly).

### O. V2 Phase 1 — Flow Queue, Auto-Capture Inbox & Stage Active/Wait Timing
- [ ] **Backup & `youtube_main` role:** Confirm `/home/vijay/Documents/Projects/kivn_backup_before_v2_phase1` exists and `Browser Sessions` shows **`YT Channel (1 max)`** only on `youtube_main`.
- [ ] **Active vs. Wait timer (`Project Workspace` header):** Confirm `Active ... • Wait ...` badge shows live time, click **`Pause (Wait Gen)`** when starting generation in Flow (confirm elapsed time counts under **Wait**), and **`Resume Active`** when resuming editing. Click the clock badge to toggle per-stage breakdown pills.
- [ ] **Focused Flow Queue (`Production` tab):** Step through scenes with **`← Prev`** / **`Next Scene →`** (or `S1`..`Sn`), confirm **`Prepare in Flow`** pastes prompt + refs inside `flow.google.com` without ever clicking Flow's Send/Generate/Approve buttons.
- [ ] **Quick Reference Access:** On approved references inside the Active Queue card, test **`Copy Ref Path`** and **`Open Folder`**.
- [ ] **Playwright Download + Downloads Watcher (`.crdownload` guard & Image vs Video):** Download a generated still (`.png`) and video (`.mp4` or extensionless UUID) in Flow (or save into watched `~/Downloads`), click **`Scan Downloads`** (or wait 5s with **Auto-watch Downloads** checked):
  - Confirm still images attach as approved **`scene_reference`** assets on the active scene (not rejected by video `ffprobe`).
  - Confirm videos verify via **`ffprobe`** and mark the scene **`COMPLETED`**.
  - Confirm `.crdownload` / `.part` / `.tmp` files are skipped until finished.
- [ ] **One-Click Re-Tagging (`Project Inbox Captures`):** Use **`Move to Scene...`**, **`✓ Pass`**, **`↻ Redo`**, or **`✗ Wrong`** buttons on any captured item and confirm both scene assignment and statuses update cleanly.
- [ ] **Downloads Config (`Settings → Execution Policy`):** Confirm `Downloads Watcher & Inbox Routing` lets you change the watched folder or toggle watching cleanly.

### P. V2 Phase 2 — Multi-Channel Brain, Calkith Visual Kit, Male Kokoro Voice Kit, Claude Routing & Bring Your Own Research
- [ ] **Sidebar → Channel Brain (`Calkith Training` vs. another channel):**
  - Confirm **Channel Bible** loads `editorial_anatomy_2d`, `min_scenes = 4` / `max_scenes = 6`, `max_flow_credits = 50`, wide 2-column labeled textareas (including editable `Never Does Rules`), and per-task AI + Account routing (`Primary Agent`, `Primary Account`, `Fallback 1`, `Fallback 2`, `Fallback Account`) with instant dropdown save.
  - Confirm **Approve Brain Seed** switches status cleanly from `PENDING_REVIEW` to `APPROVED` without touching archived legacy assets (`ASSET-INTR-A00C4F`, `ASSET-OUTR-05F6F0`).
  - Switch to a second channel (or create one) and confirm **zero cross-channel leakage** (clean Domain Library, empty Memory, neutral defaults, isolated Music Library & Analytics).
- [ ] **Visual Kit (`@Calkith_Sketch`, Monochrome Paper Palette & 11 Muscle Groups):** Verify the 5 strictly monochrome swatches (`#F4F3EE` warm paper canvas, `#FFFFFF` card surface, `#8E908B` light 2H pencil lines, `#242623` 6B charcoal cross-hatching, `#191B18` deep ink — zero color accents), the modest gender-neutral `@Calkith_Sketch` lock (`fitted sleeveless athletic top and mid-thigh shorts`), all 11 muscle group badges, 5 reference layout slots (`front_standing`, `side_profile`, `three_quarter_back`, `floor_prone_supine`, `overhead_stance`), and Camera Angle Matrix.
- [ ] **Editing Greyscale Toggle (`hue=s=0`):** On **Editing**, test both **`Greyscale Meme/Stock Interrupts (hue=s=0)`** and the per-segment **`Greyscale / Sketch (hue=s=0)`** checkbox in the Timeline Right Inspector (`[B&W]` tag on the clip) or **`Monochrome Pencil Sketch (hue=s=0)`** grade.
- [ ] **Domain Library (`Channel Brain → Domain Library`):** Add/edit a calisthenics movement (`cues`, `common_mistakes`, `camera_angle`), confirm it persists for that channel only.
- [ ] **Voice Kit (`am_onyx` / `am_michael` / `am_adam` + `Audition Voice`):** Click **`Audition Voice`** on `am_onyx` (default speed `0.98`, `"Calkith": "Cal-kith"`), hear the inline `<audio>` sample with no robotic pronunciation of "Calkith", and test saving a custom pronunciation entry.
- [ ] **Music Library & Cooldowns:** Add a Google Flow Music track (`mood`, `bpm`, `duration_sec`, `prompt`, `plan_note`), confirm clean channel scoping. Verify `stock_footage` / `reference_clip` assets track `usage_count` and trigger a Memory cooldown warning if reused within 5 videos.
- [ ] **Bring Your Own Research (`Channel Brain → Research Importer`):** Paste text or upload `.md` / `.txt` / `.pdf` / `.docx` (or add a URL) → click **`Parse & Classify`** → inspect category sorting and side-by-side conflicts (`user` priority over `ai`) → accept/uncheck items → click **`Save Accepted Items`** and confirm accepted entries appear in **Channel Bible / Domain Library / Memory**.
- [ ] **Memory, Idea Similarity & Claude Routing (`Projects → Script / Visuals`):**
  - Open **Intelligence / Script** panel and confirm **`Claude`** (`primary`) is selectable with **`Run in Claude`** and **`Extract Open Claude Tab`**, plus manual paste fallback.
  - Test rejecting a script or project with a reason and accepting/dismissing the proposed **Memory Rule** inside **Channel Brain → Memory**.
- [ ] **Analytics Isolation (`Analytics` sidebar tab):** Confirm analytics KPIs, rows, and learning prompt only display metrics belonging to the currently selected channel (`channel_id`).

### Q. V2 Phase 3 — Two Human Gates, Unified Follow-Along Production Packet, 48/50-Credit Cap & ChatGPT Monochrome Thumbnails
- [ ] **Gate 1 (`Projects → Open Project → Script / Gate 1: Plan`):**
  - Click **`Generate Packet (claude)`** (with **`Attach Refs`** checked) — verify Claude opens with approved `@Calkith_Sketch` ref attached, returns validated JSON (with automatic 1x schema repair on invalid output), or test **Paste JSON** manual fallback.
  - Check **Flow Credits meter** (`<= 50` max, `4–6` scenes), mix **`google_flow` (`10 cr`)** + **`still_diagram_card` (`0 cr`)** + **`local_meme_or_stock` (`0 cr`)**, and click **`Render 0-Cr Card`** on a diagram scene to confirm a `#F4F3EE` monochrome MP4 clip attaches directly to that scene.
  - Inspect **Biomechanics** (`start_position`, `end_position`, `tempo_cue`, `active_muscles_11_group`, `camera_angle`), **`Copy Ref Path`** button, and **Timing Fit** badges (`FITS` green / `OVER` or `SHORT` amber + 1-click **`Tighten Timing Prompt`**).
  - Verify **Approve Gate 1 → Unlock Flow** stays blocked until **`Exercise-Form Safety Checked`** is checked, then advances cleanly to **`FLOW_QUEUED`**. Edit a scene/title afterwards and confirm Gate 1 **automatically reopens** (`SCRIPT_REVIEW`).
- [ ] **Reference Attachment in Flow & Adapters:** In **Production (`Prepare in Flow`)**, confirm only the active scene's matched `@Calkith_Sketch` layout reference attaches automatically (`reference_image_paths` / `set_input_files`) with **Copy Ref Path** fallback.
- [ ] **ChatGPT Monochrome Thumbnail (`0` Flow credits):** Click **`Send to ChatGPT (0 cr)`** on Gate 1 / Gate 2 / Publishing (`chatgpt.com`), confirm strictly monochrome `@Calkith_Sketch` `#F4F3EE`/`#242623` prompt + attached layout ref, and verify downloaded image routes into project inbox / thumbnail preview.
- [ ] **Gate 2 (`Projects → Open Project → Quality assurance / Gate 2: Review`):**
  - Watch the rendered video, verify QA badges & thumbnail preview, check **`Physical Follow-Along Check`** + **`YouTube Altered / Synthetic Content Disclosure`**, and click **`Approve Gate 2 → Upload Ready`** (confirm `UPLOAD_READY`). Edit SEO metadata afterwards and verify Gate 2 **automatically reopens** (`HUMAN_REVIEW`).

### R. V2 Phase 4 — Strong Male Kokoro Audio-First Engine, Google Flow Music Add-On & Monochrome Paper-Sketchbook Auto-Edit
- [ ] **Audio-First on Gate 1 Approval:** Sign **Gate 1 (`Approve Gate 1 → Unlock Flow`)** and confirm Kokoro runs sequentially with **`am_onyx`** (`0.98x`, selectable `am_michael`/`am_fenrir`/`am_adam`), cleans numbers/abbreviations & `Calkith` pronunciation, caches per-scene WAVs (`(voice_id, speed, text_hash)`), auto-adjusts `<= 12%` overshoots up to `1.08x` (or pauses & flags `OVER_NEEDS_TRIM`), and writes `timing.json`.
- [ ] **Silent Flow Prompts (`Production`):** Verify **Production (`Prepare in Flow`)** uses `timing.json` lengths and strips all spoken dialogue/voice instructions (`completely silent animation, no speech, no lip movement`).
- [ ] **Google Flow Music Add-On (`Editing`):** Click **`Generate in Flow Music`** (verifies `timing.json` duration + `NO vocals`, opens MusicFX with prompt pasted for manual **Generate** click), download track (auto-captured to `Music Library`), OR pick a reusable track in 1 click via **`Pick from Music Library`**.
- [ ] **Auto-Chain Paper-Sketchbook Render & `.ass` Captions (`Editing`):** Verify all verified clips auto-chain (or click **`Auto-Assemble from timing.json → Gate 2`**): check per-clip fit modes (`brand_frame` `#FFFFFF`/`#191B18` card over `#F4F3EE` paper for 16:9 stock clips, optional `hue=s=0`, `crop_fill`, `blur_bg`, `split_stack`), Pillow top HUD (`Serif` title + `L1 · TEMPO` monospace pill), tight `0.16s` breath gaps, **`sidechaincompress`** music ducking (`-18 dB` + `1.5s` fade-out + `-14 LUFS`), and sharp monochrome **`.ass` captions** (`1080×1920`, `#191B18` ink + inverted charcoal active-word pill, `MarginV=380`, `MarginR=140`).

---

## Daily How-to-Use Workflow (Short Version)

1. Start Kivn Studio (if stopped): `./scripts/start.sh`, then open `http://127.0.0.1:8000`.
2. Verify active channel in sidebar dropdown (e.g., `Calkith Training`).
3. Create/open a deliverable in **Projects**.
4. Work left-to-right across tabs: **Research → Creative direction → Script (review & approve) → Visual assets (refs + shot list) → Production (Flow prompts + import verified clips)**.
5. Use **Overview → Free RAM** after browser work and before heavy editing (FFmpeg in Prompt 5).
6. Use **Settings → Operations Manual** or `Ctrl+K` anytime for quick navigation.

---

## Change & Verification History

| Date | Milestone | Automated Tests | Build | Key Additions / Fixes |
|---|---|---|---|---|
| 2026-12-27 | Prompt 0–1 + Multi-Account | `9/9 passed` | `57.35 KB` JS | Browser-first architecture, 15-state workflow gates, SQLite WAL, isolated `0700` profiles, HTTP `403` site allowlists, `Kivn Studio` rename. |
| 2026-12-27 | Prompt 2 | `10/10 passed` | `62.15 KB` JS | Fresh channel setup, Task Retry UI, Research/ChatGPT/Gemini/Claude browser adapters, Creative Director JSON import, Script version diff, calisthenics safety checkbox, versioned artifacts. |
| 2026-12-27 | Obsidian Studio UI | `10/10 passed` | `71.81 KB` JS | Official `#090A0C`→`#171A1F`→`#8299B5` palette, 8 card variants, persistent collapsible sidebar, `Ctrl+K` palette, breadcrumbs, Recent Projects, 9-tab workspace, in-app Operations Manual. |
| 2026-12-27 | Account Roles + Channel CRUD + Linking + RAM Guard | `12/12 passed` | `73.71 KB` JS | 4 official roles (`yt_channel` singleton), inline Edit Account, Channel Edit/Delete/Linked YT Account + Open Studio, RAM-aware coordinator deferral, account batching, **Free RAM** button. |
| 2026-12-27 | Prompt 3 + YouTube Studio Fix | `13/13 passed` | `75.83 KB` JS | Fixed YouTube Studio blank-frame polling (now **`AUTHENTICATED`**), added per-row Verify (`↻`) button, built Visual Director prompt/import, reusable Assets Library upload/approve/reject/replace (`v+1`), live image thumbnails. |
| 2026-12-27 | Prompt 4 | `14/14 passed` | `77.05 KB` JS | Isolated `google_flow_browser_adapter`, sequential scene queue, manual pack export, clip upload + real `ffprobe` verification, inline `<video>` player. |
| 2026-12-27 | Manual Test Log | `14/14 passed` | unchanged | Added this visual test checklist & how-to-use log; updated continuously after every milestone. |
| 2026-12-27 | Prompt 5 | `15/15 passed` | `78.88 KB` JS | Modular FFmpeg 9:16 editor (`1080×1920` / `720×1280` fast), voiceover/music upload + `silencedetect`, SRT import + draft SRT generator, burned-in captions, `loudnorm`, automated QA (`blackdetect`, aspect ratio, missing scenes, captions + manual visual checks), inline `<video>` Human Review player. |
| 2026-12-27 | Prompt 6 | `16/16 passed` | `80.80 KB` JS | 3 calisthenics channel identity directions + setup checklist, isolated `youtube_studio_browser_adapter` (linked account only), SEO prompt builder, thumbnail upload, upload pack export, Private/Draft default (`HTTP 409`), explicit `PUBLISH PUBLIC` confirmation gate. |
| 2026-12-27 | Prompt 7 | `17/17 passed` | `82.44 KB` JS | Real nullable analytics (zero fabrication), YouTube Studio CSV import + manual entry, observations-vs-hypotheses learning prompt, editable/deletable Knowledge Base entries. |
| 2026-12-27 | Prompt 8 + Quick Research | `18/18 passed` | `83.38 KB` JS | Full 13-stage E2E pipeline test (never public), Quick Topic-Only Competitor Research + 1–20 idea batch generator, [architecture.md](architecture.md), [database-schema.md](database-schema.md), [launch-readiness-report.md](launch-readiness-report.md). |
| 2026-12-27 | Prompt 9 + Live Browser Test | `18/18 passed` | unchanged | 5 real competitors saved to `Calkith Training`, 5-idea shortlist imported, Projects `#5` & `#6` drafted at `SCRIPT_REVIEW`, Flow manual packs exported. Live ChatGPT (`c/6b30c176-...`) & Gemini (`app/12707ce6e95beeda`) submissions succeeded; Free RAM dropped `74.4% → 63.3%`. |
| 2026-12-27 | Upgrades A & C + Brand/Summary Fixes | `19/19 passed` | `86.57 KB` JS | Added 6 brand/style asset types + `.mp4`/`.mov`/`.webm` uploads & previews, explicit `Channel:` badge/filter, Gemini `Tree\|Code` extraction, `summarize_output()` summary cards, FFmpeg auto-logo/intro/outro branding, Pillow auto-thumbnail draft generator, and Week/Month/Year Content Calendar with batch weekly planner & reschedule. |
| 2026-12-27 | Long-Form 16:9 + Stock/Clips + Disclaimers | `20/20 passed` | `87.55 KB` JS | Added 16:9 FFmpeg presets + real 16:9 QA check, optional start Disclaimer Card, `stock_footage` & `reference_clip` asset types with source/license metadata, idempotent `Insert Disclaimer & Credits` description action, token-efficient chaptered long-form prompts, and `Mixed (Shorts + 16:9 Long-Form)` calendar planner option. |
| 2026-12-27 | Calkith Training Competitor & Faceless Blueprint Research | `20/20 passed` | unchanged | Denied scripts `#1`–`#3` (`REJECTED`). Saved Research Brief `#3` (`Project #7`) and 5 reusable assets on `Calkith Training` (`content_delivery`, `tone_of_voice`, `intro_card`, `outro_card`, `channel_blueprint`). |
| 2026-12-27 | Live 20-Idea Batch + Project #8 Shot List + FFmpeg Style Grades + Flow Music | `20/20 passed` | `87.73 KB` JS | Extracted Gemini Helium shot list (16,622 chars, 0 extra tokens) → **6/6 scenes** populated + `flow_manual_pack.md` exported. Added 4 FFmpeg color-grade presets + **Google Flow Music Prompt** button in Editing, 6s silent auto-refresh, and Gemini→ChatGPT fallback. |
| 2026-12-27 | Flow Auto-Paste + Enriched Scene Prompts (Voice/Accent/Lighting) | `21/21 passed` | unchanged | Upgraded `google_flow/adapter.py` & `flow_routes.py` so **Prepare in Flow** auto-pastes complete **Visual + Lighting + Voice & Vocals + Spoken Dialogue + Avoid** prompts into `flow.google.com`. Prepared **Project `#8` Scene 1** live inside Chromium (`READY_TO_GENERATE`). |
| 2026-12-27 | Flow Clip Delete & Re-Tag / Move Controls | `21/21 passed` | rebuilt | Added `PUT /api/flow/clips/{id}` (scene reassignment, `source_adapter` tag, `qa_status` tag) and `DELETE /api/flow/clips/{id}` (safe unlink + scene/project recompute), excluded `WRONG_CLIP`/`REJECTED`/`NEEDS_REDO` from FFmpeg renders, and added inline **Edit Tag / Move** + two-step **Delete** buttons in `FlowProductionPanel.tsx`. |
| 2026-12-27 | Tab Wrap + Optional Captions + Voiceover Script + Track Clear | `21/21 passed` | rebuilt | Fixed `.tab-bar` wrapping (`Editing`/`QA`/`Publishing` always visible). Added `Burn in captions (SRT)` toggle, `×` clear buttons on Voiceover/Music/Captions badges, and **Copy Voiceover Script** button in **Editing**. |
| 2026-12-27 | Inline Editing Preview + MP4 Download + Lossless HD Frame PNG Export | `21/21 passed` + live TTS | rebuilt | Added rendered `<video>` preview right inside **Editing** (no tab switch needed), `Download Video (MP4)` (`?download=1`), and `Export High-Quality Frame (PNG)` (`GET /api/editing/projects/{id}/extract-frame?at_sec=...`) in both **Editing** and **Quality assurance**. |
| 2026-12-27 | Top NLE Preview Monitor + Save & Wire Edited Audio + `+ Add` Track Uploads | `21/21 passed` + live dB check | rebuilt | Moved preview monitor directly to the top of `TimelineEditor.tsx`, fixed `loudnorm → volume` inside multi-track renders (`-25.4 dB → -19.9 dB` verified), added **`Save & Wire Edited Audio`**, **`+` Add buttons on all 3 track headers** (video, image→`2.5s` black card, voiceover, music/SFX via `POST .../upload-timeline-media`), and `GET /api/editing/media-file`. |
| 2026-12-27 | YouTube Studio Auto-Fill + Closed-Browser Auto-Relaunch | `21/21 passed` | unchanged | Upgraded `youtube_studio/adapter.py` & `selectors.json` to auto-fill draft metadata, and fixed `runtime.py` to cleanly detect & relaunch manually closed Chromium contexts instead of throwing `Target page, context or browser has been closed`. |
| 2026-12-27 | **V2 Phase 1: Remove the Carrying** + Silent-Scene Kokoro + Publishing SEO Agent & Channel Switcher | `29/29 passed` | `104.11 KB` JS | Added Playwright download capture (`.png` conversion, `.crdownload` guard), active/wait stage timing, full Flow prompt + speech-fit warnings, **`Fill Silent Scenes Only (Kokoro)`** + **`Keep Flow Clip Audio`** mixing, **`Publishing`** SEO agent runner + **`Send to Google Flow / Nano Banana`** thumbnail controls, and per-project **Channel dropdown** in `ProjectWorkspace` (`PUT /api/projects/{id}/channel`). |
| 2026-12-28 | **V2 Phase 2: Multi-Channel Brain & Research Importer** (+ Monochrome `@Calkith_Sketch` Override & `hue=s=0` Toggle) | `35/35 passed` | `112.13 KB` JS | Added `channel_id`-scoped `ChannelBrain`, `DomainLibraryEntry`, `MusicLibraryTrack`, `ChannelMemoryEvent`, `ResearchImportBatch`, and `Asset.usage_count`/`last_used_at`; upgraded Calkith Training (`editorial_anatomy_2d`) to strictly monochrome pencil-sketch palette (`#F4F3EE`, `#FFFFFF`, `#8E908B`, `#242623` 6B cross-hatching, `#191B18` ink — zero color accents), 11 target muscle groups, and modest gender-neutral `@Calkith_Sketch` figure (fitted sleeveless athletic top + mid-thigh shorts); added FFmpeg `hue=s=0` per-clip + meme/stock interrupt greyscale toggle (`monochrome_sketch` grade + `ClipInput.greyscale`); kept `ASSET-INTR-A00C4F`/`ASSET-OUTR-05F6F0` archived; added male Kokoro Voice Kit (`am_onyx`/`am_michael`/`am_adam`, speed `0.98`, `"Calkith"` pronunciation + audition), `assemble_stage_prompt`, selectable **Primary Account + Fallback 1/2 Agents + Fallback Account** routing, Bring Your Own Research, and `channel_id`-isolated Analytics. |
| 2026-12-28 | **V2 Phase 3: Two Gates, Unified Follow-Along Production Packet & ChatGPT Thumbnails** | `38/38 passed` | `117.33 KB` JS | Added `ProductionPacket` + `PublishingRecord.synthetic_content_disclosed`; collapsed approvals into **Gate 1 (Pre-Gen)** + **Gate 2 (Post-Edit)** with automatic gate reopening on any edit; added `packet_service.py` + `packet_routes.py` enforcing `4–6` scenes, `<= 50` Flow credits (`google_flow` vs `0`-credit `local_meme_or_stock` / `still_diagram_card` Pillow MP4 renderer), mandatory biomechanics (`start_position`, `end_position`, `tempo_cue`, 11-muscle map, Camera Angle Matrix), narration fit (`2.3–2.5 wps + 0.35s` breath + **Tighten Timing** repair), Shorts SEO discovery validation, **1x automatic JSON schema repair** (Claude default + ChatGPT/Gemini + manual paste), `reference_image_paths` (`set_input_files`) across Claude/ChatGPT/Gemini/Flow adapters, and monochrome `chatgpt.com` thumbnail routing (`0` Flow credits). Kept existing 9-tab navigation intact ahead of Phase 3B. |
| 2026-12-28 | **V2 Phase 4: Strong Male Kokoro Audio-First, Flow Music & Paper-Sketchbook Auto-Edit** | `41/41 passed` | `118.20 KB` JS | Added `audio_first_service.py` (`preprocess_tts_text` number/abbrev expansion + Voice Kit pronunciations, `am_onyx`/`am_michael`/`am_fenrir`/`am_adam`, `(voice_id, speed, text_hash)` per-scene WAV cache, `<=12%` overshoot auto-speed up to `1.08x`, `0.16s` tight breath join, `timing.json`), auto-triggered on Gate 1 approval; stripped all spoken dialogue from Flow Queue prompts when `timing.json` exists; added `flow_music/adapter.py` + Inbox `"audio"` magic-byte capture into `MusicLibraryTrack` + 1-click Music Library picker; built `ass_captions.py` (monochrome `1080×1920` `.ass` captions with `#191B18` active-word pill + Pillow top HUD overlay), per-clip `fit_mode` (`crop_fill`/`brand_frame`/`blur_bg`/`split_stack`), `sidechaincompress` music ducking (`-18 dB` + `1.5s` fade-out + `-14 LUFS`), zero-intro Short framing, and automatic `CLIPS_GENERATED → HUMAN_REVIEW` (Gate 2) FFmpeg auto-assembly. |

### 2026-12-28 — Viral Research, Assets-First Visual Kit Uploads & Channel-Configurable Engine Verification
| Date | Area | Verification Run | Result |
| --- | --- | --- | --- |
| 2026-12-28 | Frontend SPA (`ChannelBrainPanel.tsx`, `ProductionGatesPanel.tsx`) | `cd frontend && npm run build` (`tsc --noEmit && vite build`) | Passed (`481.83 kB`, `124.00 kB` gzip) |
| 2026-12-28 | Full Backend Test Suite + Phase 5 Configurable Engine & Viral Research | `.venv/bin/pytest -q backend/tests` (including `test_phase5_viral_and_configurable_engine.py`) | **46 passed** in 75.28s |
| 2026-12-28 | Pre-Change Backup & Permissions | `/home/vijay/Documents/Projects/kivn_backup_before_viral_config` (`367M`) + `chmod 700 storage` | Verified |
| 2026-12-28 | Duration Target, Extended AI Scene Params & Researched Insights in Brain | `cd frontend && npm run build` + `.venv/bin/pytest -q backend/tests` | **46 passed** (`485.27 kB` / `124.64 kB` gzip) |
| 2026-12-28 | Visual Kit Prompt Slots (`verbatim`, 5 layout slots, `Environment Anchor`, `Body & Clothing Look`, `Channel Logo`, `Props & Lighting Ref`) | `cd frontend && npm run build` + `.venv/bin/pytest -q backend/tests` | **46 passed** (`488.84 kB`, `125.44 kB` gzip) |
| 2026-12-28 | Visual Kit Image Preview Route Fix (`/api/visual/assets/{id}/file`) + HTTP `200` Test | `.venv/bin/pytest -q backend/tests` | **46 passed** in 74.55s |
| 2026-12-29 | Emotions & Expressions Pack (10 seeded plain-English cards, `front_standing` ref auto-attach) + Gate 1 Emotion/Intensity + Flow Plain-English Cue/Ref Injection | Check `Channel Brain → Visual Kit → Emotions & Expressions` and `Gate 1` scene dropdowns | **`53 passed`** (`test_emotions_and_dedup.py`) |
| 2026-12-29 | Duplicate Project Blocking (`409 DUPLICATE_PROJECT`), Already-Covered Research Exclusion & Rejection, and 2-Step Project Delete | Verify `Open Project #ID`, `ALREADY COVERED / PUBLISHED` block inside Research prompts, and `Delete → Confirm Delete` in Project header | **`53 passed`** + `npm run build` (`511.02 kB`) |
| 2026-12-29 | Multi-Prop Library & Smart Prop-Selection Engine (5 Calkith starters, batch upload, Gate 1 chip picker, empty-floor rule, max-3 Flow ref priority) | Open `Channel Brain → Visual Kit → Reusable Props Library` and `Gate 1` scene `Props:` chips; verify `Batch Upload Multiple Props`, `Active` toggle, and Flow prompt grounding | `test_multi_props.py` + `test_emotions_and_dedup.py` + `test_phase2_brain.py` (`13/13 passed` after fix) + `npm run build` (`521.30 kB`) |
