"""Regression tests for clean, compact, no-speech-locked Google Flow prompts,
pink-elephant sanitization, optional flow_scene_music mode, and auto_assemble safeguard."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.api.editing_routes import auto_assemble_from_timing
from app.api.flow_routes import _build_full_flow_prompt, get_flow_audio_mode
from app.brain_service import sanitize_ai_visual_prompt
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import (
    Channel,
    ChannelBrain,
    EditingProject,
    GeneratedClip,
    MusicLibraryTrack,
    ProductionPacket,
    Project,
    Scene,
)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_flow_stab.sqlite"))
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


def test_sanitizer_strips_pink_elephant_phrases_and_glued_text():
    dirty = (
        "Sketch athlete performing squat. No extra limbs, no whip pans, zero shaky handheld motion, "
        "no neon glow, avoid red/green highlights, no creepy deformed face, text no text, 2H pencil lines."
    )
    clean = sanitize_ai_visual_prompt(dirty, append_negatives=False)
    low = clean.lower()
    for banned in ("extra limbs", "whip pans", "shaky handheld", "neon", "red/green", "creepy", "deformed", "text no text", "2h"):
        assert banned not in low, f"Found banned token '{banned}' in: {clean}"
    assert "fine light" in low
    assert ".." not in clean


def test_flow_prompt_permanent_no_speech_lock_compact_and_static_camera():
    sc = Scene(
        project_id=1,
        scene_number=1,
        duration_sec=5.0,
        camera_angle="strict_side_profile",
        narration_segment="Push your hips back softly and keep knees quiet.",
        flow_prompt=(
            "Modest athletic charcoal sketch figure performing a standing hip hinge on warm off-white sketchbook paper floor line. "
            "No extra limbs, no whip pans, no neon, no red/green."
        ),
        negative_prompt="spoken dialogue, neon, extra limbs",
    )
    pkt_scene = {
        "camera_start_angle": "side_profile_right",
        "camera_movement": "locked_static",
        "camera_end_angle": "side_profile_right",
        "glued_contact_points": "Both bare feet planted flat on floor line",
        "forbidden_movements": "NO standing up, NO collapsing back, NO extra limbs",
        "scene_environment": "Bare warm off-white sketchbook paper floor line",
        "music_cue": "SUDDEN_HIT",
    }

    # Even with timing_data=None (missing or cleared after Gate 1 reset!), NO speech leak!
    out = _build_full_flow_prompt(
        sc,
        video_format="short",
        timing_data=None,
        emotion_cues="Calm focused brow and eyes",
        packet_scene=pkt_scene,
        use_external_tts=True,
        flow_audio_mode="silent_flow",
    )
    low = out.lower()
    assert "voice & vocals:" not in low
    assert "spoken dialogue:" not in low
    assert "forbidden movements:" not in low
    assert "avoid:" not in low
    assert "gimbal" not in low
    assert "locked static camera at side profile right, completely still frame." in low
    assert "silent animation, closed mouth, zero speech, no music." in low
    assert len(out.split()) < 180
    for banned in ("whip pans", "shaky handheld", "extra limbs", "neon", "red/green", "text no text"):
        assert banned not in low, f"Found '{banned}' in: {out}"


def test_flow_scene_music_mode_and_queue_api(env):
    client, SessionLocal, _storage = env
    db = SessionLocal()
    try:
        ch = Channel(name="Calkith Training", slug="calkith-music-mode", niche="calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        db.add(ChannelBrain(channel_id=ch.id, voice_kit={"voice_id": "am_onyx"}))
        proj = Project(channel_id=ch.id, title="Ankle Squat Mobility", format="short", stage="FLOW_QUEUED")
        db.add(proj)
        db.commit()
        db.refresh(proj)
        db.add(
            Scene(
                project_id=proj.id,
                scene_number=1,
                duration_sec=6.0,
                camera_angle="strict_side_profile",
                narration_segment="Keep your heels glued down.",
                flow_prompt="Athletic charcoal sketch figure dropping slowly into a deep squat.",
            )
        )
        db.add(
            ProductionPacket(
                project_id=proj.id,
                scenes_json=[
                    {
                        "scene_number": 1,
                        "camera_start_angle": "front_right_45",
                        "camera_movement": "smooth_orbit_right_45",
                        "camera_end_angle": "side_profile_right",
                        "music_cue": "SUDDEN_HIT",
                    }
                ],
            )
        )
        db.commit()
        pid = proj.id
    finally:
        db.close()

    # Default is silent_flow
    q1 = client.get(f"/api/flow/projects/{pid}/queue").json()
    assert q1["flow_audio_mode"] == "silent_flow"
    assert "silent animation" in q1["scenes"][0]["full_prompt"].lower()
    assert "spoken dialogue:" not in q1["scenes"][0]["full_prompt"].lower()

    # Switch to flow_scene_music
    put = client.put(f"/api/flow/projects/{pid}/flow-audio-mode", json={"flow_audio_mode": "flow_scene_music"})
    assert put.status_code == 200
    assert put.json()["flow_audio_mode"] == "flow_scene_music"

    q2 = client.get(f"/api/flow/projects/{pid}/queue").json()
    assert q2["flow_audio_mode"] == "flow_scene_music"
    p_txt = q2["scenes"][0]["full_prompt"]
    p_low = p_txt.lower()
    assert "closed mouth, zero speech, no vocals." in p_low
    assert "instrumental only for 6s:" in p_low
    assert "sharp percussive opening beat hit" in p_low
    assert "smooth steady camera orbit right 45 from front right 45 to side profile right" in p_low
    assert "gimbal" not in p_low
    assert len(p_txt.split()) < 180


def test_auto_assemble_flow_scene_music_keeps_clip_audio_and_skips_library_music(env, monkeypatch):
    _client, SessionLocal, storage_dir = env
    db = SessionLocal()
    try:
        ch = Channel(name="Calkith Training", slug="calkith-safeguard", niche="calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        db.add(ChannelBrain(channel_id=ch.id, voice_kit={"voice_id": "am_onyx"}))

        # Seed music files & track that MUST be skipped when flow_audio_mode == "flow_scene_music"
        mus_dir = storage_dir / "channels" / str(ch.id) / "music"
        mus_dir.mkdir(parents=True, exist_ok=True)
        mus_file = mus_dir / "bed.wav"
        stinger_file = mus_dir / "stinger.wav"
        for fp in (mus_file, stinger_file):
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.0", str(fp)],
                capture_output=True,
                check=True,
            )
        db.add(
            MusicLibraryTrack(
                channel_id=ch.id,
                title="Stinger",
                track_role="elevation_stinger",
                file_path=str(stinger_file.relative_to(storage_dir)),
                approved=True,
            )
        )

        proj = Project(channel_id=ch.id, title="Flow Music Safeguard", format="short", stage="CLIPS_GENERATED")
        db.add(proj)
        db.commit()
        db.refresh(proj)

        sc = Scene(project_id=proj.id, scene_number=1, subject="Squat", duration_sec=2.0)
        db.add(sc)
        db.flush()

        clip_dir = storage_dir / "projects" / str(proj.id) / "clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        clip_file = clip_dir / "s1.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=white:s=360x640:d=1",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(clip_file),
            ],
            capture_output=True,
            check=True,
        )
        db.add(
            GeneratedClip(
                project_id=proj.id,
                scene_id=sc.id,
                file_path=str(clip_file.relative_to(storage_dir)),
                verified=True,
                qa_status="PASS",
                duration_sec=1.0,
                width=360,
                height=640,
            )
        )
        db.add(EditingProject(project_id=proj.id, timeline={"music_path": str(mus_file.relative_to(storage_dir))}))
        db.commit()

        from app.api.flow_routes import set_flow_audio_mode
        set_flow_audio_mode(db, proj.id, "flow_scene_music")
        db.commit()
        assert get_flow_audio_mode(db, proj.id) == "flow_scene_music"

        # Seed fake timing.json so auto_assemble skips Kokoro invocation
        audio_dir = storage_dir / "projects" / str(proj.id) / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        vo_file = audio_dir / "vo.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.0", str(vo_file)],
            capture_output=True,
            check=True,
        )
        import json as _json
        (audio_dir / "timing.json").write_text(
            _json.dumps(
                {
                    "voiceover_master_path": str(vo_file.relative_to(storage_dir)),
                    "scenes": [{"scene_number": 1, "start_ms": 0, "end_ms": 1000, "duration_ms": 1000, "gap_after_ms": 0}],
                }
            ),
            encoding="utf-8",
        )

        captured_req = {}

        class FakeEditor:
            def render(self, req):
                captured_req["keep_clip_audio"] = req.keep_clip_audio
                captured_req["music_path"] = req.music_path
                captured_req["elevation_stinger_path"] = req.elevation_stinger_path
                req.output_path.parent.mkdir(parents=True, exist_ok=True)
                req.output_path.write_bytes(clip_file.read_bytes())
                from app.adapters.video_editor.base import RenderResult
                return RenderResult(success=True, output_path=req.output_path)

        monkeypatch.setattr("app.api.editing_routes.FFmpegVideoEditor", FakeEditor)
        monkeypatch.setattr("app.api.editing_routes.run_qa_report", lambda **kwargs: {"passed": True, "checks": []})
        monkeypatch.setattr("app.adapters.video_editor.ass_captions.generate_monochrome_ass_captions", lambda *a, **k: None)

        auto_assemble_from_timing(db, proj.id, include_hud=False, burn_captions=False, free_browser_ram=False)
        assert captured_req["keep_clip_audio"] is True
        assert captured_req["music_path"] is None
        assert captured_req["elevation_stinger_path"] is None
    finally:
        db.close()
