"""Browser-first YouTube Shorts Benchmark Search adapter (read-only public YouTube DOM).

Never fabricates view counts or upload dates: if exact view count or publish window is
not visible in DOM, marks the field explicitly as "unverified".
"""
from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote_plus

from app.adapters.base import AdapterResult
from app.browser.runtime import browser_runtime


def normalize_teardown_card(raw: dict[str, Any], *, default_pillar: str = "") -> dict[str, Any]:
    """Normalize a competitor teardown dict while enforcing explicit 'unverified' honesty rule."""
    views_raw = str(raw.get("views") or "").strip()
    pub_raw = str(raw.get("publish_window") or "").strip()
    url_raw = str(raw.get("url") or "").strip()
    return {
        "niche_pillar": str(raw.get("niche_pillar") or default_pillar).strip(),
        "url": url_raw,
        "channel_name": str(raw.get("channel_name") or "").strip() or "unverified",
        "views": views_raw if views_raw else "unverified",
        "publish_window": pub_raw if pub_raw else "unverified",
        "title": str(raw.get("title") or "").strip() or "Untitled Short",
        "description": str(raw.get("description") or "").strip(),
        "hook_first_2_sec": str(raw.get("hook_first_2_sec") or "").strip(),
        "video_style": str(raw.get("video_style") or "").strip(),
        "cut_cadence": str(raw.get("cut_cadence") or raw.get("cut_cadence_and_editing_proficiency") or "").strip(),
        "music_energy_pattern": str(raw.get("music_energy_pattern") or "").strip(),
    }


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    raw = (raw_text or "").strip()
    if not raw:
        raise ValueError("Empty AI response text; expected JSON object.")
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    candidate = fence.group(1) if fence else raw
    if not candidate.startswith("{") and "{" in candidate and "}" in candidate:
        candidate = candidate[candidate.find("{") : candidate.rfind("}") + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object at root.")
    return parsed


def search_youtube_shorts_benchmarks(
    pillars: list[str],
    *,
    max_per_pillar: int = 4,
    account_key: str | None = None,
) -> AdapterResult:
    """Open public YouTube search results per niche pillar and extract visible Shorts candidates."""
    clean_pillars = [str(p).strip() for p in pillars if str(p).strip()]
    if not clean_pillars:
        raise ValueError("Provide at least one niche pillar to search.")

    account = browser_runtime.resolve_account(account_key=account_key)

    def _search() -> AdapterResult:
        browser_runtime._ensure_browser_thread(account)  # noqa: SLF001
        page = browser_runtime._context.new_page()  # noqa: SLF001
        items: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        try:
            for pillar in clean_pillars[:5]:
                q = quote_plus(f"{pillar} shorts")
                search_url = f"https://www.youtube.com/results?search_query={q}&sp=EgIYAQ%253D%253D"
                page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
                time.sleep(2.2)

                body_head = (page.inner_text("body", timeout=3000) or "")[:1800].lower()
                for hint in ("verify you are human", "captcha", "unusual traffic"):
                    if hint in body_head:
                        shot = browser_runtime._save_screenshot(page, account.account_key, "yt_research")  # noqa: SLF001
                        return AdapterResult(
                            status="PAUSED_FOR_HUMAN",
                            pause_reason="CHALLENGE_DETECTED",
                            message=f"YouTube requested verification ('{hint}'). Complete it manually in Chromium.",
                            external_url=page.url,
                            screenshot_path=shot,
                            data={"items": items},
                        )

                extracted = page.evaluate(
                    """(limit) => {
                        const out = [];
                        const anchors = Array.from(document.querySelectorAll("a[href*='/shorts/']"));
                        for (const a of anchors) {
                            const href = a.getAttribute('href') || '';
                            if (!href.includes('/shorts/')) continue;
                            const cleanHref = href.split('?')[0];
                            const url = cleanHref.startsWith('http') ? cleanHref : ('https://www.youtube.com' + cleanHref);
                            const card = a.closest('ytd-reel-item-renderer, ytm-shorts-lockup-view-model, ytd-video-renderer, ytd-rich-item-renderer') || a.parentElement;
                            const txt = (card ? card.innerText : a.innerText || '').trim();
                            const lines = txt.split(/\\n+/).map(s => s.trim()).filter(Boolean);
                            const title = (a.getAttribute('title') || a.getAttribute('aria-label') || lines[0] || '').trim();
                            let views = '';
                            let pub = '';
                            let ch = '';
                            for (const ln of lines) {
                                if (!views && /views?/i.test(ln)) views = ln;
                                else if (!pub && /(ago|202\\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)/i.test(ln)) pub = ln;
                                else if (!ch && ln !== title && ln.length > 1 && ln.length < 60 && !/^\\d+:\\d+$/.test(ln)) ch = ln;
                            }
                            out.push({ url, title, channel_name: ch, views, publish_window: pub, raw_excerpt: txt.slice(0, 320) });
                            if (out.length >= limit) break;
                        }
                        return out;
                    }""",
                    max_per_pillar * 2,
                )

                count_for_pillar = 0
                for raw in (extracted or []):
                    url = str(raw.get("url") or "").strip()
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    card = normalize_teardown_card(
                        {
                            "niche_pillar": pillar,
                            "url": url,
                            "title": raw.get("title") or "Shorts Result",
                            "channel_name": raw.get("channel_name") or "unverified",
                            "views": raw.get("views") or "unverified",
                            "publish_window": raw.get("publish_window") or "unverified",
                            "description": raw.get("raw_excerpt") or "",
                        },
                        default_pillar=pillar,
                    )
                    items.append(card)
                    count_for_pillar += 1
                    if count_for_pillar >= max_per_pillar:
                        break

            return AdapterResult(
                status="SUCCEEDED",
                message=f"Found {len(items)} public YouTube Shorts candidates across {len(clean_pillars)} pillar(s).",
                external_url=page.url,
                data={"items": items, "pillars": clean_pillars},
            )
        finally:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass

    return browser_runtime._run(_search, timeout=90.0)  # noqa: SLF001
