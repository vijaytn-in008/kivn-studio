import { BookOpen } from "lucide-react";

export function UserGuidePanel() {
  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-header" style={{ marginBottom: 0 }}>
        <h3><BookOpen size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />Kivn Studio Operations Manual</h3>
        <span className="badge info">Offline Reference</span>
      </div>

      <div className="grid-2">
        <div className="guide-step">
          <strong>1. Navigating Kivn Studio</strong>
          <ol>
            <li><strong>Sidebar:</strong> Collapse/expand with the arrow button (state persists automatically). Primary pages hold production work; System pages manage Browser Sessions, Logs, and Settings.</li>
            <li><strong>Global Search (<span className="kbd">Ctrl+K</span>):</strong> Jump directly to any page, project, browser account, or quick action using arrow keys and Enter.</li>
            <li><strong>Quick Create (<span className="kbd">+ New</span>):</strong> Create a Project, Research Brief, Isolated Chromium Profile, or Fresh Channel from the top bar.</li>
            <li><strong>Recent Projects:</strong> Last 5 opened deliverables stay pinned in the sidebar for instant switching.</li>
          </ol>
        </div>

        <div className="guide-step">
          <strong>2. Creating a New Isolated Chromium Profile (5–6+ Accounts)</strong>
          <ol>
            <li>Go to <strong>Browser Sessions</strong> in the sidebar.</li>
            <li>In <strong>Add New Isolated Account</strong>, enter an Account ID slug (e.g. <span className="mono">flow_b</span>, <span className="mono">yt_main</span>) and a Display Name.</li>
            <li>Pick its role (<span className="mono">production</span>, <span className="mono">standby</span>, or <span className="mono">personal</span>).</li>
            <li>Click <strong>Create Isolated Account Profile</strong>. Kivn Studio creates a private <span className="mono">0700</span> folder under <span className="mono">storage/browser_profiles/acct_&lt;id&gt;/</span>.</li>
            <li>Click <strong>Launch Profile</strong> on that account card — sign in manually once in the visible Chromium window. Cookies persist across restarts.</li>
          </ol>
        </div>

        <div className="guide-step">
          <strong>3. Allowing & Denying Site Access per Account</strong>
          <ol>
            <li>Each account card lists checkboxes for <strong>ChatGPT, Gemini, Claude, Google Flow, YouTube Studio</strong>.</li>
            <li><strong>Allow access:</strong> Check the box for a site. That account can now open and check it.</li>
            <li><strong>Deny access:</strong> Uncheck the box. Any attempt (UI or API) to open/run that site with that account is <strong>blocked server-side with HTTP 403</strong> and logged in Execution Logs.</li>
            <li><strong>Default routing (★ Default):</strong> Star one account per site so agents automatically know which profile to open for that site.</li>
            <li><strong>8 GB RAM rule:</strong> Only <strong>1 Chromium profile runs at a time</strong>. Switching profiles cleanly closes the old one and flushes cookies to disk before opening the next.</li>
          </ol>
        </div>

        <div className="guide-step">
          <strong>4. Verifying Sessions & Troubleshooting</strong>
          <ul>
            <li><span className="badge ok">AUTHENTICATED</span> — Ready for browser-first automation.</li>
            <li><span className="badge warn">LOGIN REQUIRED</span> — Click <strong>Open</strong>, sign in manually in Chromium, then click <strong>Verify</strong>.</li>
            <li><span className="badge warn">CHALLENGE DETECTED</span> — Complete the CAPTCHA / 2FA check yourself in the visible window (Kivn Studio never bypasses checks).</li>
            <li><span className="badge warn">LIMIT REACHED</span> — Subscription quota/credit limit hit; wait for reset or switch to an explicitly approved standby account.</li>
            <li><strong>Trim Tabs:</strong> Closes idle tabs in Chromium to reclaim RAM while preserving saved cookies.</li>
          </ul>
        </div>

        <div className="guide-step">
          <strong>5. Approvals, Revisions & Safety Gates</strong>
          <ol>
            <li>Every project moves strictly through 15 stages. 5 stages require explicit human approval (Script, Assets, Final Video, SEO, Public Publish).</li>
            <li>Calisthenics/movement scripts require ticking the <strong>form-verification checkbox</strong> before approval is unlocked.</li>
            <li>Click <strong>Request Revision</strong> / <strong>Reject</strong> with feedback to return work to an earlier stage — previous script versions stay preserved.</li>
            <li>YouTube uploads always default to <strong>Private / Draft</strong>; public visibility requires explicit human confirmation.</li>
          </ol>
        </div>

        <div className="guide-step">
          <strong>6. Fresh Channels & Local Data Privacy</strong>
          <ul>
            <li><strong>New channel:</strong> Use <strong>Settings → Create Fresh New Channel</strong>, then pick it from the sidebar Channel dropdown. Each channel gets its own <span className="mono">storage/channels/&lt;slug&gt;/</span> folder.</li>
            <li><strong>Zero API keys:</strong> All web agents operate strictly through your signed-in Chromium profiles.</li>
            <li><strong>Zero Git / local-only:</strong> No Git repo is active. All DB records, profiles, and screenshots live locally in <span className="mono">storage/</span> (<span className="mono">0700</span> permissions).</li>
          </ul>
        </div>
      </div>
    </div>
  );
}
