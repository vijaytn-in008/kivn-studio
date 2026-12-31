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
    """Parse strict JSON object from fenced or raw LLM output (normalizing smart/curly quotes)."""
    from app.ai_contract import normalize_json_quotes

    raw = normalize_json_quotes((raw_text or "").strip())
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
    from app.brain_service import FLOW_MODEL_PRICING, estimate_flow_scene_credits

    budget = {**DEFAULT_PRODUCTION_BUDGET, **(brain.production_budget or {})}
    flow_model = str(budget.get("flow_model") or "veo_3_1_lite").strip().lower()
    flow_model_spec = FLOW_MODEL_PRICING.get(flow_model, FLOW_MODEL_PRICING["veo_3_1_lite"])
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
    validation_issues: list[dict[str, Any]] = []

    def _add_issue(
        *,
        scope: str,
        field_name: str,
        message: str,
        invalid_value: Any = None,
        allowed_values: list[str] | None = None,
        scene_number: int | None = None,
    ) -> None:
        errors.append(message)
        validation_issues.append(
            {
                "scope": scope,
                "scene_number": scene_number,
                "field_name": field_name,
                "invalid_value": invalid_value,
                "allowed_values": list(allowed_values or []),
                "message": message,
            }
        )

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
        _add_issue(scope="packet", field_name="concept.title", message="Missing `concept.title`.")
    if not concept["hook"]:
        _add_issue(scope="packet", field_name="concept.hook", message="Missing `concept.hook`.")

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
            _add_issue(
                scope="scene",
                scene_number=scene_num,
                field_name="source_type",
                invalid_value=source_type,
                allowed_values=list(VALID_SOURCE_TYPES),
                message=f"Scene {scene_num}: invalid `source_type` '{source_type}'. Allowed: {VALID_SOURCE_TYPES}.",
            )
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
            _add_issue(
                scope="scene",
                scene_number=scene_num,
                field_name="camera_movement",
                invalid_value=raw_cam_move,
                allowed_values=list(VALID_CAMERA_MOVEMENTS),
                message=f"Scene {scene_num}: single-clip orbital movement '{raw_cam_move}' exceeds 90° limit (causes limb morphing). Max allowed: 90°.",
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
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="camera_angle",
                    invalid_value=cam_angle,
                    allowed_values=sorted(allowed_angles),
                    message=f"Scene {scene_num}: `camera_angle` ('{cam_angle}') must match Camera Angle Matrix {sorted(allowed_angles)}.",
                )
            if not start_pos:
                _add_issue(scope="scene", scene_number=scene_num, field_name="start_position", invalid_value="", message=f"Scene {scene_num}: missing `start_position` follow-along cue.")
            if not end_pos:
                _add_issue(scope="scene", scene_number=scene_num, field_name="end_position", invalid_value="", message=f"Scene {scene_num}: missing `end_position` follow-along cue.")
            if not tempo_cue:
                _add_issue(scope="scene", scene_number=scene_num, field_name="tempo_cue", invalid_value="", message=f"Scene {scene_num}: missing `tempo_cue` (e.g. '2-1-1 TEMPO').")
            if not muscles:
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="active_muscles_11_group",
                    invalid_value=muscles,
                    allowed_values=sorted(allowed_muscles),
                    message=f"Scene {scene_num}: `active_muscles_11_group` needs at least 1 muscle group from our 11-group map.",
                )
            else:
                bad_muscles = [m for m in muscles if m not in allowed_muscles]
                if bad_muscles:
                    _add_issue(
                        scope="scene",
                        scene_number=scene_num,
                        field_name="active_muscles_11_group",
                        invalid_value=muscles,
                        allowed_values=sorted(allowed_muscles),
                        message=f"Scene {scene_num}: unknown muscle group(s) {bad_muscles}. Valid 11 groups: {sorted(allowed_muscles)}.",
                    )

        target_sec = max(1.0, float(sc_raw.get("target_duration_sec") or sc_raw.get("duration_sec") or 5.0))
        narration_line = str(sc_raw.get("narration_line") or sc_raw.get("narration") or "").strip()

        elevation = str(
            sc_raw.get("elevation")
            or ("slightly_elevated" if ("diagonal" in cam_angle or "overhead" in cam_angle) else "eye_level")
        ).strip()
        environment = str(
            sc_raw.get("scene_environment")
            or sc_raw.get("environment")
            or bible.get("environment_anchor")
            or "Clean minimalist warm paper studio floor line"
        ).strip()
        scene_environment = environment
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
        VALID_VOICE_TONES = (
            "HOOK_PUNCH",
            "EMPATHETIC_MISTAKE",
            "MIDDLE_EXPLAIN",
            "SLOW_TEACH",
            "BREAKTHROUGH_LIFT",
            "WARM_CLOSE",
        )
        VALID_VISUAL_MARKS = ("none", "x_wrong", "check_correct", "x_vs_check")
        VALID_PAIN_STYLES = ("none", "red_joint_ring", "red_pinch_lines")
        VALID_MUSCLE_HL = ("amber_tension", "none")
        VALID_CAPTION_ROLES = ("neutral", "mistake_pain", "correct_fix", "muscle_focus")

        raw_music_cue = str(sc_raw.get("music_cue") or "").upper().strip()
        if raw_music_cue and raw_music_cue not in VALID_MUSIC_CUES:
            _add_issue(
                scope="scene",
                scene_number=scene_num,
                field_name="music_cue",
                invalid_value=raw_music_cue,
                allowed_values=list(VALID_MUSIC_CUES),
                message=f"Scene {scene_num} has invalid `music_cue` '{raw_music_cue}' (allowed: {', '.join(VALID_MUSIC_CUES)}).",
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
            voice_tone_key = "HOOK_PUNCH" if scene_num == 1 else ("WARM_CLOSE" if scene_num == len(scenes_in) else "MIDDLE_EXPLAIN")
            if raw_vt and raw_vt not in VALID_VOICE_TONES:
                if raw_vt.replace("_", "").isalpha():
                    warnings.append(f"Scene {scene_num} `voice_tone` '{raw_vt}' normalized to {voice_tone_key}.")

        raw_pause = sc_raw.get("pause_after_sec")
        pause_after_sec: float | None = None
        if raw_pause is not None and str(raw_pause).strip() != "":
            try:
                pause_after_sec = round(max(0.18, min(0.50, float(raw_pause))), 2)
            except (TypeError, ValueError):
                pause_after_sec = None

        raw_emph = sc_raw.get("emphasis_words") or []
        if isinstance(raw_emph, str):
            emphasis_words = [w.strip() for w in raw_emph.split(",") if w.strip()][:2]
        elif isinstance(raw_emph, list):
            emphasis_words = [str(w).strip() for w in raw_emph if str(w).strip()][:2]
        else:
            emphasis_words = []

        # Backward-compatible optional visual cue & highlight fields (never break older packets)
        raw_mark = str(sc_raw.get("visual_mark") or "none").strip().lower()
        visual_mark = raw_mark if raw_mark in VALID_VISUAL_MARKS else "none"
        raw_bone_zone = sc_raw.get("bone_pain_zone")
        bone_pain_zone = str(raw_bone_zone).strip()[:80] if (raw_bone_zone and str(raw_bone_zone).strip()) else None
        raw_pain_style = str(sc_raw.get("pain_highlight_style") or ("red_joint_ring" if bone_pain_zone else "none")).strip().lower()
        pain_highlight_style = raw_pain_style if raw_pain_style in VALID_PAIN_STYLES else "none"
        raw_muscle_hl = str(sc_raw.get("muscle_highlight_color") or "amber_tension").strip().lower()
        muscle_highlight_color = raw_muscle_hl if raw_muscle_hl in VALID_MUSCLE_HL else "amber_tension"
        raw_cap_role = str(sc_raw.get("caption_color_role") or "").strip().lower()
        if raw_cap_role in VALID_CAPTION_ROLES:
            caption_color_role = raw_cap_role
        elif visual_mark == "x_wrong" or bone_pain_zone or voice_tone_key == "EMPATHETIC_MISTAKE":
            caption_color_role = "mistake_pain"
        elif visual_mark == "check_correct" or voice_tone_key == "BREAKTHROUGH_LIFT":
            caption_color_role = "correct_fix"
        elif voice_tone_key == "MIDDLE_EXPLAIN":
            caption_color_role = "muscle_focus"
        else:
            caption_color_role = "neutral"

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
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="emotion_state",
                    invalid_value="",
                    allowed_values=list(allowed_emotions),
                    message=f"Scene {scene_num} is missing required `emotion_state` (choose from: {', '.join(allowed_emotions)}).",
                )
            elif emotion_state not in allowed_emotions:
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="emotion_state",
                    invalid_value=emotion_state,
                    allowed_values=list(allowed_emotions),
                    message=f"Scene {scene_num} has invalid `emotion_state` '{emotion_state}' (allowed: {', '.join(allowed_emotions)}).",
                )

        # Smart Prop validation: props_in_scene required ([] allowed for pure bodyweight/floor/wall drills)
        prop_cards = normalize_props_library(brain.props_library_json, is_calkith=is_calkith_ch)
        props_by_key = {p["prop_key"]: p for p in prop_cards}
        active_prop_keys = [p["prop_key"] for p in prop_cards if p.get("is_active", True)]
        raw_props = sc_raw.get("props_in_scene")
        if raw_props is None:
            props_in_scene: list[str] = []
            if prop_cards:
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="props_in_scene",
                    invalid_value=None,
                    allowed_values=active_prop_keys,
                    message=f"Scene {scene_num} is missing required `props_in_scene` (use [] for pure bodyweight drills).",
                )
        elif isinstance(raw_props, list):
            props_in_scene = [str(pk).strip().lower() for pk in raw_props if str(pk).strip()]
        else:
            props_in_scene = []
            _add_issue(
                scope="scene",
                scene_number=scene_num,
                field_name="props_in_scene",
                invalid_value=raw_props,
                allowed_values=active_prop_keys,
                message=f"Scene {scene_num} `props_in_scene` must be an array of prop_key strings.",
            )
        if len(props_in_scene) > 2:
            warnings.append(f"Scene {scene_num} selects {len(props_in_scene)} props; recommend max 2 props per scene.")
        for pk in props_in_scene:
            pc = props_by_key.get(pk)
            if not pc:
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="props_in_scene",
                    invalid_value=props_in_scene,
                    allowed_values=active_prop_keys,
                    message=f"Scene {scene_num} references unknown prop '{pk}'.",
                )
            elif not pc.get("is_active", True):
                _add_issue(
                    scope="scene",
                    scene_number=scene_num,
                    field_name="props_in_scene",
                    invalid_value=props_in_scene,
                    allowed_values=active_prop_keys,
                    message=f"Scene {scene_num} references inactive prop '{pk}'.",
                )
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
            if flow_model_spec.get("mode") == "per_sec":
                # Recompute exact per-second Omni 1.2 pricing truthfully from target_duration_sec
                scene_credits = estimate_flow_scene_credits(target_sec, budget)
            else:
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
            "scene_environment": scene_environment,
            "subject_action": subject_action,
            "hook_placement": hook_placement,
            "content_focus": content_focus,
            "voice_tone": voice_tone_key if "voice_tone_key" in locals() else voice_tone,
            "voice_tone_note": voice_tone,
            "pause_after_sec": pause_after_sec,
            "emphasis_words": emphasis_words,
            "visual_mark": visual_mark,
            "bone_pain_zone": bone_pain_zone,
            "pain_highlight_style": pain_highlight_style,
            "muscle_highlight_color": muscle_highlight_color,
            "caption_color_role": caption_color_role,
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
        "flow_model": flow_model,
        "flow_model_label": flow_model_spec["label"],
        "flow_billing_mode": flow_model_spec["mode"],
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

    # Top-level Music Direction (reuse_library vs generate_custom for Google Flow Music)
    raw_md = raw.get("music_direction") if isinstance(raw.get("music_direction"), dict) else {}
    md_strategy = str(raw_md.get("strategy") or "reuse_library").strip().lower()
    if md_strategy not in ("reuse_library", "generate_custom"):
        md_strategy = "reuse_library"
    valid_presets = (
        "hook_to_payoff_arc",
        "subtle_focus_bed",
        "sudden_elevation_swell",
        "calkith_hook_fix_bed",
        "calkith_mobility_flow",
        "calkith_motivation_drive",
        "calkith_hook_impact_stinger",
        "calkith_breakthrough_swell",
    )
    md_preset = str(raw_md.get("recommended_library_preset") or "calkith_hook_fix_bed").strip().lower()
    if md_preset not in valid_presets:
        md_preset = "calkith_hook_fix_bed"
    md_custom_prompt = str(raw_md.get("custom_flow_music_prompt") or "").strip()
    if not md_custom_prompt:
        md_custom_prompt = (
            f"Zero-vocal minimalist instrumental track (~{resolved_target_total_sec}s, 106 BPM). "
            "Sharp percussive hit at 0–2s to stop scrollers, clean drop into subtle muted low-volume bass and soft snap bed "
            "during form cues, brief 0.5s silence drop before the corrected rep, crisp 1s riser into a bright confident "
            "rhythmic swell for the final payoff. Strictly instrumental, no vocals, no speech."
        )
    if md_strategy == "generate_custom" and not str(raw_md.get("custom_flow_music_prompt") or "").strip():
        warnings.append("`music_direction.strategy` is 'generate_custom' but no custom prompt was provided — generated a ready-to-paste default.")
    md_notes = str(raw_md.get("elevation_timestamp_notes") or "").strip()
    music_direction = {
        "strategy": md_strategy,
        "recommended_library_preset": md_preset,
        "custom_flow_music_prompt": md_custom_prompt,
        "elevation_timestamp_notes": md_notes or "0–2s hook hit • middle subtle bed • brief mute drop before fix • final payoff swell",
    }

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "validation_issues": validation_issues,
        "concept": concept,
        "full_script": full_script,
        "scenes": normalized_scenes,
        "thumbnail_prompt": thumb_prompt,
        "seo": seo_json,
        "music_direction": music_direction,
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

    from app.brain_service import FLOW_MODEL_PRICING, sanitize_ai_visual_prompt

    flow_model_key = str(budget.get("flow_model") or "veo_3_1_lite").strip().lower()
    flow_model_info = FLOW_MODEL_PRICING.get(flow_model_key, FLOW_MODEL_PRICING["veo_3_1_lite"])
    if flow_model_info["mode"] == "per_sec":
        budget_formula_line = (
            f"**Active Flow Model:** `{flow_model_info['label']}` (`4s={4*flow_model_info['credits_per_sec']} cr`, "
            f"`5s={5*flow_model_info['credits_per_sec']} cr`, `6s={6*flow_model_info['credits_per_sec']} cr`, "
            f"`8s={8*flow_model_info['credits_per_sec']} cr`; **NEVER exceed 10s** or rate doubles!). "
            f"**HIGH-QUALITY HYBRID RULE:** Use 2–3 tight `4s–6s` `google_flow` motion clips ONLY where body movement matters, "
            f"and use `0`-credit `still_diagram_card` (or ChatGPT monochrome still keyframes) for `X vs ✓` comparisons, hold checks, and CTA cards "
            f"so total stays <= **{budget.get('max_flow_credits', 48)} credits**."
        )
    else:
        budget_formula_line = (
            f"**Active Flow Model:** `{flow_model_info['label']}` (each `google_flow` clip = {budget.get('credits_per_flow_clip', 10)} credits; "
            f"`local_meme_or_stock` or `still_diagram_card` = 0 credits). Keep total Flow credits <= **{budget.get('max_flow_credits', 48)}**."
        )

    safe_char_lock = sanitize_ai_visual_prompt(str(char0.get("identity_lock") or ""), append_negatives=False)
    safe_env_anchor = sanitize_ai_visual_prompt(
        str(vkit.get("environment_anchor") or (vkit.get("environments") or ["Minimalist warm paper studio floor line"])[0]),
        append_negatives=False,
    )

    prompt = f"""You are the **MAIN DIRECTOR** for **{channel_name}** ({project.format}, EXACT target runtime: **{target_total_sec} seconds total**).
Direct every scene below with crisp, authoritative cinematic, biomechanical, emotional, environmental, and audio/music precision — strictly inside the active Channel Brain rules.

### 1. Channel Standards, Brain Identity & Budget Guardrails
- **Channel Name & Format:** {channel_name} ({project.format}) | **Target Runtime:** **{target_total_sec}s total** (sum of `target_duration_sec` MUST equal ~{target_total_sec}s ±2s).
- **Audience & Promise:** {bible.get('audience', '')} | {bible.get('promise', '')}
- **Content Pillars:** {', '.join(bible.get('content_pillars') or []) or 'Actionable movement fixes with clear form contrast'}
- **Tone & Cadence:** {bible.get('tone', '')} | {bible.get('delivery_style', '')} | {audio_prof.get('accent_cadence_note', '')}
- **Environment Anchor:** {safe_env_anchor}
- **Character Identity Lock (ZERO color accents, plain English only):** {safe_char_lock}
- **Approved Visual Kit Refs Attached:** {ref_summary}
{('- **Active Researched Patterns:** ' + saved_research + chr(10)) if saved_research else ''}- **Never Does:** {'; '.join(bible.get('never_does') or [])}
- **Scene & Flow Budget:** {budget.get('min_scenes', 4)}–{budget.get('max_scenes', 6)} scenes total. {budget_formula_line} Thumbnail engine: `{budget.get('thumbnail_engine', 'chatgpt')}` (0 Flow credits).

### 2. Director Pillars (REQUIRED on Every Scene)
1. **Hook, Script, Cues & Narration Timing:** 0–2s mute-proof visual hook + sharp spoken hook. Use `"reps"` naturally (never bloated jargon). Fit every `narration_line` to `target_duration_sec` for Kokoro (`{audio_prof.get('voice_id', voice.get('voice_id', 'am_onyx'))}` @ `{audio_prof.get('base_speed', 0.98)}x`) at `2.3–2.5 wps` + `0.35s` breath buffer (`ELEVATE` ~2.55 w/s, `NORMAL` ~2.4 w/s, `SLOW_TEACH` ~2.15 w/s).
2. **Strict 9-Field Plain-English Biomechanics (no vague clinical terms alone):** `exercise_name`, `body_orientation`, `head_and_neck_placement`, `arms_and_hands_placement`, `legs_and_feet_placement`, `glued_contact_points`, `forbidden_movements`, `start_motion_end`, and `sketch_art_cue` (ONE clean monochrome visual cue per scene).
3. **Cinematic 3D Orbital Camera (ALL 4 fields REQUIRED; hard cap <= 90° per clip):**
   - `camera_start_angle` & `camera_end_angle`: `front_center` | `front_left_45` | `front_right_45` | `side_profile_left` | `side_profile_right` | `back_left_45` | `back_right_45` | `back_view` | `low_angle_up` | `high_angle_down` | `overhead_top_down` | `ground_floor_level` | `tight_joint_closeup` | `split_comparison`
   - `camera_movement`: `locked_static` | `slow_push_in` | `smooth_pull_back` | `smooth_orbit_left_45` | `smooth_orbit_right_45` | `smooth_orbit_left_90` | `smooth_orbit_right_90` | `smooth_arc_top_to_down_45` | `smooth_arc_top_to_down_90` | `smooth_arc_bottom_to_top_45` | `smooth_arc_bottom_to_top_90` | `smooth_diagonal_orbit_up_right` | `smooth_diagonal_orbit_up_left` | `smooth_diagonal_orbit_down_right` | `smooth_diagonal_orbit_down_left` | `gentle_vertical_pan` | `crane_up` | `crane_down` | `subtle_horizontal_track`
   - `camera_speed`: `very_slow_steady` | `smooth_cinematic`
   - Use smooth 45°–90° gimbal orbits where two planes teach better; use `locked_static` or `slow_push_in` on precision alignment checks.
4. **Bounded Micro-Environment (`scene_environment`) & Props (`props_in_scene`):**
   - Select ONE clean `scene_environment` strictly WITHIN the channel's aesthetic (e.g., bare warm sketchbook floor line, simple charcoal floor mat, minimal vertical wall line, or clean doorway frame when using `concrete_house_slab`). Never break the channel's visual style.
   - Default `props_in_scene` to `[]` for pure bodyweight drills; pick approved props ONLY when biomechanics require them.
5. **Subject Emotion & Clean Secondary Drawing:**
   - `emotion_state` + `emotion_intensity` (`subtle` | `moderate` | `intense`). On active/floor exercise scenes, emotion shows on the **FACE ONLY** (never lifts head or breaks posture).
   - `secondary_subject`: `none` | `ghosted_pose_comparison` | `minimal_anatomy_diagram` | `clean_sketch_figure` | `progression_inset` (minimal fine-graphite line art ONLY, zero ugly/distorted extra faces).
6. **Audio, Voice Tone & Google Flow Music Direction:**
   - Per scene `voice_tone` (EXACT 6 enums — pick based on scene role, plus optional `pause_after_sec` `0.18–0.50` and `emphasis_words` with 1–2 key spoken words):
     * `HOOK_PUNCH` (+1.5 dB, crisp opening hook)
     * `EMPATHETIC_MISTAKE` (-1.5 dB, calm warning / bone-pain callout)
     * `MIDDLE_EXPLAIN` (0.0 dB, steady conversational middle section)
     * `SLOW_TEACH` (-2.5 dB, reduced unhurried form cues)
     * `BREAKTHROUGH_LIFT` (+1.0 dB, clear confident lift before close)
     * `WARM_CLOSE` (-1.5 dB, relaxed ending tail)
   - Per scene `music_cue` (`SUDDEN_HIT` | `SUBTLE_BED` | `MUTE_DROP` | `ELEVATE_SWELL`), plus `pacing_mode` & `music_envelope`.
   - Per scene visual cues (optional mute-proof highlights): `visual_mark` (`none` | `x_wrong` | `check_correct` | `x_vs_check`), `bone_pain_zone` (short joint/bone name or `null`, e.g. `"lower cervical spine"` — separate from working muscles), `pain_highlight_style` (`none` | `red_joint_ring` | `red_pinch_lines`), `muscle_highlight_color` (`amber_tension` | `none`), `caption_color_role` (`neutral` | `mistake_pain` | `correct_fix` | `muscle_focus`).
   - Top-level `music_direction`: `strategy` (`"reuse_library"` default — prefer saved reusable tracks for consistent brand sound & tight FFmpeg beat sync | `"generate_custom"` only for a one-off mood), `recommended_library_preset` (`"calkith_hook_fix_bed"` | `"calkith_mobility_flow"` | `"calkith_motivation_drive"` | `"calkith_hook_impact_stinger"` | `"calkith_breakthrough_swell"`), `custom_flow_music_prompt` (ready-to-paste zero-vocal Google Flow Music prompt), and `elevation_timestamp_notes`.
7. **Plain-English Clean Output Rule:** Inside `visual_prompt`, `scene_environment`, and `custom_flow_music_prompt`, use ZERO `#HEX` color codes, ZERO pencil grade tokens (2H, 6B, HB, 4B), and ZERO border/card-frame words.
- **Allowed `character_layout_ref`:** {', '.join(VALID_LAYOUT_SLOTS)}
- **Allowed `camera_angle`:** {', '.join(angles_list)}
- **Allowed `active_muscles_11_group` (EXACT 11 snake_case keys — NEVER invent labels like `"back"` or `"legs"`):** {', '.join(f'`{m}`' for m in sorted(muscles_list))}
{(f'- **Allowed `emotion_state` (EXACT keys):** {", ".join(f"`{e}`" for e in emotion_keys)}' + chr(10)) if emotion_keys else ''}{(props_block + chr(10)) if props_block else ''}{(exclusion_block + chr(10)) if exclusion_block else ''}{validated_research_block}{('**Domain Cues:**\n' + domain_hint) if domain_hint else ''}

### 3. Thumbnail & Shorts SEO Rules
- `thumbnail_prompt`: ChatGPT image prompt (0 Flow credits) in the channel's locked monochrome white-chalk-on-black scratchboard style, 15% clear top margin for 2–3 bold headline words top-left, small tempo badge top-right, luminous white chalk ONLY on active working muscles, zero color accents, clear bottom-right duration corner.
- `seo.title`: Put searchable mistake/fix phrasing inside the FIRST 45 characters. `seo.description`: 2-sentence hook + bulleted (`- `) cues + safety note. `seo.hashtags`: 3–5 hashtags + `pinned_comment_question` or `loopable_closing_cue`.

Return STRICT JSON ONLY (no prose outside JSON):
```json
{{
  "concept": {{"title": "...", "hook": "...", "hook_placement": "Frame 1 (0.0s-2.5s) mistake contrast", "camera_continuity_plan": "Side profile into smooth 45° orbit", "angle": "...", "teaching_point": "..."}},
  "script": {{"objective": "...", "opening_hook": "...", "full_narration": "...", "closing_cta": "...", "loop_or_pinned_comment": "..."}},
  "music_direction": {{
    "strategy": "reuse_library",
    "recommended_library_preset": "hook_to_payoff_arc",
    "custom_flow_music_prompt": "Zero-vocal minimalist instrumental (~32s, 108 BPM): sharp percussive hook hit at 0-2s, clean drop into low muted bass & snap coaching bed, brief 0.5s silence drop before the fix, bright confident rhythmic swell for the final payoff. Strictly instrumental, no vocals.",
    "elevation_timestamp_notes": "0-2s hook hit -> 2-20s subtle bed -> 20s mute drop -> 21-32s elevation swell"
  }},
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
      "scene_environment": "Bare warm off-white sketchbook paper floor line with clean blank margins",
      "exercise_name": "Bodyweight Wall Push-Up",
      "body_orientation": "Strict side profile, head right, feet left, centered full-body with generous blank margins",
      "head_and_neck_placement": "Neutral spine, eyes looking calmly between hands",
      "arms_and_hands_placement": "Palms flat at shoulder height, elbows tucked gently downward",
      "legs_and_feet_placement": "Feet hip-width, heels lightly lifted, straight line from ankles to head",
      "glued_contact_points": "Palms flat against vertical wall line, toes planted firmly on floor line",
      "forbidden_movements": "NO sagging hips, NO shrugged shoulders, NO flared elbows",
      "start_motion_end": "Arms straight -> slow 2s chest lower toward wall -> crisp 1s press back",
      "sketch_art_cue": "Clean thin dashed spine alignment line from ear through hip to ankle",
      "subject_action": "Enters high wall plank and lowers slowly over 2-1-1 tempo",
      "hook_placement": "Frame 1 Hook (0.0s-2.5s)",
      "content_focus": "Immediate elbow flare vs tuck contrast",
      "voice_tone": "HOOK_PUNCH",
      "pause_after_sec": 0.40,
      "emphasis_words": ["elbow", "flare"],
      "visual_mark": "x_wrong",
      "bone_pain_zone": "anterior shoulder joint",
      "pain_highlight_style": "red_joint_ring",
      "muscle_highlight_color": "amber_tension",
      "caption_color_role": "mistake_pain",
      "music_cue": "SUDDEN_HIT",
      "cut_and_edit_plan": "Instant frame-1 freeze contrast -> hard cut + subtle zoom punch on elbow cue",
      "scene_to_scene_transition": "Hard cut directly on cue beat",
      "narrator_with_assets": "Explains over @Calkith_Sketch side_profile layout ref",
      "pacing_mode": "ELEVATE",
      "music_envelope": "SWELL",
      "emotion_state": "frustration",
      "emotion_intensity": "moderate",
      "props_in_scene": [],
      "active_muscles_11_group": ["chest_pectorals", "triceps"],
      "start_position": "High wall plank with straight arms...",
      "end_position": "Chest near wall with tucked elbows...",
      "tempo_cue": "2-1-1 TEMPO",
      "target_duration_sec": 5,
      "narration_line": "Short punchy line fitting 9-11 words cleanly.",
      "visual_prompt": "@Calkith_Sketch modest athletic sketch figure performing wall push-up on clean paper floor line..."
    }}
  ],
  "thumbnail_prompt": "Strictly monochrome white charcoal and silver chalk on matte pitch-black scratchboard paper...",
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
    from app.ai_contract import ensure_outbound_json_contract

    prompt = ensure_outbound_json_contract(prompt, "claude_production_packet")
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
    muscles_hint = ", ".join(sorted(CALKITH_MUSCLE_GROUPS))
    return (
        "Your previous Production Packet JSON failed schema validation for these exact reasons:\n"
        f"{err_lines}\n\n"
        f"Exact allowed 11 `active_muscles_11_group` keys (use ONLY these): {muscles_hint}\n"
        "Fix ALL errors above and return ONLY the corrected strict JSON object keeping every required field intact.\n"
        f"Previous output:\n{raw_output[:6000]}"
    )


def build_allowed_patch_map(validation_issues: list[dict[str, Any]]) -> dict[str, Any]:
    """Build strict allowlist of patchable `(scene_number, field_name)` and top-level packet fields.

    Scene numbers are normalized as stringified integers (e.g. '1') so JSON keys match cleanly.
    """
    scene_fields: dict[str, set[str]] = {}
    packet_fields: set[str] = set()
    for iss in validation_issues or []:
        if not isinstance(iss, dict):
            continue
        fname = str(iss.get("field_name") or "").strip()
        if not fname:
            continue
        if iss.get("scope") == "scene" and iss.get("scene_number") is not None:
            try:
                sk = str(int(iss["scene_number"]))
            except (TypeError, ValueError):
                continue
            scene_fields.setdefault(sk, set()).add(fname)
        elif iss.get("scope") == "packet":
            packet_fields.add(fname)
    return {"scenes": scene_fields, "packet": packet_fields}


def build_targeted_semantic_patch_prompt(
    packet: dict[str, Any],
    validation_issues: list[dict[str, Any]],
) -> str:
    """Build a tiny, anti-hallucination same-tab patch prompt for hard semantic errors ONLY."""
    scenes_by_num: dict[str, dict[str, Any]] = {}
    for sc in (packet.get("scenes") or []):
        if isinstance(sc, dict) and sc.get("scene_number") is not None:
            try:
                scenes_by_num[str(int(sc["scene_number"]))] = sc
            except (TypeError, ValueError):
                continue

    lines = [
        "Only these specific validation errors need fixing in your previous Production Packet JSON:",
    ]
    for iss in validation_issues:
        scope = iss.get("scope")
        fname = iss.get("field_name")
        inv = iss.get("invalid_value")
        allowed = iss.get("allowed_values") or []
        if scope == "scene" and iss.get("scene_number") is not None:
            sk = str(int(iss["scene_number"]))
            sc = scenes_by_num.get(sk, {})
            ctx = str(sc.get("exercise_name") or sc.get("content_focus") or sc.get("start_position") or "").strip()[:120]
            allowed_str = f" Allowed values: {allowed}." if allowed else ""
            lines.append(
                f"- Scene {sk} (`{fname}`), current value: {json.dumps(inv)}, pose/exercise: \"{ctx}\".{allowed_str}"
            )
        else:
            allowed_str = f" Allowed values: {allowed}." if allowed else ""
            lines.append(f"- Top-level `{fname}`, current value: {json.dumps(inv)}.{allowed_str}")

    lines.append("")
    lines.append(
        'Fix ONLY the listed fields. Return ONLY a minimal JSON object inside a fenced ```json code block '
        'using straight ASCII double quotes (`"`): '
        '`{ "scene_patches": { "<scene_num>": { "<field>": <corrected_value> } }, "packet_patches": {} }` '
        "with zero prose. Do NOT rewrite narration, visual prompts, camera angles, durations, or any unflagged field."
    )
    return "\n".join(lines)


def apply_targeted_semantic_patch(
    packet: dict[str, Any],
    patch: dict[str, Any],
    allowed_patch_map: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Strictly merge ONLY allowlisted field patches into a deep copy of `packet`.

    - Normalizes scene_number keys via str(int(k)) so JSON `"1"` matches Python `1`.
    - Enforces list[str] type for `active_muscles_11_group` and `props_in_scene`.
    - Silently drops any key outside `allowed_patch_map` (zero hallucination guarantee).
    """
    import copy

    updated = copy.deepcopy(packet)
    applied: list[str] = []
    allowed_scenes: dict[str, set[str]] = dict(allowed_patch_map.get("scenes") or {})
    allowed_packet: set[str] = set(allowed_patch_map.get("packet") or set())

    raw_scene_patches = patch.get("scene_patches") if isinstance(patch, dict) else None
    if isinstance(raw_scene_patches, dict):
        # Normalize incoming JSON keys ("1", 1, "scene_1" -> "1")
        norm_incoming: dict[str, dict[str, Any]] = {}
        for rk, rv in raw_scene_patches.items():
            if not isinstance(rv, dict):
                continue
            rk_str = str(rk).strip().lower().removeprefix("scene_").removeprefix("s").strip()
            try:
                nk = str(int(rk_str))
            except (TypeError, ValueError):
                continue
            norm_incoming[nk] = rv

        for sc in (updated.get("scenes") or []):
            if not isinstance(sc, dict) or sc.get("scene_number") is None:
                continue
            try:
                sk = str(int(sc["scene_number"]))
            except (TypeError, ValueError):
                continue
            if sk not in norm_incoming or sk not in allowed_scenes:
                continue
            field_allow = allowed_scenes[sk]
            for fk, fv in norm_incoming[sk].items():
                if fk not in field_allow:
                    continue
                if fk == "active_muscles_11_group":
                    if not isinstance(fv, list):
                        continue
                    cleaned_m = [str(m).strip() for m in fv if isinstance(m, str) and str(m).strip()]
                    if not cleaned_m:
                        continue
                    sc[fk] = cleaned_m
                    applied.append(f"Scene {sk}.{fk} → {cleaned_m}")
                elif fk == "props_in_scene":
                    if not isinstance(fv, list):
                        continue
                    cleaned_p = [str(p).strip().lower() for p in fv if isinstance(p, str) and str(p).strip()]
                    sc[fk] = cleaned_p
                    applied.append(f"Scene {sk}.{fk} → {cleaned_p}")
                else:
                    if isinstance(fv, (str, int, float, bool)) and str(fv).strip():
                        sc[fk] = fv.strip() if isinstance(fv, str) else fv
                        applied.append(f"Scene {sk}.{fk} → {sc[fk]}")

    raw_pkt_patches = patch.get("packet_patches") if isinstance(patch, dict) else None
    if isinstance(raw_pkt_patches, dict):
        for fk, fv in raw_pkt_patches.items():
            if fk not in allowed_packet:
                continue
            if fk.startswith("concept.") and isinstance(fv, str) and fv.strip():
                sub = fk.split(".", 1)[1]
                concept_d = dict(updated.get("concept") or {})
                concept_d[sub] = fv.strip()
                updated["concept"] = concept_d
                applied.append(f"{fk} updated")

    return updated, applied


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
        music_direction_json=validated["music_direction"],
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
        music_direction_json=validated["music_direction"],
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


