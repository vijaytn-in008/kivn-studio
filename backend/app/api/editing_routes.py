"""Prompt 5 — FFmpeg Editing, Narration, Subtitles, Automated QA & Human Review API."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.adapters.tts.kokoro_backend import DEFAULT_VOICE, get_tts_status, synthesize_voiceover
from app.adapters.video_editor.base import AudioSegmentInput, ClipInput, RenderRequest
from app.adapters.video_editor.ffmpeg_backend import FFmpegVideoEditor, measure_clip_mean_db
from app.adapters.video_editor.presets import EDITING_PRESETS, VISUAL_STYLE_GRADES, default_preset_for_format
from app.adapters.video_editor.qa_checks import check_audio_track, run_qa_report
from app.config import settings
from app.db import get_db
from app.models import AgentLog, Asset, EditingProject, GeneratedClip, Project, Scene, ScriptVersion
from app.resources import can_start_heavy_job
from app.workflow import WorkflowError, advance_project, record_approval, reject_project

router = APIRouter(prefix="/api/editing", tags=["editing"])

ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _proj_dir(project_id: int, sub: str) -> Path:
    folder = settings.data_dir / "projects" / str(project_id) / sub
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    return folder


def _get_or_create_edit_row(db: Session, project_id: int) -> EditingProject:
    row = db.query(EditingProject).filter_by(project_id=project_id).first()
    if not row:
        row = EditingProject(
            project_id=project_id,
            backend="ffmpeg",
            preset="youtube_shorts_1080x1920",
            timeline={},
            qa_report={},
            status="DRAFT",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _find_approved_branding(db: Session, channel_id: int) -> dict[str, dict[str, Any] | None]:
    """Return latest APPROVED reusable channel_logo, intro_card, outro_card for the channel."""
    out: dict[str, dict[str, Any] | None] = {"channel_logo": None, "intro_card": None, "outro_card": None}
    for atype in ("channel_logo", "intro_card", "outro_card"):
        asset = (
            db.query(Asset)
            .filter_by(channel_id=channel_id, asset_type=atype, reusable=True, approval_status="APPROVED")
            .order_by(Asset.id.desc())
            .first()
        )
        if asset and asset.file_path:
            full = (settings.data_dir / asset.file_path).resolve()
            if full.exists() and full.suffix.lower() not in (".json", ".txt", ".md"):
                out[atype] = {
                    "id": asset.id,
                    "asset_uid": asset.asset_uid,
                    "name": asset.name,
                    "file_path": asset.file_path,
                    "abs_path": str(full),
                }
    return out


DEFAULT_DISCLAIMER_TEXT = (
    "This video is for educational and commentary purposes only. "
    "Any brief third-party excerpts or licensed stock visuals remain the property of their respective owners. "
    "Fitness content is not medical advice — stop immediately if you feel sharp pain."
)


class RenderIn(BaseModel):
    preset_name: str | None = None
    voiceover_volume: float = 0.85
    voiceover_start_sec: float = 0.0
    voiceover_end_sec: float | None = None
    music_volume: float = 0.14
    title_overlay: str = ""
    transition_fade_sec: float = 0.2
    normalize_audio: bool = True
    style_grade: str = "obsidian_matte"
    apply_branding: bool = True
    burn_subtitles: bool = True
    include_disclaimer: bool = False
    disclaimer_text: str = ""
    disclaimer_duration_sec: float = 3.0
    greyscale_meme_stock: bool = False
    trims: dict[str, dict[str, float]] = {}  # {scene_id: {start_sec, end_sec}}


def _is_meme_or_stock_label(*parts: Any) -> bool:
    hay = " ".join(str(p or "").lower() for p in parts)
    return any(tok in hay for tok in ("meme", "stock", "reference_clip", "stock_footage", "timeline_upload", "interrupt"))


class HumanReviewIn(BaseModel):
    decision: str  # APPROVE | REJECT
    notes: str = ""
    return_to_stage: str = "EDITED"


@router.get("/presets")
def list_presets():
    return list(EDITING_PRESETS.values())


@router.get("/style-grades")
def list_style_grades():
    return list(VISUAL_STYLE_GRADES.values())


@router.get("/tts/status")
def tts_status():
    return get_tts_status()


class GenerateVoiceoverIn(BaseModel):
    voice: str = DEFAULT_VOICE
    speed: float = 1.0
    mode: str = "scene_sync"  # scene_sync | full
    text_override: str = ""


@router.post("/projects/{project_id}/generate-voiceover")
def generate_project_voiceover(project_id: int, payload: GenerateVoiceoverIn, db: Session = Depends(get_db)):
    """Generate a consistent offline voiceover WAV via Kokoro-ONNX subprocess, then attach to timeline.

    In `scene_sync` mode (default), synthesizes every scene separately, deduplicates any
    repeated sentence across scenes, pads short lines with silence, and gently fits slightly
    long lines (atempo capped at 1.28x) to each verified clip's exact duration!
    """
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    segments: list[dict[str, Any]] = []
    text = (payload.text_override or "").strip()

    if payload.mode == "scene_sync" and not text:
        excluded_tags = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}
        scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
        verified_clips = (
            db.query(GeneratedClip)
            .filter_by(project_id=project_id, verified=True)
            .order_by(GeneratedClip.id.desc())
            .all()
        )
        latest_clip_dur: dict[int, float] = {}
        for c in verified_clips:
            if (c.qa_status or "").upper() in excluded_tags:
                continue
            if c.scene_id is not None and c.scene_id not in latest_clip_dur and c.duration_sec:
                latest_clip_dur[c.scene_id] = float(c.duration_sec)

        for sc in scenes:
            seg_txt = (sc.narration_segment or "").strip()
            if not seg_txt:
                continue
            segments.append(
                {
                    "scene_number": sc.scene_number,
                    "text": seg_txt,
                    "target_sec": latest_clip_dur.get(sc.id, float(sc.duration_sec or 0.0)),
                }
            )

    if not segments and not text:
        vo_data = get_voiceover_script(project_id, db)
        text = (vo_data.get("full_text") or "").strip()
    if not segments and not text:
        raise HTTPException(status_code=400, detail="Project has no script narration text yet.")

    folder = _proj_dir(project_id, "audio")
    suffix = "synced" if segments else "full"
    from app.brain_service import get_or_seed_channel_brain

    brain = get_or_seed_channel_brain(db, project.channel_id)
    vkit = dict(brain.voice_kit or {})
    pronunciations = dict(vkit.get("pronunciations") or {})
    use_voice = payload.voice or vkit.get("voice_id") or DEFAULT_VOICE
    use_speed = payload.speed if payload.speed != 1.0 else float(vkit.get("speed") or 0.98)

    dest = folder / f"voiceover_{use_voice}_{suffix}_{_utcnow().strftime('%Y%m%d_%H%M%S')}.wav"
    res = synthesize_voiceover(
        text=text,
        segments=segments if segments else None,
        output_wav=dest,
        voice=use_voice,
        speed=use_speed,
        pronunciations=pronunciations,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=503, detail=res.get("error", "Kokoro TTS failed."))

    audio_check = check_audio_track(dest)
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["voiceover_path"] = str(dest.relative_to(settings.data_dir))
    tl["voiceover_check"] = audio_check
    tl["voiceover_voice"] = res.get("voice") or payload.voice
    tl["voiceover_lang"] = res.get("lang")
    tl["voiceover_mode"] = res.get("mode") or ("scene_sync" if segments else "full")
    tl["voiceover_scene_report"] = res.get("scene_report") or []
    tl["voiceover_warnings"] = res.get("warnings") or []
    row.timeline = tl
    db.add(
        AgentLog(
            project_id=project_id,
            level="WARNING" if res.get("warnings") else "INFO",
            adapter="kokoro_tts",
            message=(
                f"Generated local voiceover ({res.get('voice')}, mode={tl['voiceover_mode']}, "
                f"{res.get('duration_sec')}s, {res.get('chunks')} chunk(s))."
            ),
        )
    )
    db.commit()
    return {
        "voiceover_path": tl["voiceover_path"],
        "voice": res.get("voice"),
        "lang": res.get("lang"),
        "mode": tl["voiceover_mode"],
        "duration_sec": res.get("duration_sec"),
        "chunks": res.get("chunks"),
        "scene_report": tl["voiceover_scene_report"],
        "warnings": tl["voiceover_warnings"],
        "check": audio_check,
    }


@router.get("/projects/{project_id}/voiceover-file")
def serve_voiceover_file(project_id: int, db: Session = Depends(get_db)):
    row = db.query(EditingProject).filter_by(project_id=project_id).first()
    rel = (row.timeline or {}).get("voiceover_path") if row else None
    if not rel:
        raise HTTPException(status_code=404, detail="No voiceover attached.")
    resolved = (settings.data_dir / rel).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Voiceover file missing on disk.")
    return FileResponse(str(resolved))


@router.post("/projects/{project_id}/music-prompt")
def build_google_flow_music_prompt(project_id: int, db: Session = Depends(get_db)):
    """Build instrumental prompt from Channel Brain mood + timing.json exact length (strictly no vocals)."""
    from app.audio_first_service import load_project_timing_json
    from app.brain_service import get_or_seed_channel_brain

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    timing_data = load_project_timing_json(project_id)
    dur = (
        max(15, int(round(float(timing_data.get("total_duration_sec") or 0))))
        if timing_data and timing_data.get("total_duration_sec")
        else max(30, int(project.target_duration_sec or 45))
    )
    brain = get_or_seed_channel_brain(db, project.channel_id)
    tone = (brain.bible or {}).get("tone") or "calm, focused, zero hype"
    mood = f"warm minimalist lo-fi electronic bed matching '{tone[:70]}'"
    prompt = (
        f"Strictly instrumental background track ({dur}s length, seamless loop), NO vocals, NO singing, NO speech, NO loud EDM drops. "
        f"Mood: {mood}, steady 88-96 BPM soft pulse, warm muted Rhodes/pad and light understated percussion, "
        f"generous mid-range clarity under strong male voiceover for '{project.title}'."
    )
    return {
        "prompt": prompt,
        "duration_sec": dur,
        "mood": mood,
        "bpm": 92,
        "recommended_volume": 0.12 if project.format == "long" else 0.14,
        "tool_hint": "Click 'Generate in Flow Music' to open Google Flow Music / MusicFX with prompt pasted, then click Generate manually.",
    }


class FlowMusicRunIn(BaseModel):
    account_key: str | None = None
    mood: str | None = None
    bpm: int | None = 92
    custom_prompt: str | None = None
    plan_note: str = "Google Flow Music — verify commercial plan rights before monetizing"


@router.post("/projects/{project_id}/generate-flow-music")
def generate_in_flow_music(project_id: int, payload: FlowMusicRunIn, db: Session = Depends(get_db)):
    """Open Google Flow Music with instrumental prompt pasted & register pending Music Library metadata."""
    from app.adapters.flow_music.adapter import open_flow_music_in_browser
    from app.brain_service import format_flow_music_json_prompt, get_or_seed_channel_brain, normalize_ai_routing
    from app.browser.runtime import AccountAccessDenied
    from app.inbox_service import set_active_flow_target
    from app.models import AppSetting

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    built = build_google_flow_music_prompt(project_id, db)
    prompt_txt = (payload.custom_prompt or "").strip() or built["prompt"]
    mood = (payload.mood or "").strip() or built["mood"]
    try:
        parsed_m = json.loads(prompt_txt)
        is_music_json = isinstance(parsed_m, dict) and "vocals" in parsed_m and "dynamic_arc" in parsed_m
    except (TypeError, ValueError):
        is_music_json = False
    if not is_music_json:
        prompt_txt = format_flow_music_json_prompt(
            {
                "mood": mood,
                "bpm": payload.bpm or built["bpm"],
                "prompt": prompt_txt,
            },
            duration_sec=int(project.target_duration_sec or 40),
        )

    brain = get_or_seed_channel_brain(db, project.channel_id)
    music_route = normalize_ai_routing(brain.ai_routing).get("music", {})
    acct_key = (
        payload.account_key.strip()
        if payload.account_key and payload.account_key.strip()
        else (str(music_route.get("primary_account") or "").strip() or None)
    )

    set_active_flow_target(db, project_id, None)
    meta_key = f"flow_music_pending:{project_id}"
    meta_val = {
        "title": f"{project.title[:48]} — Flow Music",
        "mood": mood,
        "bpm": payload.bpm or built["bpm"],
        "prompt": prompt_txt,
        "plan_note": payload.plan_note.strip(),
    }
    row_meta = db.query(AppSetting).filter_by(key=meta_key).first()
    if not row_meta:
        db.add(AppSetting(key=meta_key, value=meta_val))
    else:
        row_meta.value = meta_val
    db.commit()

    try:
        res = open_flow_music_in_browser(prompt_text=prompt_txt, account_key=acct_key)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "status": res.status,
        "pause_reason": res.pause_reason,
        "message": res.message,
        "external_url": res.external_url,
        "screenshot_path": res.screenshot_path,
        "prompt": prompt_txt,
        "duration_sec": built["duration_sec"],
    }


@router.post("/projects/{project_id}/select-music-track/{track_id}")
def select_music_library_track(project_id: int, track_id: int, db: Session = Depends(get_db)):
    """1-click attach a reusable Music Library track onto this project's timeline."""
    from app.models import MusicLibraryTrack

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    track = db.query(MusicLibraryTrack).filter_by(id=track_id, channel_id=project.channel_id).first()
    if not track or not track.file_path:
        raise HTTPException(status_code=404, detail="Music Library track not found or has no audio file yet.")
    abs_p = (settings.data_dir / track.file_path).resolve()
    if not abs_p.exists():
        raise HTTPException(status_code=404, detail="Track audio file missing on disk.")
    chk = check_audio_track(abs_p)
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["music_path"] = track.file_path
    tl["music_check"] = chk
    tl["music_track_id"] = track.id
    row.timeline = tl
    db.commit()
    return {"music_path": track.file_path, "track_id": track.id, "title": track.title, "check": chk}


