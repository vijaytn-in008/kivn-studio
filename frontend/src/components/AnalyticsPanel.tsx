import { useCallback, useEffect, useState } from "react";
import { Copy, ExternalLink, Plus, Upload } from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { StatCard } from "./ui/Cards";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function AnalyticsPanel({
  channelId,
  projects,
  onRefresh,
  onNotice,
}: {
  channelId: number | null;
  projects: ProjectItem[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [summary, setSummary] = useState<any>(null);
  const [projId, setProjId] = useState<string>(projects[0]?.id ? String(projects[0].id) : "");
  const [views, setViews] = useState("");
  const [impressions, setImpressions] = useState("");
  const [ctr, setCtr] = useState("");
  const [avd, setAvd] = useState("");
  const [apv, setApv] = useState("");
  const [swiped, setSwiped] = useState("");
  const [subs, setSubs] = useState("");
  const [prompt, setPrompt] = useState("");
  const [findingKind, setFindingKind] = useState<"observation" | "hypothesis" | "rule">("observation");
  const [findingTitle, setFindingTitle] = useState("");
  const [findingContent, setFindingContent] = useState("");

  const loadSummary = useCallback(async () => {
    try {
      const qs = channelId ? `?channel_id=${channelId}` : "";
      setSummary(await apiGet<any>(`/api/analytics/summary${qs}`));
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [channelId, onNotice]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  const activeProjId = Number(projId || projects[0]?.id || 0);
  const numOrNull = (s: string) => (s.trim() === "" ? null : Number(s));

  const saveManual = async () => {
    if (!activeProjId) return;
    try {
      await apiSend("/api/analytics/manual", "POST", {
        project_id: activeProjId,
        views: numOrNull(views),
        impressions: numOrNull(impressions),
        ctr_percent: numOrNull(ctr),
        avg_view_duration_sec: numOrNull(avd),
        avg_percentage_viewed: numOrNull(apv),
        viewed_vs_swiped_away_percent: numOrNull(swiped),
        subscribers_gained: numOrNull(subs),
      });
      setViews(""); setImpressions(""); setCtr(""); setAvd(""); setApv(""); setSwiped(""); setSubs("");
      onNotice("ok", "Recorded real analytics snapshot (blank fields kept as null).");
      await loadSummary();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const uploadCsv = async (file: File) => {
    if (!activeProjId) return;
    try {
      const fd = new FormData();
      fd.append("project_id", String(activeProjId));
      fd.append("file", file);
      const res = await fetch("/api/analytics/import-csv", { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      onNotice("ok", `Imported ${data.imported_rows} row(s) from YouTube Studio CSV.`);
      await loadSummary();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="grid-4">
        <StatCard label="Total Views" value={summary?.totals?.views ?? "—"} meta="Real recorded only" />
        <StatCard label="Impressions" value={summary?.totals?.impressions ?? "—"} meta="Null if unavailable" />
        <StatCard label="Avg Stayed to Watch" value={summary?.averages?.viewed_vs_swiped_away_percent != null ? `${summary.averages.viewed_vs_swiped_away_percent}%` : "—"} meta="Shorts metric" />
        <StatCard label="Subscribers Gained" value={summary?.totals?.subscribers_gained ?? "—"} tone="ok" meta={`${summary?.record_count ?? 0} snapshot(s)`} />
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3>Import YouTube Studio CSV or Record Real Metrics</h3>
          <div className="btn-row">
            <select className="input" style={{ width: 240 }} value={activeProjId || ""} onChange={(e) => setProjId(e.target.value)}>
              {projects.map((p) => <option key={p.id} value={p.id}>#{p.id} {p.title}</option>)}
            </select>
            <label className="btn sm" style={{ cursor: "pointer" }}>
              <Upload size={12} /> Import CSV
              <input type="file" hidden accept=".csv" onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadCsv(f); }} />
            </label>
            {channelId && (
              <button
                className="btn sm"
                onClick={async () => {
                  try {
                    await apiSend(`/api/channels/${channelId}/open-studio`, "POST");
                    onNotice("info", "Opened YouTube Studio via linked YT account.");
                  } catch (err) {
                    onNotice("warn", err instanceof Error ? err.message : String(err));
                  }
                }}
              >
                <ExternalLink size={12} /> Open Studio
              </button>
            )}
          </div>
        </div>
        <div className="form-grid">
          <input className="input" type="number" placeholder="Views" value={views} onChange={(e) => setViews(e.target.value)} />
          <input className="input" type="number" placeholder="Impressions" value={impressions} onChange={(e) => setImpressions(e.target.value)} />
          <input className="input" type="number" step="0.1" placeholder="CTR %" value={ctr} onChange={(e) => setCtr(e.target.value)} />
          <input className="input" type="number" step="0.1" placeholder="Avg View Duration (s)" value={avd} onChange={(e) => setAvd(e.target.value)} />
          <input className="input" type="number" step="0.1" placeholder="Avg % Viewed" value={apv} onChange={(e) => setApv(e.target.value)} />
          <input className="input" type="number" step="0.1" placeholder="Stayed vs Swiped %" value={swiped} onChange={(e) => setSwiped(e.target.value)} />
          <input className="input" type="number" placeholder="Subscribers gained" value={subs} onChange={(e) => setSubs(e.target.value)} />
        </div>
        <button className="btn primary sm" onClick={() => void saveManual()}><Plus size={12} /> Record Snapshot</button>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3>Learning Loop (Observations vs Hypotheses)</h3>
          <div className="btn-row">
            <button
              className="btn sm"
              onClick={async () => {
                const qs = channelId ? `?channel_id=${channelId}` : "";
                const res = await apiGet<{ prompt: string }>(`/api/analytics/learning-prompt${qs}`);
                setPrompt(res.prompt);
                onNotice("ok", "Generated evidence-based learning prompt.");
              }}
            >
              Build Learning Prompt
            </button>
            {prompt && (
              <button
                className="btn sm"
                onClick={async () => {
                  try { await navigator.clipboard.writeText(prompt); onNotice("ok", "Copied learning prompt."); }
                  catch { onNotice("warn", "Copy manually below."); }
                }}
              >
                <Copy size={12} /> Copy
              </button>
            )}
          </div>
        </div>
        {prompt && <textarea className="input mono" rows={5} value={prompt} readOnly style={{ marginBottom: 10 }} />}
        <div className="form-grid">
          <select className="input" value={findingKind} onChange={(e) => setFindingKind(e.target.value as any)}>
            <option value="observation">Observation (factual pattern)</option>
            <option value="hypothesis">Hypothesis (needs testing)</option>
            <option value="rule">Approved Channel Rule</option>
          </select>
          <input className="input" placeholder="Finding title..." value={findingTitle} onChange={(e) => setFindingTitle(e.target.value)} />
        </div>
        <textarea className="input" rows={2} placeholder="Evidence & takeaway (added to editable Channel Knowledge Base)..." value={findingContent} onChange={(e) => setFindingContent(e.target.value)} style={{ marginBottom: 8 }} />
        <button
          className="btn primary sm"
          onClick={async () => {
            if (!findingTitle.trim()) return;
            await apiSend("/api/analytics/knowledge-finding", "POST", {
              channel_id: channelId,
              kind: findingKind,
              title: findingTitle.trim(),
              content: findingContent.trim(),
            });
            setFindingTitle(""); setFindingContent("");
            onNotice("ok", "Added approved finding to Channel Knowledge Base.");
            await onRefresh();
          }}
        >
          <Plus size={12} /> Save to Knowledge Base
        </button>
      </div>

      <div className="panel">
        <div className="panel-header"><h3>Recorded Snapshots ({summary?.record_count ?? 0})</h3></div>
        {!summary?.has_data ? (
          <EmptyState message="No analytics data recorded yet. Zero metrics are fabricated." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Project</th><th>Source</th><th>Views</th><th>Impr.</th><th>CTR</th><th>Stayed %</th><th>Subs</th></tr></thead>
              <tbody>
                {summary.records.map((r: any) => (
                  <tr key={r.id}>
                    <td className="tabular">#{r.project_id}</td>
                    <td><StatusBadge status="QUEUED" label={r.source} /></td>
                    <td className="tabular">{r.metrics?.views ?? "—"}</td>
                    <td className="tabular">{r.metrics?.impressions ?? "—"}</td>
                    <td className="tabular">{r.metrics?.ctr_percent != null ? `${r.metrics.ctr_percent}%` : "—"}</td>
                    <td className="tabular">{r.metrics?.viewed_vs_swiped_away_percent != null ? `${r.metrics.viewed_vs_swiped_away_percent}%` : "—"}</td>
                    <td className="tabular">{r.metrics?.subscribers_gained ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
