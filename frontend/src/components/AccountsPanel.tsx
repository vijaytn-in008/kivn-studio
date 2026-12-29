import { useState } from "react";
import { Edit3, ExternalLink, Play, Plus, RefreshCw, ShieldAlert } from "lucide-react";
import { apiSend, BrowserAccount, BrowserStatus } from "../api";
import { sessionBadgeClass } from "./BrowserSessionsPanel";

const SERVICE_OPTIONS = [
  { key: "chatgpt", label: "ChatGPT" },
  { key: "gemini", label: "Gemini" },
  { key: "claude", label: "Claude" },
  { key: "google_flow", label: "Google Flow" },
  { key: "google_flow_music", label: "Google Flow Music" },
  { key: "youtube_studio", label: "YouTube Studio" },
];

const ROLE_OPTIONS = [
  { key: "yt_channel", label: "YT Channel", single: true },
  { key: "script_writer", label: "Script Writer", single: false },
  { key: "content_researcher", label: "Content Researcher", single: false },
  { key: "video_generator", label: "Video Generator", single: false },
  { key: "music_generator", label: "Music Generator", single: false },
];

function roleLabel(key: string): string {
  return ROLE_OPTIONS.find((r) => r.key === key)?.label ?? key;
}

interface Props {
  accounts: BrowserAccount[];
  browserStatus: BrowserStatus | null;
  onRefresh: () => Promise<void>;
  onNotice: (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
}

export function AccountsPanel({ accounts, browserStatus, onRefresh, onNotice }: Props) {
  // New account state
  const [newKey, setNewKey] = useState("");
  const [newName, setNewName] = useState("");
  const [newRoles, setNewRoles] = useState<string[]>(["video_generator"]);
  const [newReassign, setNewReassign] = useState(false);
  const [newAllowed, setNewAllowed] = useState<string[]>(["google_flow"]);
  const [newDefaults, setNewDefaults] = useState<string[]>([]);
  const [newNotes, setNewNotes] = useState("");

  // Edit account state
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editRoles, setEditRoles] = useState<string[]>([]);
  const [editStatus, setEditStatus] = useState("ACTIVE");
  const [editNotes, setEditNotes] = useState("");
  const [editReassign, setEditReassign] = useState(false);

  const [busy, setBusy] = useState<string | null>(null);

  const toggle = (list: string[], key: string, setter: (v: string[]) => void) => {
    setter(list.includes(key) ? list.filter((x) => x !== key) : [...list, key]);
  };

  const currentYtOwner = accounts.find((a) => (a.roles || []).includes("yt_channel"));

  const startEdit = (acct: BrowserAccount) => {
    setEditingKey(acct.account_key);
    setEditName(acct.display_name);
    setEditRoles(acct.roles || []);
    setEditStatus(acct.status);
    setEditNotes(acct.notes || "");
    setEditReassign(false);
  };

