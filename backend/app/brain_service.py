"""Phase 2 — Strictly `channel_id`-Scoped Channel Brain, Prompt Assembler, Memory & Cooldowns.

ZERO CROSS-CHANNEL LEAKAGE:
Every query filters strictly by `channel_id`. New/other channels never inherit
Calkith Training exercises, character handles, palettes, or memory rules.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Asset,
    Channel,
    ChannelBrain,
    ChannelMemoryEvent,
    ContentIdea,
    DomainLibraryEntry,
    KnowledgeEntry,
    MusicLibraryTrack,
    Project,
    ResearchRecord,
    Scene,
)

CALKITH_PALETTE: dict[str, str] = {
    "canvas": "#F4F3EE",
    "surface": "#FFFFFF",
    "light_lines": "#8E908B",
    "active_muscle": "#242623",
    "ink": "#191B18",
}

CALKITH_MUSCLE_GROUPS: list[str] = [
    "chest_pectorals",
    "upper_back_lats",
    "shoulders_deltoids",
    "biceps",
    "triceps",
    "forearms_grip",
    "core_abs",
    "lower_back_erectors",
    "glutes",
    "quadriceps",
    "hamstrings_calves",
]

CALKITH_CAMERA_MATRIX: dict[str, dict[str, str]] = {
    "strict_side_profile": {
        "label": "Strict 90° Side Profile",
        "use_for": "Push-ups, planks, squats, spinal alignment & elbow path",
    },
    "three_quarter_back": {
        "label": "3/4 Posterior Angle",
        "use_for": "Pull-up drills, scapular retraction, lats, mid-back & rear shoulder cues",
    },
    "overhead_top_down": {
        "label": "Overhead Top-Down",
        "use_for": "Foot stance width (railroad tracks vs tightrope), hand flare, grip symmetry",
    },
    "front_symmetrical": {
        "label": "Front Symmetrical",
        "use_for": "Knee valgus, shoulder level check, bilateral alignment",
    },
    "low_45_diagonal": {
        "label": "Low 45° Diagonal",
        "use_for": "Full-body floor transitions, depth cues & split stances",
    },
}

CALKITH_ANATOMY_LOCK = (
    "@Calkith_Sketch — Modest, family-friendly, gender-neutral faceless pencil-sketch figure wearing a fitted "
    "sleeveless athletic top and mid-thigh shorts, drawn with light 2H pencil lines (#8E908B) for resting form "
    "and heavy 6B charcoal cross-hatching (#242623) for the active working muscle group out of our 11 muscle groups, "
    "captions and outlines in deep ink (#191B18) on a warm paper canvas (#F4F3EE) with crisp card surface (#FFFFFF). "
    "Strictly monochrome pencil sketch — zero color accents."
)

DEFAULT_AI_ROUTING: dict[str, dict[str, Any]] = {
    "research": {"primary": "gemini", "primary_account": "", "fallback": ["chatgpt"], "fallback_account": ""},
    "creative": {"primary": "gemini", "primary_account": "", "fallback": ["chatgpt"], "fallback_account": ""},
    "script": {"primary": "claude", "primary_account": "", "fallback": ["chatgpt", "gemini"], "fallback_account": ""},
    "visual": {"primary": "gemini", "primary_account": "", "fallback": ["chatgpt"], "fallback_account": ""},
    "thumbnail": {"primary": "chatgpt", "primary_account": "", "fallback": [], "fallback_account": ""},
    "video": {"primary": "google_flow", "primary_account": "", "fallback": [], "fallback_account": ""},
    "music": {"primary": "google_flow_music", "primary_account": "", "fallback": [], "fallback_account": ""},
    "seo": {"primary": "chatgpt", "primary_account": "", "fallback": ["gemini"], "fallback_account": ""},
    "youtube": {"primary": "youtube_studio", "primary_account": "", "fallback": [], "fallback_account": ""},
}


def normalize_ai_routing(routing: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Normalize per-stage routing objects cleanly so primary/fallback accounts are always present."""
    src = routing if isinstance(routing, dict) else {}
    normalized: dict[str, dict[str, Any]] = {}
    all_keys = list(DEFAULT_AI_ROUTING.keys()) + [k for k in src.keys() if k not in DEFAULT_AI_ROUTING]
    for stage_key in all_keys:
        base = DEFAULT_AI_ROUTING.get(
            stage_key,
            {"primary": "chatgpt", "primary_account": "", "fallback": [], "fallback_account": ""},
        )
        raw_entry = src.get(stage_key)
        entry = raw_entry if isinstance(raw_entry, dict) else {}
        primary = str(entry.get("primary") or base["primary"]).strip() or base["primary"]
        primary_account = str(entry.get("primary_account") or "").strip()
        raw_fb = entry.get("fallback", base.get("fallback") or [])
        if isinstance(raw_fb, str):
            fallback = [s.strip() for s in raw_fb.split(",") if s.strip()]
        elif isinstance(raw_fb, list):
            fallback = [str(s).strip() for s in raw_fb if str(s).strip()]
        else:
            fallback = list(base.get("fallback") or [])
        fallback_account = str(entry.get("fallback_account") or "").strip()
        normalized[stage_key] = {
            "primary": primary,
            "primary_account": primary_account,
            "fallback": fallback,
            "fallback_account": fallback_account,
        }
    return normalized

FLOW_MODEL_PRICING: dict[str, dict[str, Any]] = {
    "omni_1_2_720p": {
        "label": "Gemini Omni Flash 1.2 · 720p (3 cr/sec, 6 cr/sec past 10s)",
        "mode": "per_sec",
        "credits_per_sec": 3,
        "credits_per_sec_over_10s": 6,
    },
    "omni_1_2_360p": {
        "label": "Gemini Omni Flash 1.2 · 360p Draft (1 cr/sec, 2 cr/sec past 10s)",
        "mode": "per_sec",
        "credits_per_sec": 1,
        "credits_per_sec_over_10s": 2,
    },
    "veo_3_1_lite": {
        "label": "Veo 3.1 Lite · 720p (10 cr/clip flat)",
        "mode": "per_clip",
        "credits_per_clip": 10,
    },
}


def estimate_flow_scene_credits(duration_sec: float, budget: dict[str, Any] | None = None) -> int:
    """Calculate exact Google Flow credits for one clip using the channel's active model."""
    b = {**DEFAULT_PRODUCTION_BUDGET, **(budget or {})}
    model_key = str(b.get("flow_model") or "veo_3_1_lite").strip().lower()
    spec = FLOW_MODEL_PRICING.get(model_key)
    if spec and spec.get("mode") == "per_sec":
        import math
        secs = max(1, int(math.ceil(float(duration_sec or 4.0))))
        if secs <= 10:
            return secs * int(spec["credits_per_sec"])
        return (10 * int(spec["credits_per_sec"])) + ((secs - 10) * int(spec["credits_per_sec_over_10s"]))
    return int(b.get("credits_per_flow_clip") or 10)


DEFAULT_PRODUCTION_BUDGET: dict[str, Any] = {
    "min_scenes": 4,
    "max_scenes": 6,
    "flow_model": "veo_3_1_lite",
    "credits_per_flow_clip": 10,
    "max_flow_credits": 48,
    "thumbnail_engine": "chatgpt",
    "default_short_duration_sec": 30,
    "default_long_duration_sec": 420,
}

CALKITH_EDITING_PROFILE: dict[str, Any] = {
    "aspect_ratio": "9:16",
    "canvas_bg_hex_or_image": "#F4F3EE",
    "card_surface_hex": "#FFFFFF",
    "card_border_hex": "#191B18",
    "default_fit_mode": "crop_fill",
    "insert_fit_mode": "brand_frame",
    "desaturate_inserts": True,
    "color_grade_preset": "natural",
    "cut_transition_style": "hard_cut",
    "cut_transition_sec": 0.0,
    "hud_header_enabled": False,
    "hud_style": {
        "bg_hex": "#FFFFFF",
        "border_hex": "#8E908B",
        "title_hex": "#191B18",
        "badge_bg_hex": "#191B18",
        "badge_text_hex": "#F4F3EE",
    },
    "caption_ass_theme": {
        "font": "DejaVu Sans",
        "size": 64,
        "primary_color": "#191B18",
        "pill_bg_color": "#191B18",
        "pill_text_color": "#F4F3EE",
        "outline_color": "#F4F3EE",
        "margin_v": 380,
        "margin_r": 140,
        "margin_l": 80,
    },
}

GENERIC_EDITING_PROFILE: dict[str, Any] = {
    "aspect_ratio": "9:16",
    "canvas_bg_hex_or_image": "#090A0C",
    "card_surface_hex": "#101216",
    "card_border_hex": "#2B323B",
    "default_fit_mode": "crop_fill",
    "insert_fit_mode": "blur_bg",
    "desaturate_inserts": False,
    "color_grade_preset": "obsidian_matte",
    "cut_transition_style": "crossfade",
    "cut_transition_sec": 0.25,
    "hud_header_enabled": False,
    "hud_style": {
        "bg_hex": "#101216",
        "border_hex": "#8299B5",
        "title_hex": "#F1F0ED",
        "badge_bg_hex": "#8299B5",
        "badge_text_hex": "#090A0C",
    },
    "caption_ass_theme": {
        "font": "DejaVu Sans",
        "size": 60,
        "primary_color": "#F1F0ED",
        "pill_bg_color": "#8299B5",
        "pill_text_color": "#090A0C",
        "outline_color": "#090A0C",
        "margin_v": 300,
        "margin_r": 100,
        "margin_l": 80,
    },
}

DEFAULT_AUDIO_PROFILE: dict[str, Any] = {
    "voice_id": "am_onyx",
    "available_voices": ["am_onyx", "am_michael", "am_fenrir", "am_adam"],
    "base_speed": 0.98,
    "accent_cadence_note": "Calm, grounded, authoritative coach accent",
    "pronunciations": {"Calkith": "Cal-kith"},
    "pacing_modes": {
        "ELEVATE": {"speed": 1.00, "gap_ms": 220, "wps": 2.45},
        "NORMAL": {"speed": 0.98, "gap_ms": 220, "wps": 2.35},
        "SLOW_TEACH": {"speed": 0.95, "gap_ms": 350, "wps": 2.15},
    },
    "voice_tone_presets": {
        "HOOK_PUNCH": {"gain_db": 1.5, "rate": 1.00, "pause_after_sec": 0.40},
        "EMPATHETIC_MISTAKE": {"gain_db": -1.5, "rate": 0.97, "pause_after_sec": 0.25},
        "MIDDLE_EXPLAIN": {"gain_db": 0.0, "rate": 0.98, "pause_after_sec": 0.22},
        "SLOW_TEACH": {"gain_db": -2.5, "rate": 0.95, "pause_after_sec": 0.35},
        "BREAKTHROUGH_LIFT": {"gain_db": 1.0, "rate": 1.00, "pause_after_sec": 0.30},
        "WARM_CLOSE": {"gain_db": -1.5, "rate": 0.97, "pause_after_sec": 0.45},
    },
    "music_envelopes": {
        "SWELL": {"db": -10.5, "duck_under_voice": False, "mute_drop_sec": 0.0},
        "REDUCE": {"db": -20.0, "duck_under_voice": True, "mute_drop_sec": 0.0},
        "MUTE_DROP": {"db": -36.0, "duck_under_voice": True, "mute_drop_sec": 0.4},
        "DROP_SILENT": {"db": -48.0, "duck_under_voice": True, "mute_drop_sec": 0.4},
    },
    "fade_in_sec": 0.25,
    "fade_out_sec": 1.5,
}

# Centralized high-contrast cue palette tuned for warm off-white paper (#F4F3EE)
# Used by `.ass` captions and top-left corner `X`/`✓` PNG overlays.
# Google Flow prompts use plain descriptive names (never raw #HEX tokens).
HIGHLIGHT_PALETTE: dict[str, dict[str, str]] = {
    "mistake_pain": {"hex": "#C92A2A", "flow_name": "deep crimson red"},
    "correct_fix": {"hex": "#1B7F4B", "flow_name": "deep emerald green"},
    "muscle_focus": {"hex": "#C85A0E", "flow_name": "burnt amber orange"},
    "neutral": {"hex": "#191B18", "flow_name": "deep charcoal"},
}


def normalize_editing_profile(raw: dict[str, Any] | None, *, is_calkith: bool = True) -> dict[str, Any]:
    base = json.loads(json.dumps(CALKITH_EDITING_PROFILE if is_calkith else GENERIC_EDITING_PROFILE))
    if not isinstance(raw, dict) or not raw:
        return base
    for k, v in raw.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        elif v is not None:
            base[k] = v
    return base


def normalize_audio_profile(raw: dict[str, Any] | None, *, fallback_voice_kit: dict[str, Any] | None = None) -> dict[str, Any]:
    base = json.loads(json.dumps(DEFAULT_AUDIO_PROFILE))
    if isinstance(fallback_voice_kit, dict):
        if fallback_voice_kit.get("voice_id"):
            base["voice_id"] = fallback_voice_kit["voice_id"]
        if fallback_voice_kit.get("speed"):
            base["base_speed"] = float(fallback_voice_kit["speed"])
        if fallback_voice_kit.get("pronunciations"):
            base["pronunciations"] = dict(fallback_voice_kit["pronunciations"])
    if not isinstance(raw, dict) or not raw:
        return base
    for k, v in raw.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            for sk, sv in v.items():
                if isinstance(sv, dict) and isinstance(base[k].get(sk), dict):
                    base[k][sk].update(sv)
                else:
                    base[k][sk] = sv
        elif v is not None:
            base[k] = v
    return base