@router.get("/projects/{project_id}")
def get_project_editing_state(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_edit_row(db, project_id)
    from app.audio_first_service import load_project_timing_json
    from app.models import MusicLibraryTrack

    branding = _find_approved_branding(db, project.channel_id)
    tracks = (
        db.query(MusicLibraryTrack)
        .filter_by(channel_id=project.channel_id)
        .order_by(MusicLibraryTrack.id.desc())
        .all()
    )
    def_preset = default_preset_for_format(project.format)
    effective_preset = row.preset if (row.preset in EDITING_PRESETS and EDITING_PRESETS[row.preset].get("format") == project.format) else def_preset
    return {
        "id": row.id,
        "project_id": project_id,
        "project_format": project.format,
        "project_stage": project.stage,
        "backend": row.backend,
        "preset": effective_preset,
        "default_preset": def_preset,
        "default_disclaimer_text": DEFAULT_DISCLAIMER_TEXT,
        "output_path": row.output_path,
        "has_render": bool(row.output_path and (settings.data_dir / row.output_path).exists()),
        "timeline": row.timeline or {},
        "timing_json": load_project_timing_json(project_id),
        "music_library": [
            {
                "id": t.id,
                "title": t.title,
                "mood": t.mood,
                "bpm": t.bpm,
                "duration_sec": t.duration_sec,
                "file_path": t.file_path,
                "plan_note": t.plan_note,
            }
            for t in tracks
        ],
        "qa_report": row.qa_report or {},
        "available_branding": {
            k: ({kk: vv for kk, vv in v.items() if kk != "abs_path"} if v else None)
            for k, v in branding.items()
        },
        "status": row.status,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.post("/projects/{project_id}/upload-audio")
async def upload_audio_track(
    project_id: int,
    kind: str = Form("voiceover"),  # voiceover | music
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if kind not in ("voiceover", "music"):
        raise HTTPException(status_code=400, detail="kind must be 'voiceover' or 'music'.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported audio format '{ext}'. Allowed: {sorted(ALLOWED_AUDIO_EXTS)}")

    folder = _proj_dir(project_id, "audio")
    dest = folder / f"{kind}_{_utcnow().strftime('%Y%m%d_%H%M%S')}{ext}"
    content = await file.read()
    if len(content) > 80 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file exceeds 80 MB cap.")
    dest.write_bytes(content)

    audio_check = check_audio_track(dest)
    if not audio_check.get("ok"):
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=audio_check.get("error", "Invalid audio file."))

    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl[f"{kind}_path"] = str(dest.relative_to(settings.data_dir))
    tl[f"{kind}_check"] = audio_check
    row.timeline = tl
    db.commit()
    return {"kind": kind, "path": tl[f"{kind}_path"], "check": audio_check}


@router.post("/projects/{project_id}/upload-subtitles")
async def upload_subtitles(
    project_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".srt", ".vtt"):
        raise HTTPException(status_code=400, detail="Only .srt or .vtt subtitle files are supported.")
    folder = _proj_dir(project_id, "subtitles")
    dest = folder / f"captions_{_utcnow().strftime('%Y%m%d_%H%M%S')}{ext}"
    dest.write_bytes(await file.read())
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["subtitle_path"] = str(dest.relative_to(settings.data_dir))
    row.timeline = tl
    db.commit()
    return {"subtitle_path": tl["subtitle_path"]}


@router.post("/projects/{project_id}/generate-srt")
def generate_script_aligned_srt(project_id: int, db: Session = Depends(get_db)):
    """Create draft SRT captions evenly timed across verified clip duration (zero paid API/Whisper RAM)."""
    script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    if not script or not (script.narration or "").strip():
        raise HTTPException(status_code=400, detail="Project has no script narration text yet.")

    clips = db.query(GeneratedClip).filter_by(project_id=project_id, verified=True).all()
    total_dur = sum(float(c.duration_sec or 0) for c in clips) or 30.0
    raw_text = _dedupe_spoken_text(script.hook, script.narration, script.cta)
    words = raw_text.split()
    chunk_size = 7
    chunks = [" ".join(words[i : i + chunk_size]) for i in range(0, len(words), chunk_size)]
    if not chunks:
        raise HTTPException(status_code=400, detail="Narration is empty.")

    slot = total_dur / len(chunks)
    lines: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        start = (idx - 1) * slot
        end = min(total_dur, idx * slot)
        lines.append(f"{idx}\n{_format_srt_time(start)} --> {_format_srt_time(end)}\n{chunk}\n")

    folder = _proj_dir(project_id, "subtitles")
    dest = folder / f"auto_captions_{_utcnow().strftime('%Y%m%d_%H%M%S')}.srt"
    dest.write_text("\n".join(lines), encoding="utf-8")

    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["subtitle_path"] = str(dest.relative_to(settings.data_dir))
    row.timeline = tl
    db.commit()
    return {"subtitle_path": tl["subtitle_path"], "cue_count": len(chunks), "total_duration_sec": round(total_dur, 2)}


@router.delete("/projects/{project_id}/track/{kind}")
def clear_editing_track(project_id: int, kind: str, db: Session = Depends(get_db)):
    """Remove attached voiceover, music, or subtitle track so you can re-render cleanly without it."""
    if kind not in ("voiceover", "music", "subtitle"):
        raise HTTPException(status_code=400, detail="kind must be 'voiceover', 'music', or 'subtitle'.")
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl.pop(f"{kind}_path", None)
    tl.pop(f"{kind}_check", None)
    row.timeline = tl
    db.commit()
    return {"cleared": kind, "timeline": tl}


def _dedupe_spoken_text(hook: str, narration: str, cta: str) -> str:
    """Combine hook + narration + cta without duplicating hook/cta already inside narration."""
    h = (hook or "").strip()
    n = (narration or "").strip()
    c = (cta or "").strip()
    if n:
        parts = []
        if h and h.lower()[:40] not in n.lower():
            parts.append(h)
        parts.append(n)
        if c and c.lower()[:40] not in n.lower():
            parts.append(c)
        return "\n\n".join(parts)
    return "\n\n".join(p for p in (h, c) if p)


@router.get("/projects/{project_id}/voiceover-script")
def get_voiceover_script(project_id: int, db: Session = Depends(get_db)):
    """Return clean spoken narration text (full + per-scene) ready to record or paste into any TTS tool."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    deduped = _dedupe_spoken_text(script.hook, script.narration, script.cta) if script else ""
    scene_lines = [
        {"scene_number": s.scene_number, "duration_sec": s.duration_sec, "text": (s.narration_segment or "").strip()}
        for s in scenes
        if (s.narration_segment or "").strip()
    ]
    full_text = deduped if deduped else " ".join(x["text"] for x in scene_lines)
    return {
        "project_id": project_id,
        "title": project.title,
        "full_text": full_text,
        "scenes": scene_lines,
        "voice_style_tip": (
            "Calm, warm, patient English coaching voiceover, clear neutral pronunciation, steady pacing, no hype. "
            "Upload 1 complete .mp3/.wav track via 'Import Voiceover' — FFmpeg automatically replaces silent Flow clip audio."
        ),
    }


@router.post("/projects/{project_id}/render")
def render_project_video(project_id: int, payload: RenderIn, db: Session = Depends(get_db)):
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    verified_clips = (
        db.query(GeneratedClip)
        .filter_by(project_id=project_id, verified=True)
        .order_by(GeneratedClip.id.desc())
        .all()
    )
    # Pick latest verified, non-rejected clip per scene in scene order
    excluded_tags = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}
    latest_by_scene: dict[int, GeneratedClip] = {}
    for c in verified_clips:
        if (c.qa_status or "").upper() in excluded_tags:
            continue
        if not c.file_path or not (settings.data_dir / c.file_path).resolve().exists():
            continue
        if c.scene_id is not None and c.scene_id not in latest_by_scene:
            latest_by_scene[c.scene_id] = c

    clip_inputs: list[ClipInput] = []
    for sc in scenes:
        c = latest_by_scene.get(sc.id)
        if not c:
            continue
        trim = payload.trims.get(str(sc.id), {})
        clip_inputs.append(
            ClipInput(
                path=(settings.data_dir / c.file_path).resolve(),
                scene_number=sc.scene_number,
                start_sec=float(trim.get("start_sec") or 0.0),
                end_sec=float(trim["end_sec"]) if trim.get("end_sec") else None,
                greyscale=bool(payload.greyscale_meme_stock)
                and _is_meme_or_stock_label(c.source_adapter, c.file_path, sc.visual_prompt, sc.narration_segment),
                fit_mode=str(trim.get("fit_mode") or "crop_fill"),
            )
        )
    if not clip_inputs:
        raise HTTPException(status_code=400, detail="No verified scene clips available to render yet.")

    chosen_preset_name = payload.preset_name or default_preset_for_format(project.format)
    preset = EDITING_PRESETS.get(chosen_preset_name, EDITING_PRESETS[default_preset_for_format(project.format)])
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    vo_path = (settings.data_dir / tl["voiceover_path"]).resolve() if tl.get("voiceover_path") else None
    mus_path = (settings.data_dir / tl["music_path"]).resolve() if tl.get("music_path") else None
    sub_path = (
        (settings.data_dir / tl["subtitle_path"]).resolve()
        if (payload.burn_subtitles and tl.get("subtitle_path"))
        else None
    )

    disclaimer_text = ""
    if payload.include_disclaimer:
        disclaimer_text = (payload.disclaimer_text or DEFAULT_DISCLAIMER_TEXT).strip()

    branding_applied: list[str] = []
    logo_path: Path | None = None
    intro_path: Path | None = None
    outro_path: Path | None = None
    if payload.apply_branding:
        branding = _find_approved_branding(db, project.channel_id)
        if branding["channel_logo"]:
            logo_path = Path(branding["channel_logo"]["abs_path"])
            branding_applied.append(f"logo:{branding['channel_logo']['name']}")
        if branding["intro_card"]:
            intro_path = Path(branding["intro_card"]["abs_path"])
            branding_applied.append(f"intro:{branding['intro_card']['name']}")
        if branding["outro_card"]:
            outro_path = Path(branding["outro_card"]["abs_path"])
            branding_applied.append(f"outro:{branding['outro_card']['name']}")
    if disclaimer_text:
        branding_applied.append("disclaimer_card")

    render_folder = _proj_dir(project_id, "renders")
    file_prefix = "video" if project.format == "long" else "short"
    out_mp4 = render_folder / f"{file_prefix}_{_utcnow().strftime('%Y%m%d_%H%M%S')}.mp4"

    editor = FFmpegVideoEditor()
    res = editor.render(
        RenderRequest(
            output_path=out_mp4,
            clips=clip_inputs,
            width=preset["width"],
            height=preset["height"],
            fps=preset["fps"],
            voiceover_path=vo_path,
            voiceover_volume=payload.voiceover_volume,
            voiceover_start_sec=payload.voiceover_start_sec,
            voiceover_end_sec=payload.voiceover_end_sec,
            music_path=mus_path,
            music_volume=payload.music_volume,
            subtitle_path=sub_path,
            logo_path=logo_path,
            intro_path=intro_path,
            outro_path=outro_path,
            disclaimer_text=disclaimer_text,
            disclaimer_duration_sec=payload.disclaimer_duration_sec,
            title_overlay=payload.title_overlay,
            transition_fade_sec=payload.transition_fade_sec,
            normalize_audio=payload.normalize_audio,
            style_grade=payload.style_grade,
            preset_name=preset["name"],
        )
    )
    if not res.success or not res.output_path:
        row.status = "FAILED"
        db.add(AgentLog(project_id=project_id, level="ERROR", adapter="ffmpeg_backend", message=res.error or "Render failed"))
        db.commit()
        raise HTTPException(status_code=500, detail=res.error or "FFmpeg render failed.")

    # Run real automated QA report right after render
    qa = run_qa_report(
        video_path=out_mp4,
        expected_scenes=len(scenes),
        verified_clip_scenes=len(clip_inputs),
        subtitle_path=sub_path,
        require_vertical=(project.format == "short"),
    )

    row.preset = preset["name"]
    row.output_path = str(out_mp4.relative_to(settings.data_dir))
    row.qa_report = qa
    row.status = "AWAITING_HUMAN_REVIEW"

    # Never skip HUMAN_REVIEW or mark ready for publishing just because rendering succeeded!
    if project.stage in ("CLIPS_GENERATED", "QA_REVIEW", "EDITED"):
        from app.timing import record_stage_change

        old = project.stage
        project.stage = "HUMAN_REVIEW"
        record_stage_change(db, project, old_stage=old, new_stage="HUMAN_REVIEW")
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Video re-rendered")

    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO" if qa["overall"] != "FAIL" else "WARNING",
            adapter="ffmpeg_backend",
            message=(
                f"Rendered {res.width}×{res.height} ({res.duration_sec}s) → QA={qa['overall']} "
                f"(branding: {', '.join(branding_applied) if branding_applied else 'none'}). Awaiting Human Review."
            ),
        )
    )
    db.commit()
    return {
        "output_path": row.output_path,
        "duration_sec": res.duration_sec,
        "width": res.width,
        "height": res.height,
        "size_bytes": res.size_bytes,
        "branding_applied": branding_applied,
        "qa_report": qa,
        "project_stage": project.stage,
    }


def _build_default_timeline_tracks(db: Session, project_id: int, row: EditingProject) -> dict[str, Any]:
    """Initialize interactive timeline tracks from verified scene clips + attached audio."""
    excluded_tags = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}
    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    verified_clips = (
        db.query(GeneratedClip)
        .filter_by(project_id=project_id, verified=True)
        .order_by(GeneratedClip.id.desc())
        .all()
    )
    latest_by_scene: dict[int, GeneratedClip] = {}
    for c in verified_clips:
        if (c.qa_status or "").upper() in excluded_tags:
            continue
        if not c.file_path or not (settings.data_dir / c.file_path).resolve().exists():
            continue
        if c.scene_id is not None and c.scene_id not in latest_by_scene:
            latest_by_scene[c.scene_id] = c

    video_segments: list[dict[str, Any]] = []
    cursor_ms = 0
    for sc in scenes:
        c = latest_by_scene.get(sc.id)
        if not c:
            continue
        dur_ms = max(200, int(round(float(c.duration_sec or sc.duration_sec or 4.0) * 1000)))
        video_segments.append(
            {
                "id": f"v-{c.id}-1",
                "clip_id": c.id,
                "scene_number": sc.scene_number,
                "label": f"Scene {sc.scene_number}",
                "file_path": c.file_path,
                "source_duration_ms": dur_ms,
                "in_ms": 0,
                "out_ms": dur_ms,
                "start_ms": cursor_ms,
                "volume": 1.0,
            }
        )
        cursor_ms += dur_ms

    tl = dict(row.timeline or {})
    audio_segments: list[dict[str, Any]] = []
    if tl.get("voiceover_path"):
        vo_dur_s = float((tl.get("voiceover_check") or {}).get("duration_sec") or 0.0)
        vo_ms = max(500, int(round(vo_dur_s * 1000))) if vo_dur_s > 0 else max(1000, cursor_ms)
        audio_segments.append(
            {
                "id": "a-vo-1",
                "track": "voiceover",
                "label": f"Voiceover ({tl.get('voiceover_voice') or 'track'})",
                "file_path": tl["voiceover_path"],
                "source_duration_ms": vo_ms,
                "in_ms": 0,
                "out_ms": vo_ms,
                "start_ms": 0,
                "volume": 0.85,
            }
        )
    if tl.get("music_path"):
        mus_dur_s = float((tl.get("music_check") or {}).get("duration_sec") or 0.0)
        mus_ms = max(500, int(round(mus_dur_s * 1000))) if mus_dur_s > 0 else max(1000, cursor_ms)
        audio_segments.append(
            {
                "id": "a-mus-1",
                "track": "music",
                "label": "Background Music",
                "file_path": tl["music_path"],
                "source_duration_ms": mus_ms,
                "in_ms": 0,
                "out_ms": min(mus_ms, max(1000, cursor_ms)),
                "start_ms": 0,
                "volume": 0.14,
            }
        )

    return {"video_segments": video_segments, "audio_segments": audio_segments}


class TimelineSaveIn(BaseModel):
    video_segments: list[dict[str, Any]] = []
    audio_segments: list[dict[str, Any]] = []
    keep_clip_audio: bool | None = None


class TimelineRenderIn(BaseModel):
    video_segments: list[dict[str, Any]] = []
    audio_segments: list[dict[str, Any]] = []
    keep_clip_audio: bool = False
    preset_name: str | None = None
    style_grade: str = "obsidian_matte"
    apply_branding: bool = True
    burn_subtitles: bool = False
    normalize_audio: bool = True
    transition_fade_sec: float = 0.2
    include_disclaimer: bool = False
    disclaimer_text: str = ""
    disclaimer_duration_sec: float = 3.0
    greyscale_meme_stock: bool = False


@router.get("/projects/{project_id}/timeline")
def get_project_timeline(project_id: int, reset: bool = False, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tracks = None if reset else tl.get("tracks")
    if not tracks or (not tracks.get("video_segments") and not tracks.get("audio_segments")):
        tracks = _build_default_timeline_tracks(db, project_id, row)
        tl["tracks"] = tracks
        row.timeline = tl
        db.commit()
    return {
        "project_id": project_id,
        "project_format": project.format,
        "keep_clip_audio": bool(tl.get("keep_clip_audio", False)),
        "video_segments": tracks.get("video_segments") or [],
        "audio_segments": tracks.get("audio_segments") or [],
    }


@router.put("/projects/{project_id}/timeline")
def save_project_timeline(project_id: int, payload: TimelineSaveIn, db: Session = Depends(get_db)):
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["tracks"] = {
        "video_segments": payload.video_segments,
        "audio_segments": payload.audio_segments,
    }
    if payload.keep_clip_audio is not None:
        tl["keep_clip_audio"] = bool(payload.keep_clip_audio)
    row.timeline = tl
    db.commit()
    return {
        "saved": True,
        "video_count": len(payload.video_segments),
        "audio_count": len(payload.audio_segments),
        "keep_clip_audio": bool(tl.get("keep_clip_audio", False)),
    }


class FillSilentVoiceoverIn(BaseModel):
    voice: str = DEFAULT_VOICE
    speed: float = 1.0
    silence_threshold_db: float = -38.0
    scene_numbers: list[int] | None = None


@router.post("/projects/{project_id}/fill-silent-voiceover")
def fill_silent_scenes_voiceover(
    project_id: int,
    payload: FillSilentVoiceoverIn,
    db: Session = Depends(get_db),
):
    """Detect silent Flow clips (or target explicit scene numbers), generate Kokoro audio ONLY for those scenes,
    place them at exact millisecond timeline offsets, and enable keep_clip_audio so speaking Flow clips stay untouched!
    """
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tracks = tl.get("tracks") or {}
    video_segs = list(tracks.get("video_segments") or [])
    if not video_segs:
        tracks = _build_default_timeline_tracks(db, project_id, row)
        video_segs = list(tracks.get("video_segments") or [])
    if not video_segs:
        raise HTTPException(status_code=400, detail="No verified video clips found to analyze.")

    scenes_map = {
        sc.scene_number: sc
        for sc in db.query(Scene).filter_by(project_id=project_id).all()
    }
    explicit_set = set(payload.scene_numbers) if payload.scene_numbers else None

    from app.brain_service import get_or_seed_channel_brain

    brain = get_or_seed_channel_brain(db, project.channel_id)
    vkit = dict(brain.voice_kit or {})
    pronunciations = dict(vkit.get("pronunciations") or {})
    use_voice = payload.voice or vkit.get("voice_id") or DEFAULT_VOICE
    use_speed = payload.speed if payload.speed != 1.0 else float(vkit.get("speed") or 0.98)

    folder = _proj_dir(project_id, "audio")
    new_vo_segs: list[dict[str, Any]] = []
    filled_scenes: list[dict[str, Any]] = []
    cursor_ms = 0

    for idx, vs in enumerate(video_segs, start=1):
        sc_num = int(vs.get("scene_number") or idx)
        dur_ms = max(100, int(vs.get("out_ms") or 0) - int(vs.get("in_ms") or 0))
        seg_start_ms = cursor_ms
        cursor_ms += dur_ms

        rel = str(vs.get("file_path") or "").strip()
        clip_path = (settings.data_dir / rel).resolve() if rel else None
        if not clip_path or not clip_path.exists():
            continue

        mean_db = measure_clip_mean_db(clip_path)
        is_silent = (mean_db is None) or (mean_db <= payload.silence_threshold_db)
        should_fill = (sc_num in explicit_set) if explicit_set is not None else is_silent
        if not should_fill:
            continue

        sc = scenes_map.get(sc_num)
        narration = (sc.narration_segment or "").strip() if sc else ""
        if not narration:
            continue

        dest = folder / f"scene_{sc_num:02d}_{use_voice}_{_utcnow().strftime('%Y%m%d_%H%M%S')}.wav"
        res = synthesize_voiceover(
            text=narration,
            segments=[{"scene_number": sc_num, "text": narration, "target_sec": dur_ms / 1000.0}],
            output_wav=dest,
            voice=use_voice,
            speed=use_speed,
            pronunciations=pronunciations,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=503, detail=res.get("error", f"Kokoro failed for Scene {sc_num}."))

        wav_dur_ms = max(200, int(round(float(res.get("duration_sec") or (dur_ms / 1000.0)) * 1000)))
        rel_wav = str(dest.relative_to(settings.data_dir))
        new_vo_segs.append(
            {
                "id": f"a-vo-s{sc_num}-{_utcnow().strftime('%H%M%S%f')[:9]}",
                "track": "voiceover",
                "label": f"S{sc_num} Kokoro ({payload.voice})",
                "file_path": rel_wav,
                "source_duration_ms": wav_dur_ms,
                "in_ms": 0,
                "out_ms": wav_dur_ms,
                "start_ms": seg_start_ms,
                "volume": 1.0,
            }
        )
        filled_scenes.append(
            {
                "scene_number": sc_num,
                "mean_db": mean_db,
                "start_ms": seg_start_ms,
                "wav_duration_sec": round(wav_dur_ms / 1000.0, 2),
            }
        )

    existing_audio = list(tracks.get("audio_segments") or [])
    non_vo = [a for a in existing_audio if a.get("track") != "voiceover"]
    tl["tracks"] = {
        "video_segments": video_segs,
        "audio_segments": new_vo_segs + non_vo,
    }
    tl["keep_clip_audio"] = True
    row.timeline = tl
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="kokoro_tts",
            message=f"Filled silent scenes {[f['scene_number'] for f in filled_scenes]} with {payload.voice} (keep_clip_audio=True).",
        )
    )
    db.commit()
    return {
        "filled_scenes": filled_scenes,
        "keep_clip_audio": True,
        "audio_segments": tl["tracks"]["audio_segments"],
    }


@router.get("/audio-file")
@router.get("/media-file")
def serve_timeline_audio(path: str):
    """Safely stream an audio/video asset stored under storage/projects/ for timeline preview."""
    resolved = (settings.data_dir / path).resolve()
    projects_root = (settings.data_dir / "projects").resolve()
    if projects_root not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(str(resolved))


@router.post("/projects/{project_id}/render-timeline")
def render_project_timeline(project_id: int, payload: TimelineRenderIn, db: Session = Depends(get_db)):
    """Render exact interactive timeline (trimmed/split/duplicated video + millisecond audio segments)."""
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    tl["tracks"] = {
        "video_segments": payload.video_segments,
        "audio_segments": payload.audio_segments,
    }
    tl["keep_clip_audio"] = bool(payload.keep_clip_audio)
    row.timeline = tl

    clip_inputs: list[ClipInput] = []
    for idx, vs in enumerate(payload.video_segments, start=1):
        rel = str(vs.get("file_path") or "").strip()
        if not rel:
            continue
        p = (settings.data_dir / rel).resolve()
        if settings.data_dir.resolve() not in p.parents or not p.exists():
            continue
        in_sec = max(0.0, float(vs.get("in_ms") or 0) / 1000.0)
        out_raw = vs.get("out_ms")
        out_sec = float(out_raw) / 1000.0 if out_raw is not None else None
        if out_sec is not None and out_sec <= in_sec + 0.05:
            continue
        is_stock_clip = bool(vs.get("is_stock_or_meme")) or _is_meme_or_stock_label(vs.get("label"), vs.get("clip_source"), rel)
        clip_inputs.append(
            ClipInput(
                path=p,
                scene_number=int(vs.get("scene_number") or idx),
                start_sec=in_sec,
                end_sec=out_sec,
                greyscale=bool(vs.get("greyscale")) or (bool(payload.greyscale_meme_stock) and is_stock_clip),
                fit_mode=str(vs.get("fit_mode") or "crop_fill"),
            )
        )
    if not clip_inputs:
        raise HTTPException(status_code=400, detail="Timeline has no valid video segments to render.")

    audio_segs: list[AudioSegmentInput] = []
    for a in payload.audio_segments:
        rel = str(a.get("file_path") or "").strip()
        if not rel:
            continue
        p = (settings.data_dir / rel).resolve()
        if settings.data_dir.resolve() not in p.parents or not p.exists():
            continue
        in_ms = max(0, int(a.get("in_ms") or 0))
        out_raw = a.get("out_ms")
        out_ms = int(out_raw) if out_raw is not None else None
        if out_ms is not None and out_ms <= in_ms + 30:
            continue
        audio_segs.append(
            AudioSegmentInput(
                path=p,
                start_ms=max(0, int(a.get("start_ms") or 0)),
                in_ms=in_ms,
                out_ms=out_ms,
                volume=max(0.0, min(2.0, float(a.get("volume", 1.0)))),
            )
        )

    chosen_preset_name = payload.preset_name or default_preset_for_format(project.format)
    preset = EDITING_PRESETS.get(chosen_preset_name, EDITING_PRESETS[default_preset_for_format(project.format)])
    sub_path = (
        (settings.data_dir / tl["subtitle_path"]).resolve()
        if (payload.burn_subtitles and tl.get("subtitle_path"))
        else None
    )

    branding_applied: list[str] = []
    logo_path = intro_path = outro_path = None
    if payload.apply_branding:
        branding = _find_approved_branding(db, project.channel_id)
        if branding["channel_logo"]:
            logo_path = Path(branding["channel_logo"]["abs_path"])
            branding_applied.append(f"logo:{branding['channel_logo']['name']}")
        if branding["intro_card"]:
            intro_path = Path(branding["intro_card"]["abs_path"])
            branding_applied.append(f"intro:{branding['intro_card']['name']}")
        if branding["outro_card"]:
            outro_path = Path(branding["outro_card"]["abs_path"])
            branding_applied.append(f"outro:{branding['outro_card']['name']}")
    disclaimer_text = (payload.disclaimer_text or DEFAULT_DISCLAIMER_TEXT).strip() if payload.include_disclaimer else ""
    if disclaimer_text:
        branding_applied.append("disclaimer_card")

    render_folder = _proj_dir(project_id, "renders")
    file_prefix = "video" if project.format == "long" else "short"
    out_mp4 = render_folder / f"{file_prefix}_tl_{_utcnow().strftime('%Y%m%d_%H%M%S')}.mp4"

    editor = FFmpegVideoEditor()
    res = editor.render(
        RenderRequest(
            output_path=out_mp4,
            clips=clip_inputs,
            width=preset["width"],
            height=preset["height"],
            fps=preset["fps"],
            audio_segments=audio_segs,
            keep_clip_audio=bool(payload.keep_clip_audio),
            subtitle_path=sub_path,
            logo_path=logo_path,
            intro_path=intro_path,
            outro_path=outro_path,
            disclaimer_text=disclaimer_text,
            disclaimer_duration_sec=payload.disclaimer_duration_sec,
            transition_fade_sec=payload.transition_fade_sec,
            normalize_audio=payload.normalize_audio,
            style_grade=payload.style_grade,
            preset_name=preset["name"],
        )
    )
    if not res.success or not res.output_path:
        row.status = "FAILED"
        db.add(AgentLog(project_id=project_id, level="ERROR", adapter="ffmpeg_backend", message=res.error or "Timeline render failed"))
        db.commit()
        raise HTTPException(status_code=500, detail=res.error or "Timeline render failed.")

    scenes_count = db.query(Scene).filter_by(project_id=project_id).count()
    qa = run_qa_report(
        video_path=out_mp4,
        expected_scenes=scenes_count,
        verified_clip_scenes=len({c.scene_number for c in clip_inputs}),
        subtitle_path=sub_path,
        require_vertical=(project.format == "short"),
    )
    row.preset = preset["name"]
    row.output_path = str(out_mp4.relative_to(settings.data_dir))
    row.qa_report = qa
    row.status = "AWAITING_HUMAN_REVIEW"
    if project.stage in ("CLIPS_GENERATED", "QA_REVIEW", "EDITED"):
        from app.timing import record_stage_change

        old = project.stage
        project.stage = "HUMAN_REVIEW"
        record_stage_change(db, project, old_stage=old, new_stage="HUMAN_REVIEW")
    from app.packet_service import reopen_gate_on_edit
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Video re-rendered")
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO" if qa["overall"] != "FAIL" else "WARNING",
            adapter="ffmpeg_backend",
            message=f"Timeline rendered ({len(clip_inputs)} video, {len(audio_segs)} audio segs, {res.duration_sec}s) → QA={qa['overall']}.",
        )
    )
    db.commit()
    return {
        "output_path": row.output_path,
        "duration_sec": res.duration_sec,
        "width": res.width,
        "height": res.height,
        "size_bytes": res.size_bytes,
        "branding_applied": branding_applied,
        "qa_report": qa,
        "project_stage": project.stage,
    }


@router.post("/projects/{project_id}/export-timeline-audio")
def export_timeline_audio(project_id: int, payload: TimelineSaveIn, db: Session = Depends(get_db)):
    """Bounce all trimmed/split/duplicated/positioned timeline audio segments into ONE clean WAV
    and wire it automatically as the project's saved voiceover track for future renders."""
    import subprocess

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    valid_segs: list[tuple[Path, dict[str, Any]]] = []
    for a in payload.audio_segments:
        rel = str(a.get("file_path") or "").strip()
        if not rel:
            continue
        p = (settings.data_dir / rel).resolve()
        if settings.data_dir.resolve() not in p.parents or not p.exists():
            continue
        in_ms = max(0, int(a.get("in_ms") or 0))
        out_raw = a.get("out_ms")
        out_ms = int(out_raw) if out_raw is not None else None
        if out_ms is not None and out_ms <= in_ms + 30:
            continue
        valid_segs.append((p, a))

    if not valid_segs:
        raise HTTPException(status_code=400, detail="No valid audio segments on the timeline to export.")

    audio_dir = _proj_dir(project_id, "audio")
    out_wav = audio_dir / f"edited_audio_{_utcnow().strftime('%Y%m%d_%H%M%S')}.wav"

    cmd = ["ffmpeg", "-y"]
    filter_parts: list[str] = []
    labels: list[str] = []
    for idx, (p, a) in enumerate(valid_segs):
        cmd += ["-i", str(p)]
        in_s = max(0.0, float(a.get("in_ms") or 0) / 1000.0)
        delay_ms = max(0, int(a.get("start_ms") or 0))
        vol = max(0.0, min(2.0, float(a.get("volume", 1.0))))
        chain = f"[{idx}:a:0]"
        if a.get("out_ms") is not None and int(a["out_ms"]) > int(a.get("in_ms") or 0):
            out_s = float(a["out_ms"]) / 1000.0
            chain += f"atrim=start={in_s:.3f}:end={out_s:.3f},asetpts=PTS-STARTPTS"
        elif in_s > 0:
            chain += f"atrim=start={in_s:.3f},asetpts=PTS-STARTPTS"
        else:
            chain += "asetpts=PTS-STARTPTS"
        if delay_ms > 0:
            chain += f",adelay={delay_ms}|{delay_ms}"
        chain += f",loudnorm=I=-14:TP=-1.5:LRA=11,volume={vol:.2f}"
        lbl = f"[eseg{idx}]"
        filter_parts.append(f"{chain}{lbl}")
        labels.append(lbl)

    if len(labels) == 1:
        filter_parts.append(f"{labels[0]}anull[aout]")
    else:
        filter_parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0:dropout_transition=0[aout]")

    cmd += ["-filter_complex", ";".join(filter_parts), "-map", "[aout]", "-ar", "48000", "-ac", "2", str(out_wav)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0 or not out_wav.exists():
        raise HTTPException(status_code=500, detail=f"Audio bounce failed: {proc.stderr[-400:]}")

    audio_check = check_audio_track(out_wav)
    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    rel_out = str(out_wav.relative_to(settings.data_dir))
    tl["voiceover_path"] = rel_out
    tl["voiceover_check"] = audio_check
    tl["voiceover_mode"] = "edited_bounce"
    # Also persist updated timeline tracks cleanly
    tl["tracks"] = {
        "video_segments": payload.video_segments,
        "audio_segments": payload.audio_segments,
    }
    row.timeline = tl
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="ffmpeg_backend",
            message=f"Exported & wired edited timeline audio ({audio_check.get('duration_sec')}s) → {rel_out}.",
        )
    )
    db.commit()
    return {
        "voiceover_path": rel_out,
        "duration_sec": audio_check.get("duration_sec"),
        "check": audio_check,
        "wired": True,
    }


@router.post("/projects/{project_id}/upload-timeline-media", status_code=201)
async def upload_timeline_media(
    project_id: int,
    track: str = Form("video"),  # video | voiceover | music
    file: UploadFile = File(...),
    image_duration_sec: float = Form(2.5),
    db: Session = Depends(get_db),
):
    """Upload a video, image (converted to a calm 2.5s obsidian card), or audio clip
    directly onto the interactive Visual Timeline Editor."""
    from app.adapters.google_flow.adapter import verify_video_clip
    from app.adapters.video_editor.ffmpeg_backend import _normalize_brand_card

    if track not in ("video", "voiceover", "music"):
        raise HTTPException(status_code=400, detail="track must be 'video', 'voiceover', or 'music'.")

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    ext = Path(file.filename or "").suffix.lower()
    raw_bytes = await file.read()
    if len(raw_bytes) > 250 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds 250 MB limit.")

    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(file.filename or "media").stem).strip("_")[:60] or "media"
    ts = _utcnow().strftime("%Y%m%d_%H%M%S")

    if track == "video":
        vid_exts = {".mp4", ".mov", ".webm", ".mkv"}
        img_exts = {".png", ".jpg", ".jpeg", ".webp"}
        if ext not in vid_exts and ext not in img_exts:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file '{ext}' for video track. Allowed: {sorted(vid_exts | img_exts)}",
            )
        media_dir = _proj_dir(project_id, "timeline_media")
        if ext in img_exts:
            tmp_img = media_dir / f"{safe_stem}_{ts}{ext}"
            tmp_img.write_bytes(raw_bytes)
            out_mp4 = media_dir / f"{safe_stem}_{ts}.mp4"
            w, h = (1920, 1080) if project.format == "long" else (1080, 1920)
            dur = max(1.0, min(15.0, float(image_duration_sec or 2.5)))
            ok_card, err_card = _normalize_brand_card(tmp_img, out_mp4, w, h, 30, "veryfast", "23", default_img_sec=dur)
            tmp_img.unlink(missing_ok=True)
            if not ok_card:
                raise HTTPException(status_code=500, detail=f"Could not convert image to video clip: {err_card}")
            dest = out_mp4
        else:
            dest = media_dir / f"{safe_stem}_{ts}{ext}"
            dest.write_bytes(raw_bytes)

        probe = verify_video_clip(dest)
        if not probe.get("verified"):
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Invalid video file: {probe.get('error')}")

        dur_ms = max(200, int(round(float(probe["duration_sec"]) * 1000)))
        rel = str(dest.relative_to(settings.data_dir))
        seg = {
            "id": f"v-add-{ts}-{safe_stem[:12]}",
            "clip_id": 0,
            "scene_number": 0,
            "label": safe_stem.replace("_", " ")[:28],
            "file_path": rel,
            "source_duration_ms": dur_ms,
            "in_ms": 0,
            "out_ms": dur_ms,
            "start_ms": 0,
            "volume": 1.0,
        }
        db.add(AgentLog(project_id=project_id, level="INFO", adapter="timeline_media", message=f"Added video/image clip '{seg['label']}' ({probe['duration_sec']}s) to timeline."))
        db.commit()
        return {"track": "video", "segment": seg, "probe": probe}

    # Voiceover or Music / SFX track
    if ext not in ALLOWED_AUDIO_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported audio format '{ext}'. Allowed: {sorted(ALLOWED_AUDIO_EXTS)}")
    audio_dir = _proj_dir(project_id, "audio")
    dest = audio_dir / f"{track}_{safe_stem}_{ts}{ext}"
    dest.write_bytes(raw_bytes)
    check = check_audio_track(dest)
    if not check.get("ok"):
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=check.get("error", "Invalid audio file."))
    dur_ms = max(200, int(round(float(check["duration_sec"]) * 1000)))
    rel = str(dest.relative_to(settings.data_dir))
    seg = {
        "id": f"a-{track}-{ts}-{safe_stem[:10]}",
        "track": track,
        "label": safe_stem.replace("_", " ")[:28],
        "file_path": rel,
        "source_duration_ms": dur_ms,
        "in_ms": 0,
        "out_ms": dur_ms,
        "start_ms": 0,
        "volume": 0.85 if track == "voiceover" else 0.14,
    }
    db.add(AgentLog(project_id=project_id, level="INFO", adapter="timeline_media", message=f"Added {track} clip '{seg['label']}' ({check['duration_sec']}s) to timeline."))
    db.commit()
    return {"track": track, "segment": seg, "check": check}


