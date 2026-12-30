"""Phase 3 — Unified Production Packet, Hard Quality/Timing/Budget Guardrails & Two-Gate State."""
from __future__ import annotations

import json
import math
import re
import subprocess
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.adapters.google_flow.adapter import verify_video_clip
from app.brain_service import (
    CALKITH_CAMERA_MATRIX,
    CALKITH_MUSCLE_GROUPS,
    CALKITH_PALETTE,
    DEFAULT_PRODUCTION_BUDGET,
    check_asset_cooldown,
    format_already_covered_exclusion_block,
    format_props_selection_prompt_block,
    get_assets_readiness,
    get_or_seed_channel_brain,
    normalize_ai_routing,
    normalize_audio_profile,
    normalize_emotions_list,
    normalize_props_library,
)
from app.config import settings
from app.models import (
    AgentLog,
    ApprovalRecord,
    Asset,
    Channel,
    ChannelMemoryEvent,
    DomainLibraryEntry,
    EditingProject,
    GeneratedClip,
    ProductionPacket,
    Project,
    PublishingRecord,
    Scene,
    ScriptVersion,
)
from app.timing import record_stage_change
from app.workflow import STAGE_INDEX

VALID_SOURCE_TYPES = ("google_flow", "local_meme_or_stock", "still_diagram_card")
VALID_LAYOUT_SLOTS = (
    "front_standing",
    "side_profile",
    "three_quarter_back",
    "floor_prone_supine",
    "overhead_stance",
)
VALID_PACING_MODES = ("ELEVATE", "NORMAL", "SLOW_TEACH")
VALID_MUSIC_ENVELOPES = ("SWELL", "REDUCE", "MUTE_DROP", "DROP_SILENT")
BANNED_ACCENT_HEXES = ("#D6453A", "#C93B3B", "#2E7D5B")
WPS_MIN = 2.3
WPS_MAX = 2.5
WPS_TARGET = 2.4
BREATH_BUFFER_SEC = 0.35


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse strict JSON object from fenced or raw LLM output."""
    raw = (raw_text or "").strip()
    if not raw:
        raise ValueError("Empty response text; expected Production Packet JSON object.")
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    candidate = fence.group(1) if fence else raw
    if not candidate.startswith("{") and "{" in candidate and "}" in candidate:
        candidate = candidate[candidate.find("{") : candidate.rfind("}") + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("Production Packet root must be a JSON object.")
    return parsed


def validate_scene_narration_timing(
    scene: dict[str, Any],
    *,
    pacing_modes_cfg: dict[str, Any] | None = None,
    base_speed: float = 0.98,
) -> dict[str, Any]:
    """Check narration word count against target_duration_sec using channel pacing_mode + 0.35s breath buffer."""
    target_sec = max(1.0, float(scene.get("target_duration_sec") or 5.0))
    p_mode = str(scene.get("pacing_mode") or "NORMAL").upper()
    if p_mode not in VALID_PACING_MODES:
        p_mode = "NORMAL"
    m_cfg = (pacing_modes_cfg or {}).get(p_mode) or {}
    if m_cfg.get("wps"):
        w = float(m_cfg["wps"])
        wps_min = max(1.5, w - 0.1)
        wps_max = max(wps_min + 0.15, w + 0.1)
    else:
        mode_speed = float(m_cfg.get("speed") or base_speed or 0.98)
        speed_scale = max(0.75, min(1.35, mode_speed / max(0.5, float(base_speed or 0.98))))
        wps_min = float(m_cfg.get("wps_min") or (WPS_MIN * speed_scale))
        wps_max = float(m_cfg.get("wps_max") or (WPS_MAX * speed_scale))
    wps_target = (wps_min + wps_max) / 2.0

    text = str(scene.get("narration_line") or "").strip()
    words = len([w for w in text.split() if w])
    if words == 0:
        return {
            "scene_number": int(scene.get("scene_number") or 1),
            "pacing_mode": p_mode,
            "target_duration_sec": round(target_sec, 2),
            "word_count": 0,
            "est_min_sec": 0.0,
            "est_max_sec": 0.0,
            "recommended_words_min": 0,
            "recommended_words_max": max(1, math.floor(max(0.5, target_sec - BREATH_BUFFER_SEC) * wps_max)),
            "status": "SILENT",
            "note": "No spoken line (visual/sfx beat).",
        }

    est_min_sec = round((words / wps_max) + BREATH_BUFFER_SEC, 2)
    est_max_sec = round((words / wps_min) + BREATH_BUFFER_SEC, 2)
    est_ideal_sec = round((words / wps_target) + BREATH_BUFFER_SEC, 2)
    rec_min = max(1, math.ceil(max(0.4, target_sec - BREATH_BUFFER_SEC - 1.0) * wps_min))
    rec_max = max(rec_min, math.floor(max(0.5, target_sec - BREATH_BUFFER_SEC) * wps_max))

    if est_min_sec > target_sec + 0.15 or est_max_sec > target_sec + 0.65:
        status = "OVER"
        note = (
            f"{words}w ({p_mode}) needs ~{est_min_sec}–{est_max_sec}s (incl. {BREATH_BUFFER_SEC}s buffer) "
            f"for {target_sec:g}s slot — trim to ≤ {rec_max} words or raise clip seconds."
        )
    elif est_max_sec < target_sec - 2.2:
        status = "SHORT"
        note = (
            f"{words}w ({p_mode}) only fills ~{est_ideal_sec}s of {target_sec:g}s slot — "
            f"add ~{max(1, rec_min - words)} words or trim clip duration."
        )
    else:
        status = "FITS"
        note = f"{words}w ({p_mode}) fits cleanly (~{est_ideal_sec}s vs {target_sec:g}s)."

    return {
        "scene_number": int(scene.get("scene_number") or 1),
        "pacing_mode": p_mode,
        "target_duration_sec": round(target_sec, 2),
        "word_count": words,
        "est_min_sec": est_min_sec,
        "est_max_sec": est_max_sec,
        "recommended_words_min": rec_min,
        "recommended_words_max": rec_max,
        "status": status,
        "note": note,
    }


THUMBNAIL_STYLE_ANCHOR_REF = "13226461849445275984.png"

REUSABLE_CHALK_THUMBNAIL_TEMPLATE = (
    "A high-contrast YouTube Short thumbnail (9:16 aspect ratio, vertical framing) in the exact hand-drawn white charcoal "
    "and silver chalk pencil style on textured matte pitch-black scratchboard paper (#050505) from 13226461849445275984.png, "
    "strictly monochrome black-and-white greyscale with zero color.\n\n"
    "SUBJECT & POSE:\n"
    "Using the exact lean, natural, athletic, shirtless 20-year-old male calisthenics training partner (\"homie\" vibe) "
    "with messy textured short dark hair from 13226461849445275984.png, wearing loose dark-charcoal mid-thigh athletic shorts and barefoot:\n"
    "Show him performing {pose_cue} on a minimal charcoal-sketched floor line.\n"
    "- Left-side or off-center: A stark contrast form split comparing {wrong_form} vs {correct_form}.\n\n"
    "MUSCLE HIGHLIGHT:\n"
    "Emphasize ONLY the working target muscles ({muscles}) with luminous, bright white-chalk cross-hatching and intense "
    "silver-white rim lighting highlights, while the rest of the body maintains fine, darker charcoal texture, exactly like "
    "the muscle shading in 13226461849445275984.png.\n\n"
    "TYPOGRAPHY & COMPOSITION:\n"
    "In the top-left pitch-black space, render 2 to 3 massive, bold, hand-drawn chalk-white (#F5F5F0) words in crisp, "
    "uppercase athletic lettering with realistic chalk dust texture:\n"
    "\"{hook_words}\".\n"
    "- A subtle, small, neat monospace badge in the upper right: \"{tempo_badge}\".\n"
    "- Deep matte pitch-black background with fine textured vertical chalk hatching fading into the dark paper edges.\n"
    "- Keep the bottom-right corner entirely clear for the duration badge.\n"
    "- Family-friendly, modest, zero color, zero neon, zero digital overlays, raw hand-drawn chalk-on-black scratchboard intensity."
)


def build_monochrome_thumbnail_prompt(
    *,
    title: str,
    focus_cue: str = "",
    active_muscles: list[str] | None = None,
    video_format: str = "short",
    wrong_form: str = "",
    correct_form: str = "",
    hook_words: str = "",
    tempo_badge: str = "L1 · 2-1-1 TEMPO",
) -> str:
    ratio = "16:9 widescreen" if video_format == "long" else "9:16 aspect ratio, vertical framing"
    muscles_txt = ", ".join(m.replace("_", " ").upper() for m in (active_muscles or ["CORE ABS"]))
    clean_hook = (hook_words or " ".join((title or "FIX YOUR FORM!").upper().replace("?", "").split()[:3])).strip()
    if not clean_hook.endswith(("!", "?")):
        clean_hook += "!"
    pose = focus_cue.strip() or f"peak controlled form for '{title}'"
    wrong = wrong_form.strip() or "common beginner mistake marked with a rough hand-drawn chalk 'X'"
    correct = correct_form.strip() or "aligned braced form marked with a hand-drawn chalk checkmark '✓'"
    prompt = REUSABLE_CHALK_THUMBNAIL_TEMPLATE.format(
        pose_cue=pose,
        wrong_form=wrong,
        correct_form=correct,
        muscles=muscles_txt,
        hook_words=clean_hook,
        tempo_badge=tempo_badge or "L1 · 2-1-1 TEMPO",
    )
    prompt += "\nTOP MARGIN RULE: Leave a clean 15% clear dark margin along the very top edge so headline lettering and the tempo badge never clip."
    if video_format == "long":
        prompt = prompt.replace("9:16 aspect ratio, vertical framing", ratio).replace("YouTube Short thumbnail", "YouTube thumbnail")
    from app.brain_service import sanitize_ai_visual_prompt

    return sanitize_ai_visual_prompt(prompt, append_negatives=False)


def validate_packet_payload(
    raw: dict[str, Any],
    *,
    db: Session,
    channel_id: int,
    video_format: str = "short",
    target_total_sec: int | None = None,
) -> dict[str, Any]:
    """Normalize and validate unified Production Packet JSON against Phase 3 guardrails."""
    brain = get_or_seed_channel_brain(db, channel_id)
    bible = dict(brain.bible or {})
    audio_prof = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=brain.voice_kit)
    pacing_modes_cfg = dict(audio_prof.get("pacing_modes") or {})
    base_speed = float(audio_prof.get("base_speed") or 0.98)
    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    default_dur = int(
        budget.get("default_long_duration_sec", 420)
        if video_format == "long"
        else budget.get("default_short_duration_sec", 30)
    )
    resolved_target_total_sec = int(target_total_sec or default_dur)
    min_scenes = int(budget.get("min_scenes") or 4)
    max_scenes = int(budget.get("max_scenes") or 6)
    credits_per_clip = int(budget.get("credits_per_flow_clip") or 10)
    max_flow_credits = int(budget.get("max_flow_credits") or 48)
    thumbnail_engine = str(budget.get("thumbnail_engine") or "chatgpt")
    allowed_angles = set((brain.visual_kit or {}).get("camera_angle_matrix", {}).keys()) or set(CALKITH_CAMERA_MATRIX.keys())
    allowed_muscles = set((brain.visual_kit or {}).get("muscle_groups") or CALKITH_MUSCLE_GROUPS)

    errors: list[str] = []
    warnings: list[str] = []

    concept_raw = raw.get("concept") if isinstance(raw.get("concept"), dict) else {}
    concept = {
        "title": str(concept_raw.get("title") or raw.get("title") or "").strip(),
        "hook": str(concept_raw.get("hook") or "").strip(),
        "angle": str(concept_raw.get("angle") or "").strip(),
        "teaching_point": str(concept_raw.get("teaching_point") or concept_raw.get("angle") or "").strip(),
        "hook_placement": str(concept_raw.get("hook_placement") or "Frame 1 (0.0s–2.5s)").strip(),
        "camera_continuity_plan": str(
            concept_raw.get("camera_continuity_plan")
            or "Maintain consistent spatial axis from Camera Angle Matrix without breaking orientation across cuts."
        ).strip(),
    }
    if not concept["title"]:
        errors.append("Missing `concept.title`.")
    if not concept["hook"]:
        errors.append("Missing `concept.hook`.")

    script_raw = raw.get("script") or raw.get("full_script") or {}
    if not isinstance(script_raw, dict):
        script_raw = {}
    scenes_in = raw.get("scenes") if isinstance(raw.get("scenes"), list) else []

    normalized_scenes: list[dict[str, Any]] = []
    timing_items: list[dict[str, Any]] = []
    total_flow_credits = 0
    flow_count = 0
    zero_credit_count = 0

    for idx, sc_raw in enumerate(scenes_in, start=1):
        if not isinstance(sc_raw, dict):
            errors.append(f"Scene #{idx} must be a JSON object.")
            continue
        scene_num = int(sc_raw.get("scene_number") or idx)
        source_type = str(sc_raw.get("source_type") or "google_flow").strip().lower()
        if source_type not in VALID_SOURCE_TYPES:
            errors.append(f"Scene {scene_num}: invalid `source_type` '{source_type}'. Allowed: {VALID_SOURCE_TYPES}.")
            source_type = "google_flow"

        layout_ref = str(sc_raw.get("character_layout_ref") or "side_profile").strip()
        cam_angle = str(sc_raw.get("camera_angle") or "").strip()
        start_pos = str(sc_raw.get("start_position") or "").strip()
        end_pos = str(sc_raw.get("end_position") or "").strip()
        tempo_cue = str(sc_raw.get("tempo_cue") or "").strip()
        muscles = sc_raw.get("active_muscles_11_group") or sc_raw.get("active_muscles") or []
        if isinstance(muscles, str):
            muscles = [m.strip() for m in muscles.split(",") if m.strip()]
        else:
            muscles = [str(m).strip() for m in muscles if str(m).strip()]

        is_teaching = source_type != "local_meme_or_stock"
        from app.brain_service import (
            ORBITAL_CAMERA_MOVEMENTS,
            VALID_CAMERA_MOVEMENTS,
            VALID_CAMERA_SPEEDS,
            VALID_CAMERA_START_END_ANGLES,
            VALID_SECONDARY_SUBJECT_TYPES,
        )

        # Legacy camera_angle compatibility + Cinematic Orbital Camera System
        legacy_to_orbital = {
            "strict_side_profile": "side_profile_right",
            "front_symmetrical": "front_center",
            "three_quarter_back": "back_right_45",
            "low_45_diagonal": "front_right_45",
            "floor_level_wide": "side_profile_right",
            "three_quarter_front": "front_right_45",
        }
        raw_start_angle = str(sc_raw.get("camera_start_angle") or "").strip().lower()
        raw_end_angle = str(sc_raw.get("camera_end_angle") or "").strip().lower()
        raw_cam_move = str(sc_raw.get("camera_movement") or "locked_static").strip().lower()
        raw_cam_speed = str(sc_raw.get("camera_speed") or "very_slow_steady").strip().lower()

        cam_start_angle = raw_start_angle or legacy_to_orbital.get(cam_angle, cam_angle or "side_profile_right")
        if cam_start_angle not in VALID_CAMERA_START_END_ANGLES:
            cam_start_angle = "side_profile_right"
        cam_end_angle = raw_end_angle or cam_start_angle
        if cam_end_angle not in VALID_CAMERA_START_END_ANGLES:
            cam_end_angle = cam_start_angle

        # Reject any single-clip orbit exceeding 90 degrees (prevents AI limb morphing & wasted Flow credits)
        import re as _re_orb
        orb_deg_m = _re_orb.search(r"orbit.*?(1\d{2}|[2-9]\d{2}|9[1-9])", raw_cam_move)
        if orb_deg_m:
            errors.append(
                f"Scene {scene_num}: single-clip orbital movement '{raw_cam_move}' exceeds 90° limit (causes limb morphing). Max allowed: 90°."
            )
            cam_movement = "locked_static"
        elif raw_cam_move not in VALID_CAMERA_MOVEMENTS:
            warnings.append(f"Scene {scene_num}: unknown `camera_movement` '{raw_cam_move}' normalized to 'locked_static'.")
            cam_movement = "locked_static"
        else:
            cam_movement = raw_cam_move

        if cam_movement in ORBITAL_CAMERA_MOVEMENTS and cam_end_angle == cam_start_angle:
            warnings.append(
                f"Scene {scene_num}: orbital movement '{cam_movement}' should set a different `camera_end_angle` than `camera_start_angle` ('{cam_start_angle}')."
            )
        cam_speed = raw_cam_speed if raw_cam_speed in VALID_CAMERA_SPEEDS else "very_slow_steady"

        # Optional clean secondary drawing subject guardrail
        raw_sec = sc_raw.get("secondary_subject")
        if isinstance(raw_sec, dict):
            sec_type = str(raw_sec.get("type") or "none").strip().lower()
            if sec_type not in VALID_SECONDARY_SUBJECT_TYPES:
                sec_type = "none"
            secondary_subject = {
                "type": sec_type,
                "description": str(raw_sec.get("description") or "").strip(),
                "placement": str(raw_sec.get("placement") or "").strip(),
            }
        else:
            secondary_subject = {"type": "none", "description": "", "placement": ""}

        if is_teaching:
            if not cam_angle or (allowed_angles and cam_angle not in allowed_angles and cam_angle not in VALID_CAMERA_START_END_ANGLES):
                errors.append(
                    f"Scene {scene_num}: `camera_angle` ('{cam_angle}') must match Camera Angle Matrix {sorted(allowed_angles)}."
                )
            if not start_pos:
                errors.append(f"Scene {scene_num}: missing `start_position` follow-along cue.")
            if not end_pos:
                errors.append(f"Scene {scene_num}: missing `end_position` follow-along cue.")
            if not tempo_cue:
                errors.append(f"Scene {scene_num}: missing `tempo_cue` (e.g. '2-1-1 TEMPO').")
            if not muscles:
                errors.append(f"Scene {scene_num}: `active_muscles_11_group` needs at least 1 muscle group from our 11-group map.")
            else:
                bad_muscles = [m for m in muscles if m not in allowed_muscles]
                if bad_muscles:
                    errors.append(
                        f"Scene {scene_num}: unknown muscle group(s) {bad_muscles}. Valid 11 groups: {sorted(allowed_muscles)}."
                    )

        target_sec = max(1.0, float(sc_raw.get("target_duration_sec") or sc_raw.get("duration_sec") or 5.0))
        narration_line = str(sc_raw.get("narration_line") or sc_raw.get("narration") or "").strip()

        elevation = str(
            sc_raw.get("elevation")
            or ("slightly_elevated" if ("diagonal" in cam_angle or "overhead" in cam_angle) else "eye_level")
        ).strip()
        environment = str(
            sc_raw.get("environment")
            or bible.get("environment_anchor")
            or "Clean minimalist studio floor (#F4F3EE paper space)"
        ).strip()
        content_focus = str(
            sc_raw.get("content_focus") or concept.get("teaching_point") or f"Scene {scene_num} cue"
        ).strip()
        voice_tone = str(
            sc_raw.get("voice_tone") or audio_prof.get("accent_cadence_note") or "Calm, grounded coach"
        ).strip()
        cut_edit_plan = str(
            sc_raw.get("cut_and_edit_plan")
            or sc_raw.get("scene_to_scene_transition")
            or "Crisp hard cut directly into the next movement phase"
        ).strip()
        subject_action = str(
            sc_raw.get("subject_action")
            or sc_raw.get("subject_actions")
            or f"{start_pos} -> {end_pos} ({tempo_cue})"
        ).strip()
        hook_placement = str(
            sc_raw.get("hook_placement")
            or ("Frame 1 opening hook beat" if scene_num == 1 else "Form contrast / progression beat")
        ).strip()
        narrator_with_assets = str(
            sc_raw.get("narrator_with_assets")
            or sc_raw.get("narrator_asset_alignment")
            or f"Narrator explains using approved {layout_ref} reference asset ({voice_tone})"
        ).strip()
        pacing_mode = str(
            sc_raw.get("pacing_mode") or ("ELEVATE" if scene_num == 1 else "SLOW_TEACH")
        ).upper().strip()
        if pacing_mode not in VALID_PACING_MODES:
            pacing_mode = "NORMAL"
        music_envelope = str(
            sc_raw.get("music_envelope") or ("SWELL" if scene_num == 1 else "REDUCE")
        ).upper().strip()
        if music_envelope not in VALID_MUSIC_ENVELOPES:
            music_envelope = "REDUCE"

        VALID_MUSIC_CUES = ("SUDDEN_HIT", "SUBTLE_BED", "MUTE_DROP", "ELEVATE_SWELL")
        VALID_VOICE_TONES = ("HOOK_PUNCH", "EMPATHETIC_MISTAKE", "SLOW_TEACH", "BREAKTHROUGH_LIFT", "WARM_CLOSE")

        raw_music_cue = str(sc_raw.get("music_cue") or "").upper().strip()
        if raw_music_cue and raw_music_cue not in VALID_MUSIC_CUES:
            errors.append(
                f"Scene {scene_num} has invalid `music_cue` '{raw_music_cue}' (allowed: {', '.join(VALID_MUSIC_CUES)})."
            )
            music_cue = "SUBTLE_BED"
        elif not raw_music_cue:
            music_cue = "SUDDEN_HIT" if scene_num == 1 else ("ELEVATE_SWELL" if scene_num == len(scenes_in) else "SUBTLE_BED")
            warnings.append(f"Scene {scene_num} omitted `music_cue` (defaulted to {music_cue}).")
        else:
            music_cue = raw_music_cue

        raw_vt = str(sc_raw.get("voice_tone") or "").upper().strip()
        if raw_vt in VALID_VOICE_TONES:
            voice_tone_key = raw_vt
        else:
            voice_tone_key = "HOOK_PUNCH" if scene_num == 1 else ("WARM_CLOSE" if scene_num == len(scenes_in) else "SLOW_TEACH")
            if raw_vt and raw_vt.isalpha():
                warnings.append(f"Scene {scene_num} `voice_tone` '{raw_vt}' normalized to {voice_tone_key}.")

        # Structured 9-field plain-English Exercise Biomechanics & Sketch Art Cue
        BIOMECH_FIELDS = (
            "exercise_name",
            "body_orientation",
            "head_and_neck_placement",
            "arms_and_hands_placement",
            "legs_and_feet_placement",
            "glued_contact_points",
            "forbidden_movements",
            "start_motion_end",
            "sketch_art_cue",
        )
        biomech_vals = {bf: str(sc_raw.get(bf) or "").strip() for bf in BIOMECH_FIELDS}
        missing_bio = [bf for bf, v in biomech_vals.items() if not v]
        if missing_bio:
            warnings.append(
                f"Scene {scene_num} missing detailed placement field(s): {', '.join(missing_bio)}."
            )
        if not biomech_vals["start_motion_end"] and (start_pos or end_pos):
            biomech_vals["start_motion_end"] = f"{start_pos} -> slow controlled rep -> {end_pos}".strip(" ->")

        channel_obj = db.query(Channel).filter_by(id=channel_id).first()
        is_calkith_ch = bool(channel_obj and "calkith" in (channel_obj.name or "").lower())
        emotion_cards = normalize_emotions_list(brain.emotions_json, is_calkith=is_calkith_ch)
        allowed_emotions = [c["emotion_key"] for c in emotion_cards]
        emotion_state = str(sc_raw.get("emotion_state") or "").strip().lower()
        emotion_intensity = str(sc_raw.get("emotion_intensity") or "moderate").strip().lower()
        if emotion_intensity not in ("subtle", "moderate", "intense"):
            emotion_intensity = "moderate"
        if allowed_emotions:
            if not emotion_state:
                errors.append(
                    f"Scene {scene_num} is missing required `emotion_state` (choose from: {', '.join(allowed_emotions)})."
                )
            elif emotion_state not in allowed_emotions:
                errors.append(
                    f"Scene {scene_num} has invalid `emotion_state` '{emotion_state}' (allowed: {', '.join(allowed_emotions)})."
                )

        # Smart Prop validation: props_in_scene required ([] allowed for pure bodyweight/floor/wall drills)
        prop_cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith_ch)
        props_by_key = {p["prop_key"]: p for p in prop_cards}
        raw_props = sc_raw.get("props_in_scene")
        if raw_props is None:
            props_in_scene: list[str] = []
            if prop_cards:
                errors.append(
                    f"Scene {scene_num} is missing required `props_in_scene` (use [] for pure bodyweight drills)."
                )
        elif isinstance(raw_props, list):
            props_in_scene = [str(pk).strip().lower() for pk in raw_props if str(pk).strip()]
        else:
            props_in_scene = []
            errors.append(f"Scene {scene_num} `props_in_scene` must be an array of prop_key strings.")
        if len(props_in_scene) > 2:
            warnings.append(f"Scene {scene_num} selects {len(props_in_scene)} props; recommend max 2 props per scene.")
        for pk in props_in_scene:
            pc = props_by_key.get(pk)
            if not pc:
                errors.append(f"Scene {scene_num} references unknown prop '{pk}'.")
            elif not pc.get("is_active", True):
                errors.append(f"Scene {scene_num} references inactive prop '{pk}'.")
            elif not pc.get("reference_image_asset_id"):
                warnings.append(f"Scene {scene_num} prop '{pk}' has no uploaded reference image yet.")

        visual_prompt = str(sc_raw.get("visual_prompt") or sc_raw.get("flow_prompt") or "").strip()
        if not visual_prompt:
            visual_prompt = (
                f"@Calkith_Sketch modest faceless figure in fitted sleeveless athletic top and mid-thigh shorts, "
                f"{cam_angle or 'strict_side_profile'}, elevation={elevation}, environment={environment}, "
                f"action={subject_action}, tempo={tempo_cue}. "
                f"Monochrome paper #F4F3EE, 2H pencil lines #8E908B, heavy 6B charcoal cross-hatching #242623 on {', '.join(muscles) or 'core_abs'}, zero color accents."
            )

        if source_type == "google_flow":
            scene_credits = int(sc_raw.get("estimated_credits") or credits_per_clip)
            flow_count += 1
        else:
            scene_credits = 0
            zero_credit_count += 1
        total_flow_credits += scene_credits

        sc_obj = {
            "scene_number": scene_num,
            "source_type": source_type,
            "character_layout_ref": layout_ref,
            "camera_angle": cam_angle or "strict_side_profile",
            "camera_start_angle": cam_start_angle,
            "camera_movement": cam_movement,
            "camera_end_angle": cam_end_angle,
            "camera_speed": cam_speed,
            "secondary_subject": secondary_subject,
            "elevation": elevation,
            "environment": environment,
            "subject_action": subject_action,
            "hook_placement": hook_placement,
            "content_focus": content_focus,
            "voice_tone": voice_tone_key if "voice_tone_key" in locals() else voice_tone,
            "voice_tone_note": voice_tone,
            "music_cue": music_cue,
            **biomech_vals,
            "cut_and_edit_plan": cut_edit_plan,
            "scene_to_scene_transition": cut_edit_plan,
            "narrator_with_assets": narrator_with_assets,
            "pacing_mode": pacing_mode,
            "music_envelope": music_envelope,
            "emotion_state": emotion_state,
            "emotion_intensity": emotion_intensity,
            "props_in_scene": props_in_scene,
            "active_muscles_11_group": muscles,
            "start_position": start_pos,
            "end_position": end_pos,
            "tempo_cue": tempo_cue,
            "target_duration_sec": round(target_sec, 2),
            "narration_line": narration_line,
            "visual_prompt": visual_prompt,
            "diagram_card_text": str(sc_raw.get("diagram_card_text") or "").strip(),
            "stock_asset_id": sc_raw.get("stock_asset_id"),
            "estimated_credits": scene_credits,
        }
        normalized_scenes.append(sc_obj)
        timing_items.append(
            validate_scene_narration_timing(
                sc_obj, pacing_modes_cfg=pacing_modes_cfg, base_speed=base_speed
            )
        )

    if len(normalized_scenes) < min_scenes or len(normalized_scenes) > max_scenes:
        errors.append(
            f"Shorts scene count must be {min_scenes}–{max_scenes} (got {len(normalized_scenes)})."
        )
    if total_flow_credits > max_flow_credits:
        errors.append(
            f"Flow credits {total_flow_credits} exceed max_flow_credits cap ({max_flow_credits}). Mix 0-credit stock/diagram scenes or cut Flow clips."
        )

    # Camera Variety Guard: warn if 4+ scene video uses only 1 repeated angle OR zero movement variety
    if len(normalized_scenes) >= 4:
        unique_start_angles = {s.get("camera_start_angle") or s.get("camera_angle") for s in normalized_scenes}
        unique_end_angles = {s.get("camera_end_angle") or s.get("camera_angle") for s in normalized_scenes}
        all_angles_used = unique_start_angles | unique_end_angles
        unique_movements = {s.get("camera_movement") or "locked_static" for s in normalized_scenes}
        if len(all_angles_used) <= 1:
            warnings.append(
                f"Camera Variety Warning: all {len(normalized_scenes)} scenes share 1 repeated angle ({next(iter(all_angles_used), 'n/a')}). "
                "Mix e.g. front_right_45 -> smooth_orbit_right_45 -> side_profile_right, tight_joint_closeup, and back_view."
            )
        if unique_movements == {"locked_static"}:
            warnings.append(
                "Camera Variety Warning: zero camera movement variety (every scene is locked_static). "
                "Add slow_push_in, smooth_pull_back, or smooth_orbit_45/90 arcs for multi-plane biomechanics."
            )

    if any(sc["source_type"] == "local_meme_or_stock" for sc in normalized_scenes):
        cd = check_asset_cooldown(db, channel_id)
        for w in cd.get("warnings") or []:
            warnings.append(f"Meme/Stock cooldown warning: {w.get('name')} ({w.get('warning')})")

    full_narration = str(script_raw.get("full_narration") or script_raw.get("narration") or "").strip()
    if not full_narration and normalized_scenes:
        full_narration = " ".join(sc["narration_line"] for sc in normalized_scenes if sc["narration_line"]).strip()
    full_script = {
        "objective": str(script_raw.get("objective") or concept["teaching_point"] or concept["title"]).strip(),
        "opening_hook": str(script_raw.get("opening_hook") or concept["hook"]).strip(),
        "full_narration": full_narration,
        "closing_cta": str(script_raw.get("closing_cta") or "").strip(),
        "loop_or_pinned_comment": str(
            script_raw.get("loop_or_pinned_comment") or ""
        ).strip(),
    }

    seo_raw = raw.get("seo") if isinstance(raw.get("seo"), dict) else {}
    seo_title = str(seo_raw.get("title") or concept["title"]).strip()[:200]
    seo_desc = str(seo_raw.get("description") or "").strip()
    hashtags = seo_raw.get("hashtags") or []
    if isinstance(hashtags, str):
        hashtags = [h.strip() for h in hashtags.split() if h.strip()]
    else:
        hashtags = [str(h).strip() for h in hashtags if str(h).strip()]
    hashtags = [h if h.startswith("#") else f"#{h}" for h in hashtags]
    tags = seo_raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    else:
        tags = [str(t).strip() for t in tags if str(t).strip()]
    loop_cue = str(
        seo_raw.get("loopable_closing_cue")
        or seo_raw.get("pinned_comment_question")
        or full_script["loop_or_pinned_comment"]
        or ""
    ).strip()

    if len(seo_title) > 0 and len(seo_title[:45].strip()) < 10:
        warnings.append("SEO title first 45 chars should clearly state the searchable mistake or fix.")
    if not (3 <= len(hashtags) <= 5):
        warnings.append(f"SEO Shorts recommend 3–5 hashtags (got {len(hashtags)}).")
    if not loop_cue:
        warnings.append("Add a loopable closing cue or pinned comment question to boost retention & comments.")
    if seo_desc and ("-" not in seo_desc and "•" not in seo_desc):
        warnings.append("SEO description works best with 2-sentence hook + bulleted cues + safety note.")

    seo_json = {
        "title": seo_title,
        "description": seo_desc,
        "hashtags": hashtags[:5],
        "tags": tags,
        "playlist": str(seo_raw.get("playlist") or "Beginner Form Fixes").strip()[:160],
        "loopable_closing_cue": str(seo_raw.get("loopable_closing_cue") or "").strip(),
        "pinned_comment_question": str(seo_raw.get("pinned_comment_question") or loop_cue).strip(),
    }

    thumb_prompt = str(raw.get("thumbnail_prompt") or "").strip()
    if not thumb_prompt:
        first_muscles = normalized_scenes[0]["active_muscles_11_group"] if normalized_scenes else ["core_abs"]
        thumb_prompt = build_monochrome_thumbnail_prompt(
            title=seo_title or concept["title"] or "Calisthenics Drill",
            focus_cue=concept["teaching_point"],
            active_muscles=first_muscles,
            video_format=video_format,
        )
    else:
        for bad_hex in BANNED_ACCENT_HEXES:
            if bad_hex.lower() in thumb_prompt.lower():
                warnings.append(f"Thumbnail prompt contains banned color hex {bad_hex}; switch to strictly monochrome #242623/#8E908B.")

    over_or_short = [t for t in timing_items if t["status"] in ("OVER", "SHORT")]
    total_planned_duration_sec = round(sum(float(s["target_duration_sec"]) for s in normalized_scenes), 2)
    duration_diff_sec = round(total_planned_duration_sec - resolved_target_total_sec, 2)
    if normalized_scenes and abs(duration_diff_sec) > 3.5:
        warnings.append(
            f"Planned scenes total {total_planned_duration_sec:g}s vs configured video target {resolved_target_total_sec}s (diff {duration_diff_sec:+g}s)."
        )
    credit_summary = {
        "scene_count": len(normalized_scenes),
        "min_scenes": min_scenes,
        "max_scenes": max_scenes,
        "flow_scenes": flow_count,
        "zero_credit_scenes": zero_credit_count,
        "total_flow_credits": total_flow_credits,
        "max_flow_credits": max_flow_credits,
        "over_budget": total_flow_credits > max_flow_credits,
        "credits_per_flow_clip": credits_per_clip,
        "thumbnail_engine": thumbnail_engine,
    }
    timing_validation = {
        "all_fit": len(over_or_short) == 0,
        "mismatch_count": len(over_or_short),
        "total_planned_duration_sec": total_planned_duration_sec,
        "target_video_duration_sec": resolved_target_total_sec,
        "duration_diff_sec": duration_diff_sec,
        "wps_range": f"{WPS_MIN}-{WPS_MAX}",
        "breath_buffer_sec": BREATH_BUFFER_SEC,
        "scenes": timing_items,
    }

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "concept": concept,
        "full_script": full_script,
        "scenes": normalized_scenes,
        "thumbnail_prompt": thumb_prompt,
        "seo": seo_json,
        "credit_summary": credit_summary,
        "timing_validation": timing_validation,
    }


def build_packet_generation_prompt(db: Session, project_id: int) -> dict[str, Any]:
    """Assemble deterministic Production Packet generation prompt from Channel Brain + Project."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")
    channel = db.query(Channel).filter_by(id=project.channel_id).first()
    brain = get_or_seed_channel_brain(db, project.channel_id)
    bible = dict(brain.bible or {})
    vkit = dict(brain.visual_kit or {})
    voice = dict(brain.voice_kit or {})
    audio_prof = normalize_audio_profile(brain.audio_profile_json, fallback_voice_kit=voice)
    readiness = get_assets_readiness(db, project.channel_id)
    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    routing = normalize_ai_routing(brain.ai_routing)
    script_route = routing.get("script", {"primary": "claude", "primary_account": "", "fallback": ["chatgpt", "gemini"], "fallback_account": ""})
    domain_entries = db.query(DomainLibraryEntry).filter_by(channel_id=project.channel_id).order_by(DomainLibraryEntry.id.asc()).limit(6).all()
    research_mem = [
        ev.proposed_rule or ev.reason
        for ev in db.query(ChannelMemoryEvent)
        .filter_by(channel_id=project.channel_id, event_type="research_note", status="ACCEPTED")
        .order_by(ChannelMemoryEvent.id.desc())
        .limit(6)
        .all()
        if (ev.proposed_rule or ev.reason)
    ]
    from app.brain_service import get_active_researched_patterns

    researched_patterns = get_active_researched_patterns(bible)
    seen_sr: set[str] = set()
    merged_sr: list[str] = []
    for txt in researched_patterns + research_mem:
        low = str(txt).strip().lower()
        if low and low not in seen_sr:
            seen_sr.add(low)
            merged_sr.append(str(txt).strip())
    saved_research = "; ".join(merged_sr[:8])
    target_total_sec = int(
        project.target_duration_sec
        or (budget.get("default_long_duration_sec", 420) if project.format == "long" else budget.get("default_short_duration_sec", 30))
    )
    char0 = (vkit.get("characters") or [{}])[0]
    muscles_list = vkit.get("muscle_groups") or CALKITH_MUSCLE_GROUPS
    angles_list = list((vkit.get("camera_angle_matrix") or CALKITH_CAMERA_MATRIX).keys())
    emotion_cards = normalize_emotions_list(brain.emotions_json, is_calkith=bool(channel and "calkith" in (channel.name or "").lower()))
    emotion_keys = [c["emotion_key"] for c in emotion_cards]
    props_block = format_props_selection_prompt_block(brain, is_calkith=bool(channel and "calkith" in (channel.name or "").lower()))
    exclusion_block = format_already_covered_exclusion_block(db, channel.id) if channel else ""
    existing_pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
    val_res = (existing_pkt.concept or {}).get("validated_research") if (existing_pkt and isinstance(existing_pkt.concept, dict)) else None
    validated_research_block = ""
    if isinstance(val_res, dict) and val_res:
        vr_lines = ["### Pre-Validated Research Plan (Promoted from Gemini → ChatGPT)"]
        if val_res.get("hook_visual") or val_res.get("hook_spoken"):
            vr_lines.append(f"- **Hooks:** Visual={val_res.get('hook_visual', '')} | Spoken={val_res.get('hook_spoken', '')} | Text={val_res.get('hook_text', '')}")
        if val_res.get("camera_plan"):
            vr_lines.append(f"- **Validated Orbital Camera Plan:** {json.dumps(val_res['camera_plan'])}")
        if val_res.get("elevated_music_arc"):
            vr_lines.append(f"- **Music Elevation Arc:** {val_res['elevated_music_arc']}")
        if val_res.get("subject_emotions"):
            vr_lines.append(f"- **Suggested Subject Emotions:** {', '.join(str(x) for x in val_res['subject_emotions'])}")
        if val_res.get("narration_cadence"):
            vr_lines.append(f"- **Narration Cadence:** {val_res['narration_cadence']}")
        if val_res.get("description_template"):
            vr_lines.append(f"- **SEO Description Template:** {val_res['description_template']}")
        if val_res.get("seo_keywords"):
            vr_lines.append(f"- **SEO Keywords:** {', '.join(str(x) for x in val_res['seo_keywords'])}")
        validated_research_block = "\n".join(vr_lines) + "\n"

    domain_hint = "\n".join(
        f"- {e.name} [{e.best_angle}]: cues={'; '.join(e.cues[:3])} | avoid={'; '.join(e.common_mistakes[:2])}"
        for e in domain_entries
    )
    approved_imgs = [a for a in (readiness.get("approved_visual_assets") or []) if a.get("abs_path")]
    ref_paths = [str(a["abs_path"]) for a in approved_imgs[:6]]
    ref_summary = ", ".join(f"{a.get('name')} ({a.get('asset_type')})" for a in approved_imgs[:6]) or "Use pre-default channel character/environment locks"
    channel_name = channel.name if channel else "Channel"

    prompt = f"""Create ONE complete, strictly validated Production Packet JSON for **{channel_name}** ({project.format}, EXACT target runtime: **{target_total_sec} seconds total**).

### Channel Standards (Keep Chain Intact)
- **Channel Name & Format:** {channel_name} ({project.format})
- **Total Target Video Length:** **{target_total_sec} seconds** — the sum of every scene's `target_duration_sec` MUST equal ~**{target_total_sec}s** (±2s) so video generation & narration hit the exact configured runtime.
- **Audience & Promise:** {bible.get('audience', '')} | {bible.get('promise', '')}
- **Content Pillars & Strategy:** {', '.join(bible.get('content_pillars') or []) or 'Actionable movement fixes with clear form contrast'}
- **Tone & Voice Delivery:** {bible.get('tone', '')} | {bible.get('delivery_style', '')} | {audio_prof.get('accent_cadence_note', '')}
- **Pre-Default Environment Anchor:** {vkit.get('environment_anchor') or (vkit.get('environments') or ['Clean minimalist flat studio floor'])[0]}
- **Pre-Default Modest Character Lock (ZERO COLOR ACCENTS):** `{char0.get('identity_lock', '')}`
- **Pre-Default / Attached Visual Kit Assets:** {ref_summary}
{('- **Saved Researched Patterns Inside Channel Brain:** ' + saved_research + chr(10)) if saved_research else ''}- **Never Does:** {'; '.join(bible.get('never_does') or [])}
- **Voice Timing (Kokoro {audio_prof.get('voice_id', voice.get('voice_id', 'am_onyx'))} @ {audio_prof.get('base_speed', 0.98)}x):** Fit every `narration_line` to `target_duration_sec` using scene `pacing_mode` (`ELEVATE` ~2.55 w/s hook, `NORMAL` ~2.4 w/s, `SLOW_TEACH` ~2.15 w/s form cues) + 0.35s breath buffer.
- **4–6 Scene / <= {budget.get('max_flow_credits', 48)} Flow Credit Budget:** Produce {budget.get('min_scenes', 4)}–{budget.get('max_scenes', 6)} scenes total. Each `google_flow` scene = {budget.get('credits_per_flow_clip', 10)} credits; `local_meme_or_stock` or `still_diagram_card` = 0 credits. Keep total Flow credits <= {budget.get('max_flow_credits', 48)}. Thumbnail engine: `{budget.get('thumbnail_engine', 'chatgpt')}` (0 Flow credits).
- **Music Cue & Voice Tone Pairing (REQUIRED on every scene):**
  - `music_cue`: `SUDDEN_HIT` | `SUBTLE_BED` | `MUTE_DROP` | `ELEVATE_SWELL`
  - `voice_tone`: `HOOK_PUNCH` (1.04x) | `EMPATHETIC_MISTAKE` (0.97x) | `SLOW_TEACH` (0.91x) | `BREAKTHROUGH_LIFT` (1.02x) | `WARM_CLOSE` (0.99x)
- **Strict Plain-English Exercise & Body Placement Schema (REQUIRED on every exercise scene; ban vague clinical words like supine/prone alone):**
  - `exercise_name` (e.g., "Floor Glute Bridge"), `body_orientation` (camera angle + head-to-feet direction + blank margins), `head_and_neck_placement`, `arms_and_hands_placement`, `legs_and_feet_placement`, `glued_contact_points`, `forbidden_movements` (e.g., "NO sit-up crunch, NO propping on hands"), `start_motion_end`, and `sketch_art_cue` (ONE clean monochrome graphite visual teaching cue per scene).
- **Thumbnail Top Margin Rule:** Leave a 15% clear top margin in `thumbnail_prompt` so headline lettering never clips.
- **Allowed `character_layout_ref`:** {', '.join(VALID_LAYOUT_SLOTS)}
- **Cinematic 3D Orbital Camera System (ALL 4 fields REQUIRED on every scene — ANY direction up to 90°!):**
  - `camera_start_angle` & `camera_end_angle`: `front_center` | `front_left_45` | `front_right_45` | `side_profile_left` | `side_profile_right` | `back_left_45` | `back_right_45` | `back_view` | `low_angle_up` | `high_angle_down` | `overhead_top_down` | `ground_floor_level` | `tight_joint_closeup` | `split_comparison`
  - `camera_movement`: `locked_static` | `slow_push_in` | `smooth_pull_back` | `smooth_orbit_left_45` | `smooth_orbit_right_45` | `smooth_orbit_left_90` | `smooth_orbit_right_90` | `smooth_arc_top_to_down_45` | `smooth_arc_top_to_down_90` | `smooth_arc_bottom_to_top_45` | `smooth_arc_bottom_to_top_90` | `smooth_diagonal_orbit_up_right` | `smooth_diagonal_orbit_up_left` | `smooth_diagonal_orbit_down_right` | `smooth_diagonal_orbit_down_left` | `gentle_vertical_pan` | `crane_up` | `crane_down` | `subtle_horizontal_track`
  - `camera_speed`: `very_slow_steady` | `smooth_cinematic`
  - Choose ANY smooth direction (left↔right, top→down, bottom→top, diagonal 3D, crane up/down) up to 90° per clip so viewers see two planes of biomechanics mid-rep, and `locked_static` or `slow_push_in` on precision alignment checks.
- **Optional Clean Secondary Drawing Subject (`secondary_subject`):**
  - `type`: `none` | `ghosted_pose_comparison` | `minimal_anatomy_diagram` | `clean_sketch_figure` | `progression_inset`, with `description` and `placement` (clean fine-graphite drawing, zero distorted faces/limbs).
- **Allowed `camera_angle`:** {', '.join(angles_list)}
- **Allowed `active_muscles_11_group` (exact keys):** {', '.join(muscles_list)}
{(f'- **Allowed `emotion_state` (REQUIRED on every scene):** {", ".join(emotion_keys)} — pick the emotion that fits each scene arc (e.g., frustration/tired on mistakes, surprised/relaxed_relief on the fix, little_happy/high_dopamine on the payoff) plus `emotion_intensity` (`subtle` | `moderate` | `intense`).' + chr(10)) if emotion_keys else ''}{(props_block + chr(10)) if props_block else ''}{(exclusion_block + chr(10)) if exclusion_block else ''}{validated_research_block}{('**Domain Cues:**\n' + domain_hint) if domain_hint else ''}

### Complete Engaging Scene Requirements
Return BOTH top-level `concept.hook_placement` + `concept.camera_continuity_plan`, AND for EVERY scene specify:
- `environment`: Exact consistent studio/scene setting from our Pre-Default Environment.
- `subject_action`: Explicit subject movement from start to finish (plus `start_position`, `end_position`, `tempo_cue`).
- `camera_angle`: Consistent angle from Camera Angle Matrix without breaking continuity across scenes.
- `elevation`: Exact camera height/elevation (`floor_level` | `eye_level` | `low_angle_15_up` | `high_45_down` | `overhead_top_down`) specifying where elevation sits.
- `hook_placement`: Where the hook or progression payoff lands in the short (e.g. `Frame 1 Hook (0.0s-2.5s)`).
- `cut_and_edit_plan` & `scene_to_scene_transition`: Specific varied cut/edit BEFORE each video clip for viewer engagement (e.g. hard cut on transient, subtle 4% zoom punch-in, contrast freeze frame, diagram interrupt).
- `narrator_with_assets`: How the narrator explains using our Pre-Default Approved Visual Kit assets alongside the scene action, plus `narration_line` & `voice_tone`.
- `pacing_mode` (`ELEVATE` | `NORMAL` | `SLOW_TEACH`) & `music_envelope` (`SWELL` | `REDUCE` | `DROP_SILENT`).
- `thumbnail_prompt`: ChatGPT image prompt (0 Flow credits) using the channel's **LOCKED Thumbnail Style** (strictly separate from the `#F4F3EE` video paper kit): white charcoal & silver chalk on matte pitch-black scratchboard (`#050505`), bold tilted chalk-white (`#F5F5F0`) 2–3 word hook top-left, small thin-bordered monospace tempo badge top-right, luminous white-chalk cross-hatching ONLY on active working muscles, stacked `X` vs `✓` form split (or active Thumbnail Way), zero color accents, clear bottom-right duration corner.
- `seo.title`: Put searchable mistake/fix phrasing inside the FIRST 45 characters.
- `seo.description`: 2-sentence hook + bulleted (`- `) form cues + brief safety note.
- `seo.hashtags`: 3–5 targeted hashtags. Include `seo.pinned_comment_question` or `seo.loopable_closing_cue`.

Return STRICT JSON ONLY (no prose outside JSON):
```json
{{
  "concept": {{"title": "...", "hook": "...", "hook_placement": "Frame 1 (0.0s-2.5s) mistake contrast", "camera_continuity_plan": "Strict side profile locked left-to-right across teaching cues", "angle": "...", "teaching_point": "..."}},
  "script": {{"objective": "...", "opening_hook": "...", "full_narration": "...", "closing_cta": "...", "loop_or_pinned_comment": "..."}},
  "scenes": [
    {{
      "scene_number": 1,
      "source_type": "google_flow",
      "character_layout_ref": "side_profile",
      "camera_angle": "strict_side_profile",
      "camera_start_angle": "front_right_45",
      "camera_movement": "smooth_orbit_right_45",
      "camera_end_angle": "side_profile_right",
      "camera_speed": "very_slow_steady",
      "secondary_subject": {{"type": "none", "description": "", "placement": ""}},
      "elevation": "eye_level",
      "environment": "Clean studio paper canvas floor (#F4F3EE)",
      "subject_action": "Mannequin enters high plank and lowers slowly over 2-1-1 tempo",
      "hook_placement": "Frame 1 Hook (0.0s-2.5s)",
      "content_focus": "Wrong vs right elbow track during push-up descent",
      "voice_tone": "Crisp, focused hook",
      "cut_and_edit_plan": "Instant frame-1 freeze contrast -> hard cut + subtle zoom punch on elbow cue",
      "scene_to_scene_transition": "Hard cut directly on cue beat with subtle zoom punch",
      "narrator_with_assets": "Over pre-default @Calkith_Sketch side_profile PNG, narrator flags rib flare immediately",
      "pacing_mode": "ELEVATE",
      "music_envelope": "SWELL",
      "emotion_state": "frustration",
      "emotion_intensity": "moderate",
      "props_in_scene": [],
      "active_muscles_11_group": ["chest_pectorals", "triceps"],
      "start_position": "High plank on hands...",
      "end_position": "Chest 2 inches above mat...",
      "tempo_cue": "2-1-1 TEMPO",
      "target_duration_sec": 5,
      "narration_line": "Short line fitting 9-11 words cleanly.",
      "visual_prompt": "@Calkith_Sketch ..."
    }}
  ],
  "thumbnail_prompt": "@Calkith_Sketch ...",
  "seo": {{
    "title": "...",
    "description": "Hook sentence 1. Hook sentence 2.\\n\\n- Cue 1\\n- Cue 2\\n\\nStop if you feel joint pain.",
    "hashtags": ["#calisthenics", "#formcheck", "#homeworkout"],
    "tags": ["calisthenics", "beginner form fix"],
    "playlist": "Beginner Form Fixes",
    "loopable_closing_cue": "...",
    "pinned_comment_question": "..."
  }}
}}
```
"""
    return {
        "prompt": prompt,
        "target_service": script_route.get("primary", "claude"),
        "primary_account": script_route.get("primary_account", ""),
        "fallback_services": script_route.get("fallback", ["chatgpt", "gemini"]),
        "fallback_account": script_route.get("fallback_account", ""),
        "reference_image_paths": ref_paths,
        "assets_readiness": readiness,
    }


