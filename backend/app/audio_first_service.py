"""Phase 4 — Strong Male Kokoro Audio-First Engine, Caching, Number/Abbrev Cleanup & timing.json."""
from __future__ import annotations

import hashlib
import json
import re
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.adapters.tts.kokoro_backend import DEFAULT_VOICE, synthesize_voiceover
from app.adapters.video_editor.qa_checks import check_audio_track
from app.brain_service import get_or_seed_channel_brain
from app.config import settings
from app.models import AgentLog, EditingProject, ProductionPacket, Project, Scene

BREATH_GAP_MS = 160  # tight 0.16s pause between scenes (zero dead air)
MAX_AUTO_ADJUST_SPEED = 1.08
MAX_OVERSHOOT_RATIO = 1.12  # <= 12% over target triggers gentle speed fit up to 1.08x

VOICE_TONE_PRESETS: dict[str, dict[str, float]] = {
    "HOOK_PUNCH": {"speed": 1.04, "lead_ms": 50, "gap_ms": 120},
    "EMPATHETIC_MISTAKE": {"speed": 0.97, "lead_ms": 100, "gap_ms": 250},
    "SLOW_TEACH": {"speed": 0.91, "lead_ms": 150, "gap_ms": 350},
    "BREAKTHROUGH_LIFT": {"speed": 1.02, "lead_ms": 150, "gap_ms": 180},
    "WARM_CLOSE": {"speed": 0.99, "lead_ms": 100, "gap_ms": 220},
}

MUSIC_CUE_TO_ENVELOPE: dict[str, dict[str, Any]] = {
    "SUDDEN_HIT": {"mode": "SWELL", "db": -10.5, "mute_drop_sec": 0.0},
    "SUBTLE_BED": {"mode": "REDUCE", "db": -20.0, "mute_drop_sec": 0.0},
    "MUTE_DROP": {"mode": "MUTE_DROP", "db": -30.0, "mute_drop_sec": 0.35},
    "ELEVATE_SWELL": {"mode": "SWELL", "db": -10.5, "mute_drop_sec": 0.0},
}

_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _int_to_words(n: int) -> str:
    if n < 0:
        return f"minus {_int_to_words(-n)}"
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, rem = divmod(n, 10)
        return _TENS[t] if rem == 0 else f"{_TENS[t]} {_ONES[rem]}"
    if n < 1000:
        h, rem = divmod(n, 100)
        return f"{_ONES[h]} hundred" if rem == 0 else f"{_ONES[h]} hundred {_int_to_words(rem)}"
    return str(n)


def preprocess_tts_text(text: str, pronunciations: dict[str, str] | None = None) -> str:
    """Clean markdown noise, expand numbers/abbreviations, and apply Voice Kit pronunciations."""
    out = (text or "").strip()
    if not out:
        return ""

    # 1. Strip markdown & formatting noise
    out = re.sub(r"[*_`~]+", "", out)
    out = re.sub(r"^#{1,6}\s*", "", out, flags=re.MULTILINE)
    out = out.replace("—", ", ").replace("–", ", ")

    # 2. Hyphenated tempo codes like 2-1-1 -> two one one
    def _tempo_sub(m: re.Match[str]) -> str:
        parts = [p for p in m.group(0).split("-") if p.isdigit()]
        return " ".join(_int_to_words(int(p)) for p in parts)

    out = re.sub(r"\b\d-\d-\d(?:-\d)?\b", _tempo_sub, out)

    # 3. Expand degrees, percentages & common abbreviations
    out = re.sub(r"(\d+)\s*°", lambda m: f"{_int_to_words(int(m.group(1)))} degrees", out)
    out = re.sub(r"(\d+)\s*%", lambda m: f"{_int_to_words(int(m.group(1)))} percent", out)
    out = re.sub(r"\bw/\s*", "with ", out, flags=re.IGNORECASE)
    out = re.sub(r"\be\.g\.\b", "for example", out, flags=re.IGNORECASE)
    out = re.sub(r"\bvs\.?\b", "versus", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s*(?:secs?|s)\b", lambda m: f"{_int_to_words(int(m.group(1)))} seconds", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s*(?:mins?)\b", lambda m: f"{_int_to_words(int(m.group(1)))} minutes", out, flags=re.IGNORECASE)
    # Keep "rep" / "reps" verbatim so spoken Kokoro audio matches .ass captions 1:1

    # 4. Expand decimals (2.5 -> two point five) and standalone integers (0..999)
    out = re.sub(
        r"\b(\d+)\.(\d+)\b",
        lambda m: f"{_int_to_words(int(m.group(1)))} point {' '.join(_int_to_words(int(ch)) for ch in m.group(2))}",
        out,
    )
    out = re.sub(
        r"\b(\d{1,3})\b",
        lambda m: _int_to_words(int(m.group(1))) if int(m.group(1)) <= 999 else m.group(1),
        out,
    )

    # 5. Apply Voice Kit pronunciation overrides (e.g. Calkith -> Cal-kith)
    for term, phonetic in (pronunciations or {}).items():
        clean_term = str(term or "").strip()
        clean_phon = str(phonetic or "").strip()
        if clean_term and clean_phon:
            out = re.sub(rf"\b{re.escape(clean_term)}\b", clean_phon, out, flags=re.IGNORECASE)

    out = re.sub(r"\s+", " ", out).strip()
    return out


