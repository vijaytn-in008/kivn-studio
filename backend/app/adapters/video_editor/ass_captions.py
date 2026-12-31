"""Phase 4 — Sharp Monochrome .ass English Captions & Optional Top Pillow HUD Overlay."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

FONTS_DIR = Path("/usr/share/fonts/truetype/dejavu")


def _fmt_ass_time(ms: int) -> str:
    clamped = max(0, int(ms))
    cs_total = clamped // 10
    h = cs_total // 360000
    m = (cs_total // 6000) % 60
    s = (cs_total // 100) % 60
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(word: str) -> str:
    return (word or "").replace("{", "(").replace("}", ")").replace("\\", "")


def _hex_to_ass_bgr(hex_str: str, fallback: str = "&H00181B19") -> str:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) != 6:
        return fallback
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b.upper()}{g.upper()}{r.upper()}"


def _hex_to_rgba(hex_str: str, alpha: int = 255, fallback: tuple[int, int, int] = (25, 27, 24)) -> tuple[int, int, int, int]:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) != 6:
        return (*fallback, alpha)
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)
    except ValueError:
        return (*fallback, alpha)


def generate_monochrome_ass_captions(
    timing_data: dict[str, Any],
    out_ass_path: Path,
    *,
    width: int = 1080,
    height: int = 1920,
    chunk_size: int = 4,
    theme: dict[str, Any] | None = None,
) -> Path:
    """Build channel-themed sharp .ass captions synced to timing.json (3-4 word chunks, active-word pill)."""
    th = dict(theme or {})
    font_name = str(th.get("font") or "DejaVu Sans")
    default_sz = 64 if height >= 1600 else 44
    font_size = int(th.get("size") or default_sz)
    if height < 1600 and th.get("size"):
        font_size = max(28, int(round(int(th["size"]) * (height / 1920.0))))
    margin_v = int(th.get("margin_v") or (380 if height >= width else 110))
    if height < 1600 and th.get("margin_v"):
        margin_v = max(60, int(round(int(th["margin_v"]) * (height / 1920.0))))
    margin_r = int(th.get("margin_r") or (140 if height >= width else 120))
    margin_l = int(th.get("margin_l") or 80)

    c_primary = _hex_to_ass_bgr(str(th.get("primary_color") or "#191B18"), "&H00181B19")
    c_pill_bg = _hex_to_ass_bgr(str(th.get("pill_bg_color") or "#191B18"), "&H00181B19")
    c_pill_txt = _hex_to_ass_bgr(str(th.get("pill_text_color") or "#F4F3EE"), "&H00EEF3F4")
    c_outline = _hex_to_ass_bgr(str(th.get("outline_color") or "#F4F3EE"), "&H00EEF3F4")
    # Ensure Shorts captions clear bottom YouTube overlay safely
    if height >= width and margin_v < 380:
        margin_v = 380

    from app.brain_service import HIGHLIGHT_PALETTE

    role_bgr = {
        k: _hex_to_ass_bgr(v["hex"], c_pill_bg)
        for k, v in HIGHLIGHT_PALETTE.items()
    }

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "Title: Kivn Channel Captions\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},{font_size},{c_primary},{c_primary},{c_outline},{c_outline},"
        f"-1,0,0,0,100,100,0,0,1,3,0,2,{margin_l},{margin_r},{margin_v},1\n"
        f"Style: PaperCard,{font_name},{font_size},{c_primary},{c_primary},{c_outline},{c_outline},"
        f"-1,0,0,0,100,100,0,0,3,10,0,2,{margin_l},{margin_r},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    for sc in timing_data.get("scenes") or []:
        text = str(sc.get("text") or "").strip()
        if not text:
            continue
        start_ms = int(sc.get("start_ms") or 0)
        end_ms = max(start_ms + 250, int(sc.get("end_ms") or (start_ms + 1000)))
        words = [w for w in text.split() if w]
        if not words:
            continue

        cap_role = str(sc.get("caption_color_role") or "neutral").strip().lower()
        accent_bgr = role_bgr.get(cap_role, c_primary)
        emph_set = {
            _re.sub(r"[^a-z0-9]+", "", str(ew).lower())
            for ew in (sc.get("emphasis_words") or [])
            if str(ew).strip()
        }

        total_dur = max(250, end_ms - start_ms)
        total_chars = max(1, sum(len(w) for w in words))

        chunks: list[list[str]] = []
        idx = 0
        size = max(3, min(4, int(chunk_size)))
        while idx < len(words):
            rem = len(words) - idx
            step = size if rem > size + 1 or rem <= size else max(2, rem // 2)
            chunks.append(words[idx : idx + step])
            idx += step

        cur_ms = start_ms
        for ch_words in chunks:
            ch_chars = max(1, sum(len(w) for w in ch_words))
            ch_dur = max(200, int(round(total_dur * (ch_chars / total_chars))))
            ch_start = cur_ms
            ch_end = min(end_ms, ch_start + ch_dur) if ch_words != chunks[-1] else end_ms

            w_cursor = ch_start
            for w_idx, active_w in enumerate(ch_words):
                w_dur = max(120, int(round((ch_end - ch_start) * (len(active_w) / ch_chars))))
                w_start = w_cursor
                w_end = min(ch_end, w_start + w_dur) if w_idx < len(ch_words) - 1 else ch_end
                if w_end <= w_start:
                    w_end = w_start + 80

                styled_tokens: list[str] = []
                for tok_i, tok in enumerate(ch_words):
                    safe_tok = _escape_ass_text(tok)
                    tok_norm = _re.sub(r"[^a-z0-9]+", "", tok.lower())
                    is_emph = bool(tok_norm and tok_norm in emph_set)
                    if tok_i == w_idx:
                        if cap_role != "neutral":
                            styled_tokens.append(
                                rf"{{\1c{c_pill_txt}&\3c{accent_bgr}&\4c{accent_bgr}&\bord10\shad0}}"
                                + safe_tok
                                + r"{\r}"
                            )
                        else:
                            styled_tokens.append(
                                rf"{{\1c{c_pill_txt}&\3c{c_pill_bg}&\4c{c_pill_bg}&\bord10\shad0}}"
                                + safe_tok
                                + r"{\r}"
                            )
                    elif is_emph and cap_role != "neutral":
                        styled_tokens.append(rf"{{\1c{accent_bgr}&}}" + safe_tok + r"{\r}")
                    else:
                        styled_tokens.append(safe_tok)
                line_txt = " ".join(styled_tokens)
                events.append(
                    f"Dialogue: 0,{_fmt_ass_time(w_start)},{_fmt_ass_time(w_end)},Default,,0,0,0,,{line_txt}"
                )
                w_cursor = w_end
            cur_ms = ch_end

    out_ass_path.parent.mkdir(parents=True, exist_ok=True)
    out_ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass_path


import re as _re


def format_hud_short_title(title: str, max_chars: int = 24) -> str:
    """Trim HUD exercise title cleanly at word boundaries to <= max_chars (never adds '...')."""
    clean = _re.sub(r"\s+", " ", (title or "Channel Drill").strip())
    if len(clean) <= max_chars:
        return clean
    words = clean.split(" ")
    acc: list[str] = []
    for w in words:
        cand = " ".join(acc + [w])
        if len(cand) > max_chars:
            break
        acc.append(w)
    return " ".join(acc) if acc else clean[:max_chars].rstrip()


def format_hud_level_tempo_badge(raw_tempo: str, level: str = "L1") -> str:
    """Bind HUD subtitle strictly to `level + tempo` — strip internal freeze/hold notes."""
    txt = (raw_tempo or "").strip().upper()
    # Remove parenthetical/internal notes (e.g., "HOLD 0.4s FREEZE", "PAUSE AT TOP")
    txt = _re.sub(r"\([^)]*\)", "", txt)
    txt = _re.sub(r"\b(?:FREEZE|INTERNAL|TIMING|CLIP|BUFFER|FRAME)\b[^·,|]*", "", txt)
    txt = _re.sub(r"\s+", " ", txt).strip(" ·,|-")
    # Match clean compact patterns like "L1 · 2-1-1 TEMPO" or "2S HOLD"
    m_lvl = _re.search(r"\bL\d+\b", txt)
    lvl_tok = m_lvl.group(0) if m_lvl else (level or "L1").upper()
    m_tempo = _re.search(r"\b(\d-\d-\d(?:-\d)?\s*TEMPO|\d+(?:\.\d+)?\s*S(?:EC)?\s*HOLD|\d-\d-\d(?:-\d)?)\b", txt)
    if m_tempo:
        tempo_tok = _re.sub(r"\s+", " ", m_tempo.group(1)).replace("SEC HOLD", "s HOLD").replace("S HOLD", "s HOLD")
        return f"{lvl_tok} · {tempo_tok}"[:28]
    if txt.startswith(f"{lvl_tok} ·"):
        return txt[:28]
    cleaned = txt.replace(lvl_tok, "").strip(" ·,|-")
    return f"{lvl_tok} · {cleaned}"[:28] if cleaned else f"{lvl_tok} · 2-1-1 TEMPO"


def render_hud_overlay_png(
    out_png: Path,
    *,
    exercise_title: str,
    badge_text: str = "L1 · 2-1-1 TEMPO",
    width: int = 1080,
    hud_style: dict[str, Any] | None = None,
) -> Path:
    """Render a transparent-background channel-themed top HUD card PNG via Pillow."""
    st = dict(hud_style or {})
    bg_rgba = _hex_to_rgba(str(st.get("bg_hex") or "#FFFFFF"), alpha=245, fallback=(255, 255, 255))
    border_rgba = _hex_to_rgba(str(st.get("border_hex") or "#8E908B"), alpha=255, fallback=(142, 144, 139))
    title_rgba = _hex_to_rgba(str(st.get("title_hex") or "#191B18"), alpha=255, fallback=(25, 27, 24))
    badge_bg_rgba = _hex_to_rgba(str(st.get("badge_bg_hex") or "#191B18"), alpha=255, fallback=(25, 27, 24))
    badge_txt_rgba = _hex_to_rgba(str(st.get("badge_text_hex") or "#F4F3EE"), alpha=255, fallback=(244, 243, 238))

    hud_h = max(136, int(round(width * 0.145)))
    img = Image.new("RGBA", (width, hud_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad_x = max(28, int(round(width * 0.042)))
    pad_y = 10
    card_rect = [pad_x, pad_y, width - pad_x, hud_h - pad_y]
    draw.rounded_rectangle(card_rect, radius=18, fill=bg_rgba, outline=border_rgba, width=3)

    serif_sz = max(22, int(round(width * 0.032)))
    mono_sz = max(16, int(round(width * 0.020)))
    try:
        serif_font = ImageFont.truetype(str(FONTS_DIR / "DejaVuSerif-Bold.ttf"), serif_sz)
        mono_font = ImageFont.truetype(str(FONTS_DIR / "DejaVuSansMono-Bold.ttf"), mono_sz)
    except OSError:
        serif_font = ImageFont.load_default()
        mono_font = ImageFont.load_default()

    # Reserve right side for optional channel watermark logo so text & badge never overlap it
    text_x = pad_x + 28
    max_text_w = max(200, (width - pad_x - 165) - text_x)
    title_clean = format_hud_short_title(exercise_title, max_chars=24)
    # Trim cleanly on word boundary if font rendering exceeds pixel box (never append '...')
    while len(title_clean) > 6 and " " in title_clean and draw.textbbox((0, 0), title_clean, font=serif_font)[2] > max_text_w:
        title_clean = title_clean.rsplit(" ", 1)[0].rstrip()
    draw.text((text_x, pad_y + 20), title_clean, font=serif_font, fill=title_rgba)

    if badge_text.strip():
        pill_txt = format_hud_level_tempo_badge(badge_text)
        bbox = draw.textbbox((0, 0), pill_txt, font=mono_font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pw = tw + 26
        ph = th + 14
        px1 = text_x
        py1 = pad_y + 20 + serif_sz + 14
        px2 = min(px1 + pw, width - pad_x - 165)
        draw.rounded_rectangle([px1, py1, px2, py1 + ph], radius=999, fill=badge_bg_rgba)
        draw.text((px1 + 13, py1 + 6), pill_txt, font=mono_font, fill=badge_txt_rgba)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, format="PNG")
    return out_png


def render_corner_mark_png(
    out_png: Path,
    *,
    mark: str,
    size: int = 96,
) -> Path:
    """Render a crisp minimalist transparent-background corner `X` (#C92A2A) or `✓` (#1B7F4B) badge."""
    from app.brain_service import HIGHLIGHT_PALETTE

    key = (mark or "").strip().lower()
    if key == "x_wrong":
        color_hex = HIGHLIGHT_PALETTE["mistake_pain"]["hex"]
    elif key == "check_correct":
        color_hex = HIGHLIGHT_PALETTE["correct_fix"]["hex"]
    else:
        raise ValueError(f"Unsupported corner mark '{mark}' (expected 'x_wrong' or 'check_correct').")

    fg = _hex_to_rgba(color_hex, alpha=255)
    bg = (244, 243, 238, 225)
    canvas = max(64, int(size))
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(4, canvas // 16)
    ring_w = max(4, canvas // 14)
    draw.ellipse([pad, pad, canvas - pad, canvas - pad], fill=bg, outline=fg, width=ring_w)

    stroke = max(6, canvas // 9)
    if key == "x_wrong":
        m = int(round(canvas * 0.30))
        draw.line([(m, m), (canvas - m, canvas - m)], fill=fg, width=stroke)
        draw.line([(canvas - m, m), (m, canvas - m)], fill=fg, width=stroke)
    else:
        p1 = (int(round(canvas * 0.27)), int(round(canvas * 0.53)))
        p2 = (int(round(canvas * 0.44)), int(round(canvas * 0.70)))
        p3 = (int(round(canvas * 0.74)), int(round(canvas * 0.33)))
        draw.line([p1, p2, p3], fill=fg, width=stroke, joint="curve")

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, format="PNG")
    return out_png
