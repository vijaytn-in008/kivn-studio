"""Viral Shorts Benchmark Research Pipeline API (Browser-First, Per-Channel)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.adapters.chatgpt import adapter as chatgpt_adapter
from app.adapters.claude import adapter as claude_adapter
from app.adapters.gemini import adapter as gemini_adapter
from app.adapters.youtube_research.adapter import (
    extract_json_payload,
    normalize_adaptable_takeaways,
    normalize_research_mode,
    normalize_teardown_card,
    search_youtube_shorts_benchmarks,
)
from app.brain_service import (
    DEFAULT_PRODUCTION_BUDGET,
    check_idea_repetition,
    get_assets_readiness,
    get_or_seed_channel_brain,
    normalize_ai_routing,
    normalize_audio_profile,
    normalize_editing_profile,
    normalize_researched_pattern_rules,
    sync_researched_patterns_bible,
)
from app.browser.runtime import AccountAccessDenied
from app.db import get_db
from app.models import (
    AgentLog,
    Channel,
    ChannelMemoryEvent,
    CompetitorTeardown,
    Project,
    ViralSynthesisReport,
)
from app.packet_service import (
    get_or_build_packet_record,
    sync_packet_to_project_tables,
    validate_packet_payload,
)

router = APIRouter(prefix="/api/brain", tags=["viral-research"])

CALKITH_DEFAULT_PILLARS = [
    "no-equipment calisthenics",
    "beginner home fitness",
    "mobility drills",
    "flexibility exercises",
]


def _default_pillars_for_channel(channel: Channel | None, bible: dict[str, Any]) -> list[str]:
    if channel and "calkith" in (channel.name or "").lower():
        return list(CALKITH_DEFAULT_PILLARS)
    raw = bible.get("content_pillars") or []
    pillars = [str(p).strip() for p in raw if str(p).strip()]
    if pillars:
        return pillars[:4]
    if channel and channel.niche:
        return [channel.niche]
    return list(CALKITH_DEFAULT_PILLARS[:2])


def _serialize_teardown(row: CompetitorTeardown) -> dict[str, Any]:
    return {
        "id": row.id,
        "channel_id": row.channel_id,
        "research_mode": row.research_mode or "topic_discovery",
        "niche_pillar": row.niche_pillar,
        "url": row.url,
        "channel_name": row.channel_name or "unverified",
        "views": row.views or "unverified",
        "publish_window": row.publish_window or "unverified",
        "title": row.title,
        "description": row.description,
        "hook_first_2_sec": row.hook_first_2_sec,
        "video_style": row.video_style,
        "cut_cadence_and_editing_proficiency": row.cut_cadence_and_editing_proficiency,
        "music_energy_pattern": row.music_energy_pattern,
        "account_style": row.account_style or "",
        "video_length_sec": row.video_length_sec,
        "avg_cut_sec": row.avg_cut_sec,
        "hook_0_2s_visual": row.hook_0_2s_visual or "",
        "hook_0_2s_spoken": row.hook_0_2s_spoken or "",
        "coaching_cues_style": row.coaching_cues_style or "",
        "visual_overlays_used": row.visual_overlays_used or "",
        "audio_music_arc": row.audio_music_arc or "",
        "adaptable_takeaways": normalize_adaptable_takeaways(row.adaptable_takeaways, id_prefix=f"td{row.id}"),
        "verified_stats": bool(row.verified_stats),
        "shortlisted": bool(row.shortlisted),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _collect_report_staged_takeaways(row: ViralSynthesisReport) -> list[dict[str, Any]]:
    stored = row.staged_takeaways or []
    if stored:
        return normalize_adaptable_takeaways(stored, id_prefix=f"r{row.id}")
    derived = normalize_adaptable_takeaways(row.implementable_for_channel or [], id_prefix=f"r{row.id}")
    return derived


def _serialize_report(row: ViralSynthesisReport) -> dict[str, Any]:
    return {
        "id": row.id,
        "channel_id": row.channel_id,
        "research_mode": row.research_mode or "topic_discovery",
        "push_status": row.push_status or "REVIEW_ONLY",
        "service_used": row.service_used,
        "teardown_ids": row.teardown_ids or [],
        "implementable_for_channel": row.implementable_for_channel or [],
        "staged_takeaways": _collect_report_staged_takeaways(row),
        "pushed_rule_ids": row.pushed_rule_ids or [],
        "shortlisted_topics": row.shortlisted_topics or [],
        "gate1_prompt_packets": row.gate1_prompt_packets or [],
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("/channels/{channel_id}/viral-research")
def get_viral_research_state(channel_id: int, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    teardowns = (
        db.query(CompetitorTeardown)
        .filter_by(channel_id=channel_id)
        .order_by(CompetitorTeardown.id.desc())
        .all()
    )
    reports = (
        db.query(ViralSynthesisReport)
        .filter_by(channel_id=channel_id)
        .order_by(ViralSynthesisReport.id.desc())
        .limit(8)
        .all()
    )
    return {
        "channel_id": channel_id,
        "default_pillars": _default_pillars_for_channel(channel, brain.bible or {}),
        "teardowns": [_serialize_teardown(t) for t in teardowns],
        "reports": [_serialize_report(r) for r in reports],
        "readiness": get_assets_readiness(db, channel_id),
    }


class SearchViralIn(BaseModel):
    pillars: list[str] = Field(default_factory=list)
    max_per_pillar: int = 4
    account_key: str | None = None


@router.post("/channels/{channel_id}/viral-research/search")
def search_viral_shorts(channel_id: int, payload: SearchViralIn, db: Session = Depends(get_db)):
    """Search public YouTube Shorts DOM per niche pillar (never fabricating missing stats)."""
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    pillars = [p.strip() for p in payload.pillars if p.strip()] or _default_pillars_for_channel(
        channel, brain.bible or {}
    )
    try:
        res = search_youtube_shorts_benchmarks(
            pillars,
            max_per_pillar=max(1, min(8, int(payload.max_per_pillar or 4))),
            account_key=payload.account_key,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    existing_urls = {
        row.url
        for row in db.query(CompetitorTeardown).filter_by(channel_id=channel_id).all()
        if row.url
    }
    saved: list[dict[str, Any]] = []
    for item in (res.data or {}).get("items") or []:
        card = normalize_teardown_card(item)
        if card["url"] and card["url"] in existing_urls:
            continue
        if card["url"]:
            existing_urls.add(card["url"])
        verified = card["views"] != "unverified" and card["publish_window"] != "unverified"
        row = CompetitorTeardown(
            channel_id=channel_id,
            niche_pillar=card["niche_pillar"],
            url=card["url"],
            channel_name=card["channel_name"],
            views=card["views"],
            publish_window=card["publish_window"],
            title=card["title"][:260],
            description=card["description"],
            hook_first_2_sec=card["hook_first_2_sec"],
            video_style=card["video_style"][:180],
            cut_cadence_and_editing_proficiency=card["cut_cadence"],
            music_energy_pattern=card["music_energy_pattern"][:220],
            verified_stats=verified,
            shortlisted=True,
            raw_metadata=item,
        )
        db.add(row)
        db.flush()
        saved.append(_serialize_teardown(row))

    db.add(
        AgentLog(
            level="INFO",
            adapter="viral_research",
            message=f"Searched YouTube Shorts for channel #{channel_id}: status={res.status}, saved={len(saved)} new teardowns.",
        )
    )
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "screenshot_path": res.screenshot_path,
        "saved_count": len(saved),
        "saved": saved,
    }


class TeardownCardIn(BaseModel):
    research_mode: str = "competitor_teardown"
    niche_pillar: str = ""
    url: str = ""
    channel_name: str = ""
    views: str = ""
    publish_window: str = ""
    title: str = Field(min_length=2, max_length=260)
    description: str = ""
    hook_first_2_sec: str = ""
    video_style: str = ""
    cut_cadence_and_editing_proficiency: str = ""
    music_energy_pattern: str = ""
    account_style: str = ""
    video_length_sec: int | None = None
    avg_cut_sec: float | None = None
    hook_0_2s_visual: str = ""
    hook_0_2s_spoken: str = ""
    coaching_cues_style: str = ""
    visual_overlays_used: str = ""
    audio_music_arc: str = ""
    adaptable_takeaways: list[Any] = Field(default_factory=list)
    shortlisted: bool = True


class SaveTeardownsIn(BaseModel):
    cards: list[TeardownCardIn] = Field(default_factory=list)


@router.post("/channels/{channel_id}/viral-research/teardowns", status_code=201)
def save_manual_teardowns(channel_id: int, payload: SaveTeardownsIn, db: Session = Depends(get_db)):
    get_or_seed_channel_brain(db, channel_id)
    if not payload.cards:
        raise HTTPException(status_code=400, detail="Provide at least one competitor teardown card.")
    saved: list[dict[str, Any]] = []
    for c in payload.cards:
        card = normalize_teardown_card(c.model_dump())
        verified = card["views"] != "unverified" and card["publish_window"] != "unverified"
        row = CompetitorTeardown(
            channel_id=channel_id,
            research_mode=card["research_mode"],
            niche_pillar=card["niche_pillar"],
            url=card["url"],
            channel_name=card["channel_name"],
            views=card["views"],
            publish_window=card["publish_window"],
            title=card["title"][:260],
            description=card["description"],
            hook_first_2_sec=card["hook_first_2_sec"],
            video_style=card["video_style"][:180],
            cut_cadence_and_editing_proficiency=card["cut_cadence"],
            music_energy_pattern=card["music_energy_pattern"][:220],
            account_style=card["account_style"],
            video_length_sec=card["video_length_sec"],
            avg_cut_sec=card["avg_cut_sec"],
            hook_0_2s_visual=card["hook_0_2s_visual"],
            hook_0_2s_spoken=card["hook_0_2s_spoken"],
            coaching_cues_style=card["coaching_cues_style"],
            visual_overlays_used=card["visual_overlays_used"],
            audio_music_arc=card["audio_music_arc"],
            adaptable_takeaways=card["adaptable_takeaways"],
            verified_stats=verified,
            shortlisted=bool(c.shortlisted),
        )
        db.add(row)
        db.flush()
        saved.append(_serialize_teardown(row))
    db.commit()
    return {"saved_count": len(saved), "saved": saved}


@router.delete("/viral-research/teardowns/{teardown_id}")
def delete_teardown(teardown_id: int, db: Session = Depends(get_db)):
    row = db.query(CompetitorTeardown).filter_by(id=teardown_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Competitor teardown not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": teardown_id}


def build_viral_synthesis_prompt(
    db: Session,
    channel_id: int,
    teardowns: list[CompetitorTeardown],
    *,
    research_mode: str = "topic_discovery",
) -> tuple[str, list[str]]:
    channel = db.query(Channel).filter_by(id=channel_id).first()
    brain = get_or_seed_channel_brain(db, channel_id)
    bible = dict(brain.bible or {})
    vkit = dict(brain.visual_kit or {})
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ed_prof = normalize_editing_profile(brain.editing_profile_json, is_calkith=is_calkith)
    aud_prof = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=brain.voice_kit)
    readiness = get_assets_readiness(db, channel_id)
    mode = normalize_research_mode(research_mode)

    past_topics = [
        ev.title
        for ev in db.query(ChannelMemoryEvent)
        .filter_by(channel_id=channel_id, event_type="published_video")
        .order_by(ChannelMemoryEvent.id.desc())
        .limit(15)
        .all()
        if ev.title
    ]
    char0 = (vkit.get("characters") or [{}])[0]
    td_lines = "\n".join(
        f"- [{t.niche_pillar or 'pillar'}] {t.title} | channel={t.channel_name} | views={t.views} | window={t.publish_window} | "
        f"style={t.account_style or t.video_style or 'n/a'} | len={t.video_length_sec or 'n/a'}s | cut={t.avg_cut_sec or 'n/a'}s | "
        f"hook_vis={t.hook_0_2s_visual or t.hook_first_2_sec or 'n/a'} | hook_spk={t.hook_0_2s_spoken or 'n/a'} | "
        f"cues={t.coaching_cues_style or 'n/a'} | overlays={t.visual_overlays_used or 'n/a'} | "
        f"audio={t.audio_music_arc or t.music_energy_pattern or 'n/a'}"
        for t in teardowns[:10]
    )

    ref_paths = [
        str(a["abs_path"])
        for a in (readiness.get("approved_visual_assets") or [])
        if a.get("abs_path") and Path(str(a["abs_path"])).exists()
    ][:5]

    if mode == "competitor_teardown":
        prompt = f"""Perform a **Competitor Teardown** targeting AI-driven, animated, or faceless competitor accounts in **{channel.name if channel else 'Channel'}**'s niche.