def scene_wav_cache_key(voice_id: str, speed: float, clean_text: str) -> str:
    raw = f"{voice_id}|{round(float(speed), 3):.3f}|{clean_text}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


def _wav_duration_sec(wav_path: Path) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 24000
        return round(frames / float(rate), 3)


def _join_wavs_with_gaps(wav_entries: list[tuple[Path, int]], out_wav: Path) -> float:
    """Join cached per-scene WAV files cleanly with scene-specific breath gaps (ELEVATE vs SLOW_TEACH)."""
    if not wav_entries:
        raise ValueError("No scene WAV files to join.")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    params = None
    chunks: list[bytes] = []
    for idx, (p, gap_ms) in enumerate(wav_entries):
        with wave.open(str(p), "rb") as wf:
            cur_params = wf.getparams()
            if params is None:
                params = cur_params
            chunks.append(wf.readframes(cur_params.nframes))
            if idx < len(wav_entries) - 1 and gap_ms > 0:
                gap_frames = int(round((cur_params.framerate * gap_ms) / 1000.0))
                chunks.append(b"\x00" * (gap_frames * cur_params.nchannels * cur_params.sampwidth))
    assert params is not None
    with wave.open(str(out_wav), "wb") as out_wf:
        out_wf.setnchannels(params.nchannels)
        out_wf.setsampwidth(params.sampwidth)
        out_wf.setframerate(params.framerate)
        for ch in chunks:
            out_wf.writeframes(ch)
    return _wav_duration_sec(out_wav)


