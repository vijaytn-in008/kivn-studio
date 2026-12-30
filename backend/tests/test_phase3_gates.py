"""Phase 3 (Prompt v2) tests: Two Human Gates, Unified Follow-Along Production Packet,
48/50-Credit Cap, Narration Timing Fit Validator, Schema Auto-Repair, Reference Image Upload,
Monochrome Diagram Cards, ChatGPT Thumbnails (0 Credits), and Automatic Gate Reopening on Edits.
"""
from __future__ import annotations

import json
import subprocess
import sys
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

from app.adapters.base import AdapterResult  # noqa: E402
from app.adapters.chatgpt import adapter as chatgpt_adapter  # noqa: E402
from app.adapters.claude import adapter as claude_adapter  # noqa: E402
from app.adapters.gemini import adapter as gemini_adapter  # noqa: E402
from app.adapters.google_flow import adapter as flow_adapter  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import Base, _ensure_phase2_columns, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Asset, Channel, Project  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402


@pytest.fixture()
def phase3_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "storage"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "creatoros_data_dir", str(data_dir))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "test_phase3.sqlite"))

    engine = create_engine(f"sqlite:///{tmp_path / 'test_phase3.sqlite'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    _ensure_phase2_columns(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    db = Session()
    seed_sample_data(db)

    calkith = Channel(
        name="Calkith Training",
        slug="calkith-training",
        niche="Beginner-friendly, no-equipment calisthenics",
        brand_voice="Calm, zero hype",
    )
    db.add(calkith)
    db.commit()
    db.refresh(calkith)

    # Save an approved @Calkith_Sketch side_profile reference image on disk
    ref_rel = "channels/calkith/sketch_side_profile.png"
    ref_abs = data_dir / ref_rel
    ref_abs.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (360, 640), (244, 243, 238)).save(ref_abs)
    db.add(
        Asset(
            asset_uid="ASSET-SKETCH-SIDE",
            channel_id=calkith.id,
            asset_type="character_profile",
            name="@Calkith_Sketch side_profile layout",
            description="Monochrome sketch figure fitted sleeveless athletic top mid-thigh shorts side_profile",
            file_path=ref_rel,
            reusable=True,
            approval_status="APPROVED",
        )
    )
    proj = Project(channel_id=calkith.id, title="Push-Up Elbow Flare Fix", format="short", target_duration_sec=28)
    db.add(proj)
    db.commit()
    db.refresh(proj)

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


