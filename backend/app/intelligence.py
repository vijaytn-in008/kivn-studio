"""Shared prompt builders and calisthenics safety heuristics for Prompt 2.

Zero API keys: these prompts are either submitted via the authenticated browser
adapters (ChatGPT / Gemini / Claude) or copied directly into your web subscription.
"""
from __future__ import annotations

import re
from typing import Any


RISKY_CLAIM_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bcure[sd]?\b|\bheal[sd]?\b|\btreat[sd]?\b|\bguarantee[sd]?\b", "Possible medical or guaranteed-outcome claim detected."),
    (r"\bno pain,? no gain\b|\bpush through (?:sharp )?pain\b", "Unsafe fitness messaging encouraging training through pain."),
    (r"\b100%\s+(?:safe|guaranteed|results)\b", "Absolute claim detected — qualify clearly for beginners."),
    (r"\b(?:instant|overnight|in 24 hours)\b", "Misleading timeframe claim detected."),
    (r"\bfix(?:es)?\s+(?:your\s+)?(?:herniated|torn|fracture|arthritis|injury)\b", "Medical injury claim — requires qualified disclaimer or removal."),
    (r"\b(?:90|95|99)%\s+of\s+(?:beginners|people)\b", "Unverified statistic pattern detected — verify source or soften wording."),
)

FORM_CUE_KEYWORDS = (
    "push-up", "pushup", "pull-up", "pullup", "squat", "plank", "lunge",
    "dip", "wrist", "shoulder", "elbow", "spine", "lower back", "knee", "neck",
    "core", "scapula", "glute", "hinge", "burpee", "hollow", "handstand",
)


def scan_script_safety(text: str, niche: str = "") -> dict[str, Any]:
    """Flag potentially misleading, unverified, or unsafe claims for human review."""
    lower = (text or "").lower()
    flags: list[dict[str, str]] = []
    for pattern, reason in RISKY_CLAIM_PATTERNS:
        match = re.search(pattern, lower)
        if match:
            flags.append(
                {
                    "severity": "warning",
                    "type": "claim_or_safety_flag",
                    "matched": match.group(0),
                    "message": reason,
                }
            )

    contains_exercise_cues = any(kw in lower for kw in FORM_CUE_KEYWORDS)
    is_fitness_niche = any(k in niche.lower() for k in ("calisthenics", "fitness", "workout", "exercise"))
    requires_form_verification = contains_exercise_cues or is_fitness_niche

    if requires_form_verification:
        flags.append(
            {
                "severity": "required_check",
                "type": "exercise_form_verification",
                "matched": "calisthenics/movement instructions",
                "message": (
                    "AI-generated exercise instructions are NOT authoritative. "
                    "Verify form cues against trusted references and confirm safety checkbox before approving."
                ),
            }
        )

    return {
        "flags": flags,
        "requires_form_verification": requires_form_verification,
        "risk_count": sum(1 for f in flags if f["severity"] == "warning"),
    }


def summarize_output(raw_text: str) -> dict[str, Any]:
    """Produce a concise plain-English summary card from JSON or Markdown AI output."""
    import json

    raw = (raw_text or "").strip()
    if not raw:
        return {"headline": "Empty output", "bullets": [], "verdict": None}

    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    candidate = fence.group(1) if fence else (raw if raw.startswith("{") else "")
    if candidate:
        try:
            data = json.loads(candidate)
            bullets: list[str] = []
            if data.get("recommended_title"):
                bullets.append(f"Recommended: {data['recommended_title']}")
            if isinstance(data.get("concepts"), list):
                bullets.append(f"{len(data['concepts'])} video concept(s) parsed")
            if data.get("hook"):
                bullets.append(f"Hook: {str(data['hook'])[:140]}")
            if isinstance(data.get("scenes"), list):
                total_d = sum(float(s.get("duration_sec") or 0) for s in data["scenes"] if isinstance(s, dict))
                bullets.append(f"{len(data['scenes'])} scene(s) (~{total_d:.0f}s)")
            if isinstance(data.get("strengths"), list) and data["strengths"]:
                bullets.append(f"Strength: {str(data['strengths'][0])[:140]}")
            if isinstance(data.get("safety_concerns"), list) and data["safety_concerns"]:
                bullets.append(f"Safety note: {str(data['safety_concerns'][0])[:140]}")
            return {
                "headline": data.get("verdict") or data.get("objective") or data.get("title") or "Structured Output Summary",
                "bullets": bullets[:6],
                "verdict": data.get("verdict"),
            }
        except Exception:  # noqa: BLE001
            pass

    lines = [ln.strip(" -#*") for ln in raw.splitlines() if ln.strip()]
    return {
        "headline": (lines[0][:120] if lines else "Summary"),
        "bullets": [ln[:140] for ln in lines[1:5]],
        "verdict": None,
    }


