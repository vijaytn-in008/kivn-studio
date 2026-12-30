"""Tests for deduplicated image uploads (Flow + ChatGPT), upload_trigger fallback,
broken-download rejection, native quality preservation, Flow project URL linking,
and extra existing references for Scene 2 / Prompt #2+."""
from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.base import AdapterResult
from app.adapters.web_chat_runner import attach_reference_images_with_report, dedupe_existing_paths
from app.config import settings
from app.db import init_db
from app.inbox_service import detect_media_kind, handle_playwright_download
from app.main import app
from app.models import Asset, Channel, ChannelBrain, Project, Scene


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "creatoros_data_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "creatoros_db_path", str(tmp_path / "storage" / "db" / "test_flow_fix.sqlite"))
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


def test_all_adapters_have_aligned_upload_selectors():
    root = Path(__file__).resolve().parents[1] / "app" / "adapters"
    for svc in ("chatgpt", "google_flow", "gemini", "claude"):
        cfg = json.loads((root / svc / "selectors.json").read_text(encoding="utf-8"))
        assert cfg.get("file_input_selectors"), f"{svc} missing file_input_selectors"
        assert cfg.get("upload_trigger_selectors"), f"{svc} missing upload_trigger_selectors"


def test_dedupe_existing_paths_removes_duplicates_and_caps(tmp_path: Path):
    f1 = tmp_path / "a.png"
    f2 = tmp_path / "b.png"
    f3 = tmp_path / "c.png"
    f4 = tmp_path / "d.png"
    for f in (f1, f2, f3, f4):
        f.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    missing = str(tmp_path / "missing.png")

    uniq, miss = dedupe_existing_paths([str(f1), str(f2), str(f1), str(f3), str(f4), missing], max_files=3)
    assert len(uniq) == 3
    assert uniq == [str(f1.resolve()), str(f2.resolve()), str(f3.resolve())]
    assert miss == [missing]


def test_attach_reference_images_uses_upload_trigger_when_input_hidden(tmp_path: Path):
    img = tmp_path / "ref.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 32)
    chosen: list = []

    class FakeFC:
        def is_multiple(self):
            return True

        def set_files(self, files):
            chosen.extend(files if isinstance(files, list) else [files])

    class FakeFCInfo:
        value = FakeFC()

    class FakeLocator:
        def __init__(self, count_val=0, visible=False):
            self._count = count_val
            self._visible = visible
            self.first = self

        def count(self):
            return self._count

        def is_visible(self, timeout=500):
            return self._visible

        def click(self, timeout=2500):
            return None

    class FakePage:
        def locator(self, sel):
            if sel == "button[aria-label='Add']":
                return FakeLocator(count_val=1, visible=True)
            return FakeLocator(count_val=0, visible=False)

        @contextmanager
        def expect_file_chooser(self, timeout=2500):
            yield FakeFCInfo()

    rep = attach_reference_images_with_report(
        FakePage(),
        {
            "upload_selectors": ["input[type='file']"],
            "upload_trigger_selectors": ["button[aria-label='Add']"],
        },
        [str(img), str(img)],  # duplicated on purpose
        max_files=3,
        wait_for_previews=False,
    )
    assert rep["attached"] == [str(img.resolve())]
    assert chosen == [str(img.resolve())]
    assert rep["method"] == "file_chooser:button[aria-label='Add']"
    assert rep["errors"] == []


def test_attach_reference_images_reports_real_error_when_no_control_found(tmp_path: Path):
    img = tmp_path / "ref.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"2" * 32)

    class EmptyLocator:
        first = property(lambda self: self)

        def count(self):
            return 0

    class EmptyPage:
        def locator(self, sel):
            loc = EmptyLocator()
            loc.first = loc
            return loc

    rep = attach_reference_images_with_report(
        EmptyPage(),
        {"file_input_selectors": ["input[type='file']"], "upload_trigger_selectors": ["button.missing"]},
        [str(img)],
        wait_for_previews=False,
    )
    assert rep["attached"] == []
    assert len(rep["errors"]) >= 1


def test_detect_media_kind_rejects_html_and_error_bodies(tmp_path: Path):
    html_mp4 = tmp_path / "fake.mp4"
    html_mp4.write_bytes(b"<!DOCTYPE html><html><body>Error 403</body></html>")
    assert detect_media_kind(html_mp4) == (None, "")

    json_png = tmp_path / "fake.png"
    json_png.write_bytes(b'{"error": "rate_limit"}')
    assert detect_media_kind(json_png) == (None, "")

    # Truncated/corrupt mp4 should also be rejected
    bad_mp4 = tmp_path / "broken.mp4"
    bad_mp4.write_bytes(b"not a real video file at all")
    assert detect_media_kind(bad_mp4) == (None, "")

    # Real WebP magic bytes detected cleanly
    webp_bytes = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32
    real_webp = tmp_path / "good.webp"
    real_webp.write_bytes(webp_bytes)
    assert detect_media_kind(real_webp) == ("image", ".webp")


