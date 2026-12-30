"""Tests for Fix 1 (Non-Destructive Emotions Pack + Claude/Flow Integration) & Fix 2 (Dedup + Research Exclusion + Delete)."""
from __future__ import annotations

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
from app.api import brain_routes, flow_routes
from app.brain_service import (
    DEFAULT_CALKITH_EMOTIONS,
    assemble_stage_prompt,
    format_emotion_flow_cues,
    get_or_seed_channel_brain,
    normalize_project_title,
)
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Asset, Channel, ContentIdea, ProductionPacket, Project, Scene
from app.packet_service import validate_packet_payload


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test.sqlite"))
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
    db = TestSession()
    calkith = Channel(slug="calkith-training", name="Calkith Training", niche="No-equipment calisthenics")
    other = Channel(slug="cooking-lab", name="Cooking Lab", niche="Home cooking")
    db.add_all([calkith, other])
    db.commit()
    db.refresh(calkith)
    db.refresh(other)

    # Seed approved front_standing asset for Calkith
    img_path = settings.data_dir / "channels" / str(calkith.id) / "visual_kit" / "front_standing.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 120)
    front_asset = Asset(
        channel_id=calkith.id,
        asset_uid="ASSET-FRNT-TEST01",
        name="Calkith Front Standing",
        asset_type="character_profile",
        description="front_standing master anchor",
        file_path=str(img_path.relative_to(settings.data_dir)),
        approval_status="APPROVED",
        reusable=True,
    )
    db.add(front_asset)
    db.commit()
    db.refresh(front_asset)

    brain = get_or_seed_channel_brain(db, calkith.id)
    vk = dict(brain.visual_kit or {})
    vk["uploaded_slot_assets"] = {"front_standing": front_asset.id}
    vk["custom_marker"] = "DO_NOT_TOUCH"
    brain.visual_kit = vk
    db.commit()

    yield db, calkith, other, front_asset, tmp_path
    app.dependency_overrides.pop(app_db.get_db, None)
    db.close()
    eng.dispose()


def test_10_emotions_seeded_nondestructively_and_scoped(env):
    db, calkith, other, front_asset, _tmp = env
    client = TestClient(app)

    res_c = client.get(f"/api/brain/channels/{calkith.id}")
    assert res_c.status_code == 200
    data_c = res_c.json()
    emotions = data_c["emotions"]
    assert len(emotions) == 10
    expected_keys = {
        "angry", "sad", "grief", "relaxed_relief", "high_dopamine",
        "frustration", "tired", "little_happy", "surprised", "excitement",
    }
    assert {e["emotion_key"] for e in emotions} == expected_keys
    # Plain English generation prompts — zero #HEX strings
    for e in emotions:
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", e["generation_prompt"])
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", e["facial_cues"])
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", e["body_cues"])

    # Existing Visual Kit & uploaded front_standing untouched
    assert data_c["visual_kit"]["custom_marker"] == "DO_NOT_TOUCH"
    assert data_c["visual_kit"]["uploaded_slot_assets"]["front_standing"] == front_asset.id

    # Zero cross-channel leakage on Cooking Lab
    res_o = client.get(f"/api/brain/channels/{other.id}")
    assert res_o.status_code == 200
    assert res_o.json()["emotions"] == []


