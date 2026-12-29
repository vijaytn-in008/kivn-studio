"""Browser runtime, multi-account isolation & site allowlist API endpoints."""
from __future__ import annotations

import re
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.browser.health import SERVICES
from app.browser.runtime import AccountAccessDenied, browser_runtime
from app.config import settings
from app.db import get_db
from app.models import AccountServiceSession, BrowserAccount, BrowserSession

router = APIRouter(prefix="/api/browser", tags=["browser"])


class StartBrowserRequest(BaseModel):
    open_services: bool = False
    account_key: str | None = None


# Official Kivn Studio account roles
# yt_channel is SINGLETON (only 1 account at a time); others allow multiple accounts.
ACCOUNT_ROLES: dict[str, dict] = {
    "yt_channel": {
        "key": "yt_channel",
        "label": "YT Channel",
        "multi_account": False,
        "description": "Owns YouTube Studio publishing & analytics. Strictly 1 account at a time.",
    },
    "script_writer": {
        "key": "script_writer",
        "label": "Script Writer",
        "multi_account": True,
        "description": "Drafts, reviews, and refines scripts (multiple accounts allowed).",
    },
    "content_researcher": {
        "key": "content_researcher",
        "label": "Content Researcher",
        "multi_account": True,
        "description": "Runs web research and topic analysis (multiple accounts allowed).",
    },
    "video_generator": {
        "key": "video_generator",
        "label": "Video Generator",
        "multi_account": True,
        "description": "Generates clips in Google Flow (multiple accounts allowed).",
    },
    "music_generator": {
        "key": "music_generator",
        "label": "Music Generator",
        "multi_account": True,
        "description": "Generates instrumental background tracks in Google Flow Music (multiple accounts allowed).",
    },
}

LEGACY_ROLE_MAP = {
    "production": ["script_writer", "content_researcher", "video_generator"],
    "standby": ["video_generator"],
    "personal": [],
}


class CreateAccountRequest(BaseModel):
    account_key: str = Field(min_length=2, max_length=60)
    display_name: str = Field(min_length=2, max_length=120)
    allowed_services: list[str] = Field(default_factory=list)
    default_for_services: list[str] = Field(default_factory=list)
    role: str = "script_writer"
    roles: list[str] | None = None
    reassign_singleton: bool = False
    notes: str = ""


class UpdateAccountRequest(BaseModel):
    display_name: str | None = None
    allowed_services: list[str] | None = None
    default_for_services: list[str] | None = None
    role: str | None = None
    roles: list[str] | None = None
    reassign_singleton: bool = False
    status: str | None = None
    notes: str | None = None


def _parse_roles(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(","):
        key = part.strip().lower()
        if key in LEGACY_ROLE_MAP:
            for mapped in LEGACY_ROLE_MAP[key]:
                if mapped not in out:
                    out.append(mapped)
        elif key in ACCOUNT_ROLES and key not in out:
            out.append(key)
    return out


def _validate_roles(roles: list[str]) -> list[str]:
    clean: list[str] = []
    for r in roles:
        key = r.strip().lower()
        if key in LEGACY_ROLE_MAP:
            for mapped in LEGACY_ROLE_MAP[key]:
                if mapped not in clean:
                    clean.append(mapped)
            continue
        if key not in ACCOUNT_ROLES:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown account role '{r}'. Valid roles: {list(ACCOUNT_ROLES.keys())}",
            )
        if key not in clean:
            clean.append(key)
    return clean


def _enforce_singleton_roles(
    db: Session,
    keep_account_key: str,
    roles: list[str],
    reassign: bool,
) -> None:
    for r in roles:
        spec = ACCOUNT_ROLES.get(r)
        if not spec or spec["multi_account"]:
            continue
        others = db.query(BrowserAccount).filter(BrowserAccount.account_key != keep_account_key).all()
        for other in others:
            other_roles = _parse_roles(other.role)
            if r in other_roles:
                if not reassign:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"Role '{spec['label']}' is limited to 1 account and is currently assigned to "
                            f"'{other.display_name}' ({other.account_key}). Enable 'Reassign singleton role' to move it."
                        ),
                    )
                other.role = ",".join(x for x in other_roles if x != r)


def _slugify_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw.strip().lower()).strip("_")
    if len(cleaned) < 2:
        raise HTTPException(status_code=400, detail="account_key must contain at least 2 letters/digits.")
    return cleaned


def _validate_services(services: list[str]) -> list[str]:
    unique: list[str] = []
    for s in services:
        if s not in SERVICES:
            raise HTTPException(status_code=400, detail=f"Unknown service '{s}'. Valid: {list(SERVICES.keys())}")
        if s not in unique:
            unique.append(s)
    return unique


