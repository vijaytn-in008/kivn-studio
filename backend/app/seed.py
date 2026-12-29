"""Seed realistic beginner calisthenics sample data + 5 browser session entries."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.browser.health import SERVICES
from app.models import (
    AccountServiceSession,
    AgentLog,
    AgentTask,
    AppSetting,
    Asset,
    BrowserAccount,
    BrowserSession,
    Channel,
    ContentIdea,
    KnowledgeEntry,
    Project,
    PublishingRecord,
    ResearchRecord,
    Scene,
    ScriptVersion,
)


def ensure_default_browser_account(db: Session) -> None:
    """Register the existing primary Chromium profile without wiping any saved logins."""
    all_services = list(SERVICES.keys())
    existing = db.query(BrowserAccount).first()
    if not existing:
        from app.config import settings

        account = BrowserAccount(
            account_key="primary",
            display_name="Account 1 — Primary",
            profile_dir_name=settings.profile_dir.name,
            allowed_services=all_services,
            default_for_services=all_services,
            role="production",
            status="ACTIVE",
            notes="Uses the initial persistent Chromium profile. Restrict allowed sites or add more isolated accounts as needed.",
        )
        db.add(account)
        db.commit()
        db.refresh(account)
    else:
        account = existing

    # Ensure session tracking rows exist for every (account, allowed_service)
    for acct in db.query(BrowserAccount).all():
        for svc in acct.allowed_services or []:
            if svc not in SERVICES:
                continue
            row = (
                db.query(AccountServiceSession)
                .filter_by(account_key=acct.account_key, service_key=svc)
                .first()
            )
            if not row:
                # Preserve any prior status recorded in legacy browser_sessions for primary
                legacy = (
                    db.query(BrowserSession).filter_by(service_key=svc).first()
                    if acct.account_key == "primary"
                    else None
                )
                db.add(
                    AccountServiceSession(
                        account_key=acct.account_key,
                        service_key=svc,
                        status=legacy.status if legacy else "UNKNOWN",
                        details=legacy.details if legacy else "Not checked yet.",
                        last_url=legacy.last_url if legacy else None,
                        last_title=legacy.last_title if legacy else None,
                        screenshot_path=legacy.screenshot_path if legacy else None,
                        last_checked_at=legacy.last_checked_at if legacy else None,
                    )
                )
    db.commit()


def ensure_browser_sessions(db: Session) -> None:
    """Always ensure the 5 authenticated web subscription entries exist."""
    for key, spec in SERVICES.items():
        existing = db.query(BrowserSession).filter(BrowserSession.service_key == key).first()
        if not existing:
            db.add(
                BrowserSession(
                    service_key=key,
                    display_name=spec.display_name,
                    url=spec.url,
                    adapter_name=spec.adapter_name,
                    status="UNKNOWN",
                    details="Not checked yet. Launch Chromium and sign in manually.",
                )
            )
    db.commit()


def ensure_default_settings(db: Session) -> None:
    from datetime import datetime, timezone
    from pathlib import Path

    defaults = {
        "execution_mode": {
            "mode": "browser_first_zero_api",
            "api_keys_required": False,
            "sequential_jobs_only": True,
        },
        "video_editor": {
            "backend": "ffmpeg",
            "preset": "youtube_shorts_1080x1920",
            "note": "Default FFmpeg preset for Intel i3 / 8 GB RAM. Browser/desktop adapters pluggable later.",
        },
        "safety_policy": {
            "require_human_script_approval": True,
            "require_human_assets_approval": True,
            "require_human_video_approval": True,
            "require_human_seo_approval": True,
            "require_explicit_public_publish_approval": True,
            "flag_unverified_exercise_form": True,
        },
        "downloads_watch": {
            "enabled": True,
            "folder_path": str(Path.home() / "Downloads"),
            "auto_attach_active_scene": True,
            "watch_since_ts": datetime.now(timezone.utc).timestamp(),
        },
    }
    for key, val in defaults.items():
        if not db.query(AppSetting).filter(AppSetting.key == key).first():
            db.add(AppSetting(key=key, value=val, description=f"CreatorOS default {key} setting"))
    db.commit()


def seed_sample_data(db: Session) -> None:
    ensure_browser_sessions(db)
    ensure_default_browser_account(db)
    ensure_default_settings(db)

    if db.query(Channel).first():
        return

    channel = Channel(
        slug="calisthenics-starter",
        name="Daily Form Lab (Draft Placeholder)",
        handle=None,
        niche="Beginner-friendly, no-equipment calisthenics",
        description="Placeholder channel record — choose and approve final branding in Milestone 6 before touching YouTube.",
        brand_voice="Calm, clear, encouraging, zero hype, safety-first.",
        visual_identity={
            "aspect_ratio": "9:16",
            "palette": ["#0f172a", "#10b981", "#f8fafc"],
            "character_style": "Clean athletic minimalist figure, matte grey tee, charcoal shorts, neutral bright studio floor.",
        },
    )
    db.add(channel)
    db.flush()

    ideas = [
        ContentIdea(
            channel_id=channel.id,
            title="Why Your First Push-Up Hurts Your Wrists (3 Quick Fixes)",
            audience_problem="Beginners stop doing push-ups due to wrist discomfort on flat floors.",
            hook="Your wrists aren't weak — your hand angle is costing you every rep.",
            format="short",
            priority=1,
            scores={"relevance": 5, "originality": 4, "usefulness": 5, "visual": 5, "retention": 4, "difficulty": 2},
            status="SCRIPT_REVIEW",
            notes="Sample seed record (human verification of form cues required before approval).",
        ),
        ContentIdea(
            channel_id=channel.id,
            title="Can't Do 1 Pull-Up? Start With This Floor-Only Drill",
            audience_problem="Zero-equipment beginners have no pull-up bar yet want back strength.",
            hook="No pull-up bar? No problem — try this slow 5-second floor hold.",
            format="short",
            priority=2,
            scores={"relevance": 5, "originality": 4, "usefulness": 5, "visual": 4, "retention": 4, "difficulty": 2},
            status="RESEARCHED",
        ),
        ContentIdea(
            channel_id=channel.id,
            title="Wall Sit Mistake 90% of Beginners Make",
            audience_problem="Knees drift past toes or lower back arches away from wall.",
            hook="Before your next wall sit, check this one gap behind your lower back.",
            format="short",
            priority=3,
            scores={"relevance": 4, "originality": 3, "usefulness": 4, "visual": 5, "retention": 4, "difficulty": 1},
            status="IDEA",
        ),
    ]
    db.add_all(ideas)
    db.flush()

    p1 = Project(
        channel_id=channel.id,
        idea_id=ideas[0].id,
        title="[SAMPLE] Push-Up Wrist Pain — 3 Beginner Fixes",
        format="short",
        target_duration_sec=45,
        stage="SCRIPT_REVIEW",
        current_script_version=1,
        priority=1,
        is_sample=True,
    )
    p2 = Project(
        channel_id=channel.id,
        idea_id=ideas[1].id,
        title="[SAMPLE] Zero-Equipment Back Activation Drill",
        format="short",
        target_duration_sec=40,
        stage="RESEARCHED",
        current_script_version=0,
        priority=2,
        is_sample=True,
    )
    p3 = Project(
        channel_id=channel.id,
        idea_id=ideas[2].id,
        title="[SAMPLE] Wall Sit Form Check",
        format="short",
        target_duration_sec=35,
        stage="IDEA",
        current_script_version=0,
        priority=3,
        is_sample=True,
    )
    db.add_all([p1, p2, p3])
    db.flush()

    db.add(
        ResearchRecord(
            project_id=p1.id,
            topic="Common beginner push-up wrist issues",
            source_url="https://studio.youtube.com",
            source_type="sample_seed",
            summary="Sample research brief illustrating structured fields. Real web research runs via research_browser_adapter in M2.",
            findings={
                "problems": ["Wrist extension discomfort on hard floor", "Hands placed too far forward"],
                "cues_to_verify": ["Fingers splayed", "Incline option to reduce load", "Stop on sharp pain"],
            },
        )
    )

    db.add(
        ScriptVersion(
            project_id=p1.id,
            version=1,
            author_agent="chatgpt_browser_adapter",
            objective="Help beginners reduce wrist strain during push-ups using safer setup cues.",
            hook="If push-ups hurt your wrists, check these 3 setup fixes before your next set.",
            narration=(
                "Fix one: spread your fingers wide and grip the floor lightly instead of dumping weight into the heel of your hand. "
                "Fix two: align your hands slightly under your shoulders rather than way out front. "
                "Fix three: elevate your hands on a sturdy counter or wall so you can build strength gradually. "
                "And if you feel sharp pain, stop and switch to an easier angle."
            ),
            cta="Save this form check before your next home workout.",
            body_markdown=(
                "### Sample Draft v1\n"
                "- **Scene 1 (0–5s):** Hook showing wrist close-up on mat.\n"
                "- **Scene 2 (5–15s):** Wide fingers, even pressure.\n"
                "- **Scene 3 (15–28s):** Hand alignment under shoulders.\n"
                "- **Scene 4 (28–40s):** Incline push-up progression on sturdy edge.\n"
                "- **Scene 5 (40–45s):** Closing safety note & CTA."
            ),
            reviewer_notes={
                "gemini_review": "Sample placeholder — real Gemini browser review runs in M2.",
                "claude_review": "Sample placeholder — real Claude browser review runs in M2.",
                "safety_flag": "Verify exercise form cues manually before approving.",
            },
            safety_checked=False,
            status="REVIEWED",
        )
    )

    db.add_all(
        [
            Scene(
                project_id=p1.id,
                scene_number=1,
                duration_sec=5.0,
                narration_segment="If push-ups hurt your wrists, check these 3 setup fixes.",
                subject="Athletic beginner preparing push-up on clean yoga mat",
                camera_angle="Low side angle",
                camera_movement="Slow push-in",
                subject_movement="Places hands on mat, pauses on wrist bend",
                lighting="Soft natural daylight",
                environment="Minimalist bright home studio",
                visual_style="Clean photorealistic editorial fitness",
                flow_prompt="Sample prompt placeholder — finalized in Milestone 3/4.",
            ),
            Scene(
                project_id=p1.id,
                scene_number=2,
                duration_sec=10.0,
                narration_segment="Spread your fingers wide and distribute pressure evenly.",
                subject="Close-up of hands gripping floor mat with spread fingers",
                camera_angle="Top-down close-up",
                camera_movement="Static",
                subject_movement="Spreads fingers smoothly onto mat",
                lighting="Soft natural daylight",
                environment="Neutral grey mat, clean wood floor",
                visual_style="Clean photorealistic editorial fitness",
                flow_prompt="Sample prompt placeholder — finalized in Milestone 3/4.",
            ),
        ]
    )

    db.add(
        Asset(
            asset_uid="ASSET-CHAR-001",
            channel_id=channel.id,
            project_id=p1.id,
            asset_type="character_profile",
            name="Primary Beginner Athlete Reference",
            description="Reusable character description for visual consistency across Shorts.",
            file_path="channels/calisthenics-starter/references/character_profile.json",
            version=1,
            reusable=True,
            approval_status="PENDING",
            relations={"clothing": "Matte dark tee, charcoal shorts", "lighting": "Soft daylight"},
        )
    )

    db.add(
        PublishingRecord(
            project_id=p1.id,
            title="[SAMPLE] Push-Up Wrist Pain? 3 Beginner Fixes",
            description="Sample draft metadata. Never published without explicit human approval.",
            tags=["calisthenics", "beginner workout", "push ups", "no equipment"],
            visibility="private",
            upload_status="DRAFT",
            seo_approved=False,
            public_publish_approved=False,
        )
    )

    db.add_all(
        [
            KnowledgeEntry(
                channel_id=channel.id,
                category="safety",
                title="Calisthenics Form Verification Rule",
                content="Never treat AI-generated movement cues as authoritative without human review against trusted references. Never make medical claims.",
                kind="rule",
            ),
            KnowledgeEntry(
                channel_id=channel.id,
                category="automation",
                title="Browser-First Subscription Policy",
                content="All AI & publishing agents run via persistent authenticated browser sessions (ChatGPT, Gemini, Claude, Google Flow, YouTube Studio). No mandatory API keys.",
                kind="rule",
            ),
            KnowledgeEntry(
                channel_id=channel.id,
                category="publishing",
                title="Explicit Public Publish Gate",
                content="Uploads always default to Private/Draft. Switching visibility to Public requires an explicit human approval record in CreatorOS.",
                kind="rule",
            ),
        ]
    )

    db.add(
        AgentTask(
            project_id=p1.id,
            agent_role="Browser Session Check",
            adapter="browser_runtime",
            task_type="manual_auth_onboarding",
            idempotency_key="sample:onboarding:auth-check",
            status="PAUSED_FOR_HUMAN",
            pause_reason="AUTH_REQUIRED",
            error_message="Launch persistent Chromium and sign in manually to ChatGPT, Gemini, Claude, Google Flow, and YouTube Studio.",
        )
    )

    db.add(
        AgentLog(
            project_id=p1.id,
            level="INFO",
            adapter="system",
            message="CreatorOS initialized with browser-first zero-API-key configuration and sample calisthenics data.",
        )
    )
    db.commit()
