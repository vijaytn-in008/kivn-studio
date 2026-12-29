"""Shared contract for CreatorOS browser-first & local adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AdapterResult:
    status: str  # SUCCEEDED | PAUSED_FOR_HUMAN | FAILED
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    pause_reason: str | None = None
    external_url: str | None = None
    screenshot_path: str | None = None


class BaseBrowserAdapter(ABC):
    """Contract shared by ChatGPT, Gemini, Claude, Flow, YouTube Studio & Research adapters.

    No adapter uses mandatory API keys. All web adapters operate through the
    persistent authenticated Playwright Chromium profile.
    """

    service_key: str
    adapter_name: str
    url: str

    @abstractmethod
    def check_session(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def manual_fallback(self, task_payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError
