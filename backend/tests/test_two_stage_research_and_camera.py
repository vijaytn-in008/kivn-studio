"""Tests for 2-Stage Viral Research Engine, Cinematic Orbital Camera System & Secondary Subject Guardrail."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.base import AdapterResult
from app.api import flow_routes
from app.brain_service import assemble_stage_prompt, get_or_seed_channel_brain
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Asset, Channel, ChannelMemoryEvent, ProductionPacket, Project, Scene
from app.packet_service import build_packet_generation_prompt, validate_packet_payload

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"K" * 160


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_orb.sqlite"))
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


def _seed_channel_with_layouts(SessionLocal, storage_dir: Path) -> int:
    s = SessionLocal()
    try:
        ch = Channel(
            slug="calkith-training",
            name="Calkith Training",
            niche="No-equipment calisthenics",
            brand_voice="Calm and precise.",
        )
        s.add(ch)
        s.commit()
        s.refresh(ch)
        brain = get_or_seed_channel_brain(s, ch.id)

        # Create an existing published project to test Stage 1 exclusion injection
        pub = Project(
            channel_id=ch.id,
            title="Push-Up Hips Sagging Fix",
            format="short",
            stage="PUBLISHED",
        )
        s.add(pub)

        # Add approved front_standing, side_profile, and emotion image refs on disk
        vdir = storage_dir / "channels" / str(ch.id) / "visual_kit"
        vdir.mkdir(parents=True, exist_ok=True)
        slot_map = {}
        for slot in ("front_standing", "side_profile", "three_quarter_back"):
            fp = vdir / f"{slot}.png"
            fp.write_bytes(PNG_BYTES)
            a = Asset(
                channel_id=ch.id,
                asset_uid=f"ASSET-{slot.upper()[:6]}",
                name=f"{slot} Reference",
                asset_type="character_profile",
                file_path=str(fp.relative_to(storage_dir)),
                approval_status="APPROVED",
                reusable=True,
            )
            s.add(a)
            s.flush()
            slot_map[slot] = a.id

        vkit = dict(brain.visual_kit or {})
        vkit["uploaded_slot_assets"] = slot_map
        brain.visual_kit = vkit
        s.commit()
        return ch.id
    finally:
        s.close()


GEMINI_STAGE1_JSON = {
    "research_stage": "gemini_discovery",
    "niche_focus": "no-equipment calisthenics, flexibility, and mobility",
    "outliers": [
        {
            "title": "Deep Squat Heels Lifting? Ankle Drill Fix",
            "title_structure": "Mistake question + drill fix",
            "channel_name": "unverified",
            "url": "unverified",
            "views": "unverified",
            "publish_window": "unverified",
            "topic_exercise": "Knee-to-wall ankle dorsiflexion rock",
            "hook_0_2s": {
                "visual_on_mute": "Close-up heel popping off floor in squat",
                "spoken": "Your heels lift because your ankles stay locked.",
                "on_screen_text": "HEELS LIFTING?",
            },
            "content_delivery": "3 crisp beats",
            "narration_style": "Calm coach with pause before fix",
            "camera_angles": ["front_right_45", "side_profile_right"],
            "camera_movements": ["smooth_orbit_right_45", "slow_push_in"],
            "elevated_music_arc": "SUDDEN_HIT -> SUBTLE_BED -> ELEVATE_SWELL",
            "description_pattern": "Hook + bullets + safety note",
            "meta_information": {"seo_keywords": ["ankle mobility"], "hashtags": ["#mobility"]},
            "video_length_sec": 32,
            "avg_cut_sec": 2.4,
            "other_retention_triggers": ["loop ending"],
        }
    ],
    "adaptable_takeaways": [
        {"id": "tk_1", "text": "Open with mute-readable joint close-up", "tag": "adapt_recommended", "rationale": "Works instantly without audio"}
    ],
    "candidate_topics": [{"title": "Ankle Mobility Knee-to-Wall Fix"}],
}

CHATGPT_STAGE2_JSON = {
    "research_stage": "chatgpt_validated",
    "validated_patterns": [
        {
            "id": "vp_1",
            "text": "Orbit 45° from front_right_45 to side_profile_right on squat depth checks",
            "retention_score": 9,
            "flow_render_feasibility": "high",
            "verdict": "APPROVE",
            "reason": "Shows knee track and heel contact in one smooth clip",
        },
        {
            "id": "vp_2",
            "text": "3D floating x-ray glowing neon skeleton spin",
            "retention_score": 6,
            "flow_render_feasibility": "low",
            "verdict": "REJECT",
            "reason": "Conflicts with monochrome paper sketch aesthetic",
        },
    ],
    "validated_topics": [
        {
            "title": "Deep Squat Heels Lifting? 30s Ankle Fix",
            "topic_exercise": "Knee-to-wall ankle dorsiflexion rock",
            "retention_score": 9,
            "flow_render_feasibility": "high",
            "verdict": "APPROVE",
            "hook_visual": "Heel pops off floor while knee stays stiff",
            "hook_spoken": "Heels lifting in your squat? Fix your ankles.",
            "hook_text": "HEELS LIFTING?",
            "narration_cadence": "HOOK_PUNCH -> SLOW_TEACH -> BREAKTHROUGH_LIFT -> WARM_CLOSE",
            "camera_plan": [
                {
                    "scene_number": 1,
                    "camera_start_angle": "front_right_45",
                    "camera_movement": "smooth_orbit_right_45",
                    "camera_end_angle": "side_profile_right",
                    "camera_speed": "very_slow_steady",
                }
            ],
            "elevated_music_arc": "SUDDEN_HIT hook -> SUBTLE_BED cues -> MUTE_DROP -> ELEVATE_SWELL",
            "subject_emotions": ["frustration", "surprised", "little_happy"],
            "props_in_scene": [],
            "description_template": "Your heels lift because your ankles lack range. Try this knee-to-wall drill.\n\n- Heel stays flat\n- Knee tracks over middle toes\n\nStop if you feel joint pain.",
            "seo_keywords": ["ankle mobility", "squat heels lift"],
            "hashtags": ["#mobility", "#calisthenics", "#squatform"],
            "pinned_comment_question": "Does your left or right ankle feel tighter?",
        }
    ],
}


def test_two_stage_research_exclusion_review_only_and_promote(env):
    client, SessionLocal, storage_dir = env
    cid = _seed_channel_with_layouts(SessionLocal, storage_dir)

    # Stage 1: Gemini prompt injects published project title as exclusion + orbital camera format
    s1 = client.post(f"/api/brain/channels/{cid}/research-sessions/gemini-prompt", json={})
    assert s1.status_code == 201
    sess_id = s1.json()["id"]
    gp = s1.json()["gemini_prompt"]
    assert "Push-Up Hips Sagging Fix" in gp
    assert "camera_start_angle" in gp
    assert "unverified" in gp

    # Save Gemini JSON -> auto-builds Stage 2 ChatGPT Validator prompt
    s1_save = client.post(
        f"/api/brain/channels/{cid}/research-sessions/save-gemini",
        json={"session_id": sess_id, "raw_json": json.dumps(GEMINI_STAGE1_JSON)},
    )
    assert s1_save.status_code == 200
    assert "retention_score" in s1_save.json()["chatgpt_prompt"]
    assert "flow_render_feasibility" in s1_save.json()["chatgpt_prompt"]

    # Stage 2: ChatGPT validation saves REVIEW_ONLY and NEVER overwrites Channel Brain
    s2 = client.post(
        f"/api/brain/channels/{cid}/research-sessions/{sess_id}/save-chatgpt",
        json={"raw_json": json.dumps(CHATGPT_STAGE2_JSON)},
    )
    assert s2.status_code == 200
    assert s2.json()["push_status"] == "REVIEW_ONLY"
    s = SessionLocal()
    try:
        assert s.query(ChannelMemoryEvent).filter_by(channel_id=cid, event_type="research_note").count() == 0
    finally:
        s.close()

    # Selective Push: ONLY checked pattern lands in Channel Brain
    push = client.post(
        f"/api/brain/channels/{cid}/research-sessions/{sess_id}/push-selected",
        json={"selected_patterns": [CHATGPT_STAGE2_JSON["validated_patterns"][0]]},
    )
    assert push.status_code == 200
    assert push.json()["added_count"] == 1
    assert any("Orbit 45°" in r["text"] for r in push.json()["researched_pattern_rules"])
    assert not any("neon skeleton" in r["text"] for r in push.json()["researched_pattern_rules"])

    # Promote validated topic -> pre-fills ProductionPacket + Claude prompt + blocks duplicates
    pr = client.post(
        f"/api/brain/channels/{cid}/research-sessions/{sess_id}/promote-topic",
        json={"topic_index": 0},
    )
    assert pr.status_code == 201, pr.text
    pid = pr.json()["project_id"]
    assert pr.json()["validated_research"]["elevated_music_arc"].startswith("SUDDEN_HIT")
    assert pr.json()["seo"]["hashtags"] == ["#mobility", "#calisthenics", "#squatform"]

    dup = client.post(
        f"/api/brain/channels/{cid}/research-sessions/{sess_id}/promote-topic",
        json={"topic_index": 0},
    )
    assert dup.status_code == 409

    # Verify promoted Claude packet prompt includes orbital rules, placement rules & validated research
    s = SessionLocal()
    try:
        pkt_prompt = build_packet_generation_prompt(s, pid)["prompt"]
        assert "Pre-Validated Research Plan" in pkt_prompt
        assert "camera_start_angle" in pkt_prompt
        assert "smooth_orbit_right_45" in pkt_prompt
        assert "secondary_subject" in pkt_prompt
        assert "ankle mobility" in pkt_prompt.lower()
    finally:
        s.close()


def test_orbital_camera_guards_universal_claude_prompts_dual_refs_and_secondary_guardrail(env, monkeypatch):
    client, SessionLocal, storage_dir = env
    cid = _seed_channel_with_layouts(SessionLocal, storage_dir)

    s = SessionLocal()
    try:
        # Universal Claude prompt rules appear on manual project too!
        st_prompt = assemble_stage_prompt(s, channel_id=cid, stage="script", topic="Manual Push-Up")
        assert "camera_start_angle" in st_prompt["prompt"]
        assert "smooth_orbit_right_45" in st_prompt["prompt"]
        assert "secondary_subject" in st_prompt["prompt"]
        assert "forbidden_movements" in st_prompt["prompt"]

        # 1) Orbit > 90° MUST fail validation; 2) orbit start == end warns; 3) 4 scenes single angle & locked_static warns
        bad = validate_packet_payload(
            {
                "scenes": [
                    {
                        "scene_number": i,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "camera_start_angle": "side_profile_right",
                        "camera_end_angle": "side_profile_right",
                        "camera_movement": "smooth_orbit_left_180" if i == 1 else ("smooth_orbit_right_45" if i == 2 else "locked_static"),
                        "emotion_state": "frustration",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["chest_pectorals"],
                        "start_position": "High plank",
                        "end_position": "Bottom hold",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Keep your body rigid like a board.",
                    }
                    for i in range(1, 5)
                ]
            },
            db=s,
            channel_id=cid,
        )
        assert any("exceeds 90°" in e for e in bad["errors"])
        assert any("should set a different `camera_end_angle`" in w for w in bad["warnings"])

        mono = validate_packet_payload(
            {
                "scenes": [
                    {
                        "scene_number": i,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "camera_start_angle": "side_profile_right",
                        "camera_end_angle": "side_profile_right",
                        "camera_movement": "locked_static",
                        "emotion_state": "little_happy",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["chest_pectorals"],
                        "start_position": "High plank",
                        "end_position": "Top hold",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Lower slowly and lock the core.",
                    }
                    for i in range(1, 5)
                ]
            },
            db=s,
            channel_id=cid,
        )
        assert any("1 repeated angle" in w for w in mono["warnings"])
        assert any("zero camera movement variety" in w for w in mono["warnings"])

        # Dual-layout Flow auto-pairing (front_standing + side_profile) + Anti-Ugly secondary subject + sanitization
        proj = Project(channel_id=cid, title="Orbital Push-Up Check", format="short", stage="FLOW_QUEUED")
        s.add(proj)
        s.commit()
        s.refresh(proj)
        s.add(
            ProductionPacket(
                project_id=proj.id,
                scenes_json=[
                    {
                        "scene_number": 1,
                        "camera_start_angle": "front_right_45",
                        "camera_movement": "smooth_orbit_right_45",
                        "camera_end_angle": "side_profile_right",
                        "camera_speed": "very_slow_steady",
                        "exercise_name": "Floor Push-Up",
                        "head_and_neck_placement": "Neck neutral, gaze slightly ahead",
                        "emotion_state": "frustration",
                        "emotion_intensity": "moderate",
                        "props_in_scene": [],
                        "secondary_subject": {
                            "type": "ghosted_pose_comparison",
                            "description": "Faint ghost showing sagging hips vs braced line",
                            "placement": "subtle background layer behind main figure",
                        },
                    }
                ],
            )
        )
        sc = Scene(
            project_id=proj.id,
            scene_number=1,
            duration_sec=5.0,
            flow_prompt="Sketch athlete on #F4F3EE with 2H pencil framing lines.",
        )
        s.add(sc)
        s.commit()
        s.refresh(sc)
        sc_id = sc.id
    finally:
        s.close()

    captured: list[dict] = []

    def fake_submit(**kwargs):
        captured.append(kwargs)
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    monkeypatch.setattr(flow_routes, "submit_scene_prompt", fake_submit)
    res = client.post(f"/api/flow/scenes/{sc_id}/prepare-in-flow", json={})
    assert res.status_code == 200, res.text
    assert len(captured) == 1
    sent_refs = captured[0]["reference_image_paths"]
    assert len(sent_refs) == 2
    assert any("front_standing.png" in r for r in sent_refs)
    assert any("side_profile.png" in r for r in sent_refs)

    sent_prompt = captured[0]["prompt_text"]
    assert "Smooth steady camera orbit right 45 from front right 45 to side profile right" in sent_prompt
    assert "while the subject stays anchored in place." in sent_prompt
    assert "Clean minimalist ghosted pose comparison:" in sent_prompt
    assert "gimbal" not in sent_prompt.lower()
    assert "whip pans" not in sent_prompt.lower()
    assert "creepy" not in sent_prompt.lower()
    assert "#F4F3EE" not in sent_prompt
    assert not re.search(r"\b(2H|6B|HB|4B)\b", sent_prompt)
    assert "clean blank margins" in sent_prompt.lower()


def test_run_chained_gemini_then_chatgpt_autofeeds_validator_and_stays_review_only(env, monkeypatch):
    import app.adapters.chatgpt.adapter as gpt_adp
    import app.adapters.gemini.adapter as gem_adp

    client, SessionLocal, storage_dir = env
    cid = _seed_channel_with_layouts(SessionLocal, storage_dir)

    seen_calls: list[tuple[str, str]] = []

    def fake_gemini(prompt_text, account_key=None, reference_image_paths=None, expected_stage_contract=None):
        seen_calls.append(("gemini", prompt_text))
        return AdapterResult(
            status="SUCCEEDED",
            message="ok",
            data={"response_text": json.dumps(GEMINI_STAGE1_JSON)},
        )

    def fake_chatgpt(prompt_text, account_key=None, reference_image_paths=None, expected_stage_contract=None):
        seen_calls.append(("chatgpt", prompt_text))
        return AdapterResult(
            status="SUCCEEDED",
            message="ok",
            data={"response_text": json.dumps(CHATGPT_STAGE2_JSON)},
        )

    monkeypatch.setattr(gem_adp, "run_prompt", fake_gemini)
    monkeypatch.setattr(gpt_adp, "run_prompt", fake_chatgpt)

    res = client.post(
        f"/api/brain/channels/{cid}/research-sessions/run-chained",
        json={"focus_hint": "Beginner ankle & squat mobility"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "SUCCEEDED"
    assert body["stage_reached"] == "chatgpt"
    assert len(seen_calls) == 2
    assert seen_calls[0][0] == "gemini"
    assert "Beginner ankle & squat mobility" in seen_calls[0][1]
    assert seen_calls[1][0] == "chatgpt"
    assert "Deep Squat Heels Lifting? Ankle Drill Fix" in seen_calls[1][1]

    sess = body["session"]
    assert sess["push_status"] == "REVIEW_ONLY"
    assert len(sess["chatgpt_validated_json"]["validated_topics"]) == 1

    # Channel Brain MUST stay completely untouched
    s = SessionLocal()
    try:
        assert s.query(ChannelMemoryEvent).filter_by(channel_id=cid, event_type="research_note").count() == 0
    finally:
        s.close()


def test_shared_account_custom_gemini_prompt_passthrough_and_3d_orbital_directions(env, monkeypatch):
    import app.adapters.chatgpt.adapter as gpt_adp
    import app.adapters.gemini.adapter as gem_adp

    client, SessionLocal, storage_dir = env
    cid = _seed_channel_with_layouts(SessionLocal, storage_dir)

    seen_accts: list[tuple[str, str | None, str]] = []

    def fake_gemini(prompt_text, account_key=None, reference_image_paths=None, expected_stage_contract=None):
        seen_accts.append(("gemini", account_key, prompt_text))
        return AdapterResult(status="SUCCEEDED", message="ok", data={"response_text": json.dumps(GEMINI_STAGE1_JSON)})

    def fake_chatgpt(prompt_text, account_key=None, reference_image_paths=None, expected_stage_contract=None):
        seen_accts.append(("chatgpt", account_key, prompt_text))
        return AdapterResult(status="SUCCEEDED", message="ok", data={"response_text": json.dumps(CHATGPT_STAGE2_JSON)})

    monkeypatch.setattr(gem_adp, "run_prompt", fake_gemini)
    monkeypatch.setattr(gpt_adp, "run_prompt", fake_chatgpt)

    custom_prompt = "Role: Competitor Analyst. Output Mode: STRICT VALID JSON ONLY. Analyze calisthenics mobility Shorts."
    res = client.post(
        f"/api/brain/channels/{cid}/research-sessions/run-chained",
        json={"focus_hint": custom_prompt, "raw_custom_prompt": True, "gemini_account_key": "primary"},
    )
    assert res.status_code == 200, res.text
    assert seen_accts[0][1] == "primary"
    assert seen_accts[1][1] == "primary"
    assert "You are a **Viral YouTube Shorts Competitor Researcher**" not in seen_accts[0][2]
    assert custom_prompt in seen_accts[0][2]

    # Verify top-to-down, bottom-to-top, and diagonal 3D orbital directions validate cleanly
    s = SessionLocal()
    try:
        res_v = validate_packet_payload(
            {
                "scenes": [
                    {
                        "scene_number": 1,
                        "source_type": "google_flow",
                        "camera_angle": "overhead_top_down",
                        "camera_start_angle": "overhead_top_down",
                        "camera_movement": "smooth_arc_top_to_down_90",
                        "camera_end_angle": "ground_floor_level",
                        "emotion_state": "frustration",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["chest_pectorals"],
                        "start_position": "High plank",
                        "end_position": "Bottom hold",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Keep your elbows tucked softly.",
                    },
                    {
                        "scene_number": 2,
                        "source_type": "google_flow",
                        "camera_angle": "front_symmetrical",
                        "camera_start_angle": "low_angle_up",
                        "camera_movement": "smooth_diagonal_orbit_up_right",
                        "camera_end_angle": "high_angle_down",
                        "emotion_state": "little_happy",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["triceps"],
                        "start_position": "Bottom hold",
                        "end_position": "Lockout top",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Press tall through both palms.",
                    },
                    {
                        "scene_number": 3,
                        "source_type": "google_flow",
                        "camera_angle": "strict_side_profile",
                        "camera_start_angle": "side_profile_left",
                        "camera_movement": "crane_up",
                        "camera_end_angle": "high_angle_down",
                        "emotion_state": "relaxed_relief",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["core_abs"],
                        "start_position": "High plank",
                        "end_position": "Stable hold",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Brace your core tight throughout.",
                    },
                    {
                        "scene_number": 4,
                        "source_type": "google_flow",
                        "camera_angle": "three_quarter_back",
                        "camera_start_angle": "back_left_45",
                        "camera_movement": "smooth_arc_bottom_to_top_45",
                        "camera_end_angle": "back_view",
                        "emotion_state": "excitement",
                        "props_in_scene": [],
                        "active_muscles_11_group": ["upper_back"],
                        "start_position": "High plank",
                        "end_position": "Clean lockout",
                        "tempo_cue": "2-1-1 TEMPO",
                        "target_duration_sec": 7,
                        "narration_line": "Nice work controlling every inch.",
                    },
                ]
            },
            db=s,
            channel_id=cid,
        )
        assert not any("orbit" in e.lower() or "camera_movement" in e.lower() for e in res_v["errors"])
    finally:
        s.close()
