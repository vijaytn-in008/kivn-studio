"""Tests for the 4-Module Upgrade (Music Arcs/Tones, Stronger Emotions, Biomechanics/Sanitizer/HUD, Privacy)."""
from __future__ import annotations

import re
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.video_editor.ass_captions import format_hud_level_tempo_badge, format_hud_short_title
from app.api.flow_routes import _build_full_flow_prompt
from app.audio_first_service import VOICE_TONE_PRESETS, preprocess_tts_text, run_audio_first_for_project
from app.brain_service import (
    DEFAULT_CALKITH_EMOTIONS,
    DEFAULT_CALKITH_MUSIC_PRESETS,
    format_emotion_flow_cues,
    get_or_seed_channel_brain,
    sanitize_ai_visual_prompt,
)
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Asset, Channel, ProductionPacket, Project, Scene
from app.packet_service import build_monochrome_thumbnail_prompt, validate_packet_payload


def _fake_wav_synth(*, text: str, output_wav: Path, voice: str = "am_onyx", speed: float = 1.0, pronunciations=None):
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    rate = 24000
    dur = max(0.6, min(3.0, len(text.split()) / 2.5 / max(0.7, speed)))
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * dur))
    return {"ok": True, "duration_sec": round(dur, 3)}


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_upgrade.sqlite"))
    (tmp_path / "storage" / "db").mkdir(parents=True, exist_ok=True)
    eng = create_engine(f"sqlite:///{settings.db_path}", connect_args={"check_same_thread": False})
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(app_db, "engine", eng)
    monkeypatch.setattr(app_db, "SessionLocal", TestSession)

    def _override_get_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[app_db.get_db] = _override_get_db
    with TestClient(app) as client:
        yield client, TestSession
    app.dependency_overrides.pop(app_db.get_db, None)
    eng.dispose()


def _seed_calkith(SessionLocal) -> int:
    s = SessionLocal()
    try:
        ch = Channel(slug="calkith-training", name="Calkith Training", niche="Calisthenics", brand_voice="Calm.")
        s.add(ch)
        s.commit()
        s.refresh(ch)
        get_or_seed_channel_brain(s, ch.id)
        s.commit()
        return ch.id
    finally:
        s.close()


def test_module1_music_presets_track_role_reps_and_voice_tones(env):
    client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)

    br = client.get(f"/api/brain/channels/{cid}").json()
    preset_keys = {p["preset_key"] for p in br["music_presets"]}
    assert {"hook_to_payoff_arc", "subtle_focus_bed", "sudden_elevation_swell"}.issubset(preset_keys)
    assert {
        "calkith_hook_fix_bed",
        "calkith_mobility_flow",
        "calkith_motivation_drive",
        "calkith_hook_impact_stinger",
        "calkith_breakthrough_swell",
    }.issubset(preset_keys)
    assert len(DEFAULT_CALKITH_MUSIC_PRESETS) == 8

    # Save track with elevation_stinger role
    t_res = client.post(
        f"/api/brain/channels/{cid}/music-tracks",
        json={"title": "Riser Drop", "track_role": "elevation_stinger", "bpm": 112},
    )
    assert t_res.status_code == 201
    assert t_res.json()["track_role"] == "elevation_stinger"

    # "reps" MUST stay verbatim (no "repetitions" expansion)
    cleaned = preprocess_tts_text("Do 5 slow reps with Calkith control.", {"Calkith": "Cal-kith"})
    assert "reps" in cleaned.lower()
    assert "repetitions" not in cleaned.lower()
    assert "Cal-kith" in cleaned

    # Check exact VOICE_TONE_PRESETS (6 tones with gain_db & gentle pacing)
    assert VOICE_TONE_PRESETS["HOOK_PUNCH"]["speed"] == 1.00
    assert VOICE_TONE_PRESETS["EMPATHETIC_MISTAKE"]["speed"] == 0.97
    assert VOICE_TONE_PRESETS["MIDDLE_EXPLAIN"]["speed"] == 0.98
    assert VOICE_TONE_PRESETS["SLOW_TEACH"]["speed"] == 0.95
    assert VOICE_TONE_PRESETS["BREAKTHROUGH_LIFT"]["speed"] == 1.00
    assert VOICE_TONE_PRESETS["WARM_CLOSE"]["speed"] == 0.97

    s = SessionLocal()
    try:
        proj = Project(channel_id=cid, title="Glute Bridge Test", format="short", target_duration_sec=20)
        s.add(proj)
        s.commit()
        s.refresh(proj)
        pkt = ProductionPacket(
            project_id=proj.id,
            scenes_json=[
                {"scene_number": 1, "narration_line": "Stop arching your back on reps.", "target_duration_sec": 5, "music_cue": "SUDDEN_HIT", "voice_tone": "HOOK_PUNCH"},
                {"scene_number": 2, "narration_line": "Drive through flat bare heels.", "target_duration_sec": 5, "music_cue": "MUTE_DROP", "voice_tone": "SLOW_TEACH"},
            ],
        )
        s.add(pkt)
        s.commit()
        timing = run_audio_first_for_project(s, proj.id, synth_fn=_fake_wav_synth)
        assert timing["scenes"][0]["speed_used"] == 1.00
        assert timing["scenes"][0]["gain_db"] == 1.5
        assert timing["scenes"][0]["music_cue"] == "SUDDEN_HIT"
        assert timing["scenes"][1]["speed_used"] == 0.95
        assert timing["scenes"][1]["gain_db"] == -2.5
        assert timing["scenes"][1]["music_cue"] == "MUTE_DROP"
        assert timing["scenes"][1]["gap_after_ms"] == 350
    finally:
        s.close()


