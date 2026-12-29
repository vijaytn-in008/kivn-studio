"""Prompt 8 — Full End-to-End Pipeline Test (Sample Calisthenics Short, Never Published Publicly)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
from app.coordinator import Coordinator  # noqa: E402
from app.models import AgentTask, Project  # noqa: E402


def test_full_13_stage_e2e_pipeline_never_public(tmp_path, monkeypatch):
    monkeypatch.setattr(app_config.settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(app_config.settings, "creatoros_db_path", str(tmp_path / "storage" / "e2e.sqlite"))
    monkeypatch.setattr(
        app_config.settings,
        "browser_profile_dir",
        str(tmp_path / "storage" / "browser_profiles" / "primary_prof"),
    )
    test_engine = app_db.make_engine(str(tmp_path / "storage" / "e2e.sqlite"))
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=test_engine, expire_on_commit=False))

    import app.main as app_main

    app_db.init_db(test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", app_db.SessionLocal)
    monkeypatch.setattr(app_main, "init_db", lambda: app_db.init_db(test_engine))

    # Create tiny real 1s 9:16 video clip + voiceover WAV for FFmpeg stages
    clip_mp4 = tmp_path / "scene.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x171a1f:s=360x640:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip_mp4),
        ],
        capture_output=True,
        check=True,
    )
    vo_wav = tmp_path / "vo.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=500:duration=1", str(vo_wav)],
        capture_output=True,
        check=True,
    )

    with TestClient(app_main.app) as client:
        # Stage 1: Fresh Channel + Linked YT account (yt_channel singleton)
        yt_acct = client.post(
            "/api/browser/accounts",
            json={
                "account_key": "e2e_yt",
                "display_name": "E2E YT",
                "roles": ["yt_channel"],
                "allowed_services": ["youtube_studio"],
                "default_for_services": ["youtube_studio"],
            },
        )
        assert yt_acct.status_code == 201
        ch = client.post(
            "/api/channels",
            json={"name": "E2E Calisthenics", "niche": "Beginner no-equipment calisthenics", "owner_account_key": "e2e_yt"},
        )
        assert ch.status_code == 201
        ch_id = ch.json()["id"]

        # Quick topic-only research prompt + 20-idea batch import!
        qp = client.post(
            "/api/intelligence/research/quick-prompt",
            json={
                "channel_id": ch_id,
                "topic": "Research competitors and suggest 20 beginner calisthenics Short ideas",
                "mode": "competitor_and_ideas",
                "idea_count": 20,
            },
        )
        assert qp.status_code == 200
        assert "20" in qp.json()["prompt"]

        batch_20 = {
            "concepts": [
                {
                    "title": f"Beginner Calisthenics Fix #{i}",
                    "audience_problem": "Unclear beginner setup",
                    "hook": f"Fix #{i} starts in the first 2 seconds.",
                    "scores": {"audience_relevance": 4, "originality": 4, "practical_usefulness": 5, "visual_potential": 4, "retention_potential": 4, "production_difficulty": 2},
                }
                for i in range(1, 21)
            ],
            "recommended_title": "Beginner Calisthenics Fix #1",
            "recommendation_reason": "Highest visual clarity for beginners.",
        }
        imp20 = client.post(
            "/api/intelligence/creative-director/import",
            json={"channel_id": ch_id, "raw_json": json.dumps(batch_20)},
        )
        assert imp20.status_code == 201 and imp20.json()["imported_count"] == 20
        chosen_idea_id = imp20.json()["ideas"][0]["id"]

        # Stage 2: Promote Idea -> Project & save Research Brief
        promoted = client.post(f"/api/intelligence/ideas/{chosen_idea_id}/promote")
        assert promoted.status_code == 201
        p_id = promoted.json()["project_id"]

        res_brief = client.post(
            "/api/intelligence/research",
            json={"project_id": p_id, "topic": "Beginner push-up wrist setup", "summary": "Setup cues."},
        )
        assert res_brief.status_code == 201

        # Stage 3–4: Script v1 -> unsafe warning -> edit v2 -> review -> safety_checked approval
        s1 = client.post(
            "/api/intelligence/scripts",
            json={
                "project_id": p_id,
                "hook": "Push through sharp pain on push-ups",
                "narration": "Spread fingers wide.",
                "cta": "Save this check.",
                "body_markdown": "Scene 1",
            },
        )
        assert s1.status_code == 201
        assert s1.json()["safety_scan"]["risk_count"] >= 1
        assert client.post(f"/api/intelligence/scripts/{s1.json()['id']}/approve", json={"safety_checked": False}).status_code == 409

        s2 = client.put(
            f"/api/intelligence/scripts/{s1.json()['id']}",
            json={
                "objective": "Safe wrist setup",
                "hook": "Stop wrist strain on push-ups.",
                "narration": "Spread fingers wide and elevate hands if needed. Stop on sharp pain.",
                "cta": "Save this form check.",
                "body_markdown": "Scene 1 safe",
                "create_new_version": True,
            },
        )
        assert s2.status_code == 200 and s2.json()["version"] == 2
        assert client.post(
            f"/api/intelligence/scripts/{s2.json()['id']}/review",
            json={"reviewer": "gemini", "verdict": "APPROVE_WITH_NOTES", "summary_notes": "Clear."},
        ).status_code == 200
        app_sc = client.post(
            f"/api/intelligence/scripts/{s2.json()['id']}/approve",
            json={"safety_checked": True, "notes": "Verified."},
        )
        assert app_sc.status_code == 200 and app_sc.json()["stage"] == "SCRIPT_APPROVED"

        # Stage 5–6: Visual Direction + Approved Reusable Reference Asset
        ref = client.post(
            "/api/visual/assets/profile",
            json={"channel_id": ch_id, "asset_type": "character_profile", "name": "Athlete", "description": "Matte tee"},
        )
        assert ref.status_code == 201
        client.put(f"/api/visual/assets/{ref.json()['id']}/decision", json={"status": "APPROVED"})
        vis = client.post(
            "/api/visual/director/import",
            json={
                "project_id": p_id,
                "raw_json": json.dumps(
                    {
                        "scenes": [
                            {
                                "scene_number": 1,
                                "duration_sec": 1,
                                "main_subject": "Hands on mat",
                                "flow_prompt": "9:16 close-up hands on mat",
                                "reference_asset_ids": [ref.json()["asset_uid"]],
                            }
                        ]
                    }
                ),
            },
        )
        assert vis.status_code == 200
        assert client.post(f"/api/projects/{p_id}/advance", json={"target_stage": "ASSETS_READY"}).status_code == 200
        # Gate blocks unapproved ASSETS_READY -> FLOW_QUEUED
        assert client.post(f"/api/projects/{p_id}/advance", json={"target_stage": "FLOW_QUEUED"}).status_code == 409
        client.post(f"/api/projects/{p_id}/approve", json={"to_stage": "FLOW_QUEUED", "notes": "Refs ready"})
        assert client.post(f"/api/projects/{p_id}/advance", json={"target_stage": "FLOW_QUEUED"}).status_code == 200

        # Stage 7–8: Flow pack export + clip import & ffprobe verification -> CLIPS_GENERATED
        assert client.post(f"/api/flow/projects/{p_id}/export-pack").status_code == 200
        q = client.get(f"/api/flow/projects/{p_id}/queue").json()
        sc_id = q["scenes"][0]["scene_id"]
        assert client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("bad.mp4", b"corrupt", "video/mp4")},
        ).json()["verified"] is False
        ok_clip = client.post(
            f"/api/flow/scenes/{sc_id}/upload-clip",
            files={"file": ("s1.mp4", clip_mp4.read_bytes(), "video/mp4")},
        )
        assert ok_clip.json()["verified"] is True
        assert client.get(f"/api/projects/{p_id}").json()["stage"] == "CLIPS_GENERATED"

        # Stage 9–10: Voiceover, SRT, FFmpeg Render, QA Report -> HUMAN_REVIEW (NOT published!)
        assert client.post(
            f"/api/editing/projects/{p_id}/upload-audio",
            data={"kind": "voiceover"},
            files={"file": ("vo.wav", vo_wav.read_bytes(), "audio/wav")},
        ).status_code == 200
        assert client.post(f"/api/editing/projects/{p_id}/generate-srt").status_code == 200
        rnd = client.post(
            f"/api/editing/projects/{p_id}/render",
            json={"preset_name": "youtube_shorts_720x1280_fast", "title_overlay": "Wrist Check"},
        )
        assert rnd.status_code == 200 and rnd.json()["project_stage"] == "HUMAN_REVIEW"

        # Stage 11: Human Review -> SEO_READY
        assert client.post(
            f"/api/editing/projects/{p_id}/human-review",
            json={"decision": "APPROVE", "notes": "Ready for SEO"},
        ).json()["stage"] == "SEO_READY"

        # Stage 12–13: SEO & Private Upload Pack — NEVER published publicly!
        assert client.put(f"/api/publishing/projects/{p_id}", json={"title": "E2E Wrist Check", "visibility": "private"}).status_code == 200
        assert client.put(f"/api/publishing/projects/{p_id}", json={"visibility": "public"}).status_code == 409
        seo = client.post(f"/api/publishing/projects/{p_id}/approve-seo")
        assert seo.status_code == 200 and seo.json()["project_stage"] == "UPLOAD_READY" and seo.json()["visibility"] == "private"
        pack = client.post(f"/api/publishing/projects/{p_id}/export-upload-pack")
        assert pack.status_code == 200 and (tmp_path / "storage" / pack.json()["md_path"]).exists()

        # Verify crash recovery & deduplication
        db = app_db.SessionLocal()
        try:
            stuck = AgentTask(
                project_id=p_id, agent_role="Test", adapter="test",
                task_type="sim_crash", idempotency_key="e2e:crash", status="RUNNING",
            )
            db.add(stuck)
            db.commit()
            coord = Coordinator()
            assert coord.recover_interrupted_tasks() == 1
            db.expire_all()
            assert db.query(AgentTask).filter_by(idempotency_key="e2e:crash").first().status == "INTERRUPTED"
            # Duplicate prevented
            _, created_dup = coord.enqueue_task(
                db, project_id=p_id, agent_role="Test", adapter="test",
                task_type="sim_crash", idempotency_key="e2e:crash",
            )
            assert created_dup is False
        finally:
            db.close()

        # Final project must sit safely at UPLOAD_READY (never auto-published!)
        assert client.get(f"/api/projects/{p_id}").json()["stage"] == "UPLOAD_READY"
