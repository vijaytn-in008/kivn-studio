"""Prompt 6 — YouTube Channel Identity, Setup Guide & Publishing API.

MANDATORY SAFETY RULE:
- Uploads always default to `private` / draft.
- Switching visibility to `public` or advancing `UPLOAD_READY -> PUBLISHED`
  requires explicit human confirmation (`confirm_public=True` AND exact phrase
  `"PUBLISH PUBLIC"`).
"""
from __future__ import annotations

import json
import re
import subprocess
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.adapters.youtube_studio.adapter import prepare_private_draft_upload
from app.browser.runtime import AccountAccessDenied
from app.config import settings
from app.db import get_db
from app.models import (
    AgentLog,
    AppSetting,
    Asset,
    Channel,
    EditingProject,
    GeneratedClip,
    Project,
    PublishingRecord,
    ScriptVersion,
)
from app.workflow import WorkflowError, advance_project, record_approval

router = APIRouter(prefix="/api/publishing", tags=["publishing"])

ALLOWED_THUMB_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

IDENTITY_DIRECTIONS: list[dict[str, Any]] = [
    {
        "id": "clear_form_coach",
        "recommended": True,
        "label": "Direction A — Clear Form Lab (Recommended)",
        "name_ideas": ["Calkith Form Lab", "Daily Form Check", "Zero-Gear Form"],
        "handle_ideas": ["@calkithform", "@dailyformcheck", "@zerogearform"],
        "audience_positioning": "Complete beginners training at home with zero equipment who want safe, crystal-clear form cues without gym hype.",
        "short_description": "Beginner-friendly, no-equipment calisthenics form checks in under 60 seconds.",
        "about_description": (
            "Simple, honest, no-equipment calisthenics for beginners training at home. "
            "Every Short tackles one common movement problem with clear progressions and safety-first form cues. "
            "No extreme challenges, no medical claims, no gear required — just consistent basics."
        ),
        "profile_image_concept": "Minimalist geometric emblem (clean matte charcoal square with subtle ivory/ice-blue line figure silhouette, readable at 48px mobile size).",
        "banner_concept": "Clean dark graphite horizontal strip featuring channel name in bold sans-serif + tagline 'No Equipment • Beginner Form • Home Calisthenics'.",
        "visual_identity": "Dark matte athletic studio, soft natural daylight, neutral grey mat, concise high-contrast captions.",
        "content_pillars": ["Single-Exercise Form Fixes", "Beginner Progressions (Wall → Incline → Floor)", "Common Setup Mistakes", "5-Minute Zero-Gear Routines"],
        "tone_of_voice": "Calm, practical, safety-first, encouraging, zero hype.",
        "example_titles": [
            "Why Your First Push-Up Hurts Your Wrists (3 Setup Fixes)",
            "Can't Do 1 Push-Up? Start With This Angle",
            "Wall Sit Mistake Beginners Miss in 10 Seconds",
        ],
        "why_recommended": "Strongest clarity and long-term trust for beginners; easiest to keep visually consistent with Google Flow and reusable reference profiles.",
    },
    {
        "id": "thirty_day_builder",
        "recommended": False,
        "label": "Direction B — Consistency Blueprint",
        "name_ideas": ["First Rep Daily", "Home Strength Path", "Calkith Basics"],
        "handle_ideas": ["@firstrepdaily", "@homestrengthpath", "@calkithbasics"],
        "audience_positioning": "Busy people restarting fitness who want tiny daily no-equipment habit wins.",
        "short_description": "Tiny daily bodyweight habits to build your first consistent routine at home.",
        "about_description": "Practical bodyweight basics designed for busy beginners who want simple daily habits without equipment or overwhelm.",
        "profile_image_concept": "Minimal circular progress ring icon with bold '1' mark in center.",
        "banner_concept": "Three-step progression visual strip: 'Start Small → Learn Form → Build Strength'.",
        "visual_identity": "Warm minimalist home corner, bright daylight, calm editorial typography.",
        "content_pillars": ["First-Rep Milestones", "Habit Building", "Micro-Workouts", "Recovery Basics"],
        "tone_of_voice": "Supportive, steady, relatable, non-judgmental.",
        "example_titles": [
            "The 2-Minute Daily Floor Routine for Total Beginners",
            "How to Build Your First Real Push-Up Without Equipment",
            "Stop Doing Random Workouts — Try This 3-Move Pattern",
        ],
        "why_recommended": "Great for retention series, though slightly broader than single-fix educational Shorts.",
    },
    {
        "id": "visual_breakdown",
        "recommended": False,
        "label": "Direction C — Quick Visual Mechanics",
        "name_ideas": ["Bodyweight Breakdown", "Move Clear", "Form Side-by-Side"],
        "handle_ideas": ["@bodyweightbreakdown", "@moveclear", "@formsidebyside"],
        "audience_positioning": "Visual learners who understand exercises fastest through clean side-by-side 'don't vs do' comparisons.",
        "short_description": "Side-by-side visual comparisons of common beginner bodyweight mistakes.",
        "about_description": "Visual side-by-side breakdowns showing simple setup tweaks that make bodyweight training feel safer and smoother at home.",
        "profile_image_concept": "Split-screen icon showing subtle misalignment vs clean straight line.",
        "banner_concept": "Clean comparison frame layout: 'Common Mistake | Simple Adjustment'.",
        "visual_identity": "High-contrast studio backdrop, clean vector arrow overlays added in FFmpeg.",
        "content_pillars": ["Wrong vs Right Comparisons", "Joint Alignment Checks", "Tempo & Control", "Breathing Basics"],
        "tone_of_voice": "Crisp, analytical, direct, concise.",
        "example_titles": [
            "Plank Form: Hips Too High vs Neutral Line",
            "Air Squat Heel Lift — Quick Ankle & Stance Check",
            "Elbow Flare in Push-Ups: Side-by-Side Comparison",
        ],
        "why_recommended": "Strong visual hook potential, though side-by-side clips require stricter consistency checks in Google Flow QA.",
    },
]

