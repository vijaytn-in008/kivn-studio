import { useState } from "react";
import { CheckCircle2, Copy, FileBox, Play, Plus, Upload, XCircle } from "lucide-react";
import { apiSend, ProjectItem } from "../api";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

const ASSET_TYPES = [
  { key: "channel_logo", label: "Channel Logo" },
  { key: "intro_card", label: "Intro Card (Image / Video)" },
  { key: "outro_card", label: "Outro / End Card (Image / Video)" },
  { key: "content_delivery", label: "Content Delivery Style" },
  { key: "tone_of_voice", label: "Tone of Voice" },
  { key: "channel_blueprint", label: "Channel Blueprint (Research)" },
  { key: "stock_footage", label: "Stock Footage (B-Roll / Licensed)" },
  { key: "reference_clip", label: "Reference Clip (Movie / Show Excerpt)" },
  { key: "character_profile", label: "Character Profile" },
  { key: "body_proportions", label: "Body Proportions" },
  { key: "clothing", label: "Clothing" },
  { key: "environment", label: "Environment" },
  { key: "lighting", label: "Lighting" },
  { key: "art_direction", label: "Art Direction" },
  { key: "recurring_props", label: "Recurring Props" },
  { key: "visual_identity", label: "Channel Visual Identity" },
  { key: "reference_image", label: "Reference Image" },
  { key: "supporting_image", label: "Supporting Image" },
  { key: "scene_reference", label: "Captured Scene Still Frame" },
];

function isImagePath(path: string): boolean {
  return /\.(png|jpg|jpeg|webp|gif)$/i.test(path || "");
}

function isVideoPath(path: string): boolean {
  return /\.(mp4|mov|webm)$/i.test(path || "");
}

function isBlueprintType(assetType: string): boolean {
  return ["content_delivery", "tone_of_voice", "channel_blueprint"].includes(assetType || "");
}

