"""Phase 2 (Prompt v2) tests: Strictly channel_id-scoped Channel Brain, Editorial Anatomy
Visual Kit, Domain Library, AI Routing + Claude support, 50-credit Budget, Male Voice Kit
with pronunciation, Scoped Prompt Assembler, Meme/Stock Cooldown, Rejection Rules,
Anti-Repetition Guard, Channel-Scoped Analytics, and Bring Your Own Research Importer.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.adapters.claude import adapter as claude_adapter  # noqa: E402
from app.adapters.tts.kokoro_worker import _apply_pronunciations  # noqa: E402
from app.brain_service import (  # noqa: E402
    CALKITH_CAMERA_MATRIX,
    CALKITH_PALETTE,
    assemble_stage_prompt,
    get_or_seed_channel_brain,
)
from app.config import settings  # noqa: E402
from app.db import Base, _ensure_phase2_columns, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AnalyticsRecord, Asset, Channel, DomainLibraryEntry, KnowledgeEntry, Project  # noqa: E402
from app.research_importer import extract_text_from_upload  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402


@pytest.fixture()
def phase2_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "storage"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "creatoros_data_dir", str(data_dir))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "test_phase2.sqlite"))

    engine = create_engine(f"sqlite:///{tmp_path / 'test_phase2.sqlite'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    _ensure_phase2_columns(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    db = Session()
    seed_sample_data(db)

    # Create Calkith Training + an unrelated second niche channel to test zero cross-channel leakage
    calkith = Channel(
        slug="calkith-training",
        name="Calkith Training",
        niche="Beginner-friendly, no-equipment calisthenics",
        description="Home calisthenics movement fixes",
    )
    cooking = Channel(
        slug="quick-pasta-lab",
        name="Quick Pasta Lab",
        niche="10-minute weeknight Italian cooking",
        description="Fast weeknight recipes",
    )
    db.add_all([calkith, cooking])
    db.flush()

    # Seed old intro & outro cards on Calkith to verify Phase 2 NEVER auto-activates them
    old_intro = Asset(
        asset_uid="ASSET-INTR-A00C4F",
        channel_id=calkith.id,
        asset_type="intro_card",
        name="Old Intro",
        reusable=True,
        approval_status="APPROVED",
    )
    old_outro = Asset(
        asset_uid="ASSET-OUTR-05F6F0",
        channel_id=calkith.id,
        asset_type="outro_card",
        name="Old Daily Form Lab Outro",
        reusable=True,
        approval_status="APPROVED",
    )
    db.add_all([old_intro, old_outro])
    db.commit()
    db.refresh(calkith)
    db.refresh(cooking)

    def _override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        yield db, calkith, cooking, tmp_path
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_calkith_brain_seed_editorial_kit_budget_routing_voice_and_strict_isolation(phase2_env):
    db, calkith, cooking, _tmp_path = phase2_env
    client = TestClient(app)

    res_cal = client.get(f"/api/brain/channels/{calkith.id}")
    assert res_cal.status_code == 200
    cal_data = res_cal.json()

    # 1. Visual mode, Monochrome Pencil-Sketch Palette, 11 Muscle Groups, @Calkith_Sketch Modesty Lock, 5 Layouts, Camera Angle Matrix
    assert cal_data["visual_mode"] == "editorial_anatomy_2d"
    assert cal_data["review_status"] == "PENDING_REVIEW"
    assert cal_data["visual_kit"]["palette"] == CALKITH_PALETTE
    assert cal_data["visual_kit"]["palette"] == {
        "canvas": "#F4F3EE",
        "surface": "#FFFFFF",
        "light_lines": "#8E908B",
        "active_muscle": "#242623",
        "ink": "#191B18",
    }
    assert len(cal_data["visual_kit"]["muscle_groups"]) == 11
    char0 = cal_data["visual_kit"]["characters"][0]
    assert char0["handle"] == "@Calkith_Sketch"
    assert "fitted sleeveless athletic top" in char0["identity_lock"].lower()
    assert "mid-thigh shorts" in char0["identity_lock"].lower()
    assert "gender-neutral" in char0["identity_lock"].lower()
    assert "zero color accents" in char0["identity_lock"].lower()
    assert set(char0["layouts"].keys()) == {
        "front_standing",
        "side_profile",
        "three_quarter_back",
        "floor_prone_supine",
        "overhead_stance",
    }
    assert set(cal_data["visual_kit"]["camera_angle_matrix"].keys()) == set(CALKITH_CAMERA_MATRIX.keys())

    # Old intro & outro MUST NOT stay auto-activated!
    db.expire_all()
    assert db.query(Asset).filter_by(asset_uid="ASSET-INTR-A00C4F").first().reusable is False
    assert db.query(Asset).filter_by(asset_uid="ASSET-OUTR-05F6F0").first().reusable is False

    # 2. Per-Task AI Engine Routing
    assert cal_data["ai_routing"]["research"]["primary"] == "gemini"
    assert cal_data["ai_routing"]["script"]["primary"] == "claude"
    assert cal_data["ai_routing"]["thumbnail"]["primary"] == "chatgpt"
    assert cal_data["ai_routing"]["video"]["primary"] == "google_flow"
    assert cal_data["ai_routing"]["music"]["primary"] == "google_flow_music"

    # 3. 4-6 Clip / 48-Credit Budget + ChatGPT Thumbnail Engine + Total Duration Defaults + Flow Model
    assert cal_data["production_budget"] == {
        "min_scenes": 4,
        "max_scenes": 6,
        "flow_model": "veo_3_1_lite",
        "credits_per_flow_clip": 10,
        "max_flow_credits": 48,
        "thumbnail_engine": "chatgpt",
        "default_short_duration_sec": 30,
        "default_long_duration_sec": 420,
    }

    # 4. Strong Male Kokoro Voice Kit + Pronunciation
    assert cal_data["voice_kit"]["voice_id"] == "am_onyx"
    assert "am_onyx" in cal_data["voice_kit"]["available_male_voices"]
    assert "am_michael" in cal_data["voice_kit"]["available_male_voices"]
    assert "am_adam" in cal_data["voice_kit"]["available_male_voices"]
    assert cal_data["voice_kit"]["speed"] == pytest.approx(0.98)
    assert cal_data["voice_kit"]["pronunciations"]["Calkith"] == "Cal-kith"
    assert "Cal-kith" in _apply_pronunciations("Welcome to Calkith Training!", cal_data["voice_kit"]["pronunciations"])

    # 5. Domain Library seeded for Calkith (PENDING_REVIEW) & ZERO cross-channel leakage into Cooking
    assert len(cal_data["domain_library"]) >= 4
    cook_res = client.get(f"/api/brain/channels/{cooking.id}")
    assert cook_res.status_code == 200
    cook_data = cook_res.json()
    assert cook_data["channel_id"] == cooking.id
    assert cook_data["domain_library"] == []
    assert cook_data["visual_kit"]["characters"] == []
    assert cook_data["visual_mode"] != "editorial_anatomy_2d"


def test_deterministic_prompt_assembler_all_8_stages_and_claude_selectors(phase2_env):
    db, calkith, _cooking, _tmp_path = phase2_env
    client = TestClient(app)

    for stg in ("research", "creative", "script", "visual", "flow", "thumbnail", "music", "seo"):
        res = client.post(
            f"/api/brain/channels/{calkith.id}/assemble-prompt",
            json={"stage": stg, "topic": "Push-Up", "use_kokoro_narration": True},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["stage"] == stg
        assert len(body["prompt"]) > 40
        if stg in ("visual", "flow"):
            assert "@Calkith_Sketch" in body["prompt"]
            assert "#F4F3EE" in body["prompt"]
            assert "#8E908B" in body["prompt"]
            assert "#242623" in body["prompt"]
            assert "#191B18" in body["prompt"]
            assert "#D6453A" not in body["prompt"]
            assert "11 Target Muscle Groups" in body["prompt"]
            assert "NO spoken dialogue" in body["prompt"]
            assert "48" in body["prompt"]
        if stg == "thumbnail":
            assert "matte pitch-black scratchboard" in body["prompt"].lower()
            assert "13226461849445275984.png" in body["prompt"]
            assert "#D6453A" not in body["prompt"]
        if stg == "script":
            assert body["target_service"] == "claude"
            assert "2.3-2.5 words/sec" in body["prompt"]
        if stg == "thumbnail":
            assert body["target_service"] == "chatgpt"

    # Claude adapter selectors check + manual paste fallback config verification
    cfg = json.loads((Path(claude_adapter.__file__).parent / "selectors.json").read_text(encoding="utf-8"))
    assert cfg["service_key"] == "claude"
    assert any("ProseMirror" in s for s in cfg["input_selectors"])
    assert any("Stop" in s for s in cfg["generating_selectors"])


def test_analytics_isolation_rejection_rule_repetition_and_meme_cooldown(phase2_env):
    db, calkith, cooking, _tmp_path = phase2_env
    client = TestClient(app)

    p_cal = Project(channel_id=calkith.id, title="Split Squat Balance: Railroad Tracks", stage="SCRIPT_REVIEW")
    p_cook = Project(channel_id=cooking.id, title="Garlic Aglio e Olio", stage="PUBLISHED")
    db.add_all([p_cal, p_cook])
    db.flush()
    db.add(AnalyticsRecord(project_id=p_cal.id, metrics={"views": 1200}))
    db.add(AnalyticsRecord(project_id=p_cook.id, metrics={"views": 50000}))

    # Add meme / reference clip with usage recorded -> triggers <=5 video cooldown warning
    meme = Asset(
        asset_uid="ASSET-MEME-COOL01",
        channel_id=calkith.id,
        asset_type="reference_clip",
        name="Funny Gym Fail Meme",
        reusable=True,
        approval_status="APPROVED",
    )
    db.add(meme)
    db.commit()
    db.refresh(p_cal)
    db.refresh(meme)

    # Channel-scoped analytics MUST NEVER leak cooking views into Calkith!
    s_cal = client.get(f"/api/analytics/summary?channel_id={calkith.id}").json()
    s_cook = client.get(f"/api/analytics/summary?channel_id={cooking.id}").json()
    assert s_cal["totals"]["views"] == 1200
    assert s_cook["totals"]["views"] == 50000

    # Record meme usage -> triggers cooldown warning on Calkith, zero on Cooking
    use_res = client.post(f"/api/brain/assets/{meme.id}/record-use")
    assert use_res.status_code == 200
    assert use_res.json()["usage_count"] == 1
    assert len(client.get(f"/api/brain/channels/{calkith.id}/cooldown").json()["warnings"]) == 1
    assert len(client.get(f"/api/brain/channels/{cooking.id}/cooldown").json()["warnings"]) == 0

    # Anti-repetition warning within Calkith, none for Cooking
    rep_yes = client.post(f"/api/brain/channels/{calkith.id}/check-repetition", json={"title": "Split Squat Railroad Tracks Balance"}).json()
    rep_no = client.post(f"/api/brain/channels/{cooking.id}/check-repetition", json={"title": "Split Squat Railroad Tracks Balance"}).json()
    assert rep_yes["is_repetitive"] is True
    assert rep_no["is_repetitive"] is False

    # Rejection proposes rule in PENDING_APPROVAL; only added to KB when human accepts
    rej = client.post(
        f"/api/projects/{p_cal.id}/reject",
        json={"return_to_stage": "SCRIPT_DRAFT", "reason": "Hook missed anatomical cue in first 2s"},
    )
    assert rej.status_code == 200
    ev_id = rej.json()["proposed_rule_event"]["id"]
    assert db.query(KnowledgeEntry).filter_by(channel_id=calkith.id, category="brain_rule").count() == 0

    acc = client.post(f"/api/brain/memory/{ev_id}/decide", json={"accept": True})
    assert acc.status_code == 200
    assert acc.json()["status"] == "ACCEPTED"
    assert db.query(KnowledgeEntry).filter_by(channel_id=calkith.id, category="brain_rule").count() == 1


def test_bring_your_own_research_importer_docx_classification_conflicts_and_accept_only(phase2_env):
    db, calkith, _cooking, _tmp_path = phase2_env
    client = TestClient(app)
    get_or_seed_channel_brain(db, calkith.id)

    # 1. Verify built-in pure-Python .docx extraction
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            "<w:p><w:r><w:t># Audience</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Beginners at home want joint-safe push-up pain fixes in 30 seconds.</w:t></w:r></w:p>"
            "<w:p><w:r><w:t># Competitors</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Hybrid Calisthenics uses calm step-by-step regressions without loud gym music.</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )
    docx_text = extract_text_from_upload("notes.docx", buf.getvalue())
    assert "joint-safe push-up pain fixes" in docx_text

    # 2. Upload .docx to preview endpoint -> returns categorized items + conflict side-by-side, nothing saved yet!
    kb_before = db.query(KnowledgeEntry).filter_by(channel_id=calkith.id).count()
    up = client.post(
        f"/api/brain/channels/{calkith.id}/research-import/upload",
        data={"source_label": "User Audit Doc", "priority": "user"},
        files={"file": ("notes.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert up.status_code == 201
    prev = up.json()
    assert len(prev["parsed_items"]) == 2
    assert len(prev["conflicts"]) >= 1
    assert prev["conflicts"][0]["recommended_winner"] == "incoming"
    assert db.query(KnowledgeEntry).filter_by(channel_id=calkith.id).count() == kb_before

    # 3. Accept ONLY the first item -> only 1 saved to Channel Brain!
    first_id = prev["parsed_items"][0]["item_id"]
    ap = client.post(
        f"/api/brain/channels/{calkith.id}/research-import/{prev['batch_id']}/apply",
        json={"accepted_item_ids": [first_id]},
    )
    assert ap.status_code == 200
    assert ap.json()["applied_count"] == 1
    assert db.query(KnowledgeEntry).filter_by(channel_id=calkith.id).count() == kb_before + 1


def test_per_task_account_and_fallback_routing_selection(phase2_env, monkeypatch):
    from app.adapters.base import AdapterResult
    from app.adapters.claude import adapter as claude_adapter
    from app.adapters.gemini import adapter as gemini_adapter
    from app.models import BrowserAccount

    db, _calkith, _cooking, _tmp_path = phase2_env
    client = TestClient(app)

    ch = Channel(name="Routing Test Channel", slug="routing-test", niche="Calisthenics")
    db.add(ch)
    db.commit()
    db.refresh(ch)
    ch_id = ch.id
    if not db.query(BrowserAccount).filter_by(account_key="backup_acct").first():
        db.add(
            BrowserAccount(
                account_key="backup_acct",
                display_name="Backup Account",
                profile_dir_name="backup_prof",
                role="script_writer,content_researcher",
                allowed_services=["gemini", "chatgpt", "claude"],
                default_for_services=[],
            )
        )
        db.commit()

    # 1. Verify GET returns available accounts and normalized primary/fallback_account fields
    br = client.get(f"/api/brain/channels/{ch_id}")
    assert br.status_code == 200
    data = br.json()
    acct_keys = {a["account_key"] for a in data["accounts"]}
    assert "primary" in acct_keys and "backup_acct" in acct_keys
    assert "primary_account" in data["ai_routing"]["script"]
    assert "fallback_account" in data["ai_routing"]["script"]

    # 2. Customize primary_account, fallback chain, and fallback_account for 'script'
    updated_routing = dict(data["ai_routing"])
    updated_routing["script"] = {
        "primary": "claude",
        "primary_account": "primary",
        "fallback": ["gemini"],
        "fallback_account": "backup_acct",
    }
    put_res = client.put(f"/api/brain/channels/{ch_id}", json={"ai_routing": updated_routing})
    assert put_res.status_code == 200
    saved_script = put_res.json()["ai_routing"]["script"]
    assert saved_script["primary_account"] == "primary"
    assert saved_script["fallback"] == ["gemini"]
    assert saved_script["fallback_account"] == "backup_acct"

    # 3. Verify browser-run honors Channel Brain primary_account and switches to fallback + fallback_account on LIMIT_REACHED
    calls: list[tuple[str, str | None]] = []

    def fake_claude(prompt_text: str, account_key: str | None = None, expected_stage_contract: str | None = None) -> AdapterResult:
        calls.append(("claude", account_key))
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="LIMIT_REACHED",
            message="Claude rate limit reached.",
            data={"account_key": account_key},
        )

    def fake_gemini(prompt_text: str, account_key: str | None = None, expected_stage_contract: str | None = None) -> AdapterResult:
        calls.append(("gemini", account_key))
        if account_key == "primary":
            return AdapterResult(
                status="PAUSED_FOR_HUMAN",
                pause_reason="LIMIT_REACHED",
                message="Primary Gemini rate limit reached.",
                data={"account_key": account_key},
            )
        return AdapterResult(
            status="SUCCEEDED",
            message="Generated via backup account.",
            data={"response_text": "Backup Gemini script output", "account_key": account_key},
        )

    monkeypatch.setattr(claude_adapter, "run_prompt", fake_claude)
    monkeypatch.setattr(gemini_adapter, "run_prompt", fake_gemini)

    run_res = client.post(
        "/api/intelligence/browser-run",
        json={
            "service_key": "claude",
            "prompt_text": "Write a 5-scene script for beginner wall push-ups.",
            "channel_id": ch_id,
            "stage": "script",
        },
    )
    assert run_res.status_code == 200, run_res.text
    rj = run_res.json()
    assert calls == [
        ("claude", "primary"),
        ("gemini", "primary"),
        ("claude", "backup_acct"),
        ("gemini", "backup_acct"),
    ]
    assert rj["status"] == "SUCCEEDED"
    assert rj["data"]["used_service"] == "gemini"
    assert rj["data"]["used_account"] == "backup_acct"
    assert rj["data"]["fallback_triggered"] is True


def test_greyscale_hue_s0_toggle_for_meme_stock_clips(phase2_env):
    import subprocess
    from PIL import Image
    from app.adapters.video_editor.base import ClipInput, RenderRequest
    from app.adapters.video_editor.ffmpeg_backend import FFmpegVideoEditor

    _db, calkith, _cooking, tmp_path = phase2_env
    client = TestClient(app)

    # Create a saturated bright-red test clip (1s, 360x640)
    color_clip = tmp_path / "meme_color.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0xFF2222:s=360x640:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(color_clip),
        ],
        capture_output=True,
        check=True,
    )

    out_bw = tmp_path / "out_bw.mp4"
    editor = FFmpegVideoEditor()
    res = editor.render(
        RenderRequest(
            output_path=out_bw,
            clips=[ClipInput(path=color_clip, scene_number=1, greyscale=True)],
            width=360,
            height=640,
            fps=24,
            normalize_audio=False,
            style_grade="natural",
            preset_name="youtube_shorts_720x1280_fast",
        )
    )
    assert res.success and out_bw.exists(), res.error

    # Extract a frame and verify saturation is zero (R == G == B within codec rounding)
    frame_png = tmp_path / "frame.png"
    subprocess.run(
        ["ffmpeg", "-y", "-ss", "0.3", "-i", str(out_bw), "-frames:v", "1", str(frame_png)],
        capture_output=True,
        check=True,
    )
    r, g, b = Image.open(frame_png).convert("RGB").getpixel((180, 320))
    assert abs(r - g) <= 2 and abs(g - b) <= 2

    # Also verify style-grades endpoint includes monochrome_sketch
    grades = client.get("/api/editing/style-grades").json()
    assert any(gr["name"] == "monochrome_sketch" and "hue=s=0" in gr["filter"] for gr in grades)

    # Verify timeline render endpoint accepts greyscale_meme_stock + per-segment greyscale cleanly
    proj = client.post("/api/projects", json={"channel_id": calkith.id, "title": "Sketch Meme Check", "format": "short"}).json()
    rel_clip = (settings.data_dir / "projects" / str(proj["id"]) / "editing" / "meme_clip.mp4")
    rel_clip.parent.mkdir(parents=True, exist_ok=True)
    rel_clip.write_bytes(color_clip.read_bytes())

    tl_res = client.post(
        f"/api/editing/projects/{proj['id']}/render-timeline",
        json={
            "video_segments": [
                {
                    "id": "v-1",
                    "scene_number": 1,
                    "label": "Stock Meme Interrupt",
                    "file_path": str(rel_clip.relative_to(settings.data_dir)),
                    "in_ms": 0,
                    "out_ms": 1000,
                    "greyscale": True,
                }
            ],
            "audio_segments": [],
            "preset_name": "youtube_shorts_720x1280_fast",
            "style_grade": "natural",
            "apply_branding": False,
            "normalize_audio": False,
            "greyscale_meme_stock": True,
        },
    )
    assert tl_res.status_code == 200, tl_res.text


def test_flow_and_image_gen_respect_channel_brain_primary_account_routing(phase2_env, monkeypatch):
    from app.adapters.base import AdapterResult
    from app.api import flow_routes, image_gen_routes
    from app.models import Scene

    db, calkith, _cooking, _tmp_path = phase2_env
    client = TestClient(app)

    # Set Channel Brain primary accounts to a custom fallback profile for video, visual & thumbnail
    routing_res = client.put(
        f"/api/brain/channels/{calkith.id}",
        json={
            "ai_routing": {
                "video": {"primary": "google_flow", "primary_account": "fall_back_account", "fallback": [], "fallback_account": ""},
                "visual": {"primary": "gemini", "primary_account": "fall_back_account", "fallback": [], "fallback_account": ""},
                "thumbnail": {"primary": "chatgpt", "primary_account": "fall_back_account", "fallback": [], "fallback_account": ""},
            }
        },
    )
    assert routing_res.status_code == 200

    proj = Project(channel_id=calkith.id, title="Push-Up Routing Check", format="short", stage="FLOW_QUEUED")
    db.add(proj)
    db.commit()
    db.refresh(proj)

    sc = Scene(
        project_id=proj.id,
        scene_number=1,
        duration_sec=5.0,
        flow_prompt="Strict side profile push-up check",
        camera_angle="strict_side_profile",
    )
    db.add(sc)
    db.commit()
    db.refresh(sc)

    captured_flow: list[str | None] = []
    captured_img: list[str | None] = []

    def fake_submit_scene_prompt(**kwargs):
        captured_flow.append(kwargs.get("account_key"))
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    def fake_prepare_img(**kwargs):
        captured_img.append(kwargs.get("account_key"))
        return AdapterResult(status="PAUSED_FOR_HUMAN", pause_reason="READY_TO_GENERATE", message="ok")

    monkeypatch.setattr(flow_routes, "submit_scene_prompt", fake_submit_scene_prompt)
    monkeypatch.setattr(image_gen_routes, "prepare_image_engine_in_browser", fake_prepare_img)

    r_flow = client.post(f"/api/flow/scenes/{sc.id}/prepare-in-flow", json={})
    assert r_flow.status_code == 200, r_flow.text
    assert captured_flow == ["fall_back_account"]

    r_vis = client.post(
        "/api/image-gen/prepare",
        json={"engine_key": "nano_banana_gemini", "prompt_text": "test", "channel_id": calkith.id, "stage": "visual", "attach_approved_refs": False},
    )
    assert r_vis.status_code == 200, r_vis.text
    assert captured_img[-1] == "fall_back_account"

    r_thumb = client.post(
        "/api/image-gen/prepare",
        json={"engine_key": "chatgpt_image", "prompt_text": "test", "project_id": proj.id, "stage": "thumbnail", "attach_approved_refs": False},
    )
    assert r_thumb.status_code == 200, r_thumb.text
    assert captured_img[-1] == "fall_back_account"

    # Calkith thumbnail reference-prompt uses the new #050505 white-chalk anchor template
    tp = client.post(
        f"/api/image-gen/projects/{proj.id}/reference-prompt",
        json={"kind": "thumbnail", "scene_hint": "strict side profile push-up check"},
    )
    assert tp.status_code == 200
    assert "matte pitch-black scratchboard" in tp.json()["prompt"].lower()
    assert "#" not in tp.json()["prompt"]
    assert "13226461849445275984.png" in tp.json()["prompt"]
    assert "L1 · 2-1-1 TEMPO" in tp.json()["prompt"]
