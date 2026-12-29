"""Tests for Multi-Prop Library & Smart Prop-Selection Engine."""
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
from app.api import flow_routes
from app.brain_service import assemble_stage_prompt, get_or_seed_channel_brain
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Asset, Channel, ProductionPacket, Project, Scene
from app.packet_service import validate_packet_payload

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"P" * 180


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_props.sqlite"))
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
    tren = Channel(slug="tren-anime", name="Tren", niche="Anime series")
    db.add_all([calkith, tren])
    db.commit()
    db.refresh(calkith)
    db.refresh(tren)

    # Approved front_standing asset + emotion asset so we can test max-3 priority order
    vk_dir = settings.data_dir / "channels" / str(calkith.id) / "visual_kit"
    vk_dir.mkdir(parents=True, exist_ok=True)
    char_p = vk_dir / "front_standing.png"
    char_p.write_bytes(PNG_BYTES)
    char_asset = Asset(
        channel_id=calkith.id,
        asset_uid="ASSET-CHAR-P01",
        name="Calkith Front Standing",
        asset_type="character_profile",
        description="front_standing master anchor",
        file_path=str(char_p.relative_to(settings.data_dir)),
        approval_status="APPROVED",
        reusable=True,
    )
    db.add(char_asset)
    db.commit()
    db.refresh(char_asset)

    brain = get_or_seed_channel_brain(db, calkith.id)
    vk = dict(brain.visual_kit or {})
    vk["uploaded_slot_assets"] = {"front_standing": char_asset.id}
    vk["custom_marker"] = "KEEP_INTACT"
    brain.visual_kit = vk
    db.commit()

    yield db, calkith, tren, char_asset, tmp_path
    app.dependency_overrides.pop(app_db.get_db, None)
    db.close()
    eng.dispose()


def test_5_starter_props_seeded_nondestructively_and_isolated(env):
    db, calkith, tren, char_asset, _tmp = env
    client = TestClient(app)

    r_cal = client.get(f"/api/brain/channels/{calkith.id}")
    assert r_cal.status_code == 200
    body = r_cal.json()
    props = body["props_library"]
    expected = {"rectangular_chair", "bath_towel", "sports_ball", "pullup_bar", "concrete_house_slab"}
    assert {p["prop_key"] for p in props} == expected

    # All prompts & descriptions are plain English (zero #HEX codes)
    for p in props:
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", p["visual_description"])
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", p["interaction_physics"])
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", p["generation_prompt"])
    slab = next(p for p in props if p["prop_key"] == "concrete_house_slab")
    assert "safety" in slab["when_to_use"].lower() and "structural concrete" in slab["when_to_use"].lower()

    # Non-destructive check: Visual Kit & 10 Emotions remain untouched
    assert body["visual_kit"]["custom_marker"] == "KEEP_INTACT"
    assert body["visual_kit"]["uploaded_slot_assets"]["front_standing"] == char_asset.id
    assert len(body["emotions"]) == 10

    # Strict channel_id isolation on Tren
    r_tren = client.get(f"/api/brain/channels/{tren.id}")
    assert r_tren.status_code == 200
    assert r_tren.json()["props_library"] == []


def test_crud_batch_upload_generate_and_smart_validation(env, monkeypatch):
    db, calkith, _tren, _char, _tmp = env
    client = TestClient(app)

    # Batch upload 1 existing prop (rectangular_chair.png) + 1 new custom prop (yoga_block.png)
    bu = client.post(
        f"/api/brain/channels/{calkith.id}/props/batch-upload",
        files=[
            ("files", ("rectangular_chair.png", PNG_BYTES, "image/png")),
            ("files", ("yoga_block.png", PNG_BYTES, "image/png")),
        ],
    )
    assert bu.status_code == 200, bu.text
    assert "rectangular_chair" in bu.json()["updated_keys"]
    assert "yoga_block" in bu.json()["created_keys"]

    # Approve rectangular_chair
    ap = client.post(f"/api/brain/channels/{calkith.id}/props/rectangular_chair/approve")
    assert ap.status_code == 200
    chair = next(p for p in ap.json()["props_library"] if p["prop_key"] == "rectangular_chair")
    assert chair["status"] == "APPROVED" and chair["url"].startswith("/api/visual/assets/")

    # Deactivate bath_towel
    deact = client.put(f"/api/brain/channels/{calkith.id}/props/bath_towel", json={"is_active": False})
    assert deact.status_code == 200

    # ChatGPT Images (0 cr) prop generate uses auto_send=True
    import app.adapters.image_gen.adapter as img_adp
    seen_img: list[dict] = []

    def fake_img(**kwargs):
        seen_img.append(kwargs)
        return AdapterResult(status="SUCCEEDED", pause_reason="SENT_AWAITING_IMAGE", message="sent", data={"sent": True})

    monkeypatch.setattr(img_adp, "prepare_image_engine_in_browser", fake_img)
    gen = client.post(f"/api/brain/channels/{calkith.id}/props/rectangular_chair/generate")
    assert gen.status_code == 200 and gen.json()["sent"] is True
    assert seen_img[0]["engine_key"] == "chatgpt_image"
    assert seen_img[0]["auto_send"] is True

    # Prompt compiler injects active props & smart rules (and omits inactive bath_towel)
    db.expire_all()
    ap_script = assemble_stage_prompt(db, channel_id=calkith.id, stage="script", topic="Incline Push-Up")
    assert "rectangular_chair" in ap_script["prompt"]
    assert "bath_towel" not in ap_script["prompt"]
    assert "DEFAULT `props_in_scene` to `[]`" in ap_script["prompt"]

    # Validation checks: missing props_in_scene -> error; unknown/inactive -> errors; no image -> warning
    def _base_scenes(props_val):
        return [
            {
                "scene_number": i,
                "source_type": "google_flow",
                "camera_angle": "strict_side_profile",
                "emotion_state": "frustration",
                "emotion_intensity": "moderate",
                "active_muscles_11_group": ["chest_pectorals"],
                "start_position": "High plank",
                "end_position": "Chest lowered",
                "tempo_cue": "2-1-1 TEMPO",
                "target_duration_sec": 7,
                "narration_line": "Keep ribs braced and lower slowly.",
                **({"props_in_scene": props_val} if props_val is not None else {}),
            }
            for i in range(1, 5)
        ]

    r_missing = validate_packet_payload({"scenes": _base_scenes(None)}, db=db, channel_id=calkith.id)
    assert any("missing required `props_in_scene`" in e for e in r_missing["errors"])

    r_bad = validate_packet_payload({"scenes": _base_scenes(["unknown_bar", "bath_towel"])}, db=db, channel_id=calkith.id)
    assert any("unknown prop 'unknown_bar'" in e for e in r_bad["errors"])
    assert any("inactive prop 'bath_towel'" in e for e in r_bad["errors"])

    r_no_img = validate_packet_payload({"scenes": _base_scenes(["sports_ball"])}, db=db, channel_id=calkith.id)
    assert not any("props_in_scene" in e or "prop" in e for e in r_no_img["errors"])
    assert any("sports_ball" in w and "no uploaded reference image" in w for w in r_no_img["warnings"])

    r_empty = validate_packet_payload({"scenes": _base_scenes([])}, db=db, channel_id=calkith.id)
    assert not any("prop" in e for e in r_empty["errors"])