def run_audio_first_for_project(
    db: Session,
    project_id: int,
    *,
    voice_override: str | None = None,
    speed_override: float | None = None,
    synth_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run Strong Male Kokoro TTS sequentially per scene, cache by (voice, speed, text_hash),
    read channel audio_profile_json pacing_modes (ELEVATE/NORMAL/SLOW_TEACH), fit <=12% up to 1.08x,
    flag scenes still over, and write timing.json."""
    from app.brain_service import normalize_audio_profile

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")
    brain = get_or_seed_channel_brain(db, project.channel_id)
    vkit = dict(brain.voice_kit or {})
    ap = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=vkit)
    pacing_presets = dict(ap.get("pacing_modes") or {})
    voice_id = (voice_override or ap.get("voice_id") or vkit.get("voice_id") or DEFAULT_VOICE).strip()
    base_speed = float(speed_override if speed_override is not None else (ap.get("base_speed") or vkit.get("speed") or 0.98))
    pronunciations = dict(ap.get("pronunciations") or vkit.get("pronunciations") or {})

    pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
    scenes_db = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    if pkt and pkt.scenes_json:
        scene_items = [
            {
                "scene_number": int(s["scene_number"]),
                "text": str(s.get("narration_line") or "").strip(),
                "target_duration_sec": float(s.get("target_duration_sec") or 5.0),
                "tempo_cue": str(s.get("tempo_cue") or "").strip(),
                "pacing_mode": str(s.get("pacing_mode") or "NORMAL").upper(),
                "music_envelope": str(s.get("music_envelope") or "REDUCE").upper(),
                "music_cue": str(s.get("music_cue") or "").upper(),
                "voice_tone": str(s.get("voice_tone") or "").upper(),
            }
            for s in pkt.scenes_json
        ]
    else:
        scene_items = [
            {
                "scene_number": int(s.scene_number),
                "text": str(s.narration_segment or "").strip(),
                "target_duration_sec": float(s.duration_sec or 5.0),
                "tempo_cue": "",
                "pacing_mode": "NORMAL",
                "music_envelope": "REDUCE",
                "music_cue": "",
                "voice_tone": "",
            }
            for s in scenes_db
        ]

    if not scene_items:
        raise ValueError("Project has no scenes to synthesize.")

    tts_callable = synth_fn or synthesize_voiceover
    audio_dir = settings.data_dir / "projects" / str(project_id) / "audio"
    cache_dir = audio_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for d in (audio_dir, cache_dir):
        try:
            d.chmod(0o700)
        except OSError:
            pass

    def _synthesize_cached(clean_txt: str, spd: float) -> tuple[Path, float, bool]:
        ck = scene_wav_cache_key(voice_id, spd, clean_txt)
        cpath = cache_dir / f"{ck}.wav"
        if cpath.exists() and cpath.stat().st_size > 44:
            return cpath, _wav_duration_sec(cpath), True
        res = tts_callable(
            text=clean_txt,
            output_wav=cpath,
            voice=voice_id,
            speed=spd,
            pronunciations=pronunciations,
        )
        if not res.get("ok") or not cpath.exists():
            raise RuntimeError(res.get("error") or "Kokoro scene synthesis failed.")
        dur = float(res.get("duration_sec") or _wav_duration_sec(cpath))
        return cpath, dur, False

    timing_scenes: list[dict[str, Any]] = []
    over_scenes: list[dict[str, Any]] = []
    joined_wavs: list[tuple[Path, int]] = []
    cursor_ms = 0
    cache_hits = 0

    for sc in scene_items:
        num = int(sc["scene_number"])
        raw_txt = sc["text"]
        target_sec = max(1.0, float(sc["target_duration_sec"] or 5.0))
        pacing_mode = str(sc.get("pacing_mode") or "NORMAL").upper()
        voice_tone = str(sc.get("voice_tone") or "").upper()
        tone_cfg = VOICE_TONE_PRESETS.get(voice_tone)
        pacing_cfg = dict(pacing_presets.get(pacing_mode) or pacing_presets.get("NORMAL") or {})
        if speed_override is not None:
            scene_speed = float(speed_override)
        elif tone_cfg:
            scene_speed = float(tone_cfg["speed"])
        else:
            scene_speed = float(pacing_cfg.get("speed") or base_speed)
        scene_lead_ms = int(tone_cfg["lead_ms"]) if tone_cfg else 0
        scene_gap_ms = int(tone_cfg["gap_ms"]) if tone_cfg else int(pacing_cfg.get("gap_ms") if pacing_cfg.get("gap_ms") is not None else BREATH_GAP_MS)
        music_cue = str(sc.get("music_cue") or "").upper()
        cue_env = MUSIC_CUE_TO_ENVELOPE.get(music_cue)
        music_env = cue_env["mode"] if cue_env else str(sc.get("music_envelope") or "REDUCE").upper()
        clean_txt = preprocess_tts_text(raw_txt, pronunciations)

        if not clean_txt:
            dur_ms = int(round(target_sec * 1000))
            timing_scenes.append(
                {
                    "scene_number": num,
                    "start_ms": cursor_ms,
                    "end_ms": cursor_ms + dur_ms,
                    "duration_ms": dur_ms,
                    "target_duration_sec": round(target_sec, 2),
                    "text": "",
                    "clean_text": "",
                    "word_count": 0,
                    "voice_id": voice_id,
                    "speed_used": scene_speed,
                    "pacing_mode": pacing_mode,
                    "music_envelope": music_env,
                    "music_cue": music_cue or "SUBTLE_BED",
                    "voice_tone": voice_tone or "SLOW_TEACH",
                    "lead_ms": scene_lead_ms,
                    "gap_after_ms": scene_gap_ms,
                    "cache_hit": False,
                    "fit_status": "SILENT",
                    "wav_path": None,
                }
            )
            cursor_ms += dur_ms
            continue

        used_speed = scene_speed
        wav_path, wav_dur, hit = _synthesize_cached(clean_txt, used_speed)
        if hit:
            cache_hits += 1

        fit_status = "FITS"
        if wav_dur > target_sec:
            if wav_dur <= target_sec * MAX_OVERSHOOT_RATIO:
                adj_speed = min(MAX_AUTO_ADJUST_SPEED, round(scene_speed * (wav_dur / (target_sec * 0.97)), 2))
                if adj_speed > used_speed:
                    used_speed = adj_speed
                    wav_path, wav_dur, hit2 = _synthesize_cached(clean_txt, used_speed)
                    if hit2:
                        cache_hits += 1
                    fit_status = "FITS_ADJUSTED" if wav_dur <= target_sec else "OVER_NEEDS_TRIM"
                else:
                    fit_status = "OVER_NEEDS_TRIM"
            else:
                fit_status = "OVER_NEEDS_TRIM"

        if fit_status == "OVER_NEEDS_TRIM":
            over_by = round(wav_dur - target_sec, 2)
            over_scenes.append(
                {
                    "scene_number": num,
                    "wav_duration_sec": round(wav_dur, 2),
                    "target_duration_sec": round(target_sec, 2),
                    "over_by_sec": over_by,
                    "text": raw_txt,
                    "suggestion": f"Shorten Scene {num} narration by ~{max(1, int(round(over_by * 2.4)))} words so it fits <= {target_sec:g}s cleanly.",
                }
            )

        dur_ms = int(round(wav_dur * 1000))
        rel_wav = str(wav_path.relative_to(settings.data_dir))
        timing_scenes.append(
            {
                "scene_number": num,
                "start_ms": cursor_ms,
                "end_ms": cursor_ms + dur_ms,
                "duration_ms": dur_ms,
                "target_duration_sec": round(target_sec, 2),
                "text": raw_txt,
                "clean_text": clean_txt,
                "word_count": len(raw_txt.split()),
                "voice_id": voice_id,
                "speed_used": used_speed,
                "pacing_mode": pacing_mode,
                "music_envelope": music_env,
                "music_cue": music_cue or "SUBTLE_BED",
                "voice_tone": voice_tone or "SLOW_TEACH",
                "lead_ms": scene_lead_ms,
                "gap_after_ms": scene_gap_ms,
                "cache_hit": hit,
                "fit_status": fit_status,
                "tempo_cue": sc.get("tempo_cue") or "",
                "wav_path": rel_wav,
            }
        )
        joined_wavs.append((wav_path, scene_gap_ms))
        cursor_ms += dur_ms + scene_gap_ms

        # Update DB Scene duration directly from rendered WAV timing
        db_sc = next((x for x in scenes_db if x.scene_number == num), None)
        if db_sc and fit_status != "OVER_NEEDS_TRIM":
            db_sc.duration_sec = round(max(target_sec, wav_dur), 2)

    master_rel = None
    master_check = None
    total_ms = timing_scenes[-1]["end_ms"] if timing_scenes else 0
    if joined_wavs:
        master_wav = audio_dir / "voiceover_master.wav"
        _join_wavs_with_gaps(joined_wavs, master_wav)
        master_rel = str(master_wav.relative_to(settings.data_dir))
        master_check = check_audio_track(master_wav)

    timing_payload = {
        "project_id": project_id,
        "voice_id": voice_id,
        "base_speed": base_speed,
        "breath_gap_ms": BREATH_GAP_MS,
        "total_duration_ms": total_ms,
        "total_duration_sec": round(total_ms / 1000.0, 2),
        "all_fit": len(over_scenes) == 0,
        "over_scenes": over_scenes,
        "cache_hits": cache_hits,
        "voiceover_master_path": master_rel,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scenes": timing_scenes,
    }

    timing_json_path = audio_dir / "timing.json"
    timing_json_path.write_text(json.dumps(timing_payload, indent=2), encoding="utf-8")

    # Wire into EditingProject timeline so Editing + Flow + Captions read it immediately
    edit = db.query(EditingProject).filter_by(project_id=project_id).first()
    if not edit:
        edit = EditingProject(project_id=project_id, backend="ffmpeg", timeline={})
        db.add(edit)
    tl = dict(edit.timeline or {})
    tl["timing_json_path"] = str(timing_json_path.relative_to(settings.data_dir))
    if master_rel:
        tl["voiceover_path"] = master_rel
        tl["voiceover_check"] = master_check or {}
        tl["voiceover_voice"] = voice_id
        tl["voiceover_mode"] = "audio_first_cached"
    edit.timeline = tl

    project.target_duration_sec = max(5, int(round(total_ms / 1000.0))) if total_ms > 0 else project.target_duration_sec
    db.add(
        AgentLog(
            project_id=project_id,
            level="WARNING" if over_scenes else "INFO",
            adapter="kokoro_audio_first",
            message=(
                f"Audio-first synthesis ({voice_id}, cache_hits={cache_hits}/{len(timing_scenes)}, total={timing_payload['total_duration_sec']}s)"
                + (f" — NEEDS TRIM on scene(s): {[o['scene_number'] for o in over_scenes]}" if over_scenes else " — all fit cleanly.")
            ),
        )
    )
    db.commit()
    return timing_payload


def load_project_timing_json(project_id: int) -> dict[str, Any] | None:
    p = settings.data_dir / "projects" / str(project_id) / "audio" / "timing.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
