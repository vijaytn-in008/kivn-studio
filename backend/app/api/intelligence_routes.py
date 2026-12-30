"""Prompt 2 — Content Intelligence API (Research, Creative Director, Scripts, Reviews, Approvals).

100% browser-first with manual copy/paste fallback — zero mandatory API keys.
"""
from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.chatgpt import adapter as chatgpt_adapter
from app.adapters.claude import adapter as claude_adapter
from app.adapters.gemini import adapter as gemini_adapter
from app.adapters.research import adapter as research_adapter
from app.browser.runtime import AccountAccessDenied
from app.config import settings
from app.db import get_db
from app.intelligence import (
    build_creative_director_prompt,
    build_reviewer_prompt,
    build_scriptwriter_prompt,
    scan_script_safety,
    summarize_output,
)
from app.models import (
    AgentLog,
    AgentTask,
    Channel,
    ContentIdea,
    Project,
    ResearchRecord,
    Scene,
    ScriptVersion,
)
from app.workflow import WorkflowError, advance_project, record_approval, reject_project

router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _extract_json_block(text: str) -> dict[str, Any]:
    """Parse JSON returned directly or wrapped in ```json ... ``` fences."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    candidate = fence.group(1) if fence else raw
    return json.loads(candidate)


def _write_script_artifact(project_id: int, script: ScriptVersion, approved: bool = False) -> str:
    folder: Path = settings.data_dir / "projects" / str(project_id) / "scripts"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    prefix = f"approved_v{script.version}" if approved else f"draft_v{script.version}"
    md_path = folder / f"{prefix}.md"
    json_path = folder / f"{prefix}.json"
    md_content = (
        f"# Script v{script.version} ({'APPROVED' if approved else script.status})\n\n"
        f"- **Author Agent:** {script.author_agent}\n"
        f"- **Source Thread:** {script.external_url or 'manual'}\n"
        f"- **Safety Checked:** {script.safety_checked}\n\n"
        f"## Objective\n{script.objective}\n\n"
        f"## Hook\n{script.hook}\n\n"
        f"## Narration\n{script.narration}\n\n"
        f"## Body\n{script.body_markdown}\n\n"
        f"## Call to Action\n{script.cta}\n\n"
        f"## Reviewer Notes\n```json\n{json.dumps(script.reviewer_notes or {}, indent=2)}\n```\n"
    )
    md_path.write_text(md_content, encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "project_id": project_id,
                "version": script.version,
                "status": "APPROVED" if approved else script.status,
                "author_agent": script.author_agent,
                "external_url": script.external_url,
                "objective": script.objective,
                "hook": script.hook,
                "narration": script.narration,
                "cta": script.cta,
                "body_markdown": script.body_markdown,
                "reviewer_notes": script.reviewer_notes or {},
                "safety_checked": script.safety_checked,
                "saved_at": _utcnow().isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return str(md_path.relative_to(settings.data_dir))


# --- Schemas ---

class ResearchCreateIn(BaseModel):
    project_id: int | None = None
    channel_id: int | None = None
    topic: str = Field(min_length=2, max_length=240)
    source_url: str = ""
    source_type: str = "web_research"
    summary: str = ""
    beginner_problems: list[str] = Field(default_factory=list)
    common_questions: list[str] = Field(default_factory=list)
    content_gaps: list[str] = Field(default_factory=list)
    search_topics: list[str] = Field(default_factory=list)
    competing_formats: list[str] = Field(default_factory=list)
    potential_hooks: list[str] = Field(default_factory=list)
    original_opportunities: list[str] = Field(default_factory=list)


class ResearchFetchIn(BaseModel):
    url: str
    account_key: str | None = None


class CreativePromptIn(BaseModel):
    channel_id: int | None = None
    project_id: int | None = None
    video_format: str = "short"
    target_duration_sec: int = 45
    concept_count: int = 4


class CreativeImportIn(BaseModel):
    channel_id: int | None = None
    raw_json: str


class ScriptPromptIn(BaseModel):
    project_id: int
    objective: str = ""
    audience_problem: str = ""
    hook_hint: str = ""


class ScriptSaveIn(BaseModel):
    project_id: int
    author_agent: str = "manual_import"
    external_url: str = ""
    objective: str = ""
    hook: str = ""
    narration: str = ""
    cta: str = ""
    body_markdown: str = ""
    scenes: list[dict[str, Any]] = Field(default_factory=list)
    advance_to_review: bool = True


class ScriptEditIn(BaseModel):
    objective: str = ""
    hook: str = ""
    narration: str = ""
    cta: str = ""
    body_markdown: str = ""
    create_new_version: bool = True


class ReviewSubmitIn(BaseModel):
    reviewer: str = "gemini"  # gemini | claude | human
    verdict: str = "REVIEWED"
    overall_score: int | None = None
    summary_notes: str = ""
    raw_json: str = ""


class ScriptApproveIn(BaseModel):
    safety_checked: bool = False
    notes: str = ""


class ScriptRejectIn(BaseModel):
    reason: str = Field(min_length=3)
    return_to_stage: str = "SCRIPT_DRAFT"


class BrowserRunIn(BaseModel):
    service_key: str  # chatgpt | gemini | claude
    prompt_text: str = Field(min_length=5)
    account_key: str | None = None
    project_id: int | None = None
    channel_id: int | None = None
    stage: str | None = None  # research | creative | script | visual | thumbnail | seo
    expected_stage_contract: str | None = None
    auto_fallback: bool = True
    attach_approved_refs: bool = True
    reference_image_paths: list[str] | None = None


# --- Endpoints ---

class SummarizeIn(BaseModel):
    raw_text: str = Field(default="")


@router.post("/summarize")
def summarize_ai_output(payload: SummarizeIn):
    """Return a concise plain-English summary card for any pasted JSON or Markdown AI output."""
    return summarize_output(payload.raw_text)


@router.post("/research", status_code=201)
def create_research_brief(payload: ResearchCreateIn, db: Session = Depends(get_db)):
    project = None
    if payload.project_id:
        project = db.query(Project).filter_by(id=payload.project_id).first()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found.")
    else:
        from app.brain_service import duplicate_project_error_payload, find_duplicate_project

        channel = (
            db.query(Channel).filter_by(id=payload.channel_id).first()
            if payload.channel_id
            else db.query(Channel).order_by(Channel.id.asc()).first()
        )
        if not channel:
            raise HTTPException(status_code=400, detail="Create a channel first.")
        existing_p = find_duplicate_project(db, channel.id, title=payload.topic)
        if existing_p:
            raise HTTPException(status_code=409, detail=duplicate_project_error_payload(existing_p))
        project = Project(channel_id=channel.id, title=payload.topic, stage="IDEA", format="short")
        db.add(project)
        db.flush()

    findings = {
        "beginner_problems": payload.beginner_problems,
        "common_questions": payload.common_questions,
        "content_gaps": payload.content_gaps,
        "search_topics": payload.search_topics,
        "competing_formats": payload.competing_formats,
        "potential_hooks": payload.potential_hooks,
        "original_opportunities": payload.original_opportunities,
        "evidence_rule": "No invented statistics; verify sources & dates before scripting.",
    }
    rec = ResearchRecord(
        project_id=project.id,
        topic=payload.topic.strip(),
        source_url=payload.source_url.strip() or None,
        source_type=payload.source_type,
        summary=payload.summary.strip(),
        findings=findings,
    )
    db.add(rec)
    if project.stage == "IDEA":
        from app.timing import record_stage_change

        project.stage = "RESEARCHED"
        record_stage_change(db, project, old_stage="IDEA", new_stage="RESEARCHED")
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="research_browser_adapter",
            message=f"Saved research brief: '{rec.topic}' (source: {rec.source_url or 'manual'}).",
        )
    )
    db.commit()
    db.refresh(rec)
    return {
        "id": rec.id,
        "project_id": project.id,
        "topic": rec.topic,
        "researched_at": rec.researched_at.isoformat(),
    }


class QuickResearchPromptIn(BaseModel):
    channel_id: int | None = None
    topic: str = Field(min_length=2, max_length=25000)
    mode: str = "viral_and_competitor"  # topic_discovery | competitor_teardown | viral_and_competitor | viral_only | channel_brain | custom_prompt | competitor | ideas | competitor_and_ideas
    idea_count: int = Field(default=10, ge=1, le=20)
    video_format: str = "short"
    target_service: str = "gemini"  # chatgpt | gemini | claude


@router.post("/research/quick-prompt")
def build_quick_research_prompt(payload: QuickResearchPromptIn, db: Session = Depends(get_db)):
    """Build a focused Channel-Brain-aware research prompt for Gemini, ChatGPT, or Claude."""
    from app.brain_service import get_or_seed_channel_brain

    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    brain = get_or_seed_channel_brain(db, channel.id) if channel else None
    bible = dict(brain.bible or {}) if brain else {}
    vkit = dict(brain.visual_kit or {}) if brain else {}
    chars = vkit.get("characters") or []
    char_summary = f"{chars[0].get('handle', '')}: {chars[0].get('identity_lock', '')}".strip(" :") if chars else ""
    from app.brain_service import get_active_researched_patterns

    saved_patterns = get_active_researched_patterns(bible)

    ch_name = channel.name if channel else "Kivn Studio Channel"
    niche = channel.niche if channel else "Beginner-friendly, no-equipment calisthenics"
    voice = bible.get("tone") or (channel.brand_voice if channel else "Calm, clear, encouraging, zero hype, safety-first.")
    fmt_label = "YouTube Shorts (vertical 9:16)" if payload.video_format == "short" else "Long-form YouTube videos (16:9, chaptered)"
    is_long = payload.video_format == "long"
    mode = (payload.mode or "viral_and_competitor").strip().lower()

    standards_lines = [
        f"Role: Research Agent for **{ch_name}** ({niche})",
        f"Format: {fmt_label} | Voice & Tone: {voice}",
    ]
    if bible.get("audience"):
        standards_lines.append(f"Audience: {bible['audience']}")
    if bible.get("promise"):
        standards_lines.append(f"Channel Promise: {bible['promise']}")
    if bible.get("content_pillars"):
        standards_lines.append(f"Content Pillars: {', '.join(bible['content_pillars'])}")
    if char_summary:
        standards_lines.append(f"Locked Character/Visual: {char_summary}")
    if saved_patterns:
        standards_lines.append(f"Existing Researched Rules in Brain: {'; '.join(saved_patterns[:4])}")
    if bible.get("never_does"):
        standards_lines.append(f"Never Does: {'; '.join(bible['never_does'])}")
    if channel:
        from app.brain_service import format_already_covered_exclusion_block

        exclusion_block = format_already_covered_exclusion_block(db, channel.id)
        if exclusion_block:
            standards_lines.append("\n" + exclusion_block)

    blocks: list[str] = []

    if mode == "competitor_teardown":
        blocks.append(
            "### Competitor Teardown (AI-Driven / Animated / Faceless Accounts — REVIEW_ONLY, NO fake stats)\n"
            "Analyze high-view / high-retention outlier videos in our niche. Mark any view count or publish window you cannot verify explicitly as `unverified`.\n"
            "Return ONLY valid JSON with all 9 structured fields and tag EVERY takeaway `adapt_recommended` or `skip_for_brand`:\n"
            "```json\n"
            "{\n"
            '  "teardowns": [\n'
            "    {\n"
            '      "title": "...",\n'
            '      "channel_name": "...",\n'
            '      "url": "...",\n'
            '      "views": "unverified",\n'
            '      "publish_window": "unverified",\n'
            '      "account_style": "e.g., AI faceless 2D anatomy animation",\n'
            '      "video_length_sec": 30,\n'
            '      "avg_cut_sec": 2.1,\n'
            '      "hook_0_2s_visual": "Exact visual opening action",\n'
            '      "hook_0_2s_spoken": "Exact spoken opening line",\n'
            '      "coaching_cues_style": "How cues & fixes are phrased and timed",\n'
            '      "visual_overlays_used": "Arrows, dashed lines, split screen, pills",\n'
            '      "audio_music_arc": "Swell on hook, duck on cues, mute drop before fix",\n'
            '      "adaptable_takeaways": [\n'
            '        {"text": "...", "tag": "adapt_recommended", "rationale": "..."},\n'
            '        {"text": "...", "tag": "skip_for_brand", "rationale": "..."}\n'
            "      ]\n"
            "    }\n"
            "  ],\n"
            '  "implementable_for_channel": [\n'
            '    {"pattern_name": "...", "evidence_from_teardown": "...", "how_to_adapt_for_channel": "...", "editing_and_audio_rule": "...", "tag": "adapt_recommended"}\n'
            "  ],\n"
            '  "shortlisted_topics": [\n'
            '    {"title": "...", "hook": "...", "teaching_point": "...", "why_it_fits": "..."}\n'
            "  ]\n"
            "}\n"
            "```"
        )
    elif mode == "topic_discovery":
        blocks.append(
            "### Topic Discovery (Fresh Original Angles — NO repeats, NO fake stats)\n"
            "- Discover fresh high-intent topics our channel has NOT covered yet.\n"
            "- Focus on searchable mistake/fix phrasing, frame-1 visual clarity, and beginner value.\n"
            "- Mark any view count or trend metric you cannot verify explicitly as `unverified`."
        )
    elif mode == "viral_and_competitor":
        blocks.append(
            "### Part 1 — Viral Outlier Shorts & Competitor Breakdown (NO fake stats)\n"
            "- List recent viral outlier formats/topics + key competitors in our niche (mark any unverified views/dates as `unverified`).\n"
            "- Break down: **first-2-sec hook**, **cut cadence & editing proficiency** (avg seconds/cut, zoom/contrast/caption style), **camera elevation & angles**, and **music energy pattern**.\n"
            "- Highlight beginner gaps we can win cleanly with our pre-default assets."
        )
    elif mode == "viral_only":
        blocks.append(
            "### Viral Outliers Only (Hooks, Pacing & Retention — NO fake stats)\n"
            "- Focus strictly on why top-performing viral videos in this topic hold viewers past 3 seconds and drive replays/loops.\n"
            "- Return concise bulleted rules for: **opening hook framing**, **cut cadence**, **visual proof cues**, **audio swell/drop beats**, and **title keywords**.\n"
            "- Mark any view count or date you cannot verify explicitly as `unverified`."
        )
    elif mode == "channel_brain":
        blocks.append(
            "### Channel Brain Research Output (Reusable Rules to Save into Channel Brain)\n"
            "Return concise, reusable bullet points organized under these exact headers so we can save them directly into Channel Brain:\n"
            "- **Audience Pain Points & Myths:**\n"
            "- **Competitor Gaps & Differentiators:**\n"
            "- **Winning Hook Templates (0-2.5s):**\n"
            "- **Cut Cadence, Angles, Elevation & Editing Rules:**\n"
            "- **Voice Tone, Narration Pacing & Music Energy Rules:**\n"
            "- **Searchable SEO Title Patterns & Hashtags:**\n"
            "- **Never-Do / Safety Warnings:**"
        )
    elif mode == "custom_prompt":
        blocks.append(
            "### Custom Research Instructions\n"
            "Answer the user's request below directly while respecting our Channel Standards above and never inventing stats/medical claims."
        )
    elif mode in ("competitor", "competitor_and_ideas"):
        blocks.append(
            "### Part 1 — Competitor Breakdown (concise bullets, save tokens)\n"
            "- Typical formats/channels (NO fake stats).\n"
            "- Why viewers stay (hook, pacing, chapter structure, proof/B-roll).\n"
            "- Beginner gaps & what to adapt ethically."
        )

    if mode in ("topic_discovery", "ideas", "competitor_and_ideas", "viral_and_competitor", "viral_only"):
        extra_long = ',\n      "chapters": ["0:00 Hook", "0:45 Core"],\n      "stock_queries": ["wide shot home workout"]' if is_long else ""
        blocks.append(f"""### Part 2 — {payload.idea_count} Concepts ({fmt_label}) — STRICT JSON ONLY
