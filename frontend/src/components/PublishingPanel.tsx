import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Copy, Download, ExternalLink, Image as ImageIcon, Lock, Play, ShieldCheck, Trash2, Upload } from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function ChannelIdentityPanel() {
  const [data, setData] = useState<any>(null);

  useEffect(() => {
    void apiGet<any>("/api/publishing/identity-directions").then(setData).catch(() => {});
  }, []);

  if (!data) return null;

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-header" style={{ marginBottom: 0 }}>
        <div>
          <h3>YouTube Channel Identity Directions (Choose Before Editing Account)</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>{data.note}</div>
        </div>
        <span className="badge">{data.niche}</span>
      </div>

      <div className="grid-3">
        {(data.directions || []).map((d: any) => (
          <div
            key={d.id}
            className="session-card"
            style={d.recommended ? { borderColor: "var(--ice-blue)" } : undefined}
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: 6, flexWrap: "wrap" }}>
              <strong style={{ color: "var(--ivory)", fontSize: 13 }}>{d.label}</strong>
              {d.recommended && <span className="badge info">Recommended</span>}
            </div>
            <div style={{ fontSize: 12 }}><strong>Names:</strong> {d.name_ideas.join(" • ")}</div>
            <div className="mono muted" style={{ fontSize: 11 }}>{d.handle_ideas.join("  ")}</div>
            <div className="secondary" style={{ fontSize: 12 }}>{d.audience_positioning}</div>
            <div className="muted" style={{ fontSize: 11.5 }}><strong>Tone:</strong> {d.tone_of_voice}</div>
            <div className="muted" style={{ fontSize: 11.5 }}><strong>Pillars:</strong> {d.content_pillars.join(", ")}</div>
            <div className="muted" style={{ fontSize: 11.5 }}><strong>Banner:</strong> {d.banner_concept}</div>
            <div className="muted" style={{ fontSize: 11.5 }}><strong>Avatar:</strong> {d.profile_image_concept}</div>
            <div className="muted" style={{ fontSize: 11.5 }}><strong>Sample titles:</strong> {d.example_titles.join(" | ")}</div>
          </div>
        ))}
      </div>

      <div className="guide-step">
        <strong>Channel Setup Checklist (Manual-Approved Inside Linked YT Account)</strong>
        <ol>
          {(data.setup_checklist || []).map((step: string, i: number) => (
            <li key={i}>{step}</li>
          ))}
        </ol>
      </div>
    </div>
  );
}

