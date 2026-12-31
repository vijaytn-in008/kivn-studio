"""Single-worker persistent Playwright Chromium manager with multi-account routing.

Guarantees for Intel i3 / 8 GB RAM + strict account isolation:
1. Only ONE Chromium profile runs at any moment. Switching accounts cleanly closes
   the active profile (flushing cookies to disk and freeing RAM) before opening the next.
2. Backend-enforced site allowlists: an account can ONLY open or check services listed
   in its `allowed_services`. Unauthorized requests are rejected with AccountAccessDenied.
3. All profile directories are enforced at 0700 (user-only) permissions.
4. All actions run sequentially inside a dedicated single-thread executor.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import db as app_db
from app.browser.health import SERVICES, inspect_page_state
from app.config import settings
from app.models import AccountServiceSession, AgentLog, BrowserAccount, BrowserSession
from app.resources import can_start_heavy_job

logger = logging.getLogger("kivn.browser")


class AccountAccessDenied(PermissionError):
    """Raised when an account is not permitted to access a requested site/service."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _prepare_display_env() -> dict[str, str]:
    env = dict(os.environ)
    uid = os.getuid()
    runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
    if Path(runtime_dir).exists():
        env.setdefault("XDG_RUNTIME_DIR", runtime_dir)
    if not env.get("WAYLAND_DISPLAY") and Path(f"{runtime_dir}/wayland-0").exists():
        env["WAYLAND_DISPLAY"] = "wayland-0"
    if not env.get("DISPLAY") and Path("/tmp/.X11-unix/X0").exists():
        env["DISPLAY"] = ":0"
    return env


def _safe_title(page: Any) -> str:
    try:
        return page.title() or ""
    except Exception:  # noqa: BLE001
        return ""


def resolve_safe_download_target(download_dir: Path, suggested_name: str) -> Path:
    """Return a guaranteed absolute, collision-safe path preserving the real filename & extension."""
    import re as _re

    base_dir = Path(download_dir).expanduser().resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    raw_name = Path(suggested_name or "download").name
    safe_name = _re.sub(r"[^a-zA-Z0-9._ -]+", "_", raw_name).strip(" ._") or "download"
    candidate = base_dir / safe_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while counter < 1000:
        alt = base_dir / f"{stem}_{counter}{suffix}"
        if not alt.exists():
            return alt
        counter += 1
    return base_dir / f"{stem}_{int(time.time())}{suffix}"