@router.get("/projects/{project_id}/render-file")
def stream_rendered_video(project_id: int, download: bool = False, db: Session = Depends(get_db)):
    row = db.query(EditingProject).filter_by(project_id=project_id).first()
    if not row or not row.output_path:
        raise HTTPException(status_code=404, detail="No rendered video yet.")
    resolved = (settings.data_dir / row.output_path).resolve()
    if settings.data_dir.resolve() not in resolved.parents or not resolved.exists():
        raise HTTPException(status_code=404, detail="Rendered file missing on disk.")
    if download:
        return FileResponse(str(resolved), media_type="video/mp4", filename=resolved.name)
    return FileResponse(str(resolved), media_type="video/mp4")


@router.get("/projects/{project_id}/extract-frame")
def extract_high_quality_frame(
    project_id: int,
    at_sec: float = 1.0,
    download: bool = True,
    db: Session = Depends(get_db),
):
    """Extract a lossless full-resolution PNG frame from the rendered video at `at_sec` seconds."""
    import subprocess

    row = db.query(EditingProject).filter_by(project_id=project_id).first()
    if not row or not row.output_path:
        raise HTTPException(status_code=404, detail="No rendered video yet.")
    video_path = (settings.data_dir / row.output_path).resolve()
    if settings.data_dir.resolve() not in video_path.parents or not video_path.exists():
        raise HTTPException(status_code=404, detail="Rendered file missing on disk.")

    seek = max(0.0, float(at_sec))
    frames_dir = _proj_dir(project_id, "frames")
    out_png = frames_dir / f"frame_{seek:.2f}s.png"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{seek:.3f}", "-i", str(video_path), "-frames:v", "1", str(out_png)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not out_png.exists() or out_png.stat().st_size == 0:
        raise HTTPException(status_code=400, detail=f"Could not extract frame at {seek:.2f}s (check video length).")
    if download:
        return FileResponse(str(out_png), media_type="image/png", filename=f"project_{project_id}_frame_{seek:.2f}s.png")
    return FileResponse(str(out_png), media_type="image/png")