def build_schema_repair_prompt(raw_output: str, errors: list[str]) -> str:
    err_lines = "\n".join(f"- {e}" for e in errors)
    return (
        "Your previous Production Packet JSON failed schema validation for these exact reasons:\n"
        f"{err_lines}\n\n"
        "Fix ALL errors above and return ONLY the corrected strict JSON object keeping every required field intact.\n"
        f"Previous output:\n{raw_output[:6000]}"
    )


def build_tighten_timing_prompt(scenes: list[dict[str, Any]], timing_validation: dict[str, Any]) -> str:
    """Build targeted 1-click prompt asking the AI to tighten ONLY mismatched narration lines."""
    mismatches = [t for t in (timing_validation.get("scenes") or []) if t.get("status") in ("OVER", "SHORT")]
    if not mismatches:
        return "All scenes already fit within 2.3–2.5 words/sec + 0.35s breath buffer."
    sc_map = {int(s["scene_number"]): s for s in scenes}
    lines = [
        "Tighten ONLY the `narration_line` on the mismatched scene(s) below so every line speaks comfortably at 2.3–2.5 words/sec PLUS a 0.35s breath buffer inside `target_duration_sec`.",
        "Return strict JSON: `{\"updates\": [{\"scene_number\": 1, \"narration_line\": \"...\"}]}`.\n",
    ]
    for m in mismatches:
        num = int(m["scene_number"])
        sc = sc_map.get(num, {})
        lines.append(
            f"- Scene {num} ({m['status']}, {m['target_duration_sec']}s slot, target {m['recommended_words_min']}–{m['recommended_words_max']} words, current={m['word_count']}w): "
            f"\"{sc.get('narration_line', '')}\""
        )
    return "\n".join(lines)


