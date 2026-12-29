import { useCallback, useEffect, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, FolderOpen, Plus } from "lucide-react";
import { apiGet, apiSend } from "../api";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
type CalView = "week" | "month" | "year";

function shiftAnchor(anchor: string, view: CalView, dir: number): string {
  const d = new Date(`${anchor}T12:00:00Z`);
  if (view === "week") d.setUTCDate(d.getUTCDate() + dir * 7);
  else if (view === "month") d.setUTCMonth(d.getUTCMonth() + dir);
  else d.setUTCFullYear(d.getUTCFullYear() + dir);
  return d.toISOString().slice(0, 10);
}

export function ContentCalendarPanel({
  channels,
  activeChannelId,
  onOpenProject,
  onRefresh,
  onNotice,
}: {
  channels: any[];
  activeChannelId: number | null;
  onOpenProject: (projectId: number) => void;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [view, setView] = useState<CalView>("week");
  const [anchor, setAnchor] = useState<string>(() => new Date().toISOString().slice(0, 10));
  const [channelFilter, setChannelFilter] = useState<string>("ALL");
  const [data, setData] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  // Batch weekly planner state
  const [planChannelId, setPlanChannelId] = useState<string>(activeChannelId ? String(activeChannelId) : "");
  const [planCount, setPlanCount] = useState(3);
  const [planStart, setPlanStart] = useState<string>(() => new Date().toISOString().slice(0, 10));
  const [planFormat, setPlanFormat] = useState<"short" | "long" | "mixed">("short");
  const [planTopics, setPlanTopics] = useState("");

  const loadCalendar = useCallback(async () => {
    try {
      const qs = new URLSearchParams({ view, anchor });
      if (channelFilter !== "ALL") qs.set("channel_id", channelFilter);
      const res = await apiGet<any>(`/api/calendar?${qs.toString()}`);
      setData(res);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [anchor, channelFilter, onNotice, view]);

  useEffect(() => {
    void loadCalendar();
  }, [loadCalendar]);

  const handlePlanWeek = async () => {
    setBusy(true);
    try {
      const topics = planTopics
        .split("\n")
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await apiSend<any>("/api/calendar/plan-week", "POST", {
        channel_id: planChannelId ? Number(planChannelId) : activeChannelId,
        count: planCount,
        start_date: planStart,
        topics,
        video_format: planFormat,
        target_duration_sec: planFormat === "short" ? 45 : 480,
      });
      setPlanTopics("");
      onNotice(
        "ok",
        `Planned ${res.created_count} slot(s) for ${res.channel_name} (${res.queued_tasks} sequential research/script task(s) queued${res.skipped_duplicates ? `, ${res.skipped_duplicates} duplicate(s) skipped` : ""}).`
      );
      await loadCalendar();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleReschedule = async (projectId: number, newDate: string) => {
    try {
      await apiSend(`/api/projects/${projectId}/schedule`, "PUT", { due_at: newDate || null });
      onNotice("ok", `Rescheduled Project #${projectId} → ${newDate || "unscheduled"}.`);
      await loadCalendar();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {/* Batch Weekly Planner */}
      <div className="panel-hero">
        <div className="panel-header">
          <div>
            <h3>Plan This Week (Batch Quota Runner)</h3>
            <div className="muted" style={{ fontSize: 11.5 }}>
              Creates 1–7 scheduled project slots + sequential RAM-guarded research/script queued tasks. Never skips human approval gates.
            </div>
          </div>
          {data?.queued_batch_tasks > 0 && (
            <span className="badge info tabular">{data.queued_batch_tasks} batch task(s) queued</span>
          )}
        </div>
        <div className="form-grid">
          <select className="input" value={planChannelId || (activeChannelId ? String(activeChannelId) : "")} onChange={(e) => setPlanChannelId(e.target.value)}>
            {channels.map((c) => <option key={c.id} value={String(c.id)}>{c.name}</option>)}
          </select>
          <input className="input" type="number" min={1} max={7} value={planCount} onChange={(e) => setPlanCount(Math.min(7, Math.max(1, Number(e.target.value) || 3)))} title="Videos for this week (1–7)" />
          <input className="input" type="date" value={planStart} onChange={(e) => setPlanStart(e.target.value)} />
          <select className="input" value={planFormat} onChange={(e) => setPlanFormat(e.target.value as "short" | "long" | "mixed")}>
            <option value="short">YouTube Short (9:16)</option>
            <option value="long">Long-Form (16:9)</option>
            <option value="mixed">Mixed (Shorts + 16:9 Long-Form)</option>
          </select>
        </div>
        <textarea
          className="input"
          rows={2}
          placeholder="Optional: one video topic per line (leave blank to create auto-named weekly slots)..."
          value={planTopics}
          onChange={(e) => setPlanTopics(e.target.value)}
          style={{ marginBottom: 8 }}
        />
        <button className="btn primary sm" disabled={busy || channels.length === 0} onClick={() => void handlePlanWeek()}>
          <Plus size={13} /> Plan This Week ({planCount} Video{planCount === 1 ? "" : "s"})
        </button>
      </div>

      {/* Calendar Grid */}
      <div className="panel">
        <div className="panel-header">
          <div className="btn-row">
            <CalendarDays size={15} color="var(--ice-blue)" />
            <h3>Content Calendar</h3>
            {data && (
              <span className="muted tabular" style={{ fontSize: 12 }}>
                {data.range_start} → {data.range_end} ({data.total_items} item{data.total_items === 1 ? "" : "s"})
              </span>
            )}
          </div>
          <div className="btn-row">
            <select className="input" style={{ width: 170 }} value={channelFilter} onChange={(e) => setChannelFilter(e.target.value)}>
              <option value="ALL">All channels</option>
              {channels.map((c) => <option key={c.id} value={String(c.id)}>{c.name}</option>)}
            </select>
            <button className={`btn sm ${view === "week" ? "primary" : ""}`} onClick={() => setView("week")}>Week</button>
            <button className={`btn sm ${view === "month" ? "primary" : ""}`} onClick={() => setView("month")}>Month</button>
            <button className={`btn sm ${view === "year" ? "primary" : ""}`} onClick={() => setView("year")}>Year</button>
            <button className="btn sm" onClick={() => setAnchor((a) => shiftAnchor(a, view, -1))} title="Previous">
              <ChevronLeft size={13} />
            </button>
            <button className="btn sm" onClick={() => setAnchor(new Date().toISOString().slice(0, 10))}>Today</button>
            <button className="btn sm" onClick={() => setAnchor((a) => shiftAnchor(a, view, 1))} title="Next">
              <ChevronRight size={13} />
            </button>
          </div>
        </div>

        {!data ? (
          <EmptyState message="Loading calendar..." />
        ) : view === "week" ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8 }}>
            {(data.buckets || []).map((b: any) => (
              <div key={b.key} className="session-card" style={{ padding: 10, gap: 6, minHeight: 140 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong style={{ fontSize: 12, color: "var(--ivory)" }}>{b.label}</strong>
                  <span className="badge tabular">{b.count}</span>
                </div>
                {b.items.length === 0 ? (
                  <div className="muted" style={{ fontSize: 11 }}>No videos</div>
                ) : (
                  b.items.map((it: any) => (
                    <div key={it.id} style={{ padding: 7, borderRadius: "var(--r-sm)", background: "var(--obsidian)", border: "1px solid var(--border-subtle)", display: "flex", flexDirection: "column", gap: 4 }}>
                      <strong style={{ fontSize: 11.5, color: "var(--ivory)" }}>{it.title}</strong>
                      <div className="muted" style={{ fontSize: 10.5 }}>
                        {it.channel_name} • {it.format === "long" ? "16:9 Long" : "9:16 Short"}
                      </div>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4, flexWrap: "wrap" }}>
                        <StatusBadge status={it.stage} />
                        <button className="btn sm" style={{ padding: "2px 6px", fontSize: 10.5 }} onClick={() => onOpenProject(it.id)}>
                          <FolderOpen size={10} /> Open
                        </button>
                      </div>
                      <input
                        className="input"
                        type="date"
                        style={{ height: 24, fontSize: 10.5, padding: "0 4px" }}
                        value={it.scheduled_date}
                        onChange={(e) => void handleReschedule(it.id, e.target.value)}
                      />
                    </div>
                  ))
                )}
              </div>
            ))}
          </div>
        ) : view === "month" ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 6 }}>
            {(data.buckets || []).map((b: any) => (
              <div
                key={b.key}
                className="session-card"
                style={{ padding: 7, gap: 4, minHeight: 82, borderColor: b.count > 0 ? "var(--steel)" : "var(--border-subtle)" }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11 }}>
                  <span className="tabular" style={{ color: b.count > 0 ? "var(--ivory)" : "var(--text-muted)", fontWeight: b.count > 0 ? 600 : 400 }}>
                    {b.label} <span className="muted">{b.weekday}</span>
                  </span>
                  {b.count > 0 && <span className="badge info tabular" style={{ padding: "0 5px", fontSize: 10 }}>{b.count}</span>}
                </div>
                {b.items.map((it: any) => (
                  <button
                    key={it.id}
                    className="btn sm"
                    style={{ width: "100%", justifyContent: "flex-start", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: 10.5, padding: "2px 5px" }}
                    onClick={() => onOpenProject(it.id)}
                    title={`${it.title} (${it.stage})`}
                  >
                    {it.title}
                  </button>
                ))}
              </div>
            ))}
          </div>
        ) : (
          <div className="grid-4">
            {(data.buckets || []).map((b: any) => (
              <div
                key={b.key}
                className="session-card"
                style={{ padding: 12, gap: 6, cursor: "pointer", borderColor: b.count > 0 ? "var(--ice-blue)" : undefined }}
                onClick={() => {
                  setAnchor(`${b.key}-01`);
                  setView("month");
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong style={{ color: "var(--ivory)", fontSize: 13 }}>{b.label}</strong>
                  <span className={`badge tabular ${b.count > 0 ? "info" : ""}`}>{b.count}</span>
                </div>
                <div className="muted" style={{ fontSize: 11 }}>
                  {b.published_count} published • {b.awaiting_review_count} in review
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
