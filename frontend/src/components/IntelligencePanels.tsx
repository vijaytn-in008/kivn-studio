import { useState } from "react";
import { CheckCircle2, Copy, Edit3, GitCompare, Play, Plus, Search, Sparkles, XCircle } from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { ChannelResearchRunner } from "./ChannelResearchRunner";
import { ResearchEngineSection } from "./ResearchEngineSection";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

function splitLines(raw: string): string[] {
  return raw
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
}

async function copyText(text: string, onNotice: NotifyFn) {
  try {
    await navigator.clipboard.writeText(text);
    onNotice("ok", "Copied prompt to clipboard.");
  } catch {
    onNotice("warn", "Clipboard unavailable — select and copy from the text box.");
  }
}

export function ResearchPanel({
  channelId,
  projects,
  research,
  onRefresh,
  onNotice,
}: {
  channelId: number | null;
  projects: ProjectItem[];
  research: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [topic, setTopic] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [summary, setSummary] = useState("");
  const [problems, setProblems] = useState("");
  const [questions, setQuestions] = useState("");
  const [gaps, setGaps] = useState("");
  const [topics, setTopics] = useState("");
  const [formats, setFormats] = useState("");
  const [hooks, setHooks] = useState("");
  const [opps, setOpps] = useState("");
  const [projectId, setProjectId] = useState<string>("");
  const [busy, setBusy] = useState(false);

  const handleFetchUrl = async () => {
    if (!sourceUrl.trim()) {
      onNotice("warn", "Enter a permitted http(s) URL first.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiSend<any>("/api/intelligence/research/fetch-url", "POST", { url: sourceUrl.trim() });
      if (res.status === "SUCCEEDED") {
        setSummary((prev) => prev || String(res.data?.excerpt || "").slice(0, 800));
        if (!topic && res.data?.title) setTopic(String(res.data.title).slice(0, 200));
        onNotice("ok", `Captured excerpt from ${res.external_url}. Review facts before saving.`);
      } else {
        onNotice("warn", res.message);
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleSave = async () => {
    if (!topic.trim()) {
      onNotice("warn", "Research topic is required.");
      return;
    }
    setBusy(true);
    try {
      await apiSend("/api/intelligence/research", "POST", {
        channel_id: channelId,
        project_id: projectId ? Number(projectId) : null,
        topic: topic.trim(),
        source_url: sourceUrl.trim(),
        summary: summary.trim(),
        beginner_problems: splitLines(problems),
        common_questions: splitLines(questions),
        content_gaps: splitLines(gaps),
        search_topics: splitLines(topics),
        competing_formats: splitLines(formats),
        potential_hooks: splitLines(hooks),
        original_opportunities: splitLines(opps),
      });
      setTopic(""); setSourceUrl(""); setSummary(""); setProblems("");
      setQuestions(""); setGaps(""); setTopics(""); setFormats(""); setHooks(""); setOpps("");
      onNotice("ok", "Saved structured research brief with source & timestamp.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <ResearchEngineSection
        channelId={channelId}
        onAfterPromote={async () => { await onRefresh(); }}
        onNotice={onNotice}
      />

      <details className="session-card" style={{ padding: "10px 14px" }}>
        <summary style={{ cursor: "pointer", fontSize: 12.5, fontWeight: 600, color: "var(--silver)" }}>
          Legacy / Manual Research Tools (Quick Runner &amp; Manual Research Briefs)
        </summary>
        <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 12 }}>
          <ChannelResearchRunner
            channelId={channelId}
            projectId={projectId ? Number(projectId) : null}
            title="Quick Research: Viral + Competitors, Viral Only, Channel Brain & Custom Prompt"
            subtitle="Pick a research mode and run straight in Gemini, ChatGPT, or Claude with Channel Brain standards & approved assets attached."
            onAfterSave={onRefresh}
            onNotice={onNotice}
          />

      <div className="card">
        <div className="card-header">
          <h3>Detailed Evidence-Backed Brief (Optional)</h3>
          <span className="pill info">No invented statistics or fake trends</span>
        </div>
        <div className="form-grid">
          <input className="input" placeholder="Research topic" value={topic} onChange={(e) => setTopic(e.target.value)} />
          <div style={{ display: "flex", gap: 6 }}>
            <input className="input" placeholder="Permitted source URL (https://...)" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} />
            <button className="btn" disabled={busy} onClick={() => void handleFetchUrl()} title="Fetch visible excerpt via Chromium">
              <Search size={13} /> Fetch
            </button>
          </div>
          <select className="input" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
            <option value="">Create new project for this brief</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>Attach to #{p.id}: {p.title}</option>
            ))}
          </select>
        </div>
        <textarea className="input" rows={2} placeholder="Source summary / observations (cite dates & sources)" value={summary} onChange={(e) => setSummary(e.target.value)} style={{ marginBottom: 8 }} />
        <div className="form-grid">
          <textarea className="input" rows={2} placeholder="Beginner problems (1 per line)" value={problems} onChange={(e) => setProblems(e.target.value)} />
          <textarea className="input" rows={2} placeholder="Common questions (1 per line)" value={questions} onChange={(e) => setQuestions(e.target.value)} />
          <textarea className="input" rows={2} placeholder="Content gaps (1 per line)" value={gaps} onChange={(e) => setGaps(e.target.value)} />
          <textarea className="input" rows={2} placeholder="Search topics (1 per line)" value={topics} onChange={(e) => setTopics(e.target.value)} />
          <textarea className="input" rows={2} placeholder="Competing video formats (1 per line)" value={formats} onChange={(e) => setFormats(e.target.value)} />
          <textarea className="input" rows={2} placeholder="Potential hooks (1 per line)" value={hooks} onChange={(e) => setHooks(e.target.value)} />
        </div>
        <textarea className="input" rows={2} placeholder="Original content opportunities (1 per line)" value={opps} onChange={(e) => setOpps(e.target.value)} style={{ marginBottom: 10 }} />
        <button className="btn primary" disabled={busy} onClick={() => void handleSave()}>
          <Plus size={14} /> Save Research Brief
        </button>
      </div>
        </div>
      </details>

      <div className="card">
        <div className="card-header"><h3>Saved Research Records ({research.length})</h3></div>
        {research.length === 0 ? <div className="empty">No research records yet.</div> : (
          research.map((r) => (
            <div key={r.id} className="session-card" style={{ marginBottom: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                <strong>{r.topic}</strong>
                <span className="pill info">Project #{r.project_id} • {r.source_type}</span>
              </div>
              {r.source_url && <div className="mono muted">{r.source_url}</div>}
              {r.summary && <div className="muted">{r.summary}</div>}
              <div className="mono muted" style={{ fontSize: 11 }}>{JSON.stringify(r.findings, null, 2)}</div>
            </div>
          ))
        )}
      </div>
    </>
  );
}

export function IdeasCreativePanel({
  channelId,
  ideas,
  onRefresh,
  onNotice,
  onOpenProject,
}: {
  channelId: number | null;
  ideas: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
  onOpenProject?: (projectId: number) => void;
}) {
  const [promotingId, setPromotingId] = useState<number | null>(null);
  const [fmt, setFmt] = useState("short");
  const [duration, setDuration] = useState(45);
  const [prompt, setPrompt] = useState("");
  const [rawJson, setRawJson] = useState("");
  const [title, setTitle] = useState("");
  const [problem, setProblem] = useState("");
  const [hook, setHook] = useState("");
  const [busy, setBusy] = useState(false);

  const buildPrompt = async () => {
    setBusy(true);
    try {
      const res = await apiSend<{ prompt: string }>("/api/intelligence/creative-director/prompt", "POST", {
        channel_id: channelId,
        video_format: fmt,
        target_duration_sec: duration,
        concept_count: 4,
      });
      setPrompt(res.prompt);
      onNotice("ok", "Generated Creative Director prompt from saved research.");
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const runInChatGPT = async () => {
    if (!prompt.trim()) return;
    setBusy(true);
    try {
      onNotice("info", "Submitting prompt to ChatGPT via routed persistent browser...");
      const res = await apiSend<any>("/api/intelligence/browser-run", "POST", {
        service_key: "chatgpt",
        prompt_text: prompt,
        channel_id: channelId,
        stage: "creative",
      });
      if (res.status === "SUCCEEDED") {
        setRawJson(String(res.data?.response_text || ""));
        onNotice("ok", "Response extracted from ChatGPT! Review JSON and click Import Concepts.");
      } else {
        onNotice("warn", `${res.pause_reason}: ${res.message}`);
      }
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const importConcepts = async () => {
    if (!rawJson.trim()) return;
    setBusy(true);
    try {
      const res = await apiSend<any>("/api/intelligence/creative-director/import", "POST", {
        channel_id: channelId,
        raw_json: rawJson,
      });
      setRawJson("");
      const skipped = Number(res.skipped_duplicate_count || 0);
      onNotice(
        skipped > 0 ? "info" : "ok",
        skipped > 0
          ? `Imported ${res.imported_count} new concept(s); skipped ${skipped} already-covered/duplicate item(s).`
          : `Imported ${res.imported_count} scored concepts.`,
      );
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const addManual = async () => {
    if (!title.trim()) return;
    try {
      await apiSend("/api/ideas", "POST", {
        channel_id: channelId,
        title: title.trim(),
        audience_problem: problem.trim(),
        hook: hook.trim(),
        format: fmt,
      });
      setTitle(""); setProblem(""); setHook("");
      onNotice("ok", "Idea saved.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <>
      <div className="card">
        <div className="card-header">
          <h3><Sparkles size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />Creative Director (ChatGPT Browser or Manual Paste)</h3>
        </div>
        <div className="btn-row" style={{ marginBottom: 10 }}>
          <select className="input" style={{ width: 140 }} value={fmt} onChange={(e) => setFmt(e.target.value)}>
            <option value="short">YouTube Short</option>
            <option value="long">Long Video</option>
          </select>
          <input className="input" type="number" style={{ width: 110 }} value={duration} onChange={(e) => setDuration(Number(e.target.value) || 45)} />
          <button className="btn primary" disabled={busy} onClick={() => void buildPrompt()}>Build Prompt from Research</button>
          {prompt && (
            <>
              <button className="btn" onClick={() => void copyText(prompt, onNotice)}><Copy size={13} /> Copy</button>
              <button className="btn" disabled={busy} onClick={() => void runInChatGPT()}><Play size={13} /> Run in ChatGPT Browser</button>
            </>
          )}
        </div>
        {prompt && <textarea className="input mono" rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} style={{ marginBottom: 10 }} />}
        <textarea className="input mono" rows={5} placeholder="Paste Creative Director JSON response here (from ChatGPT web) to import scored ideas..." value={rawJson} onChange={(e) => setRawJson(e.target.value)} style={{ marginBottom: 8 }} />
        <button className="btn primary" disabled={busy || !rawJson.trim()} onClick={() => void importConcepts()}>Import Scored Concepts</button>
      </div>

      <div className="card">
        <div className="card-header"><h3>Quick Manual Idea</h3></div>
        <div className="form-grid">
          <input className="input" placeholder="Video title" value={title} onChange={(e) => setTitle(e.target.value)} />
          <input className="input" placeholder="Audience problem" value={problem} onChange={(e) => setProblem(e.target.value)} />
          <input className="input" placeholder="Opening hook" value={hook} onChange={(e) => setHook(e.target.value)} />
        </div>
        <button className="btn" onClick={() => void addManual()}><Plus size={13} /> Save Idea</button>
      </div>

      <div className="card">
        <div className="card-header"><h3>Content Ideas ({ideas.length})</h3></div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Action</th><th>Title &amp; Notes</th><th>Problem / Hook</th><th>Scores</th><th>Status</th></tr></thead>
            <tbody>
              {ideas.map((i) => (
                <tr key={i.id}>
                  <td>
                    {i.existing_project_id ? (
                      <button
                        className="btn sm"
                        onClick={() => onOpenProject?.(i.existing_project_id)}
                        title={`Already promoted (${i.existing_project_stage || "active"})`}
                      >
                        Open Project #{i.existing_project_id}
                      </button>
                    ) : (
                      <button
                        className="btn primary sm"
                        disabled={promotingId !== null}
                        onClick={async () => {
                          setPromotingId(i.id);
                          try {
                            const res = await apiSend<{ project_id: number }>(`/api/intelligence/ideas/${i.id}/promote`, "POST");
                            onNotice("ok", `Promoted idea to Project #${res.project_id}.`);
                            await onRefresh();
                          } catch (err) {
                            onNotice("warn", err instanceof Error ? err.message : String(err));
                            await onRefresh();
                          } finally {
                            setPromotingId(null);
                          }
                        }}
                      >
                        {promotingId === i.id ? "Promoting..." : "Promote"}
                      </button>
                    )}
                  </td>
                  <td style={{ minWidth: 180 }}>
                    <strong>{i.title}</strong>
                    {i.notes && <div className="muted" style={{ fontSize: 12 }}>{i.notes}</div>}
                  </td>
                  <td className="muted" style={{ minWidth: 180 }}>
                    <div>{i.audience_problem}</div>
                    {i.hook && <div><em>{i.hook}</em></div>}
                  </td>
                  <td className="mono" style={{ fontSize: 11, maxWidth: 200, overflowWrap: "anywhere" }}>
                    {i.scores && Object.keys(i.scores).length > 0
                      ? Object.entries(i.scores).map(([k, v]) => `${k}: ${v}`).join(" • ")
                      : "—"}
                  </td>
                  <td><span className={`pill ${i.status === "RECOMMENDED" ? "ok" : "info"}`}>{i.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

export function ScriptsWorkbenchPanel({
  projects,
  scripts,
  onRefresh,
  onNotice,
}: {
  projects: ProjectItem[];
  scripts: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [selectedProjId, setSelectedProjId] = useState<string>(projects[0]?.id ? String(projects[0].id) : "");
  const [prompt, setPrompt] = useState("");
  const [hook, setHook] = useState("");
  const [objective, setObjective] = useState("");
  const [narration, setNarration] = useState("");
  const [cta, setCta] = useState("");
  const [bodyMd, setBodyMd] = useState("");
  const [safetyChecks, setSafetyChecks] = useState<Record<number, boolean>>({});
  const [rejectText, setRejectText] = useState<Record<number, string>>({});
  const [reviewInput, setReviewInput] = useState<Record<number, string>>({});
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<{ objective: string; hook: string; narration: string; cta: string; body_markdown: string } | null>(null);
  const [diffV1, setDiffV1] = useState(1);
  const [diffV2, setDiffV2] = useState(2);
  const [diffOut, setDiffOut] = useState<string>("");
  const [scriptService, setScriptService] = useState<"claude" | "chatgpt" | "gemini">("claude");
  const [busy, setBusy] = useState(false);

  const activeProjId = Number(selectedProjId || projects[0]?.id || 0);

  const buildScriptPrompt = async () => {
    if (!activeProjId) return;
    setBusy(true);
    try {
      const res = await apiSend<{ prompt: string }>("/api/intelligence/scripts/prompt", "POST", {
        project_id: activeProjId,
        objective,
        hook_hint: hook,
      });
      setPrompt(res.prompt);
      onNotice("ok", "Built Scriptwriter prompt for this project.");
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const runBrowser = async (serviceKey: "chatgpt" | "gemini" | "claude", text: string, onDone: (resp: string) => void) => {
    setBusy(true);
    try {
      onNotice("info", `Running sequential browser prompt on ${serviceKey}...`);
      const res = await apiSend<any>("/api/intelligence/browser-run", "POST", {
        service_key: serviceKey,
        prompt_text: text,
        project_id: activeProjId || null,
        stage: "script",
      });
      if (res.status === "SUCCEEDED") {
        onDone(String(res.data?.response_text || ""));
        onNotice("ok", `Extracted response from ${serviceKey}.`);
      } else {
        onNotice("warn", `${serviceKey} paused (${res.pause_reason}): ${res.message}`);
      }
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const saveScript = async () => {
    if (!activeProjId || (!narration.trim() && !bodyMd.trim())) {
      onNotice("warn", "Select a project and enter narration or paste JSON/Markdown script.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiSend<any>("/api/intelligence/scripts", "POST", {
        project_id: activeProjId,
        author_agent: "chatgpt_browser_adapter",
        objective,
        hook,
        narration,
        cta,
        body_markdown: bodyMd,
      });
      setHook(""); setObjective(""); setNarration(""); setCta(""); setBodyMd("");
      onNotice("ok", `Saved Script v${res.version} artifact (${res.artifact_path}).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleCompare = async () => {
    if (!activeProjId) return;
    try {
      const res = await apiGet<{ unified_diff: string }>(
        `/api/intelligence/scripts/compare?project_id=${activeProjId}&v1=${diffV1}&v2=${diffV2}`
      );
      setDiffOut(res.unified_diff);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <>
      <div className="card">
        <div className="card-header">
          <h3>Scriptwriter Workbench (Browser-First + Manual Paste)</h3>
          <select className="input" style={{ width: 280 }} value={activeProjId || ""} onChange={(e) => setSelectedProjId(e.target.value)}>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>#{p.id} [{p.stage}] {p.title}</option>
            ))}
          </select>
        </div>
        <div className="btn-row" style={{ marginBottom: 8 }}>
          <button className="btn primary" disabled={busy || !activeProjId} onClick={() => void buildScriptPrompt()}>Build Scriptwriter Prompt</button>
          <select className="input" style={{ width: 130 }} value={scriptService} onChange={(e) => setScriptService(e.target.value as any)}>
            <option value="claude">Claude (Primary)</option>
            <option value="chatgpt">ChatGPT</option>
            <option value="gemini">Gemini</option>
          </select>
          {prompt && (
            <>
              <button className="btn" onClick={() => void copyText(prompt, onNotice)}><Copy size={13} /> Copy</button>
              <button className="btn" disabled={busy} onClick={() => void runBrowser(scriptService, prompt, (t) => setBodyMd(t))}>
                <Play size={13} /> Run in {scriptService === "claude" ? "Claude" : scriptService === "gemini" ? "Gemini" : "ChatGPT"} Browser
              </button>
            </>
          )}
          <button
            className="btn"
            disabled={busy}
            title="Pull finished reply from the currently open browser tab without sending a new prompt"
            onClick={async () => {
              setBusy(true);
              try {
                const res = await apiSend<any>("/api/intelligence/extract-active", "POST", {
                  service_key: scriptService,
                  project_id: activeProjId || null,
                });
                if (res.status === "SUCCEEDED") {
                  setBodyMd(String(res.data?.response_text || ""));
                  onNotice("ok", `Extracted finished script from open ${scriptService} tab! Review and click Save New Script Version.`);
                } else {
                  onNotice("warn", `${res.pause_reason}: ${res.message}`);
                }
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(false);
              }
            }}
          >
            Extract Open {scriptService === "claude" ? "Claude" : scriptService === "gemini" ? "Gemini" : "ChatGPT"} Tab (0 Tokens)
          </button>
        </div>
        {prompt && <textarea className="input mono" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} style={{ marginBottom: 10 }} />}
        <div className="form-grid">
          <input className="input" placeholder="Objective" value={objective} onChange={(e) => setObjective(e.target.value)} />
          <input className="input" placeholder="Opening hook" value={hook} onChange={(e) => setHook(e.target.value)} />
          <input className="input" placeholder="Closing CTA" value={cta} onChange={(e) => setCta(e.target.value)} />
        </div>
        <textarea className="input" rows={3} placeholder="Spoken narration..." value={narration} onChange={(e) => setNarration(e.target.value)} style={{ marginBottom: 8 }} />
        <textarea className="input mono" rows={5} placeholder="Full script Markdown OR paste strict JSON from ChatGPT (auto-unpacks scenes & fields)..." value={bodyMd} onChange={(e) => setBodyMd(e.target.value)} style={{ marginBottom: 8 }} />
        <button className="btn primary" disabled={busy} onClick={() => void saveScript()}><Plus size={14} /> Save New Script Version</button>
      </div>

      <div className="card">
        <div className="card-header">
          <h3><GitCompare size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />Compare Script Versions</h3>
          <div className="btn-row">
            <span className="muted">v</span>
            <input className="input" type="number" style={{ width: 64 }} value={diffV1} onChange={(e) => setDiffV1(Number(e.target.value) || 1)} />
            <span className="muted">vs v</span>
            <input className="input" type="number" style={{ width: 64 }} value={diffV2} onChange={(e) => setDiffV2(Number(e.target.value) || 2)} />
            <button className="btn" onClick={() => void handleCompare()}>Compare</button>
          </div>
        </div>
        {diffOut && <pre className="mono" style={{ maxHeight: 240 }}>{diffOut}</pre>}
      </div>

      <div className="card">
        <div className="card-header"><h3>Script Versions, Reviews & Approval Gate ({scripts.length})</h3></div>
        {scripts.length === 0 ? <div className="empty">No scripts saved yet.</div> : (
          scripts.map((s) => {
            const safety = s.reviewer_notes?.safety_scan;
            const hasReviewerNotes = Boolean(s.reviewer_notes && Object.keys(s.reviewer_notes).length > 0);
            const proj = projects.find((p) => p.id === s.project_id);
            const pastScriptGate = Boolean(
              proj && !["IDEA", "RESEARCHED", "SCRIPT_DRAFT", "SCRIPT_REVIEW"].includes(proj.stage)
            );
            const isEditing = editingId === s.id && editDraft;
            return (
              <div key={s.id} className="session-card" style={{ marginBottom: 14 }}>
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                  <strong>Project #{s.project_id} — Script v{s.version}</strong>
                  <div className="btn-row">
                    <span className="pill info">{s.author_agent}</span>
                    <span className={`pill ${s.status === "APPROVED" ? "ok" : s.status === "REJECTED" ? "danger" : "warn"}`}>{s.status}</span>
                    <span className={`pill ${s.safety_checked ? "ok" : "warn"}`}>
                      {s.safety_checked ? "Form Verified" : "Needs Human Check"}
                    </span>
                  </div>
                </div>

                {safety?.risk_count > 0 && (
                  <div className="banner warn">
                    <span>Safety scan flagged {safety.risk_count} claim/safety warning(s). Check notes below before approving.</span>
                  </div>
                )}

                {isEditing ? (
                  <div>
                    <div className="form-grid">
                      <input className="input" value={editDraft.objective} onChange={(e) => setEditDraft({ ...editDraft, objective: e.target.value })} placeholder="Objective" />
                      <input className="input" value={editDraft.hook} onChange={(e) => setEditDraft({ ...editDraft, hook: e.target.value })} placeholder="Hook" />
                      <input className="input" value={editDraft.cta} onChange={(e) => setEditDraft({ ...editDraft, cta: e.target.value })} placeholder="CTA" />
                    </div>
                    <textarea className="input" rows={3} value={editDraft.narration} onChange={(e) => setEditDraft({ ...editDraft, narration: e.target.value })} style={{ marginBottom: 6 }} />
                    <textarea className="input mono" rows={4} value={editDraft.body_markdown} onChange={(e) => setEditDraft({ ...editDraft, body_markdown: e.target.value })} style={{ marginBottom: 6 }} />
                    <div className="btn-row">
                      <button
                        className="btn primary"
                        onClick={async () => {
                          const res = await apiSend<any>(`/api/intelligence/scripts/${s.id}`, "PUT", { ...editDraft, create_new_version: true });
                          setEditingId(null); setEditDraft(null);
                          onNotice("ok", `Saved edited Script as new version v${res.version}.`);
                          await onRefresh();
                        }}
                      >
                        Save as New Version
                      </button>
                      <button className="btn" onClick={() => { setEditingId(null); setEditDraft(null); }}>Cancel</button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div><strong>Hook:</strong> {s.hook}</div>
                    <div className="muted">{s.narration}</div>
                    <div><strong>CTA:</strong> {s.cta}</div>
                  </>
                )}

                {s.summary && (
                  <div className="session-card" style={{ padding: 8, gap: 3, borderColor: "var(--ice-blue)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                      <strong style={{ fontSize: 12, color: "var(--ivory)" }}>Summary: {s.summary.headline}</strong>
                      {s.summary.verdict && <span className="badge info">{s.summary.verdict}</span>}
                    </div>
                    {(s.summary.bullets || []).map((b: string, idx: number) => (
                      <div key={idx} className="secondary" style={{ fontSize: 11.5 }}>• {b}</div>
                    ))}
                  </div>
                )}

                {hasReviewerNotes && (
                  <pre className="mono" style={{ maxHeight: 160 }}>
                    {JSON.stringify(s.reviewer_notes, null, 2)}
                  </pre>
                )}

                <div className="btn-row">
                  <button
                    className="btn"
                    onClick={() => {
                      setEditingId(s.id);
                      setEditDraft({
                        objective: s.objective || "",
                        hook: s.hook || "",
                        narration: s.narration || "",
                        cta: s.cta || "",
                        body_markdown: s.body_markdown || "",
                      });
                    }}
                  >
                    <Edit3 size={13} /> Edit (New Version)
                  </button>
                  {(["gemini", "claude"] as const).map((rev) => (
                    <button
                      key={rev}
                      className="btn"
                      disabled={busy}
                      onClick={async () => {
                        const p = await apiSend<{ prompt: string }>(`/api/intelligence/scripts/${s.id}/review-prompt?reviewer=${rev}`, "POST");
                        await copyText(p.prompt, onNotice);
                        onNotice("info", `Copied ${rev} review prompt! Paste response below or click Run in Browser.`);
                        await runBrowser(rev, p.prompt, (t) => setReviewInput((prev) => ({ ...prev, [s.id]: t })));
                      }}
                    >
                      Review via {rev === "gemini" ? "Gemini" : "Claude"}
                    </button>
                  ))}
                </div>

                <div className="btn-row">
                  <input
                    className="input"
                    style={{ maxWidth: 420 }}
                    placeholder="Paste Gemini/Claude review JSON or notes..."
                    value={reviewInput[s.id] || ""}
                    onChange={(e) => setReviewInput((prev) => ({ ...prev, [s.id]: e.target.value }))}
                  />
                  <button
                    className="btn"
                    onClick={async () => {
                      const val = (reviewInput[s.id] || "").trim();
                      if (!val) return;
                      await apiSend(`/api/intelligence/scripts/${s.id}/review`, "POST", {
                        reviewer: "human",
                        verdict: "REVIEWED",
                        raw_json: val,
                        summary_notes: val.slice(0, 400),
                      });
                      setReviewInput((prev) => ({ ...prev, [s.id]: "" }));
                      onNotice("ok", `Attached review notes to Script v${s.version}.`);
                      await onRefresh();
                    }}
                  >
                    Attach Review
                  </button>
                </div>

                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8, paddingTop: 6, borderTop: "1px solid var(--border)" }}>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={Boolean(safetyChecks[s.id])}
                      onChange={(e) => setSafetyChecks((prev) => ({ ...prev, [s.id]: e.target.checked }))}
                    />
                    I verified all exercise/form cues against reliable references (no unsafe or medical claims).
                  </label>
                  <div className="btn-row">
                    {pastScriptGate ? (
                      <span className="pill ok" title="Gate 1 / Script approval is already complete for this project">
                        <CheckCircle2 size={13} style={{ verticalAlign: "middle", marginRight: 4 }} />
                        Already Approved ({proj?.stage})
                      </span>
                    ) : (
                      <button
                        className="btn primary"
                        onClick={async () => {
                          try {
                            const res = await apiSend<any>(`/api/intelligence/scripts/${s.id}/approve`, "POST", {
                              safety_checked: Boolean(safetyChecks[s.id]),
                              notes: `Approved v${s.version} in dashboard.`,
                            });
                            onNotice("ok", `Approved v${res.version} → saved artifact ${res.artifact_path}`);
                            await onRefresh();
                          } catch (err) {
                            onNotice("warn", err instanceof Error ? err.message : String(err));
                          }
                        }}
                      >
                        <CheckCircle2 size={14} /> Approve Script
                      </button>
                    )}
                    <input
                      className="input"
                      style={{ width: 200 }}
                      placeholder="Rejection reason..."
                      value={rejectText[s.id] || ""}
                      onChange={(e) => setRejectText((prev) => ({ ...prev, [s.id]: e.target.value }))}
                    />
                    <button
                      className="btn danger"
                      onClick={async () => {
                        const r = (rejectText[s.id] || "").trim();
                        if (!r) { onNotice("warn", "Enter rejection instructions."); return; }
                        try {
                          await apiSend(`/api/intelligence/scripts/${s.id}/reject`, "POST", { reason: r, return_to_stage: "SCRIPT_DRAFT" });
                          setRejectText((prev) => ({ ...prev, [s.id]: "" }));
                          onNotice("info", `Rejected Script v${s.version} → returned to SCRIPT_DRAFT.`);
                          await onRefresh();
                        } catch (err) {
                          onNotice("error", err instanceof Error ? err.message : String(err));
                        }
                      }}
                    >
                      <XCircle size={13} /> Reject
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </>
  );
}
