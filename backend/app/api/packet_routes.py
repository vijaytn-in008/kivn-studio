"""Phase 3 — Two Human Gates, Unified Follow-Along Production Packet, Budget/Timing Guardrails & ChatGPT Thumbnails."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.adapters.chatgpt import adapter as chatgpt_adapter
from app.adapters.claude import adapter as claude_adapter
from app.adapters.gemini import adapter as gemini_adapter
from app.adapters.image_gen.adapter import prepare_image_engine_in_browser
from app.brain_service import (
    CALKITH_CAMERA_MATRIX,
    CALKITH_MUSCLE_GROUPS,
    get_assets_readiness,
    get_or_seed_channel_brain,
    normalize_ai_routing,
)
from app.browser.runtime import AccountAccessDenied
from app.config import settings
from app.db import get_db
from app.models import (
    AgentLog,
    AgentTask,
    EditingProject,
    ProductionPacket,
    Project,
    PublishingRecord,
    Scene,
    ScriptVersion,
)
from app.packet_service import (
    VALID_LAYOUT_SLOTS,
    VALID_MUSIC_ENVELOPES,
    VALID_PACING_MODES,
    VALID_SOURCE_TYPES,
    apply_targeted_semantic_patch,
    build_allowed_patch_map,
    build_monochrome_thumbnail_prompt,
    build_packet_generation_prompt,
    build_schema_repair_prompt,
    build_targeted_semantic_patch_prompt,
    build_tighten_timing_prompt,
    extract_json_object,
    get_or_build_packet_record,
    render_monochrome_diagram_card,
    reopen_gate_on_edit,
    resolve_matched_sketch_layout_refs,
    reverse_and_reset_gate1,
    sync_packet_to_project_tables,
    validate_packet_payload,
)
from app.workflow import STAGE_INDEX, advance_project, record_approval

router = APIRouter(prefix="/api/packets", tags=["production-packets"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_packet(db: Session, pkt: ProductionPacket) -> dict[str, Any]:
    project = db.query(Project).filter_by(id=pkt.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    brain = get_or_seed_channel_brain(db, project.channel_id)
    vkit = dict(brain.visual_kit or {})
    pub = db.query(PublishingRecord).filter_by(project_id=project.id).first()
    edit = db.query(EditingProject).filter_by(project_id=project.id).first()
    latest_script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project.id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )

    reval = validate_packet_payload(
        {
            "concept": pkt.concept or {},
            "script": pkt.full_script or {},
            "scenes": pkt.scenes_json or [],
            "thumbnail_prompt": pkt.thumbnail_prompt or "",
            "seo": pkt.seo_json or {},
            "music_direction": pkt.music_direction_json or {},
        },
        db=db,
        channel_id=project.channel_id,
        video_format=project.format,
        target_total_sec=project.target_duration_sec,
    )

    # Resolve matched @Calkith_Sketch approved layout refs for each scene
    scenes_enriched: list[dict[str, Any]] = []
    timing_by_num = {int(t["scene_number"]): t for t in (reval["timing_validation"].get("scenes") or [])}
    for sc in reval["scenes"]:
        refs = resolve_matched_sketch_layout_refs(db, project.channel_id, str(sc.get("character_layout_ref") or ""))
        scenes_enriched.append(
            {
                **sc,
                "timing": timing_by_num.get(int(sc["scene_number"])),
                "matched_refs": refs,
                "matched_ref_path": refs[0]["abs_path"] if refs else "",
            }
        )

    thumb_exists = bool(pub and pub.thumbnail_path and (settings.data_dir / pub.thumbnail_path).exists())
    has_video = bool(edit and edit.output_path and (settings.data_dir / edit.output_path).exists())

    return {
        "id": pkt.id,
        "project_id": project.id,
        "project_title": project.title,
        "project_stage": project.stage,
        "project_format": project.format,
        "target_duration_sec": int(project.target_duration_sec or 30),
        "channel_id": project.channel_id,
        "available_emotions": [
            {"emotion_key": c["emotion_key"], "label": c["label"], "status": c.get("status", "PENDING")}
            for c in (brain.emotions_json if isinstance(brain.emotions_json, list) else [])
            if isinstance(c, dict) and c.get("emotion_key")
        ],
        "available_props": [
            {
                "prop_key": c["prop_key"],
                "label": c["label"],
                "category": c.get("category", "custom"),
                "status": c.get("status", "PENDING"),
                "is_active": bool(c.get("is_active", True)),
                "has_image": bool(c.get("reference_image_asset_id")),
            }
            for c in (brain.props_library_json if isinstance(brain.props_library_json, list) else [])
            if isinstance(c, dict) and c.get("prop_key") and c.get("is_active", True)
        ],
        "status": pkt.status,
        "concept": reval["concept"],
        "full_script": reval["full_script"],
        "scenes": scenes_enriched,
        "thumbnail_prompt": reval["thumbnail_prompt"],
        "seo": reval["seo"],
        "music_direction": reval["music_direction"],
        "packet_history_count": len(pkt.packet_history_json) if isinstance(pkt.packet_history_json, list) else 0,
        "packet_history": [
            {
                "archive_version": h.get("archive_version"),
                "status": h.get("status", "SUPERSEDED"),
                "archived_at": h.get("archived_at"),
                "reason": h.get("reason", ""),
                "previous_project_stage": h.get("previous_project_stage"),
                "scene_count": len(h.get("scenes_json") or []),
            }
            for h in (pkt.packet_history_json if isinstance(pkt.packet_history_json, list) else [])[-10:]
        ],
        "credit_summary": reval["credit_summary"],
        "timing_validation": reval["timing_validation"],
        "validation": {
            "valid": reval["valid"],
            "errors": reval["errors"],
            "warnings": reval["warnings"],
            "validation_issues": reval.get("validation_issues") or [],
        },
        "tighten_timing_prompt": build_tighten_timing_prompt(reval["scenes"], reval["timing_validation"]),
        "generator_service": pkt.generator_service,
        "generator_account": pkt.generator_account,
        "repaired_once": pkt.repaired_once,
        "gate1": {
            "approved": bool(pkt.gate1_approved),
            "safety_checked": bool(pkt.gate1_safety_checked or (latest_script.safety_checked if latest_script else False)),
            "notes": pkt.gate1_notes or "",
            "approved_at": pkt.gate1_approved_at.isoformat() if pkt.gate1_approved_at else None,
            "checklist": (brain.gate_checklists or {}).get("gate_1", []),
        },
        "gate2": {
            "approved": bool(pkt.gate2_approved),
            "follow_along_checked": bool(pkt.gate2_follow_along_checked),
            "synthetic_content_disclosed": bool(pkt.gate2_synthetic_disclosed or (pub.synthetic_content_disclosed if pub else False)),
            "notes": pkt.gate2_notes or "",
            "approved_at": pkt.gate2_approved_at.isoformat() if pkt.gate2_approved_at else None,
            "checklist": (brain.gate_checklists or {}).get("gate_2", []),
            "has_rendered_video": has_video,
            "rendered_video_path": edit.output_path if edit else None,
            "qa_report": edit.qa_report if edit else {},
            "has_thumbnail": thumb_exists,
            "thumbnail_path": pub.thumbnail_path if pub else "",
        },
        "options": {
            "source_types": list(VALID_SOURCE_TYPES),
            "layout_slots": list(VALID_LAYOUT_SLOTS),
            "pacing_modes": list(VALID_PACING_MODES),
            "music_envelopes": list(VALID_MUSIC_ENVELOPES),
            "camera_angles": list((vkit.get("camera_angle_matrix") or CALKITH_CAMERA_MATRIX).keys()),
            "muscle_groups_11": list(vkit.get("muscle_groups") or CALKITH_MUSCLE_GROUPS),
            "approved_sketch_refs": resolve_matched_sketch_layout_refs(db, project.channel_id, ""),
        },
        "assets_readiness": get_assets_readiness(db, project.channel_id),
    }


@router.get("/projects/{project_id}")
def get_production_packet(project_id: int, db: Session = Depends(get_db)):
    pkt = get_or_build_packet_record(db, project_id)
    return _serialize_packet(db, pkt)


class PacketPromptIn(BaseModel):
    mode: str = "full"  # full | tighten_timing
    target_duration_sec: int | None = None


@router.post("/projects/{project_id}/prompt")
def build_packet_prompt(project_id: int, payload: PacketPromptIn, db: Session = Depends(get_db)):
    if payload.target_duration_sec is not None and payload.target_duration_sec >= 5:
        proj = db.query(Project).filter_by(id=project_id).first()
        if proj:
            proj.target_duration_sec = int(payload.target_duration_sec)
            db.commit()
    if payload.mode == "tighten_timing":
        pkt = get_or_build_packet_record(db, project_id)
        data = _serialize_packet(db, pkt)
        return {
            "mode": "tighten_timing",
            "prompt": data["tighten_timing_prompt"],
            "target_service": pkt.generator_service or "claude",
        }
    res = build_packet_generation_prompt(db, project_id)
    return {"mode": "full", **res}


class GeneratePacketIn(BaseModel):
    service_key: str | None = None  # defaults to Channel Brain script routing ('claude')
    account_key: str | None = None
    attach_approved_refs: bool = True
    layout_ref_hint: str = ""
    target_duration_sec: int | None = None
    raw_json_override: str | None = None  # manual paste fallback


@router.post("/projects/{project_id}/generate")
def generate_production_packet(project_id: int, payload: GeneratePacketIn, db: Session = Depends(get_db)):
    """Generate unified Production Packet JSON (default Claude) with 1 automatic schema-repair retry."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if payload.target_duration_sec is not None and payload.target_duration_sec >= 5:
        project.target_duration_sec = int(payload.target_duration_sec)
        db.commit()
        db.refresh(project)
    pkt = get_or_build_packet_record(db, project_id)
    brain = get_or_seed_channel_brain(db, project.channel_id)
    routing = normalize_ai_routing(brain.ai_routing)
    script_route = routing.get("script", {"primary": "claude", "primary_account": "", "fallback": ["chatgpt", "gemini"], "fallback_account": ""})

    chosen_service = (payload.service_key or script_route.get("primary") or "claude").strip().lower()
    adapters = {
        "claude": claude_adapter.run_prompt,
        "chatgpt": chatgpt_adapter.run_prompt,
        "gemini": gemini_adapter.run_prompt,
    }
    if chosen_service not in adapters:
        raise HTTPException(status_code=400, detail="service_key must be claude, chatgpt, or gemini.")

    chosen_account = (
        payload.account_key.strip()
        if payload.account_key and payload.account_key.strip()
        else (str(script_route.get("primary_account") or "").strip() or None)
    )

    prompt_bundle = build_packet_generation_prompt(db, project_id)
    ref_paths: list[str] = []
    if payload.attach_approved_refs:
        refs = resolve_matched_sketch_layout_refs(db, project.channel_id, payload.layout_ref_hint)
        seen_paths: set[str] = set()
        for r in refs[:4]:
            if r["abs_path"] not in seen_paths:
                seen_paths.add(r["abs_path"])
                ref_paths.append(r["abs_path"])
        for p in (prompt_bundle.get("reference_image_paths") or []):
            if p not in seen_paths:
                seen_paths.add(p)
                ref_paths.append(p)
        ref_paths = ref_paths[:6]
    repaired_once = False
    raw_text = (payload.raw_json_override or "").strip()
    used_service = chosen_service

    if not raw_text:
        try:
            res = adapters[chosen_service](
                prompt_bundle["prompt"],
                account_key=chosen_account,
                reference_image_paths=ref_paths or None,
                expected_stage_contract="claude_production_packet",
            )
        except AccountAccessDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if isinstance(res.data, dict) and res.data.get("json_repair_attempted"):
            repaired_once = True
        if res.status != "SUCCEEDED":
            return {
                "status": res.status,
                "pause_reason": res.pause_reason,
                "message": res.message,
                "external_url": res.external_url,
                "screenshot_path": res.screenshot_path,
                "error_code": (res.data or {}).get("error_code"),
                "missing_keys": list((res.data or {}).get("missing_keys") or []),
                "raw_text": str((res.data or {}).get("raw_text") or (res.data or {}).get("response_text") or ""),
                "repaired_once": repaired_once,
                "prompt": prompt_bundle["prompt"],
                "attached_refs": ref_paths,
                "packet": _serialize_packet(db, pkt),
            }
        raw_text = str((res.data or {}).get("response_text") or "")

    # Attempt 1 parse + validate
    parse_errors: list[str] = []
    syntax_failed = False
    validated: dict[str, Any] | None = None
    parsed_obj: dict[str, Any] | None = None
    try:
        parsed_obj = extract_json_object(raw_text)
        validated = validate_packet_payload(
            parsed_obj,
            db=db,
            channel_id=project.channel_id,
            video_format=project.format,
            target_total_sec=project.target_duration_sec,
        )
        if not validated["valid"]:
            parse_errors = list(validated["errors"])
    except Exception as exc:  # noqa: BLE001
        syntax_failed = True
        parse_errors = [str(exc)]

    # Stage A: 1 automatic JSON syntax/top-level-key repair ONLY when syntax parsing failed
    # (Skip if browser runner already executed its 1x same-tab syntax repair!)
    if syntax_failed and not payload.raw_json_override and not repaired_once:
        repaired_once = True
        repair_prompt = build_schema_repair_prompt(raw_text, parse_errors)
        try:
            rep_res = adapters[chosen_service](repair_prompt, account_key=chosen_account)
            if rep_res.status == "SUCCEEDED":
                raw_text = str((rep_res.data or {}).get("response_text") or "")
                parsed_obj = extract_json_object(raw_text)
                validated = validate_packet_payload(
                    parsed_obj,
                    db=db,
                    channel_id=project.channel_id,
                    video_format=project.format,
                    target_total_sec=project.target_duration_sec,
                )
                syntax_failed = False
                parse_errors = [] if validated["valid"] else list(validated["errors"])
        except Exception as exc:  # noqa: BLE001
            parse_errors.append(f"Auto-repair failed: {exc}")

    if validated is None:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Production Packet JSON could not be parsed after 1 repair attempt.",
                "errors": parse_errors,
                "raw_text": raw_text[:4000],
            },
        )

    # Save the valid draft IMMEDIATELY so nothing Claude produced is ever lost
    reopen_gate_on_edit(db, project_id, gate="gate1", reason="Regenerated Production Packet")
    pkt.concept = validated["concept"]
    pkt.full_script = validated["full_script"]
    pkt.scenes_json = validated["scenes"]
    pkt.thumbnail_prompt = validated["thumbnail_prompt"]
    pkt.seo_json = validated["seo"]
    pkt.music_direction_json = validated["music_direction"]
    pkt.credit_summary = validated["credit_summary"]
    pkt.timing_validation = validated["timing_validation"]
    pkt.generator_service = used_service
    pkt.generator_account = chosen_account
    pkt.repaired_once = repaired_once
    pkt.raw_json = raw_text
    sync_packet_to_project_tables(db, pkt, project)
    db.commit()
    db.refresh(pkt)

    # Stage B: Targeted same-tab semantic field-patch repair (max 1, hard errors ONLY, strict allowlist merge)
    patched_fields: list[str] = []
    semantic_patch_attempted = False
    hard_issues = list(validated.get("validation_issues") or [])
    if hard_issues and not payload.raw_json_override:
        semantic_patch_attempted = True
        patch_res = _run_targeted_semantic_patch(
            db=db,
            project=project,
            pkt=pkt,
            validated=validated,
            service_key=chosen_service,
            account_key=chosen_account,
        )
        patched_fields = list(patch_res.get("applied_fields") or [])
        validated = patch_res["validated"]

    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO" if validated["valid"] else "WARNING",
            adapter=f"{used_service}_packet_generator",
            message=(
                f"Saved Production Packet ({len(validated['scenes'])} scenes, "
                f"{validated['credit_summary']['total_flow_credits']} Flow credits, "
                f"repaired={repaired_once}, patched={len(patched_fields)})."
            ),
        )
    )
    db.commit()
    db.refresh(pkt)
    status_label = (
        f"{used_service.upper()} (auto-patched {len(patched_fields)} issue{'s' if len(patched_fields) != 1 else ''})"
        if patched_fields
        else (f"{used_service.upper()} (auto-repaired)" if repaired_once else used_service.upper())
    )
    return {
        "status": "SUCCEEDED",
        "repaired_once": repaired_once,
        "semantic_patch_attempted": semantic_patch_attempted,
        "patched_count": len(patched_fields),
        "patched_fields": patched_fields,
        "status_label": status_label,
        "valid": validated["valid"],
        "errors": validated["errors"],
        "packet": _serialize_packet(db, pkt),
    }