NEVER overwrite brand rules or invent stats (mark unseen counts/dates `unverified`). Output stays REVIEW_ONLY until the human selectively adopts items.

### Active Channel Brand Baseline
- **Audience & Promise:** {bible.get('audience', '')} | {bible.get('promise', '')}
- **Tone & Delivery:** {bible.get('tone', '')} | {bible.get('delivery_style', '')} | Voice={aud_prof.get('voice_id')} ({aud_prof.get('accent_cadence_note')})
- **Editing Baseline:** fit={ed_prof.get('default_fit_mode')}, grade={ed_prof.get('color_grade_preset')}, cut={ed_prof.get('cut_transition_style')}
- **Character Lock:** {char0.get('identity_lock', '')}
- **ALREADY COVERED / PUBLISHED — DO NOT REPEAT:** {', '.join(past_topics) or 'None recorded yet'}

### Seed Outlier Videos (Analyze AI/animated/faceless execution)
{td_lines or '(Identify top real AI-driven / animated / faceless outlier videos in this niche; mark unverified stats honestly)'}

### Required Strict JSON Output
Return ONLY valid JSON:
```json
{{
  "teardowns": [
    {{
      "title": "...",
      "channel_name": "...",
      "url": "...",
      "views": "unverified",
      "publish_window": "unverified",
      "account_style": "e.g., AI faceless 2D anatomy animation / stick-figure explainer",
      "video_length_sec": 34,
      "avg_cut_sec": 2.1,
      "hook_0_2s_visual": "Exact opening visual action",
      "hook_0_2s_spoken": "Exact first 2 seconds spoken line",
      "coaching_cues_style": "How cues/corrections are phrased and timed",
      "visual_overlays_used": "Arrows, dashed posture lines, split screen, pills, etc.",
      "audio_music_arc": "e.g., swell on hook -> duck under cues -> mute drop before fix",
      "adaptable_takeaways": [
        {{
          "text": "Concrete rule or pattern",
          "tag": "adapt_recommended",
          "rationale": "Why this fits or clashes with our brand"
        }}
      ]
    }}
  ],
  "implementable_for_channel": [
    {{
      "pattern_name": "...",
      "evidence_from_teardown": "...",
      "how_to_adapt_for_channel": "...",
      "editing_and_audio_rule": "...",
      "tag": "adapt_recommended"
    }}
  ],
  "shortlisted_topics": [
    {{
      "title": "...",
      "hook": "...",
      "teaching_point": "...",
      "why_it_fits": "..."
    }}
  ],
  "gate1_prompt_packets": []
}}
```
Tag EVERY takeaway either `"adapt_recommended"` or `"skip_for_brand"`.
"""
        return prompt, ref_paths

    prompt = f"""Analyze these shortlisted viral YouTube Shorts teardowns against **{channel.name if channel else 'Channel'}**'s Channel Brain, Visual Kit, Editing Profile & Audio Profile.

