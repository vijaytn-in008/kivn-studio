"""Isolated browser-first YouTube Studio adapter (https://studio.youtube.com).

MANDATORY SAFETY RULE:
- Uploads always stop at Private / Draft for human verification.
- Never clicks 'Public' or 'Publish' automatically.
- Strictly opens ONLY the linked owner account for the target channel (HTTP 403 otherwise).
"""
from __future__ import annotations

import json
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


def _find_visible(page: Any, selectors: list[str], timeout_ms: int = 1800) -> Any | None:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=timeout_ms):
                return loc
        except Exception:  # noqa: BLE001
            continue
    return None


def _fill_contenteditable(page: Any, el: Any, text: str) -> bool:
    try:
        el.click(timeout=2000)
        time.sleep(0.2)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        time.sleep(0.15)
        page.keyboard.insert_text(text)
        time.sleep(0.25)
        return True
    except Exception:  # noqa: BLE001
        return False


def prepare_private_draft_upload(
    *,
    video_path: Path | None,
    account_key: str,
    title: str = "",
    description: str = "",
    tags: list[str] | None = None,
    thumbnail_path: Path | None = None,
    audience_declaration: str = "not_made_for_kids",
) -> AdapterResult:
    """Open YouTube Studio inside the strictly linked account, attach MP4, and pre-fill
    Title, Description, Thumbnail, Audience & Tags — stopping safely BEFORE Public/Publish."""
    spec = SERVICES["youtube_studio"]
    cfg = _load_selectors()
    account = browser_runtime.resolve_account(account_key=account_key, service_key="youtube_studio")

    def _execute() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(cfg.get("url", spec.url), "youtube_studio")  # noqa: SLF001
        page.bring_to_front()

        # Poll briefly while YouTube Studio hydrates
        deadline = time.time() + 14.0
        verdict = inspect_page_state(page, spec)
        while verdict["status"] == "UNKNOWN" and time.time() < deadline:
            time.sleep(1.2)
            verdict = inspect_page_state(page, spec)

        if verdict["status"] != "AUTHENTICATED":
            shot = browser_runtime._save_screenshot(page, account.account_key, "youtube_studio")  # noqa: SLF001
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason=verdict["status"],
                message=verdict["details"],
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key},
            )

        report: dict[str, bool] = {
            "file_attached": False,
            "title_filled": False,
            "description_filled": False,
            "thumbnail_attached": False,
            "audience_set": False,
            "tags_filled": False,
        }

        if video_path and video_path.exists():
            create_btn = _find_visible(page, cfg.get("create_button_selectors", []), timeout_ms=2500)
            if create_btn is not None:
                try:
                    create_btn.click()
                    time.sleep(0.8)
                    upload_item = _find_visible(page, cfg.get("upload_menu_selectors", []), timeout_ms=2000)
                    if upload_item is not None:
                        upload_item.click()
                        time.sleep(1.0)
                    for sel in cfg.get("file_input_selectors", []):
                        fi = page.locator(sel).first
                        if fi.count() > 0:
                            fi.set_input_files(str(video_path))
                            report["file_attached"] = True
                            break
                except Exception:  # noqa: BLE001
                    report["file_attached"] = False

        # Wait for the Upload Details dialog to render after attaching MP4
        if report["file_attached"]:
            title_el = None
            t_deadline = time.time() + 18.0
            while title_el is None and time.time() < t_deadline:
                title_el = _find_visible(page, cfg.get("title_selectors", []), timeout_ms=1000)
                if title_el is None:
                    time.sleep(1.0)

            if title_el is not None and title.strip():
                report["title_filled"] = _fill_contenteditable(page, title_el, title.strip()[:100])

            if description.strip():
                desc_el = _find_visible(page, cfg.get("description_selectors", []), timeout_ms=2000)
                if desc_el is not None:
                    report["description_filled"] = _fill_contenteditable(page, desc_el, description.strip()[:5000])

            if thumbnail_path and thumbnail_path.exists():
                for sel in cfg.get("thumbnail_input_selectors", []):
                    try:
                        ti = page.locator(sel).first
                        if ti.count() > 0:
                            ti.set_input_files(str(thumbnail_path))
                            report["thumbnail_attached"] = True
                            time.sleep(0.8)
                            break
                    except Exception:  # noqa: BLE001
                        continue

            aud_sels = (
                cfg.get("made_for_kids_selectors", [])
                if audience_declaration == "made_for_kids"
                else cfg.get("not_kids_selectors", [])
            )
            aud_el = _find_visible(page, aud_sels, timeout_ms=2000)
            if aud_el is not None:
                try:
                    aud_el.scroll_into_view_if_needed(timeout=1500)
                    aud_el.click(timeout=1500)
                    report["audience_set"] = True
                except Exception:  # noqa: BLE001
                    pass

            clean_tags = [t.strip() for t in (tags or []) if t.strip()]
            if clean_tags:
                show_more = _find_visible(page, cfg.get("show_more_selectors", []), timeout_ms=1800)
                if show_more is not None:
                    try:
                        show_more.scroll_into_view_if_needed(timeout=1500)
                        show_more.click(timeout=1500)
                        time.sleep(0.7)
                    except Exception:  # noqa: BLE001
                        pass
                tags_el = _find_visible(page, cfg.get("tags_input_selectors", []), timeout_ms=2000)
                if tags_el is not None:
                    try:
                        tags_el.scroll_into_view_if_needed(timeout=1500)
                        tags_el.click(timeout=1500)
                        joined = ", ".join(clean_tags)[:480] + ","
                        page.keyboard.insert_text(joined)
                        time.sleep(0.3)
                        report["tags_filled"] = True
                    except Exception:  # noqa: BLE001
                        pass

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        shot = browser_runtime._save_screenshot(page, account.account_key, "youtube_studio")  # noqa: SLF001
        filled_list = [k.replace("_", " ") for k, v in report.items() if v]
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="PRIVATE_DRAFT_HANDOFF",
            message=(
                f"YouTube Studio opened via '{account.display_name}'. "
                f"Auto-completed: {', '.join(filled_list) if filled_list else 'none (use exported metadata pack)'}. "
                "Select PRIVATE visibility and review before publishing — Kivn Studio never clicks Public automatically."
            ),
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, **report, "forced_visibility": "private"},
        )

    return browser_runtime._run(_execute, timeout=110.0)  # noqa: SLF001
