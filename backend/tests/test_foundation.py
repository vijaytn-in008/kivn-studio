"""Automated tests for CreatorOS Milestone 1 foundation."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.browser.health import SERVICES, inspect_page_state  # noqa: E402
from app.coordinator import Coordinator  # noqa: E402
from app.db import Base  # noqa: E402
from app.models import AgentTask, Channel, Project  # noqa: E402
from app.seed import seed_sample_data  # noqa: E402
from app.workflow import (  # noqa: E402
    STAGES,
    WorkflowError,
    advance_project,
    record_approval,
    reject_project,
)


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test_creatoros.sqlite"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        seed_sample_data(session)
        yield session
    finally:
        session.close()


def test_seed_creates_5_browser_sessions_and_zero_api_key_policy(db_session):
    from app.models import AppSetting, BrowserSession

    sessions = db_session.query(BrowserSession).all()
    keys = {s.service_key for s in sessions}
    assert keys == {"chatgpt", "gemini", "claude", "google_flow", "google_flow_music", "youtube_studio"}

    mode = db_session.query(AppSetting).filter_by(key="execution_mode").first()
    assert mode is not None
    assert mode.value["mode"] == "browser_first_zero_api"
    assert mode.value["api_keys_required"] is False


def test_workflow_blocks_skipping_and_unapproved_gates(db_session):
    channel = db_session.query(Channel).first()
    p = Project(channel_id=channel.id, title="Gate Test", stage="SCRIPT_REVIEW", current_script_version=1)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)

    # Cannot skip forward
    with pytest.raises(WorkflowError) as exc_skip:
        advance_project(db_session, p, "ASSETS_READY")
    assert exc_skip.value.code == "SKIP_NOT_ALLOWED"

    # Cannot pass SCRIPT_REVIEW -> SCRIPT_APPROVED without explicit human approval
    with pytest.raises(WorkflowError) as exc_gate:
        advance_project(db_session, p, "SCRIPT_APPROVED")
    assert exc_gate.value.code == "GATE_BLOCKED"

    # Non-human cannot sign approval gate
    with pytest.raises(WorkflowError) as exc_nonhuman:
        record_approval(db_session, p, to_stage="SCRIPT_APPROVED", approved_by="agent")
    assert exc_nonhuman.value.code == "HUMAN_APPROVAL_REQUIRED"

    # Human approval unlocks gate
    record_approval(db_session, p, to_stage="SCRIPT_APPROVED", approved_by="human", notes="Looks safe")
    updated = advance_project(db_session, p, "SCRIPT_APPROVED", actor="human")
    assert updated.stage == "SCRIPT_APPROVED"


def test_public_publish_gate_cannot_be_bypassed(db_session):
    channel = db_session.query(Channel).first()
    p = Project(channel_id=channel.id, title="Publish Gate Test", stage="UPLOAD_READY", current_script_version=1)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)

    with pytest.raises(WorkflowError) as exc:
        advance_project(db_session, p, "PUBLISHED")
    assert exc.value.code == "GATE_BLOCKED"

    record_approval(db_session, p, to_stage="PUBLISHED", approved_by="human", notes="Ready to publish")
    updated = advance_project(db_session, p, "PUBLISHED")
    assert updated.stage == "PUBLISHED"


def test_rejection_invalidates_downstream_approvals(db_session):
    channel = db_session.query(Channel).first()
    p = Project(channel_id=channel.id, title="Reject Test", stage="SCRIPT_REVIEW", current_script_version=1)
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)

    record_approval(db_session, p, to_stage="SCRIPT_APPROVED", approved_by="human")
    advance_project(db_session, p, "SCRIPT_APPROVED")
    assert p.stage == "SCRIPT_APPROVED"

    reject_project(db_session, p, return_to_stage="SCRIPT_DRAFT", reason="Fix wrist alignment cue")
    assert p.stage == "SCRIPT_DRAFT"

    # Advance back to SCRIPT_REVIEW; old approval must be invalidated
    advance_project(db_session, p, "SCRIPT_REVIEW")
    with pytest.raises(WorkflowError) as exc:
        advance_project(db_session, p, "SCRIPT_APPROVED")
    assert exc.value.code == "GATE_BLOCKED"


def test_coordinator_deduplication_and_retry(db_session):
    coord = Coordinator()
    t1, created1 = coord.enqueue_task(
        db_session,
        project_id=None,
        agent_role="Research",
        adapter="research_browser_adapter",
        task_type="research_brief",
        idempotency_key="proj1:research:v1",
    )
    t2, created2 = coord.enqueue_task(
        db_session,
        project_id=None,
        agent_role="Research",
        adapter="research_browser_adapter",
        task_type="research_brief",
        idempotency_key="proj1:research:v1",
    )
    assert created1 is True
    assert created2 is False
    assert t1.id == t2.id

    t1.status = "FAILED"
    db_session.commit()
    retried = coord.retry_task(db_session, t1.id)
    assert retried.status == "QUEUED"
    assert retried.retry_count == 1


def test_workflow_stage_count():
    assert len(STAGES) == 15
    assert STAGES[0] == "IDEA"
    assert STAGES[-1] == "ANALYTICS_MONITORING"


def test_health_detector_classifies_login_and_challenge():
    class FakeLocator:
        def __init__(self, visible: bool):
            self._visible = visible

        @property
        def first(self):
            return self

        def count(self):
            return 1 if self._visible else 0

        def is_visible(self, timeout=0):
            return self._visible

    class FakePage:
        def __init__(self, url: str, title: str, body: str, visible_selectors: set[str] = set()):
            self.url = url
            self._title = title
            self._body = body
            self._visible = visible_selectors

        def title(self):
            return self._title

        def inner_text(self, _sel, timeout=0):
            return self._body

        def locator(self, selector: str):
            return FakeLocator(selector in self._visible)

    # Redirected to Google login
    r1 = inspect_page_state(
        FakePage("https://accounts.google.com/ServiceLogin", "Sign in", "Sign in"),
        SERVICES["gemini"],
    )
    assert r1["status"] == "LOGIN_REQUIRED"

    # Challenge detected
    r2 = inspect_page_state(
        FakePage("https://claude.ai/login", "Security Check", "Please verify you are human"),
        SERVICES["claude"],
    )
    assert r2["status"] == "CHALLENGE_DETECTED"

    # Authenticated landmark visible
    r3 = inspect_page_state(
        FakePage("https://studio.youtube.com/channel/UC123", "YouTube Studio", "Channel dashboard", {"ytcp-app"}),
        SERVICES["youtube_studio"],
    )
    assert r3["status"] == "AUTHENTICATED"

    # Logged-out Gemini still renders rich-textarea alongside "Sign in to save activity"
    r4 = inspect_page_state(
        FakePage(
            "https://gemini.google.com/app",
            "Google Gemini",
            "Sign in to save activity",
            {"rich-textarea", "a:has-text('Sign in'), button:has-text('Sign in')"},
        ),
        SERVICES["gemini"],
    )
    assert r4["status"] == "LOGIN_REQUIRED"

    # Logged-out Google Flow marketing landing page (flow.google.com)
    r5 = inspect_page_state(
        FakePage("https://flow.google.com/", "Google Flow", "Create with Google Flow", set()),
        SERVICES["google_flow"],
    )
    assert r5["status"] == "LOGIN_REQUIRED"


def test_api_smoke_and_gate_endpoint(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "test.sqlite"))
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "test.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))
    with TestClient(app_main.app) as client:
        assert client.get("/api/health").status_code == 200
        ov = client.get("/api/overview").json()
        assert ov["metrics"]["total_ideas"] >= 3
        assert len(ov["browser_sessions"]) == 6
        roles = client.get("/api/browser/roles").json()
        assert any(r["key"] == "music_generator" and r["multi_account"] is True for r in roles)

        projects = client.get("/api/projects").json()
        sample = next(p for p in projects if p["stage"] == "SCRIPT_REVIEW")
        # Attempting to bypass gate returns 409
        blocked = client.post(f"/api/projects/{sample['id']}/advance", json={"target_stage": "SCRIPT_APPROVED"})
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["code"] == "GATE_BLOCKED"

        # Explicit human approval succeeds
        assert (
            client.post(
                f"/api/projects/{sample['id']}/approve",
                json={"to_stage": "SCRIPT_APPROVED", "notes": "Verified"},
            ).status_code
            == 200
        )
        ok = client.post(f"/api/projects/{sample['id']}/advance", json={"target_stage": "SCRIPT_APPROVED"})
        assert ok.status_code == 200
        assert ok.json()["stage"] == "SCRIPT_APPROVED"


def test_multi_account_allowlist_and_routing(tmp_path, monkeypatch):
    import stat
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config
    import app.browser.runtime as app_runtime

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "multi.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "multi.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Avoid launching a real browser during allowlist unit test
    monkeypatch.setattr(
        app_runtime.browser_runtime,
        "open_service",
        lambda svc, account_key=None: (
            lambda acct: {"account_key": acct.account_key, "service_key": svc}
        )(app_runtime.browser_runtime.resolve_account(account_key=account_key, service_key=svc)),
    )

    with TestClient(app_main.app) as client:
        # Primary account created automatically
        accounts = client.get("/api/browser/accounts").json()
        assert len(accounts) == 1
        assert accounts[0]["account_key"] == "primary"

        # Add Flow-only account and make it default for google_flow
        resp = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "flow_alt",
                "display_name": "Flow Alt Account",
                "allowed_services": ["google_flow"],
                "default_for_services": ["google_flow"],
                "role": "production",
            },
        )
        assert resp.status_code == 201
        acct = resp.json()
        assert acct["allowed_services"] == ["google_flow"]
        assert acct["default_for_services"] == ["google_flow"]

        # Profile directory must be user-only (0700)
        mode = stat.S_IMODE(Path(acct["profile_dir"]).stat().st_mode)
        assert mode == 0o700

        # Trying to open YouTube Studio using flow_alt MUST be blocked with HTTP 403
        blocked = client.post("/api/browser/accounts/flow_alt/services/youtube_studio/open")
        assert blocked.status_code == 403

        # Allowed service succeeds
        allowed = client.post("/api/browser/accounts/flow_alt/services/google_flow/open")
        assert allowed.status_code == 200
        assert allowed.json()["account_key"] == "flow_alt"

        # Default routing for google_flow now points to flow_alt (cleared from primary)
        all_accts = {a["account_key"]: a for a in client.get("/api/browser/accounts").json()}
        assert "google_flow" not in all_accts["primary"]["default_for_services"]
        assert "google_flow" in all_accts["flow_alt"]["default_for_services"]

        # Reject setting default for a disallowed service
        bad = client.put(
            "/api/browser/accounts/flow_alt",
            json={"default_for_services": ["chatgpt"]},
        )
        assert bad.status_code == 400


def test_account_roles_singleton_and_edit(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "roles.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "roles.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        roles_meta = {r["key"]: r for r in client.get("/api/browser/roles").json()}
        assert set(roles_meta.keys()) == {"yt_channel", "script_writer", "content_researcher", "video_generator", "music_generator"}
        assert roles_meta["yt_channel"]["multi_account"] is False
        assert roles_meta["video_generator"]["multi_account"] is True

        # Assign YT Channel to yt_one
        r1 = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "yt_one",
                "display_name": "Main YT",
                "roles": ["yt_channel"],
                "allowed_services": ["youtube_studio"],
            },
        )
        assert r1.status_code == 201
        assert r1.json()["roles"] == ["yt_channel"]

        # Second account trying to take YT Channel without reassign_singleton MUST get HTTP 409
        conflict = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "yt_two",
                "display_name": "Second YT",
                "roles": ["yt_channel"],
                "allowed_services": ["youtube_studio"],
            },
        )
        assert conflict.status_code == 409

        # Multiple accounts CAN share video_generator & script_writer
        vg1 = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "vg_1",
                "display_name": "Flow 1",
                "roles": ["video_generator", "script_writer"],
                "allowed_services": ["google_flow", "chatgpt"],
            },
        )
        vg2 = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "vg_2",
                "display_name": "Flow 2",
                "roles": ["video_generator", "content_researcher"],
                "allowed_services": ["google_flow", "gemini"],
            },
        )
        assert vg1.status_code == 201 and vg2.status_code == 201

        # Explicitly reassign singleton role yt_channel via Edit
        moved = client.put(
            "/api/browser/accounts/vg_2",
            json={
                "display_name": "Flow 2 + Main YT",
                "roles": ["video_generator", "yt_channel"],
                "reassign_singleton": True,
            },
        )
        assert moved.status_code == 200
        assert "yt_channel" in moved.json()["roles"]
        all_accts = {a["account_key"]: a for a in client.get("/api/browser/accounts").json()}
        assert "yt_channel" not in all_accts["yt_one"]["roles"]

        # Linking a channel to an account WITHOUT youtube_studio allowlist MUST return HTTP 403
        bad_link = client.post(
            "/api/channels",
            json={"name": "Bad Link Channel", "niche": "Fitness", "owner_account_key": "vg_1"},
        )
        assert bad_link.status_code == 403

        # Linking to an account WITH youtube_studio succeeds
        good_link = client.post(
            "/api/channels",
            json={"name": "Good Link Channel", "niche": "Fitness", "owner_account_key": "yt_one"},
        )
        assert good_link.status_code == 201
        assert good_link.json()["owner_account_key"] == "yt_one"


def test_coordinator_defers_task_on_critical_ram(db_session, monkeypatch):
    import app.resources as app_resources

    coord = Coordinator()
    coord.enqueue_task(
        db_session,
        project_id=None,
        agent_role="Test",
        adapter="test",
        task_type="noop",
        idempotency_key="ram-guard-test",
    )
    coord.register_handler("noop", lambda _t: {"status": "SUCCEEDED"})
    monkeypatch.setattr(app_resources, "can_start_heavy_job", lambda: (False, "RAM critical"))
    assert coord.execute_next_queued() is None


def test_prompt3_visual_director_and_reusable_assets(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p3.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p3.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        # 1. Create reusable character consistency profile
        prof = client.post(
            "/api/visual/assets/profile",
            json={
                "asset_type": "character_profile",
                "name": "Calkith Minimalist Athlete",
                "description": "Lean athletic figure, matte slate tee, charcoal shorts, daylight studio.",
                "reusable": True,
            },
        )
        assert prof.status_code == 201
        asset_id = prof.json()["id"]
        asset_uid = prof.json()["asset_uid"]
        assert (tmp_path / "storage" / prof.json()["file_path"]).exists()

        # Approve asset
        dec = client.put(f"/api/visual/assets/{asset_id}/decision", json={"status": "APPROVED"})
        assert dec.status_code == 200 and dec.json()["approval_status"] == "APPROVED"

        # 2. Upload reference image & replace -> version 2
        up = client.post(
            "/api/visual/assets/upload",
            data={"name": "Studio Floor Ref", "asset_type": "reference_image", "reusable": "true"},
            files={"file": ("ref.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert up.status_code == 201
        up_id = up.json()["id"]
        assert client.get(f"/api/visual/assets/{up_id}/file").status_code == 200

        rep = client.post(
            f"/api/visual/assets/{up_id}/replace",
            data={"description": "Brighter studio floor"},
            files={"file": ("ref_v2.png", b"\x89PNG\r\n\x1a\nfake2", "image/png")},
        )
        assert rep.status_code == 200 and rep.json()["version"] == 2

        # 3. Build Visual Director prompt from sample project script -> must inject approved asset UID
        projects = client.get("/api/projects").json()
        p_id = next(p["id"] for p in projects if p["current_script_version"] >= 1)
        vp = client.post("/api/visual/director/prompt", json={"project_id": p_id})
        assert vp.status_code == 200
        assert asset_uid in vp.json()["prompt"]

        # 4. Import shot list JSON -> persists scenes + visual_plan.md artifact
        raw = json.dumps(
            {
                "scenes": [
                    {
                        "scene_number": 1,
                        "duration_sec": 5,
                        "narration_segment": "Check your wrist angle.",
                        "main_subject": "Athlete hands on mat",
                        "character_description": "Same slate tee athlete",
                        "environment": "Minimalist studio",
                        "camera_angle": "Low close-up",
                        "camera_movement": "Slow push-in",
                        "subject_movement": "Spreads fingers evenly",
                        "lighting": "Soft daylight",
                        "visual_style": "Clean photorealistic",
                        "reference_asset_ids": [asset_uid],
                        "flow_prompt": "Vertical 9:16 close-up of athlete hands spreading fingers on grey mat",
                        "negative_prompt": "extra fingers, text overlays",
                    }
                ]
            }
        )
        imp = client.post("/api/visual/director/import", json={"project_id": p_id, "raw_json": raw})
        assert imp.status_code == 200
        assert (tmp_path / "storage" / imp.json()["artifact_path"]).exists()


def test_prompt4_flow_queue_and_ffprobe_verification(tmp_path, monkeypatch):
    import subprocess
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p4.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p4.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Generate a tiny real 1-second 9:16 test MP4 with FFmpeg
    sample_mp4 = tmp_path / "valid_short.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x171a1f:s=180x320:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(sample_mp4),
        ],
        capture_output=True,
        check=True,
    )

    with TestClient(app_main.app) as client:
        projects = client.get("/api/projects").json()
        p_id = next(p["id"] for p in projects if p["current_script_version"] >= 1)
        q = client.get(f"/api/flow/projects/{p_id}/queue").json()
        assert q["total_scenes"] >= 1
        sc_id = q["scenes"][0]["scene_id"]

        # Export manual pack
        pack = client.post(f"/api/flow/projects/{p_id}/export-pack")
        assert pack.status_code == 200
        assert (tmp_path / "storage" / pack.json()["md_path"]).exists()

        # Upload corrupt fake MP4 -> MUST NOT mark scene completed!
        bad = client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("broken.mp4", b"not a video", "video/mp4")},
        )
        assert bad.status_code == 201
        assert bad.json()["verified"] is False
        assert bad.json()["scene_status"] != "COMPLETED"

        # Upload valid real FFmpeg MP4 -> MUST verify and mark COMPLETED
        good = client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("scene1.mp4", sample_mp4.read_bytes(), "video/mp4")},
        )
        assert good.status_code == 201
        assert good.json()["verified"] is True
        assert good.json()["scene_status"] == "COMPLETED"
        assert good.json()["probe"]["is_vertical_9_16"] is True
        clip_id = good.json()["clip_id"]
        bad_clip_id = bad.json()["clip_id"]
        clip_resp = client.get(f"/api/flow/clips/{clip_id}/file")
        assert clip_resp.status_code == 200
        assert "no-store" in clip_resp.headers.get("cache-control", "")

        # Corrupt/unverified clip CANNOT be tagged PASS (HTTP 409)
        bad_tag = client.put(f"/api/flow/clips/{bad_clip_id}", json={"qa_status": "PASS"})
        assert bad_tag.status_code == 409

        # Re-tag valid clip as WRONG_CLIP + custom source tag -> scene no longer COMPLETED
        upd = client.put(
            f"/api/flow/clips/{clip_id}",
            json={"source_adapter": "flow_take_1_wrong", "qa_status": "WRONG_CLIP"},
        )
        assert upd.status_code == 200
        assert upd.json()["source_adapter"] == "flow_take_1_wrong"
        assert upd.json()["qa_status"] == "WRONG_CLIP"
        q_after_tag = client.get(f"/api/flow/projects/{p_id}/queue").json()
        assert q_after_tag["scenes"][0]["verified_clip_count"] == 0
        assert q_after_tag["scenes"][0]["status"] != "COMPLETED"

        # Move valid clip to Scene 2 (if present) and restore PASS tag
        if len(q["scenes"]) >= 2:
            sc2_id = q["scenes"][1]["scene_id"]
            moved = client.put(f"/api/flow/clips/{clip_id}", json={"scene_id": sc2_id, "qa_status": "PASS"})
            assert moved.status_code == 200
            q_moved = client.get(f"/api/flow/projects/{p_id}/queue").json()
            assert q_moved["scenes"][1]["verified_clip_count"] == 1
            assert q_moved["scenes"][1]["status"] == "COMPLETED"

        # Delete clip removes DB row and file from disk safely
        clip_disk_path = tmp_path / "storage" / good.json()["file_path"]
        assert clip_disk_path.exists()
        deleted = client.delete(f"/api/flow/clips/{clip_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True and deleted.json()["file_deleted"] is True
        assert not clip_disk_path.exists()
        assert client.get(f"/api/flow/clips/{clip_id}/file").status_code == 404
        client.delete(f"/api/flow/clips/{bad_clip_id}")
        q_clean = client.get(f"/api/flow/projects/{p_id}/queue").json()
        assert all(len(s["clips"]) == 0 and s["status"] == "PLANNED" for s in q_clean["scenes"])


def test_prompt5_ffmpeg_render_qa_and_human_review(tmp_path, monkeypatch):
    import subprocess
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p5.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p5.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Build a tiny real 1-second 9:16 test clip + voiceover WAV
    clip_mp4 = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x315cdb:s=360x640:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip_mp4),
        ],
        capture_output=True,
        check=True,
    )
    vo_wav = tmp_path / "vo.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=520:duration=1", str(vo_wav)],
        capture_output=True,
        check=True,
    )

    with TestClient(app_main.app) as client:
        projects = client.get("/api/projects").json()
        p_id = next(p["id"] for p in projects if p["current_script_version"] >= 1)
        q = client.get(f"/api/flow/projects/{p_id}/queue").json()
        # Upload verified clips for every scene
        for sc in q["scenes"]:
            r = client.post(
                f"/api/flow/scenes/{sc['scene_id']}/upload-clip",
                files={"file": (f"s{sc['scene_number']}.mp4", clip_mp4.read_bytes(), "video/mp4")},
            )
            assert r.status_code == 201 and r.json()["verified"] is True

        # Advance project stage cleanly to CLIPS_GENERATED for review test
        db = app_db.SessionLocal()
        try:
            proj = db.query(Project).filter_by(id=p_id).first()
            proj.stage = "CLIPS_GENERATED"
            db.commit()
        finally:
            db.close()

        # Upload voiceover + generate draft SRT
        vo = client.post(
            f"/api/editing/projects/{p_id}/upload-audio",
            data={"kind": "voiceover"},
            files={"file": ("vo.wav", vo_wav.read_bytes(), "audio/wav")},
        )
        assert vo.status_code == 200 and vo.json()["check"]["ok"] is True

        srt = client.post(f"/api/editing/projects/{p_id}/generate-srt")
        assert srt.status_code == 200 and srt.json()["cue_count"] >= 1

        # Render fast 720x1280 9:16 Short with FFmpeg
        rnd = client.post(
            f"/api/editing/projects/{p_id}/render",
            json={"preset_name": "youtube_shorts_720x1280_fast", "title_overlay": "Form Check"},
        )
        assert rnd.status_code == 200
        data = rnd.json()
        assert data["width"] == 720 and data["height"] == 1280
        assert data["project_stage"] == "HUMAN_REVIEW"  # NEVER skips human review!
        checks = {c["check"]: c["status"] for c in data["qa_report"]["checks"]}
        assert checks["missing_scenes"] == "PASS"
        assert checks["aspect_ratio"] == "PASS"
        assert checks["subtitles"] == "PASS"
        assert checks["character_consistency"] == "WARNING"  # Always requires human eyes!
        assert client.get(f"/api/editing/projects/{p_id}/render-file").status_code == 200

        # Human approval advances HUMAN_REVIEW -> SEO_READY
        app_resp = client.post(
            f"/api/editing/projects/{p_id}/human-review",
            json={"decision": "APPROVE", "notes": "Looks crisp and safe."},
        )
        assert app_resp.status_code == 200 and app_resp.json()["stage"] == "SEO_READY"


def test_prompt6_identity_and_publishing_gates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p6.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p6.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        # 1. Exactly 3 channel identity directions returned
        idd = client.get("/api/publishing/identity-directions").json()
        assert len(idd["directions"]) == 3
        assert sum(1 for d in idd["directions"] if d["recommended"]) == 1

        projects = client.get("/api/projects").json()
        p_id = projects[0]["id"]

        # Move to SEO_READY for publishing gate verification
        db = app_db.SessionLocal()
        try:
            proj = db.query(Project).filter_by(id=p_id).first()
            proj.stage = "SEO_READY"
            db.commit()
        finally:
            db.close()

        # 2. Setting visibility=public directly MUST be blocked with HTTP 409
        blocked_vis = client.put(f"/api/publishing/projects/{p_id}", json={"visibility": "public"})
        assert blocked_vis.status_code == 409

        # 3. Approve SEO -> UPLOAD_READY with visibility forced to private
        seo = client.post(f"/api/publishing/projects/{p_id}/approve-seo")
        assert seo.status_code == 200
        assert seo.json()["project_stage"] == "UPLOAD_READY"
        assert seo.json()["visibility"] == "private"

        # 4. Export upload pack works
        pack = client.post(f"/api/publishing/projects/{p_id}/export-upload-pack")
        assert pack.status_code == 200
        assert (tmp_path / "storage" / pack.json()["md_path"]).exists()

        # 5. Public publish gate blocks without exact phrase
        bad_pub = client.post(
            f"/api/publishing/projects/{p_id}/approve-public-publish",
            json={"confirm_public": True, "confirmation_phrase": "yes"},
        )
        assert bad_pub.status_code == 409

        # 6. Explicit phrase unlocks PUBLISHED
        ok_pub = client.post(
            f"/api/publishing/projects/{p_id}/approve-public-publish",
            json={"confirm_public": True, "confirmation_phrase": "PUBLISH PUBLIC"},
        )
        assert ok_pub.status_code == 200
        assert ok_pub.json()["project_stage"] == "PUBLISHED"
        assert ok_pub.json()["public_publish_approved"] is True


def test_prompt7_analytics_integrity_csv_and_learning(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p7.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p7.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        # 1. Honest empty state (no fabricated metrics)
        s0 = client.get("/api/analytics/summary").json()
        assert s0["has_data"] is False
        assert s0["record_count"] == 0

        p_id = client.get("/api/projects").json()[0]["id"]

        # 2. Manual snapshot keeps missing fields strictly None
        m = client.post(
            "/api/analytics/manual",
            json={"project_id": p_id, "views": 420, "subscribers_gained": 6},
        )
        assert m.status_code == 201
        assert m.json()["metrics"]["impressions"] is None

        # 3. CSV import from YouTube Studio style header
        csv_data = "Views,Impressions,Impressions click-through rate (%),Subscribers\n1000,15000,5.2,12\n"
        c = client.post(
            "/api/analytics/import-csv",
            data={"project_id": str(p_id)},
            files={"file": ("studio.csv", csv_data.encode("utf-8"), "text/csv")},
        )
        assert c.status_code == 201 and c.json()["imported_rows"] == 1

        s1 = client.get("/api/analytics/summary").json()
        assert s1["has_data"] is True
        assert s1["totals"]["views"] == 1420
        assert s1["averages"]["ctr_percent"] == 5.2

        # 4. Learning prompt + editable Knowledge Base entry
        lp = client.get("/api/analytics/learning-prompt").json()
        assert "1420" in lp["prompt"]

        f = client.post(
            "/api/analytics/knowledge-finding",
            json={"kind": "hypothesis", "title": "Wrist hook retention", "content": "Test close-up in first 2s."},
        )
        assert f.status_code == 201
        kid = f.json()["id"]
        upd = client.put(f"/api/knowledge/{kid}", json={"title": "Wrist hook v2", "content": "Updated note", "kind": "observation"})
        assert upd.status_code == 200 and upd.json()["kind"] == "observation"
        assert client.delete(f"/api/knowledge/{kid}").status_code == 200


def test_fresh_channel_and_prompt2_intelligence_flow(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "p2.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "p2.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        # 1. Create fresh new channel
        ch = client.post(
            "/api/channels",
            json={"name": "Zero Gear Strength", "niche": "Beginner calisthenics"},
        )
        assert ch.status_code == 201
        ch_id = ch.json()["id"]
        assert (tmp_path / "storage" / "channels" / "zero-gear-strength" / "references").exists()

        # Verify edit & delete endpoints on a temporary channel
        tmp_ch = client.post("/api/channels", json={"name": "Temp Channel", "niche": "Testing"})
        assert tmp_ch.status_code == 201
        tmp_id = tmp_ch.json()["id"]
        upd = client.put(f"/api/channels/{tmp_id}", json={"name": "Temp Renamed", "handle": "@temp"})
        assert upd.status_code == 200 and upd.json()["name"] == "Temp Renamed" and upd.json()["handle"] == "@temp"
        deleted = client.delete(f"/api/channels/{tmp_id}")
        assert deleted.status_code == 200 and deleted.json()["files_preserved"] is True

        # 2. Save structured research brief
        res = client.post(
            "/api/intelligence/research",
            json={
                "channel_id": ch_id,
                "topic": "First Knee Push-Up Setup",
                "source_url": "https://example.com/guide",
                "summary": "Beginners drop hips during knee push-ups.",
                "beginner_problems": ["Lower back sagging"],
                "common_questions": ["Hands vs fists?"],
            },
        )
        assert res.status_code == 201
        proj_id = res.json()["project_id"]

        # 3. Creative Director prompt + JSON import
        cd_prompt = client.post(
            "/api/intelligence/creative-director/prompt",
            json={"channel_id": ch_id, "project_id": proj_id},
        )
        assert cd_prompt.status_code == 200
        assert "First Knee Push-Up Setup" in cd_prompt.json()["prompt"]

        raw_cd = json.dumps(
            {
                "concepts": [
                    {
                        "title": "Stop Sagging Your Hips in Knee Push-Ups",
                        "audience_problem": "Lower back dips",
                        "hook": "Check your hips on rep one.",
                        "scores": {"audience_relevance": 5, "originality": 4, "practical_usefulness": 5, "visual_potential": 5, "retention_potential": 4, "production_difficulty": 1},
                    }
                ],
                "recommended_title": "Stop Sagging Your Hips in Knee Push-Ups",
                "recommendation_reason": "Clear visual cue and easy to shoot.",
            }
        )
        imp = client.post(
            "/api/intelligence/creative-director/import",
            json={"channel_id": ch_id, "raw_json": f"```json\n{raw_cd}\n```"},
        )
        assert imp.status_code == 201
        assert imp.json()["ideas"][0]["recommended"] is True

        # 4. Save script v1 with unsafe phrase -> safety scan must flag it
        s1 = client.post(
            "/api/intelligence/scripts",
            json={
                "project_id": proj_id,
                "hook": "Push through sharp pain to fix knee push-ups!",
                "narration": "Keep your core braced and squeeze glutes.",
                "cta": "Save for later.",
                "body_markdown": "Scene 1...",
                "scenes": [{"scene_number": 1, "duration_sec": 5, "narration_segment": "Test"}],
            },
        )
        assert s1.status_code == 201
        s1_id = s1.json()["id"]
        assert s1.json()["safety_scan"]["risk_count"] >= 1

        # 5. Cannot approve calisthenics script without safety_checked=True
        blocked = client.post(f"/api/intelligence/scripts/{s1_id}/approve", json={"safety_checked": False})
        assert blocked.status_code == 409

        # 6. Edit creates v2 and version compare produces diff
        s2 = client.put(
            f"/api/intelligence/scripts/{s1_id}",
            json={
                "objective": "Teach safe hip alignment",
                "hook": "Stop sagging your hips on knee push-ups.",
                "narration": "Keep your core braced. Stop if you feel sharp pain.",
                "cta": "Save for your next session.",
                "body_markdown": "Scene 1 updated...",
                "create_new_version": True,
            },
        )
        assert s2.status_code == 200
        assert s2.json()["version"] == 2
        s2_id = s2.json()["id"]

        diff = client.get(f"/api/intelligence/scripts/compare?project_id={proj_id}&v1=1&v2=2")
        assert diff.status_code == 200
        assert "-Push through sharp pain" in diff.json()["unified_diff"]

        # 7. Attach Gemini review notes & approve v2 with safety_checked=True
        rev = client.post(
            f"/api/intelligence/scripts/{s2_id}/review",
            json={"reviewer": "gemini", "verdict": "APPROVE_WITH_NOTES", "summary_notes": "Clear and safe."},
        )
        assert rev.status_code == 200

        ok = client.post(
            f"/api/intelligence/scripts/{s2_id}/approve",
            json={"safety_checked": True, "notes": "Form cues verified."},
        )
        assert ok.status_code == 200
        assert ok.json()["stage"] == "SCRIPT_APPROVED"
        assert (tmp_path / "storage" / ok.json()["artifact_path"]).exists()


def test_brand_assets_summaries_ffmpeg_branding_thumbnail_and_calendar(tmp_path, monkeypatch):
    import json
    import subprocess
    from PIL import Image
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "up_ac.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "up_ac.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Build real logo PNG, intro PNG, outro MP4, and scene clip MP4
    logo_png = tmp_path / "logo.png"
    Image.new("RGBA", (120, 120), (130, 153, 181, 220)).save(logo_png)
    intro_png = tmp_path / "intro.png"
    Image.new("RGB", (360, 640), (16, 18, 22)).save(intro_png)

    outro_mp4 = tmp_path / "outro.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x101216:s=360x640:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(outro_mp4),
        ],
        capture_output=True,
        check=True,
    )
    clip_mp4 = tmp_path / "scene.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x315cdb:s=360x640:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip_mp4),
        ],
        capture_output=True,
        check=True,
    )

    with TestClient(app_main.app) as client:
        ch = client.post("/api/channels", json={"name": "Calkith Brand Test", "niche": "Calisthenics"})
        assert ch.status_code == 201
        ch_id = ch.json()["id"]

        # 1. Upload & approve channel_logo, intro_card (PNG), outro_card (MP4)
        for atype, fname, content, mime in [
            ("channel_logo", "logo.png", logo_png.read_bytes(), "image/png"),
            ("intro_card", "intro.png", intro_png.read_bytes(), "image/png"),
            ("outro_card", "outro.mp4", outro_mp4.read_bytes(), "video/mp4"),
        ]:
            up = client.post(
                "/api/visual/assets/upload",
                data={"name": f"Test {atype}", "asset_type": atype, "channel_id": str(ch_id), "reusable": "true"},
                files={"file": (fname, content, mime)},
            )
            assert up.status_code == 201, up.text
            aid = up.json()["id"]
            dec = client.put(f"/api/visual/assets/{aid}/decision", json={"status": "APPROVED"})
            assert dec.status_code == 200

        # Create content_delivery & tone_of_voice profiles
        for atype, name in [("content_delivery", "Short Punchy Steps"), ("tone_of_voice", "Calm & Honest")]:
            prof = client.post(
                "/api/visual/assets/profile",
                json={"channel_id": ch_id, "asset_type": atype, "name": name, "description": "Test guide"},
            )
            assert prof.status_code == 201

        # Verify GET /api/assets returns channel_name & supports channel_id filter
        ch_assets = client.get(f"/api/assets?channel_id={ch_id}").json()
        assert len(ch_assets) == 5
        assert all(a["channel_name"] == "Calkith Brand Test" for a in ch_assets)

        # 2. Verify summarize_output JSON + Markdown endpoint
        s_json = client.post(
            "/api/intelligence/summarize",
            json={"raw_text": "```json\n" + json.dumps({"verdict": "APPROVE_WITH_NOTES", "concepts": [{"title": "A"}], "recommended_title": "A"}) + "\n```"},
        )
        assert s_json.status_code == 200
        assert s_json.json()["verdict"] == "APPROVE_WITH_NOTES"
        assert any("Recommended: A" in b for b in s_json.json()["bullets"])

        s_md = client.post("/api/intelligence/summarize", json={"raw_text": "# Top Heading\n- Point one\n- Point two"})
        assert s_md.status_code == 200 and s_md.json()["headline"] == "Top Heading"

        # 3. Verify FFmpeg auto-applies approved Logo + Intro (2s) + Outro (1s) onto a 1s clip
        proj = client.post("/api/projects", json={"channel_id": ch_id, "title": "Branded Short", "format": "short"}).json()
        p_id = proj["id"]
        sc = client.post("/api/visual/scenes", json={"project_id": p_id, "scene_number": 1, "duration_sec": 1, "subject": "Test"}).json()
        sc_id = sc.get("id") or client.get(f"/api/flow/projects/{p_id}/queue").json()["scenes"][0]["scene_id"]
        up_clip = client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("scene.mp4", clip_mp4.read_bytes(), "video/mp4")},
        )
        assert up_clip.status_code == 201 and up_clip.json()["verified"] is True

        edit_state = client.get(f"/api/editing/projects/{p_id}").json()
        assert edit_state["available_branding"]["channel_logo"] is not None
        assert edit_state["available_branding"]["intro_card"] is not None
        assert edit_state["available_branding"]["outro_card"] is not None

        rnd = client.post(
            f"/api/editing/projects/{p_id}/render",
            json={"preset_name": "youtube_shorts_720x1280_fast", "apply_branding": True, "normalize_audio": False},
        )
        assert rnd.status_code == 200, rnd.text
        rdata = rnd.json()
        assert rdata["duration_sec"] > 3.5  # 2s intro + 1s clip + 1s outro
        assert len(rdata["branding_applied"]) == 3

        # 4. Verify Auto-Thumbnail Draft compositing keyframe + title + logo
        th = client.post(f"/api/publishing/projects/{p_id}/generate-thumbnail")
        assert th.status_code == 201, th.text
        assert th.json()["used_logo"] is True
        img_resp = client.get(f"/api/publishing/projects/{p_id}/thumbnail")
        assert img_resp.status_code == 200 and img_resp.content.startswith(b"\x89PNG")

        # 5. Verify Content Calendar week/month/year + plan-week + dedupe + reschedule
        plan = client.post(
            "/api/calendar/plan-week",
            json={"channel_id": ch_id, "count": 3, "start_date": "2027-03-01", "topics": ["Slot A", "Slot B", "Slot C"]},
        )
        assert plan.status_code == 201
        assert plan.json()["created_count"] == 3 and plan.json()["queued_tasks"] == 3

        # Re-submitting same week must deduplicate
        plan_dup = client.post(
            "/api/calendar/plan-week",
            json={"channel_id": ch_id, "count": 3, "start_date": "2027-03-01"},
        )
        assert plan_dup.status_code == 201 and plan_dup.json()["created_count"] == 0 and plan_dup.json()["skipped_duplicates"] == 3

        wk = client.get(f"/api/calendar?view=week&anchor=2027-03-01&channel_id={ch_id}").json()
        assert wk["total_items"] == 3 and len(wk["buckets"]) == 7
        mo = client.get(f"/api/calendar?view=month&anchor=2027-03-01&channel_id={ch_id}").json()
        assert mo["total_items"] >= 3 and len(mo["buckets"]) == 31
        yr = client.get(f"/api/calendar?view=year&anchor=2027-03-01&channel_id={ch_id}").json()
        assert yr["total_items"] >= 3 and len(yr["buckets"]) == 12

        # Reschedule first planned slot
        slot_id = plan.json()["projects"][0]["project_id"]
        resched = client.put(f"/api/projects/{slot_id}/schedule", json={"due_at": "2027-03-10"})
        assert resched.status_code == 200 and "2027-03-10" in resched.json()["due_at"]


def test_long_form_16x9_disclaimer_stock_attribution_and_mixed_calendar(tmp_path, monkeypatch):
    import subprocess
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "longform.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "longform.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Build tiny real 1-second 16:9 clip
    clip_mp4 = tmp_path / "wide_clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x171a1f:s=640x360:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip_mp4),
        ],
        capture_output=True,
        check=True,
    )

    with TestClient(app_main.app) as client:
        ch = client.post("/api/channels", json={"name": "Longform Lab", "niche": "Home Calisthenics"})
        assert ch.status_code == 201
        ch_id = ch.json()["id"]

        # 1. Upload stock_footage & reference_clip with source_url & license_type
        s_up = client.post(
            "/api/visual/assets/upload",
            data={
                "name": "Morning Stretch B-Roll",
                "asset_type": "stock_footage",
                "channel_id": str(ch_id),
                "source_url": "https://www.pexels.com/video/example",
                "license_type": "Pexels Free License",
            },
            files={"file": ("broll.mp4", clip_mp4.read_bytes(), "video/mp4")},
        )
        assert s_up.status_code == 201

        r_up = client.post(
            "/api/visual/assets/upload",
            data={
                "name": "Form Comparison Excerpt",
                "asset_type": "reference_clip",
                "channel_id": str(ch_id),
                "source_url": "https://example.org/commentary-clip",
                "license_type": "Fair Use / Commentary Excerpt",
            },
            files={"file": ("excerpt.mp4", clip_mp4.read_bytes(), "video/mp4")},
        )
        assert r_up.status_code == 201

        # 2. Long-form project auto-selects 16:9 fast preset + renders with start disclaimer card
        proj = client.post(
            "/api/projects",
            json={"channel_id": ch_id, "title": "Complete Beginner Push-Up Guide", "format": "long", "target_duration_sec": 480},
        ).json()
        p_id = proj["id"]
        sc_resp = client.post("/api/visual/scenes", json={"project_id": p_id, "scene_number": 1, "duration_sec": 1, "subject": "Intro"})
        assert sc_resp.status_code == 200
        sc_id = client.get(f"/api/flow/projects/{p_id}/queue").json()["scenes"][0]["scene_id"]
        up_clip = client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("scene1.mp4", clip_mp4.read_bytes(), "video/mp4")},
        )
        assert up_clip.status_code == 201 and up_clip.json()["verified"] is True

        edit_state = client.get(f"/api/editing/projects/{p_id}").json()
        assert edit_state["project_format"] == "long"
        assert edit_state["default_preset"] == "youtube_long_1280x720_fast"

        rnd = client.post(
            f"/api/editing/projects/{p_id}/render",
            json={"include_disclaimer": True, "disclaimer_duration_sec": 2.0, "normalize_audio": False},
        )
        assert rnd.status_code == 200, rnd.text
        rdata = rnd.json()
        assert rdata["width"] == 1280 and rdata["height"] == 720
        assert rdata["duration_sec"] > 2.5
        assert "disclaimer_card" in rdata["branding_applied"]
        checks = {c["check"]: c["status"] for c in rdata["qa_report"]["checks"]}
        assert checks["aspect_ratio"] == "PASS"

        # 3. Append disclaimer & credits into description (idempotent)
        attr = client.post(f"/api/publishing/projects/{p_id}/append-attribution")
        assert attr.status_code == 200 and attr.json()["appended"] is True and attr.json()["credits_count"] == 2
        assert "Morning Stretch B-Roll" in attr.json()["description"]
        assert "DISCLAIMER & ATTRIBUTION" in attr.json()["description"]
        attr2 = client.post(f"/api/publishing/projects/{p_id}/append-attribution")
        assert attr2.status_code == 200 and attr2.json()["appended"] is False

        # 4. Token-efficient long-form research & scriptwriter prompts
        qr = client.post(
            "/api/intelligence/research/quick-prompt",
            json={"channel_id": ch_id, "topic": "Push-up guide", "mode": "competitor_and_ideas", "idea_count": 3, "video_format": "long"},
        ).json()
        assert "chapters" in qr["prompt"] and "stock_queries" in qr["prompt"]
        assert "token-efficient" in qr["prompt"]

        sp = client.post("/api/intelligence/scripts/prompt", json={"project_id": p_id, "objective": "Full push-up guide"}).json()
        assert "chapter_title" in sp["prompt"] and "stock_query" in sp["prompt"]

        # 5. Mixed weekly calendar creates both short (9:16) and long (16:9) slots
        mix = client.post(
            "/api/calendar/plan-week",
            json={"channel_id": ch_id, "count": 3, "start_date": "2027-01-04", "video_format": "mixed"},
        ).json()
        fmts = [p["format"] for p in mix["projects"]]
        assert "short" in fmts and "long" in fmts


def test_image_gen_engines_style_grades_and_music_prompt(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.db as app_db
    import app.config as app_config

    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "imggen.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "imggen.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    with TestClient(app_main.app) as client:
        engines = client.get("/api/image-gen/engines")
        assert engines.status_code == 200
        keys = {e["engine_key"] for e in engines.json()}
        assert keys == {"nano_banana_gemini", "google_flow_image", "chatgpt_image"}

        proj = client.post("/api/projects", json={"title": "Ref Image Test", "format": "short"}).json()
        pid = proj["id"]

        rp = client.post(f"/api/image-gen/projects/{pid}/reference-prompt", json={"kind": "character_reference"})
        assert rp.status_code == 200 and "9:16" in rp.json()["prompt"]

        imp = client.post(
            f"/api/image-gen/projects/{pid}/import-image",
            data={"name": "Ref Athlete", "asset_type": "character_profile", "engine_key": "nano_banana_gemini", "reusable": "true"},
            files={"file": ("athlete.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert imp.status_code == 201
        assert imp.json()["approval_status"] == "PENDING"
        assert (tmp_path / "storage" / imp.json()["file_path"]).exists()

        grades = client.get("/api/editing/style-grades")
        assert grades.status_code == 200
        assert any(g["name"] == "obsidian_matte" for g in grades.json())

        mp = client.post(f"/api/editing/projects/{pid}/music-prompt")
        assert mp.status_code == 200 and "NO vocals" in mp.json()["prompt"]



