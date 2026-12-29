/**
 * Unified semantic status badge for production, agent, and browser session states.
 */
export function statusTone(status: string): "ok" | "warn" | "err" | "info" | "neutral" {
  const s = (status || "").toUpperCase();
  if (["AUTHENTICATED", "SUCCEEDED", "COMPLETED", "APPROVED", "PUBLISHED", "ACTIVE", "OK"].includes(s)) {
    return "ok";
  }
  if (
    [
      "WAITING_FOR_APPROVAL",
      "SCRIPT_REVIEW",
      "HUMAN_REVIEW",
      "SEO_READY",
      "ASSETS_READY",
      "UPLOAD_READY",
      "PAUSED_FOR_HUMAN",
      "LOGIN_REQUIRED",
      "CHALLENGE_DETECTED",
      "LIMIT_REACHED",
      "INTERRUPTED",
      "WARNING",
      "REVIEWED",
      "PENDING",
    ].includes(s)
  ) {
    return "warn";
  }
  if (["FAILED", "ERROR", "REJECTED", "BLOCKED", "CRITICAL"].includes(s)) {
    return "err";
  }
  if (["RUNNING", "QUEUED", "RECOMMENDED", "FLOW_QUEUED", "IN_PROGRESS"].includes(s)) {
    return "info";
  }
  return "neutral";
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const tone = statusTone(status);
  const cls =
    tone === "ok"
      ? "badge ok"
      : tone === "warn"
      ? "badge warn"
      : tone === "err"
      ? "badge err"
      : tone === "info"
      ? "badge info"
      : "badge";
  return <span className={cls}>{label ?? status.replace(/_/g, " ")}</span>;
}