  const handleSaveEdit = async (acct: BrowserAccount) => {
    setBusy(`edit-${acct.account_key}`);
    try {
      await apiSend(`/api/browser/accounts/${acct.account_key}`, "PUT", {
        display_name: editName.trim(),
        roles: editRoles,
        status: editStatus,
        notes: editNotes.trim(),
        reassign_singleton: editReassign,
      });
      setEditingKey(null);
      onNotice("ok", `Updated '${editName.trim()}' roles and settings.`);
      await onRefresh();
    } catch (err) {
      onNotice("warn", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const handleCreate = async () => {
    if (!newKey.trim() || !newName.trim()) {
      onNotice("warn", "Enter both an Account ID (slug) and Display Name.");
      return;
    }
    setBusy("create");
    try {
      await apiSend("/api/browser/accounts", "POST", {
        account_key: newKey.trim(),
        display_name: newName.trim(),
        roles: newRoles,
        reassign_singleton: newReassign,
        allowed_services: newAllowed,
        default_for_services: newDefaults.filter((d) => newAllowed.includes(d)),
        notes: newNotes.trim(),
      });
      setNewKey("");
      setNewName("");
      setNewRoles(["video_generator"]);
      setNewReassign(false);
      setNewAllowed(["google_flow"]);
      setNewDefaults([]);
      setNewNotes("");
      onNotice("ok", "Created isolated Chromium profile with assigned roles and site allowlist.");
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const updateFlags = async (acct: BrowserAccount, allowed: string[], defaults: string[]) => {
    setBusy(`save-${acct.account_key}`);
    try {
      await apiSend(`/api/browser/accounts/${acct.account_key}`, "PUT", {
        allowed_services: allowed,
        default_for_services: defaults.filter((d) => allowed.includes(d)),
      });
      onNotice("ok", `Updated allowlist & default routing for ${acct.display_name}.`);
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h3>Multi-Account Profiles, Roles & Site Allowlists ({accounts.length})</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            <strong>YT Channel</strong> is strictly 1 account. <strong>Script Writer</strong>, <strong>Content Researcher</strong>, and <strong>Video Generator</strong> allow multiple accounts.
          </div>
        </div>
        <span className="badge ok">
          Active: {browserStatus?.running ? browserStatus.active_account_key : "None"}
        </span>
      </div>

      <div className="session-grid" style={{ marginBottom: 14 }}>
        {accounts.map((acct) => {
          const isActive = browserStatus?.running && browserStatus.active_account_key === acct.account_key;
          const isEditing = editingKey === acct.account_key;
          const rolesList = acct.roles || [];
          const otherHoldsYt =
            currentYtOwner && currentYtOwner.account_key !== acct.account_key;

          return (
            <div key={acct.account_key} className="session-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <strong style={{ color: "var(--ivory)" }}>{acct.display_name}</strong>
                <div className="btn-row">
                  {isActive && <span className="badge ok">ACTIVE TAB</span>}
                  <span className={`badge ${acct.status === "ACTIVE" ? "info" : "warn"}`}>{acct.status}</span>
                  <button
                    className="btn sm"
                    disabled={busy !== null}
                    onClick={() => (isEditing ? setEditingKey(null) : startEdit(acct))}
                  >
                    <Edit3 size={11} /> {isEditing ? "Cancel" : "Edit"}
                  </button>
                </div>
              </div>

              <div className="mono muted" style={{ fontSize: 11 }}>
                {acct.account_key} • Today: {acct.daily_task_count}
              </div>

              {/* Role badges */}
              <div className="btn-row">
                {rolesList.length === 0 ? (
                  <span className="badge">No roles assigned</span>
                ) : (
                  rolesList.map((rk) => (
                    <span
                      key={rk}
                      className={`badge ${rk === "yt_channel" ? "warn" : "info"}`}
                    >
                      {roleLabel(rk)}{rk === "yt_channel" ? " (1 max)" : ""}
                    </span>
                  ))
                )}
              </div>

              {/* Inline Edit Form */}
              {isEditing && (
                <div
                  style={{
                    background: "var(--obsidian)",
                    border: "1px solid var(--steel)",
                    borderRadius: "var(--r-sm)",
                    padding: 10,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  <input
                    className="input"
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    placeholder="Display name"
                  />
                  <div style={{ fontSize: 11.5 }}>
                    <div className="muted" style={{ marginBottom: 4 }}>Assign roles:</div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      {ROLE_OPTIONS.map((r) => (
                        <label key={r.key} style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={editRoles.includes(r.key)}
                            onChange={() => toggle(editRoles, r.key, setEditRoles)}
                          />
                          <span>
                            {r.label}{" "}
                            <span className="muted" style={{ fontSize: 10.5 }}>
                              {r.single ? "(1 account max)" : "(multiple allowed)"}
                            </span>
                          </span>
                        </label>
                      ))}
                    </div>
                  </div>

                  {editRoles.includes("yt_channel") && otherHoldsYt && (
                    <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--warning)" }}>
                      <input
                        type="checkbox"
                        checked={editReassign}
                        onChange={(e) => setEditReassign(e.target.checked)}
                      />
                      Move YT Channel role from {currentYtOwner?.display_name} to this account
                    </label>
                  )}

                  <select className="input" value={editStatus} onChange={(e) => setEditStatus(e.target.value)}>
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="PAUSED">PAUSED</option>
                    <option value="LIMIT_REACHED">LIMIT_REACHED</option>
                  </select>

                  <input
                    className="input"
                    value={editNotes}
                    onChange={(e) => setEditNotes(e.target.value)}
                    placeholder="Notes..."
                  />

                  <div className="btn-row">
                    <button
                      className="btn primary sm"
                      disabled={busy !== null}
                      onClick={() => void handleSaveEdit(acct)}
                    >
                      Save Changes
                    </button>
                    <button className="btn sm" onClick={() => setEditingKey(null)}>Cancel</button>
                  </div>
                </div>
              )}

              <div style={{ fontSize: 12 }}>
                <div className="muted" style={{ marginBottom: 4 }}>Allowed sites (checked) • Default route (★):</div>
                {SERVICE_OPTIONS.map((svc) => {
                  const allowed = acct.allowed_services.includes(svc.key);
                  const isDefault = acct.default_for_services.includes(svc.key);
                  const sess = acct.sessions[svc.key];
                  return (
                    <div
                      key={svc.key}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        padding: "3px 0",
                        borderBottom: "1px solid var(--border-subtle)",
                      }}
                    >
                      <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                        <input
                          type="checkbox"
                          checked={allowed}
                          disabled={busy !== null}
                          onChange={() => {
                            const nextAllowed = allowed
                              ? acct.allowed_services.filter((x) => x !== svc.key)
                              : [...acct.allowed_services, svc.key];
                            const nextDefaults = acct.default_for_services.filter((x) => nextAllowed.includes(x));
                            void updateFlags(acct, nextAllowed, nextDefaults);
                          }}
                        />
                        <span>{svc.label}</span>
                      </label>
                      <div className="btn-row" style={{ gap: 4 }}>
                        {allowed && (
                          <button
                            className="btn sm"
                            style={{ padding: "0 6px", height: 22, fontSize: 10.5 }}
                            disabled={busy !== null}
                            title="Set as default account for this site"
                            onClick={() => {
                              const nextDefaults = isDefault
                                ? acct.default_for_services.filter((x) => x !== svc.key)
                                : [...acct.default_for_services, svc.key];
                              void updateFlags(acct, acct.allowed_services, nextDefaults);
                            }}
                          >
                            {isDefault ? "★ Default" : "☆"}
                          </button>
                        )}
                        {allowed && sess && (
                          <span className={sessionBadgeClass(sess.status)} style={{ padding: "1px 6px", fontSize: 10 }}>
                            {sess.status}
                          </span>
                        )}
                        {allowed && (
                          <button
                            className="btn sm"
                            style={{ padding: "0 5px", height: 22 }}
                            disabled={busy !== null}
                            title={`Verify ${svc.label} session in ${acct.display_name}`}
                            onClick={async () => {
                              setBusy(`verify-${acct.account_key}-${svc.key}`);
                              try {
                                const res = await apiSend<{ status: string }>(
                                  `/api/browser/accounts/${acct.account_key}/services/${svc.key}/check`,
                                  "POST"
                                );
                                onNotice(
                                  res.status === "AUTHENTICATED" ? "ok" : "warn",
                                  `${acct.display_name} • ${svc.label}: ${res.status}`
                                );
                                await onRefresh();
                              } catch (err) {
                                onNotice("error", err instanceof Error ? err.message : String(err));
                              } finally {
                                setBusy(null);
                              }
                            }}
                          >
                            <RefreshCw size={11} />
                          </button>
                        )}
                        {allowed && (
                          <button
                            className="btn sm"
                            style={{ padding: "0 5px", height: 22 }}
                            disabled={busy !== null}
                            title={`Open ${svc.label} in ${acct.display_name}`}
                            onClick={async () => {
                              setBusy(`open-${acct.account_key}-${svc.key}`);
                              try {
                                await apiSend(`/api/browser/accounts/${acct.account_key}/services/${svc.key}/open`, "POST");
                                onNotice("info", `Switched to ${acct.display_name} and opened ${svc.label}.`);
                                await onRefresh();
                              } catch (err) {
                                onNotice("error", err instanceof Error ? err.message : String(err));
                              } finally {
                                setBusy(null);
                              }
                            }}
                          >
                            <ExternalLink size={11} />
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="btn-row" style={{ marginTop: 4 }}>
                <button
                  className="btn primary sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy(`launch-${acct.account_key}`);
                    try {
                      await apiSend(`/api/browser/accounts/${acct.account_key}/launch`, "POST", { open_services: true });
                      onNotice("ok", `Launched ${acct.display_name} with its allowed tabs.`);
                      await onRefresh();
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <Play size={12} /> Launch Profile
                </button>
                <button
                  className="btn sm"
                  disabled={busy !== null}
                  onClick={async () => {
                    setBusy(`chk-${acct.account_key}`);
                    try {
                      onNotice("info", `Checking allowed sessions for ${acct.display_name}...`);
                      await apiSend(`/api/browser/accounts/${acct.account_key}/check-allowed`, "POST");
                      onNotice("ok", `Checked allowed sessions for ${acct.display_name}.`);
                      await onRefresh();
                    } catch (err) {
                      onNotice("error", err instanceof Error ? err.message : String(err));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  <RefreshCw size={12} /> Check Allowed
                </button>
              </div>
              <div className="muted" style={{ fontSize: 11 }}>
                <ShieldAlert size={11} style={{ verticalAlign: "middle", marginRight: 4 }} />
                Unchecked sites are blocked server-side with HTTP 403.
              </div>
            </div>
          );
        })}
      </div>

      <div className="session-card">
        <strong style={{ color: "var(--ivory)" }}>
          <Plus size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
          Add New Isolated Account (for 5–6+ Accounts)
        </strong>
        <div className="form-grid" style={{ marginTop: 6 }}>
          <input className="input" placeholder="Account ID (e.g. flow_b, yt_main)" value={newKey} onChange={(e) => setNewKey(e.target.value)} />
          <input className="input" placeholder="Display name (e.g. Account 2 — Video Generator)" value={newName} onChange={(e) => setNewName(e.target.value)} />
          <input className="input" placeholder="Notes (optional)" value={newNotes} onChange={(e) => setNewNotes(e.target.value)} />
        </div>
        <div className="btn-row" style={{ marginBottom: 4 }}>
          <span className="muted" style={{ fontSize: 12 }}>Roles:</span>
          {ROLE_OPTIONS.map((r) => (
            <label key={r.key} style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={newRoles.includes(r.key)}
                onChange={() => toggle(newRoles, r.key, setNewRoles)}
              />
              {r.label} <span className="muted" style={{ fontSize: 10.5 }}>{r.single ? "(1 max)" : "(multi)"}</span>
            </label>
          ))}
        </div>
        {newRoles.includes("yt_channel") && currentYtOwner && (
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--warning)" }}>
            <input
              type="checkbox"
              checked={newReassign}
              onChange={(e) => setNewReassign(e.target.checked)}
            />
            Move YT Channel role from {currentYtOwner.display_name} to this new account
          </label>
        )}
        <div className="btn-row" style={{ marginBottom: 4 }}>
          <span className="muted" style={{ fontSize: 12 }}>Allow sites:</span>
          {SERVICE_OPTIONS.map((svc) => (
            <label key={svc.key} style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={newAllowed.includes(svc.key)}
                onChange={() => {
                  const next = newAllowed.includes(svc.key)
                    ? newAllowed.filter((x) => x !== svc.key)
                    : [...newAllowed, svc.key];
                  setNewAllowed(next);
                  setNewDefaults((prev) => prev.filter((d) => next.includes(d)));
                }}
              />
              {svc.label}
            </label>
          ))}
        </div>
        <div className="btn-row" style={{ marginBottom: 6 }}>
          <span className="muted" style={{ fontSize: 12 }}>Set default route for:</span>
          {SERVICE_OPTIONS.filter((s) => newAllowed.includes(s.key)).map((svc) => (
            <label key={svc.key} style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={newDefaults.includes(svc.key)}
                onChange={() => toggle(newDefaults, svc.key, setNewDefaults)}
              />
              {svc.label}
            </label>
          ))}
        </div>
        <div>
          <button className="btn primary sm" disabled={busy !== null} onClick={() => void handleCreate()}>
            <Plus size={13} /> Create Isolated Account Profile
          </button>
        </div>
      </div>
    </div>
  );
}