def _valid_packet_dict(*, long_narration_scene1: bool = False, six_flow_scenes: bool = False) -> dict:
    s1_line = (
        "This is a deliberately super long narration line that keeps talking way too fast for a short five second clip to speak smoothly without clipping."
        if long_narration_scene1
        else "Watch your elbows flare out on every rep."
    )
    scenes = [
        {
            "scene_number": 1,
            "source_type": "google_flow",
            "character_layout_ref": "side_profile",
            "camera_angle": "strict_side_profile",
            "active_muscles_11_group": ["chest_pectorals", "shoulders_deltoids"],
            "start_position": "High plank, hands beneath shoulders",
            "end_position": "Lower elbows angled 45 degrees back",
            "tempo_cue": "2-1-1 TEMPO",
            "target_duration_sec": 5,
            "narration_line": s1_line,
        },
        {
            "scene_number": 2,
            "source_type": "google_flow" if six_flow_scenes else "local_meme_or_stock",
            "character_layout_ref": "overhead_stance",
            "camera_angle": "overhead_top_down",
            "active_muscles_11_group": ["shoulders_deltoids"],
            "start_position": "Overhead view wide T elbows",
            "end_position": "Rotate elbows smoothly inward 45 degrees",
            "tempo_cue": "PAUSE 1S BOTTOM",
            "target_duration_sec": 5,
            "narration_line": "Wide T-shaped elbows grind your front shoulder joint.",
        },
        {
            "scene_number": 3,
            "source_type": "google_flow" if six_flow_scenes else "still_diagram_card",
            "character_layout_ref": "floor_prone_supine",
            "camera_angle": "low_45_diagonal",
            "active_muscles_11_group": ["chest_pectorals", "triceps"],
            "start_position": "High plank chest braced over wrists",
            "end_position": "Touch chest softly near mat line",
            "tempo_cue": "2-1-1 TEMPO",
            "target_duration_sec": 5,
            "narration_line": "Tuck your elbows softly toward your ribs.",
            "diagram_card_text": "Keep a 45-degree elbow path on every push-up.",
        },
        {
            "scene_number": 4,
            "source_type": "google_flow",
            "character_layout_ref": "front_standing",
            "camera_angle": "front_symmetrical",
            "active_muscles_11_group": ["core_abs", "triceps"],
            "start_position": "Arms locked cleanly with ribs braced",
            "end_position": "Reset smoothly to starting plank hold",
            "tempo_cue": "3 REPS CONTROLLED",
            "target_duration_sec": 5,
            "narration_line": "Brace ribs tight and press straight back up.",
        },
    ]
    if six_flow_scenes:
        for n in (5, 6):
            scenes.append(
                {
                    "scene_number": n,
                    "source_type": "google_flow",
                    "character_layout_ref": "side_profile",
                    "camera_angle": "strict_side_profile",
                    "active_muscles_11_group": ["triceps"],
                    "start_position": "Start neutral plank",
                    "end_position": "Press cleanly up",
                    "tempo_cue": "2-0-1 TEMPO",
                    "target_duration_sec": 5,
                    "narration_line": "Control the top lockout cleanly.",
                }
            )
    for _sc in scenes:
        _sc.setdefault("emotion_state", "frustration" if _sc["scene_number"] <= 2 else "relaxed_relief")
        _sc.setdefault("emotion_intensity", "moderate")
        _sc.setdefault("props_in_scene", [])
    return {
        "concept": {
            "title": "Push-Up Shoulder Pain Fix (45° Elbow Path)",
            "hook": "Push-ups hurting your front shoulder?",
            "angle": "T-bar flare vs 45-degree arrow path",
            "teaching_point": "Keep elbows tucked 45 degrees instead of flared out",
        },
        "script": {
            "objective": "Teach 45-degree elbow tuck",
            "opening_hook": "Push-ups hurting your front shoulder?",
            "full_narration": " ".join(s["narration_line"] for s in scenes),
            "closing_cta": "Save this form check before your next set.",
            "loop_or_pinned_comment": "Do your elbows flare at 90° or stay tucked?",
        },
        "scenes": scenes,
        "thumbnail_prompt": (
            "@Calkith_Sketch modest faceless figure in fitted sleeveless athletic top and mid-thigh shorts, "
            "strictly monochrome #F4F3EE warm paper canvas, #FFFFFF card surface, #8E908B light 2H lines, "
            "#242623 heavy 6B cross-hatching on shoulders_deltoids, #191B18 deep ink, zero color accents."
        ),
        "seo": {
            "title": "Fix Push-Up Shoulder Pain Fast (45° Tuck)",
            "description": (
                "If your shoulders pinch during push-ups, your elbows are likely flaring.\n"
                "Try this simple arrow-path cue right on your floor.\n\n"
                "- Set hands under shoulders\n"
                "- Tuck elbows at 45 degrees\n"
                "- Pause 1 second at bottom\n\n"
                "Stop immediately if you feel sharp joint pain."
            ),
            "hashtags": ["#calisthenics", "#pushupform", "#homeworkout", "#calkith"],
            "tags": ["push up shoulder pain", "push up elbow flare", "beginner calisthenics"],
            "playlist": "Beginner Form Fixes",
            "loopable_closing_cue": "Reset to high plank and start rep one.",
            "pinned_comment_question": "Did the 45° elbow tuck remove shoulder pinching for you?",
        },
    }