def get_or_build_packet_record(db: Session, project_id: int) -> ProductionPacket:
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")
    pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
    if pkt:
        return pkt

    # Seed draft packet cleanly from any existing script / scenes / publishing records
    script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.scene_number.asc()).all()
    pub = db.query(PublishingRecord).filter_by(project_id=project_id).first()

    scenes_payload = [
        {
            "scene_number": s.scene_number,
            "source_type": "google_flow",
            "character_layout_ref": "side_profile",
            "camera_angle": s.camera_angle or "strict_side_profile",
            "active_muscles_11_group": ["core_abs"],
            "start_position": s.subject_movement or "",
            "end_position": "",
            "tempo_cue": "",
            "target_duration_sec": s.duration_sec or 5.0,
            "narration_line": s.narration_segment or "",
            "visual_prompt": s.flow_prompt or s.subject or "",
            "estimated_credits": 10,
        }
        for s in scenes
    ]
    draft_raw = {
        "concept": {
            "title": project.title,
            "hook": script.hook if script else "",
            "angle": script.objective if script else "",
            "teaching_point": script.objective if script else "",
        },
        "script": {
            "objective": script.objective if script else "",
            "opening_hook": script.hook if script else "",
            "full_narration": script.narration if script else "",
            "closing_cta": script.cta if script else "",
            "loop_or_pinned_comment": "",
        },
        "scenes": scenes_payload,
        "thumbnail_prompt": "",
        "seo": {
            "title": (pub.title if pub and pub.title else project.title),
            "description": (pub.description if pub else ""),
            "tags": (pub.tags if pub and pub.tags else []),
            "hashtags": [],
            "playlist": (pub.playlist if pub and pub.playlist else "Beginner Form Fixes"),
        },
    }
    validated = validate_packet_payload(
        draft_raw,
        db=db,
        channel_id=project.channel_id,
        video_format=project.format,
        target_total_sec=project.target_duration_sec,
    )
    pkt = ProductionPacket(
        project_id=project_id,
        status="DRAFT",
        concept=validated["concept"],
        full_script=validated["full_script"],
        scenes_json=validated["scenes"],
        thumbnail_prompt=validated["thumbnail_prompt"],
        seo_json=validated["seo"],
        credit_summary=validated["credit_summary"],
        timing_validation=validated["timing_validation"],
        synthetic_content_disclosed=False,
    ) if False else ProductionPacket(
        project_id=project_id,
        status="DRAFT",
        concept=validated["concept"],
        full_script=validated["full_script"],
        scenes_json=validated["scenes"],
        thumbnail_prompt=validated["thumbnail_prompt"],
        seo_json=validated["seo"],
        credit_summary=validated["credit_summary"],
        timing_validation=validated["timing_validation"],
        gate2_synthetic_disclosed=bool(pub.synthetic_content_disclosed) if pub else False,
    )
    db.add(pkt)
    db.commit()
    db.refresh(pkt)
    return pkt


