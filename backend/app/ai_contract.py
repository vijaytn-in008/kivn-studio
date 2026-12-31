"""Shared outbound & inbound JSON contract layer for Gemini, ChatGPT, and Claude.

Pure stdlib helpers (zero API keys, zero DB coupling):
- `ensure_outbound_json_contract(prompt, stage_key)`: guarantees every structured prompt
  (including custom prompts and fallback routes) ends with an explicit strict JSON contract.
- `validate_inbound_json_contract(raw_text, stage_key)`: extracts the last balanced
  non-placeholder JSON object and classifies NO_JSON / INVALID_JSON / PLACEHOLDER_ECHO /
  MISSING_KEYS cleanly.
- `build_in_chat_json_repair_prompt(stage_key, validation_result)`: generates a concise
  single-shot follow-up message to send in the same open browser tab.
"""
from __future__ import annotations

import json
import re
from typing import Any

STAGE_JSON_CONTRACTS: dict[str, dict[str, Any]] = {
    "gemini_discovery": {
        "label": "Gemini Stage 1 Competitor Discovery",
        "required_keys": ["adaptable_takeaways", "candidate_topics"],
        "required_any_of": [("outliers", "competitor_teardowns")],
        "expected_types": {
            "outliers": list,
            "competitor_teardowns": list,
            "adaptable_takeaways": list,
            "candidate_topics": list,
        },
        "schema_snippet": (
            '{\n'
            '  "research_stage": "gemini_discovery",\n'
            '  "outliers": [{ "title": "...", "topic_exercise": "...", "hook_0_2s": {}, "camera_plan_orbital": [], "elevated_music_arc": "..." }],\n'
            '  "adaptable_takeaways": [{ "id": "tk_1", "text": "...", "tag": "adapt_recommended", "rationale": "..." }],\n'
            '  "candidate_topics": [{ "title": "...", "topic_exercise": "...", "hook_visual": "...", "hook_spoken": "...", "orbital_camera_plan": "...", "elevated_music_arc": "..." }]\n'
            '}'
        ),
    },
    "chatgpt_validation": {
        "label": "ChatGPT Stage 2 Brand & Feasibility Validation",
        "required_keys": ["validated_patterns", "validated_topics"],
        "required_any_of": [],
        "expected_types": {
            "validated_patterns": list,
            "validated_topics": list,
        },
        "schema_snippet": (
            '{\n'
            '  "research_stage": "chatgpt_validated",\n'
            '  "validated_patterns": [{ "id": "vp_1", "text": "...", "retention_score": 8, "flow_render_feasibility": "high", "verdict": "APPROVE", "reason": "..." }],\n'
            '  "validated_topics": [{ "title": "...", "topic_exercise": "...", "retention_score": 8, "flow_render_feasibility": "high", "verdict": "APPROVE", "hook_visual": "...", "hook_spoken": "...", "camera_plan": [], "elevated_music_arc": "..." }]\n'
            '}'
        ),
    },
    "claude_production_packet": {
        "label": "Claude Main Director Production Packet",
        "required_keys": ["concept", "scenes", "thumbnail_prompt", "seo"],
        "required_any_of": [],
        "expected_types": {
            "concept": dict,
            "scenes": list,
            "thumbnail_prompt": str,
            "seo": dict,
        },
        "non_empty_list_keys": ["scenes"],
        "schema_snippet": (
            '{\n'
            '  "concept": { "title": "...", "hook": "...", "angle": "..." },\n'
            '  "script": { "objective": "...", "opening_hook": "...", "full_narration": "...", "closing_cta": "..." },\n'
            '  "scenes": [{ "scene_number": 1, "source_type": "google_flow", "target_duration_sec": 5, "narration_line": "...", "visual_prompt": "..." }],\n'
            '  "thumbnail_prompt": "...",\n'
            '  "seo": { "title": "...", "description": "...", "hashtags": [], "tags": [] }\n'
            '}'
        ),
    },
    "creative_director_ideas": {
        "label": "Creative Director Ideas Batch",
        "required_keys": ["concepts"],
        "required_any_of": [],
        "expected_types": {
            "concepts": list,
        },
        "non_empty_list_keys": ["concepts"],
        "schema_snippet": (
            '{\n'
            '  "recommended_title": "...",\n'
            '  "recommendation_reason": "...",\n'
            '  "concepts": [{ "title": "...", "audience_problem": "...", "hook": "...", "format": "short", "scores": {} }]\n'
            '}'
        ),
    },
    "seo_package": {
        "label": "Publishing SEO & Thumbnail Package",
        "required_keys": ["title", "description", "tags", "thumbnail_prompt"],
        "required_any_of": [],
        "expected_types": {
            "title": str,
            "description": str,
            "tags": list,
            "thumbnail_prompt": str,
        },
        "schema_snippet": (
            '{\n'
            '  "title": "...",\n'
            '  "description": "...",\n'
            '  "tags": ["..."],\n'
            '  "playlist": "...",\n'
            '  "thumbnail_concept": "...",\n'
            '  "thumbnail_prompt": "..."\n'
            '}'
        ),
    },
}

