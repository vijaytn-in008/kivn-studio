"""Prompt 7 — Analytics & Learning Loop API.

STRICT INTEGRITY RULES:
- Never fabricates metrics or infers unavailable data (missing fields stay `None`).
- Never rewrites channel strategy automatically based on a single video.
- Separates observations from hypotheses and lets the human edit/approve every
  entry added to the Channel Knowledge Base.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AgentLog, AnalyticsRecord, Channel, KnowledgeEntry, Project

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

METRIC_FIELDS = (
    "views",
    "impressions",
    "ctr_percent",
    "avg_view_duration_sec",
    "avg_percentage_viewed",
    "viewed_vs_swiped_away_percent",
    "subscribers_gained",
)


def _to_float_or_none(raw: Any) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "").replace("%", "")
    if not s or s.lower() in ("—", "-", "n/a", "null", "none"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


class ManualAnalyticsIn(BaseModel):
    project_id: int
    source: str = "youtube_studio_manual"
    views: float | None = None
    impressions: float | None = None
    ctr_percent: float | None = None
    avg_view_duration_sec: float | None = None
    avg_percentage_viewed: float | None = None
    viewed_vs_swiped_away_percent: float | None = None
    subscribers_gained: float | None = None
    audience_retention_note: str = ""
    traffic_sources: dict[str, Any] = {}


class LearningEntryIn(BaseModel):
    channel_id: int | None = None
    kind: str = "observation"  # observation | hypothesis | rule
    title: str
    content: str


@router.get("/summary")
def get_analytics_summary(channel_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(AnalyticsRecord).join(Project, AnalyticsRecord.project_id == Project.id)
    if channel_id is not None:
        q = q.filter(Project.channel_id == channel_id)
    rows = q.order_by(AnalyticsRecord.recorded_at.desc()).all()
    if not rows:
        return {
            "channel_id": channel_id,
            "record_count": 0,
            "has_data": False,
            "averages": {},
            "totals": {},
            "records": [],
            "note": "No real analytics recorded yet for this channel. Import a YouTube Studio CSV or enter available metrics manually.",
        }

    def _avg(field: str) -> float | None:
        vals = [float(r.metrics[field]) for r in rows if (r.metrics or {}).get(field) is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    def _sum(field: str) -> float | None:
        vals = [float(r.metrics[field]) for r in rows if (r.metrics or {}).get(field) is not None]
        return round(sum(vals), 2) if vals else None

    return {
        "channel_id": channel_id,
        "record_count": len(rows),
        "has_data": True,
        "totals": {
            "views": _sum("views"),
            "impressions": _sum("impressions"),
            "subscribers_gained": _sum("subscribers_gained"),
        },
        "averages": {
            "ctr_percent": _avg("ctr_percent"),
            "avg_view_duration_sec": _avg("avg_view_duration_sec"),
            "avg_percentage_viewed": _avg("avg_percentage_viewed"),
            "viewed_vs_swiped_away_percent": _avg("viewed_vs_swiped_away_percent"),
        },
        "records": [
            {
                "id": r.id,
                "project_id": r.project_id,
                "source": r.source,
                "metrics": r.metrics,
                "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows
        ],
    }


@router.post("/manual", status_code=201)
def add_manual_analytics(payload: ManualAnalyticsIn, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=payload.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    metrics = {
        "views": payload.views,
        "impressions": payload.impressions,
        "ctr_percent": payload.ctr_percent,
        "avg_view_duration_sec": payload.avg_view_duration_sec,
        "avg_percentage_viewed": payload.avg_percentage_viewed,
        "viewed_vs_swiped_away_percent": payload.viewed_vs_swiped_away_percent,
        "subscribers_gained": payload.subscribers_gained,
        "audience_retention_note": payload.audience_retention_note.strip() or None,
        "traffic_sources": payload.traffic_sources or {},
    }
    rec = AnalyticsRecord(project_id=project.id, source=payload.source, metrics=metrics)
    db.add(rec)
    if project.stage == "PUBLISHED":
        from app.timing import record_stage_change

        project.stage = "ANALYTICS_MONITORING"
        record_stage_change(db, project, old_stage="PUBLISHED", new_stage="ANALYTICS_MONITORING")
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="youtube_studio_browser_adapter",
            message=f"Recorded analytics snapshot for Project #{project.id} (source: {payload.source}).",
        )
    )
    db.commit()
    db.refresh(rec)
    return {"id": rec.id, "project_id": rec.project_id, "metrics": rec.metrics}


@router.post("/import-csv", status_code=201)
async def import_studio_csv(
    project_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV appears empty or missing header row.")

    col_map = {
        "views": ("views", "engaged views"),
        "impressions": ("impressions",),
        "ctr_percent": ("impressions click-through rate (%)", "ctr", "ctr (%)"),
        "avg_view_duration_sec": ("average view duration", "average view duration (sec)", "avg_view_duration_sec"),
        "avg_percentage_viewed": ("average percentage viewed (%)", "average percentage viewed"),
        "viewed_vs_swiped_away_percent": ("stayed to watch (%)", "viewed vs. swiped away (%)", "viewed vs swiped away"),
        "subscribers_gained": ("subscribers", "subscribers gained"),
    }

    imported = 0
    for row in reader:
        lower_row = {k.strip().lower(): v for k, v in row.items() if k}
        metrics: dict[str, Any] = {}
        for target, aliases in col_map.items():
            val = None
            for alias in aliases:
                if alias in lower_row:
                    val = _to_float_or_none(lower_row[alias])
                    break
            metrics[target] = val
        # Only save rows containing at least 1 real numeric metric
        if any(metrics[f] is not None for f in METRIC_FIELDS):
            db.add(AnalyticsRecord(project_id=project.id, source="youtube_studio_csv", metrics=metrics))
            imported += 1

    if imported == 0:
        raise HTTPException(
            status_code=400,
            detail="No matching YouTube Studio metric columns found in CSV (e.g., Views, Impressions, Subscribers).",
        )
    if project.stage == "PUBLISHED":
        from app.timing import record_stage_change

        project.stage = "ANALYTICS_MONITORING"
        record_stage_change(db, project, old_stage="PUBLISHED", new_stage="ANALYTICS_MONITORING")
    db.commit()
    return {"imported_rows": imported, "project_id": project.id}


@router.get("/learning-prompt")
def build_learning_prompt(channel_id: int | None = None, db: Session = Depends(get_db)):
    summary = get_analytics_summary(channel_id=channel_id, db=db)
    prompt = f"""You are the Analytics Learning Agent for Kivn Studio.

