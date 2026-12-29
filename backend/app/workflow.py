"""Backend-enforced 15-stage CreatorOS workflow state machine."""
from __future__ import annotations

from dataclasses import dataclass
from sqlalchemy.orm import Session

from app.models import ApprovalRecord, AgentLog, Project, ReviewFeedback
from app.timing import record_stage_change


STAGES: tuple[str, ...] = (
    "IDEA",
    "RESEARCHED",
    "SCRIPT_DRAFT",
    "SCRIPT_REVIEW",
    "SCRIPT_APPROVED",
    "ASSETS_READY",
    "FLOW_QUEUED",
    "CLIPS_GENERATED",
    "QA_REVIEW",
    "EDITED",
    "HUMAN_REVIEW",
    "SEO_READY",
    "UPLOAD_READY",
    "PUBLISHED",
    "ANALYTICS_MONITORING",
)

STAGE_INDEX = {stage: idx for idx, stage in enumerate(STAGES)}

# Mandatory human approval gates: (from_stage, to_stage) -> gate_name
APPROVAL_GATES: dict[tuple[str, str], str] = {
    ("SCRIPT_REVIEW", "SCRIPT_APPROVED"): "script_approval",
    ("ASSETS_READY", "FLOW_QUEUED"): "assets_approval",
    ("HUMAN_REVIEW", "SEO_READY"): "final_video_approval",
    ("SEO_READY", "UPLOAD_READY"): "seo_packaging_approval",
    ("UPLOAD_READY", "PUBLISHED"): "public_publish_approval",
}

# Permitted backward rejection routes
REJECTION_ROUTES: dict[str, tuple[str, ...]] = {
    "RESEARCHED": ("IDEA",),
    "SCRIPT_DRAFT": ("RESEARCHED", "IDEA"),
    "SCRIPT_REVIEW": ("SCRIPT_DRAFT", "RESEARCHED"),
    "SCRIPT_APPROVED": ("SCRIPT_DRAFT",),
    "ASSETS_READY": ("SCRIPT_DRAFT",),
    "FLOW_QUEUED": ("ASSETS_READY",),
    "CLIPS_GENERATED": ("FLOW_QUEUED", "ASSETS_READY"),
    "QA_REVIEW": ("FLOW_QUEUED", "ASSETS_READY"),
    "EDITED": ("FLOW_QUEUED", "ASSETS_READY"),
    "HUMAN_REVIEW": ("EDITED", "FLOW_QUEUED", "ASSETS_READY", "SCRIPT_DRAFT"),
    "SEO_READY": ("HUMAN_REVIEW", "EDITED"),
    "UPLOAD_READY": ("SEO_READY", "HUMAN_REVIEW", "EDITED"),
}


class WorkflowError(Exception):
    def __init__(self, message: str, code: str = "WORKFLOW_ERROR"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class TransitionOptions:
    requires_gate: str | None
    allowed_next: str | None
    allowed_reject_to: tuple[str, ...]


def get_transition_info(stage: str) -> TransitionOptions:
    if stage not in STAGE_INDEX:
        raise WorkflowError(f"Unknown workflow stage: {stage}", "INVALID_STAGE")
    idx = STAGE_INDEX[stage]
    nxt = STAGES[idx + 1] if idx + 1 < len(STAGES) else None
    gate = APPROVAL_GATES.get((stage, nxt)) if nxt else None
    return TransitionOptions(
        requires_gate=gate,
        allowed_next=nxt,
        allowed_reject_to=REJECTION_ROUTES.get(stage, ()),
    )


def has_active_approval(
    db: Session,
    project: Project,
    from_stage: str,
    to_stage: str,
) -> ApprovalRecord | None:
    gate = APPROVAL_GATES.get((from_stage, to_stage))
    if not gate:
        return None
    expected_version = project.current_script_version or 1
    return (
        db.query(ApprovalRecord)
        .filter(
            ApprovalRecord.project_id == project.id,
            ApprovalRecord.gate_name == gate,
            ApprovalRecord.from_stage == from_stage,
            ApprovalRecord.to_stage == to_stage,
            ApprovalRecord.artifact_version == expected_version,
            ApprovalRecord.active.is_(True),
        )
        .order_by(ApprovalRecord.created_at.desc())
        .first()
    )


def record_approval(
    db: Session,
    project: Project,
    to_stage: str,
    approved_by: str = "human",
    notes: str = "",
) -> ApprovalRecord:
    gate = APPROVAL_GATES.get((project.stage, to_stage))
    if not gate:
        raise WorkflowError(
            f"No approval gate is defined for {project.stage} → {to_stage}.",
            "NO_GATE",
        )
    if approved_by != "human":
        raise WorkflowError(
            "Approval gates can only be signed by a human reviewer.",
            "HUMAN_APPROVAL_REQUIRED",
        )
    version = project.current_script_version or 1
    approval = ApprovalRecord(
        project_id=project.id,
        gate_name=gate,
        from_stage=project.stage,
        to_stage=to_stage,
        artifact_version=version,
        approved_by=approved_by,
        notes=notes,
        active=True,
    )
    db.add(approval)
    db.add(
        ReviewFeedback(
            project_id=project.id,
            stage=project.stage,
            reviewer=approved_by,
            decision="APPROVE",
            notes=notes or f"Approved gate '{gate}' for v{version}.",
        )
    )
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="workflow",
            message=f"Human approved gate '{gate}' ({project.stage} → {to_stage}, v{version}).",
            details={"gate": gate, "notes": notes},
        )
    )
    db.commit()
    db.refresh(approval)
    return approval


