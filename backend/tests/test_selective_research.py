"""Tests for Competitor Teardown Research Mode & Safe Review-Only / Selective Push to Brain."""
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
from app.brain_service import assemble_stage_prompt, get_or_seed_channel_brain
from app.config import settings
from app.db import init_db
from app.main import app
from app.models import Channel, ChannelMemoryEvent, CompetitorTeardown, Project, ViralSynthesisReport
from app.packet_service import build_packet_generation_prompt


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_selective.sqlite"))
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


def _seed_channel(SessionLocal, name: str = "Calkith Training") -> int:
    s = SessionLocal()
    try:
        ch = Channel(
            slug="calkith-training",
            name=name,
            niche="Beginner calisthenics",
            brand_voice="Calm and precise.",
        )
        s.add(ch)
        s.commit()
        s.refresh(ch)
        brain = get_or_seed_channel_brain(s, ch.id)
        bible = dict(brain.bible or {})
        bible["researched_patterns"] = ["Manual baseline rule: keep frame 1 bright and uncluttered."]
        brain.bible = bible
        s.commit()
        return ch.id
    finally:
        s.close()


TEARDOWN_JSON = {
    "teardowns": [
        {
            "title": "Stop Flaring Push-Up Elbows in 28 Seconds",
            "channel_name": "AnonAnatomyLab",
            "url": "https://www.youtube.com/shorts/demo123",
            "views": "1.4M views",
            "publish_window": "unverified",
            "account_style": "AI faceless 2D anatomy animation",
            "video_length_sec": 28,
            "avg_cut_sec": 1.9,
            "hook_0_2s_visual": "Split-screen red X flare vs clean tucked elbow angle",
            "hook_0_2s_spoken": "Your shoulders hurt because your elbows flare wide.",
            "coaching_cues_style": "Short 2-word imperative cues timed to movement bottom",
            "visual_overlays_used": "Dashed alignment line + corner tempo pill",
            "audio_music_arc": "Swell on hook, duck to -20dB on form cue, mute drop before fix",
            "adaptable_takeaways": [
                {
                    "text": "Use dashed posture alignment line on frame 1 hook",
                    "tag": "adapt_recommended",
                    "rationale": "Matches monochrome sketch clarity without color",
                },
                {
                    "text": "Use loud red flashing alarm siren on wrong form",
                    "tag": "skip_for_brand",
                    "rationale": "Conflicts with calm monochrome Calkith tone",
                },
            ],
        }
    ],
    "implementable_for_channel": [
        {
            "pattern_name": "Quick Tempo Pill",
            "evidence_from_teardown": "Higher completion on concise tempo cue",
            "how_to_adapt_for_channel": "Show L1 2-1-1 TEMPO badge in top HUD during drill",
            "editing_and_audio_rule": "DROP_SILENT 0.4s before fix",
            "tag": "adapt_recommended",
        }
    ],
    "shortlisted_topics": [
        {
            "title": "Wall Slide Scapula Reset for Desk Posture",
            "hook": "Feel stiff between your shoulder blades after sitting?",
            "teaching_point": "Keep ribs down and elbows glued on the wall",
            "why_it_fits": "Zero equipment, clear side/back anatomy view",
        }
    ],
}