def test_packet_guardrails_budget_biomechanics_timing_fit_and_seo(phase3_env):
    _db, _calkith, proj, _tmp = phase3_env
    client = TestClient(app)

    # 1. > 50 Flow credits (6 x 10 = 60 cr) AND OVER narration line flagged cleanly
    bad_over = _valid_packet_dict(long_narration_scene1=True, six_flow_scenes=True)
    res_bad = client.put(f"/api/packets/projects/{proj.id}", json={"raw_json": json.dumps(bad_over)})
    assert res_bad.status_code == 200
    bdata = res_bad.json()
    assert bdata["credit_summary"]["total_flow_credits"] == 60
    assert bdata["credit_summary"]["over_budget"] is True
    assert bdata["validation"]["valid"] is False
    assert any("exceed max_flow_credits" in err for err in bdata["validation"]["errors"])
    assert bdata["timing_validation"]["all_fit"] is False
    assert bdata["timing_validation"]["scenes"][0]["status"] == "OVER"

    tp = client.post(f"/api/packets/projects/{proj.id}/prompt", json={"mode": "tighten_timing"}).json()
    assert "Scene 1 (OVER" in tp["prompt"]

    # 2. Valid hybrid packet (2 Flow clips = 20 credits + 1 stock 0 cr + 1 diagram card 0 cr), ALL FITS
    good = _valid_packet_dict(long_narration_scene1=False, six_flow_scenes=False)
    res_good = client.put(f"/api/packets/projects/{proj.id}", json={"raw_json": json.dumps(good)})
    assert res_good.status_code == 200
    gdata = res_good.json()
    assert gdata["validation"]["valid"] is True
    assert gdata["credit_summary"]["total_flow_credits"] == 20
    assert gdata["credit_summary"]["flow_scenes"] == 2
    assert gdata["credit_summary"]["zero_credit_scenes"] == 2
    assert gdata["timing_validation"]["all_fit"] is True
    assert gdata["scenes"][0]["matched_ref_path"].endswith("sketch_side_profile.png")


def test_claude_packet_auto_repair_retry_ref_upload_diagram_card_and_chatgpt_thumb(phase3_env, monkeypatch):
    _db, _calkith, proj, _tmp = phase3_env
    client = TestClient(app)

    call_log: list[tuple[str, list[str] | None]] = []
    valid_json_str = json.dumps(_valid_packet_dict())

    def fake_claude_run(
        prompt_text: str,
        account_key: str | None = None,
        reference_image_paths: list[str] | None = None,
        expected_stage_contract: str | None = None,
    ):
        call_log.append((prompt_text[:45], reference_image_paths))
        if len(call_log) == 1:
            # First response deliberately broken JSON (fails schema -> triggers 1 automatic repair attempt!)
            return AdapterResult(status="SUCCEEDED", message="first", data={"response_text": "{not valid json!!!"})
        return AdapterResult(status="SUCCEEDED", message="repaired", data={"response_text": f"```json\n{valid_json_str}\n```"})

    monkeypatch.setattr(claude_adapter, "run_prompt", fake_claude_run)

    gen = client.post(
        f"/api/packets/projects/{proj.id}/generate",
        json={"service_key": "claude", "attach_approved_refs": True, "layout_ref_hint": "side_profile"},
    )
    assert gen.status_code == 200, gen.text
    gjson = gen.json()
    assert len(call_log) == 2
    assert call_log[0][1] and call_log[0][1][0].endswith("sketch_side_profile.png")
    assert gjson["repaired_once"] is True
    assert gjson["valid"] is True
    assert gjson["packet"]["credit_summary"]["total_flow_credits"] == 20

    # Render 0-credit monochrome #F4F3EE diagram card for Scene 3
    diag = client.post(f"/api/packets/projects/{proj.id}/scenes/3/diagram-card", json={})
    assert diag.status_code == 201, diag.text
    dj = diag.json()
    assert dj["credits_used"] == 0 and dj["verified"] is True

    # Route Thumbnail strictly to ChatGPT (0 Flow credits) + verify reference_image_paths + wrapper signatures
    thumb_calls: list[list[str] | None] = []

    def fake_chatgpt_run(prompt_text: str, account_key: str | None = None, reference_image_paths: list[str] | None = None):
        thumb_calls.append(reference_image_paths)
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ChatGPT ready", data={})

    monkeypatch.setattr(chatgpt_adapter, "run_prompt", fake_chatgpt_run)
    assert callable(gemini_adapter.run_prompt) and callable(flow_adapter.submit_scene_prompt)

    th = client.post(
        f"/api/packets/projects/{proj.id}/thumbnail-chatgpt",
        json={"attach_approved_ref": True, "layout_ref_hint": "side_profile"},
    )
    assert th.status_code == 200, th.text
    assert th.json()["credits_used"] == 0
    assert thumb_calls and thumb_calls[0][0].endswith("sketch_side_profile.png")