Analyze ONLY the real recorded metrics below. Do NOT invent missing metrics or claim trends without evidence.
Do NOT rewrite the entire channel strategy based on a single video.

### Recorded Metrics Summary ({summary['record_count']} snapshot(s))
Totals: {summary.get('totals', {})}
Averages: {summary.get('averages', {})}
Rows: {summary.get('records', [])[:15]}

### Required Output
1. **Observations** (strictly factual patterns visible in the numbers).
2. **Hypotheses** (testable ideas — clearly labeled as hypotheses, NOT proven facts).
3. **Small Next Experiments** (1–2 specific hook/pacing/thumbnail tweaks for future Shorts).
"""
    return {"prompt": prompt, "record_count": summary["record_count"], "target_service": "claude"}


@router.post("/knowledge-finding", status_code=201)
def save_learning_finding(payload: LearningEntryIn, db: Session = Depends(get_db)):
    if payload.kind not in ("observation", "hypothesis", "rule"):
        raise HTTPException(status_code=400, detail="kind must be observation, hypothesis, or rule.")
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="Create a channel first.")
    entry = KnowledgeEntry(
        channel_id=channel.id,
        category="analytics_learning",
        title=payload.title.strip(),
        content=payload.content.strip(),
        kind=payload.kind,
        editable=True,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return {"id": entry.id, "kind": entry.kind, "title": entry.title}