def build_creative_director_prompt(
    *,
    channel_name: str,
    niche: str,
    research_records: list[dict[str, Any]],
    video_format: str = "short",
    target_duration_sec: int = 45,
    concept_count: int = 4,
) -> str:
    research_block = "\n\n".join(
        f"- **Topic:** {r.get('topic','')}\n"
        f"  - Source: {r.get('source_url') or 'user research'} ({r.get('researched_at','')})\n"
        f"  - Summary: {r.get('summary','')}\n"
        f"  - Findings: {r.get('findings',{})}"
        for r in research_records
    ) or "- (No saved research records yet — focus on clear beginner problems without inventing stats.)"

    return f"""You are the Creative Director for **{channel_name}** (niche: {niche}).

Generate **{concept_count} distinct video concepts** for format **`{video_format}`** (target duration: ~{target_duration_sec}s).

### Grounded Research Notes
{research_block}

### Strict Rules
- Do NOT invent statistics or claim a trend is growing without cited evidence.
- Do NOT make medical claims or guarantee results.
- Keep concepts practical, beginner-friendly, visually demonstrable, and original.

### Output Format (Return STRICT JSON so Kivn Studio can import it)
```json
{{
  "concepts": [
    {{
      "title": "...",
      "audience_problem": "...",
      "hook": "...",
      "summary": "...",
      "format": "{video_format}",
      "target_duration_sec": {target_duration_sec},
      "scores": {{
        "audience_relevance": 1,
        "originality": 1,
        "practical_usefulness": 1,
        "visual_potential": 1,
        "retention_potential": 1,
        "production_difficulty": 1
      }},
      "why_it_works": "..."
    }}
  ],
  "recommended_title": "...",
  "recommendation_reason": "..."
}}
```
Rate each score from 1 (low) to 5 (high). For `production_difficulty`, 1 = very easy, 5 = hard.
"""


