from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    handle: Mapped[str | None] = mapped_column(String(100), nullable=True)
    niche: Mapped[str] = mapped_column(String(200), default="Beginner-friendly, no-equipment calisthenics")
    description: Mapped[str] = mapped_column(Text, default="")
    brand_voice: Mapped[str] = mapped_column(Text, default="")
    visual_identity: Mapped[dict] = mapped_column(JSON, default=dict)
    youtube_channel_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    projects: Mapped[list["Project"]] = relationship(back_populates="channel")


class ContentIdea(Base):
    __tablename__ = "content_ideas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(220))
    audience_problem: Mapped[str] = mapped_column(Text, default="")
    hook: Mapped[str] = mapped_column(Text, default="")
    format: Mapped[str] = mapped_column(String(40), default="short")  # short | long
    priority: Mapped[int] = mapped_column(Integer, default=3)
    scores: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(40), default="IDEA", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    idea_id: Mapped[int | None] = mapped_column(ForeignKey("content_ideas.id", ondelete="SET NULL"), nullable=True)
    source_concept_key: Mapped[str | None] = mapped_column(String(220), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(240))
    format: Mapped[str] = mapped_column(String(40), default="short")
    target_duration_sec: Mapped[int] = mapped_column(Integer, default=45)
    stage: Mapped[str] = mapped_column(String(40), default="IDEA", index=True)
    current_script_version: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[int] = mapped_column(Integer, default=3)
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    channel: Mapped[Channel] = relationship(back_populates="projects")
    research_records: Mapped[list["ResearchRecord"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    script_versions: Mapped[list["ScriptVersion"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    scenes: Mapped[list["Scene"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    assets: Mapped[list["Asset"]] = relationship(back_populates="project")
    clips: Mapped[list["GeneratedClip"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    approvals: Mapped[list["ApprovalRecord"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    reviews: Mapped[list["ReviewFeedback"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ResearchRecord(Base):
    __tablename__ = "research_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    topic: Mapped[str] = mapped_column(String(240))
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_type: Mapped[str] = mapped_column(String(60), default="web_research")
    summary: Mapped[str] = mapped_column(Text, default="")
    findings: Mapped[dict] = mapped_column(JSON, default=dict)
    researched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="research_records")


class ScriptVersion(Base):
    __tablename__ = "script_versions"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_script_project_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    author_agent: Mapped[str] = mapped_column(String(80), default="chatgpt_browser")
    external_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    objective: Mapped[str] = mapped_column(Text, default="")
    hook: Mapped[str] = mapped_column(Text, default="")
    narration: Mapped[str] = mapped_column(Text, default="")
    cta: Mapped[str] = mapped_column(Text, default="")
    body_markdown: Mapped[str] = mapped_column(Text, default="")
    reviewer_notes: Mapped[dict] = mapped_column(JSON, default=dict)
    safety_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(40), default="DRAFT")  # DRAFT | REVIEWED | APPROVED | REJECTED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="script_versions")


class Scene(Base):
    __tablename__ = "scenes"
    __table_args__ = (UniqueConstraint("project_id", "scene_number", name="uq_scene_project_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_number: Mapped[int] = mapped_column(Integer)
    duration_sec: Mapped[float] = mapped_column(Float, default=5.0)
    narration_segment: Mapped[str] = mapped_column(Text, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    camera_angle: Mapped[str] = mapped_column(String(140), default="")
    camera_movement: Mapped[str] = mapped_column(String(140), default="")
    subject_movement: Mapped[str] = mapped_column(Text, default="")
    lighting: Mapped[str] = mapped_column(String(140), default="")
    environment: Mapped[str] = mapped_column(Text, default="")
    visual_style: Mapped[str] = mapped_column(String(160), default="")
    flow_prompt: Mapped[str] = mapped_column(Text, default="")
    negative_prompt: Mapped[str] = mapped_column(Text, default="")
    reference_asset_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(40), default="PLANNED")

    project: Mapped[Project] = relationship(back_populates="scenes")


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    asset_type: Mapped[str] = mapped_column(String(60), default="reference_image")
    name: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text, default="")
    file_path: Mapped[str] = mapped_column(String(500), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    reusable: Mapped[bool] = mapped_column(Boolean, default=True)
    approval_status: Mapped[str] = mapped_column(String(40), default="PENDING")  # PENDING | APPROVED | REJECTED
    relations: Mapped[dict] = mapped_column(JSON, default=dict)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project | None] = relationship(back_populates="assets")


class GeneratedClip(Base):
    __tablename__ = "generated_clips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[int | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    file_path: Mapped[str] = mapped_column(String(500), default="")
    source_adapter: Mapped[str] = mapped_column(String(80), default="google_flow_browser")
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    qa_status: Mapped[str] = mapped_column(String(40), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="clips")


class EditingProject(Base):
    __tablename__ = "editing_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    backend: Mapped[str] = mapped_column(String(60), default="ffmpeg")  # ffmpeg | browser_editor | desktop_gui
    preset: Mapped[str] = mapped_column(String(80), default="youtube_shorts_1080x1920")
    output_path: Mapped[str] = mapped_column(String(500), default="")
    timeline: Mapped[dict] = mapped_column(JSON, default=dict)
    qa_report: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(40), default="DRAFT")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReviewFeedback(Base):
    __tablename__ = "review_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(40))
    reviewer: Mapped[str] = mapped_column(String(80), default="human")
    decision: Mapped[str] = mapped_column(String(40))  # APPROVE | REJECT | COMMENT
    notes: Mapped[str] = mapped_column(Text, default="")
    target_return_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="reviews")


class ApprovalRecord(Base):
    """Persisted human approval required by backend workflow gates."""

    __tablename__ = "approval_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    gate_name: Mapped[str] = mapped_column(String(80), index=True)
    from_stage: Mapped[str] = mapped_column(String(40))
    to_stage: Mapped[str] = mapped_column(String(40))
    artifact_version: Mapped[int] = mapped_column(Integer, default=1)
    approved_by: Mapped[str] = mapped_column(String(80), default="human")
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="approvals")


class PublishingRecord(Base):
    __tablename__ = "publishing_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    thumbnail_path: Mapped[str] = mapped_column(String(500), default="")
    playlist: Mapped[str | None] = mapped_column(String(160), nullable=True)
    audience_declaration: Mapped[str] = mapped_column(String(60), default="not_made_for_kids")
    visibility: Mapped[str] = mapped_column(String(40), default="private")  # private | unlisted | scheduled | public
    upload_status: Mapped[str] = mapped_column(String(40), default="DRAFT")
    youtube_video_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    seo_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    synthetic_content_disclosed: Mapped[bool] = mapped_column(Boolean, default=False)
    public_publish_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AnalyticsRecord(Base):
    __tablename__ = "analytics_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(80), default="youtube_studio_browser")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentTask(Base):
    __tablename__ = "agent_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_role: Mapped[str] = mapped_column(String(80))
    adapter: Mapped[str] = mapped_column(String(80))
    task_type: Mapped[str] = mapped_column(String(80))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(40), default="QUEUED", index=True)
    # QUEUED | RUNNING | PAUSED_FOR_HUMAN | SUCCEEDED | FAILED | INTERRUPTED | CANCELLED
    pause_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    external_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AgentLog(Base):
    __tablename__ = "agent_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("agent_tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    level: Mapped[str] = mapped_column(String(20), default="INFO")
    adapter: Mapped[str] = mapped_column(String(80), default="system")
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BrowserAccount(Base):
    """Isolated persistent Chromium profile with backend-enforced site allowlist."""

    __tablename__ = "browser_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    profile_dir_name: Mapped[str] = mapped_column(String(120))
    allowed_services: Mapped[list] = mapped_column(JSON, default=list)
    default_for_services: Mapped[list] = mapped_column(JSON, default=list)
    role: Mapped[str] = mapped_column(String(80), default="production")  # production | standby | personal
    status: Mapped[str] = mapped_column(String(40), default="ACTIVE")  # ACTIVE | PAUSED | LIMIT_REACHED
    daily_task_count: Mapped[int] = mapped_column(Integer, default=0)
    daily_count_date: Mapped[str] = mapped_column(String(16), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AccountServiceSession(Base):
    """Per-(account, service) session health record."""

    __tablename__ = "account_service_sessions"
    __table_args__ = (UniqueConstraint("account_key", "service_key", name="uq_account_service"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_key: Mapped[str] = mapped_column(String(64), index=True)
    service_key: Mapped[str] = mapped_column(String(60), index=True)
    status: Mapped[str] = mapped_column(String(40), default="UNKNOWN")
    details: Mapped[str] = mapped_column(Text, default="Not checked yet.")
    last_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BrowserSession(Base):
    __tablename__ = "browser_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_key: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(400))
    adapter_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), default="UNKNOWN")
    # UNKNOWN | AUTHENTICATED | LOGIN_REQUIRED | CHALLENGE_DETECTED | LIMIT_REACHED | ERROR
    details: Mapped[str] = mapped_column(Text, default="Not checked yet.")
    last_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KnowledgeEntry(Base):
    __tablename__ = "knowledge_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(80), default="guidelines")
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(40), default="rule")  # rule | observation | hypothesis | brand
    editable: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    description: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class InboxItem(Base):
    """Per-project downloaded media capture & routing record (deduplicated)."""

    __tablename__ = "inbox_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[int | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True, index=True)
    media_kind: Mapped[str] = mapped_column(String(20), default="video")  # video | image
    source: Mapped[str] = mapped_column(String(40), default="downloads_watcher")  # playwright_download | downloads_watcher | manual_upload
    source_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    inbox_path: Mapped[str] = mapped_column(String(500), default="")
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    mime_or_ext: Mapped[str] = mapped_column(String(40), default="")
    attached_clip_id: Mapped[int | None] = mapped_column(ForeignKey("generated_clips.id", ondelete="SET NULL"), nullable=True)
    attached_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="IMPORTED")  # IMPORTED | UNASSIGNED | FAILED | RETAGGED
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectStageTiming(Base):
    """Tracks active hands-on time vs. idle/generation-wait time per workflow stage."""

    __tablename__ = "project_stage_timings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(40), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active_sec: Mapped[float] = mapped_column(Float, default=0.0)
    wait_sec: Mapped[float] = mapped_column(Float, default=0.0)
    is_paused_for_wait: Mapped[bool] = mapped_column(Boolean, default=False)
    last_state_change_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChannelBrain(Base):
    """Strictly channel_id-scoped Channel Brain configuration & memory blocks."""

    __tablename__ = "channel_brains"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True)
    default_format: Mapped[str] = mapped_column(String(30), default="short")  # short | long | mixed
    visual_mode: Mapped[str] = mapped_column(String(60), default="editorial_anatomy_2d")
    bible: Mapped[dict] = mapped_column(JSON, default=dict)
    visual_kit: Mapped[dict] = mapped_column(JSON, default=dict)
    voice_kit: Mapped[dict] = mapped_column(JSON, default=dict)
    ai_routing: Mapped[dict] = mapped_column(JSON, default=dict)
    production_budget: Mapped[dict] = mapped_column(JSON, default=dict)
    gate_checklists: Mapped[dict] = mapped_column(JSON, default=dict)
    editing_profile_json: Mapped[dict] = mapped_column(JSON, default=dict)
    audio_profile_json: Mapped[dict] = mapped_column(JSON, default=dict)
    emotions_json: Mapped[list] = mapped_column(JSON, default=list)
    props_library_json: Mapped[list] = mapped_column(JSON, default=list)
    review_status: Mapped[str] = mapped_column(String(30), default="PENDING_REVIEW")  # PENDING_REVIEW | APPROVED
    seeded_notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DomainLibraryEntry(Base):
    """Niche-agnostic Domain Library entry (seeded with calisthenics for Calkith, editable for any niche)."""

    __tablename__ = "domain_library_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(180))
    category: Mapped[str] = mapped_column(String(80), default="general")
    cues: Mapped[list] = mapped_column(JSON, default=list)
    common_mistakes: Mapped[list] = mapped_column(JSON, default=list)
    easier_version: Mapped[str] = mapped_column(Text, default="")
    harder_version: Mapped[str] = mapped_column(Text, default="")
    best_angle: Mapped[str] = mapped_column(String(80), default="strict_side_profile")
    active_muscles: Mapped[list] = mapped_column(JSON, default=list)
    safety_notes: Mapped[str] = mapped_column(Text, default="")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    review_status: Mapped[str] = mapped_column(String(30), default="PENDING_REVIEW")
    source: Mapped[str] = mapped_column(String(40), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MusicLibraryTrack(Base):
    """Per-channel reusable Music Library metadata & local tracks."""

    __tablename__ = "music_library_tracks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(180))
    mood: Mapped[str] = mapped_column(String(120), default="calm minimalist pulse")
    bpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, default="")
    file_path: Mapped[str] = mapped_column(String(500), default="")
    plan_note: Mapped[str] = mapped_column(String(200), default="Verify Google AI Pro/Plus commercial rights before monetizing")
    track_role: Mapped[str] = mapped_column(String(40), default="primary_bed")  # primary_bed | elevation_stinger
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChannelMemoryEvent(Base):
    """Per-channel Memory: published videos, rejections, proposed rules & user decisions."""

    __tablename__ = "channel_memory_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)  # published_video | rejection | proposed_rule | research_note
    title: Mapped[str] = mapped_column(String(220), default="")
    hook: Mapped[str] = mapped_column(Text, default="")
    topic: Mapped[str] = mapped_column(String(220), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    proposed_rule: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="RECORDED")  # RECORDED | PENDING_APPROVAL | ACCEPTED | DISCARDED
    source: Mapped[str] = mapped_column(String(80), default="user")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResearchImportBatch(Base):
    """Staged Bring-Your-Own-Research import with additions & conflict preview before accepting."""

    __tablename__ = "research_import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    source_type: Mapped[str] = mapped_column(String(40), default="user_paste")  # user_paste | file_upload | url
    source_label: Mapped[str] = mapped_column(String(300), default="")
    source_date: Mapped[str] = mapped_column(String(40), default="")
    priority: Mapped[str] = mapped_column(String(20), default="user")  # user | ai
    raw_excerpt: Mapped[str] = mapped_column(Text, default="")
    parsed_items: Mapped[list] = mapped_column(JSON, default=list)
    conflicts: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="PREVIEW")  # PREVIEW | APPLIED | DISCARDED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProductionPacket(Base):
    """Phase 3 unified Production Packet + Two Human Gates (Gate 1 pre-gen, Gate 2 post-edit)."""

    __tablename__ = "production_packets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(40), default="DRAFT")  # DRAFT | GATE1_APPROVED | GATE2_APPROVED
    concept: Mapped[dict] = mapped_column(JSON, default=dict)
    full_script: Mapped[dict] = mapped_column(JSON, default=dict)
    scenes_json: Mapped[list] = mapped_column(JSON, default=list)
    thumbnail_prompt: Mapped[str] = mapped_column(Text, default="")
    seo_json: Mapped[dict] = mapped_column(JSON, default=dict)
    music_direction_json: Mapped[dict] = mapped_column(JSON, default=dict)
    packet_history_json: Mapped[list] = mapped_column(JSON, default=list)
    credit_summary: Mapped[dict] = mapped_column(JSON, default=dict)
    timing_validation: Mapped[dict] = mapped_column(JSON, default=dict)
    generator_service: Mapped[str] = mapped_column(String(40), default="claude")
    generator_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    repaired_once: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_json: Mapped[str] = mapped_column(Text, default="")
    gate1_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    gate1_safety_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    gate1_notes: Mapped[str] = mapped_column(Text, default="")
    gate1_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    gate2_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    gate2_follow_along_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    gate2_synthetic_disclosed: Mapped[bool] = mapped_column(Boolean, default=False)
    gate2_notes: Mapped[str] = mapped_column(Text, default="")
    gate2_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CompetitorTeardown(Base):
    """Per-channel structured Viral Shorts teardown extracted via browser YouTube search."""

    __tablename__ = "competitor_teardowns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    research_mode: Mapped[str] = mapped_column(String(40), default="topic_discovery")  # topic_discovery | competitor_teardown
    niche_pillar: Mapped[str] = mapped_column(String(160), default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    channel_name: Mapped[str] = mapped_column(String(180), default="unverified")
    views: Mapped[str] = mapped_column(String(80), default="unverified")
    publish_window: Mapped[str] = mapped_column(String(120), default="unverified")
    title: Mapped[str] = mapped_column(String(260), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    hook_first_2_sec: Mapped[str] = mapped_column(Text, default="")
    video_style: Mapped[str] = mapped_column(String(180), default="")
    cut_cadence_and_editing_proficiency: Mapped[str] = mapped_column(Text, default="")
    music_energy_pattern: Mapped[str] = mapped_column(String(220), default="")
    # Competitor Teardown structured fields (faceless / AI-driven / animated outlier analysis)
    account_style: Mapped[str] = mapped_column(String(160), default="")
    video_length_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_cut_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    hook_0_2s_visual: Mapped[str] = mapped_column(Text, default="")
    hook_0_2s_spoken: Mapped[str] = mapped_column(Text, default="")
    coaching_cues_style: Mapped[str] = mapped_column(Text, default="")
    visual_overlays_used: Mapped[str] = mapped_column(Text, default="")
    audio_music_arc: Mapped[str] = mapped_column(Text, default="")
    adaptable_takeaways: Mapped[list] = mapped_column(JSON, default=list)
    verified_stats: Mapped[bool] = mapped_column(Boolean, default=False)
    shortlisted: Mapped[bool] = mapped_column(Boolean, default=True)
    raw_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ViralSynthesisReport(Base):
    """Staged, reviewable ResearchReport comparing outlier Shorts against active Channel Brain.

    ALWAYS defaults to push_status='REVIEW_ONLY' — never auto-pushes into ChannelBrain.
    """

    __tablename__ = "viral_synthesis_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    research_mode: Mapped[str] = mapped_column(String(40), default="topic_discovery")  # topic_discovery | competitor_teardown
    push_status: Mapped[str] = mapped_column(String(40), default="REVIEW_ONLY")  # REVIEW_ONLY | REFERENCE_ONLY | PARTIALLY_PUSHED | PUSHED
    service_used: Mapped[str] = mapped_column(String(60), default="gemini")
    teardown_ids: Mapped[list] = mapped_column(JSON, default=list)
    implementable_for_channel: Mapped[list] = mapped_column(JSON, default=list)
    staged_takeaways: Mapped[list] = mapped_column(JSON, default=list)
    pushed_rule_ids: Mapped[list] = mapped_column(JSON, default=list)
    shortlisted_topics: Mapped[list] = mapped_column(JSON, default=list)
    gate1_prompt_packets: Mapped[list] = mapped_column(JSON, default=list)
    raw_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResearchSession(Base):
    """2-Stage Viral Research Engine session (Gemini Discovery -> ChatGPT Validation -> Selective Ingestion).

    ALWAYS defaults to push_status='REVIEW_ONLY' — NEVER auto-overwrites ChannelBrain.
    """

    __tablename__ = "research_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    focus_hint: Mapped[str] = mapped_column(Text, default="")
    gemini_prompt: Mapped[str] = mapped_column(Text, default="")
    gemini_raw_json: Mapped[str] = mapped_column(Text, default="")
    gemini_parsed_json: Mapped[dict] = mapped_column(JSON, default=dict)
    chatgpt_prompt: Mapped[str] = mapped_column(Text, default="")
    chatgpt_raw_json: Mapped[str] = mapped_column(Text, default="")
    chatgpt_validated_json: Mapped[dict] = mapped_column(JSON, default=dict)
    push_status: Mapped[str] = mapped_column(String(40), default="REVIEW_ONLY")  # REVIEW_ONLY | REFERENCE_ONLY | PARTIALLY_PUSHED | PUSHED
    pushed_rule_ids: Mapped[list] = mapped_column(JSON, default=list)
    promoted_project_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
