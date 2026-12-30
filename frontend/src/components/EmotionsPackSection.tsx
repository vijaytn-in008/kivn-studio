import { useState } from "react";
import { Check, Copy, Play, Plus, Save, Trash2, Upload } from "lucide-react";
import { apiSend } from "../api";
import { StatusBadge } from "./ui/StatusBadge";

export interface EmotionCardItem {
  emotion_key: string;
  label: string;
  facial_cues: string;
  body_cues: string;
  generation_prompt: string;
  reference_image_asset_id?: number | null;
  status: string;
  url?: string | null;
  asset_uid?: string | null;
}

interface Props {
  channelId: number;
  emotions: EmotionCardItem[];
  onRefresh: () => Promise<void>;
  onNotice: (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
}

export function EmotionsPackSection({ channelId, emotions, onRefresh, onNotice }: Props) {
  const [drafts, setDrafts] = useState<Record<string, EmotionCardItem>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [newKey, setNewKey] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [newFacial, setNewFacial] = useState("");
  const [newBody, setNewBody] = useState("");
  const [imgNonce, setImgNonce] = useState<number>(Date.now());

  const getCard = (em: EmotionCardItem): EmotionCardItem => drafts[em.emotion_key] || em;

  const patchDraft = (em: EmotionCardItem, patch: Partial<EmotionCardItem>) => {
    setDrafts((prev) => ({
      ...prev,
      [em.emotion_key]: { ...getCard(em), ...patch },
    }));
  };

  const saveAllPrompts = async () => {
    setBusy("save-all");
    try {
      const payload = emotions.map((em) => getCard(em));
      await apiSend(`/api/brain/channels/${channelId}/emotions`, "PUT", { emotions: payload });
      setDrafts({});
      onNotice("ok", `Saved ${payload.length} emotion card(s).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const addEmotion = async () => {
    if (!newKey.trim()) {
      onNotice("warn", "Enter an emotion key (e.g. focused_calm).");
      return;
    }
    setBusy("add");
    try {
      await apiSend(`/api/brain/channels/${channelId}/emotions`, "POST", {
        emotion_key: newKey.trim(),
        label: newLabel.trim(),
        facial_cues: newFacial.trim(),
        body_cues: newBody.trim(),
      });
      setNewKey("");
      setNewLabel("");
      setNewFacial("");
      setNewBody("");
      setShowAdd(false);
      onNotice("ok", "Added custom emotion card.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const uploadImage = async (emotionKey: string, file: File) => {
    setBusy(`up-${emotionKey}`);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/brain/channels/${channelId}/emotions/${encodeURIComponent(emotionKey)}/upload`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) throw new Error((await res.text()).slice(0, 240));
      setImgNonce(Date.now());
      onNotice("ok", `Uploaded expression reference for '${emotionKey}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const generateInChatGPT = async (em: EmotionCardItem) => {
    setBusy(`gen-${em.emotion_key}`);
    try {
      const cur = getCard(em);
      if (drafts[em.emotion_key]) {
        await apiSend(`/api/brain/channels/${channelId}/emotions`, "PUT", {
          emotions: emotions.map((x) => getCard(x)),
        });
      }
      const res = await apiSend<any>(
        `/api/brain/channels/${channelId}/emotions/${encodeURIComponent(em.emotion_key)}/generate`,
        "POST",
        {},
      );
      onNotice(
        res.pause_reason === "READY_TO_GENERATE" ? "ok" : "info",
        `${cur.label} -> ChatGPT Images (0 cr, attached ${(res.attached_refs || []).length} ref): ${res.message}`,
      );
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const approveEmotion = async (emotionKey: string) => {
    setBusy(`app-${emotionKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/emotions/${encodeURIComponent(emotionKey)}/approve`, "POST", {});
      onNotice("ok", `Approved emotion '${emotionKey}'.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteImage = async (emotionKey: string) => {
    setBusy(`delimg-${emotionKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/emotions/${encodeURIComponent(emotionKey)}/image`, "DELETE");
      setImgNonce(Date.now());
      onNotice("info", `Removed image for '${emotionKey}' (prompt preserved).`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const deleteEmotion = async (emotionKey: string) => {
    setBusy(`del-${emotionKey}`);
    try {
      await apiSend(`/api/brain/channels/${channelId}/emotions/${encodeURIComponent(emotionKey)}`, "DELETE");
      onNotice("info", `Deleted emotion '${emotionKey}'.`);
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
          <h3>Emotions &amp; Expressions Pack ({emotions.length})</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Additive character expressions (strictly separate from the 5 layout slots above). Generating attaches your approved <code>front_standing</code> character ref automatically via ChatGPT Images (0 Flow credits).
          </div>
        </div>
        <div className="btn-row">
          <button className="btn sm" disabled={busy !== null} onClick={() => setShowAdd((v) => !v)}>
            <Plus size={12} /> Add Emotion
          </button>
          <button className="btn primary sm" disabled={busy !== null} onClick={() => void saveAllPrompts()}>
            <Save size={12} /> {busy === "save-all" ? "Saving..." : "Save Emotion Prompts"}
          </button>
        </div>
      </div>

      {showAdd && (
        <div className="session-card" style={{ gap: 8 }}>
          <div className="form-grid">
            <input className="input" placeholder="emotion_key (e.g. focused_calm)" value={newKey} onChange={(e) => setNewKey(e.target.value)} />
            <input className="input" placeholder="Label (e.g. Focused Calm)" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
            <input className="input" placeholder="Facial cues (plain English)" value={newFacial} onChange={(e) => setNewFacial(e.target.value)} />
            <input className="input" placeholder="Body cues (plain English)" value={newBody} onChange={(e) => setNewBody(e.target.value)} />
          </div>
          <div className="btn-row">
            <button className="btn primary sm" disabled={busy !== null} onClick={() => void addEmotion()}>
              Save Custom Emotion
            </button>
            <button className="btn ghost sm" onClick={() => setShowAdd(false)}>Cancel</button>
          </div>
        </div>
      )}

      {emotions.length === 0 ? (
        <div className="muted" style={{ fontSize: 12 }}>
          No emotions configured for this channel yet. Click <strong>+ Add Emotion</strong> to create one.
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 10 }}>
          {emotions.map((em) => {
            const card = getCard(em);
            return (
              <div key={em.emotion_key} className="session-card" style={{ gap: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <div>
                    <strong style={{ fontSize: 13 }}>{card.label}</strong>
                    <div className="mono muted" style={{ fontSize: 10.5 }}>{em.emotion_key}</div>
                  </div>
                  <StatusBadge
                    status={em.status === "APPROVED" ? "APPROVED" : "WAITING_FOR_APPROVAL"}
                    label={em.status}
                  />
                </div>

                {em.url ? (
                  <img
                    src={`${em.url}?v=${imgNonce}`}
                    alt={card.label}
                    style={{
                      width: "100%",
                      height: 150,
                      objectFit: "contain",
                      background: "#111214",
                      borderRadius: 6,
                      border: "1px solid var(--border)",
                    }}
                  />
                ) : (
                  <div
                    style={{
                      height: 76,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      border: "1px dashed var(--border)",
                      borderRadius: 6,
                      fontSize: 11.5,
                    }}
                    className="muted"
                  >
                    No expression portrait uploaded yet
                  </div>
                )}

                <textarea
                  className="input mono"
                  rows={4}
                  style={{ fontSize: 11 }}
                  value={card.generation_prompt}
                  onChange={(e) => patchDraft(em, { generation_prompt: e.target.value })}
                />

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
                    onClick={() => void generateInChatGPT(em)}
                  >
                    <Play size={11} /> {busy === `gen-${em.emotion_key}` ? "Opening..." : "Generate (0 cr)"}
                  </button>
                  <label className="btn sm" style={{ cursor: "pointer" }}>
                    <Upload size={11} /> {em.url ? "Replace" : "Upload"}
                    <input
                      type="file"
                      accept=".png,.jpg,.jpeg,.webp"
                      style={{ display: "none" }}
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void uploadImage(em.emotion_key, f);
                        e.target.value = "";
                      }}
                    />
                  </label>
                  <button
                    className="btn ghost sm"
                    disabled={busy !== null}
                    title="Reset prompt & facial cues to plain-English phone-readable default (keeps uploaded image!)"
                    onClick={async () => {
                      setBusy(`rst-${em.emotion_key}`);
                      try {
                        await apiSend(`/api/brain/channels/${channelId}/emotions/${encodeURIComponent(em.emotion_key)}/reset-prompt`, "POST");
                        setDrafts((prev) => {
                          const next = { ...prev };
                          delete next[em.emotion_key];
                          return next;
                        });
                        onNotice("ok", `Reset default prompt for '${card.label}' (uploaded image preserved).`);
                        await onRefresh();
                      } catch (err) {
                        onNotice("error", err instanceof Error ? err.message : String(err));
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    Reset Default Prompt
                  </button>
                  <button
                    className="btn sm"
                    disabled={busy !== null || em.status === "APPROVED"}
                    onClick={() => void approveEmotion(em.emotion_key)}
                  >
                    <Check size={11} /> Approve
                  </button>
                  {em.url && (
                    <button
                      className="btn danger sm"
                      disabled={busy !== null}
                      onClick={() => void deleteImage(em.emotion_key)}
                      title="Delete only the uploaded image"
                    >
                      <Trash2 size={11} /> Image
                    </button>
                  )}
                  <button
                    className="btn ghost sm"
                    disabled={busy !== null}
                    onClick={() => void deleteEmotion(em.emotion_key)}
                    title="Delete emotion card"
                  >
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
