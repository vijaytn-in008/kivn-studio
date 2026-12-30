"""Phase 1 — Per-project Inbox Capture, Magic-Byte Image/Video Routing & Downloads Watcher.

Key guarantees:
- Playwright downloads are copied/saved BEFORE Chromium closes and deletes temp files.
- Watched Downloads folders ignore partial files (.crdownload, .part, .tmp, .partial) and wait
  for file size stability before probing/importing.
- Image magic bytes (.png/.jpg/.webp/.gif) route directly to Asset Library (`scene_reference`,
  auto-approved for that project) and attach to the active scene — never rejected by video ffprobe.
- Video files (including extensionless Flow UUIDs) route through real `ffprobe` verification and
  attach to the active scene as `GeneratedClip`.
- Re-tagging works cleanly in one click for both video clips and image frames.
"""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.adapters.google_flow.adapter import verify_video_clip
from app.config import settings
from app.models import (
    AgentLog,
    AppSetting,
    Asset,
    GeneratedClip,
    InboxItem,
    Project,
    Scene,
)
from app.timing import record_stage_change

logger = logging.getLogger("kivn.inbox")

PARTIAL_EXTENSIONS = {".crdownload", ".part", ".tmp", ".partial", ".download"}
EXCLUDED_QA_TAGS = {"FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}

_target_lock = threading.Lock()
_watch_lock = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_stem(name: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(name or "capture").stem).strip("_")
    return stem[:72] or "capture"


def project_inbox_dir(project_id: int) -> Path:
    folder = settings.data_dir / "projects" / str(project_id) / "inbox"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    return folder


def is_partial_download(path: Path) -> bool:
    name = path.name
    if not name or name.startswith("."):
        return True
    suffix = path.suffix.lower()
    if suffix in PARTIAL_EXTENSIONS:
        return True
    lower = name.lower()
    return any(lower.endswith(ext) for ext in PARTIAL_EXTENSIONS)


def wait_for_stable_file(
    path: Path,
    *,
    min_stable_sec: float = 1.2,
    max_wait_sec: float = 4.0,
    poll_interval_sec: float = 0.4,
) -> bool:
    """Ignore partial download extensions and wait until file size > 0 stays constant."""
    if not path.exists() or not path.is_file() or is_partial_download(path):
        return False

    deadline = time.monotonic() + max(max_wait_sec, min_stable_sec + poll_interval_sec)
    last_size: int | None = None
    stable_since: float | None = None

    while time.monotonic() <= deadline:
        if not path.exists() or is_partial_download(path):
            return False
        try:
            size = path.stat().st_size
        except OSError:
            return False

        now = time.monotonic()
        if size > 0 and size == last_size:
            if stable_since is None:
                stable_since = now
            if (now - stable_since) >= min_stable_sec:
                return True
        else:
            last_size = size
            stable_since = now if size > 0 else None

        time.sleep(min(poll_interval_sec, max(0.05, min_stable_sec / 2.0)))

    return False


def detect_media_kind(path: Path) -> tuple[str | None, str]:
    """Identify image vs video vs audio via magic bytes first (handles extensionless Flow downloads).

    Explicitly rejects HTML/JSON/XML/text error pages so broken responses are never saved as media.
    """
    try:
        head = path.read_bytes()[:64]
    except OSError:
        return None, ""

    if not head:
        return None, ""

    # Reject HTML/JSON/XML/error bodies immediately even if filename ends in .png or .mp4
    stripped_head = head.lstrip().lower()
    if (
        stripped_head.startswith(b"<!doctype")
        or stripped_head.startswith(b"<html")
        or stripped_head.startswith(b"<?xml")
        or stripped_head.startswith(b"<head")
        or stripped_head.startswith(b'{"error')
        or stripped_head.startswith(b"access denied")
        or stripped_head.startswith(b"forbidden")
    ):
        return None, ""

    if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image", ".png"
    if len(head) >= 3 and head[:3] == b"\xff\xd8\xff":
        return "image", ".jpg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", ".webp"
    if len(head) >= 6 and head[:6] in (b"GIF87a", b"GIF89a"):
        return "image", ".gif"

    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio", ".wav"
    if len(head) >= 3 and (head[:3] == b"ID3" or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)):
        return "audio", ".mp3"
    if len(head) >= 4 and head[:4] in (b"fLaC", b"OggS"):
        return "audio", (".flac" if head[:4] == b"fLaC" else ".ogg")

    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand.startswith(b"M4A"):
            return "audio", ".m4a"
        if brand in (b"avif", b"avis", b"mif1", b"msf1", b"heic", b"heix"):
            return "image", ".avif"
        return ("video", ".mov") if brand == b"qt  " else ("video", ".mp4")
    if len(head) >= 4 and head[:4] == b"\x1a\x45\xdf\xa3":
        ext = path.suffix.lower()
        return "video", (".mkv" if ext == ".mkv" else ".webm")

    ext = path.suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio", ext
    if ext in VIDEO_EXTS:
        probe = verify_video_clip(path)
        return ("video", ext) if probe.get("verified") else (None, "")
    if ext in IMAGE_EXTS:
        return "image", (".jpg" if ext == ".jpeg" else ext)

    # Fallback probe ONLY when magic bytes didn't match known images/error bodies
    probe = verify_video_clip(path)
    if probe.get("verified"):
        return "video", ".mp4"
    return None, ""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def recompute_scene_and_project_status(
    db: Session,
    project_id: int,
    scene_ids: set[int],
) -> dict[int, str]:
    """Keep scene & project workflow status + stage timings honest after clip edits/imports."""
    db.flush()
    all_clips = db.query(GeneratedClip).filter_by(project_id=project_id).all()
    clips_by_scene: dict[int, list[GeneratedClip]] = {}
    for c in all_clips:
        if c.scene_id is not None:
            clips_by_scene.setdefault(c.scene_id, []).append(c)

    def _usable(c: GeneratedClip) -> bool:
        return bool(c.verified) and (c.qa_status or "").upper() not in EXCLUDED_QA_TAGS

    updated_statuses: dict[int, str] = {}
    for sid in scene_ids:
        sc = db.query(Scene).filter_by(id=sid, project_id=project_id).first()
        if not sc:
            continue
        sc_clips = clips_by_scene.get(sid, [])
        if any(_usable(c) for c in sc_clips):
            sc.status = "COMPLETED"
        elif sc_clips:
            sc.status = "CLIP_ERROR" if all(not c.verified for c in sc_clips) else "PLANNED"
        else:
            sc.status = "PLANNED"
        updated_statuses[sid] = sc.status

    all_scenes = db.query(Scene).filter_by(project_id=project_id).all()
    project = db.query(Project).filter_by(id=project_id).first()
    if project and all_scenes:
        all_ok = all(any(_usable(c) for c in clips_by_scene.get(s.id, [])) for s in all_scenes)
        prev_stage = project.stage
        if all_ok and project.stage == "FLOW_QUEUED":
            project.stage = "CLIPS_GENERATED"
        elif not all_ok and project.stage == "CLIPS_GENERATED":
            project.stage = "FLOW_QUEUED"
        if project.stage != prev_stage:
            record_stage_change(db, project, old_stage=prev_stage, new_stage=project.stage)

        # Phase 4 Auto-Chain: when all required clips pass ffprobe & Gate 1 + timing.json exist,
        # free browser RAM, assemble timeline from timing.json, run QA, and advance directly to HUMAN_REVIEW (Gate 2)
        if all_ok and project.stage == "CLIPS_GENERATED":
            from app.audio_first_service import load_project_timing_json
            from app.models import ProductionPacket

            pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
            if pkt and pkt.gate1_approved and load_project_timing_json(project_id) is not None:
                try:
                    from app.api.editing_routes import auto_assemble_from_timing

                    auto_assemble_from_timing(db, project_id, free_browser_ram=True)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Auto-chain FFmpeg assembly deferred on project #%s: %s", project_id, exc)
    return updated_statuses


