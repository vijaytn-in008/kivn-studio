"""Local offline Kokoro-ONNX TTS wrapper tuned for Intel i3 / 8 GB RAM.

Uses INT8 quantization (~90 MB model, < 350 MB peak RAM) inside a short-lived
subprocess so 100% of inference RAM is released before FFmpeg renders.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.config import settings

DEFAULT_VOICE = "am_onyx"

VOICE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "am_onyx",
        "label": "Onyx — Strong Deep American Male (Recommended for Calkith)",
        "gender": "male",
        "accent": "American (en-us)",
        "recommended": True,
        "notes": "Deep, grounded, strong authoritative coaching voice — crisp technical delivery at 0.98x.",
    },
    {
        "id": "am_michael",
        "label": "Michael — Clear Calm American Male",
        "gender": "male",
        "accent": "American (en-us)",
        "recommended": True,
        "notes": "Steady, articulate coaching male voice with warm low-end presence.",
    },
    {
        "id": "am_fenrir",
        "label": "Fenrir — Strong Bold American Male",
        "gender": "male",
        "accent": "American (en-us)",
        "recommended": True,
        "notes": "Strong, commanding low-register coaching voice ideal for energetic Shorts cues.",
    },
    {
        "id": "am_adam",
        "label": "Adam — Crisp Direct American Male",
        "gender": "male",
        "accent": "American (en-us)",
        "recommended": False,
        "notes": "Clean, punchy American male narration.",
    },
    {
        "id": "bm_george",
        "label": "George — British Male (Calm Documentary)",
        "gender": "male",
        "accent": "British (en-gb)",
        "recommended": False,
        "notes": "Composed, clear documentary male coaching voice.",
    },
    {
        "id": "bf_emma",
        "label": "Emma — British Female (Calm Coaching)",
        "gender": "female",
        "accent": "British (en-gb)",
        "recommended": False,
        "notes": "Calm, articulate female coaching voice.",
    },
    {
        "id": "af_heart",
        "label": "Heart — American Female (Warm & Expressive)",
        "gender": "female",
        "accent": "American (en-us)",
        "recommended": False,
        "notes": "Smooth, encouraging, natural cadence.",
    },
]


def _model_dir() -> Path:
    return settings.data_dir / "models" / "kokoro"


def _find_model_file() -> Path | None:
    d = _model_dir()
    for fname in ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.fp16.onnx", "kokoro-v1.0.onnx"):
        p = d / fname
        if p.exists() and p.stat().st_size > 10_000_000:
            return p
    return None


def _find_voices_file() -> Path | None:
    p = _model_dir() / "voices-v1.0.bin"
    return p if (p.exists() and p.stat().st_size > 1_000_000) else None


def get_tts_status() -> dict[str, Any]:
    pkg_ok = (
        importlib.util.find_spec("kokoro_onnx") is not None
        and importlib.util.find_spec("soundfile") is not None
    )
    model_path = _find_model_file()
    voices_path = _find_voices_file()
    return {
        "engine": "kokoro-onnx",
        "package_installed": pkg_ok,
        "model_ready": model_path is not None,
        "voices_ready": voices_path is not None,
        "ready": bool(pkg_ok and model_path and voices_path),
        "model_file": model_path.name if model_path else None,
        "default_voice": DEFAULT_VOICE,
        "voices": VOICE_CATALOG,
    }


def synthesize_voiceover(
    *,
    text: str = "",
    output_wav: Path,
    voice: str = DEFAULT_VOICE,
    speed: float = 0.98,
    segments: list[dict[str, Any]] | None = None,
    pronunciations: dict[str, str] | None = None,
    timeout_sec: int = 180,
) -> dict[str, Any]:
    status = get_tts_status()
    if not status["ready"]:
        return {
            "ok": False,
            "error": (
                f"Kokoro-ONNX is not ready yet (package={status['package_installed']}, "
                f"model={status['model_ready']}, voices={status['voices_ready']})."
            ),
        }

    valid_ids = {v["id"] for v in VOICE_CATALOG}
    chosen_voice = voice if voice in valid_ids else DEFAULT_VOICE
    model_path = _find_model_file()
    voices_path = _find_voices_file()
    payload = json.dumps(
        {
            "model_path": str(model_path),
            "voices_path": str(voices_path),
            "output_path": str(output_wav),
            "text": text,
            "segments": segments or [],
            "pronunciations": pronunciations or {},
            "voice": chosen_voice,
            "speed": max(0.75, min(1.25, float(speed))),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.adapters.tts.kokoro_worker"],
        input=payload,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        cwd=str(Path(__file__).resolve().parents[3]),
        check=False,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": f"Kokoro TTS failed: {(proc.stderr or proc.stdout)[-500:]}"}

    last_line = next((ln for ln in reversed((proc.stdout or "").splitlines()) if ln.strip().startswith("{")), "")
    if not last_line:
        return {"ok": False, "error": "Kokoro worker returned no JSON status."}
    try:
        return json.loads(last_line)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid Kokoro worker JSON: {exc}"}