def _clear_default_on_others(db: Session, keep_account_key: str, default_services: list[str]) -> None:
    if not default_services:
        return
    others = db.query(BrowserAccount).filter(BrowserAccount.account_key != keep_account_key).all()
    for other in others:
        updated = [s for s in (other.default_for_services or []) if s not in default_services]
        if updated != (other.default_for_services or []):
            other.default_for_services = updated


def _sync_session_rows(db: Session, account: BrowserAccount) -> None:
    for svc in account.allowed_services or []:
        if not (
            db.query(AccountServiceSession)
            .filter_by(account_key=account.account_key, service_key=svc)
            .first()
        ):
            db.add(AccountServiceSession(account_key=account.account_key, service_key=svc))


def _serialize_account(db: Session, a: BrowserAccount) -> dict:
    sess_rows = (
        db.query(AccountServiceSession)
        .filter_by(account_key=a.account_key)
        .all()
    )
    sessions_map = {
        r.service_key: {
            "service_key": r.service_key,
            "status": r.status,
            "details": r.details,
            "last_url": r.last_url,
            "screenshot_path": r.screenshot_path,
            "last_checked_at": r.last_checked_at.isoformat() if r.last_checked_at else None,
        }
        for r in sess_rows
    }
    profile_path = settings.account_profile_path(a.profile_dir_name)
    parsed_roles = _parse_roles(a.role)
    return {
        "id": a.id,
        "account_key": a.account_key,
        "display_name": a.display_name,
        "profile_dir": str(profile_path),
        "profile_dir_name": a.profile_dir_name,
        "allowed_services": a.allowed_services or [],
        "default_for_services": a.default_for_services or [],
        "role": ",".join(parsed_roles) if parsed_roles else a.role,
        "roles": parsed_roles,
        "status": a.status,
        "daily_task_count": a.daily_task_count,
        "daily_count_date": a.daily_count_date,
        "notes": a.notes,
        "last_active_at": a.last_active_at.isoformat() if a.last_active_at else None,
        "sessions": sessions_map,
    }


@router.get("/status")
def get_browser_status():
    return browser_runtime.get_status()


@router.get("/roles")
def list_account_roles():
    return list(ACCOUNT_ROLES.values())


@router.get("/available-services")
def list_available_services():
    return [
        {
            "service_key": s.service_key,
            "display_name": s.display_name,
            "url": s.url,
            "adapter_name": s.adapter_name,
        }
        for s in SERVICES.values()
    ]


@router.get("/accounts")
def list_accounts(db: Session = Depends(get_db)):
    rows = db.query(BrowserAccount).order_by(BrowserAccount.id.asc()).all()
    return [_serialize_account(db, a) for a in rows]


@router.post("/accounts", status_code=201)
def create_account(payload: CreateAccountRequest, db: Session = Depends(get_db)):
    key = _slugify_key(payload.account_key)
    if db.query(BrowserAccount).filter_by(account_key=key).first():
        raise HTTPException(status_code=409, detail=f"Account key '{key}' already exists.")

    allowed = _validate_services(payload.allowed_services)
    defaults = _validate_services(payload.default_for_services)
    for d in defaults:
        if d not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot set account as default for '{d}' unless '{d}' is also in allowed_services.",
            )

    chosen_roles = _validate_roles(payload.roles if payload.roles is not None else _parse_roles(payload.role))
    _enforce_singleton_roles(db, key, chosen_roles, reassign=payload.reassign_singleton)

    profile_name = f"acct_{key}"
    settings.account_profile_path(profile_name)

    account = BrowserAccount(
        account_key=key,
        display_name=payload.display_name.strip(),
        profile_dir_name=profile_name,
        allowed_services=allowed,
        default_for_services=defaults,
        role=",".join(chosen_roles),
        status="ACTIVE",
        notes=payload.notes.strip(),
    )
    db.add(account)
    _clear_default_on_others(db, key, defaults)
    _sync_session_rows(db, account)
    db.commit()
    db.refresh(account)
    return _serialize_account(db, account)


