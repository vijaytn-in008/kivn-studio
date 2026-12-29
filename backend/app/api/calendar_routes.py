"""Upgrade C — Weekly / Monthly / Yearly Content Calendar & Batch Quota Runner API.

Uses the existing `Project.due_at` column (no database migration/reset needed).
Batch planning creates scheduled project slots and sequential `research_and_script_draft`
queued AgentTasks — NEVER bypasses human approval gates or publishes automatically.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AgentLog, AgentTask, Channel, Project
from app.resources import get_resource_snapshot

router = APIRouter(prefix="/api", tags=["calendar"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _project_date(p: Project) -> date:
    dt = p.due_at or p.created_at or _utcnow()
    return dt.date()


def _serialize_cal_item(p: Project, channels_map: dict[int, Channel]) -> dict[str, Any]:
    ch = channels_map.get(p.channel_id)
    d = _project_date(p)
    return {
        "id": p.id,
        "channel_id": p.channel_id,
        "channel_name": ch.name if ch else "Unknown",
        "title": p.title,
        "format": p.format,
        "stage": p.stage,
        "priority": p.priority,
        "scheduled_date": d.isoformat(),
        "due_at": p.due_at.isoformat() if p.due_at else None,
        "is_scheduled": p.due_at is not None,
    }


class PlanWeekIn(BaseModel):
    channel_id: int | None = None
    count: int = Field(default=3, ge=1, le=7)
    start_date: str | None = None  # YYYY-MM-DD; defaults to Monday of current week
    topics: list[str] = Field(default_factory=list)
    video_format: str = "short"
    target_duration_sec: int = 45


class ScheduleUpdateIn(BaseModel):
    due_at: str | None = None  # YYYY-MM-DD or ISO timestamp; None clears schedule


@router.get("/calendar")
def get_content_calendar(
    view: str = Query("week", pattern="^(week|month|year)$"),
    anchor: str | None = Query(None),
    channel_id: int | None = Query(None),
    db: Session = Depends(get_db),
):
    if anchor:
        try:
            anchor_d = date.fromisoformat(anchor[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="anchor must be YYYY-MM-DD.") from exc
    else:
        anchor_d = date.today()

    if view == "week":
        start_d = anchor_d - timedelta(days=anchor_d.weekday())
        end_d = start_d + timedelta(days=6)
    elif view == "month":
        start_d = anchor_d.replace(day=1)
        last_day = calendar.monthrange(anchor_d.year, anchor_d.month)[1]
        end_d = anchor_d.replace(day=last_day)
    else:
        start_d = date(anchor_d.year, 1, 1)
        end_d = date(anchor_d.year, 12, 31)

    q = db.query(Project)
    if channel_id is not None:
        q = q.filter(Project.channel_id == channel_id)
    projects = q.order_by(Project.due_at.asc(), Project.id.asc()).all()
    channels_map = {c.id: c for c in db.query(Channel).all()}

    items_in_range: list[dict[str, Any]] = []
    for p in projects:
        d = _project_date(p)
        if start_d <= d <= end_d:
            items_in_range.append(_serialize_cal_item(p, channels_map))

    buckets: list[dict[str, Any]] = []
    if view == "week":
        for i in range(7):
            day_d = start_d + timedelta(days=i)
            day_items = [it for it in items_in_range if it["scheduled_date"] == day_d.isoformat()]
            buckets.append(
                {
                    "key": day_d.isoformat(),
                    "label": day_d.strftime("%a %d %b"),
                    "count": len(day_items),
                    "items": day_items,
                }
            )
    elif view == "month":
        num_days = (end_d - start_d).days + 1
        for i in range(num_days):
            day_d = start_d + timedelta(days=i)
            day_items = [it for it in items_in_range if it["scheduled_date"] == day_d.isoformat()]
            buckets.append(
                {
                    "key": day_d.isoformat(),
                    "label": day_d.strftime("%d"),
                    "weekday": day_d.strftime("%a"),
                    "count": len(day_items),
                    "items": day_items,
                }
            )
    else:
        for m in range(1, 13):
            prefix = f"{anchor_d.year}-{m:02d}-"
            m_items = [it for it in items_in_range if it["scheduled_date"].startswith(prefix)]
            published = sum(1 for it in m_items if it["stage"] in ("PUBLISHED", "ANALYTICS_MONITORING"))
            review = sum(1 for it in m_items if it["stage"] in ("SCRIPT_REVIEW", "HUMAN_REVIEW"))
            buckets.append(
                {
                    "key": f"{anchor_d.year}-{m:02d}",
                    "label": calendar.month_abbr[m],
                    "count": len(m_items),
                    "published_count": published,
                    "awaiting_review_count": review,
                    "items": m_items,
                }
            )

    queued_batch = (
        db.query(AgentTask)
        .filter(AgentTask.task_type == "research_and_script_draft", AgentTask.status == "QUEUED")
        .count()
    )

    return {
        "view": view,
        "anchor": anchor_d.isoformat(),
        "range_start": start_d.isoformat(),
        "range_end": end_d.isoformat(),
        "total_items": len(items_in_range),
        "queued_batch_tasks": queued_batch,
        "buckets": buckets,
        "resources": get_resource_snapshot(),
    }


@router.post("/calendar/plan-week", status_code=201)
def plan_week_quota(payload: PlanWeekIn, db: Session = Depends(get_db)):
    """Create 1–7 evenly spaced weekly video slots + sequential research/script queued tasks."""
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="Create a channel first before planning a week.")

    if payload.start_date:
        try:
            start_d = date.fromisoformat(payload.start_date[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="start_date must be YYYY-MM-DD.") from exc
    else:
        today = date.today()
        start_d = today - timedelta(days=today.weekday())

    # Evenly space slots across the 7-day week
    if payload.count == 1:
        day_offsets = [0]
    else:
        step = 6.0 / (payload.count - 1)
        day_offsets = [round(i * step) for i in range(payload.count)]

    clean_topics = [t.strip() for t in payload.topics if t.strip()]
    created_projects: list[dict[str, Any]] = []
    queued_tasks = 0

    for idx, offset in enumerate(day_offsets, start=1):
        slot_date = start_d + timedelta(days=int(offset))
        due_dt = datetime.combine(slot_date, time(hour=18, minute=0), tzinfo=timezone.utc)
        title = (
            clean_topics[idx - 1][:220]
            if idx - 1 < len(clean_topics)
            else f"{channel.name} — Weekly Slot #{idx} ({slot_date.strftime('%b %d')})"
        )

        idem_key = f"calplan:{channel.id}:{start_d.isoformat()}:{idx}"
        existing_task = db.query(AgentTask).filter_by(idempotency_key=idem_key).first()
        if existing_task:
            # Skip duplicate task creation when re-submitted for the same week slot
            continue

        if payload.video_format == "mixed":
            slot_format = "long" if idx == payload.count and payload.count >= 2 else ("long" if idx % 3 == 0 else "short")
            slot_dur = 480 if slot_format == "long" else 45
        elif payload.video_format == "long":
            slot_format = "long"
            slot_dur = payload.target_duration_sec if payload.target_duration_sec >= 120 else 480
        else:
            slot_format = "short"
            slot_dur = payload.target_duration_sec if payload.target_duration_sec < 180 else 45

        from app.brain_service import find_duplicate_project

        existing_proj = find_duplicate_project(db, channel.id, title=title)
        if existing_proj:
            # Do not create a duplicate project for an existing/published topic
            continue

        project = Project(
            channel_id=channel.id,
            title=title,
            format=slot_format,
            target_duration_sec=slot_dur,
            stage="IDEA",
            priority=2,
            due_at=due_dt,
        )
        db.add(project)
        db.flush()

        task = AgentTask(
            project_id=project.id,
            agent_role="Research & Scriptwriter Batch",
            adapter="chatgpt_browser_adapter",
            task_type="research_and_script_draft",
            idempotency_key=idem_key,
            status="QUEUED",
            payload={
                "channel_id": channel.id,
                "channel_name": channel.name,
                "niche": channel.niche,
                "topic": title,
                "format": slot_format,
                "target_duration_sec": slot_dur,
                "scheduled_date": slot_date.isoformat(),
                "slot_number": idx,
                "note": "Runs sequentially (RAM-guarded) and stops at SCRIPT_REVIEW for human approval.",
            },
        )
        db.add(task)
        queued_tasks += 1
        created_projects.append(
            {
                "project_id": project.id,
                "title": project.title,
                "format": slot_format,
                "scheduled_date": slot_date.isoformat(),
                "stage": project.stage,
            }
        )

    db.add(
        AgentLog(
            level="INFO",
            adapter="calendar_planner",
            message=(
                f"Planned {len(created_projects)} slot(s) for '{channel.name}' starting {start_d.isoformat()} "
                f"({queued_tasks} sequential research/script task(s) queued; human gates preserved)."
            ),
        )
    )
    db.commit()
    return {
        "channel_id": channel.id,
        "channel_name": channel.name,
        "week_start": start_d.isoformat(),
        "requested_count": payload.count,
        "created_count": len(created_projects),
        "queued_tasks": queued_tasks,
        "skipped_duplicates": payload.count - len(created_projects),
        "projects": created_projects,
    }


@router.put("/projects/{project_id}/schedule")
def reschedule_project(project_id: int, payload: ScheduleUpdateIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if payload.due_at is None or not payload.due_at.strip():
        project.due_at = None
    else:
        raw = payload.due_at.strip()
        try:
            if len(raw) == 10:
                d = date.fromisoformat(raw)
                project.due_at = datetime.combine(d, time(hour=18, minute=0), tzinfo=timezone.utc)
            else:
                project.due_at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="due_at must be YYYY-MM-DD or ISO-8601 datetime.") from exc
    db.commit()
    return {
        "id": project.id,
        "title": project.title,
        "due_at": project.due_at.isoformat() if project.due_at else None,
    }
