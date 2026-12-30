import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Brain, Check, Copy, Play, RefreshCw, Rocket, Sparkles, Square } from "lucide-react";
import { apiGet, apiSend } from "../api";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function ResearchEngineSection({
  channelId,
  onAfterPromote,
  onNotice,
}: {
  channelId: number | null;
  onAfterPromote?: (projectId?: number) => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [sessions, setSessions] = useState<any[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [focusHint, setFocusHint] = useState("");
  const [rawCustomPrompt, setRawCustomPrompt] = useState(false);
  const [geminiJsonInput, setGeminiJsonInput] = useState("");
  const [chatgptJsonInput, setChatgptJsonInput] = useState("");
  const [selectedPatterns, setSelectedPatterns] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<{ running?: boolean; phase?: string; message?: string; elapsed_sec?: number } | null>(null);

  useEffect(() => {
    if (!busy || !["s1-run", "s2-run", "chained"].includes(busy)) {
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
      onNotice("warn", "Requested stop on running browser automation...");
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleExtractTab = async (serviceKey: "gemini" | "chatgpt") => {
    setBusy(`extract-${serviceKey}`);
    try {
      const res = await apiSend<any>("/api/intelligence/extract-active", "POST", {
        service_key: serviceKey,
      });
      if (res.status === "SUCCEEDED") {
        const txt = String(res.data?.response_text || "");
        if (serviceKey === "gemini") setGeminiJsonInput(txt);
        else setChatgptJsonInput(txt);
        onNotice("ok", `Extracted output from open ${serviceKey === "gemini" ? "Gemini" : "ChatGPT"} tab (0 extra tokens)!`);
      } else {
        onNotice("warn", `${res.pause_reason}: ${res.message}`);
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const loadSessions = useCallback(async () => {
    if (!channelId) {
      setSessions([]);
      setActiveId(null);
      return;
    }
    try {
      const res = await apiGet<{ sessions: any[] }>(`/api/brain/channels/${channelId}/research-sessions`);
      const list = res.sessions || [];
      setSessions(list);
      setActiveId((prev) => (prev && list.some((s) => s.id === prev) ? prev : (list[0]?.id ?? null)));
    } catch {
      /* ignore initial empty */
    }
  }, [channelId]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  const active = sessions.find((s) => s.id === activeId) || null;
  const validated = active?.chatgpt_validated_json || {};
  const valPatterns: any[] = Array.isArray(validated.validated_patterns) ? validated.validated_patterns : [];
  const valTopics: any[] = Array.isArray(validated.validated_topics) ? validated.validated_topics : [];
  const chosenPatterns = valPatterns.filter((p, idx) => Boolean(selectedPatterns[`${active?.id}_${p.id || idx}`]));

  const copyText = async (label: string, txt: string) => {
    if (!txt.trim()) return;
    try {
      await navigator.clipboard.writeText(txt);
      onNotice("ok", `Copied ${label}.`);
    } catch {
      onNotice("warn", "Clipboard unavailable — select text and copy manually.");
    }
  };

  if (!channelId) return null;

  return (
    <div className="panel" style={{ borderColor: "var(--ice-blue)", display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 8 }}>
        <div>
          <h3><Sparkles size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />2-Stage Viral Research Engine (Gemini Discovery → ChatGPT Validation)</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Defaults strictly to <strong>REVIEW_ONLY</strong> — never auto-overwrites Channel Brain. Automatically excludes already-published/active topics.
          </div>
        </div>
        {sessions.length > 0 && (
          <select
            className="input"
            style={{ width: 210, height: 30, fontSize: 11.5 }}
            value={activeId ?? ""}
            onChange={(e) => {
              const id = Number(e.target.value) || null;
              setActiveId(id);
              const found = sessions.find((s) => s.id === id);
              setGeminiJsonInput(found?.gemini_raw_json || "");
              setChatgptJsonInput(found?.chatgpt_raw_json || "");
              setSelectedPatterns({});
            }}
          >
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                Session #{s.id} — {s.push_status}
              </option>
            ))}
          </select>
        )}
      </div>

      {/* Stage 1: Gemini Discovery */}
      <div className="session-card" style={{ gap: 6 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
          <strong style={{ fontSize: 12.5 }}>Stage 1 — Deep Competitor Discovery (Gemini)</strong>
          <span className="badge info">Auto-excludes published titles</span>
        </div>
        <textarea
          className="input brain-textarea"
          rows={3}
          placeholder="Optional niche focus or paste your custom research brief (blank = channel default, e.g. no-equipment calisthenics, flexibility & mobility)..."
          value={focusHint}
          onChange={(e) => setFocusHint(e.target.value)}
        />
        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--text-muted)", cursor: "pointer", alignSelf: "flex-start" }}>
          <input
            type="checkbox"
            checked={rawCustomPrompt}
            onChange={(e) => setRawCustomPrompt(e.target.checked)}
          />
          Raw Custom Prompt (skip Brain wrapper)
        </label>
        <div className="btn-row" style={{ flexWrap: "wrap", gap: 6 }}>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("s1-build");
              try {
                const s = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/gemini-prompt`, "POST", {
                  focus_hint: focusHint.trim(),
                  raw_custom_prompt: rawCustomPrompt,
                });
                await loadSessions();
                setActiveId(s.id);
                setGeminiJsonInput("");
                setChatgptJsonInput("");
                onNotice("ok", `Created Research Session #${s.id} — click Run in Gemini or Run Gemini → ChatGPT!`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            Build Gemini Prompt
          </button>
          <button
            className="btn primary sm"
            disabled={busy !== null}
            title="Automatically runs Stage 1 in Gemini, copies output into Stage 2 ChatGPT Validator, and brings back REVIEW_ONLY results"
            onClick={async () => {
              setBusy("chained");
              try {
                onNotice("info", "Step 1/2: Pushing research prompt to Gemini browser...");
                const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/run-chained`, "POST", {
                  session_id: active?.id ?? null,
                  focus_hint: focusHint.trim(),
                  raw_custom_prompt: rawCustomPrompt,
                });
                const sess = res.session;
                await loadSessions();
                if (sess?.id) {
                  setActiveId(sess.id);
                  setGeminiJsonInput(sess.gemini_raw_json || "");
                  setChatgptJsonInput(sess.chatgpt_raw_json || "");
                }
                if (res.status === "SUCCEEDED") {
                  onNotice("ok", "Done! Gemini → ChatGPT validation saved as REVIEW_ONLY below.");
                } else {
                  onNotice("warn", `${res.pause_reason || res.status}: ${res.message}`);
                }
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <Play size={11} /> {busy === "chained" ? "Running Gemini → ChatGPT..." : "Run Gemini → Auto-Validate in ChatGPT"}
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("s1-run");
              try {
                onNotice("info", "Pushing Stage 1 prompt to Gemini browser...");
                const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/run-gemini`, "POST", {
                  session_id: active?.id ?? null,
                  focus_hint: focusHint.trim(),
                  raw_custom_prompt: rawCustomPrompt,
                });
                const sess = res.session;
                await loadSessions();
                if (sess?.id) {
                  setActiveId(sess.id);
                  setGeminiJsonInput(sess.gemini_raw_json || "");
                }
                onNotice(res.status === "SUCCEEDED" ? "ok" : "warn", res.message);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <Play size={11} /> {busy === "s1-run" ? "Running Gemini..." : "Run in Gemini"}
          </button>
          <button className="btn ghost sm" disabled={busy !== null} onClick={() => void handleExtractTab("gemini")}>
            <RefreshCw size={11} /> Extract Gemini Tab
          </button>
          {active?.gemini_prompt && (
            <button className="btn ghost sm" onClick={() => void copyText("Gemini Stage 1 prompt", active.gemini_prompt)}>
              <Copy size={11} /> Copy Prompt
            </button>
          )}
          {busy && ["s1-run", "s2-run", "chained"].includes(busy) && (
            <button className="btn danger sm" onClick={() => void handleStopRun()}>
              <Square size={11} /> Stop
            </button>
          )}
        </div>
        {runStatus && busy && ["s1-run", "s2-run", "chained"].includes(busy) && (
          <div className="banner info" style={{ padding: "6px 10px", fontSize: 11.5 }}>
            <strong>{runStatus.phase || "running"} • {runStatus.elapsed_sec ?? 0}s:</strong> {runStatus.message || "Waiting for browser response..."}
          </div>
        )}
        {active?.gemini_prompt && (
          <textarea className="input mono" rows={3} readOnly value={active.gemini_prompt} style={{ fontSize: 10.5 }} />
        )}
        <textarea
          className="input mono"
          rows={3}
          placeholder="Gemini's Stage 1 research JSON (auto-filled after Run in Gemini, or paste manually)..."
          value={geminiJsonInput}
          onChange={(e) => setGeminiJsonInput(e.target.value)}
          style={{ fontSize: 11 }}
        />
        <div className="btn-row">
          <button
            className="btn primary sm"
            disabled={busy !== null || !geminiJsonInput.trim()}
            onClick={async () => {
              setBusy("s1-save");
              try {
                const s = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/save-gemini`, "POST", {
                  session_id: active?.id ?? null,
                  focus_hint: focusHint.trim(),
                  raw_custom_prompt: rawCustomPrompt,
                  raw_json: geminiJsonInput.trim(),
                });
                await loadSessions();
                setActiveId(s.id);
                onNotice("ok", `Saved Gemini JSON and built Stage 2 ChatGPT Validator Prompt!`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <ArrowRight size={11} /> Build ChatGPT Validator from Gemini JSON
          </button>
        </div>
      </div>

      {/* Stage 2: ChatGPT Validation */}
      {active?.chatgpt_prompt && (
        <div className="session-card" style={{ gap: 6 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
            <strong style={{ fontSize: 12.5 }}>Stage 2 — Independent Feasibility &amp; Brand Validation (ChatGPT)</strong>
            <div className="btn-row" style={{ flexWrap: "wrap" }}>
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("s2-run");
                  try {
                    onNotice("info", "Pushing Stage 2 validator prompt to ChatGPT browser...");
                    const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/${active.id}/run-chatgpt`, "POST", {});
                    await loadSessions();
                    if (res.session?.chatgpt_raw_json) setChatgptJsonInput(res.session.chatgpt_raw_json);
                    onNotice(res.status === "SUCCEEDED" ? "ok" : "warn", res.message);
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Play size={11} /> {busy === "s2-run" ? "Running ChatGPT..." : "Run in ChatGPT"}
              </button>
              <button className="btn ghost sm" disabled={busy !== null} onClick={() => void handleExtractTab("chatgpt")}>
                <RefreshCw size={11} /> Extract ChatGPT Tab
              </button>
              <button className="btn ghost sm" onClick={() => void copyText("ChatGPT Validator prompt", active.chatgpt_prompt)}>
                <Copy size={11} /> Copy Validator Prompt
              </button>
            </div>
          </div>
          <textarea className="input mono" rows={3} readOnly value={active.chatgpt_prompt} style={{ fontSize: 10.5 }} />
          <textarea
            className="input mono"
            rows={3}
            placeholder="ChatGPT's validated JSON output (auto-filled after Run in ChatGPT, or paste manually)..."
            value={chatgptJsonInput}
            onChange={(e) => setChatgptJsonInput(e.target.value)}
            style={{ fontSize: 11 }}
          />
          <button
            className="btn primary sm"
            disabled={busy !== null || !chatgptJsonInput.trim()}
            onClick={async () => {
              setBusy("s2-save");
              try {
                await apiSend(`/api/brain/channels/${channelId}/research-sessions/${active.id}/save-chatgpt`, "POST", {
                  raw_json: chatgptJsonInput.trim(),
                });
                await loadSessions();
                onNotice("ok", "Saved Stage 2 ChatGPT validation as REVIEW_ONLY (Channel Brain untouched).");
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <Check size={11} /> Save Validated JSON (Review Only)
          </button>
        </div>
      )}

      {/* Stage 3: Side-by-Side Selective Ingestion */}
      {active && (valPatterns.length > 0 || valTopics.length > 0) && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))", gap: 10 }}>
          <div className="session-card" style={{ gap: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
              <strong style={{ fontSize: 12.5 }}>Validated Patterns ({valPatterns.length})</strong>
              <span className="badge warn">{active.push_status || "REVIEW_ONLY"}</span>
            </div>
            {valPatterns.map((p, idx) => {
              const k = `${active.id}_${p.id || idx}`;
              const verdictTone = p.verdict === "APPROVE" ? "ok" : p.verdict === "REJECT" ? "error" : "warn";
              return (
                <label key={k} className="session-card" style={{ flexDirection: "row", gap: 8, alignItems: "flex-start", cursor: "pointer", padding: 8 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(selectedPatterns[k])}
                    onChange={(e) => setSelectedPatterns((prev) => ({ ...prev, [k]: e.target.checked }))}
                  />
                  <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                    <div className="btn-row" style={{ flexWrap: "wrap" }}>
                      <span className={`badge ${verdictTone}`}>{p.verdict || "MODIFY"}</span>
                      <span className="badge info tabular">Retention: {p.retention_score ?? "?"}/10</span>
                      <span className="badge">Flow: {p.flow_render_feasibility || "medium"}</span>
                    </div>
                    <span style={{ fontSize: 12 }}>{p.text}</span>
                    {p.reason && <span className="muted" style={{ fontSize: 11 }}>{p.reason}</span>}
                  </div>
                </label>
              );
            })}
            <button
              className="btn primary sm"
              disabled={busy !== null || chosenPatterns.length === 0}
              onClick={async () => {
                setBusy("s3-push");
                try {
                  const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/${active.id}/push-selected`, "POST", {
                    selected_patterns: chosenPatterns,
                  });
                  setSelectedPatterns({});
                  await loadSessions();
                  onNotice("ok", `Pushed ${res.added_count} selected pattern(s) into Channel Brain.`);
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <Brain size={12} /> Push Selected to Brain ({chosenPatterns.length})
            </button>
          </div>

          <div className="session-card" style={{ gap: 6 }}>
            <strong style={{ fontSize: 12.5 }}>Validated Topics ({valTopics.length})</strong>
            {valTopics.map((tp, idx) => {
              const verdictTone = tp.verdict === "APPROVE" ? "ok" : tp.verdict === "REJECT" ? "error" : "warn";
              return (
                <div key={idx} className="session-card" style={{ gap: 4, padding: 8 }}>
                  <div className="btn-row" style={{ flexWrap: "wrap" }}>
                    <strong style={{ fontSize: 12.5 }}>{tp.title}</strong>
                    <span className={`badge ${verdictTone}`}>{tp.verdict || "MODIFY"}</span>
                    <span className="badge info tabular">Retention: {tp.retention_score ?? "?"}/10</span>
                    <span className="badge">Flow: {tp.flow_render_feasibility || "medium"}</span>
                  </div>
                  {tp.hook_visual && <div className="secondary" style={{ fontSize: 11 }}><strong>Hook:</strong> {tp.hook_visual}</div>}
                  {tp.elevated_music_arc && <div className="muted" style={{ fontSize: 11 }}><strong>Music Arc:</strong> {tp.elevated_music_arc}</div>}
                  {tp.verdict !== "REJECT" ? (
                    <button
                      className="btn primary sm"
                      disabled={busy !== null}
                      style={{ alignSelf: "flex-start", marginTop: 3 }}
                      onClick={async () => {
                        setBusy(`s3-promo-${idx}`);
                        try {
                          const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-sessions/${active.id}/promote-topic`, "POST", {
                            topic_index: idx,
                          });
                          onNotice("ok", `Promoted '${res.project_title}' → Project #${res.project_id} (pre-filled hooks, camera plan, music arc & SEO)!`);
                          await loadSessions();
                          if (onAfterPromote) await onAfterPromote(res.project_id);
                        } catch (err) {
                          onNotice("error", err instanceof Error ? err.message : String(err));
                        } finally {
                          setBusy(null);
                        }
                      }}
                    >
                      <Rocket size={11} /> Promote Validated Topic to Project
                    </button>
                  ) : (
                    <span className="muted" style={{ fontSize: 11 }}>Filtered out: {tp.filtered_out_reason || "low feasibility / off-brand"}</span>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
