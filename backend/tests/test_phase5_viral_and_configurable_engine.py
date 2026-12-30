"""Tests for Viral Shorts Research Pipeline, Assets-First Visual Kit Uploads,
Full Channel Standards + Scene Prompts, Per-Channel Configurable FFmpeg/Audio Engine,
and 48-Credit Gate 1 Cap.
"""
from __future__ import annotations

import io
import json
import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.adapters.video_editor.ass_captions import (  # noqa: E402
    generate_monochrome_ass_captions,
    render_hud_overlay_png,
)
from app.adapters.video_editor.base import ClipInput, RenderRequest  # noqa: E402
from app.adapters.video_editor.ffmpeg_backend import FFmpegVideoEditor  # noqa: E402
from app.adapters.youtube_research.adapter import normalize_teardown_card  # noqa: E402
from app.audio_first_service import run_audio_first_for_project  # noqa: E402
from app.brain_service import (  # noqa: E402
    assemble_stage_prompt,
    get_or_seed_channel_brain,
)
from app.config import settings  # noqa: E402
from app.db import Base, _ensure_phase2_columns, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Channel, ProductionPacket, Project, Scene  # noqa: E402
from app.packet_service import build_packet_generation_prompt, validate_packet_payload  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402


def _write_test_wav(path: Path, dur_sec: float = 1.6, freq: float = 220.0) -> None:
    sr = 24000
    n = int(sr * dur_sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            val = int(10000 * math.sin(2.0 * math.pi * freq * (i / sr)))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


def _write_test_mp4(path: Path, dur_sec: float = 1.6, color: str = "0xF4F3EE", size: str = "540x960") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={size}:r=30:d={dur_sec}",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=48000:cl=stereo:d={dur_sec}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        capture_output=True,
        check=True,
    )