def get_active_flow_target(db: Session) -> dict[str, Any] | None:
    with _target_lock:
        row = db.query(AppSetting).filter_by(key="active_flow_target").first()
        if row and isinstance(row.value, dict) and row.value.get("project_id"):
            return dict(row.value)
        return None


def set_active_flow_target(db: Session, project_id: int, scene_id: int | None) -> dict[str, Any]:
    with _target_lock:
        val = {
            "project_id": int(project_id),
            "scene_id": int(scene_id) if scene_id is not None else None,
            "updated_at": _utcnow().isoformat(),
        }
        row = db.query(AppSetting).filter_by(key="active_flow_target").first()
        if not row:
            row = AppSetting(key="active_flow_target", value=val, description="Active Flow capture target")
            db.add(row)
        else:
            row.value = val
        db.commit()
        return val


def resolve_fallback_target(db: Session) -> tuple[int | None, int | None]:
    """Resolve explicit active target, or fallback to latest active Flow/Assets project + incomplete scene."""
    target = get_active_flow_target(db)
    if target:
        pid = int(target["project_id"])
        sid = int(target["scene_id"]) if target.get("scene_id") else None
        if db.query(Project).filter_by(id=pid).first():
            if sid and db.query(Scene).filter_by(id=sid, project_id=pid).first():
                return pid, sid
            first_scene = (
                db.query(Scene)
                .filter_by(project_id=pid)
                .order_by(Scene.scene_number.asc())
                .first()
            )
            return pid, (first_scene.id if first_scene else None)

    proj = (
        db.query(Project)
        .filter(Project.stage.in_(["FLOW_QUEUED", "ASSETS_READY", "SCRIPT_APPROVED", "CLIPS_GENERATED"]))
        .order_by(Project.updated_at.desc())
        .first()
    )
    if not proj:
        proj = db.query(Project).order_by(Project.updated_at.desc()).first()
    if not proj:
        return None, None
    sc = (
        db.query(Scene)
        .filter(Scene.project_id == proj.id, Scene.status != "COMPLETED")
        .order_by(Scene.scene_number.asc())
        .first()
    ) or (
        db.query(Scene).filter_by(project_id=proj.id).order_by(Scene.scene_number.asc()).first()
    )
    return proj.id, (sc.id if sc else None)


