"""Repository privacy guard — fails if tracked code files leak local/personal paths."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
SCAN_EXTS = {".py", ".ts", ".tsx", ".js", ".json", ".sh", ".yml", ".yaml", ".toml", ".md"}
IGNORED_PREFIXES = ("docs/", "prompts/")

FORBIDDEN_PATTERNS = [
    ("unix_home", re.compile(r"/home/[a-zA-Z0-9._-]+")),
    ("macos_users", re.compile(r"/Users/[a-zA-Z0-9._-]+")),
    ("windows_drive", re.compile(r"[A-Za-z]:\\\\")),
    ("unix_root_dir", re.compile(r"/root/[a-zA-Z0-9._-]+")),
    ("desktop_path", re.compile(r"\bDesktop/")),
    ("documents_path", re.compile(r"\bDocuments/")),
]


def _tracked_source_files() -> list[Path]:
    res = subprocess.run(
        ["git", "ls-files"],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    out: list[Path] = []
    for line in res.stdout.splitlines():
        rel = line.strip()
        if not rel or rel.startswith(IGNORED_PREFIXES):
            continue
        if rel.endswith("test_repo_privacy.py"):
            continue
        p = ROOT_DIR / rel
        if p.exists() and p.is_file() and (p.suffix in SCAN_EXTS or p.name == ".env.example"):
            out.append(p)
    return out


def test_no_personal_or_absolute_local_paths_in_tracked_code():
    violations: list[str] = []
    for path in _tracked_source_files():
        rel = path.relative_to(ROOT_DIR).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in FORBIDDEN_PATTERNS:
                if pat.search(line):
                    violations.append(f"{rel}:{lineno} [{label}]: {line.strip()[:120]}")
    assert not violations, "Personal/local absolute path leak(s) found:\n" + "\n".join(violations)