### Channel Standards & Approved Constraints
- **Audience & Promise:** {bible.get('audience', '')} | {bible.get('promise', '')}
- **Tone & Delivery:** {bible.get('tone', '')} | {bible.get('delivery_style', '')} | Voice={aud_prof.get('voice_id')} ({aud_prof.get('accent_cadence_note')})
- **Editing Style Baseline:** fit={ed_prof.get('default_fit_mode')}, grade={ed_prof.get('color_grade_preset')}, cut={ed_prof.get('cut_transition_style')}
- **Character Lock:** {char0.get('identity_lock', '')}
- **ALREADY COVERED / PUBLISHED — DO NOT SUGGEST, REPEAT, OR REWORD:** {', '.join(past_topics) or 'None recorded yet'}

### Shortlisted Viral Shorts Teardowns (NEVER invent stats marked 'unverified')
{td_lines or '(No teardowns added yet)'}

### Required Strict JSON Output
Return ONLY valid JSON:
```json
{{
  "implementable_for_channel": [
    {{
      "pattern_name": "...",
      "evidence_from_teardown": "...",
      "how_to_adapt_for_channel": "...",
      "editing_and_audio_rule": "e.g., SWELL music for 1.8s on scene 1, cut every 2.2s, ELEVATE 1.04x hook",
      "tag": "adapt_recommended"
    }}
  ],
  "shortlisted_topics": [
    {{
      "title": "...",
      "hook": "...",
      "teaching_point": "...",
      "why_it_fits": "..."
    }}
  ],
  "gate1_prompt_packets": [
    {{
      "concept": {{"title": "...", "hook": "...", "angle": "...", "teaching_point": "..."}},
      "script": {{"objective": "...", "opening_hook": "...", "full_narration": "...", "closing_cta": "...", "loop_or_pinned_comment": "..."}},
      "scenes": []
    }}
  ]
}}
```
"""
    return prompt, ref_paths


class SynthesizeViralIn(BaseModel):
    research_mode: str = "topic_discovery"  # topic_discovery | competitor_teardown
    teardown_ids: list[int] = Field(default_factory=list)
    service_key: str | None = None
    account_key: str | None = None
    attach_approved_refs: bool = True
    raw_json_override: str | None = None


@router.post("/channels/{channel_id}/viral-research/synthesize")
def synthesize_viral_research(channel_id: int, payload: SynthesizeViralIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    routing = normalize_ai_routing(brain.ai_routing)
    res_route = routing.get("research", {"primary": "gemini", "primary_account": ""})
    service_key = (payload.service_key or res_route.get("primary") or "gemini").strip().lower()
    acct = (
        payload.account_key.strip()
        if payload.account_key and payload.account_key.strip()
        else (str(res_route.get("primary_account") or "").strip() or None)
    )
    mode = normalize_research_mode(payload.research_mode)

    q = db.query(CompetitorTeardown).filter_by(channel_id=channel_id)
    if payload.teardown_ids:
        teardowns = q.filter(CompetitorTeardown.id.in_(payload.teardown_ids)).all()
    else:
        teardowns = q.order_by(CompetitorTeardown.id.desc()).limit(10).all()

    prompt, ref_paths = build_viral_synthesis_prompt(db, channel_id, teardowns, research_mode=mode)
    raw_text = (payload.raw_json_override or "").strip()

    if not raw_text:
        adapters = {
            "gemini": gemini_adapter.run_prompt,
            "claude": claude_adapter.run_prompt,
            "chatgpt": chatgpt_adapter.run_prompt,
        }
        if service_key not in adapters:
            raise HTTPException(status_code=400, detail="service_key must be gemini, claude, or chatgpt.")
        try:
            res = adapters[service_key](
                prompt,
                account_key=acct,
                reference_image_paths=(ref_paths if payload.attach_approved_refs and ref_paths else None),
            )
        except AccountAccessDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        raw_text = str((res.data or {}).get("response_text") or (res.data or {}).get("output_text") or "").strip()
        if res.status != "SUCCEEDED" and not raw_text:
            return {
                "status": res.status,
                "pause_reason": res.pause_reason,
                "message": res.message,
                "prompt": prompt,
                "research_mode": mode,
                "external_url": res.external_url,
                "screenshot_path": res.screenshot_path,
                "attached_refs": ref_paths if payload.attach_approved_refs else [],
            }

    try:
        parsed = extract_json_payload(raw_text)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse synthesis JSON: {exc}") from exc

    from app.brain_service import is_content_already_covered

    raw_shortlist = list(parsed.get("shortlisted_topics") or [])
    filtered_shortlist = []
    skipped_covered = []
    for item in raw_shortlist:
        t_str = str((item.get("title") if isinstance(item, dict) else item) or "").strip()
        h_str = str((item.get("hook") if isinstance(item, dict) else "") or "").strip()
        is_cov, match = is_content_already_covered(db, channel_id, t_str, h_str) if t_str else (False, None)
        if is_cov and match:
            skipped_covered.append({"title": t_str, "existing_title": match.get("title"), "source": match.get("source")})
            continue
        filtered_shortlist.append(item)

    # Save structured competitor teardowns returned by AI (ALWAYS reference-only, never pushed to Brain)
    created_teardown_ids: list[int] = [t.id for t in teardowns]
    staged_takeaways: list[dict[str, Any]] = []
    seen_tk: set[str] = set()
    for raw_td in (parsed.get("teardowns") or []):
        if not isinstance(raw_td, dict) or not str(raw_td.get("title") or "").strip():
            continue
        card = normalize_teardown_card({**raw_td, "research_mode": mode})
        verified = card["views"] != "unverified" and card["publish_window"] != "unverified"
        td_row = CompetitorTeardown(
            channel_id=channel_id,
            research_mode=card["research_mode"],
            niche_pillar=card["niche_pillar"],
            url=card["url"],
            channel_name=card["channel_name"],
            views=card["views"],
            publish_window=card["publish_window"],
            title=card["title"][:260],
            description=card["description"],
            hook_first_2_sec=card["hook_first_2_sec"],
            video_style=card["video_style"][:180],
            cut_cadence_and_editing_proficiency=card["cut_cadence"],
            music_energy_pattern=card["music_energy_pattern"][:220],
            account_style=card["account_style"],
            video_length_sec=card["video_length_sec"],
            avg_cut_sec=card["avg_cut_sec"],
            hook_0_2s_visual=card["hook_0_2s_visual"],
            hook_0_2s_spoken=card["hook_0_2s_spoken"],
            coaching_cues_style=card["coaching_cues_style"],
            visual_overlays_used=card["visual_overlays_used"],
            audio_music_arc=card["audio_music_arc"],
            adaptable_takeaways=card["adaptable_takeaways"],
            verified_stats=verified,
            shortlisted=True,
            raw_metadata=raw_td,
        )
        db.add(td_row)
        db.flush()
        created_teardown_ids.append(td_row.id)
        for tk in normalize_adaptable_takeaways(card["adaptable_takeaways"], id_prefix=f"td{td_row.id}"):
            low = tk["text"].lower()
            if low not in seen_tk:
                seen_tk.add(low)
                staged_takeaways.append({**tk, "source_teardown_id": td_row.id})

    for pat_tk in normalize_adaptable_takeaways(parsed.get("implementable_for_channel") or [], id_prefix="imp"):
        low = pat_tk["text"].lower()
        if low not in seen_tk:
            seen_tk.add(low)
            staged_takeaways.append(pat_tk)

    # IMPORTANT: push_status ALWAYS defaults to REVIEW_ONLY — NEVER auto-writes to ChannelBrain!
    row = ViralSynthesisReport(
        channel_id=channel_id,
        research_mode=mode,
        push_status="REVIEW_ONLY",
        service_used=service_key,
        teardown_ids=created_teardown_ids,
        implementable_for_channel=parsed.get("implementable_for_channel") or [],
        staged_takeaways=staged_takeaways,
        pushed_rule_ids=[],
        shortlisted_topics=filtered_shortlist,
        gate1_prompt_packets=parsed.get("gate1_prompt_packets") or [],
        raw_text=raw_text[:15000],
    )
    db.add(row)
    db.add(
        AgentLog(
            level="INFO",
            adapter=f"viral_synthesis_{service_key}",
            message=f"Saved REVIEW_ONLY ResearchReport ({mode}) for channel #{channel_id} ({len(staged_takeaways)} staged takeaway(s), NOT pushed to Channel Brain).",
        )
    )
    db.commit()
    db.refresh(row)
    return {
        "status": "SUCCEEDED",
        "push_status": row.push_status,
        "message": "Saved as Reference Only (Not in Channel Brain). Select rules explicitly to push.",
        "report": _serialize_report(row),
        "skipped_covered_topics": skipped_covered,
        "attached_refs": ref_paths if payload.attach_approved_refs else [],
    }


class KeepReferenceIn(BaseModel):
    report_id: int


@router.post("/channels/{channel_id}/viral-research/keep-reference-only")
def keep_report_as_reference_only(channel_id: int, payload: KeepReferenceIn, db: Session = Depends(get_db)):
    """Mark a staged ResearchReport as REFERENCE_ONLY without touching Channel Brain."""
    rep = db.query(ViralSynthesisReport).filter_by(id=payload.report_id, channel_id=channel_id).first()
    if not rep:
        raise HTTPException(status_code=404, detail="Research report not found.")
    rep.push_status = "REFERENCE_ONLY"
    db.add(
        AgentLog(
            level="INFO",
            adapter="viral_research",
            message=f"Kept ResearchReport #{rep.id} as REFERENCE_ONLY (Channel Brain unchanged).",
        )
    )
    db.commit()
    db.refresh(rep)
    return {
        "report_id": rep.id,
        "push_status": rep.push_status,
        "message": "Saved as Reference Only (Not in Channel Brain).",
        "report": _serialize_report(rep),
    }


class SelectedTakeawayIn(BaseModel):
    id: str | None = None
    text: str = Field(min_length=2)
    tag: str = "adapt_recommended"
    source_teardown_id: int | None = None


class SaveResearchToBrainIn(BaseModel):
    report_id: int | None = None
    teardown_id: int | None = None
    selected_takeaways: list[SelectedTakeawayIn] = Field(default_factory=list)
    selected_ids: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)


@router.post("/channels/{channel_id}/viral-research/save-to-brain")
def save_viral_research_to_channel_brain(
    channel_id: int, payload: SaveResearchToBrainIn, db: Session = Depends(get_db)
):
    """Selectively append ONLY explicitly checked rules into Channel Brain (never auto-pushes all)."""
    brain = get_or_seed_channel_brain(db, channel_id)
    bible = dict(brain.bible or {})
    existing_rules = normalize_researched_pattern_rules(bible)

    candidates: list[dict[str, Any]] = []
    if payload.selected_takeaways:
        for tk in payload.selected_takeaways:
            candidates.append(
                {
                    "text": tk.text.strip(),
                    "tag": "skip_for_brand" if tk.tag == "skip_for_brand" else "adapt_recommended",
                    "source_report_id": payload.report_id,
                    "source_teardown_id": tk.source_teardown_id or payload.teardown_id,
                }
            )
    elif payload.selected_ids:
        wanted = set(payload.selected_ids)
        if payload.report_id:
            rep_lookup = db.query(ViralSynthesisReport).filter_by(id=payload.report_id, channel_id=channel_id).first()
            if rep_lookup:
                for tk in _collect_report_staged_takeaways(rep_lookup):
                    if tk["id"] in wanted:
                        candidates.append(
                            {
                                "text": tk["text"],
                                "tag": tk.get("tag") or "adapt_recommended",
                                "source_report_id": rep_lookup.id,
                                "source_teardown_id": tk.get("source_teardown_id"),
                            }
                        )
        if payload.teardown_id:
            td_lookup = db.query(CompetitorTeardown).filter_by(id=payload.teardown_id, channel_id=channel_id).first()
            if td_lookup:
                for tk in normalize_adaptable_takeaways(td_lookup.adaptable_takeaways, id_prefix=f"td{td_lookup.id}"):
                    if tk["id"] in wanted:
                        candidates.append(
                            {
                                "text": tk["text"],
                                "tag": tk.get("tag") or "adapt_recommended",
                                "source_report_id": payload.report_id,
                                "source_teardown_id": td_lookup.id,
                            }
                        )
    elif payload.patterns:
        for p in payload.patterns:
            txt = p.strip()
            if txt:
                candidates.append(
                    {
                        "text": txt,
                        "tag": "adapt_recommended",
                        "source_report_id": payload.report_id,
                        "source_teardown_id": payload.teardown_id,
                    }
                )

    if not candidates:
        raise HTTPException(
            status_code=400,
            detail="Select at least 1 rule to push into Channel Brain (blind Save-All is disabled).",
        )

    saved_items: list[dict[str, Any]] = []
    seen = {r["text"].strip().lower() for r in existing_rules}
    now_iso = datetime.now(timezone.utc).isoformat()
    for cand in candidates:
        txt = cand["text"].strip()
        if not txt or txt.lower() in seen:
            continue
        seen.add(txt.lower())
        mem = ChannelMemoryEvent(
            channel_id=channel_id,
            event_type="research_note",
            title="Adopted Research Rule",
            topic=txt[:160],
            reason="Explicitly selected and pushed to Channel Brain",
            proposed_rule=txt,
            status="ACCEPTED",
            source="viral_research_selective",
        )
        db.add(mem)
        db.flush()
        rule_obj = {
            "id": f"rp_{uuid.uuid4().hex[:8]}",
            "text": txt,
            "status": "ACTIVE",
            "tag": cand.get("tag") or "adapt_recommended",
            "source_report_id": cand.get("source_report_id"),
            "source_teardown_id": cand.get("source_teardown_id"),
            "memory_event_id": mem.id,
            "created_at": now_iso,
        }
        existing_rules.append(rule_obj)
        saved_items.append(rule_obj)

    bible = sync_researched_patterns_bible(bible, existing_rules[-50:])
    brain.bible = bible
    flag_modified(brain, "bible")

    updated_report = None
    if payload.report_id:
        rep = db.query(ViralSynthesisReport).filter_by(id=payload.report_id, channel_id=channel_id).first()
        if rep:
            pushed_ids = list(rep.pushed_rule_ids or [])
            for r in saved_items:
                pushed_ids.append(r["id"])
            rep.pushed_rule_ids = pushed_ids
            total_staged = len(_collect_report_staged_takeaways(rep))
            rep.push_status = "PUSHED" if (total_staged > 0 and len(pushed_ids) >= total_staged) else "PARTIALLY_PUSHED"
            updated_report = _serialize_report(rep)

    db.add(
        AgentLog(
            level="INFO",
            adapter="viral_research",
            message=f"Selectively pushed {len(saved_items)} checked rule(s) into Channel Brain #{channel_id}.",
        )
    )
    db.commit()
    return {
        "channel_id": channel_id,
        "added_count": len(saved_items),
        "added_rules": saved_items,
        "researched_pattern_rules": brain.bible["researched_pattern_rules"],
        "researched_patterns": brain.bible["researched_patterns"],
        "report": updated_report,
    }


class PromoteViralTopicIn(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    hook: str = ""
    teaching_point: str = ""
    target_duration_sec: int | None = None
    report_id: int | None = None
    topic_index: int | None = None
    packet_json: dict[str, Any] | None = None


@router.post("/channels/{channel_id}/viral-research/promote-to-gate1", status_code=201)
def promote_viral_topic_to_gate1(channel_id: int, payload: PromoteViralTopicIn, db: Session = Depends(get_db)):
    """Create a Project + pre-seeded Production Packet ready for Gate 1 review."""
    brain = get_or_seed_channel_brain(db, channel_id)
    fmt = "long" if brain.default_format == "long" else "short"
    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    target_dur = int(
        payload.target_duration_sec
        or (budget.get("default_long_duration_sec", 420) if fmt == "long" else budget.get("default_short_duration_sec", 30))
    )
    from app.brain_service import (
        duplicate_project_error_payload,
        find_duplicate_project,
        is_content_already_covered,
        normalize_project_title,
    )

    concept_key = (
        f"viral:{payload.report_id}:{payload.topic_index}"
        if (payload.report_id is not None and payload.topic_index is not None)
        else normalize_project_title(payload.title)
    )
    existing = find_duplicate_project(
        db,
        channel_id,
        title=payload.title.strip(),
        source_concept_key=concept_key,
    )
    if existing:
        raise HTTPException(status_code=409, detail=duplicate_project_error_payload(existing))
    is_cov, match = is_content_already_covered(db, channel_id, payload.title.strip(), payload.hook.strip())
    if is_cov and match and match.get("project_id"):
        ex_p = db.query(Project).filter_by(id=int(match["project_id"])).first()
        if ex_p:
            raise HTTPException(status_code=409, detail=duplicate_project_error_payload(ex_p))

    rep_check = check_idea_repetition(db, channel_id, payload.title.strip(), payload.hook.strip())

    proj = Project(
        channel_id=channel_id,
        source_concept_key=concept_key[:220],
        title=payload.title.strip()[:240],
        format=fmt,
        target_duration_sec=target_dur,
        stage="SCRIPT_REVIEW",
    )
    db.add(proj)
    db.flush()

    pkt_raw = dict(payload.packet_json or {})
    if not pkt_raw and payload.report_id and payload.topic_index is not None:
        rep = db.query(ViralSynthesisReport).filter_by(id=payload.report_id, channel_id=channel_id).first()
        if rep and 0 <= payload.topic_index < len(rep.gate1_prompt_packets or []):
            cand = (rep.gate1_prompt_packets or [])[payload.topic_index]
            if isinstance(cand, dict):
                pkt_raw = dict(cand)

    pkt = get_or_build_packet_record(db, proj.id)
    if pkt_raw.get("scenes"):
        validated = validate_packet_payload(
            pkt_raw,
            db=db,
            channel_id=channel_id,
            video_format=fmt,
            target_total_sec=proj.target_duration_sec,
        )
        pkt.concept = validated["concept"]
        pkt.full_script = validated["full_script"]
        pkt.scenes_json = validated["scenes"]
        pkt.thumbnail_prompt = validated["thumbnail_prompt"]
        pkt.seo_json = validated["seo"]
        pkt.credit_summary = validated["credit_summary"]
        pkt.timing_validation = validated["timing_validation"]
        sync_packet_to_project_tables(db, pkt, proj)
    else:
        pkt.concept = {
            "title": payload.title.strip(),
            "hook": payload.hook.strip(),
            "angle": payload.teaching_point.strip() or payload.hook.strip(),
            "teaching_point": payload.teaching_point.strip() or payload.title.strip(),
        }
        pkt.full_script = {
            "objective": payload.teaching_point.strip() or payload.title.strip(),
            "opening_hook": payload.hook.strip(),
            "full_narration": "",
            "closing_cta": "",
            "loop_or_pinned_comment": "",
        }
        sync_packet_to_project_tables(db, pkt, proj)

    db.add(
        AgentLog(
            project_id=proj.id,
            level="INFO",
            adapter="viral_research",
            message=f"Promoted shortlisted viral topic '{proj.title}' to Gate 1 (project #{proj.id}).",
        )
    )
    db.commit()
    db.refresh(proj)
    return {
        "project_id": proj.id,
        "project_title": proj.title,
        "stage": proj.stage,
        "packet_id": pkt.id,
        "repetition_check": rep_check,
    }
