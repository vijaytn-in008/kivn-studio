"""Isolated browser-first adapter for https://gemini.google.com."""
from __future__ import annotations

from pathlib import Path

from app.adapters.base import AdapterResult
from app.adapters.web_chat_runner import run_web_chat_prompt

ADAPTER_DIR = Path(__file__).parent


def run_prompt(
    prompt_text: str,
    account_key: str | None = None,
    reference_image_paths: list[str] | None = None,
    expected_stage_contract: str | None = None,
) -> AdapterResult:
    kwargs = {
        "service_key": "gemini",
        "adapter_dir": ADAPTER_DIR,
        "prompt_text": prompt_text,
        "account_key": account_key,
        "reference_image_paths": reference_image_paths,
    }
    if expected_stage_contract is not None:
        kwargs["expected_stage_contract"] = expected_stage_contract
    return run_web_chat_prompt(**kwargs)
