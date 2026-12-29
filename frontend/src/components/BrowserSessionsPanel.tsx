import { useState } from "react";
import { AlertTriangle, Camera, ExternalLink, Globe, Play, RefreshCw, Scissors, Square } from "lucide-react";
import { apiSend, BrowserSession, BrowserStatus } from "../api";
import { ImageGenBrowserCard } from "./ImageGenPanel";
import { StatusBadge, statusTone } from "./ui/StatusBadge";

interface Props {
  browserStatus: BrowserStatus | null;
  sessions: BrowserSession[];
  onRefresh: () => Promise<void>;
  onNotice: (kind: "ok" | "warn" | "error" | "info", msg: string) => void;
}

export function sessionBadgeClass(status: string): string {
  const tone = statusTone(status);
  return tone === "ok"
    ? "badge ok"
    : tone === "warn"
    ? "badge warn"
    : tone === "err"
    ? "badge err"
    : "badge info";
}

export function BrowserSessionsPanel({ browserStatus, sessions, onRefresh, onNotice }: Props) {
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [shotUrl, setShotUrl] = useState<string | null>(null);

  const attention = sessions.filter((s) =>
    ["LOGIN_REQUIRED", "CHALLENGE_DETECTED", "LIMIT_REACHED", "ERROR"].includes(s.status)
  );

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key);
    try {
      await fn();
      await onRefresh();
    } catch (err) {
      onNotice("error", err instanceof Error ? err.message : String(err));
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h3>Persistent Authenticated Browser</h3>
          <div className="muted" style={{ fontSize: 11.5 }}>
            Zero API keys • Profile: <span className="mono">{browserStatus?.profile_dir ?? "loading..."}</span>
          </div>
        </div>
        <div className="btn-row">
          <span className={browserStatus?.running ? "badge ok" : "badge"}>
            {browserStatus?.running
              ? `Running (${browserStatus.tab_count} tab${browserStatus.tab_count === 1 ? "" : "s"})`
              : "Stopped • Saved"}
          </span>
          {!browserStatus?.running ? (
            <>
              <button
                className="btn primary sm"
                disabled={busyKey !== null}
                onClick={() =>
                  runAction("start", async () => {
                    await apiSend("/api/browser/start", "POST", { open_services: false });
                    onNotice("ok", "Persistent Chromium launched. Open any site below to sign in manually.");
                  })
                }
              >
                <Play size={13} /> Launch
              </button>
              <button
                className="btn sm"
                disabled={busyKey !== null}
                onClick={() =>
                  runAction("start-all", async () => {
                    await apiSend("/api/browser/start", "POST", { open_services: true });
                    onNotice("info", "Opened all allowed subscription tabs sequentially.");
                  })
                }
              >
                <Globe size={13} /> Open All Allowed
              </button>
            </>
          ) : (
            <>
              <button
                className="btn sm"
                disabled={busyKey !== null}
                onClick={() =>
                  runAction("trim", async () => {
                    const res = await apiSend<{ closed: number }>("/api/browser/trim-tabs", "POST");
                    onNotice("info", `Closed ${res.closed} extra tab(s) to free RAM.`);
                  })
                }
              >
                <Scissors size={13} /> Trim Tabs
              </button>
              <button
                className="btn danger sm"
                disabled={busyKey !== null}
                onClick={() =>
                  runAction("stop", async () => {
                    await apiSend("/api/browser/stop", "POST");
                    onNotice("ok", "Browser closed cleanly. Session cookies preserved on disk.");
                  })
                }
              >
                <Square size={12} /> Close
              </button>
            </>
          )}
          <button
            className="btn sm"
            disabled={busyKey !== null}
            onClick={() =>
              runAction("check-all", async () => {
                onNotice("info", "Checking all 5 routed sessions sequentially...");
                await apiSend("/api/browser/check-all", "POST");
                onNotice("ok", "Completed sequential session verification.");
              })
            }
          >
            <RefreshCw size={12} /> {busyKey === "check-all" ? "Checking..." : "Verify All"}
          </button>
        </div>
      </div>

      {attention.length > 0 && (
        <div className="banner warn" style={{ marginBottom: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <AlertTriangle size={15} />
            <span>
              <strong>{attention.length} session{attention.length === 1 ? "" : "s"} need manual attention:</strong>{" "}
              {attention.map((s) => `${s.display_name} (${s.status.replace(/_/g, " ")})`).join(", ")}.
              Open each site below to complete login or verification.
            </span>
          </div>
        </div>
      )}

      {browserStatus?.last_error && (
        <div className="banner error" style={{ marginBottom: 12 }}>
          <span>Browser error: {browserStatus.last_error}</span>
        </div>
      )}

      <div className="session-grid">
        {sessions.map((s) => {
          const shotName = s.screenshot_path ? s.screenshot_path.split("/").pop() : null;
          return (
            <div key={s.service_key} className="session-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <strong style={{ fontSize: 13 }}>{s.display_name}</strong>
                <StatusBadge status={s.status} />
              </div>
              <div className="muted mono" style={{ fontSize: 11 }}>{s.adapter_name}</div>
              {s.routed_account_name && (
                <div style={{ fontSize: 11.5, color: "var(--accent)" }}>
                  Routed: <strong>{s.routed_account_name}</strong> ({s.routed_account_key})
                </div>
              )}
              <div className="secondary" style={{ fontSize: 12 }}>{s.details}</div>
              {s.last_checked_at && (
                <div className="muted tabular" style={{ fontSize: 11 }}>
                  Checked {new Date(s.last_checked_at).toLocaleTimeString()}
                </div>
              )}
              <div className="btn-row" style={{ marginTop: "auto", paddingTop: 4 }}>
                <button
                  className="btn sm"
                  disabled={busyKey !== null}
                  onClick={() =>
                    runAction(`open-${s.service_key}`, async () => {
                      await apiSend(`/api/browser/services/${s.service_key}/open`, "POST");
                      onNotice("info", `Opened ${s.display_name} in Chromium for manual sign-in.`);
                    })
                  }
                >
                  <ExternalLink size={12} /> Open
                </button>
                <button
                  className="btn primary sm"
                  disabled={busyKey !== null}
                  onClick={() =>
                    runAction(`check-${s.service_key}`, async () => {
                      const res = await apiSend<BrowserSession>(
                        `/api/browser/services/${s.service_key}/check`,
                        "POST"
                      );
                      onNotice(res.status === "AUTHENTICATED" ? "ok" : "warn", `${s.display_name}: ${res.status}`);
                    })
                  }
                >
                  <RefreshCw size={12} /> {busyKey === `check-${s.service_key}` ? "..." : "Verify"}
                </button>
                {shotName && (
                  <button
                    className="btn sm"
                    aria-label={`View screenshot for ${s.display_name}`}
                    onClick={() => setShotUrl(`/api/browser/screenshots/${encodeURIComponent(shotName)}`)}
                  >
                    <Camera size={12} />
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {shotUrl && (
        <div className="modal-backdrop" onClick={() => setShotUrl(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="panel-header">
              <h3>Session Verification Screenshot</h3>
              <button className="btn sm" onClick={() => setShotUrl(null)}>Close</button>
            </div>
            <img src={shotUrl} alt="Session verification screenshot" />
          </div>
        </div>
      )}
      <ImageGenBrowserCard onRefresh={onRefresh} onNotice={onNotice} />
    </div>
  );
}
