"""Per-stage active hands-on vs. wait/idle time tracking for Kivn Studio projects."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models import Project, ProjectStageTiming


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _flush_open_row(row: ProjectStageTiming, now: datetime) -> None:
    delta = max(0.0, (now - _as_utc(row.last_state_change_at)).total_seconds())
    if row.is_paused_for_wait:
        row.wait_sec = float(row.wait_sec or 0.0) + delta
    else:
        row.active_sec = float(row.active_sec or 0.0) + delta
    row.last_state_change_at = now


def ensure_project_timing_initialized(db: Session, project: Project, *, now: datetime | None = None) -> ProjectStageTiming:
    """Return the active open timing row for `project`, creating one starting now if absent."""
    ts = now or _utcnow()
    open_row = (
        db.query(ProjectStageTiming)
        .filter(ProjectStageTiming.project_id == project.id, ProjectStageTiming.ended_at.is_(None))
        .order_by(ProjectStageTiming.id.desc())
        .first()
    )
    if open_row:
        if open_row.stage != project.stage:
            return record_stage_change(db, project, old_stage=open_row.stage, new_stage=project.stage, now=ts)
        return open_row

    row = ProjectStageTiming(
        project_id=project.id,
        stage=project.stage,
        started_at=ts,
        ended_at=None,
        active_sec=0.0,
        wait_sec=0.0,
        is_paused_for_wait=False,
        last_state_change_at=ts,
    )
    db.add(row)
    db.flush()
    return row


def record_stage_change(
    db: Session,
    project: Project,
    *,
    old_stage: str | None = None,
    new_stage: str | None = None,
    now: datetime | None = None,
) -> ProjectStageTiming:
    """Close any open timing window on stage exit and open a fresh one for `new_stage`."""
    ts = now or _utcnow()
    target_stage = new_stage or project.stage
    if old_stage and old_stage == target_stage:
        return ensure_project_timing_initialized(db, project, now=ts)

    open_rows = (
        db.query(ProjectStageTiming)
        .filter(ProjectStageTiming.project_id == project.id, ProjectStageTiming.ended_at.is_(None))
        .all()
    )
    for r in open_rows:
        _flush_open_row(r, ts)
        r.ended_at = ts

    fresh = ProjectStageTiming(
        project_id=project.id,
        stage=target_stage,
        started_at=ts,
        ended_at=None,
        active_sec=0.0,
        wait_sec=0.0,
        is_paused_for_wait=False,
        last_state_change_at=ts,
    )
    db.add(fresh)
    db.flush()
    return fresh


def toggle_project_wait(
    db: Session,
    project: Project,
    *,
    paused: bool | None = None,
    now: datetime | None = None,
) -> ProjectStageTiming:
    """Switch between hands-on active timing and generation-wait/idle timing without losing counts."""
    ts = now or _utcnow()
    row = ensure_project_timing_initialized(db, project, now=ts)
    _flush_open_row(row, ts)
    row.is_paused_for_wait = (not row.is_paused_for_wait) if paused is None else bool(paused)
    row.last_state_change_at = ts
    db.commit()
    db.refresh(row)
    return row


def get_project_timing_summary(
    db: Session,
    project: Project,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute live per-stage and total active vs. wait duration for a project."""
    ts = now or _utcnow()
    rows = (
        db.query(ProjectStageTiming)
        .filter(ProjectStageTiming.project_id == project.id)
        .order_by(ProjectStageTiming.id.asc())
        .all()
    )
    if not rows:
        ensure_project_timing_initialized(db, project, now=ts)
        db.commit()
        rows = (
            db.query(ProjectStageTiming)
            .filter(ProjectStageTiming.project_id == project.id)
            .order_by(ProjectStageTiming.id.asc())
            .all()
        )

    by_stage: dict[str, dict[str, Any]] = {}
    is_paused = False
    for r in rows:
        active = float(r.active_sec or 0.0)
        wait = float(r.wait_sec or 0.0)
        if r.ended_at is None:
            delta = max(0.0, (ts - _as_utc(r.last_state_change_at)).total_seconds())
            if r.is_paused_for_wait:
                wait += delta
            else:
                active += delta
            is_paused = bool(r.is_paused_for_wait)

        bucket = by_stage.setdefault(
            r.stage,
            {"stage": r.stage, "active_sec": 0.0, "wait_sec": 0.0, "visits": 0, "is_current": False},
        )
        bucket["active_sec"] = round(bucket["active_sec"] + active, 1)
        bucket["wait_sec"] = round(bucket["wait_sec"] + wait, 1)
        bucket["visits"] += 1
        if r.ended_at is None:
            bucket["is_current"] = True

    stages_list = list(by_stage.values())
    total_active = round(sum(s["active_sec"] for s in stages_list), 1)
    total_wait = round(sum(s["wait_sec"] for s in stages_list), 1)
    return {
        "project_id": project.id,
        "current_stage": project.stage,
        "is_paused_for_wait": is_paused,
        "total_active_sec": total_active,
        "total_wait_sec": total_wait,
        "total_elapsed_sec": round(total_active + total_wait, 1),
        "stages": stages_list,
    }
