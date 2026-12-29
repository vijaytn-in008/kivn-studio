"""Subprocess worker for Kokoro-ONNX (runs once, writes WAV, exits to free 100% RAM).

Supports two modes:
- full: single deduplicated script with gentle sentence pauses.
- scene_sync: synthesizes each scene's narration separately, trims/dedupes repeats,
  pads short lines with silence to match the exact clip cut, and gently time-fits
  slightly long lines (atempo capped at 1.28x so voice stays natural, never rushed).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")

MAX_NATURAL_TEMPO = 1.28


def _apply_pronunciations(text: str, pronunciations: dict[str, str]) -> str:
    """Apply channel pronunciation dictionary (e.g. Calkith -> Cal-kith) before TTS."""
    out = text or ""
    for term, phonetic in (pronunciations or {}).items():
        clean_term = str(term or "").strip()
        clean_phon = str(phonetic or "").strip()
        if not clean_term or not clean_phon:
            continue
        out = re.sub(rf"\b{re.escape(clean_term)}\b", clean_phon, out, flags=re.IGNORECASE)
    return out


def _dedupe_sentences(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    seen: set[str] = set()
    kept: list[str] = []
    for sent in sentences:
        norm = re.sub(r"[^a-z0-9]+", " ", sent.lower()).strip()
        if not norm or norm in seen:
            continue
        seen.add(norm)
        kept.append(sent.strip())
    return " ".join(kept)


def _split_chunks(text: str, max_chars: int = 300) -> list[str]:
    clean = _dedupe_sentences(text)
    if not clean:
        return []
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    chunks: list[str] = []
    cur = ""
    for sent in sentences:
        if not sent:
            continue
        if len(cur) + len(sent) + 1 <= max_chars:
            cur = f"{cur} {sent}".strip()
        else:
            if cur:
                chunks.append(cur)
            cur = sent
    if cur:
        chunks.append(cur)
    return chunks


def _apply_atempo(samples, sample_rate: int, tempo: float):
    """Apply pitch-preserving FFmpeg atempo cleanly to a 1D float32 numpy array."""
    import numpy as np
    import soundfile as sf

    if tempo <= 1.01:
        return samples
    with tempfile.TemporaryDirectory(prefix="kivn_tempo_") as td:
        src = Path(td) / "in.wav"
        dst = Path(td) / "out.wav"
        sf.write(str(src), samples, sample_rate)
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-filter:a", f"atempo={tempo:.4f}", str(dst)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not dst.exists():
            return samples
        out, _ = sf.read(str(dst), dtype="float32")
        if out.ndim > 1:
            out = out.mean(axis=1)
        return np.asarray(out, dtype=np.float32)


def main() -> int:
    payload = json.loads(sys.stdin.read())
    model_path = Path(payload["model_path"])
    voices_path = Path(payload["voices_path"])
    out_wav = Path(payload["output_path"])
    voice = str(payload.get("voice") or "am_onyx")
    speed = float(payload.get("speed") or 0.98)
    lang = "en-gb" if voice.startswith("b") else "en-us"
    segments = payload.get("segments") or []
    pronunciations = payload.get("pronunciations") or {}

    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro

    kokoro = Kokoro(str(model_path), str(voices_path))
    sample_rate = 24000
    scene_report: list[dict] = []
    warnings: list[str] = []

    if segments:
        parts: list[np.ndarray] = []
        seen_global: set[str] = set()
        for seg in segments:
            s_num = int(seg.get("scene_number") or 0)
            target_sec = float(seg.get("target_sec") or 0.0)
            raw_text = str(seg.get("text") or "").strip()

            # Deduplicate sentences even across adjacent scenes
            deduped = _dedupe_sentences(raw_text)
            uniq_sents = []
            for sent in re.split(r"(?<=[.!?])\s+", deduped):
                norm = re.sub(r"[^a-z0-9]+", " ", sent.lower()).strip()
                if not norm or norm in seen_global:
                    continue
                seen_global.add(norm)
                uniq_sents.append(sent.strip())
            clean_text = _apply_pronunciations(" ".join(uniq_sents), pronunciations)

            if not clean_text:
                if target_sec > 0:
                    parts.append(np.zeros(int(sample_rate * target_sec), dtype=np.float32))
                scene_report.append(
                    {"scene_number": s_num, "target_sec": round(target_sec, 2), "raw_sec": 0.0, "final_sec": round(target_sec, 2), "tempo": 1.0, "fits": True, "skipped_empty": True}
                )
                continue

            samples, sr = kokoro.create(clean_text, voice=voice, speed=speed, lang=lang)
            sample_rate = sr
            arr = np.asarray(samples, dtype=np.float32)
            raw_sec = len(arr) / float(sample_rate)
            tempo = 1.0
            fits = True

            if target_sec > 0.2:
                if raw_sec > target_sec:
                    needed = raw_sec / target_sec
                    tempo = min(MAX_NATURAL_TEMPO, needed)
                    arr = _apply_atempo(arr, sample_rate, tempo)
                    if needed > MAX_NATURAL_TEMPO + 0.03:
                        fits = False
                        warnings.append(
                            f"Scene {s_num}: speech is {raw_sec:.1f}s for a {target_sec:.1f}s clip "
                            f"(sped up to {tempo:.2f}x = {len(arr)/sample_rate:.1f}s). Trim a few words or slow clip slightly for exact sync."
                        )
                cur_sec = len(arr) / float(sample_rate)
                if cur_sec < target_sec:
                    pad = np.zeros(int(round((target_sec - cur_sec) * sample_rate)), dtype=np.float32)
                    arr = np.concatenate([arr, pad])

            final_sec = len(arr) / float(sample_rate)
            parts.append(arr)
            scene_report.append(
                {
                    "scene_number": s_num,
                    "target_sec": round(target_sec, 2),
                    "raw_sec": round(raw_sec, 2),
                    "final_sec": round(final_sec, 2),
                    "tempo": round(tempo, 2),
                    "fits": fits,
                }
            )

        combined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        chunks_count = len(segments)
    else:
        text = _apply_pronunciations(str(payload.get("text") or ""), pronunciations)
        chunks = _split_chunks(text)
        if not chunks:
            raise ValueError("No spoken text provided for TTS synthesis.")
        parts = []
        pause = np.zeros(int(sample_rate * 0.20), dtype=np.float32)
        for idx, chunk in enumerate(chunks):
            samples, sr = kokoro.create(chunk, voice=voice, speed=speed, lang=lang)
            sample_rate = sr
            parts.append(np.asarray(samples, dtype=np.float32))
            if idx < len(chunks) - 1:
                parts.append(pause)
        combined = np.concatenate(parts) if len(parts) > 1 else parts[0]
        chunks_count = len(chunks)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), combined, sample_rate)
    duration_sec = round(len(combined) / float(sample_rate), 2)
    print(
        json.dumps(
            {
                "ok": True,
                "output_path": str(out_wav),
                "sample_rate": sample_rate,
                "duration_sec": duration_sec,
                "chunks": chunks_count,
                "voice": voice,
                "lang": lang,
                "mode": "scene_sync" if segments else "full",
                "scene_report": scene_report,
                "warnings": warnings,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
