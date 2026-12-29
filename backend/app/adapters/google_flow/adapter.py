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


def submit_scene_prompt(
    *,
    prompt_text: str,
    reference_files: list[str] | None = None,
    reference_image_paths: list[str] | None = None,
    account_key: str | None = None,
) -> AdapterResult:
    """Open Google Flow, check session & limits, attach refs if supported, and fill prompt.

    Pauses cleanly for human review/generation click if selectors differ or before
    consuming credits unexpectedly — zero bypassing of limits or security checks.
    """
    spec = SERVICES["google_flow"]
    cfg = _load_selectors()
    account = browser_runtime.resolve_account(account_key=account_key, service_key="google_flow")

    def _run_flow() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(cfg.get("url", spec.url), "google_flow")  # noqa: SLF001
        page.bring_to_front()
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

        inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=2500)
        if inp is None:
            new_btn = _find_visible(page, cfg.get("new_project_selectors", []), timeout_ms=1500)
            if new_btn is not None:
                shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001
                return AdapterResult(
                    status="PAUSED_FOR_HUMAN",
                    pause_reason="PROJECT_SELECTION_REQUIRED",
                    message=(
                        "Google Flow is signed in and ready! Click 'New project' (or open your project) in Chromium, "
                        "then paste the prepared prompt & references and download the clip back into Kivn Studio."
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

        # Fill prompt box ONLY — leave final credit-spending Generate click visible for human oversight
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

        merged_refs = [p for p in (*(reference_files or []), *(reference_image_paths or [])) if p]
        attached: list[str] = []
        if merged_refs:
            sels = cfg.get("file_input_selectors") or ["input[type='file']"]
            for sel in sels:
                try:
                    file_inp = page.locator(sel).first
                    if file_inp.count() > 0:
                        existing_paths = [p for p in merged_refs if Path(p).exists()]
                        if existing_paths:
                            file_inp.set_input_files(existing_paths)
                            attached = existing_paths
                            break
                except Exception:  # noqa: BLE001
                    continue

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow")  # noqa: SLF001
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message=(
                f"Prepared scene prompt inside Google Flow ({account.display_name}). "
                f"Attached {len(attached)} reference file(s). Review credits/settings and click Generate in Chromium, "
                "then upload the downloaded clip to verify with ffprobe."
            ),
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, "attached_files": attached, "manual_prompt": prompt_text},
        )

    return browser_runtime._run(_run_flow, timeout=60.0)  # noqa: SLF001