CALKITH_THUMBNAIL_KIT: dict[str, Any] = {
    "locked": True,
    "style_name": "White Chalk on Pitch-Black Scratchboard",
    "anchor_ref": "13226461849445275984.png + Push-Up Stacked Form-Split Thumbnail",
    "palette": {
        "background": "#050505",
        "headline_chalk": "#F5F5F0",
        "active_muscle_glow": "#FFFFFF",
        "resting_charcoal": "#6A6C68",
        "floor_line": "#B8B8B2",
        "badge_border": "#B8B8B2",
        "zero_color_accents": True,
    },
    "style_lock": (
        "Strictly monochrome black-and-white hand-drawn white charcoal and silver chalk pencil illustration "
        "on textured matte pitch-black scratchboard paper (#050505). Zero color accents, zero neon, zero red or green, "
        "zero realistic photo look, zero digital UI overlays. Same lean, naturally athletic, shirtless ~20-year-old male "
        "calisthenics training partner with messy textured short dark hair, modest dark-charcoal mid-thigh athletic shorts, barefoot. "
        "Luminous glowing white-chalk cross-hatching and silver rim highlights ONLY on active working muscles while the rest of the "
        "body stays darker charcoal. Top-left: 2 to 3 massive, slightly tilted, stacked uppercase chalk-white (#F5F5F0) headline words "
        "with realistic chalk-dust texture and a rough chalk underline swoosh. Upper-right: small crisp thin-bordered rectangular "
        "monospace tempo badge (e.g. 'L1 · 2-1-1 TEMPO' or 'L1 · 2s HOLD'). Bottom-right corner kept completely clear for YouTube's duration badge."
    ),
    "unique_signature": (
        "Calkith Training's unmistakable thumbnail signature: pitch-black #050505 scratchboard background (deliberately inverted "
        "from the warm #F4F3EE video sketchbook so thumbnails pop aggressively in the Shorts feed), raw white-chalk anatomical muscle glow "
        "highlighting ONLY the target muscle group, broken dashed chalk curve ('X') vs crisp straight dashed alignment line ('✓'), "
        "slightly tilted 2-3 word chalk hook top-left, and one minimal monospace tempo badge top-right."
    ),
    "active_way": "stacked_form_split",
    "layout_ways": [
        {
            "key": "stacked_form_split",
            "label": "Stacked Form Split (X vs ✓)",
            "use_for": "Form-fix Shorts & beginner mistake corrections",
            "description": (
                "Two stacked strict 90-degree lateral side-profile panels on minimal straight chalk floor lines: "
                "TOP panel marked with rough chalk 'X' showing the wrong form with a broken curved dashed alignment line; "
                "BOTTOM panel marked with bold chalk checkmark '✓' showing textbook form with a crisp straight dashed alignment line "
                "and luminous glowing white-chalk cross-hatching on the target muscles."
            ),
        },
        {
            "key": "peak_pose_glow",
            "label": "Peak Pose Glow",
            "use_for": "Skill breakthroughs, holds & strength challenges",
            "description": (
                "Single dramatic off-center peak-hold freeze pose against deep matte pitch-black scratchboard with fine vertical chalk grain. "
                "Intense luminous white-chalk cross-hatching and silver rim light blaze ONLY on the target working muscles while the rest of the body "
                "fades into moody dark charcoal."
            ),
        },
        {
            "key": "progression_ladder",
            "label": "Progression Ladder (L1 → L3)",
            "use_for": "Can't-do-1-rep progression & regression Shorts",
            "description": (
                "Clean 2- or 3-tier diagonal progression sketch showing easier variation → intermediate → target rep, connected by thin dashed "
                "white-chalk arrows and small monospace level tags ('L1', 'L2', 'L3'), with the final target pose highlighted brightest."
            ),
        },
        {
            "key": "mistake_closeup_callout",
            "label": "Joint / Angle Close-Up Callout",
            "use_for": "Pain-fix Shorts (shoulder, wrist, lower back, knee)",
            "description": (
                "Tight high-impact close-up framing around the problem joint or angle (e.g. flared elbow vs tucked 45° elbow, arched lower back vs tucked pelvis) "
                "with bold chalk direction arrows and crisp hand-drawn 'X' / '✓' markers."
            ),
        },
    ],
}


def normalize_visual_kit(
    raw: dict[str, Any] | None,
    *,
    is_calkith: bool = True,
    channel_name: str = "",
) -> dict[str, Any]:
    """Ensure Visual Kit prompt slots (5 character layouts + environment/look/logo/props) are populated cleanly."""
    out = json.loads(json.dumps(raw)) if isinstance(raw, dict) else {}
    ch_label = channel_name.strip() or ("Calkith Training" if is_calkith else "Channel")
    if is_calkith:
        defaults = {
            "environment_anchor_prompt": (
                "Warm paper sketchbook canvas (#F4F3EE) with crisp white card framing (#FFFFFF), "
                "thin 2H pencil boundary lines (#8E908B), minimalist flat ground baseline in deep charcoal ink (#191B18), "
                "clean negative space, zero distractors, zero color accents."
            ),
            "body_clothing_prompt": (
                f"{CALKITH_ANATOMY_LOCK} Close-up & three-quarter anatomical turnaround sheet showing clean body proportions, "
                "fitted sleeveless athletic top, and mid-thigh shorts rendered in 2H pencil lines (#8E908B) and 6B charcoal cross-hatching (#242623)."
            ),
            "channel_logo_prompt": (
                "Minimalist geometric monochrome fitness mark for 'Calkith Training', sharp deep charcoal ink (#191B18) "
                "on clean warm paper canvas (#F4F3EE) and card framing (#FFFFFF), pencil-ink vector editorial style, zero color gradients."
            ),
            "props_lighting_prompt": (
                "Flat shadowless warm paper studio lighting (#F4F3EE) paired with a simple 2H pencil-drawn rectangular floor mat "
                "(#8E908B outline on #FFFFFF card surface, #191B18 edge accents). Zero heavy cast shadows, zero equipment, zero color accents."
            ),
        }
    else:
        defaults = {
            "environment_anchor_prompt": (
                f"Consistent minimalist studio backdrop for '{ch_label}' matching channel palette, clean floor/surface reference, "
                "even studio lighting, generous negative space, no embedded text."
            ),
            "body_clothing_prompt": (
                f"Full-body & three-quarter turnaround sheet for '{ch_label}' showing modest wardrobe, clean silhouette, "
                "consistent posture and proportions across angles."
            ),
            "channel_logo_prompt": (
                f"Minimalist high-contrast geometric brand mark for '{ch_label}', crisp clean vector silhouette on solid canvas, "
                "legible at YouTube avatar scale."
            ),
            "props_lighting_prompt": (
                f"Key studio lighting & recurring props anchor sheet for '{ch_label}', showing light direction, clean surface accents, "
                "and uncluttered foreground framing."
            ),
        }
    for key, fallback_val in defaults.items():
        if key not in out or out.get(key) is None:
            out[key] = fallback_val

    if is_calkith:
        chars = list(out.get("characters") or [])
        if chars and isinstance(chars[0], dict):
            c0 = dict(chars[0])
            if not str(c0.get("identity_lock") or "").strip():
                c0["identity_lock"] = CALKITH_ANATOMY_LOCK
            layouts = dict(c0.get("layouts") or {})
            calkith_slots = {
                "front_standing": f"{CALKITH_ANATOMY_LOCK} Upright symmetrical front standing neutral pose, feet hip-width apart.",
                "side_profile": f"{CALKITH_ANATOMY_LOCK} Strict 90-degree lateral side-profile stance showing clean spinal and joint alignment.",
                "three_quarter_back": f"{CALKITH_ANATOMY_LOCK} Clean 3/4 posterior view highlighting shoulder blades, lats, and spinal line.",
                "floor_prone_supine": f"{CALKITH_ANATOMY_LOCK} Full-body horizontal mat view for floor drills, planks, and push-up checks.",
                "overhead_stance": f"{CALKITH_ANATOMY_LOCK} Top-down overhead framing clearly showing hand placement and foot width tracks.",
            }
            for s_key, s_val in calkith_slots.items():
                if not str(layouts.get(s_key) or "").strip():
                    layouts[s_key] = s_val
            c0["layouts"] = layouts
            chars[0] = c0
            out["characters"] = chars
        if not isinstance(out.get("thumbnail_kit"), dict) or not out["thumbnail_kit"].get("style_lock"):
            out["thumbnail_kit"] = json.loads(json.dumps(CALKITH_THUMBNAIL_KIT))
        else:
            tk = dict(out["thumbnail_kit"])
            if not tk.get("palette"):
                tk["palette"] = json.loads(json.dumps(CALKITH_THUMBNAIL_KIT["palette"]))
            if not tk.get("unique_signature"):
                tk["unique_signature"] = CALKITH_THUMBNAIL_KIT["unique_signature"]
            if not tk.get("layout_ways"):
                tk["layout_ways"] = json.loads(json.dumps(CALKITH_THUMBNAIL_KIT["layout_ways"]))
            if not tk.get("active_way"):
                tk["active_way"] = "stacked_form_split"
            out["thumbnail_kit"] = tk
    return out


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_calkith_channel(channel: Channel) -> bool:
    slug = (channel.slug or "").lower()
    name = (channel.name or "").lower()
    return "calkith" in slug or "calkith" in name


def _default_calkith_seed(channel: Channel) -> dict[str, Any]:
    return {
        "default_format": "short",
        "visual_mode": "editorial_anatomy_2d",
        "bible": {
            "audience": "Complete beginners training at home with zero equipment who want safe, clear movement mechanics.",
            "promise": "One clear movement problem + anatomical fix in under 60 seconds, zero gear, zero gym hype.",
            "content_pillars": [
                "Single-Exercise Form Fixes",
                "Zero-Gear Progressions (Wall / Floor -> Full Rep)",
                "Setup Mistakes & Joint Alignment",
                "Micro-Routines for Home Consistency",
            ],
            "tone": "Calm, practical, authoritative, encouraging, zero hype.",
            "delivery_style": "Open straight on frame 1 hook (no intro card). Crisp editorial anatomy breakdowns + plain cues.",
            "never_does": [
                "No medical diagnosis or guaranteed physical transformation claims",
                "No exaggerated hype, shouting, or generic motivational filler",
                "No gym machines or paid equipment assumptions",
                "No intro/outro bumper cards on Shorts",
            ],
        },
        "visual_kit": {
            "palette": dict(CALKITH_PALETTE),
            "muscle_groups": list(CALKITH_MUSCLE_GROUPS),
            "characters": [
                {
                    "handle": "@Calkith_Sketch",
                    "name": "Calkith Modest Faceless Pencil-Sketch Figure",
                    "identity_lock": CALKITH_ANATOMY_LOCK,
                    "review_status": "PENDING_REVIEW",
                    "layouts": {
                        "front_standing": f"{CALKITH_ANATOMY_LOCK} Upright symmetrical front standing neutral pose, feet hip-width apart.",
                        "side_profile": f"{CALKITH_ANATOMY_LOCK} Strict 90-degree lateral side-profile stance showing clean spinal and joint alignment.",
                        "three_quarter_back": f"{CALKITH_ANATOMY_LOCK} Clean 3/4 posterior view highlighting shoulder blades, lats, and spinal line.",
                        "floor_prone_supine": f"{CALKITH_ANATOMY_LOCK} Full-body horizontal mat view for floor drills, planks, and push-up checks.",
                        "overhead_stance": f"{CALKITH_ANATOMY_LOCK} Top-down overhead framing clearly showing hand placement and foot width tracks.",
                    },
                }
            ],
            "environments": [
                "Warm paper sketchbook canvas (#F4F3EE) with crisp card surface (#FFFFFF), light 2H pencil framing lines (#8E908B), and deep ink ground line (#191B18). Zero color accents.",
                "Minimalist 2H pencil-drawn floor mat rectangle on warm paper canvas (#F4F3EE), zero distracting props or color accents.",
            ],
            "environment_anchor_prompt": (
                "Warm paper sketchbook canvas (#F4F3EE) with crisp white card framing (#FFFFFF), "
                "thin 2H pencil boundary lines (#8E908B), minimalist flat ground baseline in deep charcoal ink (#191B18), "
                "clean negative space, zero distractors, zero color accents."
            ),
            "body_clothing_prompt": (
                f"{CALKITH_ANATOMY_LOCK} Close-up & three-quarter anatomical turnaround sheet showing clean body proportions, "
                "fitted sleeveless athletic top, and mid-thigh shorts rendered in 2H pencil lines (#8E908B) and 6B charcoal cross-hatching (#242623)."
            ),
            "channel_logo_prompt": (
                "Minimalist geometric monochrome fitness mark for 'Calkith Training', sharp deep charcoal ink (#191B18) "
                "on clean warm paper canvas (#F4F3EE) and card framing (#FFFFFF), pencil-ink vector editorial style, zero color gradients."
            ),
            "props_lighting_prompt": (
                "Flat shadowless warm paper studio lighting (#F4F3EE) paired with a simple 2H pencil-drawn rectangular floor mat "
                "(#8E908B outline on #FFFFFF card surface, #191B18 edge accents). Zero heavy cast shadows, zero equipment, zero color accents."
            ),
            "camera_angle_matrix": dict(CALKITH_CAMERA_MATRIX),
            "lighting_and_style": "Strictly monochrome pencil-sketch editorial anatomy on warm paper (#F4F3EE): light 2H pencil lines (#8E908B), heavy 6B charcoal cross-hatching (#242623) on active muscles, deep ink headers (#191B18), flat shadowless paper illumination, zero color accents.",
        },
        "voice_kit": {
            "voice_id": "am_onyx",
            "available_male_voices": ["am_onyx", "am_michael", "am_fenrir", "am_adam"],
            "speed": 0.98,
            "target_wps_min": 2.3,
            "target_wps_max": 2.5,
            "sentence_style": "Short active coaching sentences (8-14 words). One clear physical cue per line.",
            "pronunciations": {"Calkith": "Cal-kith"},
        },
        "ai_routing": {k: dict(v) for k, v in DEFAULT_AI_ROUTING.items()},
        "production_budget": dict(DEFAULT_PRODUCTION_BUDGET),
        "editing_profile_json": json.loads(json.dumps(CALKITH_EDITING_PROFILE)),
        "audio_profile_json": json.loads(json.dumps(DEFAULT_AUDIO_PROFILE)),
        "gate_checklists": {
            "gate_1": [
                "One distinct movement teaching point (not repeating a recent video)",
                "Form cues & progression safety verified against Domain Library",
                "Scene count (4-6) and Flow budget (<= 48 credits) checked",
                "Narration pacing within 2.3-2.5 words/sec for Kokoro voiceover",
            ],
            "gate_2": [
                "Anatomical alignment and movement cues look accurate across every clip",
                "Voice matches on-screen motion cleanly (no silent gaps or repeats)",
                "Title & packaging honestly match the video (no clickbait)",
                "Altered/synthetic media disclosure checked accurately for realistic footage",
            ],
        },
        "review_status": "PENDING_REVIEW",
    }


def _default_generic_seed(channel: Channel) -> dict[str, Any]:
    return {
        "default_format": "short",
        "visual_mode": "out_of_frame_recurring",
        "bible": {
            "audience": f"Viewers interested in {channel.niche}.",
            "promise": channel.description or f"Practical, clear videos for {channel.name}.",
            "content_pillars": [],
            "tone": channel.brand_voice or "Clear, honest, practical.",
            "delivery_style": "Direct hook on frame 1, clear pacing, concise closing.",
            "never_does": ["No misleading claims or copied competitor scripts"],
        },
        "visual_kit": {
            "palette": {"canvas": "#090A0C", "surface": "#101216", "ink": "#F1F0ED", "accent": "#8299B5"},
            "characters": [],
            "environments": [],
            "camera_angle_matrix": {},
            "lighting_and_style": "Consistent clean framing matching channel visual mode.",
        },
        "voice_kit": {
            "voice_id": "am_onyx",
            "available_male_voices": ["am_onyx", "am_michael", "am_fenrir", "am_adam"],
            "speed": 0.98,
            "target_wps_min": 2.3,
            "target_wps_max": 2.5,
            "sentence_style": "Concise clear spoken sentences.",
            "pronunciations": {},
        },
        "ai_routing": {k: dict(v) for k, v in DEFAULT_AI_ROUTING.items()},
        "production_budget": dict(DEFAULT_PRODUCTION_BUDGET),
        "editing_profile_json": json.loads(json.dumps(GENERIC_EDITING_PROFILE)),
        "audio_profile_json": {
            **json.loads(json.dumps(DEFAULT_AUDIO_PROFILE)),
            "pronunciations": {},
            "accent_cadence_note": "Clear natural narrator voice",
        },
        "gate_checklists": {
            "gate_1": [
                "Distinct teaching point (not duplicating past videos)",
                "Domain safety / accuracy reviewed by human",
                "Clip budget & scene count verified",
            ],
            "gate_2": [
                "Visual quality & audio sync reviewed",
                "Metadata & title match video content honestly",
                "Synthetic/altered content disclosure checked if applicable",
            ],
        },
        "review_status": "PENDING_REVIEW",
    }


