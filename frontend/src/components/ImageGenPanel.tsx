import { useCallback, useEffect, useState } from "react";
import { Copy, ExternalLink, Image as ImageIcon, Sparkles, Upload } from "lucide-react";
import { apiGet, apiSend, ProjectItem } from "../api";
import { StatusBadge } from "./ui/StatusBadge";

type NotifyFn = (kind: "ok" | "warn" | "error" | "info", msg: string) => void;

interface EngineItem {
  engine_key: string;
  display_name: string;
  service_key: string;
  url: string;
  adapter_name: string;
  notes: string;
  routed_account_key: string | null;
  routed_account_name: string | null;
  status: string;
}

export function ImageGenBrowserCard({
  onRefresh,
  onNotice,
}: {
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [engines, setEngines] = useState<EngineItem[]>([]);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setEngines(await apiGet<EngineItem[]>("/api/image-gen/engines"));
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (engines.length === 0) return null;

  return (
    <div className="panel" style={{ marginTop: 12 }}>
      <div className="panel-header">
        <div>
          <h3>Image Generation Engines (Browser-First • Zero API Keys)</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Reuses your authenticated Nano Banana (Gemini), Google Flow, and ChatGPT sessions. Pauses before spending credits.
          </div>
        </div>
        <span className="badge info">{engines.length} Engines</span>
      </div>
      <div className="session-grid">
        {engines.map((eng) => (
          <div key={eng.engine_key} className="session-card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <strong style={{ fontSize: 13, color: "var(--ivory)" }}>{eng.display_name}</strong>
              <StatusBadge status={eng.status} />
            </div>
            <div className="muted mono" style={{ fontSize: 11 }}>{eng.adapter_name}</div>
            {eng.routed_account_name && (
              <div style={{ fontSize: 11.5, color: "var(--ice-blue)" }}>
                Routed: <strong>{eng.routed_account_name}</strong> ({eng.routed_account_key})
              </div>
            )}
            <div className="secondary" style={{ fontSize: 12 }}>{eng.notes}</div>
            <div className="btn-row" style={{ marginTop: "auto", paddingTop: 4 }}>
              <button
                className="btn primary sm"
                disabled={busyKey !== null}
                onClick={async () => {
                  setBusyKey(eng.engine_key);
                  try {
                    const res = await apiSend<any>("/api/image-gen/prepare", "POST", {
                      engine_key: eng.engine_key,
                      prompt_text: "",
                    });
                    onNotice(res.pause_reason === "READY_TO_GENERATE" ? "ok" : "warn", res.message);
                    await onRefresh();
                    await load();
                  } catch (err) {
                    onNotice("error", err instanceof Error ? err.message : String(err));
                  } finally {
                    setBusyKey(null);
                  }
                }}
              >
                <ExternalLink size={12} /> {busyKey === eng.engine_key ? "Opening..." : "Open Engine"}
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ImageGenWorkbench({
  project,
  onRefresh,
  onNotice,
}: {
  project: ProjectItem;
  onRefresh: () => Promise<void>;
  onNotice: NotifyFn;
}) {
  const [engines, setEngines] = useState<EngineItem[]>([]);
  const [engineKey, setEngineKey] = useState("nano_banana_gemini");
  const [kind, setKind] = useState<"character_reference" | "scene_frame" | "thumbnail">("character_reference");
  const [sceneHint, setSceneHint] = useState("");
  const [prompt, setPrompt] = useState("");
  const [imgName, setImgName] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void apiGet<EngineItem[]>("/api/image-gen/engines").then(setEngines).catch(() => {});
  }, []);

  const buildPrompt = async () => {
    setBusy(true);
    try {
      const res = await apiSend<{ prompt: string }>(
        `/api/image-gen/projects/${project.id}/reference-prompt`,
        "POST",
        { kind, scene_hint: sceneHint }
      );
      setPrompt(res.prompt);
      onNotice("ok", `Built ${project.format === "long" ? "16:9" : "9:16"} reference image prompt.`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const openEngine = async () => {
    setBusy(true);
    try {
      if (prompt) {
        try { await navigator.clipboard.writeText(prompt); } catch { /* ignore */ }
      }
      const res = await apiSend<any>("/api/image-gen/prepare", "POST", {
        engine_key: engineKey,
        prompt_text: prompt,
        project_id: project.id,
      });
      onNotice(res.pause_reason === "READY_TO_GENERATE" ? "ok" : "warn", `${prompt ? "Prompt copied. " : ""}${res.message}`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const importImage = async (file: File) => {
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("name", imgName.trim() || `${project.title.slice(0, 36)} — ${kind}`);
      fd.append("asset_type", kind === "character_reference" ? "character_profile" : "reference_image");
      fd.append("engine_key", engineKey);
      fd.append("reusable", "true");
      const res = await fetch(`/api/image-gen/projects/${project.id}/import-image`, { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      setImgName("");
      onNotice("ok", `Imported ${data.asset_uid} into Asset Library (PENDING review). Approve it before Flow generation.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h3><ImageIcon size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />Image Generation Engine (Reference Frames &amp; Thumbnails)</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Generate consistent {project.format === "long" ? "16:9" : "9:16"} reference images before scene-by-scene Google Flow video generation.
          </div>
        </div>
        <span className="badge info">Nano Banana • Flow • ChatGPT</span>
      </div>

      <div className="form-grid">
        <select className="input" value={engineKey} onChange={(e) => setEngineKey(e.target.value)}>
          {(engines.length > 0 ? engines : [
            { engine_key: "nano_banana_gemini", display_name: "Nano Banana / Gemini Images" },
            { engine_key: "google_flow_image", display_name: "Google Flow Images" },
            { engine_key: "chatgpt_image", display_name: "ChatGPT Images" },
          ]).map((eng: any) => (
            <option key={eng.engine_key} value={eng.engine_key}>{eng.display_name}</option>
          ))}
        </select>
        <select className="input" value={kind} onChange={(e) => setKind(e.target.value as any)}>
          <option value="character_reference">Character &amp; Studio Reference</option>
          <option value="scene_frame">Scene Keyframe</option>
          <option value="thumbnail">Thumbnail Background</option>
        </select>
        {kind === "scene_frame" && (
          <input className="input" placeholder="Short scene description..." value={sceneHint} onChange={(e) => setSceneHint(e.target.value)} />
        )}
        <input className="input" placeholder="Asset name when importing (optional)" value={imgName} onChange={(e) => setImgName(e.target.value)} />
      </div>

      <div className="btn-row" style={{ marginBottom: 8 }}>
        <button className="btn primary sm" disabled={busy} onClick={() => void buildPrompt()}>
          <Sparkles size={12} /> Build Reference Prompt
        </button>
        {prompt && (
          <button
            className="btn sm"
            onClick={async () => {
              try { await navigator.clipboard.writeText(prompt); onNotice("ok", "Copied image prompt."); }
              catch { onNotice("warn", "Copy manually below."); }
            }}
          >
            <Copy size={12} /> Copy
          </button>
        )}
        <button className="btn sm" disabled={busy} onClick={() => void openEngine()}>
          <ExternalLink size={12} /> Open Engine in Browser
        </button>
        <label className="btn sm" style={{ cursor: "pointer" }}>
          <Upload size={12} /> Import Generated Image → Asset Library
          <input
            type="file"
            hidden
            accept=".png,.jpg,.jpeg,.webp"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void importImage(f);
            }}
          />
        </label>
      </div>

      {prompt && (
        <textarea
          className="input mono"
          rows={3}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
      )}
    </div>
  );
}