def _run_targeted_semantic_patch(
    *,
    db: Session,
    project: Project,
    pkt: ProductionPacket,
    validated: dict[str, Any],
    service_key: str,
    account_key: str | None,
) -> dict[str, Any]:
    """Run at most 1 tiny same-tab patch prompt and merge strictly via Python allowlist."""
    from app.adapters.web_chat_runner import run_same_tab_followup_prompt

    issues = list(validated.get("validation_issues") or [])
    if not issues:
        return {"status": "NO_ERRORS", "applied_fields": [], "validated": validated, "message": "No hard validation errors to patch."}

    packet_dict = {
        "concept": dict(pkt.concept or {}),
        "script": dict(pkt.full_script or {}),
        "scenes": list(pkt.scenes_json or []),
        "thumbnail_prompt": pkt.thumbnail_prompt or "",
        "seo": dict(pkt.seo_json or {}),
        "music_direction": dict(pkt.music_direction_json or {}),
    }
    allowed_map = build_allowed_patch_map(issues)
    if not allowed_map.get("scenes") and not allowed_map.get("packet"):
        return {"status": "NO_PATCHABLE_FIELDS", "applied_fields": [], "validated": validated, "message": "Errors require manual adjustment (e.g., scene count or credit cap)."}

    patch_prompt = build_targeted_semantic_patch_prompt(packet_dict, issues)
    adapter_dirs = {
        "claude": Path(claude_adapter.__file__).parent,
        "chatgpt": Path(chatgpt_adapter.__file__).parent,
        "gemini": Path(gemini_adapter.__file__).parent,
    }
    target_svc = service_key if service_key in adapter_dirs else "claude"
    try:
        res = run_same_tab_followup_prompt(
            service_key=target_svc,
            adapter_dir=adapter_dirs[target_svc],
            prompt_text=patch_prompt,
            account_key=account_key,
            max_wait_sec=90,
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "PAUSED_FOR_HUMAN", "applied_fields": [], "validated": validated, "message": f"Patch skipped: {exc}"}

    if res.status != "SUCCEEDED":
        return {"status": res.status, "pause_reason": res.pause_reason, "applied_fields": [], "validated": validated, "message": res.message}

    patch_raw = str((res.data or {}).get("response_text") or "")
    try:
        patch_obj = extract_json_object(patch_raw)
    except Exception as exc:  # noqa: BLE001
        return {"status": "PAUSED_FOR_HUMAN", "pause_reason": "INCOMPLETE_JSON", "applied_fields": [], "validated": validated, "message": f"Patch JSON could not be parsed: {exc}"}

    merged, applied = apply_targeted_semantic_patch(packet_dict, patch_obj, allowed_map)
    if not applied:
        return {"status": "PAUSED_FOR_HUMAN", "pause_reason": "NO_ALLOWED_CHANGES", "applied_fields": [], "validated": validated, "message": "Patch contained no allowlisted fixes."}

    revalidated = validate_packet_payload(
        merged,
        db=db,
        channel_id=project.channel_id,
        video_format=project.format,
        target_total_sec=project.target_duration_sec,
    )
    pkt.concept = revalidated["concept"]
    pkt.full_script = revalidated["full_script"]
    pkt.scenes_json = revalidated["scenes"]
    pkt.thumbnail_prompt = revalidated["thumbnail_prompt"]
    pkt.seo_json = revalidated["seo"]
    pkt.music_direction_json = revalidated["music_direction"]
    pkt.credit_summary = revalidated["credit_summary"]
    pkt.timing_validation = revalidated["timing_validation"]
    sync_packet_to_project_tables(db, pkt, project)
    db.commit()
    db.refresh(pkt)
    return {
        "status": "SUCCEEDED" if revalidated["valid"] else "PARTIAL",
        "applied_fields": applied,
        "validated": revalidated,
        "message": f"Patched {len(applied)} field(s): {', '.join(applied[:6])}",
    }


