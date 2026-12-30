import { useState } from "react";
import { Copy, Lock, Save, Upload } from "lucide-react";

interface ThumbnailWay {
  key: string;
  label: string;
  use_for: string;
  description: string;
}

interface ThumbnailKit {
  locked?: boolean;
  style_name?: string;
  anchor_ref?: string;
  palette?: Record<string, string | boolean>;
  style_lock?: string;
  unique_signature?: string;
  active_way?: string;
  layout_ways?: ThumbnailWay[];
}

interface Props {
  thumbnailKit: ThumbnailKit;
  anchorImageUrl?: string | null;
  onUploadAnchor?: (file: File) => Promise<void>;
  onSave: (nextKit: ThumbnailKit) => Promise<void>;
  onNotice: (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
}

export function ThumbnailKitSection({ thumbnailKit, anchorImageUrl, onUploadAnchor, onSave, onNotice }: Props) {
  const [draft, setDraft] = useState<ThumbnailKit | null>(null);
  const [saving, setSaving] = useState(false);

  const cur: ThumbnailKit = draft || thumbnailKit || {};
  const palette = cur.palette || {};
  const ways: ThumbnailWay[] = Array.isArray(cur.layout_ways) ? cur.layout_ways : [];
  const activeWayKey = cur.active_way || (ways[0]?.key ?? "");

  const patch = (next: Partial<ThumbnailKit>) => {
    setDraft({ ...cur, ...next });
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(cur);
      setDraft(null);
      onNotice("ok", "Saved locked Thumbnail Style & Ways to Channel Brain.");
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const copyStyleBlock = async () => {
    const activeWay = ways.find((w) => w.key === activeWayKey);
    const palLine = Object.entries(palette).map(([k, v]) => `${k}: ${v}`).join(" | ");
    const txt = [
      `THUMBNAIL STYLE LOCK (${cur.style_name || "Locked Style"} — Anchor: ${cur.anchor_ref || ""})`,
      `PALETTE (Separate from Video Kit): ${palLine}`,
      `STYLE LOCK: ${cur.style_lock || ""}`,
      `UNIQUE SIGNATURE: ${cur.unique_signature || ""}`,
      activeWay ? `ACTIVE THUMBNAIL WAY (${activeWay.label}): ${activeWay.description}` : "",
    ].filter(Boolean).join("\n\n");
    try {
      await navigator.clipboard.writeText(txt);
      onNotice("ok", "Copied Thumbnail Style & active Way block.");
    } catch {
      onNotice("warn", "Copy manually from boxes below.");
    }
  };

  const swatches = Object.entries(palette).filter(([, v]) => typeof v === "string" && v.startsWith("#"));

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 8 }}>
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <Lock size={14} color="var(--ice-blue)" />
            <h3>Locked Thumbnail Style &amp; Thumbnail Ways (Separate from Video Style)</h3>
            {cur.locked && <span className="badge ok" style={{ fontSize: 10 }}>LOCKED</span>}
          </div>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Inverted pitch-black scratchboard style sent exclusively to Thumbnail &amp; Packaging AI prompts (never changes your warm <code>#F4F3EE</code> video animations).
          </div>
        </div>
        <div className="btn-row">
          <button className="btn sm" onClick={() => void copyStyleBlock()}>
            <Copy size={12} /> Copy Style Block
          </button>
          <button className="btn primary sm" disabled={saving || !draft} onClick={() => void handleSave()}>
            <Save size={12} /> {saving ? "Saving..." : "Save Thumbnail Kit"}
          </button>
        </div>
      </div>

      {onUploadAnchor && (
        <div className="session-card" style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap", borderColor: anchorImageUrl ? "var(--border)" : "var(--amber, #c98f3b)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            {anchorImageUrl ? (
              <img src={anchorImageUrl} alt="Thumbnail Style Anchor" style={{ width: 64, height: 84, objectFit: "cover", borderRadius: 4, border: "1px solid var(--border)" }} />
            ) : (
              <span className="badge warn">Style Anchor Missing</span>
            )}
            <div>
              <strong style={{ fontSize: 12 }}>Thumbnail Style Anchor (15% clear top margin enforced)</strong>
              <div className="muted" style={{ fontSize: 11 }}>
                {anchorImageUrl
                  ? "Attached automatically to ChatGPT thumbnail runs to preserve exact chalk-on-black styling."
                  : "Upload your locked chalk-on-black style reference so thumbnails never drift or clip headline text."}
              </div>
            </div>
          </div>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Upload size={12} /> {anchorImageUrl ? "Replace Style Anchor" : "Upload Style Anchor"}
            <input
              type="file"
              hidden
              accept=".png,.jpg,.jpeg,.webp"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void onUploadAnchor(f);
                e.target.value = "";
              }}
            />
          </label>
        </div>
      )}

      {swatches.length > 0 && (
        <div className="btn-row" style={{ flexWrap: "wrap", gap: 8 }}>
          {swatches.map(([k, hex]) => (
            <span
              key={k}
              className="badge mono"
              style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 8px", fontSize: 10.5 }}
            >
              <span
                style={{
                  width: 12,
                  height: 12,
                  borderRadius: 3,
                  background: String(hex),
                  border: "1px solid rgba(255,255,255,0.35)",
                  display: "inline-block",
                }}
              />
              {k}: {String(hex)}
            </span>
          ))}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 10 }}>
        <label className="muted" style={{ fontSize: 11 }}>
          Locked Thumbnail Style Prompt (sent to AI)
          <textarea
            className="input mono"
            rows={5}
            style={{ fontSize: 11, marginTop: 3 }}
            value={cur.style_lock || ""}
            onChange={(e) => patch({ style_lock: e.target.value })}
          />
        </label>
        <label className="muted" style={{ fontSize: 11 }}>
          Unique Calkith Signature (what makes thumbnails recognizable)
          <textarea
            className="input"
            rows={5}
            style={{ fontSize: 11.5, marginTop: 3 }}
            value={cur.unique_signature || ""}
            onChange={(e) => patch({ unique_signature: e.target.value })}
          />
        </label>
      </div>

      <div>
        <strong style={{ fontSize: 12, color: "var(--ivory)" }}>
          Thumbnail Ways / Layouts (click a card to set as active default)
        </strong>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 8, marginTop: 6 }}>
          {ways.map((w, idx) => {
            const isActive = w.key === activeWayKey;
            return (
              <div
                key={w.key}
                className="session-card"
                style={{
                  gap: 6,
                  cursor: "pointer",
                  borderColor: isActive ? "var(--ice-blue)" : undefined,
                }}
                onClick={() => patch({ active_way: w.key })}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <strong style={{ fontSize: 12 }}>{w.label}</strong>
                  <span className={`badge ${isActive ? "ok" : ""}`} style={{ fontSize: 10 }}>
                    {isActive ? "ACTIVE" : "Select"}
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 10.5 }}>Use for: {w.use_for}</div>
                <textarea
                  className="input"
                  rows={3}
                  style={{ fontSize: 11 }}
                  value={w.description}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => {
                    const nextWays = [...ways];
                    nextWays[idx] = { ...w, description: e.target.value };
                    patch({ layout_ways: nextWays });
                  }}
                />
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
