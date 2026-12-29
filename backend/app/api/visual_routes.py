"""Prompt 3 — Visual Direction & Reusable Assets Library API.

Browser-first, zero API keys. Stores actual images/files on disk under
`storage/channels/<slug>/references/` or `storage/projects/<id>/assets/` (0700),
never inside SQLite.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import AgentLog, Asset, Channel, Project, Scene, ScriptVersion

router = APIRouter(prefix="/api/visual", tags=["visual"])

ASSET_TYPES = (
    "channel_logo",
    "intro_card",
    "outro_card",
    "content_delivery",
    "tone_of_voice",
    "channel_blueprint",
    "stock_footage",
    "reference_clip",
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
    "scene_reference",
)

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm", ".json", ".txt", ".md"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    return json.loads(fence.group(1) if fence else raw)


def _safe_filename(name: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(name or "asset").name).strip("_")
    return stem[:100] or "asset"


def _write_visual_plan_artifacts(project_id: int, scenes: list[Scene]) -> str:
    folder = settings.data_dir / "projects" / str(project_id) / "visual_plans"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    out_json = folder / "visual_plan.json"
    out_md = folder / "visual_plan.md"

    payload = [
        {
            "scene_number": s.scene_number,
            "duration_sec": s.duration_sec,
            "narration_segment": s.narration_segment,
            "subject": s.subject,
            "camera_angle": s.camera_angle,
            "camera_movement": s.camera_movement,
            "subject_movement": s.subject_movement,
            "lighting": s.lighting,
            "environment": s.environment,
            "visual_style": s.visual_style,
            "flow_prompt": s.flow_prompt,
            "negative_prompt": s.negative_prompt,
            "reference_asset_ids": s.reference_asset_ids or [],
            "status": s.status,
        }
        for s in scenes
    ]
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md_lines = [f"# Visual Plan — Project #{project_id}\n"]
    for item in payload:
        md_lines.append(
            f"## Scene {item['scene_number']} ({item['duration_sec']}s)\n"
            f"- **Narration:** {item['narration_segment']}\n"
            f"- **Subject:** {item['subject']}\n"
            f"- **Camera:** {item['camera_angle']} / {item['camera_movement']}\n"
            f"- **Subject Movement:** {item['subject_movement']}\n"
            f"- **Lighting & Environment:** {item['lighting']} | {item['environment']}\n"
            f"- **Visual Style:** {item['visual_style']}\n"
            f"- **Flow Prompt:** {item['flow_prompt']}\n"
            f"- **Negative Instructions:** {item['negative_prompt']}\n"
            f"- **References:** {', '.join(item['reference_asset_ids']) or 'none'}\n"
        )
    out_md.write_text("\n".join(md_lines), encoding="utf-8")
    return str(out_md.relative_to(settings.data_dir))


class VisualPromptIn(BaseModel):
    project_id: int
    style_override: str = ""


class VisualImportIn(BaseModel):
    project_id: int
    raw_json: str


class SceneSaveIn(BaseModel):
    project_id: int
    scene_number: int = Field(ge=1)
    duration_sec: float = Field(gt=0, default=5.0)
    narration_segment: str = ""
    subject: str = ""
    camera_angle: str = ""
    camera_movement: str = ""
    subject_movement: str = ""
    lighting: str = ""
    environment: str = ""
    visual_style: str = ""
    flow_prompt: str = ""
    negative_prompt: str = ""
    reference_asset_ids: list[str] = Field(default_factory=list)


class AssetProfileIn(BaseModel):
    channel_id: int | None = None
    project_id: int | None = None
    asset_type: str = "character_profile"
    name: str = Field(min_length=2, max_length=180)
    description: str = ""
    reusable: bool = True
    relations: dict[str, Any] = Field(default_factory=dict)


class AssetDecisionIn(BaseModel):
    status: str  # APPROVED | REJECTED | PENDING
    notes: str = ""


@router.get("/asset-types")
def list_asset_types():
    return list(ASSET_TYPES)


@router.post("/director/prompt")
def build_visual_director_prompt(payload: VisualPromptIn, db: Session = Depends(get_db)):
    from app.brain_service import assemble_stage_prompt

    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project.id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    if not script:
        raise HTTPException(status_code=400, detail="Project has no script version yet.")

    assembled = assemble_stage_prompt(
        db,
        channel_id=project.channel_id,
        stage="visual",
        project_id=project.id,
        topic=project.title,
    )

    reusable_assets = (
        db.query(Asset)
        .filter(Asset.channel_id == project.channel_id, Asset.reusable.is_(True), Asset.approval_status != "REJECTED")
        .all()
    )
    refs_block = "\n".join(
        f"- `{a.asset_uid}` ({a.asset_type}, {a.approval_status}): **{a.name}** — {a.description}"
        for a in reusable_assets
    ) or "- (No saved reusable reference profiles yet — define a consistent character, clothing, lighting, and studio look.)"

    fmt_label = "Vertical 9:16 YouTube Short" if project.format == "short" else "Horizontal 16:9 YouTube Video"
    prompt = f"""{assembled['prompt']}