def sync_packet_to_project_tables(db: Session, pkt: ProductionPacket, project: Project) -> None:
    """Propagate validated Packet script, scenes, and SEO into ScriptVersion, Scene, PublishingRecord."""
    concept = pkt.concept or {}
    script_data = pkt.full_script or {}
    if concept.get("title"):
        project.title = str(concept["title"])[:240]

    latest_script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project.id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )
    scenes_list = pkt.scenes_json or []
    narration_text = str(script_data.get("full_narration") or "").strip() or " ".join(
        str(s.get("narration_line") or "").strip() for s in scenes_list if s.get("narration_line")
    )
    body_lines = [
        f"## Scene {s.get('scene_number')} ({s.get('source_type')}, {s.get('target_duration_sec')}s)\n"
        f"- **Tempo:** {s.get('tempo_cue') or 'n/a'} | **Angle:** {s.get('camera_angle')} | **Muscles:** {', '.join(s.get('active_muscles_11_group') or [])}\n"
        f"- **Start -> End:** {s.get('start_position')} -> {s.get('end_position')}\n"
        f"- **Narration:** {s.get('narration_line')}"
        for s in scenes_list
    ]
    if latest_script:
        latest_script.objective = str(script_data.get("objective") or concept.get("teaching_point") or "")
        latest_script.hook = str(script_data.get("opening_hook") or concept.get("hook") or "")
        latest_script.narration = narration_text
        latest_script.cta = str(script_data.get("closing_cta") or "")
        latest_script.body_markdown = "\n\n".join(body_lines)
        latest_script.author_agent = f"{pkt.generator_service}_packet"
    else:
        sv = ScriptVersion(
            project_id=project.id,
            version=1,
            author_agent=f"{pkt.generator_service}_packet",
            objective=str(script_data.get("objective") or concept.get("teaching_point") or ""),
            hook=str(script_data.get("opening_hook") or concept.get("hook") or ""),
            narration=narration_text,
            cta=str(script_data.get("closing_cta") or ""),
            body_markdown="\n\n".join(body_lines),
            status="DRAFT",
        )
        db.add(sv)
        project.current_script_version = 1

    # Sync Scene rows cleanly without discarding existing verified clips on matching scene numbers
    existing_by_num = {
        s.scene_number: s
        for s in db.query(Scene).filter_by(project_id=project.id).all()
    }
    wanted_nums = set()
    for sc in scenes_list:
        num = int(sc["scene_number"])
        wanted_nums.add(num)
        row = existing_by_num.get(num)
        move_summary = f"Start: {sc.get('start_position', '')} | End: {sc.get('end_position', '')} | Tempo: {sc.get('tempo_cue', '')}".strip()
        if not row:
            row = Scene(project_id=project.id, scene_number=num)
            db.add(row)
        row.duration_sec = float(sc.get("target_duration_sec") or 5.0)
        row.narration_segment = str(sc.get("narration_line") or "")
        row.camera_angle = str(sc.get("camera_angle") or "")
        row.subject = f"@Calkith_Sketch ({sc.get('character_layout_ref', 'side_profile')})"
        row.subject_movement = move_summary
        row.flow_prompt = str(sc.get("visual_prompt") or "")
        row.visual_style = f"Elevation: {sc.get('elevation', 'eye_level')} | Pacing: {sc.get('pacing_mode', 'NORMAL')} | Music: {sc.get('music_envelope', 'REDUCE')} | Source: {sc.get('source_type')}"
        row.lighting = str(sc.get("environment") or "Flat shadowless warm paper studio (#F4F3EE)")
        row.negative_prompt = "color accents, neon, red/green highlights, spoken dialogue, watermarks, text"

    for num, orphan in existing_by_num.items():
        if num not in wanted_nums:
            db.delete(orphan)

    seo = pkt.seo_json or {}
    pub = db.query(PublishingRecord).filter_by(project_id=project.id).first()
    if not pub:
        pub = PublishingRecord(project_id=project.id)
        db.add(pub)
    if seo.get("title"):
        pub.title = str(seo["title"])[:200]
    if seo.get("description") is not None:
        desc = str(seo["description"]).strip()
        hashtags = " ".join(seo.get("hashtags") or [])
        if hashtags and hashtags.split()[0] not in desc:
            desc = f"{desc}\n\n{hashtags}".strip()
        pub.description = desc
    if isinstance(seo.get("tags"), list):
        pub.tags = seo["tags"]
    if seo.get("playlist"):
        pub.playlist = str(seo["playlist"])[:160]