class PatchErrorsIn(BaseModel):
    service_key: str | None = None
    account_key: str | None = None


@router.post("/projects/{project_id}/patch-validation-errors")
def patch_packet_validation_errors(project_id: int, payload: PatchErrorsIn, db: Session = Depends(get_db)):
    """1-click targeted same-tab semantic patch for an already-saved Gate 1 draft (never regenerates full packet)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    pkt = get_or_build_packet_record(db, project_id)
    validated = validate_packet_payload(
        {
            "concept": pkt.concept or {},
            "script": pkt.full_script or {},
            "scenes": pkt.scenes_json or [],
            "thumbnail_prompt": pkt.thumbnail_prompt or "",
            "seo": pkt.seo_json or {},
            "music_direction": pkt.music_direction_json or {},
        },
        db=db,
        channel_id=project.channel_id,
        video_format=project.format,
        target_total_sec=project.target_duration_sec,
    )
    if validated["valid"]:
        return {"status": "NO_ERRORS", "patched_count": 0, "patched_fields": [], "message": "Packet already has zero hard validation errors.", "packet": _serialize_packet(db, pkt)}

    chosen_service = (payload.service_key or pkt.generator_service or "claude").strip().lower()
    chosen_account = (payload.account_key or pkt.generator_account or "").strip() or None
    out = _run_targeted_semantic_patch(
        db=db,
        project=project,
        pkt=pkt,
        validated=validated,
        service_key=chosen_service,
        account_key=chosen_account,
    )
    return {
        "status": out["status"],
        "pause_reason": out.get("pause_reason"),
        "patched_count": len(out.get("applied_fields") or []),
        "patched_fields": out.get("applied_fields") or [],
        "message": out.get("message", ""),
        "packet": _serialize_packet(db, pkt),
    }


class PacketSaveIn(BaseModel):
    raw_json: str | None = None
    concept: dict[str, Any] | None = None
    full_script: dict[str, Any] | None = None
    scenes: list[dict[str, Any]] | None = None
    thumbnail_prompt: str | None = None
    seo: dict[str, Any] | None = None
    music_direction: dict[str, Any] | None = None
    target_duration_sec: int | None = None


@router.put("/projects/{project_id}")
def save_production_packet(project_id: int, payload: PacketSaveIn, db: Session = Depends(get_db)):
    """Save manual JSON or inline Gate 1 packet edits; reopens Gate 1 cleanly if already approved."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if payload.target_duration_sec is not None and payload.target_duration_sec >= 5:
        project.target_duration_sec = int(payload.target_duration_sec)
    pkt = get_or_build_packet_record(db, project_id)

    if payload.raw_json and payload.raw_json.strip():
        try:
            merged = extract_json_object(payload.raw_json)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Invalid Packet JSON: {exc}") from exc
    else:
        merged = {
            "concept": payload.concept if payload.concept is not None else (pkt.concept or {}),
            "script": payload.full_script if payload.full_script is not None else (pkt.full_script or {}),
            "scenes": payload.scenes if payload.scenes is not None else (pkt.scenes_json or []),
            "thumbnail_prompt": payload.thumbnail_prompt if payload.thumbnail_prompt is not None else (pkt.thumbnail_prompt or ""),
            "seo": payload.seo if payload.seo is not None else (pkt.seo_json or {}),
            "music_direction": payload.music_direction if payload.music_direction is not None else (pkt.music_direction_json or {}),
        }

    validated = validate_packet_payload(
        merged,
        db=db,
        channel_id=project.channel_id,
        video_format=project.format,
        target_total_sec=project.target_duration_sec,
    )
    reopen_gate_on_edit(db, project_id, gate="gate1", reason="Updated Production Packet fields")
    pkt.concept = validated["concept"]
    pkt.full_script = validated["full_script"]
    pkt.scenes_json = validated["scenes"]
    pkt.thumbnail_prompt = validated["thumbnail_prompt"]
    pkt.seo_json = validated["seo"]
    pkt.music_direction_json = validated["music_direction"]
    pkt.credit_summary = validated["credit_summary"]
    pkt.timing_validation = validated["timing_validation"]
    if payload.raw_json:
        pkt.raw_json = payload.raw_json.strip()
    sync_packet_to_project_tables(db, pkt, project)
    db.commit()
    db.refresh(pkt)
    return _serialize_packet(db, pkt)


