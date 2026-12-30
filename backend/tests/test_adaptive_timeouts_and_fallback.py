"""Tests for adaptive image-upload timeouts, smart same-account-first fallback,
live-streaming guard, limit/error detection, and ChatGPT JSON extraction."""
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
from app.adapters.web_chat_runner import (
    _detect_limit_or_error,
    _extract_last_non_placeholder_json,
    compute_adaptive_timeouts,
)
from app.browser.runtime import AccountAccessDenied
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Channel, ChannelBrain, ResearchSession


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_adapt.sqlite"))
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
        yield client, TestSession
    app.dependency_overrides.pop(app_db.get_db, None)
    eng.dispose()


def test_compute_adaptive_timeouts_scales_with_images_and_prompt(tmp_path: Path):
    base = compute_adaptive_timeouts([], "short prompt")
    assert base["image_count"] == 0
    assert base["upload_wait_sec"] == 0
    assert base["response_wait_sec"] == 180

    imgs = []
    for i in range(4):
        p = tmp_path / f"ref_{i}.png"
        p.write_bytes(b"png")
        imgs.append(str(p))

    with_imgs = compute_adaptive_timeouts(imgs, "x" * 5000)
    assert with_imgs["image_count"] == 4
    assert with_imgs["upload_wait_sec"] == 8 + 12 * 4
    assert with_imgs["response_wait_sec"] == 180 + 25 * 4 + 30

    many_imgs = []
    for i in range(15):
        p = tmp_path / f"many_{i}.png"
        p.write_bytes(b"png")
        many_imgs.append(str(p))
    capped = compute_adaptive_timeouts(many_imgs, "x" * 10000)
    assert capped["upload_wait_sec"] == 120
    assert capped["response_wait_sec"] == 420


def test_detect_limit_or_error_ignores_promo_chrome():
    assert _detect_limit_or_error("You've reached your limit for today.") == "LIMIT_REACHED"
    assert _detect_limit_or_error("Rate limit exceeded, please wait.") == "LIMIT_REACHED"
    assert _detect_limit_or_error("Something went wrong generating your answer.") == "SITE_ERROR"
    assert _detect_limit_or_error("Upgrade to Plus for faster responses.") is None
    assert _detect_limit_or_error("Here is your validated JSON payload.") is None


def test_extract_last_non_placeholder_json_skips_preamble_and_templates():
    template = json.dumps({"objective": "...", "hook": "...", "notes": "placeholder schema"})
    real_payload = json.dumps(
        {
            "validation_summary": "All candidate drills verified for home calisthenics.",
            "validated_topics": [{"topic": "Wall Slide Reset", "verdict": "APPROVE", "retention_score": 9}],
        }
    )
    blob = (
        f"ChatGPT said:\nHere is your prompt template:\n```json\n{template}\n```\n"
        f"Now here is the validated result:\n```json\n{real_payload}\n```\nLet me know if you want edits."
    )
    extracted = _extract_last_non_placeholder_json(blob)
    parsed = json.loads(extracted)
    assert parsed["validation_summary"].startswith("All candidate drills")
    assert parsed["validated_topics"][0]["verdict"] == "APPROVE"


def _seed_routing_channel(SessionLocal, *, fallback_services=None, primary_acct="primary", fallback_acct="backup_acct") -> int:
    db = SessionLocal()
    try:
        ch = Channel(
            name="Adaptive Fallback Test Channel",
            slug="adaptive-fallback-test",
            niche="calisthenics",
        )
        db.add(ch)
        db.commit()
        db.refresh(ch)
        brain = ChannelBrain(
            channel_id=ch.id,
            ai_routing={
                "research": {
                    "primary": "gemini",
                    "fallback": ["chatgpt"] if fallback_services is None else fallback_services,
                    "primary_account": primary_acct,
                    "fallback_account": fallback_acct,
                }
            },
        )
        db.add(brain)
        db.commit()
        return ch.id
    finally:
        db.close()