_JSON_INSTRUCTION_HINTS = (
    "strict json",
    "strict valid json",
    "only valid json",
    "only raw valid json",
    "return only json",
    "mandatory strict valid json",
    "no prose outside",
    "no conversational prose",
)

_PLACEHOLDER_LEAF_VALUES = frozenset(
    {"...", "string", "<string>", "your value here", "todo", "tbd"}
)


def _iter_leaf_strings(obj: Any) -> list[str]:
    leaves: list[str] = []
    if isinstance(obj, str):
        leaves.append(obj.strip().lower())
    elif isinstance(obj, dict):
        for v in obj.values():
            leaves.extend(_iter_leaf_strings(v))
    elif isinstance(obj, list):
        for item in obj:
            leaves.extend(_iter_leaf_strings(item))
    return leaves


def looks_like_placeholder_template(text: str) -> bool:
    """Reject raw prompt schema examples or echoed user prompt bubbles."""
    t = (text or "").strip()
    if not t:
        return True
    if '"objective": "..."' in t and '"hook": "..."' in t:
        return True
    if '"concepts"' in t and '"recommended_title": "..."' in t:
        return True
    if t.startswith("You are the ") or t.startswith("Role: Research Agent") or t.startswith("You said:\n"):
        return True
    if "### STRICT RULES" in t and '"body_markdown": "Readable full script' in t:
        return True
    return False


def _looks_like_placeholder_dict(obj: dict[str, Any]) -> bool:
    """Detect JSON objects that echo schema placeholders like literal 'string' or '...'."""
    leaves = _iter_leaf_strings(obj)
    if not leaves:
        return False
    exact_placeholders = sum(1 for lv in leaves if lv in _PLACEHOLDER_LEAF_VALUES)
    if exact_placeholders == len(leaves):
        return True
    string_literals = sum(1 for lv in leaves if lv == "string")
    if string_literals >= 2 and (string_literals / max(1, len(leaves))) >= 0.4:
        return True
    if exact_placeholders >= 3 and (exact_placeholders / max(1, len(leaves))) >= 0.5:
        return True
    return False


_SMART_QUOTE_TRANS = str.maketrans(
    {
        "\u201c": '"',  # “
        "\u201d": '"',  # ”
        "\u201e": '"',  # „
        "\u201f": '"',  # ‟
        "\u2018": "'",  # ‘
        "\u2019": "'",  # ’
    }
)


def normalize_json_quotes(text: str) -> str:
    """Replace typographic curly quotes emitted by web chat UIs with straight ASCII quotes."""
    return (text or "").translate(_SMART_QUOTE_TRANS)