def test_emotion_upload_approve_generate_and_flow_injection(env, monkeypatch):
    db, calkith, _other, front_asset, _tmp = env
    client = TestClient(app)

    # Upload an expression portrait for 'frustration'
    up = client.post(
        f"/api/brain/channels/{calkith.id}/emotions/frustration/upload",
        files={"file": ("frustrated.png", b"\x89PNG\r\n\x1a\n" + b"1" * 160, "image/png")},
    )
    assert up.status_code == 200, up.text
    emo = next(e for e in up.json()["emotions"] if e["emotion_key"] == "frustration")
    assert emo["url"].startswith("/api/visual/assets/")
    assert emo["status"] == "PENDING"

    # Approve emotion card
    ap = client.post(f"/api/brain/channels/{calkith.id}/emotions/frustration/approve")
    assert ap.status_code == 200
    emo_ok = next(e for e in ap.json()["emotions"] if e["emotion_key"] == "frustration")
    assert emo_ok["status"] == "APPROVED"

    # Generate emotion via ChatGPT Images (0 cr) auto-attaches front_standing ref
    seen_img_calls: list[dict] = []
    import app.adapters.image_gen.adapter as img_adp

    def fake_img(**kwargs):
        seen_img_calls.append(kwargs)
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    monkeypatch.setattr(img_adp, "prepare_image_engine_in_browser", fake_img)
    gen = client.post(f"/api/brain/channels/{calkith.id}/emotions/angry/generate")
    assert gen.status_code == 200, gen.text
    assert gen.json()["attached_refs"]
    assert "front_standing.png" in gen.json()["attached_refs"][0]
    assert seen_img_calls[0]["engine_key"] == "chatgpt_image"

    # Packet validation requires emotion_state when channel has emotions
    bad_pkt = {
        "concept": {"title": "Wall Push-Up Fix", "hook": "Struggling with wall push-ups?"},
        "scenes": [
            {
                "scene_number": i,
                "source_type": "google_flow",
                "camera_angle": "strict_side_profile",
                "active_muscles_11_group": ["chest_pectorals"],
                "start_position": "Hands on wall",
                "end_position": "Chest near wall",
                "tempo_cue": "2-1-1 TEMPO",
                "target_duration_sec": 7,
                "narration_line": "Keep your ribs braced and lower slowly.",
            }
            for i in range(1, 5)
        ],
    }
    res_bad = validate_packet_payload(bad_pkt, db=db, channel_id=calkith.id)
    assert any("missing required `emotion_state`" in err for err in res_bad["errors"])

    # Valid emotion_state passes cleanly
    for sc in bad_pkt["scenes"]:
        sc["emotion_state"] = "frustration"
        sc["emotion_intensity"] = "intense"
        sc["props_in_scene"] = []
    res_good = validate_packet_payload(bad_pkt, db=db, channel_id=calkith.id)
    assert not any("emotion_state" in err for err in res_good["errors"])

    # Prompt assembler includes emotion keys
    ap_res = assemble_stage_prompt(db, channel_id=calkith.id, stage="script", topic="Wall Push-Up")
    assert "frustration" in ap_res["prompt"]
    assert "high_dopamine" in ap_res["prompt"]

    # Flow prepare injects plain-English facial/body cues AND approved emotion portrait
    proj = Project(channel_id=calkith.id, title="Wall Push-Up Emotions", format="short", stage="FLOW_QUEUED")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pkt_row = ProductionPacket(project_id=proj.id, scenes_json=bad_pkt["scenes"])
    sc1 = Scene(
        project_id=proj.id,
        scene_number=1,
        duration_sec=7.0,
        flow_prompt="Strict side profile wall push-up check",
        camera_angle="strict_side_profile",
    )
    db.add_all([pkt_row, sc1])
    db.commit()
    db.refresh(sc1)

    seen_flow: list[dict] = []

    def fake_flow(**kwargs):
        seen_flow.append(kwargs)
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    monkeypatch.setattr(flow_routes, "submit_scene_prompt", fake_flow)
    fr = client.post(f"/api/flow/scenes/{sc1.id}/prepare-in-flow", json={})
    assert fr.status_code == 200, fr.text
    sent_prompt = seen_flow[0]["prompt_text"]
    assert "knotted brows" in sent_prompt.lower()
    assert "Strong, unmistakable high-intensity expression" in sent_prompt
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", sent_prompt.split("Character Expression")[1].split("\n")[0])
    assert any("frustration" in p for p in seen_flow[0]["reference_image_paths"])


