import { useCallback, useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  FolderOpen,
  Image as ImageIcon,
  Play,
  RefreshCw,
  RotateCcw,
  Tag,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { apiGet, apiSend, BrowserSession, ProjectItem } from "../api";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

const QA_TAG_OPTIONS = ["PASS", "APPROVED", "NEEDS_REDO", "WRONG_CLIP", "REJECTED", "PENDING", "FAILED"];

interface ClipDraft {
  scene_id: number;
  source_adapter: string;
  qa_status: string;
}

export function FlowProductionPanel({
  project,
  flowSession,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  flowSession?: BrowserSession;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [queue, setQueue] = useState<any>(null);
  const [activeSceneIdx, setActiveSceneIdx] = useState<number>(0);
  const [autoScan, setAutoScan] = useState<boolean>(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [editingClipId, setEditingClipId] = useState<number | null>(null);
  const [clipDraft, setClipDraft] = useState<ClipDraft | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [editingLineSceneId, setEditingLineSceneId] = useState<number | null>(null);
  const [lineDraft, setLineDraft] = useState<{ duration_sec: number; narration_segment: string }>({ duration_sec: 5, narration_segment: "" });
  const [flowUrlDraft, setFlowUrlDraft] = useState<string>("");
  const [flowAudioMode, setFlowAudioMode] = useState<"silent_flow" | "flow_scene_music">("silent_flow");
  const [flowPromptFormat, setFlowPromptFormat] = useState<"paragraph" | "json">("paragraph");
  const [extraRefsByScene, setExtraRefsByScene] = useState<Record<number, string[]>>({});

  const updateFlowPromptFormat = async (nextFmt: "paragraph" | "json") => {
    setBusy("flow-prompt-format");
    try {
      await apiSend(`/api/flow/projects/${project.id}/flow-prompt-format`, "PUT", { flow_prompt_format: nextFmt });
      setFlowPromptFormat(nextFmt);
      onNotice("ok", nextFmt === "json" ? "Flow Prompt Format: Lean 6-key JSON (pasted by Prepare in Flow)." : "Flow Prompt Format: Compact Paragraph.");
      await loadQueue();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const updateFlowAudioMode = async (nextMode: "silent_flow" | "flow_scene_music") => {
    setBusy("flow-audio-mode");
    try {
      await apiSend(`/api/flow/projects/${project.id}/flow-audio-mode`, "PUT", { flow_audio_mode: nextMode });
      setFlowAudioMode(nextMode);
      onNotice(
        "ok",
        nextMode === "flow_scene_music"
          ? "Flow Audio: Instrumental Music per scene (Auto-Assemble will keep & duck clip audio, skipping extra Music Library track)."
          : "Flow Audio: Silent Flow (use Music Library track or pure Kokoro narration in Editing)."
      );
      await loadQueue();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const saveFlowProjectUrl = async () => {
    setBusy("flow-url");
    try {
      const res = await apiSend<{ flow_project_url: string }>(`/api/flow/projects/${project.id}/flow-url`, "PUT", {
        flow_project_url: flowUrlDraft.trim(),
      });
      setFlowUrlDraft(res.flow_project_url || "");
      onNotice("ok", res.flow_project_url ? "Saved linked Google Flow project URL — Scene 2+ will reopen it automatically." : "Cleared linked Flow project URL.");
      await loadQueue();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const toggleExtraRef = (sceneId: number, assetUid: string) => {
    setExtraRefsByScene((prev) => {
      const cur = prev[sceneId] || [];
      if (cur.includes(assetUid)) {
        return { ...prev, [sceneId]: cur.filter((u) => u !== assetUid) };
      }
      if (cur.length >= 3) {
        onNotice("warn", "Google Flow supports up to 3 reference images per prompt — uncheck one first.");
        return prev;
      }
      return { ...prev, [sceneId]: [...cur, assetUid] };
    });
  };

  const saveSceneTiming = async (sceneId: number) => {
    setBusy(`timing-${sceneId}`);
    try {
      await apiSend(`/api/flow/scenes/${sceneId}/timing`, "PUT", lineDraft);
      setEditingLineSceneId(null);
      onNotice("ok", "Updated scene duration & narration — Copy Prompt updated.");
      await loadQueue();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const loadQueue = useCallback(async () => {
    try {
      const data = await apiGet<any>(`/api/flow/projects/${project.id}/queue`);
      setQueue(data);
      setFlowUrlDraft(data?.flow_project_url || "");
      if (data?.flow_audio_mode === "flow_scene_music" || data?.flow_audio_mode === "silent_flow") {
        setFlowAudioMode(data.flow_audio_mode);
      }
      if (data?.flow_prompt_format === "json" || data?.flow_prompt_format === "paragraph") {
        setFlowPromptFormat(data.flow_prompt_format);
      }
      const list = data?.scenes || [];
      if (data?.active_target?.project_id === project.id && data?.active_target?.scene_id) {
        const idx = list.findIndex((s: any) => s.scene_id === data.active_target.scene_id);
        if (idx >= 0) setActiveSceneIdx(idx);
      } else {
        setActiveSceneIdx((prev) => (prev < list.length ? prev : 0));
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [onNotice, project.id]);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  const sceneOptions: any[] = queue?.scenes || [];
  const activeScene: any = sceneOptions[activeSceneIdx] || sceneOptions[0] || null;

  const selectActiveScene = async (idx: number) => {
    if (idx < 0 || idx >= sceneOptions.length) return;
    setActiveSceneIdx(idx);
    const sc = sceneOptions[idx];
    if (!sc) return;
    try {
      await apiSend("/api/flow/active-target", "POST", {
        project_id: project.id,
        scene_id: sc.scene_id,
      });
    } catch {
      /* ignore */
    }
  };

  const scanInFlightRef = useRef(false);
  const scanDownloads = useCallback(
    async (silent = false) => {
      if (scanInFlightRef.current) return;
      scanInFlightRef.current = true;
      if (!silent) setBusy("scan");
      try {
        const res = await apiSend<any>(
          `/api/flow/projects/${project.id}/scan-downloads${activeScene ? `?scene_id=${activeScene.scene_id}` : ""}`,
          "POST"
        );
        const importedCount = (res?.imported || []).length;
        if (importedCount > 0) {
          onNotice(
            "ok",
            `Auto-captured ${importedCount} file(s) to Project Inbox → Scene ${activeScene?.scene_number ?? "?"}.`
          );
          await loadQueue();
          await onRefresh();
        } else if (!silent) {
          onNotice(
            "info",
            res.folder_missing
              ? `Watched folder not found (${res.folder_missing}). Set path in Settings → Execution Policy.`
              : `No new completed downloads found${res.skipped_partial ? ` (${res.skipped_partial} partial skipped)` : ""}.`
          );
        }
      } catch (err) {
        if (!silent) onNotice("error", err instanceof Error ? err.message : String(err));
      } finally {
        scanInFlightRef.current = false;
        if (!silent) setBusy(null);
      }
    },
    [activeScene, loadQueue, onNotice, onRefresh, project.id]
  );

  useEffect(() => {
    if (!autoScan || !sceneOptions.length) return;
    const timer = window.setInterval(() => {
      if (!document.hidden && busy === null) {
        void scanDownloads(true);
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [autoScan, busy, scanDownloads, sceneOptions.length]);

  const exportPack = async () => {
    setBusy("pack");
    try {
      const res = await apiSend<{ md_path: string }>(`/api/flow/projects/${project.id}/export-pack`, "POST");
      onNotice("ok", `Exported manual Flow production pack → ${res.md_path}`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const prepareScene = async (sceneId: number, sceneNum: number) => {
    setBusy(`prep-${sceneId}`);
    try {
      const extraIds = extraRefsByScene[sceneId] || [];
      onNotice("info", `Opening Google Flow and preparing Scene ${sceneNum} (attaching references first, never clicks Generate)...`);
      const res = await apiSend<any>(`/api/flow/scenes/${sceneId}/prepare-in-flow`, "POST", {
        flow_project_url: flowUrlDraft.trim() || undefined,
        extra_reference_asset_ids: extraIds,
        flow_audio_mode: flowAudioMode,
        flow_prompt_format: flowPromptFormat,
      });
      const hasAttachErr = Boolean(res?.data?.attach_errors?.length);
      onNotice(
        hasAttachErr ? "warn" : res.pause_reason === "READY_TO_GENERATE" ? "ok" : "warn",
        res.message
      );
      await loadQueue();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const uploadClip = async (sceneId: number, file: File) => {
    setBusy(`up-${sceneId}`);
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), 60000);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/flow/scenes/${sceneId}/upload-clip`, {
        method: "POST",
        body: fd,
        signal: ctrl.signal,
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (data.verified) {
        onNotice("ok", `Clip verified (${data.probe.width}×${data.probe.height}, ${data.probe.duration_sec}s)! Scene marked COMPLETED.`);
      } else {
        onNotice("error", `Clip FAILED ffprobe check: ${data.probe.error}. Scene NOT marked completed.`);
      }
      await loadQueue();
      await onRefresh();
    } catch (err) {
      const msg =
        err instanceof DOMException && err.name === "AbortError"
          ? "Upload/verification timed out after 60s — restart the backend and try again."
          : err instanceof Error
          ? err.message
          : String(err);
      onNotice("error", msg);
    } finally {
      window.clearTimeout(timer);
      setBusy(null);
    }
  };

  const quickRetagInbox = async (itemId: number, patch: { scene_id?: number; qa_status?: string }) => {
    setBusy(`retag-${itemId}`);
    try {
      await apiSend(`/api/flow/inbox/${itemId}/retag`, "POST", patch);
      onNotice("ok", `Updated Inbox item #${itemId}.`);
      await loadQueue();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const saveClipTags = async (clipId: number) => {
    if (!clipDraft) return;
    setBusy(`edit-${clipId}`);
    try {
      await apiSend(`/api/flow/clips/${clipId}`, "PUT", {
        scene_id: clipDraft.scene_id,
        source_adapter: clipDraft.source_adapter,
        qa_status: clipDraft.qa_status,
      });
      setEditingClipId(null);
      setClipDraft(null);
      onNotice("ok", `Updated Clip #${clipId} tags and scene assignment.`);
      await loadQueue();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteClip = async (clipId: number) => {
    setBusy(`del-${clipId}`);
    try {
      const res = await apiSend<{ file_deleted: boolean }>(`/api/flow/clips/${clipId}`, "DELETE");
      setConfirmDeleteId(null);
      if (editingClipId === clipId) {
        setEditingClipId(null);
        setClipDraft(null);
      }
      onNotice("info", `Deleted Clip #${clipId}${res.file_deleted ? " and removed file from disk" : ""}.`);
      await loadQueue();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const inboxItems: any[] = queue?.inbox_items || [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {/* Top Status & Controls Header */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>Google Flow Queue &amp; Download Inbox</h3>
            <div className="muted" style={{ fontSize: 11.5 }}>
              Sequential execution • Routed account:{" "}
              <strong style={{ color: "var(--ice-blue)" }}>{flowSession?.routed_account_name || "Unassigned"}</strong>
              {queue?.downloads_watch?.folder_path && (
                <> • Watching <span className="mono">{queue.downloads_watch.folder_path}</span></>
              )}
            </div>
          </div>
          <div className="btn-row">
            <StatusBadge status={flowSession?.status ?? "UNKNOWN"} />
            {queue && (
              <span className="badge tabular">
                Verified: {queue.verified_scenes}/{queue.total_scenes} scenes
              </span>
            )}
            <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5, color: "var(--silver)" }}>
              <input type="checkbox" checked={autoScan} onChange={(e) => setAutoScan(e.target.checked)} />
              Auto-watch Downloads
            </label>
            <button className="btn sm" disabled={busy !== null} onClick={() => void scanDownloads(false)}>
              <RefreshCw size={12} /> {busy === "scan" ? "Scanning..." : "Scan Downloads"}
            </button>
            <button
              className="btn sm"
              disabled={busy !== null}
              title="Ignore older files in ~/Downloads and only auto-import new files saved from now on"
              onClick={async () => {
                setBusy("reset-watch");
                try {
                  await apiSend("/api/flow/downloads-config", "PUT", { reset_watch_since: true });
                  onNotice("ok", "Watch timestamp reset to now — only new Downloads will be auto-imported.");
                  await loadQueue();
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <RotateCcw size={12} /> {busy === "reset-watch" ? "Resetting..." : "Reset Watch Timestamp"}
            </button>
            <button className="btn sm" disabled={busy !== null} onClick={() => void exportPack()}>
              <Download size={12} /> Export Pack
            </button>
            <button
              className="btn sm"
              disabled={busy !== null}
              onClick={async () => {
                try {
                  await apiSend("/api/browser/services/google_flow/open", "POST");
                  onNotice("info", "Opened Google Flow in Chromium.");
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                }
              }}
            >
              <ExternalLink size={12} /> Open Flow
            </button>
          </div>
        </div>

        <div className="banner info">
          <span>
            Playwright downloads keep full native quality in <code>storage/downloads_captured/</code> (HTML/error files are rejected) and completed files in your watched Downloads folder auto-route to the active scene below. Kivn Studio never clicks Flow&apos;s Send/Generate/Approve buttons.
          </span>
        </div>

        {/* Linked Specific Google Flow Project URL (so Prompt #2+ reopens the exact same project) */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
          <span className="muted" style={{ fontSize: 11.5, whiteSpace: "nowrap" }}>
            Linked Flow Project URL:
          </span>
          <input
            className="input mono"
            style={{ flex: 1, minWidth: 260, height: 30, fontSize: 11.5 }}
            placeholder="https://flow.google.com/project/... (auto-saved when Prepare in Flow lands inside a project)"
            value={flowUrlDraft}
            onChange={(e) => setFlowUrlDraft(e.target.value)}
          />
          <button className="btn sm" disabled={busy !== null} onClick={() => void saveFlowProjectUrl()}>
            <Check size={12} /> {busy === "flow-url" ? "Saving..." : "Save URL"}
          </button>
          <select
            className="input"
            style={{ width: 215, height: 30, fontSize: 11.5 }}
            title="Choose whether Google Flow generates silent clips (default) or subtle instrumental scene music"
            value={flowAudioMode}
            disabled={busy !== null}
            onChange={(e) => void updateFlowAudioMode(e.target.value as "silent_flow" | "flow_scene_music")}
          >
            <option value="silent_flow">Flow Audio: Silent (default)</option>
            <option value="flow_scene_music">Flow Audio: Scene Music (no vocals)</option>
          </select>
          <select
            className="input"
            style={{ width: 170, height: 30, fontSize: 11.5 }}
            title="Choose whether Prepare in Flow pastes a compact paragraph or lean 6-key JSON"
            value={flowPromptFormat}
            disabled={busy !== null}
            onChange={(e) => void updateFlowPromptFormat(e.target.value as "paragraph" | "json")}
          >
            <option value="paragraph">Prompt: Paragraph</option>
            <option value="json">Prompt: JSON (6 keys)</option>
          </select>
          {flowUrlDraft.trim() && (
            <a className="btn sm" href={flowUrlDraft.trim()} target="_blank" rel="noreferrer">
              <ExternalLink size={12} /> Open URL
            </a>
          )}
        </div>
      </div>

      {/* Focused Sequential Flow Queue Card (Active Scene 1-by-1) */}
      {activeScene && (
        <div className="panel" style={{ borderColor: "var(--ice-blue)", display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <div className="btn-row">
              <strong style={{ color: "var(--ivory)", fontSize: 14 }}>
                Active Queue: Scene {activeScene.scene_number} / {sceneOptions.length}
              </strong>
              <span className="badge tabular">{activeScene.duration_sec}s target</span>
              <span className="badge info tabular">Flow clip: {activeScene.recommended_flow_sec ?? 4}s</span>
              {activeScene.estimated_speech_sec > 0 && (
                <span className={`badge tabular ${activeScene.speech_fits_scene === false ? "warn" : "ok"}`}>
                  Speech: ~{activeScene.estimated_speech_sec}s
                </span>
              )}
              <StatusBadge status={activeScene.status} />
            </div>
            <div className="btn-row">
              <button
                className="btn sm"
                disabled={activeSceneIdx <= 0}
                onClick={() => void selectActiveScene(activeSceneIdx - 1)}
              >
                <ChevronLeft size={12} /> Prev
              </button>
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={() => void prepareScene(activeScene.scene_id, activeScene.scene_number)}
              >
                <Play size={12} /> {busy === `prep-${activeScene.scene_id}` ? "Preparing..." : "Prepare in Flow"}
              </button>
              <button
                className="btn sm"
                disabled={busy !== null}
                title="Verify tricky pose for 0 Flow credits via ChatGPT Images"
                onClick={async () => {
                  setBusy(`sf-${activeScene.scene_id}`);
                  try {
                    const res = await apiSend<any>(`/api/flow/scenes/${activeScene.scene_id}/generate-start-frame`, "POST");
                    onNotice(res.status === "SUCCEEDED" ? "ok" : "info", `Scene ${activeScene.scene_number} start frame: ${res.message}`);
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Play size={12} /> {busy === `sf-${activeScene.scene_id}` ? "Opening..." : "Generate Start Frame (ChatGPT 0 cr)"}
              </button>
              <button
                className="btn sm"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(activeScene.full_prompt || activeScene.flow_prompt || activeScene.subject || "");
                    onNotice("ok", `Copied FULL Scene ${activeScene.scene_number} prompt (with seconds + voice + spoken line).`);
                  } catch {
                    onNotice("warn", "Copy manually below.");
                  }
                }}
              >
                <Copy size={12} /> Copy Full Prompt
              </button>
              <button
                className="btn sm"
                disabled={activeSceneIdx >= sceneOptions.length - 1}
                onClick={() => void selectActiveScene(activeSceneIdx + 1)}
              >
                Next Scene <ChevronRight size={12} />
              </button>
            </div>
          </div>

          {/* Scene Quick-Jump Strip */}
          <div className="btn-row" style={{ flexWrap: "wrap" }}>
            {sceneOptions.map((opt, idx) => (
              <button
                key={opt.scene_id}
                className={`btn sm ${idx === activeSceneIdx ? "primary" : ""}`}
                onClick={() => void selectActiveScene(idx)}
              >
                S{opt.scene_number}
                {opt.verified_clip_count > 0 ? " ✓" : opt.references?.length > 0 ? " • Ref" : ""}
              </button>
            ))}
          </div>

          {activeScene.narration_segment && (
            <div className="muted" style={{ fontSize: 12 }}>
              <strong>Line:</strong> {activeScene.narration_segment}
            </div>
          )}
          {activeScene.fit_note && (
            <div className="banner warn" style={{ padding: "6px 10px", fontSize: 11.5 }}>
              <span>{activeScene.fit_note}</span>
            </div>
          )}
          <pre className="mono">{activeScene.full_prompt || activeScene.flow_prompt || activeScene.subject || "(No prompt yet)"}</pre>

          {/* Quick Reference Previews + One-Click Copy Path / Open Folder */}
          {activeScene.references?.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <span className="muted" style={{ fontSize: 11.5 }}>
                Approved References ({activeScene.references.length}) — attach quickly in Flow:
              </span>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 8 }}>
                {activeScene.references.map((r: any) => (
                  <div key={r.asset_uid} className="session-card" style={{ gap: 6 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      {r.asset_id && /\.(png|jpe?g|webp|gif)$/i.test(r.file_path || "") ? (
                        <img
                          src={`/api/visual/assets/${r.asset_id}/file`}
                          alt={r.name}
                          style={{ width: 44, height: 44, objectFit: "cover", borderRadius: "var(--r-sm)", background: "var(--obsidian)" }}
                        />
                      ) : (
                        <ImageIcon size={20} color="var(--ice-blue)" />
                      )}
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ivory)" }}>{r.name}</div>
                        <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>{r.asset_uid}</div>
                      </div>
                    </div>
                    <div className="btn-row">
                      {r.absolute_path && (
                        <button
                          className="btn sm"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(r.absolute_path);
                              onNotice("ok", `Copied reference path: ${r.absolute_path}`);
                            } catch {
                              onNotice("info", r.absolute_path);
                            }
                          }}
                        >
                          <Copy size={11} /> Copy Ref Path
                        </button>
                      )}
                      {r.asset_id && (
                        <button
                          className="btn sm"
                          onClick={async () => {
                            try {
                              const res = await apiSend<{ opened: boolean; folder_path: string }>(
                                `/api/visual/assets/${r.asset_id}/open-folder`,
                                "POST"
                              );
                              onNotice("info", res.opened ? `Opened folder: ${res.folder_path}` : `Folder: ${res.folder_path}`);
                            } catch (err) {
                              onNotice("warn", err instanceof Error ? err.message : String(err));
                            }
                          }}
                        >
                          <FolderOpen size={11} /> Open Folder
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {/* Extra Reference Picker for Prompt #2+ (carry Scene 1 frames / Visual Kit images into this scene) */}
          {queue?.available_references?.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 4 }}>
              <span className="muted" style={{ fontSize: 11.5 }}>
                Pick extra existing references to attach with Scene {activeScene.scene_number} (max 3 total in Flow):
                {(extraRefsByScene[activeScene.scene_id] || []).length > 0 && (
                  <strong style={{ color: "var(--ice-blue)", marginLeft: 6 }}>
                    {(extraRefsByScene[activeScene.scene_id] || []).length} extra selected
                  </strong>
                )}
              </span>
              <div className="btn-row" style={{ flexWrap: "wrap", gap: 6 }}>
                {(queue.available_references as any[]).slice(0, 24).map((ref) => {
                  const selected = (extraRefsByScene[activeScene.scene_id] || []).includes(ref.asset_uid);
                  return (
                    <button
                      key={ref.asset_uid}
                      type="button"
                      className={`btn sm ${selected ? "primary" : ""}`}
                      style={{ display: "inline-flex", alignItems: "center", gap: 6, paddingLeft: 4 }}
                      onClick={() => toggleExtraRef(activeScene.scene_id, ref.asset_uid)}
                      title={`${ref.name} (${ref.asset_type}) — ${ref.asset_uid}`}
                    >
                      <img
                        src={`/api/visual/assets/${ref.asset_id}/file`}
                        alt={ref.name}
                        style={{ width: 20, height: 20, objectFit: "cover", borderRadius: 3 }}
                      />
                      <span>{ref.project_scoped ? "★ " : ""}{ref.name.slice(0, 22)}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Per-Project Inbox Captures with One-Click Re-Tagging */}
      {inboxItems.length > 0 && (
        <div className="panel">
          <div className="panel-header">
            <h3>Project Inbox Captures ({inboxItems.length})</h3>
            <span className="muted" style={{ fontSize: 11.5 }}>Auto-captured images &amp; videos with one-click re-tag</span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {inboxItems.slice(0, 12).map((it: any) => (
              <div
                key={it.id}
                className="session-card"
                style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 220, flex: 1 }}>
                  {it.media_kind === "image" && it.attached_asset_id && (
                    <img
                      src={`/api/visual/assets/${it.attached_asset_id}/file`}
                      alt={it.file_name}
                      style={{ width: 48, height: 48, objectFit: "cover", borderRadius: "var(--r-sm)", background: "var(--obsidian)", flexShrink: 0 }}
                    />
                  )}
                  <div style={{ minWidth: 0 }}>
                    <div className="btn-row">
                      <span className="badge info">{it.media_kind.toUpperCase()}</span>
                      <StatusBadge status={it.status === "FAILED" ? "FAILED" : "COMPLETED"} label={it.status} />
                      <span className="mono" style={{ fontSize: 11.5, color: "var(--ivory)" }}>{it.file_name}</span>
                    </div>
                    <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                      Source: {it.source} • Scene: {sceneOptions.find((s) => s.scene_id === it.scene_id)?.scene_number ?? "Unassigned"}
                    </div>
                    {it.absolute_path && (
                      <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere", marginTop: 2 }}>
                        {it.absolute_path}
                      </div>
                    )}
                  </div>
                </div>
                <div className="btn-row" style={{ flexWrap: "wrap" }}>
                  {it.absolute_path && (
                    <button
                      className="btn sm"
                      onClick={async () => {
                        try {
                          await navigator.clipboard.writeText(it.absolute_path);
                          onNotice("ok", `Copied file path: ${it.absolute_path}`);
                        } catch {
                          onNotice("info", it.absolute_path);
                        }
                      }}
                    >
                      <Copy size={11} /> Path
                    </button>
                  )}
                  {it.attached_asset_id && (
                    <button
                      className="btn sm"
                      onClick={async () => {
                        try {
                          const res = await apiSend<{ opened: boolean; folder_path: string }>(
                            `/api/visual/assets/${it.attached_asset_id}/open-folder`,
                            "POST"
                          );
                          onNotice("info", res.opened ? `Opened: ${res.folder_path}` : `Folder: ${res.folder_path}`);
                        } catch (err) {
                          onNotice("warn", err instanceof Error ? err.message : String(err));
                        }
                      }}
                    >
                      <FolderOpen size={11} /> Folder
                    </button>
                  )}
                  <select
                    className="input"
                    style={{ width: 130, height: 28, fontSize: 11.5 }}
                    value={it.scene_id ?? ""}
                    disabled={busy !== null}
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      if (val) void quickRetagInbox(it.id, { scene_id: val });
                    }}
                  >
                    <option value="">Move to Scene...</option>
                    {sceneOptions.map((opt) => (
                      <option key={opt.scene_id} value={opt.scene_id}>Scene {opt.scene_number}</option>
                    ))}
                  </select>
                  <button
                    className="btn sm"
                    disabled={busy !== null}
                    onClick={() => void quickRetagInbox(it.id, { qa_status: "PASS" })}
                    title="Mark Pass / Approved"
                  >
                    <Check size={11} /> Pass
                  </button>
                  <button
                    className="btn sm"
                    disabled={busy !== null}
                    onClick={() => void quickRetagInbox(it.id, { qa_status: "NEEDS_REDO" })}
                    title="Mark Needs Redo"
                  >
                    <RotateCcw size={11} /> Redo
                  </button>
                  <button
                    className="btn danger sm"
                    disabled={busy !== null}
                    onClick={() => void quickRetagInbox(it.id, { qa_status: "WRONG_CLIP" })}
                    title="Exclude as Wrong File"
                  >
                    <X size={11} /> Wrong
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Full Scene Breakdown List */}
      {!queue || queue.scenes.length === 0 ? (
        <EmptyState message="No scenes planned yet. Complete Visual Direction in the 'Visual assets' tab first." />
      ) : (
        queue.scenes.map((sc: any) => (
          <div key={sc.scene_id} className="panel" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <div className="btn-row">
                <strong style={{ color: "var(--ivory)" }}>Scene {sc.scene_number}</strong>
                <span className="badge tabular">{sc.duration_sec}s target</span>
                <span className="badge info tabular">Flow: {sc.recommended_flow_sec ?? 4}s</span>
                {sc.estimated_speech_sec > 0 && (
                  <span className={`badge tabular ${sc.speech_fits_scene === false ? "warn" : "ok"}`}>
                    Speech: ~{sc.estimated_speech_sec}s
                  </span>
                )}
                <StatusBadge status={sc.status} />
                {sc.verified_clip_count > 0 && <StatusBadge status="COMPLETED" label={`${sc.verified_clip_count} verified clip`} />}
              </div>
              <div className="btn-row">
                <button
                  className="btn sm"
                  onClick={() => {
                    if (editingLineSceneId === sc.scene_id) {
                      setEditingLineSceneId(null);
                    } else {
                      setEditingLineSceneId(sc.scene_id);
                      setLineDraft({ duration_sec: Number(sc.duration_sec || 5), narration_segment: sc.narration_segment || "" });
                    }
                  }}
                >
                  {editingLineSceneId === sc.scene_id ? "Cancel" : "Edit Line / Secs"}
                </button>
                <button
                  className="btn sm"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(sc.full_prompt || sc.flow_prompt || sc.subject || "");
                      onNotice("ok", `Copied Scene ${sc.scene_number} paragraph prompt.`);
                    } catch {
                      onNotice("warn", "Copy manually from box below.");
                    }
                  }}
                >
                  <Copy size={12} /> Copy Full Prompt
                </button>
                <button
                  className="btn sm"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(sc.flow_prompt_json || "{}");
                      onNotice("ok", `Copied Scene ${sc.scene_number} lean 6-key JSON prompt.`);
                    } catch {
                      onNotice("warn", "Clipboard unavailable.");
                    }
                  }}
                >
                  <Copy size={12} /> Copy JSON
                </button>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={() => void prepareScene(sc.scene_id, sc.scene_number)}
                >
                  <Play size={12} /> {busy === `prep-${sc.scene_id}` ? "Opening..." : "Prepare in Flow"}
                </button>
                <label className="btn sm" style={{ cursor: "pointer" }}>
                  <Upload size={12} /> {busy === `up-${sc.scene_id}` ? "Verifying..." : "Import Clip"}
                  <input
                    type="file"
                    hidden
                    accept=".mp4,.mov,.webm,.mkv"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.currentTarget.value = "";
                      if (f) void uploadClip(sc.scene_id, f);
                    }}
                  />
                </label>
              </div>
            </div>

            {editingLineSceneId === sc.scene_id && (
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", padding: "8px 10px", background: "var(--obsidian)", borderRadius: "var(--r-sm)", border: "1px solid var(--steel)" }}>
                <label className="muted" style={{ fontSize: 11.5 }}>
                  Secs:
                  <input
                    className="input"
                    type="number"
                    step="0.5"
                    style={{ width: 72, marginLeft: 6, height: 28 }}
                    value={lineDraft.duration_sec}
                    onChange={(e) => setLineDraft({ ...lineDraft, duration_sec: Number(e.target.value) || 5 })}
                  />
                </label>
                <input
                  className="input"
                  style={{ flex: 1, minWidth: 220, height: 28 }}
                  value={lineDraft.narration_segment}
                  placeholder="Spoken line (keep concise to fit clip length)"
                  onChange={(e) => setLineDraft({ ...lineDraft, narration_segment: e.target.value })}
                />
                <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveSceneTiming(sc.scene_id)}>
                  Save Line
                </button>
              </div>
            )}
            {sc.fit_note && (
              <div className="banner warn" style={{ padding: "6px 10px", fontSize: 11.5 }}>
                <span>{sc.fit_note}</span>
              </div>
            )}
            {sc.narration_segment && (
              <div className="muted" style={{ fontSize: 12 }}>
                <strong>Narration:</strong> {sc.narration_segment}
              </div>
            )}
            <pre className="mono">{sc.full_prompt || sc.flow_prompt || sc.subject || "(No prompt yet)"}</pre>
            {sc.negative_prompt && (
              <div className="muted" style={{ fontSize: 11.5 }}>
                <strong>Negative instructions:</strong> {sc.negative_prompt}
              </div>
            )}
            {sc.references.length > 0 && (
              <div className="btn-row" style={{ flexWrap: "wrap" }}>
                <span className="muted" style={{ fontSize: 11.5 }}>References:</span>
                {sc.references.map((r: any) => (
                  <span key={r.asset_uid} className={`badge ${r.approval_status === "APPROVED" ? "ok" : "warn"}`}>
                    {r.asset_uid}: {r.name}
                  </span>
                ))}
              </div>
            )}

            {sc.clips.length > 0 && (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10 }}>
                {sc.clips.map((c: any) => {
                  const isEditing = editingClipId === c.id && clipDraft;
                  const isConfirmDel = confirmDeleteId === c.id;
                  const excluded = ["FAILED", "WRONG_CLIP", "REJECTED", "NEEDS_REDO"].includes(String(c.qa_status || "").toUpperCase());
                  return (
                    <div key={c.id} className="session-card" style={{ gap: 8 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <span className="mono muted" style={{ fontSize: 11.5 }}>Clip #{c.id}</span>
                        <div className="btn-row">
                          <StatusBadge
                            status={c.verified && !excluded ? "COMPLETED" : excluded ? "FAILED" : "PENDING"}
                            label={c.qa_status || (c.verified ? "PASS" : "INVALID")}
                          />
                        </div>
                      </div>

                      {c.verified && (
                        <video
                          key={`${c.id}-${c.file_path || c.file_name || ""}`}
                          controls
                          src={`/api/flow/clips/${c.id}/file?v=${encodeURIComponent(c.file_name || c.file_path || String(c.id))}`}
                          style={{ width: "100%", maxHeight: 200, borderRadius: "var(--r-sm)", background: "var(--obsidian)" }}
                        />
                      )}

                      <div className="mono muted" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>
                        {c.file_name || c.file_path}
                      </div>
                      <div className="btn-row" style={{ alignItems: "center" }}>
                        <span className="badge info" style={{ fontSize: 10.5 }}>{c.source_adapter || "untagged"}</span>
                        <span className="mono muted" style={{ fontSize: 10.5 }}>
                          {c.width ?? "?"}×{c.height ?? "?"} • {c.duration_sec ?? "?"}s
                        </span>
                      </div>

                      {isEditing ? (
                        <div style={{ display: "flex", flexDirection: "column", gap: 6, paddingTop: 6, borderTop: "1px solid var(--border-subtle)" }}>
                          <label className="muted" style={{ fontSize: 11 }}>
                            Scene Assignment
                            <select
                              className="input"
                              style={{ marginTop: 2, height: 28, fontSize: 12 }}
                              value={clipDraft.scene_id}
                              onChange={(e) => setClipDraft({ ...clipDraft, scene_id: Number(e.target.value) })}
                            >
                              {sceneOptions.map((opt) => (
                                <option key={opt.scene_id} value={opt.scene_id}>
                                  Scene {opt.scene_number} ({opt.duration_sec}s)
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="muted" style={{ fontSize: 11 }}>
                            Clip Tag / Source Label
                            <input
                              className="input"
                              style={{ marginTop: 2, height: 28, fontSize: 12 }}
                              value={clipDraft.source_adapter}
                              placeholder="e.g. google_flow_take_1"
                              onChange={(e) => setClipDraft({ ...clipDraft, source_adapter: e.target.value })}
                            />
                          </label>
                          <label className="muted" style={{ fontSize: 11 }}>
                            Status Tag
                            <select
                              className="input"
                              style={{ marginTop: 2, height: 28, fontSize: 12 }}
                              value={clipDraft.qa_status}
                              onChange={(e) => setClipDraft({ ...clipDraft, qa_status: e.target.value })}
                            >
                              {QA_TAG_OPTIONS.map((tag) => (
                                <option key={tag} value={tag} disabled={!c.verified && (tag === "PASS" || tag === "APPROVED")}>
                                  {tag}
                                </option>
                              ))}
                            </select>
                          </label>
                          <div className="btn-row">
                            <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveClipTags(c.id)}>
                              Save Tags
                            </button>
                            <button className="btn sm" onClick={() => { setEditingClipId(null); setClipDraft(null); }}>
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <div className="btn-row" style={{ paddingTop: 6, borderTop: "1px solid var(--border-subtle)" }}>
                          <button
                            className="btn sm"
                            disabled={busy !== null}
                            onClick={() => {
                              setEditingClipId(c.id);
                              setConfirmDeleteId(null);
                              setClipDraft({
                                scene_id: c.scene_id ?? sc.scene_id,
                                source_adapter: c.source_adapter || "google_flow_manual_upload",
                                qa_status: c.qa_status || (c.verified ? "PASS" : "FAILED"),
                              });
                            }}
                          >
                            <Tag size={11} /> Edit Tag / Move
                          </button>
                          {isConfirmDel ? (
                            <>
                              <button className="btn danger sm" disabled={busy !== null} onClick={() => void deleteClip(c.id)}>
                                {busy === `del-${c.id}` ? "Deleting..." : "Confirm Delete"}
                              </button>
                              <button className="btn sm" onClick={() => setConfirmDeleteId(null)}>Cancel</button>
                            </>
                          ) : (
                            <button
                              className="btn danger sm"
                              disabled={busy !== null}
                              onClick={() => { setConfirmDeleteId(c.id); setEditingClipId(null); setClipDraft(null); }}
                            >
                              <Trash2 size={11} /> Delete
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ))
      )}
    </div>
  );
}
