import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Download, Film, Image as ImageIcon, Subtitles, Upload, XCircle } from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { TimelineEditor } from "./TimelineEditor";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

export function EditingWorkbenchPanel({
  project,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [state, setState] = useState<any>(null);
  const [presets, setPresets] = useState<any[]>([]);
  const [grades, setGrades] = useState<any[]>([]);
  const [ttsInfo, setTtsInfo] = useState<any>(null);
  const [voice, setVoice] = useState("am_onyx");
  const [voiceSpeed, setVoiceSpeed] = useState(0.98);
  const [voiceMode, setVoiceMode] = useState<"scene_sync" | "full">("scene_sync");
  const [voNonce, setVoNonce] = useState(0);
  const [preset, setPreset] = useState("youtube_shorts_1080x1920");
  const [styleGrade, setStyleGrade] = useState("obsidian_matte");
  const [musicPrompt, setMusicPrompt] = useState("");
  const [musicDir, setMusicDir] = useState<any>(null);

  useEffect(() => {
    void apiGet<any>(`/api/packets/projects/${project.id}`)
      .then((p) => {
        if (p?.music_direction) setMusicDir(p.music_direction);
      })
      .catch(() => {});
  }, [project.id]);
  const [voVol, setVoVol] = useState(0.85);
  const [voStartSec, setVoStartSec] = useState<string>("");
  const [voEndSec, setVoEndSec] = useState<string>("");
  const [sceneQueue, setSceneQueue] = useState<any[]>([]);
  const [trims, setTrims] = useState<Record<string, { start_sec: string; end_sec: string }>>({});
  const [musVol, setMusVol] = useState(0.14);
  const [titleOverlay, setTitleOverlay] = useState("");
  const [fadeSec, setFadeSec] = useState(0.2);
  const [normAudio, setNormAudio] = useState(true);
  const [applyBranding, setApplyBranding] = useState(true);
  const [burnSubtitles, setBurnSubtitles] = useState(false);
  const [greyscaleMemeStock, setGreyscaleMemeStock] = useState(false);
  const [voScript, setVoScript] = useState("");
  const [includeDisclaimer, setIncludeDisclaimer] = useState(false);
  const [disclaimerText, setDisclaimerText] = useState("");
  const [disclaimerSec, setDisclaimerSec] = useState(3.0);
  const [frameSec, setFrameSec] = useState("1.0");
  const [busy, setBusy] = useState<string | null>(null);

  const loadState = useCallback(async () => {
    try {
      const [st, pr, gr, ts, vs, fq] = await Promise.all([
        apiGet<any>(`/api/editing/projects/${project.id}`),
        apiGet<any[]>("/api/editing/presets"),
        apiGet<any[]>("/api/editing/style-grades"),
        apiGet<any>("/api/editing/tts/status"),
        apiGet<any>(`/api/editing/projects/${project.id}/voiceover-script`),
        apiGet<any>(`/api/flow/projects/${project.id}/queue`),
      ]);
      setState(st);
      setPresets(pr);
      setGrades(gr);
      setTtsInfo(ts);
      setVoScript((prev) => prev || vs?.full_text || "");
      setSceneQueue(fq?.scenes || []);
      if (ts?.default_voice) setVoice((prev) => prev || ts.default_voice);
      if (st.preset) setPreset(st.preset);
      else if (st.default_preset) setPreset(st.default_preset);
      if (st.default_disclaimer_text) {
        setDisclaimerText((prev) => prev || st.default_disclaimer_text);
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [onNotice, project.id]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  const uploadAudio = async (kind: "voiceover" | "music", file: File) => {
    setBusy(kind);
    try {
      const fd = new FormData();
      fd.append("kind", kind);
      fd.append("file", file);
      const res = await fetch(`/api/editing/projects/${project.id}/upload-audio`, { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      onNotice("ok", `Uploaded ${kind} (${data.check.duration_sec}s, ${data.check.codec}).`);
      await loadState();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const uploadSrt = async (file: File) => {
    setBusy("srt");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/editing/projects/${project.id}/upload-subtitles`, { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      onNotice("ok", "Uploaded subtitle file.");
      await loadState();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const generateSrt = async () => {
    setBusy("gen-srt");
    try {
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/generate-srt`, "POST");
      onNotice("ok", `Generated ${res.cue_count} script-aligned caption cues (${res.total_duration_sec}s).`);
      await loadState();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const generateVoiceover = async (): Promise<boolean> => {
    setBusy("tts");
    try {
      onNotice("info", `Generating offline voiceover with ${voice} (Kokoro-ONNX INT8)...`);
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/generate-voiceover`, "POST", {
        voice,
        speed: voiceSpeed,
        mode: voiceMode,
        text_override: voiceMode === "full" ? voScript.trim() : "",
      });
      setVoNonce((n) => n + 1);
      const warnCount = (res.warnings || []).length;
      onNotice(
        warnCount > 0 ? "warn" : "ok",
        `Generated ${res.mode === "scene_sync" ? "scene-synced" : "full"} voiceover (${res.voice}, ${res.duration_sec}s)${warnCount ? ` — ${warnCount} scene(s) slightly longer than clip` : ""}.`
      );
      await loadState();
      return true;
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const renderVideo = async () => {
    setBusy("render");
    try {
      onNotice("info", "Rendering vertical Short sequentially with FFmpeg...");
      const cleanTrims: Record<string, { start_sec: number; end_sec?: number }> = {};
      for (const [sid, t] of Object.entries(trims)) {
        const sVal = parseFloat(t.start_sec || "0") || 0;
        const eVal = t.end_sec ? parseFloat(t.end_sec) : undefined;
        if (sVal > 0 || (eVal !== undefined && eVal > sVal)) {
          cleanTrims[sid] = { start_sec: sVal, ...(eVal !== undefined ? { end_sec: eVal } : {}) };
        }
      }
      const res = await apiSend<any>(`/api/editing/projects/${project.id}/render`, "POST", {
        preset_name: preset,
        voiceover_volume: voVol,
        voiceover_start_sec: parseFloat(voStartSec || "0") || 0,
        voiceover_end_sec: voEndSec ? parseFloat(voEndSec) : null,
        music_volume: musVol,
        title_overlay: titleOverlay,
        transition_fade_sec: fadeSec,
        normalize_audio: normAudio,
        style_grade: styleGrade,
        apply_branding: applyBranding,
        burn_subtitles: burnSubtitles,
        greyscale_meme_stock: greyscaleMemeStock,
        include_disclaimer: includeDisclaimer,
        disclaimer_text: disclaimerText,
        disclaimer_duration_sec: disclaimerSec,
        trims: cleanTrims,
      });
      const brandMsg = (res.branding_applied || []).length > 0 ? ` • Branding: ${res.branding_applied.join(", ")}` : "";
      onNotice(
        res.qa_report.overall === "FAIL" ? "warn" : "ok",
        `Rendered ${res.width}×${res.height} (${res.duration_sec}s) • QA: ${res.qa_report.overall}${brandMsg}. Open Quality assurance tab to watch & approve.`
      );
      await loadState();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <TimelineEditor
        project={project}
        editState={state}
        preset={preset}
        styleGrade={styleGrade}
        applyBranding={applyBranding}
        burnSubtitles={burnSubtitles}
        greyscaleMemeStock={greyscaleMemeStock}
        normAudio={normAudio}
        fadeSec={fadeSec}
        includeDisclaimer={includeDisclaimer}
        disclaimerText={disclaimerText}
        disclaimerSec={disclaimerSec}
        onRendered={async () => {
          await loadState();
          await onRefresh();
        }}
        onNotice={onNotice}
      />
      <div className="panel">
        <div className="panel-header">
          <div>
            <h3>FFmpeg Editing Workbench ({project.format === "long" ? "Landscape 16:9" : "Vertical 9:16"})</h3>
            <div className="muted" style={{ fontSize: 11.5 }}>
              Adaptive {project.format === "long" ? "16:9 long-form" : "9:16 Short"} presets • RAM-guarded sequential encoding
            </div>
          </div>
          <div className="btn-row">
            <span className="badge info">{project.format === "long" ? "16:9 Long-Form" : "9:16 Short"}</span>
            <span className="badge">Backend: ffmpeg 7.1</span>
          </div>
        </div>

        <div className="form-grid">
          <select className="input" value={preset} onChange={(e) => setPreset(e.target.value)}>
            {presets.map((p) => (
              <option key={p.name} value={p.name}>{p.label}</option>
            ))}
          </select>
          <select className="input" value={styleGrade} onChange={(e) => setStyleGrade(e.target.value)}>
            {grades.map((g) => (
              <option key={g.name} value={g.name}>{g.label}</option>
            ))}
          </select>
          <input className="input" placeholder="Optional top title overlay..." value={titleOverlay} onChange={(e) => setTitleOverlay(e.target.value)} />
          <input className="input" type="number" step={0.1} min={0} max={2} value={fadeSec} onChange={(e) => setFadeSec(Number(e.target.value) || 0)} placeholder="Fade-in (s)" />
        </div>

        <div className="form-grid">
          <label className="session-card" style={{ gap: 4 }}>
            <span className="muted" style={{ fontSize: 11.5 }}>Voiceover volume: {Math.round(voVol * 100)}%</span>
            <input type="range" min={0} max={2} step={0.05} value={voVol} onChange={(e) => setVoVol(Number(e.target.value))} />
          </label>
          <label className="session-card" style={{ gap: 4 }}>
            <span className="muted" style={{ fontSize: 11.5 }}>Background music volume: {Math.round(musVol * 100)}%</span>
            <input type="range" min={0} max={1} step={0.02} value={musVol} onChange={(e) => setMusVol(Number(e.target.value))} />
          </label>
        </div>

        <div className="btn-row" style={{ marginBottom: 10 }}>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Upload size={12} /> {busy === "voiceover" ? "Checking..." : "Import Voiceover"}
            <input type="file" hidden accept=".mp3,.wav,.m4a,.aac,.ogg,.flac" onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadAudio("voiceover", f); }} />
          </label>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Upload size={12} /> {busy === "music" ? "Checking..." : "Import Music"}
            <input type="file" hidden accept=".mp3,.wav,.m4a,.aac,.ogg,.flac" onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadAudio("music", f); }} />
          </label>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Subtitles size={12} /> Import SRT/VTT
            <input type="file" hidden accept=".srt,.vtt" onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadSrt(f); }} />
          </label>
          <button className="btn sm" disabled={busy !== null} onClick={() => void generateSrt()}>
            Auto-Generate Draft SRT
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              try {
                const res = await apiGet<{ full_text: string; voice_style_tip: string }>(`/api/editing/projects/${project.id}/voiceover-script`);
                setVoScript(res.full_text);
                try { await navigator.clipboard.writeText(res.full_text); } catch { /* ignore */ }
                onNotice("ok", `Copied full voiceover script! ${res.voice_style_tip}`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              }
            }}
          >
            Copy Voiceover Script
          </button>
          <button
            className="btn primary sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("auto-assemble");
              try {
                onNotice("info", "Freeing browser RAM, assembling timing.json timeline (.ass + HUD + sidechain ducking)...");
                const res = await apiSend<any>(`/api/editing/projects/${project.id}/auto-assemble`, "POST", {
                  preset_name: preset,
                  include_hud: true,
                  greyscale_meme_stock: greyscaleMemeStock,
                  burn_captions: true,
                  free_browser_ram: true,
                });
                onNotice("ok", `Auto-assembled (${res.width}×${res.height}, ${res.duration_sec}s) → ${res.project_stage}! Review Gate 2.`);
                await loadState();
                await onRefresh();
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            <Film size={12} /> {busy === "auto-assemble" ? "Assembling..." : "Auto-Assemble from timing.json → Gate 2"}
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("audio-first");
              try {
                const res = await apiSend<any>(`/api/editing/projects/${project.id}/audio-first`, "POST", {
                  voice,
                  speed: voiceSpeed,
                });
                setVoNonce((n) => n + 1);
                onNotice(
                  res.all_fit ? "ok" : "warn",
                  `Audio-first timing.json ready (${res.voice_id}, ${res.total_duration_sec}s, cache hits: ${res.cache_hits})${res.all_fit ? "" : ` — trim scene(s): ${(res.over_scenes || []).map((o: any) => o.scene_number).join(", ")}`}`
                );
                await loadState();
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            Run Audio-First (timing.json)
          </button>
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              setBusy("flow-music");
              try {
                const res = await apiSend<any>(`/api/editing/projects/${project.id}/generate-flow-music`, "POST", {});
                if (res.prompt) setMusicPrompt(res.prompt);
                onNotice("ok", `Google Flow Music (${res.duration_sec}s instrumental): ${res.message}`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              } finally {
                setBusy(null);
              }
            }}
          >
            {busy === "flow-music" ? "Opening Flow Music..." : "Generate in Flow Music"}
          </button>
          {(state?.music_library || []).length > 0 && (
            <select
              className="input"
              style={{ width: 220, height: 28, fontSize: 11.5 }}
              defaultValue=""
              onChange={async (e) => {
                const tid = Number(e.target.value);
                if (!tid) return;
                try {
                  const res = await apiSend<any>(`/api/editing/projects/${project.id}/select-music-track/${tid}`, "POST");
                  onNotice("ok", `Attached '${res.title}' from Music Library.`);
                  await loadState();
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                }
              }}
            >
              <option value="">Pick from Music Library ({state.music_library.length})...</option>
              {state.music_library.map((t: any) => (
                <option key={t.id} value={t.id}>
                  {t.title} ({t.bpm || "?"} BPM • {t.duration_sec ?? "?"}s)
                </option>
              ))}
            </select>
          )}
          <button
            className="btn sm"
            disabled={busy !== null}
            onClick={async () => {
              try {
                const res = await apiSend<{ prompt: string; tool_hint: string }>(`/api/editing/projects/${project.id}/music-prompt`, "POST");
                setMusicPrompt(res.prompt);
                try { await navigator.clipboard.writeText(res.prompt); } catch { /* ignore */ }
                onNotice("ok", `Copied Google Flow Music prompt! ${res.tool_hint}`);
              } catch (err) {
                onNotice("error", err instanceof Error ? err.message : String(err));
              }
            }}
          >
            Google Flow Music Prompt
          </button>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
            <input type="checkbox" checked={burnSubtitles} onChange={(e) => setBurnSubtitles(e.target.checked)} />
            Burn in captions (SRT)
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
            <input type="checkbox" checked={normAudio} onChange={(e) => setNormAudio(e.target.checked)} />
            Loudness normalize (-14 LUFS)
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
            <input type="checkbox" checked={applyBranding} onChange={(e) => setApplyBranding(e.target.checked)} />
            Apply channel logo, intro &amp; outro automatically
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
            <input type="checkbox" checked={includeDisclaimer} onChange={(e) => setIncludeDisclaimer(e.target.checked)} />
            Insert start Disclaimer &amp; Attribution card
          </label>
          <label
            style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}
            title="Applies FFmpeg hue=s=0 greyscale filter to meme/stock interrupt clips so they blend with the monochrome paper sketch style"
          >
            <input type="checkbox" checked={greyscaleMemeStock} onChange={(e) => setGreyscaleMemeStock(e.target.checked)} />
            Greyscale Meme/Stock Interrupts (hue=s=0)
          </label>
        </div>

        {includeDisclaimer && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 10 }}>
            <textarea
              className="input"
              rows={2}
              value={disclaimerText}
              onChange={(e) => setDisclaimerText(e.target.value)}
              placeholder="Educational/commentary disclaimer shown before main footage..."
            />
            <div className="btn-row" style={{ alignItems: "center" }}>
              <span className="muted" style={{ fontSize: 11.5 }}>Card duration (s):</span>
              <input className="input" type="number" min={1.5} max={8} step={0.5} style={{ width: 80, height: 26 }} value={disclaimerSec} onChange={(e) => setDisclaimerSec(Number(e.target.value) || 3)} />
              <span className="muted" style={{ fontSize: 11 }}>Note: a disclaimer adds transparency, but does not guarantee Fair Use — verify rights on third-party clips.</span>
            </div>
          </div>
        )}

        {state?.available_branding && (
          <div className="btn-row" style={{ marginBottom: 8 }}>
            <span className={`badge ${state.available_branding.channel_logo ? "ok" : ""}`}>
              Logo: {state.available_branding.channel_logo ? state.available_branding.channel_logo.name : "None approved"}
            </span>
            <span className={`badge ${state.available_branding.intro_card ? "ok" : ""}`}>
              Intro: {state.available_branding.intro_card ? state.available_branding.intro_card.name : "None approved"}
            </span>
            <span className={`badge ${state.available_branding.outro_card ? "ok" : ""}`}>
              Outro: {state.available_branding.outro_card ? state.available_branding.outro_card.name : "None approved"}
            </span>
          </div>
        )}

        {voScript && (
          <div style={{ display: "flex", flexDirection: "column", gap: 4, marginBottom: 8 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="muted" style={{ fontSize: 11.5 }}>Voiceover Script (editable — cut any repeated line before generating):</span>
              <span className="muted tabular" style={{ fontSize: 11 }}>{voScript.split(/\s+/).filter(Boolean).length} words</span>
            </div>
            <textarea
              className="input"
              rows={4}
              value={voScript}
              onChange={(e) => setVoScript(e.target.value)}
            />
          </div>
        )}

        {musicDir && (
          <div className="music-direction-card" style={{ marginBottom: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 12.5 }}>Claude Music Direction</strong>
                <span className="badge cyan mono">{(musicDir.strategy || "reuse_library").toUpperCase()}</span>
                <span className="badge mono">{musicDir.recommended_library_preset || "hook_to_payoff_arc"}</span>
              </div>
              <div className="btn-row">
                <button
                  className="btn sm"
                  onClick={async () => {
                    try {
                      const raw = String(musicDir.custom_flow_music_prompt || "");
                      const bpmMatch = raw.match(/(\d{2,3})\s*BPM/i);
                      const jsonPayload = JSON.stringify(
                        {
                          genre_mood: "minimalist calm coaching lo-fi",
                          tempo_bpm: bpmMatch ? Number(bpmMatch[1]) : 104,
                          key_feel: "warm focused minor-to-bright lift",
                          duration_sec: 40,
                          instruments: "muted kick, light snap percussion, warm sub-bass, soft synth pulse",
                          dynamic_arc: musicDir.elevation_timestamp_notes || raw || "hook hit -> subtle bed -> mute drop -> payoff swell",
                          vocals: "instrumental only, no vocals",
                        },
                        null,
                        2
                      );
                      await navigator.clipboard.writeText(jsonPayload);
                      onNotice("ok", "Copied Flow Music 7-key JSON prompt!");
                    } catch { /* ignore */ }
                  }}
                >
                  Copy Flow Music JSON
                </button>
                <button
                  className="btn sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("flow-music");
                    try {
                      const res = await apiSend<any>(`/api/editing/projects/${project.id}/generate-flow-music`, "POST", {
                        custom_prompt: musicDir.custom_flow_music_prompt || undefined,
                      });
                      if (res.prompt) setMusicPrompt(res.prompt);
                      onNotice("ok", `Opened Flow Music: ${res.message}`);
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  Open in Flow Music
                </button>
              </div>
            </div>
            {musicDir.elevation_timestamp_notes && (
              <div className="muted" style={{ fontSize: 11.5 }}>{musicDir.elevation_timestamp_notes}</div>
            )}
            {musicDir.custom_flow_music_prompt && (
              <pre className="mono">{musicDir.custom_flow_music_prompt}</pre>
            )}
          </div>
        )}

        {musicPrompt && (
          <textarea
            className="input mono"
            rows={2}
            value={musicPrompt}
            readOnly
            style={{ marginBottom: 8 }}
          />
        )}

        {state?.timeline && (
          <div className="btn-row" style={{ marginBottom: 10 }}>
            <span className={`badge ${state.timeline.voiceover_path ? "ok" : ""}`}>
              {state.timeline.voiceover_path ? "Voiceover attached" : "No voiceover"}
              {state.timeline.voiceover_path && (
                <button
                  style={{ marginLeft: 6, background: "transparent", border: 0, color: "inherit", cursor: "pointer", padding: 0 }}
                  title="Remove voiceover"
                  onClick={async () => {
                    await apiSend(`/api/editing/projects/${project.id}/track/voiceover`, "DELETE");
                    onNotice("info", "Removed voiceover track.");
                    await loadState();
                  }}
                >
                  ×
                </button>
              )}
            </span>
            <span className={`badge ${state.timeline.music_path ? "ok" : ""}`}>
              {state.timeline.music_path ? "Music attached" : "No music"}
              {state.timeline.music_path && (
                <button
                  style={{ marginLeft: 6, background: "transparent", border: 0, color: "inherit", cursor: "pointer", padding: 0 }}
                  title="Remove music"
                  onClick={async () => {
                    await apiSend(`/api/editing/projects/${project.id}/track/music`, "DELETE");
                    onNotice("info", "Removed music track.");
                    await loadState();
                  }}
                >
                  ×
                </button>
              )}
            </span>
            <span className={`badge ${state.timeline.subtitle_path ? "ok" : ""}`}>
              {state.timeline.subtitle_path ? (burnSubtitles ? "Captions attached (ON)" : "Captions attached (OFF)") : "No captions"}
              {state.timeline.subtitle_path && (
                <button
                  style={{ marginLeft: 6, background: "transparent", border: 0, color: "inherit", cursor: "pointer", padding: 0 }}
                  title="Remove captions"
                  onClick={async () => {
                    await apiSend(`/api/editing/projects/${project.id}/track/subtitle`, "DELETE");
                    setBurnSubtitles(false);
                    onNotice("info", "Removed captions (.srt). Re-render for a clean video without captions.");
                    await loadState();
                  }}
                >
                  ×
                </button>
              )}
            </span>
          </div>
        )}

        {/* Local Offline Voiceover Generator (Kokoro-ONNX INT8) */}
        <div className="session-card" style={{ marginBottom: 10, gap: 8, borderColor: ttsInfo?.ready ? "var(--ice-blue)" : undefined }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
            <strong style={{ color: "var(--ivory)", fontSize: 12.5 }}>
              Local Offline Voiceover (Kokoro-ONNX INT8 • Same Voice Every Video)
            </strong>
            <span className={`badge ${ttsInfo?.ready ? "ok" : "warn"}`}>
              {ttsInfo?.ready ? "Ready (<350 MB RAM)" : "Model downloading / setup needed"}
            </span>
          </div>
          <div className="form-grid" style={{ marginBottom: 0 }}>
            <select className="input" value={voice} onChange={(e) => setVoice(e.target.value)}>
              {(ttsInfo?.voices || [
                { id: "am_onyx", label: "Onyx — Strong Deep American Male (Recommended)" },
                { id: "am_michael", label: "Michael — Clear Calm American Male" },
                { id: "am_fenrir", label: "Fenrir — Strong Bold American Male" },
                { id: "am_adam", label: "Adam — Crisp Direct American Male" },
              ]).map((v: any) => (
                <option key={v.id} value={v.id}>{v.label}</option>
              ))}
            </select>
            <select className="input" value={voiceMode} onChange={(e) => setVoiceMode(e.target.value as "scene_sync" | "full")}>
              <option value="scene_sync">Scene-Synced (auto-match each clip, zero repeat)</option>
              <option value="full">Full Editable Script (single continuous track)</option>
            </select>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12 }}>
              <span className="muted">Pace: {voiceSpeed.toFixed(2)}×</span>
              <input type="range" min={0.85} max={1.2} step={0.02} value={voiceSpeed} onChange={(e) => setVoiceSpeed(Number(e.target.value))} />
            </label>
          </div>
          <div className="btn-row">
            <button className="btn primary sm" disabled={busy !== null || !ttsInfo?.ready} onClick={() => void generateVoiceover()}>
              {busy === "tts" ? "Generating voice..." : "Generate Voiceover"}
            </button>
            <button
              className="btn sm"
              disabled={busy !== null || !ttsInfo?.ready}
              onClick={async () => {
                const ok = await generateVoiceover();
                if (ok) await renderVideo();
              }}
            >
              Generate Voiceover + Render Video
            </button>
          </div>
          {state?.timeline?.voiceover_path && (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <audio
                controls
                src={`/api/editing/projects/${project.id}/voiceover-file?v=${voNonce}`}
                style={{ width: "100%", height: 34 }}
              />
              <div className="form-grid" style={{ marginBottom: 0 }}>
                <label className="muted" style={{ fontSize: 11.5 }}>
                  Voiceover volume ({Math.round(voVol * 100)}%)
                  <input type="range" min={0} max={2} step={0.05} value={voVol} onChange={(e) => setVoVol(Number(e.target.value))} style={{ width: "100%" }} />
                </label>
                <label className="muted" style={{ fontSize: 11.5 }}>
                  Cut Start (sec)
                  <input className="input" type="number" min={0} step={0.5} placeholder="0" value={voStartSec} onChange={(e) => setVoStartSec(e.target.value)} style={{ height: 28, marginTop: 2 }} />
                </label>
                <label className="muted" style={{ fontSize: 11.5 }}>
                  Cut End (sec, blank = full)
                  <input className="input" type="number" min={0} step={0.5} placeholder={String(state?.timeline?.voiceover_check?.duration_sec || "end")} value={voEndSec} onChange={(e) => setVoEndSec(e.target.value)} style={{ height: 28, marginTop: 2 }} />
                </label>
              </div>
              {state?.timeline?.voiceover_check?.duration_sec && (
                <div className="muted tabular" style={{ fontSize: 11 }}>
                  Mode: <strong>{state?.timeline?.voiceover_mode || "full"}</strong> • Voiceover length:{" "}
                  <strong>{state.timeline.voiceover_check.duration_sec}s</strong> • Verified video clips total:{" "}
                  <strong>
                    {sceneQueue
                      .reduce((acc, sc) => {
                        const vc = (sc.clips || []).find((c: any) => c.verified);
                        return acc + Number(vc?.duration_sec || 0);
                      }, 0)
                      .toFixed(1)}
                    s
                  </strong>
                </div>
              )}
              {(state?.timeline?.voiceover_warnings || []).length > 0 && (
                <div className="banner warn" style={{ padding: "6px 10px", fontSize: 11.5 }}>
                  <div>
                    {(state.timeline.voiceover_warnings as string[]).map((w, i) => (
                      <div key={i}>• {w}</div>
                    ))}
                  </div>
                </div>
              )}
              {(state?.timeline?.voiceover_scene_report || []).length > 0 && (
                <div className="btn-row">
                  {(state.timeline.voiceover_scene_report as any[]).map((sr) => (
                    <span
                      key={sr.scene_number}
                      className={`badge tabular ${sr.fits ? "ok" : "warn"}`}
                      title={`Raw: ${sr.raw_sec}s → Final: ${sr.final_sec}s (Clip: ${sr.target_sec}s, Tempo: ${sr.tempo}×)`}
                    >
                      S{sr.scene_number}: {sr.final_sec}s/{sr.target_sec}s{sr.tempo > 1.01 ? ` (${sr.tempo}×)` : ""}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Scene Clip Cut / Trim Controls */}
        {sceneQueue.some((sc) => (sc.clips || []).some((c: any) => c.verified)) && (
          <div className="session-card" style={{ marginBottom: 10, gap: 6 }}>
            <strong style={{ color: "var(--ivory)", fontSize: 12.5 }}>Scene Clip Trim / Cut (Optional)</strong>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Scene</th><th>Clip Duration</th><th>Cut Start (s)</th><th>Cut End (s)</th></tr></thead>
                <tbody>
                  {sceneQueue.map((sc) => {
                    const vc = [...(sc.clips || [])].reverse().find((c: any) => c.verified);
                    if (!vc) return null;
                    const t = trims[String(sc.scene_id)] || { start_sec: "", end_sec: "" };
                    return (
                      <tr key={sc.scene_id}>
                        <td className="tabular">Scene {sc.scene_number}</td>
                        <td className="tabular muted">{vc.duration_sec ?? "?"}s</td>
                        <td>
                          <input
                            className="input"
                            type="number"
                            min={0}
                            step={0.25}
                            placeholder="0"
                            style={{ width: 88, height: 26, fontSize: 12 }}
                            value={t.start_sec}
                            onChange={(e) => setTrims((prev) => ({ ...prev, [String(sc.scene_id)]: { ...t, start_sec: e.target.value } }))}
                          />
                        </td>
                        <td>
                          <input
                            className="input"
                            type="number"
                            min={0}
                            step={0.25}
                            placeholder={String(vc.duration_sec || "end")}
                            style={{ width: 88, height: 26, fontSize: 12 }}
                            value={t.end_sec}
                            onChange={(e) => setTrims((prev) => ({ ...prev, [String(sc.scene_id)]: { ...t, end_sec: e.target.value } }))}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <button className="btn" disabled={busy !== null} onClick={() => void renderVideo()}>
          <Film size={14} /> {busy === "render" ? "Rendering with FFmpeg..." : "Quick Render (Full Original Clips)"}
        </button>
      </div>
    </div>
  );
}

export function QaReviewPanel({
  project,
  reviews,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  reviews: any[];
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [state, setState] = useState<any>(null);
  const [notes, setNotes] = useState("");
  const [returnStage, setReturnStage] = useState("EDITED");
  const [qaFrameSec, setQaFrameSec] = useState("1.0");
  const [busy, setBusy] = useState(false);

  const loadState = useCallback(async () => {
    try {
      setState(await apiGet<any>(`/api/editing/projects/${project.id}`));
    } catch { /* ignore */ }
  }, [project.id]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  const submitReview = async (decision: "APPROVE" | "REJECT") => {
    if (decision === "REJECT" && !notes.trim()) {
      onNotice("warn", "Enter revision feedback before rejecting.");
      return;
    }
    setBusy(true);
    try {
      await apiSend(`/api/editing/projects/${project.id}/human-review`, "POST", {
        decision,
        notes: notes.trim(),
        return_to_stage: returnStage,
      });
      setNotes("");
      onNotice(
        decision === "APPROVE" ? "ok" : "info",
        decision === "APPROVE" ? "Final video approved → SEO_READY." : `Revision requested → returned to ${returnStage}.`
      );
      await loadState();
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const checks: any[] = state?.qa_report?.checks || [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel">
        <div className="panel-header">
          <h3>Human Review Video Player</h3>
          <StatusBadge status={state?.qa_report?.overall || "PENDING"} label={`QA: ${state?.qa_report?.overall || "Not rendered"}`} />
        </div>
        {state?.has_render ? (
          <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 300px) minmax(0, 1fr)", gap: 16, alignItems: "start" }}>
            <video
              controls
              src={`/api/editing/projects/${project.id}/render-file?t=${encodeURIComponent(state.updated_at || "")}`}
              style={{ width: "100%", maxHeight: 460, borderRadius: "var(--r-md)", border: "1px solid var(--steel)", background: "var(--obsidian)" }}
            />
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="btn-row">
                <span className="badge tabular">{state.qa_report?.width}×{state.qa_report?.height}</span>
                <span className="badge tabular">{state.qa_report?.duration_sec}s</span>
                <StatusBadge status={project.stage} />
                <a className="btn sm" href={`/api/editing/projects/${project.id}/render-file?download=1`} download>
                  <Download size={12} /> Download MP4
                </a>
                <input
                  className="input"
                  type="number"
                  min={0}
                  step={0.5}
                  style={{ width: 68, height: 26, fontSize: 11.5 }}
                  value={qaFrameSec}
                  onChange={(e) => setQaFrameSec(e.target.value)}
                  title="Frame timestamp (seconds)"
                />
                <a
                  className="btn sm"
                  href={`/api/editing/projects/${project.id}/extract-frame?at_sec=${encodeURIComponent(qaFrameSec || "0")}&download=1`}
                  download
                >
                  <ImageIcon size={12} /> HD Frame (PNG)
                </a>
              </div>
              <textarea
                className="input"
                rows={3}
                placeholder="Review notes or revision feedback..."
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
              <div className="btn-row">
                {["SEO_READY", "UPLOAD_READY", "PUBLISHED", "ANALYTICS_MONITORING", "LEARNING_COMPLETE"].includes(project.stage) ? (
                  <span className="badge ok">✓ Video Approved ({project.stage})</span>
                ) : (
                  <button className="btn primary sm" disabled={busy} onClick={() => void submitReview("APPROVE")}>
                    <CheckCircle2 size={13} /> Approve Final Video → SEO_READY
                  </button>
                )}
                <select className="input" style={{ width: 150, height: 26, fontSize: 12 }} value={returnStage} onChange={(e) => setReturnStage(e.target.value)}>
                  <option value="EDITED">Return → EDITED</option>
                  <option value="FLOW_QUEUED">Return → FLOW_QUEUED</option>
                </select>
                <button className="btn danger sm" disabled={busy} onClick={() => void submitReview("REJECT")}>
                  <XCircle size={13} /> Request Revision
                </button>
              </div>
              <div className="banner warn">
                <span>Rendering alone <strong>never</strong> marks a video ready for publishing. Explicit approval is required.</span>
              </div>
            </div>
          </div>
        ) : (
          <EmptyState message="No rendered video yet. Render the Short in the 'Editing' tab first." />
        )}
      </div>

      <div className="panel">
        <div className="panel-header"><h3>Automated QA Report ({checks.length} checks)</h3></div>
        {checks.length === 0 ? (
          <EmptyState message="QA report is generated automatically after FFmpeg rendering." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
              <tbody>
                {checks.map((c, idx) => (
                  <tr key={idx}>
                    <td className="mono">{c.check}</td>
                    <td><StatusBadge status={c.status} /></td>
                    <td className="secondary">{c.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header"><h3>Review Feedback History ({reviews.length})</h3></div>
        {reviews.length === 0 ? (
          <EmptyState message="No review decisions recorded yet." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Stage</th><th>Reviewer</th><th>Decision</th><th>Notes</th><th>Returned To</th></tr></thead>
              <tbody>
                {reviews.map((r) => (
                  <tr key={r.id}>
                    <td>{r.stage}</td>
                    <td>{r.reviewer}</td>
                    <td><StatusBadge status={r.decision} /></td>
                    <td>{r.notes}</td>
                    <td>{r.target_return_stage || "—"}</td>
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
