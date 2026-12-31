"""Phase 4 — Strong Male Kokoro Audio-First Engine, Caching, Number/Abbrev Cleanup & timing.json."""
from __future__ import annotations

import array
import hashlib
import json
import math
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

BREATH_GAP_MS = 220
MAX_AUTO_ADJUST_SPEED = 1.02  # strict cap: never rush Kokoro to cram a long line
MAX_OVERSHOOT_RATIO = 1.06  # only tiny nudge up to 1.02x before warning OVER_NEEDS_TRIM
BOUNDARY_FADE_MS = 20

VOICE_TONE_PRESETS: dict[str, dict[str, float]] = {
    "HOOK_PUNCH": {"gain_db": 1.5, "rate": 1.00, "speed": 1.00, "lead_ms": 0, "gap_ms": 400, "pause_after_sec": 0.40},
    "EMPATHETIC_MISTAKE": {"gain_db": -1.5, "rate": 0.97, "speed": 0.97, "lead_ms": 0, "gap_ms": 250, "pause_after_sec": 0.25},
    "MIDDLE_EXPLAIN": {"gain_db": 0.0, "rate": 0.98, "speed": 0.98, "lead_ms": 0, "gap_ms": 220, "pause_after_sec": 0.22},
    "SLOW_TEACH": {"gain_db": -2.5, "rate": 0.95, "speed": 0.95, "lead_ms": 0, "gap_ms": 350, "pause_after_sec": 0.35},
    "BREAKTHROUGH_LIFT": {"gain_db": 1.0, "rate": 1.00, "speed": 1.00, "lead_ms": 0, "gap_ms": 300, "pause_after_sec": 0.30},
    "WARM_CLOSE": {"gain_db": -1.5, "rate": 0.97, "speed": 0.97, "lead_ms": 0, "gap_ms": 450, "pause_after_sec": 0.45},
}

PUNCTUATION_PAUSE_SEC: dict[str, float] = {
    "?": 0.40,
    "...": 0.35,
    "…": 0.35,
    "—": 0.20,
    "–": 0.20,
    ".": 0.25,
    "!": 0.25,
}


def resolve_voice_tone_preset(voice_tone: str, profile_presets: dict[str, Any] | None = None) -> dict[str, float]:
    """Return normalized `{gain_db, rate, speed, pause_after_sec, gap_ms, lead_ms}` for any tone (legacy-safe)."""
    key = (voice_tone or "MIDDLE_EXPLAIN").upper().strip()
    base = dict(VOICE_TONE_PRESETS.get(key) or VOICE_TONE_PRESETS["MIDDLE_EXPLAIN"])
    override = (profile_presets or {}).get(key)
    if isinstance(override, dict):
        if override.get("gain_db") is not None:
            base["gain_db"] = float(override["gain_db"])
        if override.get("rate") is not None:
            r = float(override["rate"])
            base["rate"] = r
            base["speed"] = r
        elif override.get("speed") is not None:
            r = float(override["speed"])
            base["rate"] = r
            base["speed"] = r
        if override.get("pause_after_sec") is not None:
            p = max(0.05, min(1.0, float(override["pause_after_sec"])))
            base["pause_after_sec"] = p
            base["gap_ms"] = int(round(p * 1000))
    return base


def split_narration_phrases(text: str) -> list[tuple[str, float]]:
    """Split narration at natural phrase boundaries (`?`, `!`, `.`, `...`, `—`) with gentle pause durations.

    Returns list of `(phrase_text, pause_after_sec)`. Final phrase carries `0.0` intra-scene pause
    (the scene's `pause_after_sec` handles inter-scene separation).
    """
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return []
    parts = re.split(r"(\.\.\.|…|[?!.]|[—–])", raw)
    phrases: list[tuple[str, float]] = []
    buf = ""
    i = 0
    while i < len(parts):
        tok = parts[i]
        delim = parts[i + 1] if (i + 1 < len(parts)) else ""
        piece = (tok or "").strip()
        if piece:
            buf = f"{buf} {piece}".strip() if buf else piece
        if delim:
            # Keep decimal numbers like 2.5 together
            if delim == "." and buf and buf[-1].isdigit() and (i + 2 < len(parts)) and (parts[i + 2] or "").lstrip()[:1].isdigit():
                buf = f"{buf}."
                i += 2
                continue
            punct_text = f"{buf}{delim}" if delim in ("?", "!", ".", "...", "…") else buf
            pause_s = float(PUNCTUATION_PAUSE_SEC.get(delim, 0.25))
            if punct_text.strip():
                phrases.append((punct_text.strip(), pause_s))
            buf = ""
        i += 2
    if buf.strip():
        phrases.append((buf.strip(), 0.0))
    if phrases:
        last_txt, _ = phrases[-1]
        phrases[-1] = (last_txt, 0.0)
    return phrases


