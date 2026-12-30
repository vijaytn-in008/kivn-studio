from __future__ import annotations

from pathlib import Path
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[2]


def _resolve_path(value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return (ROOT_DIR / path).resolve()


def _detect_chromium_executable() -> str:
    """Reuse an already-installed Chromium binary to avoid duplicate downloads."""
    candidates: list[Path] = []
    cache_dir = Path.home() / ".cache" / "ms-playwright"
    if cache_dir.exists():
        for match in sorted(cache_dir.glob("chromium-*/chrome-linux*/chrome"), reverse=True):
            candidates.append(match)
        for match in sorted(cache_dir.glob("chromium-*/chrome-linux/chrome"), reverse=True):
            candidates.append(match)
    for system_path in (
        Path("/usr/bin/google-chrome-stable"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    ):
        candidates.append(system_path)
    for candidate in candidates:
        try:
            if candidate.exists() and candidate.is_file():
                return str(candidate.resolve())
        except OSError:
            continue
    return ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    creatoros_host: str = "127.0.0.1"
    creatoros_port: int = 8000
    creatoros_data_dir: str = Field(
        default="./storage",
        validation_alias=AliasChoices("KIVN_DATA_DIR", "KIVN_STORAGE_DIR", "CREATOROS_DATA_DIR"),
    )
    creatoros_db_path: str = Field(
        default="./storage/db/creatoros.sqlite",
        validation_alias=AliasChoices("KIVN_DB_PATH", "CREATOROS_DB_PATH"),
    )
    creatoros_log_dir: str = Field(
        default="./storage/logs",
        validation_alias=AliasChoices("KIVN_LOG_DIR", "CREATOROS_LOG_DIR"),
    )

    # Persistent authenticated browser settings (NO API keys required)
    browser_profile_dir: str = Field(
        default="./storage/browser_profiles/creatoros_chrome",
        validation_alias=AliasChoices("KIVN_BROWSER_PROFILE_DIR", "BROWSER_PROFILE_DIR"),
    )
    browser_headless: bool = False
    browser_executable_path: str = ""
    browser_max_idle_tabs: int = 2
    browser_default_timeout_ms: int = 25000

    # Hardware guardrails (Intel i3 / 8 GB RAM)
    max_concurrent_jobs: int = 1
    ram_warning_percent: float = 82.0
    ram_pause_percent: float = 92.0

    seed_sample_data: bool = True

    @property
    def data_dir(self) -> Path:
        return _resolve_path(self.creatoros_data_dir)

    @property
    def db_path(self) -> Path:
        return _resolve_path(self.creatoros_db_path)

    @property
    def log_dir(self) -> Path:
        return _resolve_path(self.creatoros_log_dir)

    @property
    def profile_dir(self) -> Path:
        return _resolve_path(self.browser_profile_dir)

    @property
    def profiles_root(self) -> Path:
        return self.profile_dir.parent

    def account_profile_path(self, profile_dir_name: str) -> Path:
        safe = "".join(c for c in profile_dir_name if c.isalnum() or c in ("-", "_"))
        if not safe:
            raise ValueError("Invalid profile directory name.")
        path = (self.profiles_root / safe).resolve()
        if path.parent != self.profiles_root.resolve():
            raise ValueError("Profile path escapes profiles root.")
        path.mkdir(parents=True, exist_ok=True)
        try:
            path.chmod(0o700)
        except OSError:
            pass
        return path

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def resolved_browser_executable(self) -> str:
        if self.browser_executable_path:
            return self.browser_executable_path
        return _detect_chromium_executable()

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.db_path.parent,
            self.log_dir,
            self.profile_dir,
            self.screenshots_dir,
            self.data_dir / "channels",
            self.data_dir / "projects",
        ):
            path.mkdir(parents=True, exist_ok=True)
            if path in (self.data_dir, self.db_path.parent, self.profile_dir, self.screenshots_dir):
                try:
                    path.chmod(0o700)
                except OSError:
                    pass


settings = Settings()
