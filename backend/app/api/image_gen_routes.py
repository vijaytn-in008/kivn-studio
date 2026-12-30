"""Browser-first Image Generation Engine API (Nano Banana / Google Flow / ChatGPT Images).

Zero mandatory API keys. Always pauses cleanly for human credit/credential review.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.image_gen.adapter import (
    IMAGE_ENGINES,
    build_reference_image_prompt,
    prepare_image_engine_in_browser,
)
from app.browser.runtime import AccountAccessDenied
from app.config import settings
from app.db import get_db
from app.models import (
    AccountServiceSession,
    AgentLog,
    Asset,
    BrowserAccount,
    Channel,
    Project,
)

router = APIRouter(prefix="/api/image-gen", tags=["image-gen"])

ALLOWED_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_filename(name: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(name or "image.png").name).strip("_")
    return stem[:90] or "image.png"


class RefPromptIn(BaseModel):
    kind: str = "character_reference"  # character_reference | scene_frame | thumbnail
    scene_hint: str = ""


class PrepareIn(BaseModel):
    engine_key: str = "nano_banana_gemini"
    prompt_text: str = Field(default="")
    account_key: str | None = None
    project_id: int | None = None
    channel_id: int | None = None
    stage: str | None = None
    attach_approved_refs: bool = True
    reference_image_paths: list[str] | None = None


@router.get("/engines")
def list_image_engines(db: Session = Depends(get_db)):
    accounts = db.query(BrowserAccount).order_by(BrowserAccount.id.asc()).all()
    acct_sessions = {
        (s.account_key, s.service_key): s for s in db.query(AccountServiceSession).all()
    }
    out: list[dict[str, Any]] = []
    for key, eng in IMAGE_ENGINES.items():
        svc = eng["service_key"]
        routed = next((a for a in accounts if svc in (a.default_for_services or [])), None)
        if not routed:
            routed = next((a for a in accounts if svc in (a.allowed_services or [])), None)
        sess = acct_sessions.get((routed.account_key, svc)) if routed else None
        out.append(
            {
                **eng,
                "routed_account_key": routed.account_key if routed else None,
                "routed_account_name": routed.display_name if routed else None,
                "status": sess.status if sess else "UNKNOWN",
                "last_checked_at": sess.last_checked_at.isoformat() if (sess and sess.last_checked_at) else None,
            }
        )
    return out


@router.post("/projects/{project_id}/reference-prompt")
def generate_reference_prompt(project_id: int, payload: RefPromptIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    prompt = build_reference_image_prompt(
        channel_name=channel.name if channel else "Kivn Studio",
        niche=channel.niche if channel else "Beginner calisthenics",
        title=project.title,
        video_format=project.format,
        kind=payload.kind,
        scene_hint=payload.scene_hint,
    )
    return {"prompt": prompt, "project_id": project.id, "kind": payload.kind}


@router.post("/prepare")
def prepare_engine_in_browser(payload: PrepareIn, db: Session = Depends(get_db)):
    from app.brain_service import get_assets_readiness, get_or_seed_channel_brain, normalize_ai_routing

    ref_paths = [p for p in (payload.reference_image_paths or []) if p and Path(p).exists()][:5]
    resolved_cid = payload.channel_id
    if payload.project_id:
        from app.inbox_service import get_active_flow_target, set_active_flow_target

        cur = get_active_flow_target(db)
        keep_scene = cur.get("scene_id") if cur and int(cur.get("project_id", 0)) == payload.project_id else None
        set_active_flow_target(db, payload.project_id, keep_scene)
        proj = db.query(Project).filter_by(id=payload.project_id).first()
        if proj and not resolved_cid:
            resolved_cid = proj.channel_id
        if payload.attach_approved_refs and not ref_paths and resolved_cid:
            readiness = get_assets_readiness(db, resolved_cid)
            ref_paths = [
                str(a["abs_path"])
                for a in (readiness.get("approved_visual_assets") or [])
                if a.get("abs_path") and Path(str(a["abs_path"])).exists()
            ][:5]
    elif payload.attach_approved_refs and not ref_paths and resolved_cid:
        readiness = get_assets_readiness(db, resolved_cid)
        ref_paths = [
            str(a["abs_path"])
            for a in (readiness.get("approved_visual_assets") or [])
            if a.get("abs_path") and Path(str(a["abs_path"])).exists()
        ][:5]

    stage_key = (payload.stage or "").strip()
    if not stage_key:
        stage_key = "thumbnail" if payload.engine_key == "chatgpt_image" else "visual"
    anchor_warning: str | None = None
    if stage_key == "thumbnail" and resolved_cid:
        brain_chk = get_or_seed_channel_brain(db, resolved_cid)
        vkit_chk = dict(brain_chk.visual_kit or {})
        tk_chk = dict(vkit_chk.get("thumbnail_kit") or {})
        slot_map = dict(vkit_chk.get("uploaded_slot_assets") or {})
        anchor_id = tk_chk.get("style_anchor_asset_id") or slot_map.get("thumbnail_style_anchor")
        if anchor_id:
            a_row = db.query(Asset).filter_by(id=int(anchor_id)).first()
            if a_row and a_row.file_path:
                abs_a = (settings.data_dir / a_row.file_path).resolve()
                if abs_a.exists() and str(abs_a) not in ref_paths:
                    ref_paths.insert(0, str(abs_a))
        else:
            anchor_warning = (
                "No Thumbnail Style Anchor uploaded in Channel Brain → Visual Kit → Thumbnail Style. "
                "Upload your reference image so ChatGPT matches your locked chalk-on-black look."
            )

    routed_account_key = (payload.account_key or "").strip() or None
    if not routed_account_key and resolved_cid:
        brain = get_or_seed_channel_brain(db, resolved_cid)
        stage_route = normalize_ai_routing(brain.ai_routing).get(stage_key, {})
        routed_account_key = str(stage_route.get("primary_account") or "").strip() or None

    try:
        res = prepare_image_engine_in_browser(
            engine_key=payload.engine_key,
            prompt_text=payload.prompt_text,
            account_key=routed_account_key,
            reference_image_paths=ref_paths or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    db.add(
        AgentLog(
            project_id=payload.project_id,
            level="INFO",
            adapter=IMAGE_ENGINES[payload.engine_key]["adapter_name"],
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
        "anchor_warning": anchor_warning,
        "data": res.data,
    }


@router.post("/projects/{project_id}/import-image", status_code=201)
async def import_generated_image(
    project_id: int,
    file: UploadFile = File(...),
    name: str = Form("Generated Reference Image"),
    asset_type: str = Form("reference_image"),
    engine_key: str = Form("nano_banana_gemini"),
    reusable: bool = Form(True),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_IMG_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported image extension '{ext}'. Allowed: {sorted(ALLOWED_IMG_EXTS)}")
    if asset_type not in ("reference_image", "character_profile", "supporting_image", "channel_logo"):
        asset_type = "reference_image"

    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    uid = f"ASSET-IMG-{uuid.uuid4().hex[:6].upper()}"
    folder = settings.data_dir / "channels" / (channel.slug if channel else "shared") / "references"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    dest = folder / f"{uid}_{_safe_filename(file.filename or 'ref.png')}"
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Image exceeds 25 MB limit.")
    dest.write_bytes(content)

    asset = Asset(
        asset_uid=uid,
        channel_id=project.channel_id,
        project_id=project.id,
        asset_type=asset_type,
        name=name.strip(),
        description=f"Imported from {engine_key} for Project #{project.id} ({project.title}).",
        file_path=str(dest.relative_to(settings.data_dir)),
        version=1,
        reusable=reusable,
        approval_status="PENDING",
        relations={"engine_key": engine_key, "project_id": project.id, "size_bytes": len(content)},
    )
    db.add(asset)
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="image_gen_import",
            message=f"Imported generated image {uid} ({name}) from {engine_key}.",
        )
    )
    db.commit()
    db.refresh(asset)
    return {
        "id": asset.id,
        "asset_uid": asset.asset_uid,
        "file_path": asset.file_path,
        "approval_status": asset.approval_status,
    }
