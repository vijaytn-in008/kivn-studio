"""Phase 2 — Strictly `channel_id`-Scoped Channel Brain, Domain Library, Voice/Music Kits & Research Importer API."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.research.adapter import fetch_permitted_url
from app.adapters.tts.kokoro_backend import VOICE_CATALOG, synthesize_voiceover
from app.brain_service import (
    assemble_stage_prompt,
    check_asset_cooldown,
    check_idea_repetition,
    decide_memory_event,
    get_assets_readiness,
    get_or_seed_channel_brain,
    normalize_ai_routing,
    normalize_audio_profile,
    normalize_editing_profile,
    normalize_emotions_list,
    normalize_props_library,
    normalize_visual_kit,
    record_asset_usage,
)
from app.config import settings
from app.db import get_db
from app.models import (
    AgentLog,
    Asset,
    BrowserAccount,
    Channel,
    ChannelBrain,
    ChannelMemoryEvent,
    DomainLibraryEntry,
    MusicLibraryTrack,
    ResearchImportBatch,
)
from app.research_importer import (
    RESEARCH_CATEGORIES,
    apply_research_batch,
    extract_text_from_upload,
    preview_research_import,
)
from app.resources import can_start_heavy_job

router = APIRouter(prefix="/api/brain", tags=["channel-brain"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_brain(db: Session, brain: ChannelBrain) -> dict[str, Any]:
    cid = brain.channel_id
    channel = db.query(Channel).filter_by(id=cid).first()
    domain_entries = (
        db.query(DomainLibraryEntry)
        .filter_by(channel_id=cid)
        .order_by(DomainLibraryEntry.category.asc(), DomainLibraryEntry.id.asc())
        .all()
    )
    music_tracks = (
        db.query(MusicLibraryTrack)
        .filter_by(channel_id=cid)
        .order_by(MusicLibraryTrack.id.desc())
        .all()
    )
    memory_events = (
        db.query(ChannelMemoryEvent)
        .filter_by(channel_id=cid)
        .order_by(ChannelMemoryEvent.id.desc())
        .limit(40)
        .all()
    )
    batches = (
        db.query(ResearchImportBatch)
        .filter_by(channel_id=cid)
        .order_by(ResearchImportBatch.id.desc())
        .limit(10)
        .all()
    )
    cooldown = check_asset_cooldown(db, cid)
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    readiness = get_assets_readiness(db, cid)
    visual_asset_types = (
        "character_profile",
        "body_proportions",
        "clothing",
        "environment",
        "lighting",
        "art_direction",
        "recurring_props",
        "visual_identity",
        "reference_image",
        "supporting_image",
        "channel_logo",
    )
    vkit_norm = normalize_visual_kit(
        brain.visual_kit,
        is_calkith=is_calkith,
        channel_name=(channel.name if channel else ""),
    )
    slot_map = dict(vkit_norm.get("uploaded_slot_assets") or {})
    inv_slot = {int(v): str(k) for k, v in slot_map.items() if isinstance(v, int)}
    visual_kit_assets = [
        {
            "id": a.id,
            "asset_uid": a.asset_uid,
            "name": a.name,
            "asset_type": a.asset_type,
            "slot_key": inv_slot.get(a.id, ""),
            "description": a.description,
            "file_path": a.file_path,
            "approval_status": a.approval_status,
            "reusable": a.reusable,
            "url": f"/api/visual/assets/{a.id}/file" if a.file_path else None,
        }
        for a in (
            db.query(Asset)
            .filter(Asset.channel_id == cid, Asset.asset_type.in_(visual_asset_types))
            .order_by(Asset.id.desc())
            .all()
        )
    ]
    accounts = [
        {
            "account_key": a.account_key,
            "display_name": a.display_name,
            "role": a.role,
            "roles": [r.strip() for r in (a.role or "").split(",") if r.strip()],
            "allowed_services": a.allowed_services or [],
            "default_for_services": a.default_for_services or [],
            "status": a.status,
        }
        for a in db.query(BrowserAccount).order_by(BrowserAccount.id.asc()).all()
    ]
    return {
        "channel_id": cid,
        "channel_name": channel.name if channel else "",
        "channel_niche": channel.niche if channel else "",
        "default_format": brain.default_format,
        "visual_mode": brain.visual_mode,
        "review_status": brain.review_status,
        "seeded_notes": brain.seeded_notes,
        "bible": brain.bible or {},
        "visual_kit": normalize_visual_kit(
            brain.visual_kit,
            is_calkith=is_calkith,
            channel_name=(channel.name if channel else ""),
        ),
        "voice_kit": brain.voice_kit or {},
        "editing_profile_json": normalize_editing_profile(brain.editing_profile_json, is_calkith=is_calkith),
        "audio_profile_json": normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=brain.voice_kit),
        "emotions": _serialize_emotions(db, brain, is_calkith=is_calkith),
        "props_library": _serialize_props(db, brain, is_calkith=is_calkith),
        "readiness": readiness,
        "visual_kit_assets": visual_kit_assets,
        "ai_routing": _with_channel_yt_route(brain.ai_routing, channel),
        "accounts": accounts,
        "production_budget": brain.production_budget or {},
        "gate_checklists": brain.gate_checklists or {},
        "domain_library": [
            {
                "id": e.id,
                "channel_id": e.channel_id,
                "name": e.name,
                "category": e.category,
                "cues": e.cues or [],
                "common_mistakes": e.common_mistakes or [],
                "easier_version": e.easier_version,
                "harder_version": e.harder_version,
                "best_angle": e.best_angle,
                "active_muscles": e.active_muscles or [],
                "safety_notes": e.safety_notes,
                "verified": e.verified,
                "review_status": e.review_status,
                "source": e.source,
            }
            for e in domain_entries
        ],
        "music_library": [
            {
                "id": m.id,
                "channel_id": m.channel_id,
                "title": m.title,
                "mood": m.mood,
                "bpm": m.bpm,
                "duration_sec": m.duration_sec,
                "prompt": m.prompt,
                "file_path": m.file_path,
                "plan_note": m.plan_note,
                "approved": m.approved,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in music_tracks
        ],
        "memory": [
            {
                "id": ev.id,
                "channel_id": ev.channel_id,
                "project_id": ev.project_id,
                "event_type": ev.event_type,
                "title": ev.title,
                "hook": ev.hook,
                "topic": ev.topic,
                "reason": ev.reason,
                "proposed_rule": ev.proposed_rule,
                "status": ev.status,
                "source": ev.source,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in memory_events
        ],
        "research_batches": [
            {
                "id": b.id,
                "source_type": b.source_type,
                "source_label": b.source_label,
                "source_date": b.source_date,
                "priority": b.priority,
                "parsed_items": b.parsed_items or [],
                "conflicts": b.conflicts or [],
                "status": b.status,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in batches
        ],
        "cooldown": cooldown,
        "voice_catalog": VOICE_CATALOG,
        "research_categories": [
            {"key": k, "label": lbl, "refresh": ref} for k, lbl, ref in RESEARCH_CATEGORIES
        ],
    }


@router.get("/channels/{channel_id}")
def get_channel_brain(channel_id: int, db: Session = Depends(get_db)):
    try:
        brain = get_or_seed_channel_brain(db, channel_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _serialize_brain(db, brain)


class BrainUpdateIn(BaseModel):
    default_format: str | None = None
    visual_mode: str | None = None
    bible: dict[str, Any] | None = None
    visual_kit: dict[str, Any] | None = None
    voice_kit: dict[str, Any] | None = None
    editing_profile_json: dict[str, Any] | None = None
    audio_profile_json: dict[str, Any] | None = None
    ai_routing: dict[str, Any] | None = None
    production_budget: dict[str, Any] | None = None
    gate_checklists: dict[str, Any] | None = None
    review_status: str | None = None


def _with_channel_yt_route(ai_routing: dict[str, Any] | None, channel: Channel | None) -> dict[str, dict[str, Any]]:
    norm = normalize_ai_routing(ai_routing)
    owner_key = str(((channel.visual_identity if channel else None) or {}).get("owner_account_key") or "").strip()
    if owner_key and not norm.get("youtube", {}).get("primary_account"):
        norm.setdefault("youtube", {"primary": "youtube_studio", "primary_account": "", "fallback": [], "fallback_account": ""})
        norm["youtube"]["primary_account"] = owner_key
    return norm


@router.put("/channels/{channel_id}")
def update_channel_brain(channel_id: int, payload: BrainUpdateIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    if payload.default_format is not None:
        if payload.default_format not in ("short", "long", "mixed"):
            raise HTTPException(status_code=400, detail="default_format must be short, long, or mixed.")
        brain.default_format = payload.default_format
    if payload.visual_mode is not None:
        brain.visual_mode = payload.visual_mode.strip()[:60]
    for field in ("bible", "visual_kit", "voice_kit", "ai_routing", "production_budget", "gate_checklists"):
        val = getattr(payload, field)
        if val is not None:
            if field == "ai_routing":
                val = normalize_ai_routing(val)
                yt_acct = str((val.get("youtube") or {}).get("primary_account") or "").strip()
                if channel and yt_acct:
                    vi = dict(channel.visual_identity or {})
                    if vi.get("owner_account_key") != yt_acct:
                        vi["owner_account_key"] = yt_acct
                        channel.visual_identity = vi
            elif field == "visual_kit":
                val = normalize_visual_kit(
                    val,
                    is_calkith=is_calkith,
                    channel_name=(channel.name if channel else ""),
                )
            setattr(brain, field, val)
    if payload.editing_profile_json is not None:
        brain.editing_profile_json = normalize_editing_profile(payload.editing_profile_json, is_calkith=is_calkith)
    if payload.audio_profile_json is not None:
        norm_aud = normalize_audio_profile(payload.audio_profile_json, fallback_voice_kit=brain.voice_kit)
        brain.audio_profile_json = norm_aud
        vkit = dict(brain.voice_kit or {})
        vkit["voice_id"] = norm_aud["voice_id"]
        vkit["speed"] = norm_aud["base_speed"]
        vkit["pronunciations"] = norm_aud["pronunciations"]
        brain.voice_kit = vkit
    if payload.review_status is not None:
        brain.review_status = payload.review_status
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Updated Channel Brain for channel #{channel_id}."))
    db.commit()
    db.refresh(brain)
    return _serialize_brain(db, brain)


@router.get("/channels/{channel_id}/readiness")
def get_channel_readiness(channel_id: int, db: Session = Depends(get_db)):
    get_or_seed_channel_brain(db, channel_id)
    return get_assets_readiness(db, channel_id)


@router.post("/channels/{channel_id}/visual-assets/upload", status_code=201)
async def upload_visual_kit_asset(
    channel_id: int,
    name: str = Form(...),
    asset_type: str = Form("reference_image"),
    slot_key: str = Form(""),
    description: str = Form(""),
    auto_approve: bool = Form(True),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    raw_bytes = await file.read()
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Visual reference image exceeds 20 MB limit.")
    ext = Path(file.filename or "ref.png").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Only .png, .jpg, .jpeg, .webp images are supported.")

    slug = channel.slug if channel else f"ch_{channel_id}"
    dest_dir = settings.data_dir / "channels" / slug / "visual_kit"
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        dest_dir.chmod(0o700)
    except OSError:
        pass
    uid = f"ASSET-VKIT-{uuid.uuid4().hex[:6].upper()}"
    safe_slot = "".join(c for c in (slot_key or asset_type) if c.isalnum() or c in ("_", "-")).strip() or "ref"
    dest_file = dest_dir / f"{safe_slot}_{uid.lower()}{ext}"
    dest_file.write_bytes(raw_bytes)
    try:
        dest_file.chmod(0o600)
    except OSError:
        pass

    rel_path = str(dest_file.relative_to(settings.data_dir))
    asset = Asset(
        asset_uid=uid,
        channel_id=channel_id,
        name=name.strip(),
        asset_type=asset_type.strip(),
        description=(description.strip() or f"Visual Kit reference ({safe_slot})"),
        file_path=rel_path,
        reusable=True,
        approval_status="APPROVED" if auto_approve else "PENDING_REVIEW",
    )
    db.add(asset)
    db.flush()

    if slot_key.strip():
        vkit = dict(brain.visual_kit or {})
        slot_refs = dict(vkit.get("uploaded_slot_assets") or {})
        slot_refs[slot_key.strip()] = asset.id
        vkit["uploaded_slot_assets"] = slot_refs
        brain.visual_kit = vkit

    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Uploaded Visual Kit asset {uid} ({safe_slot}) for channel #{channel_id}."))
    db.commit()
    db.refresh(asset)
    return {
        "id": asset.id,
        "asset_uid": asset.asset_uid,
        "channel_id": asset.channel_id,
        "name": asset.name,
        "asset_type": asset.asset_type,
        "slot_key": slot_key.strip(),
        "file_path": asset.file_path,
        "approval_status": asset.approval_status,
        "url": f"/api/visual/assets/{asset.id}/file",
        "readiness": get_assets_readiness(db, channel_id),
    }


class VisualAssetUpdateIn(BaseModel):
    name: str | None = None
    asset_type: str | None = None
    slot_key: str | None = None
    description: str | None = None
    approval_status: str | None = None


@router.put("/channels/{channel_id}/visual-assets/{asset_id}")
def update_visual_kit_asset(
    channel_id: int,
    asset_id: int,
    payload: VisualAssetUpdateIn,
    db: Session = Depends(get_db),
):
    brain = get_or_seed_channel_brain(db, channel_id)
    asset = db.query(Asset).filter_by(id=asset_id, channel_id=channel_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Visual Kit asset not found for this channel.")
    if payload.name is not None and payload.name.strip():
        asset.name = payload.name.strip()[:200]
    if payload.asset_type is not None and payload.asset_type.strip():
        asset.asset_type = payload.asset_type.strip()[:60]
    if payload.description is not None:
        asset.description = payload.description.strip()
    if payload.approval_status is not None:
        st = payload.approval_status.strip().upper()
        if st not in ("APPROVED", "PENDING_REVIEW", "REJECTED"):
            raise HTTPException(status_code=400, detail="approval_status must be APPROVED, PENDING_REVIEW, or REJECTED.")
        asset.approval_status = st
    if payload.slot_key is not None:
        vkit = dict(brain.visual_kit or {})
        slot_refs = {k: v for k, v in (vkit.get("uploaded_slot_assets") or {}).items() if v != asset_id}
        if payload.slot_key.strip():
            slot_refs[payload.slot_key.strip()] = asset_id
        vkit["uploaded_slot_assets"] = slot_refs
        brain.visual_kit = vkit
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Updated Visual Kit asset #{asset_id} on channel #{channel_id}."))
    db.commit()
    db.refresh(asset)
    inv_slot = {int(v): str(k) for k, v in ((brain.visual_kit or {}).get("uploaded_slot_assets") or {}).items() if isinstance(v, int)}
    return {
        "id": asset.id,
        "asset_uid": asset.asset_uid,
        "channel_id": asset.channel_id,
        "name": asset.name,
        "asset_type": asset.asset_type,
        "slot_key": inv_slot.get(asset.id, ""),
        "description": asset.description,
        "file_path": asset.file_path,
        "approval_status": asset.approval_status,
        "url": f"/api/visual/assets/{asset.id}/file" if asset.file_path else None,
        "readiness": get_assets_readiness(db, channel_id),
    }


@router.post("/channels/{channel_id}/visual-assets/{asset_id}/replace-file")
async def replace_visual_kit_asset_file(
    channel_id: int,
    asset_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    asset = db.query(Asset).filter_by(id=asset_id, channel_id=channel_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Visual Kit asset not found for this channel.")

    raw_bytes = await file.read()
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Visual reference image exceeds 20 MB limit.")
    ext = Path(file.filename or "ref.png").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Only .png, .jpg, .jpeg, .webp images are supported.")

    old_rel = asset.file_path
    slug = channel.slug if channel else f"ch_{channel_id}"
    dest_dir = settings.data_dir / "channels" / slug / "visual_kit"
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        dest_dir.chmod(0o700)
    except OSError:
        pass
    dest_file = dest_dir / f"vkit_{asset.id}_{uuid.uuid4().hex[:6]}{ext}"
    dest_file.write_bytes(raw_bytes)
    try:
        dest_file.chmod(0o600)
    except OSError:
        pass

    asset.file_path = str(dest_file.relative_to(settings.data_dir))
    db.commit()
    db.refresh(asset)

    if old_rel:
        old_p = (settings.data_dir / old_rel).resolve()
        if settings.data_dir.resolve() in old_p.parents and old_p.exists() and old_p != dest_file.resolve():
            try:
                old_p.unlink()
            except OSError:
                pass

    return {
        "id": asset.id,
        "asset_uid": asset.asset_uid,
        "file_path": asset.file_path,
        "url": f"/api/visual/assets/{asset.id}/file",
        "readiness": get_assets_readiness(db, channel_id),
    }


@router.delete("/channels/{channel_id}/visual-assets/{asset_id}")
def delete_visual_kit_asset(channel_id: int, asset_id: int, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    asset = db.query(Asset).filter_by(id=asset_id, channel_id=channel_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Visual Kit asset not found for this channel.")

    rel_path = asset.file_path
    vkit = dict(brain.visual_kit or {})
    slot_refs = dict(vkit.get("uploaded_slot_assets") or {})
    cleaned_slots = {k: v for k, v in slot_refs.items() if v != asset_id}
    if len(cleaned_slots) != len(slot_refs):
        vkit["uploaded_slot_assets"] = cleaned_slots
        brain.visual_kit = vkit

    db.delete(asset)
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Deleted Visual Kit asset #{asset_id} from channel #{channel_id}."))
    db.commit()

    if rel_path:
        other_ref = db.query(Asset).filter(Asset.file_path == rel_path).first()
        p = (settings.data_dir / rel_path).resolve()
        if not other_ref and settings.data_dir.resolve() in p.parents and p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    return {
        "deleted": True,
        "id": asset_id,
        "readiness": get_assets_readiness(db, channel_id),
    }


@router.post("/channels/{channel_id}/approve")
def approve_channel_brain(channel_id: int, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    brain.review_status = "APPROVED"
    db.commit()
    db.refresh(brain)
    return _serialize_brain(db, brain)


class DomainEntryIn(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    category: str = "general"
    cues: list[str] = Field(default_factory=list)
    common_mistakes: list[str] = Field(default_factory=list)
    easier_version: str = ""
    harder_version: str = ""
    best_angle: str = "strict_side_profile"
    active_muscles: list[str] = Field(default_factory=list)
    safety_notes: str = ""
    verified: bool = False


@router.post("/channels/{channel_id}/domain-entries", status_code=201)
def create_domain_entry(channel_id: int, payload: DomainEntryIn, db: Session = Depends(get_db)):
    get_or_seed_channel_brain(db, channel_id)
    row = DomainLibraryEntry(
        channel_id=channel_id,
        name=payload.name.strip(),
        category=payload.category.strip(),
        cues=[c.strip() for c in payload.cues if c.strip()],
        common_mistakes=[m.strip() for m in payload.common_mistakes if m.strip()],
        easier_version=payload.easier_version.strip(),
        harder_version=payload.harder_version.strip(),
        best_angle=payload.best_angle.strip(),
        active_muscles=[m.strip() for m in payload.active_muscles if m.strip()],
        safety_notes=payload.safety_notes.strip(),
        verified=payload.verified,
        review_status="APPROVED" if payload.verified else "PENDING_REVIEW",
        source="user",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "channel_id": row.channel_id, "name": row.name}


@router.put("/domain-entries/{entry_id}/verify")
def verify_domain_entry(entry_id: int, verified: bool = True, db: Session = Depends(get_db)):
    row = db.query(DomainLibraryEntry).filter_by(id=entry_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Domain Library entry not found.")
    row.verified = bool(verified)
    row.review_status = "APPROVED" if verified else "PENDING_REVIEW"
    db.commit()
    return {"id": row.id, "verified": row.verified, "review_status": row.review_status}


@router.delete("/domain-entries/{entry_id}")
def delete_domain_entry(entry_id: int, db: Session = Depends(get_db)):
    row = db.query(DomainLibraryEntry).filter_by(id=entry_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Domain Library entry not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": entry_id}


class MusicTrackIn(BaseModel):
    title: str = Field(min_length=2, max_length=180)
    mood: str = "calm minimalist pulse"
    bpm: int | None = None
    duration_sec: float | None = None
    prompt: str = ""
    file_path: str = ""
    plan_note: str = "Verify Google AI Pro/Plus commercial rights before monetizing"
    approved: bool = True


@router.post("/channels/{channel_id}/music-tracks", status_code=201)
def add_music_track(channel_id: int, payload: MusicTrackIn, db: Session = Depends(get_db)):
    get_or_seed_channel_brain(db, channel_id)
    row = MusicLibraryTrack(channel_id=channel_id, **payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "channel_id": row.channel_id, "title": row.title}


@router.delete("/music-tracks/{track_id}")
def delete_music_track(track_id: int, db: Session = Depends(get_db)):
    row = db.query(MusicLibraryTrack).filter_by(id=track_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Music track not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": track_id}


class VoiceAuditionIn(BaseModel):
    voice: str = "am_onyx"
    speed: float = 0.98
    sample_text: str = ""


@router.post("/channels/{channel_id}/voice-audition")
def audition_channel_voice(channel_id: int, payload: VoiceAuditionIn, db: Session = Depends(get_db)):
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=ram_msg)
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    voice_kit = dict(brain.voice_kit or {})
    pronunciations = dict(voice_kit.get("pronunciations") or {})
    sample = (
        payload.sample_text.strip()
        or f"Welcome to {channel.name if channel else 'Calkith'}. Keep your shoulders steady and control every repetition."
    )
    folder = settings.data_dir / "channels" / (channel.slug if channel else f"ch_{channel_id}") / "auditions"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    dest = folder / f"audition_{payload.voice}_{_utcnow().strftime('%Y%m%d_%H%M%S')}.wav"
    res = synthesize_voiceover(
        text=sample,
        output_wav=dest,
        voice=payload.voice,
        speed=payload.speed,
        pronunciations=pronunciations,
        timeout_sec=90,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=503, detail=res.get("error", "Voice audition failed."))
    rel = str(dest.relative_to(settings.data_dir))
    return {"audio_path": rel, "voice": res.get("voice"), "duration_sec": res.get("duration_sec")}


@router.get("/audition-file")
def serve_audition_file(path: str):
    resolved = (settings.data_dir / path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Audition audio file not found.")
    return FileResponse(str(resolved))


class MemoryDecideIn(BaseModel):
    accept: bool
    edited_rule: str | None = None


@router.post("/memory/{event_id}/decide")
def decide_proposed_rule(event_id: int, payload: MemoryDecideIn, db: Session = Depends(get_db)):
    try:
        return decide_memory_event(db, event_id, accept=payload.accept, edited_rule=payload.edited_rule)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class RepetitionCheckIn(BaseModel):
    title: str
    hook: str = ""


@router.post("/channels/{channel_id}/check-repetition")
def check_channel_repetition(channel_id: int, payload: RepetitionCheckIn, db: Session = Depends(get_db)):
    return check_idea_repetition(db, channel_id, payload.title, payload.hook)


@router.post("/assets/{asset_id}/record-use")
def record_brain_asset_usage(asset_id: int, db: Session = Depends(get_db)):
    try:
        return record_asset_usage(db, asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/channels/{channel_id}/cooldown")
def get_channel_cooldown(channel_id: int, db: Session = Depends(get_db)):
    return check_asset_cooldown(db, channel_id)


class AssemblePromptIn(BaseModel):
    stage: str
    project_id: int | None = None
    topic: str = ""
    use_kokoro_narration: bool = True
    extra: dict[str, Any] = Field(default_factory=dict)


@router.post("/channels/{channel_id}/assemble-prompt")
def run_prompt_assembler(channel_id: int, payload: AssemblePromptIn, db: Session = Depends(get_db)):
    try:
        return assemble_stage_prompt(
            db,
            channel_id=channel_id,
            stage=payload.stage,
            project_id=payload.project_id,
            topic=payload.topic,
            use_kokoro_narration=payload.use_kokoro_narration,
            extra=payload.extra,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ResearchPreviewIn(BaseModel):
    raw_text: str = ""
    url: str = ""
    source_label: str = "User Notes"
    source_date: str = ""
    priority: str = "user"


@router.post("/channels/{channel_id}/research-import/preview", status_code=201)
def preview_research_notes(channel_id: int, payload: ResearchPreviewIn, db: Session = Depends(get_db)):
    text = (payload.raw_text or "").strip()
    source_type = "user_paste"
    label = payload.source_label.strip() or "User Notes"
    if payload.url.strip():
        fetched = fetch_permitted_url(payload.url.strip())
        if fetched.status != "SUCCEEDED":
            raise HTTPException(status_code=400, detail=fetched.message)
        text = str((fetched.data or {}).get("excerpt") or "") + ("\n" + text if text else "")
        source_type = "url"
        label = payload.url.strip()
    if len(text.strip()) < 8:
        raise HTTPException(status_code=400, detail="Provide research text or a readable public URL.")

    batch = preview_research_import(
        db,
        channel_id=channel_id,
        raw_text=text,
        source_type=source_type,
        source_label=label,
        source_date=payload.source_date.strip() or None,
        priority=payload.priority if payload.priority in ("user", "ai") else "user",
    )
    return {
        "batch_id": batch.id,
        "source_type": batch.source_type,
        "source_label": batch.source_label,
        "source_date": batch.source_date,
        "priority": batch.priority,
        "parsed_items": batch.parsed_items,
        "conflicts": batch.conflicts,
        "status": batch.status,
    }


@router.post("/channels/{channel_id}/research-import/upload", status_code=201)
async def upload_research_file(
    channel_id: int,
    file: UploadFile = File(...),
    source_label: str = Form(""),
    source_date: str = Form(""),
    priority: str = Form("user"),
    db: Session = Depends(get_db),
):
    raw_bytes = await file.read()
    if len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Research document exceeds 15 MB limit.")
    try:
        text = extract_text_from_upload(file.filename or "research.txt", raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if len(text.strip()) < 8:
        raise HTTPException(status_code=400, detail="Uploaded document contains no extractable text.")

    batch = preview_research_import(
        db,
        channel_id=channel_id,
        raw_text=text,
        source_type="file_upload",
        source_label=source_label.strip() or (file.filename or "Uploaded File"),
        source_date=source_date.strip() or None,
        priority=priority if priority in ("user", "ai") else "user",
    )
    return {
        "batch_id": batch.id,
        "source_type": batch.source_type,
        "source_label": batch.source_label,
        "source_date": batch.source_date,
        "priority": batch.priority,
        "parsed_items": batch.parsed_items,
        "conflicts": batch.conflicts,
        "status": batch.status,
    }


class ApplyResearchIn(BaseModel):
    accepted_item_ids: list[str] = Field(default_factory=list)


def _serialize_emotions(db: Session, brain: ChannelBrain, *, is_calkith: bool) -> list[dict[str, Any]]:
    cards = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    asset_ids = [c["reference_image_asset_id"] for c in cards if c.get("reference_image_asset_id")]
    assets_by_id: dict[int, Asset] = {}
    if asset_ids:
        for a in db.query(Asset).filter(Asset.id.in_(asset_ids), Asset.channel_id == brain.channel_id).all():
            assets_by_id[a.id] = a
    out: list[dict[str, Any]] = []
    for c in cards:
        aid = c.get("reference_image_asset_id")
        asset = assets_by_id.get(aid) if aid else None
        out.append(
            {
                **c,
                "url": f"/api/visual/assets/{asset.id}/file" if (asset and asset.file_path) else None,
                "asset_uid": asset.asset_uid if asset else None,
                "asset_approval_status": asset.approval_status if asset else None,
            }
        )
    return out


def _find_emotion_anchor_ref(db: Session, channel_id: int, brain: ChannelBrain) -> list[str]:
    """Return approved front_standing layout image (or first approved character layout image) for consistent faces."""
    vkit = dict(brain.visual_kit or {})
    slot_refs = dict(vkit.get("uploaded_slot_assets") or {})
    ordered_ids: list[int] = []
    if slot_refs.get("front_standing"):
        ordered_ids.append(int(slot_refs["front_standing"]))
    for slot_k in ("side_profile", "three_quarter_back", "floor_prone_supine", "overhead_stance"):
        if slot_refs.get(slot_k):
            ordered_ids.append(int(slot_refs[slot_k]))
    for aid in ordered_ids:
        asset = db.query(Asset).filter_by(id=aid, channel_id=channel_id, approval_status="APPROVED").first()
        if asset and asset.file_path:
            p = (settings.data_dir / asset.file_path).resolve()
            if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return [str(p)]
    # Fallback: first approved character_profile / visual reference asset for this channel
    fallback = (
        db.query(Asset)
        .filter(
            Asset.channel_id == channel_id,
            Asset.approval_status == "APPROVED",
            Asset.asset_type.in_(["character_profile", "visual_identity", "reference_image"]),
        )
        .order_by(Asset.id.asc())
        .all()
    )
    for asset in fallback:
        if asset.file_path:
            p = (settings.data_dir / asset.file_path).resolve()
            if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return [str(p)]
    return []


class EmotionsSaveIn(BaseModel):
    emotions: list[dict[str, Any]] = Field(default_factory=list)


class EmotionCreateIn(BaseModel):
    emotion_key: str
    label: str = ""
    facial_cues: str = ""
    body_cues: str = ""
    generation_prompt: str = ""


@router.put("/channels/{channel_id}/emotions")
def save_channel_emotions(channel_id: int, payload: EmotionsSaveIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    # Preserve existing reference_image_asset_id if client omits it
    existing_by_key = {
        str(c.get("emotion_key") or "").lower(): c
        for c in (brain.emotions_json if isinstance(brain.emotions_json, list) else [])
        if isinstance(c, dict)
    }
    merged: list[dict[str, Any]] = []
    for item in payload.emotions:
        if not isinstance(item, dict):
            continue
        k = re.sub(r"[^a-z0-9_]+", "_", str(item.get("emotion_key") or "").strip().lower()).strip("_")
        prev = existing_by_key.get(k) or {}
        merged.append(
            {
                **prev,
                **item,
                "reference_image_asset_id": item.get("reference_image_asset_id", prev.get("reference_image_asset_id")),
            }
        )
    brain.emotions_json = normalize_emotions_list(merged, is_calkith=False)
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Saved {len(brain.emotions_json)} emotion card(s) for channel #{channel_id}."))
    db.commit()
    db.refresh(brain)
    return {"emotions": _serialize_emotions(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/emotions", status_code=201)
def add_channel_emotion(channel_id: int, payload: EmotionCreateIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    key = re.sub(r"[^a-z0-9_]+", "_", payload.emotion_key.strip().lower()).strip("_")
    if not key:
        raise HTTPException(status_code=400, detail="emotion_key is required.")
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    if any(c["emotion_key"] == key for c in current):
        raise HTTPException(status_code=409, detail=f"Emotion '{key}' already exists for this channel.")
    label = payload.label.strip() or key.replace("_", " ").title()
    current.append(
        {
            "emotion_key": key,
            "label": label,
            "facial_cues": payload.facial_cues.strip(),
            "body_cues": payload.body_cues.strip(),
            "generation_prompt": payload.generation_prompt.strip()
            or f"Create a monochrome pencil-and-charcoal character expression portrait for '{label}' using the attached approved front-standing reference image. Facial cues: {payload.facial_cues.strip()} Body cues: {payload.body_cues.strip()} Plain background, no text, zero color.",
            "reference_image_asset_id": None,
            "status": "PENDING",
        }
    )
    brain.emotions_json = normalize_emotions_list(current, is_calkith=False)
    db.commit()
    db.refresh(brain)
    return {"emotions": _serialize_emotions(db, brain, is_calkith=is_calkith)}


@router.delete("/channels/{channel_id}/emotions/{emotion_key}")
def delete_channel_emotion(channel_id: int, emotion_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ek = emotion_key.strip().lower()
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    kept = [c for c in current if c["emotion_key"] != ek]
    if len(kept) == len(current):
        raise HTTPException(status_code=404, detail=f"Emotion '{emotion_key}' not found.")
    brain.emotions_json = kept
    db.commit()
    db.refresh(brain)
    return {"deleted": ek, "emotions": _serialize_emotions(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/emotions/{emotion_key}/upload")
async def upload_emotion_image(
    channel_id: int,
    emotion_key: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ek = emotion_key.strip().lower()
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    card = next((c for c in current if c["emotion_key"] == ek), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Emotion '{emotion_key}' not found.")

    raw_bytes = await file.read()
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Emotion image exceeds 20 MB limit.")
    ext = Path(file.filename or "emotion.png").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Only .png, .jpg, .jpeg, or .webp images are supported.")

    folder = settings.data_dir / "channels" / str(channel_id) / "emotions"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    safe_ek = re.sub(r"[^a-z0-9_-]+", "_", ek) or "emotion"
    uid = f"ASSET-EMOT-{uuid.uuid4().hex[:6].upper()}"
    dest = folder / f"{uid}_{safe_ek}{ext}"
    dest.write_bytes(raw_bytes)
    try:
        dest.chmod(0o600)
    except OSError:
        pass

    asset = Asset(
        channel_id=channel_id,
        asset_uid=uid,
        name=f"{(channel.name if channel else f'Channel {channel_id}')} — Emotion: {card['label']}",
        asset_type="character_profile",
        description=f"Emotion expression reference ({ek}): {card.get('facial_cues', '')} {card.get('body_cues', '')}".strip(),
        file_path=str(dest.relative_to(settings.data_dir)),
        approval_status="PENDING_REVIEW",
        reusable=True,
    )
    db.add(asset)
    db.flush()

    card["reference_image_asset_id"] = asset.id
    card["status"] = "PENDING"
    brain.emotions_json = current
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Uploaded emotion image {uid} ({ek}) for channel #{channel_id}."))
    db.commit()
    db.refresh(brain)
    return {"emotions": _serialize_emotions(db, brain, is_calkith=is_calkith), "asset_id": asset.id, "url": f"/api/visual/assets/{asset.id}/file"}


@router.post("/channels/{channel_id}/emotions/{emotion_key}/approve")
def approve_emotion_card(channel_id: int, emotion_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ek = emotion_key.strip().lower()
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    card = next((c for c in current if c["emotion_key"] == ek), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Emotion '{emotion_key}' not found.")
    card["status"] = "APPROVED"
    if card.get("reference_image_asset_id"):
        asset = db.query(Asset).filter_by(id=int(card["reference_image_asset_id"]), channel_id=channel_id).first()
        if asset:
            asset.approval_status = "APPROVED"
    brain.emotions_json = current
    db.commit()
    db.refresh(brain)
    return {"emotions": _serialize_emotions(db, brain, is_calkith=is_calkith)}


@router.delete("/channels/{channel_id}/emotions/{emotion_key}/image")
def delete_emotion_image(channel_id: int, emotion_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ek = emotion_key.strip().lower()
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    card = next((c for c in current if c["emotion_key"] == ek), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Emotion '{emotion_key}' not found.")
    aid = card.get("reference_image_asset_id")
    if aid:
        asset = db.query(Asset).filter_by(id=int(aid), channel_id=channel_id).first()
        if asset:
            if asset.file_path:
                resolved = (settings.data_dir / asset.file_path).resolve()
                if settings.data_dir.resolve() in resolved.parents and resolved.exists():
                    resolved.unlink(missing_ok=True)
            db.delete(asset)
    card["reference_image_asset_id"] = None
    card["status"] = "PENDING"
    brain.emotions_json = current
    db.commit()
    db.refresh(brain)
    return {"emotions": _serialize_emotions(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/emotions/{emotion_key}/generate")
def generate_emotion_in_chatgpt(channel_id: int, emotion_key: str, db: Session = Depends(get_db)):
    """Route emotion generation to ChatGPT Images (0 cr) auto-attaching front_standing character ref."""
    from app.adapters.image_gen.adapter import prepare_image_engine_in_browser
    from app.browser.runtime import AccountAccessDenied

    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    ek = emotion_key.strip().lower()
    current = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)
    card = next((c for c in current if c["emotion_key"] == ek), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Emotion '{emotion_key}' not found.")

    ref_paths = _find_emotion_anchor_ref(db, channel_id, brain)
    thumb_route = normalize_ai_routing(brain.ai_routing).get("thumbnail", {})
    acct_key = str(thumb_route.get("primary_account") or "").strip() or None

    try:
        res = prepare_image_engine_in_browser(
            engine_key="chatgpt_image",
            prompt_text=card["generation_prompt"],
            account_key=acct_key,
            reference_image_paths=ref_paths or None,
            auto_send=True,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    db.add(
        AgentLog(
            level="INFO",
            adapter="emotion_gen_chatgpt",
            message=f"Emotion '{ek}' sent to ChatGPT Images (0 cr, attached_refs={len(ref_paths)}).",
        )
    )
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "attached_refs": ref_paths,
        "screenshot_path": res.screenshot_path,
        "screenshots": (res.data or {}).get("screenshots") or {},
        "sent": bool((res.data or {}).get("sent")),
        "prompt": card["generation_prompt"],
    }


def _serialize_props(db: Session, brain: ChannelBrain, *, is_calkith: bool) -> list[dict[str, Any]]:
    cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    asset_ids = [c["reference_image_asset_id"] for c in cards if c.get("reference_image_asset_id")]
    assets_by_id: dict[int, Asset] = {}
    if asset_ids:
        for a in db.query(Asset).filter(Asset.id.in_(asset_ids), Asset.channel_id == brain.channel_id).all():
            assets_by_id[a.id] = a
    out: list[dict[str, Any]] = []
    for c in cards:
        aid = c.get("reference_image_asset_id")
        asset = assets_by_id.get(aid) if aid else None
        out.append(
            {
                **c,
                "url": f"/api/visual/assets/{asset.id}/file" if (asset and asset.file_path) else None,
                "asset_uid": asset.asset_uid if asset else None,
                "asset_approval_status": asset.approval_status if asset else None,
            }
        )
    return out


class PropsSaveIn(BaseModel):
    props: list[dict[str, Any]] = Field(default_factory=list)


class PropCreateIn(BaseModel):
    prop_key: str
    label: str = ""
    category: str = "custom"
    when_to_use: str = ""
    interaction_physics: str = ""
    visual_description: str = ""
    generation_prompt: str = ""
    is_active: bool = True


class PropUpdateIn(BaseModel):
    label: str | None = None
    category: str | None = None
    when_to_use: str | None = None
    interaction_physics: str | None = None
    visual_description: str | None = None
    generation_prompt: str | None = None
    is_active: bool | None = None
    status: str | None = None


def _save_prop_image_bytes(
    db: Session,
    *,
    channel_id: int,
    channel: Channel | None,
    prop_key: str,
    label: str,
    filename: str,
    raw_bytes: bytes,
) -> Asset:
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Prop image exceeds 20 MB limit.")
    ext = Path(filename or "prop.png").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Only .png, .jpg, .jpeg, or .webp images are supported.")
    folder = settings.data_dir / "channels" / str(channel_id) / "props"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    safe_pk = re.sub(r"[^a-z0-9_-]+", "_", prop_key) or "prop"
    uid = f"ASSET-PROP-{uuid.uuid4().hex[:6].upper()}"
    dest = folder / f"{uid}_{safe_pk}{ext}"
    dest.write_bytes(raw_bytes)
    try:
        dest.chmod(0o600)
    except OSError:
        pass
    asset = Asset(
        channel_id=channel_id,
        asset_uid=uid,
        name=f"{(channel.name if channel else f'Channel {channel_id}')} — Prop: {label}",
        asset_type="recurring_props",
        description=f"Reusable prop reference ({prop_key})",
        file_path=str(dest.relative_to(settings.data_dir)),
        approval_status="PENDING_REVIEW",
        reusable=True,
    )
    db.add(asset)
    db.flush()
    return asset


@router.get("/channels/{channel_id}/props")
def list_channel_props(channel_id: int, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.put("/channels/{channel_id}/props")
def save_channel_props(channel_id: int, payload: PropsSaveIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    existing_by_key = {
        str(c.get("prop_key") or "").lower(): c
        for c in (brain.props_library_json if isinstance(brain.props_library_json, list) else [])
        if isinstance(c, dict)
    }
    merged: list[dict[str, Any]] = []
    for item in payload.props:
        if not isinstance(item, dict):
            continue
        k = re.sub(r"[^a-z0-9_]+", "_", str(item.get("prop_key") or "").strip().lower()).strip("_")
        prev = existing_by_key.get(k) or {}
        merged.append(
            {
                **prev,
                **item,
                "reference_image_asset_id": item.get("reference_image_asset_id", prev.get("reference_image_asset_id")),
            }
        )
    brain.props_library_json = normalize_props_library(merged, is_calkith=False)
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Saved {len(brain.props_library_json)} prop card(s) for channel #{channel_id}."))
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/props", status_code=201)
def create_channel_prop(channel_id: int, payload: PropCreateIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    key = re.sub(r"[^a-z0-9_]+", "_", payload.prop_key.strip().lower()).strip("_")
    if not key:
        raise HTTPException(status_code=400, detail="prop_key is required.")
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    if any(c["prop_key"] == key for c in current):
        raise HTTPException(status_code=409, detail=f"Prop '{key}' already exists for this channel.")
    label = payload.label.strip() or key.replace("_", " ").title()
    current.append(
        {
            "prop_key": key,
            "label": label,
            "category": payload.category.strip().lower() or "custom",
            "when_to_use": payload.when_to_use.strip(),
            "interaction_physics": payload.interaction_physics.strip(),
            "visual_description": payload.visual_description.strip(),
            "generation_prompt": payload.generation_prompt.strip()
            or f"Create a clean monochrome graphite-and-charcoal sketch prop reference illustration for '{label}' on warm off-white sketchbook paper (zero color, zero human figures). Details: {payload.visual_description.strip()} Grounding: {payload.interaction_physics.strip()} No text or watermarks.",
            "reference_image_asset_id": None,
            "status": "PENDING",
            "is_active": bool(payload.is_active),
        }
    )
    brain.props_library_json = [dict(x) for x in normalize_props_library(current, is_calkith=False)]
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(brain, "props_library_json")
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.put("/channels/{channel_id}/props/{prop_key}")
def update_channel_prop(channel_id: int, prop_key: str, payload: PropUpdateIn, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    card = next((c for c in current if c["prop_key"] == pk), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    for fld in ("label", "category", "when_to_use", "interaction_physics", "visual_description", "generation_prompt"):
        val = getattr(payload, fld)
        if val is not None:
            card[fld] = val.strip()
    if payload.is_active is not None:
        card["is_active"] = bool(payload.is_active)
    if payload.status is not None and payload.status.strip().upper() in ("PENDING", "APPROVED"):
        card["status"] = payload.status.strip().upper()
    brain.props_library_json = [dict(x) for x in normalize_props_library(current, is_calkith=False)]
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(brain, "props_library_json")
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.delete("/channels/{channel_id}/props/{prop_key}")
def delete_channel_prop(channel_id: int, prop_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    kept = [c for c in current if c["prop_key"] != pk]
    if len(kept) == len(current):
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    brain.props_library_json = kept
    db.commit()
    db.refresh(brain)
    return {"deleted": pk, "props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/props/{prop_key}/upload")
async def upload_prop_image(
    channel_id: int,
    prop_key: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    card = next((c for c in current if c["prop_key"] == pk), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    raw_bytes = await file.read()
    asset = _save_prop_image_bytes(
        db,
        channel_id=channel_id,
        channel=channel,
        prop_key=pk,
        label=card["label"],
        filename=file.filename or "prop.png",
        raw_bytes=raw_bytes,
    )
    card["reference_image_asset_id"] = asset.id
    card["status"] = "PENDING"
    brain.props_library_json = [dict(x) for x in current]
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(brain, "props_library_json")
    db.add(AgentLog(level="INFO", adapter="channel_brain", message=f"Uploaded prop image {asset.asset_uid} ({pk}) for channel #{channel_id}."))
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith), "asset_id": asset.id, "url": f"/api/visual/assets/{asset.id}/file"}


@router.post("/channels/{channel_id}/props/batch-upload")
async def batch_upload_prop_images(
    channel_id: int,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    """Upload multiple prop images at once — matches existing prop_key by stem or creates new prop cards."""
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    by_key = {c["prop_key"]: c for c in current}
    created_keys: list[str] = []
    updated_keys: list[str] = []

    for f in files:
        stem = Path(f.filename or "prop.png").stem
        pk = re.sub(r"[^a-z0-9_]+", "_", stem.strip().lower()).strip("_") or f"prop_{uuid.uuid4().hex[:5]}"
        raw_bytes = await f.read()
        card = by_key.get(pk)
        if not card:
            label = re.sub(r"[_-]+", " ", stem).strip().title()[:80] or pk.replace("_", " ").title()
            card = {
                "prop_key": pk,
                "label": label,
                "category": "custom",
                "when_to_use": "",
                "interaction_physics": "Stays solidly grounded on the floor line with natural contact shadow, zero floating.",
                "visual_description": f"Monochrome charcoal sketch reference of {label}.",
                "generation_prompt": f"Create a clean monochrome graphite-and-charcoal sketch prop reference illustration for '{label}' on warm off-white sketchbook paper (zero color, zero human figures). No text or watermarks.",
                "reference_image_asset_id": None,
                "status": "PENDING",
                "is_active": True,
            }
            current.append(card)
            by_key[pk] = card
            created_keys.append(pk)
        else:
            updated_keys.append(pk)
        asset = _save_prop_image_bytes(
            db,
            channel_id=channel_id,
            channel=channel,
            prop_key=pk,
            label=card["label"],
            filename=f.filename or "prop.png",
            raw_bytes=raw_bytes,
        )
        card["reference_image_asset_id"] = asset.id
        card["status"] = "PENDING"

    brain.props_library_json = normalize_props_library(current, is_calkith=False)
    db.add(
        AgentLog(
            level="INFO",
            adapter="channel_brain",
            message=f"Batch uploaded {len(files)} prop image(s) for channel #{channel_id} (created={len(created_keys)}, updated={len(updated_keys)}).",
        )
    )
    db.commit()
    db.refresh(brain)
    return {
        "created_keys": created_keys,
        "updated_keys": updated_keys,
        "props_library": _serialize_props(db, brain, is_calkith=is_calkith),
    }


@router.post("/channels/{channel_id}/props/{prop_key}/approve")
def approve_channel_prop(channel_id: int, prop_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    card = next((c for c in current if c["prop_key"] == pk), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    card["status"] = "APPROVED"
    if card.get("reference_image_asset_id"):
        asset = db.query(Asset).filter_by(id=int(card["reference_image_asset_id"]), channel_id=channel_id).first()
        if asset:
            asset.approval_status = "APPROVED"
    brain.props_library_json = [dict(x) for x in current]
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(brain, "props_library_json")
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.delete("/channels/{channel_id}/props/{prop_key}/image")
def delete_prop_image(channel_id: int, prop_key: str, db: Session = Depends(get_db)):
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    card = next((c for c in current if c["prop_key"] == pk), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    aid = card.get("reference_image_asset_id")
    if aid:
        asset = db.query(Asset).filter_by(id=int(aid), channel_id=channel_id).first()
        if asset:
            if asset.file_path:
                resolved = (settings.data_dir / asset.file_path).resolve()
                if settings.data_dir.resolve() in resolved.parents and resolved.exists():
                    resolved.unlink(missing_ok=True)
            db.delete(asset)
    card["reference_image_asset_id"] = None
    card["status"] = "PENDING"
    brain.props_library_json = [dict(x) for x in current]
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(brain, "props_library_json")
    db.commit()
    db.refresh(brain)
    return {"props_library": _serialize_props(db, brain, is_calkith=is_calkith)}


@router.post("/channels/{channel_id}/props/{prop_key}/generate")
def generate_prop_in_chatgpt(channel_id: int, prop_key: str, db: Session = Depends(get_db)):
    """Route standalone prop reference generation to ChatGPT Images (0 cr, auto_send=True)."""
    from app.adapters.image_gen.adapter import prepare_image_engine_in_browser
    from app.browser.runtime import AccountAccessDenied

    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    pk = prop_key.strip().lower()
    current = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    card = next((c for c in current if c["prop_key"] == pk), None)
    if not card:
        raise HTTPException(status_code=404, detail=f"Prop '{prop_key}' not found.")
    thumb_route = normalize_ai_routing(brain.ai_routing).get("thumbnail", {})
    acct_key = str(thumb_route.get("primary_account") or "").strip() or None
    try:
        res = prepare_image_engine_in_browser(
            engine_key="chatgpt_image",
            prompt_text=card["generation_prompt"],
            account_key=acct_key,
            auto_send=True,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    db.add(AgentLog(level="INFO", adapter="prop_gen_chatgpt", message=f"Prop '{pk}' sent to ChatGPT Images (0 cr, sent={bool((res.data or {}).get('sent'))})."))
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "screenshot_path": res.screenshot_path,
        "screenshots": (res.data or {}).get("screenshots") or {},
        "sent": bool((res.data or {}).get("sent")),
        "prompt": card["generation_prompt"],
    }


@router.post("/channels/{channel_id}/research-import/{batch_id}/apply")
def apply_research_preview(channel_id: int, batch_id: int, payload: ApplyResearchIn, db: Session = Depends(get_db)):
    try:
        return apply_research_batch(
            db,
            channel_id=channel_id,
            batch_id=batch_id,
            accepted_item_ids=payload.accepted_item_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