def _seed_calkith_domain_and_memory(db: Session, channel: Channel) -> str:
    """Seed Calkith Domain Library + Memory non-destructively, archiving old intro/outro cards."""
    notes: list[str] = []

    # 1. CRITICAL SEED RULE: NEVER auto-activate ASSET-INTR-A00C4F or ASSET-OUTR-05F6F0 on Calkith
    archived_uids: list[str] = []
    for uid in ("ASSET-INTR-A00C4F", "ASSET-OUTR-05F6F0"):
        asset = db.query(Asset).filter_by(channel_id=channel.id, asset_uid=uid).first()
        if asset:
            asset.reusable = False
            asset.approval_status = "PENDING"
            rel = dict(asset.relations or {})
            rel["archived_reason"] = "Disabled by Phase 2 Calkith seed (Shorts start straight on frame 1; old outro retired)."
            asset.relations = rel
            archived_uids.append(uid)
    if archived_uids:
        notes.append(f"Archived intro/outro cards ({', '.join(archived_uids)}) so Shorts start cleanly on frame 1.")

    # 2. Seed calisthenics Domain Library entries strictly for this channel_id if empty
    if db.query(DomainLibraryEntry).filter_by(channel_id=channel.id).count() == 0:
        seed_entries = [
            {
                "name": "Push-Up (Strict Alignment)",
                "category": "Push",
                "cues": ["Hands slightly outside shoulder width, fingers spread", "Elbows track ~45° back, not flared to 90°", "Ribs braced, straight line from ear to ankle"],
                "common_mistakes": ["T-bar 90° elbow flare stressing front shoulders", "Lower back sagging before chest moves", "Half-range head nodding"],
                "easier_version": "Hands elevated on wall or sturdy counter (incline push-up)",
                "harder_version": "Slow 3-second eccentric push-up or deficit push-up",
                "best_angle": "strict_side_profile",
                "active_muscles": ["pectoralis major", "anterior deltoid", "triceps", "anterior core"],
                "safety_notes": "Stop immediately if sharp wrist or front-shoulder pain occurs; elevate hands to reduce wrist extension.",
            },
            {
                "name": "Split Squat (Railroad Tracks)",
                "category": "Lower Body",
                "cues": ["Step feet onto hip-width railroad tracks, not a narrow tightrope", "Drop back knee smoothly toward the floor with torso upright", "Drive through front mid-foot and heel"],
                "common_mistakes": ["Both feet lined up single-file causing side wobble", "Front knee collapsing inward", "Slamming back knee into the floor"],
                "easier_version": "Light fingertip support beside a wall or chair",
                "harder_version": "3-second pause 1 inch off the floor before driving up",
                "best_angle": "overhead_top_down",
                "active_muscles": ["quadriceps", "gluteus maximus", "gluteus medius"],
                "safety_notes": "Maintain steady balance over a cushioned mat; avoid forcing painful deep knee flexion.",
            },
            {
                "name": "Floor Pull-Up Drill (Prone Lat Pull)",
                "category": "Pull",
                "cues": ["Lie face down with forehead resting comfortably", "Initiate pull by sliding shoulder blades down away from ears", "Pull elbows back toward rear pockets without lifting chest high"],
                "common_mistakes": ["Shrugging shoulders up toward the ears", "Over-arching lower back and cranking the neck", "Rushing reps with momentum"],
                "easier_version": "Slide forearms lightly along the mat without lifting hands",
                "harder_version": "2-second hold at peak elbow retraction with slow 3-second reach",
                "best_angle": "three_quarter_back",
                "active_muscles": ["latissimus dorsi", "lower trapezius", "rhomboids"],
                "safety_notes": "Keep neck neutral and range pain-free; educational movement drill, not a substitute for bar training.",
            },
            {
                "name": "Forearm Plank (Posterior Pelvic Tilt)",
                "category": "Core",
                "cues": ["Elbows stacked directly under shoulders", "Gently tuck tailbone and brace ribs down", "Lightly pull elbows toward toes without moving"],
                "common_mistakes": ["Piking hips too high", "Letting lower back arch and hang on spine", "Holding breath"],
                "easier_version": "Knees grounded or forearms elevated on a bench",
                "harder_version": "Long-lever plank with elbows 2 inches forward",
                "best_angle": "strict_side_profile",
                "active_muscles": ["transverse abdominis", "rectus abdominis", "serratus anterior"],
                "safety_notes": "Stop set as soon as lower back arches or shakes uncontrollably.",
            },
        ]
        for item in seed_entries:
            db.add(
                DomainLibraryEntry(
                    channel_id=channel.id,
                    verified=False,
                    review_status="PENDING_REVIEW",
                    source="seed",
                    **item,
                )
            )
        notes.append(f"Seeded {len(seed_entries)} Domain Library movements (marked PENDING_REVIEW).")

    # 3. Seed Memory from this channel's published/existing videos & research strictly scoped by channel_id
    if db.query(ChannelMemoryEvent).filter_by(channel_id=channel.id).count() == 0:
        projects = db.query(Project).filter_by(channel_id=channel.id).order_by(Project.id.asc()).all()
        for p in projects:
            if p.stage in ("PUBLISHED", "ANALYTICS_MONITORING", "SEO_READY", "UPLOAD_READY"):
                db.add(
                    ChannelMemoryEvent(
                        channel_id=channel.id,
                        project_id=p.id,
                        event_type="published_video",
                        title=p.title,
                        topic=p.title,
                        status="RECORDED",
                        source="seed_project",
                        metadata_json={"stage": p.stage, "format": p.format},
                    )
                )
        research_rows = (
            db.query(ResearchRecord)
            .join(Project, ResearchRecord.project_id == Project.id)
            .filter(Project.channel_id == channel.id)
            .order_by(ResearchRecord.id.desc())
            .limit(3)
            .all()
        )
        for rr in research_rows:
            db.add(
                ChannelMemoryEvent(
                    channel_id=channel.id,
                    project_id=rr.project_id,
                    event_type="research_note",
                    title=rr.topic,
                    topic=rr.topic,
                    proposed_rule=(rr.summary or "")[:400],
                    status="PENDING_APPROVAL",
                    source="seed_research",
                )
            )
        notes.append("Seeded Memory from Calkith Training projects & research.")

    return " ".join(notes)


_HEX_PLAIN_MAP: dict[str, str] = {
    "#f4f3ee": "warm off-white sketchbook paper",
    "#f5f5f0": "bright chalk white",
    "#ffffff": "clean paper white",
    "#e2e1dc": "soft warm paper grey",
    "#c8c9c5": "soft light graphite grey",
    "#8e908b": "fine light graphite",
    "#242623": "deep heavy charcoal",
    "#191b18": "deep charcoal ink",
    "#050505": "matte pitch-black scratchboard",
    "#090a0c": "matte pitch-black background",
}


