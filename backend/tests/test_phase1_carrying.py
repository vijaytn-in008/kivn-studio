"""Phase 1 (Prompt v2) tests: Inbox capture, Downloads watcher, image/video routing,
partial-download guard, one-click re-tag, active vs wait stage timings, and quick ref paths.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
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

from app.config import settings  # noqa: E402
from app.db import Base, get_db  # noqa: E402
from app.inbox_service import (  # noqa: E402
    detect_media_kind,
    handle_playwright_download,
    ingest_file_to_project_inbox,
    is_partial_download,
    scan_downloads_folder,
    set_active_flow_target,
    set_downloads_watch_config,
)
from app.main import app  # noqa: E402
from app.models import Asset, Channel, GeneratedClip, InboxItem, Project, Scene  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402
from app.timing import get_project_timing_summary, toggle_project_wait  # noqa: E402
from app.workflow import advance_project, record_approval  # noqa: E402


def _make_sample_png(dest: Path) -> None:
    img = Image.new("RGB", (180, 320), color=(24, 30, 42))
    img.save(dest, format="PNG")


def _make_sample_mp4(dest: Path, duration_sec: float = 1.0) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x171A1F:s=360x640:d={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=44100:cl=stereo",
            "-t",
            str(duration_sec),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-f",
            "mp4",
            str(dest),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )


@pytest.fixture()
def phase1_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "storage"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "creatoros_data_dir", str(data_dir))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "test_phase1.sqlite"))

    engine = create_engine(f"sqlite:///{tmp_path / 'test_phase1.sqlite'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    db = Session()
    seed_sample_data(db)
    ch = db.query(Channel).first()
    proj = Project(
        channel_id=ch.id,
        title="Phase 1 Carrying Test",
        format="short",
        target_duration_sec=30,
        stage="FLOW_QUEUED",
        current_script_version=1,
    )
    db.add(proj)
    db.flush()
    s1 = Scene(project_id=proj.id, scene_number=1, duration_sec=4.0, flow_prompt="Scene 1 prompt")
    s2 = Scene(project_id=proj.id, scene_number=2, duration_sec=4.0, flow_prompt="Scene 2 prompt")
    db.add_all([s1, s2])
    db.commit()
    db.refresh(proj)
    db.refresh(s1)
    db.refresh(s2)

    def _override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        yield db, Session, proj, s1, s2, tmp_path
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_partial_download_guard_and_image_video_routing(phase1_env):
    db, _Session, proj, s1, s2, tmp_path = phase1_env
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    set_downloads_watch_config(
        db,
        enabled=True,
        folder_path=str(dl_dir),
        auto_attach_active_scene=True,
        watch_since_ts=time.time() - 60.0,
    )
    set_active_flow_target(db, proj.id, s1.id)

    # 1. Partial extensions MUST be ignored
    part1 = dl_dir / "clip.mp4.crdownload"
    part2 = dl_dir / "still.png.part"
    part3 = dl_dir / "download.tmp"
    part1.write_bytes(b"incomplete")
    part2.write_bytes(b"incomplete")
    part3.write_bytes(b"incomplete")
    assert is_partial_download(part1)
    assert is_partial_download(part2)
    assert is_partial_download(part3)

    # 2. Extensionless Flow image UUID (detected by PNG magic bytes) + extensionless MP4 UUID
    img_uuid = dl_dir / "7890ab84-ef52-4c46-aa34-076420832c3d"
    _make_sample_png(img_uuid)
    vid_uuid = dl_dir / "a7ec4b40-9d8f-4628-923a-4399b8027310"
    _make_sample_mp4(vid_uuid, duration_sec=1.0)

    assert detect_media_kind(img_uuid) == ("image", ".png")
    assert detect_media_kind(vid_uuid) == ("video", ".mp4")

    res = scan_downloads_folder(db, proj.id, scene_id=s1.id, min_stable_sec=0.05)
    assert res["skipped_partial"] == 3
    assert len(res["imported"]) == 2

    # Image must have routed into Asset (scene_reference, APPROVED) and attached to Scene 1 refs — NOT video ffprobe!
    db.refresh(s1)
    assets = db.query(Asset).filter_by(project_id=proj.id, asset_type="scene_reference").all()
    assert len(assets) == 1
    assert assets[0].approval_status == "APPROVED"
    assert assets[0].asset_uid in (s1.reference_asset_ids or [])

    # Video must have verified via ffprobe and attached to Scene 1 as COMPLETED clip
    clips = db.query(GeneratedClip).filter_by(project_id=proj.id, scene_id=s1.id).all()
    assert len(clips) == 1
    assert clips[0].verified is True
    assert s1.status == "COMPLETED"

    # Re-scanning MUST deduplicate (zero double imports)
    res2 = scan_downloads_folder(db, proj.id, scene_id=s1.id, min_stable_sec=0.05)
    assert len(res2["imported"]) == 0


def test_playwright_capture_retag_and_quick_reference_paths(phase1_env, monkeypatch):
    db, Session, proj, s1, s2, tmp_path = phase1_env
    from app import db as app_db

    monkeypatch.setattr(app_db, "SessionLocal", Session)
    set_active_flow_target(db, proj.id, s1.id)

    # Simulate Chromium temp download written without extension
    pw_tmp = tmp_path / "chromium_temp_file"
    _make_sample_png(pw_tmp)
    cap_img = handle_playwright_download(pw_tmp, suggested_name="uuid-no-ext")
    assert cap_img["imported"] is True
    assert cap_img["media_kind"] == "image"
    assert not pw_tmp.exists()  # Safely moved out before Chromium cleanup!

    pw_vid = tmp_path / "chromium_temp_vid"
    _make_sample_mp4(pw_vid, duration_sec=1.0)
    cap_vid = handle_playwright_download(pw_vid, suggested_name="flow-uuid-vid")
    assert cap_vid["imported"] is True
    assert cap_vid["media_kind"] == "video"

    client = TestClient(app)

    # Quick reference access: queue returns asset_id, absolute_path, and folder_path
    q_res = client.get(f"/api/flow/projects/{proj.id}/queue")
    assert q_res.status_code == 200
    s1_refs = q_res.json()["scenes"][0]["references"]
    assert len(s1_refs) == 1
    assert Path(s1_refs[0]["absolute_path"]).exists()
    assert Path(s1_refs[0]["folder_path"]).is_dir()

    # One-click re-tag: move captured video AND still image from Scene 1 -> Scene 2
    img_item_id = cap_img["inbox_item_id"]
    vid_item_id = cap_vid["inbox_item_id"]

    r1 = client.post(f"/api/flow/inbox/{img_item_id}/retag", json={"scene_id": s2.id})
    assert r1.status_code == 200
    r2 = client.post(f"/api/flow/inbox/{vid_item_id}/retag", json={"scene_id": s2.id})
    assert r2.status_code == 200

    db.expire_all()
    s1_refreshed = db.query(Scene).filter_by(id=s1.id).first()
    s2_refreshed = db.query(Scene).filter_by(id=s2.id).first()
    assert len(s1_refreshed.reference_asset_ids or []) == 0
    assert len(s2_refreshed.reference_asset_ids or []) == 1
    assert s1_refreshed.status == "PLANNED"
    assert s2_refreshed.status == "COMPLETED"


def test_stage_active_vs_wait_time_tracking(phase1_env):
    db, _Session, proj, s1, _s2, _tmp_path = phase1_env
    t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=120)  # 120s active work
    t2 = t1 + timedelta(seconds=300)  # 300s waiting for Flow generation / overnight
    t3 = t2 + timedelta(seconds=60)   # 60s more active work

    from app.timing import ensure_project_timing_initialized

    row = ensure_project_timing_initialized(db, proj, now=t0)
    assert row.stage == "FLOW_QUEUED"
    toggle_project_wait(db, proj, paused=True, now=t1)
    toggle_project_wait(db, proj, paused=False, now=t2)

    summary = get_project_timing_summary(db, proj, now=t3)
    assert summary["total_active_sec"] == pytest.approx(180.0, abs=0.5)
    assert summary["total_wait_sec"] == pytest.approx(300.0, abs=0.5)
    assert summary["is_paused_for_wait"] is False
    assert summary["stages"][0]["stage"] == "FLOW_QUEUED"

    # Stage transition closes FLOW_QUEUED timing row and starts CLIPS_GENERATED
    advance_project(db, proj, "CLIPS_GENERATED", actor="system")
    summary_after = get_project_timing_summary(db, proj)
    stage_names = [s["stage"] for s in summary_after["stages"]]
    assert stage_names == ["FLOW_QUEUED", "CLIPS_GENERATED"]


def test_chatgpt_json_extractor_skips_prompt_schema_and_recovers_real_json():
    from app.adapters.web_chat_runner import _extract_last_non_placeholder_json, _looks_like_placeholder_template

    user_prompt_schema = """
