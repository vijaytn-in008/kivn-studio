"""Tests for Safe Gate 1 Reversal/Reset & Upgraded Main Director Claude Prompt System."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.brain_service import assemble_stage_prompt
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Asset, Channel, ChannelBrain, ProductionPacket, Project, Scene, ScriptVersion
from app.packet_service import build_packet_generation_prompt, validate_packet_payload


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_director.sqlite"))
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
        yield client, TestSession, tmp_path / "storage"
    app.dependency_overrides.pop(app_db.get_db, None)
    eng.dispose()


def _seed_approved_project(SessionLocal, storage_dir: Path) -> tuple[int, int, Path]:
    db = SessionLocal()
    try:
        ch = Channel(name="Calkith Training", slug="calkith-training", niche="No-equipment calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        db.add(ChannelBrain(channel_id=ch.id))

        # Reusable Channel Brain asset file that MUST NEVER be deleted by Gate 1 reset
        reuse_dir = storage_dir / "channels" / str(ch.id) / "visual_kit"
        reuse_dir.mkdir(parents=True, exist_ok=True)
        reuse_file = reuse_dir / "front_standing.png"
        reuse_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"R" * 64)
        db.add(
            Asset(
                asset_uid="ASSET-VKIT-KEEPME",
                channel_id=ch.id,
                asset_type="character_reference",
                name="front_standing Reference",
                file_path=str(reuse_file.relative_to(storage_dir)),
                reusable=True,
                approval_status="APPROVED",
            )
        )

        proj = Project(
            channel_id=ch.id,
            title="Can't Touch Your Toes? Fix Your Hip Hinge",
            format="short",
            target_duration_sec=32,
            stage="FLOW_QUEUED",
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)

        db.add(
            ScriptVersion(
                project_id=proj.id,
                version=1,
                status="APPROVED",
                safety_checked=True,
                objective="Teach hip hinge",
                hook="Stop rounding your lower back.",
                narration="Push your hips back softly.",
                cta="Try one rep.",
            )
        )
        db.add(Scene(project_id=proj.id, scene_number=1, subject="Rounded back", duration_sec=6.0))
        db.add(Scene(project_id=proj.id, scene_number=2, subject="Hip hinge fix", duration_sec=6.0))

        pkt = ProductionPacket(
            project_id=proj.id,
            status="GATE1_APPROVED",
            concept={
                "title": proj.title,
                "hook": "Stop rounding your lower back.",
                "validated_research": {"hook_spoken": "Stop rounding your back", "seo_keywords": ["hip hinge"]},
            },
            full_script={"opening_hook": "Stop rounding your lower back.", "full_narration": "Push hips back."},
            scenes_json=[
                {"scene_number": 1, "scene_environment": "Bare warm paper floor line", "narration_line": "Stop rounding."},
                {"scene_number": 2, "scene_environment": "Minimal vertical wall line", "narration_line": "Hinge at hips."},
            ],
            music_direction_json={
                "strategy": "generate_custom",
                "recommended_library_preset": "hook_to_payoff_arc",
                "custom_flow_music_prompt": "Zero-vocal 106 BPM subtle beat with payoff swell.",
                "elevation_timestamp_notes": "0-2s hit, 20s swell",
            },
            gate1_approved=True,
            gate1_safety_checked=True,
            gate2_approved=False,
        )
        db.add(pkt)
        db.commit()

        # Project-local timing.json + draft TTS wav that SHOULD be cleared when clear_scenes=True
        audio_dir = storage_dir / "projects" / str(proj.id) / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        (audio_dir / "timing.json").write_text(json.dumps({"total_duration_ms": 12000}), encoding="utf-8")
        (audio_dir / "scene_01.wav").write_bytes(b"RIFFfakewav")

        return ch.id, proj.id, reuse_file
    finally:
        db.close()


def test_gate1_reverse_and_reset_archives_and_preserves_assets_and_research(env):
    client, SessionLocal, storage_dir = env
    ch_id, pid, reuse_file = _seed_approved_project(SessionLocal, storage_dir)

    resp = client.post(
        f"/api/projects/{pid}/gate1/reverse-and-reset",
        json={"reason": "Restarting with Main Director prompt", "clear_scenes": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reversed"] is True
    assert body["previous_stage"] == "FLOW_QUEUED"
    assert body["new_stage"] == "SCRIPT_DRAFT"
    assert body["archive_version"] == 1
    assert body["cleared_scenes_count"] == 2
    assert body["cleared_timing_file"] is True
    assert body["cleared_tts_cache_files"] == 1
    assert body["preserved_validated_research"] is True

    # Reusable Channel Brain asset MUST remain untouched on disk
    assert reuse_file.exists()

    # Verify DB state & archived snapshot
    db = SessionLocal()
    try:
        proj = db.query(Project).filter_by(id=pid).first()
        assert proj is not None
        assert proj.title == "Can't Touch Your Toes? Fix Your Hip Hinge"
        assert proj.channel_id == ch_id
        assert proj.stage == "SCRIPT_DRAFT"
        assert db.query(Scene).filter_by(project_id=pid).count() == 0

        pkt = db.query(ProductionPacket).filter_by(project_id=pid).first()
        assert pkt is not None
        assert pkt.gate1_approved is False
        assert pkt.gate1_safety_checked is False
        assert pkt.status == "DRAFT"
        assert pkt.concept.get("validated_research", {}).get("seo_keywords") == ["hip hinge"]
        assert len(pkt.packet_history_json) == 1
        assert pkt.packet_history_json[0]["status"] == "SUPERSEDED"
        assert pkt.packet_history_json[0]["script_snapshot"]["version"] == 1
        assert len(pkt.packet_history_json[0]["scenes_json"]) == 2

        sv = db.query(ScriptVersion).filter_by(project_id=pid, version=1).first()
        assert sv is not None and sv.status == "SUPERSEDED" and sv.safety_checked is False

        assert not (storage_dir / "projects" / str(pid) / "audio" / "timing.json").exists()
        assert not (storage_dir / "projects" / str(pid) / "audio" / "scene_01.wav").exists()
    finally:
        db.close()

    # Saving a brand-new packet directly on the same project works cleanly (no duplicate-project conflict!)
    save_res = client.put(
        f"/api/packets/projects/{pid}",
        json={
            "concept": {"title": "Can't Touch Your Toes? Fix Your Hip Hinge", "hook": "Hinge don't round."},
            "full_script": {"opening_hook": "Hinge don't round.", "full_narration": "Keep knees soft."},
            "music_direction": {
                "strategy": "generate_custom",
                "recommended_library_preset": "subtle_focus_bed",
                "custom_flow_music_prompt": "Zero-vocal 100 BPM calm coaching pulse with ending swell.",
                "elevation_timestamp_notes": "22s rise",
            },
            "scenes": [
                {
                    "scene_number": i,
                    "source_type": "google_flow",
                    "character_layout_ref": "side_profile",
                    "camera_angle": "strict_side_profile",
                    "camera_start_angle": "side_profile_right",
                    "camera_movement": "slow_push_in",
                    "camera_end_angle": "side_profile_right",
                    "scene_environment": "Minimal vertical wall line on warm paper floor",
                    "emotion_state": "little_happy",
                    "emotion_intensity": "moderate",
                    "props_in_scene": [],
                    "active_muscles_11_group": ["hamstrings"],
                    "start_position": "Stand tall",
                    "end_position": "Hinge forward",
                    "tempo_cue": "2-1-1 TEMPO",
                    "target_duration_sec": 6.0,
                    "narration_line": "Push hips gently back keeping spine neutral.",
                }
                for i in range(1, 5)
            ],
        },
    )
    assert save_res.status_code == 200, save_res.text
    sj = save_res.json()
    assert sj["packet_history_count"] == 1
    assert sj["music_direction"]["strategy"] == "generate_custom"
    assert sj["scenes"][0]["scene_environment"] == "Minimal vertical wall line on warm paper floor"


def test_main_director_prompt_includes_env_music_biomech_and_sanitization(env):
    _client, SessionLocal, storage_dir = env
    ch_id, pid, _reuse = _seed_approved_project(SessionLocal, storage_dir)

    db = SessionLocal()
    try:
        built = build_packet_generation_prompt(db, pid)
        prompt = built["prompt"]
        assert "MAIN DIRECTOR" in prompt
        assert "scene_environment" in prompt
        assert "music_direction" in prompt
        assert "custom_flow_music_prompt" in prompt
        assert "reuse_library" in prompt
        assert "generate_custom" in prompt
        assert "elevation_timestamp_notes" in prompt
        assert "glued_contact_points" in prompt
        assert "forbidden_movements" in prompt
        assert "sketch_art_cue" in prompt
        assert "Pre-Validated Research Plan" in prompt
        # Sanitized Character Identity Lock line must have zero #HEX codes
        lock_line = next(ln for ln in prompt.splitlines() if "Character Identity Lock" in ln)
        assert "#" not in lock_line

        stage_built = assemble_stage_prompt(db, channel_id=ch_id, stage="script", project_id=pid)
        assert "scene_environment" in stage_built["prompt"]
        assert "music_direction" in stage_built["prompt"]

        # validate_packet_payload keeps scene_environment & defaults music_direction cleanly
        val = validate_packet_payload(
            {
                "concept": {"title": "Wall Test"},
                "scenes": [
                    {
                        "scene_number": 1,
                        "scene_environment": "Bare warm paper floor line",
                        "camera_angle": "strict_side_profile",
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "Stand",
                        "end_position": "Brace",
                        "tempo_cue": "2-1-1 TEMPO",
                        "emotion_state": "little_happy",
                        "props_in_scene": [],
                        "target_duration_sec": 5,
                        "narration_line": "Brace softly for five.",
                    }
                ],
            },
            db=db,
            channel_id=ch_id,
        )
        assert val["scenes"][0]["scene_environment"] == "Bare warm paper floor line"
        assert val["music_direction"]["strategy"] == "reuse_library"
        assert val["music_direction"]["custom_flow_music_prompt"]
    finally:
        db.close()


def test_omni_1_2_credit_billing_and_reusable_music_presets(env):
    from app.brain_service import DEFAULT_CALKITH_MUSIC_PRESETS, estimate_flow_scene_credits

    # Exact Omni 1.2 720p per-second pricing (3 cr/sec up to 10s, 6 cr/sec past 10s)
    omni = {"flow_model": "omni_1_2_720p"}
    assert estimate_flow_scene_credits(4, omni) == 12
    assert estimate_flow_scene_credits(5, omni) == 15
    assert estimate_flow_scene_credits(6, omni) == 18
    assert estimate_flow_scene_credits(8, omni) == 24
    assert estimate_flow_scene_credits(12, omni) == 42  # 10*3 + 2*6

    # Draft 360p (1 cr/sec up to 10s)
    assert estimate_flow_scene_credits(8, {"flow_model": "omni_1_2_360p"}) == 8

    # Flat Veo 3.1 Lite (10 cr/clip)
    assert estimate_flow_scene_credits(8, {"flow_model": "veo_3_1_lite", "credits_per_flow_clip": 10}) == 10

    # All 5 researched reusable Calkith Music Library presets exist
    keys = {p["preset_key"] for p in DEFAULT_CALKITH_MUSIC_PRESETS}
    for req_key in (
        "calkith_hook_fix_bed",
        "calkith_mobility_flow",
        "calkith_motivation_drive",
        "calkith_hook_impact_stinger",
        "calkith_breakthrough_swell",
    ):
        assert req_key in keys

    # Verify validate_packet_payload + Main Director prompt switch to Omni 1.2 billing cleanly
    _client, SessionLocal, storage_dir = env
    ch_id, pid, _reuse = _seed_approved_project(SessionLocal, storage_dir)
    db = SessionLocal()
    try:
        brain = db.query(ChannelBrain).filter_by(channel_id=ch_id).first()
        brain.production_budget = {
            "min_scenes": 4,
            "max_scenes": 6,
            "flow_model": "omni_1_2_720p",
            "max_flow_credits": 48,
        }
        db.commit()

        built = build_packet_generation_prompt(db, pid)
        assert "Omni Flash 1.2" in built["prompt"]
        assert "HIGH-QUALITY HYBRID RULE" in built["prompt"]
        assert "calkith_hook_fix_bed" in built["prompt"]

        val = validate_packet_payload(
            {
                "concept": {"title": "Omni Hybrid Test"},
                "scenes": [
                    {
                        "scene_number": 1,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "Stand",
                        "end_position": "Brace",
                        "tempo_cue": "2-1-1 TEMPO",
                        "emotion_state": "frustration",
                        "props_in_scene": [],
                        "target_duration_sec": 4,
                        "narration_line": "Short hook line.",
                    },
                    {
                        "scene_number": 2,
                        "source_type": "still_diagram_card",
                        "camera_angle": "strict_side_profile",
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "Stand",
                        "end_position": "Brace",
                        "tempo_cue": "HOLD",
                        "emotion_state": "surprised",
                        "props_in_scene": [],
                        "target_duration_sec": 5,
                        "narration_line": "Compare wrong versus right.",
                    },
                    {
                        "scene_number": 3,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "Lower",
                        "end_position": "Lift",
                        "tempo_cue": "2-1-1 TEMPO",
                        "emotion_state": "relaxed_relief",
                        "props_in_scene": [],
                        "target_duration_sec": 6,
                        "narration_line": "Slow controlled movement rep.",
                    },
                    {
                        "scene_number": 4,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "Hold",
                        "end_position": "Reset",
                        "tempo_cue": "1-1-1 TEMPO",
                        "emotion_state": "little_happy",
                        "props_in_scene": [],
                        "target_duration_sec": 5,
                        "narration_line": "Clean final rep payoff.",
                    },
                ],
            },
            db=db,
            channel_id=ch_id,
        )
        # 4s*3 (12) + 0 + 6s*3 (18) + 5s*3 (15) = 45 <= 48!
        assert val["credit_summary"]["flow_model"] == "omni_1_2_720p"
        assert val["credit_summary"]["total_flow_credits"] == 45
        assert val["credit_summary"]["over_budget"] is False
    finally:
        db.close()


def test_channel_music_library_upload_stream_and_generate_preset(env, monkeypatch):
    import subprocess
    from app.adapters.base import AdapterResult

    client, SessionLocal, storage_dir = env
    ch_id, _pid, _reuse = _seed_approved_project(SessionLocal, storage_dir)

    # Create a real 1-second silent WAV via ffmpeg so check_audio_track passes genuinely
    wav_path = storage_dir / "test_calkith_bed.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.0", str(wav_path)],
        capture_output=True,
        check=True,
    )

    up = client.post(
        f"/api/brain/channels/{ch_id}/music-tracks/upload",
        data={
            "title": "Calkith Form-Fix Bed (Reusable)",
            "mood": "dry minimal coaching groove",
            "bpm": "104",
            "track_role": "primary_bed",
            "prompt": "Minimalist 104 BPM instrumental bed",
        },
        files={"file": ("calkith_hook_fix_bed.wav", wav_path.read_bytes(), "audio/wav")},
    )
    assert up.status_code == 201, up.text
    uj = up.json()
    assert uj["track_role"] == "primary_bed"
    assert uj["bpm"] == 104
    assert uj["duration_sec"] >= 0.8

    stream = client.get(uj["audio_url"])
    assert stream.status_code == 200
    assert stream.content[:4] == b"RIFF"

    monkeypatch.setattr(
        "app.adapters.flow_music.adapter.open_flow_music_in_browser",
        lambda prompt_text, account_key=None: AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message="Opened Google Flow Music with prompt pasted.",
            data={"prompt": prompt_text},
        ),
    )
    gen = client.post(
        f"/api/brain/channels/{ch_id}/music-presets/generate",
        json={"prompt_text": "Minimalist 104 BPM instrumental bed", "title": "Calkith Form-Fix Bed"},
    )
    assert gen.status_code == 200
    assert gen.json()["pause_reason"] == "READY_TO_GENERATE"

    dele = client.delete(f"/api/brain/music-tracks/{uj['id']}")
    assert dele.status_code == 200
    assert not (storage_dir / uj["file_path"]).exists()
