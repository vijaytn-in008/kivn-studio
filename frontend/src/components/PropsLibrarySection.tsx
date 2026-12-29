import { useState } from "react";
import { Check, Copy, Play, Plus, Save, Trash2, Upload } from "lucide-react";
import { apiSend } from "../api";
import { StatusBadge } from "./ui/StatusBadge";

export interface PropCardItem {
  prop_key: string;
  label: string;
  category: string;
  when_to_use: string;
  interaction_physics: string;
  visual_description: string;
  generation_prompt: string;
  reference_image_asset_id?: number | null;
  status: string;
  is_active: boolean;
  url?: string | null;
}

interface Props {
  channelId: number;
  propsLibrary: PropCardItem[];
  onRefresh: () => Promise<void>;
  onNotice: (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
}

const CATEGORIES = [
  "home_furniture",
  "everyday_object",
  "hanging_surface",
  "sports",
  "custom",
];

export function PropsLibrarySection({ channelId, propsLibrary, onRefresh, onNotice }: Props) {
  const [drafts, setDrafts] = useState<Record<string, PropCardItem>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [imgNonce, setImgNonce] = useState<number>(Date.now());
  const [newKey, setNewKey] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [newCat, setNewCat] = useState("custom");
  const [newWhen, setNewWhen] = useState("");
  const [newPhys, setNewPhys] = useState("");
  const [newVis, setNewVis] = useState("");

  const getCard = (p: PropCardItem): PropCardItem => drafts[p.prop_key] || p;

  const patchDraft = (p: PropCardItem, patch: Partial<PropCardItem>) => {
    setDrafts((prev) => ({
      ...prev,
      [p.prop_key]: { ...getCard(p), ...patch },
    }));
  };

  const saveAllProps = async () => {
    setBusy("save-all");
    try {
      const payload = propsLibrary.map((p) => getCard(p));
      await apiSend(`/api/brain/channels/${channelId}/props`, "PUT", { props: payload });
      setDrafts({});
      onNotice("ok", `Saved ${payload.length} prop card(s).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const addProp = async () => {
    if (!newKey.trim()) {
      onNotice("warn", "Enter a prop key (e.g. yoga_block).");
      return;
    }
    setBusy("add");
    try {
      await apiSend(`/api/brain/channels/${channelId}/props`, "POST", {
        prop_key: newKey.trim(),
        label: newLabel.trim(),
        category: newCat,
        when_to_use: newWhen.trim(),
        interaction_physics: newPhys.trim(),
        visual_description: newVis.trim(),
        is_active: true,
      });
      setNewKey("");
      setNewLabel("");
      setNewCat("custom");
      setNewWhen("");
      setNewPhys("");
      setNewVis("");
      setShowAdd(false);
      onNotice("ok", "Added reusable prop card.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const uploadSingle = async (propKey: string, file: File) => {
    setBusy(`up-${propKey}`);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/brain/channels/${channelId}/props/${encodeURIComponent(propKey)}/upload`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error((await res.text()).slice(0, 240));
      setImgNonce(Date.now());
      onNotice("ok", `Uploaded prop image for '${propKey}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const batchUpload = async (fileList: FileList) => {
    if (!fileList.length) return;
    setBusy("batch-up");
    try {
      const fd = new FormData();
      Array.from(fileList).forEach((f) => fd.append("files", f));
      const res = await fetch(`/api/brain/channels/${channelId}/props/batch-upload`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error((await res.text()).slice(0, 240));
      const data = await res.json();
      setImgNonce(Date.now());
      onNotice(
        "ok",
        `Batch uploaded ${fileList.length} prop image(s) (created: ${(data.created_keys || []).length}, updated: ${(data.updated_keys || []).length}).`,
      );
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const generateProp = async (p: PropCardItem) => {
    setBusy(`gen-${p.prop_key}`);
    try {
      if (drafts[p.prop_key]) {
        await apiSend(`/api/brain/channels/${channelId}/props`, "PUT", {
          props: propsLibrary.map((x) => getCard(x)),
        });
      }
      const res = await apiSend<any>(
        `/api/brain/channels/${channelId}/props/${encodeURIComponent(p.prop_key)}/generate`,
        "POST",
        {},
      );
      onNotice(res.sent ? "ok" : "info", `${p.label} -> ChatGPT Images (0 cr): ${res.message}`);
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const toggleActive = async (p: PropCardItem) => {
    setBusy(`act-${p.prop_key}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/props/${encodeURIComponent(p.prop_key)}`, "PUT", {
        is_active: !p.is_active,
      });
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const approveProp = async (propKey: string) => {
    setBusy(`app-${propKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/props/${encodeURIComponent(propKey)}/approve`, "POST", {});
      onNotice("ok", `Approved prop '${propKey}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteImage = async (propKey: string) => {
    setBusy(`delimg-${propKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/props/${encodeURIComponent(propKey)}/image`, "DELETE");
      setImgNonce(Date.now());
      onNotice("info", `Removed image for '${propKey}' (prompt & rules preserved).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteProp = async (propKey: string) => {
    setBusy(`del-${propKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/props/${encodeURIComponent(propKey)}`, "DELETE");
      onNotice("info", `Deleted prop '${propKey}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 8 }}>
        <div>
          <h3>Reusable Props Library ({propsLibrary.length})</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Channel-scoped props selected automatically ONLY when biomechanics need them (default <code>[]</code> empty floor). Max 3 total Flow references per scene (1. Character layout, 2. Primary prop, 3. Emotion).
          </div>
        </div>
        <div className="btn-row" style={{ flexWrap: "wrap" }}>
          <label className="btn sm" style={{ cursor: "pointer" }}>
            <Upload size={12} /> {busy === "batch-up" ? "Uploading..." : "Batch Upload Multiple Props"}
            <input
              type="file"
              multiple
              accept=".png,.jpg,.jpeg,.webp"
              style={{ display: "none" }}
              onChange={(e) => {
                if (e.target.files && e.target.files.length > 0) void batchUpload(e.target.files);
                e.target.value = "";
              }}
            />
          </label>
          <button className="btn sm" disabled={busy !== null} onClick={() => setShowAdd((v) => !v)}>
            <Plus size={12} /> Add Prop
          </button>
          <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveAllProps()}>
            <Save size={12} /> {busy === "save-all" ? "Saving..." : "Save Props"}
          </button>
        </div>
      </div>

      {showAdd && (
        <div className="session-card" style={{ gap: 8 }}>
          <div className="form-grid">
            <input className="input" placeholder="prop_key (e.g. yoga_block)" value={newKey} onChange={(e) => setNewKey(e.target.value)} />
            <input className="input" placeholder="Label (e.g. Yoga Block)" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
            <select className="input" value={newCat} onChange={(e) => setNewCat(e.target.value)}>
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <input className="input" placeholder="When to use (trigger exercises)" value={newWhen} onChange={(e) => setNewWhen(e.target.value)} />
            <input className="input" placeholder="Interaction physics (plain English, no hex)" value={newPhys} onChange={(e) => setNewPhys(e.target.value)} />
            <input className="input" placeholder="Visual description (plain English, no hex)" value={newVis} onChange={(e) => setNewVis(e.target.value)} />
          </div>
          <div className="btn-row">
            <button className="btn primary sm" disabled={busy !== null} onClick={() => void addProp()}>Save Custom Prop</button>
            <button className="btn ghost sm" onClick={() => setShowAdd(false)}>Cancel</button>
          </div>
        </div>
      )}

      {propsLibrary.length === 0 ? (
        <div className="muted" style={{ fontSize: 12 }}>
          No reusable props configured for this channel yet. Click <strong>+ Add Prop</strong> or <strong>Batch Upload Multiple Props</strong>.
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(310px, 1fr))", gap: 10 }}>
          {propsLibrary.map((p) => {
            const card = getCard(p);
            return (
              <div key={p.prop_key} className="session-card" style={{ gap: 8, opacity: p.is_active ? 1 : 0.6 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <div>
                    <strong style={{ fontSize: 13 }}>{card.label}</strong>
                    <div className="mono muted" style={{ fontSize: 10.5 }}>
                      {p.prop_key} • {card.category}
                    </div>
                  </div>
                  <div className="btn-row" style={{ gap: 6 }}>
                    <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, cursor: "pointer" }}>
                      <input type="checkbox" checked={p.is_active} onChange={() => void toggleActive(p)} />
                      Active
                    </label>
                    <StatusBadge status={p.status === "APPROVED" ? "APPROVED" : "WAITING_FOR_APPROVAL"} label={p.status} />
                  </div>
                </div>

                {p.url ? (
                  <img
                    src={`${p.url}?v=${imgNonce}`}
                    alt={card.label}
                    style={{
                      width: "100%",
                      height: 145,
                      objectFit: "contain",
                      background: "#111214",
                      borderRadius: 6,
                      border: "1px solid var(--border)",
                    }}
                  />
                ) : (
                  <div
                    className="muted"
                    style={{
                      height: 70,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      border: "1px dashed var(--border)",
                      borderRadius: 6,
                      fontSize: 11.5,
                    }}
                  >
                    No prop reference image uploaded yet
                  </div>
                )}

                <label className="muted" style={{ fontSize: 10.5 }}>
                  When to Use (AI selection rules)
                  <textarea
                    className="input"
                    rows={2}
                    style={{ fontSize: 11, marginTop: 2 }}
                    value={card.when_to_use}
                    onChange={(e) => patchDraft(p, { when_to_use: e.target.value })}
                  />
                </label>

                <label className="muted" style={{ fontSize: 10.5 }}>
                  Generation Prompt (ChatGPT 0 cr — zero hex)
                  <textarea
                    className="input mono"
                    rows={3}
                    style={{ fontSize: 10.5, marginTop: 2 }}
                    value={card.generation_prompt}
                    onChange={(e) => patchDraft(p, { generation_prompt: e.target.value })}
                  />
                </label>

                <div className="btn-row" style={{ flexWrap: "wrap", gap: 5 }}>
                  <button
                    className="btn sm"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(card.generation_prompt);
                        onNotice("ok", `Copied '${card.label}' prompt.`);
                      } catch { /* ignore */ }
                    }}
                  >
                    <Copy size={11} /> Copy Prompt
                  </button>
                  <button
                    className="btn primary sm"
                    disabled={busy !== null}
                    onClick={() => void generateProp(p)}
                  >
                    <Play size={11} /> {busy === `gen-${p.prop_key}` ? "Opening..." : "Generate (0 cr)"}
                  </button>
                  <label className="btn sm" style={{ cursor: "pointer" }}>
                    <Upload size={11} /> {p.url ? "Replace" : "Upload"}
                    <input
                      type="file"
                      accept=".png,.jpg,.jpeg,.webp"
                      style={{ display: "none" }}
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void uploadSingle(p.prop_key, f);
                        e.target.value = "";
                      }}
                    />
                  </label>
                  <button className="btn sm" disabled={busy !== null || p.status === "APPROVED"} onClick={() => void approveProp(p.prop_key)}>
                    <Check size={11} /> Approve
                  </button>
                  {p.url && (
                    <button className="btn danger sm" disabled={busy !== null} onClick={() => void deleteImage(p.prop_key)} title="Delete image only">
                      <Trash2 size={11} /> Image
                    </button>
                  )}
                  <button className="btn ghost sm" disabled={busy !== null} onClick={() => void deleteProp(p.prop_key)} title="Delete prop card">
                    <Trash2 size={11} /> Delete
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
