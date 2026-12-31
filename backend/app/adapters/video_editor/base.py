"""Pluggable video editing engine contract (FFmpeg default; browser/desktop pluggable later)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ClipInput:
    path: Path
    scene_number: int
    start_sec: float = 0.0
    end_sec: float | None = None
    greyscale: bool = False
    fit_mode: str = "crop_fill"  # crop_fill | brand_frame | blur_bg | split_stack
    canvas_bg_hex: str = "#F4F3EE"
    card_surface_hex: str = "#FFFFFF"
    card_border_hex: str = "#191B18"
    cut_transition_style: str = "hard_cut"  # hard_cut | crossfade | subtle_zoompan
    stretch_to_sec: float | None = None


@dataclass
class AudioSegmentInput:
    path: Path
    start_ms: int = 0
    in_ms: int = 0
    out_ms: int | None = None
    volume: float = 1.0


@dataclass
class RenderRequest:
    output_path: Path
    clips: list[ClipInput]
    width: int = 1080
    height: int = 1920
    fps: int = 30
    voiceover_path: Path | None = None
    voiceover_volume: float = 1.0
    voiceover_start_sec: float = 0.0
    voiceover_end_sec: float | None = None
    music_path: Path | None = None
    music_volume: float = 0.14
    audio_segments: list[AudioSegmentInput] = field(default_factory=list)
    keep_clip_audio: bool = False
    subtitle_path: Path | None = None
    hud_overlay_path: Path | None = None
    logo_path: Path | None = None
    intro_path: Path | None = None
    outro_path: Path | None = None
    disclaimer_text: str = ""
    disclaimer_duration_sec: float = 3.0
    title_overlay: str = ""
    transition_fade_sec: float = 0.25
    normalize_audio: bool = True
    use_sidechain_ducking: bool = True
    music_fade_in_sec: float = 0.25
    music_fade_out_sec: float = 1.2
    music_envelope_segments: list[dict[str, Any]] = field(default_factory=list)
    elevation_stinger_path: Path | None = None
    elevation_stinger_start_sec: float = 0.0
    corner_badges: list[dict[str, Any]] = field(default_factory=list)
    style_grade: str = "natural"
    preset_name: str = "youtube_shorts_1080x1920"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RenderResult:
    success: bool
    output_path: Path | None
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    size_bytes: int = 0
    command_preview: str = ""
    error: str | None = None


class BaseVideoEditor(ABC):
    backend_name: str

    @abstractmethod
    def render(self, req: RenderRequest) -> RenderResult:
        raise NotImplementedError
