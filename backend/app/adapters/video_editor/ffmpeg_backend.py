"""FFmpeg 7.1.x implementation of BaseVideoEditor (vertical 9:16 YouTube Shorts).

Processes scenes sequentially with `-preset veryfast` / `ultrafast` to protect
Intel i3 / 8 GB RAM laptops.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.adapters.video_editor.ass_captions import FONTS_DIR
from app.adapters.video_editor.base import BaseVideoEditor, RenderRequest, RenderResult
from app.adapters.video_editor.presets import EDITING_PRESETS, VISUAL_STYLE_GRADES
from app.adapters.video_editor.qa_checks import _probe


def _has_audio(path: Path) -> bool:
    info = _probe(path)
    if not info:
        return False
    return any(s.get("codec_type") == "audio" for s in (info.get("streams") or []))


def measure_clip_mean_db(media_path: Path) -> float | None:
    """Measure average audio dB of a clip via ffmpeg volumedetect (returns None if no audio stream)."""
    if not _has_audio(media_path):
        return None
    proc = subprocess.run(
        ["ffmpeg", "-i", str(media_path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    m = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", proc.stderr or "")
    return float(m.group(1)) if m else None


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def measure_integrated_lufs(audio_path: Path | None) -> float | None:
    """Measure integrated loudness (LUFS) via FFmpeg loudnorm JSON analysis (read-only)."""
    if not audio_path or not audio_path.exists():
        return None
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats",
        "-i", str(audio_path),
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        raw = proc.stderr or ""
        m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", raw, re.DOTALL)
        if not m:
            return None
        info = json.loads(m.group(0))
        val = float(info.get("input_i"))
        if val <= -70.0 or val >= 10.0:
            return None
        return round(val, 2)
    except Exception:  # noqa: BLE001
        return None


def build_linear_mastering_filter(audio_path: Path | None, *, target_lufs: float = -14.0) -> str:
    """Return a uniform static gain shift + peak-safe limiter (`TP=-1.5 dBFS`, `limit=0.84`).

    Preserves exact relative dB contrast between HOOK_PUNCH (+1.5 dB) and SLOW_TEACH (-2.5 dB)
    without single-pass dynamic `loudnorm` squashing.
    """
    measured = measure_integrated_lufs(audio_path)
    if measured is None:
        return "alimiter=limit=0.84:level=disabled"
    delta_db = max(-12.0, min(12.0, round(float(target_lufs) - measured, 2)))
    return f"volume={delta_db:.2f}dB,alimiter=limit=0.84:level=disabled"


def _escape_ffmpeg_path(p: Path) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _normalize_brand_card(
    src: Path,
    out_seg: Path,
    width: int,
    height: int,
    fps: int,
    ff_preset: str,
    crf: str,
    default_img_sec: float = 2.0,
) -> tuple[bool, str]:
    """Normalize an intro/outro image or video bumper into matching WxH, fps, stereo 48kHz MP4."""
    is_img = src.suffix.lower() in IMAGE_EXTS
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=#090A0C,"
        f"fps={fps},setsar=1"
    )
    cmd = ["ffmpeg", "-y"]
    if is_img:
        cmd += ["-loop", "1", "-t", f"{default_img_sec:.2f}", "-i", str(src)]
        cmd += ["-f", "lavfi", "-t", f"{default_img_sec:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        cmd += [
            "-vf", vf,
            "-c:v", "libx264", "-preset", ff_preset, "-crf", crf, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-map", "0:v:0", "-map", "1:a:0", "-shortest",
            str(out_seg),
        ]
    else:
        cmd += ["-i", str(src)]
        has_aud = _has_audio(src)
        if not has_aud:
            cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000", "-shortest"]
        cmd += [
            "-vf", vf,
            "-c:v", "libx264", "-preset", ff_preset, "-crf", crf, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
        ]
        if not has_aud:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd.append(str(out_seg))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0:
        return False, proc.stderr[-500:]
    return True, ""


def _render_disclaimer_card(
    text: str,
    out_png: Path,
    width: int,
    height: int,
) -> None:
    """Create a clean Obsidian commentary/fair-use/educational disclaimer frame via Pillow."""
    import textwrap
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (width, height), (9, 10, 12))
    draw = ImageDraw.Draw(img)
    is_landscape = width > height
    title_sz = max(24, int(height * (0.048 if is_landscape else 0.032)))
    body_sz = max(16, int(height * (0.030 if is_landscape else 0.022)))
    try:
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", title_sz)
        body_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", body_sz)
    except OSError:
        title_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    pad_x = int(width * 0.1)
    wrap_w = 56 if is_landscape else 34
    lines = textwrap.wrap(text.strip(), width=wrap_w)[:10]
    line_h = int(body_sz * 1.45)
    total_h = title_sz + 32 + len(lines) * line_h
    y = max(40, (height - total_h) // 2)

    draw.rectangle([pad_x, y - 18, pad_x + 76, y - 11], fill=(130, 153, 181))
    draw.text((pad_x, y), "DISCLAIMER & ATTRIBUTION", font=title_font, fill=(241, 240, 237))
    y += title_sz + 32
    for ln in lines:
        draw.text((pad_x, y), ln, font=body_font, fill=(185, 190, 199))
        y += line_h
    img.save(out_png, format="PNG")


class FFmpegVideoEditor(BaseVideoEditor):
    backend_name = "ffmpeg"

    def render(self, req: RenderRequest) -> RenderResult:
        if not req.clips:
            return RenderResult(success=False, output_path=None, error="No clips supplied for rendering.")
        if not shutil.which("ffmpeg"):
            return RenderResult(success=False, output_path=None, error="FFmpeg binary not found on PATH.")

        preset = EDITING_PRESETS.get(req.preset_name, EDITING_PRESETS["youtube_shorts_1080x1920"])
        ff_preset = preset["ffmpeg_preset"]
        crf = str(preset["crf"])
        inter_crf = "16"  # Near-lossless intermediates prevent double-compression loss on final mix
        req.output_path.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="kivn_edit_") as tmp_dir:
            tmp = Path(tmp_dir)
            norm_clips: list[Path] = []

            # Optional reusable channel intro bumper (image=2s or video)
            if req.intro_path and req.intro_path.exists():
                intro_seg = tmp / "seg_00_intro.mp4"
                ok_intro, err_intro = _normalize_brand_card(
                    req.intro_path, intro_seg, req.width, req.height, req.fps, ff_preset, inter_crf, default_img_sec=2.0
                )
                if not ok_intro:
                    return RenderResult(success=False, output_path=None, error=f"Intro card failed: {err_intro}")
                norm_clips.append(intro_seg)

            # Optional start disclaimer card (for stock/reference clips & educational/commentary videos)
            if req.disclaimer_text.strip():
                disc_png = tmp / "disclaimer.png"
                disc_seg = tmp / "seg_00_disclaimer.mp4"
                _render_disclaimer_card(req.disclaimer_text.strip(), disc_png, req.width, req.height)
                ok_disc, err_disc = _normalize_brand_card(
                    disc_png,
                    disc_seg,
                    req.width,
                    req.height,
                    req.fps,
                    ff_preset,
                    inter_crf,
                    default_img_sec=max(1.5, min(8.0, float(req.disclaimer_duration_sec or 3.0))),
                )
                if not ok_disc:
                    return RenderResult(success=False, output_path=None, error=f"Disclaimer card failed: {err_disc}")
                norm_clips.append(disc_seg)

            # Step 1: Normalize & trim each clip sequentially to matching WxH, fps, yuv420p, stereo 48kHz
            for idx, clip in enumerate(req.clips, start=1):
                if not clip.path.exists():
                    return RenderResult(success=False, output_path=None, error=f"Missing clip file: {clip.path}")
                out_seg = tmp / f"seg_{idx:02d}.mp4"
                fit = (getattr(clip, "fit_mode", "crop_fill") or "crop_fill").lower()
                bw = ",hue=s=0" if getattr(clip, "greyscale", False) else ""

                cmd = ["ffmpeg", "-y"]
                if clip.start_sec > 0:
                    cmd += ["-ss", f"{clip.start_sec:.3f}"]
                cmd += ["-i", str(clip.path)]
                if clip.end_sec is not None and clip.end_sec > clip.start_sec:
                    cmd += ["-t", f"{(clip.end_sec - clip.start_sec):.3f}"]

                has_aud = _has_audio(clip.path)
                if not has_aud:
                    cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000", "-shortest"]

                # Optional smooth timing sync when clip is shorter than its narration slot (gentle slow-mo up to 1.45x + clone hold)
                sync_flt = ""
                stretch_sec = getattr(clip, "stretch_to_sec", None)
                out_dur_limit: float | None = None
                if stretch_sec and stretch_sec > 0.1:
                    c_info = _probe(clip.path) or {}
                    src_dur = float((c_info.get("format") or {}).get("duration") or 0.0)
                    avail_dur = max(0.1, src_dur - float(clip.start_sec or 0.0))
                    if stretch_sec > avail_dur + 0.08:
                        ratio = min(1.45, stretch_sec / avail_dur)
                        stretched = avail_dur * ratio
                        pad_extra = max(0.0, stretch_sec - stretched)
                        sync_flt = f"setpts={ratio:.4f}*PTS"
                        if pad_extra > 0.04:
                            sync_flt += f",tpad=stop_mode=clone:stop_duration={pad_extra:.3f}"
                        out_dur_limit = stretch_sec
                cut_st = getattr(clip, "cut_transition_style", "hard_cut")
                fade_flt = ",fade=t=in:st=0:d=0.10" if (idx > 1 and cut_st == "crossfade") else ""
                if sync_flt:
                    sync_flt = f"{sync_flt},"

                if fit == "brand_frame":
                    # Center clip in crisp card with thin border over channel canvas (e.g. #FFFFFF/#191B18 on #F4F3EE or dark #090A0C)
                    c_bg = getattr(clip, "canvas_bg_hex", "#F4F3EE") or "#F4F3EE"
                    c_card = getattr(clip, "card_surface_hex", "#FFFFFF") or "#FFFFFF"
                    c_border = getattr(clip, "card_border_hex", "#191B18") or "#191B18"
                    inner_w = int(round(req.width * 0.88)) // 2 * 2
                    inner_h = int(round(req.height * 0.62)) // 2 * 2
                    vf = (
                        f"{sync_flt}scale={inner_w}:{inner_h}:force_original_aspect_ratio=decrease{bw},"
                        f"pad=iw+12:ih+12:6:6:color={c_border},"
                        f"pad=iw+20:ih+20:10:10:color={c_card},"
                        f"pad={req.width}:{req.height}:(ow-iw)/2:(oh-ih)/2:color={c_bg},"
                        f"fps={req.fps},setsar=1{fade_flt}"
                    )
                    cmd += ["-vf", vf]
                elif fit == "blur_bg":
                    fc = (
                        f"[0:v:0]{sync_flt}split=2[bg][fg];"
                        f"[bg]scale={req.width}:{req.height}:force_original_aspect_ratio=increase,"
                        f"crop={req.width}:{req.height},boxblur=20:5{bw}[bgf];"
                        f"[fg]scale={req.width}:{req.height}:force_original_aspect_ratio=decrease{bw}[fgf];"
                        f"[bgf][fgf]overlay=(W-w)/2:(H-h)/2,fps={req.fps},setsar=1{fade_flt}[vout]"
                    )
                    cmd += ["-filter_complex", fc, "-map", "[vout]"]
                    if has_aud:
                        cmd += ["-map", "0:a:0"]
                elif fit == "split_stack":
                    c_bg = getattr(clip, "canvas_bg_hex", "#F4F3EE") or "#F4F3EE"
                    c_border = getattr(clip, "card_border_hex", "#191B18") or "#191B18"
                    half_h = (req.height // 2 - 48) // 2 * 2
                    inner_w = int(round(req.width * 0.90)) // 2 * 2
                    vf = (
                        f"{sync_flt}scale={inner_w}:{half_h}:force_original_aspect_ratio=decrease{bw},"
                        f"pad=iw+10:ih+10:5:5:color={c_border},"
                        f"pad={req.width}:{req.height}:(ow-iw)/2:(oh-ih)/2:color={c_bg},"
                        f"fps={req.fps},setsar=1{fade_flt}"
                    )
                    cmd += ["-vf", vf]
                else:
                    if cut_st == "subtle_zoompan":
                        # Crisp editorial punch-in framing (1.06x crop) for key hooks/form cues
                        vf = (
                            f"{sync_flt}scale={req.width}:{req.height}:force_original_aspect_ratio=increase,"
                            f"crop={req.width}:{req.height},"
                            f"crop=iw*0.94:ih*0.94:iw*0.03:ih*0.03,"
                            f"scale={req.width}:{req.height}{bw},fps={req.fps},setsar=1{fade_flt}"
                        )
                    else:
                        vf = (
                            f"{sync_flt}scale={req.width}:{req.height}:force_original_aspect_ratio=increase,"
                            f"crop={req.width}:{req.height}{bw},fps={req.fps},setsar=1{fade_flt}"
                        )
                    cmd += ["-vf", vf]

                if out_dur_limit is not None:
                    cmd += ["-t", f"{out_dur_limit:.3f}"]

                cmd += [
                    "-c:v", "libx264", "-preset", ff_preset, "-crf", inter_crf, "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                ]
                if not has_aud:
                    if fit != "blur_bg":
                        cmd += ["-map", "0:v:0"]
                    cmd += ["-map", "1:a:0"]
                cmd.append(str(out_seg))

                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
                if proc.returncode != 0:
                    return RenderResult(
                        success=False,
                        output_path=None,
                        command_preview=" ".join(cmd),
                        error=f"Clip normalization failed on Scene {clip.scene_number}: {proc.stderr[-500:]}",
                    )
                norm_clips.append(out_seg)

            # Optional reusable channel outro / end card (image=2.5s or video)
            if req.outro_path and req.outro_path.exists():
                outro_seg = tmp / "seg_99_outro.mp4"
                ok_outro, err_outro = _normalize_brand_card(
                    req.outro_path, outro_seg, req.width, req.height, req.fps, ff_preset, inter_crf, default_img_sec=2.5
                )
                if not ok_outro:
                    return RenderResult(success=False, output_path=None, error=f"Outro card failed: {err_outro}")
                norm_clips.append(outro_seg)

            # Step 2: Concatenate normalized segments
            list_file = tmp / "concat.txt"
            list_file.write_text("\n".join(f"file '{p}'" for p in norm_clips), encoding="utf-8")
            concat_out = tmp / "concat.mp4"
            concat_cmd = [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-c", "copy", str(concat_out),
            ]
            proc = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=120, check=False)
            if proc.returncode != 0:
                return RenderResult(
                    success=False,
                    output_path=None,
                    command_preview=" ".join(concat_cmd),
                    error=f"Concat failed: {proc.stderr[-500:]}",
                )

            # Step 3: Apply voiceover, background music, logo watermark, captions, optional text overlay & loudnorm
            final_cmd = ["ffmpeg", "-y", "-i", str(concat_out)]
            extra_inputs = 1
            vo_idx = None
            mus_idx = None
            stinger_idx = None
            logo_idx = None
            hud_idx = None
            concat_info = _probe(concat_out) or {}
            concat_dur = float((concat_info.get("format") or {}).get("duration") or 0.0)

            if req.voiceover_path and req.voiceover_path.exists():
                if req.voiceover_start_sec > 0:
                    final_cmd += ["-ss", f"{req.voiceover_start_sec:.3f}"]
                if req.voiceover_end_sec is not None and req.voiceover_end_sec > req.voiceover_start_sec:
                    final_cmd += ["-t", f"{(req.voiceover_end_sec - req.voiceover_start_sec):.3f}"]
                final_cmd += ["-i", str(req.voiceover_path)]
                vo_idx = extra_inputs
                extra_inputs += 1

            if req.music_path and req.music_path.exists():
                final_cmd += ["-stream_loop", "-1", "-i", str(req.music_path)]
                mus_idx = extra_inputs
                extra_inputs += 1

            if req.elevation_stinger_path and req.elevation_stinger_path.exists():
                final_cmd += ["-i", str(req.elevation_stinger_path)]
                stinger_idx = extra_inputs
                extra_inputs += 1

            if req.logo_path and req.logo_path.exists():
                final_cmd += ["-i", str(req.logo_path)]
                logo_idx = extra_inputs
                extra_inputs += 1

            if req.hud_overlay_path and req.hud_overlay_path.exists():
                final_cmd += ["-i", str(req.hud_overlay_path)]
                hud_idx = extra_inputs
                extra_inputs += 1

            # Optional top-left corner `X` / `✓` PNG badges synced strictly to scene audio timings
            badge_inputs: list[tuple[int, float, float]] = []
            for b in (req.corner_badges or []):
                bp = Path(b["path"]) if b.get("path") else None
                if bp and bp.exists():
                    final_cmd += ["-i", str(bp)]
                    badge_inputs.append(
                        (
                            extra_inputs,
                            max(0.0, float(b.get("start_sec") or 0.0)),
                            max(0.05, float(b.get("end_sec") or 0.05)),
                        )
                    )
                    extra_inputs += 1

            # Optional multi-track timeline audio segments (millisecond trim/delay/duplicate/volume)
            seg_inputs: list[tuple[int, Any]] = []
            if req.audio_segments:
                for aseg in req.audio_segments:
                    if aseg.path and aseg.path.exists():
                        final_cmd += ["-i", str(aseg.path)]
                        seg_inputs.append((extra_inputs, aseg))
                        extra_inputs += 1

            # Video filters (art/color grade, fade, sharp .ass/.srt captions AFTER scaling, optional text/HUD/logo)
            vf_parts: list[str] = []
            grade_flt = (VISUAL_STYLE_GRADES.get(req.style_grade) or {}).get("filter") or ""
            if grade_flt:
                vf_parts.append(grade_flt)
            if req.transition_fade_sec > 0:
                vf_parts.append(f"fade=t=in:st=0:d={req.transition_fade_sec:.2f}")
            if req.subtitle_path and req.subtitle_path.exists():
                esc_sub = _escape_ffmpeg_path(req.subtitle_path)
                if req.subtitle_path.suffix.lower() == ".ass":
                    esc_fonts = _escape_ffmpeg_path(FONTS_DIR)
                    vf_parts.append(f"ass='{esc_sub}':fontsdir='{esc_fonts}'")
                else:
                    vf_parts.append(
                        f"subtitles='{esc_sub}':force_style='FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,Alignment=2,MarginV=80'"
                    )
            if req.title_overlay.strip():
                safe_title = req.title_overlay.strip().replace(":", "\\:").replace("'", "")[:60]
                vf_parts.append(
                    f"drawtext=text='{safe_title}':fontcolor=white:fontsize=46:box=1:boxcolor=black@0.45:boxborderw=14:x=(w-text_w)/2:y=90"
                )

            # Audio + Video filtergraph
            audio_map = "0:a:0"
            video_map = "0:v:0"
            filter_parts: list[str] = []
            if logo_idx is not None or hud_idx is not None or badge_inputs:
                cur_v = "0:v:0"
                if vf_parts:
                    filter_parts.append(f"[0:v:0]{','.join(vf_parts)}[vbase]")
                    cur_v = "vbase"
                if hud_idx is not None:
                    filter_parts.append(f"[{cur_v}][{hud_idx}:v:0]overlay=0:40[vhud]")
                    cur_v = "vhud"
                if logo_idx is not None:
                    if hud_idx is not None:
                        logo_max_w = max(72, int(req.width * 0.10))
                        filter_parts.append(f"[{logo_idx}:v:0]scale='min({logo_max_w},iw)':-1[logo]")
                        filter_parts.append(f"[{cur_v}][logo]overlay=W-w-68:64[vlogo]")
                    else:
                        logo_max_w = max(84, int(req.width * 0.13))
                        filter_parts.append(f"[{logo_idx}:v:0]scale='min({logo_max_w},iw)':-1[logo]")
                        filter_parts.append(f"[{cur_v}][logo]overlay=W-w-28:28[vlogo]")
                    cur_v = "vlogo"
                for bi_pos, (b_idx, b_start, b_end) in enumerate(badge_inputs):
                    badge_px = max(68, int(round(req.width * 0.085)))
                    pad_tl = max(28, int(round(req.width * 0.034)))
                    out_lbl = f"vbdg{bi_pos}"
                    filter_parts.append(f"[{b_idx}:v:0]scale={badge_px}:-1[bdgimg{bi_pos}]")
                    filter_parts.append(
                        f"[{cur_v}][bdgimg{bi_pos}]overlay={pad_tl}:{pad_tl}:enable='between(t,{b_start:.3f},{b_end:.3f})'[{out_lbl}]"
                    )
                    cur_v = out_lbl
                video_map = f"[{cur_v}]"
            elif vf_parts:
                filter_parts.append(f"[0:v:0]{','.join(vf_parts)}[vout]")
                video_map = "[vout]"

            if seg_inputs:
                seg_labels: list[str] = []
                for idx_i, (inp_i, aseg) in enumerate(seg_inputs):
                    in_s = max(0.0, float(aseg.in_ms or 0) / 1000.0)
                    delay_ms = max(0, int(aseg.start_ms or 0))
                    chain = f"[{inp_i}:a:0]"
                    if aseg.out_ms is not None and aseg.out_ms > (aseg.in_ms or 0):
                        out_s = float(aseg.out_ms) / 1000.0
                        chain += f"atrim=start={in_s:.3f}:end={out_s:.3f},asetpts=PTS-STARTPTS"
                    elif in_s > 0:
                        chain += f"atrim=start={in_s:.3f},asetpts=PTS-STARTPTS"
                    else:
                        chain += "asetpts=PTS-STARTPTS"
                    if delay_ms > 0:
                        chain += f",adelay={delay_ms}|{delay_ms}"
                    if req.normalize_audio:
                        chain += ",loudnorm=I=-14:TP=-1.5:LRA=11"
                    chain += f",volume={float(aseg.volume):.2f}"
                    lbl = f"[aseg{idx_i}]"
                    filter_parts.append(f"{chain}{lbl}")
                    seg_labels.append(lbl)
                if req.keep_clip_audio:
                    if req.normalize_audio:
                        filter_parts.append("[0:a:0]loudnorm=I=-14:TP=-1.5:LRA=11[clipbase]")
                    else:
                        filter_parts.append("[0:a:0]anull[clipbase]")
                    seg_labels.insert(0, "[clipbase]")
                if len(seg_labels) == 1:
                    filter_parts.append(f"{seg_labels[0]}apad[aout]")
                else:
                    mix_chain = f"{''.join(seg_labels)}amix=inputs={len(seg_labels)}:duration=longest:normalize=0:dropout_transition=0,apad[aout]"
                    filter_parts.append(mix_chain)
                audio_map = "[aout]"
            elif vo_idx is not None and mus_idx is not None:
                # Dynamic Music Envelope (SUDDEN_HIT / SUBTLE_BED / MUTE_DROP / ELEVATE_SWELL) + sidechaincompress + fade-in/out + -14 LUFS
                filter_parts.append(f"[{vo_idx}:a:0]volume={req.voiceover_volume:.2f}[voraw]")
                fade_in_d = max(0.0, float(getattr(req, "music_fade_in_sec", 0.25) or 0.0))
                fade_d = max(0.2, float(req.music_fade_out_sec or 1.2))
                fade_st = max(0.0, round(concat_dur - fade_d, 2)) if concat_dur > fade_d else 0.0
                mus_chain = f"[{mus_idx}:a:0]volume=-20dB,volume={max(0.2, float(req.music_volume) / 0.14):.2f}"
                if concat_dur > 0:
                    mus_chain += f",atrim=duration={concat_dur:.2f}"
                    if fade_in_d > 0.05:
                        mus_chain += f",afade=t=in:st=0:d={fade_in_d:.2f}"
                    mus_chain += f",afade=t=out:st={fade_st:.2f}:d={fade_d:.2f}"
                # Smooth per-scene dynamic volume ramps (zero abrupt click/pop jumps)
                for env_seg in (getattr(req, "music_envelope_segments", None) or []):
                    es = max(0.0, float(env_seg.get("start_sec") or 0.0))
                    ee = max(es + 0.05, float(env_seg.get("end_sec") or (es + 1.0)))
                    mode = str(env_seg.get("mode") or "REDUCE").upper()
                    cue = str(env_seg.get("music_cue") or "").upper()
                    if mode == "SWELL" or cue in ("SUDDEN_HIT", "ELEVATE_SWELL"):
                        # Smooth 200ms ramp from 1.0x (-20 dB bed) up to 2.98x (~-10.5 dB) and back
                        ramp = min(0.20, max(0.05, (ee - es) * 0.25))
                        r_in = es + ramp
                        r_out = max(r_in, ee - ramp)
                        expr = (
                            f"if(lt(t,{es:.2f}),1,"
                            f"if(lt(t,{r_in:.2f}),1+1.98*(t-{es:.2f})/{ramp:.2f},"
                            f"if(lt(t,{r_out:.2f}),2.98,"
                            f"if(lt(t,{ee:.2f}),2.98-1.98*(t-{r_out:.2f})/{ramp:.2f},1))))"
                        )
                        mus_chain += f",volume='{expr}':eval=frame"
                    elif mode in ("MUTE_DROP", "DROP_SILENT") or cue == "MUTE_DROP":
                        # Smooth 80ms dip to -30 dB (0.31x) and smooth return — zero click artifacts
                        drop_len = float(env_seg.get("mute_drop_sec") or 0.35)
                        de = min(ee, es + max(0.18, drop_len))
                        ramp = min(0.08, max(0.03, (de - es) * 0.25))
                        r_in = es + ramp
                        r_out = max(r_in, de - ramp)
                        expr = (
                            f"if(lt(t,{es:.2f}),1,"
                            f"if(lt(t,{r_in:.2f}),1-0.69*(t-{es:.2f})/{ramp:.2f},"
                            f"if(lt(t,{r_out:.2f}),0.31,"
                            f"if(lt(t,{de:.2f}),0.31+0.69*(t-{r_out:.2f})/{ramp:.2f},1))))"
                        )
                        mus_chain += f",volume='{expr}':eval=frame"
                if req.use_sidechain_ducking:
                    filter_parts.append("[voraw]asplit=2[vo_sc][vo_mix]")
                    filter_parts.append(f"{mus_chain}[mubed]")
                    filter_parts.append("[mubed][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=300:makeup=1[muduck]")
                    if stinger_idx is not None:
                        st_delay = max(0, int(round(float(req.elevation_stinger_start_sec or 0.0) * 1000)))
                        filter_parts.append(f"[{stinger_idx}:a:0]volume=-11dB,adelay={st_delay}|{st_delay}[stng]")
                        mix_tail = "[vo_mix][muduck][stng]amix=inputs=3:duration=first:normalize=0:dropout_transition=0"
                    else:
                        mix_tail = "[vo_mix][muduck]amix=inputs=2:duration=first:normalize=0:dropout_transition=0"
                else:
                    filter_parts.append(f"{mus_chain}[muduck]")
                    if stinger_idx is not None:
                        st_delay = max(0, int(round(float(req.elevation_stinger_start_sec or 0.0) * 1000)))
                        filter_parts.append(f"[{stinger_idx}:a:0]volume=-11dB,adelay={st_delay}|{st_delay}[stng]")
                        mix_tail = "[voraw][muduck][stng]amix=inputs=3:duration=first:normalize=0:dropout_transition=2"
                    else:
                        mix_tail = "[voraw][muduck]amix=inputs=2:duration=first:normalize=0:dropout_transition=2"
                if req.normalize_audio:
                    master_flt = build_linear_mastering_filter(req.voiceover_path, target_lufs=-14.0)
                    mix_tail += f",{master_flt}"
                filter_parts.append(f"{mix_tail},apad[aout]")
                audio_map = "[aout]"
            elif vo_idx is not None:
                if req.keep_clip_audio:
                    # Duck embedded Flow scene music cleanly under Kokoro narration (zero clashing 2nd music track)
                    filter_parts.append(f"[{vo_idx}:a:0]volume={req.voiceover_volume:.2f}[voraw]")
                    filter_parts.append("[0:a:0]volume=-16dB[clipmu]")
                    if req.use_sidechain_ducking:
                        filter_parts.append("[voraw]asplit=2[vo_sc][vo_mix]")
                        filter_parts.append("[clipmu][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=300:makeup=1[clipduck]")
                        mix_tail = "[vo_mix][clipduck]amix=inputs=2:duration=first:normalize=0:dropout_transition=0"
                    else:
                        mix_tail = "[voraw][clipmu]amix=inputs=2:duration=first:normalize=0:dropout_transition=2"
                    if req.normalize_audio:
                        master_flt = build_linear_mastering_filter(req.voiceover_path, target_lufs=-14.0)
                        mix_tail += f",{master_flt}"
                    filter_parts.append(f"{mix_tail},apad[aout]")
                else:
                    if req.normalize_audio:
                        master_flt = build_linear_mastering_filter(req.voiceover_path, target_lufs=-14.0)
                        vo_chain = f"[{vo_idx}:a:0]volume={req.voiceover_volume:.2f},{master_flt}"
                    else:
                        vo_chain = f"[{vo_idx}:a:0]volume={req.voiceover_volume:.2f}"
                    filter_parts.append(f"{vo_chain},apad[aout]")
                audio_map = "[aout]"
            elif mus_idx is not None:
                filter_parts.append("[0:a:0]volume=1.0[base]")
                filter_parts.append(f"[{mus_idx}:a:0]volume={req.music_volume:.2f}[mu]")
                mix = "[base][mu]amix=inputs=2:duration=first:dropout_transition=2"
                if req.normalize_audio:
                    mix += ",loudnorm=I=-14:TP=-1.5:LRA=11"
                filter_parts.append(f"{mix}[aout]")
                audio_map = "[aout]"
            elif req.normalize_audio:
                filter_parts.append("[0:a:0]loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
                audio_map = "[aout]"

            if filter_parts:
                final_cmd += ["-filter_complex", ";".join(filter_parts)]
            final_cmd += ["-map", video_map, "-map", audio_map]
            final_cmd += [
                "-c:v", "libx264", "-preset", ff_preset, "-crf", crf, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-movflags", "+faststart", "-shortest",
                str(req.output_path),
            ]

            proc = subprocess.run(final_cmd, capture_output=True, text=True, timeout=300, check=False)
            if proc.returncode != 0:
                return RenderResult(
                    success=False,
                    output_path=None,
                    command_preview=" ".join(final_cmd),
                    error=f"Final render failed: {proc.stderr[-600:]}",
                )

            info = _probe(req.output_path) or {}
            streams = info.get("streams") or []
            vs = next((s for s in streams if s.get("codec_type") == "video"), {})
            dur = float(vs.get("duration") or (info.get("format") or {}).get("duration") or 0)
            return RenderResult(
                success=True,
                output_path=req.output_path,
                duration_sec=round(dur, 2),
                width=int(vs.get("width") or req.width),
                height=int(vs.get("height") or req.height),
                size_bytes=req.output_path.stat().st_size,
                command_preview=" ".join(final_cmd),
            )