class DiagramCardIn(BaseModel):
    title: str | None = None
    cues_text: str | None = None
    duration_sec: float | None = None


@router.post("/projects/{project_id}/scenes/{scene_number}/diagram-card", status_code=201)
def create_scene_diagram_card(
    project_id: int,
    scene_number: int,
    payload: DiagramCardIn | None = None,
    db: Session = Depends(get_db),
):
    """Render a 0-Flow-credit monochrome #F4F3EE Pillow diagram card + MP4 clip for a scene."""
    pkt = get_or_build_packet_record(db, project_id)
    sc = next((s for s in (pkt.scenes_json or []) if int(s.get("scene_number") or 0) == scene_number), None)
    title = (payload.title if payload and payload.title else "") or f"Scene {scene_number}: {(sc or {}).get('tempo_cue') or 'Form Cue'}"
    cues = (payload.cues_text if payload and payload.cues_text else "") or (
        (sc or {}).get("diagram_card_text")
        or f"{(sc or {}).get('start_position', '')} -> {(sc or {}).get('end_position', '')}".strip(" ->")
    )
    dur = float(payload.duration_sec if payload and payload.duration_sec else (sc or {}).get("target_duration_sec") or 4.0)
    try:
        out = render_monochrome_diagram_card(
            db,
            project_id=project_id,
            scene_number=scene_number,
            title=title,
            cues_text=cues,
            active_muscles=list((sc or {}).get("active_muscles_11_group") or []),
            tempo_cue=str((sc or {}).get("tempo_cue") or ""),
            duration_sec=dur,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return out


class Gate1ApproveIn(BaseModel):
    safety_checked: bool = False
    allow_timing_override: bool = False
    notes: str = ""


@router.post("/projects/{project_id}/gate1/approve")
def approve_gate1(project_id: int, payload: Gate1ApproveIn, db: Session = Depends(get_db)):
    """Sign Gate 1 (Pre-Generation) enforcing 4-6 scenes, <=50 Flow credits, biomechanics, and safety checkbox."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    pkt = get_or_build_packet_record(db, project_id)
    data = _serialize_packet(db, pkt)

    if not payload.safety_checked:
        raise HTTPException(
            status_code=409,
            detail="Gate 1 blocked: confirm the exercise-form safety checkbox before unlocking clip generation.",
        )
    if not data["validation"]["valid"]:
        raise HTTPException(
            status_code=409,
            detail={"code": "PACKET_INVALID", "errors": data["validation"]["errors"]},
        )
    if not data["timing_validation"]["all_fit"] and not payload.allow_timing_override:
        raise HTTPException(
            status_code=409,
            detail=(
                "Gate 1 blocked: one or more scenes exceed 2.3–2.5 words/sec (+0.35s buffer). "
                "Use 'Tighten Timing' or pass explicit timing override."
            ),
        )

    sync_packet_to_project_tables(db, pkt, project)
    latest_script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    if latest_script:
        latest_script.safety_checked = True
        latest_script.status = "APPROVED"
        project.current_script_version = latest_script.version
    db.commit()

    # Collapse workflow smoothly to FLOW_QUEUED when approving Gate 1 pre-generation
    idx = STAGE_INDEX.get(project.stage, 0)
    if idx < STAGE_INDEX["SCRIPT_REVIEW"]:
        project.stage = "SCRIPT_REVIEW"
        db.commit()
    if project.stage == "SCRIPT_REVIEW":
        record_approval(db, project, to_stage="SCRIPT_APPROVED", approved_by="human", notes=payload.notes or "Gate 1 pre-generation approval")
        advance_project(db, project, target_stage="SCRIPT_APPROVED", actor="human")
    if project.stage == "SCRIPT_APPROVED":
        advance_project(db, project, target_stage="ASSETS_READY", actor="human")
    if project.stage == "ASSETS_READY":
        record_approval(db, project, to_stage="FLOW_QUEUED", approved_by="human", notes=payload.notes or "Gate 1 packet approved")
        advance_project(db, project, target_stage="FLOW_QUEUED", actor="human")

    pkt.gate1_approved = True
    pkt.gate1_safety_checked = True
    pkt.gate1_notes = payload.notes.strip()
    pkt.gate1_approved_at = _utcnow()
    pkt.status = "GATE1_APPROVED"
    db.commit()

    # Phase 4: Run Strong Male Kokoro Audio-First Engine automatically on Gate 1 approval
    audio_first_res: dict[str, Any] | None = None
    try:
        from app.adapters.tts.kokoro_backend import get_tts_status
        from app.audio_first_service import run_audio_first_for_project

        if get_tts_status().get("ready"):
            audio_first_res = run_audio_first_for_project(db, project_id)
    except Exception as exc:  # noqa: BLE001
        db.add(AgentLog(project_id=project_id, level="WARNING", adapter="kokoro_audio_first", message=f"Audio-first auto-run skipped/paused: {exc}"))
        db.commit()

    out = _serialize_packet(db, pkt)
    if audio_first_res is not None:
        out["audio_first"] = audio_first_res
    return out


class Gate2ApproveIn(BaseModel):
    follow_along_checked: bool = False
    synthetic_content_disclosed: bool = False
    notes: str = ""


@router.post("/projects/{project_id}/gate2/approve")
def approve_gate2(project_id: int, payload: Gate2ApproveIn, db: Session = Depends(get_db)):
    """Sign Gate 2 (Post-Edit Final Review) with Physical Follow-Along Check + Synthetic Disclosure."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    pkt = get_or_build_packet_record(db, project_id)
    edit = db.query(EditingProject).filter_by(project_id=project_id).first()
    pub = db.query(PublishingRecord).filter_by(project_id=project_id).first()
    if not pub:
        pub = PublishingRecord(project_id=project_id, title=project.title)
        db.add(pub)
        db.commit()
        db.refresh(pub)

    if not edit or not edit.output_path or not (settings.data_dir / edit.output_path).exists():
        raise HTTPException(status_code=409, detail="Gate 2 blocked: render the edited video first.")
    if not pub.thumbnail_path or not (settings.data_dir / pub.thumbnail_path).exists():
        raise HTTPException(status_code=409, detail="Gate 2 blocked: generate or upload a thumbnail first.")
    if not payload.follow_along_checked:
        raise HTTPException(
            status_code=409,
            detail="Gate 2 blocked: confirm 'Physical Follow-Along Check' before approving for YouTube Studio.",
        )

    pub.synthetic_content_disclosed = bool(payload.synthetic_content_disclosed)
    pub.seo_approved = True
    pkt.gate2_approved = True
    pkt.gate2_follow_along_checked = True
    pkt.gate2_synthetic_disclosed = bool(payload.synthetic_content_disclosed)
    pkt.gate2_notes = payload.notes.strip()
    pkt.gate2_approved_at = _utcnow()
    pkt.status = "GATE2_APPROVED"
    db.commit()

    # Collapse final review + SEO approval cleanly to UPLOAD_READY (never skips public safety confirmation!)
    if STAGE_INDEX.get(project.stage, 0) < STAGE_INDEX["HUMAN_REVIEW"]:
        project.stage = "HUMAN_REVIEW"
        db.commit()
    if project.stage == "HUMAN_REVIEW":
        record_approval(db, project, to_stage="SEO_READY", approved_by="human", notes=payload.notes or "Gate 2 follow-along + QA approved")
        advance_project(db, project, target_stage="SEO_READY", actor="human")
    if project.stage == "SEO_READY":
        record_approval(db, project, to_stage="UPLOAD_READY", approved_by="human", notes=payload.notes or "Gate 2 packaging + synthetic disclosure approved")
        advance_project(db, project, target_stage="UPLOAD_READY", actor="human")

    return _serialize_packet(db, pkt)


class ChatGptThumbnailIn(BaseModel):
    account_key: str | None = None
    attach_approved_ref: bool = True
    layout_ref_hint: str = ""
    custom_prompt: str | None = None


class ReverseGate1In(BaseModel):
    reason: str = ""
    clear_scenes: bool = True


@router.post("/projects/{project_id}/gate1/reverse-and-reset")
def reverse_gate1_endpoint(project_id: int, payload: ReverseGate1In | None = None, db: Session = Depends(get_db)):
    """Archive current packet + script as SUPERSEDED, reset Gate 1 & stage to SCRIPT_DRAFT cleanly."""
    body = payload or ReverseGate1In()
    try:
        res = reverse_and_reset_gate1(
            db,
            project_id,
            reason=body.reason,
            clear_scenes=body.clear_scenes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    pkt = get_or_build_packet_record(db, project_id)
    return {**res, "packet": _serialize_packet(db, pkt)}


@router.post("/projects/{project_id}/thumbnail-chatgpt")
def send_thumbnail_to_chatgpt(project_id: int, payload: ChatGptThumbnailIn, db: Session = Depends(get_db)):
    """Route monochrome @Calkith_Sketch thumbnail generation strictly to chatgpt.com (0 Flow credits)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    pkt = get_or_build_packet_record(db, project_id)
    brain = get_or_seed_channel_brain(db, project.channel_id)
    routing = normalize_ai_routing(brain.ai_routing)
    thumb_route = routing.get("thumbnail", {"primary": "chatgpt", "primary_account": ""})
    acct_key = (
        payload.account_key.strip()
        if payload.account_key and payload.account_key.strip()
        else (str(thumb_route.get("primary_account") or "").strip() or None)
    )

    prompt_txt = (
        (payload.custom_prompt or "").strip()
        or (pkt.thumbnail_prompt or "").strip()
        or build_monochrome_thumbnail_prompt(
            title=project.title,
            focus_cue=(pkt.concept or {}).get("teaching_point", ""),
            video_format=project.format,
        )
    )

    refs = resolve_matched_sketch_layout_refs(db, project.channel_id, payload.layout_ref_hint) if payload.attach_approved_ref else []
    ref_paths = [r["abs_path"] for r in refs[:3]]
    if payload.attach_approved_ref and not ref_paths:
        readiness = get_assets_readiness(db, project.channel_id)
        ref_paths = [str(a["abs_path"]) for a in (readiness.get("approved_visual_assets") or []) if a.get("abs_path")][:3]

    # Reuse web_chat_runner file attach + ChatGPT session, or prepare_image_engine_in_browser fallback
    try:
        res = chatgpt_adapter.run_prompt(
            prompt_txt,
            account_key=acct_key,
            reference_image_paths=ref_paths or None,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception:  # noqa: BLE001
        res = prepare_image_engine_in_browser(
            engine_key="chatgpt_image",
            prompt_text=prompt_txt,
            account_key=acct_key,
        )

    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="chatgpt_thumbnail",
            message=f"Routed monochrome thumbnail to ChatGPT (0 Flow credits, attached_refs={len(ref_paths)}).",
        )
    )
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "prompt": prompt_txt,
        "attached_refs": ref_paths,
        "credits_used": 0,
    }
