"""Isolated browser-first Research adapter for permitted public URLs.

Captures page title, visible text excerpt, exact URL, and UTC timestamp.
Never invents statistics or bypasses logins/CAPTCHAs/paywalls.
"""
from __future__ import annotations

import time
from urllib.parse import urlparse

from app.adapters.base import AdapterResult
from app.browser.runtime import browser_runtime


def fetch_permitted_url(url: str, account_key: str | None = None) -> AdapterResult:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Only valid http:// or https:// URLs are permitted.")

    account = browser_runtime.resolve_account(account_key=account_key)

    def _fetch() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._context.new_page()  # noqa: SLF001
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
            time.sleep(1.5)
            title = (page.title() or "").strip()
            body = (page.inner_text("body", timeout=5000) or "").strip()
            excerpt = body[:6000]
            lower = (title + " " + excerpt[:1500]).lower()
            for hint in ("verify you are human", "captcha", "access denied", "unusual traffic"):
                if hint in lower:
                    shot = browser_runtime._save_screenshot(page, account.account_key, "research")  # noqa: SLF001
                    return AdapterResult(
                        status="PAUSED_FOR_HUMAN",
                        pause_reason="CHALLENGE_DETECTED",
                        message=f"Detected '{hint}' on {url}. Review manually — Kivn Studio never bypasses checks.",
                        external_url=page.url,
                        screenshot_path=shot,
                    )
            return AdapterResult(
                status="SUCCEEDED",
                message=f"Captured research excerpt from {page.url}.",
                external_url=page.url,
                data={"title": title, "excerpt": excerpt, "source_url": page.url},
            )
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass

    return browser_runtime._run(_fetch, timeout=45.0)  # noqa: SLF001