export function PublishingPanel({
  project,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [state, setState] = useState<any>(null);
  const [title, setTitle] = useState("");
  const [desc, setDesc] = useState("");
  const [tags, setTags] = useState("");
  const [playlist, setPlaylist] = useState("");
  const [audience, setAudience] = useState("not_made_for_kids");
  const [visibility, setVisibility] = useState("private");
  const [seoPrompt, setSeoPrompt] = useState("");
  const [seoService, setSeoService] = useState<"chatgpt" | "gemini" | "claude">("chatgpt");
  const [seoJsonInput, setSeoJsonInput] = useState("");
  const [thumbPrompt, setThumbPrompt] = useState("");
  const [thumbConcept, setThumbConcept] = useState("");
  const [confirmCheck, setConfirmCheck] = useState(false);
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [thumbNonce, setThumbNonce] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);

  const applyPublishingState = useCallback((s: any) => {
    setState(s);
    setTitle(s.title || "");
    setDesc(s.description || "");
    setTags((s.tags || []).join(", "));
    setPlaylist(s.playlist || "");
    setAudience(s.audience_declaration || "not_made_for_kids");
    setVisibility(s.visibility || "private");
    if (s.thumbnail_prompt) setThumbPrompt(s.thumbnail_prompt);
    if (s.thumbnail_concept) setThumbConcept(s.thumbnail_concept);
  }, []);

  const loadState = useCallback(async () => {
    try {
      const s = await apiGet<any>(`/api/publishing/projects/${project.id}`);
      applyPublishingState(s);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [applyPublishingState, onNotice, project.id]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  const saveMeta = async () => {
    setBusy("save");
    try {
      await apiSend(`/api/publishing/projects/${project.id}`, "PUT", {
        title,
        description: desc,
        tags: tags.split(",").map((t) => t.trim()).filter(Boolean),
        playlist,
        audience_declaration: audience,
        visibility,
      });
      onNotice("ok", "Saved YouTube metadata.");
      await loadState();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const uploadThumb = async (file: File) => {
    setBusy("thumb");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/publishing/projects/${project.id}/upload-thumbnail`, { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      onNotice("ok", "Uploaded thumbnail image.");
      await loadState();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>YouTube Publishing Workbench</h3>
            <div className="muted" style={{ fontSize: 11.5 }}>
              Linked YT account:{" "}
              <strong style={{ color: state?.linked_account_key ? "var(--ice-blue)" : "var(--warning)" }}>
                {state?.linked_account_key || "Not linked (set in Settings → Channels)"}
              </strong>
            </div>
          </div>
          <div className="btn-row">
            <StatusBadge status={state?.visibility || "private"} />
            <StatusBadge status={state?.seo_approved ? "APPROVED" : "PENDING"} label={state?.seo_approved ? "SEO Approved" : "SEO Pending"} />
            <StatusBadge status={state?.public_publish_approved ? "APPROVED" : "BLOCKED"} label={state?.public_publish_approved ? "Public Approved" : "Public Locked"} />
          </div>
        </div>

        <div className="btn-row" style={{ marginBottom: 10 }}>
          <select
            className="input"
            style={{ width: 130 }}
            value={seoService}
            onChange={(e) => setSeoService(e.target.value as "chatgpt" | "gemini" | "claude")}
          >
            <option value="chatgpt">ChatGPT</option>
            <option value="gemini">Gemini</option>
            <option value="claude">Claude</option>
          </select>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              const res = await apiSend<{ prompt: string }>(`/api/publishing/projects/${project.id}/seo-prompt`, "POST");
              setSeoPrompt(res.prompt);
              onNotice("ok", `Built SEO + Thumbnail prompt for ${seoService}.`);
            }}
          >
            Build SEO Prompt
          </button>
          {seoPrompt && (
            <>
              <button
                className="btn sm"
                onClick={async () => {
                  try { await navigator.clipboard.writeText(seoPrompt); onNotice("ok", "Copied SEO prompt."); }
                  catch { onNotice("warn", "Copy manually below."); }
                }}
              >
                <Copy size={12} /> Copy Prompt
              </button>
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("seo-run");
                  try {
                    onNotice("info", `Sending SEO + Thumbnail prompt to ${seoService} browser...`);
                    const res = await apiSend<any>("/api/intelligence/browser-run", "POST", {
                      service_key: seoService,
                      prompt_text: seoPrompt,
                      project_id: project.id,
                      stage: "seo",
                    });
                    if (res.status === "SUCCEEDED") {
                      const raw = String(res.data?.response_text || "");
                      setSeoJsonInput(raw);
                      try {
                        const updated = await apiSend<any>(`/api/publishing/projects/${project.id}/import-seo`, "POST", {
                          raw_json: raw,
                        });
                        applyPublishingState(updated);
                        onNotice("ok", `Imported Title, Description, Tags & Thumbnail Prompt from ${seoService}!`);
                      } catch {
                        onNotice("warn", "Extracted reply into JSON box below — check & click Apply SEO JSON.");
                      }
                    } else {
                      onNotice("warn", `${res.pause_reason}: ${res.message}`);
                    }
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Play size={12} /> {busy === "seo-run" ? "Running..." : `Run in ${seoService === "chatgpt" ? "ChatGPT" : seoService === "gemini" ? "Gemini" : "Claude"}`}
              </button>
            </>
          )}
          <button
            className="btn sm"
            disabled={busy !== null}
            title="Extract finished SEO JSON from the open agent tab without spending new tokens"
            onClick={async () => {
              setBusy("seo-extract");
              try {
                const res = await apiSend<any>("/api/intelligence/extract-active", "POST", {
                  service_key: seoService,
                  project_id: project.id,
                });
                if (res.status === "SUCCEEDED") {
                  const raw = String(res.data?.response_text || "");
                  setSeoJsonInput(raw);
                  const updated = await apiSend<any>(`/api/publishing/projects/${project.id}/import-seo`, "POST", {
                    raw_json: raw,
                  });
                  applyPublishingState(updated);
                  onNotice("ok", `Extracted & applied SEO + Thumbnail Prompt from ${seoService}!`);
                } else {
                  onNotice("warn", `${res.pause_reason}: ${res.message}`);
                }
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            Extract Tab (0 Tokens)
          </button>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Upload size={12} /> {busy === "thumb" ? "Uploading..." : "Upload Thumbnail"}
            <input type="file" hidden accept=".png,.jpg,.jpeg,.webp" onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadThumb(f); }} />
          </label>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("thumb-chatgpt");
              try {
                const res = await apiSend<any>(`/api/packets/projects/${project.id}/thumbnail-chatgpt`, "POST", {
                  custom_prompt: thumbPrompt.trim() || undefined,
                  attach_approved_ref: true,
                });
                onNotice("ok", `Routed to ChatGPT (0 Flow credits): ${res.message}`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            {busy === "thumb-chatgpt" ? "Opening ChatGPT..." : "ChatGPT Thumbnail (0 cr)"}
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("gen-thumb");
              try {
                const res = await apiSend<any>(`/api/publishing/projects/${project.id}/generate-thumbnail`, "POST");
                setThumbNonce((n) => n + 1);
                onNotice(
                  "ok",
                  `Generated draft thumbnail (${res.width}×${res.height}${res.used_logo ? ", with logo" : ""}).`
                );
                await loadState();
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            {busy === "gen-thumb" ? "Generating..." : "Auto-Generate Thumbnail Draft"}
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("attr");
              try {
                const res = await apiSend<any>(`/api/publishing/projects/${project.id}/append-attribution`, "POST");
                setDesc(res.description || "");
                onNotice(
                  res.appended ? "ok" : "info",
                  res.appended
                    ? `Appended disclaimer + ${res.credits_count} clip/stock credit(s). Verify rights before publishing.`
                    : "Disclaimer & attribution block is already present in description."
                );
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            Insert Disclaimer &amp; Credits{state?.available_attributions ? ` (${state.available_attributions})` : ""}
          </button>
          <button
            className="btn sm"
            onClick={async () => {
              const res = await apiSend<{ md_path: string }>(`/api/publishing/projects/${project.id}/export-upload-pack`, "POST");
              onNotice("ok", `Exported upload pack → ${res.md_path}`);
            }}
          >
            <Download size={12} /> Export Upload Pack
          </button>
          <button
            className="btn primary sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("draft");
              try {
                const res = await apiSend<any>(`/api/publishing/projects/${project.id}/prepare-draft-upload`, "POST");
                onNotice("info", res.message);
                await loadState();
                await onRefresh();
              } catch (err) {
                onNotice("warn", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <ExternalLink size={12} /> Prepare Private Draft in Studio
          </button>
        </div>

        {seoPrompt && <textarea className="input mono" rows={5} value={seoPrompt} onChange={(e) => setSeoPrompt(e.target.value)} style={{ marginBottom: 8 }} />}

        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 10 }}>
          <textarea
            className="input mono"
            rows={3}
            placeholder="Paste SEO JSON output here (or auto-filled from Run / Extract Tab) to populate Title, Description, Tags, Playlist & Thumbnail Prompt..."
            value={seoJsonInput}
            onChange={(e) => setSeoJsonInput(e.target.value)}
          />
          {seoJsonInput.trim() && (
            <div className="btn-row">
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("seo-import");
                  try {
                    const updated = await apiSend<any>(`/api/publishing/projects/${project.id}/import-seo`, "POST", {
                      raw_json: seoJsonInput,
                    });
                    applyPublishingState(updated);
                    onNotice("ok", "Applied SEO metadata + Thumbnail Prompt to Publishing fields.");
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                Apply SEO JSON to Fields
              </button>
            </div>
          )}
        </div>

        <div className="form-grid">
          <input className="input" placeholder="Video title" value={title} onChange={(e) => setTitle(e.target.value)} />
          <input className="input" placeholder="Playlist (optional)" value={playlist} onChange={(e) => setPlaylist(e.target.value)} />
          <select className="input" value={audience} onChange={(e) => setAudience(e.target.value)}>
            <option value="not_made_for_kids">Not made for kids</option>
            <option value="made_for_kids">Made for kids</option>
          </select>
          <select className="input" value={visibility} onChange={(e) => setVisibility(e.target.value)}>
            <option value="private">Private (Safe Default)</option>
            <option value="unlisted">Unlisted</option>
            <option value="scheduled">Scheduled</option>
            <option value="public" disabled={!state?.public_publish_approved}>Public (Requires Gate Below)</option>
          </select>
        </div>
        <textarea className="input" rows={3} placeholder="Description..." value={desc} onChange={(e) => setDesc(e.target.value)} style={{ marginBottom: 8 }} />
        <input className="input" placeholder="Tags (comma-separated)" value={tags} onChange={(e) => setTags(e.target.value)} style={{ marginBottom: 10 }} />

        <div className="btn-row">
          <button className="btn sm" disabled={busy !== null} onClick={() => void saveMeta()}>Save Metadata</button>
          <button
            className="btn primary sm"
            disabled={busy !== null}
            onClick={async () => {
              try {
                await apiSend(`/api/publishing/projects/${project.id}/approve-seo`, "POST");
                onNotice("ok", "SEO package approved (visibility locked to Private).");
                await loadState();
                await onRefresh();
              } catch (err) {
                onNotice("warn", err instanceof Error ? err.message : String(err));
              }
            }}
          >
            <CheckCircle2 size={12} /> Approve SEO Package → UPLOAD_READY
          </button>
        </div>

        {/* Thumbnail Prompt Workshop right inside Publishing */}
        <div className="session-card" style={{ marginTop: 12, gap: 8 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
            <strong style={{ color: "var(--ivory)", fontSize: 13 }}>
              <ImageIcon size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Thumbnail Prompt (Google Flow / Nano Banana)
            </strong>
            <div className="btn-row">
              {thumbPrompt && (
                <button
                  className="btn sm"
                  onClick={async () => {
                    try { await navigator.clipboard.writeText(thumbPrompt); onNotice("ok", "Copied thumbnail prompt."); }
                    catch { onNotice("warn", "Copy manually below."); }
                  }}
                >
                  <Copy size={11} /> Copy Thumbnail Prompt
                </button>
              )}
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("thumb-flow");
                  try {
                    const usePrompt = thumbPrompt.trim() || title.trim() || project.title;
                    if (usePrompt) {
                      try { await navigator.clipboard.writeText(usePrompt); } catch { /* ignore */ }
                    }
                    const res = await apiSend<any>("/api/image-gen/prepare", "POST", {
                      engine_key: "google_flow_image",
                      prompt_text: usePrompt,
                      project_id: project.id,
                      stage: "thumbnail",
                    });
                    onNotice(res.pause_reason === "READY_TO_GENERATE" ? "ok" : "warn", res.message);
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <ExternalLink size={11} /> {busy === "thumb-flow" ? "Opening..." : "Send to Google Flow (Images)"}
              </button>
              <button
                className="btn sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("thumb-nano");
                  try {
                    const usePrompt = thumbPrompt.trim() || title.trim() || project.title;
                    if (usePrompt) {
                      try { await navigator.clipboard.writeText(usePrompt); } catch { /* ignore */ }
                    }
                    const res = await apiSend<any>("/api/image-gen/prepare", "POST", {
                      engine_key: "nano_banana_gemini",
                      prompt_text: usePrompt,
                      project_id: project.id,
                      stage: "thumbnail",
                    });
                    onNotice(res.pause_reason === "READY_TO_GENERATE" ? "ok" : "warn", res.message);
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <ExternalLink size={11} /> Send to Nano Banana
              </button>
            </div>
          </div>
          {thumbConcept && (
            <div className="muted" style={{ fontSize: 11.5 }}>
              <strong>Concept:</strong> {thumbConcept}
            </div>
          )}
          <textarea
            className="input mono"
            rows={2}
            placeholder="Thumbnail prompt (auto-filled when you run/apply SEO JSON, or write your own)..."
            value={thumbPrompt}
            onChange={(e) => setThumbPrompt(e.target.value)}
          />
        </div>

        {state?.thumbnail_path && (
          <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 6, alignItems: "flex-start" }}>
            <div className="muted" style={{ fontSize: 11 }}>Thumbnail preview:</div>
            <img
              src={`/api/publishing/projects/${project.id}/thumbnail?v=${thumbNonce}`}
              alt="Video thumbnail preview"
              style={{ maxWidth: 260, borderRadius: "var(--r-md)", border: "1px solid var(--steel)" }}
            />
            <button
              className="btn danger sm"
              disabled={busy !== null}
              onClick={async () => {
                setBusy("del-thumb");
                try {
                  await apiSend(`/api/publishing/projects/${project.id}/thumbnail`, "DELETE");
                  setThumbNonce(Date.now());
                  onNotice("info", "Deleted thumbnail image — upload the right one whenever ready.");
                  await loadState();
                  await onRefresh();
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <Trash2 size={12} /> {busy === "del-thumb" ? "Deleting..." : "Delete Thumbnail"}
            </button>
          </div>
        )}
      </div>

      {/* Explicit Public Publish Safety Gate */}
      <div className="approval-card">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {state?.public_publish_approved ? <ShieldCheck size={16} color="var(--success)" /> : <Lock size={16} color="var(--warning)" />}
          <strong style={{ color: "var(--ivory)" }}>Mandatory Public Publish Gate</strong>
        </div>
        {["PUBLISHED", "ANALYTICS_MONITORING", "LEARNING_COMPLETE"].includes(project.stage) || state?.public_publish_approved ? (
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
            <div className="secondary" style={{ fontSize: 12 }}>
              Consent signed ({project.stage}). Open your linked YouTube Studio account below to attach &amp; publish (final YouTube Publish click stays with you).
            </div>
            <div className="btn-row">
              <span className="badge ok">✓ Public Approved ({project.stage})</span>
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("studio-open");
                  try {
                    const res = await apiSend<any>(`/api/publishing/projects/${project.id}/prepare-draft-upload`, "POST", {});
                    onNotice(res.pause_reason === "READY_TO_PUBLISH_MANUALLY" || res.status === "SUCCEEDED" ? "ok" : "warn", res.message);
                    await loadState();
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <ExternalLink size={12} /> {busy === "studio-open" ? "Opening Studio..." : "Open & Upload in YouTube Studio"}
              </button>
              {["PUBLISHED", "ANALYTICS_MONITORING"].includes(project.stage) && (
                <button
                  className="btn sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("revert-pub");
                    try {
                      await apiSend(`/api/publishing/projects/${project.id}/revert-to-upload-ready`, "POST", {});
                      setConfirmCheck(false);
                      setConfirmPhrase("");
                      onNotice("info", "Reverted back to UPLOAD_READY — ready to re-approve & republish.");
                      await loadState();
                      await onRefresh();
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  Revert to UPLOAD_READY
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            <div className="secondary" style={{ fontSize: 12 }}>
              Approving below records consent (<code>UPLOAD_READY → PUBLISHED</code>) <strong>and automatically opens your linked YouTube Studio account</strong> with video, thumbnail, title, description &amp; tags filled in — stopping right before YouTube's final Publish click.
            </div>
            {project.stage !== "UPLOAD_READY" && (
              <div className="badge warn" style={{ alignSelf: "flex-start" }}>
                Waiting for UPLOAD_READY (currently {project.stage}) — complete Gate 2 / Approve SEO Package first.
              </div>
            )}
            <div className="btn-row">
              <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={confirmCheck}
                  disabled={project.stage !== "UPLOAD_READY"}
                  onChange={(e) => setConfirmCheck(e.target.checked)}
                />
                I reviewed the final video, title, description, thumbnail, and audience setting.
              </label>
              <input
                className="input"
                style={{ width: 190, height: 28, fontSize: 12 }}
                placeholder="Type PUBLISH PUBLIC"
                disabled={project.stage !== "UPLOAD_READY"}
                value={confirmPhrase}
                onChange={(e) => setConfirmPhrase(e.target.value)}
              />
              <button
                className="btn danger sm"
                disabled={
                  busy !== null ||
                  project.stage !== "UPLOAD_READY" ||
                  !confirmCheck ||
                  confirmPhrase.trim() !== "PUBLISH PUBLIC"
                }
                onClick={async () => {
                  setBusy("pub-and-open");
                  try {
                    await apiSend(`/api/publishing/projects/${project.id}/approve-public-publish`, "POST", {
                      confirm_public: confirmCheck,
                      confirmation_phrase: confirmPhrase,
                    });
                    onNotice("ok", "Public publishing approved — opening your linked YouTube Studio account...");
                    const studioRes = await apiSend<any>(`/api/publishing/projects/${project.id}/prepare-draft-upload`, "POST", {});
                    onNotice(
                      studioRes.pause_reason === "READY_TO_PUBLISH_MANUALLY" || studioRes.status === "SUCCEEDED" ? "ok" : "warn",
                      studioRes.message,
                    );
                    await loadState();
                    await onRefresh();
                  } catch (err) {
                    onNotice("warn", err instanceof Error ? err.message : String(err));
                    await loadState();
                    await onRefresh();
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                {busy === "pub-and-open" ? "Opening YouTube Studio..." : "Approve Public Publish & Open Studio"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
