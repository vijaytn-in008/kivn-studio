"""Browser-first Image Generation Engine adapter (zero mandatory API keys).

Routes through existing authenticated browser subscriptions:
- Nano Banana / Gemini Images (`gemini.google.com/app`, allowlist: `gemini`)
- Google Flow Images (`flow.google.com`, allowlist: `google_flow`)
- ChatGPT Images (`chatgpt.com`, allowlist: `chatgpt`)

Always pauses cleanly before clicking Generate so the human verifies credentials/credits.
"""
from __future__ import annotations

import time
from typing import Any

from app.adapters.base import AdapterResult
from app.browser.health import SERVICES, inspect_page_state
from app.browser.runtime import browser_runtime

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
) -> AdapterResult:
    if engine_key not in IMAGE_ENGINES:
        raise ValueError(f"Unknown image engine '{engine_key}'. Allowed: {list(IMAGE_ENGINES)}")

    eng = IMAGE_ENGINES[engine_key]
    service_key = eng["service_key"]
    spec = SERVICES[service_key]
    # Enforce account site allowlist BEFORE opening Chromium
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)

    def _execute() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(eng["url"], service_key)  # noqa: SLF001
        page.bring_to_front()
        time.sleep(2.2)

        verdict = inspect_page_state(page, spec)
        if verdict["status"] != "AUTHENTICATED":
            shot = browser_runtime._save_screenshot(page, account.account_key, engine_key)  # noqa: SLF001
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason=verdict["status"],
                message=f"Sign in to {eng['display_name']} manually in the open Chromium window first ({verdict['details']}).",
                external_url=page.url,
                screenshot_path=shot,
                data={"engine_key": engine_key, "account_key": account.account_key, "prompt": prompt_text},
            )

        prompt_pasted = False
        attached_files: list[str] = []
        if reference_image_paths:
            from app.adapters.web_chat_runner import _attach_reference_files

            attached_files = _attach_reference_files(page, spec, reference_image_paths)
        if prompt_text.strip():
            # If Flow is on its home gallery with a "New project" button and no prompt box yet, click it cleanly
            def _find_inp():
                for sel in (
                    "textarea[placeholder*='prompt']",
                    "textarea[placeholder*='Describe']",
                    "textarea[placeholder*='Create']",
                    "rich-textarea div[contenteditable='true']",
                    "div[contenteditable='true'][role='textbox']",
                    "div[contenteditable='true']",
                    "textarea",
                ):
                    try:
                        loc = page.locator(sel).first
                        if loc.count() > 0 and loc.is_visible(timeout=700):
                            return loc
                    except Exception:  # noqa: BLE001
                        continue
                return None

            inp = _find_inp()
            if inp is None and engine_key == "google_flow_image":
                for np_sel in ("button:has-text('New project')", "a:has-text('New project')", "button:has-text('Create with Flow')"):
                    try:
                        btn = page.locator(np_sel).first
                        if btn.count() > 0 and btn.is_visible(timeout=1200):
                            btn.click(timeout=3000)
                            time.sleep(3.5)
                            break
                    except Exception:  # noqa: BLE001
                        continue

            deadline = time.time() + 10.0
            while inp is None and time.time() < deadline:
                inp = _find_inp()
                if inp is None:
                    time.sleep(0.8)

            if inp is not None:
                try:
                    inp.click(timeout=2000)
                    time.sleep(0.25)
                    try:
                        page.keyboard.press("Control+A")
                        page.keyboard.press("Backspace")
                    except Exception:  # noqa: BLE001
                        pass
                    page.keyboard.insert_text(prompt_text.strip())
                    time.sleep(0.4)
                    prompt_pasted = True
                except Exception:  # noqa: BLE001
                    try:
                        inp.fill(prompt_text.strip())
                        prompt_pasted = True
                    except Exception:  # noqa: BLE001
                        prompt_pasted = False

        shot = browser_runtime._save_screenshot(page, account.account_key, engine_key)  # noqa: SLF001
        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        pasted_note = (
            "Prompt pasted into input box — select Images mode (not Video) and click Generate when ready."
            if prompt_pasted
            else "Could not auto-paste into the prompt box — copy & paste it manually in the open tab."
        )
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message=f"Opened {eng['display_name']} ({account.display_name}). {pasted_note}",
            external_url=page.url,
            screenshot_path=shot,
            data={
                "engine_key": engine_key,
                "account_key": account.account_key,
                "prompt": prompt_text,
                "prompt_pasted": prompt_pasted,
                "attached_files": attached_files,
            },
        )

    return browser_runtime._run(_execute, timeout=45.0)  # noqa: SLF001