def test_two_gates_collapse_and_editing_reopens_gates(phase3_env):
    db, _calkith, proj, tmp_path = phase3_env
    client = TestClient(app)

    good = _valid_packet_dict()
    client.put(f"/api/packets/projects/{proj.id}", json={"raw_json": json.dumps(good)})

    # 1. Gate 1 blocked without safety_checked checkbox
    g1_fail = client.post(f"/api/packets/projects/{proj.id}/gate1/approve", json={"safety_checked": False})
    assert g1_fail.status_code == 409

    # Approve Gate 1 -> collapses script+assets approval straight to FLOW_QUEUED
    g1_ok = client.post(f"/api/packets/projects/{proj.id}/gate1/approve", json={"safety_checked": True, "notes": "Form verified"})
    assert g1_ok.status_code == 200, g1_ok.text
    assert g1_ok.json()["gate1"]["approved"] is True
    assert g1_ok.json()["project_stage"] == "FLOW_QUEUED"

    # Editing any approved Gate 1 item automatically reopens Gate 1!
    edited_pkt = _valid_packet_dict()
    edited_pkt["seo"]["title"] = "Updated Fix Push-Up Shoulder Pain (45° Tuck)"
    re_edit = client.put(f"/api/packets/projects/{proj.id}", json={"raw_json": json.dumps(edited_pkt)})
    assert re_edit.status_code == 200
    assert re_edit.json()["gate1"]["approved"] is False
    assert re_edit.json()["project_stage"] == "SCRIPT_REVIEW"

    # Re-approve Gate 1
    g1_ok2 = client.post(f"/api/packets/projects/{proj.id}/gate1/approve", json={"safety_checked": True})
    assert g1_ok2.status_code == 200 and g1_ok2.json()["project_stage"] == "FLOW_QUEUED"

    # Render a valid test video via timeline + generate thumbnail draft
    test_mp4 = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0xF4F3EE:s=360x640:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(test_mp4),
        ],
        capture_output=True,
        check=True,
    )
    clip_dest = settings.data_dir / "projects" / str(proj.id) / "clips" / "s1.mp4"
    clip_dest.parent.mkdir(parents=True, exist_ok=True)
    clip_dest.write_bytes(test_mp4.read_bytes())

    rnd = client.post(
        f"/api/editing/projects/{proj.id}/render-timeline",
        json={
            "video_segments": [{"id": "v1", "scene_number": 1, "label": "S1", "file_path": str(clip_dest.relative_to(settings.data_dir)), "in_ms": 0, "out_ms": 1000}],
            "audio_segments": [],
            "preset_name": "youtube_shorts_720x1280_fast",
            "apply_branding": False,
            "normalize_audio": False,
        },
    )
    assert rnd.status_code == 200, rnd.text
    client.post(f"/api/publishing/projects/{proj.id}/generate-thumbnail")

    # 2. Gate 2 blocked without Physical Follow-Along Check
    g2_fail = client.post(
        f"/api/packets/projects/{proj.id}/gate2/approve",
        json={"follow_along_checked": False, "synthetic_content_disclosed": True},
    )
    assert g2_fail.status_code == 409

    # Approve Gate 2 -> collapses human review + SEO straight to UPLOAD_READY & persists disclosure
    g2_ok = client.post(
        f"/api/packets/projects/{proj.id}/gate2/approve",
        json={"follow_along_checked": True, "synthetic_content_disclosed": True, "notes": "Beginner can follow along cleanly"},
    )
    assert g2_ok.status_code == 200, g2_ok.text
    g2_data = g2_ok.json()
    assert g2_data["gate2"]["approved"] is True
    assert g2_data["gate2"]["synthetic_content_disclosed"] is True
    assert g2_data["project_stage"] == "UPLOAD_READY"

    pub_state = client.get(f"/api/publishing/projects/{proj.id}").json()
    assert pub_state["synthetic_content_disclosed"] is True and pub_state["seo_approved"] is True

    # Editing SEO metadata automatically reopens Gate 2!
    seo_edit = client.put(
        f"/api/publishing/projects/{proj.id}",
        json={"title": "Edited Title Reopens Gate 2"},
    )
    assert seo_edit.status_code == 200
    assert seo_edit.json()["seo_approved"] is False

    pkt_after = client.get(f"/api/packets/projects/{proj.id}").json()
    assert pkt_after["gate2"]["approved"] is False
    assert pkt_after["project_stage"] == "HUMAN_REVIEW"
