"""Browser-first Image Generation Engine adapter (zero mandatory API keys).

Routes through existing authenticated browser subscriptions:
- Nano Banana / Gemini Images (`gemini.google.com/app`, allowlist: `gemini`)
- Google Flow Images (`flow.google.com`, allowlist: `google_flow`)
- ChatGPT Images (`chatgpt.com`, allowlist: `chatgpt`)

Always pauses cleanly before clicking Generate so the human verifies credentials/credits.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from app.adapters.base import AdapterResult
from app.browser.health import SERVICES, inspect_page_state
from app.browser.runtime import browser_runtime

ADAPTERS_ROOT = Path(__file__).resolve().parents[1]


def _load_service_selectors(service_key: str) -> dict[str, Any]:
    sel_file = ADAPTERS_ROOT / service_key / "selectors.json"
    if sel_file.exists():
        try:
            return json.loads(sel_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}

IMAGE_ENGINES: dict[str, dict[str, str]] = {
    "nano_banana_gemini": {
        "engine_key": "nano_banana_gemini",
        "display_name": "Nano Banana / Gemini Images",
        "service_key": "gemini",
        "url": "https://gemini.google.com/app",
        "adapter_name": "image_gen_gemini_adapter",
        "notes": "Uses your authenticated Gemini Pro subscription (Nano Banana / Imagen in chat).",
    },
    "google_flow_image": {
        "engine_key": "google_flow_image",
        "display_name": "Google Flow Images",
        "service_key": "google_flow",
        "url": "https://flow.google.com/",
        "adapter_name": "image_gen_flow_adapter",
        "notes": "Uses your authenticated Google Flow workspace for character & scene image frames.",
    },
    "chatgpt_image": {
        "engine_key": "chatgpt_image",
        "display_name": "ChatGPT Images",
        "service_key": "chatgpt",
        "url": "https://chatgpt.com/",
        "adapter_name": "image_gen_chatgpt_adapter",
        "notes": "Uses your authenticated ChatGPT account for reference frames or thumbnails.",
    },
}


def build_reference_image_prompt(
    *,
    channel_name: str,
    niche: str,
    title: str,
    video_format: str = "short",
    kind: str = "character_reference",  # character_reference | scene_frame | thumbnail
    scene_hint: str = "",
) -> str:
    ratio = "16:9 landscape" if video_format == "long" else "Vertical 9:16"
    if kind == "thumbnail":
        if "calkith" in (channel_name or "").lower():
            from app.packet_service import build_monochrome_thumbnail_prompt

            return build_monochrome_thumbnail_prompt(
                title=title,
                focus_cue=scene_hint,
                video_format=video_format,
            )
        return (
            f"{ratio} crisp high-contrast YouTube thumbnail background for '{title}' ({niche}). "
            f"Dark matte obsidian studio (#090A0C), clean athletic minimalist figure in matte slate tee & charcoal shorts, "
            f"clear visual pose demonstrating the core movement, soft diffused side daylight, generous negative space for title text. "
            f"NO burned-in text, NO watermarks, NO logos, photorealistic."
        )
    if kind == "scene_frame" and scene_hint.strip():
        return (
            f"{ratio} photorealistic keyframe for '{title}' ({channel_name}): {scene_hint.strip()} "
            f"Same minimalist dark matte studio (#090A0C), lean athletic figure in matte slate tee & dark charcoal shorts, "
            f"faceless angled framing, soft natural side daylight. NO text, NO logos, NO extra limbs."
        )
    return (
        f"{ratio} photorealistic character & studio reference shot for **{channel_name}** ({niche}). "
        f"Clean dark matte minimalist home calisthenics studio (#090A0C walls, neutral charcoal mat). "
        f"Lean athletic minimalist figure wearing a matte slate t-shirt and dark charcoal athletic shorts, barefoot, "
        f"standing in a calm neutral stance facing slightly away (faceless framing). "
        f"Soft diffused natural daylight from the side, crisp focus, generous negative space. "
        f"No text, no logos, no gym machines."
    )


def prepare_image_engine_in_browser(
    *,
    engine_key: str,
    prompt_text: str,
    account_key: str | None = None,
    reference_image_paths: list[str] | None = None,
    auto_send: bool = False,
) -> AdapterResult:
    if engine_key not in IMAGE_ENGINES:
        raise ValueError(f"Unknown image engine '{engine_key}'. Allowed: {list(IMAGE_ENGINES)}")

    eng = IMAGE_ENGINES[engine_key]
    service_key = eng["service_key"]
    spec = SERVICES[service_key]
    cfg = _load_service_selectors(service_key)
    # Never auto-click Send/Generate on Google Flow (keeps credits manual per policy)
    allow_auto_send = bool(auto_send and engine_key != "google_flow_image")
    from app.brain_service import sanitize_ai_visual_prompt

    prompt_text = sanitize_ai_visual_prompt(prompt_text, append_negatives=True)
    # Enforce account site allowlist BEFORE opening Chromium
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)

    def _find_inp(page: Any):
        sels = list(cfg.get("input_selectors") or []) + [
            "textarea[placeholder*='prompt']",
            "textarea[placeholder*='Describe']",
            "textarea[placeholder*='Create']",
            "rich-textarea div[contenteditable='true']",
            "div[contenteditable='true'][role='textbox']",
            "div[contenteditable='true']",
            "textarea",
        ]
        for sel in sels:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=700):
                    return loc
            except Exception:  # noqa: BLE001
                continue
        return None

    def _execute() -> AdapterResult:
        from app.adapters.web_chat_runner import _wait_and_click_send, attach_reference_images_with_report

        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(eng["url"], service_key)  # noqa: SLF001
        page.bring_to_front()

        # 1. Wait patiently for hydration & verify page state (single reload fallback if blank/slow)
        verdict = {"status": "UNKNOWN", "details": ""}
        inp = None
        load_deadline = time.time() + 30.0
        reloaded_once = False
        while time.time() < load_deadline:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=4000)
            except Exception:  # noqa: BLE001
                pass
            verdict = inspect_page_state(page, spec)
            if verdict["status"] in ("LOGIN_REQUIRED", "CHALLENGE_DETECTED"):
                shot_auth = browser_runtime._save_screenshot(page, account.account_key, f"{engine_key}_auth")  # noqa: SLF001
                return AdapterResult(
                    status="PAUSED_FOR_HUMAN",
                    pause_reason=verdict["status"],
                    message=f"Sign in to {eng['display_name']} manually in the open Chromium window first ({verdict['details']}).",
                    external_url=page.url,
                    screenshot_path=shot_auth,
                    data={
                        "engine_key": engine_key,
                        "account_key": account.account_key,
                        "prompt": prompt_text,
                        "screenshots": {"loaded": shot_auth},
                    },
                )
            if verdict["status"] == "AUTHENTICATED":
                inp = _find_inp(page)
                if inp is not None:
                    break
                if engine_key == "google_flow_image":
                    for np_sel in ("button:has-text('New project')", "a:has-text('New project')", "button:has-text('Create with Flow')"):
                        try:
                            btn = page.locator(np_sel).first
                            if btn.count() > 0 and btn.is_visible(timeout=1000):
                                btn.click(timeout=3000)
                                time.sleep(3.0)
                                break
                        except Exception:  # noqa: BLE001
                            continue
            if not reloaded_once and time.time() > (load_deadline - 15.0) and inp is None:
                try:
                    page.reload(wait_until="domcontentloaded", timeout=15000)
                except Exception:  # noqa: BLE001
                    pass
                reloaded_once = True
            time.sleep(1.0)

        shot_loaded = browser_runtime._save_screenshot(page, account.account_key, f"{engine_key}_loaded")  # noqa: SLF001
        screenshots: dict[str, str | None] = {"loaded": shot_loaded}

        if verdict["status"] != "AUTHENTICATED":
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason=verdict["status"],
                message=f"Sign in to {eng['display_name']} manually in the open Chromium window first ({verdict['details']}).",
                external_url=page.url,
                screenshot_path=shot_loaded,
                data={
                    "engine_key": engine_key,
                    "account_key": account.account_key,
                    "prompt": prompt_text,
                    "screenshots": screenshots,
                },
            )

        # 2. Attach approved reference image(s) (deduplicated, direct input OR '+' trigger menu) & report errors loudly
        attach_report: dict[str, Any] = {"requested_count": 0, "attached": [], "missing": [], "errors": [], "method": None, "preview_verified": False}
        if reference_image_paths:
            attach_report = attach_reference_images_with_report(
                page,
                cfg,
                reference_image_paths,
                max_files=(3 if engine_key == "google_flow_image" else 5),
                wait_for_previews=True,
            )
        attached_files: list[str] = list(attach_report.get("attached") or [])
        attach_errors: list[str] = list(attach_report.get("errors") or [])
        requested_refs = int(attach_report.get("requested_count") or 0)

        # 3. Re-locate composer (upload preview can re-render DOM) & inject prompt cleanly
        prompt_pasted = False
        inp = _find_inp(page)
        if inp is not None and prompt_text.strip():
            try:
                inp.click(timeout=2500)
                time.sleep(0.25)
                try:
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Backspace")
                except Exception:  # noqa: BLE001
                    pass
                page.keyboard.insert_text(prompt_text.strip())
                time.sleep(0.5)
                prompt_pasted = True
            except Exception:  # noqa: BLE001
                try:
                    inp.fill(prompt_text.strip())
                    prompt_pasted = True
                except Exception:  # noqa: BLE001
                    prompt_pasted = False

        shot_ready = browser_runtime._save_screenshot(page, account.account_key, f"{engine_key}_ready")  # noqa: SLF001
        screenshots["ready"] = shot_ready

        # 4. Optionally click Send automatically (ChatGPT Images 0 cr emotions — waits for enabled Send after upload)
        sent_ok = False
        stopped_by_user = False
        if allow_auto_send and prompt_pasted and inp is not None:
            sent_ok, stopped_by_user = _wait_and_click_send(
                page,
                cfg,
                inp,
                prompt_text,
                had_attachments=bool(attached_files),
            )
            time.sleep(1.2)
            shot_sent = browser_runtime._save_screenshot(page, account.account_key, f"{engine_key}_sent")  # noqa: SLF001
            screenshots["sent"] = shot_sent
            final_shot = shot_sent
        else:
            final_shot = shot_ready

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001

        ref_note = (
            f"attached {len(attached_files)}/{requested_refs} ref image(s)"
            + (f" via {attach_report['method']}" if attach_report.get("method") else "")
            if requested_refs
            else "no ref images requested"
        )
        err_suffix = f" [Upload warning: {'; '.join(attach_errors[:2])}]" if attach_errors else ""

        if sent_ok:
            return AdapterResult(
                status="SUCCEEDED",
                pause_reason="SENT_AWAITING_IMAGE",
                message=(
                    f"Opened {eng['display_name']} ({account.display_name}), verified page, "
                    f"{ref_note}, injected prompt & clicked Send!{err_suffix} "
                    "Once finished generating, download/upload the image back onto the card."
                ),
                external_url=page.url,
                screenshot_path=final_shot,
                data={
                    "engine_key": engine_key,
                    "account_key": account.account_key,
                    "prompt": prompt_text,
                    "prompt_pasted": True,
                    "sent": True,
                    "attached_files": attached_files,
                    "missing_files": attach_report.get("missing") or [],
                    "attach_errors": attach_errors,
                    "attach_method": attach_report.get("method"),
                    "preview_verified": bool(attach_report.get("preview_verified")),
                    "screenshots": screenshots,
                },
            )

        if stopped_by_user:
            msg = f"Stopped by user after preparing {eng['display_name']} ({account.display_name})."
        elif prompt_pasted and allow_auto_send:
            msg = f"Opened {eng['display_name']} ({account.display_name}), {ref_note} & pasted prompt{err_suffix} — Send button stayed disabled, click Send manually in Chromium."
        elif prompt_pasted:
            msg = f"Opened {eng['display_name']} ({account.display_name}), {ref_note} & pasted prompt{err_suffix} — select Images mode (not Video) and click Generate when ready."
        else:
            msg = f"Opened {eng['display_name']} ({account.display_name}) but could not locate prompt box — copy & paste manually in the open tab."

        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message=msg,
            external_url=page.url,
            screenshot_path=final_shot,
            data={
                "engine_key": engine_key,
                "account_key": account.account_key,
                "prompt": prompt_text,
                "prompt_pasted": prompt_pasted,
                "sent": False,
                "attached_files": attached_files,
                "missing_files": attach_report.get("missing") or [],
                "attach_errors": attach_errors,
                "attach_method": attach_report.get("method"),
                "preview_verified": bool(attach_report.get("preview_verified")),
                "screenshots": screenshots,
            },
        )

    return browser_runtime._run(_execute, timeout=110.0)  # noqa: SLF001
