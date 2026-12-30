"""Tests for Universal AI JSON Contract Hardening (Gemini, ChatGPT, Claude)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters import web_chat_runner
from app.adapters.base import AdapterResult
from app.ai_contract import (
    build_in_chat_json_repair_prompt,
    ensure_outbound_json_contract,
    validate_inbound_json_contract,
)
from app.brain_service import (
    build_chatgpt_validation_prompt,
    build_gemini_discovery_prompt,
    format_already_covered_exclusion_block,
    get_or_seed_channel_brain,
    is_content_already_covered,
)
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Channel, ChannelMemoryEvent, Project, PublishingRecord
from app.packet_service import build_packet_generation_prompt


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_contract.sqlite"))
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


def _seed_calkith(SessionLocal) -> int:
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
        get_or_seed_channel_brain(s, ch.id)
        return ch.id
    finally:
        s.close()


def test_outbound_contract_invariant_all_three_agents(env):
    client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)
    s = SessionLocal()
    try:
        proj = Project(channel_id=cid, title="Wall Slide Control Fix", format="short", stage="SCRIPT_REVIEW")
        pub_proj = Project(channel_id=cid, title="Old Push-Up Title", format="short", stage="PUBLISHED")
        s.add_all([proj, pub_proj])
        s.commit()
        s.refresh(proj)

        # 1. Long multi-paragraph focus_hint with heuristic keywords & raw_custom_prompt=False MUST stay wrapped
        long_brief = (
            "Role: Deep Researcher\n\n"
            + ("Analyze stiff desk-worker thoracic mobility Shorts with strong mute hooks. " * 6)
            + "\nOutput Mode: strict valid json"
        )
        g_wrapped = build_gemini_discovery_prompt(s, cid, focus_hint=long_brief, raw_custom_prompt=False)
        assert g_wrapped["is_custom_prompt"] is False
        assert "### Channel Context" in g_wrapped["prompt"]
        assert "### Specific Research Focus / Brief" in g_wrapped["prompt"]
        assert "ALREADY COVERED" in g_wrapped["prompt"]
        for key in ('"outliers"', '"adaptable_takeaways"', '"candidate_topics"'):
            assert key in g_wrapped["prompt"]

        # 2. raw_custom_prompt=True WITHOUT JSON rules MUST auto-append mandatory contract block
        g_raw = build_gemini_discovery_prompt(s, cid, focus_hint="Find 3 fresh ankle mobility Shorts.", raw_custom_prompt=True)
        assert g_raw["is_custom_prompt"] is True
        assert "MANDATORY STRICT VALID JSON OUTPUT CONTRACT" in g_raw["prompt"]
        assert '"outliers"' in g_raw["prompt"]
        assert '"competitor_teardowns"' in g_raw["prompt"]
        assert '"adaptable_takeaways"' in g_raw["prompt"]
        assert '"candidate_topics"' in g_raw["prompt"]

        # 3. ChatGPT validator prompt preserves competitor_teardowns note and enforces canonical keys
        g_td_json = json.dumps({
            "competitor_teardowns": [{"title": "Squat Heels Lifting Fix", "topic_exercise": "Ankle mobility"}],
            "adaptable_takeaways": [{"id": "t1", "text": "Use mute hook"}],
            "candidate_topics": [{"title": "Ankle Knee-to-Toe Drill"}],
        })
        c_val = build_chatgpt_validation_prompt(s, cid, g_td_json)
        assert "competitor_teardowns" in c_val["prompt"]
        assert '"validated_patterns"' in c_val["prompt"]
        assert '"validated_topics"' in c_val["prompt"]

        # 4. Claude Main Director packet prompt enforces required keys
        p_built = build_packet_generation_prompt(s, proj.id)
        for key in ('"concept"', '"scenes"', '"thumbnail_prompt"', '"seo"'):
            assert key in p_built["prompt"]
    finally:
        s.close()

    # 5. Creative Director & SEO endpoints enforce outbound contracts too
    cd = client.post("/api/intelligence/creative-director/prompt", json={"channel_id": cid})
    assert cd.status_code == 200
    assert '"concepts"' in cd.json()["prompt"]

    seo = client.post(f"/api/publishing/projects/{proj.id}/seo-prompt")
    assert seo.status_code == 200
    for key in ('"title"', '"description"', '"tags"', '"thumbnail_prompt"'):
        assert key in seo.json()["prompt"]

    # 6. ensure_outbound_json_contract is idempotent when contract already present
    once = ensure_outbound_json_contract("Find viral workouts.", "gemini_discovery")
    twice = ensure_outbound_json_contract(once, "gemini_discovery")
    assert once == twice
    assert twice.count("MANDATORY STRICT VALID JSON OUTPUT CONTRACT") == 1


def test_inbound_validator_classifies_all_error_modes():
    # Plain prose -> NO_JSON
    r_prose = validate_inbound_json_contract("Here are some great calisthenics ideas for you!", "gemini_discovery")
    assert not r_prose["ok"]
    assert r_prose["error_code"] == "NO_JSON"

    # Truncated JSON -> INVALID_JSON
    r_trunc = validate_inbound_json_contract('```json\n{"outliers": [{"title": "Cut off', "gemini_discovery")
    assert not r_trunc["ok"]
    assert r_trunc["error_code"] == "INVALID_JSON"

    # Placeholder echo ("string") -> PLACEHOLDER_ECHO
    placeholder_payload = json.dumps({
        "outliers": [{"title": "string", "topic_exercise": "string"}],
        "adaptable_takeaways": [{"id": "string", "text": "string"}],
        "candidate_topics": [{"title": "string", "hook_visual": "string"}],
    })
    r_ph = validate_inbound_json_contract(placeholder_payload, "gemini_discovery")
    assert not r_ph["ok"]
    assert r_ph["error_code"] == "PLACEHOLDER_ECHO"

    # Valid JSON missing required keys -> MISSING_KEYS with exact list
    r_miss_g = validate_inbound_json_contract(json.dumps({"outliers": [{"title": "Real Short"}]}), "gemini_discovery")
    assert not r_miss_g["ok"]
    assert r_miss_g["error_code"] == "MISSING_KEYS"
    assert "adaptable_takeaways" in r_miss_g["missing_keys"]
    assert "candidate_topics" in r_miss_g["missing_keys"]

    r_miss_c = validate_inbound_json_contract(json.dumps({"validated_patterns": []}), "chatgpt_validation")
    assert not r_miss_c["ok"]
    assert r_miss_c["error_code"] == "MISSING_KEYS"
    assert r_miss_c["missing_keys"] == ["validated_topics"]

    r_miss_p = validate_inbound_json_contract(json.dumps({"concept": {"title": "T", "hook": "H"}, "scenes": [{"scene_number": 1}]}), "claude_production_packet")
    assert not r_miss_p["ok"]
    assert r_miss_p["error_code"] == "MISSING_KEYS"
    assert set(r_miss_p["missing_keys"]) == {"thumbnail_prompt", "seo"}

    # Repair prompt names missing keys and demands raw JSON only
    rep_msg = build_in_chat_json_repair_prompt("claude_production_packet", r_miss_p)
    assert "thumbnail_prompt" in rep_msg and "seo" in rep_msg
    assert "ONLY raw valid JSON" in rep_msg

    # Both `outliers` and `competitor_teardowns` satisfy gemini_discovery
    ok_td = validate_inbound_json_contract(
        json.dumps({
            "competitor_teardowns": [{"title": "Heels Lift in Squat Fix", "video_length_sec": 31}],
            "adaptable_takeaways": [{"id": "tk_1", "text": "Use mute-readable frame 1 contrast"}],
            "candidate_topics": [{"title": "Wall Ankle Mobility Check"}],
        }),
        "gemini_discovery",
    )
    assert ok_td["ok"] is True
    assert ok_td["error_code"] is None

    ok_out = validate_inbound_json_contract(
        json.dumps({
            "outliers": [{"title": "Hip Hinge Reset", "video_length_sec": 32}],
            "adaptable_takeaways": [{"id": "tk_1", "text": "Show side profile first"}],
            "candidate_topics": [{"title": "Standing Hamstring Hinge"}],
        }),
        "gemini_discovery",
    )
    assert ok_out["ok"] is True

    ok_cg = validate_inbound_json_contract(
        json.dumps({"validated_patterns": [{"id": "vp_1", "text": "Fast cut hook"}], "validated_topics": [{"title": "New Drill"}]}),
        "chatgpt_validation",
    )
    assert ok_cg["ok"] is True


def test_stage1_save_gemini_preserves_competitor_teardowns_into_stage2(env):
    client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)
    raw = json.dumps({
        "competitor_teardowns": [
            {"title": "Why Your Heels Lift in Every Squat", "topic_exercise": "Deep Squat Ankle Mobility"}
        ],
        "adaptable_takeaways": [{"id": "tk_1", "text": "Cross vs check in frame 1"}],
        "candidate_topics": [{"title": "Wall Ankle Dorsiflexion Check"}],
    })
    res = client.post(
        f"/api/brain/channels/{cid}/research-sessions/save-gemini",
        json={"focus_hint": "ankle mobility", "raw_custom_prompt": False, "raw_json": raw},
    )
    assert res.status_code == 200
    body = res.json()
    assert len(body["gemini_parsed_json"]["competitor_teardowns"]) == 1
    assert "Why Your Heels Lift in Every Squat" in body["chatgpt_prompt"]
    assert "competitor_teardowns" in body["chatgpt_prompt"]


def _patch_runner_for_repair_tests(monkeypatch, poll_sequence: list[dict], sent_prompts: list[str], fake_input: object = object()):
    monkeypatch.setattr(web_chat_runner, "_load_selectors", lambda _d: {"url": "https://gemini.google.com/app", "input_selectors": ["textarea"], "send_selectors": ["button"], "response_selectors": ["p"], "generating_selectors": []})
    monkeypatch.setattr(web_chat_runner.browser_runtime, "resolve_account", lambda account_key=None, service_key=None: SimpleNamespace(account_key="acct1", display_name="Acct 1"))
    monkeypatch.setattr(web_chat_runner.browser_runtime, "_ensure_browser_thread", lambda _a: None)
    fake_page = SimpleNamespace(url="https://gemini.google.com/app/chat123", bring_to_front=lambda: None, goto=lambda *a, **kw: None)
    monkeypatch.setattr(web_chat_runner.browser_runtime, "_find_or_open_page", lambda *_a, **_kw: fake_page)
    monkeypatch.setattr(web_chat_runner.browser_runtime, "_save_screenshot", lambda *_a, **_kw: "shot.png")
    monkeypatch.setattr(web_chat_runner.browser_runtime, "_record_account_activity", lambda *_a, **_kw: None)
    monkeypatch.setattr(web_chat_runner.browser_runtime, "_run", lambda fn, timeout=60: fn())
    monkeypatch.setattr(web_chat_runner, "_sleep_interruptible", lambda _s: False)
    monkeypatch.setattr(web_chat_runner, "_find_visible", lambda *_a, **_kw: fake_input)
    monkeypatch.setattr(web_chat_runner, "_attach_reference_images", lambda *_a, **_kw: [])
    monkeypatch.setattr(web_chat_runner, "_latest_response_text", lambda *_a, **_kw: "")
    monkeypatch.setattr(web_chat_runner, "_is_existing_thread_url", lambda *_a, **_kw: False)
    monkeypatch.setattr(web_chat_runner, "_type_prompt_safely", lambda _p, _i, txt: (sent_prompts.append(txt), True)[1])
    monkeypatch.setattr(web_chat_runner, "_wait_and_click_send", lambda *_a, **_kw: (True, False))
    seq = iter(poll_sequence)
    monkeypatch.setattr(web_chat_runner, "_poll_for_chat_response", lambda *_a, **_kw: next(seq))


def test_runner_max_one_same_tab_repair_and_edge_guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    valid_gemini = json.dumps({
        "outliers": [{"title": "Wall Squat Fix", "topic_exercise": "Squat"}],
        "adaptable_takeaways": [{"id": "tk_1", "text": "Side view first"}],
        "candidate_topics": [{"title": "Wall Squat Ankle Test"}],
    })

    # Case 1: prose first -> exactly 1 same-tab repair -> valid JSON -> SUCCEEDED
    sent1: list[str] = []
    _patch_runner_for_repair_tests(
        monkeypatch,
        [
            {"outcome": "DONE", "latest": "Sure! Here are some tips about squats.", "still_generating": False},
            {"outcome": "DONE", "latest": valid_gemini, "still_generating": False},
        ],
        sent1,
    )
    r1 = web_chat_runner.run_web_chat_prompt(
        service_key="gemini",
        adapter_dir=tmp_path,
        prompt_text="Research squats",
        expected_stage_contract="gemini_discovery",
    )
    assert r1.status == "SUCCEEDED"
    assert r1.data["json_repair_attempted"] is True
    assert len(sent1) == 2  # initial prompt + EXACTLY 1 repair

    # Case 2: repair STILL missing keys -> PAUSED_FOR_HUMAN (never SUCCEEDED) with missing_keys + raw_text
    sent2: list[str] = []
    bad_json = json.dumps({"outliers": [{"title": "Incomplete"}]})
    _patch_runner_for_repair_tests(
        monkeypatch,
        [
            {"outcome": "DONE", "latest": "Just plain prose.", "still_generating": False},
            {"outcome": "DONE", "latest": bad_json, "still_generating": False},
        ],
        sent2,
    )
    r2 = web_chat_runner.run_web_chat_prompt(
        service_key="gemini",
        adapter_dir=tmp_path,
        prompt_text="Research squats",
        expected_stage_contract="gemini_discovery",
    )
    assert r2.status == "PAUSED_FOR_HUMAN"
    assert r2.pause_reason == "SCHEMA_MISMATCH"
    assert "adaptable_takeaways" in r2.data["missing_keys"]
    assert r2.data["raw_text"] == bad_json
    assert len(sent2) == 2  # strictly capped at 1 repair

    # Case 3: rate-limit / quota pause -> ZERO repair prompts sent
    sent3: list[str] = []
    _patch_runner_for_repair_tests(
        monkeypatch,
        [
            {
                "outcome": "ALERT_ERROR",
                "error_kind": "LIMIT_REACHED",
                "error_text": "You've reached your limit",
                "burst": ["s.png"],
                "latest": "You've reached your limit",
                "still_generating": False,
            }
        ],
        sent3,
    )
    r3 = web_chat_runner.run_web_chat_prompt(
        service_key="gemini",
        adapter_dir=tmp_path,
        prompt_text="Research squats",
        expected_stage_contract="gemini_discovery",
    )
    assert r3.status == "PAUSED_FOR_HUMAN"
    assert r3.pause_reason == "LIMIT_REACHED"
    assert len(sent3) == 1  # NO repair on rate limit

    # Case 4: still streaming unbalanced JSON -> ZERO repair prompts sent
    sent4: list[str] = []
    _patch_runner_for_repair_tests(
        monkeypatch,
        [{"outcome": "DONE", "latest": '{"outliers": [{"title": "Still writing', "still_generating": True}],
        sent4,
    )
    r4 = web_chat_runner.run_web_chat_prompt(
        service_key="gemini",
        adapter_dir=tmp_path,
        prompt_text="Research squats",
        expected_stage_contract="gemini_discovery",
    )
    assert r4.status == "PAUSED_FOR_HUMAN"
    assert r4.pause_reason == "EXTRACTION_TIMEOUT"
    assert r4.data["started_streaming"] is True
    assert len(sent4) == 1  # NO repair while streaming


def test_exclusion_block_deduplicates_renamed_titles_per_project(env):
    _client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)
    s = SessionLocal()
    try:
        p = Project(
            channel_id=cid,
            title="Glute Bridge Lower Back Check",
            format="short",
            stage="PUBLISHED",
        )
        s.add(p)
        s.flush()
        pub = PublishingRecord(
            project_id=p.id,
            title="Stop Feeling Glute Bridges in Your Lower Back!",
            youtube_video_url="https://youtube.com/shorts/abc123",
        )
        mem = ChannelMemoryEvent(
            channel_id=cid,
            event_type="published_video",
            title="Stop Feeling Glute Bridges in Your Lower Back",
            status="ACCEPTED",
        )
        s.add_all([pub, mem])
        s.commit()

        block = format_already_covered_exclusion_block(s, cid)
        bullet_lines = [ln for ln in block.splitlines() if ln.startswith("- [")]
        assert len(bullet_lines) == 1
        assert "Stop Feeling Glute Bridges in Your Lower Back!" in bullet_lines[0]

        # Both old project title and renamed published title still match duplicate checks
        cov_old, _ = is_content_already_covered(s, cid, "Glute Bridge Lower Back Check")
        cov_new, _ = is_content_already_covered(s, cid, "Stop Feeling Glute Bridges in Your Lower Back!")
        assert cov_old is True
        assert cov_new is True
    finally:
        s.close()


def test_packet_route_does_not_stack_second_repair_after_runner_repair(env, monkeypatch: pytest.MonkeyPatch):
    client, SessionLocal = env
    cid = _seed_calkith(SessionLocal)
    s = SessionLocal()
    try:
        p = Project(channel_id=cid, title="Hollow Body Tuck Check", format="short", stage="SCRIPT_REVIEW")
        s.add(p)
        s.commit()
        s.refresh(p)
        pid = p.id
    finally:
        s.close()

    calls = {"n": 0}

    def _fake_claude(prompt_text, account_key=None, reference_image_paths=None, expected_stage_contract=None):
        calls["n"] += 1
        assert expected_stage_contract == "claude_production_packet"
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="SCHEMA_MISMATCH",
            message="Missing keys after 1 same-tab repair",
            data={
                "json_repair_attempted": True,
                "error_code": "MISSING_KEYS",
                "missing_keys": ["seo"],
                "raw_text": '{"concept": {"title": "X", "hook": "Y"}, "scenes": [{"scene_number": 1}], "thumbnail_prompt": "T"}',
            },
        )

    from app.adapters.claude import adapter as claude_adapter

    monkeypatch.setattr(claude_adapter, "run_prompt", _fake_claude)
    resp = client.post(f"/api/packets/projects/{pid}/generate", json={"service_key": "claude", "attach_approved_refs": False})
    assert resp.status_code == 200
    body = resp.json()
    assert calls["n"] == 1
    assert body["status"] == "PAUSED_FOR_HUMAN"
    assert body["repaired_once"] is True
    assert body["missing_keys"] == ["seo"]
