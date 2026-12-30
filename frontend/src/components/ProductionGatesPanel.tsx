import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Film,
  Image as ImageIcon,
  Layers,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wand2,
} from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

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
  const [gateNotes, setGateNotes] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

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

  const buildOrCopyPrompt = async (mode: "full" | "tighten_timing") => {
    setBusy(`prompt-${mode}`);
    try {
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/prompt`, "POST", {
        mode,
        target_duration_sec: targetDurSec,
      });
      setPromptPreview(res.prompt || "");
      try {
        await navigator.clipboard.writeText(res.prompt || "");
        onNotice("ok", mode === "tighten_timing" ? "Copied Tighten Timing repair prompt!" : `Built & copied ${targetDurSec}s Production Packet prompt.`);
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
      onNotice("info", `Generating ${targetDurSec}s Production Packet in ${chosenService.toUpperCase()} (auto-repairs schema once if needed)...`);
      const res = await apiSend<any>(`/api/packets/projects/${project.id}/generate`, "POST", {
        service_key: chosenService,
        attach_approved_refs: attachRefs,
        target_duration_sec: targetDurSec,
      });
      if (res.status === "SUCCEEDED") {
        setPkt(res.packet);
        onNotice(
          res.valid ? "ok" : "warn",
          `Production Packet saved via ${chosenService.toUpperCase()}${res.repaired_once ? " (auto-repaired once)" : ""}${res.valid ? "!" : " — check validation notices below."}`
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
            target_duration_sec: targetDurSec,
            ...(extraFields || {}),
          };
      const updated = await apiSend<any>(`/api/packets/projects/${project.id}`, "PUT", payload);
      setPkt(updated);
      if (rawPaste.trim() && !customScenes) setRawPaste("");
      onNotice("ok", updated.gate1?.approved ? "Saved Production Packet." : "Updated Production Packet (Gate 1 synced).");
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
      onNotice("ok", `Rendered 0-credit monochrome diagram card for Scene ${sceneNumber} (${res.mp4_path}).`);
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
        onNotice(
          "warn",
          `Gate 1 approved (${updated.project_stage}), but Kokoro audio-first flagged scene(s) ${af.over_scenes.map((o: any) => o.scene_number).join(", ")} as slightly long — tighten narration in Packet or Editing.`
        );
      } else if (af) {
        onNotice(
          "ok",
          `Gate 1 approved → ${updated.project_stage} + Kokoro timing.json built (${af.voice_id}, ${af.total_duration_sec}s)!`
        );
      } else {
        onNotice("ok", `Gate 1 approved! Project advanced to ${updated.project_stage}.`);
      }
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  if (!pkt) {
    return <EmptyState message="Loading Gate 1 Production Packet..." />;
  }

  const cs = pkt.credit_summary || {};
  const tv = pkt.timing_validation || {};
  const val = pkt.validation || {};
  const seo = pkt.seo || {};
  const scenes: any[] = pkt.scenes || [];
  const creditPct = Math.min(100, Math.round(((cs.total_flow_credits || 0) / Math.max(1, cs.max_flow_credits || 48)) * 100));
  const readiness = pkt.assets_readiness || {};
  const pacingOptions: string[] = pkt.options?.pacing_modes || ["ELEVATE", "NORMAL", "SLOW_TEACH"];
  const envelopeOptions: string[] = pkt.options?.music_envelopes || ["SWELL", "REDUCE", "MUTE_DROP", "DROP_SILENT"];

  return (
    <div className="panel" style={{ borderColor: pkt.gate1?.approved ? "var(--success)" : "var(--ice-blue)" }}>
      <div className="panel-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <Layers size={15} color="var(--ice-blue)" />
            <strong style={{ fontSize: 14.5, color: "var(--ivory)" }}>
              Gate 1 — Pre-Generation Production Packet
            </strong>
            <StatusBadge
              status={pkt.gate1?.approved ? "APPROVED" : "WAITING_FOR_APPROVAL"}
              label={pkt.gate1?.approved ? "GATE 1 APPROVED" : "NEEDS GATE 1 APPROVAL"}
            />
            <span className={`badge tabular ${cs.over_budget ? "warn" : "ok"}`}>
              Flow Credits: {cs.total_flow_credits ?? 0} / {cs.max_flow_credits ?? 48}
            </span>
            <span className={`badge tabular ${(cs.scene_count >= cs.min_scenes && cs.scene_count <= cs.max_scenes) ? "info" : "warn"}`}>
              Scenes: {cs.scene_count ?? 0} ({cs.min_scenes ?? 4}–{cs.max_scenes ?? 6})
            </span>
            <span className={`badge ${tv.all_fit ? "ok" : "warn"}`}>
              Timing: {tv.all_fit ? "ALL FIT (2.3–2.5 wps + 0.35s)" : `${tv.mismatch_count} OVER/SHORT`} • Total: {tv.total_planned_duration_sec ?? 0}s / {targetDurSec}s
            </span>
            <span className={`badge ${readiness.ready ? "ok" : "warn"}`}>
              Assets-First: {readiness.ready ? `READY (${readiness.uploaded_image_count} refs)` : `Missing ${(readiness.missing || []).length}`}
            </span>
          </div>
          <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>
            Single review before generating clips: Concept, Total Seconds, Hook Placement, Cuts &amp; Edits, Narrative w/ Assets, Camera/Elevation, ChatGPT Thumbnail &amp; Shorts SEO.
          </div>
        </div>
        <div className="btn-row">
          <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11.5 }} title="Configured total video runtime in seconds sent to Gemini/ChatGPT/Claude">
            <span className="muted">Target sec:</span>
            <input
              className="input tabular"
              type="number"
              min={10}
              max={1800}
              style={{ width: 62, height: 28, fontSize: 12 }}
              value={targetDurSec}
              onChange={(e) => setTargetDurSec(Math.max(5, Number(e.target.value) || 30))}
            />
          </label>
          <select
            className="input"
            style={{ width: 120, height: 28, fontSize: 12 }}
            value={serviceKey}
            onChange={(e) => setServiceKey(e.target.value as "claude" | "chatgpt" | "gemini")}
          >
            <option value="claude">Claude</option>
            <option value="chatgpt">ChatGPT</option>
            <option value="gemini">Gemini</option>
          </select>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5 }} title="Attach approved @Calkith_Sketch layout reference image(s)">
            <input type="checkbox" checked={attachRefs} onChange={(e) => setAttachRefs(e.target.checked)} />
            Attach Refs
          </label>
          <button className="btn primary sm" disabled={busy !== null} onClick={() => void generateInBrowser(serviceKey)}>
            <Play size={12} /> {busy === `gen-${serviceKey}` ? "Generating..." : `Generate Packet (${serviceKey})`}
          </button>
          <button className="btn sm" disabled={busy !== null} onClick={() => void buildOrCopyPrompt("full")}>
            <Copy size={12} /> Prompt
          </button>
          <button className="btn sm" onClick={() => setShowRawPaste((v) => !v)}>
            {showRawPaste ? "Hide JSON" : "Paste JSON"}
          </button>
        </div>
      </div>

      {/* Credit Meter Bar */}
      <div style={{ marginBottom: 10 }}>
        <div style={{ height: 6, background: "var(--obsidian)", borderRadius: 4, overflow: "hidden", border: "1px solid var(--border)" }}>
          <div
            style={{
              width: `${creditPct}%`,
              height: "100%",
              background: cs.over_budget ? "var(--danger)" : (cs.total_flow_credits > 48 ? "var(--warn)" : "var(--ice-blue)"),
              transition: "width 180ms ease",
            }}
          />
        </div>
      </div>

      {/* Validation Errors / Warnings */}
      {(val.errors || []).length > 0 && (
        <div className="banner warn" style={{ marginBottom: 10 }}>
          <AlertTriangle size={14} />
          <div>
            <strong>Packet Guardrails ({val.errors.length}):</strong>{" "}
            {(val.errors as string[]).join(" • ")}
          </div>
        </div>
      )}
      {(val.warnings || []).length > 0 && (
        <div className="muted" style={{ fontSize: 11.5, marginBottom: 8 }}>
          <strong>Notes:</strong> {(val.warnings as string[]).join(" • ")}
        </div>
      )}

      {!tv.all_fit && (
        <div className="banner warn" style={{ marginBottom: 10, justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          <span>
            <strong>Narration Timing Mismatch:</strong> {tv.mismatch_count} scene(s) fall outside 2.3–2.5 wps + 0.35s breath buffer.
          </span>
          <button className="btn sm" disabled={busy !== null} onClick={() => void buildOrCopyPrompt("tighten_timing")}>
            <Wand2 size={12} /> Tighten Timing Prompt (Copy)
          </button>
        </div>
      )}

      {(promptPreview || showRawPaste) && (
        <div className="session-card" style={{ marginBottom: 10, gap: 8 }}>
          {promptPreview && (
            <>
              <strong style={{ fontSize: 12 }}>Prompt (copy or auto-run in {serviceKey})</strong>
              <textarea className="input mono brain-textarea" rows={5} value={promptPreview} onChange={(e) => setPromptPreview(e.target.value)} />
            </>
          )}
          {showRawPaste && (
            <>
              <strong style={{ fontSize: 12 }}>Paste Production Packet JSON (Manual Fallback)</strong>
              <textarea
                className="input mono brain-textarea"
                rows={5}
                placeholder='Paste JSON {"concept": ..., "script": ..., "scenes": [...], "thumbnail_prompt": ..., "seo": ...}'
                value={rawPaste}
                onChange={(e) => setRawPaste(e.target.value)}
              />
              <div className="btn-row">
                <button className="btn primary sm" disabled={busy !== null || !rawPaste.trim()} onClick={() => void savePastedOrEditedPacket()}>
                  Validate &amp; Apply Pasted JSON
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {/* Concept + Full Script */}
      <div className="bible-grid" style={{ marginBottom: 10 }}>
        <div className="bible-field">
          <div className="field-label-row">
            <span className="field-label">Chosen Concept &amp; Hook</span>
            <span className="field-hint">{pkt.concept?.teaching_point || ""}</span>
          </div>
          <input
            className="input"
            value={pkt.concept?.title || ""}
            placeholder="Concept Title"
            onChange={(e) => setPkt({ ...pkt, concept: { ...pkt.concept, title: e.target.value } })}
            style={{ marginBottom: 6 }}
          />
          <textarea
            className="input brain-textarea"
            rows={2}
            placeholder="Opening Hook..."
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
        <div className="bible-field">
          <div className="field-label-row">
            <span className="field-label">Full Spoken Narration</span>
            <span className="field-hint">Kokoro 2.3–2.5 wps</span>
          </div>
          <textarea
            className="input brain-textarea"
            rows={4}
            placeholder="Complete narration across all scenes..."
            value={pkt.full_script?.full_narration || ""}
            onChange={(e) => setPkt({ ...pkt, full_script: { ...pkt.full_script, full_narration: e.target.value } })}
          />
        </div>
      </div>

      {/* Scene-by-Scene Follow-Along Table */}
      <div className="session-card" style={{ marginBottom: 10 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <strong style={{ fontSize: 12.5 }}>Scene-by-Scene Follow-Along Plan ({scenes.length} scenes)</strong>
          <button className="btn sm" disabled={busy !== null} onClick={() => void savePastedOrEditedPacket()}>
            Save Scene / SEO Edits
          </button>
        </div>
        {scenes.length === 0 ? (
          <EmptyState message="No scenes yet — click Generate Packet (Claude) or Paste JSON above." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Source &amp; Credits</th>
                  <th>@Calkith_Sketch Layout &amp; Angle</th>
                  <th>Biomechanics (Start → End • Tempo • 11 Muscles)</th>
                  <th>Sec &amp; Timing Fit</th>
                  <th>Narration Line</th>
                </tr>
              </thead>
              <tbody>
                {scenes.map((sc: any, idx: number) => {
                  const tInfo = sc.timing || {};
                  const fitStatus = tInfo.status || "SILENT";
                  const badgeKind = fitStatus === "FITS" ? "ok" : fitStatus === "SILENT" ? "info" : "warn";
                  return (
                    <tr key={sc.scene_number || idx}>
                      <td className="tabular"><strong>S{sc.scene_number}</strong></td>
                      <td>
                        <select
                          className="input"
                          style={{ height: 26, fontSize: 11, minWidth: 138, marginBottom: 4 }}
                          value={sc.source_type || "google_flow"}
                          onChange={(e) => {
                            const next = [...scenes];
                            next[idx] = { ...sc, source_type: e.target.value };
                            setPkt({ ...pkt, scenes: next });
                          }}
                        >
                          <option value="google_flow">google_flow (10 cr)</option>
                          <option value="local_meme_or_stock">local_meme_or_stock (0 cr)</option>
                          <option value="still_diagram_card">still_diagram_card (0 cr)</option>
                        </select>
                        <div className="muted tabular" style={{ fontSize: 10.5 }}>
                          Est: <strong>{sc.estimated_credits ?? 0} credits</strong>
                        </div>
                        {sc.source_type === "still_diagram_card" && (
                          <button
                            className="btn sm"
                            style={{ marginTop: 4 }}
                            disabled={busy !== null}
                            onClick={() => void renderDiagramCard(sc.scene_number)}
                          >
                            Render 0-Cr Card
                          </button>
                        )}
                      </td>
                      <td>
                        <div className="mono" style={{ fontSize: 11, color: "var(--ice-blue)" }}>{sc.character_layout_ref}</div>
                        <div className="mono muted" style={{ fontSize: 10.5 }}>{sc.camera_angle} • elev: {sc.elevation || "eye_level"}</div>
                        <div className="muted" style={{ fontSize: 10.5 }} title={sc.environment || ""}>
                          Env: {(sc.environment || "").slice(0, 30)}
                        </div>
                        <div className="muted" style={{ fontSize: 10.5 }} title={sc.hook_placement || ""}>
                          Hook: {(sc.hook_placement || "").slice(0, 28)}
                        </div>
                        <div className="muted" style={{ fontSize: 10.5 }} title={sc.cut_and_edit_plan || sc.scene_to_scene_transition || ""}>
                          Cut/Edit: {(sc.cut_and_edit_plan || sc.scene_to_scene_transition || "hard cut").slice(0, 32)}
                        </div>
                        <div className="muted" style={{ fontSize: 10.5 }} title={sc.narrator_with_assets || ""}>
                          Assets Voice: {(sc.narrator_with_assets || "Narrator w/ pre-default refs").slice(0, 30)}
                        </div>
                        <div style={{ display: "flex", gap: 4, marginTop: 4 }}>
                          <select
                            className="input"
                            style={{ height: 22, fontSize: 10.5, padding: "0 4px" }}
                            title="Scene Audio Pacing Mode"
                            value={sc.pacing_mode || "NORMAL"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, pacing_mode: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            {pacingOptions.map((pm) => (
                              <option key={pm} value={pm}>{pm}</option>
                            ))}
                          </select>
                          <select
                            className="input"
                            style={{ height: 22, fontSize: 10.5, padding: "0 4px" }}
                            title="Scene Music Envelope"
                            value={sc.music_envelope || "REDUCE"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, music_envelope: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            {envelopeOptions.map((me) => (
                              <option key={me} value={me}>{me}</option>
                            ))}
                          </select>
                        </div>
                        {sc.matched_ref_path && (
                          <button
                            className="btn ghost sm"
                            style={{ padding: "2px 6px", marginTop: 3 }}
                            onClick={async () => {
                              try {
                                await navigator.clipboard.writeText(sc.matched_ref_path);
                                onNotice("ok", `Copied S${sc.scene_number} @Calkith_Sketch ref path.`);
                              } catch { /* ignore */ }
                            }}
                          >
                            <Copy size={10} /> Copy Ref Path
                          </button>
                        )}
                      </td>
                      <td style={{ minWidth: 220 }}>
                        <div style={{ fontSize: 11.5 }}>
                          <strong>Start:</strong> {sc.start_position || <span className="muted">missing</span>}
                        </div>
                        <div style={{ fontSize: 11.5 }}>
                          <strong>End:</strong> {sc.end_position || <span className="muted">missing</span>}
                        </div>
                        <div className="btn-row" style={{ marginTop: 3 }}>
                          <span className="badge info mono">{sc.tempo_cue || "NO TEMPO"}</span>
                          {(sc.active_muscles_11_group || []).map((m: string) => (
                            <span key={m} className="badge mono">{m}</span>
                          ))}
                        </div>
                        {(pkt?.available_emotions || []).length > 0 && (
                          <div className="btn-row" style={{ marginTop: 4, flexWrap: "nowrap" }}>
                            <select
                              className="input"
                              title="Scene Emotion"
                              style={{ height: 24, fontSize: 10.5, minWidth: 112 }}
                              value={sc.emotion_state || ""}
                              onChange={(e) => {
                                const next = [...scenes];
                                next[idx] = { ...sc, emotion_state: e.target.value };
                                setPkt({ ...pkt, scenes: next });
                              }}
                            >
                              <option value="">Emotion…</option>
                              {(pkt.available_emotions || []).map((em: any) => (
                                <option key={em.emotion_key} value={em.emotion_key}>
                                  {em.label || em.emotion_key}
                                </option>
                              ))}
                            </select>
                            <select
                              className="input"
                              title="Emotion Intensity"
                              style={{ height: 24, fontSize: 10.5, width: 88 }}
                              value={sc.emotion_intensity || "moderate"}
                              onChange={(e) => {
                                const next = [...scenes];
                                next[idx] = { ...sc, emotion_intensity: e.target.value };
                                setPkt({ ...pkt, scenes: next });
                              }}
                            >
                              <option value="subtle">subtle</option>
                              <option value="moderate">moderate</option>
                              <option value="intense">intense</option>
                            </select>
                          </div>
                        )}
                        <div style={{ display: "flex", gap: 4, flexWrap: "wrap", marginTop: 4 }}>
                          <select
                            className="input"
                            title="Music Cue"
                            style={{ height: 24, fontSize: 10.5, width: 120 }}
                            value={sc.music_cue || "SUBTLE_BED"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, music_cue: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            <option value="SUDDEN_HIT">SUDDEN_HIT</option>
                            <option value="SUBTLE_BED">SUBTLE_BED</option>
                            <option value="MUTE_DROP">MUTE_DROP</option>
                            <option value="ELEVATE_SWELL">ELEVATE_SWELL</option>
                          </select>
                          <select
                            className="input"
                            title="Kokoro Voice Tone"
                            style={{ height: 24, fontSize: 10.5, width: 145 }}
                            value={sc.voice_tone || "SLOW_TEACH"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, voice_tone: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            <option value="HOOK_PUNCH">HOOK_PUNCH (1.04x)</option>
                            <option value="EMPATHETIC_MISTAKE">EMPATHETIC_MISTAKE (0.97x)</option>
                            <option value="SLOW_TEACH">SLOW_TEACH (0.91x)</option>
                            <option value="BREAKTHROUGH_LIFT">BREAKTHROUGH_LIFT (1.02x)</option>
                            <option value="WARM_CLOSE">WARM_CLOSE (0.99x)</option>
                          </select>
                        </div>
                        <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center", marginTop: 4 }}>
                          <span className="muted" style={{ fontSize: 10 }}>Orbit:</span>
                          <select
                            className="input"
                            title="Camera Start Angle"
                            style={{ height: 24, fontSize: 10.5, width: 120 }}
                            value={sc.camera_start_angle || "side_profile_right"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, camera_start_angle: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            {["front_center", "front_left_45", "front_right_45", "side_profile_left", "side_profile_right", "back_left_45", "back_right_45", "back_view", "low_angle_up", "high_angle_down", "overhead_top_down", "ground_floor_level", "tight_joint_closeup", "split_comparison"].map((a) => (
                              <option key={a} value={a}>{a}</option>
                            ))}
                          </select>
                          <span className="muted" style={{ fontSize: 10 }}>→</span>
                          <select
                            className="input"
                            title="Camera Movement"
                            style={{ height: 24, fontSize: 10.5, width: 168 }}
                            value={sc.camera_movement || "locked_static"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, camera_movement: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            {["locked_static", "slow_push_in", "smooth_pull_back", "smooth_orbit_left_45", "smooth_orbit_right_45", "smooth_orbit_left_90", "smooth_orbit_right_90", "smooth_arc_top_to_down_45", "smooth_arc_top_to_down_90", "smooth_arc_bottom_to_top_45", "smooth_arc_bottom_to_top_90", "smooth_diagonal_orbit_up_right", "smooth_diagonal_orbit_up_left", "smooth_diagonal_orbit_down_right", "smooth_diagonal_orbit_down_left", "gentle_vertical_pan", "crane_up", "crane_down", "subtle_horizontal_track"].map((m) => (
                              <option key={m} value={m}>{m}</option>
                            ))}
                          </select>
                          <span className="muted" style={{ fontSize: 10 }}>→</span>
                          <select
                            className="input"
                            title="Camera End Angle"
                            style={{ height: 24, fontSize: 10.5, width: 120 }}
                            value={sc.camera_end_angle || sc.camera_start_angle || "side_profile_right"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, camera_end_angle: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            {["front_center", "front_left_45", "front_right_45", "side_profile_left", "side_profile_right", "back_left_45", "back_right_45", "back_view", "low_angle_up", "high_angle_down", "overhead_top_down", "ground_floor_level", "tight_joint_closeup", "split_comparison"].map((a) => (
                              <option key={a} value={a}>{a}</option>
                            ))}
                          </select>
                          <select
                            className="input"
                            title="Camera Speed"
                            style={{ height: 24, fontSize: 10.5, width: 112 }}
                            value={sc.camera_speed || "very_slow_steady"}
                            onChange={(e) => {
                              const next = [...scenes];
                              next[idx] = { ...sc, camera_speed: e.target.value };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            <option value="very_slow_steady">very_slow_steady</option>
                            <option value="smooth_cinematic">smooth_cinematic</option>
                          </select>
                        </div>
                        <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center", marginTop: 4 }}>
                          <span className="muted" style={{ fontSize: 10 }}>2nd Subject:</span>
                          <select
                            className="input"
                            title="Secondary Drawing Subject Type"
                            style={{ height: 24, fontSize: 10.5, width: 150 }}
                            value={(sc.secondary_subject || {}).type || "none"}
                            onChange={(e) => {
                              const next = [...scenes];
                              const curSec = sc.secondary_subject || { type: "none", description: "", placement: "" };
                              next[idx] = { ...sc, secondary_subject: { ...curSec, type: e.target.value } };
                              setPkt({ ...pkt, scenes: next });
                            }}
                          >
                            <option value="none">none</option>
                            <option value="ghosted_pose_comparison">ghosted_pose_comparison</option>
                            <option value="minimal_anatomy_diagram">minimal_anatomy_diagram</option>
                            <option value="clean_sketch_figure">clean_sketch_figure</option>
                            <option value="progression_inset">progression_inset</option>
                          </select>
                          {((sc.secondary_subject || {}).type || "none") !== "none" && (
                            <>
                              <input
                                className="input"
                                placeholder="Secondary drawing description..."
                                style={{ height: 24, fontSize: 10.5, width: 170 }}
                                value={(sc.secondary_subject || {}).description || ""}
                                onChange={(e) => {
                                  const next = [...scenes];
                                  const curSec = sc.secondary_subject || { type: "none", description: "", placement: "" };
                                  next[idx] = { ...sc, secondary_subject: { ...curSec, description: e.target.value } };
                                  setPkt({ ...pkt, scenes: next });
                                }}
                              />
                              <input
                                className="input"
                                placeholder="Placement (e.g. upper-right margin)"
                                style={{ height: 24, fontSize: 10.5, width: 150 }}
                                value={(sc.secondary_subject || {}).placement || ""}
                                onChange={(e) => {
                                  const next = [...scenes];
                                  const curSec = sc.secondary_subject || { type: "none", description: "", placement: "" };
                                  next[idx] = { ...sc, secondary_subject: { ...curSec, placement: e.target.value } };
                                  setPkt({ ...pkt, scenes: next });
                                }}
                              />
                            </>
                          )}
                        </div>
                        <details style={{ marginTop: 4 }}>
                          <summary className="muted" style={{ fontSize: 10.5, cursor: "pointer" }}>
                            Body Placement &amp; Sketch Art Cue
                          </summary>
                          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4, marginTop: 4 }}>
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
                              <input
                                key={field}
                                className="input"
                                placeholder={lbl}
                                style={{ height: 24, fontSize: 10.5 }}
                                value={sc[field] || ""}
                                onChange={(e) => {
                                  const next = [...scenes];
                                  next[idx] = { ...sc, [field]: e.target.value };
                                  setPkt({ ...pkt, scenes: next });
                                }}
                              />
                            ))}
                          </div>
                        </details>
                        {(pkt?.available_props || []).length > 0 && (
                          <div style={{ marginTop: 4, display: "flex", flexWrap: "wrap", gap: 3, alignItems: "center" }}>
                            <span className="muted" style={{ fontSize: 10 }}>Props:</span>
                            <button
                              type="button"
                              className={`badge ${(sc.props_in_scene || []).length === 0 ? "ok" : ""}`}
                              style={{ fontSize: 9.5, cursor: "pointer", border: "1px solid var(--border)" }}
                              onClick={() => {
                                const next = [...scenes];
                                next[idx] = { ...sc, props_in_scene: [] };
                                setPkt({ ...pkt, scenes: next });
                              }}
                              title="No prop (clean empty floor)"
                            >
                              None
                            </button>
                            {(pkt.available_props || []).map((pr: any) => {
                              const selectedList: string[] = Array.isArray(sc.props_in_scene) ? sc.props_in_scene : [];
                              const isOn = selectedList.includes(pr.prop_key);
                              return (
                                <button
                                  type="button"
                                  key={pr.prop_key}
                                  className={`badge mono ${isOn ? "info" : ""}`}
                                  style={{
                                    fontSize: 9.5,
                                    cursor: "pointer",
                                    opacity: isOn ? 1 : 0.65,
                                    border: isOn ? "1px solid var(--ice-blue)" : "1px solid var(--border)",
                                  }}
                                  title={pr.has_image ? pr.label : `${pr.label} (no ref image yet)`}
                                  onClick={() => {
                                    const nextList = isOn
                                      ? selectedList.filter((k) => k !== pr.prop_key)
                                      : [...selectedList, pr.prop_key];
                                    const next = [...scenes];
                                    next[idx] = { ...sc, props_in_scene: nextList };
                                    setPkt({ ...pkt, scenes: next });
                                  }}
                                >
                                  {pr.prop_key}
                                </button>
                              );
                            })}
                          </div>
                        )}
                      </td>
                      <td>
                        <input
                          className="input tabular"
                          type="number"
                          min={1}
                          max={60}
                          step={0.5}
                          style={{ width: 68, height: 26, fontSize: 11.5, marginBottom: 4 }}
                          value={sc.target_duration_sec ?? 5}
                          onChange={(e) => {
                            const next = [...scenes];
                            next[idx] = { ...sc, target_duration_sec: Number(e.target.value) || 5 };
                            setPkt({ ...pkt, scenes: next });
                          }}
                        />
                        <div>
                          <span className={`badge ${badgeKind}`} title={tInfo.note || ""}>
                            {fitStatus} ({tInfo.word_count ?? 0}w)
                          </span>
                        </div>
                      </td>
                      <td style={{ minWidth: 220 }}>
                        <textarea
                          className="input"
                          rows={2}
                          value={sc.narration_line || ""}
                          onChange={(e) => {
                            const next = [...scenes];
                            next[idx] = { ...sc, narration_line: e.target.value };
                            setPkt({ ...pkt, scenes: next });
                          }}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ChatGPT Monochrome Thumbnail Prompt & Shorts SEO Discovery Package */}
      <div className="bible-grid" style={{ marginBottom: 10 }}>
        <div className="bible-field">
          <div className="field-label-row">
            <span className="field-label">ChatGPT Monochrome Thumbnail Prompt (0 Flow Credits)</span>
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
                  onNotice("ok", `Sent to ChatGPT (0 credits): ${res.message}`);
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <ImageIcon size={12} /> Send to ChatGPT (0 cr)
            </button>
          </div>
          <textarea
            className="input mono brain-textarea"
            rows={4}
            value={pkt.thumbnail_prompt || ""}
            onChange={(e) => setPkt({ ...pkt, thumbnail_prompt: e.target.value })}
          />
        </div>
        <div className="bible-field">
          <div className="field-label-row">
            <span className="field-label">Shorts SEO Package</span>
            <span className="field-hint">
              First 45c: {(seo.title || "").slice(0, 45).length}/45 • Hashtags: {(seo.hashtags || []).length}/5
            </span>
          </div>
          <input
            className="input"
            placeholder="Title (mistake/fix inside first 45 chars)"
            value={seo.title || ""}
            onChange={(e) => setPkt({ ...pkt, seo: { ...seo, title: e.target.value } })}
            style={{ marginBottom: 6 }}
          />
          <textarea
            className="input brain-textarea"
            rows={3}
            placeholder="2-sentence hook + bulleted cues + safety note"
            value={seo.description || ""}
            onChange={(e) => setPkt({ ...pkt, seo: { ...seo, description: e.target.value } })}
          />
        </div>
      </div>

      {/* Single Gate 1 Approval Action */}
      <div
        className="session-card"
        style={{
          flexDirection: "row",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 10,
          borderColor: "var(--ice-blue)",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--ivory)", cursor: "pointer" }}>
            <input type="checkbox" checked={safetyChecked} onChange={(e) => setSafetyChecked(e.target.checked)} />
            <strong>Exercise-Form Safety Checked:</strong> Verified biomechanical cues, 11-muscle targets, and zero exaggerated claims.
          </label>
          {!tv.all_fit && (
            <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 11.5, color: "var(--warn)", cursor: "pointer" }}>
              <input type="checkbox" checked={allowTimingOverride} onChange={(e) => setAllowTimingOverride(e.target.checked)} />
              Override timing warning and approve anyway
            </label>
          )}
        </div>
        <div className="btn-row">
          <input
            className="input"
            style={{ width: 200, height: 30, fontSize: 12 }}
            placeholder="Optional Gate 1 approval note..."
            value={gateNotes}
            onChange={(e) => setGateNotes(e.target.value)}
          />
          <button
            className="btn primary"
            disabled={busy !== null || !safetyChecked || !val.valid}
            onClick={() => void approveGate1()}
          >
            <CheckCircle2 size={14} /> {pkt.gate1?.approved ? "Re-Approve Gate 1" : "Approve Gate 1 → Unlock Flow"}
          </button>
        </div>
      </div>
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
      onNotice("ok", `Gate 2 approved! Project ready for YouTube Studio (${res.project_stage}).`);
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
    <div className="panel" style={{ borderColor: g2.approved ? "var(--success)" : "var(--ice-blue)" }}>
      <div className="panel-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <ShieldCheck size={15} color="var(--ice-blue)" />
            <strong style={{ fontSize: 14.5, color: "var(--ivory)" }}>
              Gate 2 — Post-Edit Final Video, Thumbnail &amp; Disclosure
            </strong>
            <StatusBadge
              status={g2.approved ? "APPROVED" : "WAITING_FOR_APPROVAL"}
              label={g2.approved ? "GATE 2 APPROVED (UPLOAD READY)" : "NEEDS GATE 2 APPROVAL"}
            />
          </div>
          <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>
            Editing video renders, thumbnails, SEO metadata, or disclosure automatically reopens Gate 2.
          </div>
        </div>
        <button className="btn sm" onClick={() => void loadPacket()}>
          <RefreshCw size={12} /> Refresh Gate 2
        </button>
      </div>

      <div className="grid-2" style={{ marginBottom: 10 }}>
        <div className="session-card" style={{ gap: 8 }}>
          <strong style={{ fontSize: 12.5 }}><Film size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />Rendered Video &amp; Automated QA</strong>
          {g2.has_rendered_video ? (
            <video
              controls
              src={`/api/editing/projects/${project.id}/render-file`}
              style={{ width: "100%", maxHeight: 300, borderRadius: "var(--r-sm)", background: "#000" }}
            />
          ) : (
            <EmptyState message="Render your edited timeline in the Editing tab first." />
          )}
          <div className="btn-row" style={{ flexWrap: "wrap" }}>
            {checks.map((c: any, idx: number) => (
              <span key={idx} className={`badge ${c.status === "PASS" ? "ok" : "warn"}`} title={c.detail || c.details || ""}>
                {c.check || c.name}: {c.status}
              </span>
            ))}
          </div>
        </div>

        <div className="session-card" style={{ gap: 8 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: 12.5 }}><ImageIcon size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />ChatGPT Monochrome Thumbnail (0 Flow Cr)</strong>
            <button
              className="btn sm"
              disabled={busy !== null}
              onClick={async () => {
                setBusy("thumb-cg2");
                try {
                  const res = await apiSend<any>(`/api/packets/projects/${project.id}/thumbnail-chatgpt`, "POST", {
                    attach_approved_ref: true,
                  });
                  onNotice("ok", `ChatGPT ready (0 credits): ${res.message}`);
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <Sparkles size={11} /> Generate in ChatGPT (0 cr)
            </button>
          </div>
          {g2.has_thumbnail ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, alignItems: "flex-start" }}>
              <img
                src={`/api/publishing/projects/${project.id}/thumbnail?t=${encodeURIComponent(g2.thumbnail_path || "")}`}
                alt="Thumbnail preview"
                style={{ maxHeight: 200, borderRadius: "var(--r-sm)", border: "1px solid var(--steel)", objectFit: "contain", background: "#F4F3EE" }}
              />
              <button
                className="btn danger sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy("del-thumb2");
                  try {
                    await apiSend(`/api/publishing/projects/${project.id}/thumbnail`, "DELETE");
                    onNotice("info", "Deleted thumbnail image — upload a new one under Publishing.");
                    await loadPacket();
                    await onRefresh();
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Trash2 size={12} /> {busy === "del-thumb2" ? "Deleting..." : "Delete Thumbnail"}
              </button>
            </div>
          ) : (
            <EmptyState message="No thumbnail uploaded/generated yet (use ChatGPT or Publishing thumbnail controls)." />
          )}
          <div className="muted" style={{ fontSize: 11.5 }}>
            <strong>SEO Title:</strong> {seo.title || project.title}
          </div>
          <div className="btn-row" style={{ flexWrap: "wrap" }}>
            {(seo.hashtags || []).map((h: string) => (
              <span key={h} className="badge mono">{h}</span>
            ))}
          </div>
        </div>
      </div>

      <div
        className="session-card"
        style={{
          flexDirection: "row",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 10,
          borderColor: "var(--ice-blue)",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--ivory)", cursor: "pointer" }}>
            <input type="checkbox" checked={followAlong} onChange={(e) => setFollowAlong(e.target.checked)} />
            <strong>Physical Follow-Along Check:</strong> Watched rendered Short &amp; confirmed a beginner can copy the drill safely in real time.
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--silver)", cursor: "pointer" }}>
            <input type="checkbox" checked={syntheticDisclosed} onChange={(e) => setSyntheticDisclosed(e.target.checked)} />
            <strong>YouTube Altered / Synthetic Content Disclosure:</strong> Declare if realistic AI motion/audio looks photorealistic (or leave unchecked for pure sketch diagrams).
          </label>
        </div>
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6 }}>
          {(() => {
            const missingG2: string[] = [];
            if (!g2.has_rendered_video) missingG2.push("rendered video");
            if (!g2.has_thumbnail) missingG2.push("thumbnail image");
            if (!followAlong) missingG2.push("Physical Follow-Along Check");
            return missingG2.length > 0 ? (
              <span className="badge warn" style={{ fontSize: 11 }}>
                Missing: {missingG2.join(", ")}
              </span>
            ) : null;
          })()}
          <div className="btn-row">
            <input
              className="input"
              style={{ width: 200, height: 30, fontSize: 12 }}
              placeholder="Optional Gate 2 note..."
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
            <button
              className="btn primary"
              disabled={busy !== null || !followAlong || !g2.has_rendered_video || !g2.has_thumbnail}
              onClick={() => void approveGate2()}
            >
              <CheckCircle2 size={14} /> {g2.approved ? "Re-Approve Gate 2" : "Approve Gate 2 → Upload Ready"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
