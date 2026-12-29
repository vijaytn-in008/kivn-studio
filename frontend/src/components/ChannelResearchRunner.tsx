import { useEffect, useState } from "react";
import { Brain, Copy, Play, RefreshCw, Sparkles, Square } from "lucide-react";
import { apiGet, apiSend } from "../api";

export type ResearchModeKey =
  | "viral_and_competitor"
  | "viral_only"
  | "channel_brain"
  | "custom_prompt"
  | "competitor_and_ideas"
  | "competitor"
  | "ideas";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function ChannelResearchRunner({
  channelId,
  projectId,
  title = "AI Research Studio (Viral, Competitor, Channel Brain & Custom Prompt)",
  subtitle = "Pick a research mode, build or write your prompt, and send it to Gemini, ChatGPT, or Claude with Channel Brain standards & approved assets attached.",
  onAfterSave,
  onNotice,
}: {
  channelId: number | null;
  projectId?: number | null;
  title?: string;
  subtitle?: string;
  onAfterSave?: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [topic, setTopic] = useState("");
  const [mode, setMode] = useState<ResearchModeKey>("viral_and_competitor");
  const [videoFormat, setVideoFormat] = useState<"short" | "long">("short");
  const [ideaCount, setIdeaCount] = useState(10);
  const [service, setService] = useState<"gemini" | "chatgpt" | "claude">("gemini");
  const [attachRefs, setAttachRefs] = useState(true);
  const [prompt, setPrompt] = useState("");
  const [responseText, setResponseText] = useState("");
  const [summary, setSummary] = useState<{ headline: string; bullets: string[]; verdict?: string | null } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<{ running?: boolean; phase?: string; message?: string; elapsed_sec?: number } | null>(null);
  const [pausedInfo, setPausedInfo] = useState<{ reason: string; message: string } | null>(null);

  useEffect(() => {
    if (busy !== "run") {
      setRunStatus(null);
      return;
    }
    let alive = true;
    const poll = async () => {
      try {
        const st = await apiGet<any>("/api/intelligence/browser-run/status");
        if (alive) setRunStatus(st);
      } catch { /* ignore */ }
    };
    void poll();
    const id = window.setInterval(() => void poll(), 1500);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [busy]);

  const handleStopRun = async () => {
    try {
      await apiSend("/api/intelligence/browser-run/stop", "POST");
      onNotice("warn", `Requested stop on ${svcLabel} run — waiting for browser loop to pause...`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleExtractOpenTab = async () => {
    setBusy("extract");
    try {
      const res = await apiSend<any>("/api/intelligence/extract-active", "POST", {
        service_key: service,
        project_id: projectId ?? null,
        chat_title_hint: topic.trim().slice(0, 80) || null,
      });
      if (res.status === "SUCCEEDED") {
        setResponseText(String(res.data?.response_text || ""));
        setSummary(res.summary || res.data?.summary || null);
        setPausedInfo(null);
        onNotice("ok", `Extracted output from open ${svcLabel} tab (0 extra tokens)!`);
      } else {
        setPausedInfo({ reason: res.pause_reason || "EXTRACTION_TIMEOUT", message: res.message });
        onNotice("warn", `${res.pause_reason}: ${res.message}`);
      }
      if (onAfterSave) await onAfterSave();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const svcLabel = service === "gemini" ? "Gemini" : service === "chatgpt" ? "ChatGPT" : "Claude";
  const showIdeasCount = ["viral_and_competitor", "viral_only", "competitor_and_ideas", "ideas"].includes(mode);

  const handleBuild = async () => {
    const clean = topic.trim();
    if (!clean) {
      onNotice("warn", "Enter a topic, niche question, or custom research prompt first.");
      return;
    }
    setBusy("build");
    try {
      const res = await apiSend<any>("/api/intelligence/research/quick-prompt", "POST", {
        channel_id: channelId,
        topic: clean,
        mode,
        idea_count: ideaCount,
        video_format: videoFormat,
        target_service: service,
      });
      setPrompt(res.prompt || "");
      onNotice("ok", `Built '${mode}' research prompt for ${svcLabel}.`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const handleRunInAI = async () => {
    const promptToSend = (prompt || topic).trim();
    if (promptToSend.length < 5) {
      onNotice("warn", "Build a prompt or enter at least 5 characters first.");
      return;
    }
    setBusy("run");
    setPausedInfo(null);
    try {
      onNotice("info", `Sending research prompt to ${svcLabel} browser${attachRefs ? " with approved Visual Kit refs" : ""}...`);
      const res = await apiSend<any>("/api/intelligence/browser-run", "POST", {
        service_key: service,
        prompt_text: promptToSend,
        channel_id: channelId,
        project_id: projectId ?? null,
        stage: "research",
        attach_approved_refs: attachRefs,
      });
      if (res.status === "SUCCEEDED") {
        setResponseText(String(res.data?.response_text || ""));
        setSummary(res.summary || res.data?.summary || null);
        setPausedInfo(null);
        onNotice("ok", `Extracted response from ${svcLabel}! Save to Channel Brain, save brief, or import ideas.`);
      } else {
        setPausedInfo({ reason: res.pause_reason || "PAUSED", message: res.message || "Run paused — you can retry, extract tab, or paste manually." });
        if (res.data?.response_text) setResponseText(String(res.data.response_text));
        onNotice("warn", `${res.pause_reason}: ${res.message}`);
      }
      if (onAfterSave) await onAfterSave();
    } catch (err) {
      setPausedInfo({ reason: "ERROR", message: err instanceof Error ? err.message : String(err) });
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const handleSaveToBrain = async () => {
    if (!channelId) {
      onNotice("warn", "Select a channel in the sidebar first.");
      return;
    }
    const raw = responseText.trim();
    if (!raw) {
      onNotice("warn", "Paste or extract AI research output first.");
      return;
    }
    // Extract concise non-empty bullet/line learnings (skip raw JSON braces)
    const lines = raw
      .split(/\r?\n/)
      .map((ln) => ln.replace(/^[-*•]\s*/, "").trim())
      .filter((ln) => ln.length >= 10 && !ln.startsWith("```") && !ln.startsWith("{") && !ln.startsWith("}"))
      .slice(0, 12);
    const patterns = lines.length > 0 ? lines : [raw.slice(0, 300)];
    setBusy("brain");
    try {
      const res = await apiSend<any>(`/api/brain/channels/${channelId}/viral-research/save-to-brain`, "POST", {
        patterns,
      });
      onNotice("ok", `Saved ${res.added_count} researched rule(s) directly into Channel Brain!`);
      if (onAfterSave) await onAfterSave();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="panel" style={{ borderColor: "var(--ice-blue)" }}>
      <div className="panel-header">
        <div>
          <h3><Sparkles size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />{title}</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>{subtitle}</div>
        </div>
        <span className="badge info">Browser-First</span>
      </div>

      <div className="btn-row" style={{ flexWrap: "wrap", marginBottom: 8 }}>
        {(
          [
            ["viral_and_competitor", "Viral + Competitors"],
            ["viral_only", "Viral Research Only"],
            ["channel_brain", "Research for Channel Brain"],
            ["custom_prompt", "Custom Prompt Research"],
            ["competitor", "Competitors Only"],
            ["ideas", "Ideas Batch Only"],
          ] as [ResearchModeKey, string][]
        ).map(([k, lbl]) => (
          <button
            key={k}
            className={`btn sm ${mode === k ? "primary" : ""}`}
            onClick={() => setMode(k)}
          >
            {lbl}
          </button>
        ))}
      </div>

      <textarea
        className="input brain-textarea"
        rows={3}
        placeholder={
          mode === "custom_prompt"
            ? "Write your own research prompt here to send straight to Gemini, ChatGPT, or Claude..."
            : mode === "channel_brain"
              ? "Example: Research beginner calisthenics audience struggles, winning 0-2.5s hook styles, cut cadences, and SEO terms to store inside Channel Brain."
              : mode === "viral_only"
                ? "Example: Find viral outlier patterns in no-equipment home mobility Shorts (hooks, cuts, pacing, replays)."
                : "Example: Analyze viral Shorts & top competitors in beginner no-equipment calisthenics — hooks, cuts, camera elevation, music energy, and original ideas."
        }
        value={topic}
        onChange={(e) => setTopic(e.target.value)}
        style={{ marginBottom: 8 }}
      />

      <div className="btn-row" style={{ flexWrap: "wrap", marginBottom: 8 }}>
        {showIdeasCount && (
          <input
            className="input tabular"
            type="number"
            min={1}
            max={20}
            style={{ width: 76, height: 30 }}
            value={ideaCount}
            onChange={(e) => setIdeaCount(Math.min(20, Math.max(1, Number(e.target.value) || 10)))}
            title="Number of ideas (1–20)"
          />
        )}
        <select className="input" style={{ width: 155, height: 30 }} value={videoFormat} onChange={(e) => setVideoFormat(e.target.value as "short" | "long")}>
          <option value="short">Shorts (9:16)</option>
          <option value="long">Long-Form (16:9)</option>
        </select>
        <select className="input" style={{ width: 120, height: 30 }} value={service} onChange={(e) => setService(e.target.value as "gemini" | "chatgpt" | "claude")}>
          <option value="gemini">Gemini</option>
          <option value="chatgpt">ChatGPT</option>
          <option value="claude">Claude</option>
        </select>
        <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5 }}>
          <input type="checkbox" checked={attachRefs} onChange={(e) => setAttachRefs(e.target.checked)} />
          Attach Refs
        </label>
        <button className="btn primary sm" disabled={busy !== null || !topic.trim()} onClick={() => void handleBuild()}>
          Build Prompt
        </button>
        <button
          className="btn ghost sm"
          disabled={!(prompt || topic).trim()}
          onClick={async () => {
            try {
              await navigator.clipboard.writeText((prompt || topic).trim());
              onNotice("ok", "Copied research prompt.");
            } catch {
              onNotice("warn", "Clipboard blocked — select text and copy.");
            }
          }}
        >
          <Copy size={12} /> Copy
        </button>
        <button className="btn sm" disabled={busy !== null || !(prompt || topic).trim()} onClick={() => void handleRunInAI()}>
          <Play size={12} /> {busy === "run" ? `Running in ${svcLabel}...` : `Send to ${svcLabel}`}
        </button>
        {busy === "run" && (
          <button className="btn danger sm" onClick={() => void handleStopRun()}>
            <Square size={11} /> Stop {svcLabel}
          </button>
        )}
        <button className="btn ghost sm" disabled={busy !== null} onClick={() => void handleExtractOpenTab()} title="Pull output from the already-open tab without re-sending (0 tokens)">
          <RefreshCw size={12} /> Extract Tab (0 Tokens)
        </button>
      </div>

      {busy === "run" && runStatus && (
        <div className="banner info" style={{ marginBottom: 8, justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          <span style={{ fontSize: 12 }}>
            <strong>{svcLabel} ({runStatus.phase || "running"} • {runStatus.elapsed_sec ?? 0}s):</strong>{" "}
            {runStatus.message || "Waiting for browser response..."}
          </span>
          <button className="btn danger sm" onClick={() => void handleStopRun()}>
            <Square size={11} /> Stop Now
          </button>
        </div>
      )}

      {pausedInfo && (
        <div className="banner warn" style={{ marginBottom: 8, justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          <span style={{ fontSize: 12 }}>
            <strong>{pausedInfo.reason}:</strong> {pausedInfo.message}
          </span>
          <div className="btn-row">
            <button className="btn sm" disabled={busy !== null} onClick={() => void handleRunInAI()}>
              <Play size={11} /> Rerun
            </button>
            <button className="btn sm" disabled={busy !== null} onClick={() => void handleExtractOpenTab()}>
              <RefreshCw size={11} /> Extract Open Tab
            </button>
          </div>
        </div>
      )}

      {prompt && (
        <textarea
          className="input mono brain-textarea"
          rows={5}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          style={{ marginBottom: 8 }}
        />
      )}

      {summary && (
        <div className="session-card" style={{ marginBottom: 8, borderColor: "var(--ice-blue)", gap: 4 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
            <strong style={{ color: "var(--ivory)", fontSize: 12.5 }}>Summary — {summary.headline}</strong>
            {summary.verdict && <span className="badge info">{summary.verdict}</span>}
          </div>
          {(summary.bullets || []).map((b, i) => (
            <div key={i} className="secondary" style={{ fontSize: 12 }}>• {b}</div>
          ))}
        </div>
      )}

      <textarea
        className="input mono brain-textarea"
        rows={4}
        placeholder="Paste AI response here (or review extracted output) to save into Channel Brain, Research Brief, or Ideas..."
        value={responseText}
        onChange={(e) => setResponseText(e.target.value)}
        style={{ marginBottom: 8 }}
      />

      <div className="btn-row" style={{ flexWrap: "wrap" }}>
        <button
          className="btn sm"
          disabled={busy !== null || !responseText.trim()}
          onClick={async () => {
            try {
              const res = await apiSend<any>("/api/intelligence/summarize", "POST", { raw_text: responseText });
              setSummary(res);
              onNotice("ok", "Generated summary.");
            } catch (err) {
              onNotice("error", err instanceof Error ? err.message : String(err));
            }
          }}
        >
          Summarize
        </button>
        <button
          className="btn primary sm"
          disabled={busy !== null || !responseText.trim() || !channelId}
          onClick={() => void handleSaveToBrain()}
        >
          <Brain size={12} /> {busy === "brain" ? "Saving..." : "Save to Channel Brain"}
        </button>
        <button
          className="btn sm"
          disabled={busy !== null || !responseText.trim()}
          onClick={async () => {
            setBusy("brief");
            try {
              await apiSend("/api/intelligence/research", "POST", {
                channel_id: channelId,
                project_id: projectId ?? null,
                topic: topic.trim().slice(0, 200) || `Research (${mode})`,
                source_type: `${service}_${mode}`,
                summary: responseText.trim().slice(0, 3500),
              });
              onNotice("ok", "Saved as Research Brief.");
              if (onAfterSave) await onAfterSave();
            } catch (err) {
              onNotice("error", err instanceof Error ? err.message : String(err));
            } finally {
              setBusy(null);
            }
          }}
        >
          Save as Research Brief
        </button>
        <button
          className="btn sm"
          disabled={busy !== null || !responseText.trim()}
          onClick={async () => {
            setBusy("ideas");
            try {
              const res = await apiSend<any>("/api/intelligence/creative-director/import", "POST", {
                channel_id: channelId,
                raw_json: responseText,
              });
              onNotice("ok", `Batch-imported ${res.imported_count} scored ideas into Ideas & Creative Direction!`);
              if (onAfterSave) await onAfterSave();
            } catch (err) {
              onNotice("error", err instanceof Error ? err.message : String(err));
            } finally {
              setBusy(null);
            }
          }}
        >
          Import Ideas Batch (up to 20)
        </button>
      </div>
    </div>
  );
}