def reopen_gate_on_edit(db: Session, project_id: int, *, gate: str = "gate1", reason: str = "Edited approved item") -> bool:
    """Reopen Gate 1 or Gate 2 automatically whenever any approved item is modified."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        return False
    pkt = db.query(ProductionPacket).filter_by(project_id=project_id).first()
    reopened = False

    if gate == "gate1":
        if (pkt and (pkt.gate1_approved or pkt.gate2_approved)) or (
            pkt is not None and STAGE_INDEX.get(project.stage, 0) >= STAGE_INDEX["SCRIPT_APPROVED"]
        ):
            reopened = True
            if pkt:
                pkt.gate1_approved = False
                pkt.gate2_approved = False
                pkt.status = "DRAFT"
            for rec in db.query(ApprovalRecord).filter_by(project_id=project_id, active=True).all():
                if rec.gate_name in ("script_approval", "assets_approval", "final_video_approval", "seo_packaging_approval"):
                    rec.active = False
            pub = db.query(PublishingRecord).filter_by(project_id=project_id).first()
            if pub:
                pub.seo_approved = False
            if STAGE_INDEX.get(project.stage, 0) >= STAGE_INDEX["SCRIPT_APPROVED"] and project.stage != "PUBLISHED":
                old = project.stage
                project.stage = "SCRIPT_REVIEW"
                record_stage_change(db, project, old_stage=old, new_stage="SCRIPT_REVIEW")
    elif gate == "gate2":
        if (pkt and pkt.gate2_approved) or (
            pkt is not None and STAGE_INDEX.get(project.stage, 0) >= STAGE_INDEX["UPLOAD_READY"]
        ):
            reopened = True
            if pkt:
                pkt.gate2_approved = False
                pkt.status = "GATE1_APPROVED" if pkt.gate1_approved else "DRAFT"
            for rec in db.query(ApprovalRecord).filter_by(project_id=project_id, active=True).all():
                if rec.gate_name in ("final_video_approval", "seo_packaging_approval"):
                    rec.active = False
            pub = db.query(PublishingRecord).filter_by(project_id=project_id).first()
            if pub:
                pub.seo_approved = False
            if project.stage in ("SEO_READY", "UPLOAD_READY"):
                old = project.stage
                project.stage = "HUMAN_REVIEW"
                record_stage_change(db, project, old_stage=old, new_stage="HUMAN_REVIEW")

    if reopened:
        db.add(
            AgentLog(
                project_id=project_id,
                level="INFO",
                adapter="two_gates",
                message=f"Reopened {gate.upper()} automatically because an approved item changed ({reason}).",
            )
        )
    return reopened


def resolve_prop_ref_paths(db: Session, channel_id: int, prop_keys: list[str] | None) -> list[str]:
    """Return absolute paths to approved reference images for `prop_keys` (in order)."""
    if not prop_keys:
        return []
    brain = get_or_seed_channel_brain(db, channel_id)
    channel = db.query(Channel).filter_by(id=channel_id).first()
    is_calkith = bool(channel and "calkith" in (channel.name or "").lower())
    cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith)
    by_key = {c["prop_key"]: c for c in cards if c.get("is_active", True)}
    out: list[str] = []
    for raw_k in prop_keys:
        pk = str(raw_k).strip().lower()
        card = by_key.get(pk)
        if not card or not card.get("reference_image_asset_id"):
            continue
        asset = (
            db.query(Asset)
            .filter_by(id=int(card["reference_image_asset_id"]), channel_id=channel_id, approval_status="APPROVED")
            .first()
        )
        if not asset or not asset.file_path:
            continue
        p = (settings.data_dir / asset.file_path).resolve()
        if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and str(p) not in out:
            out.append(str(p))
    return out


def resolve_emotion_ref_path(db: Session, channel_id: int, emotion_key: str) -> str | None:
    """Return absolute path to the channel's approved reference portrait for `emotion_key`, if uploaded."""
    if not emotion_key:
        return None
    brain = get_or_seed_channel_brain(db, channel_id)
    ek = emotion_key.strip().lower()
    cards = brain.emotions_json if isinstance(brain.emotions_json, list) else []
    card = next((c for c in cards if isinstance(c, dict) and str(c.get("emotion_key") or "").lower() == ek), None)
    if not card or not card.get("reference_image_asset_id"):
        return None
    asset = (
        db.query(Asset)
        .filter_by(id=int(card["reference_image_asset_id"]), channel_id=channel_id, approval_status="APPROVED")
        .first()
    )
    if not asset or not asset.file_path:
        return None
    p = (settings.data_dir / asset.file_path).resolve()
    if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        return str(p)
    return None


