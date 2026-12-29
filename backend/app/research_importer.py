"""Phase 2 — Bring Your Own Research Importer (pasted text, .md/.txt/.pdf/.docx, URLs).

Classifies research strictly for a single `channel_id` into 7 official categories,
detects side-by-side conflicts against current Channel Brain data (User research wins
priority over AI), and persists ONLY what the user explicitly accepts.
"""
from __future__ import annotations

import io
import re
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.brain_service import get_or_seed_channel_brain
from app.models import (
    ChannelBrain,
    ChannelMemoryEvent,
    ContentIdea,
    DomainLibraryEntry,
    KnowledgeEntry,
    ResearchImportBatch,
)

RESEARCH_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("audience", "Audience", "Quarterly"),
    ("competitors", "Competitors", "Monthly"),
    ("ideas_and_hooks", "Ideas and hooks", "Weekly"),
    ("domain_form_and_safety", "Domain form and safety", "When adding a movement"),
    ("visual_style", "Visual style", "When the look changes"),
    ("titles_and_seo", "Titles and SEO", "Monthly"),
    ("music_and_sound", "Music and sound", "When the style changes"),
)

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "audience": ("beginner", "struggle", "pain point", "audience", "viewer", "problem", "fear", "age", "demographic"),
    "competitors": ("competitor", "channel", "creator", "hybrid", "yellow dude", "format", "gap", "versus", "youtube.com/@"),
    "ideas_and_hooks": ("hook", "idea", "topic", "opening", "first 2", "scroll", "retention", "short concept"),
    "domain_form_and_safety": ("form", "cue", "mistake", "injury", "safety", "progression", "easier", "harder", "muscle", "angle", "rep", "elbow", "wrist", "spine"),
    "visual_style": ("palette", "hex", "color", "character", "lighting", "anatomy", "camera", "angle", "framing", "mannequin", "background", "layout"),
    "titles_and_seo": ("title", "seo", "keyword", "search", "thumbnail", "ctr", "tag", "description", "hashtag"),
    "music_and_sound": ("music", "bpm", "audio", "voice", "kokoro", "tempo", "sound", "vocal", "pronunciation", "narration"),
}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def extract_text_from_upload(filename: str, raw_bytes: bytes) -> str:
    """Parse .txt, .md, .docx (built-in zipfile+XML), or .pdf (local pdftotext) without cloud calls."""
    ext = Path(filename or "notes.txt").suffix.lower()
    if ext in (".txt", ".md", ".csv", ".json", ""):
        return raw_bytes.decode("utf-8", errors="replace")

    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ValueError("Invalid .docx: missing word/document.xml")
                xml_bytes = zf.read("word/document.xml")
                root = ET.fromstring(xml_bytes)
                paragraphs: list[str] = []
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                        line = "".join(texts).strip()
                        if line:
                            paragraphs.append(line)
                return "\n".join(paragraphs)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Could not read .docx file: {exc}") from exc

    if ext == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tf:
            tf.write(raw_bytes)
            tf.flush()
            proc = subprocess.run(
                ["pdftotext", "-layout", tf.name, "-"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                raise ValueError(f"pdftotext failed: {proc.stderr.strip()}")
            return proc.stdout

    raise ValueError(f"Unsupported document format '{ext}'. Supported: .md, .txt, .pdf, .docx")


def classify_segment(text: str, current_header_cat: str | None = None) -> str:
    lower = (text or "").lower()
    best_cat = current_header_cat or "competitors"
    best_score = 0
    for cat, words in CATEGORY_KEYWORDS.items():
        score = sum(1 for w in words if w in lower)
        if score > best_score:
            best_score = score
            best_cat = cat
    return best_cat


def parse_research_into_items(
    raw_text: str,
    *,
    source_label: str,
    source_date: str | None = None,
    priority: str = "user",
) -> list[dict[str, Any]]:
    """Split raw research notes into clean categorized items preserving source, date, and priority."""
    date_str = (source_date or "").strip() or _utcnow_iso()
    lines = (raw_text or "").splitlines()
    items: list[dict[str, Any]] = []
    header_cat: str | None = None
    buf: list[str] = []

    def _flush() -> None:
        nonlocal buf
        joined = " ".join(x.strip() for x in buf if x.strip()).strip()
        buf = []
        if len(joined) < 8:
            return
        cat = classify_segment(joined, header_cat)
        items.append(
            {
                "item_id": uuid.uuid4().hex[:8],
                "category": cat,
                "text": joined[:800],
                "source": source_label,
                "source_date": date_str,
                "priority": priority,  # user > ai
            }
        )

    for ln in lines:
        s = ln.strip()
        if not s:
            _flush()
            continue
        if s.startswith("#"):
            _flush()
            header_cat = classify_segment(s.lstrip("# "), header_cat)
            continue
        if s.startswith(("- ", "* ", "• ")) or re.match(r"^\d+[.)]\s+", s):
            _flush()
            cleaned = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", s)
            buf.append(cleaned)
            _flush()
        else:
            buf.append(s)
    _flush()
    return items[:60]


def preview_research_import(
    db: Session,
    *,
    channel_id: int,
    raw_text: str,
    source_type: str = "user_paste",
    source_label: str = "User Research",
    source_date: str | None = None,
    priority: str = "user",
) -> ResearchImportBatch:
    """Classify research and detect side-by-side conflicts against THIS channel_id's Brain."""
    brain: ChannelBrain = get_or_seed_channel_brain(db, channel_id)
    parsed = parse_research_into_items(
        raw_text,
        source_label=source_label,
        source_date=source_date,
        priority=priority,
    )

    bible = dict(brain.bible or {})
    vkit = dict(brain.visual_kit or {})
    voice = dict(brain.voice_kit or {})
    existing_domain = db.query(DomainLibraryEntry).filter_by(channel_id=channel_id).all()
    existing_kb = db.query(KnowledgeEntry).filter_by(channel_id=channel_id).all()

    conflicts: list[dict[str, Any]] = []
    for item in parsed:
        cat = item["category"]
        cur_val = ""
        cur_source = "channel_brain"
        if cat == "audience" and bible.get("audience"):
            cur_val = str(bible["audience"])
        elif cat == "visual_style" and vkit.get("lighting_and_style"):
            cur_val = str(vkit["lighting_and_style"])
        elif cat == "music_and_sound" and voice.get("sentence_style"):
            cur_val = f"Voice: {voice.get('voice_id')} @ {voice.get('speed')}x — {voice.get('sentence_style')}"
        elif cat == "domain_form_and_safety":
            low = item["text"].lower()
            for entry in existing_domain:
                if entry.name.lower().split("(")[0].strip() in low:
                    cur_val = f"{entry.name}: {'; '.join(entry.cues[:2])}"
                    cur_source = f"domain_library ({entry.source})"
                    break
        if not cur_val:
            for kb in existing_kb:
                if kb.category == cat and kb.content:
                    cur_val = kb.content[:220]
                    cur_source = f"knowledge_base ({kb.kind})"
                    break

        if cur_val and cur_val.lower() not in item["text"].lower():
            conflicts.append(
                {
                    "item_id": item["item_id"],
                    "category": cat,
                    "existing_value": cur_val,
                    "existing_source": cur_source,
                    "incoming_value": item["text"],
                    "incoming_source": item["source"],
                    "incoming_date": item["source_date"],
                    "recommended_winner": "incoming" if priority == "user" else "review_needed",
                }
            )

    batch = ResearchImportBatch(
        channel_id=channel_id,
        source_type=source_type,
        source_label=source_label[:300],
        source_date=(source_date or _utcnow_iso()),
        priority=priority,
        raw_excerpt=raw_text[:2000],
        parsed_items=parsed,
        conflicts=conflicts,
        status="PREVIEW",
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)
    return batch


def apply_research_batch(
    db: Session,
    *,
    channel_id: int,
    batch_id: int,
    accepted_item_ids: list[str],
) -> dict[str, Any]:
    """Commit ONLY explicitly accepted items from a staged batch into `channel_id`'s Brain."""
    batch = db.query(ResearchImportBatch).filter_by(id=batch_id, channel_id=channel_id).first()
    if not batch:
        raise ValueError(f"Research import batch #{batch_id} not found for channel #{channel_id}.")

    brain = get_or_seed_channel_brain(db, channel_id)
    keep_set = set(accepted_item_ids)
    items = [it for it in (batch.parsed_items or []) if it.get("item_id") in keep_set]

    applied = 0
    bible = dict(brain.bible or {})
    for it in items:
        cat = it["category"]
        txt = it["text"]
        src = it.get("source", batch.source_label)
        dt = it.get("source_date", batch.source_date)

        db.add(
            KnowledgeEntry(
                channel_id=channel_id,
                category=cat,
                title=f"[{cat}] {txt[:70]}",
                content=f"{txt} (Source: {src}, {dt})",
                kind="rule" if it.get("priority") == "user" else "observation",
                editable=True,
            )
        )
        db.add(
            ChannelMemoryEvent(
                channel_id=channel_id,
                event_type="research_note",
                title=f"{cat}: {txt[:80]}",
                topic=cat,
                proposed_rule=txt,
                status="ACCEPTED",
                source=f"{src} ({dt})",
            )
        )
        if cat == "audience" and it.get("priority") == "user":
            bible["audience"] = txt
        elif cat == "ideas_and_hooks":
            db.add(
                ContentIdea(
                    channel_id=channel_id,
                    title=txt[:180],
                    hook=txt[:220],
                    format=brain.default_format if brain.default_format in ("short", "long") else "short",
                    status="IDEA",
                    notes=f"Imported from {src} ({dt})",
                )
            )
        applied += 1

    brain.bible = bible
    batch.status = "APPLIED" if applied > 0 else "DISCARDED"
    db.commit()
    return {"batch_id": batch.id, "applied_count": applied, "status": batch.status}
