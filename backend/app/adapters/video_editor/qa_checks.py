"""Automated video & audio QA checks using real ffprobe + FFmpeg filters.

Never fabricates visual semantic passes: checks that require human eyes (character
appearance, exercise form accuracy, unintended text/artifacts, script alignment)
are explicitly surfaced as `WARNING` items requiring Human Review.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any


def _probe(path: Path) -> dict[str, Any] | None:
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def check_audio_track(audio_path: Path) -> dict[str, Any]:
    """Basic ffprobe + silencedetect check for uploaded narration audio."""
    info = _probe(audio_path)
    if not info:
        return {"ok": False, "error": "Invalid or unreadable audio file."}
    streams = info.get("streams") or []
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not a_stream:
        return {"ok": False, "error": "File contains no audio stream."}
    dur = float(a_stream.get("duration") or (info.get("format") or {}).get("duration") or 0)

    sil_proc = subprocess.run(
        ["ffmpeg", "-i", str(audio_path), "-af", "silencedetect=noise=-35dB:d=1.5", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    silence_starts = re.findall(r"silence_start:\s*([0-9.]+)", sil_proc.stderr or "")
    return {
        "ok": True,
        "duration_sec": round(dur, 2),
        "codec": a_stream.get("codec_name"),
        "sample_rate": a_stream.get("sample_rate"),
        "long_silence_count": len(silence_starts),
        "warning": "Long silence gaps detected — review pacing." if len(silence_starts) > 1 else None,
    }


def _check_srt_timing(subtitle_path: Path | None, video_dur: float) -> dict[str, Any]:
    if not subtitle_path or not subtitle_path.exists():
        return {"check": "subtitles", "status": "WARNING", "detail": "No subtitle (.ass / .srt) file attached — captions missing."}
    text = subtitle_path.read_text(encoding="utf-8", errors="replace")
    if subtitle_path.suffix.lower() == ".ass":
        ass_times = re.findall(r"Dialogue:\s*\d+,(\d+):(\d{2}):(\d{2})\.(\d{2}),(\d+):(\d{2}):(\d{2})\.(\d{2}),", text)
        if not ass_times:
            return {"check": "subtitles", "status": "FAIL", "detail": "ASS subtitle file has no Dialogue cues."}
        last = ass_times[-1]
        end_sec = int(last[4]) * 3600 + int(last[5]) * 60 + int(last[6]) + int(last[7]) / 100.0
        if video_dur > 0 and end_sec > video_dur + 1.5:
            return {"check": "subtitles", "status": "WARNING", "detail": f"Last .ass caption ends at {end_sec:.1f}s (> {video_dur:.1f}s)."}
        return {"check": "subtitles", "status": "PASS", "detail": f"{len(ass_times)} sharp .ass cue(s) synced ({end_sec:.1f}s / {video_dur:.1f}s)."}
    times = re.findall(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})", text)
    if not times:
        return {"check": "subtitles", "status": "FAIL", "detail": "Subtitle file has no valid SRT timestamp cues."}
    last = times[-1]
    end_sec = int(last[4]) * 3600 + int(last[5]) * 60 + int(last[6]) + int(last[7]) / 1000.0
    if video_dur > 0 and end_sec > video_dur + 1.5:
        return {
            "check": "subtitles",
            "status": "WARNING",
            "detail": f"Last caption ends at {end_sec:.1f}s, beyond video duration ({video_dur:.1f}s).",
        }
    return {
        "check": "subtitles",
        "status": "PASS",
        "detail": f"{len(times)} caption cue(s) aligned within video duration ({end_sec:.1f}s / {video_dur:.1f}s).",
    }


def run_qa_report(
    *,
    video_path: Path,
    expected_scenes: int,
    verified_clip_scenes: int,
    subtitle_path: Path | None = None,
    require_vertical: bool = True,
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    # 1. Missing scenes check
    if expected_scenes == 0:
        checks.append({"check": "missing_scenes", "status": "WARNING", "detail": "No planned scenes defined for comparison."})
    elif verified_clip_scenes < expected_scenes:
        checks.append(
            {
                "check": "missing_scenes",
                "status": "FAIL",
                "detail": f"Missing clips: {verified_clip_scenes}/{expected_scenes} scenes have verified clips.",
            }
        )
    else:
        checks.append(
            {
                "check": "missing_scenes",
                "status": "PASS",
                "detail": f"All {expected_scenes} planned scene(s) have verified clips.",
            }
        )

    # 2. Container, resolution & aspect ratio
    info = _probe(video_path)
    if not info:
        checks.append({"check": "media_integrity", "status": "FAIL", "detail": "ffprobe could not read rendered video."})
        return {"overall": "FAIL", "checks": checks}

    streams = info.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream:
        checks.append({"check": "video_stream", "status": "FAIL", "detail": "No video stream found."})
        return {"overall": "FAIL", "checks": checks}

    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    dur = float(v_stream.get("duration") or (info.get("format") or {}).get("duration") or 0)

    if require_vertical:
        ratio = w / h if h else 0
        if h > w and abs(ratio - (9 / 16)) < 0.04:
            checks.append({"check": "aspect_ratio", "status": "PASS", "detail": f"Vertical 9:16 verified ({w}×{h}, {dur:.2f}s)."})
        else:
            checks.append({"check": "aspect_ratio", "status": "FAIL", "detail": f"Expected 9:16 vertical, got {w}×{h}."})
    else:
        ratio = w / h if h else 0
        if w > h and abs(ratio - (16 / 9)) < 0.05:
            checks.append({"check": "aspect_ratio", "status": "PASS", "detail": f"Landscape 16:9 verified ({w}×{h}, {dur:.2f}s)."})
        else:
            checks.append({"check": "aspect_ratio", "status": "FAIL", "detail": f"Expected 16:9 landscape, got {w}×{h}."})

    # 3. Black frames detection (real FFmpeg filter)
    blk = subprocess.run(
        ["ffmpeg", "-i", str(video_path), "-vf", "blackdetect=d=0.4:pix_th=0.10", "-an", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    blacks = re.findall(r"black_duration:([0-9.]+)", blk.stderr or "")
    if blacks:
        checks.append(
            {
                "check": "black_frames",
                "status": "WARNING",
                "detail": f"Detected {len(blacks)} dark/black interval(s) (longest: {max(float(b) for b in blacks):.2f}s).",
            }
        )
    else:
        checks.append({"check": "black_frames", "status": "PASS", "detail": "No sustained black frames detected."})

    # 4. Audio check
    if not a_stream:
        checks.append({"check": "audio", "status": "WARNING", "detail": "Rendered video has no audio track."})
    else:
        sil = subprocess.run(
            ["ffmpeg", "-i", str(video_path), "-af", "silencedetect=noise=-40dB:d=2.0", "-vn", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        sil_hits = re.findall(r"silence_duration:\s*([0-9.]+)", sil.stderr or "")
        if sil_hits:
            checks.append(
                {
                    "check": "audio",
                    "status": "WARNING",
                    "detail": f"Audio present, but {len(sil_hits)} long silence gap(s) (>=2s) detected.",
                }
            )
        else:
            checks.append({"check": "audio", "status": "PASS", "detail": "Audio stream present with no long dead-air gaps."})

    # 5. Subtitles check
    checks.append(_check_srt_timing(subtitle_path, dur))

    # 6. Mandatory human visual checks (never faked!)
    for key, label in (
        ("character_consistency", "Confirm same character appearance across every scene."),
        ("exercise_form_safety", "Verify all calisthenics/movement demonstrations are safe and accurate."),
        ("artifacts_and_text", "Check for unintended AI text, warped limbs, or visual glitches."),
        ("script_consistency", "Confirm scenes match the approved narration and hook pacing."),
    ):
        checks.append({"check": key, "status": "WARNING", "detail": f"Manual review required: {label}"})

    statuses = {c["status"] for c in checks}
    overall = "FAIL" if "FAIL" in statuses else "WARNING" if "WARNING" in statuses else "PASS"
    return {
        "overall": overall,
        "duration_sec": round(dur, 2),
        "width": w,
        "height": h,
        "checks": checks,
    }
