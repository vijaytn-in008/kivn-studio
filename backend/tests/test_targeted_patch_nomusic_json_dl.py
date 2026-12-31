"""Tests for targeted semantic auto-patch, lean 6-key Flow JSON, Flow Music JSON, and download safety."""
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
from app.adapters.base import AdapterResult
from app.api.flow_routes import (
    _build_full_flow_prompt,
    build_flow_scene_json_prompt,
    get_flow_prompt_format,
    set_flow_prompt_format,
)
from app.brain_service import (
    CALKITH_MUSCLE_GROUPS,
    format_flow_music_json_prompt,
    get_or_seed_channel_brain,
)
from app.browser.runtime import resolve_safe_download_target
from app.config import settings
from app.db import init_db
from app.inbox_service import ingest_file_to_project_inbox
from app.main import app
from app.models import Channel, ProductionPacket, Project, Scene
from app.packet_service import (
    apply_targeted_semantic_patch,
    build_allowed_patch_map,
    build_packet_generation_prompt,
    build_targeted_semantic_patch_prompt,
    validate_packet_payload,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"K" * 200


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_tp.sqlite"))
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
        yield client, TestSession, tmp_path
    app.dependency_overrides.pop(app_db.get_db, None)
    eng.dispose()


def _seed_calkith_project(SessionLocal) -> tuple[int, int]:
    s = SessionLocal()
    try:
        ch = Channel(slug="calkith-training", name="Calkith Training", niche="No-equipment calisthenics", brand_voice="Calm.")
        s.add(ch)
        s.commit()
        s.refresh(ch)
        get_or_seed_channel_brain(s, ch.id)
        p = Project(channel_id=ch.id, title="Head Forward? Try This Wall Chin Tuck", format="short", target_duration_sec=28, stage="SCRIPT_REVIEW")
        s.add(p)
        s.commit()
        s.refresh(p)
        return ch.id, p.id
    finally:
        s.close()


def _base_packet(bad_muscle: bool = True, short_narration: bool = False) -> dict:
    m_list = ["back"] if bad_muscle else ["upper_back_lats"]
    nar = "Tuck." if short_narration else "Gently glide your chin straight back against the wall."
    scenes = []
    for n in range(1, 5):
        scenes.append({
            "scene_number": n,
            "source_type": "google_flow",
            "character_layout_ref": "side_profile",
            "camera_angle": "strict_side_profile",
            "camera_start_angle": "side_profile_right",
            "camera_movement": "locked_static",
            "camera_end_angle": "side_profile_right",
            "exercise_name": "Wall Chin Tuck",
            "start_position": "Stand with back touching wall",
            "end_position": "Hold gentle chin tuck",
            "tempo_cue": "2-1-1 TEMPO",
            "active_muscles_11_group": list(m_list),
            "emotion_state": "frustration" if n == 1 else "relaxed_relief",
            "emotion_intensity": "moderate",
            "props_in_scene": [],
            "target_duration_sec": 7,
            "narration_line": nar,
            "visual_prompt": "Monochrome athletic sketch figure doing a wall chin tuck.",
        })
    return {
        "concept": {"title": "Head Forward? Try This Wall Chin Tuck", "hook": "Stop craning your neck at screens."},
        "script": {"objective": "Fix forward head posture"},
        "scenes": scenes,
        "thumbnail_prompt": "Monochrome white chalk scratchboard thumbnail.",
        "seo": {"title": "Head Forward? Fix With Wall Chin Tuck", "description": "Hook line. Cue.\n- Tuck gently\nStop if pain.", "hashtags": ["#posture", "#calisthenics", "#shorts"]},
    }


def test_targeted_semantic_patch_allowlist_and_soft_warning_skip(env, monkeypatch: pytest.MonkeyPatch):
    client, SessionLocal, _tmp = env
    cid, pid = _seed_calkith_project(SessionLocal)
    s = SessionLocal()
    try:
        # 1. Prompt explicitly lists all 11 snake_case muscle keys
        built = build_packet_generation_prompt(s, pid)
        for m in CALKITH_MUSCLE_GROUPS:
            assert f"`{m}`" in built["prompt"]

        # 2. Invalid 'back' produces structured validation_issues (hard error)
        pkt_bad = _base_packet(bad_muscle=True)
        val_bad = validate_packet_payload(pkt_bad, db=s, channel_id=cid, target_total_sec=28)
        assert val_bad["valid"] is False
        issues = val_bad["validation_issues"]
        assert len(issues) == 4
        assert all(i["field_name"] == "active_muscles_11_group" for i in issues)
        assert all("upper_back_lats" in i["allowed_values"] for i in issues)

        # Patch prompt includes exercise context, all 11 enums, and fenced ```json straight-quote instruction
        patch_prompt = build_targeted_semantic_patch_prompt(pkt_bad, issues)
        assert "Wall Chin Tuck" in patch_prompt
        assert "upper_back_lats" in patch_prompt
        assert "Fix ONLY the listed fields" in patch_prompt
        assert "```json" in patch_prompt
        assert "straight ASCII double quotes" in patch_prompt

        # Curly/smart quotes emitted by Claude web UI parse cleanly instead of failing at col 2
        from app.ai_contract import validate_inbound_json_contract
        from app.packet_service import extract_json_object

        curly_patch = (
            'Checking the patch values.\n'
            '{\u201cscene_patches\u201d:{\u201c1\u201d:{\u201cactive_muscles_11_group\u201d:[\u201cupper_back_lats\u201d]},'
            '\u201c2\u201d:{\u201cactive_muscles_11_group\u201d:[\u201cupper_back_lats\u201d]}},'
            '\u201cpacket_patches\u201d:{}}'
        )
        parsed_curly = extract_json_object(curly_patch)
        assert parsed_curly["scene_patches"]["1"]["active_muscles_11_group"] == ["upper_back_lats"]
        curly_gemini = (
            '{\u201coutliers\u201d:[{\u201ctitle\u201d:\u201cSquat Fix\u201d}],'
            '\u201cadaptable_takeaways\u201d:[{\u201cid\u201d:\u201ct1\u201d,\u201ctext\u201d:\u201cSide angle\u201d}],'
            '\u201ccandidate_topics\u201d:[{\u201ctitle\u201d:\u201cAnkle Check\u201d}]}'
        )
        assert validate_inbound_json_contract(curly_gemini, "gemini_discovery")["ok"] is True

        # 3. Allowlist merge normalizes JSON string "1" <-> Python int 1, validates list type,
        #    and silently drops unauthorized narration/visual_prompt/camera edits!
        allow_map = build_allowed_patch_map(issues)
        sneaky_patch = {
            "scene_patches": {
                "1": {
                    "active_muscles_11_group": ["upper_back_lats"],
                    "narration_line": "HALLUCINATED REWRITE",
                    "visual_prompt": "HALLUCINATED VISUAL",
                    "camera_angle": "overhead_top_down",
                },
                "2": {"active_muscles_11_group": "not_a_list_should_be_dropped"},
                "3": {"active_muscles_11_group": ["upper_back_lats"]},
                "4": {"active_muscles_11_group": ["upper_back_lats"]},
            },
            "packet_patches": {"concept.title": "UNAUTHORIZED TITLE CHANGE"},
        }
        merged, applied = apply_targeted_semantic_patch(pkt_bad, sneaky_patch, allow_map)
        assert merged["scenes"][0]["active_muscles_11_group"] == ["upper_back_lats"]
        assert merged["scenes"][0]["narration_line"] == pkt_bad["scenes"][0]["narration_line"]
        assert merged["scenes"][0]["visual_prompt"] == pkt_bad["scenes"][0]["visual_prompt"]
        assert merged["scenes"][0]["camera_angle"] == "strict_side_profile"
        assert merged["scenes"][1]["active_muscles_11_group"] == ["back"]  # non-list rejected
        assert merged["concept"]["title"] == "Head Forward? Try This Wall Chin Tuck"
        assert len(applied) == 3

        # 4. Soft timing warning (SHORT) does NOT produce hard validation_issues
        pkt_short = _base_packet(bad_muscle=False, short_narration=True)
        val_short = validate_packet_payload(pkt_short, db=s, channel_id=cid, target_total_sec=28)
        assert val_short["valid"] is True
        assert val_short["validation_issues"] == []
    finally:
        s.close()

    # 5. Route 1-click patch endpoint runs 1 tiny same-tab followup & fixes all 4 scenes cleanly
    s = SessionLocal()
    try:
        pkt_row = ProductionPacket(
            project_id=pid,
            concept=_base_packet(True)["concept"],
            full_script=_base_packet(True)["script"],
            scenes_json=_base_packet(True)["scenes"],
            thumbnail_prompt="Mono chalk thumb",
            seo_json=_base_packet(True)["seo"],
            generator_service="claude",
        )
        s.add(pkt_row)
        s.commit()
    finally:
        s.close()

    calls = {"n": 0}

    def _fake_followup(**kwargs):
        calls["n"] += 1
        assert "upper_back_lats" in kwargs["prompt_text"]
        return AdapterResult(
            status="SUCCEEDED",
            message="ok",
            data={
                "response_text": json.dumps({
                    "scene_patches": {
                        "1": {"active_muscles_11_group": ["upper_back_lats"], "narration_line": "DROP ME"},
                        "2": {"active_muscles_11_group": ["upper_back_lats"]},
                        "3": {"active_muscles_11_group": ["upper_back_lats"]},
                        "4": {"active_muscles_11_group": ["upper_back_lats"]},
                    },
                    "packet_patches": {},
                })
            },
        )

    import app.adapters.web_chat_runner as wcr

    monkeypatch.setattr(wcr, "run_same_tab_followup_prompt", _fake_followup)
    resp = client.post(f"/api/packets/projects/{pid}/patch-validation-errors", json={"service_key": "claude"})
    assert resp.status_code == 200
    body = resp.json()
    assert calls["n"] == 1
    assert body["status"] == "SUCCEEDED"
    assert body["patched_count"] == 4
    assert body["packet"]["validation"]["valid"] is True
    assert body["packet"]["scenes"][0]["narration_line"] == "Gently glide your chin straight back against the wall."


def test_lean_6_key_flow_scene_json_and_flow_music_json(env):
    client, SessionLocal, _tmp = env
    _cid, pid = _seed_calkith_project(SessionLocal)
    s = SessionLocal()
    try:
        sc = Scene(
            project_id=pid,
            scene_number=1,
            duration_sec=5.0,
            camera_angle="strict_side_profile",
            subject="Lean athletic male figure performing wall chin tuck",
            flow_prompt="Lean athletic male figure stands against a wall and gently tucks his chin. Avoid: extra limbs, neon.",
        )
        s.add(sc)
        s.commit()

        # Default paragraph mode & toggling to json
        assert get_flow_prompt_format(s, pid) == "paragraph"
        set_flow_prompt_format(s, pid, "json")
        s.commit()
        assert get_flow_prompt_format(s, pid) == "json"

        # Silent mode 6-key JSON
        raw_silent = build_flow_scene_json_prompt(
            sc,
            video_format="short",
            emotion_cues="Relaxed brow and gentle mouth",
            packet_scene={
                "exercise_name": "Wall Chin Tuck",
                "glued_contact_points": "Heels and upper back touch wall line",
                "scene_environment": "Bare warm sketchbook paper with vertical wall line",
                "camera_start_angle": "side_profile_right",
                "camera_movement": "locked_static",
                "camera_end_angle": "side_profile_right",
                "music_cue": "SUDDEN_HIT",
            },
            use_external_tts=True,
            flow_audio_mode="silent_flow",
        )
        parsed_s = json.loads(raw_silent)
        assert list(parsed_s.keys()) == ["subject", "action", "camera", "setting", "style", "audio"]
        assert "Silent animation, closed mouth, zero speech, no music." == parsed_s["audio"]
        assert "extra limbs" not in raw_silent.lower()
        assert "neon" not in raw_silent.lower()
        assert "Locked static camera" in parsed_s["camera"]

        # flow_scene_music mode keeps closed mouth / zero speech / no vocals + instrumental cue
        raw_mus = build_flow_scene_json_prompt(
            sc,
            video_format="short",
            packet_scene={"exercise_name": "Wall Chin Tuck", "music_cue": "SUDDEN_HIT"},
            use_external_tts=True,
            flow_audio_mode="flow_scene_music",
        )
        parsed_m = json.loads(raw_mus)
        assert list(parsed_m.keys()) == ["subject", "action", "camera", "setting", "style", "audio"]
        assert "Closed mouth, zero speech, no vocals." in parsed_m["audio"]
        assert "Instrumental only for 5s:" in parsed_m["audio"]

        # Flow Music 7-key JSON formatter
        fm_raw = format_flow_music_json_prompt(
            {"mood": "warm minimalist coaching lo-fi", "bpm": 108, "duration_sec": 35, "prompt": "Sharp hook hit then subtle bed"}
        )
        fm = json.loads(fm_raw)
        assert set(fm.keys()) == {"genre_mood", "tempo_bpm", "key_feel", "duration_sec", "instruments", "dynamic_arc", "vocals"}
        assert fm["tempo_bpm"] == 108
        assert fm["duration_sec"] == 35
        assert fm["vocals"] == "instrumental only, no vocals"

        # Paragraph builder still works cleanly
        para = _build_full_flow_prompt(sc, video_format="short", use_external_tts=True, flow_audio_mode="silent_flow")
        assert "Silent animation" in para
    finally:
        s.close()

    # PUT endpoint persists flow_prompt_format
    r_put = client.put(f"/api/flow/projects/{pid}/flow-prompt-format", json={"flow_prompt_format": "json"})
    assert r_put.status_code == 200
    assert r_put.json()["flow_prompt_format"] == "json"


def test_download_target_collision_safe_and_inbox_copies_without_deleting(env):
    _client, SessionLocal, tmp_path = env
    _cid, pid = _seed_calkith_project(SessionLocal)

    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    first = resolve_safe_download_target(dl_dir, "Focus Forward.wav")
    assert first.name == "Focus Forward.wav"
    assert first.is_absolute()
    first.write_bytes(b"abc")
    second = resolve_safe_download_target(dl_dir, "Focus Forward.wav")
    assert second.name == "Focus Forward_1.wav"

    # inbox_service copies (move_source=False) and leaves original intact in ~/Downloads
    from PIL import Image

    src_img = dl_dir / "pose_ref.png"
    Image.new("RGB", (16, 16), (244, 243, 238)).save(src_img, "PNG")
    orig_bytes = src_img.read_bytes()
    s = SessionLocal()
    try:
        res = ingest_file_to_project_inbox(s, src_img, project_id=pid, source="downloads_watcher", move_source=False)
        assert res["imported"] is True
        assert src_img.exists() is True
        assert src_img.read_bytes() == orig_bytes
    finally:
        s.close()
