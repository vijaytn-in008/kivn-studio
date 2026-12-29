"""Phase 4 (Prompt v2) tests: Strong Male Kokoro Audio-First Engine (caching, number expansion,
speed auto-fit <=1.08x, timing.json, silent Flow prompts), Google Flow Music Capture & Library Pick,
Monochrome .ass Captions, Pillow HUD Overlay, Per-Clip Ratio Fit Modes, Sidechain Ducking & Auto-Chain.
"""
from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.adapters.tts.kokoro_backend import VOICE_CATALOG  # noqa: E402
from app.adapters.video_editor.ass_captions import generate_monochrome_ass_captions, render_hud_overlay_png  # noqa: E402
from app.audio_first_service import preprocess_tts_text, run_audio_first_for_project  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import Base, _ensure_phase2_columns, get_db  # noqa: E402
from app.inbox_service import ingest_file_to_project_inbox  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Channel, MusicLibraryTrack, ProductionPacket, Project, Scene  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402


def _make_sine_wav(path: Path, dur_sec: float, freq: int = 440) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={dur_sec:.2f}", "-ar", "24000", "-ac", "1", str(path)],
        capture_output=True,
        check=True,
    )


@pytest.fixture()
def phase4_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "storage"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "creatoros_data_dir", str(data_dir))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "test_phase4.sqlite"))

    engine = create_engine(f"sqlite:///{tmp_path / 'test_phase4.sqlite'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    _ensure_phase2_columns(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    db = Session()
    seed_sample_data(db)

    calkith = Channel(name="Calkith Training", slug="calkith-training", niche="Beginner no-equipment calisthenics")
    db.add(calkith)
    db.commit()
    db.refresh(calkith)

    proj = Project(channel_id=calkith.id, title="Wall Push-Up Check", format="short", target_duration_sec=20, stage="FLOW_QUEUED")
    db.add(proj)
    db.commit()
    db.refresh(proj)

    scenes_data = [
        (1, 5.0, "Keep **45°** elbows on Calkith reps w/ 2-1-1 tempo.", "google_flow"),
        (2, 5.0, "Hold at bottom for 2 secs.", "local_meme_or_stock"),
        (3, 5.0, "Press smoothly through palms.", "google_flow"),
        (4, 5.0, "Keep ribs stacked cleanly.", "google_flow"),
    ]
    for n, dur, nar, _st in scenes_data:
        db.add(
            Scene(
                project_id=proj.id,
                scene_number=n,
                duration_sec=dur,
                narration_segment=nar,
                subject="@Calkith_Sketch figure",
                flow_prompt=f"@Calkith_Sketch vertical monochrome sketch scene {n}",
                camera_angle="strict_side_profile",
            )
        )
    db.add(
        ProductionPacket(
            project_id=proj.id,
            status="GATE1_APPROVED",
            gate1_approved=True,
            gate1_safety_checked=True,
            scenes_json=[
                {
                    "scene_number": n,
                    "source_type": st,
                    "target_duration_sec": dur,
                    "narration_line": nar,
                    "tempo_cue": "2-1-1 TEMPO",
                    "camera_angle": "strict_side_profile",
                    "active_muscles_11_group": ["chest_pectorals"],
                    "start_position": "High plank",
                    "end_position": "Bottom hold",
                }
                for n, dur, nar, st in scenes_data
            ],
        )
    )
    db.commit()

    def _override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield db, calkith, proj, tmp_path
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_kokoro_audio_first_preprocessing_caching_speed_fit_and_silent_flow(phase4_env):
    db, _calkith, proj, _tmp = phase4_env
    client = TestClient(app)

    # 1. Verify strong male voices include am_fenrir & am_onyx
    voice_ids = {v["id"] for v in VOICE_CATALOG}
    assert {"am_onyx", "am_michael", "am_fenrir", "am_adam"}.issubset(voice_ids)

    # 2. Text preprocessor expands numbers/abbreviations, strips formatting, applies pronunciations
    cleaned = preprocess_tts_text(
        "Use **45°** elbows for 12 reps vs 90° flare in 5 secs on Calkith.",
        {"Calkith": "Cal-kith"},
    )
    assert "**" not in cleaned
    assert "forty five degrees" in cleaned
    assert "twelve repetitions" in cleaned
    assert "versus" in cleaned
    assert "five seconds" in cleaned
    assert "Cal-kith" in cleaned

    # 3. Synthesize sequentially per scene with deterministic stub (simulating overshoot on Scene 1 <=12%, and >12% on long test)
    synth_calls: list[tuple[str, float, str]] = []

    def fake_synth(*, text: str, output_wav: Path, voice: str, speed: float, pronunciations=None, **_kw):
        synth_calls.append((voice, round(speed, 2), text))
        # Scene 1 at base speed 0.98 overshoots 5.0s slightly (5.4s <= 12%), fits cleanly at adjusted speed (>=1.05x)!
        if "forty five degrees" in text and speed < 1.02:
            dur = 5.4
        elif "WAY TOO LONG" in text:
            dur = 8.5  # >12% overshoot -> flags OVER_NEEDS_TRIM
        else:
            dur = 3.2
        _make_sine_wav(output_wav, dur)
        return {"ok": True, "voice": voice, "duration_sec": dur, "output_path": str(output_wav)}

    res1 = run_audio_first_for_project(db, proj.id, synth_fn=fake_synth)
    assert res1["voice_id"] == "am_onyx"
    assert res1["all_fit"] is True
    assert res1["scenes"][0]["fit_status"] == "FITS_ADJUSTED"
    assert 1.0 < res1["scenes"][0]["speed_used"] <= 1.08
    assert Path(settings.data_dir / "projects" / str(proj.id) / "audio" / "timing.json").exists()
    assert Path(settings.data_dir / res1["voiceover_master_path"]).exists()

    # Run 2 after editing ONLY Scene 2 -> Scene 1/3/4 MUST hit WAV cache!
    calls_before = len(synth_calls)
    pkt = db.query(ProductionPacket).filter_by(project_id=proj.id).first()
    updated_sc = list(pkt.scenes_json)
    updated_sc[1] = {**updated_sc[1], "narration_line": "Pause at chest height smoothly."}
    pkt.scenes_json = updated_sc
    db.commit()

    res2 = run_audio_first_for_project(db, proj.id, synth_fn=fake_synth)
    assert res2["cache_hits"] >= 3
    assert len(synth_calls) - calls_before == 1  # only edited Scene 2 re-rendered!

    # Flow queue strips ALL speech cues when timing.json exists
    fq = client.get(f"/api/flow/projects/{proj.id}/queue").json()
    p_s1 = fq["scenes"][0]["full_prompt"]
    assert "completely silent animation, no speech, no lip movement" in p_s1
    assert "Spoken dialogue:" not in p_s1

    # >12% overshoot pauses cleanly and flags exact scene
    updated_sc[2] = {**updated_sc[2], "narration_line": "WAY TOO LONG script line that keeps speaking past clip duration"}
    pkt.scenes_json = updated_sc
    db.commit()
    res3 = run_audio_first_for_project(db, proj.id, synth_fn=fake_synth)
    assert res3["all_fit"] is False
    assert res3["over_scenes"][0]["scene_number"] == 3


def test_flow_music_capture_and_music_library_selection(phase4_env):
    db, calkith, proj, tmp_path = phase4_env
    client = TestClient(app)

    # Write a minimal timing.json so music-prompt picks up exact length
    run_audio_first_for_project(
        db,
        proj.id,
        synth_fn=lambda *, text, output_wav, voice, speed, **kw: (
            _make_sine_wav(output_wav, 3.0),
            {"ok": True, "voice": voice, "duration_sec": 3.0},
        )[1],
    )

    mp = client.post(f"/api/editing/projects/{proj.id}/music-prompt")
    assert mp.status_code == 200
    assert "NO vocals" in mp.json()["prompt"]

    # Capture downloaded Flow Music .wav via Phase 1 Inbox ingestion
    dl_music = tmp_path / "flow_instrumental.wav"
    _make_sine_wav(dl_music, 4.0, freq=220)
    ing = ingest_file_to_project_inbox(db, dl_music, project_id=proj.id, source="playwright_download", move_source=False)
    assert ing["imported"] is True and ing["media_kind"] == "audio"
    track_id = ing["details"]["music_track_id"]

    track = db.query(MusicLibraryTrack).filter_by(id=track_id, channel_id=calkith.id).first()
    assert track is not None and track.duration_sec >= 3.5

    # 1-click re-select from Music Library onto a project
    sel = client.post(f"/api/editing/projects/{proj.id}/select-music-track/{track_id}")
    assert sel.status_code == 200 and sel.json()["track_id"] == track_id


def test_monochrome_ass_captions_hud_fit_modes_ducking_and_auto_chain(phase4_env):
    db, _calkith, proj, tmp_path = phase4_env
    client = TestClient(app)

    # 1. Build timing.json + attach background music
    timing = run_audio_first_for_project(
        db,
        proj.id,
        synth_fn=lambda *, text, output_wav, voice, speed, **kw: (
            _make_sine_wav(output_wav, 2.2),
            {"ok": True, "voice": voice, "duration_sec": 2.2},
        )[1],
    )
    mus_wav = tmp_path / "music_bed.wav"
    _make_sine_wav(mus_wav, 4.0, freq=180)
    ingest_file_to_project_inbox(db, mus_wav, project_id=proj.id, source="downloads_watcher", move_source=False)

    # 2. Verify sharp monochrome .ass captions & HUD PNG generation
    ass_path = tmp_path / "test.ass"
    generate_monochrome_ass_captions(timing, ass_path, width=1080, height=1920)
    ass_txt = ass_path.read_text(encoding="utf-8")
    assert "PlayResX: 1080" in ass_txt and "PlayResY: 1920" in ass_txt
    assert "&H00181B19" in ass_txt and "&H00EEF3F4" in ass_txt
    assert ",380," in ass_txt  # MarginV=380 Shorts safe zone

    hud_png = tmp_path / "hud.png"
    render_hud_overlay_png(hud_png, exercise_title="Wall Push-Up", badge_text="L1 · 2-1-1 TEMPO")
    assert hud_png.exists() and Image.open(hud_png).mode == "RGBA"

    # 3. Create 16:9 stock clip (Scene 2) & 9:16 Flow clips (Scenes 1, 3, 4); auto-chain triggers on final scene!
    wide_clip = tmp_path / "stock_meme_16x9.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0xCC4444:s=640x360:d=2.4",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(wide_clip),
        ],
        capture_output=True,
        check=True,
    )
    def _make_tall_clip(name: str, hex_c: str) -> Path:
        p = tmp_path / name
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={hex_c}:s=360x640:d=2.4",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(p),
            ],
            capture_output=True,
            check=True,
        )
        return p

    tall_1 = _make_tall_clip("flow_s1.mp4", "0xF4F3EE")
    tall_3 = _make_tall_clip("flow_s3.mp4", "0xE8E7E2")
    tall_4 = _make_tall_clip("flow_s4.mp4", "0xDCDAD4")

    scenes = db.query(Scene).filter_by(project_id=proj.id).order_by(Scene.scene_number.asc()).all()
    ingest_file_to_project_inbox(db, tall_1, project_id=proj.id, scene_id=scenes[0].id, source="playwright_download", move_source=False)
    ingest_file_to_project_inbox(db, wide_clip, project_id=proj.id, scene_id=scenes[1].id, source="downloads_watcher", move_source=False)
    ingest_file_to_project_inbox(db, tall_3, project_id=proj.id, scene_id=scenes[2].id, source="playwright_download", move_source=False)
    # Final 4th clip automatically triggers auto-assemble + QA + Gate 2 transition!
    ingest_file_to_project_inbox(db, tall_4, project_id=proj.id, scene_id=scenes[3].id, source="playwright_download", move_source=False)

    db.refresh(proj)
    assert proj.stage == "HUMAN_REVIEW"

    # Also test explicit auto-assemble endpoint directly & verify QA PASS on .ass subtitles & vertical 9:16
    aa = client.post(
        f"/api/editing/projects/{proj.id}/auto-assemble",
        json={"preset_name": "youtube_shorts_720x1280_fast", "include_hud": True, "greyscale_meme_stock": True, "free_browser_ram": False},
    )
    assert aa.status_code == 200, aa.text
    aj = aa.json()
    assert aj["width"] == 720 and aj["height"] == 1280
    assert aj["subtitle_ass"].endswith(".ass")
    sub_chk = next(c for c in aj["qa_report"]["checks"] if c["check"] == "subtitles")
    assert sub_chk["status"] == "PASS"