def build_scriptwriter_prompt(
    *,
    channel_name: str,
    niche: str,
    brand_voice: str,
    title: str,
    objective: str,
    audience_problem: str = "",
    hook_hint: str = "",
    video_format: str = "short",
    target_duration_sec: int = 45,
    research_summary: str = "",
) -> str:
    if video_format == "long":
        mins = max(3, round(target_duration_sec / 60))
        return f"""Role: Scriptwriter for **{channel_name}** ({niche}). Voice: {brand_voice or 'Calm, practical, safety-first.'}
Task: Write a **token-efficient** ~{mins}-min YouTube Long-Form (16:9) **chapter outline + spoken hook**. Keep sections tight (bullet points, no filler prose).
Title: {title} | Objective: {objective or 'Teach one complete beginner guide clearly.'}
Problem: {audience_problem or 'Beginner confusion.'} | Hook hint: {hook_hint or 'Start directly on the problem.'}
Research: {research_summary[:500] or 'No stats invented.'}

Rules: No invented stats/medical claims. Include safety note where movement is shown. Mark optional `stock_query` (royalty-free 16:9 B-roll) and `reference_clip_cue` (brief commentary excerpt slot — verify rights).

Return STRICT JSON only:
```json
{{
  "objective": "...",
  "hook": "First 20s spoken hook...",
  "narration": "Concise chapter-by-chapter key voiceover cues...",
  "cta": "Closing CTA...",
  "scenes": [
    {{
      "scene_number": 1,
      "duration_sec": 20,
      "chapter_title": "0:00 Hook",
      "narration_segment": "Tight bulleted talking points",
      "visual_instruction": "16:9 shot / B-roll",
      "stock_query": "e.g. home workout mat wide shot",
      "on_screen_text": "Short label",
      "transition": "cut"
    }}
  ],
  "body_markdown": "## Chapters\\n- 0:00 ..."
}}
```
"""

    fmt_label = "YouTube Short (vertical 9:16)"
    return f"""You are the Scriptwriter for **{channel_name}** ({niche}).
Brand voice: {brand_voice or 'Calm, clear, encouraging, zero hype, safety-first.'}

Write a complete production-ready script for:
- **Title:** {title}
- **Format:** {fmt_label}
- **Target Duration:** ~{target_duration_sec} seconds
- **Objective:** {objective or 'Teach one clear, actionable fix safely.'}
- **Audience Problem:** {audience_problem or 'Beginner struggle in this topic.'}
- **Hook Hint:** {hook_hint or 'Open directly on the viewer mistake or discomfort.'}
- **Research Context:** {research_summary or 'None provided — avoid invented numbers or unsupported claims.'}

### Strict Rules
- Do NOT invent statistics, fake studies, or medical claims.
- Include conservative safety notes where movement/form is involved (e.g., stop on sharp pain).
- Structure every scene clearly with timing that sums to ~{target_duration_sec}s.

### Required Sections (Return STRICT JSON for Kivn Studio import)
```json
{{
  "objective": "...",
  "target_audience": "...",
  "hook": "...",
  "narration": "Full spoken voiceover text...",
  "cta": "...",
  "scenes": [
    {{
      "scene_number": 1,
      "duration_sec": 5,
      "narration_segment": "...",
      "visual_instruction": "...",
      "on_screen_text": "...",
      "sound_instruction": "...",
      "transition": "..."
    }}
  ],
  "body_markdown": "Readable full script with all sections above..."
}}
```
"""


def build_reviewer_prompt(
    *,
    reviewer_label: str,
    niche: str,
    title: str,
    objective: str,
    hook: str,
    narration: str,
    cta: str,
    body_markdown: str,
) -> str:
    return f"""You are the independent **{reviewer_label} Script Reviewer** for a **{niche}** YouTube channel.

Critically review the script below. Be strict, specific, and honest — do NOT praise weak hooks or vague instructions.

### Script Under Review
- **Title:** {title}
- **Objective:** {objective}
- **Hook:** {hook}
- **Narration:** {narration}
- **CTA:** {cta}

{body_markdown}

### Review Checklist
1. **Factual accuracy** — flag any unsupported claim or invented statistic.
2. **Exercise / form safety** (if calisthenics/fitness) — flag any potentially unsafe, incomplete, or incorrect movement instruction that needs verification against reliable references.
3. **Originality** — is this distinct or generic cliché?
4. **Clarity & repetitive phrasing** — trim filler words.
5. **Misleading claims** — check title/hook promises vs. actual value delivered.
6. **Hook strength & pacing** — would a beginner stop scrolling in the first 2–3 seconds?
7. **Audience value** — is every sentence actionable?

### Output Format (Return STRICT JSON)
```json
{{
  "reviewer": "{reviewer_label.lower()}",
  "verdict": "APPROVE_WITH_NOTES",
  "overall_score": 4,
  "strengths": ["..."],
  "issues": [
    {{"area": "safety|accuracy|hook|pacing|clarity|originality|claims|value", "severity": "low|medium|high", "note": "..."}}
  ],
  "safety_concerns": ["..."],
  "suggested_hook": "...",
  "suggested_edits": "..."
}}
```
"""