def sanitize_ai_visual_prompt(text: str, *, append_negatives: bool = True) -> str:
    """Sanitize prompts sent ONLY to Flow / ChatGPT Images (never alters FFmpeg/CSS colors).

    - Replaces #XXXXXX hex codes with plain English color descriptions.
    - Replaces pencil grade tokens (2H, 6B, HB, 4B) with plain English so generators never print '2H' in margins.
    - Strips border words ('card surface', 'pencil framing lines', 'crisp white card').
    - Strips pink-elephant phrases ('extra limbs', 'whip pans', 'shaky handheld', 'neon', 'red/green', etc.)
      so Omni 1.2 / Veo never hallucinates them even if Claude writes them inside scene.visual_prompt.
    - Normalizes punctuation cleanly so duplicate clauses or 'text no text' artifacts never occur.
    """
    out = (text or "").strip()
    if not out:
        return ""
    for hx, label in _HEX_PLAIN_MAP.items():
        out = re.sub(re.escape(hx), label, out, flags=re.IGNORECASE)
    out = re.sub(r"#[0-9a-fA-F]{3,8}\b", "", out)
    out = re.sub(r"\b2H\b", "fine light", out, flags=re.IGNORECASE)
    out = re.sub(r"\b6B\b", "bold dark charcoal", out, flags=re.IGNORECASE)
    out = re.sub(r"\b4B\b", "rich dark charcoal", out, flags=re.IGNORECASE)
    out = re.sub(r"\bHB\b", "medium graphite", out, flags=re.IGNORECASE)
    for phrase in (
        r"\bcard surface\b",
        r"\bpencil framing lines?\b",
        r"\bcrisp white card\b",
        r"\bwhite card border\b",
        r"\b(?:no|zero|without|avoid)\s+extra\s+limbs?\b",
        r"\bextra\s+limbs?\b",
        r"\b(?:no|zero|without|avoid)\s+limb\s+morphing\b",
        r"\blimb\s+morphing\b",
        r"\b(?:no|zero|without|avoid)\s+shaky\s+handheld(?:\s+motion)?\b",
        r"\bshaky\s+handheld(?:\s+motion)?\b",
        r"\b(?:no|zero|without|avoid)\s+whip\s+pans?\b",
        r"\bwhip\s+pans?\b",
        r"\b(?:no|zero|without|avoid)\s+neon(?:\s+glow|\s+accents?|\s+highlights?)?\b",
        r"\bneon\b",
        r"\b(?:no|zero|without|avoid)\s+red\s*/\s*green(?:\s+highlights?|\s+cues?)?\b",
        r"\bred\s*/\s*green\b",
        r"\b(?:no|zero|without|avoid)\s+(?:creepy|deformed|distorted|warped|ugly)(?:\s+second)?\s+(?:face|faces|limbs?)?\b",
        r"\b(?:creepy|deformed|warped)\b",
    ):
        out = re.sub(phrase, "", out, flags=re.IGNORECASE)
    out = re.sub(r"\btext\s+no\s+text\b", "no text", out, flags=re.IGNORECASE)
    out = re.sub(r"\bno\s+text\s*,?\s*no\s+text\b", "no text", out, flags=re.IGNORECASE)
    # Collapse duplicated paper phrases produced when hex codes are expanded inline next to prose descriptions
    out = re.sub(r"\bwarm\s+off-white\s+warm\s+off-white\b", "warm off-white", out, flags=re.IGNORECASE)
    out = re.sub(r"\bsketchbook\s+paper\s+sketchbook\s+paper\b", "sketchbook paper", out, flags=re.IGNORECASE)
    out = re.sub(r"\bwarm\s+off-white\s+sketchbook\s+paper\s+sketchbook\s+paper\b", "warm off-white sketchbook paper", out, flags=re.IGNORECASE)
    out = re.sub(r"\bwarm\s+off-white\s+warm\s+off-white\s+sketchbook\s+paper\b", "warm off-white sketchbook paper", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(warm off-white)\s+(?:warm off-white\s+)+(sketchbook paper)\b", r"\1 \2", out, flags=re.IGNORECASE)
    out = re.sub(r"\(\s*\)", "", out)
    out = re.sub(r"\s*,\s*,+", ", ", out)
    out = re.sub(r"\.\s*\.+", ".", out)
    out = re.sub(r",\s*\.", ".", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"\s+([,.;:])", r"\1", out)
    out = out.strip(" ,;")
    if append_negatives and "no margin labels" not in out.lower():
        sep = " " if out.endswith((".", "!", "?")) else ". "
        out = f"{out}{sep}Clean blank margins, no text, no labels, no hex codes, no border box, no margin labels."
    return out


def format_flow_music_json_prompt(
    preset_or_direction: dict[str, Any],
    duration_sec: int | None = None,
) -> str:
    """Format a Google Flow Music preset or packet `music_direction` as clean 7-key JSON."""
    src = dict(preset_or_direction or {})
    raw_prompt = str(src.get("prompt") or src.get("custom_flow_music_prompt") or "").strip()
    dur = int(duration_sec or src.get("duration_sec") or 40)
    bpm_raw = src.get("bpm") or src.get("tempo_bpm")
    if bpm_raw is None:
        m_bpm = re.search(r"(\d{2,3})\s*BPM", raw_prompt, re.IGNORECASE)
        bpm_val = int(m_bpm.group(1)) if m_bpm else 104
    else:
        try:
            bpm_val = int(bpm_raw)
        except (TypeError, ValueError):
            bpm_val = 104

    payload = {
        "genre_mood": str(src.get("genre_mood") or src.get("mood") or "minimalist calm coaching lo-fi").strip(),
        "tempo_bpm": bpm_val,
        "key_feel": str(src.get("key_feel") or "warm focused minor-to-bright lift").strip(),
        "duration_sec": max(3, min(180, dur)),
        "instruments": str(src.get("instruments") or "muted kick, light snap percussion, warm sub-bass, soft synth pulse").strip(),
        "dynamic_arc": str(
            src.get("dynamic_arc")
            or src.get("elevation_timestamp_notes")
            or raw_prompt
            or "sharp opening hook hit, subtle coaching bed with wide midrange headroom, brief drop before fix, confident payoff swell"
        ).strip(),
        "vocals": "instrumental only, no vocals",
    }
    return json.dumps(payload, indent=2)


DEFAULT_CALKITH_MUSIC_PRESETS: list[dict[str, Any]] = [
    {
        "preset_key": "hook_to_payoff_arc",
        "title": "Hook-to-Payoff Coaching Arc",
        "track_role": "primary_bed",
        "duration_sec": 40,
        "bpm": 108,
        "mood": "sharp hook -> subtle bed -> confident swell",
        "prompt": (
            "Strictly instrumental, zero vocals, no singing, no spoken words. ~40 seconds, 108 BPM. "
            "Sharp percussive hook hit for seconds 0 to 3 to catch scrollers immediately, smooth drop into a subtle "
            "muted low-volume lo-fi drum and warm sub-bass coaching bed with wide midrange space for a male voiceover, "
            "then a crisp 1-second riser into a bright confident rhythmic swell for the final 10 seconds. Clean ending fade."
        ),
    },
    {
        "preset_key": "subtle_focus_bed",
        "title": "Subtle Focus Coaching Bed",
        "track_role": "primary_bed",
        "duration_sec": 40,
        "bpm": 96,
        "mood": "calm spacious muted pulse",
        "prompt": (
            "Strictly instrumental, zero vocals, no singing, no spoken words. ~40 seconds, 96 BPM. "
            "Calm, spacious muted kick, light finger-snap percussion, and gentle warm bass pulse leaving maximum "
            "headroom for a grounded male coaching voice, with a subtle confident lift in the last 8 seconds. Clean fade."
        ),
    },
    {
        "preset_key": "sudden_elevation_swell",
        "title": "Sudden Elevation Breakthrough Stinger",
        "track_role": "elevation_stinger",
        "duration_sec": 15,
        "bpm": 112,
        "mood": "crisp riser -> confident drop",
        "prompt": (
            "Strictly instrumental, zero vocals, no singing, no spoken words. ~15 seconds, 112 BPM. "
            "Crisp 1-second reverse-cymbal riser into an instant, punchy, confident minimalist beat drop designed "
            "for the exact breakthrough cue when the exercise fix clicks. Tight, clean tail."
        ),
    },
    {
        "preset_key": "calkith_hook_fix_bed",
        "title": "Calkith Form-Fix Bed (Reusable)",
        "track_role": "primary_bed",
        "duration_sec": 45,
        "bpm": 104,
        "mood": "dry minimal coaching groove",
        "prompt": (
            "Minimalist warm lo-fi coaching beat, 104 BPM, strictly instrumental, zero vocals, no guitar or piano "
            "melody cluttering midrange. Tight dry kick, subtle rimshot, soft warm sub-bass pulse, crisp steady rhythmic "
            "pocket. Clean consistent energy designed to sit smoothly under male coaching voiceover."
        ),
    },
    {
        "preset_key": "calkith_mobility_flow",
        "title": "Calkith Mobility & Flexibility Flow (Reusable)",
        "track_role": "primary_bed",
        "duration_sec": 45,
        "bpm": 88,
        "mood": "calm ambient breath pulse",
        "prompt": (
            "Calm ambient electronic chill groove, 88 BPM, strictly instrumental, no vocals. Soft pulsing low bass, "
            "airy atmospheric pad kept dark and low-mid focused, delicate shaker groove, smooth meditative discipline "
            "vibe matching slow controlled breathing and stretching."
        ),
    },
    {
        "preset_key": "calkith_motivation_drive",
        "title": "Calkith Motivation Drive (Reusable)",
        "track_role": "primary_bed",
        "duration_sec": 45,
        "bpm": 116,
        "mood": "clean athletic training pulse",
        "prompt": (
            "Clean modern minimalist electronic training pulse, 116 BPM, strictly instrumental, zero vocals, "
            "no distorted phonk cowbells. Punchy understated bassline, crisp hi-hat ticks, determined athletic focus "
            "without aggressive harshness."
        ),
    },
    {
        "preset_key": "calkith_hook_impact_stinger",
        "title": "Calkith Frame-1 Hook Hit Stinger",
        "track_role": "elevation_stinger",
        "duration_sec": 3,
        "bpm": 108,
        "mood": "tight scroll-stopper thump",
        "prompt": (
            "Short crisp 3-second minimalist percussive impact hit, tight deep sub-bass thump with short wooden snap "
            "transient and fast clean decay, strictly instrumental, no reverb tail wash, zero vocals."
        ),
    },
    {
        "preset_key": "calkith_breakthrough_swell",
        "title": "Calkith Breakthrough Swell Stinger",
        "track_role": "elevation_stinger",
        "duration_sec": 10,
        "bpm": 108,
        "mood": "1s riser -> confident payoff groove",
        "prompt": (
            "Short minimalist 10-second breakthrough beat drop, starts with a clean 1-second reverse-cymbal riser "
            "straight into a confident warm bass groove and crisp clap rhythm, uplifting athletic clarity, "
            "strictly instrumental, zero vocals."
        ),
    },
]


def _make_calkith_emotion_prompt(label: str, facial_cues: str, body_cues: str) -> str:
    raw = (
        "Create a bold, high-contrast monochrome graphite-and-charcoal character expression portrait using the EXACT same "
        "character, face shape, hair, and shorts from the attached approved front-standing reference image "
        "(strictly black-and-white graphite sketch on clean warm off-white sketchbook paper, zero color accents). "
        f"Expression: {label}. Exaggerated phone-readable facial details: {facial_cues} Body energy: {body_cues} "
        "Tight head-and-shoulders framing, expressive strong brow ridges, deep charcoal eye and jaw shadows so the "
        "emotion reads instantaneously on a small mobile screen. Plain uncluttered background."
    )
    return sanitize_ai_visual_prompt(raw, append_negatives=True)


DEFAULT_CALKITH_EMOTIONS: list[dict[str, Any]] = [
    {
        "emotion_key": "angry",
        "label": "Angry",
        "facial_cues": "Steeply angled heavy dark brows crashed down low, fierce narrowed glaring eyes with sharp lower-lid tension, flared nostrils, jaw locked hard with snarling clenched teeth and deep furrowed vertical lines between brows.",
        "body_cues": "Rigid neck cords and squared tensed shoulders.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Angry",
            "Steeply angled heavy dark brows crashed down low, fierce narrowed glaring eyes with sharp lower-lid tension, flared nostrils, jaw locked hard with snarling clenched teeth and deep furrowed vertical lines between brows.",
            "Rigid neck cords and squared tensed shoulders.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "sad",
        "label": "Sad",
        "facial_cues": "Strongly upturned inner eyebrows creating deep forehead creases, heavy glassy downcast eyelids, slumped outer eye corners, unmistakable downturned frown with tight chin dimple and dark shadowed cheekbones.",
        "body_cues": "Collapsed drooping shoulders and bowed defeated head angle.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Sad",
            "Strongly upturned inner eyebrows creating deep forehead creases, heavy glassy downcast eyelids, slumped outer eye corners, unmistakable downturned frown with tight chin dimple and dark shadowed cheekbones.",
            "Collapsed drooping shoulders and bowed defeated head angle.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "grief",
        "label": "Grief",
        "facial_cues": "Deeply pinched inner brows pulled sharply upward, raw strained glistening eyes squeezed half-shut, hollow shadowed cheeks, parted trembling lips exhaling weakly, stark dark charcoal under-eye hollows.",
        "body_cues": "Heavy hunched upper back with head bowed deeply forward.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Grief",
            "Deeply pinched inner brows pulled sharply upward, raw strained glistening eyes squeezed half-shut, hollow shadowed cheeks, parted trembling lips exhaling weakly, stark dark charcoal under-eye hollows.",
            "Heavy hunched upper back with head bowed deeply forward.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "relaxed_relief",
        "label": "Relaxed Relief",
        "facial_cues": "Noticeably lifted smoothed-out forehead, soft gently curving closed eyelids easing open in relief, calm uncreased cheek lines, relaxed slightly parted lips letting out a big smooth exhale.",
        "body_cues": "Shoulders visibly dropping low away from ears in ease.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Relaxed Relief",
            "Noticeably lifted smoothed-out forehead, soft gently curving closed eyelids easing open in relief, calm uncreased cheek lines, relaxed slightly parted lips letting out a big smooth exhale.",
            "Shoulders visibly dropping low away from ears in ease.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "high_dopamine",
        "label": "High Dopamine",
        "facial_cues": "Electric wide-awake sparkling eyes with crisp white rim highlights, arched triumphant brows, broad unmistakable confident grin lifting both cheeks high, strong squared jawline and lifted chin.",
        "body_cues": "Energized tall chest-open breakthrough stance.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "High Dopamine",
            "Electric wide-awake sparkling eyes with crisp white rim highlights, arched triumphant brows, broad unmistakable confident grin lifting both cheeks high, strong squared jawline and lifted chin.",
            "Energized tall chest-open breakthrough stance.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "frustration",
        "label": "Frustration",
        "facial_cues": "Sharply knit knotted brows squeezed tight, hard squinting strained eyes with crow-feet wrinkles, scowling nose bridge creases, grimacing clenched bared teeth with pulled-back mouth corners and heavy jaw tension.",
        "body_cues": "Tight hunched agitated shoulders fighting hard against bad form.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Frustration",
            "Sharply knit knotted brows squeezed tight, hard squinting strained eyes with crow-feet wrinkles, scowling nose bridge creases, grimacing clenched bared teeth with pulled-back mouth corners and heavy jaw tension.",
            "Tight hunched agitated shoulders fighting hard against bad form.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "tired",
        "label": "Tired",
        "facial_cues": "Very heavy drooping half-closed eyelids, dark bold fatigue hatches under eyes, slack slightly open mouth exhaling heavily, wiped-out brow lines, crisp beaded sweat drops on temple and cheek.",
        "body_cues": "Sagging exhausted posture with low heavy head.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Tired",
            "Very heavy drooping half-closed eyelids, dark bold fatigue hatches under eyes, slack slightly open mouth exhaling heavily, wiped-out brow lines, crisp beaded sweat drops on temple and cheek.",
            "Sagging exhausted posture with low heavy head.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "little_happy",
        "label": "Little Happy",
        "facial_cues": "Warm crinkled smiling eyes, smooth open relaxed brow, unmistakable friendly asymmetric closed-lip half-smile lifting one corner warmly with clean cheekbone shading.",
        "body_cues": "Easy grounded athletic posture with a calm approving nod.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Little Happy",
            "Warm crinkled smiling eyes, smooth open relaxed brow, unmistakable friendly asymmetric closed-lip half-smile lifting one corner warmly with clean cheekbone shading.",
            "Easy grounded athletic posture with a calm approving nod.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "surprised",
        "label": "Surprised",
        "facial_cues": "Dramatically high-arched raised eyebrows with horizontal forehead lines, wide alert round eyes showing crisp white sclera, parted rounded O-shaped mouth of instant realization.",
        "body_cues": "Quick subtle lean-back pause of sudden discovery.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Surprised",
            "Dramatically high-arched raised eyebrows with horizontal forehead lines, wide alert round eyes showing crisp white sclera, parted rounded O-shaped mouth of instant realization.",
            "Quick subtle lean-back pause of sudden discovery.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
    {
        "emotion_key": "excitement",
        "label": "Excitement",
        "facial_cues": "Bright wide energized eyes, boldly raised cheeks, dynamic wide-open enthusiastic smile with high expressive eyebrows and crisp bright highlights.",
        "body_cues": "Forward-leaning springy ready-to-train energy.",
        "generation_prompt": _make_calkith_emotion_prompt(
            "Excitement",
            "Bright wide energized eyes, boldly raised cheeks, dynamic wide-open enthusiastic smile with high expressive eyebrows and crisp bright highlights.",
            "Forward-leaning springy ready-to-train energy.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
    },
]

EMOTION_INTENSITY_MODIFIERS: dict[str, str] = {
    "subtle": "Subtle, understated expression",
    "moderate": "Clear, natural expression",
    "intense": "Strong, unmistakable high-intensity expression",
}


def _strip_hex_codes(text: str) -> str:
    return re.sub(r"#[0-9a-fA-F]{3,8}\b", "", text or "").replace("  ", " ").strip()


def normalize_emotions_list(raw: Any, *, is_calkith: bool = False) -> list[dict[str, Any]]:
    """Return normalized emotion cards without overwriting any existing user-edited entries."""
    items = raw if isinstance(raw, list) else []
    if not items:
        return json.loads(json.dumps(DEFAULT_CALKITH_EMOTIONS)) if is_calkith else []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(entry.get("emotion_key") or "").strip().lower()).strip("_")
        if not key or key in seen:
            continue
        seen.add(key)
        status = str(entry.get("status") or "PENDING").strip().upper()
        if status not in ("PENDING", "APPROVED"):
            status = "PENDING"
        asset_id = entry.get("reference_image_asset_id")
        try:
            asset_id_int = int(asset_id) if asset_id is not None and str(asset_id).strip() != "" else None
        except (TypeError, ValueError):
            asset_id_int = None
        out.append(
            {
                "emotion_key": key,
                "label": str(entry.get("label") or key.replace("_", " ").title()).strip()[:80],
                "facial_cues": _strip_hex_codes(str(entry.get("facial_cues") or "").strip()),
                "body_cues": _strip_hex_codes(str(entry.get("body_cues") or "").strip()),
                "generation_prompt": _strip_hex_codes(str(entry.get("generation_prompt") or "").strip()),
                "reference_image_asset_id": asset_id_int,
                "status": status,
            }
        )
    return out


FLOOR_ACTIVE_EXERCISE_TOKENS = (
    "floor_prone_supine",
    "floor",
    "bridge",
    "plank",
    "push-up",
    "pushup",
    "squat",
    "lunge",
    "hollow",
    "dead bug",
    "crunch",
    "dip",
    "row",
    "slide",
    "hanging",
    "pull-up",
    "pullup",
    "lie flat",
    "lying",
    "mat",
)


def is_floor_or_active_exercise(layout_ref: str = "", exercise_name: str = "", scene_text: str = "") -> bool:
    blob = f"{layout_ref} {exercise_name} {scene_text}".lower()
    return any(tok in blob for tok in FLOOR_ACTIVE_EXERCISE_TOKENS)


def format_emotion_flow_cues(
    brain: ChannelBrain | None,
    emotion_key: str,
    intensity: str = "moderate",
    *,
    layout_ref: str = "",
    exercise_name: str = "",
    scene_text: str = "",
) -> str:
    """Plain-English facial cue snippet for Google Flow prompts.

    For active exercise / floor scenes, strips standing `body_cues` so emotions NEVER
    lift the character's head off the mat or break exercise posture.
    """
    if not brain or not emotion_key:
        return ""
    ek = re.sub(r"[^a-z0-9_]+", "_", emotion_key.strip().lower()).strip("_")
    cards = brain.emotions_json if isinstance(brain.emotions_json, list) else []
    card = next((c for c in cards if isinstance(c, dict) and str(c.get("emotion_key") or "").lower() == ek), None)
    if not card:
        return ""
    lvl = str(intensity or "moderate").strip().lower()
    mod = EMOTION_INTENSITY_MODIFIERS.get(lvl, EMOTION_INTENSITY_MODIFIERS["moderate"])
    facial = sanitize_ai_visual_prompt(str(card.get("facial_cues") or ""), append_negatives=False)
    body = sanitize_ai_visual_prompt(str(card.get("body_cues") or ""), append_negatives=False)
    floor_safe = is_floor_or_active_exercise(layout_ref, exercise_name, scene_text)
    if floor_safe:
        parts = [f"{mod} ({card.get('label') or ek} — FACE ONLY, keep head/body locked to exercise position):"]
        if facial:
            parts.append(facial)
    else:
        parts = [f"{mod} ({card.get('label') or ek}):"]
        if facial:
            parts.append(facial)
        if body:
            parts.append(body)
    return " ".join(parts).strip()


def normalize_project_title(title: str) -> str:
    """Canonical key for duplicate-project and already-covered-content checks."""
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", (title or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def find_duplicate_project(
    db: Session,
    channel_id: int,
    *,
    title: str = "",
    idea_id: int | None = None,
    source_concept_key: str | None = None,
    exclude_project_id: int | None = None,
) -> Project | None:
    """Return an existing active (non-archived) project on `channel_id` matching idea, concept key, or normalized title."""
    norm_title = normalize_project_title(title)
    norm_key = (source_concept_key or "").strip().lower() or None
    q = db.query(Project).filter(Project.channel_id == channel_id, Project.stage != "ARCHIVED")
    if exclude_project_id is not None:
        q = q.filter(Project.id != exclude_project_id)
    for proj in q.order_by(Project.id.asc()).all():
        if idea_id is not None and proj.idea_id == idea_id:
            return proj
        if norm_key and (proj.source_concept_key or "").strip().lower() == norm_key:
            return proj
        if norm_title and normalize_project_title(proj.title) == norm_title:
            return proj
    return None


def duplicate_project_error_payload(existing: Project) -> dict[str, Any]:
    return {
        "code": "DUPLICATE_PROJECT",
        "existing_project_id": existing.id,
        "existing_title": existing.title,
        "existing_stage": existing.stage,
        "message": f"Project already exists for this channel (#{existing.id}: {existing.title}).",
    }


def get_channel_covered_topics(db: Session, channel_id: int) -> list[dict[str, Any]]:
    """All existing & published/posted videos on `channel_id` (zero cross-channel leakage)."""
    from app.models import PublishingRecord

    seen_keys: set[str] = set()
    covered: list[dict[str, Any]] = []

    projects = (
        db.query(Project)
        .filter(Project.channel_id == channel_id, Project.stage != "ARCHIVED")
        .order_by(Project.id.desc())
        .all()
    )
    pubs_by_pid = {
        r.project_id: r
        for r in db.query(PublishingRecord).join(Project, Project.id == PublishingRecord.project_id).filter(Project.channel_id == channel_id).all()
    }
    for p in projects:
        pub = pubs_by_pid.get(p.id)
        is_posted = p.stage in ("PUBLISHED", "ANALYTICS_MONITORING", "LEARNING_COMPLETE") or bool(pub and pub.youtube_video_url)
        pub_title = (pub.title or "").strip() if pub else ""
        proj_title = (p.title or "").strip()
        canonical_title = (pub_title if (is_posted and pub_title) else (proj_title or pub_title)).strip()
        nk = normalize_project_title(canonical_title)
        if not nk:
            continue
        alt_norms = sorted(
            {
                n
                for n in (normalize_project_title(proj_title), normalize_project_title(pub_title))
                if n
            }
        )
        if nk in seen_keys:
            continue
        seen_keys.add(nk)
        for an in alt_norms:
            seen_keys.add(an)
        covered.append(
            {
                "title": canonical_title,
                "norm_title": nk,
                "alt_norm_titles": alt_norms,
                "source": f"Project #{p.id} ({p.stage})",
                "project_id": p.id,
                "is_published": is_posted,
                "stage": p.stage,
            }
        )

    for m in (
        db.query(ChannelMemoryEvent)
        .filter(
            ChannelMemoryEvent.channel_id == channel_id,
            ChannelMemoryEvent.event_type == "published_video",
        )
        .all()
    ):
        t = (m.title or "").strip()
        nk = normalize_project_title(t)
        if not nk or nk in seen_keys:
            continue
        seen_keys.add(nk)
        covered.append(
            {
                "title": t,
                "norm_title": nk,
                "source": "Published Memory",
                "project_id": None,
                "is_published": True,
                "stage": "PUBLISHED",
            }
        )
    return covered


def format_already_covered_exclusion_block(db: Session, channel_id: int) -> str:
    """Explicit block injected into EVERY research/creative/script prompt BEFORE AI runs.

    Deduplicates strictly by `project_id` (canonical latest title only) and near-duplicate
    normalized titles so renamed copies of the same video never print twice.
    """
    import difflib

    covered = get_channel_covered_topics(db, channel_id)
    if not covered:
        return ""
    deduped: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    seen_norms: list[str] = []
    seen_kw_sets: list[set[str]] = []

    for item in covered:
        pid = item.get("project_id")
        if pid is not None:
            if pid in seen_pids:
                continue
            seen_pids.add(pid)
        nk = str(item.get("norm_title") or normalize_project_title(str(item.get("title") or "")))
        if not nk:
            continue
        if nk in seen_norms:
            continue
        kws = _keywords(str(item.get("title") or ""))
        is_near_dup = False
        for prev_nk, prev_kws in zip(seen_norms, seen_kw_sets):
            if difflib.SequenceMatcher(None, nk, prev_nk).ratio() >= 0.85:
                is_near_dup = True
                break
            if kws and prev_kws:
                overlap = kws & prev_kws
                sim = len(overlap) / max(1, min(len(kws), len(prev_kws)))
                if len(overlap) >= 3 and sim >= 0.8:
                    is_near_dup = True
                    break
        if is_near_dup:
            continue
        seen_norms.append(nk)
        seen_kw_sets.append(kws)
        deduped.append(item)

    if not deduped:
        return ""
    lines = [
        "**ALREADY COVERED / PUBLISHED ON THIS CHANNEL — STRICTLY DO NOT SUGGEST, REPEAT, OR REWORD THESE:**"
    ]
    for item in deduped[:60]:
        tag = "PUBLISHED" if item["is_published"] else item["stage"]
        lines.append(f"- [{tag}] {item['title']}")
    lines.append(
        "Every new idea/concept you propose MUST cover a genuinely NEW topic, exercise, mistake, or angle not listed above."
    )
    return "\n".join(lines)


def is_content_already_covered(
    db: Session,
    channel_id: int,
    title: str,
    hook: str = "",
) -> tuple[bool, dict[str, Any] | None]:
    """Return (True, match_info) if candidate matches any existing/published video on `channel_id`.

    - Exact normalized title match blocks against ANY active or published project.
    - High keyword similarity (>= 0.65 with >= 3 shared words, or >= 0.75 with >= 2) blocks against
      PUBLISHED/posted content without falsely blocking concepts derived from an active IDEA/RESEARCHED brief.
    """
    nk = normalize_project_title(title)
    probe_words = _keywords(f"{title} {hook}")
    if not nk and not probe_words:
        return False, None

    covered = get_channel_covered_topics(db, channel_id)
    for item in covered:
        alt_norms = set(item.get("alt_norm_titles") or [])
        if nk and (item["norm_title"] == nk or nk in alt_norms):
            return True, {**item, "reason": "exact_title_match", "score": 1.0}
        if not item.get("is_published"):
            continue
        other_words = _keywords(item["title"])
        if probe_words and other_words:
            overlap = probe_words & other_words
            sim = len(overlap) / max(1, min(len(probe_words), len(other_words)))
            if (len(overlap) >= 3 and sim >= 0.65) or (len(overlap) >= 2 and sim >= 0.75):
                return True, {**item, "reason": "high_similarity", "overlap": sorted(overlap), "score": round(sim, 2)}
    return False, None


PROP_CATEGORIES: tuple[str, ...] = (
    "home_furniture",
    "everyday_object",
    "hanging_surface",
    "sports",
    "custom",
)


def _make_calkith_prop_prompt(label: str, visual_description: str, interaction_physics: str) -> str:
    return (
        "Create a clean standalone monochrome graphite-and-charcoal sketch prop reference illustration on seamless warm "
        "off-white sketchbook paper (strictly black-and-white greyscale, zero color accents, zero human figures). "
        f"Prop: {label}. Visual details: {visual_description} Grounding cues: {interaction_physics} "
        "Centered three-quarter studio view showing full structure and straight resting shadow on the floor line. "
        "Delicate light pencil outlines, bold charcoal cross-hatching for weight and edges. No text, no watermarks, no background clutter."
    )


DEFAULT_CALKITH_PROPS: list[dict[str, Any]] = [
    {
        "prop_key": "rectangular_chair",
        "label": "Rectangular Chair",
        "category": "home_furniture",
        "when_to_use": "Use for incline push-ups, decline push-ups, Bulgarian split squats, tricep dips, couch or hip-flexor stretches, and elevated step-ups.",
        "interaction_physics": "Palms or feet planted flat on the solid edge, all four chair legs stay rock-solid on the floor line with zero sliding, tipping, or floating.",
        "visual_description": "Sturdy minimalist rectangular wooden or metal-frame chair with clean straight legs, flat rectangular seat, and simple upright backrest rendered in crisp monochrome charcoal sketch lines.",
        "generation_prompt": _make_calkith_prop_prompt(
            "Rectangular Chair",
            "Sturdy minimalist rectangular chair with clean straight legs, flat seat, and simple upright backrest.",
            "All four straight legs rest firmly on a clean horizontal floor line with grounded contact shadows.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
        "is_active": True,
    },
    {
        "prop_key": "bath_towel",
        "label": "Bath Towel",
        "category": "everyday_object",
        "when_to_use": "Use for standing or anchor towel rows, shoulder dislocates, floor slide drills, isometric pulling drills, and knee padding.",
        "interaction_physics": "Hands grip the towel firmly with natural taut fabric tension during pulls; when folded under knees or sliding on the floor, edges stay flat against the floor line.",
        "visual_description": "Thick folded or rolled cotton bath towel with soft charcoal weave shading, clean hem lines, and realistic fabric creases in monochrome graphite sketch style.",
        "generation_prompt": _make_calkith_prop_prompt(
            "Bath Towel",
            "Thick folded and rolled cotton bath towel with subtle woven texture lines and clean folded creases.",
            "Rests flat on the sketchbook floor line with soft grounded contact shadow underneath.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
        "is_active": True,
    },
    {
        "prop_key": "sports_ball",
        "label": "Sports Ball",
        "category": "sports",
        "when_to_use": "Use for adductor or inner-thigh squeezes, uneven offset push-ups, core pass-throughs, and balance stability drills.",
        "interaction_physics": "Slightly compresses or stays locked under steady hand/knee pressure with firm contact against the floor or inner thighs; zero drifting or levitating.",
        "visual_description": "Standard round football or basketball drawn in crisp monochrome charcoal panel lines with subtle rounded shading and crisp white rim highlight.",
        "generation_prompt": _make_calkith_prop_prompt(
            "Sports Ball",
            "Standard round football or basketball with crisp dark charcoal seam panel lines and rounded graphite shading.",
            "Sits solidly on the floor line with a tight dark contact shadow directly underneath.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
        "is_active": True,
    },
    {
        "prop_key": "pullup_bar",
        "label": "Pull-Up Bar",
        "category": "hanging_surface",
        "when_to_use": "Use for dead hangs, scapular pull-ups, negative pull-ups, standard pull-ups, and hanging knee raises when a bar is used.",
        "interaction_physics": "Hands wrap completely over the horizontal bar with firm knuckle grip; bar remains rigid and level across the upper frame while body hangs vertically with natural gravity.",
        "visual_description": "Minimalist straight horizontal pull-up bar anchored cleanly between sturdy vertical supports at the top frame, drawn in crisp dark charcoal sketch strokes.",
        "generation_prompt": _make_calkith_prop_prompt(
            "Pull-Up Bar",
            "Minimalist straight horizontal steel pull-up bar anchored firmly between two clean vertical side posts at the top of the frame.",
            "Rigid straight horizontal bar with subtle charcoal grip texture and clean vertical architectural anchoring.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
        "is_active": True,
    },
    {
        "prop_key": "concrete_house_slab",
        "label": "Concrete House Slab",
        "category": "hanging_surface",
        "when_to_use": "Use for no-bar home hanging, scapular pulls, grip hangs, and home pull-up progressions using household architecture (always include a brief safety check note to confirm the ledge is solid structural concrete).",
        "interaction_physics": "Fingers hook solidly over the square structural concrete edge; concrete slab stays completely immovable in the upper frame. Always include a brief safety check note confirming solid structural concrete before hanging.",
        "visual_description": "Solid overhead concrete house slab or sturdy doorway concrete lintel ledge with a clean thick architectural edge, subtle stippled concrete charcoal texture, and strong underside shading.",
        "generation_prompt": _make_calkith_prop_prompt(
            "Concrete House Slab",
            "Solid overhead concrete house slab and sturdy doorway concrete lintel ledge with a thick clean flat architectural edge and subtle stippled stone texture.",
            "Heavy immovable structural edge anchored across the upper frame with crisp shadow beneath the overhang.",
        ),
        "reference_image_asset_id": None,
        "status": "PENDING",
        "is_active": True,
    },
]


def normalize_props_library(raw: Any, *, is_calkith: bool = False) -> list[dict[str, Any]]:
    """Return normalized prop cards strictly preserving user edits; seed 5 starters only when empty on Calkith."""
    items = raw if isinstance(raw, list) else []
    if not items:
        return json.loads(json.dumps(DEFAULT_CALKITH_PROPS)) if is_calkith else []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(entry.get("prop_key") or entry.get("label") or "").strip().lower()).strip("_")
        if not key or key in seen:
            continue
        seen.add(key)
        cat = str(entry.get("category") or "custom").strip().lower()
        if cat not in PROP_CATEGORIES:
            cat = "custom"
        status = str(entry.get("status") or "PENDING").strip().upper()
        if status not in ("PENDING", "APPROVED"):
            status = "PENDING"
        aid = entry.get("reference_image_asset_id")
        try:
            aid_int = int(aid) if aid is not None and str(aid).strip() != "" else None
        except (TypeError, ValueError):
            aid_int = None
        out.append(
            {
                "prop_key": key,
                "label": str(entry.get("label") or key.replace("_", " ").title()).strip()[:80],
                "category": cat,
                "when_to_use": _strip_hex_codes(str(entry.get("when_to_use") or "").strip()),
                "interaction_physics": _strip_hex_codes(str(entry.get("interaction_physics") or "").strip()),
                "visual_description": _strip_hex_codes(str(entry.get("visual_description") or "").strip()),
                "generation_prompt": _strip_hex_codes(str(entry.get("generation_prompt") or "").strip()),
                "reference_image_asset_id": aid_int,
                "status": status,
                "is_active": bool(entry.get("is_active", True)),
            }
        )
    return out


def format_props_selection_prompt_block(brain: ChannelBrain | None, *, is_calkith: bool = False) -> str:
    """Build compact smart-prop catalog + strict selection rules for Claude/ChatGPT/Gemini prompts."""
    if not brain:
        return ""
    cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    active = [c for c in cards if c.get("is_active", True)]
    if not active:
        return ""
    lines = ["**Reusable Props Library (Smart Selection Rules — NEVER force props):**"]
    for c in active:
        lines.append(f"- `{c['prop_key']}` ({c['label']}): {c['when_to_use']}")
    lines.append(
        "- DEFAULT `props_in_scene` to `[]` (empty array) for pure bodyweight, floor, or wall exercises.\n"
        "- Select 1 prop (max 2) ONLY when the exercise biomechanics genuinely require it according to `when_to_use`.\n"
        "- Keep prop consistency across consecutive scenes of the same drill (do not swap `pullup_bar` to `concrete_house_slab` mid-drill unless explicitly showing a home alternative)."
    )
    return "\n".join(lines)


def format_props_flow_instructions(brain: ChannelBrain | None, prop_keys: list[str] | None, *, is_calkith: bool = False) -> str:
    """Plain-English (zero #HEX) prop description + physics for Google Flow, or empty-floor directive when none."""
    keys = [str(k).strip().lower() for k in (prop_keys or []) if str(k).strip()]
    if not keys:
        return "clean empty warm sketchbook floor, zero furniture, zero extra props"
    if not brain:
        return ""
    cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    by_key = {c["prop_key"]: c for c in cards}
    parts: list[str] = []
    for k in keys:
        card = by_key.get(k)
        if not card:
            continue
        desc = _strip_hex_codes(card.get("visual_description") or "")
        phys = _strip_hex_codes(card.get("interaction_physics") or "")
        seg = f"Prop ({card['label']}): {desc}"
        if phys:
            seg += f" Physics: {phys}"
        parts.append(seg.strip())
    return " | ".join(parts)


def get_or_seed_channel_brain(db: Session, channel_id: int) -> ChannelBrain:
    """Fetch existing ChannelBrain or seed strictly for `channel_id` (zero cross-channel leakage)."""
    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise ValueError(f"Channel #{channel_id} not found.")

    brain = db.query(ChannelBrain).filter_by(channel_id=channel_id).first()
    if brain:
        is_calkith = _is_calkith_channel(channel)
        changed = False
        # Auto-apply Calkith Monochrome Sketch & Modesty Override if legacy pre-override seed is stored
        if is_calkith:
            vk = dict(brain.visual_kit or {})
            pal = dict(vk.get("palette") or {})
            chars = list(vk.get("characters") or [])
            legacy_handle = chars and chars[0].get("handle") == "@Calkith_Anatomy"
            legacy_color = pal.get("active_muscle") == "#D6453A"
            if legacy_handle or legacy_color:
                fresh_vk = _default_calkith_seed(channel)["visual_kit"]
                vk["palette"] = fresh_vk["palette"]
                vk["muscle_groups"] = fresh_vk["muscle_groups"]
                vk["characters"] = fresh_vk["characters"]
                vk["environments"] = fresh_vk["environments"]
                vk["lighting_and_style"] = fresh_vk["lighting_and_style"]
                brain.visual_kit = vk
                changed = True
            bud = dict(brain.production_budget or {})
            if not bud.get("thumbnail_engine"):
                bud["max_flow_credits"] = 48 if int(bud.get("max_flow_credits") or 50) == 50 else bud.get("max_flow_credits")
                bud["thumbnail_engine"] = "chatgpt"
                brain.production_budget = bud
                changed = True
        if not brain.editing_profile_json:
            brain.editing_profile_json = normalize_editing_profile({}, is_calkith=is_calkith)
            changed = True
        if not brain.audio_profile_json:
            brain.audio_profile_json = normalize_audio_profile({}, fallback_voice_kit=brain.voice_kit)
            changed = True
        if not brain.emotions_json and is_calkith:
            brain.emotions_json = json.loads(json.dumps(DEFAULT_CALKITH_EMOTIONS))
            changed = True
        if not brain.props_library_json and is_calkith:
            brain.props_library_json = json.loads(json.dumps(DEFAULT_CALKITH_PROPS))
            changed = True
        if changed:
            db.commit()
            db.refresh(brain)
        return brain

    is_calkith = _is_calkith_channel(channel)
    cfg = _default_calkith_seed(channel) if is_calkith else _default_generic_seed(channel)
    seeded_notes = _seed_calkith_domain_and_memory(db, channel) if is_calkith else f"Initialized clean Brain for {channel.name}."

    brain = ChannelBrain(
        channel_id=channel.id,
        default_format=cfg["default_format"],
        visual_mode=cfg["visual_mode"],
        bible=cfg["bible"],
        visual_kit=cfg["visual_kit"],
        voice_kit=cfg["voice_kit"],
        ai_routing=cfg["ai_routing"],
        production_budget=cfg["production_budget"],
        gate_checklists=cfg["gate_checklists"],
        editing_profile_json=cfg["editing_profile_json"],
        audio_profile_json=cfg["audio_profile_json"],
        emotions_json=json.loads(json.dumps(DEFAULT_CALKITH_EMOTIONS)) if is_calkith else [],
        props_library_json=json.loads(json.dumps(DEFAULT_CALKITH_PROPS)) if is_calkith else [],
        review_status=cfg["review_status"],
        seeded_notes=seeded_notes,
    )
    db.add(brain)
    db.commit()
    db.refresh(brain)
    return brain


def _keywords(text: str) -> set[str]:
    stop = {"with", "your", "this", "that", "from", "start", "only", "first", "cant", "dont", "how", "make", "best"}
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 4 and w not in stop}


def check_idea_repetition(db: Session, channel_id: int, title: str, hook: str = "") -> dict[str, Any]:
    """Compare candidate title/hook strictly against THIS channel's Memory, Projects, and Ideas."""
    probe_words = _keywords(f"{title} {hook}")
    if not probe_words:
        return {"is_repetitive": False, "matches": []}

    existing: list[tuple[str, str]] = []
    for p in db.query(Project).filter_by(channel_id=channel_id).all():
        existing.append((f"Project #{p.id} ({p.stage})", p.title))
    for i in db.query(ContentIdea).filter_by(channel_id=channel_id).all():
        existing.append((f"Idea #{i.id}", f"{i.title} {i.hook or ''}"))
    for m in db.query(ChannelMemoryEvent).filter(
        ChannelMemoryEvent.channel_id == channel_id,
        ChannelMemoryEvent.event_type.in_(["published_video", "rejection"]),
    ).all():
        existing.append((f"Memory ({m.event_type})", f"{m.title} {m.hook}"))

    matches: list[dict[str, Any]] = []
    for label, text in existing:
        other = _keywords(text)
        if not other:
            continue
        overlap = probe_words & other
        sim = len(overlap) / max(1, min(len(probe_words), len(other)))
        if len(overlap) >= 2 and sim >= 0.45:
            matches.append({"source": label, "text": text[:140], "overlap": sorted(overlap), "score": round(sim, 2)})

    return {"is_repetitive": len(matches) > 0, "matches": matches[:5]}


def check_asset_cooldown(db: Session, channel_id: int, cooldown_videos: int = 5) -> dict[str, Any]:
    """Check stock_footage & reference_clip assets on `channel_id` used within the last `cooldown_videos`."""
    assets = (
        db.query(Asset)
        .filter(
            Asset.channel_id == channel_id,
            Asset.asset_type.in_(["stock_footage", "reference_clip"]),
        )
        .order_by(Asset.id.asc())
        .all()
    )
    recent_projects = (
        db.query(Project)
        .filter_by(channel_id=channel_id)
        .order_by(Project.created_at.desc())
        .limit(cooldown_videos)
        .all()
    )
    cutoff_dt = recent_projects[-1].created_at if len(recent_projects) >= cooldown_videos else None

    warnings: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    for a in assets:
        in_cooldown = False
        if (a.usage_count or 0) > 0 and a.last_used_at is not None:
            if cutoff_dt is None:
                in_cooldown = True
            else:
                la = a.last_used_at.replace(tzinfo=timezone.utc) if a.last_used_at.tzinfo is None else a.last_used_at
                cd = cutoff_dt.replace(tzinfo=timezone.utc) if cutoff_dt.tzinfo is None else cutoff_dt
                in_cooldown = la >= cd
        entry = {
            "asset_id": a.id,
            "asset_uid": a.asset_uid,
            "name": a.name,
            "asset_type": a.asset_type,
            "usage_count": int(a.usage_count or 0),
            "last_used_at": a.last_used_at.isoformat() if a.last_used_at else None,
            "in_cooldown": in_cooldown,
        }
        items.append(entry)
        if in_cooldown:
            warnings.append(
                {
                    **entry,
                    "warning": f"'{a.name}' ({a.asset_type}) was used recently ({a.usage_count} total use(s)) — wait at least {cooldown_videos} videos before reusing to avoid audience fatigue / repetitive content flags.",
                }
            )
    return {"cooldown_window_videos": cooldown_videos, "items": items, "warnings": warnings}


def record_asset_usage(db: Session, asset_id: int) -> dict[str, Any]:
    asset = db.query(Asset).filter_by(id=asset_id).first()
    if not asset:
        raise ValueError(f"Asset #{asset_id} not found.")
    asset.usage_count = int(asset.usage_count or 0) + 1
    asset.last_used_at = _utcnow()
    db.commit()
    db.refresh(asset)
    return {
        "asset_id": asset.id,
        "asset_uid": asset.asset_uid,
        "usage_count": asset.usage_count,
        "last_used_at": asset.last_used_at.isoformat() if asset.last_used_at else None,
    }


def record_rejection_and_propose_rule(
    db: Session,
    project: Project,
    *,
    reason: str,
    from_stage: str,
    return_to_stage: str,
) -> ChannelMemoryEvent:
    """Log rejection into THIS channel's Memory and propose a rule candidate for explicit human acceptance."""
    clean_reason = (reason or "").strip()
    proposed = f"Before passing {from_stage}, check: {clean_reason}" if clean_reason else ""
    ev = ChannelMemoryEvent(
        channel_id=project.channel_id,
        project_id=project.id,
        event_type="rejection",
        title=project.title,
        topic=f"{from_stage} → {return_to_stage}",
        reason=clean_reason,
        proposed_rule=proposed,
        status="PENDING_APPROVAL",
        source="human_rejection",
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def decide_memory_event(db: Session, event_id: int, *, accept: bool, edited_rule: str | None = None) -> dict[str, Any]:
    ev = db.query(ChannelMemoryEvent).filter_by(id=event_id).first()
    if not ev:
        raise ValueError(f"Memory event #{event_id} not found.")
    if edited_rule is not None and edited_rule.strip():
        ev.proposed_rule = edited_rule.strip()

    ev.status = "ACCEPTED" if accept else "DISCARDED"
    kb_entry_id = None
    if accept and ev.proposed_rule.strip():
        kb = KnowledgeEntry(
            channel_id=ev.channel_id,
            category="brain_rule",
            title=ev.title[:180] or "Channel Brain Rule",
            content=ev.proposed_rule.strip(),
            kind="rule",
            editable=True,
        )
        db.add(kb)
        db.flush()
        kb_entry_id = kb.id
    db.commit()
    return {"id": ev.id, "status": ev.status, "knowledge_entry_id": kb_entry_id}


def get_assets_readiness(db: Session, channel_id: int) -> dict[str, Any]:
    """Assets-First Readiness Check per channel (Character Layouts, Body/Look Accent, Environment, Voice, Music)."""
    brain = get_or_seed_channel_brain(db, channel_id)
    vkit = dict(brain.visual_kit or {})
    ap = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=brain.voice_kit)
    assets = (
        db.query(Asset)
        .filter_by(channel_id=channel_id, approval_status="APPROVED")
        .order_by(Asset.id.desc())
        .all()
    )
    tracks_count = db.query(MusicLibraryTrack).filter_by(channel_id=channel_id).count()

    char_assets = [a for a in assets if a.asset_type in ("character_profile", "reference_image")]
    look_assets = [a for a in assets if a.asset_type in ("body_proportions", "clothing", "art_direction", "visual_identity")]
    env_assets = [a for a in assets if a.asset_type == "environment"]

    has_char_lock = bool((vkit.get("characters") or [{}])[0].get("identity_lock"))
    has_env_text = bool(vkit.get("environments"))
    has_voice = bool(ap.get("voice_id"))

    checks = [
        {
            "key": "character_layouts",
            "label": "Character Base Layouts (Image / Lock)",
            "ready": bool(char_assets) or has_char_lock,
            "has_uploaded_images": len(char_assets),
            "detail": f"{len(char_assets)} uploaded ref(s), text lock={'ready' if has_char_lock else 'missing'}",
        },
        {
            "key": "look_accent",
            "label": "Body / Look Accent Lock",
            "ready": bool(look_assets) or bool(vkit.get("palette")),
            "has_uploaded_images": len(look_assets),
            "detail": f"{len(look_assets)} visual/clothing ref(s), palette={'set' if vkit.get('palette') else 'missing'}",
        },
        {
            "key": "environment_anchor",
            "label": "Environment Anchor",
            "ready": bool(env_assets) or has_env_text,
            "has_uploaded_images": len(env_assets),
            "detail": f"{len(env_assets)} env image(s), anchor text={'set' if has_env_text else 'missing'}",
        },
        {
            "key": "narrator_voice",
            "label": "Narrator Voice Profile",
            "ready": has_voice,
            "has_uploaded_images": 0,
            "detail": f"Voice: {ap.get('voice_id')} ({ap.get('accent_cadence_note', '')})",
        },
        {
            "key": "music_library",
            "label": "Music Library Track(s)",
            "ready": tracks_count > 0,
            "has_uploaded_images": tracks_count,
            "detail": f"{tracks_count} saved reusable track(s)" if tracks_count else "0 tracks yet (generate in Flow Music or upload)",
        },
    ]
    missing = [c["label"] for c in checks if not c["ready"]]
    approved_visual_assets = []
    seen_ids: set[int] = set()
    for a in (char_assets + look_assets + env_assets + assets):
        if a.id in seen_ids or not a.file_path:
            continue
        p = (settings.data_dir / a.file_path).resolve()
        if not p.exists() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            continue
        seen_ids.add(a.id)
        approved_visual_assets.append(
            {
                "id": a.id,
                "asset_uid": a.asset_uid,
                "name": a.name,
                "asset_type": a.asset_type,
                "abs_path": str(p),
            }
        )
    return {
        "channel_id": channel_id,
        "ready": len(missing) == 0,
        "missing": missing,
        "uploaded_image_count": len(char_assets) + len(look_assets) + len(env_assets),
        "approved_visual_assets": approved_visual_assets,
        "summary": {
            "character_base_images": len(char_assets),
            "environment_anchor": bool(env_assets) or has_env_text,
            "voice_profile": has_voice,
            "music_tracks": tracks_count,
        },
        "checks": checks,
    }


def assemble_stage_prompt(
    db: Session,
    *,
    channel_id: int,
    stage: str,
    project_id: int | None = None,
    topic: str = "",
    use_kokoro_narration: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Single deterministic prompt assembler selecting ONLY the channel_id blocks needed for `stage`."""
    valid_stages = {"research", "creative", "script", "visual", "flow", "thumbnail", "music", "seo"}
    if stage not in valid_stages:
        raise ValueError(f"Invalid prompt stage '{stage}'. Valid: {sorted(valid_stages)}")

    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise ValueError(f"Channel #{channel_id} not found.")
    brain = get_or_seed_channel_brain(db, channel_id)
    project = db.query(Project).filter_by(id=project_id, channel_id=channel_id).first() if project_id else None

    bible = dict(brain.bible or {})
    vkit = dict(brain.visual_kit or {})
    voice = dict(brain.voice_kit or {})
    ap = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=voice)
    ep = normalize_editing_profile(brain.editing_profile_json, is_calkith=_is_calkith_channel(channel))
    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    routing = normalize_ai_routing(brain.ai_routing)
    route_lookup = "video" if stage == "flow" else stage
    stage_route = routing.get(route_lookup, {"primary": "chatgpt", "primary_account": "", "fallback": [], "fallback_account": ""})
    target_total_sec = int(
        (extra or {}).get("target_duration_sec")
        or (project.target_duration_sec if project and project.target_duration_sec else 0)
        or (
            budget.get("default_long_duration_sec", 420)
            if (project and project.format == "long") or brain.default_format == "long"
            else budget.get("default_short_duration_sec", 30)
        )
    )

    approved_assets = (
        db.query(Asset)
        .filter_by(channel_id=channel_id, approval_status="APPROVED", reusable=True)
        .order_by(Asset.id.asc())
        .all()
    )
    domain_entries = (
        db.query(DomainLibraryEntry)
        .filter_by(channel_id=channel_id)
        .order_by(DomainLibraryEntry.id.asc())
        .all()
    )
    accepted_rules = (
        db.query(ChannelMemoryEvent)
        .filter_by(channel_id=channel_id, status="ACCEPTED")
        .order_by(ChannelMemoryEvent.id.desc())
        .limit(8)
        .all()
    )
    recent_titles = [
        p.title
        for p in db.query(Project).filter_by(channel_id=channel_id).order_by(Project.id.desc()).limit(10).all()
    ]
    cooldown_info = check_asset_cooldown(db, channel_id)
    rep_check = check_idea_repetition(db, channel_id, (project.title if project else topic))

    # Universal Channel Standards Block + Researched Patterns injected into EVERY stage
    chars = vkit.get("characters") or []
    char_summary = f"{chars[0].get('handle', '')}: {chars[0].get('identity_lock', '')}".strip() if chars else "None"
    env_summary = " | ".join(vkit.get("environments") or []) or "Standard channel backdrop"
    asset_catalog = ", ".join(f"{a.name} [{a.asset_type}]" for a in approved_assets[:10]) or "Pre-default Visual Kit text/ref locks"
    researched_patterns = get_active_researched_patterns(bible)
    accepted_research_notes = [
        r.proposed_rule or r.reason
        for r in accepted_rules
        if r.event_type == "research_note" and r.status == "ACCEPTED" and (r.proposed_rule or r.reason)
    ]
    seen_rb: set[str] = set()
    merged_rb: list[str] = []
    for txt in researched_patterns + accepted_research_notes:
        low = txt.strip().lower()
        if low and low not in seen_rb:
            seen_rb.add(low)
            merged_rb.append(txt.strip())
    research_block = "; ".join(merged_rb[:8])

    sections: list[str] = [
        f"### Channel Standards Block: {channel.name} ({channel.niche}) • Stage: {stage.upper()}",
        (
            f"**Channel Identity & Strategy:** Audience: {bible.get('audience', '')} | Promise: {bible.get('promise', '')}\n"
            f"**Configured Target Video Length:** {target_total_sec} seconds TOTAL (split across scenes so scene durations sum to ~{target_total_sec}s)\n"
            f"Content Pillars: {', '.join(bible.get('content_pillars') or [])}\n"
            f"Voice Tone & Delivery: {bible.get('tone', '')} ({ap.get('accent_cadence_note', '')}) | {bible.get('delivery_style', '')}\n"
            f"Style / Canvas Standards: mode={brain.visual_mode}, canvas={ep.get('canvas_bg_hex_or_image')}, cut={ep.get('cut_transition_style')}\n"
            f"Pre-Default Locked Character: {char_summary}\n"
            f"Pre-Default Locked Environment: {env_summary}\n"
            f"Approved Pre-Default Visual Kit Assets: {asset_catalog}\n"
            f"{('Researched Benchmarks & Insights Saved in Brain: ' + research_block + chr(10)) if research_block else ''}"
            f"Never Does: {'; '.join(bible.get('never_does') or [])}"
        ),
    ]

    emotion_cards = normalize_emotions_list(brain.emotions_json, is_calkith=_is_calkith_channel(channel))
    emotion_keys = [e["emotion_key"] for e in emotion_cards]
    props_block = format_props_selection_prompt_block(brain, is_calkith=_is_calkith_channel(channel))
    exclusion_block = format_already_covered_exclusion_block(db, channel_id)

    if stage in ("research", "creative"):
        if exclusion_block:
            sections.append(exclusion_block)
        elif recent_titles:
            sections.append(f"**Already Covered (Avoid Repeating):** {' | '.join(recent_titles[:8])}")
        if stage == "creative" and domain_entries:
            sections.append(f"**Domain Library Topics:** {', '.join(e.name for e in domain_entries[:12])}")
        sections.append(
            f"**Duration & Budget Cap:** Target total runtime **{target_total_sec}s** across {budget.get('min_scenes', 4)}-{budget.get('max_scenes', 6)} scenes "
            f"(max {budget.get('max_flow_credits', 48)} Flow credits @ {budget.get('credits_per_flow_clip', 10)}/clip)."
        )

    elif stage == "script":
        if exclusion_block:
            sections.append(exclusion_block)
        sections.append(
            f"**Total Duration Target ({target_total_sec}s):** Sum of all scenes' `target_duration_sec` MUST equal ~{target_total_sec}s.\n"
            f"**Main Director Authority:** Specify `scene_environment` (clean micro-setting strictly inside channel aesthetic), "
            f"9-field plain-English body placement, 3D orbital camera (`<= 90°`), face-only emotion cues on active/floor drills, "
            f"per-scene `voice_tone` + `music_cue`, and top-level `music_direction` (`reuse_library` | `generate_custom` + Flow Music prompt).\n"
            f"**Voice Pacing (Kokoro {ap.get('voice_id', 'am_onyx')} @ {ap.get('base_speed', 0.98)}x):** "
            f"Target {voice.get('target_wps_min', 2.3)}-{voice.get('target_wps_max', 2.5)} words/sec. "
            f"Pacing modes: ELEVATE (hook/payoff), NORMAL, SLOW_TEACH (form cues). {voice.get('sentence_style', '')}"
        )
        if domain_entries:
            matched = [e for e in domain_entries if (topic or (project.title if project else "")).lower()[:8] in e.name.lower()] or domain_entries[:3]
            cues_lines = [f"- {e.name} [{e.best_angle}]: cues={'; '.join(e.cues[:3])} | avoid={'; '.join(e.common_mistakes[:2])}" for e in matched]
            sections.append("**Domain Library Cues:**\n" + "\n".join(cues_lines))
        emotion_rule = (
            f"9. `emotion_state` (choose from: {', '.join(emotion_keys)}) & `emotion_intensity` (`subtle` | `moderate` | `intense`) "
            "matched to the emotional arc of EVERY scene (e.g., frustration/tired on mistake scenes, surprised/relaxed_relief when the fix clicks, little_happy/high_dopamine on the payoff).\n"
            if emotion_keys
            else ""
        )
        prop_rule = (
            "10. `props_in_scene` (array of valid active `prop_key`s; DEFAULT to `[]` for pure bodyweight/floor/wall drills — max 2 only when required by `when_to_use`).\n"
            if props_block
            else ""
        )
        if props_block:
            sections.append(props_block)
        sections.append(
            "**Required Engaging Scene Parameters (ALL Mandatory):**\n"
            "1. `environment`: Locked consistent setting from Pre-Default Environment.\n"
            "2. **Cinematic Orbital Camera System (ALL 4 fields required on every scene):**\n"
            "   - `camera_start_angle`: `front_center` | `front_left_45` | `front_right_45` | `side_profile_left` | `side_profile_right` | `back_left_45` | `back_right_45` | `back_view` | `tight_joint_closeup` | `overhead_top_down` | `split_comparison`\n"
            "   - `camera_movement`: `locked_static` | `slow_push_in` | `smooth_pull_back` | `smooth_orbit_left_45` | `smooth_orbit_right_45` | `smooth_orbit_left_90` | `smooth_orbit_right_90` | `gentle_vertical_pan` | `subtle_horizontal_track`\n"
            "   - `camera_end_angle`: same enum as `camera_start_angle` (MUST differ from `camera_start_angle` on orbital moves, NEVER exceeding 90° in one clip).\n"
            "   - `camera_speed`: `very_slow_steady` | `smooth_cinematic`\n"
            "   Use smooth 45°-90° orbital gimbal arcs on multi-plane movements (push-ups, pull-ups, squats) to reveal two planes mid-rep, and `locked_static` or `slow_push_in` on precision alignment checks.\n"
            "3. **Strict Plain-English Subject Placement (ALL required per exercise scene; no vague clinical terms alone):** "
            "`exercise_name`, `body_orientation`, `head_and_neck_placement`, `arms_and_hands_placement`, `legs_and_feet_placement`, "
            "`glued_contact_points`, `forbidden_movements`, `start_motion_end`, and `sketch_art_cue`.\n"
            "4. `elevation`: Exact camera height/elevation (`floor_level`, `eye_level`, `low_angle_15_up`, `high_45_down`, `overhead_top_down`).\n"
            "5. `hook_placement` / where the hook lands (e.g., `Frame 1 (0.0s-2.5s)` visual & spoken hook).\n"
            "6. `cut_and_edit_plan` (`scene_to_scene_transition`): Different engaging cuts/edits before each video clip.\n"
            "7. `narrator_with_assets` + `narration`: How the narrator explains using our Pre-Default Approved Assets, matched in voice tone & seconds.\n"
            "8. `music_cue` (`SUDDEN_HIT` | `SUBTLE_BED` | `MUTE_DROP` | `ELEVATE_SWELL`) & `voice_tone` (`HOOK_PUNCH` | `EMPATHETIC_MISTAKE` | `SLOW_TEACH` | `BREAKTHROUGH_LIFT` | `WARM_CLOSE`).\n"
            "9. `secondary_subject` (optional clean fine-graphite line drawing: `type` in `none` | `ghosted_pose_comparison` | `minimal_anatomy_diagram` | `clean_sketch_figure` | `progression_inset`, `description`, `placement`).\n"
            + emotion_rule
            + prop_rule
            + f"**Scene Budget:** Split **{target_total_sec}s** into {budget.get('min_scenes', 4)}-{budget.get('max_scenes', 6)} scenes "
            f"(<= {budget.get('max_flow_credits', 48)} Flow credits total)."
        )

    elif stage in ("visual", "flow"):
        envs = vkit.get("environments") or []
        matrix = vkit.get("camera_angle_matrix") or {}
        palette = vkit.get("palette") or {}
        angle_hint = ", ".join(f"{k} ({v.get('use_for', '')})" for k, v in matrix.items())

        sections.append(
            f"**Visual Mode:** {brain.visual_mode} | Canvas: {palette.get('canvas', '#F4F3EE')} | "
            f"Light 2H Pencil: {palette.get('light_lines', '#8E908B')} | "
            f"Active 6B Charcoal Cross-Hatch: {palette.get('active_muscle', '#242623')} | "
            f"Ink: {palette.get('ink', '#191B18')} (Strictly monochrome — ZERO color accents)"
        )
        m_groups = vkit.get("muscle_groups") or []
        if m_groups:
            sections.append(f"**11 Target Muscle Groups:** {', '.join(m_groups)}")
        if chars:
            sections.append(f"**LOCKED CHARACTER (use verbatim, never paraphrase):**\n{char_summary}")
        if envs:
            sections.append(f"**LOCKED ENVIRONMENT:** {envs[0]}")
        if angle_hint:
            sections.append(f"**Camera Angle Matrix:** {angle_hint}")
        if emotion_keys:
            sections.append(
                f"**Emotion & Expression States:** Choose `emotion_state` from [{', '.join(emotion_keys)}] and "
                "`emotion_intensity` (`subtle` | `moderate` | `intense`) per scene to match the story arc."
            )
        if props_block:
            sections.append(props_block)
        sections.append(
            "**Required Distinct Scene Specs:** Include explicit consistent `camera_angle` (without breaking continuity across cuts), "
            "`elevation` (where the elevation is: floor_level, eye_level, low_angle_15_up, high_45_down, overhead_top_down), "
            "`environment`, `subject_action` (start -> motion -> end), `hook_placement`, "
            "`cut_and_edit_plan` (varied engaging cut/edit before each clip), and `narrator_with_assets` alignment."
        )
        sections.append(
            f"**Duration & Budget Cap:** Target total runtime **{target_total_sec}s** | {budget.get('min_scenes', 4)}-{budget.get('max_scenes', 6)} scenes max "
            f"({budget.get('credits_per_flow_clip', 10)} credits/clip <= {budget.get('max_flow_credits', 48)} credits)."
        )
        if use_kokoro_narration:
            sections.append("**Audio Rule (Kokoro Narrated):** Silent visual motion only — NO spoken dialogue, NO lip movement, NO voice instructions.")
        if extra and extra.get("scene_movement"):
            sections.append(
                f"**Scene Action:** {extra.get('scene_movement')} | Angle: {extra.get('camera_angle', 'strict_side_profile')} | Elevation: {extra.get('elevation', 'eye_level')} | Transition: {extra.get('scene_transition', 'hard_cut')}"
            )
        if extra and extra.get("emotion_state"):
            em_txt = format_emotion_flow_cues(brain, str(extra.get("emotion_state")), str(extra.get("emotion_intensity") or "moderate"))
            if em_txt:
                sections.append(f"**Character Emotion (Plain English, Zero Hex):** {em_txt}")

    elif stage == "thumbnail":
        from app.packet_service import build_monochrome_thumbnail_prompt

        tk = dict((vkit.get("thumbnail_kit") or {}))
        active_way_key = str((extra or {}).get("thumbnail_way") or tk.get("active_way") or "stacked_form_split")
        active_way = next(
            (w for w in (tk.get("layout_ways") or []) if isinstance(w, dict) and w.get("key") == active_way_key),
            None,
        )
        thumb_fmt = project.format if project else str((extra or {}).get("video_format") or brain.default_format or "short")
        thumb_base = build_monochrome_thumbnail_prompt(
            title=topic or channel.name,
            focus_cue=str((extra or {}).get("focus_cue") or ""),
            active_muscles=(extra or {}).get("active_muscles"),
            video_format=thumb_fmt,
            wrong_form=str((extra or {}).get("wrong_form") or ""),
            correct_form=str((extra or {}).get("correct_form") or ""),
            hook_words=str((extra or {}).get("hook_words") or ""),
            tempo_badge=str((extra or {}).get("tempo_badge") or "L1 · 2-1-1 TEMPO"),
        )
        kit_lines = []
        if tk.get("style_lock"):
            kit_lines.append(f"**Locked Thumbnail Style ({tk.get('style_name', 'Thumbnail Style')}):** {tk['style_lock']}")
        if tk.get("palette"):
            pal_str = ", ".join(f"{k}={v}" for k, v in tk["palette"].items())
            kit_lines.append(f"**Locked Thumbnail Palette (Separate from Video Style):** {pal_str}")
        if tk.get("unique_signature"):
            kit_lines.append(f"**Channel Unique Thumbnail Signature:** {tk['unique_signature']}")
        if active_way:
            kit_lines.append(f"**Active Thumbnail Way (`{active_way['key']}` — {active_way['label']}):** {active_way['description']}")
        sections.append(
            "**Thumbnail Rules (ChatGPT 0-credit route — strictly separate from #F4F3EE video kit):**\n"
            + ("\n".join(kit_lines) + "\n\n" if kit_lines else "")
            + thumb_base
        )

    elif stage == "music":
        tracks = db.query(MusicLibraryTrack).filter_by(channel_id=channel_id, approved=True).limit(4).all()
        sections.append(
            f"**Google Flow Music Rules:** Pure instrumental ONLY, NO vocals, NO loud drops. "
            f"Mood matching '{bible.get('tone', '')}'. Clear mid-range headroom for {voice.get('voice_id', 'am_onyx')} male voiceover."
        )
        if tracks:
            sections.append("**Existing Approved Channel Tracks:** " + ", ".join(f"{t.title} ({t.mood}, {t.bpm or '?'} BPM)" for t in tracks))

    elif stage == "seo":
        sections.append(
            f"**SEO Rules:** Promise: {bible.get('promise', '')}. Honest title matching first-2s hook, zero clickbait or medical claims.\n"
            f"Never does: {'; '.join(bible.get('never_does') or [])}"
        )

    if accepted_rules:
        sections.append("**Accepted Channel Rules:**\n" + "\n".join(f"- {r.proposed_rule}" for r in accepted_rules if r.proposed_rule))

    if topic:
        sections.append(f"**Current Task / Topic:** {topic}")
    elif project:
        sections.append(f"**Project Title:** {project.title} ({project.format})")

    from app.ai_contract import ensure_outbound_json_contract

    assembled_prompt = "\n\n".join(sections)
    stage_contract_map = {
        "creative": "creative_director_ideas",
        "script": "claude_production_packet",
        "seo": "seo_package",
    }
    if stage in stage_contract_map:
        assembled_prompt = ensure_outbound_json_contract(assembled_prompt, stage_contract_map[stage])

    return {
        "channel_id": channel_id,
        "stage": stage,
        "target_service": stage_route.get("primary", "chatgpt"),
        "primary_account": stage_route.get("primary_account", ""),
        "fallback_services": stage_route.get("fallback", []),
        "fallback_account": stage_route.get("fallback_account", ""),
        "stage_route": stage_route,
        "prompt": assembled_prompt,
        "budget": budget,
        "repetition_warning": rep_check if rep_check["is_repetitive"] else None,
        "cooldown_warnings": cooldown_info["warnings"],
    }


def normalize_researched_pattern_rules(bible: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return structured adopted research rules preserving ACTIVE/MUTED status & legacy strings."""
    b = dict(bible or {})
    raw_rules = b.get("researched_pattern_rules")
    out: list[dict[str, Any]] = []
    seen_text: set[str] = set()
    if isinstance(raw_rules, list):
        for idx, item in enumerate(raw_rules, start=1):
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text") or "").strip()
            if not txt:
                continue
            low = txt.lower()
            if low in seen_text:
                continue
            seen_text.add(low)
            st = str(item.get("status") or "ACTIVE").strip().upper()
            if st not in ("ACTIVE", "MUTED"):
                st = "ACTIVE"
            rid = str(item.get("id") or f"rp_{idx}").strip()
            out.append(
                {
                    "id": rid,
                    "text": txt,
                    "status": st,
                    "tag": str(item.get("tag") or "adapt_recommended").strip(),
                    "source_report_id": item.get("source_report_id"),
                    "source_teardown_id": item.get("source_teardown_id"),
                    "memory_event_id": item.get("memory_event_id"),
                    "created_at": str(item.get("created_at") or "").strip(),
                }
            )
    # Include legacy plain-string entries not yet tracked in researched_pattern_rules
    for idx, raw_s in enumerate(b.get("researched_patterns") or [], start=1):
        txt = str(raw_s).strip()
        if not txt or txt.lower() in seen_text:
            continue
        seen_text.add(txt.lower())
        out.append(
            {
                "id": f"legacy_{idx}",
                "text": txt,
                "status": "ACTIVE",
                "tag": "manual",
                "source_report_id": None,
                "source_teardown_id": None,
                "memory_event_id": None,
                "created_at": "",
            }
        )
    return out


def get_active_researched_patterns(bible: dict[str, Any] | None) -> list[str]:
    """Return ONLY ACTIVE adopted researched pattern rules (MUTED rules are strictly excluded)."""
    rules = normalize_researched_pattern_rules(bible)
    return [r["text"] for r in rules if r.get("status") == "ACTIVE"]


def sync_researched_patterns_bible(bible: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    """Persist structured researched_pattern_rules and keep legacy researched_patterns synced to ACTIVE only."""
    updated = dict(bible or {})
    updated["researched_pattern_rules"] = rules
    updated["researched_patterns"] = [r["text"] for r in rules if r.get("status") == "ACTIVE"]
    return updated


VALID_CAMERA_START_END_ANGLES: tuple[str, ...] = (
    "front_center",
    "front_left_45",
    "front_right_45",
    "side_profile_left",
    "side_profile_right",
    "back_left_45",
    "back_right_45",
    "back_view",
    "low_angle_up",
    "high_angle_down",
    "overhead_top_down",
    "ground_floor_level",
    "tight_joint_closeup",
    "split_comparison",
)

VALID_CAMERA_MOVEMENTS: tuple[str, ...] = (
    "locked_static",
    "slow_push_in",
    "smooth_pull_back",
    "smooth_orbit_left_45",
    "smooth_orbit_right_45",
    "smooth_orbit_left_90",
    "smooth_orbit_right_90",
    "smooth_arc_top_to_down_45",
    "smooth_arc_top_to_down_90",
    "smooth_arc_bottom_to_top_45",
    "smooth_arc_bottom_to_top_90",
    "smooth_diagonal_orbit_up_right",
    "smooth_diagonal_orbit_up_left",
    "smooth_diagonal_orbit_down_right",
    "smooth_diagonal_orbit_down_left",
    "gentle_vertical_pan",
    "crane_up",
    "crane_down",
    "subtle_horizontal_track",
)

VALID_CAMERA_SPEEDS: tuple[str, ...] = (
    "very_slow_steady",
    "smooth_cinematic",
)

ORBITAL_CAMERA_MOVEMENTS: set[str] = {
    "smooth_orbit_left_45",
    "smooth_orbit_right_45",
    "smooth_orbit_left_90",
    "smooth_orbit_right_90",
    "smooth_arc_top_to_down_45",
    "smooth_arc_top_to_down_90",
    "smooth_arc_bottom_to_top_45",
    "smooth_arc_bottom_to_top_90",
    "smooth_diagonal_orbit_up_right",
    "smooth_diagonal_orbit_up_left",
    "smooth_diagonal_orbit_down_right",
    "smooth_diagonal_orbit_down_left",
}

VALID_SECONDARY_SUBJECT_TYPES: tuple[str, ...] = (
    "none",
    "ghosted_pose_comparison",
    "minimal_anatomy_diagram",
    "clean_sketch_figure",
    "progression_inset",
)

SECONDARY_SUBJECT_ANTI_UGLY_GUARDRAIL = (
    "Render the secondary element as a clean minimalist fine-graphite line drawing with accurate proportions "
    "and soft shading, clearly separated from the main figure with generous blank sketchbook paper space."
)


def map_angle_to_layout_slot(angle: str) -> str:
    """Map cinematic camera angle enum to the closest approved Character Base Layout slot."""
    a = (angle or "").strip().lower()
    if a in ("front_center", "front_left_45", "front_right_45", "front_symmetrical"):
        return "front_standing"
    if a in ("back_left_45", "back_right_45", "back_view", "three_quarter_back"):
        return "three_quarter_back"
    if a in ("overhead_top_down", "overhead_stance", "high_angle_down"):
        return "overhead_stance"
    if a in ("floor_level_wide", "floor_prone_supine", "ground_floor_level", "low_angle_up"):
        return "floor_prone_supine"
    return "side_profile"


def build_orbital_camera_instruction(
    *,
    start_angle: str,
    movement: str,
    end_angle: str,
    speed: str = "very_slow_steady",
) -> str:
    """Compile concise positive camera direction for Google Flow (zero pink-elephant negatives)."""
    sa = (start_angle or "side_profile_right").replace("_", " ").strip()
    mv = (movement or "locked_static").strip().lower()
    mv_label = mv.replace("smooth_", "").replace("_", " ").strip()
    ea = (end_angle or start_angle or "side_profile_right").replace("_", " ").strip()
    if mv == "locked_static" and sa == ea:
        return f"Locked static camera at {sa}, completely still frame."
    if mv in ORBITAL_CAMERA_MOVEMENTS or sa != ea:
        return f"Smooth steady camera {mv_label} from {sa} to {ea} while the subject stays anchored in place."
    return f"Smooth steady camera {mv_label} at {sa}, level horizon, keeping full body clearly framed."


def build_gemini_discovery_prompt(
    db: Session,
    channel_id: int,
    *,
    focus_hint: str = "",
    raw_custom_prompt: bool = False,
) -> dict[str, Any]:
    """Stage 1 — Deep Competitor Viral Research Prompt Builder (default engine: Gemini).

    Never guesses passthrough via length/keyword heuristics: skips the Channel Brain wrapper
    ONLY when `raw_custom_prompt=True`. Always enforces the outbound `gemini_discovery` JSON
    contract on every return path.
    """
    from app.ai_contract import ensure_outbound_json_contract

    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise ValueError(f"Channel #{channel_id} not found.")
    brain = get_or_seed_channel_brain(db, channel_id)
    bible = dict(brain.bible or {})
    exclusion_block = format_already_covered_exclusion_block(db, channel_id)
    is_calkith = "calkith" in (channel.name or "").lower()
    clean_hint = (focus_hint or "").strip()

    if raw_custom_prompt and clean_hint:
        custom_prompt = clean_hint
        if exclusion_block and "already covered" not in custom_prompt.lower():
            custom_prompt = f"{custom_prompt}\n\n{exclusion_block}"
        custom_prompt = ensure_outbound_json_contract(custom_prompt, "gemini_discovery")
        return {
            "channel_id": channel_id,
            "target_service": "gemini",
            "niche_focus": clean_hint[:200],
            "is_custom_prompt": True,
            "prompt": custom_prompt,
        }

    default_niche = (
        "no-equipment calisthenics, flexibility, and mobility home workouts"
        if is_calkith
        else (channel.niche or "general educational Shorts")
    )
    is_multiline_brief = bool(clean_hint and ("\n" in clean_hint or len(clean_hint) > 180))
    niche_focus = default_niche if is_multiline_brief else (clean_hint or default_niche)
    user_brief_section = (
        f"\n### Specific Research Focus / Brief\n{clean_hint}\n"
        if is_multiline_brief
        else ""
    )

    prompt = f"""You are a **Viral YouTube Shorts Competitor Researcher** for **{channel.name}** ({niche_focus}).

### Research Rules (STRICT)
- Analyze REAL high-retention / viral outlier YouTube Shorts in **{niche_focus}**.
- Mark ANY unverified view count, URL, or publish date explicitly as `"unverified"`. NEVER invent stats!
- Output STRICT JSON ONLY (no prose outside the JSON block).
- Camera analysis MUST use our **Cinematic Orbital Camera format**: `camera_start_angle -> camera_movement -> camera_end_angle` (max 90° orbit per clip; e.g., `front_right_45 -> smooth_orbit_right_45 -> side_profile_right`).
{user_brief_section}{chr(10) + exclusion_block + chr(10) if exclusion_block else ''}
### Channel Context
- **Audience:** {bible.get('audience', '')}
- **Promise:** {bible.get('promise', '')}
- **Tone:** {bible.get('tone', '')}

### Required Strict JSON Output Schema
```json
{{
  "research_stage": "gemini_discovery",
  "niche_focus": "{niche_focus}",
  "outliers": [
    {{
      "title": "...",
      "title_structure": "e.g., Mistake question + fast fix promise in first 45 chars",
      "channel_name": "unverified",
      "url": "unverified",
      "views": "unverified",
      "publish_window": "unverified",
      "topic_exercise": "Exact movement / mobility drill",
      "hook_0_2s": {{
        "visual_on_mute": "Exact frame-1 visual hook that works with sound OFF",
        "spoken": "Exact opening spoken line (0-2s)",
        "on_screen_text": "Exact short text overlay (0-2s)"
      }},
      "content_delivery": "Pacing, beat structure, cue count",
      "narration_style": "Tone, cadence, pause points",
      "camera_angles": ["front_right_45", "side_profile_right", "tight_joint_closeup"],
      "camera_movements": ["smooth_orbit_right_45", "slow_push_in", "locked_static"],
      "camera_plan_orbital": [
        {{"scene": 1, "camera_start_angle": "front_right_45", "camera_movement": "smooth_orbit_right_45", "camera_end_angle": "side_profile_right"}}
      ],
      "elevated_music_arc": "Where music hits sharp, ducks subtle, drops silent, and swells/elevates for retention",
      "description_pattern": "Hook + bulleted cues + safety note pattern",
      "meta_information": {{
        "seo_keywords": ["..."],
        "hashtags": ["#calisthenics", "#formcheck"],
        "cta_or_pinned_comment": "Save / loop / comment trigger"
      }},
      "video_length_sec": 32,
      "avg_cut_sec": 2.4,
      "other_retention_triggers": ["loop ending", "X vs checkmark contrast", "tempo pill"]
    }}
  ],
  "adaptable_takeaways": [
    {{"id": "tk_1", "text": "...", "tag": "adapt_recommended", "rationale": "..."}}
  ],
  "candidate_topics": [
    {{
      "title": "...",
      "topic_exercise": "...",
      "hook_visual": "...",
      "hook_spoken": "...",
      "hook_text": "...",
      "orbital_camera_plan": "S1: front_right_45 -> smooth_orbit_right_45 -> side_profile_right; ...",
      "elevated_music_arc": "...",
      "emotion_arc": "frustration -> surprised -> little_happy",
      "description_template": "...",
      "seo_keywords": ["..."],
      "hashtags": ["#..."],
      "why_new": "Not covered in channel exclusion list"
    }}
  ]
}}
```
"""
    prompt = ensure_outbound_json_contract(prompt, "gemini_discovery")
    return {
        "channel_id": channel_id,
        "target_service": "gemini",
        "niche_focus": niche_focus,
        "is_custom_prompt": False,
        "prompt": prompt,
    }


def build_chatgpt_validation_prompt(
    db: Session,
    channel_id: int,
    gemini_raw_json: str,
) -> dict[str, Any]:
    """Stage 2 — Independent ChatGPT Validation Prompt embedding Gemini JSON + Channel Brain constraints."""
    from app.ai_contract import ensure_outbound_json_contract

    channel = db.query(Channel).filter_by(id=channel_id).first()
    if not channel:
        raise ValueError(f"Channel #{channel_id} not found.")
    brain = get_or_seed_channel_brain(db, channel_id)
    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    is_calkith = "calkith" in (channel.name or "").lower()
    emotion_keys = [c["emotion_key"] for c in normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith)]
    active_props = [p["prop_key"] for p in normalize_props_library(brain.props_library_json, is_calkith=is_calkith) if p.get("is_active", True)]
    exclusion_block = format_already_covered_exclusion_block(db, channel_id)
    raw_gemini = (gemini_raw_json or "").strip()
    teardowns_note = (
        "\n- Note: Stage 1 contains `competitor_teardowns` entries — validate every entry under `competitor_teardowns` cleanly alongside or as `outliers`."
        if '"competitor_teardowns"' in raw_gemini
        else ""
    )

    prompt = f"""You are an **Independent Brand & Feasibility Validator** for **{channel.name}**.
Audit and validate the Gemini Discovery research JSON below against our Channel Brain constraints.
Score every pattern & candidate topic, REJECT unrenderable 3D/CGI gimmicks or brand-breaking trends, and refine winning topics into production-ready specs using our **Cinematic Orbital Camera System** (`camera_start_angle -> camera_movement -> camera_end_angle`, max 90° orbit per clip).{teardowns_note}

### Hard Channel Brain Constraints
- **Visual Style:** Monochrome charcoal-on-warm-paper sketchbook aesthetic (zero color accents, clean proportions, NO ugly extra faces).
- **Length & Credit Budget:** 30–35 seconds total target | 4–6 scenes | <= {budget.get('max_flow_credits', 48)} Google Flow credits max.
- **Equipment:** Zero-equipment by default; approved optional props only: {', '.join(active_props) or 'none'}.
- **Available 10 Emotions:** {', '.join(emotion_keys) or 'neutral'} (facial cues ONLY on active/floor exercises).
- **Orbital Camera Angles:** {', '.join(VALID_CAMERA_START_END_ANGLES)}
- **Orbital Camera Movements (max 90°):** {', '.join(VALID_CAMERA_MOVEMENTS)}
{chr(10) + exclusion_block + chr(10) if exclusion_block else ''}
### Gemini Stage 1 Research JSON to Validate
```json
{raw_gemini}
```

### Required Strict JSON Output Schema
Return ONLY valid JSON:
```json
{{
  "research_stage": "chatgpt_validated",
  "validated_patterns": [
    {{
      "id": "vp_1",
      "text": "Concrete actionable rule",
      "retention_score": 9,
      "flow_render_feasibility": "high",
      "verdict": "APPROVE",
      "reason": "Why this works cleanly in Flow + matches brand"
    }}
  ],
  "validated_topics": [
    {{
      "title": "Refined searchable title (mistake/fix in first 45 chars)",
      "topic_exercise": "Exact drill",
      "retention_score": 9,
      "flow_render_feasibility": "high",
      "verdict": "APPROVE",
      "filtered_out_reason": "",
      "hook_visual": "Refined frame-1 mute-readable hook",
      "hook_spoken": "Refined 0-2s spoken hook",
      "hook_text": "Short 2-4 word overlay",
      "narration_cadence": "e.g., HOOK_PUNCH -> SLOW_TEACH -> BREAKTHROUGH_LIFT -> WARM_CLOSE",
      "camera_plan": [
        {{
          "scene_number": 1,
          "camera_start_angle": "front_right_45",
          "camera_movement": "smooth_orbit_right_45",
          "camera_end_angle": "side_profile_right",
          "camera_speed": "very_slow_steady"
        }}
      ],
      "elevated_music_arc": "SUDDEN_HIT hook -> SUBTLE_BED cues -> MUTE_DROP reset -> ELEVATE_SWELL payoff",
      "subject_emotions": ["frustration", "surprised", "little_happy"],
      "props_in_scene": [],
      "description_template": "2-sentence hook + bulleted cues + brief safety note",
      "seo_keywords": ["..."],
      "hashtags": ["#calisthenics", "#formcheck", "#homeworkout"],
      "pinned_comment_question": "..."
    }}
  ]
}}
```
Allowed values: `flow_render_feasibility` = `high` | `medium` | `low`; `verdict` = `APPROVE` | `MODIFY` | `REJECT`.
"""
    prompt = ensure_outbound_json_contract(prompt, "chatgpt_validation")
    return {
        "channel_id": channel_id,
        "target_service": "chatgpt",
        "prompt": prompt,
    }