def test_handle_playwright_download_rejects_html_and_keeps_original_png(env):
    _client, SessionLocal, storage_dir = env
    db = SessionLocal()
    try:
        ch = Channel(name="DL Test", slug="dl-test", niche="calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        proj = Project(channel_id=ch.id, title="DL Project", format="short", stage="FLOW_QUEUED")
        db.add(proj)
        db.commit()
        db.refresh(proj)
        db.add(Scene(project_id=proj.id, scene_number=1, subject="Push-up", duration_sec=5.0))
        db.commit()
    finally:
        db.close()

    # HTML error page disguised as .mp4 must be rejected cleanly (never saved as .bin/.mp4)
    fake = storage_dir / "bad_download.mp4"
    fake.write_bytes(b"<html><body>Login required</body></html>")
    bad_res = handle_playwright_download(fake, suggested_name="scene1.mp4")
    assert bad_res["imported"] is False
    assert bad_res["reason"] == "invalid_or_error_download"

    # Real PNG keeps its exact bytes and permanent_copy remains on disk
    from PIL import Image

    good = storage_dir / "good_src.png"
    Image.new("RGB", (64, 64), (244, 243, 238)).save(good, format="PNG")
    orig_bytes = good.read_bytes()
    good_res = handle_playwright_download(good, suggested_name="hero_frame.png")
    assert good_res["imported"] is True
    assert good_res["media_kind"] == "image"
    saved_copy = Path(good_res["saved_copy_path"])
    assert saved_copy.exists()
    assert saved_copy.read_bytes() == orig_bytes


def test_flow_project_url_and_extra_refs_for_scene_two(env, monkeypatch):
    client, SessionLocal, storage_dir = env
    db = SessionLocal()
    try:
        ch = Channel(name="Flow Link Channel", slug="flow-link", niche="calisthenics")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        db.add(ChannelBrain(channel_id=ch.id))
        proj = Project(channel_id=ch.id, title="Wall Pushup Flow Link", format="short", stage="FLOW_QUEUED")
        db.add(proj)
        db.commit()
        db.refresh(proj)
        s1 = Scene(project_id=proj.id, scene_number=1, subject="Wall push-up start", flow_prompt="Scene 1 pose", duration_sec=5.0)
        s2 = Scene(project_id=proj.id, scene_number=2, subject="Wall push-up fix", flow_prompt="Scene 2 pose", duration_sec=5.0)
        db.add_all([s1, s2])
        db.flush()

        ref_dir = storage_dir / "refs"
        ref_dir.mkdir(parents=True, exist_ok=True)
        r1 = ref_dir / "scene1_frame.png"
        r1.write_bytes(b"\x89PNG\r\n\x1a\n" + b"A" * 64)
        a1 = Asset(
            asset_uid="ASSET-FRAM-S1TEST",
            channel_id=ch.id,
            project_id=proj.id,
            asset_type="scene_reference",
            name="Scene 1 Captured Frame",
            file_path=str(r1.relative_to(storage_dir)),
            approval_status="APPROVED",
        )
        db.add(a1)
        db.commit()
        pid, s2_id = proj.id, s2.id
    finally:
        db.close()

    # Save linked Flow project URL
    put = client.put(
        f"/api/flow/projects/{pid}/flow-url",
        json={"flow_project_url": "https://flow.google.com/project/abc123"},
    )
    assert put.status_code == 200
    assert put.json()["flow_project_url"] == "https://flow.google.com/project/abc123"

    q = client.get(f"/api/flow/projects/{pid}/queue")
    assert q.status_code == 200
    assert q.json()["flow_project_url"] == "https://flow.google.com/project/abc123"
    assert any(r["asset_uid"] == "ASSET-FRAM-S1TEST" for r in q.json()["available_references"])

    captured: dict = {}

    def fake_submit(**kwargs):
        captured.update(kwargs)
        return AdapterResult(
            status="PAUSED_FOR_HUMAN",
            pause_reason="READY_TO_GENERATE",
            message="Prepared Scene 2.",
            external_url="https://flow.google.com/project/abc123",
            data={"attached_files": kwargs.get("reference_image_paths") or [], "attach_errors": []},
        )

    monkeypatch.setattr("app.api.flow_routes.submit_scene_prompt", fake_submit)

    prep = client.post(
        f"/api/flow/scenes/{s2_id}/prepare-in-flow",
        json={"extra_reference_asset_ids": ["ASSET-FRAM-S1TEST"]},
    )
    assert prep.status_code == 200
    assert captured["flow_project_url"] == "https://flow.google.com/project/abc123"
    assert len(captured["reference_image_paths"]) == 1
    assert captured["reference_image_paths"][0].endswith("scene1_frame.png")
    assert "reference_files" not in captured