def reverse_and_reset_gate1(
    db: Session,
    project_id: int,
    *,
    reason: str = "",
    clear_scenes: bool = True,
) -> dict[str, Any]:
    """Safely archive current ProductionPacket + ScriptVersion snapshot and reset Gate 1 to SCRIPT_DRAFT.

    Guarantees:
    - Never deletes the project or hits duplicate-project conflicts.
    - Preserves `project.title`, `channel_id`, and any attached `concept.validated_research`.
    - Archives previous packet & latest script into `packet_history_json` with status `SUPERSEDED`.
    - Never deletes reusable Channel Brain assets on disk (only removes stale draft Scene rows &
      project-local `timing.json` / cached draft TTS WAV pointers when `clear_scenes=True`).
    """
    from sqlalchemy.orm.attributes import flag_modified

    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise ValueError(f"Project #{project_id} not found.")

    pkt = get_or_build_packet_record(db, project_id)
    latest_script = (
        db.query(ScriptVersion)
        .filter_by(project_id=project_id)
        .order_by(ScriptVersion.version.desc())
        .first()
    )

    now_iso = _utcnow().isoformat()
    history = list(pkt.packet_history_json) if isinstance(pkt.packet_history_json, list) else []
    archive_entry = {
        "archive_version": len(history) + 1,
        "status": "SUPERSEDED",
        "archived_at": now_iso,
        "reason": (reason or "").strip() or "Reversed Gate 1 to restart Claude Director packet",
        "previous_project_stage": project.stage,
        "previous_gate1_approved": bool(pkt.gate1_approved),
        "concept": dict(pkt.concept or {}),
        "full_script": dict(pkt.full_script or {}),
        "scenes_json": list(pkt.scenes_json or []),
        "thumbnail_prompt": pkt.thumbnail_prompt or "",
        "seo_json": dict(pkt.seo_json or {}),
        "music_direction_json": dict(pkt.music_direction_json or {}),
        "credit_summary": dict(pkt.credit_summary or {}),
        "generator_service": pkt.generator_service or "claude",
        "script_snapshot": (
            {
                "version": latest_script.version,
                "status": latest_script.status,
                "objective": latest_script.objective,
                "hook": latest_script.hook,
                "narration": latest_script.narration,
                "cta": latest_script.cta,
            }
            if latest_script
            else None
        ),
    }
    history.append(archive_entry)

    # Preserve any validated research attached to the concept so fresh Claude prompt builds on it
    preserved_concept: dict[str, Any] = {"title": project.title}
    if isinstance(pkt.concept, dict) and pkt.concept.get("validated_research"):
        preserved_concept["validated_research"] = pkt.concept["validated_research"]

    cleared_scenes_count = 0
    cleared_timing_file = False
    cleared_tts_cache_files = 0
    if clear_scenes:
        old_scenes = db.query(Scene).filter_by(project_id=project_id).all()
        cleared_scenes_count = len(old_scenes)
        for sc in old_scenes:
            db.delete(sc)

        # Clear project-local timing.json & cached draft audio pointers (never touch Channel Brain assets!)
        proj_dir = settings.data_dir / "projects" / str(project_id)
        for timing_cand in (proj_dir / "audio" / "timing.json", proj_dir / "timing.json"):
            if timing_cand.exists():
                timing_cand.unlink(missing_ok=True)
                cleared_timing_file = True
        audio_dir = proj_dir / "audio"
        if audio_dir.exists():
            for wav_p in audio_dir.glob("scene_*.wav"):
                wav_p.unlink(missing_ok=True)
                cleared_tts_cache_files += 1
        edit = db.query(EditingProject).filter_by(project_id=project_id).first()
        if edit and isinstance(edit.timeline, dict):
            tl = dict(edit.timeline)
            tl.pop("timing_json_path", None)
            tl.pop("voiceover_path", None)
            tl.pop("audio_first_summary", None)
            edit.timeline = tl
            flag_modified(edit, "timeline")

    # Reset Gate 1 + Gate 2 flags cleanly while preserving history & validated research
    pkt.status = "DRAFT"
    pkt.concept = preserved_concept
    pkt.full_script = {}
    pkt.scenes_json = []
    pkt.music_direction_json = {}
    pkt.credit_summary = {}
    pkt.timing_validation = {}
    pkt.raw_json = ""
    pkt.repaired_once = False
    pkt.gate1_approved = False
    pkt.gate1_safety_checked = False
    pkt.gate1_notes = ""
    pkt.gate1_approved_at = None
    pkt.gate2_approved = False
    pkt.gate2_follow_along_checked = False
    pkt.gate2_notes = ""
    pkt.gate2_approved_at = None
    pkt.packet_history_json = history
    flag_modified(pkt, "packet_history_json")
    flag_modified(pkt, "concept")

    if latest_script:
        latest_script.status = "SUPERSEDED"
        latest_script.safety_checked = False

    prev_stage = project.stage
    project.stage = "SCRIPT_DRAFT"
    from app.timing import record_stage_change

    if prev_stage != "SCRIPT_DRAFT":
        record_stage_change(db, project, old_stage=prev_stage, new_stage="SCRIPT_DRAFT")

    db.add(
        AgentLog(
            project_id=project_id,
            level="INFO",
            adapter="gate1_reset",
            message=(
                f"Reversed Gate 1 & archived Packet v{archive_entry['archive_version']} (SUPERSEDED). "
                f"Stage: {prev_stage} → SCRIPT_DRAFT. Cleared scenes={cleared_scenes_count}, "
                f"timing_removed={cleared_timing_file}, tts_wavs_removed={cleared_tts_cache_files}. "
                f"Reason: {archive_entry['reason']}"
            ),
        )
    )
    db.commit()
    db.refresh(pkt)
    return {
        "reversed": True,
        "project_id": project_id,
        "previous_stage": prev_stage,
        "new_stage": project.stage,
        "archive_version": archive_entry["archive_version"],
        "cleared_scenes_count": cleared_scenes_count,
        "cleared_timing_file": cleared_timing_file,
        "cleared_tts_cache_files": cleared_tts_cache_files,
        "preserved_validated_research": bool(preserved_concept.get("validated_research")),
    }
