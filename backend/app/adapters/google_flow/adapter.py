"""Isolated browser-first Google Flow production adapter (https://flow.google.com/).

Strict rules:
- Google Flow has NO official public REST API — operates solely via the user's
  authenticated persistent Chromium profile (routed allowed account only).
- Never bypasses login challenges, CAPTCHAs, credit limits, or usage restrictions.
- Never marks a scene COMPLETED until a real generated clip is saved and verified
  with `ffprobe` on disk.
- Provides a complete copy-ready manual handoff fallback whenever automation pauses.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

from app.adapters.base import AdapterResult
from app.browser.health import SERVICES, inspect_page_state
from app.browser.runtime import browser_runtime

ADAPTER_DIR = Path(__file__).parent


def _load_selectors() -> dict[str, Any]:
    with (ADAPTER_DIR / "selectors.json").open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _find_visible(page: Any, selectors: list[str], timeout_ms: int = 1200) -> Any | None:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=timeout_ms):
                box = loc.bounding_box()
                if box and box.get("width", 0) >= 20 and box.get("height", 0) >= 12:
                    return loc
        except Exception:  # noqa: BLE001
            continue
    return None


def verify_video_clip(clip_path: Path) -> dict[str, Any]:
    """Verify a video clip on disk using ffprobe (duration, resolution, codec, audio)."""
    if not clip_path.exists() or clip_path.stat().st_size == 0:
        return {"verified": False, "error": "Clip file missing or empty."}
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(clip_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    except Exception as exc:  # noqa: BLE001
        return {"verified": False, "error": f"ffprobe failed to execute: {exc}"}

    if proc.returncode != 0:
        return {"verified": False, "error": f"ffprobe rejected file: {proc.stderr.strip() or 'invalid media'}"}

    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"verified": False, "error": f"Invalid ffprobe output: {exc}"}

    streams = info.get("streams") or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video_stream:
        return {"verified": False, "error": "File contains no video stream."}

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    dur_raw = video_stream.get("duration") or (info.get("format") or {}).get("duration") or 0
    duration_sec = round(float(dur_raw), 2)
    if duration_sec <= 0 or width <= 0 or height <= 0:
        return {"verified": False, "error": "Clip has invalid zero duration or dimensions."}

    return {
        "verified": True,
        "duration_sec": duration_sec,
        "width": width,
        "height": height,
        "video_codec": video_stream.get("codec_name"),
        "has_audio": audio_stream is not None,
        "is_vertical_9_16": height > width,
        "size_bytes": clip_path.stat().st_size,
    }


def _is_flow_project_url(url: str | None) -> bool:
    u = (url or "").lower()
    return ("flow.google.com" in u or "labs.google" in u) and "/project/" in u


def submit_scene_prompt(
    *,
    prompt_text: str,
    reference_files: list[str] | None = None,
    reference_image_paths: list[str] | None = None,
    account_key: str | None = None,
    flow_project_url: str | None = None,
    reuse_open_project: bool = True,
) -> AdapterResult:
    """Open Google Flow (specific project URL if provided), attach deduplicated refs FIRST, then fill prompt.

    Pauses cleanly for human review/generation click before consuming credits.
    Never silently swallows upload errors — reports exact attached/missing/error counts.
    """
    spec = SERVICES["google_flow"]
    cfg = _load_selectors()
    account = browser_runtime.resolve_account(account_key=account_key, service_key="google_flow")
    target_project_url = (flow_project_url or "").strip() or None

    def _run_flow() -> AdapterResult:
        from app.adapters.web_chat_runner import attach_reference_images_with_report

        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        open_url = target_project_url or cfg.get("url", spec.url)
        page = browser_runtime._find_or_open_page(open_url, "google_flow")  # noqa: SLF001
        page.bring_to_front()

        # Navigate directly to the requested specific Flow project if tab isn't already there
        current_url = (page.url or "").strip()
        if target_project_url and target_project_url.rstrip("/") != current_url.rstrip("/"):
            try:
                page.goto(target_project_url, wait_until="domcontentloaded", timeout=35000)
                time.sleep(2.5)
            except Exception:  # noqa: BLE001
                pass
        elif not reuse_open_project and _is_flow_project_url(current_url):
            try:
                page.goto(cfg.get("url", spec.url), wait_until="domcontentloaded", timeout=30000)
                time.sleep(2.0)
            except Exception:  # noqa: BLE001
                pass
        else:
            time.sleep(2.0)

        verdict = inspect_page_state(page, spec)
        if verdict["status"] != "AUTHENTICATED":
            shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason=verdict["status"],
                message=verdict["details"],
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key, "manual_prompt": prompt_text},
            )

        inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=3500)
        if inp is None:
            new_btn = _find_visible(page, cfg.get("new_project_selectors", []), timeout_ms=1500)
            if new_btn is not None:
                shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001
                return AdapterResult(
                    status="PAUSED_FOR_HUMAN",
                    pause_reason="PROJECT_SELECTION_REQUIRED",
                    message=(
                        "Google Flow is signed in and ready! Click 'New project' (or open your project) in Chromium, "
                        "copy its URL into 'Linked Flow Project URL' so Scene 2+ reopens the same project automatically, "
                        "then click Prepare in Flow again."
                    ),
                    external_url=page.url,
                    screenshot_path=shot,
                    data={"account_key": account.account_key, "manual_prompt": prompt_text},
                )
            shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason="UI_CHANGED",
                message=(
                    "Flow prompt input selector not found. Use the copy-ready manual handoff pack "
                    "or update backend/app/adapters/google_flow/selectors.json."
                ),
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key, "manual_prompt": prompt_text},
            )

        # 1. Attach deduplicated reference images FIRST (max 3) so composer re-renders don't wipe pasted text
        merged_refs = [p for p in (*(reference_files or []), *(reference_image_paths or [])) if p]
        attach_report = attach_reference_images_with_report(
            page,
            cfg,
            merged_refs,
            max_files=3,
            wait_for_previews=True,
        )
        attached = list(attach_report.get("attached") or [])
        attach_errors = list(attach_report.get("errors") or [])

        # 2. Re-locate prompt box (after upload preview DOM updates) and paste prompt cleanly
        inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=2500) or inp
        try:
            inp.click(timeout=4000)
        except Exception:  # noqa: BLE001
            inp.click(force=True, timeout=2500)
        time.sleep(0.25)
        try:
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
        try:
            page.keyboard.insert_text(prompt_text)
        except Exception:  # noqa: BLE001
            inp.fill(prompt_text)
        time.sleep(0.35)

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001

        requested = int(attach_report.get("requested_count") or 0)
        attach_note = f"Attached {len(attached)}/{requested} reference file(s)"
        if attach_report.get("method"):
            attach_note += f" via {attach_report['method']}"
        if attach_errors:
            attach_note += f" (WARNING: {'; '.join(attach_errors[:2])} — use Copy Ref Path if needed)"
        elif attached and not attach_report.get("preview_verified"):
            attach_note += " (wait for thumbnail preview before clicking Generate)"

        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message=(
                f"Prepared scene prompt inside Google Flow ({account.display_name}). "
                f"{attach_note}. Review credits/settings, verify the reference thumbnail(s), and click Generate in Chromium."
            ),
            external_url=page.url,
            screenshot_path=shot,
            data={
                "account_key": account.account_key,
                "attached_files": attached,
                "missing_files": attach_report.get("missing") or [],
                "attach_errors": attach_errors,
                "attach_method": attach_report.get("method"),
                "preview_verified": bool(attach_report.get("preview_verified")),
                "manual_prompt": prompt_text,
            },
        )

    return browser_runtime._run(_run_flow, timeout=90.0)  # noqa: SLF001
