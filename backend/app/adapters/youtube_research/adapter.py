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


def normalize_research_mode(raw: str | None) -> str:
    mode = str(raw or "").strip().lower()
    if mode in ("competitor_teardown", "teardown", "competitor"):
        return "competitor_teardown"
    return "topic_discovery"


def normalize_adaptable_takeaways(raw: Any, *, id_prefix: str = "tk") -> list[dict[str, Any]]:
    """Normalize adaptable_takeaways[] ensuring each item has id, text, tag, rationale."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw, start=1):
        if isinstance(entry, str):
            txt = entry.strip()
            if not txt:
                continue
            out.append(
                {
                    "id": f"{id_prefix}_{idx}",
                    "text": txt,
                    "tag": "adapt_recommended",
                    "rationale": "",
                    "selected_by_default": False,
                }
            )
            continue
        if not isinstance(entry, dict):
            continue
        txt = str(
            entry.get("text")
            or entry.get("rule")
            or entry.get("takeaway")
            or entry.get("how_to_adapt_for_channel")
            or entry.get("pattern_name")
            or ""
        ).strip()
        if entry.get("pattern_name") and entry.get("how_to_adapt_for_channel"):
            txt = f"{entry['pattern_name']}: {entry['how_to_adapt_for_channel']}"
            if entry.get("editing_and_audio_rule"):
                txt = f"{txt} [{entry['editing_and_audio_rule']}]"
        if not txt:
            continue
        raw_tag = str(entry.get("tag") or entry.get("recommendation") or "adapt_recommended").strip().lower()
        tag = "skip_for_brand" if raw_tag in ("skip_for_brand", "skip", "avoid", "reject") else "adapt_recommended"
        tid = str(entry.get("id") or f"{id_prefix}_{idx}").strip()
        out.append(
            {
                "id": tid,
                "text": txt,
                "tag": tag,
                "rationale": str(entry.get("rationale") or entry.get("evidence_from_teardown") or entry.get("why") or "").strip(),
                "selected_by_default": False,
            }
        )
    return out


def _safe_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        num = int(round(float(str(val).replace("s", "").strip())))
        return num if num >= 0 else None
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(str(val).replace("s", "").strip())
        return round(num, 2) if num >= 0 else None
    except (TypeError, ValueError):
        return None


def normalize_teardown_card(raw: dict[str, Any], *, default_pillar: str = "") -> dict[str, Any]:
    """Normalize a competitor teardown dict while enforcing explicit 'unverified' honesty rule."""
    views_raw = str(raw.get("views") or "").strip()
    pub_raw = str(raw.get("publish_window") or "").strip()
    url_raw = str(raw.get("url") or "").strip()
    hook_vis = str(raw.get("hook_0_2s_visual") or "").strip()
    hook_spk = str(raw.get("hook_0_2s_spoken") or "").strip()
    hook_legacy = str(raw.get("hook_first_2_sec") or "").strip()
    if not hook_legacy and (hook_vis or hook_spk):
        hook_legacy = " | ".join(p for p in [f"Visual: {hook_vis}" if hook_vis else "", f"Spoken: {hook_spk}" if hook_spk else ""] if p)
    cadence_raw = str(raw.get("cut_cadence") or raw.get("cut_cadence_and_editing_proficiency") or "").strip()
    avg_cut = _safe_float(raw.get("avg_cut_sec"))
    if not cadence_raw and avg_cut is not None:
        cadence_raw = f"~{avg_cut}s/cut"
    music_raw = str(raw.get("music_energy_pattern") or "").strip()
    audio_arc = str(raw.get("audio_music_arc") or "").strip()
    if not music_raw and audio_arc:
        music_raw = audio_arc[:220]
    mode = normalize_research_mode(raw.get("research_mode"))
    return {
        "research_mode": mode,
        "niche_pillar": str(raw.get("niche_pillar") or default_pillar).strip(),
        "url": url_raw,
        "channel_name": str(raw.get("channel_name") or "").strip() or "unverified",
        "views": views_raw if views_raw else "unverified",
        "publish_window": pub_raw if pub_raw else "unverified",
        "title": str(raw.get("title") or "").strip() or "Untitled Short",
        "description": str(raw.get("description") or "").strip(),
        "hook_first_2_sec": hook_legacy,
        "video_style": str(raw.get("video_style") or raw.get("account_style") or "").strip(),
        "cut_cadence": cadence_raw,
        "music_energy_pattern": music_raw,
        "account_style": str(raw.get("account_style") or raw.get("video_style") or "").strip()[:160],
        "video_length_sec": _safe_int(raw.get("video_length_sec")),
        "avg_cut_sec": avg_cut,
        "hook_0_2s_visual": hook_vis,
        "hook_0_2s_spoken": hook_spk,
        "coaching_cues_style": str(raw.get("coaching_cues_style") or "").strip(),
        "visual_overlays_used": str(raw.get("visual_overlays_used") or "").strip(),
        "audio_music_arc": audio_arc or music_raw,
        "adaptable_takeaways": normalize_adaptable_takeaways(raw.get("adaptable_takeaways"), id_prefix="td"),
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
