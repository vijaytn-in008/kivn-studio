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
    t = (text or "").strip()
    if not t:
        return True
    if '"objective": "..."' in t and '"hook": "..."' in t:
        return True
    if '"concepts"' in t and '"recommended_title": "..."' in t:
        return True
    if t.startswith("You are the ") or t.startswith("Role: Research Agent") or t.startswith("You said:\n"):
        return True
    if "### STRICT RULES" in t and '"body_markdown": "Readable full script' in t:
        return True
    return False


def _clean_extracted_text(text: str) -> str:
    t = (text or "").strip()
    for prefix in ("ChatGPT said:\n", "ChatGPT said:", "Gemini said:\n"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    return t


def _extract_last_non_placeholder_json(blob: str) -> str:
    """Scan page text for balanced top-level JSON objects, skipping prompt schema templates."""
    if not blob or "{" not in blob:
        return ""
    candidates: list[str] = []
    n = len(blob)
    i = 0
    while i < n:
        if blob[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        j = i
        while j < n:
            ch = blob[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = blob[i : j + 1].strip()
                        if len(cand) >= 40 and not _looks_like_placeholder_template(cand):
                            try:
                                parsed = json.loads(cand)
                                if isinstance(parsed, dict) and parsed:
                                    candidates.append(cand)
                            except json.JSONDecodeError:
                                pass
                        i = j
                        break
            j += 1
        i += 1
    return candidates[-1] if candidates else ""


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

    for sel in selectors:
        try:
            locs = page.locator(sel)
            count = locs.count()
            for idx in range(count - 1, -1, -1):
                raw = (locs.nth(idx).inner_text(timeout=3000) or "").strip()
                text = _clean_extracted_text(raw)
                if len(text) > 15 and not _looks_like_placeholder_template(text):
                    return text
        except Exception:  # noqa: BLE001
            continue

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


def _attach_reference_images(page: Any, cfg: dict[str, Any], reference_image_paths: list[str] | None) -> list[str]:
    """Attach approved local reference images (e.g. @Calkith_Sketch layouts) via input[type='file']."""
    if not reference_image_paths:
        return []
    existing = [str(Path(p)) for p in reference_image_paths if p and Path(p).exists()]
    if not existing:
        return []
    sels = cfg.get("file_input_selectors") or ["input[type='file']"]
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.set_input_files(existing)
                time.sleep(1.0)
                return existing
        except Exception:  # noqa: BLE001
            continue
    return []


def run_web_chat_prompt(
    *,
    service_key: str,
    adapter_dir: Path,
    prompt_text: str,
    account_key: str | None = None,
    max_wait_sec: int = 180,
    new_chat: bool = True,
    reference_image_paths: list[str] | None = None,
) -> AdapterResult:
    """Submit a prompt to ChatGPT/Gemini/Claude inside the routed persistent Chromium profile.

    Includes patient load/retry, waiting for enabled Send button after attaching images,
    interruptible Stop support, and streaming-completion detection.
    """
    spec = SERVICES[service_key]
    cfg = _load_selectors(adapter_dir)
    base_url = cfg.get("url", spec.url)
    account = browser_runtime.resolve_account(account_key=account_key, service_key=service_key)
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

        _set_run_state(phase="attaching", message="Attaching reference images & pasting prompt...")
        attached_files = _attach_reference_images(page, cfg, reference_image_paths)
        if _stop_event.is_set():
            return _paused("STOPPED_BY_USER", "Stopped by user after attaching references.", page)
        if attached_files and _sleep_interruptible(1.8):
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

        deadline = time.time() + max_wait_sec
        grace_used = False
        latest = ""
        stable_hits = 0
        _set_run_state(phase="waiting_output", message=f"Waiting for {spec.display_name} response...")
        if _sleep_interruptible(2.5):
            return _paused("STOPPED_BY_USER", "Stopped by user while waiting for output. Click Extract Open Tab if it finished.", page)

        while True:
            if _stop_event.is_set():
                return _paused(
                    "STOPPED_BY_USER",
                    f"Stopped by user while waiting for {spec.display_name}. You can Rerun, Extract Open Tab, or paste manually.",
                    page,
                    {"response_text": latest} if latest else None,
                )
            now = time.time()
            generating = _is_generating(page, cfg.get("generating_selectors", []))
            if now >= deadline:
                if generating and not grace_used:
                    grace_used = True
                    deadline = now + 35.0
                    _set_run_state(phase="waiting_output", message=f"{spec.display_name} is still generating — waiting slightly longer...")
                else:
                    break

            current = _latest_response_text(page, cfg.get("response_selectors", []))
            if current and current != prev_text:
                lower_cur = current.lower()
                if any(hint in lower_cur for hint in SITE_ERROR_HINTS) and not generating:
                    return _paused(
                        "SITE_ERROR",
                        f"{spec.display_name} returned an error message: '{current[:160]}'. Retry in browser or switch service.",
                        page,
                        {"response_text": current},
                    )
                stripped = current.strip()
                looks_incomplete_json = stripped.startswith("{") and not stripped.endswith("}")
                needed_stable = 4 if looks_incomplete_json else 2
                if current == latest and not generating:
                    stable_hits += 1
                    if stable_hits >= needed_stable:
                        break
                else:
                    latest = current
                    stable_hits = 0
                    _set_run_state(phase="receiving", message=f"Receiving response from {spec.display_name} ({len(current)} chars)...")
            if _sleep_interruptible(1.2):
                return _paused(
                    "STOPPED_BY_USER",
                    f"Stopped by user while waiting for {spec.display_name}. Click Extract Open Tab if it finished.",
                    page,
                    {"response_text": latest} if latest else None,
                )

        # Final extraction pass: click Gemini's Code tab if a Tree|Code widget rendered
        if latest and service_key == "gemini":
            code_text = _latest_response_text(page, cfg.get("response_selectors", []), switch_to_code_tab=True)
            if code_text and ("{" in code_text or len(code_text) >= len(latest)):
                latest = code_text

        shot = browser_runtime._save_screenshot(page, account.account_key, service_key)  # noqa: SLF001
        if not latest or latest == prev_text:
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason="EXTRACTION_TIMEOUT",
                message=(
                    f"{spec.display_name} took too long or the output couldn't be read automatically. "
                    "Stop/rerun the browser tab, click Extract Open Tab (0 Tokens), or paste manually."
                ),
                external_url=page.url,
                screenshot_path=shot,
                data={"account_key": account.account_key, "manual_prompt": prompt_text},
            )

        return AdapterResult(
            status="SUCCEEDED",
            message=f"Extracted response from {spec.display_name} ({account.display_name}).",
            external_url=page.url,
            screenshot_path=shot,
            data={"account_key": account.account_key, "response_text": latest, "attached_files": attached_files},
        )

    try:
        return browser_runtime._run(_execute, timeout=max_wait_sec + 115.0)  # noqa: SLF001
    finally:
        _set_run_state(running=False, phase="idle", message="", stop_requested=False)
