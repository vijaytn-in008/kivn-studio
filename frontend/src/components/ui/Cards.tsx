import type { ReactNode } from "react";
import { CheckCircle2, FileBox, FolderOpen, XCircle } from "lucide-react";
import type { ProjectItem, ResourceSnapshot } from "../../api";
import { StatusBadge } from "./StatusBadge";

const STAGES_ORDER = [
  "IDEA", "RESEARCHED", "SCRIPT_DRAFT", "SCRIPT_REVIEW", "SCRIPT_APPROVED",
  "ASSETS_READY", "FLOW_QUEUED", "CLIPS_GENERATED", "QA_REVIEW", "EDITED",
  "HUMAN_REVIEW", "SEO_READY", "UPLOAD_READY", "PUBLISHED", "ANALYTICS_MONITORING",
];

function stagePercent(stage: string): number {
  const idx = STAGES_ORDER.indexOf(stage);
  if (idx < 0) return 0;
  return Math.round(((idx + 1) / STAGES_ORDER.length) * 100);
}

/* 1. Statistics Card */
export function StatCard({
  label,
  value,
  meta,
  tone,
}: {
  label: string;
  value: string | number;
  meta?: string;
  tone?: "ok" | "warn" | "err" | "accent";
}) {
  return (
    <div className="stat-card">
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${tone ?? ""}`}>{value}</span>
      {meta && <span className="stat-meta">{meta}</span>}
    </div>
  );
}

/* 2. Project Card */
export function ProjectCard({
  project,
  onOpen,
}: {
  project: ProjectItem;
  onOpen: (id: number) => void;
}) {
  const pct = stagePercent(project.stage);
  return (
    <article
      className="project-card"
      role="button"
      tabIndex={0}
      onClick={() => onOpen(project.id)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen(project.id);
        }
      }}
    >
      <div className="project-card-top">
        <h4 className="project-card-title">{project.title}</h4>
        <StatusBadge status={project.stage} />
      </div>
      <div className="btn-row">
        <span className="badge tabular">{project.format.toUpperCase()} • {project.target_duration_sec}s</span>
        <span className="badge tabular">Script v{project.current_script_version}</span>
        {project.requires_gate && (
          <StatusBadge status="WAITING_FOR_APPROVAL" label={`Gate: ${project.requires_gate}`} />
        )}
      </div>
      <div>
        <div className="meter-head" style={{ marginBottom: 4 }}>
          <span className="muted">Workflow progress</span>
          <span className="tabular">{pct}%</span>
        </div>
        <div className="progress-track">
          <div
            className={`progress-fill ${project.requires_gate ? "warn" : pct === 100 ? "ok" : ""}`}
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>
      <div className="project-card-foot">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
          <FolderOpen size={12} /> Open workspace
        </span>
        <span className="tabular">Priority {project.priority}</span>
      </div>
    </article>
  );
}

/* 3. Production Progress Card */
export function ProgressCard({
  title,
  counts,
}: {
  title: string;
  counts: { queued: number; running: number; waiting: number; blocked: number; failed: number; completed: number };
}) {
  const total = Math.max(1, counts.queued + counts.running + counts.waiting + counts.blocked + counts.failed + counts.completed);
  const items = [
    { label: "Queued", val: counts.queued, cls: "" },
    { label: "Running", val: counts.running, cls: "" },
    { label: "Waiting approval", val: counts.waiting, cls: "warn" },
    { label: "Blocked", val: counts.blocked, cls: "warn" },
    { label: "Failed", val: counts.failed, cls: "err" },
    { label: "Completed", val: counts.completed, cls: "ok" },
  ];
  return (
    <div className="progress-card">
      <div className="panel-header" style={{ marginBottom: 4 }}>
        <h3>{title}</h3>
        <span className="badge tabular">{total === 1 && counts.queued + counts.running + counts.waiting + counts.blocked + counts.failed + counts.completed === 0 ? "0" : counts.queued + counts.running + counts.waiting + counts.blocked + counts.failed + counts.completed} total</span>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {items.map((it) => (
          <div key={it.label} className="meter-row">
            <div className="meter-head">
              <span>{it.label}</span>
              <span className="tabular">{it.val}</span>
            </div>
            <div className="progress-track">
              <div className={`progress-fill ${it.cls}`} style={{ width: `${Math.round((it.val / total) * 100)}%` }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

/* 4. Agent Activity Card */
export function AgentCard({
  role,
  adapter,
  scope,
  accountName,
  sessionStatus,
  latestTask,
  onRetry,
}: {
  role: string;
  adapter: string;
  scope: string;
  accountName?: string | null;
  sessionStatus: string;
  latestTask?: any;
  onRetry?: (id: number) => void;
}) {
  return (
    <div className="agent-card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <strong style={{ fontSize: 13, color: "var(--ivory)" }}>{role}</strong>
        <StatusBadge status={sessionStatus} />
      </div>
      <div className="mono muted">{adapter}</div>
      <div className="secondary" style={{ fontSize: 12 }}>Target: {scope}</div>
      <div style={{ fontSize: 11.5, color: accountName ? "var(--ice-blue)" : "var(--text-muted)" }}>
        {accountName ? `Routed account: ${accountName}` : "No routed account assigned"}
      </div>
      <div style={{ borderTop: "1px solid var(--border-subtle)", paddingTop: 8, marginTop: "auto" }}>
        <div className="muted" style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>
          Current / Latest Task
        </div>
        {latestTask ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
            <div className="btn-row">
              <StatusBadge status={latestTask.status} />
              <span className="mono">{latestTask.task_type}</span>
            </div>
            {latestTask.error_message && (
              <div className="muted" style={{ fontSize: 11.5 }}>{latestTask.error_message}</div>
            )}
            {onRetry && ["FAILED", "INTERRUPTED", "PAUSED_FOR_HUMAN", "CANCELLED"].includes(latestTask.status) && (
              <div>
                <button className="btn sm" onClick={() => onRetry(latestTask.id)}>Retry / Resume</button>
              </div>
            )}
          </div>
        ) : (
          <span className="muted" style={{ fontSize: 12 }}>Idle — no task executed</span>
        )}
      </div>
    </div>
  );
}

/* 5. Approval Card */
export function ApprovalCard({
  project,
  rejectValue,
  onRejectChange,
  onApprove,
  onReject,
  onOpen,
}: {
  project: ProjectItem;
  rejectValue: string;
  onRejectChange: (val: string) => void;
  onApprove: () => void;
  onReject: () => void;
  onOpen: () => void;
}) {
  return (
    <div className="approval-card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10, flexWrap: "wrap" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
          <strong style={{ fontSize: 13.5, color: "var(--ivory)" }}>{project.title}</strong>
          <div className="btn-row">
            <StatusBadge status={project.stage} />
            <StatusBadge status="WAITING_FOR_APPROVAL" label={`Gate: ${project.requires_gate}`} />
            <span className="badge tabular">v{project.current_script_version}</span>
          </div>
        </div>
        <button className="btn sm" onClick={onOpen}>Open Workspace</button>
      </div>
      <div className="btn-row">
        <button className="btn primary sm" onClick={onApprove}>
          <CheckCircle2 size={13} /> Approve → {project.allowed_next}
        </button>
        {project.allowed_reject_to.length > 0 && (
          <>
            <input
              className="input"
              style={{ maxWidth: 280, height: 26, fontSize: 12 }}
              placeholder="Revision instructions..."
              value={rejectValue}
              onChange={(e) => onRejectChange(e.target.value)}
            />
            <button className="btn danger sm" onClick={onReject}>
              <XCircle size={12} /> Request Revision
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/* 6. Asset Preview Card */
export function AssetCard({ asset }: { asset: any }) {
  return (
    <div className="asset-card">
      <div className="asset-preview-frame">
        <FileBox size={22} strokeWidth={1.5} />
        <StatusBadge status={asset.approval_status} />
      </div>
      <div className="asset-card-body">
        <div className="mono muted" style={{ fontSize: 10.5 }}>{asset.asset_uid} • v{asset.version}</div>
        <strong style={{ fontSize: 13, color: "var(--ivory)" }}>{asset.name}</strong>
        <div className="secondary" style={{ fontSize: 12 }}>{asset.description}</div>
        <div className="btn-row" style={{ marginTop: 4 }}>
          <span className="badge">{asset.asset_type}</span>
          {asset.reusable && <span className="badge info">Reusable</span>}
        </div>
        <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>{asset.file_path}</div>
      </div>
    </div>
  );
}

/* 7. Publishing Card */
export function PublishingCard({ item }: { item: any }) {
  return (
    <div className="publishing-card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
        <strong style={{ fontSize: 13.5, color: "var(--ivory)" }}>{item.title}</strong>
        <StatusBadge status={item.visibility} />
      </div>
      <div className="secondary" style={{ fontSize: 12 }}>{item.description}</div>
      <div className="btn-row">
        <span className="badge">Upload: {item.upload_status}</span>
        <StatusBadge status={item.seo_approved ? "APPROVED" : "PENDING"} label={item.seo_approved ? "SEO Approved" : "SEO Pending"} />
        <StatusBadge
          status={item.public_publish_approved ? "APPROVED" : "BLOCKED"}
          label={item.public_publish_approved ? "Public Approved" : "Public Locked"}
        />
      </div>
    </div>
  );
}

/* 8. System Status Card */
export function SystemStatusCard({
  resources,
  browserRunning,
  activeAccount,
  action,
}: {
  resources: ResourceSnapshot | null;
  browserRunning: boolean;
  activeAccount?: string | null;
  action?: ReactNode;
}) {
  const ramPct = resources?.ram_percent ?? 0;
  const diskPct = resources?.disk_percent ?? 0;
  const cpuPct = resources?.cpu_percent ?? 0;
  return (
    <div className="system-card">
      <div className="panel-header" style={{ marginBottom: 0 }}>
        <h3>System Status</h3>
        <span className={`badge ${browserRunning ? "ok" : ""}`}>
          {browserRunning ? `Browser: ${activeAccount || "active"}` : "Browser idle"}
        </span>
      </div>
      <div className="meter-row">
        <div className="meter-head">
          <span>RAM ({resources?.ram_used_gb ?? 0}/{resources?.ram_total_gb ?? 0} GB)</span>
          <span>{ramPct}%</span>
        </div>
        <div className="progress-track">
          <div className={`progress-fill ${ramPct >= 90 ? "err" : ramPct >= 80 ? "warn" : "ok"}`} style={{ width: `${ramPct}%` }} />
        </div>
      </div>
      <div className="meter-row">
        <div className="meter-head"><span>CPU</span><span>{cpuPct}%</span></div>
        <div className="progress-track">
          <div className="progress-fill" style={{ width: `${Math.min(100, cpuPct)}%` }} />
        </div>
      </div>
      <div className="meter-row">
        <div className="meter-head">
          <span>Disk ({resources?.disk_free_gb ?? 0} GB free)</span>
          <span>{diskPct}%</span>
        </div>
        <div className="progress-track">
          <div className="progress-fill" style={{ width: `${diskPct}%` }} />
        </div>
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11, color: "var(--text-muted)" }}>
        <span>Sequential queue • {resources?.max_concurrent_jobs ?? 1} worker</span>
        {action}
      </div>
    </div>
  );
}