def test_synthesis_defaults_to_review_only_and_never_auto_pushes(env):
    client, SessionLocal = env
    cid = _seed_channel(SessionLocal)

    res = client.post(
        f"/api/brain/channels/{cid}/viral-research/synthesize",
        json={
            "research_mode": "competitor_teardown",
            "service_key": "gemini",
            "raw_json_override": json.dumps(TEARDOWN_JSON),
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["push_status"] == "REVIEW_ONLY"
    assert "Reference Only" in body["message"]

    rep = body["report"]
    assert rep["research_mode"] == "competitor_teardown"
    assert rep["push_status"] == "REVIEW_ONLY"
    assert len(rep["staged_takeaways"]) >= 3

    tags = {tk["tag"] for tk in rep["staged_takeaways"]}
    assert "adapt_recommended" in tags
    assert "skip_for_brand" in tags

    # Verify structured teardown row persisted all 9 fields cleanly
    s = SessionLocal()
    try:
        td = s.query(CompetitorTeardown).filter_by(channel_id=cid).first()
        assert td is not None
        assert td.research_mode == "competitor_teardown"
        assert td.account_style == "AI faceless 2D anatomy animation"
        assert td.video_length_sec == 28
        assert td.avg_cut_sec == 1.9
        assert "Split-screen" in td.hook_0_2s_visual
        assert "shoulders hurt" in td.hook_0_2s_spoken
        assert "2-word" in td.coaching_cues_style
        assert "Dashed alignment" in td.visual_overlays_used
        assert "mute drop" in td.audio_music_arc
        assert len(td.adaptable_takeaways) == 2

        # CRITICAL: ChannelBrain must remain UNTOUCHED (no auto-push!)
        brain = get_or_seed_channel_brain(s, cid)
        assert brain.bible.get("researched_patterns") == ["Manual baseline rule: keep frame 1 bright and uncluttered."]
        assert s.query(ChannelMemoryEvent).filter_by(channel_id=cid, event_type="research_note").count() == 0
    finally:
        s.close()


def test_keep_reference_only_and_selective_push_require_explicit_selection(env):
    client, SessionLocal = env
    cid = _seed_channel(SessionLocal)

    synth = client.post(
        f"/api/brain/channels/{cid}/viral-research/synthesize",
        json={
            "research_mode": "competitor_teardown",
            "raw_json_override": json.dumps(TEARDOWN_JSON),
        },
    ).json()
    rep_id = synth["report"]["id"]
    staged = synth["report"]["staged_takeaways"]

    # 1. Blind save-to-brain with zero checked rules MUST fail (400)
    bad = client.post(
        f"/api/brain/channels/{cid}/viral-research/save-to-brain",
        json={"report_id": rep_id},
    )
    assert bad.status_code == 400

    # 2. Keep as Reference Only leaves ChannelBrain untouched
    ref_only = client.post(
        f"/api/brain/channels/{cid}/viral-research/keep-reference-only",
        json={"report_id": rep_id},
    )
    assert ref_only.status_code == 200
    assert ref_only.json()["push_status"] == "REFERENCE_ONLY"

    # 3. Selectively push ONLY the first recommended takeaway
    chosen = next(tk for tk in staged if "dashed posture" in tk["text"].lower())
    skipped = next(tk for tk in staged if "alarm siren" in tk["text"].lower())

    push = client.post(
        f"/api/brain/channels/{cid}/viral-research/save-to-brain",
        json={
            "report_id": rep_id,
            "selected_takeaways": [
                {"id": chosen["id"], "text": chosen["text"], "tag": chosen["tag"]}
            ],
        },
    )
    assert push.status_code == 200, push.text
    pdata = push.json()
    assert pdata["added_count"] == 1
    assert pdata["report"]["push_status"] == "PARTIALLY_PUSHED"

    # Existing manual rule MUST remain untouched; skipped rule MUST NOT appear
    texts = pdata["researched_patterns"]
    assert "Manual baseline rule: keep frame 1 bright and uncluttered." in texts
    assert chosen["text"] in texts
    assert skipped["text"] not in texts


def test_mute_and_delete_adopted_rule_filter_prompts_and_preserve_report(env):
    client, SessionLocal = env
    cid = _seed_channel(SessionLocal)

    synth = client.post(
        f"/api/brain/channels/{cid}/viral-research/synthesize",
        json={
            "research_mode": "competitor_teardown",
            "raw_json_override": json.dumps(TEARDOWN_JSON),
        },
    ).json()
    rep_id = synth["report"]["id"]
    rule_text = "Use dashed posture alignment line on frame 1 hook"

    push = client.post(
        f"/api/brain/channels/{cid}/viral-research/save-to-brain",
        json={
            "report_id": rep_id,
            "selected_takeaways": [{"text": rule_text, "tag": "adapt_recommended"}],
        },
    ).json()
    rule_id = push["added_rules"][0]["id"]

    # Active rule appears in assemble_stage_prompt AND build_packet_generation_prompt
    s = SessionLocal()
    try:
        proj = Project(channel_id=cid, title="Scapula Wall Slides", format="short", target_duration_sec=30)
        s.add(proj)
        s.commit()
        s.refresh(proj)
        pid = proj.id

        a_active = assemble_stage_prompt(s, channel_id=cid, stage="script", project_id=pid, topic=proj.title)
        assert rule_text in a_active["prompt"]
        pkt_active = build_packet_generation_prompt(s, pid)
        assert rule_text in pkt_active["prompt"]
    finally:
        s.close()

    # Mute rule -> MUST vanish from BOTH prompt builders without deleting report
    tog = client.put(
        f"/api/brain/channels/{cid}/researched-patterns/{rule_id}",
        json={"status": "MUTED"},
    )
    assert tog.status_code == 200
    assert tog.json()["updated_rule"]["status"] == "MUTED"

    s = SessionLocal()
    try:
        proj = s.query(Project).filter_by(id=pid).first()
        a_muted = assemble_stage_prompt(s, channel_id=cid, stage="script", project_id=pid, topic=proj.title)
        assert rule_text not in a_muted["prompt"]
        pkt_muted = build_packet_generation_prompt(s, pid)
        assert rule_text not in pkt_muted["prompt"]
        # Manual baseline stays active
        assert "Manual baseline rule" in a_muted["prompt"]
    finally:
        s.close()

    # Delete rule -> removed from Channel Brain, original report & teardown stay intact!
    d = client.delete(f"/api/brain/channels/{cid}/researched-patterns/{rule_id}")
    assert d.status_code == 200
    assert rule_text not in d.json()["researched_patterns"]

    s = SessionLocal()
    try:
        assert s.query(ViralSynthesisReport).filter_by(id=rep_id).first() is not None
        assert s.query(CompetitorTeardown).filter_by(channel_id=cid).count() == 1
    finally:
        s.close()