def get_downloads_watch_config(db: Session) -> dict[str, Any]:
    row = db.query(AppSetting).filter_by(key="downloads_watch").first()
    default_cfg = {
        "enabled": True,
        "folder_path": str(Path.home() / "Downloads"),
        "auto_attach_active_scene": True,
        "watch_since_ts": _utcnow().timestamp(),
    }
    if not row or not isinstance(row.value, dict):
        row = AppSetting(key="downloads_watch", value=default_cfg, description="Configurable Downloads folder watcher")
        db.add(row)
        db.commit()
        return default_cfg
    merged = dict(default_cfg)
    merged.update(row.value)
    return merged


def set_downloads_watch_config(
    db: Session,
    *,
    enabled: bool | None = None,
    folder_path: str | None = None,
    auto_attach_active_scene: bool | None = None,
    watch_since_ts: float | None = None,
) -> dict[str, Any]:
    cfg = get_downloads_watch_config(db)
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if folder_path is not None:
        cfg["folder_path"] = str(folder_path).strip()
    if auto_attach_active_scene is not None:
        cfg["auto_attach_active_scene"] = bool(auto_attach_active_scene)
    if watch_since_ts is not None:
        cfg["watch_since_ts"] = float(watch_since_ts)

    row = db.query(AppSetting).filter_by(key="downloads_watch").first()
    if not row:
        row = AppSetting(key="downloads_watch", value=cfg)
        db.add(row)
    else:
        row.value = cfg
    db.commit()
    return cfg


def _attach_uid_to_scene(scene: Scene, asset_uid: str) -> None:
    refs = list(scene.reference_asset_ids or [])
    if asset_uid not in refs:
        refs.append(asset_uid)
        scene.reference_asset_ids = refs


def _detach_uid_from_scene(scene: Scene, asset_uid: str) -> None:
    refs = [u for u in (scene.reference_asset_ids or []) if u != asset_uid]
    scene.reference_asset_ids = refs


def _save_lossless_png(source_path: Path, dest: Path) -> None:
    """Convert non-PNG image to lossless full-resolution PNG preserving EXIF orientation, ICC profile & DPI."""
    from PIL import Image, ImageOps

    with Image.open(source_path) as raw_im:
        im = ImageOps.exif_transpose(raw_im)
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        out_im = im.convert("RGBA" if has_alpha else "RGB")
        save_kwargs: dict[str, Any] = {"format": "PNG", "compress_level": 6}
        if raw_im.info.get("icc_profile"):
            save_kwargs["icc_profile"] = raw_im.info["icc_profile"]
        if raw_im.info.get("dpi"):
            save_kwargs["dpi"] = raw_im.info["dpi"]
        out_im.save(dest, **save_kwargs)