@router.put("/accounts/{account_key}")
def update_account(account_key: str, payload: UpdateAccountRequest, db: Session = Depends(get_db)):
    account = db.query(BrowserAccount).filter_by(account_key=account_key).first()
    if not account:
        raise HTTPException(status_code=404, detail=f"Account '{account_key}' not found.")

    if payload.display_name is not None:
        account.display_name = payload.display_name.strip()
    if payload.roles is not None or payload.role is not None:
        chosen_roles = _validate_roles(payload.roles if payload.roles is not None else _parse_roles(payload.role))
        _enforce_singleton_roles(db, account.account_key, chosen_roles, reassign=payload.reassign_singleton)
        account.role = ",".join(chosen_roles)
    if payload.status is not None:
        account.status = payload.status
    if payload.notes is not None:
        account.notes = payload.notes.strip()

    if payload.allowed_services is not None:
        account.allowed_services = _validate_services(payload.allowed_services)
        account.default_for_services = [
            s for s in (account.default_for_services or []) if s in account.allowed_services
        ]
    if payload.default_for_services is not None:
        defaults = _validate_services(payload.default_for_services)
        for d in defaults:
            if d not in (account.allowed_services or []):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot set account as default for '{d}' unless '{d}' is in allowed_services.",
                )
        account.default_for_services = defaults
        _clear_default_on_others(db, account.account_key, defaults)

    _sync_session_rows(db, account)
    db.commit()
    db.refresh(account)
    return _serialize_account(db, account)


@router.post("/accounts/{account_key}/launch")
def launch_account(account_key: str, payload: StartBrowserRequest | None = None):
    open_svcs = payload.open_services if payload else False
    try:
        return browser_runtime.start(open_services=open_svcs, account_key=account_key)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/accounts/{account_key}/services/{service_key}/open")
def open_account_service(account_key: str, service_key: str):
    if service_key not in SERVICES:
        raise HTTPException(status_code=404, detail=f"Unknown service '{service_key}'.")
    try:
        return browser_runtime.open_service(service_key, account_key=account_key)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/accounts/{account_key}/services/{service_key}/check")
def check_account_service(account_key: str, service_key: str):
    if service_key not in SERVICES:
        raise HTTPException(status_code=404, detail=f"Unknown service '{service_key}'.")
    try:
        return browser_runtime.check_session(service_key, account_key=account_key, navigate_if_missing=True)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/accounts/{account_key}/check-allowed")
def check_account_allowed(account_key: str):
    try:
        return {"results": browser_runtime.check_account_allowed_sessions(account_key)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/sessions")
def list_browser_sessions(db: Session = Depends(get_db)):
    rows = db.query(BrowserSession).order_by(BrowserSession.id.asc()).all()
    accounts = db.query(BrowserAccount).all()
    default_owner: dict[str, dict[str, str]] = {}
    for a in accounts:
        for svc in a.default_for_services or []:
            default_owner[svc] = {"account_key": a.account_key, "display_name": a.display_name}
    return [
        {
            "service_key": r.service_key,
            "display_name": r.display_name,
            "url": r.url,
            "adapter_name": r.adapter_name,
            "status": r.status,
            "details": r.details,
            "last_url": r.last_url,
            "last_title": r.last_title,
            "screenshot_path": r.screenshot_path,
            "last_checked_at": r.last_checked_at.isoformat() if r.last_checked_at else None,
            "routed_account_key": default_owner.get(r.service_key, {}).get("account_key"),
            "routed_account_name": default_owner.get(r.service_key, {}).get("display_name"),
        }
        for r in rows
    ]


@router.post("/start")
def start_browser(payload: StartBrowserRequest):
    try:
        return browser_runtime.start(open_services=payload.open_services, account_key=payload.account_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/stop")
def stop_browser():
    try:
        return browser_runtime.stop()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/free-ram")
def free_ram():
    """Trim extra tabs and/or close idle Chromium cleanly while keeping all saved logins."""
    from app.resources import get_resource_snapshot

    before = get_resource_snapshot()
    try:
        browser_runtime.stop()
    except Exception:  # noqa: BLE001
        pass
    after = get_resource_snapshot()
    return {
        "profile_preserved": True,
        "ram_before_percent": before["ram_percent"],
        "ram_after_percent": after["ram_percent"],
        "ram_available_gb": after["ram_available_gb"],
    }


@router.post("/trim-tabs")
def trim_idle_tabs():
    try:
        return browser_runtime.close_extra_tabs()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/services/{service_key}/open")
def open_service_tab(service_key: str):
    if service_key not in SERVICES:
        raise HTTPException(status_code=404, detail=f"Unknown service '{service_key}'.")
    try:
        return browser_runtime.open_service(service_key)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/services/{service_key}/check")
def check_single_session(service_key: str):
    if service_key not in SERVICES:
        raise HTTPException(status_code=404, detail=f"Unknown service '{service_key}'.")
    try:
        return browser_runtime.check_session(service_key, navigate_if_missing=True)
    except AccountAccessDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/check-all")
def check_all_sessions():
    """Sequentially verify all 5 services via their default routed accounts."""
    return {"results": browser_runtime.check_all_sessions()}


@router.get("/screenshots/{filename}")
def get_screenshot(filename: str):
    safe_name = filename.replace("/", "").replace("\\", "").replace("..", "")
    path = settings.screenshots_dir / safe_name
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return FileResponse(str(path), media_type="image/png")