You are the Scriptwriter Agent for Kivn Studio.
{
  "objective": "...",
  "target_audience": "...",
  "hook": "...",
  "narration": "Full spoken voiceover text...",
  "cta": "..."
}
"""
    assistant_json = """
{
  "objective": "Teach beginners a floor-only pulling drill.",
  "target_audience": "Complete beginners without a pull-up bar.",
  "hook": "Stop forcing reps when your shoulders shrug.",
  "narration": "Lie face down on the floor with arms extended overhead.",
  "cta": "Save this drill and practice with control.",
  "scenes": [{"scene_number": 1, "duration_sec": 5}],
  "body_markdown": "### Hook\\nStop forcing reps."
}
"""
    assert _looks_like_placeholder_template(user_prompt_schema)
    assert not _looks_like_placeholder_template(assistant_json)

    full_page_text = f"You said:\n{user_prompt_schema}\nChatGPT said:\n{assistant_json}\nChatGPT can make mistakes."
    extracted = _extract_last_non_placeholder_json(full_page_text)
    assert extracted.startswith("{") and "Teach beginners a floor-only pulling drill." in extracted


def test_full_flow_prompt_and_speech_fit_warning(phase1_env):
    db, _Session, proj, s1, s2, _tmp_path = phase1_env
    s1.duration_sec = 4.0
    s1.narration_segment = (
        "This is a deliberately way too long narration sentence with twenty extra words "
        "that cannot possibly finish comfortably inside a short four second video clip."
    )
    db.commit()

    client = TestClient(app)
    q = client.get(f"/api/flow/projects/{proj.id}/queue").json()
    scene1 = q["scenes"][0]
    assert "4s clip" in scene1["full_prompt"]
    assert "Voice & Vocals:" not in scene1["full_prompt"]
    assert "Spoken dialogue:" not in scene1["full_prompt"]
    assert "zero speech" in scene1["full_prompt"].lower()
    assert scene1["speech_fits_scene"] is False
    assert scene1["recommended_flow_sec"] == 8
    assert "exceeds 4s clip" in scene1["fit_note"]

    # Trim line & bump to 8s via inline timing endpoint
    upd = client.put(
        f"/api/flow/scenes/{s1.id}/timing",
        json={"duration_sec": 8.0, "narration_segment": "Keep your chest steady and control the pull."},
    )
    assert upd.status_code == 200
    assert upd.json()["speech_fits_scene"] is True
    assert "8s clip" in upd.json()["full_prompt"]


def test_silent_clip_detection_and_keep_clip_audio_render(tmp_path):
    from app.adapters.video_editor.base import AudioSegmentInput, ClipInput, RenderRequest
    from app.adapters.video_editor.ffmpeg_backend import FFmpegVideoEditor, measure_clip_mean_db

    silent_mp4 = tmp_path / "silent.mp4"
    _make_sample_mp4(silent_mp4, duration_sec=1.0)
    db_level = measure_clip_mean_db(silent_mp4)
    assert db_level is not None and db_level < -60.0

    wav = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8", str(wav)],
        check=True,
        capture_output=True,
        timeout=20,
    )
    out_mp4 = tmp_path / "mixed.mp4"
    res = FFmpegVideoEditor().render(
        RenderRequest(
            output_path=out_mp4,
            clips=[ClipInput(path=silent_mp4, scene_number=1)],
            audio_segments=[AudioSegmentInput(path=wav, start_ms=100, in_ms=0, out_ms=800, volume=1.0)],
            keep_clip_audio=True,
            width=360,
            height=640,
            preset_name="youtube_shorts_720x1280_fast",
            normalize_audio=False,
        )
    )
    assert res.success is True
    assert out_mp4.exists()


def test_import_seo_package_populates_metadata_and_thumbnail_prompt(phase1_env):
    _db, _Session, proj, _s1, _s2, _tmp_path = phase1_env
    client = TestClient(app)

    prompt_res = client.post(f"/api/publishing/projects/{proj.id}/seo-prompt")
    assert prompt_res.status_code == 200
    assert "thumbnail_prompt" in prompt_res.json()["prompt"]

    sample_json = """```json
{
  "title": "Can't Do 1 Pull-Up? Try This Floor Drill",
  "description": "Start on the floor to wake up your lats before touching a bar. #calisthenics",
  "tags": ["pullup beginner", "floor drill", "calisthenics"],
  "playlist": "Pull-Up Progression",
  "thumbnail_concept": "Face-down lat pull angle with subtle floor arrows.",
  "thumbnail_prompt": "Vertical 9:16 dark matte obsidian studio, athlete face-down on charcoal mat, high contrast daylight."
}
```"""
    imp = client.post(f"/api/publishing/projects/{proj.id}/import-seo", json={"raw_json": sample_json})
    assert imp.status_code == 200
    data = imp.json()
    assert data["title"] == "Can't Do 1 Pull-Up? Try This Floor Drill"
    assert data["playlist"] == "Pull-Up Progression"
    assert "pullup beginner" in data["tags"]
    assert "Vertical 9:16 dark matte obsidian studio" in data["thumbnail_prompt"]


def test_move_project_to_different_channel(phase1_env):
    db, _Session, proj, _s1, _s2, _tmp_path = phase1_env
    from app.models import Channel

    ch2 = Channel(slug="second-channel", name="Second Channel", niche="Mobility")
    db.add(ch2)
    db.flush()
    a = Asset(
        asset_uid="ASSET-TEST-MOVE01",
        channel_id=proj.channel_id,
        project_id=proj.id,
        asset_type="scene_reference",
        name="Test Move Still",
        file_path="projects/1/inbox/test.png",
        reusable=False,
    )
    db.add(a)
    db.commit()

    client = TestClient(app)
    res = client.put(f"/api/projects/{proj.id}/channel", json={"channel_id": ch2.id})
    assert res.status_code == 200
    assert res.json()["channel_id"] == ch2.id

    db.expire_all()
    assert db.query(Asset).filter_by(asset_uid="ASSET-TEST-MOVE01").first().channel_id == ch2.id





