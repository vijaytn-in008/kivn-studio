# Kivn Studio — Prompt 8 Launch Readiness Report

**Date:** 2026-12-27 • **Hardware:** Debian 13, Intel i3-1125G4, 7.51 GiB RAM, 364 GB free NVMe • **Live URL:** `http://127.0.0.1:8000`

## Integration Status Report

| Service / Module | Mode | Live Status | Notes |
|---|---|---|---|
| ChatGPT (`chatgpt.com`) | Browser-first (`primary`) | ✅ `AUTHENTICATED` | Persistent profile saved; manual copy/paste fallback built in. |
| Gemini (`gemini.google.com`) | Browser-first (`primary`) | ✅ `AUTHENTICATED` | Persistent profile saved; independent script review adapter ready. |
| Claude (`claude.ai`) | Browser-first (`primary`) | ✅ `AUTHENTICATED` | Star `★ Default` beside Claude in Browser Sessions if desired. |
| Google Flow (`flow.google.com`) | Browser-first (`primary`) | ✅ `AUTHENTICATED` | No public REST API; prepares prompt/refs and pauses before credit spend. |
| YouTube Studio (`studio.youtube.com`) | Browser-first (`youtube_main`) | ✅ `AUTHENTICATED` | Strictly locked to linked YT account; Private/Draft default. |
| FFmpeg Video Editor | Local (`ffmpeg 7.1.6`) | ✅ Verified | Real 9:16 renders, burned-in SRT, `loudnorm`, `blackdetect`, `silencedetect`. |
| Analytics | CSV + Manual entry | ✅ Verified | Nullable metrics only — zero fabrication. |
| Git / Secrets | Disabled (`no .git`) | ✅ Verified | No `.env`, no API keys, `storage/` locked to `0700`. |

## Known Limitations
- Consumer web apps change DOM selectors periodically → update per-adapter `selectors.json` or use copy-ready manual fallback.
- Full-auto generation of 20 complete scripts simultaneously is intentionally avoided on 8 GB RAM / rate-limited subscriptions: generate **20 ideas** in one shot, then draft **full scripts sequentially (1 at a time)** with review gates.
- Visual semantics in QA (exercise form accuracy, character likeness, AI text artifacts) cannot be verified by FFmpeg alone — surfaced as explicit `WARNING` items requiring human eyes.
- No paid TTS API assumed — import recorded/generated voiceover audio locally.

## First-Video Production Checklist
1. In **Browser Sessions**, edit `youtube_main` → select only **`YT Channel (1 max)`**.
2. In **Settings → Channels**, edit **`Calkith Training`** → link **`youtube_main`** (and delete placeholder `Daily Form Lab` when ready).
3. Run a **Quick Topic-Only Research** prompt to pick your first beginner Short (and/or generate a 20-idea batch).
4. Draft → Review (Gemini/Claude) → Verify form safety checkbox → Approve script.
5. Approve 1 reusable character reference profile in **Asset Library** and import your shot list.
6. Use **Production** tab to generate & upload verified clips (`ffprobe` pass).
7. Import voiceover + auto-generate draft SRT → **Render Video (FFmpeg)** (use `720×1280 Fast` for quick draft checks, `1080×1920` for final).
8. Watch in **Quality assurance**, approve → complete SEO + thumbnail → **Prepare Private Draft in Studio**.
9. Only approve **`PUBLISH PUBLIC`** after watching the final draft in YouTube Studio.

## Tomorrow's Production Plan (Calm, Consistent Start)
- **Batch size:** 2 beginner no-equipment calisthenics Shorts (no rushing toward 20 scripts on day 1).
- **Session 1 (morning, `primary` profile):** Research + draft & review both scripts → approve scripts → build visual shot lists → prepare & generate Flow clips sequentially → click **Free RAM**.
- **Session 2 (afternoon, Chromium closed):** Import voiceovers, render both 9:16 Shorts via FFmpeg, inspect QA report & watch full videos.
- **Session 3 (`youtube_main` profile):** Upload both as **Private Drafts**, double-check mobile preview, publish only when you explicitly approve.
