"""Core CreatorOS REST API routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.coordinator import coordinator
from app.db import get_db
from app.intelligence import summarize_output
from app.models import (
    AgentLog,
    AgentTask,
    AnalyticsRecord,
    AppSetting,
    ApprovalRecord,
    Asset,
    BrowserAccount,
    BrowserSession,
    Channel,
    ContentIdea,
    EditingProject,
    GeneratedClip,
    KnowledgeEntry,
    Project,
    PublishingRecord,
    ResearchRecord,
    ReviewFeedback,
    Scene,
    ScriptVersion,
)
from app.resources import get_resource_snapshot
from app.timing import ensure_project_timing_initialized, get_project_timing_summary, toggle_project_wait
from app.workflow import (
    APPROVAL_GATES,
    REJECTION_ROUTES,
    STAGES,
    WorkflowError,
    advance_project,
    get_transition_info,
    record_approval,
    reject_project,
)

router = APIRouter(prefix="/api", tags=["core"])


class CreateChannelIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str | None = None
    handle: str | None = None
    niche: str = Field(default="Beginner-friendly, no-equipment calisthenics", min_length=2, max_length=200)
    description: str = ""
    brand_voice: str = "Calm, clear, encouraging, zero hype, safety-first."
    visual_identity: dict = Field(default_factory=dict)
    owner_account_key: str | None = None


class UpdateChannelIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    handle: str | None = None
    niche: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None
    brand_voice: str | None = None
    is_active: bool | None = None
    owner_account_key: str | None = None


class CreateIdeaIn(BaseModel):
    channel_id: int | None = None
    title: str = Field(min_length=3, max_length=220)
    audience_problem: str = ""
    hook: str = ""
    format: str = "short"
    priority: int = 3
    notes: str = ""


class CreateProjectIn(BaseModel):
    channel_id: int | None = None
    title: str = Field(min_length=3, max_length=240)
    format: str = "short"
    target_duration_sec: int | None = None
    priority: int = 3
    idea_id: int | None = None


class ApproveGateIn(BaseModel):
    to_stage: str
    notes: str = ""
    approved_by: str = "human"


class AdvanceIn(BaseModel):
    target_stage: str
    notes: str = ""


class RejectIn(BaseModel):
    return_to_stage: str
    reason: str = Field(min_length=3)


class KnowledgeIn(BaseModel):
    channel_id: int | None = None
    category: str = "guidelines"
    title: str = Field(min_length=2, max_length=200)
    content: str = ""
    kind: str = "rule"


class TaskEnqueueIn(BaseModel):
    project_id: int | None = None
    agent_role: str
    adapter: str
    task_type: str
    idempotency_key: str
    payload: dict = Field(default_factory=dict)


class SettingUpdateIn(BaseModel):
    value: dict


def _serialize_project(db: Session, p: Project) -> dict:
    info = get_transition_info(p.stage)
    approvals = (
        db.query(ApprovalRecord)
        .filter(ApprovalRecord.project_id == p.id, ApprovalRecord.active.is_(True))
        .all()
    )
    return {
        "id": p.id,
        "channel_id": p.channel_id,
        "idea_id": p.idea_id,
        "title": p.title,
        "format": p.format,
        "target_duration_sec": p.target_duration_sec,
        "stage": p.stage,
        "current_script_version": p.current_script_version,
        "priority": p.priority,
        "is_sample": p.is_sample,
        "due_at": p.due_at.isoformat() if p.due_at else None,
        "last_error": p.last_error,
        "allowed_next": info.allowed_next,
        "requires_gate": info.requires_gate,
        "allowed_reject_to": list(info.allowed_reject_to),
        "active_approvals": [
            {
                "gate_name": a.gate_name,
                "from_stage": a.from_stage,
                "to_stage": a.to_stage,
                "artifact_version": a.artifact_version,
                "approved_by": a.approved_by,
                "notes": a.notes,
                "created_at": a.created_at.isoformat(),
            }
            for a in approvals
        ],
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


@router.get("/health")
def health():
    return {
        "status": "ok",
        "architecture": "browser_first_zero_mandatory_api_key",
        "stages": list(STAGES),
        "resources": get_resource_snapshot(),
    }


@router.get("/system/resources")
def system_resources():
    return get_resource_snapshot()


@router.get("/overview")
def get_overview(db: Session = Depends(get_db)):
    projects = db.query(Project).order_by(Project.updated_at.desc()).all()
    ideas_count = db.query(ContentIdea).count()
    scripts_awaiting = sum(1 for p in projects if p.stage == "SCRIPT_REVIEW")
    in_production = sum(
        1
        for p in projects
        if p.stage in {"SCRIPT_APPROVED", "ASSETS_READY", "FLOW_QUEUED", "CLIPS_GENERATED", "QA_REVIEW", "EDITED"}
    )
    awaiting_review = sum(1 for p in projects if p.stage == "HUMAN_REVIEW")
    ready_to_publish = sum(1 for p in projects if p.stage in {"SEO_READY", "UPLOAD_READY"})
    published = sum(1 for p in projects if p.stage in {"PUBLISHED", "ANALYTICS_MONITORING"})
    failed_or_paused = (
        db.query(AgentTask)
        .filter(AgentTask.status.in_(["FAILED", "INTERRUPTED", "PAUSED_FOR_HUMAN"]))
        .count()
    )
    upcoming_tasks = (
        db.query(AgentTask)
        .filter(AgentTask.status.in_(["QUEUED", "PAUSED_FOR_HUMAN", "INTERRUPTED"]))
        .order_by(AgentTask.created_at.desc())
        .limit(10)
        .all()
    )
    sessions = db.query(BrowserSession).order_by(BrowserSession.id.asc()).all()
    recent_logs = db.query(AgentLog).order_by(AgentLog.id.desc()).limit(15).all()

    return {
        "metrics": {
            "total_ideas": ideas_count,
            "total_projects": len(projects),
            "scripts_awaiting_approval": scripts_awaiting,
            "videos_in_production": in_production,
            "videos_awaiting_review": awaiting_review,
            "videos_ready_for_publishing": ready_to_publish,
            "published_videos": published,
            "failed_and_paused_jobs": failed_or_paused,
        },
        "workflow_stages": list(STAGES),
        "approval_gates": [
            {"from_stage": k[0], "to_stage": k[1], "gate_name": v} for k, v in APPROVAL_GATES.items()
        ],
        "browser_sessions": [
            {
                "service_key": s.service_key,
                "display_name": s.display_name,
                "status": s.status,
                "details": s.details,
                "last_checked_at": s.last_checked_at.isoformat() if s.last_checked_at else None,
            }
            for s in sessions
        ],
        "upcoming_tasks": [
            {
                "id": t.id,
                "project_id": t.project_id,
                "agent_role": t.agent_role,
                "adapter": t.adapter,
                "task_type": t.task_type,
                "status": t.status,
                "pause_reason": t.pause_reason,
                "error_message": t.error_message,
            }
            for t in upcoming_tasks
        ],
        "recent_logs": [
            {
                "id": l.id,
                "level": l.level,
                "adapter": l.adapter,
                "message": l.message,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in recent_logs
        ],
        "resources": get_resource_snapshot(),
    }


def _serialize_channel(db: Session, c: Channel) -> dict:
    vi = dict(c.visual_identity or {})
    owner_key = vi.get("owner_account_key")
    owner_name = None
    if owner_key:
        acct = db.query(BrowserAccount).filter_by(account_key=owner_key).first()
        owner_name = acct.display_name if acct else None
    return {
        "id": c.id,
        "slug": c.slug,
        "name": c.name,
        "handle": c.handle,
        "niche": c.niche,
        "description": c.description,
        "brand_voice": c.brand_voice,
        "visual_identity": vi,
        "owner_account_key": owner_key,
        "owner_account_name": owner_name,
        "is_active": c.is_active,
        "project_count": db.query(Project).filter_by(channel_id=c.id).count(),
        "idea_count": db.query(ContentIdea).filter_by(channel_id=c.id).count(),
    }


def _validate_owner_account(db: Session, account_key: str | None) -> str | None:
    if not account_key:
        return None
    acct = db.query(BrowserAccount).filter_by(account_key=account_key).first()
    if not acct:
        raise HTTPException(status_code=400, detail=f"Browser account '{account_key}' not found.")
    if "youtube_studio" not in (acct.allowed_services or []):
        raise HTTPException(
            status_code=403,
            detail=(
                f"Account '{acct.display_name}' is NOT allowed to access YouTube Studio. "
                "Enable YouTube Studio in its allowlist before linking it to a channel."
            ),
        )
    return acct.account_key


@router.get("/channels")
def list_channels(db: Session = Depends(get_db)):
    rows = db.query(Channel).order_by(Channel.id.asc()).all()
    return [_serialize_channel(db, c) for c in rows]


@router.put("/channels/{channel_id}")
def update_channel(channel_id: int, payload: UpdateChannelIn, db: Session = Depends(get_db)):
    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found.")
    if payload.name is not None:
        channel.name = payload.name.strip()
    if payload.handle is not None:
        channel.handle = payload.handle.strip() or None
    if payload.niche is not None:
        channel.niche = payload.niche.strip()
    if payload.description is not None:
        channel.description = payload.description.strip()
    if payload.brand_voice is not None:
        channel.brand_voice = payload.brand_voice.strip()
    if payload.is_active is not None:
        channel.is_active = payload.is_active
    if payload.owner_account_key is not None:
        vi = dict(channel.visual_identity or {})
        vi["owner_account_key"] = _validate_owner_account(db, payload.owner_account_key.strip() or None)
        channel.visual_identity = vi
    db.add(
        AgentLog(
            level="INFO",
            adapter="channels",
            message=f"Updated channel '{channel.name}' (id={channel.id}, linked_account={((channel.visual_identity or {}).get('owner_account_key') or 'none')}).",
        )
    )
    db.commit()
    db.refresh(channel)
    return _serialize_channel(db, channel)


@router.post("/channels/{channel_id}/open-studio")
def open_linked_channel_studio(channel_id: int, db: Session = Depends(get_db)):
    """Open YouTube Studio strictly using ONLY the linked owner account for this channel."""
    from app.browser.runtime import AccountAccessDenied, browser_runtime

    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found.")
    owner_key = (channel.visual_identity or {}).get("owner_account_key")
    if not owner_key:
        raise HTTPException(
            status_code=409,
            detail=f"Channel '{channel.name}' has no linked YouTube browser account yet. Link one in Settings → Channels.",
        )
    try:
        return browser_runtime.open_service("youtube_studio", account_key=owner_key)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: int, db: Session = Depends(get_db)):
    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found.")
    name = channel.name
    slug = channel.slug
    # Keep media folders on disk intact (never silently wipe user files).
    db.delete(channel)
    db.add(
        AgentLog(
            level="WARNING",
            adapter="channels",
            message=f"Deleted channel '{name}' (slug={slug}) from database. Files in storage/channels/{slug}/ preserved.",
        )
    )
    db.commit()
    return {"deleted": True, "id": channel_id, "slug": slug, "files_preserved": True}


@router.post("/channels", status_code=201)
def create_channel(payload: CreateChannelIn, db: Session = Depends(get_db)):
    import re
    from app.config import settings

    raw_slug = (payload.slug or payload.name).strip().lower()
    slug = re.sub(r"[^a-z0-9-]+", "-", raw_slug).strip("-")[:70]
    if len(slug) < 2:
        raise HTTPException(status_code=400, detail="Channel slug/name must contain at least 2 letters/digits.")
    if db.query(Channel).filter_by(slug=slug).first():
        raise HTTPException(status_code=409, detail=f"Channel slug '{slug}' already exists.")

    vi = dict(payload.visual_identity or {})
    if payload.owner_account_key:
        vi["owner_account_key"] = _validate_owner_account(db, payload.owner_account_key.strip())

    channel = Channel(
        slug=slug,
        name=payload.name.strip(),
        handle=payload.handle.strip() if payload.handle else None,
        niche=payload.niche.strip(),
        description=payload.description.strip(),
        brand_voice=payload.brand_voice.strip(),
        visual_identity=vi,
        is_active=True,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)

    # Create isolated channel storage folders (0700)
    for sub in ("branding", "references"):
        folder = settings.data_dir / "channels" / slug / sub
        folder.mkdir(parents=True, exist_ok=True)
        try:
            folder.chmod(0o700)
        except OSError:
            pass

    db.add(
        AgentLog(
            level="INFO",
            adapter="channels",
            message=f"Created fresh channel '{channel.name}' (slug: {channel.slug}, niche: {channel.niche}).",
        )
    )
    db.commit()
    return _serialize_channel(db, channel)


@router.get("/ideas")
def list_ideas(channel_id: int | None = None, db: Session = Depends(get_db)):
    from app.brain_service import normalize_project_title

    q = db.query(ContentIdea)
    proj_q = db.query(Project).filter(Project.stage != "ARCHIVED")
    if channel_id is not None:
        q = q.filter(ContentIdea.channel_id == channel_id)
        proj_q = proj_q.filter(Project.channel_id == channel_id)
    projs = proj_q.all()
    by_idea: dict[int, Project] = {p.idea_id: p for p in projs if p.idea_id is not None}
    by_norm: dict[tuple[int, str], Project] = {
        (p.channel_id, normalize_project_title(p.title)): p
        for p in projs
        if normalize_project_title(p.title)
    }
    rows = q.order_by(ContentIdea.priority.asc(), ContentIdea.id.desc()).all()
    out = []
    for r in rows:
        existing = by_idea.get(r.id) or by_norm.get((r.channel_id, normalize_project_title(r.title)))
        out.append(
            {
                "id": r.id,
                "channel_id": r.channel_id,
                "title": r.title,
                "audience_problem": r.audience_problem,
                "hook": r.hook,
                "format": r.format,
                "priority": r.priority,
                "scores": r.scores,
                "status": r.status,
                "notes": r.notes,
                "existing_project_id": existing.id if existing else None,
                "existing_project_stage": existing.stage if existing else None,
            }
        )
    return out


@router.post("/ideas", status_code=201)
def create_idea(payload: CreateIdeaIn, db: Session = Depends(get_db)):
    from app.brain_service import is_content_already_covered

    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="No matching channel configured.")
    is_cov, match = is_content_already_covered(db, channel.id, payload.title, payload.hook)
    if is_cov and match:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ALREADY_COVERED",
                "existing_project_id": match.get("project_id"),
                "existing_title": match.get("title"),
                "message": f"Already covered/published on this channel: '{match.get('title')}' ({match.get('source')}).",
            },
        )
    data = payload.model_dump(exclude={"channel_id"})
    idea = ContentIdea(channel_id=channel.id, **data)
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return {"id": idea.id, "channel_id": idea.channel_id, "title": idea.title, "status": idea.status}


@router.get("/projects")
def list_projects(channel_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(Project)
    if channel_id is not None:
        q = q.filter(Project.channel_id == channel_id)
    rows = q.order_by(Project.priority.asc(), Project.id.desc()).all()
    return [_serialize_project(db, p) for p in rows]


@router.post("/projects", status_code=201)
def create_project(payload: CreateProjectIn, db: Session = Depends(get_db)):
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="No matching channel configured.")
    from app.brain_service import (
        DEFAULT_PRODUCTION_BUDGET,
        duplicate_project_error_payload,
        find_duplicate_project,
        get_or_seed_channel_brain,
    )

    data = payload.model_dump(exclude={"channel_id"})
    existing = find_duplicate_project(db, channel.id, title=data.get("title") or "")
    if existing:
        raise HTTPException(status_code=409, detail=duplicate_project_error_payload(existing))
    if data.get("target_duration_sec") is None:
        brain = get_or_seed_channel_brain(db, channel.id)
        budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
        data["target_duration_sec"] = int(
            budget.get("default_long_duration_sec", 420)
            if payload.format == "long"
            else budget.get("default_short_duration_sec", 30)
        )
    project = Project(channel_id=channel.id, stage="IDEA", **data)
    db.add(project)
    db.flush()
    ensure_project_timing_initialized(db, project)
    db.commit()
    db.refresh(project)
    return _serialize_project(db, project)


@router.get("/projects/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db)):
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _serialize_project(db, p)


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, delete_files: bool = False, db: Session = Depends(get_db)):
    """Safely delete a project row (cascading project-scoped DB records). Disk files preserved unless delete_files=true."""
    import shutil

    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    title = p.title
    cid = p.channel_id
    for a in db.query(Asset).filter_by(project_id=project_id).all():
        a.project_id = None
    db.delete(p)
    db.add(
        AgentLog(
            level="INFO",
            adapter="projects",
            message=f"Deleted Project #{project_id} ('{title}') from channel #{cid} (delete_files={delete_files}).",
        )
    )
    db.commit()
    files_removed = False
    if delete_files:
        proj_dir = (settings.data_dir / "projects" / str(project_id)).resolve()
        if settings.data_dir.resolve() in proj_dir.parents and proj_dir.exists():
            shutil.rmtree(proj_dir, ignore_errors=True)
            files_removed = True
    return {"deleted_project_id": project_id, "title": title, "files_removed": files_removed}


class ToggleWaitIn(BaseModel):
    paused: bool | None = None


class MoveProjectChannelIn(BaseModel):
    channel_id: int


@router.put("/projects/{project_id}/channel")
def move_project_to_channel(project_id: int, payload: MoveProjectChannelIn, db: Session = Depends(get_db)):
    """Reassign a project (plus its linked idea & project-scoped assets) to another channel."""
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    target = db.query(Channel).filter(Channel.id == payload.channel_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target channel not found.")

    old_cid = p.channel_id
    p.channel_id = target.id
    if p.idea_id:
        idea = db.query(ContentIdea).filter(ContentIdea.id == p.idea_id).first()
        if idea:
            idea.channel_id = target.id
    moved_assets = db.query(Asset).filter(Asset.project_id == p.id).all()
    for a in moved_assets:
        a.channel_id = target.id
    db.add(
        AgentLog(
            project_id=p.id,
            level="INFO",
            adapter="channels",
            message=f"Moved Project #{p.id} from channel #{old_cid} to '{target.name}' (#{target.id}).",
        )
    )
    db.commit()
    db.refresh(p)
    return _serialize_project(db, p)


@router.get("/projects/{project_id}/timings")
def get_project_timings(project_id: int, db: Session = Depends(get_db)):
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    return get_project_timing_summary(db, p)


@router.post("/projects/{project_id}/timings/toggle-wait")
def toggle_project_wait_timer(project_id: int, payload: ToggleWaitIn, db: Session = Depends(get_db)):
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    toggle_project_wait(db, p, paused=payload.paused)
    return get_project_timing_summary(db, p)


@router.post("/projects/{project_id}/approve")
def approve_project_gate(project_id: int, payload: ApproveGateIn, db: Session = Depends(get_db)):
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        rec = record_approval(
            db,
            p,
            to_stage=payload.to_stage,
            approved_by=payload.approved_by,
            notes=payload.notes,
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    return {"approval_id": rec.id, "gate_name": rec.gate_name, "to_stage": rec.to_stage}


@router.post("/projects/{project_id}/advance")
def advance_project_stage(project_id: int, payload: AdvanceIn, db: Session = Depends(get_db)):
    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        updated = advance_project(db, p, target_stage=payload.target_stage, actor="dashboard", notes=payload.notes)
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    return _serialize_project(db, updated)


@router.post("/projects/{project_id}/reject")
def reject_project_stage(project_id: int, payload: RejectIn, db: Session = Depends(get_db)):
    from app.brain_service import record_rejection_and_propose_rule

    p = db.query(Project).filter(Project.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found.")
    old_stage = p.stage
    try:
        updated = reject_project(db, p, return_to_stage=payload.return_to_stage, reason=payload.reason)
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    mem = record_rejection_and_propose_rule(
        db,
        updated,
        reason=payload.reason,
        from_stage=old_stage,
        return_to_stage=payload.return_to_stage,
    )
    out = _serialize_project(db, updated)
    out["proposed_rule_event"] = {
        "id": mem.id,
        "proposed_rule": mem.proposed_rule,
        "status": mem.status,
    }
    return out


@router.get("/research")
def list_research(db: Session = Depends(get_db)):
    rows = db.query(ResearchRecord).order_by(ResearchRecord.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "topic": r.topic,
            "source_url": r.source_url,
            "source_type": r.source_type,
            "summary": r.summary,
            "findings": r.findings,
            "researched_at": r.researched_at.isoformat() if r.researched_at else None,
        }
        for r in rows
    ]


@router.get("/scripts")
def list_scripts(db: Session = Depends(get_db)):
    rows = db.query(ScriptVersion).order_by(ScriptVersion.id.desc()).all()
    out = []
    for r in rows:
        notes = r.reviewer_notes or {}
        summary = notes.get("summary") or summarize_output(
            f"# {r.objective or 'Script'}\n- Hook: {r.hook}\n- {r.narration[:200]}\n- CTA: {r.cta}"
        )
        out.append(
            {
                "id": r.id,
                "project_id": r.project_id,
                "version": r.version,
                "author_agent": r.author_agent,
                "external_url": r.external_url,
                "objective": r.objective,
                "hook": r.hook,
                "narration": r.narration,
                "cta": r.cta,
                "body_markdown": r.body_markdown,
                "reviewer_notes": notes,
                "summary": summary,
                "safety_checked": r.safety_checked,
                "status": r.status,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
        )
    return out


@router.get("/scenes")
def list_scenes(db: Session = Depends(get_db)):
    rows = db.query(Scene).order_by(Scene.project_id.asc(), Scene.scene_number.asc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "scene_number": r.scene_number,
            "duration_sec": r.duration_sec,
            "narration_segment": r.narration_segment,
            "subject": r.subject,
            "camera_angle": r.camera_angle,
            "camera_movement": r.camera_movement,
            "subject_movement": r.subject_movement,
            "lighting": r.lighting,
            "environment": r.environment,
            "visual_style": r.visual_style,
            "flow_prompt": r.flow_prompt,
            "status": r.status,
        }
        for r in rows
    ]


@router.get("/assets")
def list_assets(channel_id: int | None = None, db: Session = Depends(get_db)):
    from app.config import settings

    q = db.query(Asset)
    if channel_id is not None:
        q = q.filter(Asset.channel_id == channel_id)
    rows = q.order_by(Asset.id.desc()).all()
    channels_map = {c.id: c for c in db.query(Channel).all()}
    out = []
    for r in rows:
        abs_p = (settings.data_dir / r.file_path).resolve() if r.file_path else None
        out.append(
            {
                "id": r.id,
                "asset_uid": r.asset_uid,
                "channel_id": r.channel_id,
                "channel_name": channels_map[r.channel_id].name if r.channel_id in channels_map else "Unknown",
                "channel_slug": channels_map[r.channel_id].slug if r.channel_id in channels_map else "",
                "project_id": r.project_id,
                "asset_type": r.asset_type,
                "name": r.name,
                "description": r.description,
                "file_path": r.file_path,
                "absolute_path": str(abs_p) if abs_p else "",
                "folder_path": str(abs_p.parent) if abs_p else "",
                "version": r.version,
                "reusable": r.reusable,
                "approval_status": r.approval_status,
                "relations": r.relations,
            }
        )
    return out


@router.get("/clips")
def list_clips(db: Session = Depends(get_db)):
    rows = db.query(GeneratedClip).order_by(GeneratedClip.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "scene_id": r.scene_id,
            "file_path": r.file_path,
            "source_adapter": r.source_adapter,
            "duration_sec": r.duration_sec,
            "verified": r.verified,
            "qa_status": r.qa_status,
        }
        for r in rows
    ]


@router.get("/editing")
def list_editing(db: Session = Depends(get_db)):
    rows = db.query(EditingProject).order_by(EditingProject.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "backend": r.backend,
            "preset": r.preset,
            "output_path": r.output_path,
            "qa_report": r.qa_report,
            "status": r.status,
        }
        for r in rows
    ]


@router.get("/reviews")
def list_reviews(db: Session = Depends(get_db)):
    rows = db.query(ReviewFeedback).order_by(ReviewFeedback.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "stage": r.stage,
            "reviewer": r.reviewer,
            "decision": r.decision,
            "notes": r.notes,
            "target_return_stage": r.target_return_stage,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/publishing")
def list_publishing(db: Session = Depends(get_db)):
    rows = db.query(PublishingRecord).order_by(PublishingRecord.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "title": r.title,
            "description": r.description,
            "tags": r.tags,
            "visibility": r.visibility,
            "upload_status": r.upload_status,
            "seo_approved": r.seo_approved,
            "public_publish_approved": r.public_publish_approved,
            "youtube_video_url": r.youtube_video_url,
        }
        for r in rows
    ]


@router.get("/analytics")
def list_analytics(channel_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(AnalyticsRecord).join(Project, AnalyticsRecord.project_id == Project.id)
    if channel_id is not None:
        q = q.filter(Project.channel_id == channel_id)
    rows = q.order_by(AnalyticsRecord.id.desc()).all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "source": r.source,
            "metrics": r.metrics,
            "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
        }
        for r in rows
    ]


@router.get("/knowledge")
def list_knowledge(channel_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(KnowledgeEntry)
    if channel_id is not None:
        q = q.filter(KnowledgeEntry.channel_id == channel_id)
    rows = q.order_by(KnowledgeEntry.id.desc()).all()
    return [
        {
            "id": r.id,
            "channel_id": r.channel_id,
            "category": r.category,
            "title": r.title,
            "content": r.content,
            "kind": r.kind,
            "editable": r.editable,
        }
        for r in rows
    ]


@router.post("/knowledge", status_code=201)
def create_knowledge(payload: KnowledgeIn, db: Session = Depends(get_db)):
    channel = (
        db.query(Channel).filter_by(id=payload.channel_id).first()
        if payload.channel_id
        else db.query(Channel).order_by(Channel.id.asc()).first()
    )
    if not channel:
        raise HTTPException(status_code=400, detail="No matching channel configured.")
    data = payload.model_dump(exclude={"channel_id"})
    row = KnowledgeEntry(channel_id=channel.id, **data)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id, "channel_id": row.channel_id, "title": row.title}


@router.put("/knowledge/{entry_id}")
def update_knowledge(entry_id: int, payload: KnowledgeIn, db: Session = Depends(get_db)):
    row = db.query(KnowledgeEntry).filter_by(id=entry_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Knowledge entry not found.")
    row.category = payload.category
    row.title = payload.title.strip()
    row.content = payload.content.strip()
    row.kind = payload.kind
    db.commit()
    return {"id": row.id, "title": row.title, "content": row.content, "kind": row.kind}


@router.delete("/knowledge/{entry_id}")
def delete_knowledge(entry_id: int, db: Session = Depends(get_db)):
    row = db.query(KnowledgeEntry).filter_by(id=entry_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Knowledge entry not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": entry_id}


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db)):
    rows = db.query(AgentTask).order_by(AgentTask.id.desc()).all()
    return [
        {
            "id": t.id,
            "project_id": t.project_id,
            "agent_role": t.agent_role,
            "adapter": t.adapter,
            "task_type": t.task_type,
            "idempotency_key": t.idempotency_key,
            "status": t.status,
            "pause_reason": t.pause_reason,
            "retry_count": t.retry_count,
            "max_retries": t.max_retries,
            "error_message": t.error_message,
            "external_url": t.external_url,
            "screenshot_path": t.screenshot_path,
        }
        for t in rows
    ]


@router.post("/tasks")
def enqueue_task(payload: TaskEnqueueIn, db: Session = Depends(get_db)):
    task, created = coordinator.enqueue_task(db, **payload.model_dump())
    return {"id": task.id, "status": task.status, "duplicate_prevented": not created}


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: int, db: Session = Depends(get_db)):
    try:
        task = coordinator.retry_task(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": task.id, "status": task.status, "retry_count": task.retry_count}


@router.get("/logs")
def list_logs(limit: int = 80, db: Session = Depends(get_db)):
    rows = db.query(AgentLog).order_by(AgentLog.id.desc()).limit(min(limit, 300)).all()
    return [
        {
            "id": r.id,
            "task_id": r.task_id,
            "project_id": r.project_id,
            "level": r.level,
            "adapter": r.adapter,
            "message": r.message,
            "screenshot_path": r.screenshot_path,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/settings")
def list_settings(db: Session = Depends(get_db)):
    rows = db.query(AppSetting).all()
    return {r.key: {"value": r.value, "description": r.description} for r in rows}


@router.put("/settings/{key}")
def update_setting(key: str, payload: SettingUpdateIn, db: Session = Depends(get_db)):
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if not row:
        row = AppSetting(key=key, value=payload.value)
        db.add(row)
    else:
        row.value = payload.value
    db.commit()
    return {"key": key, "value": row.value}


class ReverseGate1AliasIn(BaseModel):
    reason: str = ""
    clear_scenes: bool = True


@router.post("/projects/{project_id}/gate1/reverse-and-reset")
def reverse_gate1_project_alias(
    project_id: int,
    payload: ReverseGate1AliasIn | None = None,
    db: Session = Depends(get_db),
):
    """Exact alias for POST /api/packets/projects/{project_id}/gate1/reverse-and-reset."""
    from app.api.packet_routes import ReverseGate1In, reverse_gate1_endpoint

    body = payload or ReverseGate1AliasIn()
    return reverse_gate1_endpoint(
        project_id,
        ReverseGate1In(reason=body.reason, clear_scenes=body.clear_scenes),
        db,
    )


@router.get("/workflow/meta")
def workflow_meta():
    return {
        "stages": list(STAGES),
        "gates": [{"from_stage": k[0], "to_stage": k[1], "gate_name": v} for k, v in APPROVAL_GATES.items()],
        "rejection_routes": {k: list(v) for k, v in REJECTION_ROUTES.items()},
    }