def ingest_file_to_project_inbox(
    db: Session,
    source_path: Path,
    *,
    project_id: int,
    scene_id: int | None = None,
    source: str = "downloads_watcher",
    suggested_name: str | None = None,
    move_source: bool = False,
) -> dict[str, Any]:
    """Save downloaded media into `storage/projects/<id>/inbox/`, route image vs video, deduplicate."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")

    if not source_path.exists() or not source_path.is_file():
        raise ValueError(f"Source file missing: {source_path}")

    media_kind, ext = detect_media_kind(source_path)
    if not media_kind:
        return {"imported": False, "skipped": True, "reason": "unsupported_or_corrupt_media"}

    file_size = source_path.stat().st_size
    file_hash = _sha256_file(source_path)

    existing = (
        db.query(InboxItem)
        .filter_by(project_id=project_id, file_hash=file_hash)
        .first()
    )
    if existing:
        return {"imported": False, "duplicate": True, "inbox_item_id": existing.id}

    scene: Scene | None = None
    if scene_id is not None:
        scene = db.query(Scene).filter_by(id=scene_id, project_id=project_id).first()

    inbox_dir = project_inbox_dir(project_id)
    stamp = _utcnow().strftime("%Y%m%d_%H%M%S_%f")[:19]
    stem = _safe_stem(suggested_name or source_path.name)
    prefix = f"s{scene.scene_number:02d}_" if scene else ""
    # Preserve ORIGINAL native full-quality format & bytes (.png/.jpg/.webp/.gif/.mp4/.webm)
    # — avoids broken Pillow re-encodes, color shifts, or unsupported WebP/AVIF conversions.
    dest = inbox_dir / f"{prefix}{stamp}_{stem}{ext}"
    if move_source:
        shutil.move(str(source_path), str(dest))
    else:
        shutil.copy2(str(source_path), str(dest))
    try:
        dest.chmod(0o600)
    except OSError:
        pass

    rel_inbox = str(dest.relative_to(settings.data_dir))
    details: dict[str, Any] = {"original_name": suggested_name or source_path.name}
    attached_clip_id: int | None = None
    attached_asset_id: int | None = None
    item_status = "IMPORTED" if scene else "UNASSIGNED"

    if media_kind == "image":
        from PIL import Image

        width, height = 0, 0
        try:
            with Image.open(dest) as im:
                width, height = im.size
                im.verify()
        except Exception as exc:  # noqa: BLE001
            dest.unlink(missing_ok=True)
            return {"imported": False, "skipped": True, "reason": f"invalid_image: {exc}"}

        uid = f"ASSET-FRAM-{uuid.uuid4().hex[:6].upper()}"
        label = (
            f"Scene {scene.scene_number} Still Frame"
            if scene
            else f"Inbox Still ({_safe_stem(suggested_name or source_path.name)})"
        )
        asset = Asset(
            asset_uid=uid,
            channel_id=project.channel_id,
            project_id=project.id,
            asset_type="scene_reference",
            name=label,
            description=f"Auto-captured still reference ({width}×{height}, source: {source}).",
            file_path=rel_inbox,
            version=1,
            reusable=False,
            approval_status="APPROVED",
            relations={
                "original_filename": suggested_name or source_path.name,
                "size_bytes": file_size,
                "width": width,
                "height": height,
                "inbox_source": source,
            },
        )
        db.add(asset)
        db.flush()
        attached_asset_id = asset.id
        details.update({"asset_uid": asset.asset_uid, "width": width, "height": height})
        if scene is not None:
            _attach_uid_to_scene(scene, asset.asset_uid)

        db.add(
            AgentLog(
                project_id=project.id,
                level="INFO",
                adapter="inbox_capture",
                message=(
                    f"Captured still image {asset.asset_uid} ({width}×{height}) via {source}"
                    + (f" → attached as reference on Scene #{scene.scene_number}." if scene else " → Inbox (unassigned).")
                ),
            )
        )
    elif media_kind == "audio":
        from app.adapters.video_editor.qa_checks import check_audio_track
        from app.models import AppSetting, EditingProject, MusicLibraryTrack

        chk = check_audio_track(dest)
        if not chk.get("ok"):
            dest.unlink(missing_ok=True)
            return {"imported": False, "skipped": True, "reason": f"invalid_audio: {chk.get('error')}"}

        chan_music_dir = settings.data_dir / "channels" / str(project.channel_id) / "music"
        chan_music_dir.mkdir(parents=True, exist_ok=True)
        try:
            chan_music_dir.chmod(0o700)
        except OSError:
            pass
        lib_dest = chan_music_dir / dest.name
        shutil.copy2(str(dest), str(lib_dest))
        rel_lib = str(lib_dest.relative_to(settings.data_dir))

        meta_row = db.query(AppSetting).filter_by(key=f"flow_music_pending:{project.id}").first()
        meta = dict(meta_row.value or {}) if meta_row and isinstance(meta_row.value, dict) else {}

        track = MusicLibraryTrack(
            channel_id=project.channel_id,
            title=str(meta.get("title") or f"Flow Music — {_safe_stem(suggested_name or source_path.name)}"),
            mood=str(meta.get("mood") or "calm minimalist pulse"),
            bpm=meta.get("bpm") or 90,
            duration_sec=float(chk.get("duration_sec") or 0.0),
            prompt=str(meta.get("prompt") or ""),
            file_path=rel_lib,
            plan_note=str(meta.get("plan_note") or "Google Flow Music download — verify commercial rights before monetizing"),
            approved=True,
        )
        db.add(track)
        db.flush()

        edit = db.query(EditingProject).filter_by(project_id=project.id).first()
        if not edit:
            edit = EditingProject(project_id=project.id, backend="ffmpeg", timeline={})
            db.add(edit)
        tl = dict(edit.timeline or {})
        tl["music_path"] = rel_inbox
        tl["music_check"] = chk
        tl["music_track_id"] = track.id
        edit.timeline = tl
        details.update({**chk, "music_track_id": track.id, "library_path": rel_lib})
        item_status = "IMPORTED"
        db.add(
            AgentLog(
                project_id=project.id,
                level="INFO",
                adapter="flow_music_capture",
                message=f"Captured Flow Music '{track.title}' ({track.duration_sec}s) → saved to Music Library (#{track.id}) & attached to timeline.",
            )
        )
    else:
        probe = verify_video_clip(dest)
        verified = bool(probe.get("verified"))
        clip = GeneratedClip(
            project_id=project.id,
            scene_id=scene.id if scene else None,
            file_path=rel_inbox,
            source_adapter=source,
            duration_sec=probe.get("duration_sec"),
            width=probe.get("width"),
            height=probe.get("height"),
            verified=verified,
            qa_status="PASS" if verified else "FAILED",
        )
        db.add(clip)
        db.flush()
        attached_clip_id = clip.id
        details.update(probe)
        if not verified:
            item_status = "FAILED"
        if scene is not None:
            recompute_scene_and_project_status(db, project.id, {scene.id})
        db.add(
            AgentLog(
                project_id=project.id,
                level="INFO" if verified else "ERROR",
                adapter="inbox_capture",
                message=(
                    f"Captured video Clip #{clip.id} ({probe.get('width')}×{probe.get('height')}, {probe.get('duration_sec')}s) via {source}"
                    + (f" → attached to Scene #{scene.scene_number}." if scene else " → Inbox (unassigned).")
                    if verified
                    else f"Captured file failed ffprobe check: {probe.get('error')}"
                ),
            )
        )

    item = InboxItem(
        project_id=project.id,
        scene_id=scene.id if scene else None,
        media_kind=media_kind,
        source=source,
        source_path=None if move_source else str(source_path),
        inbox_path=rel_inbox,
        file_hash=file_hash,
        file_size=file_size,
        mime_or_ext=ext,
        attached_clip_id=attached_clip_id,
        attached_asset_id=attached_asset_id,
        status=item_status,
        details=details,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {
        "imported": True,
        "inbox_item_id": item.id,
        "media_kind": media_kind,
        "status": item_status,
        "scene_id": item.scene_id,
        "attached_clip_id": attached_clip_id,
        "attached_asset_id": attached_asset_id,
        "inbox_path": rel_inbox,
        "details": details,
    }


def scan_downloads_folder(
    db: Session,
    project_id: int,
    *,
    scene_id: int | None = None,
    min_stable_sec: float = 1.2,
    ignore_since_ts: bool = False,
) -> dict[str, Any]:
    """Scan configured Downloads folder safely, guarding partial downloads and avoiding duplicates."""
    cfg = get_downloads_watch_config(db)
    if not cfg.get("enabled"):
        return {"scanned": 0, "imported": [], "skipped_partial": 0, "enabled": False}

    folder = Path(cfg.get("folder_path") or "").expanduser()
    if not folder.exists() or not folder.is_dir():
        return {
            "scanned": 0,
            "imported": [],
            "skipped_partial": 0,
            "enabled": True,
            "folder_missing": str(folder),
        }

    if scene_id is None and cfg.get("auto_attach_active_scene", True):
        _, fallback_scene = resolve_fallback_target(db)
        target = get_active_flow_target(db)
        if target and int(target["project_id"]) == project_id and target.get("scene_id"):
            scene_id = int(target["scene_id"])
        else:
            scene_id = fallback_scene

    watch_since = 0.0 if ignore_since_ts else float(cfg.get("watch_since_ts") or 0.0)
    already_seen_sources = {
        (row.source_path, row.file_size)
        for row in db.query(InboxItem).filter_by(project_id=project_id).all()
        if row.source_path
    }

    if not _watch_lock.acquire(blocking=False):
        return {
            "scanned": 0,
            "imported": [],
            "skipped_partial": 0,
            "busy": True,
            "folder_path": str(folder),
            "enabled": True,
        }
    try:
        scanned = 0
        skipped_partial = 0
        imported: list[dict[str, Any]] = []
        candidates = sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0.0)
        for entry in candidates:
            if not entry.is_file():
                continue
            if is_partial_download(entry):
                skipped_partial += 1
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if watch_since and st.st_mtime < (watch_since - 2.0):
                continue
            if (str(entry), st.st_size) in already_seen_sources:
                continue

            scanned += 1
            if not wait_for_stable_file(entry, min_stable_sec=min_stable_sec):
                skipped_partial += 1
                continue

            res = ingest_file_to_project_inbox(
                db,
                entry,
                project_id=project_id,
                scene_id=scene_id,
                source="downloads_watcher",
                move_source=False,
            )
            if res.get("imported"):
                imported.append(res)

        return {
            "scanned": scanned,
            "imported": imported,
            "skipped_partial": skipped_partial,
            "folder_path": str(folder),
            "enabled": True,
        }
    finally:
        _watch_lock.release()


def retag_inbox_item(
    db: Session,
    item_id: int,
    *,
    scene_id: int | None = None,
    qa_status: str | None = None,
    source_adapter: str | None = None,
) -> dict[str, Any]:
    """One-click re-tag or move to another scene for BOTH video clips and still-image frames."""
    item = db.query(InboxItem).filter_by(id=item_id).first()
    if not item:
        raise ValueError(f"Inbox item #{item_id} not found.")

    old_scene_id = item.scene_id
    target_scene: Scene | None = None
    affected_scenes: set[int] = set()
    if old_scene_id is not None:
        affected_scenes.add(old_scene_id)

    if scene_id is not None:
        target_scene = db.query(Scene).filter_by(id=scene_id, project_id=item.project_id).first()
        if not target_scene:
            raise ValueError(f"Target scene #{scene_id} not found in Project #{item.project_id}.")
        item.scene_id = target_scene.id
        affected_scenes.add(target_scene.id)

    if item.media_kind == "video" and item.attached_clip_id:
        clip = db.query(GeneratedClip).filter_by(id=item.attached_clip_id).first()
        if clip:
            if target_scene is not None:
                clip.scene_id = target_scene.id
            if source_adapter is not None and source_adapter.strip():
                clip.source_adapter = source_adapter.strip()[:80]
            if qa_status is not None and qa_status.strip():
                cleaned = re.sub(r"[^A-Z0-9_]+", "_", qa_status.strip().upper()).strip("_")[:40]
                if cleaned in {"PASS", "APPROVED"} and not clip.verified:
                    raise PermissionError("Cannot mark corrupt/unverified clip PASS.")
                clip.qa_status = cleaned
            recompute_scene_and_project_status(db, item.project_id, affected_scenes)
            item.status = "FAILED" if clip.qa_status in EXCLUDED_QA_TAGS else "RETAGGED"

    elif item.media_kind == "image" and item.attached_asset_id:
        asset = db.query(Asset).filter_by(id=item.attached_asset_id).first()
        if asset:
            if target_scene is not None and target_scene.id != old_scene_id:
                if old_scene_id is not None:
                    old_sc = db.query(Scene).filter_by(id=old_scene_id).first()
                    if old_sc:
                        _detach_uid_from_scene(old_sc, asset.asset_uid)
                _attach_uid_to_scene(target_scene, asset.asset_uid)
                asset.name = f"Scene {target_scene.scene_number} Still Frame"
            if qa_status is not None:
                up = qa_status.strip().upper()
                if up in {"REJECTED", "WRONG_CLIP", "FAILED", "NEEDS_REDO"}:
                    asset.approval_status = "REJECTED"
                    if target_scene is None and old_scene_id is not None:
                        old_sc = db.query(Scene).filter_by(id=old_scene_id).first()
                        if old_sc:
                            _detach_uid_from_scene(old_sc, asset.asset_uid)
                elif up in {"PASS", "APPROVED"}:
                    asset.approval_status = "APPROVED"
                    sc_attach = target_scene or (
                        db.query(Scene).filter_by(id=old_scene_id).first() if old_scene_id else None
                    )
                    if sc_attach:
                        _attach_uid_to_scene(sc_attach, asset.asset_uid)
            item.status = "RETAGGED"

    db.add(
        AgentLog(
            project_id=item.project_id,
            level="INFO",
            adapter="inbox_capture",
            message=f"Re-tagged Inbox #{item.id} ({item.media_kind}) → scene_id={item.scene_id}, status={item.status}.",
        )
    )
    db.commit()
    db.refresh(item)
    return {
        "inbox_item_id": item.id,
        "media_kind": item.media_kind,
        "scene_id": item.scene_id,
        "status": item.status,
    }


def handle_playwright_download(temp_file: Path, suggested_name: str | None = None) -> dict[str, Any]:
    """Thread-safe entry point invoked from BrowserRuntime when Chromium finishes a download.

    Strictly validates media magic bytes (rejecting HTML/JSON error bodies and broken files
    instead of saving them as `.bin`), preserves original native full-quality bytes without
    forced re-encoding, and keeps a permanent readable copy in `storage/downloads_captured/`.
    """
    from app import db as app_db

    if not temp_file.exists() or temp_file.stat().st_size == 0:
        temp_file.unlink(missing_ok=True)
        return {"imported": False, "reason": "empty_download"}

    media_kind, real_ext = detect_media_kind(temp_file)
    if not media_kind or not real_ext:
        logger.warning("Rejected non-media or corrupted Playwright download: %s", suggested_name or temp_file.name)
        temp_file.unlink(missing_ok=True)
        return {"imported": False, "skipped": True, "reason": "invalid_or_error_download"}

    captured_dir = settings.data_dir / "downloads_captured"
    captured_dir.mkdir(parents=True, exist_ok=True)
    try:
        captured_dir.chmod(0o700)
    except OSError:
        pass
    stamp = _utcnow().strftime("%Y%m%d_%H%M%S")
    stem = _safe_stem(suggested_name or temp_file.name)
    permanent_copy = captured_dir / f"{stamp}_{stem}{real_ext}"

    try:
        shutil.copy2(str(temp_file), str(permanent_copy))
        permanent_copy.chmod(0o600)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not save permanent copy of download: %s", exc)

    db = app_db.SessionLocal()
    try:
        project_id, scene_id = resolve_fallback_target(db)
        if not project_id:
            logger.warning("Playwright download saved to %s (no projects exist yet).", permanent_copy)
            temp_file.unlink(missing_ok=True)
            return {"imported": False, "reason": "no_project", "saved_path": str(permanent_copy)}
        res = ingest_file_to_project_inbox(
            db,
            permanent_copy,
            project_id=project_id,
            scene_id=scene_id,
            source="playwright_download",
            suggested_name=f"{stem}{real_ext}",
            move_source=False,
        )
        res["saved_copy_path"] = str(permanent_copy)
        # Clean up only the staging temp file — keep permanent_copy intact on disk!
        temp_file.unlink(missing_ok=True)
        return res
    finally:
        db.close()
