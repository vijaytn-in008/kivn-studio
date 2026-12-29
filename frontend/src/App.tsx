import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  BookOpen,
  Bot,
  Brain,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Clock,
  FolderKanban,
  FolderOpen,
  GitBranch,
  Globe,
  LayoutDashboard,
  Plus,
  RefreshCw,
  ScrollText,
  Search,
  Settings as SettingsIcon,
  Square,
} from "lucide-react";
import { apiGet, apiSend, BrowserAccount, BrowserSession, BrowserStatus, ProjectItem, ResourceSnapshot } from "./api";
import { AccountsPanel } from "./components/AccountsPanel";
import { AnalyticsPanel } from "./components/AnalyticsPanel";
import { BrowserSessionsPanel } from "./components/BrowserSessionsPanel";
import { ChannelBrainPanel } from "./components/ChannelBrainPanel";
import { ContentCalendarPanel } from "./components/ContentCalendarPanel";
import { IdeasCreativePanel, ResearchPanel } from "./components/IntelligencePanels";
import { ProjectWorkspace } from "./components/ProjectWorkspace";
import { ChannelIdentityPanel } from "./components/PublishingPanel";
import { UserGuidePanel } from "./components/UserGuidePanel";
import { AssetsLibraryPanel } from "./components/VisualAssetsPanels";
import {
  AgentCard,
  ApprovalCard,
  ProgressCard,
  ProjectCard,
  PublishingCard,
  StatCard,
  SystemStatusCard,
} from "./components/ui/Cards";
import { CommandItem, CommandPalette } from "./components/ui/CommandPalette";
import { EmptyState, PageHeader } from "./components/ui/Primitives";
import { StatusBadge } from "./components/ui/StatusBadge";

type SectionId =
  | "overview"
  | "projects"
  | "brain"
  | "pipeline"
  | "agents"
  | "assets"
  | "calendar"
  | "analytics"
  | "browser"
  | "logs"
  | "settings";

const PRIMARY_NAV: { id: SectionId; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "projects", label: "Projects", icon: FolderOpen },
  { id: "brain", label: "Channel Brain", icon: Brain },
  { id: "pipeline", label: "Production Pipeline", icon: GitBranch },
  { id: "agents", label: "AI Agents", icon: Bot },
  { id: "assets", label: "Asset Library", icon: FolderKanban },
  { id: "calendar", label: "Publishing Calendar", icon: Calendar },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
];

const SYSTEM_NAV: { id: SectionId; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "browser", label: "Browser Sessions", icon: Globe },
  { id: "logs", label: "Execution Logs", icon: ScrollText },
  { id: "settings", label: "Settings", icon: SettingsIcon },
];

const ALL_NAV = [...PRIMARY_NAV, ...SYSTEM_NAV];

const PIPELINE_GROUPS: { title: string; stages: string[] }[] = [
  { title: "Research & Concept", stages: ["IDEA", "RESEARCHED"] },
  { title: "Script & Review", stages: ["SCRIPT_DRAFT", "SCRIPT_REVIEW", "SCRIPT_APPROVED"] },
  { title: "Assets & Flow", stages: ["ASSETS_READY", "FLOW_QUEUED", "CLIPS_GENERATED"] },
  { title: "Edit & QA", stages: ["QA_REVIEW", "EDITED", "HUMAN_REVIEW"] },
  { title: "Publish & Track", stages: ["SEO_READY", "UPLOAD_READY", "PUBLISHED", "ANALYTICS_MONITORING"] },
];

const AGENT_DIRECTORY = [
  { key: "research", role: "Research Agent", adapter: "research_browser_adapter", scope: "Permitted web URLs" },
  { key: "chatgpt", role: "Creative & Scriptwriter", adapter: "chatgpt_browser_adapter", scope: "chatgpt.com" },
  { key: "gemini", role: "Primary Script Reviewer", adapter: "gemini_browser_adapter", scope: "gemini.google.com" },
  { key: "claude", role: "Secondary Reviewer", adapter: "claude_browser_adapter", scope: "claude.ai" },
  { key: "google_flow", role: "Video Generation Agent", adapter: "google_flow_browser_adapter", scope: "flow.google.com" },
  { key: "youtube_studio", role: "Publishing & Analytics", adapter: "youtube_studio_browser_adapter", scope: "studio.youtube.com" },
];

const LS_SIDEBAR = "kivn_sidebar_collapsed";
const LS_RECENT = "kivn_recent_projects";