export function VisualDirectorPanel({
  project,
  scenes,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  scenes: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [styleOverride, setStyleOverride] = useState("");
  const [prompt, setPrompt] = useState("");
  const [rawJson, setRawJson] = useState("");
  const [sceneNum, setSceneNum] = useState((scenes.length || 0) + 1);
  const [duration, setDuration] = useState(5);
  const [subject, setSubject] = useState("");
  const [camera, setCamera] = useState("");
  const [flowPrompt, setFlowPrompt] = useState("");
  const [busy, setBusy] = useState(false);

  const buildPrompt = async () => {
    setBusy(true);
    try {
      const res = await apiSend<{ prompt: string; reference_count: number }>("/api/visual/director/prompt", "POST", {
        project_id: project.id,
        style_override: styleOverride,
      });
      setPrompt(res.prompt);
      onNotice("ok", `Built Visual Director prompt injecting ${res.reference_count} reusable reference(s).`);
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
      onNotice("info", "Running Visual Director prompt in ChatGPT browser...");
      const res = await apiSend<any>("/api/intelligence/browser-run", "POST", {
        service_key: "chatgpt",
        prompt_text: prompt,
        project_id: project.id,
        stage: "visual",
      });
      if (res.status === "SUCCEEDED") {
        setRawJson(String(res.data?.response_text || ""));
        onNotice("ok", "Extracted shot list from ChatGPT! Click Import Shot List.");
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

  const importPlan = async () => {
    if (!rawJson.trim()) return;
    setBusy(true);
    try {
      const res = await apiSend<any>("/api/visual/director/import", "POST", {
        project_id: project.id,
        raw_json: rawJson,
      });
      setRawJson("");
      onNotice("ok", `Imported ${res.imported_count} scene(s) → saved ${res.artifact_path}`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const saveManualScene = async () => {
    if (!subject.trim() && !flowPrompt.trim()) return;
    setBusy(true);
    try {
      await apiSend("/api/visual/scenes", "POST", {
        project_id: project.id,
        scene_number: sceneNum,
        duration_sec: duration,
        subject,
        camera_angle: camera,
        flow_prompt: flowPrompt,
      });
      setSceneNum((n) => n + 1);
      setSubject(""); setCamera(""); setFlowPrompt("");
      onNotice("ok", "Scene saved to visual plan.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel">
        <div className="panel-header">
          <h3>Visual Director (Consistent Character & Shot List Builder)</h3>
          <span className="badge info">Injects Reusable References</span>
        </div>
        <div className="btn-row" style={{ marginBottom: 8 }}>
          <input
            className="input"
            style={{ maxWidth: 420 }}
            placeholder="Optional visual style override..."
            value={styleOverride}
            onChange={(e) => setStyleOverride(e.target.value)}
          />
          <button className="btn primary sm" disabled={busy} onClick={() => void buildPrompt()}>
            Build Shot-List Prompt
          </button>
          {prompt && (
            <>
              <button
                className="btn sm"
                onClick={async () => {
                  try { await navigator.clipboard.writeText(prompt); onNotice("ok", "Copied Visual Director prompt."); }
                  catch { onNotice("warn", "Copy manually from box below."); }
                }}
              >
                <Copy size={12} /> Copy
              </button>
              <button className="btn sm" disabled={busy} onClick={() => void runInChatGPT()}>
                <Play size={12} /> Run in ChatGPT Browser
              </button>
            </>
          )}
        </div>
        {prompt && <textarea className="input mono" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} style={{ marginBottom: 8 }} />}
        <textarea
          className="input mono"
          rows={4}
          placeholder="Paste Visual Director JSON shot list here (auto-saves scenes & visual_plan.md artifact)..."
          value={rawJson}
          onChange={(e) => setRawJson(e.target.value)}
          style={{ marginBottom: 8 }}
        />
        <button className="btn primary sm" disabled={busy || !rawJson.trim()} onClick={() => void importPlan()}>
          Import Shot List
        </button>
      </div>

      <div className="panel">
        <div className="panel-header"><h3>Add / Update Single Scene</h3></div>
        <div className="form-grid">
          <input className="input" type="number" min={1} value={sceneNum} onChange={(e) => setSceneNum(Number(e.target.value) || 1)} placeholder="Scene #" />
          <input className="input" type="number" min={1} step={0.5} value={duration} onChange={(e) => setDuration(Number(e.target.value) || 5)} placeholder="Duration (s)" />
          <input className="input" value={camera} onChange={(e) => setCamera(e.target.value)} placeholder="Camera angle" />
          <input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="Subject & character description" />
        </div>
        <textarea className="input" rows={2} value={flowPrompt} onChange={(e) => setFlowPrompt(e.target.value)} placeholder="Google Flow prompt for this scene..." style={{ marginBottom: 8 }} />
        <button className="btn sm" disabled={busy} onClick={() => void saveManualScene()}><Plus size={12} /> Save Scene</button>
      </div>

      <div className="panel">
        <div className="panel-header"><h3>Scene Breakdown ({scenes.length})</h3></div>
        {scenes.length === 0 ? (
          <EmptyState message="No scenes planned yet. Build a shot-list prompt or add a scene above." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>#</th><th>Dur</th><th>Subject & Movement</th><th>Camera / Light</th><th>Google Flow Prompt</th><th>Status</th></tr></thead>
              <tbody>
                {scenes.map((sc) => (
                  <tr key={sc.id}>
                    <td className="tabular">{sc.scene_number}</td>
                    <td className="tabular">{sc.duration_sec}s</td>
                    <td><strong>{sc.subject || "—"}</strong><div className="muted" style={{ fontSize: 11 }}>{sc.subject_movement}</div></td>
                    <td className="muted">{sc.camera_angle} {sc.camera_movement ? `/ ${sc.camera_movement}` : ""}<div style={{ fontSize: 11 }}>{sc.lighting}</div></td>
                    <td className="secondary" style={{ maxWidth: 320 }}>{sc.flow_prompt || "—"}</td>
                    <td><StatusBadge status={sc.status} /></td>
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

export function AssetsLibraryPanel({
  channelId,
  channels,
  projectId,
  assets,
  onRefresh,
  onNotice,
}: {
  channelId: number | null;
  channels?: any[];
  projectId?: number | null;
  assets: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [name, setName] = useState("");
  const [assetType, setAssetType] = useState("channel_logo");
  const [targetChannelId, setTargetChannelId] = useState<string>(channelId ? String(channelId) : "");
  const [desc, setDesc] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [licenseType, setLicenseType] = useState("");
  const [reusable, setReusable] = useState(true);
  const [file, setFile] = useState<File | null>(null);
  const [filterStatus, setFilterStatus] = useState("ALL");
  const [filterChannel, setFilterChannel] = useState("ALL");
  const [summaries, setSummaries] = useState<Record<number, { headline: string; bullets: string[] }>>({});
  const [busy, setBusy] = useState(false);

  const effectiveChannelId = targetChannelId ? Number(targetChannelId) : channelId;
  const filtered = assets.filter((a) => {
    if (filterStatus !== "ALL" && a.approval_status !== filterStatus) return false;
    if (filterChannel !== "ALL" && String(a.channel_id) !== filterChannel) return false;
    return true;
  });

  const summarizeAsset = async (asset: any) => {
    try {
      const res = await apiSend<{ headline: string; bullets: string[] }>("/api/intelligence/summarize", "POST", {
        raw_text: asset.description || "",
      });
      setSummaries((prev) => ({ ...prev, [asset.id]: res }));
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const createProfile = async () => {
    if (!name.trim()) { onNotice("warn", "Enter an asset name."); return; }
    setBusy(true);
    try {
      if (file) {
        const fd = new FormData();
        fd.append("file", file);
        fd.append("name", name.trim());
        fd.append("asset_type", assetType);
        fd.append("description", desc.trim());
        fd.append("reusable", String(reusable));
        if (sourceUrl.trim()) fd.append("source_url", sourceUrl.trim());
        if (licenseType.trim()) fd.append("license_type", licenseType.trim());
        if (effectiveChannelId) fd.append("channel_id", String(effectiveChannelId));
        if (projectId) fd.append("project_id", String(projectId));
        const res = await fetch("/api/visual/assets/upload", { method: "POST", body: fd });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        onNotice("ok", `Uploaded ${data.asset_uid} → ${data.file_path}`);
      } else {
        const res = await apiSend<any>("/api/visual/assets/profile", "POST", {
          channel_id: effectiveChannelId,
          project_id: projectId ?? null,
          asset_type: assetType,
          name: name.trim(),
          description: desc.trim(),
          reusable,
          relations: {
            source_url: sourceUrl.trim(),
            license_type: licenseType.trim(),
          },
        });
        onNotice("ok", `Saved consistency profile ${res.asset_uid}.`);
      }
      setName(""); setDesc(""); setSourceUrl(""); setLicenseType(""); setFile(null);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const decide = async (id: number, status: "APPROVED" | "REJECTED") => {
    try {
      await apiSend(`/api/visual/assets/${id}/decision`, "PUT", { status });
      onNotice(status === "APPROVED" ? "ok" : "warn", `Asset marked ${status}.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  const replaceFile = async (id: number, f: File) => {
    try {
      const fd = new FormData();
      fd.append("file", f);
      const res = await fetch(`/api/visual/assets/${id}/replace`, { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      onNotice("ok", `Replaced asset with new version v${data.version} (resets to PENDING review).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel">
        <div className="panel-header">
          <h3>Add Reference Asset or Visual Consistency Profile</h3>
          <span className="badge">Stored on disk (0700), never in SQLite</span>
        </div>
        <div className="form-grid">
          <input className="input" placeholder="Asset name (e.g. Calkith Logo / Outro Card)" value={name} onChange={(e) => setName(e.target.value)} />
          <select className="input" value={assetType} onChange={(e) => setAssetType(e.target.value)}>
            {ASSET_TYPES.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
          </select>
          {channels && channels.length > 0 && (
            <select className="input" value={targetChannelId || (channelId ? String(channelId) : "")} onChange={(e) => setTargetChannelId(e.target.value)}>
              {channels.map((c) => <option key={c.id} value={String(c.id)}>Channel: {c.name}</option>)}
            </select>
          )}
          <input
            className="input"
            type="file"
            accept=".png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm,.json,.txt,.md"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </div>
        <textarea className="input" rows={2} placeholder="Detailed visual description, content delivery guide, or tone-of-voice rules..." value={desc} onChange={(e) => setDesc(e.target.value)} style={{ marginBottom: 8 }} />
        {(assetType === "stock_footage" || assetType === "reference_clip") && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 8 }}>
            <div className="form-grid">
              <input className="input" placeholder="Source URL (e.g. Pexels, Pixabay, Wikimedia, or clip source)" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} />
              <input className="input" placeholder="License / rights note (e.g. Pexels Free / CC0 / Fair Use Commentary)" value={licenseType} onChange={(e) => setLicenseType(e.target.value)} />
            </div>
            {assetType === "reference_clip" && (
              <div className="banner warn" style={{ padding: "6px 10px", fontSize: 11.5 }}>
                <span>Copyright reminder: keep movie/show excerpts short and transformative (commentary/analysis). A disclaimer helps attribution but does <strong>not</strong> legally guarantee Fair Use or prevent Content ID claims.</span>
              </div>
            )}
          </div>
        )}
        <div className="btn-row">
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, cursor: "pointer" }}>
            <input type="checkbox" checked={reusable} onChange={(e) => setReusable(e.target.checked)} />
            Preserve as reusable across future videos (auto-applied in FFmpeg for approved Logo / Intro / Outro)
          </label>
          <button className="btn primary sm" disabled={busy} onClick={() => void createProfile()}>
            {file ? <><Upload size={12} /> Upload Reference Asset</> : <><Plus size={12} /> Save Consistency Profile</>}
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3>Assets Library ({filtered.length})</h3>
          <div className="btn-row">
            {channels && channels.length > 0 && (
              <select className="input" style={{ width: 190 }} value={filterChannel} onChange={(e) => setFilterChannel(e.target.value)}>
                <option value="ALL">All channels</option>
                {channels.map((c) => <option key={c.id} value={String(c.id)}>{c.name}</option>)}
              </select>
            )}
            <select className="input" style={{ width: 140 }} value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
              <option value="ALL">All statuses</option>
              <option value="APPROVED">APPROVED</option>
              <option value="PENDING">PENDING</option>
              <option value="REJECTED">REJECTED</option>
            </select>
          </div>
        </div>

        {filtered.length === 0 ? (
          <EmptyState message="No assets match this filter." />
        ) : (
          <div className="grid-3">
            {filtered.map((a) => {
              const hasVisual = isImagePath(a.file_path) || isVideoPath(a.file_path);
              const sum = summaries[a.id];
              return (
                <div key={a.id} className="asset-card">
                  <div className="asset-preview-frame" style={hasVisual ? { padding: 0, height: 140, overflow: "hidden" } : undefined}>
                    {isImagePath(a.file_path) ? (
                      <img
                        src={`/api/visual/assets/${a.id}/file`}
                        alt={a.name}
                        style={{ width: "100%", height: "100%", objectFit: "cover" }}
                      />
                    ) : isVideoPath(a.file_path) ? (
                      <video
                        controls
                        src={`/api/visual/assets/${a.id}/file`}
                        style={{ width: "100%", height: "100%", objectFit: "cover", background: "var(--obsidian)" }}
                      />
                    ) : (
                      <>
                        <FileBox size={22} strokeWidth={1.5} />
                        <StatusBadge status={a.approval_status} />
                      </>
                    )}
                  </div>
                  <div className="asset-card-body">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                      <span className="mono muted" style={{ fontSize: 10.5 }}>{a.asset_uid} • v{a.version}</span>
                      {hasVisual && <StatusBadge status={a.approval_status} />}
                    </div>
                    <strong style={{ fontSize: 13, color: "var(--ivory)" }}>{a.name}</strong>
                    <div className="btn-row">
                      <span className="badge info">Channel: {a.channel_name || `#${a.channel_id}`}</span>
                      <span className="badge">{a.asset_type}</span>
                      {a.reusable && <span className="badge ok">Reusable</span>}
                      {a.relations?.license_type && <span className="badge">{a.relations.license_type}</span>}
                    </div>
                    {a.relations?.source_url && (
                      <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>
                        Source: {a.relations.source_url}
                      </div>
                    )}
                    {sum ? (
                      <div className="session-card" style={{ padding: 8, gap: 3, borderColor: "var(--ice-blue)" }}>
                        <strong style={{ fontSize: 11.5, color: "var(--ivory)" }}>{sum.headline}</strong>
                        {sum.bullets.map((b, i) => (
                          <div key={i} className="secondary" style={{ fontSize: 11 }}>• {b}</div>
                        ))}
                      </div>
                    ) : (
                      <div className="secondary" style={{ fontSize: 12 }}>{a.description}</div>
                    )}
                    <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>
                      {a.absolute_path || a.file_path}
                    </div>
                    <div className="btn-row" style={{ paddingTop: 6, borderTop: "1px solid var(--border-subtle)" }}>
                      <button className="btn primary sm" onClick={() => void decide(a.id, "APPROVED")}>
                        <CheckCircle2 size={11} /> Approve
                      </button>
                      <button className="btn danger sm" onClick={() => void decide(a.id, "REJECTED")}>
                        <XCircle size={11} /> Reject
                      </button>
                      {(a.absolute_path || a.file_path) && (
                        <>
                          <button
                            className="btn sm"
                            onClick={async () => {
                              const p = a.absolute_path || a.file_path;
                              try {
                                await navigator.clipboard.writeText(p);
                                onNotice("ok", `Copied path: ${p}`);
                              } catch {
                                onNotice("info", p);
                              }
                            }}
                          >
                            <Copy size={11} /> Path
                          </button>
                          <button
                            className="btn sm"
                            onClick={async () => {
                              try {
                                const res = await apiSend<{ opened: boolean; folder_path: string }>(
                                  `/api/visual/assets/${a.id}/open-folder`,
                                  "POST"
                                );
                                onNotice("info", res.opened ? `Opened: ${res.folder_path}` : `Folder: ${res.folder_path}`);
                              } catch (err) {
                                onNotice("warn", err instanceof Error ? err.message : String(err));
                              }
                            }}
                          >
                            Folder
                          </button>
                        </>
                      )}
                      {isBlueprintType(a.asset_type) && a.description && (
                        <button className="btn sm" onClick={() => void summarizeAsset(a)}>
                          Summarize
                        </button>
                      )}
                      <label className="btn sm" style={{ cursor: "pointer" }}>
                        Replace
                        <input
                          type="file"
                          hidden
                          accept=".png,.jpg,.jpeg,.webp,.gif,.mp4,.mov,.webm,.json,.txt,.md"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) void replaceFile(a.id, f);
                          }}
                        />
                      </label>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