def test_duplicate_project_blocking_research_exclusion_and_safe_delete(env):
    db, calkith, _other, _front, _tmp = env
    client = TestClient(app)

    assert normalize_project_title("Push-Up Hips Sagging?!  Fix Your Line!") == "push up hips sagging fix your line"

    # Create first project (mark PUBLISHED)
    p1 = client.post(
        "/api/projects",
        json={"channel_id": calkith.id, "title": "Push-Up Hips Sagging? Fix Your Body Line", "format": "short"},
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]
    proj1 = db.query(Project).filter_by(id=p1_id).first()
    proj1.stage = "PUBLISHED"
    db.commit()

    # Duplicate normalized title via POST /api/projects -> 409 DUPLICATE_PROJECT
    dup = client.post(
        "/api/projects",
        json={"channel_id": calkith.id, "title": "push-up hips sagging fix your body line!", "format": "short"},
    )
    assert dup.status_code == 409
    assert dup.json()["detail"]["code"] == "DUPLICATE_PROJECT"
    assert dup.json()["detail"]["existing_project_id"] == p1_id

    # Research quick-prompt explicitly injects ALREADY COVERED / PUBLISHED exclusion list
    qp = client.post(
        "/api/intelligence/research/quick-prompt",
        json={"channel_id": calkith.id, "topic": "Beginner push-up mistakes", "mode": "viral_and_competitor", "idea_count": 5},
    )
    assert qp.status_code == 200
    assert "ALREADY COVERED / PUBLISHED" in qp.json()["prompt"]
    assert "Push-Up Hips Sagging? Fix Your Body Line" in qp.json()["prompt"]

    # Creative Director batch import rejects already-published topic & accepts brand-new one
    imp = client.post(
        "/api/intelligence/creative-director/import",
        json={
            "channel_id": calkith.id,
            "raw_json": """{
              "concepts": [
                {"title": "Push-Up Hips Sagging? Fix Your Body Line!", "hook": "Stop hips dropping"},
                {"title": "Dead Hang Grip Slipping? Chalk-Free Fix", "hook": "Stop slipping off the bar"}
              ],
              "recommended_title": "Dead Hang Grip Slipping? Chalk-Free Fix"
            }""",
        },
    )
    assert imp.status_code == 201, imp.text
    assert imp.json()["imported_count"] == 1
    assert imp.json()["skipped_duplicate_count"] == 1
    new_idea_id = imp.json()["ideas"][0]["id"]

    # Promote idea once -> succeeds; second click -> 409 DUPLICATE_PROJECT
    pr1 = client.post(f"/api/intelligence/ideas/{new_idea_id}/promote")
    assert pr1.status_code == 201
    p2_id = pr1.json()["project_id"]
    pr2 = client.post(f"/api/intelligence/ideas/{new_idea_id}/promote")
    assert pr2.status_code == 409
    assert pr2.json()["detail"]["code"] == "DUPLICATE_PROJECT"
    assert pr2.json()["detail"]["existing_project_id"] == p2_id

    # list_ideas exposes existing_project_id for UI button swap
    ideas = client.get(f"/api/ideas?channel_id={calkith.id}").json()
    matched_idea = next(i for i in ideas if i["id"] == new_idea_id)
    assert matched_idea["existing_project_id"] == p2_id

    # Viral research promote-to-gate1 rejects duplicate title -> 409 DUPLICATE_PROJECT
    vp = client.post(
        f"/api/brain/channels/{calkith.id}/viral-research/promote-to-gate1",
        json={"title": "Push-Up Hips Sagging? Fix Your Body Line", "hook": "Sag fix"},
    )
    assert vp.status_code == 409
    assert vp.json()["detail"]["code"] == "DUPLICATE_PROJECT"

    # Safe DELETE /api/projects/{id} deletes Project #2 cleanly
    dl = client.delete(f"/api/projects/{p2_id}")
    assert dl.status_code == 200
    assert dl.json()["deleted_project_id"] == p2_id
    assert client.get(f"/api/projects/{p2_id}").status_code == 404
