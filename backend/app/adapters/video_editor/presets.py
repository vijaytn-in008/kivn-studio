"""Reusable YouTube Shorts (9:16) & Long-Form (16:9) editing presets (tuned for Intel i3 / 8 GB RAM)."""
from __future__ import annotations

EDITING_PRESETS: dict[str, dict] = {
    "youtube_shorts_1080x1920": {
        "name": "youtube_shorts_1080x1920",
        "label": "YouTube Shorts 1080×1920 (Full HD 9:16)",
        "format": "short",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "ffmpeg_preset": "veryfast",
        "crf": 18,
        "voiceover_volume": 1.0,
        "music_volume": 0.14,
        "normalize_audio": True,
        "transition_fade_sec": 0.2,
    },
    "youtube_shorts_720x1280_fast": {
        "name": "youtube_shorts_720x1280_fast",
        "label": "YouTube Shorts 720×1280 (Fast Draft 9:16 for i3)",
        "format": "short",
        "width": 720,
        "height": 1280,
        "fps": 30,
        "ffmpeg_preset": "ultrafast",
        "crf": 22,
        "voiceover_volume": 1.0,
        "music_volume": 0.14,
        "normalize_audio": True,
        "transition_fade_sec": 0.2,
    },
    "youtube_long_1920x1080": {
        "name": "youtube_long_1920x1080",
        "label": "YouTube Long-Form 1920×1080 (Full HD 16:9)",
        "format": "long",
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "ffmpeg_preset": "veryfast",
        "crf": 18,
        "voiceover_volume": 1.0,
        "music_volume": 0.12,
        "normalize_audio": True,
        "transition_fade_sec": 0.25,
    },
    "youtube_long_1280x720_fast": {
        "name": "youtube_long_1280x720_fast",
        "label": "YouTube Long-Form 1280×720 (Fast Draft 16:9 for i3)",
        "format": "long",
        "width": 1280,
        "height": 720,
        "fps": 30,
        "ffmpeg_preset": "ultrafast",
        "crf": 22,
        "voiceover_volume": 1.0,
        "music_volume": 0.12,
        "normalize_audio": True,
        "transition_fade_sec": 0.25,
    },
}


VISUAL_STYLE_GRADES: dict[str, dict] = {
    "natural": {
        "name": "natural",
        "label": "Natural (No Color Grade)",
        "filter": "",
    },
    "obsidian_matte": {
        "name": "obsidian_matte",
        "label": "Obsidian Matte (Calm Minimalist Dark)",
        "filter": "eq=contrast=1.06:brightness=-0.02:saturation=0.88,colorbalance=bs=0.03:bm=0.02",
    },
    "warm_editorial": {
        "name": "warm_editorial",
        "label": "Warm Editorial (Matt D'Avella / Studio Calm)",
        "filter": "eq=contrast=1.05:brightness=0.01:saturation=0.92,colorbalance=rs=0.04:gs=0.01:bs=-0.03",
    },
    "crisp_high_contrast": {
        "name": "crisp_high_contrast",
        "label": "Crisp Form Check (High Contrast Clarity)",
        "filter": "eq=contrast=1.12:brightness=0.0:saturation=1.02,unsharp=3:3:0.5:3:3:0.0",
    },
    "monochrome_sketch": {
        "name": "monochrome_sketch",
        "label": "Monochrome Pencil Sketch (hue=s=0)",
        "filter": "hue=s=0,eq=contrast=1.08:brightness=0.01",
    },
}


def default_preset_for_format(video_format: str) -> str:
    return "youtube_long_1280x720_fast" if video_format == "long" else "youtube_shorts_1080x1920"