```json
{{
  "concepts": [
    {{
      "title": "...",
      "audience_problem": "...",
      "hook": "...",
      "summary": "{'Tight 1-line summary' if is_long else '...'}",
      "format": "{payload.video_format}",
      "target_duration_sec": {480 if is_long else 30},
      "scores": {{
        "audience_relevance": 1,
        "originality": 1,
        "practical_usefulness": 1,
        "visual_potential": 1,
        "retention_potential": 1,
        "production_difficulty": 1
      }}{extra_long},
      "why_it_works": "..."
    }}
  ],
  "recommended_title": "...",
  "recommendation_reason": "..."
}}
```""")

    standards_txt = "\n".join(standards_lines)
    body_txt = "\n\n".join(blocks)
    prompt = f"""{standards_txt}

**Request / Research Prompt:**
{payload.topic.strip()}

Rules: No invented stats/medical claims (mark unseen metrics `unverified`). Keep output compact and token-efficient.

{body_txt}"""

    return {
        "prompt": prompt,
        "mode": mode,
        "target_service": payload.target_service if payload.target_service in ("chatgpt", "gemini", "claude") else "gemini",
        "idea_count": payload.idea_count if mode in ("topic_discovery", "ideas", "competitor_and_ideas", "viral_and_competitor", "viral_only") else 0,
        "note": "Save findings directly into Channel Brain (to feed future Gemini/ChatGPT/Claude runs) or import concepts into Ideas.",
    }


@router.post("/research/fetch-url")
def fetch_research_url(payload: ResearchFetchIn):
    try:
        res = research_adapter.fetch_permitted_url(payload.url, account_key=payload.account_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "data": res.data,
    }


@router.post("/creative-director/prompt")
def generate_creative_prompt(payload: CreativePromptIn, db: Session = Depends(get_db)):
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="No channel configured.")

    q = db.query(ResearchRecord)
    if payload.project_id:
        q = q.filter(ResearchRecord.project_id == payload.project_id)
    records = [
        {
            "topic": r.topic,
            "source_url": r.source_url,
            "researched_at": r.researched_at.isoformat() if r.researched_at else "",
            "summary": r.summary,
            "findings": r.findings,
        }
        for r in q.order_by(ResearchRecord.id.desc()).limit(10).all()
    ]
    prompt = build_creative_director_prompt(
        channel_name=channel.name,
        niche=channel.niche,
        research_records=records,
        video_format=payload.video_format,
        target_duration_sec=payload.target_duration_sec,
        concept_count=payload.concept_count,
    )
    from app.ai_contract import ensure_outbound_json_contract
    from app.brain_service import format_already_covered_exclusion_block

    exclusion_block = format_already_covered_exclusion_block(db, channel.id)
    if exclusion_block:
        prompt = f"{exclusion_block}\n\n{prompt}"
    prompt = ensure_outbound_json_contract(prompt, "creative_director_ideas")
    return {"prompt": prompt, "research_count": len(records), "target_service": "chatgpt"}


@router.post("/creative-director/import", status_code=201)
def import_creative_concepts(payload: CreativeImportIn, db: Session = Depends(get_db)):
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="No channel configured.")
    try:
        parsed = _extract_json_block(payload.raw_json)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Could not parse JSON concepts: {exc}") from exc

    concepts = parsed.get("concepts", [])
    if not isinstance(concepts, list) or not concepts:
        raise HTTPException(status_code=400, detail="JSON must contain a non-empty 'concepts' array.")

    recommended_title = (parsed.get("recommended_title") or "").strip().lower()
    reason = (parsed.get("recommendation_reason") or "").strip()

    from app.brain_service import is_content_already_covered, normalize_project_title

    created = []
    skipped_duplicates = []
    seen_batch_titles: set[str] = set()
    for c in concepts:
        title = (c.get("title") or "").strip()
        if not title:
            continue
        hook = str(c.get("hook") or "")
        nt = normalize_project_title(title)
        if nt in seen_batch_titles:
            skipped_duplicates.append({"title": title, "reason": "duplicate_in_batch"})
            continue
        is_cov, match = is_content_already_covered(db, channel.id, title, hook)
        if is_cov and match:
            skipped_duplicates.append(
                {
                    "title": title,
                    "reason": match.get("reason", "already_covered"),
                    "existing_title": match.get("title"),
                    "source": match.get("source"),
                    "project_id": match.get("project_id"),
                }
            )
            continue
        seen_batch_titles.add(nt)
        is_rec = bool(recommended_title and title.lower() == recommended_title)
        scores = c.get("scores") or {}
        idea = ContentIdea(
            channel_id=channel.id,
            title=title[:220],
            audience_problem=str(c.get("audience_problem") or ""),
            hook=hook,
            format=str(c.get("format") or "short"),
            priority=1 if is_rec else 3,
            scores=scores,
            status="RECOMMENDED" if is_rec else "IDEA",
            notes=(
                f"{'★ RECOMMENDED: ' + reason + ' ' if is_rec else ''}"
                f"{c.get('why_it_works') or c.get('summary') or ''}"
            ).strip(),
        )
        db.add(idea)
        db.flush()
        created.append({"id": idea.id, "title": idea.title, "recommended": is_rec, "scores": scores})
    db.commit()
    return {
        "imported_count": len(created),
        "skipped_duplicate_count": len(skipped_duplicates),
        "skipped_duplicates": skipped_duplicates,
        "ideas": created,
        "recommended_title": parsed.get("recommended_title"),
    }


@router.post("/ideas/{idea_id}/promote", status_code=201)
def promote_idea_to_project(idea_id: int, db: Session = Depends(get_db)):
    from app.brain_service import (
        check_idea_repetition,
        duplicate_project_error_payload,
        find_duplicate_project,
    )

    idea = db.query(ContentIdea).filter_by(id=idea_id).first()
    if not idea:
        raise HTTPException(status_code=404, detail="Idea not found.")
    existing = find_duplicate_project(db, idea.channel_id, title=idea.title, idea_id=idea.id)
    if existing:
        raise HTTPException(status_code=409, detail=duplicate_project_error_payload(existing))
    rep = check_idea_repetition(db, idea.channel_id, idea.title, idea.hook)
    project = Project(
        channel_id=idea.channel_id,
        idea_id=idea.id,
        title=idea.title,
        format=idea.format,
        target_duration_sec=45 if idea.format == "short" else 480,
        stage="IDEA",
        priority=idea.priority,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return {
        "project_id": project.id,
        "title": project.title,
        "stage": project.stage,
        "repetition_warning": rep if rep["is_repetitive"] else None,
    }


@router.post("/scripts/prompt")
def generate_script_prompt(payload: ScriptPromptIn, db: Session = Depends(get_db)):
    from app.brain_service import assemble_stage_prompt

    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    research = (
        db.query(ResearchRecord)
        .filter_by(project_id=project.id)
        .order_by(ResearchRecord.id.desc())
        .first()
    )
    assembled = assemble_stage_prompt(
        db,
        channel_id=project.channel_id,
        stage="script",
        project_id=project.id,
        topic=project.title,
    )
    prompt = build_scriptwriter_prompt(
        channel_name=channel.name if channel else "Kivn Studio Channel",
        niche=channel.niche if channel else "Beginner calisthenics",
        brand_voice=channel.brand_voice if channel else "",
        title=project.title,
        objective=payload.objective,
        audience_problem=payload.audience_problem,
        hook_hint=payload.hook_hint,
        video_format=project.format,
        target_duration_sec=project.target_duration_sec,
        research_summary=research.summary if research else "",
    )
    combined = f"{assembled['prompt']}\n\n---\n\n{prompt}"
    return {
        "prompt": combined,
        "project_id": project.id,
        "target_service": assembled.get("target_service", "claude"),
        "fallback_services": assembled.get("fallback_services", []),
        "repetition_warning": assembled.get("repetition_warning"),
    }


@router.post("/scripts", status_code=201)
def save_script_version(payload: ScriptSaveIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()

    # Optional JSON auto-unpack if user pasted raw ChatGPT JSON inside body_markdown
    obj, hook, narr, cta, md, scenes = (
        payload.objective,
        payload.hook,
        payload.narration,
        payload.cta,
        payload.body_markdown,
        payload.scenes,
    )
    if md.strip().startswith("{") or "```json" in md:
        try:
            parsed = _extract_json_block(md)
            obj = obj or str(parsed.get("objective") or "")
            hook = hook or str(parsed.get("hook") or "")
            narr = narr or str(parsed.get("narration") or "")
            cta = cta or str(parsed.get("cta") or "")
            md = str(parsed.get("body_markdown") or md)
            scenes = scenes or list(parsed.get("scenes") or [])
        except Exception:  # noqa: BLE001
            pass

    next_ver = (project.current_script_version or 0) + 1
    safety = scan_script_safety(f"{hook}\n{narr}\n{md}", niche=channel.niche if channel else "")
    summary = summarize_output(
        json.dumps(
            {
                "objective": obj or project.title,
                "hook": hook,
                "scenes": scenes,
                "safety_concerns": [f["message"] for f in safety.get("flags", []) if f.get("severity") == "warning"],
            }
        )
    )
    script = ScriptVersion(
        project_id=project.id,
        version=next_ver,
        author_agent=payload.author_agent,
        external_url=payload.external_url.strip() or None,
        objective=obj,
        hook=hook,
        narration=narr,
        cta=cta,
        body_markdown=md,
        reviewer_notes={"safety_scan": safety, "summary": summary},
        safety_checked=False,
        status="DRAFT",
    )
    db.add(script)
    project.current_script_version = next_ver

    # Populate scene breakdown when provided
    for idx, sc in enumerate(scenes, start=1):
        s_num = int(sc.get("scene_number") or idx)
        existing = db.query(Scene).filter_by(project_id=project.id, scene_number=s_num).first()
        if existing:
            existing.duration_sec = float(sc.get("duration_sec") or existing.duration_sec)
            existing.narration_segment = str(sc.get("narration_segment") or existing.narration_segment)
            existing.subject = str(sc.get("visual_instruction") or existing.subject)
        else:
            db.add(
                Scene(
                    project_id=project.id,
                    scene_number=s_num,
                    duration_sec=float(sc.get("duration_sec") or 5.0),
                    narration_segment=str(sc.get("narration_segment") or ""),
                    subject=str(sc.get("visual_instruction") or ""),
                    environment=str(sc.get("on_screen_text") or ""),
                    camera_movement=str(sc.get("transition") or ""),
                    lighting=str(sc.get("sound_instruction") or ""),
                    flow_prompt="",
                )
            )

    old_stage = project.stage
    if project.stage in ("IDEA", "RESEARCHED"):
        project.stage = "SCRIPT_DRAFT"
    if payload.advance_to_review and project.stage == "SCRIPT_DRAFT":
        project.stage = "SCRIPT_REVIEW"
    if project.stage != old_stage:
        from app.timing import record_stage_change

        record_stage_change(db, project, old_stage=old_stage, new_stage=project.stage)
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project.id, gate="gate1", reason="Saved new script version")

    db.commit()
    db.refresh(script)
    artifact_path = _write_script_artifact(project.id, script, approved=False)
    return {
        "id": script.id,
        "project_id": project.id,
        "version": script.version,
        "stage": project.stage,
        "safety_scan": safety,
        "summary": summary,
        "artifact_path": artifact_path,
    }


@router.put("/scripts/{script_id}")
def edit_script(script_id: int, payload: ScriptEditIn, db: Session = Depends(get_db)):
    orig = db.query(ScriptVersion).filter_by(id=script_id).first()
    if not orig:
        raise HTTPException(status_code=404, detail="Script version not found.")
    project = db.query(Project).filter_by(id=orig.project_id).first()
    channel = db.query(Channel).filter_by(id=project.channel_id).first() if project else None
    safety = scan_script_safety(
        f"{payload.hook}\n{payload.narration}\n{payload.body_markdown}",
        niche=channel.niche if channel else "",
    )

    if payload.create_new_version or orig.status == "APPROVED":
        next_ver = (project.current_script_version or orig.version) + 1
        target = ScriptVersion(
            project_id=orig.project_id,
            version=next_ver,
            author_agent="human_edit",
            objective=payload.objective,
            hook=payload.hook,
            narration=payload.narration,
            cta=payload.cta,
            body_markdown=payload.body_markdown,
            reviewer_notes={"safety_scan": safety, "edited_from_version": orig.version},
            safety_checked=False,
            status="DRAFT",
        )
        db.add(target)
        old_stage = project.stage
        project.current_script_version = next_ver
        project.stage = "SCRIPT_REVIEW"
        if old_stage != "SCRIPT_REVIEW":
            from app.timing import record_stage_change

            record_stage_change(db, project, old_stage=old_stage, new_stage="SCRIPT_REVIEW")
    else:
        target = orig
        target.objective = payload.objective
        target.hook = payload.hook
        target.narration = payload.narration
        target.cta = payload.cta
        target.body_markdown = payload.body_markdown
        notes = dict(target.reviewer_notes or {})
        notes["safety_scan"] = safety
        target.reviewer_notes = notes
        target.safety_checked = False
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, target.project_id, gate="gate1", reason=f"Edited script v{target.version}")

    db.commit()
    db.refresh(target)
    artifact_path = _write_script_artifact(target.project_id, target, approved=False)
    return {"id": target.id, "version": target.version, "safety_scan": safety, "artifact_path": artifact_path}


@router.get("/scripts/compare")
def compare_script_versions(project_id: int, v1: int, v2: int, db: Session = Depends(get_db)):
    s1 = db.query(ScriptVersion).filter_by(project_id=project_id, version=v1).first()
    s2 = db.query(ScriptVersion).filter_by(project_id=project_id, version=v2).first()
    if not s1 or not s2:
        raise HTTPException(status_code=404, detail="One or both script versions not found.")
    text1 = f"HOOK:\n{s1.hook}\n\nNARRATION:\n{s1.narration}\n\nCTA:\n{s1.cta}\n\nBODY:\n{s1.body_markdown}\n"
    text2 = f"HOOK:\n{s2.hook}\n\nNARRATION:\n{s2.narration}\n\nCTA:\n{s2.cta}\n\nBODY:\n{s2.body_markdown}\n"
    diff = "".join(
        difflib.unified_diff(
            text1.splitlines(keepends=True),
            text2.splitlines(keepends=True),
            fromfile=f"v{v1}",
            tofile=f"v{v2}",
        )
    )
    return {"project_id": project_id, "v1": v1, "v2": v2, "unified_diff": diff or "(No differences)"}


@router.post("/scripts/{script_id}/review-prompt")
def get_review_prompt(script_id: int, reviewer: str = "gemini", db: Session = Depends(get_db)):
    script = db.query(ScriptVersion).filter_by(id=script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found.")
    project = db.query(Project).filter_by(id=script.project_id).first()
    channel = db.query(Channel).filter_by(id=project.channel_id).first() if project else None
    prompt = build_reviewer_prompt(
        reviewer_label=reviewer.capitalize(),
        niche=channel.niche if channel else "Beginner calisthenics",
        title=project.title if project else f"Project #{script.project_id}",
        objective=script.objective,
        hook=script.hook,
        narration=script.narration,
        cta=script.cta,
        body_markdown=script.body_markdown,
    )
    return {"prompt": prompt, "reviewer": reviewer, "target_service": reviewer if reviewer in ("gemini", "claude") else "gemini"}


@router.post("/scripts/{script_id}/review")
def attach_script_review(script_id: int, payload: ReviewSubmitIn, db: Session = Depends(get_db)):
    script = db.query(ScriptVersion).filter_by(id=script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found.")

    entry: dict[str, Any] = {
        "reviewer": payload.reviewer,
        "verdict": payload.verdict,
        "overall_score": payload.overall_score,
        "summary_notes": payload.summary_notes,
        "reviewed_at": _utcnow().isoformat(),
    }
    if payload.raw_json.strip():
        try:
            entry["structured"] = _extract_json_block(payload.raw_json)
        except Exception:  # noqa: BLE001
            entry["raw_text"] = payload.raw_json.strip()

    notes = dict(script.reviewer_notes or {})
    notes[f"{payload.reviewer}_review"] = entry
    script.reviewer_notes = notes
    if script.status == "DRAFT":
        script.status = "REVIEWED"
    db.add(
        AgentLog(
            project_id=script.project_id,
            level="INFO",
            adapter=f"{payload.reviewer}_browser_adapter",
            message=f"Attached {payload.reviewer} review to script v{script.version}.",
        )
    )
    db.commit()
    return {"id": script.id, "reviewer_notes": script.reviewer_notes}


@router.post("/scripts/{script_id}/approve")
def approve_script(script_id: int, payload: ScriptApproveIn, db: Session = Depends(get_db)):
    script = db.query(ScriptVersion).filter_by(id=script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found.")
    project = db.query(Project).filter_by(id=script.project_id).first()
    channel = db.query(Channel).filter_by(id=project.channel_id).first() if project else None
    safety = scan_script_safety(
        f"{script.hook}\n{script.narration}\n{script.body_markdown}",
        niche=channel.niche if channel else "",
    )
    if safety["requires_form_verification"] and not payload.safety_checked:
        raise HTTPException(
            status_code=409,
            detail=(
                "Safety check required: verify exercise/form instructions against reliable references "
                "and tick the form-verification checkbox before approving."
            ),
        )

    script.safety_checked = payload.safety_checked
    script.status = "APPROVED"
    project.current_script_version = script.version
    if project.stage == "SCRIPT_DRAFT":
        from app.timing import record_stage_change

        project.stage = "SCRIPT_REVIEW"
        record_stage_change(db, project, old_stage="SCRIPT_DRAFT", new_stage="SCRIPT_REVIEW")
    db.commit()

    try:
        record_approval(db, project, to_stage="SCRIPT_APPROVED", approved_by="human", notes=payload.notes)
        advance_project(db, project, target_stage="SCRIPT_APPROVED", actor="human", notes=payload.notes)
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc

    artifact_path = _write_script_artifact(project.id, script, approved=True)
    return {
        "script_id": script.id,
        "version": script.version,
        "stage": project.stage,
        "artifact_path": artifact_path,
    }


@router.post("/scripts/{script_id}/reject")
def reject_script(script_id: int, payload: ScriptRejectIn, db: Session = Depends(get_db)):
    from app.brain_service import record_rejection_and_propose_rule

    script = db.query(ScriptVersion).filter_by(id=script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found.")
    project = db.query(Project).filter_by(id=script.project_id).first()
    from_stage = project.stage
    script.status = "REJECTED"
    notes = dict(script.reviewer_notes or {})
    notes["human_rejection"] = {"reason": payload.reason, "at": _utcnow().isoformat()}
    script.reviewer_notes = notes
    db.commit()
    try:
        reject_project(db, project, return_to_stage=payload.return_to_stage, reason=payload.reason)
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    mem = record_rejection_and_propose_rule(
        db,
        project,
        reason=payload.reason,
        from_stage=from_stage,
        return_to_stage=payload.return_to_stage,
    )
    return {
        "script_id": script.id,
        "stage": project.stage,
        "proposed_rule_event": {"id": mem.id, "proposed_rule": mem.proposed_rule, "status": mem.status},
    }


class ExtractActiveIn(BaseModel):
    service_key: str = "gemini"
    account_key: str | None = None
    thread_url: str | None = None
    project_id: int | None = None
    chat_title_hint: str | None = None


@router.post("/extract-active")
def extract_active_browser_output(payload: ExtractActiveIn, db: Session = Depends(get_db)):
    """Extract latest output from an open tab, saved project thread URL, or matching recent chat (0 extra tokens)."""
    from app.adapters.web_chat_runner import _is_existing_thread_url, extract_active_response

    adapter_dirs = {
        "chatgpt": Path(chatgpt_adapter.__file__).parent,
        "gemini": Path(gemini_adapter.__file__).parent,
        "claude": Path(claude_adapter.__file__).parent,
    }
    if payload.service_key not in adapter_dirs:
        raise HTTPException(status_code=400, detail="service_key must be chatgpt, gemini, or claude.")

    resolved_thread_url = (payload.thread_url or "").strip() or None
    title_hint = (payload.chat_title_hint or "").strip() or None

    if payload.project_id:
        proj = db.query(Project).filter_by(id=payload.project_id).first()
        if proj and not title_hint:
            title_hint = proj.title
        if not resolved_thread_url:
            recent_tasks = (
                db.query(AgentTask)
                .filter(
                    AgentTask.project_id == payload.project_id,
                    AgentTask.adapter == f"{payload.service_key}_browser_adapter",
                    AgentTask.external_url.isnot(None),
                )
                .order_by(AgentTask.id.desc())
                .limit(5)
                .all()
            )
            for t in recent_tasks:
                if t.external_url and _is_existing_thread_url(payload.service_key, t.external_url):
                    resolved_thread_url = t.external_url
                    break

    try:
        res = extract_active_response(
            service_key=payload.service_key,
            adapter_dir=adapter_dirs[payload.service_key],
            account_key=payload.account_key,
            thread_url=resolved_thread_url,
            chat_title_hint=title_hint,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    raw_text = str((res.data or {}).get("response_text") or "")
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "summary": summarize_output(raw_text or res.message),
        "data": res.data,
    }


@router.post("/browser-run/stop")
def stop_active_browser_run():
    """Immediately signal the active ChatGPT/Gemini/Claude browser run to stop cleanly."""
    from app.adapters.web_chat_runner import request_stop_browser_run

    return request_stop_browser_run()


@router.get("/browser-run/status")
def get_active_browser_run_status():
    """Return live phase & elapsed time for any running browser AI prompt."""
    from app.adapters.web_chat_runner import get_browser_run_state

    return get_browser_run_state()


@router.post("/browser-run")
def run_browser_intelligence_task(payload: BrowserRunIn, db: Session = Depends(get_db)):
    """Execute one sequential browser prompt on ChatGPT, Gemini, or Claude."""
    adapters = {
        "chatgpt": chatgpt_adapter.run_prompt,
        "gemini": gemini_adapter.run_prompt,
        "claude": claude_adapter.run_prompt,
    }
    if payload.service_key not in adapters:
        raise HTTPException(status_code=400, detail="service_key must be chatgpt, gemini, or claude.")

    # Resolve Channel Brain routing + channel-matched approved reference images
    stage_route: dict[str, Any] = {}
    resolved_cid = payload.channel_id
    if not resolved_cid and payload.project_id:
        proj = db.query(Project).filter_by(id=payload.project_id).first()
        if proj:
            resolved_cid = proj.channel_id
    ref_paths: list[str] = []
    if payload.reference_image_paths:
        ref_paths = [p for p in payload.reference_image_paths if p and Path(p).exists()][:5]
    if resolved_cid:
        from app.brain_service import get_assets_readiness, get_or_seed_channel_brain, normalize_ai_routing

        brain = get_or_seed_channel_brain(db, resolved_cid)
        if payload.stage:
            stage_route = normalize_ai_routing(brain.ai_routing).get(payload.stage, {})
        if payload.attach_approved_refs and not ref_paths:
            readiness = get_assets_readiness(db, resolved_cid)
            ref_paths = [
                str(a["abs_path"])
                for a in (readiness.get("approved_visual_assets") or [])
                if a.get("abs_path") and Path(str(a["abs_path"])).exists()
            ][:5]

    primary_account = (
        payload.account_key.strip()
        if payload.account_key and payload.account_key.strip()
        else (str(stage_route.get("primary_account") or "").strip() or None)
    )
    fallback_account = str(stage_route.get("fallback_account") or "").strip() or None
    configured_fallbacks = [
        svc for svc in (stage_route.get("fallback") or []) if svc in adapters
    ]
    default_fallback_chain = {"gemini": ["chatgpt"], "claude": ["chatgpt"], "chatgpt": ["gemini"]}
    fallback_services = configured_fallbacks if stage_route else default_fallback_chain.get(payload.service_key, [])

    idem = f"intel:{payload.service_key}:{hash(payload.prompt_text)}"
    task = AgentTask(
        project_id=payload.project_id,
        agent_role=f"{payload.service_key.capitalize()} Browser Agent",
        adapter=f"{payload.service_key}_browser_adapter",
        task_type=f"{payload.service_key}_prompt",
        idempotency_key=f"{idem}:{_utcnow().strftime('%Y%m%d%H%M%S%f')}",
        status="RUNNING",
        started_at=_utcnow(),
        payload={
            "service_key": payload.service_key,
            "account_key": primary_account,
            "stage": payload.stage,
            "fallback_services": fallback_services,
            "fallback_account": fallback_account,
        },
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    from app.ai_contract import ensure_outbound_json_contract

    stage_contract_map = {
        "creative": "creative_director_ideas",
        "script": "claude_production_packet",
        "seo": "seo_package",
    }
    expected_contract = (
        payload.expected_stage_contract.strip()
        if (payload.expected_stage_contract and payload.expected_stage_contract.strip())
        else stage_contract_map.get((payload.stage or "").strip().lower())
    )
    outbound_prompt = (
        ensure_outbound_json_contract(payload.prompt_text, expected_contract)
        if expected_contract
        else payload.prompt_text
    )

    primary_denied: Exception | None = None
    res = None
    try:
        call_kwargs: dict[str, Any] = {"account_key": primary_account}
        if ref_paths:
            call_kwargs["reference_image_paths"] = ref_paths
        if expected_contract:
            call_kwargs["expected_stage_contract"] = expected_contract
        res = adapters[payload.service_key](outbound_prompt, **call_kwargs)
    except AccountAccessDenied as exc:
        if not (payload.auto_fallback and (fallback_services or fallback_account)):
            task.status = "FAILED"
            task.error_message = str(exc)
            task.finished_at = _utcnow()
            db.commit()
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        primary_denied = exc
    except Exception as exc:  # noqa: BLE001
        task.status = "FAILED"
        task.error_message = str(exc)
        task.finished_at = _utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    used_service = payload.service_key
    used_account = (
        (res.data or {}).get("account_key")
        if res is not None and isinstance(res.data, dict)
        else primary_account
    ) or primary_account
    # Never auto-switch away if EXTRACTION_TIMEOUT happened while AI had already started streaming!
    started_streaming = bool(
        res is not None
        and isinstance(res.data, dict)
        and res.data.get("started_streaming")
    )
    should_try_fallback = payload.auto_fallback and (
        primary_denied is not None
        or (
            res is not None
            and res.status == "PAUSED_FOR_HUMAN"
            and (
                res.pause_reason in ("LIMIT_REACHED", "SITE_ERROR", "LOGIN_REQUIRED", "CHALLENGE_DETECTED", "UI_CHANGED")
                or (res.pause_reason == "EXTRACTION_TIMEOUT" and not started_streaming)
            )
        )
    )
    fallback_attempts_tried: list[dict[str, Any]] = []
    if should_try_fallback:
        # Smart Fallback Order:
        # 1. Try fallback AI service(s) on the SAME account first (no browser restart!)
        # 2. On limit/error (or if same-account fallbacks fail), try fallback_account (primary service first, then fallbacks)
        fallback_attempts: list[tuple[str, str | None]] = []
        if primary_denied is None:
            for alt_service in fallback_services:
                if alt_service != payload.service_key:
                    fallback_attempts.append((alt_service, primary_account))
        if fallback_account and fallback_account != primary_account:
            fallback_attempts.append((payload.service_key, fallback_account))
            for alt_service in fallback_services:
                fallback_attempts.append((alt_service, fallback_account))
        elif not fallback_account:
            for alt_service in fallback_services:
                if (alt_service, None) not in fallback_attempts and alt_service != payload.service_key:
                    fallback_attempts.append((alt_service, None))

        seen_pairs: set[tuple[str, str | None]] = set()
        for alt_service, alt_account in fallback_attempts:
            pair = (alt_service, alt_account)
            if pair in seen_pairs or pair == (payload.service_key, primary_account):
                continue
            seen_pairs.add(pair)
            try:
                fb_kwargs: dict[str, Any] = {"account_key": alt_account}
                if ref_paths:
                    fb_kwargs["reference_image_paths"] = ref_paths
                if expected_contract:
                    fb_kwargs["expected_stage_contract"] = expected_contract
                alt_res = adapters[alt_service](outbound_prompt, **fb_kwargs)
            except AccountAccessDenied:
                fallback_attempts_tried.append({"service": alt_service, "account": alt_account, "status": "ACCESS_DENIED"})
                continue
            except Exception:  # noqa: BLE001
                fallback_attempts_tried.append({"service": alt_service, "account": alt_account, "status": "ERROR"})
                continue
            fallback_attempts_tried.append(
                {
                    "service": alt_service,
                    "account": alt_account,
                    "status": alt_res.status,
                    "pause_reason": alt_res.pause_reason,
                }
            )
            pause_tag = "ACCESS_DENIED" if primary_denied else (res.pause_reason if res else "ERROR")
            db.add(
                AgentLog(
                    task_id=task.id,
                    project_id=payload.project_id,
                    level="INFO",
                    adapter=f"{alt_service}_browser_adapter",
                    message=(
                        f"Smart fallback {payload.service_key} ({pause_tag}) → "
                        f"{alt_service} (account={alt_account or 'default'}): {alt_res.status}."
                    ),
                )
            )
            if alt_res.status == "SUCCEEDED" or res is None:
                res = alt_res
                used_service = alt_service
                used_account = (
                    (alt_res.data or {}).get("account_key")
                    if isinstance(alt_res.data, dict)
                    else alt_account
                ) or alt_account
                if alt_res.status == "SUCCEEDED":
                    break

    if res is None:
        task.status = "FAILED"
        task.error_message = str(primary_denied or "No fallback succeeded.")
        task.finished_at = _utcnow()
        db.commit()
        raise HTTPException(status_code=403, detail=task.error_message)

    raw_output = ""
    if isinstance(res.data, dict):
        raw_output = str(
            res.data.get("output_text")
            or res.data.get("raw_text")
            or res.data.get("response_text")
            or res.data.get("response")
            or res.data.get("text")
            or ""
        )
    summary = summarize_output(raw_output or res.message)
    result_data = dict(res.data or {})
    result_data["summary"] = summary
    result_data["used_service"] = used_service
    result_data["used_account"] = used_account
    result_data["fallback_triggered"] = (used_service != payload.service_key) or (
        used_account is not None and primary_account is not None and used_account != primary_account
    )
    if fallback_attempts_tried:
        result_data["fallback_attempts"] = fallback_attempts_tried

    task.status = res.status
    task.pause_reason = res.pause_reason
    task.external_url = res.external_url
    task.screenshot_path = res.screenshot_path
    task.result = result_data
    task.error_message = None if res.status == "SUCCEEDED" else res.message
    task.finished_at = _utcnow() if res.status == "SUCCEEDED" else None
    db.add(
        AgentLog(
            task_id=task.id,
            project_id=payload.project_id,
            level="INFO" if res.status == "SUCCEEDED" else "WARNING",
            adapter=task.adapter,
            message=res.message,
            screenshot_path=res.screenshot_path,
        )
    )
    db.commit()
    return {
        "task_id": task.id,
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "summary": summary,
        "data": result_data,
    }