def resolve_matched_sketch_layout_refs(db: Session, channel_id: int, layout_ref: str = "") -> list[dict[str, Any]]:
    """Return approved @Calkith_Sketch reference assets matching `layout_ref` cleanly (most relevant first)."""
    assets = (
        db.query(Asset)
        .filter_by(channel_id=channel_id, approval_status="APPROVED")
        .order_by(Asset.id.desc())
        .all()
    )
    key = (layout_ref or "").strip().lower()
    matched: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    for a in assets:
        if not a.file_path:
            continue
        p = (settings.data_dir / a.file_path).resolve()
        if not p.exists() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            continue
        item = {
            "id": a.id,
            "asset_uid": a.asset_uid,
            "name": a.name,
            "asset_type": a.asset_type,
            "file_path": a.file_path,
            "abs_path": str(p),
        }
        hay = f"{a.name} {a.description} {a.asset_type}".lower()
        if key and (key in hay or key.replace("_", " ") in hay):
            matched.append(item)
        elif a.asset_type in ("character_profile", "reference_image", "scene_reference"):
            fallback.append(item)
    return matched or fallback[:2]


def render_monochrome_diagram_card(
    db: Session,
    *,
    project_id: int,
    scene_number: int,
    title: str,
    cues_text: str,
    active_muscles: list[str],
    tempo_cue: str = "",
    duration_sec: float = 4.0,
) -> dict[str, Any]:
    """Generate a 0-Flow-credit monochrome #F4F3EE Pillow diagram card + MP4 clip attached to `scene_number`."""
    from PIL import Image, ImageDraw, ImageFont

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")
    scene = db.query(Scene).filter_by(project_id=project_id, scene_number=scene_number).first()
    if not scene:
        raise ValueError(f"Scene #{scene_number} not found on Project #{project_id}.")

    w, h = (1280, 720) if project.format == "long" else (720, 1280)
    img = Image.new("RGB", (w, h), CALKITH_PALETTE["canvas"])  # #F4F3EE warm paper
    draw = ImageDraw.Draw(img)

    # Outer paper border & inner crisp white card (#FFFFFF) with light 2H border (#8E908B)
    margin = 42
    draw.rectangle([margin, margin + 80, w - margin, h - margin - 80], fill=CALKITH_PALETTE["surface"], outline=CALKITH_PALETTE["light_lines"], width=3)

    font_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        h_font = ImageFont.truetype(font_bold, 42)
        sub_font = ImageFont.truetype(font_bold, 26)
        b_font = ImageFont.truetype(font_reg, 28)
    except OSError:
        h_font = sub_font = b_font = ImageFont.load_default()

    pad_x = margin + 40
    y = margin + 125
    draw.text((pad_x, y), "@CALKITH_SKETCH • DIAGRAM CARD", font=sub_font, fill=CALKITH_PALETTE["light_lines"])
    y += 48
    for ln in textwrap.wrap(title.strip() or f"Scene {scene_number}", width=22 if project.format == "short" else 34)[:3]:
        draw.text((pad_x, y), ln, font=h_font, fill=CALKITH_PALETTE["ink"])
        y += 52

    if tempo_cue:
        y += 14
        draw.rectangle([pad_x, y, pad_x + 300, y + 48], fill=CALKITH_PALETTE["active_muscle"])
        draw.text((pad_x + 16, y + 10), tempo_cue.upper()[:24], font=sub_font, fill="#FFFFFF")
        y += 72

    if active_muscles:
        draw.text((pad_x, y), "ACTIVE (6B CROSS-HATCH):", font=sub_font, fill=CALKITH_PALETTE["active_muscle"])
        y += 36
        draw.text((pad_x, y), ", ".join(active_muscles).upper()[:42], font=b_font, fill=CALKITH_PALETTE["ink"])
        y += 54

    draw.line([(pad_x, y), (w - pad_x, y)], fill=CALKITH_PALETTE["light_lines"], width=2)
    y += 28
    for ln in textwrap.wrap(cues_text.strip() or "Zero-gear movement breakdown", width=34 if project.format == "short" else 52)[:8]:
        draw.text((pad_x, y), ln, font=b_font, fill=CALKITH_PALETTE["ink"])
        y += 40

    clips_dir = settings.data_dir / "projects" / str(project_id) / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    try:
        clips_dir.chmod(0o700)
    except OSError:
        pass
    png_path = clips_dir / f"scene_{scene_number:02d}_diagram.png"
    mp4_path = clips_dir / f"scene_{scene_number:02d}_diagram.mp4"
    img.save(png_path, format="PNG")

    dur = max(1.5, min(12.0, float(duration_sec or 4.0)))
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-t", f"{dur:.2f}", "-i", str(png_path),
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-vf", f"scale={w}:{h},setsar=1,fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k", "-shortest", str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Diagram card video render failed: {proc.stderr[-300:]}")

    probe = verify_video_clip(mp4_path)
    rel_mp4 = str(mp4_path.relative_to(settings.data_dir))
    clip = GeneratedClip(
        project_id=project_id,
        scene_id=scene.id,
        file_path=rel_mp4,
        source_adapter="still_diagram_card_pillow",
        duration_sec=probe.get("duration_sec"),
        width=probe.get("width"),
        height=probe.get("height"),
        verified=bool(probe.get("verified")),
        qa_status="PASS" if probe.get("verified") else "FAILED",
    )
    db.add(clip)
    scene.status = "COMPLETED" if probe.get("verified") else "FAILED"
    db.commit()
    db.refresh(clip)
    return {
        "clip_id": clip.id,
        "scene_number": scene_number,
        "png_path": str(png_path.relative_to(settings.data_dir)),
        "mp4_path": rel_mp4,
        "credits_used": 0,
        "verified": clip.verified,
    }
