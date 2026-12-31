import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Brain,
  Check,
  CheckCircle2,
  Copy,
  FileUp,
  Image,
  Music,
  Play,
  Plus,
  Search,
  ShieldCheck,
  Sliders,
  Sparkles,
  Trash2,
  Upload,
  Volume2,
  X,
} from "lucide-react";
import { apiGet, apiSend } from "../api";
import { ChannelResearchRunner } from "./ChannelResearchRunner";
import { EmotionsPackSection } from "./EmotionsPackSection";
import { PropsLibrarySection } from "./PropsLibrarySection";
import { ResearchEngineSection } from "./ResearchEngineSection";
import { ThumbnailKitSection } from "./ThumbnailKitSection";
import { EmptyState } from "./ui/Primitives";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
type BrainTab =
  | "bible"
  | "visual"
  | "editing_audio"
  | "viral_research"
  | "domain"
  | "voice_music"
  | "memory"
  | "import";

export function ChannelBrainPanel({
  channelId,
  onRefresh,
  onNotice,
}: {
  channelId: number | null;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [brain, setBrain] = useState<any>(null);
  const [tab, setTab] = useState<BrainTab>("bible");
  const [busy, setBusy] = useState<string | null>(null);

  // Domain Library add form
  const [domName, setDomName] = useState("");
  const [domCategory, setDomCategory] = useState("Push");
  const [domAngle, setDomAngle] = useState("strict_side_profile");
  const [domCues, setDomCues] = useState("");
  const [domMistakes, setDomMistakes] = useState("");
  const [domEasier, setDomEasier] = useState("");
  const [domSafety, setDomSafety] = useState("");

  // Voice & Music
  const [auditionUrl, setAuditionUrl] = useState<string>("");
  const [musTitle, setMusTitle] = useState("");
  const [musMood, setMusMood] = useState("calm focused pulse");
  const [musBpm, setMusBpm] = useState("90");
  const [musRole, setMusRole] = useState<"primary_bed" | "elevation_stinger">("primary_bed");
  const [musPrompt, setMusPrompt] = useState("");
  const [musPlanNote, setMusPlanNote] = useState("Google AI Pro — verify commercial rights before monetizing");

  // Prompt Assembler tester
  const [promptStage, setPromptStage] = useState("script");
  const [promptTopic, setPromptTopic] = useState("");
  const [assembledOut, setAssembledOut] = useState<any>(null);

  // Research Importer
  const [impText, setImpText] = useState("");
  const [impUrl, setImpUrl] = useState("");
  const [impSource, setImpSource] = useState("Manual Competitor & Niche Research");
  const [impPriority, setImpPriority] = useState<"user" | "ai">("user");
  const [previewBatch, setPreviewBatch] = useState<any>(null);
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({});

  // Visual Kit Quick Add Character / Environment & Image Engine
  const [newCharHandle, setNewCharHandle] = useState("");
  const [newCharLock, setNewCharLock] = useState("");
  const [newEnvAnchor, setNewEnvAnchor] = useState("");
  const [visualGenEngine, setVisualGenEngine] = useState<"chatgpt_image" | "nano_banana_gemini" | "google_flow_image">("chatgpt_image");
  const [imgCacheBust, setImgCacheBust] = useState<number>(Date.now());

  // Viral Benchmark Research & Competitor Teardown (REVIEW_ONLY by default)
  const [viralData, setViralData] = useState<any>(null);
  const [researchMode, setResearchMode] = useState<"topic_discovery" | "competitor_teardown">("competitor_teardown");
  const [viralPillars, setViralPillars] = useState("");
  const [viralService, setViralService] = useState<"gemini" | "claude" | "chatgpt">("gemini");
  const [viralAttachRefs, setViralAttachRefs] = useState(true);
  const [viralPrompt, setViralPrompt] = useState("");
  const [viralPasteJson, setViralPasteJson] = useState("");
  const [selectedTakeaways, setSelectedTakeaways] = useState<Record<string, { text: string; tag: string; source_report_id?: number; source_teardown_id?: number }>>({});
  const [confirmPushReportId, setConfirmPushReportId] = useState<number | null>(null);
  const [reportSeedToggles, setReportSeedToggles] = useState<Record<number, boolean>>({});
  const [tdTitle, setTdTitle] = useState("");
  const [tdPillar, setTdPillar] = useState("");
  const [tdUrl, setTdUrl] = useState("");
  const [tdChannel, setTdChannel] = useState("");
  const [tdViews, setTdViews] = useState("");
  const [tdWindow, setTdWindow] = useState("");
  const [tdAccountStyle, setTdAccountStyle] = useState("");
  const [tdLengthSec, setTdLengthSec] = useState("");
  const [tdAvgCutSec, setTdAvgCutSec] = useState("");
  const [tdHook, setTdHook] = useState("");
  const [tdHookSpoken, setTdHookSpoken] = useState("");
  const [tdCuesStyle, setTdCuesStyle] = useState("");
  const [tdOverlays, setTdOverlays] = useState("");
  const [tdStyle, setTdStyle] = useState("");
  const [tdCadence, setTdCadence] = useState("");
  const [tdMusic, setTdMusic] = useState("");

  const loadBrain = useCallback(async () => {
    if (!channelId) {
      setBrain(null);
      setViralData(null);
      return;
    }
    try {
      const [data, viral] = await Promise.all([
        apiGet<any>(`/api/brain/channels/${channelId}`),
        apiGet<any>(`/api/brain/channels/${channelId}/viral-research`).catch(() => null),
      ]);
      setBrain(data);
      if (viral) {
        setViralData(viral);
        setViralPillars((p) => p || (viral.default_pillars || []).join(", "));
      }
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    }
  }, [channelId, onNotice]);

  useEffect(() => {
    setPreviewBatch(null);
    setAssembledOut(null);
    setAuditionUrl("");
    setViralPillars("");
    setViralPrompt("");
    setViralPasteJson("");
    void loadBrain();
  }, [loadBrain]);

  if (!channelId) {
    return <EmptyState message="Select or create a channel in the sidebar first." />;
  }
  if (!brain) {
    return <EmptyState message="Loading Channel Brain..." />;
  }

  const saveBrainPatch = async (patch: Record<string, any>, msg = "Saved Channel Brain changes.") => {
    setBusy("save");
    try {
      const next = await apiSend<any>(`/api/brain/channels/${channelId}`, "PUT", patch);
      setBrain(next);
      onNotice("ok", msg);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const approveBrain = async () => {
    setBusy("approve");
    try {
      const next = await apiSend<any>(`/api/brain/channels/${channelId}/approve`, "POST");
      setBrain(next);
      onNotice("ok", `Approved Channel Brain for '${next.channel_name}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const bible = brain.bible || {};
  const vkit = brain.visual_kit || {};
  const palette = vkit.palette || {};
  const characters: any[] = vkit.characters || [];
  const cameraMatrix: Record<string, { label: string; use_for: string }> = vkit.camera_angle_matrix || {};
  const voiceKit = brain.voice_kit || {};
  const routing = brain.ai_routing || {};
  const accounts: any[] = brain.accounts || [];
  const budget = brain.production_budget || {};
  const gates = brain.gate_checklists || {};
  const pendingRules = (brain.memory || []).filter((m: any) => m.status === "PENDING_APPROVAL");

  const SERVICE_OPTIONS = [
    { value: "gemini", label: "Gemini" },
    { value: "claude", label: "Claude" },
    { value: "chatgpt", label: "ChatGPT" },
    { value: "google_flow", label: "Google Flow" },
    { value: "google_flow_music", label: "Google Flow Music" },
    { value: "youtube_studio", label: "YouTube Studio" },
  ];

  const renderAccountOptions = (serviceKey: string) => (
    <>
      <option value="">Auto (Service Default)</option>
      {accounts.map((acct: any) => {
        const allowed: string[] = acct.allowed_services || [];
        const supports = !serviceKey || allowed.includes(serviceKey);
        const isDefault = (acct.default_for_services || []).includes(serviceKey);
        const tag = isDefault ? "★ default" : supports ? "ready" : "site not in allowlist";
        return (
          <option key={acct.account_key} value={acct.account_key}>
            {acct.display_name} ({acct.account_key}) — {tag}
          </option>
        );
      })}
    </>
  );

  const updateStageRouting = (stageKey: string, patch: Record<string, any>) => {
    const cur = routing[stageKey] || { primary: "chatgpt", primary_account: "", fallback: [], fallback_account: "" };
    setBrain({
      ...brain,
      ai_routing: {
        ...routing,
        [stageKey]: { ...cur, ...patch },
      },
    });
  };

  const visualAssetSrc = (a: any) => {
    const raw = String(a?.url || "");
    if (!raw && a?.id) return `/api/visual/assets/${a.id}/file?v=${imgCacheBust}`;
    return `${raw.replace("/api/assets/", "/api/visual/assets/")}?v=${imgCacheBust}`;
  };

  const uploadVisualAsset = async (
    slotKey: string,
    assetType: string,
    defaultName: string,
    file: File
  ) => {
    setBusy(`up-${slotKey || assetType}`);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("name", defaultName);
      fd.append("asset_type", assetType);
      fd.append("slot_key", slotKey);
      fd.append("auto_approve", "true");
      const res = await fetch(`/api/brain/channels/${channelId}/visual-assets/upload`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error(await res.text());
      setImgCacheBust(Date.now());
      onNotice("ok", `Uploaded & approved Visual Kit asset for ${slotKey || assetType}.`);
      await loadBrain();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const replaceVisualAssetFile = async (assetId: number, file: File) => {
    setBusy(`rep-img-${assetId}`);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/brain/channels/${channelId}/visual-assets/${assetId}/replace-file`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error(await res.text());
      setImgCacheBust(Date.now());
      onNotice("ok", `Replaced image file on Visual Kit asset #${assetId}.`);
      await loadBrain();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteVisualAsset = async (assetId: number, label: string) => {
    setBusy(`del-va-${assetId}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/visual-assets/${assetId}`, "DELETE");
      onNotice("ok", `Deleted '${label}' (#${assetId}) from Visual Kit.`);
      await loadBrain();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const decideVisualAsset = async (assetId: number, status: "APPROVED" | "REJECTED") => {
    setBusy(`dec-${assetId}`);
    try {
      await apiSend(`/api/visual/assets/${assetId}/decision`, "PUT", { status });
      onNotice("ok", `Marked visual asset #${assetId} as ${status}.`);
      await loadBrain();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const copyVisualPrompt = async (label: string, text: string) => {
    if (!text.trim()) {
      onNotice("warn", `${label} prompt is empty.`);
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      onNotice("ok", `Copied '${label}' prompt.`);
    } catch {
      onNotice("warn", "Clipboard blocked — select text inside textarea and copy.");
    }
  };

  const sendVisualSlotToEngine = async (label: string, promptText: string) => {
    if (!promptText.trim()) {
      onNotice("warn", `Enter a prompt for '${label}' first.`);
      return;
    }
    setBusy(`vgen-${label}`);
    try {
      const res = await apiSend<any>("/api/image-gen/prepare", "POST", {
        engine_key: visualGenEngine,
        prompt_text: promptText.trim(),
        channel_id: brain.channel_id,
        stage: "visual",
        attach_approved_refs: true,
      });
      onNotice(res.status === "SUCCEEDED" ? "ok" : "info", `${label} -> ${res.message}`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-hero">
        <div className="panel-header" style={{ marginBottom: 8 }}>
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <Brain size={16} color="var(--ice-blue)" />
              <strong style={{ fontSize: 15, color: "var(--ivory)" }}>
                Channel Brain — {brain.channel_name}
              </strong>
              <StatusBadge status={brain.review_status === "APPROVED" ? "APPROVED" : "WAITING_FOR_APPROVAL"} label={brain.review_status} />
              <span className="badge info">channel_id: #{brain.channel_id} (strictly isolated)</span>
            </div>
            <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>
              Niche: {brain.channel_niche} • Mode: <code>{brain.visual_mode}</code> • Default Format: <code>{brain.default_format}</code>
              {brain.seeded_notes ? ` • ${brain.seeded_notes}` : ""}
            </div>
          </div>
          <div className="btn-row">
            {brain.review_status !== "APPROVED" && (
              <button className="btn primary sm" disabled={busy !== null} onClick={() => void approveBrain()}>
                <CheckCircle2 size={13} /> Approve Seeded Brain
              </button>
            )}
          </div>
        </div>

        <div className="tab-bar" role="tablist">
          {(
            [
              ["bible", "Bible, Routing & Budget"],
              ["visual", `Visual Kit (${(brain.visual_kit_assets || []).length} img)`],
              ["editing_audio", "Editing & Audio Profile"],
              ["viral_research", `Viral Research (${(viralData?.teardowns || []).length})`],
              ["domain", `Domain Library (${(brain.domain_library || []).length})`],
              ["voice_music", `Voice & Music (${(brain.music_library || []).length})`],
              ["memory", `Memory & Prompt (${pendingRules.length} pending)`],
              ["import", "Bring Your Own Research"],
            ] as [BrainTab, string][]
          ).map(([id, label]) => (
            <button key={id} className={`tab-btn ${tab === id ? "active" : ""}`} onClick={() => setTab(id)}>
              {label}
            </button>
          ))}
        </div>
        {brain.readiness && (
          <div className={`banner ${brain.readiness.ready ? "ok" : "warn"}`} style={{ marginTop: 8, padding: "7px 10px" }}>
            <ShieldCheck size={14} />
            <span style={{ fontSize: 12 }}>
              <strong>Assets-First Readiness:</strong>{" "}
              {brain.readiness.ready
                ? `READY (${brain.readiness.uploaded_image_count} approved Visual Kit image(s) attached to AI runs)`
                : `Missing: ${(brain.readiness.missing || []).join(", ")}`}
              {" • "}Char Images: <code>{brain.readiness.summary?.character_base_images ?? 0}</code>
              {" • "}Env Anchor: <code>{brain.readiness.summary?.environment_anchor ? "yes" : "no"}</code>
              {" • "}Voice: <code>{brain.readiness.summary?.voice_profile ? "yes" : "no"}</code>
              {" • "}Music Tracks: <code>{brain.readiness.summary?.music_tracks ?? 0}</code>
            </span>
          </div>
        )}
      </div>

      {/* 1. BIBLE, AI ROUTING, BUDGET & PER-CHANNEL GATE CHECKLISTS */}
      {tab === "bible" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header">
              <h3>Channel Bible &amp; Format Defaults</h3>
              <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ default_format: brain.default_format, visual_mode: brain.visual_mode, bible })}>
                Save Bible
              </button>
            </div>
            <div className="form-grid">
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Default Format</span>
                <select
                  className="input"
                  value={brain.default_format}
                  onChange={(e) => setBrain({ ...brain, default_format: e.target.value })}
                >
                  <option value="short">Shorts (9:16)</option>
                  <option value="long">Long-Form (16:9)</option>
                  <option value="mixed">Mixed (Shorts + Long)</option>
                </select>
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Visual Mode</span>
                <select
                  className="input"
                  value={brain.visual_mode}
                  onChange={(e) => setBrain({ ...brain, visual_mode: e.target.value })}
                >
                  <option value="editorial_anatomy_2d">editorial_anatomy_2d (Monochrome Paper Pencil-Sketch)</option>
                  <option value="out_of_frame_recurring">out_of_frame_recurring (Faceless Live-Style)</option>
                  <option value="animated_host">animated_host</option>
                </select>
              </label>
            </div>
            <div className="bible-grid">
              <div className="bible-field">
                <div className="field-label-row">
                  <label className="field-label">Target Audience</label>
                  <span className="field-hint">Who watches &amp; struggles with this</span>
                </div>
                <textarea
                  className="input brain-textarea"
                  rows={4}
                  placeholder="Describe your exact viewer, level, constraints, and goals..."
                  value={bible.audience || ""}
                  onChange={(e) => setBrain({ ...brain, bible: { ...bible, audience: e.target.value } })}
                />
              </div>
              <div className="bible-field">
                <div className="field-label-row">
                  <label className="field-label">Channel Promise</label>
                  <span className="field-hint">Core takeaway per video</span>
                </div>
                <textarea
                  className="input brain-textarea"
                  rows={4}
                  placeholder="What every video delivers in simple, honest terms..."
                  value={bible.promise || ""}
                  onChange={(e) => setBrain({ ...brain, bible: { ...bible, promise: e.target.value } })}
                />
              </div>
              <div className="bible-field">
                <div className="field-label-row">
                  <label className="field-label">Voice &amp; Tone</label>
                  <span className="field-hint">Attitude, pacing &amp; guardrails</span>
                </div>
                <textarea
                  className="input brain-textarea"
                  rows={4}
                  placeholder="e.g. Calm, practical, authoritative, zero hype..."
                  value={bible.tone || ""}
                  onChange={(e) => setBrain({ ...brain, bible: { ...bible, tone: e.target.value } })}
                />
              </div>
              <div className="bible-field">
                <div className="field-label-row">
                  <label className="field-label">Delivery Style</label>
                  <span className="field-hint">Frame-1 hook &amp; structure</span>
                </div>
                <textarea
                  className="input brain-textarea"
                  rows={4}
                  placeholder="How scripts open, teach, and close..."
                  value={bible.delivery_style || ""}
                  onChange={(e) => setBrain({ ...brain, bible: { ...bible, delivery_style: e.target.value } })}
                />
              </div>
              <div className="bible-field full">
                <div className="field-label-row">
                  <label className="field-label">Never Does Rules (1 rule per line)</label>
                  <span className="field-hint">Injected into research, scripts &amp; SEO guardrails</span>
                </div>
                <textarea
                  className="input brain-textarea"
                  rows={3}
                  placeholder="One guardrail per line..."
                  value={(bible.never_does || []).join("\n")}
                  onChange={(e) =>
                    setBrain({
                      ...brain,
                      bible: {
                        ...bible,
                        never_does: e.target.value.split("\n").map((s) => s.trim()).filter(Boolean),
                      },
                    })
                  }
                />
              </div>
              <div className="bible-field full">
                <div className="field-label-row">
                  <label className="field-label">Researched Patterns &amp; Teardown Learnings ({(brain.researched_pattern_rules || []).length})</label>
                  <span className="field-hint">Toggle Active / Muted or delete any rule without losing its original teardown report</span>
                </div>
                {(brain.researched_pattern_rules || []).length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 8 }}>
                    {(brain.researched_pattern_rules || []).map((rule: any) => {
                      const isMuted = rule.status === "MUTED";
                      return (
                        <div
                          key={rule.id}
                          className="session-card"
                          style={{
                            flexDirection: "row",
                            justifyContent: "space-between",
                            alignItems: "center",
                            gap: 10,
                            opacity: isMuted ? 0.62 : 1,
                          }}
                        >
                          <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                            <div className="btn-row">
                              <span className={`badge ${isMuted ? "warn" : "ok"}`}>{isMuted ? "MUTED" : "ACTIVE"}</span>
                              {rule.tag && <span className="badge info">{rule.tag}</span>}
                              {rule.source_report_id && <span className="muted mono" style={{ fontSize: 10.5 }}>Report #{rule.source_report_id}</span>}
                            </div>
                            <span style={{ fontSize: 12, textDecoration: isMuted ? "line-through" : "none" }}>{rule.text}</span>
                          </div>
                          <div className="btn-row">
                            <button
                              className={`btn sm ${isMuted ? "primary" : "ghost"}`}
                              disabled={busy !== null}
                              onClick={async () => {
                                setBusy(`rp-tog-${rule.id}`);
                                try {
                                  const nextStatus = isMuted ? "ACTIVE" : "MUTED";
                                  await apiSend(`/api/brain/channels/${channelId}/researched-patterns/${encodeURIComponent(rule.id)}`, "PUT", { status: nextStatus });
                                  onNotice("ok", `Rule marked ${nextStatus}.`);
                                  await loadBrain();
                                } catch (err) {
                                  onNotice("error", err instanceof Error ? err.message : String(err));
                                } finally {
                                  setBusy(null);
                                }
                              }}
                            >
                              {isMuted ? "Activate" : "Mute"}
                            </button>
                            <button
                              className="btn danger sm"
                              disabled={busy !== null}
                              title="Remove rule from Channel Brain (original teardown report stays intact)"
                              onClick={async () => {
                                setBusy(`rp-del-${rule.id}`);
                                try {
                                  await apiSend(`/api/brain/channels/${channelId}/researched-patterns/${encodeURIComponent(rule.id)}`, "DELETE");
                                  onNotice("ok", "Removed rule from Channel Brain (source report preserved).");
                                  await loadBrain();
                                } catch (err) {
                                  onNotice("error", err instanceof Error ? err.message : String(err));
                                } finally {
                                  setBusy(null);
                                }
                              }}
                            >
                              <Trash2 size={11} />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
                <textarea
                  className="input brain-textarea"
                  rows={3}
                  placeholder="Optional manual patterns (1 per line) — muted rules above stay excluded from AI prompts..."
                  value={(bible.researched_patterns || []).join("\n")}
                  onChange={(e) =>
                    setBrain({
                      ...brain,
                      bible: {
                        ...bible,
                        researched_patterns: e.target.value.split("\n").map((s) => s.trim()).filter(Boolean),
                      },
                    })
                  }
                />
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3>Flow Credit, Total Duration &amp; Scene Budget</h3>
              <button className="btn sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ production_budget: budget }, "Saved duration, scene & credit budget.")}>
                Save Budget
              </button>
            </div>
            <div className="form-grid" style={{ marginBottom: 0 }}>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Default Short Seconds</span>
                <input className="input" type="number" min={10} max={90} value={budget.default_short_duration_sec ?? 30} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, default_short_duration_sec: Number(e.target.value) || 30 } })} />
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Default Long Seconds</span>
                <input className="input" type="number" min={60} max={3600} value={budget.default_long_duration_sec ?? 420} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, default_long_duration_sec: Number(e.target.value) || 420 } })} />
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Min Scenes</span>
                <input className="input" type="number" value={budget.min_scenes ?? 4} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, min_scenes: Number(e.target.value) || 4 } })} />
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Max Scenes</span>
                <input className="input" type="number" value={budget.max_scenes ?? 6} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, max_scenes: Number(e.target.value) || 6 } })} />
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Flow Video Model (Credit Billing)</span>
                <select
                  className="input"
                  value={budget.flow_model || "veo_3_1_lite"}
                  onChange={(e) => {
                    const nextModel = e.target.value;
                    setBrain({
                      ...brain,
                      production_budget: {
                        ...budget,
                        flow_model: nextModel,
                        credits_per_flow_clip: nextModel === "omni_1_2_720p" ? 18 : nextModel === "omni_1_2_360p" ? 6 : 10,
                      },
                    });
                  }}
                >
                  <option value="omni_1_2_720p">Omni 1.2 · 720p HQ (3 cr/sec · 8s=24 cr)</option>
                  <option value="omni_1_2_360p">Omni 1.2 · 360p Draft (1 cr/sec)</option>
                  <option value="veo_3_1_lite">Veo 3.1 Lite · 720p (10 cr/clip flat)</option>
                </select>
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Credits / Flow Clip (flat mode)</span>
                <input className="input" type="number" value={budget.credits_per_flow_clip ?? 10} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, credits_per_flow_clip: Number(e.target.value) || 10 } })} />
              </label>
              <label className="session-card" style={{ gap: 4 }}>
                <span className="muted" style={{ fontSize: 11 }}>Max Flow Credits / Video</span>
                <input className="input" type="number" value={budget.max_flow_credits ?? 48} onChange={(e) => setBrain({ ...brain, production_budget: { ...budget, max_flow_credits: Number(e.target.value) || 48 } })} />
              </label>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <div>
                <h3>Per-Task AI Engine &amp; Account Routing</h3>
                <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>
                  Choose the primary AI + browser account, plus ordered fallback AI(s) &amp; backup account per workflow stage.
                </div>
              </div>
              <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ ai_routing: routing }, "Saved AI & account routing defaults.")}>
                Save Routing
              </button>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Stage</th>
                    <th>Primary Agent</th>
                    <th>Primary Account</th>
                    <th>Fallback 1</th>
                    <th>Fallback 2 (Optional)</th>
                    <th>Fallback Account</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(routing).map(([stageKey, cfg]: [string, any]) => {
                    const fbList: string[] = Array.isArray(cfg?.fallback) ? cfg.fallback : [];
                    const fb1 = fbList[0] || "";
                    const fb2 = fbList[1] || "";
                    const setFallbacks = (next1: string, next2: string) => {
                      const nextList = [next1, next2].filter(Boolean);
                      updateStageRouting(stageKey, { fallback: nextList });
                    };
                    return (
                      <tr key={stageKey}>
                        <td className="mono" style={{ verticalAlign: "middle", fontWeight: 600 }}>{stageKey}</td>
                        <td>
                          <select
                            className="input"
                            style={{ height: 30, fontSize: 12, minWidth: 135 }}
                            value={cfg?.primary || "chatgpt"}
                            onChange={(e) => updateStageRouting(stageKey, { primary: e.target.value })}
                          >
                            {SERVICE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <select
                            className="input"
                            style={{ height: 30, fontSize: 12, minWidth: 175 }}
                            value={cfg?.primary_account || ""}
                            onChange={(e) => updateStageRouting(stageKey, { primary_account: e.target.value })}
                          >
                            {renderAccountOptions(cfg?.primary || "")}
                          </select>
                        </td>
                        <td>
                          <select
                            className="input"
                            style={{ height: 30, fontSize: 12, minWidth: 125 }}
                            value={fb1}
                            onChange={(e) => setFallbacks(e.target.value, fb2)}
                          >
                            <option value="">None</option>
                            {SERVICE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <select
                            className="input"
                            style={{ height: 30, fontSize: 12, minWidth: 125 }}
                            value={fb2}
                            disabled={!fb1}
                            onChange={(e) => setFallbacks(fb1, e.target.value)}
                          >
                            <option value="">None</option>
                            {SERVICE_OPTIONS.filter((opt) => opt.value !== fb1).map((opt) => (
                              <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <select
                            className="input"
                            style={{ height: 30, fontSize: 12, minWidth: 175 }}
                            disabled={!fb1}
                            value={cfg?.fallback_account || ""}
                            onChange={(e) => updateStageRouting(stageKey, { fallback_account: e.target.value })}
                          >
                            {renderAccountOptions(fb1)}
                          </select>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3>Configurable Gate 1 &amp; Gate 2 Checklists</h3>
              <button className="btn sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ gate_checklists: gates }, "Saved per-channel gate checklists.")}>
                Save Checklists
              </button>
            </div>
            <div className="bible-grid" style={{ marginBottom: 0 }}>
              <div className="bible-field">
                <div className="field-label-row">
                  <strong className="field-label">Gate 1 (Plan / Script Approval)</strong>
                  <span className="field-hint">1 check per line</span>
                </div>
                <textarea
                  className="input brain-textarea lg"
                  rows={5}
                  value={(gates.gate_1 || []).join("\n")}
                  onChange={(e) => setBrain({ ...brain, gate_checklists: { ...gates, gate_1: e.target.value.split("\n").map((s) => s.trim()).filter(Boolean) } })}
                />
              </div>
              <div className="bible-field">
                <div className="field-label-row">
                  <strong className="field-label">Gate 2 (Final Video &amp; Packaging)</strong>
                  <span className="field-hint">1 check per line</span>
                </div>
                <textarea
                  className="input brain-textarea lg"
                  rows={5}
                  value={(gates.gate_2 || []).join("\n")}
                  onChange={(e) => setBrain({ ...brain, gate_checklists: { ...gates, gate_2: e.target.value.split("\n").map((s) => s.trim()).filter(Boolean) } })}
                />
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 2. VISUAL KIT: PALETTE, @HANDLE WITH 5 LAYOUTS, CAMERA ANGLE MATRIX */}
      {tab === "visual" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header">
              <h3>Color Palette ({brain.visual_mode})</h3>
              <button className="btn sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ visual_kit: vkit }, "Saved Visual Kit.")}>
                Save Visual Kit
              </button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 8 }}>
              {Object.entries(palette).map(([k, hex]: [string, any]) => (
                <div key={k} className="session-card" style={{ gap: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ width: 22, height: 22, borderRadius: 4, background: String(hex), border: "1px solid var(--steel)", flexShrink: 0 }} />
                    <strong style={{ fontSize: 11.5 }}>{k}</strong>
                  </div>
                  <input
                    className="input mono"
                    style={{ height: 26, fontSize: 11 }}
                    value={String(hex)}
                    onChange={(e) =>
                      setBrain({
                        ...brain,
                        visual_kit: { ...vkit, palette: { ...palette, [k]: e.target.value } },
                      })
                    }
                  />
                </div>
              ))}
            </div>
            {(vkit.muscle_groups || []).length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="muted" style={{ fontSize: 11.5, marginBottom: 6 }}>
                  Target Muscle Groups ({vkit.muscle_groups.length} — heavy 6B charcoal cross-hatching `#242623` on active group only):
                </div>
                <div className="btn-row" style={{ flexWrap: "wrap" }}>
                  {(vkit.muscle_groups as string[]).map((mg) => (
                    <span key={mg} className="badge mono">{mg}</span>
                  ))}
                </div>
              </div>
            )}
          </div>

          {(characters.length > 0
            ? characters
            : [{ handle: `@${String(brain.channel_name || "Character").replace(/\s+/g, "_")}`, name: "No character entity saved on this channel yet — switch channel in the sidebar or add/save one below", identity_lock: "", review_status: "PENDING_REVIEW", layouts: {} }]
          ).map((ch, cIdx) => (
            <div key={ch.handle || cIdx} className="panel">
              <div className="panel-header">
                <div>
                  <h3>Character Entity: {ch.handle}</h3>
                  <div className="muted" style={{ fontSize: 11.5 }}>{ch.name}</div>
                </div>
                <div className="btn-row">
                  <select
                    className="input"
                    style={{ width: 175, height: 28, fontSize: 11.5 }}
                    value={visualGenEngine}
                    onChange={(e) => setVisualGenEngine(e.target.value as any)}
                  >
                    <option value="chatgpt_image">ChatGPT Images (0 cr)</option>
                    <option value="nano_banana_gemini">Nano Banana / Gemini</option>
                    <option value="google_flow_image">Google Flow Images</option>
                  </select>
                  <StatusBadge status={ch.review_status === "APPROVED" ? "APPROVED" : "PENDING"} label={ch.review_status || "PENDING_REVIEW"} />
                </div>
              </div>
              <div className="bible-field" style={{ marginBottom: 12 }}>
                <div className="field-label-row">
                  <span className="field-label">Verbatim Identity Lock (injected word-for-word into Flow / Visual prompts)</span>
                  <div className="btn-row">
                    <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ visual_kit: vkit }, "Saved Verbatim Identity Lock.")}>
                      <Check size={11} /> Save Verbatim
                    </button>
                    <button className="btn ghost sm" onClick={() => void copyVisualPrompt("Verbatim Identity Lock", ch.identity_lock || "")}>
                      <Copy size={11} /> Copy Verbatim
                    </button>
                    <button className="btn sm" disabled={busy !== null} onClick={() => void sendVisualSlotToEngine("verbatim", ch.identity_lock || "")}>
                      <Play size={11} /> Generate Ref
                    </button>
                  </div>
                </div>
                <textarea
                  className="input mono brain-textarea"
                  rows={4}
                  placeholder={`Enter verbatim character lock for ${brain.channel_name}...`}
                  value={ch.identity_lock || ""}
                  onChange={(e) => {
                    const nextChars = characters.length > 0 ? [...characters] : [{ ...ch }];
                    nextChars[cIdx] = { ...nextChars[cIdx], identity_lock: e.target.value };
                    setBrain({ ...brain, visual_kit: { ...vkit, characters: nextChars } });
                  }}
                />
              </div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8, flexWrap: "wrap", gap: 8 }}>
                <div className="muted" style={{ fontSize: 11.5 }}>
                  5 Dedicated Reference Layout Slots — Prompt, Preview, Upload / Replace &amp; Delete Image:
                </div>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={() => void saveBrainPatch({ visual_kit: vkit }, "Saved all Visual Kit prompts & layout slots.")}
                >
                  Save All Visual Kit Prompts
                </button>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10 }}>
                {["front_standing", "side_profile", "three_quarter_back", "floor_prone_supine", "overhead_stance"].map((slot) => {
                  const slotAssetId = (vkit.uploaded_slot_assets || {})[slot];
                  const assetsList: any[] = brain.visual_kit_assets || [];
                  const matched =
                    assetsList.find((a: any) => a.id === slotAssetId) ||
                    assetsList.find((a: any) => `${a.name} ${a.description}`.toLowerCase().includes(slot));
                  const slotPrompt = String((ch.layouts || {})[slot] || "");
                  return (
                    <div key={slot} className="session-card" style={{ gap: 6 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <code style={{ fontSize: 11.5, color: "var(--ice-blue)" }}>{slot}</code>
                        {matched && <StatusBadge status={matched.approval_status === "APPROVED" ? "APPROVED" : "WAITING_FOR_APPROVAL"} label={matched.approval_status} />}
                      </div>
                      {matched?.url ? (
                        <img src={visualAssetSrc(matched)} alt={slot} style={{ width: "100%", height: 115, objectFit: "contain", background: "#111214", borderRadius: 4, border: "1px solid var(--border)" }} />
                      ) : (
                        <div className="muted" style={{ height: 54, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 11, border: "1px dashed var(--border)", borderRadius: 4 }}>
                          No reference uploaded yet
                        </div>
                      )}
                      <textarea
                        className="input mono brain-textarea"
                        rows={3}
                        placeholder={`Prompt for ${slot}...`}
                        value={slotPrompt}
                        onChange={(e) => {
                          const nextChars = characters.length > 0 ? [...characters] : [{ ...ch }];
                          nextChars[cIdx] = {
                            ...nextChars[cIdx],
                            layouts: { ...(nextChars[cIdx].layouts || {}), [slot]: e.target.value },
                          };
                          setBrain({ ...brain, visual_kit: { ...vkit, characters: nextChars } });
                        }}
                      />
                      <div className="btn-row" style={{ flexWrap: "wrap" }}>
                        <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ visual_kit: vkit }, `Saved '${slot}' prompt.`)}>
                          <Check size={11} /> Save Prompt
                        </button>
                        <button className="btn ghost sm" onClick={() => void copyVisualPrompt(slot, slotPrompt)}>
                          <Copy size={11} /> Copy
                        </button>
                        <button className="btn sm" disabled={busy !== null} onClick={() => void sendVisualSlotToEngine(slot, slotPrompt)}>
                          <Play size={11} /> Generate
                        </button>
                        <label className="btn primary sm" style={{ cursor: "pointer" }}>
                          <Upload size={11} /> {matched ? "Replace" : "Upload"}
                          <input
                            type="file"
                            hidden
                            accept=".png,.jpg,.jpeg,.webp"
                            onChange={(e) => {
                              const f = e.target.files?.[0];
                              if (f) {
                                if (matched) void replaceVisualAssetFile(matched.id, f);
                                else void uploadVisualAsset(slot, "character_profile", `${slot} Reference`, f);
                              }
                            }}
                          />
                        </label>
                        {matched && matched.approval_status !== "APPROVED" && (
                          <button className="btn sm" disabled={busy !== null} onClick={() => void decideVisualAsset(matched.id, "APPROVED")}>
                            <Check size={11} /> Approve
                          </button>
                        )}
                        {matched && (
                          <button
                            className="btn danger sm"
                            disabled={busy !== null}
                            onClick={() => void deleteVisualAsset(matched.id, matched.name || slot)}
                          >
                            <Trash2 size={11} /> Delete Image
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}

          <div className="panel">
            <div className="panel-header">
              <h3>Environment Anchor, Body &amp; Clothing Look, Channel Logo &amp; Props &amp; Lighting Ref</h3>
              <button
                className="btn primary sm"
                disabled={busy !== null}
                onClick={() => void saveBrainPatch({ visual_kit: vkit }, "Saved Visual Kit anchor prompts & characters.")}
              >
                Save Anchor Prompts &amp; Environment
              </button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10, marginBottom: 12 }}>
              {[
                { key: "environment_anchor", promptField: "environment_anchor_prompt", assetType: "environment", label: "Environment Anchor" },
                { key: "body_clothing_look", promptField: "body_clothing_prompt", assetType: "clothing", label: "Body & Clothing Look" },
                { key: "channel_logo_ref", promptField: "channel_logo_prompt", assetType: "channel_logo", label: "Channel Logo" },
                { key: "props_lighting", promptField: "props_lighting_prompt", assetType: "recurring_props", label: "Props & Lighting Ref" },
              ].map((cat) => {
                const assetsForCat = (brain.visual_kit_assets || []).filter((a: any) => a.asset_type === cat.assetType || (cat.assetType === "clothing" && a.asset_type === "body_proportions"));
                const first = assetsForCat[0];
                const catPrompt = String(vkit[cat.promptField] || "");
                return (
                  <div key={cat.key} className="session-card" style={{ gap: 6 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <strong style={{ fontSize: 12 }}>{cat.label}</strong>
                      <span className="badge info">{assetsForCat.length}</span>
                    </div>
                    {first?.url ? (
                      <img src={visualAssetSrc(first)} alt={cat.label} style={{ width: "100%", height: 96, objectFit: "contain", background: "#111214", borderRadius: 4, border: "1px solid var(--border)" }} />
                    ) : (
                      <div className="muted" style={{ fontSize: 11 }}>No {cat.label.toLowerCase()} uploaded</div>
                    )}
                    <label className="field-label" style={{ fontSize: 10.5, marginTop: 2 }}>Prompt Slot ({cat.label})</label>
                    <textarea
                      className="input mono brain-textarea"
                      rows={4}
                      placeholder={`Prompt to generate ${cat.label}...`}
                      value={catPrompt}
                      onChange={(e) => setBrain({ ...brain, visual_kit: { ...vkit, [cat.promptField]: e.target.value } })}
                    />
                    <div className="btn-row" style={{ flexWrap: "wrap" }}>
                      <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ visual_kit: vkit }, `Saved '${cat.label}' prompt.`)}>
                        <Check size={11} /> Save Prompt
                      </button>
                      <button className="btn ghost sm" onClick={() => void copyVisualPrompt(cat.label, catPrompt)}>
                        <Copy size={11} /> Copy
                      </button>
                      <button className="btn sm" disabled={busy !== null} onClick={() => void sendVisualSlotToEngine(cat.label, catPrompt)}>
                        <Play size={11} /> Generate
                      </button>
                      <label className="btn primary sm" style={{ cursor: "pointer" }}>
                        <Upload size={11} /> {first ? "Replace" : `Upload ${cat.label}`}
                        <input
                          type="file"
                          hidden
                          accept=".png,.jpg,.jpeg,.webp"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) {
                              if (first) void replaceVisualAssetFile(first.id, f);
                              else void uploadVisualAsset(cat.key, cat.assetType, cat.label, f);
                            }
                          }}
                        />
                      </label>
                      {first && first.approval_status !== "APPROVED" && (
                        <button className="btn sm" disabled={busy !== null} onClick={() => void decideVisualAsset(first.id, "APPROVED")}>
                          <Check size={11} /> Approve
                        </button>
                      )}
                      {first && (
                        <button
                          className="btn danger sm"
                          disabled={busy !== null}
                          onClick={() => void deleteVisualAsset(first.id, first.name || cat.label)}
                        >
                          <Trash2 size={11} /> Delete Image
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="form-grid">
              <input
                className="input"
                placeholder="Environment anchor description (e.g. Warm matte #F4F3EE sketch floor)"
                value={newEnvAnchor || vkit.environment_anchor || ""}
                onChange={(e) => {
                  setNewEnvAnchor(e.target.value);
                  setBrain({ ...brain, visual_kit: { ...vkit, environment_anchor: e.target.value } });
                }}
              />
              <input className="input" placeholder="New Character @handle" value={newCharHandle} onChange={(e) => setNewCharHandle(e.target.value)} />
              <input className="input" placeholder="New Character Identity Lock..." value={newCharLock} onChange={(e) => setNewCharLock(e.target.value)} />
              <button
                className="btn primary sm"
                disabled={!newCharHandle.trim()}
                onClick={async () => {
                  const nextChars = [
                    ...characters,
                    {
                      handle: newCharHandle.trim(),
                      identity_lock: newCharLock.trim(),
                      role: "Recurring character",
                      layout_slots: { front_standing: newCharLock.trim() },
                    },
                  ];
                  setNewCharHandle("");
                  setNewCharLock("");
                  await saveBrainPatch({ visual_kit: { ...vkit, characters: nextChars } }, "Added new character entity.");
                }}
              >
                <Plus size={12} /> Add Character Entity
              </button>
            </div>
          </div>

          <EmotionsPackSection
            channelId={channelId}
            emotions={brain.emotions || []}
            onRefresh={loadBrain}
            onNotice={onNotice}
          />

          <PropsLibrarySection
            channelId={channelId}
            propsLibrary={brain.props_library || []}
            onRefresh={loadBrain}
            onNotice={onNotice}
          />

          {vkit.thumbnail_kit && (() => {
            const thumbAnchorId = vkit.thumbnail_kit?.style_anchor_asset_id || (vkit.uploaded_slot_assets || {}).thumbnail_style_anchor;
            const thumbAnchor = (brain.visual_kit_assets || []).find(
              (a: any) => a.id === thumbAnchorId || a.slot_key === "thumbnail_style_anchor"
            );
            return (
              <ThumbnailKitSection
                thumbnailKit={vkit.thumbnail_kit}
                anchorImageUrl={thumbAnchor?.url ? visualAssetSrc(thumbAnchor) : null}
                onUploadAnchor={async (f) => {
                  if (thumbAnchor) await replaceVisualAssetFile(thumbAnchor.id, f);
                  else await uploadVisualAsset("thumbnail_style_anchor", "reference_image", "Thumbnail Style Anchor", f);
                }}
                onSave={async (nextTk) => {
                  await saveBrainPatch({ visual_kit: { ...vkit, thumbnail_kit: nextTk } }, "Saved locked Thumbnail Style & Ways.");
                }}
                onNotice={onNotice}
              />
            );
          })()}

          {(brain.visual_kit_assets || []).length > 0 && (
            <div className="panel">
              <div className="panel-header">
                <h3>All Uploaded Visual Kit Images ({(brain.visual_kit_assets || []).length})</h3>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 }}>
                {(brain.visual_kit_assets || []).map((a: any) => (
                  <div key={a.id} className="session-card" style={{ gap: 6 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4 }}>
                      <strong style={{ fontSize: 12 }}>{a.name}</strong>
                      <StatusBadge status={a.approval_status === "APPROVED" ? "APPROVED" : "WAITING_FOR_APPROVAL"} label={a.approval_status} />
                    </div>
                    {a.url && (
                      <img src={visualAssetSrc(a)} alt={a.name} style={{ width: "100%", height: 96, objectFit: "contain", background: "#111214", borderRadius: 4, border: "1px solid var(--border)" }} />
                    )}
                    <div className="muted mono" style={{ fontSize: 10.5 }}>
                      {a.asset_type} {a.slot_key ? `• slot: ${a.slot_key}` : ""}
                    </div>
                    <div className="btn-row">
                      <label className="btn sm" style={{ cursor: "pointer" }}>
                        <Upload size={11} /> Replace
                        <input
                          type="file"
                          hidden
                          accept=".png,.jpg,.jpeg,.webp"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) void replaceVisualAssetFile(a.id, f);
                          }}
                        />
                      </label>
                      <button
                        className="btn danger sm"
                        disabled={busy !== null}
                        onClick={() => void deleteVisualAsset(a.id, a.name || `#${a.id}`)}
                      >
                        <Trash2 size={11} /> Delete Image
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="panel">
            <div className="panel-header"><h3>Camera Angle Matrix</h3></div>
            {Object.keys(cameraMatrix).length === 0 ? (
              <EmptyState message="No camera angle matrix entries yet for this channel." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Key</th><th>Framing</th><th>Use For</th></tr></thead>
                  <tbody>
                    {Object.entries(cameraMatrix).map(([k, v]) => (
                      <tr key={k}>
                        <td className="mono">{k}</td>
                        <td><strong>{v.label}</strong></td>
                        <td className="muted">{v.use_for}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 2B. CHANNEL-CONFIGURABLE EDITING & DYNAMIC AUDIO PROFILE */}
      {tab === "editing_audio" && (() => {
        const ep = brain.editing_profile_json || {};
        const ap = brain.audio_profile_json || {};
        const hudStyle = ep.hud_style || {};
        const assTheme = ep.caption_ass_theme || {};
        const pacingModes = ap.pacing_modes || {};
        const musicEnvs = ap.music_envelopes || {};
        const setEp = (patch: Record<string, any>) =>
          setBrain({ ...brain, editing_profile_json: { ...ep, ...patch } });
        const setAp = (patch: Record<string, any>) =>
          setBrain({ ...brain, audio_profile_json: { ...ap, ...patch } });

        return (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="panel">
              <div className="panel-header">
                <h3><Sliders size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />Per-Channel FFmpeg Editing Profile (Zero Hardcoded Rules)</h3>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={() =>
                    void saveBrainPatch(
                      { editing_profile_json: ep, audio_profile_json: ap },
                      `Saved Editing & Audio Profile for ${brain.channel_name}.`
                    )
                  }
                >
                  Save Editing &amp; Audio Profile
                </button>
              </div>
              <div className="muted" style={{ fontSize: 11.5, marginBottom: 10 }}>
                Auto-Assemble, FFmpeg filters, HUD overlay, and .ass captions read strictly from this active channel&apos;s stored profile.
              </div>
              <div className="form-grid">
                <div className="bible-field">
                  <label className="field-label">Aspect Ratio</label>
                  <select className="input" value={ep.aspect_ratio || "9:16"} onChange={(e) => setEp({ aspect_ratio: e.target.value })}>
                    <option value="9:16">9:16 (Shorts / Vertical)</option>
                    <option value="16:9">16:9 (Long / Cinematic)</option>
                  </select>
                </div>
                <div className="bible-field">
                  <label className="field-label">Canvas BG Hex or Image Path</label>
                  <input className="input mono" value={ep.canvas_bg_hex_or_image || "#F4F3EE"} onChange={(e) => setEp({ canvas_bg_hex_or_image: e.target.value })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">Default Clip Fit Mode</label>
                  <select className="input" value={ep.default_fit_mode || "crop_fill"} onChange={(e) => setEp({ default_fit_mode: e.target.value })}>
                    <option value="crop_fill">crop_fill</option>
                    <option value="brand_frame">brand_frame</option>
                    <option value="blur_bg">blur_bg</option>
                    <option value="split_stack">split_stack</option>
                  </select>
                </div>
                <div className="bible-field">
                  <label className="field-label">Insert (Meme/Stock) Fit Mode</label>
                  <select className="input" value={ep.insert_fit_mode || "brand_frame"} onChange={(e) => setEp({ insert_fit_mode: e.target.value })}>
                    <option value="brand_frame">brand_frame</option>
                    <option value="crop_fill">crop_fill</option>
                    <option value="blur_bg">blur_bg</option>
                  </select>
                </div>
                <div className="bible-field">
                  <label className="field-label">Color Grade Preset</label>
                  <select className="input" value={ep.color_grade_preset || "natural"} onChange={(e) => setEp({ color_grade_preset: e.target.value })}>
                    <option value="natural">natural</option>
                    <option value="editorial_monochrome">editorial_monochrome</option>
                    <option value="high_contrast_cinematic">high_contrast_cinematic</option>
                    <option value="warm_studio">warm_studio</option>
                  </select>
                </div>
                <div className="bible-field">
                  <label className="field-label">Cut Transition Style</label>
                  <select className="input" value={ep.cut_transition_style || "hard_cut"} onChange={(e) => setEp({ cut_transition_style: e.target.value })}>
                    <option value="hard_cut">hard_cut</option>
                    <option value="subtle_zoompan">subtle_zoompan</option>
                    <option value="crossfade">crossfade</option>
                  </select>
                </div>
              </div>
              <div className="btn-row" style={{ marginTop: 8, marginBottom: 8 }}>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                  <input type="checkbox" checked={Boolean(ep.desaturate_inserts)} onChange={(e) => setEp({ desaturate_inserts: e.target.checked })} />
                  Desaturate Meme/Stock Inserts (<code>hue=s=0</code>)
                </label>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                  <input type="checkbox" checked={Boolean(ep.hud_header_enabled)} onChange={(e) => setEp({ hud_header_enabled: e.target.checked })} />
                  Enable Top HUD Overlay Bar
                </label>
              </div>
              <div className="form-grid">
                <div className="bible-field">
                  <label className="field-label">Caption Primary Hex</label>
                  <input className="input mono" value={assTheme.primary_color || "#191B18"} onChange={(e) => setEp({ caption_ass_theme: { ...assTheme, primary_color: e.target.value } })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">Active-Word Pill BG</label>
                  <input className="input mono" value={assTheme.pill_bg_color || "#191B18"} onChange={(e) => setEp({ caption_ass_theme: { ...assTheme, pill_bg_color: e.target.value } })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">Active-Word Pill Text</label>
                  <input className="input mono" value={assTheme.pill_text_color || "#F4F3EE"} onChange={(e) => setEp({ caption_ass_theme: { ...assTheme, pill_text_color: e.target.value } })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">HUD Pill BG Hex</label>
                  <input className="input mono" value={hudStyle.pill_bg_hex || "#242623"} onChange={(e) => setEp({ hud_style: { ...hudStyle, pill_bg_hex: e.target.value } })} />
                </div>
              </div>
            </div>

            <div className="panel">
              <div className="panel-header"><h3>Dynamic Audio, Scene Pacing (ELEVATE / SLOW_TEACH) &amp; Music Envelopes</h3></div>
              <div className="form-grid">
                <div className="bible-field">
                  <label className="field-label">Base Kokoro Voice</label>
                  <select className="input" value={ap.voice_id || "am_onyx"} onChange={(e) => setAp({ voice_id: e.target.value })}>
                    {(brain.voice_catalog || []).map((v: any) => (
                      <option key={v.id} value={v.id}>{v.label}</option>
                    ))}
                  </select>
                </div>
                <div className="bible-field">
                  <label className="field-label">Base Speed</label>
                  <input className="input tabular" type="number" step="0.02" value={ap.base_speed ?? 0.98} onChange={(e) => setAp({ base_speed: Number(e.target.value) || 0.98 })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">Accent &amp; Cadence Note</label>
                  <input className="input" value={ap.accent_cadence_note || ""} onChange={(e) => setAp({ accent_cadence_note: e.target.value })} />
                </div>
                <div className="bible-field">
                  <label className="field-label">Music Fade In / Out (sec)</label>
                  <div style={{ display: "flex", gap: 6 }}>
                    <input className="input tabular" type="number" step="0.1" value={ap.fade_in_sec ?? 0.25} onChange={(e) => setAp({ fade_in_sec: Number(e.target.value) || 0 })} />
                    <input className="input tabular" type="number" step="0.1" value={ap.fade_out_sec ?? 1.5} onChange={(e) => setAp({ fade_out_sec: Number(e.target.value) || 1.5 })} />
                  </div>
                </div>
              </div>
              <div className="table-wrap" style={{ marginTop: 8 }}>
                <table>
                  <thead><tr><th>Pacing Mode</th><th>Speed</th><th>Cut Gap (ms)</th><th>Target WPS</th><th>Music Envelope</th><th>dB Level</th><th>Mute Drop (sec)</th></tr></thead>
                  <tbody>
                    {["ELEVATE", "NORMAL", "SLOW_TEACH"].map((pm, idx) => {
                      const envNames = ["SWELL", "REDUCE", "DROP_SILENT"];
                      const envName = envNames[idx];
                      const pRow = pacingModes[pm] || {};
                      const mRow = musicEnvs[envName] || {};
                      return (
                        <tr key={pm}>
                          <td className="mono"><strong>{pm}</strong></td>
                          <td><input className="input tabular" type="number" step="0.01" style={{ width: 72 }} value={pRow.speed ?? 0.98} onChange={(e) => setAp({ pacing_modes: { ...pacingModes, [pm]: { ...pRow, speed: Number(e.target.value) || 0.98 } } })} /></td>
                          <td><input className="input tabular" type="number" step="10" style={{ width: 78 }} value={pRow.gap_ms ?? 160} onChange={(e) => setAp({ pacing_modes: { ...pacingModes, [pm]: { ...pRow, gap_ms: Number(e.target.value) || 150 } } })} /></td>
                          <td><input className="input tabular" type="number" step="0.05" style={{ width: 72 }} value={pRow.wps ?? 2.4} onChange={(e) => setAp({ pacing_modes: { ...pacingModes, [pm]: { ...pRow, wps: Number(e.target.value) || 2.4 } } })} /></td>
                          <td className="mono"><strong>{envName}</strong></td>
                          <td><input className="input tabular" type="number" step="1" style={{ width: 72 }} value={mRow.db ?? -18} onChange={(e) => setAp({ music_envelopes: { ...musicEnvs, [envName]: { ...mRow, db: Number(e.target.value) } } })} /></td>
                          <td><input className="input tabular" type="number" step="0.1" style={{ width: 72 }} value={mRow.mute_drop_sec ?? (envName === "DROP_SILENT" ? 0.4 : 0)} onChange={(e) => setAp({ music_envelopes: { ...musicEnvs, [envName]: { ...mRow, mute_drop_sec: Number(e.target.value) || 0 } } })} /></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 2C. VIRAL BENCHMARK RESEARCH PIPELINE */}
      {tab === "viral_research" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <ResearchEngineSection
            channelId={channelId}
            onAfterPromote={async () => {
              await loadBrain();
              await onRefresh();
            }}
            onNotice={onNotice}
          />
          <details className="session-card" style={{ padding: "10px 14px" }}>
            <summary style={{ cursor: "pointer", fontSize: 12.5, fontWeight: 600, color: "var(--silver)" }}>
              Legacy / Manual Research Tools (Quick Runner &amp; Benchmark Teardown Forms)
            </summary>
            <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 12 }}>
          <ChannelResearchRunner
            channelId={channelId}
            onAfterSave={async () => {
              await loadBrain();
              await onRefresh();
            }}
            onNotice={onNotice}
          />
          <div className="panel">
            <div className="panel-header">
              <div>
                <h3><Search size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />YouTube Shorts Benchmark Search &amp; Competitor Teardown</h3>
                <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>
                  Default state: <strong>Saved as Reference Only (Not in Channel Brain)</strong> — research never auto-overwrites Brain rules.
                </div>
              </div>
              <div className="btn-row">
                <button
                  className={`btn sm ${researchMode === "topic_discovery" ? "primary" : "ghost"}`}
                  onClick={() => setResearchMode("topic_discovery")}
                >
                  Topic Discovery
                </button>
                <button
                  className={`btn sm ${researchMode === "competitor_teardown" ? "primary" : "ghost"}`}
                  onClick={() => setResearchMode("competitor_teardown")}
                >
                  Competitor Teardown
                </button>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("viral-search");
                    try {
                      const pillars = viralPillars.split(",").map((s) => s.trim()).filter(Boolean);
                      const res = await apiSend<any>(`/api/brain/channels/${channelId}/viral-research/search`, "POST", { pillars, max_per_pillar: 4 });
                      onNotice(res.status === "SUCCEEDED" ? "ok" : "warn", `${res.message} (Saved ${res.saved_count} reference teardown(s)).`);
                      await loadBrain();
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <Search size={12} /> {busy === "viral-search" ? "Searching YouTube..." : "Search YouTube Shorts"}
                </button>
              </div>
            </div>
            <div className="bible-field" style={{ marginBottom: 10 }}>
              <label className="field-label">Configurable Niche Pillars (comma-separated)</label>
              <input className="input" value={viralPillars} onChange={(e) => setViralPillars(e.target.value)} placeholder="no-equipment calisthenics, beginner home fitness, mobility drills, flexibility exercises" />
            </div>
            <div className="form-grid">
              <input className="input" placeholder="Short Title *" value={tdTitle} onChange={(e) => setTdTitle(e.target.value)} />
              <input className="input" placeholder="Pillar" value={tdPillar} onChange={(e) => setTdPillar(e.target.value)} />
              <input className="input" placeholder="YouTube Shorts URL" value={tdUrl} onChange={(e) => setTdUrl(e.target.value)} />
              <input className="input" placeholder="Channel Name" value={tdChannel} onChange={(e) => setTdChannel(e.target.value)} />
              <input className="input" placeholder="Observed Views (leave blank -> unverified)" value={tdViews} onChange={(e) => setTdViews(e.target.value)} />
              <input className="input" placeholder="Publish Window (leave blank -> unverified)" value={tdWindow} onChange={(e) => setTdWindow(e.target.value)} />
              {researchMode === "competitor_teardown" && (
                <>
                  <input className="input" placeholder="Account Style (AI / animated / faceless)" value={tdAccountStyle} onChange={(e) => setTdAccountStyle(e.target.value)} />
                  <input className="input" type="number" placeholder="Video Length (sec)" value={tdLengthSec} onChange={(e) => setTdLengthSec(e.target.value)} />
                  <input className="input" type="number" step="0.1" placeholder="Avg Cut (sec)" value={tdAvgCutSec} onChange={(e) => setTdAvgCutSec(e.target.value)} />
                  <input className="input" placeholder="Hook 0–2s Visual" value={tdHook} onChange={(e) => setTdHook(e.target.value)} />
                  <input className="input" placeholder="Hook 0–2s Spoken" value={tdHookSpoken} onChange={(e) => setTdHookSpoken(e.target.value)} />
                  <input className="input" placeholder="Coaching Cues Style" value={tdCuesStyle} onChange={(e) => setTdCuesStyle(e.target.value)} />
                  <input className="input" placeholder="Visual Overlays Used (arrows, split, pills)" value={tdOverlays} onChange={(e) => setTdOverlays(e.target.value)} />
                  <input className="input" placeholder="Audio / Music Arc" value={tdMusic} onChange={(e) => setTdMusic(e.target.value)} />
                </>
              )}
              {researchMode === "topic_discovery" && (
                <>
                  <input className="input" placeholder="Hook (First 2 sec)" value={tdHook} onChange={(e) => setTdHook(e.target.value)} />
                  <input className="input" placeholder="Cut Cadence & Editing Proficiency (e.g. 2.1s/cut, zoom punch)" value={tdCadence} onChange={(e) => setTdCadence(e.target.value)} />
                  <input className="input" placeholder="Video Style" value={tdStyle} onChange={(e) => setTdStyle(e.target.value)} />
                  <input className="input" placeholder="Music & Energy Pattern" value={tdMusic} onChange={(e) => setTdMusic(e.target.value)} />
                </>
              )}
            </div>
            <button
              className="btn sm"
              disabled={!tdTitle.trim() || busy !== null}
              onClick={async () => {
                await apiSend(`/api/brain/channels/${channelId}/viral-research/teardowns`, "POST", {
                  cards: [{
                    research_mode: researchMode,
                    title: tdTitle.trim(),
                    niche_pillar: tdPillar.trim(),
                    url: tdUrl.trim(),
                    channel_name: tdChannel.trim(),
                    views: tdViews.trim(),
                    publish_window: tdWindow.trim(),
                    account_style: tdAccountStyle.trim(),
                    video_length_sec: tdLengthSec ? Number(tdLengthSec) : null,
                    avg_cut_sec: tdAvgCutSec ? Number(tdAvgCutSec) : null,
                    hook_0_2s_visual: researchMode === "competitor_teardown" ? tdHook.trim() : "",
                    hook_0_2s_spoken: tdHookSpoken.trim(),
                    coaching_cues_style: tdCuesStyle.trim(),
                    visual_overlays_used: tdOverlays.trim(),
                    audio_music_arc: tdMusic.trim(),
                    hook_first_2_sec: tdHook.trim(),
                    cut_cadence_and_editing_proficiency: tdCadence.trim(),
                    video_style: tdStyle.trim() || tdAccountStyle.trim(),
                    music_energy_pattern: tdMusic.trim(),
                  }],
                });
                setTdTitle(""); setTdUrl(""); setTdHook(""); setTdHookSpoken(""); setTdCadence(""); setTdAccountStyle(""); setTdLengthSec(""); setTdAvgCutSec(""); setTdCuesStyle(""); setTdOverlays(""); setTdMusic("");
                onNotice("ok", "Saved teardown card as reference only (not pushed to Channel Brain).");
                await loadBrain();
              }}
            >
              <Plus size={12} /> Save Reference Teardown Card
            </button>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3>Saved Competitor Teardowns ({(viralData?.teardowns || []).length})</h3>
              <div className="btn-row">
                <select className="input" style={{ width: 110 }} value={viralService} onChange={(e) => setViralService(e.target.value as any)}>
                  <option value="gemini">Gemini</option>
                  <option value="claude">Claude</option>
                  <option value="chatgpt">ChatGPT</option>
                </select>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5 }}>
                  <input type="checkbox" checked={viralAttachRefs} onChange={(e) => setViralAttachRefs(e.target.checked)} />
                  Attach Approved Refs
                </label>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("viral-synth");
                    try {
                      const res = await apiSend<any>(`/api/brain/channels/${channelId}/viral-research/synthesize`, "POST", {
                        research_mode: researchMode,
                        service_key: viralService,
                        attach_approved_refs: viralAttachRefs,
                        raw_json_override: viralPasteJson.trim() || null,
                      });
                      if (res.status === "SUCCEEDED") {
                        setViralPasteJson("");
                        setSelectedTakeaways({});
                        setConfirmPushReportId(null);
                        onNotice("ok", "Saved as Reference Only (Not in Channel Brain). Check specific rules to adopt.");
                        await loadBrain();
                      } else {
                        if (res.prompt) setViralPrompt(res.prompt);
                        onNotice("warn", `${res.pause_reason}: ${res.message}`);
                      }
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <Sparkles size={12} /> {busy === "viral-synth" ? "Synthesizing..." : `AI Synthesize (${researchMode === "competitor_teardown" ? "Teardown" : "Discovery"})`}
                </button>
              </div>
            </div>

            {(viralPrompt || viralPasteJson !== "") && (
              <div className="session-card" style={{ marginBottom: 10, gap: 6 }}>
                {viralPrompt && <textarea className="input mono brain-textarea" rows={4} value={viralPrompt} onChange={(e) => setViralPrompt(e.target.value)} />}
                <textarea className="input mono brain-textarea" rows={4} placeholder="Or paste Synthesis / Competitor Teardown JSON manually..." value={viralPasteJson} onChange={(e) => setViralPasteJson(e.target.value)} />
              </div>
            )}

            {(viralData?.teardowns || []).length === 0 ? (
              <EmptyState message="No competitor teardowns saved yet — search YouTube Shorts or add one above." />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {(viralData?.teardowns || []).map((t: any) => (
                  <div key={t.id} className="session-card" style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 10 }}>
                    <div style={{ flex: 1 }}>
                      <div className="btn-row" style={{ flexWrap: "wrap" }}>
                        <strong>{t.title}</strong>
                        <span className="badge info">{t.research_mode === "competitor_teardown" ? "Teardown" : (t.niche_pillar || "discovery")}</span>
                        {t.account_style && <span className="badge">{t.account_style}</span>}
                        {t.video_length_sec != null && <span className="badge tabular">{t.video_length_sec}s</span>}
                        {t.avg_cut_sec != null && <span className="badge tabular">{t.avg_cut_sec}s/cut</span>}
                        <span className={`badge ${t.views === "unverified" ? "warn" : "ok"}`}>Views: {t.views}</span>
                        <span className={`badge ${t.publish_window === "unverified" ? "warn" : "info"}`}>Window: {t.publish_window}</span>
                      </div>
                      <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                        Channel: {t.channel_name} • {t.url ? <a href={t.url} target="_blank" rel="noreferrer">{t.url}</a> : "no url"}
                      </div>
                      {(t.hook_0_2s_visual || t.hook_0_2s_spoken || t.hook_first_2_sec || t.coaching_cues_style || t.visual_overlays_used || t.audio_music_arc || t.cut_cadence_and_editing_proficiency) && (
                        <div className="secondary" style={{ fontSize: 11.5, marginTop: 4, display: "flex", flexDirection: "column", gap: 2 }}>
                          {(t.hook_0_2s_visual || t.hook_first_2_sec) && <div><strong>0–2s Visual:</strong> {t.hook_0_2s_visual || t.hook_first_2_sec}</div>}
                          {t.hook_0_2s_spoken && <div><strong>0–2s Spoken:</strong> {t.hook_0_2s_spoken}</div>}
                          {t.coaching_cues_style && <div><strong>Coaching Cues:</strong> {t.coaching_cues_style}</div>}
                          {t.visual_overlays_used && <div><strong>Overlays:</strong> {t.visual_overlays_used}</div>}
                          {(t.audio_music_arc || t.music_energy_pattern) && <div><strong>Audio/Music Arc:</strong> {t.audio_music_arc || t.music_energy_pattern}</div>}
                        </div>
                      )}
                      {(t.adaptable_takeaways || []).length > 0 && (
                        <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 3 }}>
                          {(t.adaptable_takeaways || []).map((tk: any) => (
                            <div key={tk.id} className="btn-row" style={{ gap: 6 }}>
                              <span className={`badge ${tk.tag === "skip_for_brand" ? "warn" : "ok"}`}>{tk.tag}</span>
                              <span style={{ fontSize: 11.5 }}>{tk.text}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    <button className="btn danger sm" title="Delete teardown card" onClick={async () => { await apiSend(`/api/brain/viral-research/teardowns/${t.id}`, "DELETE"); await loadBrain(); }}>
                      <Trash2 size={11} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {(viralData?.reports || []).slice(0, 5).map((rep: any) => {
            const staged: any[] = rep.staged_takeaways || [];
            const seedOn = Boolean(reportSeedToggles[rep.id]);
            const selectedForRep = Object.entries(selectedTakeaways)
              .filter(([k]) => k.startsWith(`rep_${rep.id}_`))
              .map(([, v]) => v);
            const isConfirming = confirmPushReportId === rep.id && seedOn;
            const statusLabel =
              rep.push_status === "PUSHED"
                ? "PUSHED TO BRAIN"
                : rep.push_status === "PARTIALLY_PUSHED"
                  ? "PARTIALLY PUSHED"
                  : rep.push_status === "REFERENCE_ONLY"
                    ? "REFERENCE ONLY"
                    : "Saved as Reference Only (Not in Channel Brain)";
            const statusTone =
              rep.push_status === "PUSHED" ? "ok" : rep.push_status === "PARTIALLY_PUSHED" ? "info" : "warn";

            return (
              <div key={rep.id} className="panel" style={{ borderColor: "var(--ice-blue)" }}>
                <div className="panel-header" style={{ flexWrap: "wrap", gap: 8 }}>
                  <div>
                    <div className="btn-row" style={{ flexWrap: "wrap" }}>
                      <h3>Research Report #{rep.id} ({rep.research_mode === "competitor_teardown" ? "Competitor Teardown" : "Topic Discovery"} via {rep.service_used})</h3>
                      <span className={`badge ${statusTone}`}>{statusLabel}</span>
                    </div>
                  </div>
                  <div className="btn-row" style={{ flexWrap: "wrap" }}>
                    <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, cursor: "pointer", padding: "3px 8px", borderRadius: 6, border: "1px solid var(--border)", background: seedOn ? "rgba(130, 153, 181, 0.14)" : "transparent" }}>
                      <input
                        type="checkbox"
                        checked={seedOn}
                        onChange={(e) => {
                          const next = e.target.checked;
                          setReportSeedToggles((prev) => ({ ...prev, [rep.id]: next }));
                          if (!next) {
                            setConfirmPushReportId(null);
                            setSelectedTakeaways((prev) => {
                              const copy = { ...prev };
                              Object.keys(copy).forEach((k) => {
                                if (k.startsWith(`rep_${rep.id}_`)) delete copy[k];
                              });
                              return copy;
                            });
                          }
                        }}
                      />
                      <strong>Seed After Review: {seedOn ? "ON" : "OFF"}</strong>
                    </label>
                    <button
                      className="btn ghost sm"
                      disabled={busy !== null}
                      onClick={async () => {
                        setBusy(`ref-only-${rep.id}`);
                        try {
                          await apiSend(`/api/brain/channels/${channelId}/viral-research/keep-reference-only`, "POST", { report_id: rep.id });
                          setConfirmPushReportId(null);
                          setReportSeedToggles((prev) => ({ ...prev, [rep.id]: false }));
                          onNotice("info", `Report #${rep.id} kept as Reference Only (Channel Brain untouched).`);
                          await loadBrain();
                        } catch (err) {
                          onNotice("error", err instanceof Error ? err.message : String(err));
                        } finally {
                          setBusy(null);
                        }
                      }}
                    >
                      Keep as Reference Only
                    </button>
                    <button
                      className="btn primary sm"
                      disabled={busy !== null || !seedOn || selectedForRep.length === 0}
                      onClick={() => setConfirmPushReportId(rep.id)}
                    >
                      <Brain size={12} /> Push Selected Rules to Brain ({seedOn ? selectedForRep.length : 0})
                    </button>
                  </div>
                </div>

                {isConfirming && selectedForRep.length > 0 && (
                  <div className="banner info" style={{ marginBottom: 10, flexDirection: "column", alignItems: "stretch", gap: 6 }}>
                    <strong style={{ fontSize: 12 }}>
                      Confirm Push — Exactly {selectedForRep.length} rule(s) will be appended to Channel Brain (manual rules stay untouched):
                    </strong>
                    <ul style={{ margin: "2px 0 4px 18px", fontSize: 11.5 }}>
                      {selectedForRep.map((it, i) => (
                        <li key={i}>
                          <span className={`badge ${it.tag === "skip_for_brand" ? "warn" : "ok"}`} style={{ marginRight: 6 }}>{it.tag}</span>
                          {it.text}
                        </li>
                      ))}
                    </ul>
                    <div className="btn-row">
                      <button
                        className="btn primary sm"
                        disabled={busy !== null}
                        onClick={async () => {
                          setBusy(`rep-push-${rep.id}`);
                          try {
                            const r = await apiSend<any>(`/api/brain/channels/${channelId}/viral-research/save-to-brain`, "POST", {
                              report_id: rep.id,
                              selected_takeaways: selectedForRep,
                            });
                            setConfirmPushReportId(null);
                            setSelectedTakeaways((prev) => {
                              const next = { ...prev };
                              Object.keys(next).forEach((k) => {
                                if (k.startsWith(`rep_${rep.id}_`)) delete next[k];
                              });
                              return next;
                            });
                            onNotice("ok", `Pushed ${r.added_count} selected rule(s) to Channel Brain!`);
                            await loadBrain();
                          } catch (err) {
                            onNotice("error", err instanceof Error ? err.message : String(err));
                          } finally {
                            setBusy(null);
                          }
                        }}
                      >
                        <Check size={12} /> Confirm Push ({selectedForRep.length})
                      </button>
                      <button className="btn ghost sm" onClick={() => setConfirmPushReportId(null)}>Cancel</button>
                    </div>
                  </div>
                )}

                {staged.length > 0 && (
                  <div style={{ marginBottom: 10 }}>
                    <strong style={{ fontSize: 12 }}>Extracted Takeaways — Select to Adopt (all unchecked by default)</strong>
                    <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
                      {staged.map((tk: any) => {
                        const selKey = `rep_${rep.id}_${tk.id}`;
                        const checked = Boolean(selectedTakeaways[selKey]);
                        return (
                          <label key={selKey} className="session-card" style={{ flexDirection: "row", alignItems: "flex-start", gap: 8, cursor: seedOn ? "pointer" : "not-allowed", opacity: seedOn ? 1 : 0.72 }}>
                            <input
                              type="checkbox"
                              disabled={!seedOn}
                              checked={seedOn && checked}
                              onChange={(e) => {
                                setConfirmPushReportId(null);
                                setSelectedTakeaways((prev) => {
                                  const next = { ...prev };
                                  if (e.target.checked) {
                                    next[selKey] = {
                                      text: tk.text,
                                      tag: tk.tag || "adapt_recommended",
                                      source_report_id: rep.id,
                                      source_teardown_id: tk.source_teardown_id,
                                    };
                                  } else {
                                    delete next[selKey];
                                  }
                                  return next;
                                });
                              }}
                            />
                            <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                              <div className="btn-row">
                                <span className={`badge ${tk.tag === "skip_for_brand" ? "warn" : "ok"}`}>{tk.tag || "adapt_recommended"}</span>
                                <span className="muted" style={{ fontSize: 10.5 }}>Select to Adopt</span>
                              </div>
                              <span style={{ fontSize: 12 }}>{tk.text}</span>
                              {tk.rationale && <span className="muted" style={{ fontSize: 11 }}>{tk.rationale}</span>}
                            </div>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}

                {(rep.shortlisted_topics || []).length > 0 && (
                  <>
                    <strong style={{ fontSize: 12 }}>Shortlisted Original Topics (1-Click Promote to Gate 1)</strong>
                    <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
                      {(rep.shortlisted_topics || []).map((tp: any, idx: number) => (
                        <div key={idx} className="session-card" style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                          <div>
                            <strong>{tp.title}</strong>
                            <div className="secondary" style={{ fontSize: 11.5 }}>Hook: {tp.hook} • Cue: {tp.teaching_point}</div>
                          </div>
                          <button
                            className="btn primary sm"
                            disabled={busy !== null}
                            onClick={async () => {
                              setBusy(`promo-${rep.id}-${idx}`);
                              try {
                                const res = await apiSend<any>(`/api/brain/channels/${channelId}/viral-research/promote-to-gate1`, "POST", {
                                  title: tp.title,
                                  hook: tp.hook || "",
                                  teaching_point: tp.teaching_point || "",
                                  report_id: rep.id,
                                  topic_index: idx,
                                });
                                onNotice("ok", `Promoted to Project #${res.project_id} (${res.project_title}) -> Gate 1!`);
                                await onRefresh();
                              } catch (err) {
                                onNotice("error", err instanceof Error ? err.message : String(err));
                              } finally {
                                setBusy(null);
                              }
                            }}
                          >
                            Promote to Gate 1
                          </button>
                        </div>
                      ))}
                    </div>
                  </>
                )}
              </div>
            );
          })}
            </div>
          </details>
        </div>
      )}

      {/* 3. DOMAIN LIBRARY (NICHE-AGNOSTIC) */}
      {tab === "domain" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header"><h3>Add Domain Library Entry ({brain.channel_name})</h3></div>
            <div className="form-grid">
              <input className="input" placeholder="Topic / Movement name" value={domName} onChange={(e) => setDomName(e.target.value)} />
              <input className="input" placeholder="Category (e.g. Push, Pull, Finance)" value={domCategory} onChange={(e) => setDomCategory(e.target.value)} />
              <input className="input" placeholder="Best Angle / Layout" value={domAngle} onChange={(e) => setDomAngle(e.target.value)} />
              <input className="input" placeholder="Easier version (optional)" value={domEasier} onChange={(e) => setDomEasier(e.target.value)} />
            </div>
            <div className="form-grid">
              <input className="input" placeholder="Key cues (comma-separated)" value={domCues} onChange={(e) => setDomCues(e.target.value)} />
              <input className="input" placeholder="Common mistakes (comma-separated)" value={domMistakes} onChange={(e) => setDomMistakes(e.target.value)} />
            </div>
            <input className="input" placeholder="Safety / accuracy note" value={domSafety} onChange={(e) => setDomSafety(e.target.value)} style={{ marginBottom: 8 }} />
            <button
              className="btn primary sm"
              disabled={busy !== null || !domName.trim()}
              onClick={async () => {
                await apiSend(`/api/brain/channels/${channelId}/domain-entries`, "POST", {
                  name: domName.trim(),
                  category: domCategory.trim() || "general",
                  best_angle: domAngle.trim() || "strict_side_profile",
                  cues: domCues.split(",").map((s) => s.trim()).filter(Boolean),
                  common_mistakes: domMistakes.split(",").map((s) => s.trim()).filter(Boolean),
                  easier_version: domEasier.trim(),
                  safety_notes: domSafety.trim(),
                });
                setDomName(""); setDomCues(""); setDomMistakes(""); setDomEasier(""); setDomSafety("");
                onNotice("ok", "Added Domain Library entry.");
                await loadBrain();
              }}
            >
              <Plus size={12} /> Add Domain Entry
            </button>
          </div>

          <div className="panel">
            <div className="panel-header"><h3>Domain Library ({(brain.domain_library || []).length})</h3></div>
            {(brain.domain_library || []).length === 0 ? (
              <EmptyState message="No Domain Library entries yet for this channel." />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {(brain.domain_library || []).map((e: any) => (
                  <div key={e.id} className="session-card">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <div className="btn-row">
                        <strong style={{ color: "var(--ivory)" }}>{e.name}</strong>
                        <span className="badge info">{e.category}</span>
                        <span className="badge mono">{e.best_angle}</span>
                        <StatusBadge status={e.verified ? "APPROVED" : "PENDING"} label={e.verified ? "Verified" : "Verify Once"} />
                      </div>
                      <div className="btn-row">
                        <button
                          className="btn sm"
                          onClick={async () => {
                            await apiSend(`/api/brain/domain-entries/${e.id}/verify?verified=${!e.verified}`, "PUT");
                            await loadBrain();
                          }}
                        >
                          <Check size={11} /> {e.verified ? "Unverify" : "Verify Entry"}
                        </button>
                        <button
                          className="btn danger sm"
                          onClick={async () => {
                            await apiSend(`/api/brain/domain-entries/${e.id}`, "DELETE");
                            await loadBrain();
                          }}
                        >
                          <Trash2 size={11} />
                        </button>
                      </div>
                    </div>
                    <div className="secondary" style={{ fontSize: 12 }}><strong>Cues:</strong> {(e.cues || []).join(" • ")}</div>
                    <div className="muted" style={{ fontSize: 11.5 }}><strong>Pitfalls:</strong> {(e.common_mistakes || []).join(" • ")}</div>
                    {e.safety_notes && <div className="muted" style={{ fontSize: 11.5 }}><strong>Safety:</strong> {e.safety_notes}</div>}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 4. VOICE KIT (STRONG MALE + AUDITION) & MUSIC LIBRARY + COOLDOWN */}
      {tab === "voice_music" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header">
              <h3>Voice Kit (Kokoro Local Offline)</h3>
              <div className="btn-row">
                <button
                  className="btn sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy("audition");
                    try {
                      const res = await apiSend<any>(`/api/brain/channels/${channelId}/voice-audition`, "POST", {
                        voice: voiceKit.voice_id || "am_onyx",
                        speed: Number(voiceKit.speed || 0.98),
                      });
                      setAuditionUrl(`/api/brain/audition-file?path=${encodeURIComponent(res.audio_path)}`);
                      onNotice("ok", `Generated local audition (${res.voice}, ${res.duration_sec}s).`);
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <Volume2 size={12} /> {busy === "audition" ? "Synthesizing..." : "Audition Voice"}
                </button>
                <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveBrainPatch({ voice_kit: voiceKit }, "Saved Voice Kit.")}>
                  Save Voice Kit
                </button>
              </div>
            </div>
            <div className="form-grid">
              <select
                className="input"
                value={voiceKit.voice_id || "am_onyx"}
                onChange={(e) => setBrain({ ...brain, voice_kit: { ...voiceKit, voice_id: e.target.value } })}
              >
                {(brain.voice_catalog || []).map((v: any) => (
                  <option key={v.id} value={v.id}>{v.label}</option>
                ))}
              </select>
              <input
                className="input"
                type="number"
                step="0.02"
                min="0.75"
                max="1.25"
                value={voiceKit.speed ?? 0.98}
                onChange={(e) => setBrain({ ...brain, voice_kit: { ...voiceKit, speed: Number(e.target.value) || 0.98 } })}
                placeholder="Speed (0.98)"
              />
              <input
                className="input"
                value={JSON.stringify(voiceKit.pronunciations || {})}
                onChange={(e) => {
                  try {
                    const parsed = JSON.parse(e.target.value);
                    setBrain({ ...brain, voice_kit: { ...voiceKit, pronunciations: parsed } });
                  } catch { /* wait until valid JSON */ }
                }}
                placeholder='Pronunciations JSON e.g. {"Calkith":"Cal-kith"}'
              />
            </div>
            <div className="muted" style={{ fontSize: 11.5 }}>
              Target rate: {voiceKit.target_wps_min ?? 2.3}–{voiceKit.target_wps_max ?? 2.5} words/sec • Style: {voiceKit.sentence_style}
            </div>
            {auditionUrl && (
              <audio controls src={auditionUrl} style={{ marginTop: 8, width: "100%", height: 34 }} />
            )}
          </div>

          <div className="panel">
            <div className="panel-header"><h3><Music size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />Music Library (Reusable Channel Tracks &amp; Flow Music Presets)</h3></div>
            {(brain.music_presets || []).length > 0 && (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 8, marginBottom: 12 }}>
                {(brain.music_presets as any[]).map((pr) => (
                  <div key={pr.preset_key} className="session-card" style={{ gap: 6 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      <strong style={{ fontSize: 12 }}>{pr.title}</strong>
                      <span className={`badge ${pr.track_role === "elevation_stinger" ? "info" : "ok"}`}>{pr.track_role}</span>
                    </div>
                    <div className="muted mono" style={{ fontSize: 10.5 }}>{pr.preset_key} • ~{pr.duration_sec}s • {pr.bpm} BPM</div>
                    <div className="secondary" style={{ fontSize: 11 }}>{pr.prompt}</div>
                    <div className="btn-row" style={{ flexWrap: "wrap" }}>
                      <button
                        className="btn primary sm"
                        disabled={busy !== null}
                        onClick={async () => {
                          setBusy(`mgen-${pr.preset_key}`);
                          try {
                            const res = await apiSend<any>(`/api/brain/channels/${channelId}/music-presets/generate`, "POST", {
                              prompt_text: pr.json_prompt || pr.prompt,
                              title: pr.title,
                              mood: pr.mood,
                              bpm: pr.bpm,
                              track_role: pr.track_role,
                            });
                            onNotice("ok", res.message);
                          } catch (err) {
                            onNotice("error", err instanceof Error ? err.message : String(err));
                          } finally {
                            setBusy(null);
                          }
                        }}
                      >
                        <Play size={11} /> {busy === `mgen-${pr.preset_key}` ? "Opening…" : "Generate in Flow Music"}
                      </button>
                      <label className="btn sm" style={{ cursor: "pointer" }}>
                        <Upload size={11} /> {busy === `mup-${pr.preset_key}` ? "Saving…" : "Upload Audio"}
                        <input
                          type="file"
                          hidden
                          accept=".wav,.mp3,.m4a,.ogg,.flac,.aac"
                          onChange={async (e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (!f) return;
                            setBusy(`mup-${pr.preset_key}`);
                            try {
                              const fd = new FormData();
                              fd.append("file", f);
                              fd.append("title", pr.title);
                              fd.append("mood", pr.mood || "");
                              fd.append("bpm", String(pr.bpm || ""));
                              fd.append("track_role", pr.track_role || "primary_bed");
                              fd.append("prompt", pr.prompt || "");
                              const res = await fetch(`/api/brain/channels/${channelId}/music-tracks/upload`, {
                                method: "POST",
                                body: fd,
                              });
                              if (!res.ok) throw new Error(await res.text());
                              const data = await res.json();
                              onNotice("ok", `Saved '${data.title}' (${data.duration_sec}s) inside Music Library!`);
                              await loadBrain();
                            } catch (err) {
                              onNotice("error", err instanceof Error ? err.message : String(err));
                            } finally {
                              setBusy(null);
                            }
                          }}
                        />
                      </label>
                      <button
                        className="btn ghost sm"
                        onClick={async () => {
                          try {
                            await navigator.clipboard.writeText(pr.json_prompt || pr.prompt);
                            onNotice("ok", `Copied '${pr.preset_key}' 7-key JSON prompt.`);
                          } catch { /* ignore */ }
                        }}
                      >
                        <Copy size={11} /> Copy JSON
                      </button>
                      <button
                        className="btn ghost sm"
                        onClick={() => {
                          setMusTitle(pr.title);
                          setMusMood(pr.mood);
                          setMusBpm(String(pr.bpm));
                          setMusRole(pr.track_role === "elevation_stinger" ? "elevation_stinger" : "primary_bed");
                          setMusPrompt(pr.prompt);
                          onNotice("info", `Loaded '${pr.preset_key}' into form below.`);
                        }}
                      >
                        Form
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div className="form-grid">
              <input className="input" placeholder="Track title" value={musTitle} onChange={(e) => setMusTitle(e.target.value)} />
              <input className="input" placeholder="Mood (e.g. calm minimalist pulse)" value={musMood} onChange={(e) => setMusMood(e.target.value)} />
              <input className="input" type="number" placeholder="BPM (e.g. 90)" value={musBpm} onChange={(e) => setMusBpm(e.target.value)} />
              <select className="input" value={musRole} onChange={(e) => setMusRole(e.target.value as any)}>
                <option value="primary_bed">Role: primary_bed</option>
                <option value="elevation_stinger">Role: elevation_stinger</option>
              </select>
              <input className="input" placeholder="Plan note (commercial use check)" value={musPlanNote} onChange={(e) => setMusPlanNote(e.target.value)} />
            </div>
            <div className="bible-field" style={{ marginBottom: 10 }}>
              <label className="field-label">Google Flow Music Prompt</label>
              <textarea
                className="input brain-textarea"
                rows={2}
                placeholder="Prompt used in Google Flow Music (e.g. calm minimalist lo-fi pulse, no vocals)..."
                value={musPrompt}
                onChange={(e) => setMusPrompt(e.target.value)}
              />
            </div>
            <button
              className="btn primary sm"
              disabled={!musTitle.trim()}
              onClick={async () => {
                await apiSend(`/api/brain/channels/${channelId}/music-tracks`, "POST", {
                  title: musTitle.trim(),
                  mood: musMood.trim(),
                  bpm: musBpm ? Number(musBpm) : null,
                  track_role: musRole,
                  prompt: musPrompt.trim(),
                  plan_note: musPlanNote.trim(),
                });
                setMusTitle(""); setMusPrompt("");
                await loadBrain();
              }}
            >
              <Plus size={12} /> Add Music Entry
            </button>
            {(brain.music_library || []).length > 0 && (
              <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
                {(brain.music_library || []).map((t: any) => (
                  <div key={t.id} className="session-card" style={{ gap: 6 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                      <div>
                        <strong>{t.title}</strong>{" "}
                        <span className={`badge ${t.track_role === "elevation_stinger" ? "info" : "ok"}`}>{t.track_role || "primary_bed"}</span>{" "}
                        <span className="badge info">{t.mood}</span>{" "}
                        {t.bpm && <span className="badge tabular">{t.bpm} BPM</span>}{" "}
                        {t.duration_sec > 0 && <span className="badge tabular">{t.duration_sec}s</span>}
                        <div className="muted" style={{ fontSize: 11 }}>{t.plan_note}</div>
                      </div>
                      <button className="btn danger sm" onClick={async () => { await apiSend(`/api/brain/music-tracks/${t.id}`, "DELETE"); await loadBrain(); }}>
                        <Trash2 size={11} />
                      </button>
                    </div>
                    {t.file_path && (
                      <audio controls src={`/api/brain/music-tracks/${t.id}/file`} style={{ width: "100%", height: 32 }} />
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {(brain.cooldown?.warnings || []).length > 0 && (
            <div className="banner warn">
              <AlertTriangle size={14} />
              <span>
                Meme / Stock Cooldown active (last {brain.cooldown.cooldown_window_videos} videos):{" "}
                {(brain.cooldown.warnings || []).map((w: any) => w.name).join(", ")}
              </span>
            </div>
          )}
        </div>
      )}

      {/* 5. MEMORY, PROPOSED RULES & SCOPED PROMPT ASSEMBLER */}
      {tab === "memory" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header">
              <h3>Scoped Prompt Assembler (Deterministic Single Source)</h3>
              <div className="btn-row">
                <select className="input" style={{ width: 150 }} value={promptStage} onChange={(e) => setPromptStage(e.target.value)}>
                  {["research", "creative", "script", "visual", "flow", "thumbnail", "music", "seo"].map((s) => (
                    <option key={s} value={s}>{s}</option>
                  ))}
                </select>
                <button
                  className="btn primary sm"
                  onClick={async () => {
                    const res = await apiSend<any>(`/api/brain/channels/${channelId}/assemble-prompt`, "POST", {
                      stage: promptStage,
                      topic: promptTopic,
                      use_kokoro_narration: true,
                    });
                    setAssembledOut(res);
                  }}
                >
                  <Sparkles size={12} /> Assemble Stage Prompt
                </button>
              </div>
            </div>
            <input className="input" placeholder="Optional topic or movement hint..." value={promptTopic} onChange={(e) => setPromptTopic(e.target.value)} style={{ marginBottom: 8 }} />
            {assembledOut && (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div className="btn-row">
                  <span className="badge info">Route: {assembledOut.target_service}</span>
                  {assembledOut.repetition_warning && (
                    <span className="badge warn">Repetition Warning ({assembledOut.repetition_warning.matches.length})</span>
                  )}
                  <button
                    className="btn sm"
                    onClick={async () => {
                      await navigator.clipboard.writeText(assembledOut.prompt || "");
                      onNotice("ok", "Copied scoped stage prompt.");
                    }}
                  >
                    <Copy size={11} /> Copy Prompt
                  </button>
                </div>
                <pre className="mono">{assembledOut.prompt}</pre>
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-header"><h3>Channel Memory &amp; Proposed Rules ({(brain.memory || []).length})</h3></div>
            {(brain.memory || []).map((ev: any) => (
              <div key={ev.id} className="session-card" style={{ marginBottom: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <div className="btn-row">
                    <span className="badge info">{ev.event_type}</span>
                    <StatusBadge status={ev.status === "ACCEPTED" || ev.status === "RECORDED" ? "APPROVED" : ev.status === "DISCARDED" ? "FAILED" : "WAITING_FOR_APPROVAL"} label={ev.status} />
                    <strong>{ev.title}</strong>
                  </div>
                  {ev.status === "PENDING_APPROVAL" && (
                    <div className="btn-row">
                      <button
                        className="btn primary sm"
                        onClick={async () => {
                          await apiSend(`/api/brain/memory/${ev.id}/decide`, "POST", { accept: true });
                          onNotice("ok", "Rule accepted and saved to Channel Brain.");
                          await loadBrain();
                        }}
                      >
                        <Check size={11} /> Accept Rule
                      </button>
                      <button
                        className="btn danger sm"
                        onClick={async () => {
                          await apiSend(`/api/brain/memory/${ev.id}/decide`, "POST", { accept: false });
                          await loadBrain();
                        }}
                      >
                        <X size={11} /> Discard
                      </button>
                    </div>
                  )}
                </div>
                {ev.reason && <div className="muted" style={{ fontSize: 11.5 }}><strong>Reason:</strong> {ev.reason}</div>}
                {ev.proposed_rule && <div className="secondary" style={{ fontSize: 12 }}>{ev.proposed_rule}</div>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 6. BRING YOUR OWN RESEARCH IMPORTER */}
      {tab === "import" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="panel">
            <div className="panel-header">
              <h3>Bring Your Own Research (.md, .txt, .pdf, .docx, Text or URL)</h3>
              <span className="badge ok">User Research Wins Priority Over AI</span>
            </div>
            <div className="form-grid">
              <input className="input" placeholder="Source label (e.g. My Notes / Competitor Audit)" value={impSource} onChange={(e) => setImpSource(e.target.value)} />
              <select className="input" value={impPriority} onChange={(e) => setImpPriority(e.target.value as "user" | "ai")}>
                <option value="user">Source Priority: User (Wins Conflicts)</option>
                <option value="ai">Source Priority: AI Suggestion</option>
              </select>
              <input className="input" placeholder="Optional public https:// URL to fetch..." value={impUrl} onChange={(e) => setImpUrl(e.target.value)} />
              <label className="btn sm" style={{ cursor: "pointer", justifyContent: "center" }}>
                <FileUp size={12} /> Upload .md / .txt / .pdf / .docx
                <input
                  type="file"
                  hidden
                  accept=".md,.txt,.pdf,.docx"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    setBusy("imp-up");
                    try {
                      const fd = new FormData();
                      fd.append("file", f);
                      fd.append("source_label", impSource || f.name);
                      fd.append("priority", impPriority);
                      const res = await fetch(`/api/brain/channels/${channelId}/research-import/upload`, { method: "POST", body: fd });
                      if (!res.ok) throw new Error(await res.text());
                      const batch = await res.json();
                      setPreviewBatch(batch);
                      const sel: Record<string, boolean> = {};
                      (batch.parsed_items || []).forEach((it: any) => { sel[it.item_id] = true; });
                      setSelectedIds(sel);
                      onNotice("ok", `Parsed ${batch.parsed_items.length} items & ${batch.conflicts.length} conflict(s). Review before applying.`);
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                />
              </label>
            </div>
            <div className="bible-field" style={{ marginBottom: 10 }}>
              <div className="field-label-row">
                <label className="field-label">Paste Research Text or Competitor Notes</label>
                <span className="field-hint">Auto-sorted into 7 Channel Brain categories with conflict check</span>
              </div>
              <textarea
                className="input brain-textarea lg"
                rows={7}
                placeholder="Paste competitor notes, hooks, audience struggles, form rules, SEO keywords, or visual style notes..."
                value={impText}
                onChange={(e) => setImpText(e.target.value)}
              />
            </div>
            <button
              className="btn primary sm"
              disabled={busy !== null || (!impText.trim() && !impUrl.trim())}
              onClick={async () => {
                setBusy("imp-prev");
                try {
                  const batch = await apiSend<any>(`/api/brain/channels/${channelId}/research-import/preview`, "POST", {
                    raw_text: impText,
                    url: impUrl,
                    source_label: impSource,
                    priority: impPriority,
                  });
                  setPreviewBatch(batch);
                  const sel: Record<string, boolean> = {};
                  (batch.parsed_items || []).forEach((it: any) => { sel[it.item_id] = true; });
                  setSelectedIds(sel);
                  onNotice("ok", `Classified ${batch.parsed_items.length} item(s). Nothing saved until you accept below.`);
                } catch (err) {
                  onNotice("error", err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(null);
                }
              }}
            >
              Preview Additions &amp; Conflicts
            </button>
          </div>

          {previewBatch && (
            <div className="panel" style={{ borderColor: "var(--ice-blue)" }}>
              <div className="panel-header">
                <h3>Import Preview ({previewBatch.parsed_items?.length || 0} items • {previewBatch.conflicts?.length || 0} conflicts)</h3>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    const chosen = Object.entries(selectedIds).filter(([, v]) => v).map(([k]) => k);
                    const res = await apiSend<any>(`/api/brain/channels/${channelId}/research-import/${previewBatch.batch_id}/apply`, "POST", {
                      accepted_item_ids: chosen,
                    });
                    setPreviewBatch(null);
                    setImpText("");
                    onNotice("ok", `Saved ${res.applied_count} accepted item(s) to Channel Brain.`);
                    await loadBrain();
                    await onRefresh();
                  }}
                >
                  <ShieldCheck size={12} /> Apply Accepted Items Only
                </button>
              </div>

              {(previewBatch.conflicts || []).map((c: any) => (
                <div key={c.item_id} className="banner warn" style={{ marginBottom: 8 }}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                    <strong>Conflict in <code>{c.category}</code> ({c.recommended_winner === "incoming" ? "Your research wins priority" : "Review both sides"}):</strong>
                    <div style={{ fontSize: 11.5 }}><strong>Current ({c.existing_source}):</strong> {c.existing_value}</div>
                    <div style={{ fontSize: 11.5 }}><strong>Incoming ({c.incoming_source}, {c.incoming_date}):</strong> {c.incoming_value}</div>
                  </div>
                </div>
              ))}

              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {(previewBatch.parsed_items || []).map((it: any) => (
                  <label key={it.item_id} className="session-card" style={{ flexDirection: "row", alignItems: "flex-start", gap: 10, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={Boolean(selectedIds[it.item_id])}
                      onChange={(e) => setSelectedIds({ ...selectedIds, [it.item_id]: e.target.checked })}
                    />
                    <div>
                      <div className="btn-row">
                        <span className="badge info">{it.category}</span>
                        <span className="badge">{it.priority.toUpperCase()}</span>
                        <span className="muted" style={{ fontSize: 11 }}>{it.source} • {it.source_date}</span>
                      </div>
                      <div className="secondary" style={{ fontSize: 12, marginTop: 3 }}>{it.text}</div>
                    </div>
                  </label>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