def test_module2_plain_english_emotions_reset_and_floor_filter(env):
    client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)

    # All 10 default emotion prompts strictly free of #HEX, 2H/6B/HB/4B, border words
    assert len(DEFAULT_CALKITH_EMOTIONS) == 10
    for card in DEFAULT_CALKITH_EMOTIONS:
        p = card["generation_prompt"]
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", p), f"Hex found in {card['emotion_key']}"
        assert not re.search(r"\b(2H|6B|HB|4B)\b", p), f"Pencil grade found in {card['emotion_key']}"
        assert "card surface" not in p.lower()

    # Upload an image on 'angry', customize prompt, then reset -> image MUST stay intact!
    up = client.post(
        f"/api/brain/channels/{cid}/emotions/angry/upload",
        files={"file": ("angry.png", b"\x89PNG\r\n\x1a\n" + b"A" * 160, "image/png")},
    )
    assert up.status_code == 200
    orig_asset_id = next(e for e in up.json()["emotions"] if e["emotion_key"] == "angry")["reference_image_asset_id"]
    assert orig_asset_id is not None

    rst = client.post(f"/api/brain/channels/{cid}/emotions/angry/reset-prompt")
    assert rst.status_code == 200
    assert rst.json()["emotion"]["reference_image_asset_id"] == orig_asset_id

    # Floor / active exercise MUST strip standing body_cues
    s = SessionLocal()
    try:
        brain = get_or_seed_channel_brain(s, cid)
        standing_cue = format_emotion_flow_cues(brain, "little_happy", "moderate", layout_ref="front_standing")
        floor_cue = format_emotion_flow_cues(brain, "little_happy", "moderate", layout_ref="floor_prone_supine", exercise_name="Floor Glute Bridge")
        assert "FACE ONLY" in floor_cue
        assert "approving nod" not in floor_cue.lower()
        assert "approving nod" in standing_cue.lower()
    finally:
        s.close()


def test_module3_sanitizer_biomechanics_hud_and_thumbnail_margin(env):
    _client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)

    raw = "Draw on #F4F3EE with 2H pencil framing lines and 6B shading inside a crisp white card #191B18."
    clean = sanitize_ai_visual_prompt(raw)
    assert "#F4F3EE" not in clean and "#191B18" not in clean
    assert not re.search(r"\b(2H|6B|HB|4B)\b", clean)
    assert "card surface" not in clean.lower()
    assert "pencil framing lines" not in clean.lower()
    assert "crisp white card" not in clean.lower()
    assert "no margin labels" in clean.lower()

    # HUD title <= 24 chars cleanly trimmed at word boundary with zero ellipsis
    short_t = format_hud_short_title("Floor Glute Bridge Form Reset Routine", max_chars=24)
    assert len(short_t) <= 24
    assert "..." not in short_t and "…" not in short_t

    badge = format_hud_level_tempo_badge("L1 · 2s HOLD (FREEZE INTERNAL 0.4s)")
    assert "FREEZE" not in badge and "INTERNAL" not in badge
    assert badge.startswith("L1")

    thumb_p = build_monochrome_thumbnail_prompt(title="Glute Bridge Fix", active_muscles=["glutes"])
    assert "15%" in thumb_p
    assert "#" not in thumb_p

    # Validate invalid music_cue fails, and biomechanics blocks compile into Flow prompt
    s = SessionLocal()
    try:
        bad = validate_packet_payload(
            {
                "scenes": [
                    {
                        "scene_number": 1,
                        "source_type": "google_flow",
                        "emotion_state": "frustration",
                        "props_in_scene": [],
                        "music_cue": "INVALID_CUE",
                        "target_duration_sec": 5,
                        "narration_line": "Short line here.",
                    }
                ]
            },
            db=s,
            channel_id=cid,
        )
        assert any("invalid `music_cue`" in e for e in bad["errors"])

        sc = Scene(project_id=1, scene_number=1, duration_sec=5, flow_prompt="Sketch figure on #F4F3EE with 2H lines.")
        fp = _build_full_flow_prompt(
            sc,
            packet_scene={
                "exercise_name": "Floor Glute Bridge",
                "head_and_neck_placement": "Back of head glued flat to mat",
                "forbidden_movements": "NO sit-up crunch, NO propping on hands",
                "sketch_art_cue": "Dashed straight line from shoulder to knee",
            },
        )
        assert "Exercise:" not in fp
        assert "Forbidden Movements:" not in fp
        assert "Locked static camera" in fp
        assert "Silent animation, closed mouth, zero speech, no music." in fp
        assert "#F4F3EE" not in fp
        assert not re.search(r"\b2H\b", fp)
    finally:
        s.close()
