import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, Clock, Pause, Play, Trash2, XCircle } from "lucide-react";
import { apiGet, apiSend, BrowserSession, ProjectItem } from "../api";
import { EditingWorkbenchPanel, QaReviewPanel } from "./EditingQaPanels";
import { FlowProductionPanel } from "./FlowProductionPanel";
import { ImageGenWorkbench } from "./ImageGenPanel";
import { IdeasCreativePanel, ResearchPanel, ScriptsWorkbenchPanel } from "./IntelligencePanels";
import { Gate1PacketPanel, Gate2ReviewPanel } from "./ProductionGatesPanel";
import { PublishingPanel } from "./PublishingPanel";
import { AssetsLibraryPanel, VisualDirectorPanel } from "./VisualAssetsPanels";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type WorkspaceTab =
  | "research"
  | "script"
  | "creative"
  | "assets"
  | "production"
  | "editing"
  | "qa"
  | "publishing"
  | "history";

const TABS: { id: WorkspaceTab; label: string; agent: string }[] = [
  { id: "research", label: "Research", agent: "research_browser_adapter" },
  { id: "script", label: "Script", agent: "chatgpt / gemini / claude" },
  { id: "creative", label: "Creative direction", agent: "chatgpt_browser_adapter" },
  { id: "assets", label: "Visual assets", agent: "asset_library" },
  { id: "production", label: "Production", agent: "google_flow_browser_adapter" },
  { id: "editing", label: "Editing", agent: "ffmpeg_backend" },
  { id: "qa", label: "Quality assurance", agent: "human_review_gate" },
  { id: "publishing", label: "Publishing", agent: "youtube_studio_browser_adapter" },
  { id: "history", label: "Version history", agent: "audit_log" },
];

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function ProjectWorkspace({
  project,
  channelId,
  channels = [],
  sessions,
  research,
  scripts,
  ideas,
  scenes,
  assets,
  clips,
  editing,
  reviews,
  publishing,
  logs,
  onTabChange,
  onBack,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  channelId: number | null;
  channels?: any[];
  sessions: BrowserSession[];
  research: any[];
  scripts: any[];
  ideas: any[];
  scenes: any[];
  assets: any[];
  clips: any[];
  editing: any[];
  reviews: any[];
  publishing: any[];
  logs: any[];
  onTabChange?: (label: string) => void;
  onBack: () => void;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [tab, setTab] = useState<WorkspaceTab>("script");
  const [rejectReason, setRejectReason] = useState("");
  const [timings, setTimings] = useState<any>(null);
  const [showStageTimes, setShowStageTimes] = useState(false);
  const [scopedAssets, setScopedAssets] = useState<any[] | null>(null);
  const [confirmDeleteProj, setConfirmDeleteProj] = useState(false);
  const [deletingProj, setDeletingProj] = useState(false);

  const loadScopedAssets = useCallback(async () => {
    try {
      setScopedAssets(await apiGet<any[]>(`/api/assets?channel_id=${project.channel_id}`));
    } catch {
      /* fallback to parent assets */
    }
  }, [project.channel_id]);

  useEffect(() => {
    void loadScopedAssets();
  }, [loadScopedAssets, assets]);

  const loadTimings = useCallback(async () => {
    try {
      setTimings(await apiGet<any>(`/api/projects/${project.id}/timings`));
    } catch {
      /* ignore timing fetch error */
    }
  }, [project.id]);

  useEffect(() => {
    void loadTimings();
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadTimings();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [loadTimings, project.stage]);

  const fmtDuration = (sec: number | undefined) => {
    const s = Math.max(0, Math.round(sec || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (h > 0) return `${h}h ${m}m`;
    if (m > 0) return `${m}m ${rem}s`;
    return `${rem}s`;
  };

  const toggleWaitTimer = async () => {
    try {
      const next = await apiSend<any>(`/api/projects/${project.id}/timings/toggle-wait`, "POST", {});
      setTimings(next);
      onNotice(
        "info",
        next.is_paused_for_wait
          ? "Paused active timer (counting as generation/wait time)."
          : "Resumed active hands-on timer."
      );
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const selectTab = (t: WorkspaceTab) => {
    setTab(t);
    onTabChange?.(TABS.find((x) => x.id === t)?.label ?? t);
  };

  const projResearch = research.filter((r) => r.project_id === project.id);
  const projScripts = scripts.filter((s) => s.project_id === project.id);
  const projScenes = scenes.filter((sc) => sc.project_id === project.id);
  const assetPool = scopedAssets ?? assets;
  const projAssets = assetPool.filter((a) => a.project_id === project.id || a.reusable);
  const projClips = clips.filter((c) => c.project_id === project.id);
  const projEditing = editing.filter((e) => e.project_id === project.id);
  const projReviews = reviews.filter((r) => r.project_id === project.id);
  const projPub = publishing.filter((pb) => pb.project_id === project.id);
  const projLogs = logs.filter((l) => l.project_id === project.id);
  const flowSession = sessions.find((s) => s.service_key === "google_flow");
  const activeTabMeta = TABS.find((t) => t.id === tab);

  const handleApproveGate = async () => {
    if (!project.allowed_next) return;
    try {
      if (project.requires_gate) {
        await apiSend(`/api/projects/${project.id}/approve`, "POST", {
          to_stage: project.allowed_next,
          notes: `Approved in Project Workspace at ${project.stage}.`,
        });
      }
      await apiSend(`/api/projects/${project.id}/advance`, "POST", { target_stage: project.allowed_next });
      onNotice("ok", `Project advanced: ${project.stage} → ${project.allowed_next}`);
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    }
  };

  const handleReject = async (target: string) => {
    if (!rejectReason.trim()) {
      onNotice("warn", "Enter revision feedback before rejecting.");
      return;
    }
    try {
      await apiSend(`/api/projects/${project.id}/reject`, "POST", {
        return_to_stage: target,
        reason: rejectReason.trim(),
      });
      setRejectReason("");
      onNotice("info", `Returned to ${target} with revision feedback.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="panel-hero">
        <div className="panel-header" style={{ marginBottom: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <button className="btn sm" onClick={onBack}><ArrowLeft size={13} /> Projects</button>
            <strong style={{ fontSize: 16, color: "var(--ivory)" }}>{project.title}</strong>
            <StatusBadge status={project.stage} />
            {project.requires_gate && (
              <StatusBadge status="WAITING_FOR_APPROVAL" label={`Gate: ${project.requires_gate}`} />
            )}
          </div>
          <div className="btn-row">
            {channels.length > 0 && (
              <select
                className="input"
                style={{ width: 170, height: 28, fontSize: 12 }}
                title="Assign this project to a YouTube channel"
                value={project.channel_id ?? channelId ?? ""}
                onChange={async (e) => {
                  const nextCid = Number(e.target.value);
                  if (!nextCid || nextCid === project.channel_id) return;
                  try {
                    await apiSend(`/api/projects/${project.id}/channel`, "PUT", { channel_id: nextCid });
                    const targetName = channels.find((c) => c.id === nextCid)?.name || `#${nextCid}`;
                    onNotice("ok", `Moved project to channel '${targetName}'.`);
                    await loadScopedAssets();
                    await onRefresh();
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  }
                }}
              >
                {channels.map((c) => (
                  <option key={c.id} value={c.id}>{c.name}</option>
                ))}
              </select>
            )}
            <span className="badge tabular">{project.format.toUpperCase()} • {project.target_duration_sec}s</span>
            <span className="badge tabular">Script v{project.current_script_version}</span>
            <button
              className={`btn sm ${tab === "script" ? "primary" : ""}`}
              onClick={() => selectTab("script")}
              title="Open Gate 1 (Pre-Generation Production Packet)"
            >
              Gate 1: Plan
            </button>
            <button
              className={`btn sm ${tab === "qa" ? "primary" : ""}`}
              onClick={() => selectTab("qa")}
              title="Open Gate 2 (Post-Edit Final Video, Thumbnail & Disclosure)"
            >
              Gate 2: Review
            </button>
            {!confirmDeleteProj ? (
              <button
                className="btn ghost sm"
                title="Delete this project (preserves disk files)"
                onClick={() => setConfirmDeleteProj(true)}
              >
                <Trash2 size={12} /> Delete
              </button>
            ) : (
              <span className="btn-row" style={{ gap: 4 }}>
                <button
                  className="btn danger sm"
                  disabled={deletingProj}
                  onClick={async () => {
                    setDeletingProj(true);
                    try {
                      await apiSend(`/api/projects/${project.id}`, "DELETE");
                      onNotice("info", `Deleted Project #${project.id} ('${project.title}'). Disk files preserved.`);
                      await onRefresh();
                      onBack();
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setDeletingProj(false);
                      setConfirmDeleteProj(false);
                    }
                  }}
                >
                  {deletingProj ? "Deleting..." : "Confirm Delete"}
                </button>
                <button className="btn ghost sm" onClick={() => setConfirmDeleteProj(false)}>Cancel</button>
              </span>
            )}
            {timings && (
              <>
                <button
                  className="btn ghost sm"
                  title="Show per-stage active vs wait timings"
                  onClick={() => setShowStageTimes((v) => !v)}
                >
                  <Clock size={12} />
                  <span className="tabular">
                    Active {fmtDuration(timings.total_active_sec)} • Wait {fmtDuration(timings.total_wait_sec)}
                  </span>
                </button>
                <button
                  className={`btn sm ${timings.is_paused_for_wait ? "primary" : ""}`}
                  onClick={() => void toggleWaitTimer()}
                  title="Separate idle/generation wait from hands-on active time"
                >
                  {timings.is_paused_for_wait ? <><Play size={12} /> Resume Active</> : <><Pause size={12} /> Pause (Wait Gen)</>}
                </button>
              </>
            )}
            {project.allowed_next && (
              <button className="btn primary sm" onClick={() => void handleApproveGate()}>
                <CheckCircle2 size={13} />
                {project.requires_gate ? `Approve → ${project.allowed_next}` : `Advance → ${project.allowed_next}`}
              </button>
            )}
          </div>
        </div>

        {showStageTimes && timings?.stages?.length > 0 && (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
            {timings.stages.map((st: any) => (
              <span key={st.stage} className={`badge tabular ${st.is_current ? "info" : ""}`}>
                {st.stage}: {fmtDuration(st.active_sec)} active / {fmtDuration(st.wait_sec)} wait
              </span>
            ))}
          </div>
        )}

        <div className="btn-row" style={{ marginBottom: 10, fontSize: 11.5, color: "var(--text-muted)" }}>
          <span>Active owner: <span className="mono" style={{ color: "var(--ice-blue)" }}>{activeTabMeta?.agent}</span></span>
          <span>•</span>
          <span>Next stage: <strong style={{ color: "var(--silver)" }}>{project.allowed_next ?? "Terminal"}</strong></span>
          <span>•</span>
          <span>Approvals signed: <strong className="tabular" style={{ color: "var(--silver)" }}>{project.active_approvals.length}</strong></span>
        </div>

        <div className="tab-bar" role="tablist" aria-label="Project workspace stages">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              className={`tab-btn ${tab === t.id ? "active" : ""}`}
              onClick={() => selectTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {tab === "research" && (
        <ResearchPanel channelId={channelId} projects={[project]} research={projResearch} onRefresh={onRefresh} onNotice={onNotice} />
      )}

      {tab === "script" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <Gate1PacketPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
          <ScriptsWorkbenchPanel projects={[project]} scripts={projScripts} onRefresh={onRefresh} onNotice={onNotice} />
        </div>
      )}

      {tab === "creative" && (
        <IdeasCreativePanel channelId={channelId} ideas={ideas} onRefresh={onRefresh} onNotice={onNotice} />
      )}

      {tab === "assets" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <ImageGenWorkbench project={project} onRefresh={onRefresh} onNotice={onNotice} />
          <VisualDirectorPanel project={project} scenes={projScenes} onRefresh={onRefresh} onNotice={onNotice} />
          <AssetsLibraryPanel channelId={channelId} projectId={project.id} assets={projAssets} onRefresh={onRefresh} onNotice={onNotice} />
        </div>
      )}

      {tab === "production" && (
        <FlowProductionPanel
          project={project}
          flowSession={flowSession}
          onRefresh={onRefresh}
          onNotice={onNotice}
        />
      )}

      {tab === "editing" && (
        <EditingWorkbenchPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
      )}

      {tab === "qa" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <Gate2ReviewPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
          <QaReviewPanel project={project} reviews={projReviews} onRefresh={onRefresh} onNotice={onNotice} />
        </div>
      )}

      {tab === "publishing" && (
        <PublishingPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
      )}

      {tab === "history" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header"><h3>Active Gate Approvals ({project.active_approvals.length})</h3></div>
            {project.active_approvals.length === 0 ? (
              <EmptyState message="No active approvals signed yet." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Gate</th><th>Transition</th><th>Notes</th></tr></thead>
                  <tbody>
                    {project.active_approvals.map((a, idx) => (
                      <tr key={idx}>
                        <td className="mono">{a.gate_name}</td>
                        <td>{a.from_stage} → {a.to_stage}</td>
                        <td className="muted">{a.notes || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <div className="panel">
            <div className="panel-header"><h3>Script Versions ({projScripts.length})</h3></div>
            {projScripts.length === 0 ? (
              <EmptyState message="No script versions created yet." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Version</th><th>Author</th><th>Status</th><th>Safety</th><th>Created</th></tr></thead>
                  <tbody>
                    {projScripts.map((s) => (
                      <tr key={s.id}>
                        <td className="tabular">v{s.version}</td>
                        <td className="mono">{s.author_agent}</td>
                        <td><StatusBadge status={s.status} /></td>
                        <td><StatusBadge status={s.safety_checked ? "APPROVED" : "PENDING"} label={s.safety_checked ? "Verified" : "Unverified"} /></td>
                        <td className="muted tabular">{s.created_at ? new Date(s.created_at).toLocaleString() : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <div className="panel">
            <div className="panel-header"><h3>Execution Logs ({projLogs.length})</h3></div>
            {projLogs.length === 0 ? (
              <EmptyState message="No execution logs recorded yet." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Level</th><th>Adapter</th><th>Message</th></tr></thead>
                  <tbody>
                    {projLogs.map((l) => (
                      <tr key={l.id}>
                        <td><StatusBadge status={l.level} /></td>
                        <td className="mono">{l.adapter}</td>
                        <td className="muted">{l.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