def test_browser_run_blocks_fallback_when_started_streaming(env, monkeypatch):
    client, SessionLocal = env
    cid = _seed_routing_channel(SessionLocal)
    calls: list[tuple[str, str | None]] = []

    def fake_gemini(prompt_text, account_key=None, **kwargs):
        calls.append(("gemini", account_key))
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="EXTRACTION_TIMEOUT",
            message="Already started answering.",
            data={"account_key": account_key, "started_streaming": True},
        )

    def fake_chatgpt(prompt_text, account_key=None, **kwargs):
        calls.append(("chatgpt", account_key))
        return AdapterResult(status="SUCCEEDED", message="ok", data={"account_key": account_key, "response_text": "hi"})

    monkeypatch.setattr("app.adapters.gemini.adapter.run_prompt", fake_gemini)
    monkeypatch.setattr("app.adapters.chatgpt.adapter.run_prompt", fake_chatgpt)

    resp = client.post(
        "/api/intelligence/browser-run",
        json={
            "service_key": "gemini",
            "prompt_text": "Research drills",
            "channel_id": cid,
            "stage": "research",
            "auto_fallback": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "PAUSED_FOR_HUMAN"
    assert body["pause_reason"] == "EXTRACTION_TIMEOUT"
    assert body["data"]["fallback_triggered"] is False
    assert calls == [("gemini", "primary")]


def test_browser_run_tries_same_account_fallback_ai_before_fallback_account(env, monkeypatch):
    client, SessionLocal = env
    cid = _seed_routing_channel(SessionLocal)
    calls: list[tuple[str, str | None]] = []

    def fake_gemini(prompt_text, account_key=None, **kwargs):
        calls.append(("gemini", account_key))
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="LIMIT_REACHED",
            message="Gemini usage limit reached.",
            data={"account_key": account_key, "started_streaming": False},
        )

    def fake_chatgpt(prompt_text, account_key=None, **kwargs):
        calls.append(("chatgpt", account_key))
        return AdapterResult(
            status="SUCCEEDED",
            message="ChatGPT answered on same account.",
            data={"account_key": account_key, "response_text": '{"ok": true}'},
        )

    monkeypatch.setattr("app.adapters.gemini.adapter.run_prompt", fake_gemini)
    monkeypatch.setattr("app.adapters.chatgpt.adapter.run_prompt", fake_chatgpt)

    resp = client.post(
        "/api/intelligence/browser-run",
        json={
            "service_key": "gemini",
            "prompt_text": "Research drills",
            "channel_id": cid,
            "stage": "research",
            "auto_fallback": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCEEDED"
    assert body["data"]["used_service"] == "chatgpt"
    assert body["data"]["used_account"] == "primary"
    assert body["data"]["fallback_triggered"] is True
    assert calls == [("gemini", "primary"), ("chatgpt", "primary")]


def test_browser_run_switches_to_fallback_account_after_same_account_fails(env, monkeypatch):
    client, SessionLocal = env
    cid = _seed_routing_channel(SessionLocal)
    calls: list[tuple[str, str | None]] = []

    def fake_gemini(prompt_text, account_key=None, **kwargs):
        calls.append(("gemini", account_key))
        if account_key == "backup_acct":
            return AdapterResult(
                status="SUCCEEDED",
                message="Gemini answered on backup account.",
                data={"account_key": account_key, "response_text": '{"from": "backup"}'},
            )
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="LIMIT_REACHED",
            message="Primary Gemini limit reached.",
            data={"account_key": account_key, "started_streaming": False},
        )

    def fake_chatgpt(prompt_text, account_key=None, **kwargs):
        calls.append(("chatgpt", account_key))
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="LIMIT_REACHED",
            message="Primary ChatGPT limit reached.",
            data={"account_key": account_key, "started_streaming": False},
        )

    monkeypatch.setattr("app.adapters.gemini.adapter.run_prompt", fake_gemini)
    monkeypatch.setattr("app.adapters.chatgpt.adapter.run_prompt", fake_chatgpt)

    resp = client.post(
        "/api/intelligence/browser-run",
        json={
            "service_key": "gemini",
            "prompt_text": "Research drills",
            "channel_id": cid,
            "stage": "research",
            "auto_fallback": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCEEDED"
    assert body["data"]["used_service"] == "gemini"
    assert body["data"]["used_account"] == "backup_acct"
    assert body["data"]["fallback_triggered"] is True
    assert calls == [("gemini", "primary"), ("chatgpt", "primary"), ("gemini", "backup_acct")]


def test_browser_run_access_denied_falls_back_to_fallback_account_only(env, monkeypatch):
    client, SessionLocal = env
    cid = _seed_routing_channel(SessionLocal, fallback_services=[], primary_acct="restricted_acct", fallback_acct="backup_acct")

    def fake_gemini(prompt_text, account_key=None, **kwargs):
        if account_key == "restricted_acct":
            raise AccountAccessDenied("Gemini blocked on restricted_acct")
        return AdapterResult(status="SUCCEEDED", message="ok", data={"account_key": account_key, "response_text": "ok"})

    monkeypatch.setattr("app.adapters.gemini.adapter.run_prompt", fake_gemini)
    resp = client.post(
        "/api/intelligence/browser-run",
        json={
            "service_key": "gemini",
            "prompt_text": "Research drills",
            "channel_id": cid,
            "stage": "research",
            "auto_fallback": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["used_account"] == "backup_acct"


def test_run_chatgpt_validation_flags_incomplete_json(env, monkeypatch):
    client, SessionLocal = env
    db = SessionLocal()
    try:
        ch = Channel(name="ChatGPT JSON Guard", slug="chatgpt-json-guard", niche="calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        db.add(ChannelBrain(channel_id=ch.id))
        sess = ResearchSession(
            channel_id=ch.id,
            focus_hint="squat mobility",
            gemini_prompt="g prompt",
            gemini_raw_json='{"competitor_teardowns": []}',
            chatgpt_prompt="c prompt",
            push_status="REVIEW_ONLY",
        )
        db.add(sess)
        db.commit()
        db.refresh(sess)
        cid, sid = ch.id, sess.id
    finally:
        db.close()

    monkeypatch.setattr(
        "app.adapters.chatgpt.adapter.run_prompt",
        lambda prompt_text, account_key=None, **kwargs: AdapterResult(
            status="SUCCEEDED",
            message="partial",
            data={"account_key": account_key, "response_text": '{"validated_topics": ['},
        ),
    )
    bad = client.post(f"/api/brain/channels/{cid}/research-sessions/{sid}/run-chatgpt", json={})
    assert bad.status_code == 200
    bad_body = bad.json()
    assert bad_body["status"] == "PAUSED_FOR_HUMAN"
    assert bad_body["pause_reason"] == "INCOMPLETE_JSON"
    assert bad_body["session"]["chatgpt_raw_json"] == '{"validated_topics": ['

    valid_json = json.dumps(
        {
            "validation_summary": "Good",
            "validated_topics": [{"topic": "Heel Elevated Squat", "verdict": "APPROVE", "retention_score": 8}],
            "validated_patterns": [],
        }
    )
    monkeypatch.setattr(
        "app.adapters.chatgpt.adapter.run_prompt",
        lambda prompt_text, account_key=None, **kwargs: AdapterResult(
            status="SUCCEEDED",
            message="complete",
            data={"account_key": account_key, "response_text": valid_json},
        ),
    )
    good = client.post(f"/api/brain/channels/{cid}/research-sessions/{sid}/run-chatgpt", json={})
    assert good.status_code == 200
    good_body = good.json()
    assert good_body["status"] == "SUCCEEDED"
    assert good_body["session"]["push_status"] == "REVIEW_ONLY"
    assert good_body["session"]["chatgpt_validated_json"]["validated_topics"][0]["topic"] == "Heel Elevated Squat"