def _scan_balanced_json_candidates(blob: str) -> list[tuple[str, dict[str, Any]]]:
    """Return list of (raw_json_str, parsed_dict) for every valid balanced top-level JSON object."""
    if not blob or "{" not in blob:
        return []
    blob = normalize_json_quotes(blob)
    found: list[tuple[str, dict[str, Any]]] = []
    n = len(blob)
    i = 0
    while i < n:
        if blob[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        j = i
        while j < n:
            ch = blob[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = blob[i : j + 1].strip()
                        if len(cand) >= 2:
                            try:
                                parsed = json.loads(cand)
                                if isinstance(parsed, dict) and parsed:
                                    found.append((cand, parsed))
                            except json.JSONDecodeError:
                                pass
                        i = j
                        break
            j += 1
        i += 1
    return found


def extract_last_non_placeholder_json(blob: str) -> str:
    """Scan text for balanced top-level JSON objects, skipping prompt/schema templates."""
    candidates = [
        raw
        for raw, parsed in _scan_balanced_json_candidates(blob)
        if len(raw) >= 40
        and not looks_like_placeholder_template(raw)
        and not _looks_like_placeholder_dict(parsed)
    ]
    return candidates[-1] if candidates else ""


def _contract_required_label(contract: dict[str, Any]) -> str:
    parts = [f'"{k}"' for k in (contract.get("required_keys") or [])]
    for group in (contract.get("required_any_of") or []):
        parts.append(" or ".join(f'"{k}"' for k in group))
    return ", ".join(parts)


def ensure_outbound_json_contract(prompt: str, stage_key: str) -> str:
    """Append a strict JSON output contract block if prompt lacks JSON-only instructions or keys."""
    contract = STAGE_JSON_CONTRACTS.get(stage_key)
    base = (prompt or "").strip()
    if not contract:
        return base

    low = base.lower()
    has_json_rule = any(tok in low for tok in _JSON_INSTRUCTION_HINTS)

    req_keys: list[str] = list(contract.get("required_keys") or [])
    req_any_of: list[tuple[str, ...]] = list(contract.get("required_any_of") or [])

    missing_keys = [k for k in req_keys if f'"{k.lower()}"' not in low and f"`{k.lower()}`" not in low]
    for group in req_any_of:
        if not any(f'"{k.lower()}"' in low or f"`{k.lower()}`" in low for k in group):
            missing_keys.append(" | ".join(group))

    if has_json_rule and not missing_keys:
        return base

    req_label = _contract_required_label(contract)
    snippet = str(contract.get("schema_snippet") or "{}").strip()
    contract_block = (
        "\n\n### MANDATORY STRICT VALID JSON OUTPUT CONTRACT\n"
        "- Return ONLY raw valid JSON starting with `{` and ending with `}`.\n"
        "- Do NOT write conversational prose, explanations, or markdown commentary before or after the JSON.\n"
        f"- Required top-level keys: {req_label}.\n"
        "- Minimal required JSON structure:\n"
        f"```json\n{snippet}\n```"
    )
    return f"{base}{contract_block}"


def validate_inbound_json_contract(raw_text: str, stage_key: str) -> dict[str, Any]:
    """Validate an AI response against `stage_key`'s contract with explicit error classification."""
    contract = STAGE_JSON_CONTRACTS.get(stage_key)
    if not contract:
        raise ValueError(f"Unknown AI stage contract '{stage_key}'.")

    text = normalize_json_quotes((raw_text or "").strip())
    if not text:
        return {
            "ok": False,
            "parsed": None,
            "error_code": "NO_JSON",
            "missing_keys": [],
            "detail": f"Empty response; expected strict valid JSON for {contract['label']}.",
        }

    # Gather all valid balanced dicts first so real JSON wrapped in echoed text still works
    all_cands = _scan_balanced_json_candidates(text)
    non_placeholder_cands = [
        (raw, parsed)
        for raw, parsed in all_cands
        if not looks_like_placeholder_template(raw) and not _looks_like_placeholder_dict(parsed)
    ]

    if not non_placeholder_cands:
        if all_cands or looks_like_placeholder_template(text):
            # Distinguish pure prose (no JSON braces) from echoed prompt/placeholder JSON
            if all_cands or re.search(r'"[a-z_]+":\s*"(?:\.\.\.|string)"', text, re.IGNORECASE):
                return {
                    "ok": False,
                    "parsed": None,
                    "error_code": "PLACEHOLDER_ECHO",
                    "missing_keys": [],
                    "detail": "Response echoed the schema/placeholder template instead of real populated JSON.",
                }
        if "{" in text or "```json" in text.lower():
            return {
                "ok": False,
                "parsed": None,
                "error_code": "INVALID_JSON",
                "missing_keys": [],
                "detail": "Response contains malformed or truncated JSON (could not parse a complete object).",
            }
        return {
            "ok": False,
            "parsed": None,
            "error_code": "NO_JSON",
            "missing_keys": [],
            "detail": "Response returned plain prose with no JSON object.",
        }

    # Prefer the last valid non-placeholder dict that matches the contract; otherwise inspect the last one
    def _check_obj(obj: dict[str, Any]) -> tuple[list[str], list[str]]:
        missing: list[str] = []
        type_issues: list[str] = []
        expected_types: dict[str, type] = dict(contract.get("expected_types") or {})
        non_empty_lists = set(contract.get("non_empty_list_keys") or [])

        for k in contract.get("required_keys") or []:
            if k not in obj or obj[k] is None:
                missing.append(k)
                continue
            exp_t = expected_types.get(k)
            if exp_t and not isinstance(obj[k], exp_t):
                type_issues.append(f"{k} (expected {exp_t.__name__})")
            elif k in non_empty_lists and isinstance(obj[k], list) and len(obj[k]) == 0:
                missing.append(f"{k} (empty)")

        for group in contract.get("required_any_of") or []:
            present = [k for k in group if k in obj and obj[k] is not None]
            if not present:
                missing.append("|".join(group))
                continue
            if not any(
                (not expected_types.get(k)) or isinstance(obj[k], expected_types[k])
                for k in present
            ):
                type_issues.append(f"{'|'.join(group)} (expected list)")
        return missing, type_issues

    # If multiple non-placeholder objects exist (e.g. a small nested note + main payload), pick the last complete one
    for _raw, candidate in reversed(non_placeholder_cands):
        miss, bad_t = _check_obj(candidate)
        if not miss and not bad_t:
            return {
                "ok": True,
                "parsed": candidate,
                "error_code": None,
                "missing_keys": [],
                "detail": "Valid JSON matching contract.",
            }

    _raw, last_obj = non_placeholder_cands[-1]
    missing, type_issues = _check_obj(last_obj)
    all_missing = missing + type_issues
    detail_parts: list[str] = []
    if missing:
        detail_parts.append(f"missing required key(s): {', '.join(missing)}")
    if type_issues:
        detail_parts.append(f"invalid type for: {', '.join(type_issues)}")
    return {
        "ok": False,
        "parsed": last_obj,
        "error_code": "MISSING_KEYS",
        "missing_keys": all_missing,
        "detail": f"JSON parsed, but {'; '.join(detail_parts)}.",
    }


def build_in_chat_json_repair_prompt(stage_key: str, validation_result: dict[str, Any]) -> str:
    """Build a short, direct follow-up message for the SAME active chat tab (max 1 retry)."""
    contract = STAGE_JSON_CONTRACTS.get(stage_key) or {}
    err_code = str(validation_result.get("error_code") or "INVALID_JSON")
    missing = list(validation_result.get("missing_keys") or [])
    req_label = _contract_required_label(contract) if contract else ""

    if err_code == "NO_JSON":
        issue_line = "Your previous reply returned prose instead of JSON."
    elif err_code == "PLACEHOLDER_ECHO":
        issue_line = "Your previous reply echoed placeholder template values instead of real populated data."
    elif err_code == "MISSING_KEYS" and missing:
        issue_line = f"Your previous JSON was missing required key(s): {', '.join(str(k) for k in missing)}."
    else:
        issue_line = "Your previous reply contained broken or truncated JSON."

    keys_line = f" Required top-level keys: {req_label}." if req_label else ""
    return (
        f"{issue_line}{keys_line} "
        "Re-send your COMPLETE answer as ONLY raw valid JSON starting with { and ending with }. "
        "Zero markdown chatter, zero explanation, zero placeholders."
    )


def normalize_gemini_discovery_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    """Preserve Stage 1 Gemini outputs cleanly whether keyed by `outliers` or `competitor_teardowns`."""
    out = dict(parsed or {})
    teardowns = out.get("competitor_teardowns")
    outliers = out.get("outliers")
    if isinstance(teardowns, list) and teardowns and not (isinstance(outliers, list) and outliers):
        # Preserve original `competitor_teardowns` untouched and mirror list metadata cleanly without losing entries
        out["competitor_teardowns"] = list(teardowns)
    return out
