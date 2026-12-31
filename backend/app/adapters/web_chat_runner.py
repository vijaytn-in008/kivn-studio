"""Shared Playwright runner for ChatGPT, Gemini, and Claude web adapters.

Strict safety & reliability rules:
- Runs strictly through `browser_runtime` single-thread executor (sequential, 1 profile).
- Checks account site allowlist first (raises AccountAccessDenied -> HTTP 403).
- Always navigates to a fresh New Chat URL when reusing a tab inside an old thread.
- Verifies text actually entered the prompt box before clicking Send.
- Pauses cleanly to PAUSED_FOR_HUMAN on login/CAPTCHA/limit/site-error/DOM changes.
- Captures screenshot + conversation URL + extracted response text.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from app.adapters.base import AdapterResult
from app.ai_contract import (
    build_in_chat_json_repair_prompt,
    extract_last_non_placeholder_json,
    looks_like_placeholder_template,
    validate_inbound_json_contract,
)
from app.browser.health import SERVICES, inspect_page_state
from app.browser.runtime import browser_runtime

_stop_event = threading.Event()
_run_state_lock = threading.Lock()
_active_run_state: dict[str, Any] = {
    "running": False,
    "service_key": None,
    "account_key": None,
    "phase": "idle",
    "message": "",
    "started_at": None,
    "stop_requested": False,
}


def _set_run_state(**updates: Any) -> None:
    with _run_state_lock:
        _active_run_state.update(updates)


def get_browser_run_state() -> dict[str, Any]:
    with _run_state_lock:
        st = dict(_active_run_state)
    started = st.get("started_at")
    st["elapsed_sec"] = round(max(0.0, time.time() - started), 1) if (st.get("running") and started) else 0.0
    return st


def request_stop_browser_run() -> dict[str, Any]:
    _stop_event.set()
    _set_run_state(stop_requested=True, phase="stopping", message="Stop requested by user — pausing active run...")
    return get_browser_run_state()


def _reset_stop_for_new_run(service_key: str, account_key: str | None) -> None:
    _stop_event.clear()
    _set_run_state(
        running=True,
        service_key=service_key,
        account_key=account_key,
        phase="loading",
        message=f"Opening {service_key}...",
        started_at=time.time(),
        stop_requested=False,
    )


def _sleep_interruptible(seconds: float) -> bool:
    """Sleep in short slices; return True if user requested Stop."""
    deadline = time.time() + max(0.0, seconds)
    while time.time() < deadline:
        if _stop_event.is_set():
            return True
        time.sleep(min(0.4, max(0.05, deadline - time.time())))
    return _stop_event.is_set()


def _find_enabled_send_button(page: Any, selectors: list[str], timeout_ms: int = 800) -> Any | None:
    for sel in selectors:
        try:
            locs = page.locator(sel)
            count = min(locs.count(), 4)
            for idx in range(count - 1, -1, -1):
                loc = locs.nth(idx)
                if not loc.is_visible(timeout=timeout_ms):
                    continue
                aria_dis = (loc.get_attribute("aria-disabled") or "").lower()
                if aria_dis == "true":
                    continue
                try:
                    if loc.is_disabled(timeout=300):
                        continue
                except Exception:  # noqa: BLE001
                    pass
                return loc
        except Exception:  # noqa: BLE001
            continue
    return None


def _wait_and_click_send(
    page: Any,
    cfg: dict[str, Any],
    inp: Any,
    prompt_text: str,
    *,
    had_attachments: bool = False,
) -> tuple[bool, bool]:
    """Wait for the Send button to become enabled (crucial after image upload) and click it cleanly.

    Returns (clicked_or_submitted, stopped_by_user).
    """
    send_sels = list(cfg.get("send_selectors", [])) + ["button[type='submit']"]
    gen_sels = list(cfg.get("generating_selectors", []))
    snippet = prompt_text.strip()[:24].lower()

    wait_sec = 22.0 if had_attachments else 14.0
    send_deadline = time.time() + wait_sec
    _set_run_state(phase="waiting_send", message="Waiting for Send button to be ready...")

    clicked = False
    while time.time() < send_deadline:
        if _stop_event.is_set():
            return False, True
        btn = _find_enabled_send_button(page, send_sels, timeout_ms=600)
        if btn is not None:
            try:
                btn.scroll_into_view_if_needed(timeout=1500)
            except Exception:  # noqa: BLE001
                pass
            try:
                btn.click(timeout=3500)
                clicked = True
                break
            except Exception:  # noqa: BLE001
                try:
                    btn.click(force=True, timeout=2500)
                    clicked = True
                    break
                except Exception:  # noqa: BLE001
                    pass
        if _sleep_interruptible(0.8):
            return False, True

    if not clicked:
        try:
            inp.focus(timeout=1500)
        except Exception:  # noqa: BLE001
            pass
        try:
            page.keyboard.press("Enter")
            clicked = True
        except Exception:  # noqa: BLE001
            clicked = False

    # Verify submission actually cleared input or started generation; retry ONCE cleanly if needed
    if _sleep_interruptible(1.8):
        return False, True

    def _looks_submitted() -> bool:
        if _is_generating(page, gen_sels):
            return True
        cur_in = _read_input_text(inp).lower()
        return not snippet or snippet not in cur_in

    if not _looks_submitted():
        retry_btn = _find_enabled_send_button(page, send_sels, timeout_ms=900)
        if retry_btn is not None:
            try:
                retry_btn.click(force=True, timeout=3000)
            except Exception:  # noqa: BLE001
                pass
        else:
            try:
                inp.focus(timeout=1000)
                page.keyboard.press("Enter")
            except Exception:  # noqa: BLE001
                pass
        if _sleep_interruptible(1.5):
            return False, True

    return clicked or _looks_submitted(), False

SITE_ERROR_HINTS = (
    "i seem to be encountering an error",
    "something went wrong",
    "unable to generate a response",
    "there was an error generating a response",
)


def _load_selectors(adapter_dir: Path) -> dict[str, Any]:
    with (adapter_dir / "selectors.json").open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _is_existing_thread_url(service_key: str, url: str) -> bool:
    u = (url or "").lower()
    if service_key == "gemini":
        return bool(re.search(r"gemini\.google\.com/app/[a-z0-9_-]{6,}", u))
    if service_key == "chatgpt":
        return "/c/" in u
    if service_key == "claude":
        return "/chat/" in u
    return False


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


def _is_generating(page: Any, selectors: list[str]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=300):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _read_text_from_frame(frame: Any, selectors: list[str]) -> str:
    # Code tab inside Gemini's Tree | Code widget (may be button or role=tab, main page or iframe)
    for tab_sel in ("button:has-text('Code')", "[role='tab']:has-text('Code')"):
        try:
            tab = frame.locator(tab_sel).last
            if tab.count() > 0 and tab.is_visible(timeout=250):
                tab.click(timeout=600)
                time.sleep(0.45)
                break
        except Exception:  # noqa: BLE001
            continue

    code_sels = [
        ".cm-content",
        "pre code",
        "code[class*='json']",
        "[data-test-id='code-content']",
        "pre",
        *selectors,
    ]
    best = ""
    for sel in code_sels:
        try:
            locs = frame.locator(sel)
            count = locs.count()
            if count > 0:
                text = (locs.nth(count - 1).inner_text(timeout=2500) or "").strip()
                if len(text) > len(best) and len(text) > 15:
                    # Prefer valid/JSON-looking payload immediately
                    if '"concepts"' in text or (text.startswith("{") and text.endswith("}")):
                        return text
                    best = text
        except Exception:  # noqa: BLE001
            continue
    return best


def _looks_like_placeholder_template(text: str) -> bool:
    """Reject raw prompt schema examples or echoed user prompt bubbles."""
    return looks_like_placeholder_template(text)


def _clean_extracted_text(text: str) -> str:
    t = (text or "").strip()
    for prefix in ("ChatGPT said:\n", "ChatGPT said:", "Gemini said:\n"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    return t


def _extract_last_non_placeholder_json(blob: str) -> str:
    """Scan page text for balanced top-level JSON objects, skipping prompt schema templates."""
    return extract_last_non_placeholder_json(blob)


LIMIT_REACHED_HINTS = (
    "you've reached your limit",
    "you have reached your limit",
    "usage limit",
    "rate limit",
    "limit reached",
    "too many requests",
    "quota exceeded",
    "try again after",
    "limit resets",
    "out of messages",
)


def compute_adaptive_timeouts(
    reference_image_paths: list[str] | None,
    prompt_text: str = "",
) -> dict[str, int]:
    """Scale upload settle wait & response timeout dynamically by attachment count + prompt size."""
    img_count = sum(1 for p in (reference_image_paths or []) if p and Path(p).exists())
    long_bonus = 30 if len(prompt_text or "") > 4000 else 0
    upload_wait_sec = min(120, 8 + 12 * img_count) if img_count > 0 else 0
    response_wait_sec = min(420, 180 + 25 * img_count + long_bonus)
    return {
        "image_count": img_count,
        "upload_wait_sec": upload_wait_sec,
        "response_wait_sec": response_wait_sec,
    }


def _detect_limit_or_error(text: str) -> str | None:
    low = (text or "").lower()
    if any(h in low for h in LIMIT_REACHED_HINTS):
        return "LIMIT_REACHED"
    if any(h in low for h in SITE_ERROR_HINTS):
        return "SITE_ERROR"
    return None


def _capture_pre_fallback_burst(page: Any, account_key: str, service_key: str, count: int = 2) -> list[str]:
    """Capture rapid confirmation screenshots right before pausing / falling back."""
    shots: list[str] = []
    for _ in range(max(1, count)):
        try:
            s = browser_runtime._save_screenshot(page, account_key, service_key)  # noqa: SLF001
            if s:
                shots.append(s)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.35)
    return shots


def _latest_response_text(page: Any, selectors: list[str], *, switch_to_code_tab: bool = False) -> str:
    if switch_to_code_tab:
        # Check main page and all child frames (Gemini's JSON Tree|Code viewer may live in a frame or CodeMirror)
        best = _read_text_from_frame(page, selectors)
        if not _looks_like_placeholder_template(best) and ('"concepts"' in best or (best.startswith("{") and best.endswith("}"))):
            return best
        for frame in getattr(page, "frames", []):
            if frame == page.main_frame:
                continue
            cand = _read_text_from_frame(frame, selectors)
            if _looks_like_placeholder_template(cand):
                continue
            if '"concepts"' in cand or (cand.startswith("{") and cand.endswith("}")):
                return cand
            if len(cand) > len(best):
                best = cand
        if best and not _looks_like_placeholder_template(best):
            return best

    first_valid_text = ""
    for sel in selectors:
        try:
            locs = page.locator(sel)
            count = locs.count()
            for idx in range(count - 1, -1, -1):
                raw = (locs.nth(idx).inner_text(timeout=3000) or "").strip()
                text = _clean_extracted_text(raw)
                if len(text) <= 15 or _looks_like_placeholder_template(text):
                    continue
                if not first_valid_text:
                    first_valid_text = text
                # Prefer a complete balanced non-placeholder JSON object over prose/preamble
                if "{" in text and "}" in text:
                    json_cand = _extract_last_non_placeholder_json(text)
                    if json_cand:
                        return json_cand
        except Exception:  # noqa: BLE001
            continue

    if first_valid_text:
        return first_valid_text

    # Selector-agnostic fallback: scan main/body innerText for balanced non-placeholder JSON objects
    for container_sel in ("main", "body"):
        try:
            c = page.locator(container_sel).first
            if c.count() > 0:
                blob = c.inner_text(timeout=3000) or ""
                found_json = _extract_last_non_placeholder_json(blob)
                if found_json:
                    return found_json
        except Exception:  # noqa: BLE001
            continue

    return ""


def _find_recent_thread_url(page: Any, service_key: str, title_hint: str | None) -> str | None:
    """When on a blank home page, match a sidebar recent chat by title keywords."""
    if service_key != "chatgpt" or not title_hint:
        return None
    words = {w for w in re.findall(r"[a-z0-9]+", title_hint.lower()) if len(w) >= 4}
    if not words:
        return None
    best_url = None
    best_score = 0
    try:
        links = page.locator("nav a[href*='/c/'], aside a[href*='/c/'], a[href*='/c/']")
        count = min(links.count(), 25)
        for i in range(count):
            el = links.nth(i)
            txt = (el.inner_text(timeout=400) or "").lower()
            href = el.get_attribute("href") or ""
            if "/c/" not in href:
                continue
            link_words = set(re.findall(r"[a-z0-9]+", txt))
            score = len(words & link_words)
            if score > best_score:
                best_score = score
                best_url = href if href.startswith("http") else f"https://chatgpt.com{href}"
    except Exception:  # noqa: BLE001
        return None
    return best_url if best_score >= 1 else None


def extract_active_response(
    *,
    service_key: str,
    adapter_dir: Path,
    account_key: str | None = None,
    thread_url: str | None = None,
    chat_title_hint: str | None = None,
) -> AdapterResult:
    """Extract the latest response from an already-open tab, saved thread URL, or matching recent chat (0 extra tokens)."""
    spec = SERVICES[service_key]
    cfg = _load_selectors(adapter_dir)
    target_url = (thread_url or "").strip() or cfg.get("url", spec.url)
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)

    def _execute() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(target_url, service_key)  # noqa: SLF001
        page.bring_to_front()
        if thread_url and thread_url.strip() and thread_url.strip() not in (page.url or ""):
            page.goto(thread_url.strip(), wait_until="domcontentloaded", timeout=30000)
            time.sleep(3.0)
        elif not _is_existing_thread_url(service_key, page.url):
            time.sleep(1.5)
            matched = _find_recent_thread_url(page, service_key, chat_title_hint)
            if matched:
                page.goto(matched, wait_until="domcontentloaded", timeout=30000)
                time.sleep(3.0)
        else:
            time.sleep(1.5)

        # Wait briefly for hydrated content / JSON viewer
        latest = ""
        for _ in range(5):
            latest = _latest_response_text(
                page,
                cfg.get("response_selectors", []),
                switch_to_code_tab=(service_key == "gemini"),
            )
            if latest and len(latest) > 30:
                break
            time.sleep(1.2)

        shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
        if not latest:
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason="EXTRACTION_TIMEOUT",
                message=f"Could not extract content from {page.url}. Click Copy in the browser tab and paste manually.",
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key},
            )
        return AdapterResult(
            status="SUCCEEDED",
            message=f"Extracted {len(latest)} chars from existing {spec.display_name} thread (0 extra tokens).",
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, "response_text": latest},
        )

    return browser_runtime._run(_execute, timeout=60.0)  # noqa: SLF001


def _read_input_text(inp: Any) -> str:
    try:
        val = inp.input_value(timeout=400)
        if val is not None:
            return val.strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        return (inp.inner_text(timeout=400) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _type_prompt_safely(page: Any, inp: Any, prompt_text: str) -> bool:
    try:
        inp.scroll_into_view_if_needed(timeout=2000)
    except Exception:  # noqa: BLE001
        pass
    try:
        inp.click(timeout=4000)
    except Exception:  # noqa: BLE001
        try:
            inp.click(force=True, timeout=2500)
        except Exception:  # noqa: BLE001
            try:
                inp.evaluate("(el) => el.focus()")
            except Exception:  # noqa: BLE001
                return False
    time.sleep(0.25)
    try:
        inp.fill("")
    except Exception:  # noqa: BLE001
        try:
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
        except Exception:  # noqa: BLE001
            pass
    time.sleep(0.15)

    # First attempt: Playwright insert_text works reliably on contenteditable (Gemini/ProseMirror/ChatGPT)
    try:
        page.keyboard.insert_text(prompt_text)
        time.sleep(0.35)
    except Exception:  # noqa: BLE001
        pass

    snippet = prompt_text.strip()[:24].lower()
    if snippet and snippet in _read_input_text(inp).lower():
        return True

    # Fallback: fill()
    try:
        inp.fill(prompt_text)
        time.sleep(0.35)
    except Exception:  # noqa: BLE001
        pass
    return bool(snippet and snippet in _read_input_text(inp).lower())


def dedupe_existing_paths(paths: list[str] | None, *, max_files: int = 5) -> tuple[list[str], list[str]]:
    """Return (unique_existing_paths, missing_paths) preserving order without duplicates."""
    unique: list[str] = []
    missing: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        if not raw or not str(raw).strip():
            continue
        p = Path(str(raw)).expanduser()
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.exists() and p.is_file():
            if len(unique) < max_files:
                unique.append(str(p.resolve()))
        else:
            missing.append(str(raw))
    return unique, missing


def _find_best_image_file_input(page: Any, selectors: list[str]) -> Any | None:
    """Prefer image-accepting / multi-file inputs; skip audio-only or video-only inputs."""
    for sel in selectors:
        try:
            locs = page.locator(sel)
            count = min(locs.count(), 8)
            for idx in range(count):
                loc = locs.nth(idx)
                accept = (loc.get_attribute("accept") or "").lower()
                if accept and "image" not in accept and "*" not in accept:
                    # Skip dedicated audio/video/text-only inputs when uploading images
                    if any(t in accept for t in ("audio/", "video/", "text/", "application/pdf")):
                        continue
                return loc
        except Exception:  # noqa: BLE001
            continue
    return None


def _wait_for_upload_thumbnails(page: Any, *, expected_count: int, max_wait_sec: float) -> bool:
    """Wait briefly for uploaded reference image previews to render and upload spinners to clear."""
    if expected_count <= 0:
        return True
    spinner_sels = [
        "mat-progress-bar",
        "mat-spinner",
        "[aria-label*='Uploading']",
        "[data-testid*='upload-progress']",
        ".animate-spin",
    ]
    preview_sels = [
        "img[src^='blob:']",
        "img[src^='data:image']",
        "button[aria-label*='Remove']",
        "button[aria-label*='remove']",
        "[data-testid*='attachment']",
        "[data-testid*='file-preview']",
    ]
    deadline = time.time() + max(2.0, min(max_wait_sec, 60.0))
    saw_preview = False
    start = time.time()
    while time.time() < deadline:
        uploading = _is_generating(page, spinner_sels)
        if not saw_preview:
            for ps in preview_sels:
                try:
                    if page.locator(ps).count() > 0:
                        saw_preview = True
                        break
                except Exception:  # noqa: BLE001
                    continue
        if saw_preview and not uploading and (time.time() - start) >= 1.5:
            return True
        if not uploading and (time.time() - start) >= 4.0:
            break
        time.sleep(0.75)
    return saw_preview


def attach_reference_images_with_report(
    page: Any,
    cfg: dict[str, Any],
    reference_image_paths: list[str] | None,
    *,
    max_files: int = 5,
    wait_for_previews: bool = True,
) -> dict[str, Any]:
    """Attach approved local reference images via direct input OR `+`/Upload file-chooser trigger.

    Deduplicates paths, supports both `file_input_selectors` and `upload_selectors`,
    and reports real errors instead of silently pretending attachments succeeded.
    """
    unique_paths, missing_paths = dedupe_existing_paths(reference_image_paths, max_files=max_files)
    report: dict[str, Any] = {
        "requested_count": len(unique_paths) + len(missing_paths),
        "attached": [],
        "missing": missing_paths,
        "errors": [],
        "method": None,
        "preview_verified": False,
    }
    if not unique_paths:
        if missing_paths:
            report["errors"].append(f"Reference file(s) not found on disk: {', '.join(missing_paths)}")
        return report

    sels = list(cfg.get("file_input_selectors") or []) + [
        s for s in (cfg.get("upload_selectors") or []) if s not in (cfg.get("file_input_selectors") or [])
    ]
    if "input[type='file']" not in sels:
        sels.append("input[type='file']")

    # Strategy A: direct hidden/visible image <input type='file'>
    file_inp = _find_best_image_file_input(page, sels)
    if file_inp is not None:
        try:
            file_inp.set_input_files(unique_paths)
            report["attached"] = list(unique_paths)
            report["method"] = "direct_input"
        except Exception as exc:  # noqa: BLE001
            # Single-file input fallback (attach 1st file cleanly rather than crashing/sending 0)
            if len(unique_paths) > 1:
                try:
                    file_inp.set_input_files(unique_paths[0])
                    report["attached"] = [unique_paths[0]]
                    report["method"] = "direct_input_single"
                    report["errors"].append(
                        f"Upload input accepted only 1 file at a time (attached 1/{len(unique_paths)}): {exc}"
                    )
                except Exception as exc2:  # noqa: BLE001
                    report["errors"].append(f"direct_input failed: {exc2}")
            else:
                report["errors"].append(f"direct_input failed: {exc}")

    # Strategy B: click `+` / Attach / Add media trigger (handles lazy file inputs & menus)
    if not report["attached"]:
        trigger_sels = list(cfg.get("upload_trigger_selectors") or [])
        submenu_sels = list(cfg.get("upload_submenu_selectors") or [])
        for tsel in trigger_sels:
            try:
                btn = page.locator(tsel).first
                if btn.count() == 0 or not btn.is_visible(timeout=700):
                    continue
                # First try direct file-chooser on trigger click
                try:
                    with page.expect_file_chooser(timeout=2500) as fc_info:
                        btn.click(timeout=2500)
                    fc = fc_info.value
                    fc.set_files(unique_paths if fc.is_multiple() else unique_paths[0])
                    report["attached"] = list(unique_paths) if fc.is_multiple() else [unique_paths[0]]
                    report["method"] = f"file_chooser:{tsel}"
                    break
                except Exception:  # noqa: BLE001
                    # Trigger may have opened a menu with a submenu item or injected a new input[type='file']
                    time.sleep(0.5)
                    new_inp = _find_best_image_file_input(page, sels)
                    if new_inp is not None:
                        try:
                            new_inp.set_input_files(unique_paths)
                            report["attached"] = list(unique_paths)
                            report["method"] = f"post_trigger_input:{tsel}"
                            break
                        except Exception as exc_new:  # noqa: BLE001
                            report["errors"].append(f"post_trigger_input({tsel}) failed: {exc_new}")
                    for sm_sel in submenu_sels:
                        try:
                            sm = page.locator(sm_sel).first
                            if sm.count() == 0 or not sm.is_visible(timeout=600):
                                continue
                            with page.expect_file_chooser(timeout=3000) as fc_info2:
                                sm.click(timeout=2500)
                            fc2 = fc_info2.value
                            fc2.set_files(unique_paths if fc2.is_multiple() else unique_paths[0])
                            report["attached"] = list(unique_paths) if fc2.is_multiple() else [unique_paths[0]]
                            report["method"] = f"submenu_file_chooser:{sm_sel}"
                            break
                        except Exception as exc_sm:  # noqa: BLE001
                            report["errors"].append(f"submenu({sm_sel}) failed: {exc_sm}")
                    if report["attached"]:
                        break
                    try:
                        page.keyboard.press("Escape")
                    except Exception:  # noqa: BLE001
                        pass
            except Exception as exc_t:  # noqa: BLE001
                report["errors"].append(f"trigger({tsel}) failed: {exc_t}")

    if report["attached"] and wait_for_previews:
        wait_budget = min(45.0, 6.0 + 8.0 * len(report["attached"]))
        report["preview_verified"] = _wait_for_upload_thumbnails(
            page,
            expected_count=len(report["attached"]),
            max_wait_sec=wait_budget,
        )
    elif not report["attached"] and not report["errors"]:
        report["errors"].append("No working image upload input or Attach button found on the page.")

    return report


def _attach_reference_images(page: Any, cfg: dict[str, Any], reference_image_paths: list[str] | None) -> list[str]:
    """Backward-compatible wrapper returning attached file paths."""
    rep = attach_reference_images_with_report(page, cfg, reference_image_paths)
    return list(rep.get("attached") or [])


def _poll_for_chat_response(
    page: Any,
    cfg: dict[str, Any],
    account: Any,
    service_key: str,
    spec: Any,
    *,
    prev_text: str,
    wait_sec: int,
    adaptive: dict[str, int],
    phase_label: str = "waiting_output",
    message_prefix: str = "Waiting for",
) -> dict[str, Any]:
    """Poll the active chat tab until generation finishes, stops, hits a limit/error, or times out."""
    deadline = time.time() + wait_sec
    grace_count = 0
    max_graces = 2
    latest = ""
    stable_hits = 0
    _set_run_state(
        phase=phase_label,
        message=f"{message_prefix} {spec.display_name} response (adaptive timeout: {wait_sec}s)...",
    )
    if _sleep_interruptible(2.5):
        return {"outcome": "STOPPED", "latest": latest, "still_generating": False}

    while True:
        if _stop_event.is_set():
            return {"outcome": "STOPPED", "latest": latest, "still_generating": True}
        now = time.time()
        generating = _is_generating(page, cfg.get("generating_selectors", []))
        if now >= deadline:
            if (generating or (latest and latest != prev_text)) and grace_count < max_graces:
                grace_count += 1
                deadline = now + 60.0
                _set_run_state(
                    phase=phase_label,
                    message=f"{spec.display_name} already started answering — extending wait (+60s, grace {grace_count}/{max_graces})...",
                )
            else:
                break

        current = _latest_response_text(page, cfg.get("response_selectors", []))
        if (not current or current == prev_text) and not generating and not latest:
            for alert_sel in ("[role='alert']", "[role='dialog']"):
                try:
                    aloc = page.locator(alert_sel)
                    acount = min(aloc.count(), 3)
                    for aidx in range(acount):
                        atxt = (aloc.nth(aidx).inner_text(timeout=400) or "").strip()
                        aerr = _detect_limit_or_error(atxt)
                        if aerr:
                            burst = _capture_pre_fallback_burst(page, account.account_key, service_key, count=2)
                            return {
                                "outcome": "ALERT_ERROR",
                                "error_kind": aerr,
                                "error_text": atxt,
                                "burst": burst,
                                "latest": atxt,
                                "still_generating": False,
                            }
                except Exception:  # noqa: BLE001
                    continue
        if current and current != prev_text:
            err_kind = _detect_limit_or_error(current)
            if err_kind and not generating:
                burst = _capture_pre_fallback_burst(page, account.account_key, service_key, count=2)
                return {
                    "outcome": "ALERT_ERROR",
                    "error_kind": err_kind,
                    "error_text": current,
                    "burst": burst,
                    "latest": current,
                    "still_generating": False,
                }
            stripped = current.strip()
            has_json_open = "{" in stripped
            unbalanced_json = has_json_open and (stripped.count("{") > stripped.count("}"))
            looks_incomplete_json = unbalanced_json or (stripped.startswith("{") and not stripped.endswith("}"))
            needed_stable = 10 if looks_incomplete_json else 2
            if current == latest and not generating:
                stable_hits += 1
                if stable_hits >= needed_stable:
                    break
            else:
                latest = current
                stable_hits = 0
                _set_run_state(phase="receiving", message=f"Receiving response from {spec.display_name} ({len(current)} chars)...")
        if _sleep_interruptible(1.2):
            return {"outcome": "STOPPED", "latest": latest, "still_generating": generating}

    # Final extraction pass: click Gemini's Code tab if a Tree|Code widget rendered
    if latest and service_key == "gemini":
        code_text = _latest_response_text(page, cfg.get("response_selectors", []), switch_to_code_tab=True)
        if code_text and ("{" in code_text or len(code_text) >= len(latest)):
            latest = code_text

    still_generating = _is_generating(page, cfg.get("generating_selectors", []))
    return {"outcome": "DONE", "latest": latest, "still_generating": still_generating}


def run_web_chat_prompt(
    *,
    service_key: str,
    adapter_dir: Path,
    prompt_text: str,
    account_key: str | None = None,
    max_wait_sec: int | None = None,
    new_chat: bool = True,
    reference_image_paths: list[str] | None = None,
    expected_stage_contract: str | None = None,
) -> AdapterResult:
    """Submit a prompt to ChatGPT/Gemini/Claude inside the routed persistent Chromium profile.

    Includes adaptive upload/response timeouts scaled by attachment count & prompt size,
    rapid pre-fallback screenshot burst, live-streaming grace protection, limit detection,
    interruptible Stop support, balanced JSON extraction, and optional **max-1** same-tab
    JSON repair (never triggered on rate-limit/quota pauses or active streaming).
    """
    spec = SERVICES[service_key]
    cfg = _load_selectors(adapter_dir)
    base_url = cfg.get("url", spec.url)
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)
    adaptive = compute_adaptive_timeouts(reference_image_paths, prompt_text)
    effective_wait_sec = int(max_wait_sec) if max_wait_sec is not None else int(adaptive["response_wait_sec"])
    _reset_stop_for_new_run(service_key, account.account_key)

    def _paused(reason: str, msg: str, page: Any | None = None, extra_data: dict[str, Any] | None = None) -> AdapterResult:
        shot = None
        url = base_url
        if page is not None:
            try:
                url = page.url or base_url
                shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
        data = {"account_key": account.account_key, "manual_prompt": prompt_text}
        if extra_data:
            data.update(extra_data)
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason=reason,
            message=msg,
            external_url=url,
            screenshot_path=shot,
            data=data,
        )

    def _execute() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(base_url, service_key)  # noqa: SLF001
        page.bring_to_front()
        if _sleep_interruptible(1.5):
            return _paused("STOPPED_BY_USER", "Stopped by user before loading completed.", page)

        # Always start from a clean New Chat URL instead of accidentally appending to a stale/errored thread
        if new_chat and _is_existing_thread_url(service_key, page.url):
            _set_run_state(phase="loading", message=f"Opening fresh {spec.display_name} chat...")
            page.goto(base_url, wait_until="domcontentloaded", timeout=35000)
            if _sleep_interruptible(2.5):
                return _paused("STOPPED_BY_USER", "Stopped by user while opening fresh chat.", page)

        # Retry waiting patiently for slow SPA hydration (up to 35s) before reporting LOGIN_REQUIRED / UI_CHANGED
        inp = None
        last_verdict = {"status": "UNKNOWN", "details": ""}
        hydrate_deadline = time.time() + 35.0
        _set_run_state(phase="hydrating", message=f"Waiting for {spec.display_name} to load...")
        reloaded_once = False
        while time.time() < hydrate_deadline:
            if _stop_event.is_set():
                return _paused("STOPPED_BY_USER", f"Stopped by user while loading {spec.display_name}.", page)
            inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=1000)
            if inp is not None:
                break
            last_verdict = inspect_page_state(page, spec)
            if last_verdict["status"] in ("CHALLENGE_DETECTED", "LOGIN_REQUIRED"):
                # Allow 4s grace in case Google/OpenAI redirect settles onto app URL
                if _sleep_interruptible(2.0):
                    return _paused("STOPPED_BY_USER", "Stopped by user during auth check.", page)
                recheck = inspect_page_state(page, spec)
                if recheck["status"] in ("CHALLENGE_DETECTED", "LOGIN_REQUIRED"):
                    return _paused(recheck["status"], recheck["details"], page)
            elif not reloaded_once and (hydrate_deadline - time.time()) < 14.0:
                reloaded_once = True
                _set_run_state(phase="retrying_load", message=f"{spec.display_name} is slow — retrying reload...")
                try:
                    page.reload(wait_until="domcontentloaded", timeout=30000)
                except Exception:  # noqa: BLE001
                    pass
            if _sleep_interruptible(1.2):
                return _paused("STOPPED_BY_USER", f"Stopped by user while loading {spec.display_name}.", page)

        if inp is None:
            return _paused(
                "UI_CHANGED",
                (
                    f"{spec.display_name} took too long to load or its prompt box was not found. "
                    "Retry / Rerun the run, reload the open browser tab, or use manual copy/paste fallback."
                ),
                page,
            )

        _set_run_state(phase="attaching", message=f"Attaching {adaptive['image_count']} reference image(s) & pasting prompt...")
        attached_files = _attach_reference_images(page, cfg, reference_image_paths)
        if _stop_event.is_set():
            return _paused("STOPPED_BY_USER", "Stopped by user after attaching references.", page)
        # Adaptive upload settle wait based on how many images were attached
        if attached_files:
            up_wait = max(2.0, float(adaptive["upload_wait_sec"]))
            _set_run_state(phase="uploading_images", message=f"Waiting up to {int(up_wait)}s for {len(attached_files)} image(s) to finish uploading...")
            up_start = time.time()
            up_end = up_start + up_wait
            while time.time() < up_end:
                if _stop_event.is_set():
                    return _paused("STOPPED_BY_USER", "Stopped by user while uploading reference images.", page)
                send_ready = _find_visible(
                    page,
                    [s for s in cfg.get("send_selectors", []) if ":not([disabled])" in s] or cfg.get("send_selectors", []),
                    timeout_ms=600,
                )
                uploading_spinner = _is_generating(page, ["mat-progress-bar", "mat-spinner", "[aria-label*='Uploading']", "[data-testid*='upload']"])
                if send_ready is not None and not uploading_spinner and (time.time() - up_start) >= 2.0:
                    break
                if _sleep_interruptible(1.0):
                    return _paused("STOPPED_BY_USER", "Stopped by user while uploading reference images.", page)

        prev_text = _latest_response_text(page, cfg.get("response_selectors", []))
        typed_ok = _type_prompt_safely(page, inp, prompt_text)
        if not typed_ok:
            return _paused(
                "INPUT_FAILED",
                f"Could not verify prompt text inside {spec.display_name}'s input box. Paste manually and click Send.",
                page,
            )

        sent_ok, stopped = _wait_and_click_send(
            page,
            cfg,
            inp,
            prompt_text,
            had_attachments=bool(attached_files),
        )
        if stopped:
            return _paused("STOPPED_BY_USER", "Stopped by user before sending prompt.", page)
        if not sent_ok:
            return _paused(
                "SEND_FAILED",
                f"Prompt pasted into {spec.display_name}, but could not trigger Send automatically. Click Send manually, then Extract Open Tab.",
                page,
            )

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001

        poll = _poll_for_chat_response(
            page,
            cfg,
            account,
            service_key,
            spec,
            prev_text=prev_text,
            wait_sec=effective_wait_sec,
            adaptive=adaptive,
            phase_label="waiting_output",
            message_prefix="Waiting for",
        )
        if poll["outcome"] == "STOPPED":
            latest_s = str(poll.get("latest") or "")
            return _paused(
                "STOPPED_BY_USER",
                f"Stopped by user while waiting for {spec.display_name}. You can Rerun, Extract Open Tab, or paste manually.",
                page,
                {"response_text": latest_s, "started_streaming": bool(latest_s and latest_s != prev_text)} if latest_s else None,
            )
        if poll["outcome"] == "ALERT_ERROR":
            err_kind = str(poll["error_kind"])
            err_txt = str(poll["error_text"])
            burst = list(poll.get("burst") or [])
            return _paused(
                err_kind,
                f"{spec.display_name} reported {err_kind}: '{err_txt[:160]}'. Switching to fallback if enabled.",
                page,
                {
                    "response_text": err_txt,
                    "pre_fallback_screenshots": burst,
                    "started_streaming": False,
                    "adaptive_timeouts": adaptive,
                },
            )

        latest = str(poll.get("latest") or "")
        still_generating = bool(poll.get("still_generating"))
        stripped_latest = latest.strip()
        has_unbalanced_json = "{" in stripped_latest and stripped_latest.count("{") > stripped_latest.count("}")
        if not latest or latest == prev_text or (still_generating and has_unbalanced_json):
            burst_shots = _capture_pre_fallback_burst(page, account.account_key, service_key, count=2)
            shot = burst_shots[-1] if burst_shots else browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
            has_started = bool(still_generating or (latest and latest != prev_text))
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason="EXTRACTION_TIMEOUT",
                message=(
                    f"{spec.display_name} took too long or the output couldn't be read automatically"
                    + (" (already started answering — NOT auto-switching away!)." if has_started else ".")
                    + " Stop/rerun the browser tab, click Extract Open Tab (0 Tokens), or paste manually."
                ),
                external_url=page.url,
                screenshot_path=shot,
                data={
                    "account_key": account.account_key,
                    "manual_prompt": prompt_text,
                    "response_text": latest if (latest and latest != prev_text) else "",
                    "started_streaming": has_started,
                    "pre_fallback_screenshots": burst_shots,
                    "adaptive_timeouts": adaptive,
                },
            )

        # Unified inbound contract check + strictly max-1 same-tab repair
        # Edge-case guard: NEVER trigger repair on rate-limit/quota errors or while still streaming.
        repair_attempted = False
        contract_val: dict[str, Any] | None = None
        if expected_stage_contract:
            contract_val = validate_inbound_json_contract(latest, expected_stage_contract)
            can_repair_once = (
                not contract_val["ok"]
                and not still_generating
                and not _detect_limit_or_error(latest)
                and not _stop_event.is_set()
            )
            if can_repair_once:
                repair_prompt = build_in_chat_json_repair_prompt(expected_stage_contract, contract_val)
                repair_inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=2000)
                if repair_inp is not None and _type_prompt_safely(page, repair_inp, repair_prompt):
                    repair_prev = latest
                    sent_rep, stopped_rep = _wait_and_click_send(
                        page,
                        cfg,
                        repair_inp,
                        repair_prompt,
                        had_attachments=False,
                    )
                    if stopped_rep:
                        return _paused(
                            "STOPPED_BY_USER",
                            "Stopped by user before JSON repair prompt was sent.",
                            page,
                            {"response_text": latest, "raw_text": latest, "json_repair_attempted": True},
                        )
                    if sent_rep:
                        repair_attempted = True
                        rep_poll = _poll_for_chat_response(
                            page,
                            cfg,
                            account,
                            service_key,
                            spec,
                            prev_text=repair_prev,
                            wait_sec=min(effective_wait_sec, 120),
                            adaptive=adaptive,
                            phase_label="repairing_json",
                            message_prefix="Repairing JSON in",
                        )
                        if rep_poll["outcome"] == "ALERT_ERROR":
                            err_kind = str(rep_poll["error_kind"])
                            err_txt = str(rep_poll["error_text"])
                            return _paused(
                                err_kind,
                                f"{spec.display_name} reported {err_kind} during JSON repair: '{err_txt[:160]}'.",
                                page,
                                {
                                    "response_text": latest,
                                    "raw_text": latest,
                                    "json_repair_attempted": True,
                                    "pre_fallback_screenshots": list(rep_poll.get("burst") or []),
                                    "started_streaming": False,
                                },
                            )
                        if rep_poll["outcome"] == "DONE":
                            rep_latest = str(rep_poll.get("latest") or "").strip()
                            if rep_latest and rep_latest != repair_prev:
                                latest = rep_latest
                                contract_val = validate_inbound_json_contract(latest, expected_stage_contract)
                            elif rep_poll.get("still_generating"):
                                return _paused(
                                    "INCOMPLETE_JSON",
                                    f"{spec.display_name} is still streaming the JSON repair reply. Wait, then click Extract Open Tab.",
                                    page,
                                    {
                                        "response_text": rep_latest or latest,
                                        "raw_text": rep_latest or latest,
                                        "started_streaming": True,
                                        "json_repair_attempted": True,
                                        "error_code": contract_val.get("error_code"),
                                        "missing_keys": list(contract_val.get("missing_keys") or []),
                                    },
                                )

            if not contract_val["ok"]:
                pause_reason = (
                    "SCHEMA_MISMATCH"
                    if contract_val.get("error_code") == "MISSING_KEYS"
                    else "INCOMPLETE_JSON"
                )
                miss = list(contract_val.get("missing_keys") or [])
                return _paused(
                    pause_reason,
                    (
                        f"{spec.display_name} did not return valid contract JSON for '{expected_stage_contract}'"
                        + (" after 1 same-tab repair attempt" if repair_attempted else "")
                        + f": {contract_val.get('detail', pause_reason)}"
                    ),
                    page,
                    {
                        "response_text": latest,
                        "raw_text": latest,
                        "error_code": contract_val.get("error_code"),
                        "missing_keys": miss,
                        "json_repair_attempted": repair_attempted,
                        "contract_validation": contract_val,
                        "adaptive_timeouts": adaptive,
                    },
                )

        shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
        ok_data: dict[str, Any] = {
            "account_key": account.account_key,
            "response_text": latest,
            "attached_files": attached_files,
            "adaptive_timeouts": adaptive,
        }
        if expected_stage_contract:
            ok_data["json_repair_attempted"] = repair_attempted
            ok_data["contract_validation"] = contract_val
        return AdapterResult(
            status="SUCCEEDED",
            message=(
                f"Extracted response from {spec.display_name} ({account.display_name})"
                + (" after 1 same-tab JSON repair." if repair_attempted else ".")
            ),
            external_url=page.url,
            screenshot_path=shot,
            data=ok_data,
        )

    try:
        return browser_runtime._run(_execute, timeout=effective_wait_sec + adaptive["upload_wait_sec"] + 165.0)  # noqa: SLF001
    finally:
        _set_run_state(running=False, phase="idle", message="", stop_requested=False)


def run_same_tab_followup_prompt(
    *,
    service_key: str,
    adapter_dir: Path,
    prompt_text: str,
    account_key: str | None = None,
    max_wait_sec: int = 90,
) -> AdapterResult:
    """Send a tiny follow-up patch prompt inside the ALREADY-OPEN chat tab (never opens new chat).

    Safety rules:
    - Reuses the existing tab for `service_key` so Claude/ChatGPT/Gemini keeps context.
    - NEVER sends if the tab is currently streaming, rate-limited, or not signed in.
    """
    spec = SERVICES[service_key]
    cfg = _load_selectors(adapter_dir)
    base_url = cfg.get("url", spec.url)
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)
    _reset_stop_for_new_run(service_key, account.account_key)

    def _paused(reason: str, msg: str, page: Any | None = None, extra: dict[str, Any] | None = None) -> AdapterResult:
        shot = None
        url = base_url
        if page is not None:
            try:
                url = page.url or base_url
                shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
        data: dict[str, Any] = {"account_key": account.account_key, "manual_prompt": prompt_text}
        if extra:
            data.update(extra)
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason=reason,
            message=msg,
            external_url=url,
            screenshot_path=shot,
            data=data,
        )

    def _execute() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._find_or_open_page(base_url, service_key)  # noqa: SLF001
        page.bring_to_front()
        if _is_generating(page, cfg.get("generating_selectors", [])):
            return _paused(
                "STILL_STREAMING",
                f"{spec.display_name} is still generating — not sending semantic patch prompt.",
                page,
                {"started_streaming": True},
            )
        prev_text = _latest_response_text(page, cfg.get("response_selectors", []))
        err_kind = _detect_limit_or_error(prev_text) if prev_text else None
        if err_kind:
            return _paused(err_kind, f"{spec.display_name} shows {err_kind}; skipping semantic patch.", page)

        inp = _find_visible(page, cfg.get("input_selectors", []), timeout_ms=2500)
        if inp is None:
            return _paused("UI_CHANGED", f"Could not find prompt box in open {spec.display_name} tab.", page)
        if not _type_prompt_safely(page, inp, prompt_text):
            return _paused("INPUT_FAILED", f"Could not paste semantic patch prompt into {spec.display_name}.", page)
        sent_ok, stopped = _wait_and_click_send(page, cfg, inp, prompt_text, had_attachments=False)
        if stopped:
            return _paused("STOPPED_BY_USER", "Stopped by user before sending semantic patch.", page)
        if not sent_ok:
            return _paused("SEND_FAILED", f"Could not click Send for semantic patch in {spec.display_name}.", page)

        browser_runtime._record_account_activity(account.account_key)  # noqa: SLF001
        poll = _poll_for_chat_response(
            page,
            cfg,
            account,
            service_key,
            spec,
            prev_text=prev_text,
            wait_sec=int(max_wait_sec),
            adaptive={"image_count": 0, "upload_wait_sec": 0, "response_wait_sec": int(max_wait_sec)},
            phase_label="patching_json",
            message_prefix="Patching fields in",
        )
        if poll["outcome"] == "STOPPED":
            return _paused("STOPPED_BY_USER", "Stopped by user while waiting for semantic patch.", page)
        if poll["outcome"] == "ALERT_ERROR":
            return _paused(str(poll["error_kind"]), f"{spec.display_name} reported {poll['error_kind']} during patch.", page)

        latest = str(poll.get("latest") or "").strip()
        if not latest or latest == prev_text:
            return _paused(
                "EXTRACTION_TIMEOUT",
                f"Did not receive a new patch reply from {spec.display_name}.",
                page,
                {"started_streaming": bool(poll.get("still_generating"))},
            )
        shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
        return AdapterResult(
            status="SUCCEEDED",
            message=f"Received targeted semantic patch from {spec.display_name}.",
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, "response_text": latest},
        )

    try:
        return browser_runtime._run(_execute, timeout=max_wait_sec + 45.0)  # noqa: SLF001
    finally:
        _set_run_state(running=False, phase="idle", message="", stop_requested=False)