export default function App() {
  const [section, setSection] = useState<SectionId>("overview");
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return localStorage.getItem(LS_SIDEBAR) === "1"; } catch { return false; }
  });
  const [recentIds, setRecentIds] = useState<number[]>(() => {
    try { return JSON.parse(localStorage.getItem(LS_RECENT) || "[]"); } catch { return []; }
  });
  const [cmdOpen, setCmdOpen] = useState(false);
  const [quickOpen, setQuickOpen] = useState(false);
  const [activeProjectId, setActiveProjectId] = useState<number | null>(null);
  const [workspaceTabLabel, setWorkspaceTabLabel] = useState("Script");
  const [projectsTab, setProjectsTab] = useState<"deliverables" | "ideas" | "research">("deliverables");
  const [settingsTab, setSettingsTab] = useState<"channels" | "manual" | "kb" | "policy">("manual");
  const [loading, setLoading] = useState(true);
  const [toast, setToast] = useState<{ kind: "ok" | "warn" | "error" | "info"; msg: string } | null>(null);

  // Live backend state
  const [overview, setOverview] = useState<any>(null);
  const [browserStatus, setBrowserStatus] = useState<BrowserStatus | null>(null);
  const [sessions, setSessions] = useState<BrowserSession[]>([]);
  const [accounts, setAccounts] = useState<BrowserAccount[]>([]);
  const [channels, setChannels] = useState<any[]>([]);
  const [activeChannelId, setActiveChannelId] = useState<number | null>(() => {
    try {
      const saved = window.localStorage.getItem("kivn_active_channel_id");
      const n = saved ? Number(saved) : NaN;
      return Number.isInteger(n) && n > 0 ? n : null;
    } catch {
      return null;
    }
  });

  useEffect(() => {
    if (activeChannelId !== null) {
      try {
        window.localStorage.setItem("kivn_active_channel_id", String(activeChannelId));
      } catch { /* ignore */ }
    }
  }, [activeChannelId]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [ideas, setIdeas] = useState<any[]>([]);
  const [research, setResearch] = useState<any[]>([]);
  const [scripts, setScripts] = useState<any[]>([]);
  const [scenes, setScenes] = useState<any[]>([]);
  const [assets, setAssets] = useState<any[]>([]);
  const [clips, setClips] = useState<any[]>([]);
  const [editing, setEditing] = useState<any[]>([]);
  const [reviews, setReviews] = useState<any[]>([]);
  const [publishing, setPublishing] = useState<any[]>([]);
  const [analytics, setAnalytics] = useState<any[]>([]);
  const [knowledge, setKnowledge] = useState<any[]>([]);
  const [tasks, setTasks] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [settings, setSettings] = useState<Record<string, any>>({});
  const [resources, setResources] = useState<ResourceSnapshot | null>(null);

  // Forms
  const [newProjTitle, setNewProjTitle] = useState("");
  const [newProjFormat, setNewProjFormat] = useState("short");
  const [creatingProj, setCreatingProj] = useState(false);
  const [newChannelName, setNewChannelName] = useState("");
  const [newChannelNiche, setNewChannelNiche] = useState("");
  const [newChannelOwner, setNewChannelOwner] = useState("");
  const [editingChannelId, setEditingChannelId] = useState<number | null>(null);
  const [editChannelDraft, setEditChannelDraft] = useState<{
    name: string;
    handle: string;
    niche: string;
    description: string;
    brand_voice: string;
    owner_account_key: string;
  } | null>(null);
  const [confirmDeleteChannelId, setConfirmDeleteChannelId] = useState<number | null>(null);
  const [kbTitle, setKbTitle] = useState("");
  const [kbContent, setKbContent] = useState("");
  const [approvalReject, setApprovalReject] = useState<Record<number, string>>({});
  const [logFilter, setLogFilter] = useState<"ALL" | "INFO" | "WARNING" | "ERROR">("ALL");

  const notify = useCallback((kind: "ok" | "warn" | "error" | "info", msg: string) => {
    setToast({ kind, msg });
  }, []);

  // Auto-dismiss non-critical toasts
  useEffect(() => {
    if (!toast || toast.kind === "error" || toast.kind === "warn") return;
    const t = window.setTimeout(() => setToast(null), 4500);
    return () => window.clearTimeout(t);
  }, [toast]);

  // Persist sidebar state
  useEffect(() => {
    try { localStorage.setItem(LS_SIDEBAR, collapsed ? "1" : "0"); } catch { /* ignore */ }
  }, [collapsed]);

  // Global keyboard shortcut: Ctrl+K / Cmd+K
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      } else if (e.key === "Escape") {
        setQuickOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const loadAll = useCallback(async (silent = false) => {
    try {
      const [
        ov, bs, sess, acctList, chanList, proj, idList, resList, scList,
        sceneList, assetList, clipList, editList, revList, pubList, anList,
        kbList, taskList, logList, setList,
      ] = await Promise.all([
        apiGet<any>("/api/overview"),
        apiGet<BrowserStatus>("/api/browser/status"),
        apiGet<BrowserSession[]>("/api/browser/sessions"),
        apiGet<BrowserAccount[]>("/api/browser/accounts"),
        apiGet<any[]>("/api/channels"),
        apiGet<ProjectItem[]>("/api/projects"),
        apiGet<any[]>("/api/ideas"),
        apiGet<any[]>("/api/research"),
        apiGet<any[]>("/api/scripts"),
        apiGet<any[]>("/api/scenes"),
        apiGet<any[]>("/api/assets"),
        apiGet<any[]>("/api/clips"),
        apiGet<any[]>("/api/editing"),
        apiGet<any[]>("/api/reviews"),
        apiGet<any[]>("/api/publishing"),
        apiGet<any[]>("/api/analytics"),
        apiGet<any[]>("/api/knowledge"),
        apiGet<any[]>("/api/tasks"),
        apiGet<any[]>("/api/logs?limit=150"),
        apiGet<Record<string, any>>("/api/settings"),
      ]);
      setOverview(ov);
      setResources(ov.resources);
      setBrowserStatus(bs);
      setSessions(sess);
      setAccounts(acctList);
      setChannels(chanList);
      setActiveChannelId((prev) => {
        if (prev !== null && chanList.some((c: any) => c.id === prev)) return prev;
        return chanList[0]?.id ?? null;
      });
      setProjects(proj);
      setIdeas(idList);
      setResearch(resList);
      setScripts(scList);
      setScenes(sceneList);
      setAssets(assetList);
      setClips(clipList);
      setEditing(editList);
      setReviews(revList);
      setPublishing(pubList);
      setAnalytics(anList);
      setKnowledge(kbList);
      setTasks(taskList);
      setLogs(logList);
      setSettings(setList);
    } catch (err) {
      if (!silent) {
        notify("error", `Sync failed: ${err instanceof Error ? err.message : String(err)}`);
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void loadAll(false);
    const timer = window.setInterval(() => {
      if (!document.hidden) {
        void loadAll(true);
      }
    }, 6000);
    const onFocus = () => void loadAll(true);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [loadAll]);

  const activeProject = activeProjectId ? projects.find((p) => p.id === activeProjectId) ?? null : null;
  const awaitingApproval = projects.filter((p) => Boolean(p.requires_gate));
  const sessionsNeedingAction = sessions.filter((s) =>
    ["LOGIN_REQUIRED", "CHALLENGE_DETECTED", "LIMIT_REACHED", "ERROR"].includes(s.status)
  );
  const authenticatedCount = sessions.filter((s) => s.status === "AUTHENTICATED").length;
  const recentProjects = useMemo(
    () => recentIds.map((id) => projects.find((p) => p.id === id)).filter(Boolean) as ProjectItem[],
    [recentIds, projects]
  );

  // Real production task status counts
  const taskCounts = useMemo(() => {
    const c = { queued: 0, running: 0, waiting: 0, blocked: 0, failed: 0, completed: 0 };
    for (const t of tasks) {
      const s = t.status;
      if (s === "QUEUED") c.queued++;
      else if (s === "RUNNING") c.running++;
      else if (s === "PAUSED_FOR_HUMAN") c.waiting++;
      else if (s === "INTERRUPTED" || s === "CANCELLED") c.blocked++;
      else if (s === "FAILED") c.failed++;
      else if (s === "SUCCEEDED") c.completed++;
    }
    return c;
  }, [tasks]);

  const openProject = useCallback((projectId: number) => {
    setActiveProjectId(projectId);
    setWorkspaceTabLabel("Script");
    setSection("projects");
    setRecentIds((prev) => {
      const next = [projectId, ...prev.filter((id) => id !== projectId)].slice(0, 5);
      try { localStorage.setItem(LS_RECENT, JSON.stringify(next)); } catch { /* ignore */ }
      return next;
    });
  }, []);

  const navigate = useCallback((target: SectionId) => {
    setSection(target);
    if (target !== "projects") setActiveProjectId(null);
    setQuickOpen(false);
  }, []);

  const commandItems = useMemo<CommandItem[]>(() => {
    const navCmds: CommandItem[] = ALL_NAV.map((n) => ({
      id: `nav-${n.id}`,
      label: n.label,
      group: "Navigation",
      action: () => navigate(n.id),
    }));
    const projCmds: CommandItem[] = projects.map((p) => ({
      id: `proj-${p.id}`,
      label: p.title,
      group: "Projects",
      hint: p.stage,
      action: () => openProject(p.id),
    }));
    const acctCmds: CommandItem[] = accounts.map((a) => ({
      id: `acct-${a.account_key}`,
      label: `Profile: ${a.display_name}`,
      group: "Browser Profiles",
      hint: `${a.allowed_services.length} allowed`,
      action: () => navigate("browser"),
    }));
    const quickCmds: CommandItem[] = [
      { id: "act-manual", label: "Open Operations Manual / How-to Guide", group: "Help", action: () => { setSettingsTab("manual"); navigate("settings"); } },
      { id: "act-new-acct", label: "Create New Isolated Chromium Profile", group: "Action", action: () => navigate("browser") },
      { id: "act-new-channel", label: "Create Fresh Channel", group: "Action", action: () => { setSettingsTab("channels"); navigate("settings"); } },
      { id: "act-verify-all", label: "Verify All Browser Sessions", group: "Action", action: () => { navigate("browser"); void apiSend("/api/browser/check-all", "POST").then(() => loadAll(true)); } },
      { id: "act-sync", label: "Sync Workspace State", group: "Action", action: () => void loadAll() },
    ];
    return [...quickCmds, ...navCmds, ...projCmds, ...acctCmds];
  }, [accounts, loadAll, navigate, openProject, projects]);

  const handleCreateProject = async () => {
    if (!newProjTitle.trim() || creatingProj) return;
    setCreatingProj(true);
    try {
      const created = await apiSend<ProjectItem>("/api/projects", "POST", {
        channel_id: activeChannelId,
        title: newProjTitle.trim(),
        format: newProjFormat,
        target_duration_sec: newProjFormat === "short" ? 45 : 480,
      });
      setNewProjTitle("");
      notify("ok", `Created project '${created.title}'.`);
      await loadAll();
      openProject(created.id);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    } finally {
      setCreatingProj(false);
    }
  };

  const handleCreateChannel = async () => {
    if (!newChannelName.trim() || !newChannelNiche.trim()) {
      notify("warn", "Enter both Channel Name and Niche.");
      return;
    }
    try {
      const ch = await apiSend<any>("/api/channels", "POST", {
        name: newChannelName.trim(),
        niche: newChannelNiche.trim(),
        owner_account_key: newChannelOwner || null,
      });
      setNewChannelName(""); setNewChannelNiche(""); setNewChannelOwner("");
      setActiveChannelId(ch.id);
      notify("ok", `Created fresh channel '${ch.name}' (storage/channels/${ch.slug}/).`);
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleSaveChannelEdit = async (channelId: number) => {
    if (!editChannelDraft || !editChannelDraft.name.trim() || !editChannelDraft.niche.trim()) {
      notify("warn", "Channel Name and Niche are required.");
      return;
    }
    try {
      const updated = await apiSend<any>(`/api/channels/${channelId}`, "PUT", editChannelDraft);
      setEditingChannelId(null);
      setEditChannelDraft(null);
      notify("ok", `Updated channel '${updated.name}'.`);
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleDeleteChannel = async (ch: any) => {
    try {
      await apiSend(`/api/channels/${ch.id}`, "DELETE");
      setConfirmDeleteChannelId(null);
      if (activeChannelId === ch.id) {
        const remaining = channels.find((c) => c.id !== ch.id);
        setActiveChannelId(remaining ? remaining.id : null);
      }
      notify("info", `Deleted channel '${ch.name}' from database (files in storage/channels/${ch.slug}/ preserved).`);
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleAddKb = async () => {
    if (!kbTitle.trim()) return;
    try {
      await apiSend("/api/knowledge", "POST", {
        channel_id: activeChannelId,
        category: "guidelines",
        title: kbTitle.trim(),
        content: kbContent.trim(),
        kind: "rule",
      });
      setKbTitle(""); setKbContent("");
      notify("ok", "Saved rule to Channel Knowledge Base.");
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleRetryTask = async (taskId: number) => {
    try {
      await apiSend(`/api/tasks/${taskId}/retry`, "POST");
      notify("ok", `Task #${taskId} queued for retry/resume.`);
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const handleQuickApprove = async (p: ProjectItem) => {
    if (!p.allowed_next) return;
    try {
      if (p.requires_gate) {
        await apiSend(`/api/projects/${p.id}/approve`, "POST", {
          to_stage: p.allowed_next,
          notes: `Approved from Approval Centre at ${p.stage}.`,
        });
      }
      await apiSend(`/api/projects/${p.id}/advance`, "POST", { target_stage: p.allowed_next });
      notify("ok", `Approved '${p.title}' → ${p.allowed_next}`);
      await loadAll();
    } catch (err) {
      notify("warn", err instanceof Error ? err.message : String(err));
    }
  };

  const handleQuickReject = async (p: ProjectItem) => {
    const reason = (approvalReject[p.id] || "").trim();
    const target = p.allowed_reject_to[0];
    if (!reason || !target) {
      notify("warn", "Enter revision instructions before rejecting.");
      return;
    }
    try {
      await apiSend(`/api/projects/${p.id}/reject`, "POST", { return_to_stage: target, reason });
      setApprovalReject((prev) => ({ ...prev, [p.id]: "" }));
      notify("info", `Returned '${p.title}' to ${target}.`);
      await loadAll();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : String(err));
    }
  };

  const currentNavLabel = ALL_NAV.find((n) => n.id === section)?.label ?? "Overview";
  const filteredLogs = logFilter === "ALL" ? logs : logs.filter((l) => l.level === logFilter);

  return (
    <div className="shell">
      <aside className={`sidebar ${collapsed ? "collapsed" : ""}`} aria-label="Studio navigation">
        <div className="sidebar-brand">
          <div className="brand-mark">
            <span className="brand-square">K</span>
            {!collapsed && (
              <div className="brand-text">
                <strong>Kivn Studio</strong>
                <span>Obsidian Workstation</span>
              </div>
            )}
          </div>
          <button
            className="icon-btn"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
        </div>

        {!collapsed && channels.length > 0 && (
          <div className="sidebar-channel">
            <select
              aria-label="Active channel"
              className="input"
              style={{ fontSize: 12, padding: "4px 7px" }}
              value={activeChannelId ?? ""}
              onChange={(e) => setActiveChannelId(Number(e.target.value))}
            >
              {channels.map((ch) => (
                <option key={ch.id} value={ch.id}>{ch.name}</option>
              ))}
            </select>
          </div>
        )}

        <nav className="sidebar-nav">
          {!collapsed && <div className="nav-section-label">Production</div>}
          {PRIMARY_NAV.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={`nav-item ${section === id ? "active" : ""}`}
              aria-current={section === id ? "page" : undefined}
              title={collapsed ? label : undefined}
              onClick={() => navigate(id)}
            >
              <Icon size={15} strokeWidth={1.7} />
              {!collapsed && <span>{label}</span>}
              {!collapsed && id === "overview" && awaitingApproval.length > 0 && (
                <span className="nav-count">{awaitingApproval.length}</span>
              )}
            </button>
          ))}

          {!collapsed && recentProjects.length > 0 && (
            <>
              <div className="nav-section-label">Recent</div>
              {recentProjects.map((rp) => (
                <button
                  key={rp.id}
                  className="nav-recent-item"
                  title={rp.title}
                  onClick={() => openProject(rp.id)}
                >
                  <Clock size={12} />
                  <span>{rp.title}</span>
                </button>
              ))}
            </>
          )}

          {!collapsed && <div className="nav-section-label">System</div>}
          {SYSTEM_NAV.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={`nav-item ${section === id ? "active" : ""}`}
              aria-current={section === id ? "page" : undefined}
              title={collapsed ? label : undefined}
              onClick={() => navigate(id)}
            >
              <Icon size={15} strokeWidth={1.7} />
              {!collapsed && <span>{label}</span>}
              {!collapsed && id === "browser" && sessionsNeedingAction.length > 0 && (
                <span className="nav-count">{sessionsNeedingAction.length}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <span className={`dot ${browserStatus?.running ? "ok" : "idle"}`} />
          {!collapsed && (
            <span>{browserStatus?.running ? `Profile: ${browserStatus.active_account_key}` : "Browser idle"}</span>
          )}
        </div>
      </aside>

      <div className={`workspace-col ${collapsed ? "collapsed" : ""}`}>
        <header className="topbar">
          <div className="breadcrumbs" aria-label="Breadcrumb">
            <button className="crumb-btn" onClick={() => navigate("overview")}>Kivn Studio</button>
            <span className="crumb-sep">/</span>
            <button className="crumb-btn" onClick={() => navigate(section)}>{currentNavLabel}</button>
            {activeProject && (
              <>
                <span className="crumb-sep">/</span>
                <span className="crumb-current">{activeProject.title}</span>
                <span className="crumb-sep">/</span>
                <span className="muted">{workspaceTabLabel}</span>
              </>
            )}
          </div>

          <div className="topbar-right">
            <button
              className="btn ghost sm"
              title="Stop any slow running Gemini / ChatGPT / Claude browser task immediately"
              onClick={async () => {
                try {
                  const res = await apiSend<any>("/api/intelligence/browser-run/stop", "POST");
                  notify("warn", res?.running ? `Stopping ${res.service_key || "AI"} run...` : "Stop signal sent (no active browser run reported).");
                } catch (err) {
                  notify("error", err instanceof Error ? err.message : String(err));
                }
              }}
            >
              <Square size={11} /> Stop AI Run
            </button>
            <button className="cmd-trigger" onClick={() => setCmdOpen(true)} aria-label="Search commands">
              <Search size={13} />
              <span>Search…</span>
              <span className="kbd">Ctrl+K</span>
            </button>

            <div className="menu-wrap">
              <button className="btn primary sm" onClick={() => setQuickOpen((o) => !o)}>
                <Plus size={13} /> New
              </button>
              {quickOpen && (
                <div className="menu-pop" role="menu">
                  <button className="menu-item" onClick={() => { setProjectsTab("deliverables"); navigate("projects"); }}>
                    <FolderOpen size={13} /> New Deliverable Project
                  </button>
                  <button className="menu-item" onClick={() => { setProjectsTab("research"); navigate("projects"); }}>
                    <Search size={13} /> New Research Brief
                  </button>
                  <button className="menu-item" onClick={() => navigate("browser")}>
                    <Globe size={13} /> New Chromium Profile
                  </button>
                  <button className="menu-item" onClick={() => { setSettingsTab("channels"); navigate("settings"); }}>
                    <Plus size={13} /> New Channel
                  </button>
                  <button className="menu-item" onClick={() => { setSettingsTab("manual"); navigate("settings"); }}>
                    <BookOpen size={13} /> Operations Manual
                  </button>
                </div>
              )}
            </div>

            <button className="btn sm" onClick={() => void loadAll()} aria-label="Sync workspace">
              <RefreshCw size={12} />
            </button>
          </div>
        </header>

        <main className="page-body">
          {loading ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="skeleton" style={{ height: 54 }} />
              <div className="grid-4">
                {[1, 2, 3, 4].map((k) => <div key={k} className="skeleton" style={{ height: 92 }} />)}
              </div>
              <div className="skeleton" style={{ height: 180 }} />
            </div>
          ) : null}

          {/* ===================== OVERVIEW ===================== */}
          {!loading && section === "overview" && overview && (
            <>
              <PageHeader
                title="Production Overview"
                subtitle="Deliverable status, approval queue, agent telemetry, and browser health."
                actions={
                  <>
                    <button className="btn sm" onClick={() => { setSettingsTab("manual"); navigate("settings"); }}>
                      <BookOpen size={13} /> Manual
                    </button>
                    <button className="btn sm" onClick={() => navigate("browser")}>
                      Browser Sessions ({authenticatedCount}/{sessions.length})
                    </button>
                  </>
                }
              />

              {sessionsNeedingAction.length > 0 && (
                <div className="banner warn">
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <AlertTriangle size={15} />
                    <span>
                      <strong>{sessionsNeedingAction.length} browser session{sessionsNeedingAction.length === 1 ? "" : "s"} require attention:</strong>{" "}
                      {sessionsNeedingAction.map((s) => s.display_name).join(", ")}.
                    </span>
                  </div>
                  <button className="btn sm" onClick={() => navigate("browser")}>Open Browser Sessions</button>
                </div>
              )}

              <div className="grid-4">
                <StatCard label="Awaiting Approval" value={awaitingApproval.length} tone={awaitingApproval.length ? "warn" : undefined} meta="Gate-blocked" />
                <StatCard label="In Production" value={overview.metrics.videos_in_production} meta="Active pipeline stages" />
                <StatCard label="Ready to Publish" value={overview.metrics.videos_ready_for_publishing} tone="accent" meta="SEO / Private Draft" />
                <StatCard label="Published" value={overview.metrics.published_videos} tone="ok" meta="Live deliverables" />
              </div>

              <div className="grid-overview-main">
                <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div className="panel-hero">
                    <div className="panel-header">
                      <h3>Approval Centre</h3>
                      <StatusBadge
                        status={awaitingApproval.length ? "WAITING_FOR_APPROVAL" : "COMPLETED"}
                        label={`${awaitingApproval.length} waiting`}
                      />
                    </div>
                    {awaitingApproval.length === 0 ? (
                      <EmptyState message="All approval gates are clear." />
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                        {awaitingApproval.map((p) => (
                          <ApprovalCard
                            key={p.id}
                            project={p}
                            rejectValue={approvalReject[p.id] || ""}
                            onRejectChange={(val) => setApprovalReject((prev) => ({ ...prev, [p.id]: val }))}
                            onApprove={() => void handleQuickApprove(p)}
                            onReject={() => void handleQuickReject(p)}
                            onOpen={() => openProject(p.id)}
                          />
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="panel">
                    <div className="panel-header">
                      <h3>Active Projects ({projects.length})</h3>
                      <button className="btn ghost sm" onClick={() => navigate("projects")}>View all</button>
                    </div>
                    {projects.length === 0 ? (
                      <EmptyState message="No projects created yet." />
                    ) : (
                      <div className="grid-2">
                        {projects.slice(0, 4).map((p) => (
                          <ProjectCard key={p.id} project={p} onOpen={openProject} />
                        ))}
                      </div>
                    )}
                  </div>
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <ProgressCard title="Task Queue Breakdown" counts={taskCounts} />
                  <SystemStatusCard
                    resources={resources}
                    browserRunning={Boolean(browserStatus?.running)}
                    activeAccount={browserStatus?.active_account_key}
                    action={
                      <div className="btn-row">
                        {browserStatus?.running && (
                          <button
                            className="btn ghost sm"
                            onClick={async () => {
                              const res = await apiSend<{ ram_before_percent: number; ram_after_percent: number }>("/api/browser/free-ram", "POST");
                              notify("ok", `Closed browser (logins saved). RAM ${res.ram_before_percent}% → ${res.ram_after_percent}%.`);
                              await loadAll();
                            }}
                          >
                            Free RAM
                          </button>
                        )}
                        <button className="btn ghost sm" onClick={() => navigate("browser")}>Manage</button>
                      </div>
                    }
                  />
                  <div className="panel">
                    <div className="panel-header">
                      <h3>Recent Logs</h3>
                      <button className="btn ghost sm" onClick={() => navigate("logs")}>All logs</button>
                    </div>
                    {logs.slice(0, 5).map((l) => (
                      <div key={l.id} style={{ padding: "6px 0", borderBottom: "1px solid var(--border-subtle)", fontSize: 12 }}>
                        <div className="btn-row" style={{ marginBottom: 2 }}>
                          <StatusBadge status={l.level} />
                          <span className="mono muted">{l.adapter}</span>
                        </div>
                        <div className="secondary">{l.message}</div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </>
          )}

          {/* ===================== PROJECTS ===================== */}
          {!loading && section === "projects" && activeProject && (
            <ProjectWorkspace
              project={activeProject}
              channelId={activeChannelId}
              channels={channels}
              sessions={sessions}
              research={research}
              scripts={scripts}
              ideas={ideas}
              scenes={scenes}
              assets={assets}
              clips={clips}
              editing={editing}
              reviews={reviews}
              publishing={publishing}
              logs={logs}
              onTabChange={setWorkspaceTabLabel}
              onBack={() => setActiveProjectId(null)}
              onRefresh={loadAll}
              onNotice={notify}
            />
          )}

          {!loading && section === "projects" && !activeProject && (
            <>
              <PageHeader
                title="Projects"
                subtitle="Deliverable-centric workspaces covering research, script, visual assets, production, QA, publishing, and history."
              />

              <div className="tab-bar" role="tablist">
                <button className={`tab-btn ${projectsTab === "deliverables" ? "active" : ""}`} onClick={() => setProjectsTab("deliverables")}>
                  Deliverables ({projects.length})
                </button>
                <button className={`tab-btn ${projectsTab === "ideas" ? "active" : ""}`} onClick={() => setProjectsTab("ideas")}>
                  Ideas & Creative Direction ({ideas.length})
                </button>
                <button className={`tab-btn ${projectsTab === "research" ? "active" : ""}`} onClick={() => setProjectsTab("research")}>
                  Research Briefs ({research.length})
                </button>
              </div>

              {projectsTab === "deliverables" && (
                <>
                  <div className="panel">
                    <div className="btn-row">
                      <input
                        className="input"
                        style={{ maxWidth: 380 }}
                        placeholder="New project deliverable title..."
                        value={newProjTitle}
                        onChange={(e) => setNewProjTitle(e.target.value)}
                      />
                      <select className="input" style={{ width: 150 }} value={newProjFormat} onChange={(e) => setNewProjFormat(e.target.value)}>
                        <option value="short">YouTube Short</option>
                        <option value="long">Long Video</option>
                      </select>
                      <button className="btn primary" disabled={creatingProj || !newProjTitle.trim()} onClick={() => void handleCreateProject()}>
                        <Plus size={13} /> {creatingProj ? "Creating..." : "Create Project"}
                      </button>
                    </div>
                  </div>
                  {projects.length === 0 ? (
                    <EmptyState message="No projects yet." />
                  ) : (
                    <div className="grid-3">
                      {projects.map((p) => <ProjectCard key={p.id} project={p} onOpen={openProject} />)}
                    </div>
                  )}
                </>
              )}

              {projectsTab === "ideas" && (
                <IdeasCreativePanel channelId={activeChannelId} ideas={ideas} onRefresh={loadAll} onNotice={notify} onOpenProject={openProject} />
              )}

              {projectsTab === "research" && (
                <ResearchPanel channelId={activeChannelId} projects={projects} research={research} onRefresh={loadAll} onNotice={notify} />
              )}
            </>
          )}

          {/* ===================== PIPELINE ===================== */}
          {!loading && section === "pipeline" && (
            <>
              <PageHeader
                title="Production Pipeline"
                subtitle="15-stage server-enforced workflow. Amber chips mark mandatory human approval gates."
              />
              <div className="panel">
                <div className="stage-strip">
                  {(overview?.workflow_stages || []).map((st: string) => (
                    <span
                      key={st}
                      className={`stage-chip ${
                        ["SCRIPT_REVIEW", "ASSETS_READY", "HUMAN_REVIEW", "SEO_READY", "UPLOAD_READY"].includes(st) ? "gated" : ""
                      }`}
                    >
                      {st}
                    </span>
                  ))}
                </div>
              </div>
              <div className="pipeline-cols">
                {PIPELINE_GROUPS.map((group) => {
                  const items = projects.filter((p) => group.stages.includes(p.stage));
                  return (
                    <div key={group.title} className="pipeline-col">
                      <div className="pipeline-col-head">
                        <span>{group.title}</span>
                        <span className="tabular">{items.length}</span>
                      </div>
                      {items.length === 0 ? (
                        <div className="muted" style={{ fontSize: 12, padding: "8px 4px" }}>No items</div>
                      ) : (
                        items.map((p) => (
                          <div key={p.id} className="pipeline-item" onClick={() => openProject(p.id)}>
                            <strong style={{ fontSize: 12.5 }}>{p.title}</strong>
                            <div className="btn-row">
                              <StatusBadge status={p.stage} />
                              <span className="muted tabular" style={{ fontSize: 11 }}>{p.format}</span>
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  );
                })}
              </div>
            </>
          )}

          {/* ===================== AI AGENTS ===================== */}
          {!loading && section === "agents" && (
            <>
              <PageHeader
                title="AI Agents"
                subtitle="Browser-first agent roles executing through your authenticated subscriptions."
              />
              <div className="grid-3">
                {AGENT_DIRECTORY.map((agent) => {
                  const sess = sessions.find((s) => s.service_key === agent.key);
                  const latestTask = tasks.find((t) => t.adapter === agent.adapter);
                  return (
                    <AgentCard
                      key={agent.key}
                      role={agent.role}
                      adapter={agent.adapter}
                      scope={agent.scope}
                      accountName={sess?.routed_account_name}
                      sessionStatus={sess?.status ?? "UNKNOWN"}
                      latestTask={latestTask}
                      onRetry={(id) => void handleRetryTask(id)}
                    />
                  );
                })}
              </div>
              <div className="panel">
                <div className="panel-header"><h3>Execution History ({tasks.length})</h3></div>
                {tasks.length === 0 ? (
                  <EmptyState message="No agent tasks recorded yet." />
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>ID</th><th>Role</th><th>Task</th><th>Status</th><th>Detail</th><th>Action</th></tr></thead>
                      <tbody>
                        {tasks.map((t) => (
                          <tr key={t.id}>
                            <td className="tabular">#{t.id}</td>
                            <td>{t.agent_role}</td>
                            <td className="mono">{t.task_type}</td>
                            <td><StatusBadge status={t.status} /></td>
                            <td className="muted">{t.error_message || t.pause_reason || "—"}</td>
                            <td>
                              {["FAILED", "INTERRUPTED", "PAUSED_FOR_HUMAN", "CANCELLED"].includes(t.status) && (
                                <button className="btn sm" onClick={() => void handleRetryTask(t.id)}>Retry</button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}

          {/* ===================== ASSET LIBRARY ===================== */}
          {!loading && section === "assets" && (
            <>
              <PageHeader
                title="Asset Library"
                subtitle="Reusable character profiles, visual references, and planned scenes stored on disk (0700)."
              />
              <AssetsLibraryPanel
                channelId={activeChannelId}
                channels={channels}
                assets={assets}
                onRefresh={loadAll}
                onNotice={notify}
              />
              <div className="panel">
                <div className="panel-header"><h3>Planned Scenes ({scenes.length})</h3></div>
                {scenes.length === 0 ? (
                  <EmptyState message="No scenes planned yet." />
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Project</th><th>#</th><th>Duration</th><th>Subject</th><th>Camera</th><th>Status</th></tr></thead>
                      <tbody>
                        {scenes.map((sc) => (
                          <tr key={sc.id}>
                            <td className="tabular">#{sc.project_id}</td>
                            <td className="tabular">{sc.scene_number}</td>
                            <td className="tabular">{sc.duration_sec}s</td>
                            <td>{sc.subject}</td>
                            <td className="muted">{sc.camera_angle}</td>
                            <td><StatusBadge status={sc.status} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}

          {/* ===================== PUBLISHING CALENDAR ===================== */}
          {!loading && section === "calendar" && (
            <>
              <PageHeader
                title="Publishing Calendar"
                subtitle="Weekly, monthly, and yearly content schedule, batch planning, and private-first publishing queue."
              />
              <ContentCalendarPanel
                channels={channels}
                activeChannelId={activeChannelId}
                onOpenProject={openProject}
                onRefresh={loadAll}
                onNotice={notify}
              />
              <div className="banner warn">
                <span>Public publishing is locked server-side until a human signs <strong>public_publish_approval</strong>.</span>
              </div>
              {publishing.length === 0 ? (
                <EmptyState message="No publishing records prepared yet." />
              ) : (
                <div className="grid-2">
                  {publishing.map((pb) => <PublishingCard key={pb.id} item={pb} />)}
                </div>
              )}
            </>
          )}

          {/* ===================== CHANNEL BRAIN ===================== */}
          {!loading && section === "brain" && (
            <>
              <PageHeader
                title="Channel Brain"
                subtitle="Strictly channel-scoped Bible, Visual Kit, Domain Library, Voice & Music Kits, Memory, and Research Importer."
              />
              <ChannelBrainPanel channelId={activeChannelId} onRefresh={loadAll} onNotice={notify} />
            </>
          )}

          {/* ===================== ANALYTICS ===================== */}
          {!loading && section === "analytics" && (
            <>
              <PageHeader
                title="Analytics & Learning Loop"
                subtitle="Strictly channel-scoped YouTube Studio metrics & Learning Loop. Zero fabricated numbers."
              />
              <AnalyticsPanel
                channelId={activeChannelId}
                projects={activeChannelId ? projects.filter((p) => p.channel_id === activeChannelId) : projects}
                onRefresh={loadAll}
                onNotice={notify}
              />
            </>
          )}

          {/* ===================== BROWSER SESSIONS ===================== */}
          {!loading && section === "browser" && (
            <>
              <PageHeader
                title="Browser Sessions"
                subtitle="Isolated persistent Chromium profiles, site allowlists (HTTP 403 enforced), and session verification."
                actions={
                  <button className="btn sm" onClick={() => { setSettingsTab("manual"); navigate("settings"); }}>
                    <BookOpen size={13} /> How to Create Profiles & Allowlists
                  </button>
                }
              />
              <AccountsPanel accounts={accounts} browserStatus={browserStatus} onRefresh={loadAll} onNotice={notify} />
              <BrowserSessionsPanel browserStatus={browserStatus} sessions={sessions} onRefresh={loadAll} onNotice={notify} />
            </>
          )}

          {/* ===================== EXECUTION LOGS ===================== */}
          {!loading && section === "logs" && (
            <>
              <PageHeader
                title="Execution Logs"
                subtitle="Transparent audit trail across workflow transitions, account routing, and browser sessions."
                actions={
                  <select className="input" style={{ width: 130 }} value={logFilter} onChange={(e) => setLogFilter(e.target.value as any)}>
                    <option value="ALL">All levels</option>
                    <option value="INFO">INFO</option>
                    <option value="WARNING">WARNING</option>
                    <option value="ERROR">ERROR</option>
                  </select>
                }
              />
              <div className="panel">
                {filteredLogs.length === 0 ? (
                  <EmptyState message="No logs match the selected level." />
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Time</th><th>Level</th><th>Adapter</th><th>Message</th></tr></thead>
                      <tbody>
                        {filteredLogs.map((l) => (
                          <tr key={l.id}>
                            <td className="muted tabular" style={{ whiteSpace: "nowrap" }}>
                              {l.created_at ? new Date(l.created_at).toLocaleTimeString() : "—"}
                            </td>
                            <td><StatusBadge status={l.level} /></td>
                            <td className="mono">{l.adapter}</td>
                            <td>{l.message}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}

          {/* ===================== SETTINGS ===================== */}
          {!loading && section === "settings" && (
            <>
              <PageHeader
                title="Settings & Manual"
                subtitle="Operations manual, fresh channel creation, knowledge base rules, and execution policy."
              />

              <div className="tab-bar" role="tablist">
                <button className={`tab-btn ${settingsTab === "manual" ? "active" : ""}`} onClick={() => setSettingsTab("manual")}>
                  Operations Manual
                </button>
                <button className={`tab-btn ${settingsTab === "channels" ? "active" : ""}`} onClick={() => setSettingsTab("channels")}>
                  Channels ({channels.length})
                </button>
                <button className={`tab-btn ${settingsTab === "kb" ? "active" : ""}`} onClick={() => setSettingsTab("kb")}>
                  Knowledge Base ({knowledge.length})
                </button>
                <button className={`tab-btn ${settingsTab === "policy" ? "active" : ""}`} onClick={() => setSettingsTab("policy")}>
                  Execution Policy
                </button>
              </div>

              {settingsTab === "manual" && <UserGuidePanel />}

              {settingsTab === "channels" && (
                <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  <div className="panel">
                    <div className="panel-header"><h3>Your Channels ({channels.length})</h3></div>
                    {channels.length === 0 ? (
                      <EmptyState message="No channels configured yet. Create your first channel below." />
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                        {channels.map((ch) => {
                          const isEditing = editingChannelId === ch.id && editChannelDraft;
                          const isConfirming = confirmDeleteChannelId === ch.id;
                          return (
                            <div key={ch.id} className="session-card">
                              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10, flexWrap: "wrap" }}>
                                <div>
                                  <strong style={{ fontSize: 14, color: "var(--ivory)" }}>{ch.name}</strong>
                                  <div className="mono muted" style={{ fontSize: 11 }}>
                                    slug: {ch.slug}{ch.handle ? ` • ${ch.handle}` : ""} • {ch.project_count ?? 0} project(s) • {ch.idea_count ?? 0} idea(s)
                                  </div>
                                  <div className="secondary" style={{ fontSize: 12, marginTop: 3 }}>
                                    Niche: {ch.niche}
                                  </div>
                                  <div style={{ fontSize: 12, marginTop: 4, color: ch.owner_account_key ? "var(--ice-blue)" : "var(--warning)" }}>
                                    Linked YT Account:{" "}
                                    <strong>{ch.owner_account_name ? `${ch.owner_account_name} (${ch.owner_account_key})` : "Not linked yet"}</strong>
                                  </div>
                                </div>
                                <div className="btn-row">
                                  {activeChannelId === ch.id && <span className="badge ok">Active</span>}
                                  {ch.owner_account_key && (
                                    <button
                                      className="btn sm"
                                      onClick={async () => {
                                        try {
                                          await apiSend(`/api/channels/${ch.id}/open-studio`, "POST");
                                          notify("info", `Opened YouTube Studio strictly via ${ch.owner_account_name} (${ch.owner_account_key}).`);
                                          await loadAll();
                                        } catch (err) {
                                          notify("error", err instanceof Error ? err.message : String(err));
                                        }
                                      }}
                                    >
                                      Open Studio
                                    </button>
                                  )}
                                  <button
                                    className="btn sm"
                                    onClick={() => {
                                      if (isEditing) {
                                        setEditingChannelId(null);
                                        setEditChannelDraft(null);
                                      } else {
                                        setEditingChannelId(ch.id);
                                        setEditChannelDraft({
                                          name: ch.name || "",
                                          handle: ch.handle || "",
                                          niche: ch.niche || "",
                                          description: ch.description || "",
                                          brand_voice: ch.brand_voice || "",
                                          owner_account_key: ch.owner_account_key || "",
                                        });
                                        setConfirmDeleteChannelId(null);
                                      }
                                    }}
                                  >
                                    {isEditing ? "Cancel" : "Edit"}
                                  </button>
                                  {!isConfirming ? (
                                    <button
                                      className="btn danger sm"
                                      onClick={() => setConfirmDeleteChannelId(ch.id)}
                                    >
                                      Delete
                                    </button>
                                  ) : (
                                    <>
                                      <button className="btn danger sm" onClick={() => void handleDeleteChannel(ch)}>
                                        Confirm Delete ({ch.project_count ?? 0} proj)
                                      </button>
                                      <button className="btn sm" onClick={() => setConfirmDeleteChannelId(null)}>
                                        Keep
                                      </button>
                                    </>
                                  )}
                                </div>
                              </div>

                              {isConfirming && (
                                <div className="banner warn">
                                  <span>
                                    Deletes <strong>{ch.name}</strong> and its database records ({ch.project_count ?? 0} project(s), {ch.idea_count ?? 0} idea(s)). Files on disk in <span className="mono">storage/channels/{ch.slug}/</span> are preserved.
                                  </span>
                                </div>
                              )}

                              {isEditing && (
                                <div style={{ display: "flex", flexDirection: "column", gap: 8, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
                                  <div className="form-grid" style={{ marginBottom: 0 }}>
                                    <input className="input" placeholder="Channel name" value={editChannelDraft.name} onChange={(e) => setEditChannelDraft({ ...editChannelDraft, name: e.target.value })} />
                                    <input className="input" placeholder="@handle (optional)" value={editChannelDraft.handle} onChange={(e) => setEditChannelDraft({ ...editChannelDraft, handle: e.target.value })} />
                                    <input className="input" placeholder="Niche" value={editChannelDraft.niche} onChange={(e) => setEditChannelDraft({ ...editChannelDraft, niche: e.target.value })} />
                                    <select
                                      className="input"
                                      value={editChannelDraft.owner_account_key}
                                      onChange={(e) => setEditChannelDraft({ ...editChannelDraft, owner_account_key: e.target.value })}
                                    >
                                      <option value="">No linked YT account</option>
                                      {accounts
                                        .filter((a) => a.allowed_services.includes("youtube_studio"))
                                        .map((a) => (
                                          <option key={a.account_key} value={a.account_key}>
                                            {a.display_name} ({a.account_key})
                                          </option>
                                        ))}
                                    </select>
                                  </div>
                                  <input className="input" placeholder="Brand voice / tone" value={editChannelDraft.brand_voice} onChange={(e) => setEditChannelDraft({ ...editChannelDraft, brand_voice: e.target.value })} />
                                  <textarea className="input" rows={2} placeholder="Description" value={editChannelDraft.description} onChange={(e) => setEditChannelDraft({ ...editChannelDraft, description: e.target.value })} />
                                  <div className="btn-row">
                                    <button className="btn primary sm" onClick={() => void handleSaveChannelEdit(ch.id)}>Save Changes</button>
                                    <button className="btn sm" onClick={() => { setEditingChannelId(null); setEditChannelDraft(null); }}>Cancel</button>
                                  </div>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  <div className="panel">
                    <div className="panel-header"><h3>Create Fresh New Channel</h3></div>
                    <div className="form-grid">
                      <input className="input" placeholder="Channel name (e.g. Mobility Daily)" value={newChannelName} onChange={(e) => setNewChannelName(e.target.value)} />
                      <input className="input" placeholder="Niche (e.g. Beginner desk mobility)" value={newChannelNiche} onChange={(e) => setNewChannelNiche(e.target.value)} />
                      <select className="input" value={newChannelOwner} onChange={(e) => setNewChannelOwner(e.target.value)}>
                        <option value="">Link YT Account (optional)</option>
                        {accounts
                          .filter((a) => a.allowed_services.includes("youtube_studio"))
                          .map((a) => (
                            <option key={a.account_key} value={a.account_key}>
                              {a.display_name} ({a.account_key})
                            </option>
                          ))}
                      </select>
                    </div>
                    <button className="btn primary" onClick={() => void handleCreateChannel()}>
                      <Plus size={13} /> Create Fresh Channel
                    </button>
                  </div>

                  <ChannelIdentityPanel />
                </div>
              )}

              {settingsTab === "kb" && (
                <div className="panel">
                  <div className="panel-header"><h3>Channel Knowledge Base ({knowledge.length})</h3></div>
                  <div className="form-grid">
                    <input className="input" placeholder="Rule title..." value={kbTitle} onChange={(e) => setKbTitle(e.target.value)} />
                    <input className="input" placeholder="Instruction or constraint..." value={kbContent} onChange={(e) => setKbContent(e.target.value)} />
                  </div>
                  <button className="btn sm" style={{ marginBottom: 12 }} onClick={() => void handleAddKb()}>
                    <Plus size={12} /> Add Rule
                  </button>
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Category</th><th>Kind</th><th>Title</th><th>Content</th></tr></thead>
                      <tbody>
                        {knowledge.map((k) => (
                          <tr key={k.id}>
                            <td>{k.category}</td>
                            <td><StatusBadge status="QUEUED" label={k.kind} /></td>
                            <td><strong>{k.title}</strong></td>
                            <td className="muted">{k.content}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {settingsTab === "policy" && (
                <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                  <div className="panel">
                    <div className="panel-header"><h3>Downloads Watcher &amp; Inbox Routing</h3></div>
                    <div className="form-grid" style={{ marginBottom: 8 }}>
                      <input
                        className="input"
                        placeholder="Watched Downloads folder path"
                        defaultValue={settings?.downloads_watch?.value?.folder_path ?? ""}
                        id="dl-watch-folder-input"
                      />
                      <select
                        className="input"
                        defaultValue={String(settings?.downloads_watch?.value?.enabled ?? true)}
                        id="dl-watch-enabled-select"
                      >
                        <option value="true">Watcher Enabled</option>
                        <option value="false">Watcher Disabled</option>
                      </select>
                    </div>
                    <div className="btn-row">
                      <button
                        className="btn primary sm"
                        onClick={async () => {
                          const inp = document.getElementById("dl-watch-folder-input") as HTMLInputElement | null;
                          const sel = document.getElementById("dl-watch-enabled-select") as HTMLSelectElement | null;
                          await apiSend("/api/flow/downloads-config", "PUT", {
                            folder_path: inp?.value || "",
                            enabled: sel?.value === "true",
                          });
                          notify("ok", "Updated Downloads watcher settings.");
                          await loadAll();
                        }}
                      >
                        Save Downloads Config
                      </button>
                      <button
                        className="btn sm"
                        title="Ignore older files in Downloads and only watch new files saved from now on"
                        onClick={async () => {
                          try {
                            await apiSend("/api/flow/downloads-config", "PUT", {
                              reset_watch_since: true,
                            });
                            notify("ok", "Watch timestamp reset to now — older Downloads files will be skipped.");
                            await loadAll();
                          } catch (err) {
                            notify("error", err instanceof Error ? err.message : String(err));
                          }
                        }}
                      >
                        Reset Watch Timestamp
                      </button>
                    </div>
                    {settings?.downloads_watch?.value?.watch_since_ts && (
                      <div className="muted mono" style={{ fontSize: 11, marginTop: 6 }}>
                        Watching files modified after:{" "}
                        {new Date(Number(settings.downloads_watch.value.watch_since_ts) * 1000).toLocaleString()}
                      </div>
                    )}
                  </div>
                  <div className="panel">
                    <div className="panel-header"><h3>Execution Policy</h3></div>
                    <div className="banner ok" style={{ marginBottom: 10 }}>
                      <span>Mode: <strong>Browser-First, Zero Mandatory API Keys</strong>. No external LLM or YouTube API keys configured.</span>
                    </div>
                    <pre className="mono">{JSON.stringify(settings, null, 2)}</pre>
                  </div>
                </div>
              )}
            </>
          )}
        </main>
      </div>

      <CommandPalette open={cmdOpen} items={commandItems} onClose={() => setCmdOpen(false)} />

      {toast && (
        <div className={`toast ${toast.kind}`} role="status">
          <span>{toast.msg}</span>
          <button className="btn ghost sm" onClick={() => setToast(null)}>Close</button>
        </div>
      )}
    </div>
  );
}
