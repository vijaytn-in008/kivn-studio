# Kivn Studio — User Guide & Operations Manual

## 1. Navigating Kivn Studio
- **Collapsible Sidebar:** Click the arrow beside the brand mark to collapse/expand (remembered in `localStorage`).
  - *Primary:* Overview, Projects, Production Pipeline, AI Agents, Asset Library, Publishing Calendar, Analytics.
  - *System:* Browser Sessions, Execution Logs, Settings.
- **Global Search (`Ctrl+K` / `Cmd+K`):** Jump to any page, project, browser account, or quick action.
- **Quick Create (`+ New`):** Create a Project, Research Brief, Isolated Chromium Profile, or Fresh Channel from anywhere.
- **Recently Visited Projects:** Your last 5 opened projects remain pinned in the sidebar.
- **Breadcrumbs:** Top bar always displays your exact location (`Projects / <Title> / <Tab>`).

## 2. Creating a New Isolated Chromium Profile (5–6+ Accounts)
1. Open **Browser Sessions**.
2. Under **Add New Isolated Account**, enter:
   - **Account ID** (lowercase slug, e.g., `flow_b`, `youtube_main`, `chatgpt_work`)
   - **Display Name** (e.g., `Account 2 — Google Flow`)
   - **Role** (`production`, `standby`, or `personal`)
3. Select **only** the sites this account may use, and optionally check **Set default route**.
4. Click **Create Isolated Account Profile**. Kivn Studio creates an isolated `0700` profile directory at `storage/browser_profiles/acct_<id>/`.
5. Click **Launch Profile**, sign in manually once in the visible Chromium window, then click **Check Allowed**.

## 3. Allowing & Denying Site Access per Account
- **Allow:** Check a site checkbox (`ChatGPT`, `Gemini`, `Claude`, `Google Flow`, `YouTube Studio`).
- **Deny:** Uncheck the box. Any UI or API attempt to access that site with that account is **blocked server-side with HTTP `403`** and recorded in **Execution Logs**.
- **Default Routing (`★ Default`):** Marks the account Kivn Studio uses automatically for that site. Only one account holds default routing per site.
- **RAM Protection (Intel i3 / 8 GB):** Only **1 Chromium profile runs at a time**. Switching to another account cleanly closes the current Chromium instance (flushing cookies to disk and freeing RAM) before launching the next.

## 4. Session Statuses & Troubleshooting
- `AUTHENTICATED` — Session active and ready.
- `LOGIN_REQUIRED` — Open the site, sign in manually, click **Verify**.
- `CHALLENGE_DETECTED` — Complete CAPTCHA / 2FA manually in Chromium (never bypassed).
- `LIMIT_REACHED` — Quota/credit notice visible; pause or switch to an approved standby account.
- **Trim Tabs** — Closes idle tabs inside the active Chromium window to free RAM.

## 5. Human Approval Gates & Fresh Channels
- **5 Mandatory Gates:** Script approval (requires form-verification checkbox for calisthenics), Assets approval, Final video review, SEO packaging, and Public publish approval.
- **Fresh Channels:** Go to **Settings → Create Fresh New Channel** (creates `storage/channels/<slug>/{branding,references}/`) and select it from the sidebar Channel selector.
- **Manual Backup:** Copy `storage/` while Kivn Studio is stopped. *(Keep backups private — `storage/` holds your authenticated browser profiles and screenshots.)*