def _trim_silence_pcm16(
    pcm: bytes,
    *,
    nchannels: int,
    framerate: int,
    threshold: int = 240,
    pad_ms: int = 45,
) -> bytes:
    """Safely trim leading & trailing dead air from 16-bit PCM while keeping consonant tails intact."""
    if not pcm or nchannels <= 0:
        return pcm
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    total_frames = len(samples) // nchannels
    if total_frames == 0:
        return pcm

    first_frame = None
    last_frame = None
    for f in range(total_frames):
        base = f * nchannels
        peak = max(abs(samples[base + ch]) for ch in range(nchannels))
        if peak > threshold:
            first_frame = f
            break
    if first_frame is None:
        # All silence: keep a tiny minimal frame to avoid zero-byte WAV
        keep = min(total_frames, max(1, int(round(framerate * 0.05))))
        return samples[: keep * nchannels].tobytes()

    for f in range(total_frames - 1, first_frame - 1, -1):
        base = f * nchannels
        peak = max(abs(samples[base + ch]) for ch in range(nchannels))
        if peak > threshold:
            last_frame = f
            break
    last_frame = last_frame if last_frame is not None else first_frame
    pad_frames = max(0, int(round((framerate * pad_ms) / 1000.0)))
    s_idx = max(0, first_frame - pad_frames) * nchannels
    e_idx = min(total_frames, last_frame + 1 + pad_frames) * nchannels
    return samples[s_idx:e_idx].tobytes()


