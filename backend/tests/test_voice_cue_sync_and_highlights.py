"""Tests for per-section Kokoro sound control, pacing/sync, visual cues, and colored .ass captions."""
from __future__ import annotations

import array
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.video_editor.ass_captions import (
    generate_monochrome_ass_captions,
    render_corner_mark_png,
)
from app.adapters.video_editor.ffmpeg_backend import build_linear_mastering_filter
from app.api.flow_routes import _build_full_flow_prompt, build_flow_scene_json_prompt
from app.audio_first_service import (
    MAX_AUTO_ADJUST_SPEED,
    VOICE_TONE_PRESETS,
    _apply_gain_and_fade_pcm16,
    _trim_silence_pcm16,
    run_audio_first_for_project,
    split_narration_phrases,
)
from app.brain_service import (
    CALKITH_MUSCLE_GROUPS,
    HIGHLIGHT_PALETTE,
    get_or_seed_channel_brain,
    sanitize_ai_visual_prompt,
)
from app.config import settings
from app.db import init_db
from app.models import Channel, ProductionPacket, Project, Scene
from app.packet_service import build_packet_generation_prompt, validate_packet_payload


def _write_tone_wav(path: Path, *, duration_sec: float = 0.6, amp: int = 8000, lead_silence_sec: float = 0.0, tail_silence_sec: float = 0.0, sr: int = 24000) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = [0] * int(round(sr * lead_silence_sec))
    n = int(round(sr * duration_sec))
    body = [int(amp * math.sin(2.0 * math.pi * 220.0 * (i / sr))) for i in range(n)]
    tail = [0] * int(round(sr * tail_silence_sec))
    arr = array.array("h", lead + body + tail)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())
    return len(arr) / float(sr)


def _rms_db(wav_path: Path, start_sec: float, end_sec: float) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        wf.setpos(max(0, int(round(start_sec * sr))))
        frames = wf.readframes(max(1, int(round((end_sec - start_sec) * sr))))
    arr = array.array("h")
    arr.frombytes(frames)
    if not arr:
        return -99.0
    mean_sq = sum(s * s for s in arr) / float(len(arr))
    rms = math.sqrt(mean_sq) / 32768.0
    return 20.0 * math.log10(max(rms, 1e-6))


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_vc.sqlite"))
    (tmp_path / "storage" / "db").mkdir(parents=True, exist_ok=True)
    eng = create_engine(f"sqlite:///{settings.db_path}", connect_args={"check_same_thread": False})
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(app_db, "engine", eng)
    monkeypatch.setattr(app_db, "SessionLocal", TestSession)
    yield TestSession, tmp_path / "storage"
    eng.dispose()


def _seed_calkith_proj(SessionLocal) -> tuple[int, int]:
    s = SessionLocal()
    try:
        ch = Channel(slug="calkith-training", name="Calkith Training", niche="Calisthenics", brand_voice="Calm.")
        s.add(ch)
        s.commit()
        s.refresh(ch)
        get_or_seed_channel_brain(s, ch.id)
        p = Project(channel_id=ch.id, title="Wall Chin Tuck", format="short", target_duration_sec=20, stage="FLOW_QUEUED")
        s.add(p)
        s.commit()
        s.refresh(p)
        return ch.id, p.id
    finally:
        s.close()


