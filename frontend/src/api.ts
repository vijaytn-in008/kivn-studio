export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    const text = await res.text();
    throw new Error(extractError(text, res.status));
  }
  return res.json() as Promise<T>;
}

export async function apiSend<T>(path: string, method: "POST" | "PUT" | "DELETE", body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(extractError(text, res.status));
  }
  return res.json() as Promise<T>;
}

function extractError(text: string, status: number): string {
  try {
    const parsed = JSON.parse(text);
    if (typeof parsed.detail === "string") return parsed.detail.slice(0, 320);
    if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const first = parsed.detail[0];
      const field = Array.isArray(first?.loc) ? first.loc.filter((x: unknown) => x !== "body").join(".") : "";
      const msg = String(first?.msg || "Invalid request input");
      return (field ? `${field}: ${msg}` : msg).slice(0, 260);
    }
    if (parsed.detail?.message) return String(parsed.detail.message).slice(0, 320);
  } catch {
    // ignore JSON parse errors
  }
  return (text || `Request failed (${status})`).slice(0, 260);
}

export interface ResourceSnapshot {
  status: "ok" | "warning" | "critical";
  cpu_percent: number;
  ram_total_gb: number;
  ram_used_gb: number;
  ram_available_gb: number;
  ram_percent: number;
  swap_percent: number;
  disk_free_gb: number;
  disk_percent: number;
  max_concurrent_jobs: number;
}

export interface BrowserStatus {
  running: boolean;
  active_account_key: string | null;
  headless: boolean;
  profile_dir: string;
  profiles_root: string;
  executable: string;
  profile_exists: boolean;
  open_tabs: { index: string; url: string; title: string }[];
  tab_count: number;
  launched_at: string | null;
  last_error: string | null;
}

export interface BrowserSession {
  service_key: string;
  display_name: string;
  url: string;
  adapter_name: string;
  status: string;
  details: string;
  last_url: string | null;
  last_title: string | null;
  screenshot_path: string | null;
  last_checked_at: string | null;
  routed_account_key?: string | null;
  routed_account_name?: string | null;
}

export interface BrowserAccount {
  id: number;
  account_key: string;
  display_name: string;
  profile_dir: string;
  profile_dir_name: string;
  allowed_services: string[];
  default_for_services: string[];
  role: string;
  roles: string[];
  status: string;
  daily_task_count: number;
  daily_count_date: string;
  notes: string;
  last_active_at: string | null;
  sessions: Record<
    string,
    {
      service_key: string;
      status: string;
      details: string;
      last_url: string | null;
      screenshot_path: string | null;
      last_checked_at: string | null;
    }
  >;
}

export interface ProjectItem {
  id: number;
  channel_id?: number;
  title: string;
  format: string;
  target_duration_sec: number;
  stage: string;
  current_script_version: number;
  priority: number;
  is_sample: boolean;
  allowed_next: string | null;
  requires_gate: string | null;
  allowed_reject_to: string[];
  active_approvals: { gate_name: string; from_stage: string; to_stage: string; notes: string }[];
}
