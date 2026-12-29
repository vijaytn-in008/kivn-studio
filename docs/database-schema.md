# Kivn Studio — Database Schema & Storage Layout

SQLite file: `storage/db/creatoros.sqlite` (WAL mode, `0600` permissions, `foreign_keys=ON`).
All media, screenshots, renders, and browser profiles live **on disk** under `storage/` (`0700` permissions) — never inside SQLite.

## Tables (18 Core Entities)
1. `channels` — Brand identity, niche, voice, `visual_identity` (incl. `owner_account_key`).
2. `content_ideas` — Topic backlog, 6-factor scores, recommended status.
3. `research_records` — Evidence-backed briefs, source URLs, timestamps, structured findings.
4. `projects` — Deliverables moving through the 15-state workflow.
5. `script_versions` — Immutable versioned drafts, narration, hooks, CTAs, reviewer notes, `safety_checked`.
6. `scenes` — Shot list, camera, movement, lighting, Flow prompt, negative prompt, reference UIDs, status.
7. `assets` — Reusable consistency profiles & uploaded reference image paths, version history, approval status.
8. `generated_clips` — Imported Flow clips with real `ffprobe` metadata (`width`, `height`, `duration_sec`, `verified`).
9. `editing_projects` — Preset, timeline (audio/music/SRT paths), rendered MP4 path, structured QA report.
10. `review_feedback` — Approve/Reject decisions & revision notes per stage.
11. `approval_records` — Signed human approvals enforced by workflow gates.
12. `publishing_records` — SEO metadata, thumbnail path, `visibility` (default `private`), `seo_approved`, `public_publish_approved`.
13. `analytics_records` — Nullable real metrics from Studio CSV / manual entry (never fabricated).
14. `agent_tasks` — Sequential queue with `idempotency_key`, retry count, `PAUSED_FOR_HUMAN`, screenshot path.
15. `agent_logs` — Audit trail across coordinator, workflow gates, allowlist blocks, and browser checks.
16. `browser_sessions` — Default routed health snapshot for all 5 services.
17. `browser_accounts` — Isolated Chromium profiles, `roles`, `allowed_services`, `default_for_services`, daily count.
18. `account_service_sessions` — Per-`(account_key, service_key)` health & screenshot path.
19. `knowledge_entries` — Editable observations, hypotheses, and channel rules.
20. `app_settings` — Execution policy & system preferences.

## On-Disk Folder Layout (`storage/`, `0700`)
```text
storage/
├── db/creatoros.sqlite
├── browser_profiles/{creatoros_chrome, acct_<key>}/
├── channels/<slug>/{branding, references}/
├── projects/<id>/{scripts, visual_plans, assets, flow_clips, audio, subtitles, renders, thumbnails, exports}/
├── screenshots/
└── logs/
```