def advance_project(
    db: Session,
    project: Project,
    target_stage: str,
    actor: str = "system",
    notes: str = "",
) -> Project:
    if target_stage not in STAGE_INDEX:
        raise WorkflowError(f"Unknown target stage: {target_stage}", "INVALID_STAGE")

    current_idx = STAGE_INDEX[project.stage]
    target_idx = STAGE_INDEX[target_stage]

    if target_idx == current_idx:
        return project

    # Prevent skipping stages forward
    if target_idx > current_idx + 1:
        raise WorkflowError(
            f"Cannot skip stages: {project.stage} → {target_stage}. "
            f"Next valid stage is {STAGES[current_idx + 1]}.",
            "SKIP_NOT_ALLOWED",
        )

    # Backward transitions must go through reject_project()
    if target_idx < current_idx:
        raise WorkflowError(
            f"Use rejection flow to move backwards from {project.stage} to {target_stage}.",
            "USE_REJECT_ENDPOINT",
        )

    gate = APPROVAL_GATES.get((project.stage, target_stage))
    if gate:
        approval = has_active_approval(db, project, project.stage, target_stage)
        if not approval:
            raise WorkflowError(
                f"Gate '{gate}' blocks {project.stage} → {target_stage}. "
                f"Explicit human approval is required first.",
                "GATE_BLOCKED",
            )

    old_stage = project.stage
    project.stage = target_stage
    project.last_error = None
    record_stage_change(db, project, old_stage=old_stage, new_stage=target_stage)
    db.add(
        AgentLog(
            project_id=project.id,
            level="INFO",
            adapter="workflow",
            message=f"Project advanced: {old_stage} → {target_stage} (by {actor}).",
            details={"from": old_stage, "to": target_stage, "notes": notes},
        )
    )
    db.commit()
    db.refresh(project)
    return project


def reject_project(
    db: Session,
    project: Project,
    return_to_stage: str,
    reason: str,
    reviewer: str = "human",
) -> Project:
    allowed = REJECTION_ROUTES.get(project.stage, ())
    if return_to_stage not in allowed:
        raise WorkflowError(
            f"Cannot reject {project.stage} back to {return_to_stage}. Allowed: {allowed or 'none'}.",
            "INVALID_REJECTION_TARGET",
        )
    if not reason.strip():
        raise WorkflowError("Rejection feedback reason is required.", "REASON_REQUIRED")

    old_stage = project.stage
    # Invalidate downstream approvals when sending work backwards
    return_idx = STAGE_INDEX[return_to_stage]
    for record in db.query(ApprovalRecord).filter(
        ApprovalRecord.project_id == project.id, ApprovalRecord.active.is_(True)
    ):
        if STAGE_INDEX.get(record.to_stage, 0) > return_idx:
            record.active = False

    project.stage = return_to_stage
    record_stage_change(db, project, old_stage=old_stage, new_stage=return_to_stage)
    db.add(
        ReviewFeedback(
            project_id=project.id,
            stage=old_stage,
            reviewer=reviewer,
            decision="REJECT",
            notes=reason.strip(),
            target_return_stage=return_to_stage,
        )
    )
    db.add(
        AgentLog(
            project_id=project.id,
            level="WARNING",
            adapter="workflow",
            message=f"Rejected at {old_stage} → returned to {return_to_stage}: {reason.strip()}",
            details={"from": old_stage, "to": return_to_stage, "reviewer": reviewer},
        )
    )
    db.commit()
    db.refresh(project)
    return project
