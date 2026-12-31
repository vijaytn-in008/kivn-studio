import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Film,
  Image as ImageIcon,
  MoreHorizontal,
  Play,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

const CAMERA_ANGLES = [
  "front_center", "front_left_45", "front_right_45", "side_profile_left", "side_profile_right",
  "back_left_45", "back_right_45", "back_view", "low_angle_up", "high_angle_down",
  "overhead_top_down", "ground_floor_level", "tight_joint_closeup", "split_comparison",
];

const CAMERA_MOVES = [
  "locked_static", "slow_push_in", "smooth_pull_back", "smooth_orbit_left_45", "smooth_orbit_right_45",
  "smooth_orbit_left_90", "smooth_orbit_right_90", "smooth_arc_top_to_down_45", "smooth_arc_top_to_down_90",
  "smooth_arc_bottom_to_top_45", "smooth_arc_bottom_to_top_90", "smooth_diagonal_orbit_up_right",
  "smooth_diagonal_orbit_up_left", "smooth_diagonal_orbit_down_right", "smooth_diagonal_orbit_down_left",
  "gentle_vertical_pan", "crane_up", "crane_down", "subtle_horizontal_track",
];

export function Gate1PacketPanel({
  project,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [pkt, setPkt] = useState<any>(null);
  const [targetDurSec, setTargetDurSec] = useState<number>(30);
  const [serviceKey, setServiceKey] = useState<"claude" | "chatgpt" | "gemini">("claude");
  const [attachRefs, setAttachRefs] = useState(true);
  const [safetyChecked, setSafetyChecked] = useState(false);
  const [allowTimingOverride, setAllowTimingOverride] = useState(false);
  const [promptPreview, setPromptPreview] = useState("");
  const [rawPaste, setRawPaste] = useState("");
  const [showRawPaste, setShowRawPaste] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);
  const [gateNotes, setGateNotes] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  // Progressive disclosure state — main storyboard stays dead-calm!
  const [selectedSceneIdx, setSelectedSceneIdx] = useState<number | null>(null);
  const [expandScript, setExpandScript] = useState(false);
  const [expandMusic, setExpandMusic] = useState(false);
  const [expandThumbSeo, setExpandThumbSeo] = useState(false);

  // Reverse Gate 1 modal
  const [showReverseModal, setShowReverseModal] = useState(false);
  const [reverseReason, setReverseReason] = useState("");
  const [reverseClearScenes, setReverseClearScenes] = useState(true);

  const loadPacket = useCallback(async () => {
    try {
      const data = await apiGet<any>(`/api/packets/projects/${project.id}`);
      setPkt(data);
      if (data?.target_duration_sec) setTargetDurSec(Number(data.target_duration_sec));
      setSafetyChecked(Boolean(data?.gate1?.safety_checked));
    } catch {
      /* ignore */
    }
  }, [project.id]);

  useEffect(() => {
    void loadPacket();
  }, [loadPacket, project.stage]);

  // Close drawer on Escape for pro desktop keyboard feel
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSelectedSceneIdx(null);
        setShowMoreMenu(false);
        setShowReverseModal(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const reverseGate1 = async () => {
    setBusy("reverse-g1");
    try {
      const res = await apiSend<any>(`/api/projects/${project.id}/gate1/reverse-and-reset`, "POST", {
        reason: reverseReason.trim(),
        clear_scenes: reverseClearScenes,
      });
      setPkt(res.packet);
      setSafetyChecked(false);
      setSelectedSceneIdx(null);
      setReverseReason("");
      setShowReverseModal(false);
      onNotice(
        "ok",
        `Archived Packet v${res.archive_version} (SUPERSEDED) & reset to SCRIPT_DRAFT (cleared ${res.cleared_scenes_count} scene(s)).`
      );
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const buildOrCopyPrompt = async (mode: "full" | "tighten_timing") => {
    setBusy(`prompt-${mode}`);
    setShowMoreMenu(false);
    try {
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/prompt`, "POST", {
        mode,
        target_duration_sec: targetDurSec,
      });
      setPromptPreview(res.prompt || "");
      try {
        await navigator.clipboard.writeText(res.prompt || "");
        onNotice("ok", mode === "tighten_timing" ? "Copied Tighten Timing prompt." : `Built & copied ${targetDurSec}s Director prompt.`);
      } catch {
        onNotice("ok", "Built prompt below.");
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const generateInBrowser = async (chosenService: "claude" | "chatgpt" | "gemini") => {
    setBusy(`gen-${chosenService}`);
    try {
      onNotice("info", `Generating ${targetDurSec}s packet in ${chosenService.toUpperCase()}...`);
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/generate`, "POST", {
        service_key: chosenService,
        attach_approved_refs: attachRefs,
        target_duration_sec: targetDurSec,
      });
      if (res.status === "SUCCEEDED") {
        setPkt(res.packet);
        onNotice(
          res.valid ? "ok" : "warn",
          `Saved packet via ${chosenService.toUpperCase()}${res.repaired_once ? " (auto-repaired)" : ""}${res.valid ? "." : " — review warnings."}`
        );
        await onRefresh();
      } else {
        if (res.prompt) setPromptPreview(res.prompt);
        setShowRawPaste(true);
        onNotice("warn", `${res.pause_reason}: ${res.message}`);
      }
    } catch (err) {
      setShowRawPaste(true);
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const savePastedOrEditedPacket = async (customScenes?: any[], extraFields?: Record<string, any>) => {
    setBusy("save");
    try {
      const payload = rawPaste.trim() && !customScenes && !extraFields
        ? { raw_json: rawPaste.trim() }
        : {
            concept: pkt?.concept,
            full_script: pkt?.full_script,
            scenes: customScenes ?? pkt?.scenes,
            thumbnail_prompt: pkt?.thumbnail_prompt,
            seo: pkt?.seo,
            music_direction: pkt?.music_direction,
            target_duration_sec: targetDurSec,
            ...(extraFields || {}),
          };
      const updated = await apiSend<any>(`/api/packets/projects/${project.id}`, "PUT", payload);
      setPkt(updated);
      if (rawPaste.trim() && !customScenes) {
        setRawPaste("");
        setShowRawPaste(false);
      }
      onNotice("ok", "Saved packet changes.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const renderDiagramCard = async (sceneNumber: number) => {
    setBusy(`diag-${sceneNumber}`);
    try {
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/scenes/${sceneNumber}/diagram-card`, "POST", {});
      onNotice("ok", `Rendered 0-credit card for Scene ${sceneNumber} (${res.mp4_path}).`);
      await loadPacket();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const approveGate1 = async () => {
    setBusy("approve-g1");
    try {
      const updated = await apiSend<any>(`/api/packets/projects/${project.id}/gate1/approve`, "POST", {
        safety_checked: safetyChecked,
        allow_timing_override: allowTimingOverride,
        notes: gateNotes.trim(),
      });
      setPkt(updated);
      const af = updated.audio_first;
      if (af && af.over_scenes?.length > 0) {
        onNotice("warn", `Gate 1 approved (${updated.project_stage}), Kokoro flagged scene(s) ${af.over_scenes.map((o: any) => o.scene_number).join(", ")} as slightly long.`);
      } else if (af) {
        onNotice("ok", `Gate 1 approved → ${updated.project_stage} + timing.json (${af.total_duration_sec}s).`);
      } else {
        onNotice("ok", `Gate 1 approved → ${updated.project_stage}.`);
      }
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  if (!pkt) {
    return <EmptyState message="Loading Production Packet…" />;
  }

  const cs = pkt.credit_summary || {};
  const tv = pkt.timing_validation || {};
  const val = pkt.validation || {};
  const seo = pkt.seo || {};
  const scenes: any[] = pkt.scenes || [];
  const pacingOptions: string[] = pkt.options?.pacing_modes || ["ELEVATE", "NORMAL", "SLOW_TEACH"];
  const envelopeOptions: string[] = pkt.options?.music_envelopes || ["SWELL", "REDUCE", "MUTE_DROP", "DROP_SILENT"];
  const activeSc = selectedSceneIdx !== null ? scenes[selectedSceneIdx] : null;
  const creditOver = Boolean(cs.over_budget);

  const patchScene = (idx: number, patch: Record<string, any>) => {
    const next = [...scenes];
    next[idx] = { ...next[idx], ...patch };
    setPkt({ ...pkt, scenes: next });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Single Clean Top Command Bar (1 primary CTA + quiet overflow menu) */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexWrap: "wrap",
          paddingBottom: 12,
          borderBottom: "1px solid var(--border)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <StatusBadge
            status={pkt.gate1?.approved ? "APPROVED" : "WAITING_FOR_APPROVAL"}
            label={pkt.gate1?.approved ? "Gate 1 Approved" : "Draft Plan"}
          />
          <span className="tabular" style={{ fontSize: 12.5, color: creditOver ? "var(--error)" : "var(--silver)" }} title={cs.flow_model_label || ""}>
            <strong style={{ color: creditOver ? "var(--error)" : "var(--ivory)" }}>{cs.total_flow_credits ?? 0}</strong>/{cs.max_flow_credits ?? 48} credits
            {cs.flow_model === "omni_1_2_720p" && <span className="muted" style={{ fontSize: 11 }}> (Omni 1.2 · 3/s)</span>}
            {cs.flow_model === "omni_1_2_360p" && <span className="muted" style={{ fontSize: 11 }}> (Omni 360p · 1/s)</span>}
          </span>
          <span className="muted">·</span>
          <span className="tabular" style={{ fontSize: 12.5, color: "var(--silver)" }}>
            <strong style={{ color: "var(--ivory)" }}>{scenes.length}</strong> shots
          </span>
          <span className="muted">·</span>
          <span className="tabular" style={{ fontSize: 12.5, color: tv.all_fit ? "var(--success)" : "var(--warning)" }}>
            {tv.total_planned_duration_sec ?? 0}s / {targetDurSec}s · {tv.all_fit ? "All Fit" : `${tv.mismatch_count} timing warn`}
          </span>
          {(pkt.packet_history_count || 0) > 0 && (
            <>
              <span className="muted">·</span>
              <span className="muted mono" style={{ fontSize: 11.5 }}>{pkt.packet_history_count} archived</span>
            </>
          )}
        </div>

        <div className="btn-row" style={{ gap: 6 }}>
          <input
            className="input tabular"
            type="number"
            min={10}
            max={1800}
            title="Target runtime (seconds)"
            style={{ width: 60, height: 28, fontSize: 12 }}
            value={targetDurSec}
            onChange={(e) => setTargetDurSec(Math.max(5, Number(e.target.value) || 30))}
          />
          <select
            className="input"
            style={{ width: 98, height: 28, fontSize: 12 }}
            value={serviceKey}
            onChange={(e) => setServiceKey(e.target.value as "claude" | "chatgpt" | "gemini")}
          >
            <option value="claude">Claude</option>
            <option value="chatgpt">ChatGPT</option>
            <option value="gemini">Gemini</option>
          </select>
          <button
            className="btn primary sm"
            disabled={busy !== null}
            onClick={() => void generateInBrowser(serviceKey)}
          >
            <Play size={11} />
            {busy === `gen-${serviceKey}` ? "Directing…" : "Generate Packet"}
          </button>

          <div className="studio-menu-wrap">
            <button
              className="btn ghost sm"
              title="More packet actions"
              onClick={() => setShowMoreMenu((v) => !v)}
            >
              <MoreHorizontal size={15} />
            </button>
            {showMoreMenu && (
              <div className="studio-menu-pop">
                <label className="studio-menu-item" style={{ cursor: "pointer" }}>
                  <input type="checkbox" checked={attachRefs} onChange={(e) => setAttachRefs(e.target.checked)} />
                  Attach approved refs
                </label>
                <button className="studio-menu-item" onClick={() => void buildOrCopyPrompt("full")}>
                  <Copy size={12} /> Copy Director Prompt
                </button>
                <button
                  className="studio-menu-item"
                  onClick={() => {
                    setShowRawPaste((v) => !v);
                    setShowMoreMenu(false);
                  }}
                >
                  {showRawPaste ? "Hide JSON Paste" : "Paste Packet JSON"}
                </button>
                {!tv.all_fit && (
                  <button className="studio-menu-item" onClick={() => void buildOrCopyPrompt("tighten_timing")}>
                    <Wand2 size={12} /> Copy Tighten Timing Prompt
                  </button>
                )}
                <button
                  className="studio-menu-item"
                  onClick={() => {
                    void savePastedOrEditedPacket();
                    setShowMoreMenu(false);
                  }}
                >
                  Save All Edits
                </button>
                {(pkt.gate1?.approved || scenes.length > 0 || (pkt.packet_history_count || 0) > 0) && (
                  <button
                    className="studio-menu-item danger"
                    onClick={() => {
                      setShowReverseModal(true);
                      setShowMoreMenu(false);
                    }}
                  >
                    <RotateCcw size={12} /> Reverse Gate 1 &amp; Start Fresh
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Validation Errors (only shown when actually failing) */}
      {(val.errors || []).length > 0 && (
        <div className="banner warn" style={{ flexWrap: "wrap", justifyContent: "space-between", gap: 8 }}>
          <div style={{ display: "inline-flex", alignItems: "flex-start", gap: 6, flex: 1, minWidth: 220 }}>
            <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
            <span><strong>{val.errors.length} issue(s):</strong> {(val.errors as string[]).join(" • ")}</span>
          </div>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("patch-errors");
              try {
                const res = await apiSend<any>(`/api/packets/projects/${project.id}/patch-validation-errors`, "POST", {
                  service_key: pkt.generator_service || "claude",
                });
                if (res.packet) setPkt(res.packet);
                if (res.status === "SUCCEEDED" || res.status === "NO_ERRORS") {
                  onNotice("ok", res.patched_count > 0 ? `Auto-patched ${res.patched_count} field(s) in Claude.` : res.message);
                } else {
                  onNotice("warn", res.message || "Could not patch remaining errors — review manually.");
                }
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <Wand2 size={12} /> {busy === "patch-errors" ? "Patching…" : "Fix Errors in Claude (Patch Only)"}
          </button>
        </div>
      )}

      {/* Optional Prompt / Manual JSON Paste Panel */}
      {(promptPreview || showRawPaste) && (
        <div className="session-card" style={{ gap: 10 }}>
          {promptPreview && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <span className="director-field-label" style={{ marginBottom: 0 }}>Director Prompt</span>
                <button className="btn ghost sm" onClick={() => setPromptPreview("")}><X size={12} /></button>
              </div>
              <textarea className="input mono" rows={5} value={promptPreview} onChange={(e) => setPromptPreview(e.target.value)} />
            </div>
          )}
          {showRawPaste && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                <span className="director-field-label" style={{ marginBottom: 0 }}>Paste Production Packet JSON</span>
                <button className="btn ghost sm" onClick={() => setShowRawPaste(false)}><X size={12} /></button>
              </div>
              <textarea
                className="input mono"
                rows={5}
                placeholder='{"concept": ..., "script": ..., "music_direction": ..., "scenes": [...], "thumbnail_prompt": ..., "seo": ...}'
                value={rawPaste}
                onChange={(e) => setRawPaste(e.target.value)}
              />
              <div className="btn-row" style={{ marginTop: 8 }}>
                <button className="btn primary sm" disabled={busy !== null || !rawPaste.trim()} onClick={() => void savePastedOrEditedPacket()}>
                  Validate &amp; Apply JSON
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* HERO: Calm Boords / Frame.io Storyboard Grid */}
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: "var(--silver)" }}>
            Storyboard ({scenes.length}) — click any shot to edit in Inspector
          </span>
          {scenes.length > 0 && (
            <button className="btn ghost sm" disabled={busy !== null} onClick={() => void savePastedOrEditedPacket()}>
              {busy === "save" ? "Saving…" : "Save Changes"}
            </button>
          )}
        </div>

        {scenes.length === 0 ? (
          <EmptyState message="No shots yet. Click 'Generate Packet' above to direct your Short with Claude." />
        ) : (
          <div className="storyboard-grid">
            {scenes.map((sc: any, idx: number) => {
              const tInfo = sc.timing || {};
              const fitStatus = tInfo.status || "SILENT";
              const fitColor = fitStatus === "FITS" ? "var(--success)" : fitStatus === "SILENT" ? "var(--silver)" : "var(--warning)";
              const firstRef = (sc.matched_refs || [])[0];
              const isSelected = selectedSceneIdx === idx;
              const camShort = `${(sc.camera_start_angle || sc.camera_angle || "side").replace(/_/g, " ")} → ${(sc.camera_movement || "static").replace(/smooth_|locked_/g, "").replace(/_/g, " ")}`;
              return (
                <button
                  key={sc.scene_number || idx}
                  type="button"
                  className={`shot-card ${isSelected ? "selected" : ""}`}
                  onClick={() => setSelectedSceneIdx(idx)}
                >
                  <div className="shot-card-top">
                    <strong className="tabular" style={{ color: "var(--ivory)" }}>
                      S{sc.scene_number} · {sc.target_duration_sec ?? 5}s
                    </strong>
                    <span className="tabular" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <span>{sc.estimated_credits ?? 0} cr</span>
                      <span style={{ color: fitColor, fontWeight: 600 }}>{fitStatus}</span>
                    </span>
                  </div>
                  <div className="shot-card-thumb">
                    {firstRef?.id ? (
                      <img src={`/api/visual/assets/${firstRef.id}/file`} alt={sc.character_layout_ref} />
                    ) : (
                      <span className="mono muted" style={{ fontSize: 11 }}>{sc.character_layout_ref || "shot"}</span>
                    )}
                  </div>
                  <div className="shot-card-body">
                    <div className="shot-card-line">
                      {sc.narration_line || <span className="muted">(Silent shot)</span>}
                    </div>
                    <div className="shot-card-meta" title={`${camShort} · ${sc.emotion_state || ""} · ${sc.music_cue || ""}`}>
                      {camShort}
                      {sc.emotion_state ? ` · ${sc.emotion_state}` : ""}
                      {sc.music_cue ? ` · ${sc.music_cue}` : ""}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Quiet Progressive-Disclosure Accordions (Script, Music Direction, Thumbnail & SEO) */}
      <div style={{ display: "flex", flexDirection: "column", borderTop: "1px solid var(--border)" }}>
        {/* Script & Hook */}
        <div style={{ borderBottom: "1px solid var(--border)" }}>
          <button
            type="button"
            className="btn ghost"
            style={{ width: "100%", justifyContent: "space-between", borderRadius: 0, padding: "10px 4px", minHeight: 40 }}
            onClick={() => setExpandScript((v) => !v)}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--ivory)", fontSize: 13 }}>
              {expandScript ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              Script &amp; Hook
              <span className="muted" style={{ fontWeight: 400, fontSize: 12 }}>
                {(pkt.full_script?.opening_hook || pkt.concept?.hook || "Click to edit").slice(0, 68)}
              </span>
            </span>
            <span className="muted tabular" style={{ fontSize: 11.5 }}>{(pkt.full_script?.full_narration || "").split(/\s+/).filter(Boolean).length} words</span>
          </button>
          {expandScript && (
            <div style={{ padding: "0 4px 14px", display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
              <div>
                <span className="director-field-label">Concept Title</span>
                <input
                  className="input"
                  value={pkt.concept?.title || ""}
                  onChange={(e) => setPkt({ ...pkt, concept: { ...pkt.concept, title: e.target.value } })}
                  style={{ marginBottom: 8 }}
                />
                <span className="director-field-label">Opening Hook</span>
                <textarea
                  className="input"
                  rows={2}
                  value={pkt.full_script?.opening_hook || pkt.concept?.hook || ""}
                  onChange={(e) =>
                    setPkt({
                      ...pkt,
                      concept: { ...pkt.concept, hook: e.target.value },
                      full_script: { ...pkt.full_script, opening_hook: e.target.value },
                    })
                  }
                />
              </div>
              <div>
                <span className="director-field-label">Full Spoken Narration</span>
                <textarea
                  className="input"
                  rows={4}
                  value={pkt.full_script?.full_narration || ""}
                  onChange={(e) => setPkt({ ...pkt, full_script: { ...pkt.full_script, full_narration: e.target.value } })}
                />
              </div>
            </div>
          )}
        </div>

        {/* Music Direction */}
        <div style={{ borderBottom: "1px solid var(--border)" }}>
          <button
            type="button"
            className="btn ghost"
            style={{ width: "100%", justifyContent: "space-between", borderRadius: 0, padding: "10px 4px", minHeight: 40 }}
            onClick={() => setExpandMusic((v) => !v)}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--ivory)", fontSize: 13 }}>
              {expandMusic ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              Music Direction
              <span className="muted mono" style={{ fontWeight: 400, fontSize: 11.5 }}>
                {pkt.music_direction?.strategy || "reuse_library"} · {pkt.music_direction?.recommended_library_preset || "hook_to_payoff_arc"}
              </span>
            </span>
          </button>
          {expandMusic && (
            <div style={{ padding: "0 4px 14px", display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 10 }}>
                <div>
                  <span className="director-field-label">Strategy</span>
                  <select
                    className="input"
                    value={pkt.music_direction?.strategy || "reuse_library"}
                    onChange={(e) => setPkt({ ...pkt, music_direction: { ...(pkt.music_direction || {}), strategy: e.target.value } })}
                  >
                    <option value="reuse_library">reuse_library</option>
                    <option value="generate_custom">generate_custom</option>
                  </select>
                </div>
                <div>
                  <span className="director-field-label">Preset</span>
                  <select
                    className="input"
                    value={pkt.music_direction?.recommended_library_preset || "calkith_hook_fix_bed"}
                    onChange={(e) => setPkt({ ...pkt, music_direction: { ...(pkt.music_direction || {}), recommended_library_preset: e.target.value } })}
                  >
                    <option value="calkith_hook_fix_bed">calkith_hook_fix_bed (104 BPM · Form Fix)</option>
                    <option value="calkith_mobility_flow">calkith_mobility_flow (88 BPM · Mobility)</option>
                    <option value="calkith_motivation_drive">calkith_motivation_drive (116 BPM · Drive)</option>
                    <option value="calkith_hook_impact_stinger">calkith_hook_impact_stinger (3s · Hook Hit)</option>
                    <option value="calkith_breakthrough_swell">calkith_breakthrough_swell (10s · Swell)</option>
                    <option value="hook_to_payoff_arc">hook_to_payoff_arc (legacy)</option>
                    <option value="subtle_focus_bed">subtle_focus_bed (legacy)</option>
                    <option value="sudden_elevation_swell">sudden_elevation_swell (legacy)</option>
                  </select>
                </div>
                <div>
                  <span className="director-field-label">Elevation Notes</span>
                  <input
                    className="input"
                    value={pkt.music_direction?.elevation_timestamp_notes || ""}
                    onChange={(e) => setPkt({ ...pkt, music_direction: { ...(pkt.music_direction || {}), elevation_timestamp_notes: e.target.value } })}
                  />
                </div>
              </div>
              <textarea
                className="input mono"
                rows={2}
                value={pkt.music_direction?.custom_flow_music_prompt || ""}
                onChange={(e) => setPkt({ ...pkt, music_direction: { ...(pkt.music_direction || {}), custom_flow_music_prompt: e.target.value } })}
              />
              <div className="btn-row">
                <button
                  className="btn sm"
                  onClick={async () => {
                    try {
                      const md = pkt.music_direction || {};
                      const raw = String(md.custom_flow_music_prompt || "");
                      const bpmMatch = raw.match(/(\d{2,3})\s*BPM/i);
                      const jsonPayload = JSON.stringify(
                        {
                          genre_mood: "minimalist calm coaching lo-fi",
                          tempo_bpm: bpmMatch ? Number(bpmMatch[1]) : 104,
                          key_feel: "warm focused minor-to-bright lift",
                          duration_sec: Number(pkt.target_duration_sec || 35),
                          instruments: "muted kick, light snap percussion, warm sub-bass, soft synth pulse",
                          dynamic_arc: md.elevation_timestamp_notes || raw || "hook hit -> subtle bed -> mute drop -> payoff swell",
                          vocals: "instrumental only, no vocals",
                        },
                        null,
                        2
                      );
                      await navigator.clipboard.writeText(jsonPayload);
                      onNotice("ok", "Copied Flow Music 7-key JSON prompt.");
                    } catch { /* ignore */ }
                  }}
                >
                  <Copy size={12} /> Copy Flow Music Prompt
                </button>
                <button
                  className="btn sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("open-flow-music");
                    try {
                      const res = await apiSend<any>(`/api/editing/projects/${project.id}/generate-flow-music`, "POST", {
                        custom_prompt: pkt.music_direction?.custom_flow_music_prompt || undefined,
                      });
                      onNotice("ok", res.message);
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <Play size={12} /> Open in Flow Music
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Thumbnail & SEO */}
        <div style={{ borderBottom: "1px solid var(--border)" }}>
          <button
            type="button"
            className="btn ghost"
            style={{ width: "100%", justifyContent: "space-between", borderRadius: 0, padding: "10px 4px", minHeight: 40 }}
            onClick={() => setExpandThumbSeo((v) => !v)}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--ivory)", fontSize: 13 }}>
              {expandThumbSeo ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              Thumbnail Prompt &amp; Shorts SEO
              <span className="muted" style={{ fontWeight: 400, fontSize: 12 }}>
                {(seo.title || project.title).slice(0, 52)}
              </span>
            </span>
          </button>
          {expandThumbSeo && (
            <div style={{ padding: "0 4px 14px", display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                  <span className="director-field-label" style={{ marginBottom: 0 }}>ChatGPT Thumbnail Prompt (0 cr)</span>
                  <button
                    className="btn sm"
                    disabled={busy !== null}
                    onClick={async () => {
                      setBusy("thumb-cg");
                      try {
                        const res = await apiSend<any>(`/api/packets/projects/${project.id}/thumbnail-chatgpt`, "POST", {
                          custom_prompt: pkt.thumbnail_prompt,
                          attach_approved_ref: true,
                        });
                        onNotice("ok", res.message);
                      } catch (err) {
                        onNotice("error", err instanceof Error ? err.message : String(err));
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    <ImageIcon size={12} /> Send to ChatGPT
                  </button>
                </div>
                <textarea
                  className="input mono"
                  rows={4}
                  value={pkt.thumbnail_prompt || ""}
                  onChange={(e) => setPkt({ ...pkt, thumbnail_prompt: e.target.value })}
                />
              </div>
              <div>
                <span className="director-field-label">SEO Title (mistake/fix in first 45c)</span>
                <input
                  className="input"
                  value={seo.title || ""}
                  onChange={(e) => setPkt({ ...pkt, seo: { ...seo, title: e.target.value } })}
                  style={{ marginBottom: 8 }}
                />
                <span className="director-field-label">Description</span>
                <textarea
                  className="input"
                  rows={3}
                  value={seo.description || ""}
                  onChange={(e) => setPkt({ ...pkt, seo: { ...seo, description: e.target.value } })}
                />
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Calm Single-Line Gate 1 Sign-Off */}
      <div className="studio-gate-bar">
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--ivory)", cursor: "pointer" }}>
            <input type="checkbox" checked={safetyChecked} onChange={(e) => setSafetyChecked(e.target.checked)} />
            Form-safety &amp; cues verified
          </label>
          {!tv.all_fit && (
            <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 11.5, color: "var(--warning)", cursor: "pointer" }}>
              <input type="checkbox" checked={allowTimingOverride} onChange={(e) => setAllowTimingOverride(e.target.checked)} />
              Override timing warning
            </label>
          )}
        </div>
        <div className="btn-row">
          <input
            className="input"
            style={{ width: 190, height: 30, fontSize: 12 }}
            placeholder="Optional note…"
            value={gateNotes}
            onChange={(e) => setGateNotes(e.target.value)}
          />
          <button
            className="btn primary"
            disabled={busy !== null || !safetyChecked || !val.valid}
            onClick={() => void approveGate1()}
          >
            <CheckCircle2 size={14} /> {pkt.gate1?.approved ? "Re-Approve Gate 1" : "Approve Gate 1 → Clips"}
          </button>
        </div>
      </div>

      {/* Slide-Over Right-Side Shot Inspector Drawer */}
      {activeSc && selectedSceneIdx !== null && (
        <div className="inspector-backdrop" onClick={() => setSelectedSceneIdx(null)}>
          <aside className="inspector-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="inspector-head">
              <div>
                <strong style={{ fontSize: 14, color: "var(--ivory)" }}>
                  Shot S{activeSc.scene_number} Inspector
                </strong>
                <div className="mono muted" style={{ fontSize: 11 }}>
                  {activeSc.character_layout_ref} · {activeSc.tempo_cue || "no tempo"}
                </div>
              </div>
              <button className="btn ghost sm" onClick={() => setSelectedSceneIdx(null)} title="Close (Esc)">
                <X size={15} />
              </button>
            </div>

            <div className="inspector-body">
              <div className="inspector-section">
                <div style={{ display: "grid", gridTemplateColumns: "1.4fr 0.6fr", gap: 8 }}>
                  <div>
                    <span className="director-field-label">Source</span>
                    <select
                      className="input"
                      value={activeSc.source_type || "google_flow"}
                      onChange={(e) => patchScene(selectedSceneIdx, { source_type: e.target.value })}
                    >
                      <option value="google_flow">google_flow (10 cr)</option>
                      <option value="local_meme_or_stock">local_meme_or_stock (0 cr)</option>
                      <option value="still_diagram_card">still_diagram_card (0 cr)</option>
                    </select>
                  </div>
                  <div>
                    <span className="director-field-label">Duration (s)</span>
                    <input
                      className="input tabular"
                      type="number"
                      min={1}
                      max={60}
                      step={0.5}
                      value={activeSc.target_duration_sec ?? 5}
                      onChange={(e) => patchScene(selectedSceneIdx, { target_duration_sec: Number(e.target.value) || 5 })}
                    />
                  </div>
                </div>
                {activeSc.source_type === "still_diagram_card" && (
                  <button className="btn sm" disabled={busy !== null} onClick={() => void renderDiagramCard(activeSc.scene_number)}>
                    Render 0-Credit Diagram Card
                  </button>
                )}
                <div>
                  <span className="director-field-label">Narration Line</span>
                  <textarea
                    className="input"
                    rows={3}
                    value={activeSc.narration_line || ""}
                    onChange={(e) => patchScene(selectedSceneIdx, { narration_line: e.target.value })}
                  />
                </div>
              </div>

              <div className="inspector-section">
                <div>
                  <span className="director-field-label">Scene Environment (Bounded Micro-Setting)</span>
                  <input
                    className="input"
                    value={activeSc.scene_environment || activeSc.environment || ""}
                    onChange={(e) => patchScene(selectedSceneIdx, { scene_environment: e.target.value, environment: e.target.value })}
                  />
                </div>
                {activeSc.matched_ref_path && (
                  <button
                    className="btn sm"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(activeSc.matched_ref_path);
                        onNotice("ok", `Copied S${activeSc.scene_number} ref path.`);
                      } catch { /* ignore */ }
                    }}
                  >
                    <Copy size={11} /> Copy Approved Ref Path
                  </button>
                )}
              </div>

              <div className="inspector-section">
                <span className="director-field-label">3D Orbital Camera (max 90°)</span>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Start Angle</span>
                    <select
                      className="input"
                      value={activeSc.camera_start_angle || "side_profile_right"}
                      onChange={(e) => patchScene(selectedSceneIdx, { camera_start_angle: e.target.value })}
                    >
                      {CAMERA_ANGLES.map((a) => <option key={a} value={a}>{a}</option>)}
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>End Angle</span>
                    <select
                      className="input"
                      value={activeSc.camera_end_angle || activeSc.camera_start_angle || "side_profile_right"}
                      onChange={(e) => patchScene(selectedSceneIdx, { camera_end_angle: e.target.value })}
                    >
                      {CAMERA_ANGLES.map((a) => <option key={a} value={a}>{a}</option>)}
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Movement</span>
                    <select
                      className="input"
                      value={activeSc.camera_movement || "locked_static"}
                      onChange={(e) => patchScene(selectedSceneIdx, { camera_movement: e.target.value })}
                    >
                      {CAMERA_MOVES.map((m) => <option key={m} value={m}>{m}</option>)}
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Speed</span>
                    <select
                      className="input"
                      value={activeSc.camera_speed || "very_slow_steady"}
                      onChange={(e) => patchScene(selectedSceneIdx, { camera_speed: e.target.value })}
                    >
                      <option value="very_slow_steady">very_slow_steady</option>
                      <option value="smooth_cinematic">smooth_cinematic</option>
                    </select>
                  </div>
                </div>
              </div>

              <div className="inspector-section">
                <span className="director-field-label">Emotion, Voice &amp; Music</span>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Emotion</span>
                    <select
                      className="input"
                      value={activeSc.emotion_state || ""}
                      onChange={(e) => patchScene(selectedSceneIdx, { emotion_state: e.target.value })}
                    >
                      <option value="">Emotion…</option>
                      {(pkt.available_emotions || []).map((em: any) => (
                        <option key={em.emotion_key} value={em.emotion_key}>{em.label || em.emotion_key}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Intensity</span>
                    <select
                      className="input"
                      value={activeSc.emotion_intensity || "moderate"}
                      onChange={(e) => patchScene(selectedSceneIdx, { emotion_intensity: e.target.value })}
                    >
                      <option value="subtle">subtle</option>
                      <option value="moderate">moderate</option>
                      <option value="intense">intense</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Music Cue</span>
                    <select
                      className="input"
                      value={activeSc.music_cue || "SUBTLE_BED"}
                      onChange={(e) => patchScene(selectedSceneIdx, { music_cue: e.target.value })}
                    >
                      <option value="SUDDEN_HIT">SUDDEN_HIT</option>
                      <option value="SUBTLE_BED">SUBTLE_BED</option>
                      <option value="MUTE_DROP">MUTE_DROP</option>
                      <option value="ELEVATE_SWELL">ELEVATE_SWELL</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Voice Tone</span>
                    <select
                      className="input"
                      value={activeSc.voice_tone || "MIDDLE_EXPLAIN"}
                      onChange={(e) => patchScene(selectedSceneIdx, { voice_tone: e.target.value })}
                    >
                      <option value="HOOK_PUNCH">HOOK_PUNCH (+1.5 dB · 1.00x)</option>
                      <option value="EMPATHETIC_MISTAKE">EMPATHETIC_MISTAKE (-1.5 dB · 0.97x)</option>
                      <option value="MIDDLE_EXPLAIN">MIDDLE_EXPLAIN (0.0 dB · 0.98x)</option>
                      <option value="SLOW_TEACH">SLOW_TEACH (-2.5 dB · 0.95x)</option>
                      <option value="BREAKTHROUGH_LIFT">BREAKTHROUGH_LIFT (+1.0 dB · 1.00x)</option>
                      <option value="WARM_CLOSE">WARM_CLOSE (-1.5 dB · 0.97x)</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Pause After (sec)</span>
                    <input
                      type="number"
                      step="0.02"
                      min="0.18"
                      max="0.50"
                      className="input tabular"
                      placeholder="Auto"
                      value={activeSc.pause_after_sec ?? ""}
                      onChange={(e) =>
                        patchScene(selectedSceneIdx, {
                          pause_after_sec: e.target.value === "" ? null : Number(e.target.value),
                        })
                      }
                    />
                  </div>
                  <div style={{ gridColumn: "1 / -1" }}>
                    <span className="muted" style={{ fontSize: 10.5 }}>Emphasis Words (1–2 comma-separated)</span>
                    <input
                      className="input"
                      placeholder="e.g., elbow, flare"
                      value={Array.isArray(activeSc.emphasis_words) ? activeSc.emphasis_words.join(", ") : (activeSc.emphasis_words || "")}
                      onChange={(e) =>
                        patchScene(selectedSceneIdx, {
                          emphasis_words: e.target.value
                            .split(",")
                            .map((w) => w.trim())
                            .filter(Boolean)
                            .slice(0, 2),
                        })
                      }
                    />
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Pacing Mode</span>
                    <select
                      className="input"
                      value={activeSc.pacing_mode || "NORMAL"}
                      onChange={(e) => patchScene(selectedSceneIdx, { pacing_mode: e.target.value })}
                    >
                      {pacingOptions.map((pm) => <option key={pm} value={pm}>{pm}</option>)}
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Envelope</span>
                    <select
                      className="input"
                      value={activeSc.music_envelope || "REDUCE"}
                      onChange={(e) => patchScene(selectedSceneIdx, { music_envelope: e.target.value })}
                    >
                      {envelopeOptions.map((me) => <option key={me} value={me}>{me}</option>)}
                    </select>
                  </div>
                </div>
              </div>

              <div className="inspector-section">
                <span className="director-field-label">Visual Cues &amp; Highlights</span>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Visual Mark</span>
                    <select
                      className="input"
                      value={activeSc.visual_mark || "none"}
                      onChange={(e) => patchScene(selectedSceneIdx, { visual_mark: e.target.value })}
                    >
                      <option value="none">none</option>
                      <option value="x_wrong">x_wrong (Crimson X)</option>
                      <option value="check_correct">check_correct (Emerald ✓)</option>
                      <option value="x_vs_check">x_vs_check (Split)</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Caption Color Role</span>
                    <select
                      className="input"
                      value={activeSc.caption_color_role || "neutral"}
                      onChange={(e) => patchScene(selectedSceneIdx, { caption_color_role: e.target.value })}
                    >
                      <option value="neutral">neutral (#191B18)</option>
                      <option value="mistake_pain">mistake_pain (#C92A2A)</option>
                      <option value="correct_fix">correct_fix (#1B7F4B)</option>
                      <option value="muscle_focus">muscle_focus (#C85A0E)</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Pain Highlight Style</span>
                    <select
                      className="input"
                      value={activeSc.pain_highlight_style || "none"}
                      onChange={(e) => patchScene(selectedSceneIdx, { pain_highlight_style: e.target.value })}
                    >
                      <option value="none">none</option>
                      <option value="red_joint_ring">red_joint_ring</option>
                      <option value="red_pinch_lines">red_pinch_lines</option>
                    </select>
                  </div>
                  <div>
                    <span className="muted" style={{ fontSize: 10.5 }}>Muscle Highlight</span>
                    <select
                      className="input"
                      value={activeSc.muscle_highlight_color || "amber_tension"}
                      onChange={(e) => patchScene(selectedSceneIdx, { muscle_highlight_color: e.target.value })}
                    >
                      <option value="amber_tension">amber_tension (Burnt Amber)</option>
                      <option value="none">none</option>
                    </select>
                  </div>
                  <div style={{ gridColumn: "1 / -1" }}>
                    <span className="muted" style={{ fontSize: 10.5 }}>Bone / Joint Pain Zone (separate from muscle)</span>
                    <input
                      className="input"
                      placeholder="e.g., lower cervical spine"
                      value={activeSc.bone_pain_zone || ""}
                      onChange={(e) =>
                        patchScene(selectedSceneIdx, {
                          bone_pain_zone: e.target.value.trim() ? e.target.value : null,
                        })
                      }
                    />
                  </div>
                </div>
              </div>

              <div className="inspector-section">
                <span className="director-field-label">Secondary Drawing Subject</span>
                <select
                  className="input"
                  value={(activeSc.secondary_subject || {}).type || "none"}
                  onChange={(e) =>
                    patchScene(selectedSceneIdx, {
                      secondary_subject: { ...(activeSc.secondary_subject || { description: "", placement: "" }), type: e.target.value },
                    })
                  }
                >
                  <option value="none">none</option>
                  <option value="ghosted_pose_comparison">ghosted_pose_comparison</option>
                  <option value="minimal_anatomy_diagram">minimal_anatomy_diagram</option>
                  <option value="clean_sketch_figure">clean_sketch_figure</option>
                  <option value="progression_inset">progression_inset</option>
                </select>
                {((activeSc.secondary_subject || {}).type || "none") !== "none" && (
                  <>
                    <input
                      className="input"
                      placeholder="Description"
                      value={(activeSc.secondary_subject || {}).description || ""}
                      onChange={(e) =>
                        patchScene(selectedSceneIdx, {
                          secondary_subject: { ...(activeSc.secondary_subject || {}), description: e.target.value },
                        })
                      }
                    />
                    <input
                      className="input"
                      placeholder="Placement"
                      value={(activeSc.secondary_subject || {}).placement || ""}
                      onChange={(e) =>
                        patchScene(selectedSceneIdx, {
                          secondary_subject: { ...(activeSc.secondary_subject || {}), placement: e.target.value },
                        })
                      }
                    />
                  </>
                )}

                {(pkt?.available_props || []).length > 0 && (
                  <div style={{ marginTop: 6 }}>
                    <span className="director-field-label">Props</span>
                    <div className="btn-row" style={{ flexWrap: "wrap", gap: 4 }}>
                      <button
                        type="button"
                        className={`badge ${(activeSc.props_in_scene || []).length === 0 ? "ok" : ""}`}
                        style={{ cursor: "pointer" }}
                        onClick={() => patchScene(selectedSceneIdx, { props_in_scene: [] })}
                      >
                        None
                      </button>
                      {(pkt.available_props || []).map((pr: any) => {
                        const list: string[] = Array.isArray(activeSc.props_in_scene) ? activeSc.props_in_scene : [];
                        const isOn = list.includes(pr.prop_key);
                        return (
                          <button
                            type="button"
                            key={pr.prop_key}
                            className={`badge mono ${isOn ? "info" : ""}`}
                            style={{ cursor: "pointer", opacity: isOn ? 1 : 0.6 }}
                            onClick={() =>
                              patchScene(selectedSceneIdx, {
                                props_in_scene: isOn ? list.filter((k) => k !== pr.prop_key) : [...list, pr.prop_key],
                              })
                            }
                          >
                            {pr.prop_key}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>

              <div className="inspector-section">
                <span className="director-field-label">9-Field Body Placement &amp; Sketch Art Cue</span>
                {[
                  ["exercise_name", "Exercise Name"],
                  ["body_orientation", "Body Orientation"],
                  ["head_and_neck_placement", "Head & Neck"],
                  ["arms_and_hands_placement", "Arms & Hands"],
                  ["legs_and_feet_placement", "Legs & Feet"],
                  ["glued_contact_points", "Glued Contact Points"],
                  ["forbidden_movements", "Forbidden Movements"],
                  ["start_motion_end", "Start -> Motion -> End"],
                  ["sketch_art_cue", "Sketch Art Cue"],
                ].map(([field, lbl]) => (
                  <div key={field}>
                    <span className="muted" style={{ fontSize: 10.5 }}>{lbl}</span>
                    <input
                      className="input"
                      value={activeSc[field] || ""}
                      onChange={(e) => patchScene(selectedSceneIdx, { [field]: e.target.value })}
                    />
                  </div>
                ))}
              </div>
            </div>

            <div className="inspector-foot">
              <button className="btn ghost sm" onClick={() => setSelectedSceneIdx(null)}>Close</button>
              <button className="btn primary sm" disabled={busy !== null} onClick={() => void savePastedOrEditedPacket()}>
                {busy === "save" ? "Saving…" : "Save Changes"}
              </button>
            </div>
          </aside>
        </div>
      )}

      {/* 2-Step Confirmation Modal for Gate 1 Reverse & Reset */}
      {showReverseModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal" style={{ maxWidth: 480, display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <AlertTriangle size={17} color="var(--error)" />
              <strong style={{ fontSize: 14.5, color: "var(--ivory)" }}>Reverse Gate 1 &amp; Start Fresh?</strong>
            </div>
            <div style={{ fontSize: 12.5, color: "var(--silver)", lineHeight: 1.55 }}>
              <div><strong>Archived (SUPERSEDED):</strong> Current packet + script snapshot (v{(pkt.packet_history_count || 0) + 1}).</div>
              <div><strong>Reset:</strong> Gate 1/2 approvals, safety checkbox, stage → <code>SCRIPT_DRAFT</code>.</div>
              <div><strong>Preserved:</strong> Title, channel, <code>validated_research</code>, and all reusable Channel Brain assets.</div>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5 }}>
              <input type="checkbox" checked={reverseClearScenes} onChange={(e) => setReverseClearScenes(e.target.checked)} />
              Clear stale draft scenes &amp; project <code>timing.json</code>
            </label>
            <input
              className="input"
              placeholder="Optional reason…"
              value={reverseReason}
              onChange={(e) => setReverseReason(e.target.value)}
            />
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button className="btn sm" onClick={() => setShowReverseModal(false)}>Cancel</button>
              <button className="btn danger sm" disabled={busy === "reverse-g1"} onClick={() => void reverseGate1()}>
                {busy === "reverse-g1" ? "Resetting…" : "Confirm Reverse & Reset"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function Gate2ReviewPanel({
  project,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [pkt, setPkt] = useState<any>(null);
  const [followAlong, setFollowAlong] = useState(false);
  const [syntheticDisclosed, setSyntheticDisclosed] = useState(false);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  const loadPacket = useCallback(async () => {
    try {
      const data = await apiGet<any>(`/api/packets/projects/${project.id}`);
      setPkt(data);
      setFollowAlong(Boolean(data?.gate2?.follow_along_checked));
      setSyntheticDisclosed(Boolean(data?.gate2?.synthetic_content_disclosed));
    } catch {
      /* ignore */
    }
  }, [project.id]);

  useEffect(() => {
    void loadPacket();
  }, [loadPacket, project.stage]);

  const approveGate2 = async () => {
    setBusy("approve-g2");
    try {
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/gate2/approve`, "POST", {
        follow_along_checked: followAlong,
        synthetic_content_disclosed: syntheticDisclosed,
        notes: notes.trim(),
      });
      setPkt(res);
      onNotice("ok", `Gate 2 approved (${res.project_stage}).`);
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  if (!pkt) return null;
  const g2 = pkt.gate2 || {};
  const checks: any[] = g2.qa_report?.checks || [];
  const seo = pkt.seo || {};

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 10,
          flexWrap: "wrap",
          paddingBottom: 10,
          borderBottom: "1px solid var(--border)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <StatusBadge
            status={g2.approved ? "APPROVED" : "WAITING_FOR_APPROVAL"}
            label={g2.approved ? "Gate 2 Approved" : "Final Review"}
          />
          <span className="muted" style={{ fontSize: 12 }}>Any render/thumbnail/SEO edit reopens Gate 2.</span>
        </div>
        <button className="btn ghost sm" onClick={() => void loadPacket()}>
          <RefreshCw size={12} /> Refresh
        </button>
      </div>

      <div className="grid-2" style={{ gap: 16 }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <strong style={{ fontSize: 12.5, color: "var(--silver)" }}>
            <Film size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
            Rendered Video &amp; QA
          </strong>
          {g2.has_rendered_video ? (
            <video
              controls
              src={`/api/editing/projects/${project.id}/render-file`}
              style={{ width: "100%", maxHeight: 340, borderRadius: "var(--r-md)", background: "#000", border: "1px solid var(--border)" }}
            />
          ) : (
            <EmptyState message="Render your timeline inside 'Timeline, Audio & Music Edit' first." />
          )}
          <div className="btn-row" style={{ flexWrap: "wrap" }}>
            {checks.map((c: any, idx: number) => (
              <span key={idx} className={`badge ${c.status === "PASS" ? "ok" : "warn"}`} title={c.detail || c.details || ""}>
                {c.check || c.name}: {c.status}
              </span>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: 12.5, color: "var(--silver)" }}>
              <ImageIcon size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Thumbnail (0 cr)
            </strong>
            <button
              className="btn sm"
              disabled={busy !== null}
              onClick={async () => {
                setBusy("thumb-cg2");
                try {
                  const res = await apiSend<any>(`/api/packets/projects/${project.id}/thumbnail-chatgpt`, "POST", {
                    attach_approved_ref: true,
                  });
                  onNotice("ok", res.message);
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <Sparkles size={11} /> Generate in ChatGPT
            </button>
          </div>
          {g2.has_thumbnail ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, alignItems: "flex-start" }}>
              <img
                src={`/api/publishing/projects/${project.id}/thumbnail?t=${encodeURIComponent(g2.thumbnail_path || "")}`}
                alt="Thumbnail preview"
                style={{ maxHeight: 240, borderRadius: "var(--r-md)", border: "1px solid var(--border)", objectFit: "contain", background: "#000" }}
              />
              <button
                className="btn danger sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("del-thumb2");
                  try {
                    await apiSend(`/api/publishing/projects/${project.id}/thumbnail`, "DELETE");
                    onNotice("info", "Deleted thumbnail image.");
                    await loadPacket();
                    await onRefresh();
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Trash2 size={12} /> Delete Thumbnail
              </button>
            </div>
          ) : (
            <EmptyState message="No thumbnail uploaded yet." />
          )}
          <div className="muted" style={{ fontSize: 12 }}>
            <strong>Title:</strong> {seo.title || project.title}
          </div>
        </div>
      </div>

      <div className="studio-gate-bar">
        <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--ivory)", cursor: "pointer" }}>
            <input type="checkbox" checked={followAlong} onChange={(e) => setFollowAlong(e.target.checked)} />
            Physical Follow-Along Check verified
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--silver)", cursor: "pointer" }}>
            <input type="checkbox" checked={syntheticDisclosed} onChange={(e) => setSyntheticDisclosed(e.target.checked)} />
            YouTube altered / synthetic content disclosure
          </label>
        </div>
        <div className="btn-row">
          <input
            className="input"
            style={{ width: 190, height: 30, fontSize: 12 }}
            placeholder="Optional note…"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
          <button
            className="btn primary"
            disabled={busy !== null || !followAlong || !g2.has_rendered_video || !g2.has_thumbnail}
            onClick={() => void approveGate2()}
          >
            <CheckCircle2 size={14} /> {g2.approved ? "Re-Approve Gate 2" : "Approve Gate 2 → Publish"}
          </button>
        </div>
      </div>
    </div>
  );
}
