"""Prompt 4 — Google Flow Production Queue & Verified Clip Import API."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.adapters.google_flow.adapter import submit_scene_prompt, verify_video_clip
from app.browser.runtime import AccountAccessDenied, browser_runtime
from app.config import settings
from app.db import get_db
from app.inbox_service import (
    get_active_flow_target,
    get_downloads_watch_config,
    recompute_scene_and_project_status,
    retag_inbox_item,
    scan_downloads_folder,
    set_active_flow_target,
    set_downloads_watch_config,
)
from app.models import AgentLog, AgentTask, AppSetting, Asset, GeneratedClip, InboxItem, Project, Scene

router = APIRouter(prefix="/api/flow", tags=["flow"])

ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_filename(name: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(name or "clip.mp4").name).strip("_")
    return stem[:100] or "clip.mp4"


def _project_clips_dir(project_id: int) -> Path:
    folder = settings.data_dir / "projects" / str(project_id) / "flow_clips"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    return folder


EXCLUDED_QA_TAGS = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}


def _estimate_speech_stats(scene: Scene) -> dict[str, object]:
    """Estimate natural coaching narration duration vs. scene clip seconds."""
    text = (scene.narration_segment or "").strip()
    words = len(re.findall(r"\S+", text))
    # Unhurried neutral English coaching speed ~2.3 words/sec + 0.4s breath cushion
    est_sec = round((words / 2.3) + (0.4 if words else 0.0), 1)
    target_sec = float(scene.duration_sec or 5.0)
    fits = est_sec <= (target_sec + 0.4)
    # Google Flow supports ~4s/5s or ~8s generation windows
    recommended_flow_sec = 8 if max(target_sec, est_sec) > 5.0 else 4
    fit_note = (
        f"Narration (~{est_sec}s, {words} words) exceeds {target_sec:g}s clip — trim line, bump seconds/8s Flow clip, or replace audio cleanly with Kokoro in Editing."
        if text and not fits
        else ""
    )
    return {
        "word_count": words,
        "estimated_speech_sec": est_sec,
        "speech_fits_scene": fits,
        "recommended_flow_sec": recommended_flow_sec,
        "fit_note": fit_note,
    }


FLOW_AUDIO_MODES = ("silent_flow", "flow_scene_music")
FLOW_PROMPT_FORMATS = ("paragraph", "json")

_SCENE_MUSIC_CUE_PROMPTS = {
    "SUDDEN_HIT": "sharp percussive opening beat hit to grab attention, zero vocals.",
    "SUBTLE_BED": "subtle low-volume muted drum pulse, calm spacious background, zero vocals.",
    "MUTE_DROP": "brief quiet pause then soft minimal beat, zero vocals.",
    "ELEVATE_SWELL": "confident uplifting instrumental beat swell, zero vocals.",
}


def get_flow_prompt_format(db: Session, project_id: int) -> str:
    row = db.query(AppSetting).filter_by(key=f"flow_prompt_format:{project_id}").first()
    if row and isinstance(row.value, dict):
        fmt = str(row.value.get("format") or "paragraph").strip().lower()
        if fmt in FLOW_PROMPT_FORMATS:
            return fmt
    return "paragraph"


def set_flow_prompt_format(db: Session, project_id: int, fmt: str) -> str:
    cleaned = (fmt or "paragraph").strip().lower()
    if cleaned not in FLOW_PROMPT_FORMATS:
        raise HTTPException(status_code=400, detail=f"flow_prompt_format must be one of {FLOW_PROMPT_FORMATS}")
    key = f"flow_prompt_format:{project_id}"
    row = db.query(AppSetting).filter_by(key=key).first()
    if not row:
        row = AppSetting(key=key, value={"format": cleaned}, description=f"Google Flow prompt format for project #{project_id}")
        db.add(row)
    else:
        row.value = {"format": cleaned}
    db.flush()
    return cleaned


def get_flow_audio_mode(db: Session, project_id: int) -> str:
    row = db.query(AppSetting).filter_by(key=f"flow_audio_mode:{project_id}").first()
    if row and isinstance(row.value, dict):
        mode = str(row.value.get("mode") or "silent_flow").strip().lower()
        if mode in FLOW_AUDIO_MODES:
            return mode
    return "silent_flow"


def set_flow_audio_mode(db: Session, project_id: int, mode: str) -> str:
    cleaned = (mode or "silent_flow").strip().lower()
    if cleaned not in FLOW_AUDIO_MODES:
        raise HTTPException(status_code=400, detail=f"flow_audio_mode must be one of {FLOW_AUDIO_MODES}")
    key = f"flow_audio_mode:{project_id}"
    row = db.query(AppSetting).filter_by(key=key).first()
    if not row:
        row = AppSetting(key=key, value={"mode": cleaned}, description=f"Google Flow audio mode for project #{project_id}")
        db.add(row)
    else:
        row.value = {"mode": cleaned}
    db.flush()
    return cleaned


def _build_visual_cue_instructions(packet_scene: dict[str, Any] | None) -> list[str]:
    """Build concise plain-English visual cue instructions for Google Flow (NO raw #HEX tokens)."""
    ps = packet_scene or {}
    cues: list[str] = []
    mark = str(ps.get("visual_mark") or "none").strip().lower()
    if mark == "x_wrong":
        cues.append(
            "Bold hand-drawn deep crimson red X mark beside the incorrect posture and a thin dashed deep crimson red error arrow showing the wrong path"
        )
    elif mark == "check_correct":
        cues.append(
            "Bold hand-drawn deep emerald green checkmark beside the corrected posture and a clean straight deep emerald green alignment line"
        )
    elif mark == "x_vs_check":
        cues.append(
            "Side-by-side comparison facing the same direction with a deep crimson red X on the mistake pose and a deep emerald green checkmark on the correct pose"
        )

    bone_zone = str(ps.get("bone_pain_zone") or "").strip()
    pain_style = str(ps.get("pain_highlight_style") or ("red_joint_ring" if bone_zone else "none")).strip().lower()
    if bone_zone and pain_style != "none":
        if pain_style == "red_pinch_lines":
            cues.append(f"Short radiating deep crimson red pinch lines right on the {bone_zone} joint to highlight pain separately from muscle work")
        else:
            cues.append(f"Crisp deep crimson red target ring right on the {bone_zone} joint to highlight pain separately from muscle work")

    muscle_hl = str(ps.get("muscle_highlight_color") or "amber_tension").strip().lower()
    muscles = [str(m).replace("_", " ").strip() for m in (ps.get("active_muscles_11_group") or []) if str(m).strip()]
    if muscle_hl == "amber_tension" and muscles:
        cues.append(
            f"Subtle burnt amber orange cross-hatched shading strictly over the active {', '.join(muscles[:3])} muscle area"
        )
    return cues


def _build_full_flow_prompt(
    scene: Scene,
    *,
    video_format: str = "short",
    timing_data: dict[str, Any] | None = None,
    emotion_cues: str = "",
    props_instructions: str = "",
    packet_scene: dict[str, Any] | None = None,
    use_external_tts: bool = True,
    flow_audio_mode: str = "silent_flow",
) -> str:
    """Clean, compact (~90-140 word) Google Flow prompt compiler with zero contradictory/pink-elephant clutter.

    Permanent No-Speech Lock: Whenever a channel uses Kokoro / external TTS (`use_external_tts=True`),
    NEVER injects `Voice & Vocals:` or `Spoken dialogue:` even if `timing.json` is absent.
    """
    from app.brain_service import build_orbital_camera_instruction, sanitize_ai_visual_prompt

    base_visual = (scene.flow_prompt or scene.subject or "").strip()
    if not base_visual:
        return ""
    import re as _re

    # Strip any legacy spoken-dialogue / voiceover / pink-elephant header lines baked into scene.flow_prompt
    base_visual = _re.sub(
        r"(?im)^.*(?:spoken dialogue|voice\s*&\s*vocals|voiceover|forbidden movements?|avoid:).*$",
        "",
        base_visual,
    ).strip()

    aspect = "16:9 widescreen" if video_format == "long" else "9:16 vertical"
    target_sec = float(scene.duration_sec or 5.0)
    if timing_data:
        t_sc = next((x for x in (timing_data.get("scenes") or []) if int(x.get("scene_number") or 0) == scene.scene_number), None)
        if t_sc and t_sc.get("duration_ms"):
            target_sec = round(float(t_sc["duration_ms"]) / 1000.0, 2)
    clip_sec = int(round(max(2.0, min(10.0, target_sec))))

    ps = packet_scene or {}
    parts: list[str] = [base_visual.rstrip(".") + "."]

    # b) Compact positive grounding anchor (only when not already mentioned in visual_prompt)
    low_base = base_visual.lower()
    anchor_bits: list[str] = []
    glued = str(ps.get("glued_contact_points") or "").strip()
    if glued and glued.lower()[:18] not in low_base:
        anchor_bits.append(glued.rstrip("."))
    env_txt = str(ps.get("scene_environment") or ps.get("environment") or "").strip()
    if env_txt and env_txt.lower()[:16] not in low_base:
        anchor_bits.append(env_txt.rstrip("."))
    if (props_instructions or "").strip() and props_instructions.strip().lower()[:18] not in low_base:
        anchor_bits.append(props_instructions.strip().rstrip("."))
    if anchor_bits:
        parts.append(". ".join(anchor_bits[:2]) + ".")

    # c) Concise positive camera sentence (locked static never mentions gimbal/shaky/whip)
    cam_start = str(ps.get("camera_start_angle") or ps.get("camera_angle") or scene.camera_angle or "side_profile_right")
    cam_move = str(ps.get("camera_movement") or "locked_static")
    cam_end = str(ps.get("camera_end_angle") or cam_start)
    parts.append(
        build_orbital_camera_instruction(
            start_angle=cam_start,
            movement=cam_move,
            end_angle=cam_end,
            speed=str(ps.get("camera_speed") or "very_slow_steady"),
        )
    )

    # d) Short face-only emotion clause + optional visual cue highlights + concise secondary_subject line
    em_clean = (emotion_cues or "").strip().rstrip(".")
    if em_clean and em_clean.lower()[:16] not in low_base:
        parts.append(em_clean + ".")
    for vc in _build_visual_cue_instructions(ps):
        parts.append(vc.rstrip(".") + ".")
    sec_subj = ps.get("secondary_subject")
    if isinstance(sec_subj, dict) and str(sec_subj.get("type") or "none").lower() != "none":
        s_type = str(sec_subj.get("type") or "").replace("_", " ").strip()
        s_desc = str(sec_subj.get("description") or "minimal comparison line drawing").strip().rstrip(".")
        s_place = str(sec_subj.get("placement") or "").strip().rstrip(".")
        sec_line = f"Clean minimalist {s_type}: {s_desc}"
        if s_place:
            sec_line += f" in {s_place}"
        parts.append(sec_line + ".")

    # e) Single clean closing line matching exact Flow clip duration + audio mode
    mode = (flow_audio_mode or "silent_flow").strip().lower()
    if mode == "flow_scene_music" and use_external_tts:
        cue_key = str(ps.get("music_cue") or "SUBTLE_BED").upper().strip()
        cue_desc = _SCENE_MUSIC_CUE_PROMPTS.get(cue_key, _SCENE_MUSIC_CUE_PROMPTS["SUBTLE_BED"])
        closing = (
            f"{aspect.capitalize()}, {clip_sec}s clip, monochrome charcoal and graphite pencil sketch on seamless "
            f"warm off-white sketchbook paper, clean blank margins. Closed mouth, zero speech, no vocals. "
            f"Instrumental only for {clip_sec}s: {cue_desc}"
        )
    elif use_external_tts:
        closing = (
            f"{aspect.capitalize()}, {clip_sec}s clip, monochrome charcoal and graphite pencil sketch on seamless "
            "warm off-white sketchbook paper, clean blank margins. Silent animation, closed mouth, zero speech, no music."
        )
    else:
        closing = (
            f"{aspect.capitalize()}, {clip_sec}s clip, monochrome charcoal and graphite pencil sketch on seamless "
            "warm off-white sketchbook paper, clean blank margins."
        )
    parts.append(closing)
    return sanitize_ai_visual_prompt(" ".join(parts), append_negatives=False)


def build_flow_scene_json_prompt(
    scene: Scene,
    *,
    video_format: str = "short",
    timing_data: dict[str, Any] | None = None,
    emotion_cues: str = "",
    props_instructions: str = "",
    packet_scene: dict[str, Any] | None = None,
    use_external_tts: bool = True,
    flow_audio_mode: str = "silent_flow",
) -> str:
    """Lean 6-key JSON prompt for Google Flow (`subject`, `action`, `camera`, `setting`, `style`, `audio`)."""
    import re as _re

    from app.brain_service import build_orbital_camera_instruction, sanitize_ai_visual_prompt

    ps = packet_scene or {}
    base_visual = (scene.flow_prompt or scene.subject or "").strip()
    base_visual = _re.sub(
        r"(?im)^.*(?:spoken dialogue|voice\s*&\s*vocals|voiceover|forbidden movements?|avoid:).*$",
        "",
        base_visual,
    ).strip()

    aspect = "16:9 widescreen" if video_format == "long" else "9:16 vertical"
    target_sec = float(scene.duration_sec or 5.0)
    if timing_data:
        t_sc = next((x for x in (timing_data.get("scenes") or []) if int(x.get("scene_number") or 0) == scene.scene_number), None)
        if t_sc and t_sc.get("duration_ms"):
            target_sec = round(float(t_sc["duration_ms"]) / 1000.0, 2)
    clip_sec = int(round(max(2.0, min(10.0, target_sec))))

    subject_bits = [str(ps.get("exercise_name") or scene.subject or "@Calkith_Sketch lean athletic male figure").strip()]
    if (emotion_cues or "").strip():
        subject_bits.append(emotion_cues.strip().rstrip("."))
    sec_subj = ps.get("secondary_subject")
    if isinstance(sec_subj, dict) and str(sec_subj.get("type") or "none").lower() != "none":
        s_type = str(sec_subj.get("type") or "").replace("_", " ").strip()
        s_desc = str(sec_subj.get("description") or "minimal comparison line drawing").strip().rstrip(".")
        subject_bits.append(f"Minimal {s_type}: {s_desc}")
    subject = sanitize_ai_visual_prompt(". ".join(b.rstrip(".") for b in subject_bits if b) + ".", append_negatives=False)

    action_raw = str(
        ps.get("start_motion_end") or ps.get("subject_action") or base_visual or "Slow controlled bodyweight form demonstration."
    ).strip()
    glued = str(ps.get("glued_contact_points") or "").strip()
    if glued and glued.lower()[:16] not in action_raw.lower():
        action_raw = f"{action_raw.rstrip('.')}. {glued.rstrip('.')}."
    visual_cues = _build_visual_cue_instructions(ps)
    if visual_cues:
        action_raw = f"{action_raw.rstrip('.')}. {'. '.join(visual_cues)}."
    action = sanitize_ai_visual_prompt(action_raw, append_negatives=False)

    cam_start = str(ps.get("camera_start_angle") or ps.get("camera_angle") or scene.camera_angle or "side_profile_right")
    cam_move = str(ps.get("camera_movement") or "locked_static")
    cam_end = str(ps.get("camera_end_angle") or cam_start)
    camera = sanitize_ai_visual_prompt(
        build_orbital_camera_instruction(
            start_angle=cam_start,
            movement=cam_move,
            end_angle=cam_end,
            speed=str(ps.get("camera_speed") or "very_slow_steady"),
        ),
        append_negatives=False,
    )

    setting_bits = [str(ps.get("scene_environment") or ps.get("environment") or "Seamless warm off-white sketchbook paper floor line").strip()]
    if (props_instructions or "").strip():
        setting_bits.append(props_instructions.strip().rstrip("."))
    setting = sanitize_ai_visual_prompt(". ".join(b.rstrip(".") for b in setting_bits if b) + ".", append_negatives=False)

    style = sanitize_ai_visual_prompt(
        f"{aspect.capitalize()}, {clip_sec}s clip, monochrome charcoal and graphite pencil sketch on seamless warm off-white sketchbook paper, clean blank margins.",
        append_negatives=False,
    )

    mode = (flow_audio_mode or "silent_flow").strip().lower()
    if mode == "flow_scene_music" and use_external_tts:
        cue_key = str(ps.get("music_cue") or "SUBTLE_BED").upper().strip()
        cue_desc = _SCENE_MUSIC_CUE_PROMPTS.get(cue_key, _SCENE_MUSIC_CUE_PROMPTS["SUBTLE_BED"])
        audio = f"Closed mouth, zero speech, no vocals. Instrumental only for {clip_sec}s: {cue_desc}"
    else:
        audio = "Silent animation, closed mouth, zero speech, no music."

    payload = {
        "subject": subject,
        "action": action,
        "camera": camera,
        "setting": setting,
        "style": style,
        "audio": audio,
    }
    return json.dumps(payload, indent=2)


class SubmitSceneIn(BaseModel):
    account_key: str | None = None
    flow_project_url: str | None = None
    extra_reference_asset_ids: list[str] = []
    flow_audio_mode: str | None = None
    flow_prompt_format: str | None = None


class FlowAudioModeIn(BaseModel):
    flow_audio_mode: str = "silent_flow"


class FlowPromptFormatIn(BaseModel):
    flow_prompt_format: str = "paragraph"


class FlowProjectUrlIn(BaseModel):
    flow_project_url: str = ""


def _get_flow_project_url(db: Session, project_id: int) -> str:
    row = db.query(AppSetting).filter_by(key=f"flow_project_url:{project_id}").first()
    if row and isinstance(row.value, dict):
        return str(row.value.get("url") or "").strip()
    return ""


def _set_flow_project_url(db: Session, project_id: int, url: str) -> str:
    cleaned = (url or "").strip()
    if cleaned and not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise HTTPException(status_code=400, detail="flow_project_url must start with https://")
    key = f"flow_project_url:{project_id}"
    row = db.query(AppSetting).filter_by(key=key).first()
    if not row:
        row = AppSetting(key=key, value={"url": cleaned}, description=f"Linked Google Flow project URL for project #{project_id}")
        db.add(row)
    else:
        row.value = {"url": cleaned}
    db.flush()
    return cleaned


class SceneTimingEditIn(BaseModel):
    duration_sec: float | None = None
    narration_segment: str | None = None


class UpdateClipIn(BaseModel):
    scene_id: int | None = None
    source_adapter: str | None = None
    qa_status: str | None = None


def _is_clip_usable(clip: GeneratedClip) -> bool:
    return bool(clip.verified) and (clip.qa_status or "").upper() not in EXCLUDED_QA_TAGS


def _recompute_scene_and_project_status(db: Session, project_id: int, scene_ids: set[int]) -> dict[int, str]:
    """Delegate status & timing recomputation to shared inbox_service helper."""
    return recompute_scene_and_project_status(db, project_id, scene_ids)


@router.get("/projects/{project_id}/queue")
def get_project_flow_queue(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    clips = db.query(GeneratedClip).filter_by(project_id=project_id).order_by(GeneratedClip.id.asc()).all()
    clips_by_scene: dict[int, list[dict]] = {}
    for c in clips:
        if c.scene_id is not None:
            clips_by_scene.setdefault(c.scene_id, []).append(
                {
                    "id": c.id,
                    "scene_id": c.scene_id,
                    "file_path": c.file_path,
                    "file_name": Path(c.file_path).name if c.file_path else "",
                    "source_adapter": c.source_adapter,
                    "duration_sec": c.duration_sec,
                    "width": c.width,
                    "height": c.height,
                    "verified": c.verified,
                    "qa_status": c.qa_status,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                }
            )

    all_assets = db.query(Asset).filter(Asset.channel_id == project.channel_id).all()
    asset_map = {a.asset_uid: a for a in all_assets}

    items = []
    for sc in scenes:
        refs = []
        for uid in sc.reference_asset_ids or []:
            a = asset_map.get(uid)
            if a:
                abs_path = (settings.data_dir / a.file_path).resolve() if a.file_path else None
                refs.append(
                    {
                        "asset_id": a.id,
                        "asset_uid": a.asset_uid,
                        "name": a.name,
                        "file_path": a.file_path,
                        "absolute_path": str(abs_path) if abs_path else "",
                        "folder_path": str(abs_path.parent) if abs_path else "",
                        "approval_status": a.approval_status,
                    }
                )
        if not refs:
            from app.models import Channel, ProductionPacket
            from app.packet_service import resolve_matched_sketch_layout_refs

            pkt = db.query(ProductionPacket).filter_by(project_id=project.id).first()
            layout_hint = ""
            if pkt:
                m_sc = next((s for s in (pkt.scenes_json or []) if int(s.get("scene_number") or 0) == sc.scene_number), None)
                if m_sc:
                    layout_hint = str(m_sc.get("character_layout_ref") or "")
            for r in resolve_matched_sketch_layout_refs(db, project.channel_id, layout_hint or sc.camera_angle or "")[:1]:
                refs.append(
                    {
                        "asset_id": r["id"],
                        "asset_uid": r["asset_uid"],
                        "name": r["name"],
                        "file_path": r["file_path"],
                        "absolute_path": r["abs_path"],
                        "folder_path": str(Path(r["abs_path"]).parent),
                        "approval_status": "APPROVED",
                    }
                )
        from app.audio_first_service import load_project_timing_json
        from app.brain_service import format_emotion_flow_cues, format_props_flow_instructions, get_or_seed_channel_brain
        from app.models import Channel as _CH, ProductionPacket as _PKT
        timing_data = load_project_timing_json(project.id)
        _pkt = db.query(_PKT).filter_by(project_id=project.id).first()
        _msc = next((s for s in (_pkt.scenes_json or []) if int(s.get("scene_number") or 0) == sc.scene_number), None) if _pkt else None
        _ch = db.query(_CH).filter_by(id=project.channel_id).first()
        _is_cal = bool(_ch and "calkith" in (_ch.name or "").lower())
        _em_k = str((_msc or {}).get("emotion_state") or "").strip()
        _em_i = str((_msc or {}).get("emotion_intensity") or "moderate").strip()
        _prop_keys = list((_msc or {}).get("props_in_scene") or [])
        _brain = get_or_seed_channel_brain(db, project.channel_id)
        _em_cues = (
            format_emotion_flow_cues(
                _brain,
                _em_k,
                _em_i,
                layout_ref=str((_msc or {}).get("character_layout_ref") or ""),
                exercise_name=str((_msc or {}).get("exercise_name") or ""),
                scene_text=f"{sc.flow_prompt or ''} {sc.subject or ''} {sc.camera_angle or ''}",
            )
            if _em_k
            else ""
        )
        _prop_instr = format_props_flow_instructions(_brain, _prop_keys, is_calkith=_is_cal) if _pkt else ""
        stats = _estimate_speech_stats(sc)
        flow_audio_mode_val = get_flow_audio_mode(db, project.id)
        use_ext_tts = bool(_brain.voice_kit) or timing_data is not None
        full_prompt = _build_full_flow_prompt(
            sc,
            video_format=project.format,
            timing_data=timing_data,
            emotion_cues=_em_cues,
            props_instructions=_prop_instr,
            packet_scene=_msc,
            use_external_tts=use_ext_tts,
            flow_audio_mode=flow_audio_mode_val,
        )
        flow_prompt_json = build_flow_scene_json_prompt(
            sc,
            video_format=project.format,
            timing_data=timing_data,
            emotion_cues=_em_cues,
            props_instructions=_prop_instr,
            packet_scene=_msc,
            use_external_tts=use_ext_tts,
            flow_audio_mode=flow_audio_mode_val,
        )
        items.append(
            {
                "scene_id": sc.id,
                "scene_number": sc.scene_number,
                "duration_sec": sc.duration_sec,
                "narration_segment": sc.narration_segment,
                "subject": sc.subject,
                "flow_prompt": sc.flow_prompt,
                "full_prompt": full_prompt,
                "flow_prompt_json": flow_prompt_json,
                "negative_prompt": sc.negative_prompt,
                "word_count": stats["word_count"],
                "estimated_speech_sec": stats["estimated_speech_sec"],
                "speech_fits_scene": stats["speech_fits_scene"],
                "recommended_flow_sec": stats["recommended_flow_sec"],
                "fit_note": stats["fit_note"],
                "references": refs,
                "status": sc.status,
                "clips": clips_by_scene.get(sc.id, []),
                "verified_clip_count": sum(
                    1
                    for c in clips_by_scene.get(sc.id, [])
                    if c["verified"] and (c["qa_status"] or "").upper() not in EXCLUDED_QA_TAGS
                ),
            }
        )

    verified_scenes = sum(1 for it in items if it["verified_clip_count"] > 0)
    inbox_rows = (
        db.query(InboxItem)
        .filter_by(project_id=project.id)
        .order_by(InboxItem.id.desc())
        .limit(30)
        .all()
    )
    active_target = get_active_flow_target(db)
    dl_cfg = get_downloads_watch_config(db)
    flow_project_url = _get_flow_project_url(db, project.id)
    available_references = []
    for a in sorted(
        all_assets,
        key=lambda x: (0 if x.project_id == project.id else 1, x.asset_type or "", x.name or ""),
    ):
        if a.approval_status != "APPROVED" or not a.file_path:
            continue
        if Path(a.file_path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        abs_p = (settings.data_dir / a.file_path).resolve()
        if not abs_p.exists():
            continue
        available_references.append(
            {
                "asset_id": a.id,
                "asset_uid": a.asset_uid,
                "name": a.name,
                "asset_type": a.asset_type,
                "project_scoped": a.project_id == project.id,
                "file_path": a.file_path,
                "absolute_path": str(abs_p),
            }
        )
    return {
        "project_id": project.id,
        "project_stage": project.stage,
        "flow_project_url": flow_project_url,
        "flow_audio_mode": get_flow_audio_mode(db, project.id),
        "flow_prompt_format": get_flow_prompt_format(db, project.id),
        "available_references": available_references,
        "total_scenes": len(items),
        "verified_scenes": verified_scenes,
        "all_verified": len(items) > 0 and verified_scenes == len(items),
        "active_target": active_target,
        "downloads_watch": dl_cfg,
        "scenes": items,
        "inbox_items": [
            {
                "id": it.id,
                "scene_id": it.scene_id,
                "media_kind": it.media_kind,
                "source": it.source,
                "inbox_path": it.inbox_path,
                "absolute_path": str((settings.data_dir / it.inbox_path).resolve()) if it.inbox_path else "",
                "folder_path": str((settings.data_dir / it.inbox_path).resolve().parent) if it.inbox_path else "",
                "file_name": Path(it.inbox_path).name if it.inbox_path else "",
                "mime_or_ext": it.mime_or_ext,
                "attached_clip_id": it.attached_clip_id,
                "attached_asset_id": it.attached_asset_id,
                "status": it.status,
                "details": it.details or {},
                "created_at": it.created_at.isoformat() if it.created_at else None,
            }
            for it in inbox_rows
        ],
    }


@router.post("/projects/{project_id}/export-pack")
def export_manual_flow_pack(project_id: int, db: Session = Depends(get_db)):
    data = get_project_flow_queue(project_id, db)
    folder = _project_clips_dir(project_id)
    md_path = folder / "flow_manual_pack.md"
    json_path = folder / "flow_manual_pack.json"

    lines = [
        f"# Google Flow Manual Production Pack — Project #{project_id}\n",
        "- Open `https://flow.google.com/` inside your allowed `video_generator` Chromium profile.",
        "- Generate scenes sequentially (1 at a time on 8 GB RAM).",
        "- Download each clip and upload it back into Kivn Studio so `ffprobe` verifies it.\n",
    ]
    for sc in data["scenes"]:
        refs = ", ".join(f"{r['asset_uid']} ({r['file_path']})" for r in sc["references"]) or "none"
        lines.append(
            f"## Scene {sc['scene_number']} ({sc['duration_sec']}s • recommended Flow clip: {sc.get('recommended_flow_sec', 4)}s) — [{sc['status']}]\n"
            f"- **Narration ({sc.get('estimated_speech_sec', 0)}s est.):** {sc['narration_segment']}\n"
            f"- **References:** {refs}\n"
            f"- **Copy-Ready Full Flow Prompt:**\n```\n{sc.get('full_prompt') or sc['flow_prompt'] or sc['subject']}\n```\n"
            f"- **Negative Instructions:** {sc['negative_prompt'] or 'none'}\n"
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {
        "md_path": str(md_path.relative_to(settings.data_dir)),
        "json_path": str(json_path.relative_to(settings.data_dir)),
    }


@router.post("/scenes/{scene_id}/prepare-in-flow")
def prepare_scene_in_flow(scene_id: int, payload: SubmitSceneIn, db: Session = Depends(get_db)):
    scene = db.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    project = db.query(Project).filter_by(id=scene.project_id).first()
    from app.audio_first_service import load_project_timing_json
    from app.brain_service import format_emotion_flow_cues, format_props_flow_instructions, get_or_seed_channel_brain
    from app.models import Channel, ProductionPacket
    from app.packet_service import resolve_emotion_ref_path, resolve_matched_sketch_layout_refs, resolve_prop_ref_paths

    timing_data = load_project_timing_json(scene.project_id)
    pkt = db.query(ProductionPacket).filter_by(project_id=project.id).first() if project else None
    matched_sc = (
        next((s for s in (pkt.scenes_json or []) if int(s.get("scene_number") or 0) == scene.scene_number), None)
        if pkt
        else None
    )
    brain = get_or_seed_channel_brain(db, project.channel_id) if project else None
    ch_obj = db.query(Channel).filter_by(id=project.channel_id).first() if project else None
    is_cal = bool(ch_obj and "calkith" in (ch_obj.name or "").lower())
    em_key = str((matched_sc or {}).get("emotion_state") or "").strip()
    em_int = str((matched_sc or {}).get("emotion_intensity") or "moderate").strip()
    prop_keys = list((matched_sc or {}).get("props_in_scene") or [])
    em_cues = (
        format_emotion_flow_cues(
            brain,
            em_key,
            em_int,
            layout_ref=str((matched_sc or {}).get("character_layout_ref") or ""),
            exercise_name=str((matched_sc or {}).get("exercise_name") or ""),
            scene_text=f"{scene.flow_prompt or ''} {scene.subject or ''} {scene.camera_angle or ''}",
        )
        if (brain and em_key)
        else ""
    )
    prop_instr = format_props_flow_instructions(brain, prop_keys, is_calkith=is_cal) if (brain and pkt) else ""

    chosen_audio_mode = (
        payload.flow_audio_mode.strip().lower()
        if payload.flow_audio_mode and payload.flow_audio_mode.strip()
        else get_flow_audio_mode(db, scene.project_id)
    )
    chosen_prompt_format = (
        payload.flow_prompt_format.strip().lower()
        if payload.flow_prompt_format and payload.flow_prompt_format.strip()
        else get_flow_prompt_format(db, scene.project_id)
    )
    use_ext_tts = bool(brain and brain.voice_kit) or timing_data is not None
    if chosen_prompt_format == "json":
        prompt_text = build_flow_scene_json_prompt(
            scene,
            video_format=project.format if project else "short",
            timing_data=timing_data,
            emotion_cues=em_cues,
            props_instructions=prop_instr,
            packet_scene=matched_sc,
            use_external_tts=use_ext_tts,
            flow_audio_mode=chosen_audio_mode,
        )
    else:
        prompt_text = _build_full_flow_prompt(
            scene,
            video_format=project.format if project else "short",
            timing_data=timing_data,
            emotion_cues=em_cues,
            props_instructions=prop_instr,
            packet_scene=matched_sc,
            use_external_tts=use_ext_tts,
            flow_audio_mode=chosen_audio_mode,
        )
    if not prompt_text:
        raise HTTPException(status_code=400, detail="Scene has no Flow prompt yet. Complete Visual Direction first.")

    # Track this scene as the active Playwright & Downloads capture target
    set_active_flow_target(db, scene.project_id, scene.id)

    # Hard MAX-3 Flow Reference Priority with Dual-Layout Auto-Pairing for orbital arcs:
    # 1. Start layout (character pose at camera_start_angle)
    # 2. End layout (when camera_end_angle maps to a different approved slot) OR primary prop ref
    # 3. Remaining prop or Emotion reference portrait
    from app.brain_service import map_angle_to_layout_slot

    ref_paths: list[str] = []
    char_refs: list[str] = []
    if scene.reference_asset_ids and project:
        assets = db.query(Asset).filter(
            Asset.channel_id == project.channel_id,
            Asset.asset_uid.in_(scene.reference_asset_ids),
            Asset.approval_status == "APPROVED",
        ).all()
        for a in assets:
            candidate = (settings.data_dir / a.file_path).resolve()
            if candidate.exists() and candidate.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                char_refs.append(str(candidate))
    if not char_refs and project:
        start_angle_hint = str((matched_sc or {}).get("camera_start_angle") or "")
        end_angle_hint = str((matched_sc or {}).get("camera_end_angle") or "")
        layout_hint = str((matched_sc or {}).get("character_layout_ref") or "")
        start_slot = map_angle_to_layout_slot(start_angle_hint) if start_angle_hint else (layout_hint or scene.camera_angle or "")
        refs_start = resolve_matched_sketch_layout_refs(db, project.channel_id, start_slot)
        if refs_start:
            char_refs.append(refs_start[0]["abs_path"])
        if end_angle_hint and start_angle_hint:
            end_slot = map_angle_to_layout_slot(end_angle_hint)
            if end_slot != start_slot:
                refs_end = resolve_matched_sketch_layout_refs(db, project.channel_id, end_slot)
                if refs_end and refs_end[0]["abs_path"] not in char_refs:
                    char_refs.append(refs_end[0]["abs_path"])

    # Any extra references explicitly chosen by user for Prompt #2+ go right up front (deduplicated)
    if project and payload.extra_reference_asset_ids:
        extra_assets = db.query(Asset).filter(
            Asset.channel_id == project.channel_id,
            Asset.asset_uid.in_(payload.extra_reference_asset_ids),
        ).all()
        extra_by_uid = {a.asset_uid: a for a in extra_assets}
        for uid in payload.extra_reference_asset_ids:
            ea = extra_by_uid.get(uid)
            if not ea or not ea.file_path:
                continue
            cand = (settings.data_dir / ea.file_path).resolve()
            if cand.exists() and cand.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} and str(cand) not in ref_paths:
                ref_paths.append(str(cand))

    if char_refs and len(ref_paths) < 3:
        for cr in char_refs:
            if cr not in ref_paths and len(ref_paths) < 3:
                ref_paths.append(cr)
                if len(ref_paths) >= 2:
                    break
    if project and prop_keys and len(ref_paths) < 3:
        for pr in resolve_prop_ref_paths(db, project.channel_id, prop_keys):
            if pr not in ref_paths and len(ref_paths) < 3:
                ref_paths.append(pr)
                break  # primary prop ref
    if project and em_key and len(ref_paths) < 3:
        em_ref = resolve_emotion_ref_path(db, project.channel_id, em_key)
        if em_ref and em_ref not in ref_paths:
            ref_paths.append(em_ref)
    for extra_ref in char_refs:
        if extra_ref not in ref_paths and len(ref_paths) < 3:
            ref_paths.append(extra_ref)
    ref_paths = ref_paths[:3]

    routed_account_key = (payload.account_key or "").strip() or None
    if not routed_account_key and project:
        from app.brain_service import get_or_seed_channel_brain, normalize_ai_routing

        brain = get_or_seed_channel_brain(db, project.channel_id)
        video_route = normalize_ai_routing(brain.ai_routing).get("video", {})
        routed_account_key = str(video_route.get("primary_account") or "").strip() or None

    saved_flow_url = (payload.flow_project_url or "").strip() or _get_flow_project_url(db, scene.project_id) or None

    try:
        res = submit_scene_prompt(
            prompt_text=prompt_text,
            reference_image_paths=ref_paths,
            account_key=routed_account_key,
            flow_project_url=saved_flow_url,
            reuse_open_project=True,
        )
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    # Remember the specific Flow project URL automatically so Scene 2+ opens the exact same project!
    if res.external_url and "/project/" in res.external_url.lower():
        _set_flow_project_url(db, scene.project_id, res.external_url)

    scene.status = "FLOW_PREPARED" if res.pause_reason == "READY_TO_GENERATE" else scene.status
    db.add(
        AgentTask(
            project_id=scene.project_id,
            agent_role="Google Flow Production Agent",
            adapter="google_flow_browser_adapter",
            task_type=f"flow_scene_{scene.scene_number}",
            idempotency_key=f"flow:{scene.id}:{_utcnow().strftime('%Y%m%d%H%M%S%f')}",
            status=res.status,
            pause_reason=res.pause_reason,
            external_url=res.external_url,
            screenshot_path=res.screenshot_path,
            error_message=None if res.status == "SUCCEEDED" else res.message,
            result=res.data,
        )
    )
    db.add(
        AgentLog(
            project_id=scene.project_id,
            level="INFO" if res.pause_reason == "READY_TO_GENERATE" else "WARNING",
            adapter="google_flow_browser_adapter",
            message=f"Scene #{scene.scene_number}: {res.message}",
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


@router.put("/scenes/{scene_id}/timing")
def update_scene_line_and_duration(scene_id: int, payload: SceneTimingEditIn, db: Session = Depends(get_db)):
    """Quickly adjust scene duration or narration line right inside the Flow Queue when speech > clip time."""
    scene = db.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    if payload.duration_sec is not None:
        if payload.duration_sec <= 0 or payload.duration_sec > 60:
            raise HTTPException(status_code=400, detail="duration_sec must be between 0.5 and 60s.")
        scene.duration_sec = round(float(payload.duration_sec), 1)
    if payload.narration_segment is not None:
        scene.narration_segment = payload.narration_segment.strip()
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, scene.project_id, gate="gate1", reason=f"Edited Scene {scene.scene_number} timing/narration")
    db.commit()
    db.refresh(scene)
    project = db.query(Project).filter_by(id=scene.project_id).first()
    return {
        "scene_id": scene.id,
        "duration_sec": scene.duration_sec,
        "narration_segment": scene.narration_segment,
        "full_prompt": _build_full_flow_prompt(scene, video_format=project.format if project else "short"),
        **_estimate_speech_stats(scene),
    }


@router.post("/scenes/{scene_id}/generate-start-frame")
def generate_scene_start_frame(scene_id: int, db: Session = Depends(get_db)):
    """Optional ChatGPT Images (0 cr) start-frame generator to verify tricky poses before Google Flow."""
    from app.adapters.image_gen.adapter import prepare_image_engine_in_browser
    from app.brain_service import (
        format_emotion_flow_cues,
        format_props_flow_instructions,
        get_or_seed_channel_brain,
        normalize_ai_routing,
        sanitize_ai_visual_prompt,
    )
    from app.models import ProductionPacket
    from app.packet_service import resolve_matched_sketch_layout_refs

    scene = db.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    project = db.query(Project).filter_by(id=scene.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    brain = get_or_seed_channel_brain(db, project.channel_id)
    pkt = db.query(ProductionPacket).filter_by(project_id=project.id).first()
    matched_sc = (
        next((s for s in (pkt.scenes_json or []) if int(s.get("scene_number") or 0) == scene.scene_number), None)
        if pkt
        else None
    )
    ch_obj = db.query(Channel).filter_by(id=project.channel_id).first()
    is_cal = bool(ch_obj and "calkith" in (ch_obj.name or "").lower())
    em_key = str((matched_sc or {}).get("emotion_state") or "").strip()
    em_int = str((matched_sc or {}).get("emotion_intensity") or "moderate").strip()
    prop_keys = list((matched_sc or {}).get("props_in_scene") or [])
    em_cues = format_emotion_flow_cues(
        brain,
        em_key,
        em_int,
        layout_ref=str((matched_sc or {}).get("character_layout_ref") or ""),
        exercise_name=str((matched_sc or {}).get("exercise_name") or ""),
        scene_text=f"{scene.flow_prompt or ''} {scene.subject or ''}",
    ) if em_key else ""
    prop_instr = format_props_flow_instructions(brain, prop_keys, is_calkith=is_cal) if pkt else ""

    raw_prompt = (
        "Create ONE static vertical 9:16 keyframe start image (no motion blur, no text) for Google Flow video anchoring.\n"
        + _build_full_flow_prompt(
            scene,
            video_format=project.format,
            emotion_cues=em_cues,
            props_instructions=prop_instr,
            packet_scene=matched_sc,
        )
    )
    clean_prompt = sanitize_ai_visual_prompt(raw_prompt, append_negatives=True)
    layout_hint = str((matched_sc or {}).get("character_layout_ref") or scene.camera_angle or "")
    ref_paths = [
        r["abs_path"]
        for r in resolve_matched_sketch_layout_refs(db, project.channel_id, layout_hint)[:1]
        if r.get("abs_path") and Path(r["abs_path"]).exists()
    ]
    thumb_route = normalize_ai_routing(brain.ai_routing).get("thumbnail", {})
    acct_key = str(thumb_route.get("primary_account") or "").strip() or None
    try:
        res = prepare_image_engine_in_browser(
            engine_key="chatgpt_image",
            prompt_text=clean_prompt,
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
            project_id=project.id,
            level="INFO",
            adapter="start_frame_chatgpt",
            message=f"Scene {scene.scene_number} start frame sent to ChatGPT Images (0 cr).",
        )
    )
    db.commit()
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "prompt": clean_prompt,
        "attached_refs": ref_paths,
        "screenshot_path": res.screenshot_path,
    }


@router.post("/scenes/{scene_id}/upload-clip", status_code=201)
async def upload_and_verify_clip(
    scene_id: int,
    file: UploadFile = File(...),
    source_adapter: str = Form("google_flow_manual_upload"),
    db: Session = Depends(get_db),
):
    scene = db.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported video format '{ext}'. Allowed: {sorted(ALLOWED_VIDEO_EXTS)}")

    folder = _project_clips_dir(scene.project_id)
    dest = folder / f"scene_{scene.scene_number:02d}_{_utcnow().strftime('%Y%m%d_%H%M%S')}_{_safe_filename(file.filename or 'clip.mp4')}"
    content = await file.read()
    if len(content) > 250 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Clip exceeds 250 MB safety cap.")
    from starlette.concurrency import run_in_threadpool

    await run_in_threadpool(dest.write_bytes, content)

    # Real ffprobe verification in threadpool (never blocks asyncio event loop during polls!)
    probe = await run_in_threadpool(verify_video_clip, dest)
    clip = GeneratedClip(
        project_id=scene.project_id,
        scene_id=scene.id,
        file_path=str(dest.relative_to(settings.data_dir)),
        source_adapter=source_adapter,
        duration_sec=probe.get("duration_sec"),
        width=probe.get("width"),
        height=probe.get("height"),
        verified=bool(probe.get("verified")),
        qa_status="PASS" if probe.get("verified") else "FAILED",
    )
    db.add(clip)

    if probe.get("verified"):
        scene.status = "COMPLETED"
        # Check if ALL scenes in project now have verified clips
        all_scenes = db.query(Scene).filter_by(project_id=scene.project_id).all()
        db.flush()
        verified_scene_ids = {
            c.scene_id
            for c in db.query(GeneratedClip)
            .filter(GeneratedClip.project_id == scene.project_id, GeneratedClip.verified.is_(True))
            .all()
        }
        project = db.query(Project).filter_by(id=scene.project_id).first()
        if project and all_scenes and all(s.id in verified_scene_ids for s in all_scenes):
            if project.stage == "FLOW_QUEUED":
                project.stage = "CLIPS_GENERATED"
    else:
        scene.status = "CLIP_ERROR"

    db.add(
        AgentLog(
            project_id=scene.project_id,
            level="INFO" if probe.get("verified") else "ERROR",
            adapter="google_flow_browser_adapter",
            message=(
                f"Scene #{scene.scene_number} clip verified ({probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s)."
                if probe.get("verified")
                else f"Scene #{scene.scene_number} clip FAILED ffprobe verification: {probe.get('error')}"
            ),
        )
    )
    db.commit()
    db.refresh(clip)
    return {
        "clip_id": clip.id,
        "verified": clip.verified,
        "qa_status": clip.qa_status,
        "scene_status": scene.status,
        "probe": probe,
        "file_path": clip.file_path,
    }


@router.get("/clips/{clip_id}/file")
def serve_clip_file(clip_id: int, db: Session = Depends(get_db)):
    clip = db.query(GeneratedClip).filter_by(id=clip_id).first()
    if not clip or not clip.file_path:
        raise HTTPException(status_code=404, detail="Clip not found.")
    resolved = (settings.data_dir / clip.file_path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Clip missing on disk.")
    return FileResponse(
        str(resolved),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@router.put("/clips/{clip_id}")
def update_clip_tags(clip_id: int, payload: UpdateClipIn, db: Session = Depends(get_db)):
    """Update clip tags (`source_adapter`, `qa_status`) and/or reassign clip to another scene."""
    clip = db.query(GeneratedClip).filter_by(id=clip_id).first()
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found.")

    affected_scenes: set[int] = set()
    if clip.scene_id is not None:
        affected_scenes.add(clip.scene_id)

    changes: list[str] = []
    if payload.scene_id is not None and payload.scene_id != clip.scene_id:
        target_scene = db.query(Scene).filter_by(id=payload.scene_id, project_id=clip.project_id).first()
        if not target_scene:
            raise HTTPException(status_code=404, detail="Target scene not found in this project.")
        old_scene_id = clip.scene_id
        clip.scene_id = target_scene.id
        affected_scenes.add(target_scene.id)
        changes.append(f"scene {old_scene_id} → {target_scene.id} (#{target_scene.scene_number})")

    if payload.source_adapter is not None:
        cleaned_tag = payload.source_adapter.strip()[:80]
        if not cleaned_tag:
            raise HTTPException(status_code=400, detail="Clip tag (source_adapter) cannot be empty.")
        clip.source_adapter = cleaned_tag
        changes.append(f"tag='{cleaned_tag}'")

    if payload.qa_status is not None:
        cleaned_status = re.sub(r"[^A-Z0-9_]+", "_", payload.qa_status.strip().upper()).strip("_")[:40]
        if not cleaned_status:
            raise HTTPException(status_code=400, detail="QA status tag cannot be empty.")
        if cleaned_status in {"PASS", "APPROVED"} and not clip.verified:
            raise HTTPException(
                status_code=409,
                detail="Cannot tag an unverified/corrupt clip as PASS or APPROVED — upload a valid clip first.",
            )
        clip.qa_status = cleaned_status
        changes.append(f"status='{cleaned_status}'")

    statuses = _recompute_scene_and_project_status(db, clip.project_id, affected_scenes)
    db.add(
        AgentLog(
            project_id=clip.project_id,
            level="INFO",
            adapter="google_flow_browser_adapter",
            message=f"Updated Clip #{clip.id}: {', '.join(changes) if changes else 'no changes'}.",
        )
    )
    db.commit()
    db.refresh(clip)
    return {
        "id": clip.id,
        "project_id": clip.project_id,
        "scene_id": clip.scene_id,
        "source_adapter": clip.source_adapter,
        "qa_status": clip.qa_status,
        "verified": clip.verified,
        "file_path": clip.file_path,
        "updated_scene_statuses": statuses,
    }


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: int, db: Session = Depends(get_db)):
    """Delete an imported clip record + its file on disk (safely inside storage/) and update scene status."""
    clip = db.query(GeneratedClip).filter_by(id=clip_id).first()
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found.")

    project_id = clip.project_id
    scene_id = clip.scene_id
    file_path = clip.file_path
    file_deleted = False

    if file_path:
        resolved = (settings.data_dir / file_path).resolve()
        if settings.data_dir.resolve() in resolved.parents and resolved.exists():
            # Only unlink if no other DB clip row references the exact same file
            shared_refs = db.query(GeneratedClip).filter(
                GeneratedClip.file_path == file_path,
                GeneratedClip.id != clip.id,
            ).count()
            if shared_refs == 0:
                resolved.unlink(missing_ok=True)
                file_deleted = True

    db.delete(clip)
    statuses = _recompute_scene_and_project_status(
        db,
        project_id,
        {scene_id} if scene_id is not None else set(),
    )
    db.add(
        AgentLog(
            project_id=project_id,
            level="WARNING",
            adapter="google_flow_browser_adapter",
            message=f"Deleted Clip #{clip_id} ({Path(file_path).name if file_path else 'no file'}, disk_removed={file_deleted}).",
        )
    )
    db.commit()
    return {
        "deleted": True,
        "clip_id": clip_id,
        "file_deleted": file_deleted,
        "updated_scene_statuses": statuses,
    }


class ActiveTargetIn(BaseModel):
    project_id: int
    scene_id: int | None = None


class RetagInboxIn(BaseModel):
    scene_id: int | None = None
    qa_status: str | None = None
    source_adapter: str | None = None


class DownloadsConfigIn(BaseModel):
    enabled: bool | None = None
    folder_path: str | None = None
    auto_attach_active_scene: bool | None = None
    reset_watch_since: bool = False


@router.post("/active-target")
def update_active_flow_target(payload: ActiveTargetIn, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=payload.project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    if payload.scene_id is not None:
        if not db.query(Scene).filter_by(id=payload.scene_id, project_id=payload.project_id).first():
            raise HTTPException(status_code=404, detail="Scene not found in project.")
    return set_active_flow_target(db, payload.project_id, payload.scene_id)


@router.get("/projects/{project_id}/inbox")
def get_project_inbox(project_id: int, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    rows = db.query(InboxItem).filter_by(project_id=project_id).order_by(InboxItem.id.desc()).limit(50).all()
    return {
        "project_id": project_id,
        "active_target": get_active_flow_target(db),
        "downloads_watch": get_downloads_watch_config(db),
        "items": [
            {
                "id": it.id,
                "scene_id": it.scene_id,
                "media_kind": it.media_kind,
                "source": it.source,
                "inbox_path": it.inbox_path,
                "absolute_path": str((settings.data_dir / it.inbox_path).resolve()) if it.inbox_path else "",
                "folder_path": str((settings.data_dir / it.inbox_path).resolve().parent) if it.inbox_path else "",
                "file_name": Path(it.inbox_path).name if it.inbox_path else "",
                "mime_or_ext": it.mime_or_ext,
                "attached_clip_id": it.attached_clip_id,
                "attached_asset_id": it.attached_asset_id,
                "status": it.status,
                "details": it.details or {},
                "created_at": it.created_at.isoformat() if it.created_at else None,
            }
            for it in rows
        ],
    }


@router.post("/projects/{project_id}/scan-downloads")
def scan_project_downloads(
    project_id: int,
    scene_id: int | None = None,
    db: Session = Depends(get_db),
):
    if not db.query(Project).filter_by(id=project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    browser_runtime.drain_downloads()
    return scan_downloads_folder(db, project_id, scene_id=scene_id)


@router.post("/inbox/{item_id}/retag")
def retag_project_inbox_item(item_id: int, payload: RetagInboxIn, db: Session = Depends(get_db)):
    try:
        return retag_inbox_item(
            db,
            item_id,
            scene_id=payload.scene_id,
            qa_status=payload.qa_status,
            source_adapter=payload.source_adapter,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/projects/{project_id}/flow-url")
def save_project_flow_url(project_id: int, payload: FlowProjectUrlIn, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    saved = _set_flow_project_url(db, project_id, payload.flow_project_url)
    db.commit()
    return {"project_id": project_id, "flow_project_url": saved}


@router.put("/projects/{project_id}/flow-audio-mode")
def save_project_flow_audio_mode(project_id: int, payload: FlowAudioModeIn, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    saved = set_flow_audio_mode(db, project_id, payload.flow_audio_mode)
    db.commit()
    return {"project_id": project_id, "flow_audio_mode": saved}


@router.put("/projects/{project_id}/flow-prompt-format")
def save_project_flow_prompt_format(project_id: int, payload: FlowPromptFormatIn, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=project_id).first():
        raise HTTPException(status_code=404, detail="Project not found.")
    saved = set_flow_prompt_format(db, project_id, payload.flow_prompt_format)
    db.commit()
    return {"project_id": project_id, "flow_prompt_format": saved}


@router.get("/downloads-config")
def read_downloads_config(db: Session = Depends(get_db)):
    return get_downloads_watch_config(db)


@router.put("/downloads-config")
def update_downloads_config(payload: DownloadsConfigIn, db: Session = Depends(get_db)):
    since_ts = _utcnow().timestamp() if payload.reset_watch_since else None
    return set_downloads_watch_config(
        db,
        enabled=payload.enabled,
        folder_path=payload.folder_path,
        auto_attach_active_scene=payload.auto_attach_active_scene,
        watch_since_ts=since_ts,
    )
