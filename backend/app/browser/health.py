"""Per-service session definitions and passive DOM health detectors.

Never bypasses login forms, CAPTCHAs, 2FA, or access controls.
When auth or a security challenge is detected, returns a clear pause status
so the user can authenticate manually in the persistent Chromium window.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ServiceSpec:
    service_key: str
    display_name: str
    url: str
    adapter_name: str
    auth_host_hints: tuple[str, ...]
    login_url_hints: tuple[str, ...]
    login_text_hints: tuple[str, ...]
    auth_selectors: tuple[str, ...]
    challenge_text_hints: tuple[str, ...] = (
        "verify you are human",
        "captcha",
        "unusual traffic",
        "security check",
        "2-step verification",
        "confirm it's you",
    )
    limit_text_hints: tuple[str, ...] = (
        "usage limit",
        "rate limit",
        "out of credits",
        "limit reached",
        "too many requests",
    )


SERVICES: dict[str, ServiceSpec] = {
    "chatgpt": ServiceSpec(
        service_key="chatgpt",
        display_name="ChatGPT",
        url="https://chatgpt.com",
        adapter_name="chatgpt_browser_adapter",
        auth_host_hints=("chatgpt.com",),
        login_url_hints=("auth.openai.com", "/auth/login", "/login"),
        login_text_hints=("log in", "sign up", "welcome back"),
        auth_selectors=(
            "#prompt-textarea",
            "textarea[placeholder*='Ask']",
            "div[contenteditable='true']#prompt-textarea",
            "[data-testid='profile-button']",
            "nav[aria-label='Chat history']",
        ),
    ),
    "gemini": ServiceSpec(
        service_key="gemini",
        display_name="Gemini",
        url="https://gemini.google.com",
        adapter_name="gemini_browser_adapter",
        auth_host_hints=("gemini.google.com",),
        login_url_hints=("accounts.google.com", "ServiceLogin", "signin"),
        login_text_hints=("sign in to start", "sign in"),
        auth_selectors=(
            "rich-textarea",
            "div[contenteditable='true'][role='textbox']",
            "textarea[aria-label*='prompt']",
            "a[aria-label*='Google Account']",
            "img[alt*='profile']",
        ),
    ),
    "claude": ServiceSpec(
        service_key="claude",
        display_name="Claude",
        url="https://claude.ai",
        adapter_name="claude_browser_adapter",
        auth_host_hints=("claude.ai",),
        login_url_hints=("/login", "/signup", "accounts.anthropic.com"),
        login_text_hints=("continue with google", "continue with email", "log in to claude"),
        auth_selectors=(
            "div[contenteditable='true'].ProseMirror",
            "fieldset textarea",
            "div[contenteditable='true'][enterkeyhint='enter']",
            "button[aria-label*='Open menu']",
            "a[href*='/new']",
        ),
    ),
    "google_flow": ServiceSpec(
        service_key="google_flow",
        display_name="Google Flow",
        url="https://labs.google/fx/tools/flow",
        adapter_name="google_flow_browser_adapter",
        auth_host_hints=("flow.google.com", "labs.google"),
        login_url_hints=("accounts.google.com", "ServiceLogin", "signin"),
        login_text_hints=("create with google flow", "create with flow", "sign in with google", "get started", "try in labs"),
        auth_selectors=(
            "textarea",
            "div[contenteditable='true']",
            "button:has-text('New project')",
            "a[aria-label*='Google Account']",
        ),
    ),
    "google_flow_music": ServiceSpec(
        service_key="google_flow_music",
        display_name="Google Flow Music",
        url="https://labs.google/fx/tools/music-fx",
        adapter_name="google_flow_music_browser_adapter",
        auth_host_hints=("labs.google", "flow.google.com"),
        login_url_hints=("accounts.google.com", "ServiceLogin", "signin"),
        login_text_hints=("sign in with google", "get started", "try in labs"),
        auth_selectors=(
            "textarea",
            "div[contenteditable='true']",
            "button:has-text('Generate')",
            "a[aria-label*='Google Account']",
        ),
    ),
    "youtube_studio": ServiceSpec(
        service_key="youtube_studio",
        display_name="YouTube Studio",
        url="https://studio.youtube.com",
        adapter_name="youtube_studio_browser_adapter",
        auth_host_hints=("studio.youtube.com",),
        login_url_hints=("accounts.google.com", "ServiceLogin", "signin"),
        login_text_hints=("sign in", "to continue to youtube studio"),
        auth_selectors=(
            "ytcp-app",
            "#create-icon",
            "button#create-icon",
            "#entity-name",
            "ytcp-entity-page",
        ),
    ),
}


def inspect_page_state(page: Any, spec: ServiceSpec) -> dict[str, Any]:
    """Classify the current page conservatively without attempting any bypass."""
    current_url = (page.url or "").strip()
    lower_url = current_url.lower()
    try:
        title = (page.title() or "").strip()
    except Exception:  # noqa: BLE001
        title = ""

    # Read a capped slice of visible body text for passive checks
    try:
        body_text = (page.inner_text("body", timeout=4000) or "")[:4000].lower()
    except Exception:  # noqa: BLE001
        body_text = ""

    # 1. Check for CAPTCHA / 2FA / security verification challenge FIRST
    #    (challenges often appear on login URLs too).
    for challenge in spec.challenge_text_hints:
        if challenge in body_text or challenge in title.lower():
            return {
                "status": "CHALLENGE_DETECTED",
                "details": (
                    f"Detected verification/security prompt ('{challenge}'). "
                    "Complete it manually in the Chromium window — CreatorOS never bypasses checks."
                ),
                "last_url": current_url,
                "last_title": title,
            }

    # 2. URL-level login redirect check
    for hint in spec.login_url_hints:
        if hint.lower() in lower_url:
            return {
                "status": "LOGIN_REQUIRED",
                "details": f"Redirected to login URL ({current_url}). Sign in manually in the Chromium window.",
                "last_url": current_url,
                "last_title": title,
            }

    # 3. Check for authenticated UI landmarks first (so 'sign in' in a footer doesn't false-positive)
    matched_selector = None
    for selector in spec.auth_selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0 and locator.is_visible(timeout=800):
                matched_selector = selector
                break
        except Exception:  # noqa: BLE001
            continue

    # Logged-out landing pages often render prompt boxes too — check explicit
    # login CTAs before trusting a prompt textarea as proof of authentication.
    if spec.service_key == "chatgpt" and matched_selector:
        try:
            login_btn = page.locator("button:has-text('Log in'), a:has-text('Log in'), [data-testid='login-button']").first
            if login_btn.count() > 0 and login_btn.is_visible(timeout=500):
                return {
                    "status": "LOGIN_REQUIRED",
                    "details": "ChatGPT shows a visible 'Log in' button. Please sign in manually in the Chromium window.",
                    "last_url": current_url,
                    "last_title": title,
                }
        except Exception:  # noqa: BLE001
            pass

    if spec.service_key == "gemini" and matched_selector:
        try:
            signin_btn = page.locator("a:has-text('Sign in'), button:has-text('Sign in')").first
            if (signin_btn.count() > 0 and signin_btn.is_visible(timeout=500)) or "sign in to save activity" in body_text:
                return {
                    "status": "LOGIN_REQUIRED",
                    "details": "Gemini shows a 'Sign in' button / signed-out banner. Please sign in manually in the Chromium window.",
                    "last_url": current_url,
                    "last_title": title,
                }
        except Exception:  # noqa: BLE001
            pass

    if matched_selector:
        # Check for visible rate/credit limit banners
        for lim in spec.limit_text_hints:
            if lim in body_text:
                return {
                    "status": "LIMIT_REACHED",
                    "details": f"Authenticated, but detected notice '{lim}'.",
                    "last_url": current_url,
                    "last_title": title,
                }
        # Guard for Google Flow marketing/entry page (flow.google.com)
        if spec.service_key == "google_flow" and (
            "create with google flow" in body_text or "create with flow" in body_text
        ) and "new project" not in body_text:
            return {
                "status": "LOGIN_REQUIRED",
                "details": "Google Flow is on its marketing/entry page. Click 'Create with Google Flow' and sign in manually.",
                "last_url": current_url,
                "last_title": title,
            }
        return {
            "status": "AUTHENTICATED",
            "details": f"Session active (matched UI landmark: {matched_selector}).",
            "last_url": current_url,
            "last_title": title,
        }

    # 4. Text-level login fallback
    for hint in spec.login_text_hints:
        if hint in body_text:
            return {
                "status": "LOGIN_REQUIRED",
                "details": f"Login prompt detected ('{hint}'). Sign in manually in the Chromium window.",
                "last_url": current_url,
                "last_title": title,
            }

    return {
        "status": "UNKNOWN",
        "details": "Page loaded, but expected authenticated landmarks were not detected yet. Check the screenshot or verify manually.",
        "last_url": current_url,
        "last_title": title,
    }