@router.post("/projects/{project_id}/human-review")
def submit_human_video_review(project_id: int, payload: HumanReviewIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    row = _get_or_create_edit_row(db, project_id)
    if not row.output_path:
        raise HTTPException(status_code=400, detail="Render a video before approving/reviewing.")

    if payload.decision == "APPROVE":
        if project.stage != "HUMAN_REVIEW":
            raise HTTPException(
                status_code=409,
                detail=f"Project must be in HUMAN_REVIEW stage to approve final video (currently {project.stage}).",
            )
        try:
            record_approval(db, project, to_stage="SEO_READY", approved_by="human", notes=payload.notes)
            advance_project(db, project, target_stage="SEO_READY", actor="human", notes=payload.notes)
            row.status = "APPROVED"
            db.commit()
        except WorkflowError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
        return {"decision": "APPROVE", "stage": project.stage}

    if payload.decision == "REJECT":
        if not payload.notes.strip():
            raise HTTPException(status_code=400, detail="Revision feedback is required.")
        try:
            reject_project(db, project, return_to_stage=payload.return_to_stage, reason=payload.notes.strip())
            row.status = "REVISION_REQUESTED"
            db.commit()
        except WorkflowError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
        return {"decision": "REJECT", "stage": project.stage}

    raise HTTPException(status_code=400, detail="decision must be 'APPROVE' or 'REJECT'.")


class AudioFirstIn(BaseModel):
    voice: str | None = None
    speed: float | None = None


@router.post("/projects/{project_id}/audio-first")
def trigger_audio_first(project_id: int, payload: AudioFirstIn | None = None, db: Session = Depends(get_db)):
    """Run Strong Male Kokoro Audio-First Engine per scene and write timing.json."""
    from app.audio_first_service import run_audio_first_for_project

    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")
    try:
        return run_audio_first_for_project(
            db,
            project_id,
            voice_override=(payload.voice if payload else None),
            speed_override=(payload.speed if payload else None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class AutoAssembleIn(BaseModel):
    preset_name: str | None = None
    include_hud: bool = True
    greyscale_meme_stock: bool = True
    burn_captions: bool = True
    free_browser_ram: bool = True


def auto_assemble_from_timing(
    db: Session,
    project_id: int,
    *,
    preset_name: str | None = None,
    include_hud: bool = True,
    greyscale_meme_stock: bool = True,
    burn_captions: bool = True,
    free_browser_ram: bool = True,
) -> dict[str, Any]:
    """Assemble timeline directly from timing.json using channel editing_profile & audio_profile -> QA -> Gate 2."""
    from app.adapters.video_editor.ass_captions import generate_monochrome_ass_captions, render_hud_overlay_png
    from app.audio_first_service import load_project_timing_json, run_audio_first_for_project
    from app.brain_service import normalize_audio_profile, normalize_editing_profile
    from app.browser.runtime import browser_runtime
    from app.models import Channel, ChannelBrain, ProductionPacket
    from app.packet_service import reopen_gate_on_edit
    from app.timing import record_stage_change

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")

    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    brain = db.query(ChannelBrain).filter_by(channel_id=project.channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    editing_prof = normalize_editing_profile(brain.editing_profile_json if brain else None, is_calkith=is_calkith)
    audio_prof = normalize_audio_profile(
        brain.audio_profile_json if brain else None,
        fallback_voice_kit=(brain.voice_kit if brain else None),
    )

    if free_browser_ram:
        try:
            browser_runtime.free_ram()
        except Exception:  # noqa: BLE001
            pass

    timing_data = load_project_timing_json(project_id)
    if timing_data is None:
        timing_data = run_audio_first_for_project(db, project_id)

    row = _get_or_create_edit_row(db, project_id)
    tl = dict(row.timeline or {})
    pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
    pkt_scenes = {int(s["scene_number"]): s for s in (pkt.scenes_json or [])} if pkt else {}
    t_scenes = {int(s["scene_number"]): s for s in (timing_data.get("scenes") or [])}

    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    excluded_tags = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}
    verified_clips = (
        db.query(GeneratedClip)
        .filter_by(project_id=project_id, verified=True)
        .order_by(GeneratedClip.id.desc())
        .all()
    )
    latest_by_scene: dict[int, GeneratedClip] = {}
    for c in verified_clips:
        if (c.qa_status or "").upper() in excluded_tags:
            continue
        if not c.file_path or not (settings.data_dir / c.file_path).resolve().exists():
            continue
        if c.scene_id is not None and c.scene_id not in latest_by_scene:
            latest_by_scene[c.scene_id] = c

    canvas_raw = str(editing_prof.get("canvas_bg_hex_or_image") or "#F4F3EE").strip()
    canvas_bg_hex = canvas_raw if canvas_raw.startswith("#") else "#111214"
    card_surface_hex = str(editing_prof.get("card_surface_hex") or "#FFFFFF").strip()
    card_border_hex = str(editing_prof.get("card_border_hex") or "#191B18").strip()
    default_fit = str(editing_prof.get("default_fit_mode") or "crop_fill")
    insert_fit = str(editing_prof.get("insert_fit_mode") or "brand_frame")
    desaturate_inserts = bool(editing_prof.get("desaturate_inserts", is_calkith)) and bool(greyscale_meme_stock)
    cut_style = str(editing_prof.get("cut_transition_style") or "hard_cut")

    clip_inputs: list[ClipInput] = []
    synced_video_segs: list[dict[str, Any]] = []
    t_scenes_list = list(timing_data.get("scenes") or [])
    for idx_sc, sc in enumerate(scenes):
        vc = latest_by_scene.get(sc.id)
        if not vc:
            continue
        t_item = t_scenes.get(sc.scene_number) or {}
        p_item = pkt_scenes.get(sc.scene_number) or {}
        src_type = str(p_item.get("source_type") or "google_flow")
        is_stock = src_type == "local_meme_or_stock" or _is_meme_or_stock_label(vc.source_adapter, vc.file_path)
        is_landscape = bool(vc.width and vc.height and vc.width > vc.height)

        vo_dur = (float(t_item["duration_ms"]) / 1000.0) if t_item.get("duration_ms") else float(sc.duration_sec or 5.0)
        gap_sec = (float(t_item.get("gap_after_ms") or 0) / 1000.0) if idx_sc < len(t_scenes_list) - 1 else 0.35
        target_sec = round(vo_dur + gap_sec, 3)

        end_sec = min(float(vc.duration_sec), target_sec) if vc.duration_sec and vc.duration_sec > target_sec + 0.05 else None
        stretch_to = target_sec if (vc.duration_sec and target_sec > float(vc.duration_sec) + 0.08) else None

        # Dynamic Calkith pacing: crisp full-frame hook (keeps head framed) + subtle punch-in on alternating form cues
        pacing_mode = str(t_item.get("pacing_mode") or p_item.get("pacing_mode") or "NORMAL").upper()
        if cut_style == "hard_cut" and idx_sc > 0 and pacing_mode in ("ELEVATE", "SLOW_TEACH") and idx_sc % 2 == 1:
            scene_cut_style = "subtle_zoompan"
        else:
            scene_cut_style = cut_style

        clip_inputs.append(
            ClipInput(
                path=(settings.data_dir / vc.file_path).resolve(),
                scene_number=sc.scene_number,
                start_sec=0.0,
                end_sec=end_sec,
                greyscale=bool(desaturate_inserts and is_stock),
                fit_mode=insert_fit if (is_stock or (project.format == "short" and is_landscape)) else default_fit,
                canvas_bg_hex=canvas_bg_hex,
                card_surface_hex=card_surface_hex,
                card_border_hex=card_border_hex,
                cut_transition_style=scene_cut_style,
                stretch_to_sec=stretch_to,
            )
        )
        synced_video_segs.append(
            {
                "id": f"v-{sc.scene_number}-{vc.id}",
                "clip_id": vc.id,
                "scene_number": sc.scene_number,
                "label": f"Scene {sc.scene_number}",
                "file_path": vc.file_path,
                "in_ms": 0,
                "out_ms": int(round((end_sec or float(vc.duration_sec or target_sec)) * 1000)),
                "duration_ms": int(round(target_sec * 1000)),
                "greyscale": bool(desaturate_inserts and is_stock),
            }
        )

    if not clip_inputs:
        raise ValueError("No verified scene clips available for auto-assembly.")

    aspect = str(editing_prof.get("aspect_ratio") or ("9:16" if project.format == "short" else "16:9"))
    fallback_preset = "youtube_shorts_1080x1920" if aspect == "9:16" else default_preset_for_format(project.format)
    chosen_preset_name = preset_name or fallback_preset
    preset = EDITING_PRESETS.get(chosen_preset_name, EDITING_PRESETS[default_preset_for_format(project.format)])

    ass_path: Path | None = None
    if burn_captions:
        ass_dest = _proj_dir(project_id, "subtitles") / "captions_channel.ass"
        ass_path = generate_monochrome_ass_captions(
            timing_data,
            ass_dest,
            width=preset["width"],
            height=preset["height"],
            theme=editing_prof.get("caption_ass_theme"),
        )
        tl["subtitle_path"] = str(ass_path.relative_to(settings.data_dir))

    hud_path: Path | None = None
    hud_enabled = bool(include_hud and editing_prof.get("hud_header_enabled", is_calkith))
    if hud_enabled:
        from app.adapters.video_editor.ass_captions import format_hud_level_tempo_badge, format_hud_short_title

        first_tempo = next((s.get("tempo_cue") for s in pkt_scenes.values() if s.get("tempo_cue")), "L1 · 2-1-1 TEMPO")
        hud_dest = _proj_dir(project_id, "frames") / "hud_overlay.png"
        hud_path = render_hud_overlay_png(
            hud_dest,
            exercise_title=format_hud_short_title(project.title, max_chars=24),
            badge_text=format_hud_level_tempo_badge(str(first_tempo)),
            width=preset["width"],
            hud_style=editing_prof.get("hud_style"),
        )

    envelope_defs = dict(audio_prof.get("music_envelopes") or {})
    music_envelope_segments: list[dict[str, Any]] = []
    stinger_start_sec = 0.0
    for t_item in timing_data.get("scenes") or []:
        s_no = int(t_item.get("scene_number") or 0)
        p_item = pkt_scenes.get(s_no) or {}
        cue = str(t_item.get("music_cue") or p_item.get("music_cue") or "SUBTLE_BED").upper()
        mode = str(t_item.get("music_envelope") or p_item.get("music_envelope") or "REDUCE").upper()
        m_cfg = dict(envelope_defs.get(mode) or {})
        st_sec = round(float(t_item.get("start_ms") or 0) / 1000.0, 3)
        if cue == "ELEVATE_SWELL" and stinger_start_sec == 0.0:
            stinger_start_sec = st_sec
        music_envelope_segments.append(
            {
                "scene_number": s_no,
                "start_sec": st_sec,
                "end_sec": round(float(t_item.get("end_ms") or 1000) / 1000.0, 3),
                "mode": mode,
                "music_cue": cue,
                "mute_drop_sec": float(m_cfg.get("mute_drop_sec") or 0.35),
            }
        )

    from app.api.flow_routes import get_flow_audio_mode
    from app.models import MusicLibraryTrack

    flow_audio_mode = get_flow_audio_mode(db, project_id)
    use_flow_scene_music = flow_audio_mode == "flow_scene_music"

    stinger_path = None
    if not use_flow_scene_music:
        stinger_row = (
            db.query(MusicLibraryTrack)
            .filter_by(channel_id=project.channel_id, track_role="elevation_stinger", approved=True)
            .order_by(MusicLibraryTrack.id.desc())
            .first()
        )
        stinger_path = (
            (settings.data_dir / stinger_row.file_path).resolve()
            if (stinger_row and stinger_row.file_path and (settings.data_dir / stinger_row.file_path).resolve().exists())
            else None
        )

    vo_rel = timing_data.get("voiceover_master_path") or tl.get("voiceover_path")
    vo_path = (settings.data_dir / vo_rel).resolve() if vo_rel else None
    mus_path = (
        None
        if use_flow_scene_music
        else ((settings.data_dir / tl["music_path"]).resolve() if tl.get("music_path") else None)
    )

    # Shorts start immediately on frame 1 (zero intro cards, zero archived placeholders)
    branding = _find_approved_branding(db, project.channel_id)
    logo_path = Path(branding["channel_logo"]["abs_path"]) if branding.get("channel_logo") else None
    outro_path = None if project.format == "short" else (Path(branding["outro_card"]["abs_path"]) if branding.get("outro_card") else None)

    style_grade = str(editing_prof.get("color_grade_preset") or "natural")
    if style_grade not in VISUAL_STYLE_GRADES:
        style_grade = "natural"
    cut_sec = float(editing_prof.get("cut_transition_sec") or 0.0)
    fade_in_sec = float(audio_prof.get("fade_in_sec") or 0.25)
    fade_out_sec = float(audio_prof.get("fade_out_sec") or 1.2)

    # Optional top-left corner `X` / `✓` badges synced strictly to scene audio start/end
    corner_badges: list[dict[str, Any]] = []
    if bool(editing_prof.get("corner_mark_badges_enabled", True)):
        from app.adapters.video_editor.ass_captions import render_corner_mark_png

        frames_dir = _proj_dir(project_id, "frames")
        mark_cache: dict[str, Path] = {}
        for t_item in timing_data.get("scenes") or []:
            s_no = int(t_item.get("scene_number") or 0)
            p_item = pkt_scenes.get(s_no) or {}
            mark = str(t_item.get("visual_mark") or p_item.get("visual_mark") or "none").strip().lower()
            if mark not in ("x_wrong", "check_correct"):
                continue
            if mark not in mark_cache:
                mark_cache[mark] = render_corner_mark_png(frames_dir / f"corner_{mark}.png", mark=mark, size=96)
            st_sec = round(float(t_item.get("start_ms") or 0) / 1000.0, 3)
            en_sec = round(float(t_item.get("end_ms") or 0) / 1000.0, 3)
            if en_sec > st_sec:
                corner_badges.append({"path": mark_cache[mark], "start_sec": st_sec, "end_sec": en_sec, "mark": mark})

    out_mp4 = _proj_dir(project_id, "renders") / f"auto_{_utcnow().strftime('%Y%m%d_%H%M%S')}.mp4"
    res = FFmpegVideoEditor().render(
        RenderRequest(
            output_path=out_mp4,
            clips=clip_inputs,
            width=preset["width"],
            height=preset["height"],
            fps=preset["fps"],
            voiceover_path=vo_path if (vo_path and vo_path.exists()) else None,
            music_path=mus_path if (mus_path and mus_path.exists()) else None,
            subtitle_path=ass_path,
            hud_overlay_path=hud_path,
            logo_path=logo_path,
            corner_badges=corner_badges,
            intro_path=None,
            outro_path=outro_path,
            transition_fade_sec=cut_sec,
            keep_clip_audio=use_flow_scene_music,
            normalize_audio=True,
            use_sidechain_ducking=True,
            music_fade_in_sec=fade_in_sec,
            music_fade_out_sec=fade_out_sec,
            music_envelope_segments=[] if use_flow_scene_music else music_envelope_segments,
            elevation_stinger_path=stinger_path,
            elevation_stinger_start_sec=stinger_start_sec,
            style_grade=style_grade,
            preset_name=preset["name"],
        )
    )
    if not res.success or not res.output_path:
        row.status = "FAILED"
        db.commit()
        raise RuntimeError(res.error or "Auto-assemble FFmpeg render failed.")

    qa = run_qa_report(
        video_path=out_mp4,
        expected_scenes=len(scenes),
        verified_clip_scenes=len(clip_inputs),
        subtitle_path=ass_path,
        require_vertical=(project.format == "short" and aspect == "9:16"),
    )
    row.preset = preset["name"]
    row.output_path = str(out_mp4.relative_to(settings.data_dir))
    tracks = dict(tl.get("tracks") or {})
    tracks["video_segments"] = synced_video_segs
    tl["tracks"] = tracks
    row.timeline = tl
    row.qa_report = qa
    row.status = "AWAITING_HUMAN_REVIEW"
    if project.stage in ("FLOW_QUEUED", "CLIPS_GENERATED", "QA_REVIEW", "EDITED"):
        old = project.stage
        project.stage = "HUMAN_REVIEW"
        record_stage_change(db, project, old_stage=old, new_stage="HUMAN_REVIEW")
    reopen_gate_on_edit(db, project_id, gate="gate2", reason="Auto-assembled timeline from timing.json")
    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="auto_assemble",
            message=(
                f"Auto-assembled channel-configured render ({res.width}x{res.height}, {res.duration_sec}s, "
                f"grade={style_grade}, ass={bool(ass_path)}, hud={bool(hud_path)}, envelopes={len(music_envelope_segments)}) -> ready for Gate 2."
            ),
        )
    )
    db.commit()
    return {
        "output_path": row.output_path,
        "duration_sec": res.duration_sec,
        "width": res.width,
        "height": res.height,
        "project_stage": project.stage,
        "qa_report": qa,
        "subtitle_ass": tl.get("subtitle_path"),
        "editing_profile_used": {
            "aspect_ratio": aspect,
            "default_fit_mode": default_fit,
            "insert_fit_mode": insert_fit,
            "cut_transition_style": cut_style,
            "color_grade_preset": style_grade,
            "hud_header_enabled": hud_enabled,
        },
        "music_envelope_segments": music_envelope_segments,
    }


@router.post("/projects/{project_id}/auto-assemble")
def trigger_auto_assemble(project_id: int, payload: AutoAssembleIn | None = None, db: Session = Depends(get_db)):
    """Manually trigger or re-run timing.json auto-assembly -> monochrome .ass -> QA -> Gate 2."""
    ok, ram_msg = can_start_heavy_job()
    if not ok:
        raise HTTPException(status_code=503, detail=f"{ram_msg} Click 'Free RAM' on Overview first.")
    p = payload or AutoAssembleIn()
    try:
        return auto_assemble_from_timing(
            db,
            project_id,
            preset_name=p.preset_name,
            include_hud=p.include_hud,
            greyscale_meme_stock=p.greyscale_meme_stock,
            burn_captions=p.burn_captions,
            free_browser_ram=p.free_browser_ram,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