CHANNEL_SETUP_CHECKLIST = [
    "Create or select the YouTube channel inside your linked YT Channel Chromium profile.",
    "Set the final approved channel name and handle.",
    "Upload profile image (800×800 PNG/JPG, legible at small mobile size).",
    "Upload channel banner (2560×1440 PNG, key text inside central safe area).",
    "Paste the approved About description and contact email (optional, never invent personal details).",
    "Configure default upload privacy to Private and declare audience status accurately.",
    "Organize homepage sections once first 2–3 Shorts are published.",
    "Check channel appearance on both desktop and mobile previews.",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_or_create_pub(db: Session, project_id: int) -> PublishingRecord:
    row = db.query(PublishingRecord).filter_by(project_id=project_id).first()
    if not row:
        project = db.query(Project).filter_by(id=project_id).first()
        row = PublishingRecord(
            project_id=project_id,
            title=project.title if project else "",
            description="",
            tags=[],
            visibility="private",
            upload_status="DRAFT",
            seo_approved=False,
            public_publish_approved=False,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


class PublishUpdateIn(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    playlist: str | None = None
    audience_declaration: str | None = None
    synthetic_content_disclosed: bool | None = None
    visibility: str | None = None


class ApprovePublicIn(BaseModel):
    confirm_public: bool = False
    confirmation_phrase: str = ""
    notes: str = ""


@router.get("/identity-directions")
def get_identity_directions():
    return {
        "niche": "Beginner-friendly, no-equipment calisthenics",
        "directions": IDENTITY_DIRECTIONS,
        "setup_checklist": CHANNEL_SETUP_CHECKLIST,
        "note": "Review and approve your preferred direction before making any account changes on YouTube.",
    }


@router.get("/projects/{project_id}")
def get_project_publishing(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    row = _get_or_create_pub(db, project_id)
    edit = db.query(EditingProject).filter_by(project_id=project_id).first()
    owner_key = (channel.visual_identity or {}).get("owner_account_key") if channel else None
    attr_count = (
        db.query(Asset)
        .filter(
            Asset.channel_id == project.channel_id,
            Asset.asset_type.in_(["stock_footage", "reference_clip"]),
        )
        .count()
    )
    extra_row = db.query(AppSetting).filter_by(key=f"seo_extra:{project_id}").first()
    extra = dict(extra_row.value or {}) if extra_row and isinstance(extra_row.value, dict) else {}
    return {
        "id": row.id,
        "project_id": project_id,
        "project_stage": project.stage,
        "project_format": project.format,
        "channel_name": channel.name if channel else "",
        "linked_account_key": owner_key,
        "available_attributions": attr_count,
        "has_rendered_video": bool(edit and edit.output_path and (settings.data_dir / edit.output_path).exists()),
        "rendered_video_path": edit.output_path if edit else None,
        "title": row.title,
        "description": row.description,
        "tags": row.tags or [],
        "thumbnail_path": row.thumbnail_path,
        "thumbnail_concept": extra.get("thumbnail_concept", ""),
        "thumbnail_prompt": extra.get("thumbnail_prompt", ""),
        "playlist": row.playlist,
        "audience_declaration": row.audience_declaration,
        "visibility": row.visibility,
        "upload_status": row.upload_status,
        "youtube_video_url": row.youtube_video_url,
        "seo_approved": row.seo_approved,
        "synthetic_content_disclosed": bool(row.synthetic_content_disclosed),
        "public_publish_approved": row.public_publish_approved,
    }


@router.post("/projects/{project_id}/seo-prompt")
def build_seo_prompt(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    ratio = "16:9 widescreen" if project.format == "long" else "Vertical 9:16"
    prompt = f"""Prepare YouTube SEO, packaging metadata & an AI thumbnail prompt for this {channel.niche if channel else 'beginner calisthenics'} {project.format}.

- **Working Title:** {project.title}
- **Hook:** {script.hook if script else ''}
- **Narration:** {script.narration if script else ''}

### Rules
- Clear, mobile-friendly, honest title (~50-55 chars, no clickbait or medical/guaranteed claims).
- Concise description with practical summary, brief safety note, and 3-5 relevant hashtags.
- Relevant tags only (no keyword stuffing).
- Include BOTH a short `thumbnail_concept` AND a ready-to-paste `thumbnail_prompt` for Google Flow / Nano Banana ({ratio}, dark matte obsidian studio #090A0C, athletic faceless figure demonstrating the key cue, NO text/watermarks in image).

Return STRICT JSON:
```json
{{
  "title": "...",
  "description": "...",
  "tags": ["calisthenics", "beginner workout"],
  "playlist": "Beginner Form Fixes",
  "thumbnail_concept": "...",
  "thumbnail_prompt": "..."
}}
```
"""
    from app.ai_contract import ensure_outbound_json_contract

    prompt = ensure_outbound_json_contract(prompt, "seo_package")
    return {"prompt": prompt, "target_service": "chatgpt"}


class SeoImportIn(BaseModel):
    raw_json: str


@router.post("/projects/{project_id}/import-seo")
def import_seo_package(project_id: int, payload: SeoImportIn, db: Session = Depends(get_db)):
    """Parse SEO + thumbnail_prompt JSON (from ChatGPT/Gemini/Claude) and apply directly to Publishing."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    raw = (payload.raw_json or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    candidate = fence.group(1) if fence else raw
    if not candidate.startswith("{") and "{" in candidate and "}" in candidate:
        candidate = candidate[candidate.find("{") : candidate.rfind("}") + 1]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid SEO JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="SEO JSON must be an object.")

    row = _get_or_create_pub(db, project_id)
    if parsed.get("title"):
        row.title = str(parsed["title"]).strip()[:200]
    if parsed.get("description") is not None:
        row.description = str(parsed["description"]).strip()
    if isinstance(parsed.get("tags"), list):
        row.tags = [str(t).strip() for t in parsed["tags"] if str(t).strip()]
    if parsed.get("playlist"):
        row.playlist = str(parsed["playlist"]).strip()[:160]

    extra_key = f"seo_extra:{project_id}"
    extra_row = db.query(AppSetting).filter_by(key=extra_key).first()
    extra_val = dict(extra_row.value or {}) if extra_row and isinstance(extra_row.value, dict) else {}
    if parsed.get("thumbnail_concept"):
        extra_val["thumbnail_concept"] = str(parsed["thumbnail_concept"]).strip()
    thumb_prompt = str(parsed.get("thumbnail_prompt") or parsed.get("thumbnail_concept") or "").strip()
    if thumb_prompt:
        extra_val["thumbnail_prompt"] = thumb_prompt
    if not extra_row:
        db.add(AppSetting(key=extra_key, value=extra_val, description=f"SEO thumbnail prompt for project {project_id}"))
    else:
        extra_row.value = extra_val

    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="seo_agent",
            message=f"Imported SEO metadata & thumbnail prompt for Project #{project_id} ('{row.title[:50]}').",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)


@router.post("/projects/{project_id}/revert-to-upload-ready")
def revert_publish_to_upload_ready(project_id: int, db: Session = Depends(get_db)):
    """Revert a PUBLISHED project back to UPLOAD_READY so the user can re-approve or republish."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.stage not in ("PUBLISHED", "ANALYTICS_MONITORING"):
        raise HTTPException(
            status_code=409,
            detail=f"Can only revert from PUBLISHED or ANALYTICS_MONITORING (currently {project.stage}).",
        )
    row = _get_or_create_pub(db, project_id)
    row.public_publish_approved = False
    row.visibility = "private"
    row.upload_status = "REVERTED_FOR_REPUBLISH"
    old_stage = project.stage
    project.stage = "UPLOAD_READY"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Reverted project from {old_stage} back to UPLOAD_READY for re-approval/republish.",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)



@router.put("/projects/{project_id}")
def update_publishing_metadata(project_id: int, payload: PublishUpdateIn, db: Session = Depends(get_db)):
    row = _get_or_create_pub(db, project_id)
    if payload.visibility is not None:
        if payload.visibility == "public" and not row.public_publish_approved:
            raise HTTPException(
                status_code=409,
                detail="Public visibility is blocked until you explicitly sign the Public Publish Approval gate.",
            )
        if payload.visibility not in ("private", "unlisted", "scheduled", "public"):
            raise HTTPException(status_code=400, detail="Invalid visibility value.")
        row.visibility = payload.visibility
    if payload.title is not None:
        row.title = payload.title.strip()
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.tags is not None:
        row.tags = [t.strip() for t in payload.tags if t.strip()]
    if payload.playlist is not None:
        row.playlist = payload.playlist.strip() or None
    if payload.audience_declaration is not None:
        row.audience_declaration = payload.audience_declaration
    if payload.synthetic_content_disclosed is not None:
        row.synthetic_content_disclosed = bool(payload.synthetic_content_disclosed)
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Publishing SEO / disclosure updated")
    db.commit()
    return get_project_publishing(project_id, db)


@router.post("/projects/{project_id}/revert-to-upload-ready")
def revert_publish_to_upload_ready(project_id: int, db: Session = Depends(get_db)):
    """Revert a PUBLISHED project back to UPLOAD_READY so the user can re-approve or republish."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.stage not in ("PUBLISHED", "ANALYTICS_MONITORING"):
        raise HTTPException(
            status_code=409,
            detail=f"Can only revert from PUBLISHED or ANALYTICS_MONITORING (currently {project.stage}).",
        )
    row = _get_or_create_pub(db, project_id)
    row.public_publish_approved = False
    row.visibility = "private"
    row.upload_status = "REVERTED_FOR_REPUBLISH"
    old_stage = project.stage
    project.stage = "UPLOAD_READY"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Reverted project from {old_stage} back to UPLOAD_READY for re-approval/republish.",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)



@router.post("/projects/{project_id}/upload-thumbnail", status_code=201)
async def upload_thumbnail(
    project_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_THUMB_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported image format '{ext}'.")
    folder = settings.data_dir / "projects" / str(project_id) / "thumbnails"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(file.filename or "thumb.png").name)
    dest = folder / f"thumb_{_utcnow().strftime('%Y%m%d_%H%M%S')}_{safe}"
    dest.write_bytes(await file.read())
    row = _get_or_create_pub(db, project_id)
    row.thumbnail_path = str(dest.relative_to(settings.data_dir))
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Uploaded new thumbnail")
    db.commit()
    return {"thumbnail_path": row.thumbnail_path}


@router.post("/projects/{project_id}/generate-thumbnail", status_code=201)
def generate_thumbnail_draft(project_id: int, db: Session = Depends(get_db)):
    """Extract a clean keyframe via FFmpeg and composite title + approved channel logo via Pillow."""
    from PIL import Image, ImageDraw, ImageFont

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_pub(db, project_id)
    edit = db.query(EditingProject).filter_by(project_id=project_id).first()

    source_video: Path | None = None
    if edit and edit.output_path:
        cand = (settings.data_dir / edit.output_path).resolve()
        if cand.exists():
            source_video = cand
    if not source_video:
        clip = (
            db.query(GeneratedClip)
            .filter_by(project_id=project_id, verified=True)
            .order_by(GeneratedClip.id.asc())
            .first()
        )
        if clip and clip.file_path:
            cand = (settings.data_dir / clip.file_path).resolve()
            if cand.exists():
                source_video = cand

    folder = settings.data_dir / "projects" / str(project_id) / "thumbnails"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    dest = folder / f"auto_thumb_{_utcnow().strftime('%Y%m%d_%H%M%S')}.png"
    raw_frame = folder / "_tmp_keyframe.png"

    is_vertical = project.format == "short"
    target_w, target_h = (720, 1280) if is_vertical else (1280, 720)
    base_img: Image.Image

    if source_video:
        extracted = False
        for seek in ("1.0", "0.2", "0"):
            proc = subprocess.run(
                ["ffmpeg", "-y", "-ss", seek, "-i", str(source_video), "-frames:v", "1", str(raw_frame)],
                capture_output=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and raw_frame.exists() and raw_frame.stat().st_size > 0:
                extracted = True
                break
        if extracted:
            with Image.open(raw_frame) as im:
                base_img = im.convert("RGBA").resize((target_w, target_h), Image.Resampling.LANCZOS)
            raw_frame.unlink(missing_ok=True)
        else:
            raw_frame.unlink(missing_ok=True)
            base_img = Image.new("RGBA", (target_w, target_h), (16, 18, 22, 255))
    else:
        base_img = Image.new("RGBA", (target_w, target_h), (16, 18, 22, 255))

    # Subtle obsidian gradient scrim at bottom for high-contrast legible title
    overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    scrim_top = int(target_h * 0.45)
    for y in range(scrim_top, target_h):
        alpha = int(220 * ((y - scrim_top) / max(1, target_h - scrim_top)))
        odraw.line([(0, y), (target_w, y)], fill=(9, 10, 12, alpha))

    # Accent bar + title
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    sub_font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    title_size = 54 if is_vertical else 58
    try:
        title_font = ImageFont.truetype(font_path, title_size)
        sub_font = ImageFont.truetype(sub_font_path, 26)
    except OSError:
        title_font = ImageFont.load_default()
        sub_font = ImageFont.load_default()

    title_text = (row.title or project.title or "Kivn Studio").strip()
    wrap_chars = 18 if is_vertical else 28
    lines = textwrap.wrap(title_text, width=wrap_chars)[:4]

    pad_x = 52
    line_h = int(title_size * 1.18)
    block_h = len(lines) * line_h
    start_y = target_h - block_h - 110
    odraw.rectangle([pad_x, start_y - 26, pad_x + 88, start_y - 18], fill=(130, 153, 181, 255))

    for i, line in enumerate(lines):
        y = start_y + i * line_h
        odraw.text((pad_x + 2, y + 3), line, font=title_font, fill=(9, 10, 12, 230))
        odraw.text((pad_x, y), line, font=title_font, fill=(241, 240, 237, 255))

    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    if channel:
        odraw.text((pad_x, target_h - 72), channel.name.upper(), font=sub_font, fill=(185, 190, 199, 235))

    composed = Image.alpha_composite(base_img, overlay)

    # Composite approved channel logo if present
    used_logo = False
    logo_asset = (
        db.query(Asset)
        .filter_by(channel_id=project.channel_id, asset_type="channel_logo", reusable=True, approval_status="APPROVED")
        .order_by(Asset.id.desc())
        .first()
    )
    if logo_asset and logo_asset.file_path:
        lpath = (settings.data_dir / logo_asset.file_path).resolve()
        if lpath.exists() and lpath.suffix.lower() in ALLOWED_THUMB_EXTS:
            try:
                with Image.open(lpath) as lim:
                    logo = lim.convert("RGBA")
                    max_lw = int(target_w * 0.16)
                    if logo.width > max_lw:
                        ratio = max_lw / float(logo.width)
                        logo = logo.resize((max_lw, max(1, int(logo.height * ratio))), Image.Resampling.LANCZOS)
                    composed.alpha_composite(logo, (target_w - logo.width - 36, 36))
                    used_logo = True
            except Exception:  # noqa: BLE001
                pass

    composed.convert("RGB").save(dest, format="PNG")
    row.thumbnail_path = str(dest.relative_to(settings.data_dir))
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Regenerated thumbnail draft")
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="thumbnail_generator",
            message=f"Generated draft thumbnail ({target_w}×{target_h}, used_logo={used_logo}, source={'video' if source_video else 'obsidian_card'}).",
        )
    )
    db.commit()
    return {
        "thumbnail_path": row.thumbnail_path,
        "width": target_w,
        "height": target_h,
        "used_logo": used_logo,
        "source_video": str(source_video.relative_to(settings.data_dir)) if source_video else None,
    }


@router.post("/projects/{project_id}/append-attribution")
def append_attribution_and_disclaimer(project_id: int, db: Session = Depends(get_db)):
    """Append an honest commentary disclaimer + credits for stock footage / reference clips into description."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_pub(db, project_id)
    assets = (
        db.query(Asset)
        .filter(
            Asset.channel_id == project.channel_id,
            Asset.asset_type.in_(["stock_footage", "reference_clip"]),
        )
        .order_by(Asset.id.asc())
        .all()
    )

    lines = [
        "",
        "---",
        "DISCLAIMER & ATTRIBUTION",
        "This video is for educational and commentary purposes only. It is not medical advice — stop immediately if you feel sharp pain.",
        "Any brief third-party reference excerpts are used for commentary/analysis; all rights remain with their respective owners.",
    ]
    credits: list[str] = []
    for a in assets:
        rel = a.relations or {}
        src = str(rel.get("source_url") or "").strip()
        lic = str(rel.get("license_type") or a.asset_type).strip()
        credits.append(f"- {a.name} ({lic}){f' — {src}' if src else ''}")
    if credits:
        lines.append("")
        lines.append("Visual & Clip Credits:")
        lines.extend(credits)

    block = "\n".join(lines)
    current = (row.description or "").strip()
    if "DISCLAIMER & ATTRIBUTION" not in current:
        row.description = (current + "\n" + block).strip()
        db.commit()
        appended = True
    else:
        appended = False

    return {
        "appended": appended,
        "credits_count": len(credits),
        "description": row.description,
        "note": "Reminder: a disclaimer supports transparency & attribution, but does not legally guarantee Fair Use or prevent Content ID claims. Keep clips brief, transformative, and verify rights.",
    }


@router.get("/projects/{project_id}/thumbnail")
def serve_thumbnail(project_id: int, db: Session = Depends(get_db)):
    row = db.query(PublishingRecord).filter_by(project_id=project_id).first()
    if not row or not row.thumbnail_path:
        raise HTTPException(status_code=404, detail="No thumbnail uploaded.")
    resolved = (settings.data_dir / row.thumbnail_path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Thumbnail missing on disk.")
    return FileResponse(
        str(resolved),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


@router.delete("/projects/{project_id}/thumbnail")
def delete_thumbnail(project_id: int, db: Session = Depends(get_db)):
    """Remove the uploaded thumbnail file safely inside storage/ and reopen Gate 2."""
    row = _get_or_create_pub(db, project_id)
    old_path = row.thumbnail_path or ""
    file_deleted = False
    if old_path:
        resolved = (settings.data_dir / old_path).resolve()
        if settings.data_dir.resolve() in resolved.parents and resolved.exists():
            resolved.unlink(missing_ok=True)
            file_deleted = True
    row.thumbnail_path = ""
    from app.packet_service import reopen_gate_on_edit

    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Deleted uploaded thumbnail")
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Deleted thumbnail ({old_path or 'none'}, file_deleted={file_deleted}).",
        )
    )
    db.commit()
    return {"deleted": True, "file_deleted": file_deleted, **get_project_publishing(project_id, db)}


@router.post("/projects/{project_id}/approve-seo")
def approve_seo_package(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_pub(db, project_id)
    if not row.title.strip():
        raise HTTPException(status_code=400, detail="Title is required before approving SEO packaging.")
    row.seo_approved = True
    row.visibility = "private"  # Always lock to private draft!
    db.commit()
    if project.stage == "SEO_READY":
        try:
            record_approval(db, project, to_stage="UPLOAD_READY", approved_by="human", notes="SEO & metadata approved.")
            advance_project(db, project, target_stage="UPLOAD_READY", actor="human")
        except WorkflowError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    return get_project_publishing(project_id, db)


@router.post("/projects/{project_id}/revert-to-upload-ready")
def revert_publish_to_upload_ready(project_id: int, db: Session = Depends(get_db)):
    """Revert a PUBLISHED project back to UPLOAD_READY so the user can re-approve or republish."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.stage not in ("PUBLISHED", "ANALYTICS_MONITORING"):
        raise HTTPException(
            status_code=409,
            detail=f"Can only revert from PUBLISHED or ANALYTICS_MONITORING (currently {project.stage}).",
        )
    row = _get_or_create_pub(db, project_id)
    row.public_publish_approved = False
    row.visibility = "private"
    row.upload_status = "REVERTED_FOR_REPUBLISH"
    old_stage = project.stage
    project.stage = "UPLOAD_READY"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Reverted project from {old_stage} back to UPLOAD_READY for re-approval/republish.",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)



@router.post("/projects/{project_id}/export-upload-pack")
def export_upload_pack(project_id: int, db: Session = Depends(get_db)):
    data = get_project_publishing(project_id, db)
    folder = settings.data_dir / "projects" / str(project_id) / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    md_path = folder / "youtube_upload_pack.md"
    json_path = folder / "youtube_upload_pack.json"
    md = (
        f"# YouTube Upload Pack — Project #{project_id}\n\n"
        f"- **Channel:** {data['channel_name']} (Linked account: `{data['linked_account_key'] or 'UNLINKED'}`)\n"
        f"- **Visibility (SAFE DEFAULT):** `private` (Do NOT publish publicly without explicit approval!)\n"
        f"- **Rendered Video:** `{data['rendered_video_path'] or 'not rendered yet'}`\n"
        f"- **Thumbnail:** `{data['thumbnail_path'] or 'none'}`\n"
        f"- **Playlist:** {data['playlist'] or 'none'}\n"
        f"- **Audience Declaration:** {data['audience_declaration']}\n\n"
        f"## Title\n{data['title']}\n\n"
        f"## Description\n{data['description']}\n\n"
        f"## Tags\n{', '.join(data['tags'])}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {
        "md_path": str(md_path.relative_to(settings.data_dir)),
        "json_path": str(json_path.relative_to(settings.data_dir)),
    }


@router.post("/projects/{project_id}/prepare-draft-upload")
def prepare_draft_in_studio(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    from app.brain_service import get_or_seed_channel_brain, normalize_ai_routing

    brain = get_or_seed_channel_brain(db, project.channel_id)
    yt_route = normalize_ai_routing(brain.ai_routing).get("youtube", {})
    owner_key = (
        str(yt_route.get("primary_account") or "").strip()
        or ((channel.visual_identity or {}).get("owner_account_key") if channel else None)
    )
    if not owner_key:
        raise HTTPException(
            status_code=409,
            detail=f"Channel '{channel.name if channel else project.channel_id}' has no linked YT account yet. Link one in Channel Brain → Routing or Settings → Channels.",
        )

    row = _get_or_create_pub(db, project_id)
    edit = db.query(EditingProject).filter_by(project_id=project_id).first()
    video_path = (settings.data_dir / edit.output_path).resolve() if (edit and edit.output_path) else None
    thumb_path = (settings.data_dir / row.thumbnail_path).resolve() if row.thumbnail_path else None
    try:
        res = prepare_private_draft_upload(
            video_path=video_path,
            account_key=owner_key,
            title=row.title or project.title,
            description=row.description or "",
            tags=list(row.tags or []),
            thumbnail_path=thumb_path,
            audience_declaration=row.audience_declaration or "not_made_for_kids",
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if not row.public_publish_approved:
        row.visibility = "private"
    row.upload_status = "DRAFT_PREPARED" if res.data.get("file_attached") else "MANUAL_HANDOFF"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=res.message,
            screenshot_path=res.screenshot_path,
        )
    )
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "data": res.data,
    }


@router.post("/projects/{project_id}/approve-public-publish")
def approve_public_publish(project_id: int, payload: ApprovePublicIn, db: Session = Depends(get_db)):
    if not payload.confirm_public or payload.confirmation_phrase.strip() != "PUBLISH PUBLIC":
        raise HTTPException(
            status_code=409,
            detail="Explicit confirmation required: check confirm_public and type 'PUBLISH PUBLIC' exactly.",
        )
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_pub(db, project_id)
    if project.stage != "UPLOAD_READY":
        raise HTTPException(
            status_code=409,
            detail=f"Project must be in UPLOAD_READY stage before public publish approval (currently {project.stage}).",
        )
    row.public_publish_approved = True
    row.visibility = "public"
    row.upload_status = "APPROVED_FOR_PUBLIC"
    db.commit()
    try:
        record_approval(db, project, to_stage="PUBLISHED", approved_by="human", notes=payload.notes or "Explicitly approved public publishing.")
        advance_project(db, project, target_stage="PUBLISHED", actor="human")
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    return get_project_publishing(project_id, db)


@router.post("/projects/{project_id}/revert-to-upload-ready")
def revert_publish_to_upload_ready(project_id: int, db: Session = Depends(get_db)):
    """Revert a PUBLISHED project back to UPLOAD_READY so the user can re-approve or republish."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.stage not in ("PUBLISHED", "ANALYTICS_MONITORING"):
        raise HTTPException(
            status_code=409,
            detail=f"Can only revert from PUBLISHED or ANALYTICS_MONITORING (currently {project.stage}).",
        )
    row = _get_or_create_pub(db, project_id)
    row.public_publish_approved = False
    row.visibility = "private"
    row.upload_status = "REVERTED_FOR_REPUBLISH"
    old_stage = project.stage
    project.stage = "UPLOAD_READY"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Reverted project from {old_stage} back to UPLOAD_READY for re-approval/republish.",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)


@router.post("/projects/{project_id}/revert-to-upload-ready")
def revert_publish_to_upload_ready(project_id: int, db: Session = Depends(get_db)):
    """Revert a PUBLISHED project back to UPLOAD_READY so the user can re-approve or republish."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if project.stage not in ("PUBLISHED", "ANALYTICS_MONITORING"):
        raise HTTPException(
            status_code=409,
            detail=f"Can only revert from PUBLISHED or ANALYTICS_MONITORING (currently {project.stage}).",
        )
    row = _get_or_create_pub(db, project_id)
    row.public_publish_approved = False
    row.visibility = "private"
    row.upload_status = "REVERTED_FOR_REPUBLISH"
    old_stage = project.stage
    project.stage = "UPLOAD_READY"
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Reverted project from {old_stage} back to UPLOAD_READY for re-approval/republish.",
        )
    )
    db.commit()
    return get_project_publishing(project_id, db)
