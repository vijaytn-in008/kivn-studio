"""Isolated browser-first adapter for Google Flow Music / MusicFX."""
from __future__ import annotations

import time
from typing import Any

from app.adapters.base import AdapterResult
from app.browser.health import SERVICES, inspect_page_state
from app.browser.runtime import browser_runtime

FLOW_MUSIC_SPEC = SERVICES["google_flow_music"]


def open_flow_music_in_browser(
    *,
    prompt_text: str,
    account_key: str | None = None,
) -> AdapterResult:
    """Open Google Flow Music / MusicFX, paste instrumental prompt, and pause cleanly for human Generate."""
    spec = FLOW_MUSIC_SPEC
    # Allow either google_flow_music OR google_flow permission (same labs.google origin)
    try:
        account = browser_runtime.resolve_account(account_key=account_key, service_key="google_flow_music")
    except Exception:  # noqa: BLE001
        account = browser_runtime.resolve_account(account_key=account_key, service_key="google_flow")

    def _run() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(spec.url, "google_flow_music")  # noqa: SLF001
        if spec.url not in (page.url or ""):
            page.goto(spec.url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        time.sleep(2.0)

        verdict = inspect_page_state(page, spec)
        if verdict["status"] != "AUTHENTICATED":
            shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow_music")  # noqa: SLF001
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason=verdict["status"],
                message=verdict["details"],
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key, "prompt": prompt_text},
            )

        pasted = False
        for sel in ("textarea", "div[contenteditable='true']"):
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=1500):
                    loc.click(timeout=2000)
                    time.sleep(0.2)
                    try:
                        page.keyboard.press("Control+A")
                        page.keyboard.press("Backspace")
                    except Exception:  # noqa: BLE001
                        pass
                    page.keyboard.insert_text(prompt_text)
                    pasted = True
                    break
            except Exception:  # noqa: BLE001
                continue

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        shot = browser_runtime._save_screenshot(page, account.account_key, "google_flow_music")  # noqa: SLF001
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message=(
                f"Opened Google Flow Music ({account.display_name}). "
                + ("Prompt pasted — click Generate manually, then download to capture directly into your Music Library." if pasted else "Paste the copied prompt and click Generate.")
            ),
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, "prompt": prompt_text, "prompt_pasted": pasted},
        )

    return browser_runtime._run(_run, timeout=45.0)  # noqa: SLF001