def test_flow_empty_prop_floor_and_max_3_reference_priority(env, monkeypatch):
    db, calkith, _tren, _char, _tmp = env
    client = TestClient(app)

    # Upload & approve rectangular_chair + sports_ball + frustration emotion
    for pk in ("rectangular_chair", "sports_ball"):
        client.post(f"/api/brain/channels/{calkith.id}/props/{pk}/upload", files={"file": (f"{pk}.png", PNG_BYTES, "image/png")})
        client.post(f"/api/brain/channels/{calkith.id}/props/{pk}/approve")
    client.post(f"/api/brain/channels/{calkith.id}/emotions/frustration/upload", files={"file": ("frustration.png", PNG_BYTES, "image/png")})
    client.post(f"/api/brain/channels/{calkith.id}/emotions/frustration/approve")

    proj = Project(channel_id=calkith.id, title="Prop Priority Check", format="short", stage="FLOW_QUEUED")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pkt = ProductionPacket(
        project_id=proj.id,
        scenes_json=[
            {
                "scene_number": 1,
                "character_layout_ref": "front_standing",
                "emotion_state": "frustration",
                "emotion_intensity": "moderate",
                "props_in_scene": [],
            },
            {
                "scene_number": 2,
                "character_layout_ref": "front_standing",
                "emotion_state": "frustration",
                "emotion_intensity": "moderate",
                "props_in_scene": ["rectangular_chair", "sports_ball"],
            },
        ],
    )
    sc1 = Scene(project_id=proj.id, scene_number=1, duration_sec=5.0, flow_prompt="Pure floor plank", camera_angle="front_symmetrical")
    sc2 = Scene(project_id=proj.id, scene_number=2, duration_sec=5.0, flow_prompt="Incline chair push-up", camera_angle="strict_side_profile")
    db.add_all([pkt, sc1, sc2])
    db.commit()
    db.refresh(sc1)
    db.refresh(sc2)

    seen: list[dict] = []

    def fake_flow(**kwargs):
        seen.append(kwargs)
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    monkeypatch.setattr(flow_routes, "submit_scene_prompt", fake_flow)

    # Scene 1 (empty props): clean empty floor directive, no prop refs
    r1 = client.post(f"/api/flow/scenes/{sc1.id}/prepare-in-flow", json={})
    assert r1.status_code == 200
    assert "clean empty warm sketchbook floor, zero furniture, zero extra props" in seen[0]["prompt_text"]
    assert len(seen[0]["reference_image_paths"]) == 2  # char + emotion

    # Scene 2 (2 props + char + emotion): STRICT max 3 in priority order: 1. char, 2. primary prop, 3. emotion
    r2 = client.post(f"/api/flow/scenes/{sc2.id}/prepare-in-flow", json={})
    assert r2.status_code == 200
    refs = seen[1]["reference_image_paths"]
    assert len(refs) == 3
    assert "front_standing.png" in refs[0]
    assert "rectangular_chair" in refs[1]
    assert "frustration" in refs[2]
    assert "Physics:" in seen[1]["prompt_text"]
    assert "rock-solid" in seen[1]["prompt_text"]
    prop_line = seen[1]["prompt_text"].split("Scene Props & Grounding:")[1].split("\n")[0]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", prop_line)