---

You are the Visual Director for **{channel.name if channel else 'Kivn Studio'}**.

Convert the script below into a **consistent, production-ready Google Flow shot list** for **{fmt_label}** (~{project.target_duration_sec}s).

### Reusable Visual Consistency Profiles (DO NOT invent a different character each scene)
{refs_block}

### Style Directive
{payload.style_override or (channel.visual_identity.get('character_style') if channel and channel.visual_identity else 'Clean editorial fitness studio, soft daylight, neutral minimalist floor.')}

### Script (v{script.version})
- **Hook:** {script.hook}
- **Narration:** {script.narration}
- **CTA:** {script.cta}

{script.body_markdown}

### Output Format (Return STRICT JSON for Kivn Studio import)
```json
{{
  "scenes": [
    {{
      "scene_number": 1,
      "duration_sec": 5,
      "narration_segment": "...",
      "main_subject": "...",
      "character_description": "...",
      "environment": "...",
      "camera_angle": "...",
      "camera_movement": "...",
      "subject_movement": "...",
      "lighting": "...",
      "composition": "...",
      "background": "...",
      "visual_style": "...",
      "reference_asset_ids": ["ASSET-CHAR-001"],
      "flow_prompt": "Complete detailed prompt for Google Flow keeping exact same character & studio...",
      "negative_prompt": "extra limbs, warped hands, watermarks, text overlays, distorted anatomy, unsafe exercise posture"
    }}
  ]
}}
```
"""
    return {
        "prompt": prompt,
        "project_id": project.id,
        "script_version": script.version,
        "reference_count": len(reusable_assets),
        "target_service": "chatgpt",
    }


@router.post("/director/import")
def import_visual_plan(payload: VisualImportIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        parsed = _extract_json_block(payload.raw_json)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Could not parse JSON visual plan: {exc}") from exc

    raw_scenes = parsed.get("scenes", [])
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise HTTPException(status_code=400, detail="JSON must contain a non-empty 'scenes' array.")

    saved: list[Scene] = []
    for idx, sc in enumerate(raw_scenes, start=1):
        s_num = int(sc.get("scene_number") or idx)
        row = db.query(Scene).filter_by(project_id=project.id, scene_number=s_num).first()
        if not row:
            row = Scene(project_id=project.id, scene_number=s_num)
            db.add(row)
        row.duration_sec = float(sc.get("duration_sec") or 5.0)
        row.narration_segment = str(sc.get("narration_segment") or "")
        subject_parts = [str(sc.get("main_subject") or ""), str(sc.get("character_description") or "")]
        row.subject = " | ".join(p for p in subject_parts if p).strip()
        row.camera_angle = str(sc.get("camera_angle") or "")
        row.camera_movement = str(sc.get("camera_movement") or "")
        row.subject_movement = str(sc.get("subject_movement") or "")
        row.lighting = str(sc.get("lighting") or "")
        env_parts = [str(sc.get("environment") or ""), str(sc.get("composition") or ""), str(sc.get("background") or "")]
        row.environment = " | ".join(p for p in env_parts if p).strip()
        row.visual_style = str(sc.get("visual_style") or "")
        row.flow_prompt = str(sc.get("flow_prompt") or "")
        row.negative_prompt = str(sc.get("negative_prompt") or "")
        row.reference_asset_ids = list(sc.get("reference_asset_ids") or [])
        row.status = "PLANNED"
        saved.append(row)

    db.commit()
    all_scenes = db.query(Scene).filter_by(project_id=project.id).order_by(Scene.scene_number.asc()).all()
    artifact_path = _write_visual_plan_artifacts(project.id, all_scenes)
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="visual_director",
            message=f"Imported {len(saved)} visual scene(s) into Project #{project.id} ({artifact_path}).",
        )
    )
    db.commit()
    return {"imported_count": len(saved), "artifact_path": artifact_path}


@router.post("/scenes")
def upsert_scene(payload: SceneSaveIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = db.query(Scene).filter_by(project_id=project.id, scene_number=payload.scene_number).first()
    if not row:
        row = Scene(project_id=project.id, scene_number=payload.scene_number)
        db.add(row)
    for field in (
        "duration_sec", "narration_segment", "subject", "camera_angle",
        "camera_movement", "subject_movement", "lighting", "environment",
        "visual_style", "flow_prompt", "negative_prompt", "reference_asset_ids",
    ):
        setattr(row, field, getattr(payload, field))
    db.commit()
    db.refresh(row)
    all_scenes = db.query(Scene).filter_by(project_id=project.id).order_by(Scene.scene_number.asc()).all()
    _write_visual_plan_artifacts(project.id, all_scenes)
    return {"id": row.id, "scene_number": row.scene_number}


@router.post("/assets/profile", status_code=201)
def create_asset_profile(payload: AssetProfileIn, db: Session = Depends(get_db)):
    if payload.asset_type not in ASSET_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid asset_type. Allowed: {list(ASSET_TYPES)}")
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="Create a channel first.")

    uid = f"ASSET-{payload.asset_type[:4].upper()}-{uuid.uuid4().hex[:6].upper()}"
    folder = settings.data_dir / "channels" / channel.slug / "references"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    out_file = folder / f"{uid}.json"
    out_file.write_text(
        json.dumps(
            {
                "asset_uid": uid,
                "type": payload.asset_type,
                "name": payload.name,
                "description": payload.description,
                "relations": payload.relations,
                "created_at": _utcnow().isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    asset = Asset(
        asset_uid=uid,
        channel_id=channel.id,
        project_id=payload.project_id,
        asset_type=payload.asset_type,
        name=payload.name.strip(),
        description=payload.description.strip(),
        file_path=str(out_file.relative_to(settings.data_dir)),
        version=1,
        reusable=payload.reusable,
        approval_status="PENDING",
        relations=payload.relations,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"id": asset.id, "asset_uid": asset.asset_uid, "file_path": asset.file_path}


@router.post("/assets/upload", status_code=201)
async def upload_asset_file(
    file: UploadFile = File(...),
    name: str = Form(...),
    asset_type: str = Form("reference_image"),
    description: str = Form(""),
    channel_id: int | None = Form(None),
    project_id: int | None = Form(None),
    reusable: bool = Form(True),
    source_url: str = Form(""),
    license_type: str = Form(""),
    db: Session = Depends(get_db),
):
    if asset_type not in ASSET_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid asset_type. Allowed: {list(ASSET_TYPES)}")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported extension '{ext}'. Allowed: {sorted(ALLOWED_IMAGE_EXTS)}")

    channel = (
        db.query(Channel).filter_by(id=channel_id).first()
        if channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="Create a channel first.")

    uid = f"ASSET-{asset_type[:4].upper()}-{uuid.uuid4().hex[:6].upper()}"
    if project_id and not reusable:
        folder = settings.data_dir / "projects" / str(project_id) / "assets"
    else:
        folder = settings.data_dir / "channels" / channel.slug / "references"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass

    dest = folder / f"{uid}_{_safe_filename(file.filename or 'ref')}"
    content = await file.read()
    if len(content) > 60 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Asset file exceeds 60 MB limit.")
    dest.write_bytes(content)

    asset = Asset(
        asset_uid=uid,
        channel_id=channel.id,
        project_id=project_id,
        asset_type=asset_type,
        name=name.strip(),
        description=description.strip(),
        file_path=str(dest.relative_to(settings.data_dir)),
        version=1,
        reusable=reusable,
        approval_status="PENDING",
        relations={
            "original_filename": file.filename,
            "size_bytes": len(content),
            "source_url": source_url.strip(),
            "license_type": license_type.strip(),
        },
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"id": asset.id, "asset_uid": asset.asset_uid, "file_path": asset.file_path}


@router.put("/assets/{asset_id}/decision")
def decide_asset(asset_id: int, payload: AssetDecisionIn, db: Session = Depends(get_db)):
    if payload.status not in ("APPROVED", "REJECTED", "PENDING"):
        raise HTTPException(status_code=400, detail="Status must be APPROVED, REJECTED, or PENDING.")
    asset = db.query(Asset).filter_by(id=asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    asset.approval_status = payload.status
    rel = dict(asset.relations or {})
    if payload.notes.strip():
        rel["review_notes"] = payload.notes.strip()
    asset.relations = rel
    db.add(
        AgentLog(
            project_id=asset.project_id,
            level="INFO" if payload.status == "APPROVED" else "WARNING",
            adapter="asset_library",
            message=f"Asset {asset.asset_uid} ({asset.name}) marked {payload.status}.",
        )
    )
    db.commit()
    return {"id": asset.id, "asset_uid": asset.asset_uid, "approval_status": asset.approval_status}


@router.post("/assets/{asset_id}/replace")
async def replace_asset_file(
    asset_id: int,
    file: UploadFile = File(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    asset = db.query(Asset).filter_by(id=asset_id).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported extension '{ext}'.")

    channel = db.query(Channel).filter_by(id=asset.channel_id).first()
    folder = settings.data_dir / "channels" / (channel.slug if channel else "shared") / "references"
    folder.mkdir(parents=True, exist_ok=True)
    next_ver = (asset.version or 1) + 1
    dest = folder / f"{asset.asset_uid}_v{next_ver}_{_safe_filename(file.filename or 'ref')}"
    content = await file.read()
    dest.write_bytes(content)

    rel = dict(asset.relations or {})
    history = list(rel.get("previous_versions") or [])
    history.append({"version": asset.version, "file_path": asset.file_path})
    rel["previous_versions"] = history
    asset.relations = rel
    asset.version = next_ver
    asset.file_path = str(dest.relative_to(settings.data_dir))
    asset.approval_status = "PENDING"
    if description.strip():
        asset.description = description.strip()
    db.commit()
    return {"id": asset.id, "version": asset.version, "file_path": asset.file_path}


@router.get("/assets/{asset_id}/file")
def serve_asset_file(asset_id: int, db: Session = Depends(get_db)):
    asset = db.query(Asset).filter_by(id=asset_id).first()
    if not asset or not asset.file_path:
        raise HTTPException(status_code=404, detail="Asset file not found.")
    resolved = (settings.data_dir / asset.file_path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Asset file missing on disk.")
    return FileResponse(str(resolved))


@router.post("/assets/{asset_id}/open-folder")
def open_asset_folder(asset_id: int, db: Session = Depends(get_db)):
    """Open the containing local folder on disk (scoped strictly inside settings.data_dir)."""
    import subprocess

    asset = db.query(Asset).filter_by(id=asset_id).first()
    if not asset or not asset.file_path:
        raise HTTPException(status_code=404, detail="Asset file not found.")
    resolved = (settings.data_dir / asset.file_path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Asset file missing on disk.")
    folder = resolved.parent
    opened = False
    try:
        subprocess.Popen(["xdg-open", str(folder)], start_new_session=True)
        opened = True
    except Exception:  # noqa: BLE001
        opened = False
    return {"opened": opened, "file_path": str(resolved), "folder_path": str(folder)}