def _apply_gain_and_fade_pcm16(
    pcm: bytes,
    *,
    nchannels: int,
    framerate: int,
    gain_db: float = 0.0,
    fade_ms: int = BOUNDARY_FADE_MS,
) -> bytes:
    """Apply per-scene dB gain offset + smooth 15-25ms boundary fade-in/fade-out (soft clip-safe)."""
    if not pcm or nchannels <= 0:
        return pcm
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    total_frames = len(samples) // nchannels
    if total_frames == 0:
        return pcm

    mult = 10.0 ** (float(gain_db) / 20.0)
    fade_frames = min(total_frames // 2, max(1, int(round((framerate * max(0, fade_ms)) / 1000.0))))

    for f in range(total_frames):
        env = 1.0
        if fade_frames > 0:
            if f < fade_frames:
                env = f / float(fade_frames)
            elif f >= total_frames - fade_frames:
                env = (total_frames - 1 - f) / float(fade_frames)
        factor = mult * env
        base = f * nchannels
        for ch in range(nchannels):
            val = int(round(samples[base + ch] * factor))
            if val > 32767:
                val = 32767
            elif val < -32768:
                val = -32768
            samples[base + ch] = val
    return samples.tobytes()


def _write_scene_processed_wav(
    phrase_entries: list[tuple[Path, float]],
    out_wav: Path,
    *,
    gain_db: float = 0.0,
    fade_ms: int = BOUNDARY_FADE_MS,
) -> float:
    """Trim silence per phrase, insert punctuation pauses, apply scene gain_db + smooth boundary fades."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    params = None
    chunks: list[bytes] = []
    for idx, (p, pause_sec) in enumerate(phrase_entries):
        with wave.open(str(p), "rb") as wf:
            cur_p = wf.getparams()
            if params is None:
                params = cur_p
            raw = wf.readframes(cur_p.nframes)
        if cur_p.sampwidth == 2:
            trimmed = _trim_silence_pcm16(raw, nchannels=cur_p.nchannels, framerate=cur_p.framerate)
            faded = _apply_gain_and_fade_pcm16(
                trimmed,
                nchannels=cur_p.nchannels,
                framerate=cur_p.framerate,
                gain_db=gain_db,
                fade_ms=fade_ms,
            )
            chunks.append(faded)
        else:
            chunks.append(raw)
        if idx < len(phrase_entries) - 1 and pause_sec > 0:
            gap_frames = int(round(cur_p.framerate * float(pause_sec)))
            chunks.append(b"\x00" * (gap_frames * cur_p.nchannels * cur_p.sampwidth))
    assert params is not None
    with wave.open(str(out_wav), "wb") as out_wf:
        out_wf.setnchannels(params.nchannels)
        out_wf.setsampwidth(params.sampwidth)
        out_wf.setframerate(params.framerate)
        for ch in chunks:
            out_wf.writeframes(ch)
    return _wav_duration_sec(out_wav)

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
                "pause_after_sec": s.get("pause_after_sec"),
                "emphasis_words": s.get("emphasis_words") or [],
                "visual_mark": str(s.get("visual_mark") or "none").strip().lower(),
                "bone_pain_zone": s.get("bone_pain_zone"),
                "caption_color_role": str(s.get("caption_color_role") or "").strip().lower(),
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
                "pause_after_sec": None,
                "emphasis_words": [],
                "visual_mark": "none",
                "bone_pain_zone": None,
                "caption_color_role": "",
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

    profile_tone_presets = dict(ap.get("voice_tone_presets") or {})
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
        voice_tone = str(sc.get("voice_tone") or "").upper() or "MIDDLE_EXPLAIN"
        tone_cfg = resolve_voice_tone_preset(voice_tone, profile_tone_presets)
        pacing_cfg = dict(pacing_presets.get(pacing_mode) or pacing_presets.get("NORMAL") or {})
        if speed_override is not None:
            scene_speed = float(speed_override)
        elif voice_tone in VOICE_TONE_PRESETS or voice_tone in profile_tone_presets:
            scene_speed = float(tone_cfg["rate"])
        else:
            scene_speed = float(pacing_cfg.get("speed") or base_speed)
        scene_gain_db = float(tone_cfg["gain_db"])
        raw_pause_override = sc.get("pause_after_sec")
        if raw_pause_override is not None and str(raw_pause_override).strip() != "":
            try:
                scene_pause_sec = max(0.18, min(0.50, float(raw_pause_override)))
            except (TypeError, ValueError):
                scene_pause_sec = float(tone_cfg["pause_after_sec"])
        else:
            scene_pause_sec = float(tone_cfg["pause_after_sec"])
        scene_lead_ms = 0
        scene_gap_ms = int(round(scene_pause_sec * 1000))
        music_cue = str(sc.get("music_cue") or "").upper()
        cue_env = MUSIC_CUE_TO_ENVELOPE.get(music_cue)
        music_env = cue_env["mode"] if cue_env else str(sc.get("music_envelope") or "REDUCE").upper()
        clean_txt = preprocess_tts_text(raw_txt, pronunciations)

        emph_raw = sc.get("emphasis_words") or []
        if isinstance(emph_raw, str):
            emphasis_words = [w.strip() for w in emph_raw.split(",") if w.strip()]
        else:
            emphasis_words = [str(w).strip() for w in emph_raw if str(w).strip()]
        visual_mark = str(sc.get("visual_mark") or "none").strip().lower()
        caption_role = str(sc.get("caption_color_role") or "").strip().lower()
        if not caption_role:
            if visual_mark == "x_wrong" or sc.get("bone_pain_zone") or voice_tone == "EMPATHETIC_MISTAKE":
                caption_role = "mistake_pain"
            elif visual_mark == "check_correct" or voice_tone == "BREAKTHROUGH_LIFT":
                caption_role = "correct_fix"
            elif voice_tone == "MIDDLE_EXPLAIN":
                caption_role = "muscle_focus"
            else:
                caption_role = "neutral"

        if not clean_txt:
            dur_ms = int(round(target_sec * 1000))
            timing_scenes.append(
                {
                    "scene_number": num,
                    "start_ms": cursor_ms,
                    "end_ms": cursor_ms + dur_ms,
                    "duration_ms": dur_ms,
                    "speech_duration_ms": 0,
                    "target_duration_sec": round(target_sec, 2),
                    "text": "",
                    "clean_text": "",
                    "word_count": 0,
                    "voice_id": voice_id,
                    "speed_used": scene_speed,
                    "gain_db": scene_gain_db,
                    "pause_after_sec": round(scene_pause_sec, 2),
                    "pacing_mode": pacing_mode,
                    "music_envelope": music_env,
                    "music_cue": music_cue or "SUBTLE_BED",
                    "voice_tone": voice_tone,
                    "lead_ms": scene_lead_ms,
                    "gap_after_ms": scene_gap_ms,
                    "emphasis_words": emphasis_words[:2],
                    "visual_mark": visual_mark,
                    "caption_color_role": caption_role,
                    "phrase_count": 0,
                    "cache_hit": False,
                    "fit_status": "SILENT",
                    "wav_path": None,
                }
            )
            cursor_ms += dur_ms
            continue

        phrases = split_narration_phrases(clean_txt)
        if not phrases:
            phrases = [(clean_txt, 0.0)]

        def _synth_scene_phrases(spd: float) -> tuple[Path, float, int]:
            p_entries: list[tuple[Path, float]] = []
            local_hits = 0
            for ph_txt, ph_pause in phrases:
                ph_path, _ph_dur, ph_hit = _synthesize_cached(ph_txt, spd)
                if ph_hit:
                    local_hits += 1
                p_entries.append((ph_path, ph_pause))
            proc_wav = audio_dir / f"scene_{num:02d}_proc_{int(round(spd * 100))}.wav"
            proc_dur = _write_scene_processed_wav(
                p_entries,
                proc_wav,
                gain_db=scene_gain_db,
                fade_ms=BOUNDARY_FADE_MS,
            )
            return proc_wav, proc_dur, local_hits

        used_speed = scene_speed
        wav_path, wav_dur, local_hits = _synth_scene_phrases(used_speed)
        cache_hits += local_hits

        fit_status = "FITS"
        if wav_dur > target_sec:
            if wav_dur <= target_sec * MAX_OVERSHOOT_RATIO and used_speed < MAX_AUTO_ADJUST_SPEED:
                adj_speed = min(MAX_AUTO_ADJUST_SPEED, round(used_speed * (wav_dur / (target_sec * 0.99)), 2))
                if adj_speed > used_speed:
                    used_speed = adj_speed
                    wav_path, wav_dur, local_hits2 = _synth_scene_phrases(used_speed)
                    cache_hits += local_hits2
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
                    "suggestion": f"Shorten Scene {num} narration by ~{max(1, int(round(over_by * 2.3)))} words (or extend clip) — voice kept <= {MAX_AUTO_ADJUST_SPEED:.2f}x.",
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
                "speech_duration_ms": dur_ms,
                "target_duration_sec": round(target_sec, 2),
                "text": raw_txt,
                "clean_text": clean_txt,
                "word_count": len(raw_txt.split()),
                "voice_id": voice_id,
                "speed_used": used_speed,
                "gain_db": scene_gain_db,
                "pause_after_sec": round(scene_pause_sec, 2),
                "pacing_mode": pacing_mode,
                "music_envelope": music_env,
                "music_cue": music_cue or "SUBTLE_BED",
                "voice_tone": voice_tone,
                "lead_ms": scene_lead_ms,
                "gap_after_ms": scene_gap_ms,
                "emphasis_words": emphasis_words[:2],
                "visual_mark": visual_mark,
                "caption_color_role": caption_role,
                "phrase_count": len(phrases),
                "cache_hit": local_hits == len(phrases),
                "fit_status": fit_status,
                "tempo_cue": sc.get("tempo_cue") or "",
                "wav_path": rel_wav,
            }
        )
        joined_wavs.append((wav_path, scene_gap_ms))
        cursor_ms += dur_ms + scene_gap_ms

        # Update DB Scene duration directly from exact narration + pause timing
        db_sc = next((x for x in scenes_db if x.scene_number == num), None)
        if db_sc:
            db_sc.duration_sec = round(wav_dur + scene_pause_sec, 2)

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