def test_six_voice_tones_speed_cap_and_linear_contrast_preservation(env):
    SessionLocal, storage_dir = env
    assert set(VOICE_TONE_PRESETS.keys()) == {
        "HOOK_PUNCH",
        "EMPATHETIC_MISTAKE",
        "MIDDLE_EXPLAIN",
        "SLOW_TEACH",
        "BREAKTHROUGH_LIFT",
        "WARM_CLOSE",
    }
    assert VOICE_TONE_PRESETS["HOOK_PUNCH"]["gain_db"] == 1.5
    assert VOICE_TONE_PRESETS["EMPATHETIC_MISTAKE"]["gain_db"] == -1.5
    assert VOICE_TONE_PRESETS["MIDDLE_EXPLAIN"]["gain_db"] == 0.0
    assert VOICE_TONE_PRESETS["SLOW_TEACH"]["gain_db"] == -2.5
    assert VOICE_TONE_PRESETS["BREAKTHROUGH_LIFT"]["gain_db"] == 1.0
    assert VOICE_TONE_PRESETS["WARM_CLOSE"]["gain_db"] == -1.5
    assert MAX_AUTO_ADJUST_SPEED == 1.02

    # Confirm linear static gain + alimiter preserves exact ~4.0 dB gap (HOOK_PUNCH vs SLOW_TEACH)
    raw_mix = storage_dir / "contrast_raw.wav"
    sr = 24000
    n_seg = sr * 1
    hook_arr = [int(6000 * (10 ** (1.5 / 20.0)) * math.sin(2.0 * math.pi * 220.0 * (i / sr))) for i in range(n_seg)]
    slow_arr = [int(6000 * (10 ** (-2.5 / 20.0)) * math.sin(2.0 * math.pi * 220.0 * (i / sr))) for i in range(n_seg)]
    with wave.open(str(raw_mix), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(array.array("h", hook_arr + slow_arr).tobytes())

    flt = build_linear_mastering_filter(raw_mix, target_lufs=-14.0)
    assert "loudnorm" not in flt
    assert "alimiter=limit=0.84:level=disabled" in flt

    mastered = storage_dir / "contrast_mastered.wav"
    subprocess.run(["ffmpeg", "-y", "-i", str(raw_mix), "-af", flt, str(mastered)], check=True, capture_output=True)
    db_hook = _rms_db(mastered, 0.1, 0.9)
    db_slow = _rms_db(mastered, 1.1, 1.9)
    assert (db_hook - db_slow) == pytest.approx(4.0, abs=0.4)


def test_phrase_splitting_silence_trim_and_cumulative_sync(env):
    SessionLocal, storage_dir = env
    _cid, pid = _seed_calkith_proj(SessionLocal)

    phrases = split_narration_phrases("Head drifting forward? Hold two... then reset—easy!")
    assert len(phrases) == 4
    assert phrases[0][1] == pytest.approx(0.40)  # ?
    assert phrases[1][1] == pytest.approx(0.35)  # ...
    assert phrases[2][1] == pytest.approx(0.20)  # —
    assert phrases[3][1] == pytest.approx(0.0)   # last phrase

    # Verify silence trimming shrinks dead air safely while keeping pad
    sr = 24000
    body = [int(8000 * math.sin(2 * math.pi * 300 * (i / sr))) for i in range(int(sr * 0.2))]
    padded = array.array("h", ([0] * int(sr * 0.4)) + body + ([0] * int(sr * 0.4))).tobytes()
    trimmed = _trim_silence_pcm16(padded, nchannels=1, framerate=sr, pad_ms=45)
    assert len(trimmed) < len(padded) * 0.45
    faded = _apply_gain_and_fade_pcm16(trimmed, nchannels=1, framerate=sr, gain_db=-2.5, fade_ms=20)
    assert len(faded) == len(trimmed)

    s = SessionLocal()
    try:
        scenes_pkt = [
            {
                "scene_number": 1,
                "narration_line": "Head forward? Stop.",
                "target_duration_sec": 3.0,
                "voice_tone": "HOOK_PUNCH",
                "visual_mark": "x_wrong",
                "emphasis_words": ["forward"],
            },
            {
                "scene_number": 2,
                "narration_line": "This is a much longer line that should warn instead of rushing the voiceover speed past one point zero two.",
                "target_duration_sec": 1.0,
                "voice_tone": "SLOW_TEACH",
                "visual_mark": "check_correct",
                "emphasis_words": ["warn"],
            },
        ]
        s.add(ProductionPacket(project_id=pid, scenes_json=scenes_pkt, concept={"title": "T", "hook": "H"}))
        s.add_all([Scene(project_id=pid, scene_number=1, duration_sec=3.0), Scene(project_id=pid, scene_number=2, duration_sec=1.0)])
        s.commit()

        def _fake_synth(*, text, output_wav, voice, speed, pronunciations=None):
            assert voice == "am_onyx"
            assert speed <= MAX_AUTO_ADJUST_SPEED
            dur = 1.4 if "longer" in text else 0.5
            _write_tone_wav(output_wav, duration_sec=dur, lead_silence_sec=0.12, tail_silence_sec=0.12)
            return {"ok": True, "duration_sec": dur + 0.24}

        res = run_audio_first_for_project(s, pid, synth_fn=_fake_synth)
        t1, t2 = res["scenes"][0], res["scenes"][1]
        assert t1["start_ms"] == 0
        assert t1["gap_after_ms"] == 400
        assert t2["start_ms"] == t1["end_ms"] + t1["gap_after_ms"]  # zero cumulative drift
        assert t2["speed_used"] <= 1.02
        assert t2["fit_status"] == "OVER_NEEDS_TRIM"
        assert t1["gain_db"] == 1.5 and t2["gain_db"] == -2.5
        assert t1["caption_color_role"] == "mistake_pain"
        assert t2["caption_color_role"] == "correct_fix"
    finally:
        s.close()


def test_packet_prompt_legacy_compat_and_flow_plain_color_cues(env):
    SessionLocal, _storage = env
    cid, pid = _seed_calkith_proj(SessionLocal)
    s = SessionLocal()
    try:
        built = build_packet_generation_prompt(s, pid)
        for tone in ("HOOK_PUNCH", "EMPATHETIC_MISTAKE", "MIDDLE_EXPLAIN", "SLOW_TEACH", "BREAKTHROUGH_LIFT", "WARM_CLOSE"):
            assert tone in built["prompt"]
        for m in CALKITH_MUSCLE_GROUPS:
            assert f"`{m}`" in built["prompt"]

        # Legacy packet omitting ALL new visual/highlight fields still validates cleanly
        legacy_scenes = []
        for n in range(1, 5):
            legacy_scenes.append({
                "scene_number": n,
                "source_type": "google_flow",
                "camera_angle": "strict_side_profile",
                "active_muscles_11_group": ["upper_back_lats"],
                "start_position": "Stand by wall",
                "end_position": "Tuck chin",
                "tempo_cue": "2-1-1 TEMPO",
                "emotion_state": "relaxed_relief",
                "props_in_scene": [],
                "target_duration_sec": 5,
                "narration_line": "Gently glide your chin straight back.",
            })
        val = validate_packet_payload(
            {"concept": {"title": "Chin Tuck", "hook": "Head drifting?"}, "scenes": legacy_scenes},
            db=s,
            channel_id=cid,
        )
        assert val["valid"] is True
        assert val["scenes"][0]["visual_mark"] == "none"
        assert val["scenes"][0]["muscle_highlight_color"] == "amber_tension"

        # Flow paragraph & lean 6-key JSON emit plain color names (NO literal #HEX!) + deduplicate paper phrase
        sc = Scene(
            project_id=pid,
            scene_number=1,
            duration_sec=5.0,
            camera_angle="strict_side_profile",
            subject="Wall chin tuck",
            flow_prompt="Sketch on warm off-white (#F4F3EE) sketchbook paper.",
        )
        ps = {
            "exercise_name": "Wall Chin Tuck",
            "visual_mark": "x_wrong",
            "bone_pain_zone": "lower cervical spine",
            "pain_highlight_style": "red_joint_ring",
            "muscle_highlight_color": "amber_tension",
            "active_muscles_11_group": ["upper_back_lats"],
            "camera_start_angle": "side_profile_right",
            "camera_movement": "locked_static",
            "camera_end_angle": "side_profile_right",
        }
        para = _build_full_flow_prompt(sc, packet_scene=ps, use_external_tts=True, flow_audio_mode="silent_flow")
        js = build_flow_scene_json_prompt(sc, packet_scene=ps, use_external_tts=True, flow_audio_mode="silent_flow")
        parsed_js = json.loads(js)
        for out in (para, js):
            assert "deep crimson red" in out
            assert "lower cervical spine" in out
            assert "burnt amber orange" in out
            assert "#C92A2A" not in out
            assert "#1B7F4B" not in out
            assert "#C85A0E" not in out
            assert "extra limbs" not in out.lower()
        assert list(parsed_js.keys()) == ["subject", "action", "camera", "setting", "style", "audio"]
        assert "warm off-white warm off-white" not in sanitize_ai_visual_prompt("warm off-white (#F4F3EE) sketchbook paper")
        assert "sketchbook paper sketchbook paper" not in sanitize_ai_visual_prompt("warm off-white (#F4F3EE) sketchbook paper")
    finally:
        s.close()


def test_ass_caption_exact_bgr_colors_safe_margin_and_corner_badges(tmp_path: Path):
    timing = {
        "scenes": [
            {"scene_number": 1, "start_ms": 0, "end_ms": 1500, "text": "Stop neck strain now", "emphasis_words": ["strain"], "caption_color_role": "mistake_pain"},
            {"scene_number": 2, "start_ms": 1800, "end_ms": 3300, "text": "Glide chin back cleanly", "emphasis_words": ["cleanly"], "caption_color_role": "correct_fix"},
            {"scene_number": 3, "start_ms": 3600, "end_ms": 5100, "text": "Upper back engages here", "emphasis_words": ["back"], "caption_color_role": "muscle_focus"},
        ]
    }
    ass_path = tmp_path / "colored.ass"
    generate_monochrome_ass_captions(timing, ass_path, width=1080, height=1920, theme={"margin_v": 200})
    txt = ass_path.read_text(encoding="utf-8")

    # Verify exact BGR byte order (&H00BBGGRR&) and safe Shorts MarginV >= 380
    assert "&H002A2AC9&" in txt  # #C92A2A crimson
    assert "&H004B7F1B&" in txt  # #1B7F4B emerald
    assert "&H000E5AC8&" in txt  # #C85A0E burnt amber
    assert "&H00181B19" in txt   # #191B18 charcoal
    assert ",380,1" in txt
    assert HIGHLIGHT_PALETTE["mistake_pain"]["hex"] == "#C92A2A"

    # Corner X & checkmark PNGs render cleanly
    px = render_corner_mark_png(tmp_path / "x.png", mark="x_wrong", size=96)
    pc = render_corner_mark_png(tmp_path / "c.png", mark="check_correct", size=96)
    assert px.exists() and px.stat().st_size > 200
    assert pc.exists() and pc.stat().st_size > 200
