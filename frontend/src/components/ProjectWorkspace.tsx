import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, Clock, MoreHorizontal, Pause, Play, Trash2 } from "lucide-react";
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

type StageId = "plan" | "clips" | "review" | "publish" | "history";
type PlanSub = "packet" | "research" | "ideas" | "scripts" | "assets";
type ReviewSub = "gate2" | "edit";

const PRIMARY_STAGES: { id: Exclude<StageId, "history">; num: string; label: string }[] = [
  { id: "plan", num: "1", label: "Plan" },
  { id: "clips", num: "2", label: "Clips" },
  { id: "review", num: "3", label: "Edit & Review" },
  { id: "publish", num: "4", label: "Publish" },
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
  const [stage, setStage] = useState<StageId>("plan");
  const [planSub, setPlanSub] = useState<PlanSub>("packet");
  const [reviewSub, setReviewSub] = useState<ReviewSub>("gate2");
  const [showOverflow, setShowOverflow] = useState(false);
  const [timings, setTimings] = useState<any>(null);
  const [showStageTimes, setShowStageTimes] = useState(false);
  const [scopedAssets, setScopedAssets] = useState<any[] | null>(null);
  const [confirmDeleteProj, setConfirmDeleteProj] = useState(false);
  const [deletingProj, setDeletingProj] = useState(false);

  const loadScopedAssets = useCallback(async () => {
    try {
      setScopedAssets(await apiGet<any[]>(`/api/assets?channel_id=${project.channel_id}`));
    } catch {
      /* fallback */
    }
  }, [project.channel_id]);

  useEffect(() => {
    void loadScopedAssets();
  }, [loadScopedAssets, assets]);

  const loadTimings = useCallback(async () => {
    try {
      setTimings(await apiGet<any>(`/api/projects/${project.id}/timings`));
    } catch {
      /* ignore */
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

  const selectStage = (s: StageId) => {
    setStage(s);
    setShowOverflow(false);
    const label = PRIMARY_STAGES.find((x) => x.id === s)?.label ?? "Version history";
    onTabChange?.(label);
  };

  const projResearch = research.filter((r) => r.project_id === project.id);
  const projScripts = scripts.filter((s) => s.project_id === project.id);
  const projScenes = scenes.filter((sc) => sc.project_id === project.id);
  const assetPool = scopedAssets ?? assets;
  const projAssets = assetPool.filter((a) => a.project_id === project.id || a.reusable);
  const projReviews = reviews.filter((r) => r.project_id === project.id);
  const projLogs = logs.filter((l) => l.project_id === project.id);
  const flowSession = sessions.find((s) => s.service_key === "google_flow");
  // Keep unused props typed safely without noise
  void clips;
  void editing;
  void publishing;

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

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {/* Flat, Calm, Pro Post-Production Header (Frame.io / DaVinci Resolve style) */}
      <div className="workspace-sticky-header">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap", paddingBottom: 8 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0, flexWrap: "wrap" }}>
            <button className="btn ghost sm" onClick={onBack} title="Back to Projects">
              <ArrowLeft size={14} />
            </button>
            <strong style={{ fontSize: 15.5, color: "var(--ivory)", letterSpacing: "-0.01em" }}>
              {project.title}
            </strong>
            <StatusBadge status={project.stage} />
            <span className="muted tabular" style={{ fontSize: 12 }}>
              {project.format.toUpperCase()} · {project.target_duration_sec}s
            </span>
          </div>

          <div className="btn-row" style={{ gap: 8 }}>
            {channels.length > 1 && (
              <select
                className="input"
                style={{ width: 155, height: 28, fontSize: 12 }}
                title="Channel"
                value={project.channel_id ?? channelId ?? ""}
                onChange={async (e) => {
                  const nextCid = Number(e.target.value);
                  if (!nextCid || nextCid === project.channel_id) return;
                  try {
                    await apiSend(`/api/projects/${project.id}/channel`, "PUT", { channel_id: nextCid });
                    const targetName = channels.find((c) => c.id === nextCid)?.name || `#${nextCid}`;
                    onNotice("ok", `Moved project to '${targetName}'.`);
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

            {timings && (
              <button
                className="btn ghost sm tabular"
                title="Toggle generation/wait timer"
                onClick={() => void toggleWaitTimer()}
              >
                {timings.is_paused_for_wait ? <Play size={12} /> : <Pause size={12} />}
                {fmtDuration(timings.total_active_sec)}
              </button>
            )}

            {project.allowed_next && (
              <button className="btn primary sm" onClick={() => void handleApproveGate()}>
                <CheckCircle2 size={12} />
                {project.requires_gate ? `Approve → ${project.allowed_next}` : `Next → ${project.allowed_next}`}
              </button>
            )}

            <div className="studio-menu-wrap">
              <button
                className="btn ghost sm"
                title="More actions"
                onClick={() => setShowOverflow((v) => !v)}
              >
                <MoreHorizontal size={15} />
              </button>
              {showOverflow && (
                <div className="studio-menu-pop">
                  <button
                    className="studio-menu-item"
                    onClick={() => {
                      setShowStageTimes((v) => !v);
                      setShowOverflow(false);
                    }}
                  >
                    <Clock size={13} /> {showStageTimes ? "Hide Stage Timings" : "Show Stage Timings"}
                  </button>
                  <button
                    className="studio-menu-item"
                    onClick={() => selectStage("history")}
                  >
                    Version History &amp; Logs
                  </button>
                  {!confirmDeleteProj ? (
                    <button
                      className="studio-menu-item danger"
                      onClick={() => setConfirmDeleteProj(true)}
                    >
                      <Trash2 size={13} /> Delete Project…
                    </button>
                  ) : (
                    <>
                      <button
                        className="studio-menu-item danger"
                        disabled={deletingProj}
                        onClick={async () => {
                          setDeletingProj(true);
                          try {
                            await apiSend(`/api/projects/${project.id}`, "DELETE");
                            onNotice("info", `Deleted Project #${project.id}. Disk files preserved.`);
                            await onRefresh();
                            onBack();
                          } catch (err) {
                            onNotice("error", err instanceof Error ? err.message : String(err));
                          } finally {
                            setDeletingProj(false);
                            setConfirmDeleteProj(false);
                            setShowOverflow(false);
                          }
                        }}
                      >
                        {deletingProj ? "Deleting..." : "Confirm Permanent Delete"}
                      </button>
                      <button
                        className="studio-menu-item"
                        onClick={() => setConfirmDeleteProj(false)}
                      >
                        Cancel Delete
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        {showStageTimes && timings?.stages?.length > 0 && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", paddingBottom: 8 }}>
            {timings.stages.map((st: any) => (
              <span key={st.stage} className="muted tabular" style={{ fontSize: 11 }}>
                {st.stage}: <strong style={{ color: "var(--ivory)" }}>{fmtDuration(st.active_sec)}</strong> / {fmtDuration(st.wait_sec)}w
              </span>
            ))}
          </div>
        )}

        {/* Calm 4-Stage Linear Switcher (replaces noisy 9-tab wrap bar) */}
        <nav className="studio-stage-nav" aria-label="Production stages">
          {PRIMARY_STAGES.map((st) => (
            <button
              key={st.id}
              type="button"
              className={`studio-stage-btn ${stage === st.id ? "active" : ""}`}
              onClick={() => selectStage(st.id)}
            >
              <span className="studio-stage-num">{st.num}</span>
              {st.label}
            </button>
          ))}
        </nav>
      </div>

      {/* STAGE 1: PLAN (Storyboard & Gate 1 default + quiet sub-nav for secondary tools) */}
      {stage === "plan" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="studio-subnav">
            {([
              ["packet", "Storyboard & Gate 1"],
              ["research", `Research (${projResearch.length})`],
              ["ideas", "Ideas"],
              ["scripts", `Scripts (${projScripts.length})`],
              ["assets", `Visual Assets (${projAssets.length})`],
            ] as [PlanSub, string][]).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={`studio-subnav-btn ${planSub === id ? "active" : ""}`}
                onClick={() => setPlanSub(id)}
              >
                {label}
              </button>
            ))}
          </div>

          {planSub === "packet" && (
            <Gate1PacketPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
          )}
          {planSub === "research" && (
            <ResearchPanel channelId={channelId} projects={[project]} research={projResearch} onRefresh={onRefresh} onNotice={onNotice} />
          )}
          {planSub === "ideas" && (
            <IdeasCreativePanel channelId={channelId} ideas={ideas} onRefresh={onRefresh} onNotice={onNotice} />
          )}
          {planSub === "scripts" && (
            <ScriptsWorkbenchPanel projects={[project]} scripts={projScripts} onRefresh={onRefresh} onNotice={onNotice} />
          )}
          {planSub === "assets" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <ImageGenWorkbench project={project} onRefresh={onRefresh} onNotice={onNotice} />
              <VisualDirectorPanel project={project} scenes={projScenes} onRefresh={onRefresh} onNotice={onNotice} />
              <AssetsLibraryPanel channelId={channelId} projectId={project.id} assets={projAssets} onRefresh={onRefresh} onNotice={onNotice} />
            </div>
          )}
        </div>
      )}

      {/* STAGE 2: CLIPS (Google Flow Queue + Project URL + Extra Refs + Inbox) */}
      {stage === "clips" && (
        <FlowProductionPanel
          project={project}
          flowSession={flowSession}
          onRefresh={onRefresh}
          onNotice={onNotice}
        />
      )}

      {/* STAGE 3: EDIT & REVIEW (Gate 2 + Timeline/Edit) */}
      {stage === "review" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="studio-subnav">
            <button
              type="button"
              className={`studio-subnav-btn ${reviewSub === "gate2" ? "active" : ""}`}
              onClick={() => setReviewSub("gate2")}
            >
              Gate 2 Final Review &amp; QA
            </button>
            <button
              type="button"
              className={`studio-subnav-btn ${reviewSub === "edit" ? "active" : ""}`}
              onClick={() => setReviewSub("edit")}
            >
              Timeline, Audio &amp; Music Edit
            </button>
          </div>
          {reviewSub === "gate2" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <Gate2ReviewPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
              <QaReviewPanel project={project} reviews={projReviews} onRefresh={onRefresh} onNotice={onNotice} />
            </div>
          )}
          {reviewSub === "edit" && (
            <EditingWorkbenchPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
          )}
        </div>
      )}

      {/* STAGE 4: PUBLISH */}
      {stage === "publish" && (
        <PublishingPanel project={project} onRefresh={onRefresh} onNotice={onNotice} />
      )}

      {/* OVERFLOW: VERSION HISTORY & LOGS */}
      {stage === "history" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="studio-subnav">
            <button type="button" className="studio-subnav-btn" onClick={() => selectStage("plan")}>
              ← Back to Plan
            </button>
            <span className="muted" style={{ fontSize: 12, paddingLeft: 6 }}>Version History &amp; Audit Logs</span>
          </div>
          <div className="panel">
            <div className="panel-header"><h3>Approvals Signed ({project.active_approvals.length})</h3></div>
            {project.active_approvals.length === 0 ? (
              <EmptyState message="No approvals signed yet." />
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