class BrowserRuntime:
    """Manages isolated persistent Chromium profiles sequentially (1 active at a time)."""

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kivn-browser")
        self._pw = None
        self._context = None
        self._active_account_key: str | None = None
        self._active_profile_dir: Path | None = None
        self._lock = threading.Lock()
        self._last_error: str | None = None
        self._launched_at: datetime | None = None
        self._hooked_page_ids: set[int] = set()
        self._native_downloads_enabled: bool = False

    def _run(self, fn, *args, timeout: float = 90.0, **kwargs) -> Any:
        future: Future = self._executor.submit(fn, *args, **kwargs)
        return future.result(timeout=timeout)

    def _log_db(
        self,
        level: str,
        adapter: str,
        message: str,
        details: dict | None = None,
        screenshot_path: str | None = None,
    ) -> None:
        db = app_db.SessionLocal()
        try:
            db.add(
                AgentLog(
                    level=level,
                    adapter=adapter,
                    message=message,
                    details=details or {},
                    screenshot_path=screenshot_path,
                )
            )
            db.commit()
        finally:
            db.close()

    def resolve_account(self, account_key: str | None = None, service_key: str | None = None) -> BrowserAccount:
        """Resolve explicit account or default routed account for a service, enforcing allowlists."""
        db = app_db.SessionLocal()
        try:
            account = None
            if account_key:
                account = db.query(BrowserAccount).filter_by(account_key=account_key).first()
                if not account:
                    raise ValueError(f"Unknown browser account '{account_key}'.")
            elif service_key:
                all_accounts = db.query(BrowserAccount).order_by(BrowserAccount.id.asc()).all()
                for acct in all_accounts:
                    if acct.status != "PAUSED" and service_key in (acct.default_for_services or []):
                        account = acct
                        break
                if account is None:
                    for acct in all_accounts:
                        if acct.status != "PAUSED" and service_key in (acct.allowed_services or []):
                            account = acct
                            break
                if account is None:
                    raise AccountAccessDenied(
                        f"No active account is allowed to access '{service_key}'. Assign it in Accounts & Allowlists."
                    )
            else:
                account = db.query(BrowserAccount).order_by(BrowserAccount.id.asc()).first()
                if not account:
                    raise ValueError("No browser accounts configured.")

            if service_key and service_key not in (account.allowed_services or []):
                self._log_db(
                    "WARNING",
                    "account_router",
                    f"Blocked '{account.display_name}' ({account.account_key}) from accessing disallowed site '{service_key}'.",
                    {"account_key": account.account_key, "service_key": service_key},
                )
                raise AccountAccessDenied(
                    f"Account '{account.display_name}' is not allowed to access '{service_key}'. "
                    f"Allowed sites: {', '.join(account.allowed_services or []) or 'none'}."
                )
            db.expunge(account)
            return account
        finally:
            db.close()

    def _record_account_activity(self, account_key: str, status_override: str | None = None) -> None:
        db = app_db.SessionLocal()
        try:
            acct = db.query(BrowserAccount).filter_by(account_key=account_key).first()
            if not acct:
                return
            today = _today_str()
            if acct.daily_count_date != today:
                acct.daily_count_date = today
                acct.daily_task_count = 0
            acct.daily_task_count += 1
            acct.last_active_at = _utcnow()
            if status_override:
                acct.status = status_override
            db.commit()
        finally:
            db.close()

    def _ensure_browser_thread(self, account: BrowserAccount) -> None:
        """Launch Chromium for `account`, cleanly closing any different active profile first."""
        target_profile = settings.account_profile_path(account.profile_dir_name)

        if self._context is not None and self._active_account_key == account.account_key:
            try:
                pages = self._context.pages
                if any(not p.is_closed() for p in pages):
                    return
                # Browser window was closed manually by user — clean up stale context and relaunch
                self._cleanup_thread()
            except Exception:  # noqa: BLE001
                self._cleanup_thread()

        if self._context is not None and self._active_account_key != account.account_key:
            prev_key = self._active_account_key
            self._cleanup_thread()
            self._log_db(
                "INFO",
                "browser_runtime",
                f"Switched active Chromium profile: closed '{prev_key}' to free RAM before opening '{account.account_key}'.",
            )

        ok, msg = can_start_heavy_job()
        if not ok:
            raise RuntimeError(msg)

        from playwright.sync_api import sync_playwright

        settings.ensure_directories()
        env = _prepare_display_env()
        os.environ.update(env)

        headless = settings.browser_headless
        if not headless and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
            raise RuntimeError(
                "No graphical display (DISPLAY/WAYLAND_DISPLAY) detected for visible Chromium. "
                "Start Kivn Studio from your desktop session."
            )

        executable = settings.resolved_browser_executable
        launch_args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--disable-session-crashed-bubble",
        ]
        if not headless:
            launch_args.append("--start-maximized")
        if env.get("WAYLAND_DISPLAY") and not env.get("DISPLAY"):
            launch_args.extend(["--ozone-platform=wayland"])

        self._pw = sync_playwright().start()
        pw_dl_dir = settings.data_dir / "_pw_tmp_downloads"
        pw_dl_dir.mkdir(parents=True, exist_ok=True)
        try:
            pw_dl_dir.chmod(0o700)
        except OSError:
            pass
        kwargs: dict[str, Any] = {
            "user_data_dir": str(target_profile),
            "headless": headless,
            "args": launch_args,
            "ignore_default_args": ["--enable-automation"],
            "accept_downloads": True,
            "downloads_path": str(pw_dl_dir),
        }
        if headless:
            kwargs["viewport"] = {"width": 1280, "height": 800}
        else:
            kwargs["no_viewport"] = True
        if executable:
            kwargs["executable_path"] = executable

        try:
            self._context = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # noqa: BLE001
            self._cleanup_thread()
            self._last_error = str(exc)
            raise

        self._context.set_default_timeout(settings.browser_default_timeout_ms)
        self._hooked_page_ids.clear()
        self._native_downloads_enabled = False
        self._configured_download_dir: Path = (Path.home() / "Downloads").resolve()
        dl_cfg_note = "default ~/Downloads"
        try:
            _db = app_db.SessionLocal()
            try:
                from app.inbox_service import get_downloads_watch_config

                wcfg = get_downloads_watch_config(_db)
                raw_dl = str(wcfg.get("folder_path") or "").strip()
                if raw_dl:
                    cand_dir = Path(raw_dl).expanduser().resolve()
                    cand_dir.mkdir(parents=True, exist_ok=True)
                    self._configured_download_dir = cand_dir
                    dl_cfg_note = f"configured {cand_dir}"
            finally:
                _db.close()
        except Exception as dl_cfg_exc:  # noqa: BLE001
            self._configured_download_dir.mkdir(parents=True, exist_ok=True)
            dl_cfg_note = f"default {self._configured_download_dir} (config read error: {dl_cfg_exc})"
            logger.warning("Download folder config read error: %s", dl_cfg_exc)
            self._log_db("WARNING", "download_setup", f"Could not read downloads_watch config; using {self._configured_download_dir}: {dl_cfg_exc}")

        if not headless:
            # Prefer browser-level CDP session (guarding context.browser against None on persistent contexts)
            # so Chromium saves real filenames & extensions into ~/Downloads instead of extensionless UUIDs.
            try:
                browser_obj = getattr(self._context, "browser", None)
                if browser_obj is not None and hasattr(browser_obj, "new_browser_cdp_session"):
                    cdp = browser_obj.new_browser_cdp_session()
                    cdp_scope = "browser"
                else:
                    target_page = self._context.pages[0] if self._context.pages else self._context.new_page()
                    cdp = self._context.new_cdp_session(target_page)
                    cdp_scope = "page"
                cdp.send(
                    "Browser.setDownloadBehavior",
                    {
                        "behavior": "allow",
                        "downloadPath": str(self._configured_download_dir),
                        "eventsEnabled": False,
                    },
                )
                self._native_downloads_enabled = True
                logger.info("Configured native Chromium downloads (%s CDP) → %s", cdp_scope, self._configured_download_dir)
                self._log_db(
                    "INFO",
                    "download_setup",
                    f"Native Chromium downloads enabled via {cdp_scope} CDP → {self._configured_download_dir} ({dl_cfg_note}).",
                )
            except Exception as cdp_exc:  # noqa: BLE001
                logger.warning("CDP Browser.setDownloadBehavior fallback to Playwright save_as: %s", cdp_exc)
                self._log_db(
                    "WARNING",
                    "download_setup",
                    f"CDP Browser.setDownloadBehavior failed ({cdp_exc}); using Playwright save_as → {self._configured_download_dir}.",
                )
        if not self._native_downloads_enabled:
            try:
                self._context.on("page", self._hook_page_downloads)
                for existing_page in self._context.pages:
                    self._hook_page_downloads(existing_page)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Download listener hook failed: %s", exc)
                self._log_db("WARNING", "download_setup", f"Download listener hook failed: {exc}")
        self._active_account_key = account.account_key
        self._active_profile_dir = target_profile
        self._launched_at = _utcnow()
        self._last_error = None
        self._log_db(
            "INFO",
            "browser_runtime",
            f"Persistent Chromium launched for account '{account.display_name}' ({account.account_key}).",
            {
                "account_key": account.account_key,
                "profile_dir": str(target_profile),
                "headless": headless,
                "executable": executable or "playwright-default",
            },
        )

    def _hook_page_downloads(self, page: Any) -> None:
        """Save Playwright downloads directly to configured ~/Downloads with real filenames (never UUIDs)."""
        pid = id(page)
        if pid in self._hooked_page_ids:
            return
        self._hooked_page_ids.add(pid)

        def _on_download(download: Any) -> None:
            import shutil

            suggested = getattr(download, "suggested_filename", None) or f"download_{int(time.time())}"
            target_dir = getattr(self, "_configured_download_dir", (Path.home() / "Downloads").resolve())
            dest_file = resolve_safe_download_target(target_dir, suggested)
            try:
                err_msg = None
                try:
                    err_msg = download.failure()
                except Exception:  # noqa: BLE001
                    err_msg = None
                if err_msg:
                    logger.warning("Playwright download reported failure: %s", err_msg)
                    self._log_db("WARNING", "download_capture", f"Browser download failed for '{suggested}': {err_msg}")
                    return

                saved = False
                try:
                    download.save_as(str(dest_file))
                    saved = dest_file.exists() and dest_file.stat().st_size > 0
                except Exception as save_exc:  # noqa: BLE001
                    logger.warning("download.save_as fallback needed: %s", save_exc)
                    self._log_db("WARNING", "download_capture", f"save_as error for '{suggested}': {save_exc}")

                if not saved:
                    try:
                        dl_path = download.path()
                        if dl_path and Path(dl_path).exists():
                            shutil.copy2(str(dl_path), str(dest_file))
                            saved = dest_file.exists() and dest_file.stat().st_size > 0
                    except Exception as path_exc:  # noqa: BLE001
                        logger.warning("download.path fallback failed: %s", path_exc)
                        self._log_db("WARNING", "download_capture", f"download.path fallback failed for '{suggested}': {path_exc}")

                if not saved:
                    logger.warning("Playwright download produced an empty/missing file: %s", suggested)
                    self._log_db("WARNING", "download_capture", f"Browser download '{suggested}' was empty or unreadable.")
                    dest_file.unlink(missing_ok=True)
                    return

                from app.inbox_service import handle_playwright_download

                # Note: pass a COPY via handle_playwright_download? No — keep dest_file untouched in ~/Downloads!
                tmp_copy_dir = settings.data_dir / "_pw_tmp_downloads"
                tmp_copy_dir.mkdir(parents=True, exist_ok=True)
                staging_copy = tmp_copy_dir / dest_file.name
                shutil.copy2(str(dest_file), str(staging_copy))
                res = handle_playwright_download(staging_copy, suggested_name=dest_file.name)
                logger.info("Playwright download saved → %s (routed: %s)", dest_file, res)
                if not res.get("imported") and res.get("reason") not in ("duplicate",):
                    self._log_db(
                        "WARNING",
                        "download_capture",
                        f"Download saved at '{dest_file}' but inbox routing skipped ({res.get('reason')}).",
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Playwright download capture failed: %s", exc)
                self._log_db("WARNING", "download_capture", f"Download capture error for '{suggested}': {exc}")

        try:
            page.on("download", _on_download)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not attach page download listener: %s", exc)

    def drain_downloads(self) -> bool:
        """Pump Playwright event loop briefly if Chromium is running so pending downloads finalize."""
        if self._context is None:
            return False

        def _pump() -> bool:
            if self._context is None:
                return False
            for p in self._context.pages:
                try:
                    if not p.is_closed():
                        p.wait_for_timeout(80)
                        return True
                except Exception:  # noqa: BLE001
                    continue
            return False

        try:
            return bool(self._run(_pump, timeout=5.0))
        except Exception:  # noqa: BLE001
            return False

    def _cleanup_thread(self) -> None:
        self._hooked_page_ids.clear()
        if self._context is not None:
            try:
                self._context.close()
            except Exception:  # noqa: BLE001
                pass
            self._context = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None
        self._active_account_key = None
        self._active_profile_dir = None

    def _find_or_open_page(self, target_url: str, service_key: str) -> Any:
        spec = SERVICES[service_key]
        for p in self._context.pages:
            try:
                if p.is_closed():
                    continue
                p_url = (p.url or "").lower()
                if any(hint in p_url for hint in spec.auth_host_hints):
                    return p
            except Exception:  # noqa: BLE001
                continue
        for p in self._context.pages:
            try:
                if not p.is_closed() and p.url in ("about:blank", "chrome://newtab/", ""):
                    p.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                    return p
            except Exception:  # noqa: BLE001
                continue
        try:
            page = self._context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            return page
        except Exception:  # noqa: BLE001
            # Context closed mid-flight — relaunch once cleanly using current account
            acct_key = self._active_account_key
            self._cleanup_thread()
            if not acct_key:
                raise
            acct = self.resolve_account(account_key=acct_key, service_key=service_key)
            self._ensure_browser_thread(acct)
            page = self._context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            return page

    def _save_screenshot(self, page: Any, account_key: str, service_key: str) -> str | None:
        try:
            settings.screenshots_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            out = settings.screenshots_dir / f"{account_key}_{service_key}_{stamp}.png"
            page.screenshot(path=str(out), full_page=False, timeout=10000)
            return str(out.relative_to(settings.data_dir))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Screenshot failed for %s/%s: %s", account_key, service_key, exc)
            return None

    def get_status(self) -> dict[str, Any]:
        def _inspect() -> dict[str, Any]:
            tabs: list[dict[str, str]] = []
            running = False
            if self._context is not None:
                try:
                    for idx, p in enumerate(self._context.pages):
                        tabs.append({"index": str(idx), "url": p.url or "", "title": _safe_title(p)})
                    running = True
                except Exception:  # noqa: BLE001
                    running = False
            active_dir = str(self._active_profile_dir or settings.profile_dir)
            return {
                "running": running,
                "active_account_key": self._active_account_key,
                "headless": settings.browser_headless,
                "profile_dir": active_dir,
                "profiles_root": str(settings.profiles_root),
                "executable": settings.resolved_browser_executable or "playwright-default",
                "profile_exists": Path(active_dir).exists() and any(Path(active_dir).iterdir()),
                "open_tabs": tabs,
                "tab_count": len(tabs),
                "launched_at": self._launched_at.isoformat() if self._launched_at else None,
                "last_error": self._last_error,
            }

        try:
            return self._run(_inspect, timeout=10.0)
        except Exception as exc:  # noqa: BLE001
            return {
                "running": False,
                "active_account_key": None,
                "headless": settings.browser_headless,
                "profile_dir": str(settings.profile_dir),
                "profiles_root": str(settings.profiles_root),
                "executable": settings.resolved_browser_executable or "playwright-default",
                "profile_exists": settings.profile_dir.exists(),
                "open_tabs": [],
                "tab_count": 0,
                "launched_at": None,
                "last_error": str(exc),
            }

    def start(self, open_services: bool = False, account_key: str | None = None) -> dict[str, Any]:
        account = self.resolve_account(account_key=account_key)

        def _start() -> dict[str, Any]:
            self._ensure_browser_thread(account)
            if open_services:
                for key in account.allowed_services or []:
                    if key not in SERVICES:
                        continue
                    try:
                        self._find_or_open_page(SERVICES[key].url, key)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Failed to open %s tab: %s", key, exc)
            return {
                "running": True,
                "active_account_key": account.account_key,
                "profile_dir": str(settings.account_profile_path(account.profile_dir_name)),
                "tab_count": len(self._context.pages) if self._context else 0,
            }

        return self._run(_start, timeout=120.0)

    def stop(self) -> dict[str, Any]:
        def _stop() -> dict[str, Any]:
            prev = self._active_account_key
            self._cleanup_thread()
            self._log_db(
                "INFO",
                "browser_runtime",
                f"Persistent Chromium closed cleanly for '{prev or 'none'}' (profile preserved on disk).",
            )
            return {"running": False, "profile_preserved": True}

        return self._run(_stop, timeout=30.0)

    def open_service(self, service_key: str, account_key: str | None = None) -> dict[str, Any]:
        if service_key not in SERVICES:
            raise ValueError(f"Unknown service: {service_key}")
        account = self.resolve_account(account_key=account_key, service_key=service_key)
        spec = SERVICES[service_key]

        def _open() -> dict[str, Any]:
            self._ensure_browser_thread(account)
            page = self._find_or_open_page(spec.url, service_key)
            page.bring_to_front()
            self._record_account_activity(account.account_key)
            self._log_db(
                "INFO",
                spec.adapter_name,
                f"Opened {spec.display_name} using account '{account.display_name}' ({account.account_key}).",
                {"url": page.url, "account_key": account.account_key},
            )
            return {
                "account_key": account.account_key,
                "service_key": service_key,
                "url": page.url,
                "title": _safe_title(page),
            }

        return self._run(_open, timeout=60.0)

    def check_session(
        self,
        service_key: str,
        account_key: str | None = None,
        navigate_if_missing: bool = True,
    ) -> dict[str, Any]:
        if service_key not in SERVICES:
            raise ValueError(f"Unknown service: {service_key}")
        account = self.resolve_account(account_key=account_key, service_key=service_key)
        spec = SERVICES[service_key]

        def _check() -> dict[str, Any]:
            self._ensure_browser_thread(account)
            page = None
            for p in self._context.pages:
                p_url = (p.url or "").lower()
                if any(hint in p_url for hint in spec.auth_host_hints):
                    page = p
                    break
            if page is None:
                if not navigate_if_missing:
                    raise RuntimeError(f"No open tab for {spec.display_name}.")
                page = self._find_or_open_page(spec.url, service_key)
                time.sleep(2.5)
            else:
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.0)

            # Poll briefly while heavy SPAs (e.g. YouTube Studio) hydrate past blank white frames.
            deadline = time.time() + (14.0 if service_key == "youtube_studio" else 8.0)
            verdict = inspect_page_state(page, spec)
            while verdict["status"] == "UNKNOWN" and time.time() < deadline:
                time.sleep(1.2)
                verdict = inspect_page_state(page, spec)

            shot = self._save_screenshot(page, account.account_key, service_key)
            now = _utcnow()
            self._record_account_activity(
                account.account_key,
                status_override="LIMIT_REACHED" if verdict["status"] == "LIMIT_REACHED" else None,
            )

            db = app_db.SessionLocal()
            try:
                acct_row = (
                    db.query(AccountServiceSession)
                    .filter_by(account_key=account.account_key, service_key=service_key)
                    .first()
                )
                if not acct_row:
                    acct_row = AccountServiceSession(
                        account_key=account.account_key,
                        service_key=service_key,
                    )
                    db.add(acct_row)
                acct_row.status = verdict["status"]
                acct_row.details = verdict["details"]
                acct_row.last_url = verdict["last_url"]
                acct_row.last_title = verdict["last_title"]
                acct_row.screenshot_path = shot
                acct_row.last_checked_at = now

                if service_key in (account.default_for_services or []):
                    legacy = db.query(BrowserSession).filter_by(service_key=service_key).first()
                    if legacy:
                        legacy.status = verdict["status"]
                        legacy.details = f"[{account.display_name}] {verdict['details']}"
                        legacy.last_url = verdict["last_url"]
                        legacy.last_title = verdict["last_title"]
                        legacy.screenshot_path = shot
                        legacy.last_checked_at = now

                db.add(
                    AgentLog(
                        level="INFO" if verdict["status"] == "AUTHENTICATED" else "WARNING",
                        adapter=spec.adapter_name,
                        message=(
                            f"Session check [{account.display_name}] {spec.display_name}: "
                            f"{verdict['status']} — {verdict['details']}"
                        ),
                        details={
                            "account_key": account.account_key,
                            "url": verdict["last_url"],
                            "title": verdict["last_title"],
                        },
                        screenshot_path=shot,
                    )
                )
                db.commit()
            finally:
                db.close()

            return {
                "account_key": account.account_key,
                "account_name": account.display_name,
                "service_key": service_key,
                "display_name": spec.display_name,
                "status": verdict["status"],
                "details": verdict["details"],
                "last_url": verdict["last_url"],
                "last_title": verdict["last_title"],
                "screenshot_path": shot,
                "last_checked_at": now.isoformat(),
            }

        return self._run(_check, timeout=90.0)

    def check_account_allowed_sessions(self, account_key: str) -> list[dict[str, Any]]:
        account = self.resolve_account(account_key=account_key)
        results = []
        for svc in account.allowed_services or []:
            if svc not in SERVICES:
                continue
            try:
                results.append(self.check_session(svc, account_key=account.account_key, navigate_if_missing=True))
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "account_key": account.account_key,
                        "service_key": svc,
                        "status": "ERROR",
                        "details": str(exc),
                        "last_checked_at": _utcnow().isoformat(),
                    }
                )
        return results

    def check_all_sessions(self) -> list[dict[str, Any]]:
        """Check each service sequentially using its default routed allowed account."""
        results = []
        for key in SERVICES:
            try:
                results.append(self.check_session(key, account_key=None, navigate_if_missing=True))
            except Exception as exc:  # noqa: BLE001
                now = _utcnow()
                db = app_db.SessionLocal()
                try:
                    row = db.query(BrowserSession).filter_by(service_key=key).first()
                    if row:
                        row.status = "ERROR"
                        row.details = str(exc)
                        row.last_checked_at = now
                    db.add(
                        AgentLog(
                            level="ERROR",
                            adapter=SERVICES[key].adapter_name,
                            message=f"Session check failed for {SERVICES[key].display_name}: {exc}",
                        )
                    )
                    db.commit()
                finally:
                    db.close()
                results.append(
                    {
                        "service_key": key,
                        "display_name": SERVICES[key].display_name,
                        "status": "ERROR",
                        "details": str(exc),
                        "last_checked_at": now.isoformat(),
                    }
                )
        return results

    def close_extra_tabs(self) -> dict[str, Any]:
        def _trim() -> dict[str, Any]:
            if self._context is None:
                return {"closed": 0, "remaining": 0}
            pages = list(self._context.pages)
            closed = 0
            for p in pages[1:]:
                try:
                    p.close()
                    closed += 1
                except Exception:  # noqa: BLE001
                    pass
            return {"closed": closed, "remaining": len(self._context.pages)}

        return self._run(_trim, timeout=15.0)


browser_runtime = BrowserRuntime()