@pytest.fixture()
def viral_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "storage"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "creatoros_data_dir", str(data_dir))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "test_viral.sqlite"))

    engine = create_engine(f"sqlite:///{tmp_path / 'test_viral.sqlite'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    _ensure_phase2_columns(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    db = Session()
    seed_sample_data(db)

    calkith = db.query(Channel).filter(Channel.name.ilike("%Calkith%")).first()
    if not calkith:
        calkith = Channel(name="Calkith Training", slug="calkith-training", niche="No-equipment calisthenics")
        db.add(calkith)
        db.commit()
        db.refresh(calkith)

    tren = Channel(name="Tren Anime", slug="tren-anime", niche="Dark anime storytelling series")
    db.add(tren)
    db.commit()
    db.refresh(tren)

    get_or_seed_channel_brain(db, calkith.id)
    get_or_seed_channel_brain(db, tren.id)

    def override_get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    yield {"client": client, "db": db, "calkith": calkith, "tren": tren, "data_dir": data_dir}
    app.dependency_overrides.clear()
    db.close()


def test_per_channel_editing_and_audio_profiles_switch_cleanly(viral_env):
    client = viral_env["client"]
    cal_id = viral_env["calkith"].id
    tren_id = viral_env["tren"].id

    cal = client.get(f"/api/brain/channels/{cal_id}").json()
    tren = client.get(f"/api/brain/channels/{tren_id}").json()

    # Verify Visual Kit includes all 5 character layout slots + Environment Anchor, Body & Clothing, Logo & Props prompts
    cal_vkit = cal["visual_kit"]
    assert cal_vkit["characters"][0]["identity_lock"]
    for slot in ("front_standing", "side_profile", "three_quarter_back", "floor_prone_supine", "overhead_stance"):
        assert cal_vkit["characters"][0]["layouts"][slot]
    for pkey in ("environment_anchor_prompt", "body_clothing_prompt", "channel_logo_prompt", "props_lighting_prompt"):
        assert cal_vkit[pkey]
        assert "Calkith" not in tren["visual_kit"][pkey]

    # Verify editing & saving Visual Kit prompt slots persists cleanly
    next_vkit = {**cal_vkit, "props_lighting_prompt": "Custom flat shadowless warm canvas mat ref"}
    sv_vk = client.put(f"/api/brain/channels/{cal_id}", json={"visual_kit": next_vkit})
    assert sv_vk.status_code == 200
    assert sv_vk.json()["visual_kit"]["props_lighting_prompt"] == "Custom flat shadowless warm canvas mat ref"

    assert cal["editing_profile_json"]["canvas_bg_hex_or_image"] == "#F4F3EE"
    assert cal["editing_profile_json"]["desaturate_inserts"] is True
    assert tren["editing_profile_json"]["canvas_bg_hex_or_image"] != "#F4F3EE"

    # Update Tren to dark cinematic anime preset
    dark_ed = {
        **tren["editing_profile_json"],
        "aspect_ratio": "16:9",
        "canvas_bg_hex_or_image": "#090A0C",
        "desaturate_inserts": False,
        "color_grade_preset": "high_contrast_cinematic",
        "cut_transition_style": "subtle_zoompan",
        "caption_ass_theme": {
            "font": "DejaVu Sans",
            "size": 52,
            "primary_color": "#FFFFFF",
            "pill_bg_color": "#090A0C",
            "pill_text_color": "#FFFFFF",
            "outline_color": "#000000",
            "margin_v": 90,
            "margin_r": 90,
        },
    }
    dark_aud = {
        **tren["audio_profile_json"],
        "voice_id": "am_fenrir",
        "accent_cadence_note": "Dramatic tense narrative pacing",
    }
    upd = client.put(
        f"/api/brain/channels/{tren_id}",
        json={"editing_profile_json": dark_ed, "audio_profile_json": dark_aud},
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["editing_profile_json"]["canvas_bg_hex_or_image"] == "#090A0C"
    assert body["editing_profile_json"]["cut_transition_style"] == "subtle_zoompan"
    assert body["audio_profile_json"]["voice_id"] == "am_fenrir"

    # Calkith stays untouched monochrome #F4F3EE (zero cross-channel leakage)
    cal_after = client.get(f"/api/brain/channels/{cal_id}").json()
    assert cal_after["editing_profile_json"]["canvas_bg_hex_or_image"] == "#F4F3EE"
    assert cal_after["audio_profile_json"]["voice_id"] == "am_onyx"


def test_configurable_ass_hud_audio_pacing_and_dynamic_music_envelopes(viral_env, tmp_path):
    db = viral_env["db"]
    cal = viral_env["calkith"]
    data_dir = viral_env["data_dir"]

    proj = Project(channel_id=cal.id, title="Scapular Push-Up Test", format="short", target_duration_sec=15, stage="FLOW_QUEUED")
    db.add(proj)
    db.commit()
    db.refresh(proj)

    s1 = Scene(project_id=proj.id, scene_number=1, duration_sec=3.0, narration_segment="Stop shrugging shoulders fast.")
    s2 = Scene(project_id=proj.id, scene_number=2, duration_sec=4.0, narration_segment="Lock elbows straight and slowly squeeze blades.")
    db.add_all([s1, s2])
    db.add(
        ProductionPacket(
            project_id=proj.id,
            status="GATE1_APPROVED",
            scenes_json=[
                {"scene_number": 1, "narration_line": "Stop shrugging shoulders fast.", "target_duration_sec": 3.0, "pacing_mode": "ELEVATE", "music_envelope": "SWELL"},
                {"scene_number": 2, "narration_line": "Lock elbows straight and slowly squeeze blades.", "target_duration_sec": 4.0, "pacing_mode": "SLOW_TEACH", "music_envelope": "DROP_SILENT"},
            ],
        )
    )
    db.commit()

    seen_speeds: list[float] = []

    def fake_synth(*, text: str, output_wav: Path, voice: str, speed: float, pronunciations=None):
        seen_speeds.append(speed)
        _write_test_wav(output_wav, dur_sec=1.3 if "Stop" in text else 1.7)
        return {"ok": True, "voice": voice, "duration_sec": 1.3}

    timing = run_audio_first_for_project(db, proj.id, synth_fn=fake_synth)
    assert seen_speeds[0] == pytest.approx(1.04)  # ELEVATE
    assert seen_speeds[1] == pytest.approx(0.93)  # SLOW_TEACH
    assert timing["scenes"][0]["gap_after_ms"] == 120
    assert timing["scenes"][1]["gap_after_ms"] == 250
    assert timing["scenes"][0]["music_envelope"] == "SWELL"
    assert timing["scenes"][1]["music_envelope"] == "DROP_SILENT"

    # Generate channel-themed .ass & HUD PNG
    ass_dark = generate_monochrome_ass_captions(
        timing,
        tmp_path / "dark.ass",
        width=1280,
        height=720,
        theme={"primary_color": "#FFFFFF", "pill_bg_color": "#090A0C", "pill_text_color": "#FFFFFF", "outline_color": "#000000"},
    )
    ass_txt = ass_dark.read_text(encoding="utf-8")
    assert "&H00FFFFFF" in ass_txt

    hud_png = render_hud_overlay_png(
        tmp_path / "hud.png",
        exercise_title="Tren Ep 1",
        badge_text="ACTION BEAT",
        width=1280,
        hud_style={"bg_hex": "#090A0C", "text_hex": "#FFFFFF", "pill_bg_hex": "#242623", "pill_text_hex": "#FFFFFF"},
    )
    assert hud_png.exists() and hud_png.stat().st_size > 200

    # Render end-to-end FFmpeg with dynamic music_envelope_segments + subtle_zoompan
    c1 = tmp_path / "c1.mp4"
    c2 = tmp_path / "c2.mp4"
    mus = tmp_path / "bg.wav"
    _write_test_mp4(c1, dur_sec=1.5)
    _write_test_mp4(c2, dur_sec=1.8)
    _write_test_wav(mus, dur_sec=4.0, freq=140.0)
    vo = (data_dir / timing["voiceover_master_path"]).resolve()

    out_mp4 = tmp_path / "final.mp4"
    res = FFmpegVideoEditor().render(
        RenderRequest(
            output_path=out_mp4,
            clips=[
                ClipInput(path=c1, scene_number=1, fit_mode="brand_frame", canvas_bg_hex="#F4F3EE", cut_transition_style="hard_cut"),
                ClipInput(path=c2, scene_number=2, fit_mode="crop_fill", cut_transition_style="subtle_zoompan"),
            ],
            width=540,
            height=960,
            fps=30,
            voiceover_path=vo,
            music_path=mus,
            subtitle_path=ass_dark,
            music_fade_in_sec=0.2,
            music_fade_out_sec=0.8,
            music_envelope_segments=[
                {"start_sec": 0.0, "end_sec": 1.4, "mode": "SWELL"},
                {"start_sec": 1.4, "end_sec": 3.0, "mode": "DROP_SILENT", "mute_drop_sec": 0.4},
            ],
        )
    )
    assert res.success is True, res.error
    assert out_mp4.exists() and out_mp4.stat().st_size > 1000


def test_assets_first_upload_readiness_and_auto_ref_attachment(viral_env, monkeypatch):
    client = viral_env["client"]
    db = viral_env["db"]
    cal = viral_env["calkith"]

    # Initially missing uploaded visual asset files
    r0 = client.get(f"/api/brain/channels/{cal.id}/readiness").json()
    assert r0["uploaded_image_count"] == 0
    assert r0["ready"] is False

    # Upload 1x1 PNG to side_profile slot inside Visual Kit
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    up = client.post(
        f"/api/brain/channels/{cal.id}/visual-assets/upload",
        data={"name": "Calkith Side Profile Sketch", "asset_type": "character_profile", "slot_key": "side_profile", "auto_approve": "true"},
        files={"file": ("side_profile.png", io.BytesIO(png_1x1), "image/png")},
    )
    assert up.status_code == 201
    up_body = up.json()
    assert up_body["approval_status"] == "APPROVED"
    assert up_body["url"].startswith("/api/visual/assets/")
    img_res = client.get(up_body["url"])
    assert img_res.status_code == 200
    assert img_res.content == png_1x1
    assert up_body["readiness"]["uploaded_image_count"] >= 1
    assert up_body["readiness"]["summary"]["character_base_images"] >= 1

    # Add reusable Music Library track so Assets-First Readiness hits 100% READY
    mus = client.post(
        f"/api/brain/channels/{cal.id}/music-tracks",
        json={"title": "Minimalist Pulse", "mood": "calm", "bpm": 90, "prompt": "Instrumental pulse"},
    )
    assert mus.status_code == 201
    r1 = client.get(f"/api/brain/channels/{cal.id}/readiness").json()
    assert r1["ready"] is True

    # Verify browser-run attaches the approved Visual Kit file automatically
    captured_refs: list[list[str] | None] = []

    class FakeRes:
        status = "SUCCEEDED"
        pause_reason = None
        message = "ok"
        external_url = "https://gemini.google.com/app/test"
        screenshot_path = None
        data = {"response_text": "Synthesized ideas cleanly."}

    def fake_gemini_run(prompt_text: str, *, account_key=None, reference_image_paths=None, **_kwargs):
        captured_refs.append(reference_image_paths)
        return FakeRes()

    from app.adapters.gemini import adapter as gem_adp
    monkeypatch.setattr(gem_adp, "run_prompt", fake_gemini_run)

    run = client.post(
        "/api/intelligence/browser-run",
        json={"service_key": "gemini", "prompt_text": "Research push-up form hooks", "channel_id": cal.id, "stage": "research"},
    )
    assert run.status_code == 200
    assert captured_refs and captured_refs[0] and len(captured_refs[0]) >= 1
    assert Path(captured_refs[0][0]).name.startswith("side_profile")

    # Edit uploaded Visual Kit asset metadata + slot reassignment + replace file + delete
    asset_id = up_body["id"]
    upd_va = client.put(
        f"/api/brain/channels/{cal.id}/visual-assets/{asset_id}",
        json={
            "name": "Calkith Overhead Ref Updated",
            "slot_key": "overhead_stance",
            "description": "Reassigned to overhead view",
            "approval_status": "PENDING_REVIEW",
        },
    )
    assert upd_va.status_code == 200
    assert upd_va.json()["name"] == "Calkith Overhead Ref Updated"
    assert upd_va.json()["slot_key"] == "overhead_stance"
    assert upd_va.json()["approval_status"] == "PENDING_REVIEW"

    rep_va = client.post(
        f"/api/brain/channels/{cal.id}/visual-assets/{asset_id}/replace-file",
        files={"file": ("overhead_new.png", io.BytesIO(png_1x1), "image/png")},
    )
    assert rep_va.status_code == 200
    assert "vkit_" in rep_va.json()["file_path"]

    del_va = client.delete(f"/api/brain/channels/{cal.id}/visual-assets/{asset_id}")
    assert del_va.status_code == 200
    assert del_va.json()["deleted"] is True
    assert del_va.json()["readiness"]["uploaded_image_count"] == 0


def test_viral_research_unverified_honesty_synthesis_and_promote_to_gate1(viral_env):
    client = viral_env["client"]
    cal = viral_env["calkith"]

    # Missing stats NEVER get invented -> explicit 'unverified'
    card = normalize_teardown_card({"title": "Push-Up Elbow Flare Fix", "niche_pillar": "no-equipment calisthenics"})
    assert card["views"] == "unverified"
    assert card["publish_window"] == "unverified"
    assert card["channel_name"] == "unverified"

    save = client.post(
        f"/api/brain/channels/{cal.id}/viral-research/teardowns",
        json={
            "cards": [
                {
                    "title": "Stop Doing Shallow Push-Ups",
                    "niche_pillar": "no-equipment calisthenics",
                    "url": "https://www.youtube.com/shorts/demo123",
                    "channel_name": "BodyweightLab",
                    "views": "2.4M views",
                    "publish_window": "",
                    "hook_first_2_sec": "Side-by-side X vs Checkmark in 1.2s",
                    "cut_cadence_and_editing_proficiency": "2.0s cuts, subtle zoom on chest contact",
                    "music_energy_pattern": "Swell intro 1.5s then ducked bassline",
                }
            ]
        },
    )
    assert save.status_code == 201
    saved_card = save.json()["saved"][0]
    assert saved_card["views"] == "2.4M views"
    assert saved_card["publish_window"] == "unverified"
    assert saved_card["verified_stats"] is False

    synth_json = json.dumps(
        {
            "implementable_for_channel": [
                {
                    "pattern_name": "1.2s X-vs-Check Contrast Hook",
                    "evidence_from_teardown": "2.4M Short opened directly with posture contrast",
                    "how_to_adapt_for_channel": "Frame 1 monochrome sketch wrong-vs-right elbow tuck",
                    "editing_and_audio_rule": "ELEVATE 1.04x scene 1 + SWELL 1.5s music",
                }
            ],
            "shortlisted_topics": [
                {
                    "title": "Push-Up Elbows Flaring Out? 45-Degree Fix",
                    "hook": "Stop letting your elbows flare wide on frame one.",
                    "teaching_point": "Tuck elbows 45 degrees toward ribs on 2-1-1 tempo",
                    "why_it_fits": "High beginner search intent",
                }
            ],
            "gate1_prompt_packets": [],
        }
    )
    syn = client.post(
        f"/api/brain/channels/{cal.id}/viral-research/synthesize",
        json={"raw_json_override": synth_json},
    )
    assert syn.status_code == 200
    rep = syn.json()["report"]
    assert len(rep["shortlisted_topics"]) == 1

    promo = client.post(
        f"/api/brain/channels/{cal.id}/viral-research/promote-to-gate1",
        json={
            "title": "Push-Up Elbows Flaring Out? 45-Degree Fix",
            "hook": "Stop letting your elbows flare wide on frame one.",
            "teaching_point": "Tuck elbows 45 degrees toward ribs on 2-1-1 tempo",
            "target_duration_sec": 28,
            "report_id": rep["id"],
            "topic_index": 0,
        },
    )
    assert promo.status_code == 201
    p_data = promo.json()
    assert p_data["stage"] == "SCRIPT_REVIEW"
    assert p_data["project_id"] > 0

    # Blind Save-All with no checked rules is blocked (HTTP 400); selective push succeeds
    blind_res = client.post(
        f"/api/brain/channels/{cal.id}/viral-research/save-to-brain",
        json={"report_id": rep["id"]},
    )
    assert blind_res.status_code == 400
    sv_res = client.post(
        f"/api/brain/channels/{cal.id}/viral-research/save-to-brain",
        json={
            "report_id": rep["id"],
            "selected_ids": [rep["staged_takeaways"][0]["id"]],
        },
    )
    assert sv_res.status_code == 200
    sv_body = sv_res.json()
    assert sv_body["added_count"] >= 1
    assert any("X-vs-Check" in pat for pat in sv_body["researched_patterns"])

    br_after = client.get(f"/api/brain/channels/{cal.id}").json()
    assert any("X-vs-Check" in pat for pat in (br_after["bible"].get("researched_patterns") or []))

    # Verify Gate 1 prompt picks up configured target_duration_sec=28 AND saved researched patterns + all required AI params
    gp = client.post(
        f"/api/packets/projects/{p_data['project_id']}/prompt",
        json={"mode": "full", "target_duration_sec": 28},
    )
    assert gp.status_code == 200
    ptxt = gp.json()["prompt"]
    assert "28 seconds" in ptxt
    assert "X-vs-Check" in ptxt
    assert "subject_action" in ptxt
    assert "hook_placement" in ptxt
    assert "cut_and_edit_plan" in ptxt
    assert "narrator_with_assets" in ptxt
    assert "elevation" in ptxt


def test_full_channel_standards_scene_fields_and_48_credit_cap(viral_env):
    db = viral_env["db"]
    cal = viral_env["calkith"]
    proj = Project(channel_id=cal.id, title="Hollow Body Hold Mistakes", format="short", target_duration_sec=22, stage="SCRIPT_REVIEW")
    db.add(proj)
    db.commit()
    db.refresh(proj)

    bundle = build_packet_generation_prompt(db, proj.id)
    assert "Channel Standards" in bundle["prompt"]
    assert "elevation" in bundle["prompt"]
    assert "scene_to_scene_transition" in bundle["prompt"]
    assert "48" in bundle["prompt"]

    assembled = assemble_stage_prompt(db, channel_id=cal.id, stage="flow", project_id=proj.id)
    assert "Channel Standards Block" in assembled["prompt"]
    assert "camera_angle" in assembled["prompt"]

    def _scene(num: int, src: str = "google_flow") -> dict:
        return {
            "scene_number": num,
            "source_type": src,
            "character_layout_ref": "floor_prone_supine",
            "camera_angle": "strict_side_profile",
            "elevation": "eye_level",
            "environment": "Minimalist studio paper floor (#F4F3EE)",
            "content_focus": "Low back pressed flat to floor",
            "voice_tone": "Calm grounded coach",
            "scene_to_scene_transition": "Hard cut on beat",
            "pacing_mode": "ELEVATE" if num == 1 else "SLOW_TEACH",
            "music_envelope": "SWELL" if num == 1 else "REDUCE",
            "emotion_state": "frustration" if num == 1 else "relaxed_relief",
            "emotion_intensity": "moderate",
            "props_in_scene": [],
            "active_muscles_11_group": ["core_abs"],
            "start_position": "Lying supine knees bent",
            "end_position": "Low back glued to floor",
            "tempo_cue": "2-1-2 TEMPO",
            "target_duration_sec": 5.0,
            "narration_line": "Press your lower back gently into the floor.",
        }

    # 5 Flow clips = 50 credits -> MUST fail 48-credit cap
    over_payload = {
        "concept": {"title": "Hollow Body Fix", "hook": "Stop arching low back", "teaching_point": "Posterior tilt"},
        "scenes": [_scene(i, "google_flow") for i in range(1, 6)],
    }
    res_over = validate_packet_payload(over_payload, db=db, channel_id=cal.id)
    assert res_over["credit_summary"]["total_flow_credits"] == 50
    assert res_over["credit_summary"]["max_flow_credits"] == 48
    assert res_over["valid"] is False
    assert any("48" in err for err in res_over["errors"])

    # 4 Flow clips + 1 0-credit diagram card = 40 credits -> passes cleanly
    ok_payload = {
        "concept": {
            "title": "Hollow Body Fix",
            "hook": "Stop arching low back",
            "hook_placement": "Frame 1 (0.0s-2.2s)",
            "camera_continuity_plan": "Strict side profile locked across cues",
            "teaching_point": "Posterior tilt",
        },
        "scenes": [_scene(1), _scene(2), _scene(3), _scene(4), _scene(5, "still_diagram_card")],
    }
    res_ok = validate_packet_payload(ok_payload, db=db, channel_id=cal.id, target_total_sec=25)
    assert res_ok["valid"] is True
    assert res_ok["credit_summary"]["total_flow_credits"] == 40
    assert res_ok["timing_validation"]["total_planned_duration_sec"] == 25.0
    assert res_ok["timing_validation"]["target_video_duration_sec"] == 25
    assert res_ok["scenes"][0]["elevation"] == "eye_level"
    assert res_ok["scenes"][0]["scene_to_scene_transition"] == "Hard cut on beat"
    assert res_ok["scenes"][0]["subject_action"]
    assert res_ok["scenes"][0]["hook_placement"]
    assert res_ok["scenes"][0]["cut_and_edit_plan"] == "Hard cut on beat"
    assert res_ok["scenes"][0]["narrator_with_assets"]


def test_quick_research_modes_for_brain_viral_and_custom_prompt(viral_env):
    client = viral_env["client"]
    cal = viral_env["calkith"]

    for mode, expected_marker in [
        ("viral_and_competitor", "Viral Outlier Shorts & Competitor Breakdown"),
        ("viral_only", "Viral Outliers Only"),
        ("channel_brain", "Channel Brain Research Output"),
        ("custom_prompt", "Custom Research Instructions"),
    ]:
        res = client.post(
            "/api/intelligence/research/quick-prompt",
            json={
                "channel_id": cal.id,
                "topic": "No-equipment calisthenics posture hooks",
                "mode": mode,
                "idea_count": 5,
                "video_format": "short",
                "target_service": "claude",
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["mode"] == mode
        assert data["target_service"] == "claude"
        assert expected_marker in data["prompt"]
        assert "Calkith Training" in data["prompt"]

    # Verify long detailed custom research prompt (> 2,500 chars) succeeds cleanly
    long_prompt = ("Detailed viral research criteria. " * 120).strip()
    assert len(long_prompt) > 3500
    long_res = client.post(
        "/api/intelligence/research/quick-prompt",
        json={"channel_id": cal.id, "topic": long_prompt, "mode": "custom_prompt", "target_service": "gemini"},
    )
    assert long_res.status_code == 200, long_res.text


def test_browser_run_stop_status_and_playwright_extensionless_download(viral_env, tmp_path, monkeypatch):
    from app.adapters.web_chat_runner import _stop_event, get_browser_run_state, request_stop_browser_run
    from app.inbox_service import handle_playwright_download
    import app.db as app_db

    monkeypatch.setattr(app_db, "SessionLocal", lambda: viral_env["db"])
    monkeypatch.setattr(app_db, "engine", viral_env["db"].get_bind())
    monkeypatch.setattr(viral_env["db"], "close", lambda: None)

    client = viral_env["client"]
    data_dir = viral_env["data_dir"]

    st = client.get("/api/intelligence/browser-run/status")
    assert st.status_code == 200
    assert "running" in st.json() and "phase" in st.json()

    stop = client.post("/api/intelligence/browser-run/stop")
    assert stop.status_code == 200
    assert stop.json()["stop_requested"] is True
    assert _stop_event.is_set() is True
    _stop_event.clear()

    # Verify extensionless Playwright PNG UUID download is preserved with .png extension inside downloads_captured/
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    uuid_tmp = tmp_path / "5b6dda94-ac69-4d93-899f-de078b50fb13"
    uuid_tmp.write_bytes(png_1x1)

    res = handle_playwright_download(uuid_tmp, suggested_name="5b6dda94-ac69-4d93-899f-de078b50fb13")
    assert res.get("saved_copy_path") or res.get("saved_path")
    saved = Path(res.get("saved_copy_path") or res.get("saved_path"))
    assert saved.exists() and saved.suffix == ".png"
    assert str(data_dir / "downloads_captured") in str(saved)
    assert get_browser_run_state()["phase"] in ("idle", "stopping")


def test_lossless_image_video_ingest_and_hd_preset_quality(viral_env, tmp_path, monkeypatch):
    import hashlib
    from PIL import Image
    import app.db as app_db
    from app.adapters.video_editor.presets import EDITING_PRESETS
    from app.inbox_service import _save_lossless_png, handle_playwright_download

    # Isolate SessionLocal so handle_playwright_download never touches live DB
    monkeypatch.setattr(app_db, "SessionLocal", lambda: viral_env["db"])
    monkeypatch.setattr(app_db, "engine", viral_env["db"].get_bind())
    # Prevent closing fixture session inside handle_playwright_download
    orig_close = viral_env["db"].close
    monkeypatch.setattr(viral_env["db"], "close", lambda: None)

    # 1. HD presets use visually lossless CRF <= 18
    assert EDITING_PRESETS["youtube_shorts_1080x1920"]["crf"] <= 18
    assert EDITING_PRESETS["youtube_long_1920x1080"]["crf"] <= 18

    # 2. Native MP4 copied byte-for-byte (exact SHA-256 preserved, zero transcoding)
    mp4_src = tmp_path / "flow_clip_orig.mp4"
    _write_test_mp4(mp4_src, dur_sec=1.0, size="540x960")
    orig_mp4_sha = hashlib.sha256(mp4_src.read_bytes()).hexdigest()
    res_vid = handle_playwright_download(mp4_src, suggested_name="flow_clip_orig")
    saved_vid = Path(res_vid.get("saved_copy_path") or res_vid.get("saved_path"))
    assert saved_vid.suffix == ".mp4"
    assert hashlib.sha256(saved_vid.read_bytes()).hexdigest() == orig_mp4_sha

    # 3. Non-PNG image converted to lossless PNG keeps full native dimensions & exact pixel mode
    webp_src = tmp_path / "gemini_highres.webp"
    Image.new("RGB", (640, 480), color=(244, 243, 238)).save(webp_src, format="WEBP", quality=95)
    png_out = tmp_path / "gemini_highres.png"
    _save_lossless_png(webp_src, png_out)
    with Image.open(png_out) as im:
        assert im.format == "PNG"
        assert im.size == (640, 480)
        assert im.mode == "RGB"
