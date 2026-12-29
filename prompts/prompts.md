# Kivn studio — Build and Launch Prompt Pack

**Project goal:** Build a practical, modular, AI-assisted faceless content production studio. Get the first YouTube channel ready today and prepare the first videos for production tomorrow or the day after.

**Initial niche:** Beginner-friendly, no-equipment calisthenics.

**Hardware:** Debian 13, Intel i3, 8 GB RAM.

**Available subscriptions:** Google AI Pro / Gemini / Google Flow, ChatGPT and Claude.

---

## PROMPT 0 — Your role and the complete mission

You are my senior software architect, full-stack developer, AI workflow engineer, automation engineer and content-production systems designer.

I want you to help me build a project called **CreatorOS**.

CreatorOS is a semi-autonomous AI content production platform that will help me research, plan, script, visually design, generate, edit, quality-check, package, publish and analyze faceless YouTube videos.

I am not asking for a theoretical architecture. I want a working, tested system.

### My production workflow

1. Research Agent discovers content opportunities, audience problems, trends and competing videos.
2. Creative Director develops video concepts and chooses the strongest idea.
3. Scriptwriter creates the hook, narration, scenes, pacing and call to action.
4. Reviewer checks the script for factual accuracy, originality, clarity and audience relevance.
5. Visual Director converts the approved script into a detailed shot list, camera angles, character descriptions, movement instructions and scene prompts.
6. Asset Generator creates or organizes reusable visual references, characters and supporting images.
7. Google Flow Production Agent takes the scene prompts and references into Google Flow and generates video clips, using browser automation only where supported and permitted.
8. Video QA Agent checks generated clips against the intended scenes and flags errors.
9. Editing Agent combines clips, narration, sound effects, music, captions and transitions using FFmpeg.
10. Human Review lets me watch the finished video and approve or reject it.
11. SEO Agent prepares the title, description, tags where relevant, thumbnail concept and publishing information.
12. Publishing Agent prepares the YouTube upload. I must approve the final public publishing action.
13. Analytics Agent tracks performance and feeds useful findings into future content research and creative decisions.

### Technical requirements

Use an open-source-first architecture:

- Python and FastAPI for the backend.
- React and Vite for the dashboard.
- SQLite initially.
- LangGraph for stateful workflows if it genuinely improves the implementation.
- Playwright or Stagehand for authorized browser automation.
- FFmpeg for video processing.
- Whisper or another suitable transcription solution for subtitles.
- APScheduler for simple scheduled tasks.
- Git for version control.

Do not install unnecessary technologies. Do not use Kubernetes, Redis, Docker or multiple agent frameworks unless you can demonstrate a real need.

### Hardware constraints

My laptop has only 8 GB RAM and an Intel i3 processor.

Therefore:

- Do not run several local AI models.
- Do not run multiple heavy video-generation or transcription jobs simultaneously.
- Use cloud AI services for heavy generation.
- Process editing and transcription sequentially.
- Keep the dashboard and backend lightweight.
- Make resource usage visible where practical.

### Critical integration rules

I have subscriptions to ChatGPT, Claude, Gemini and Google Flow.

Do not assume these subscriptions automatically provide API access.

Investigate available official integrations and APIs first. If an authorized browser workflow is the only practical option, implement it as an isolated adapter that can be tested independently.

Never bypass login challenges, CAPTCHAs, access controls or platform restrictions.

Let me authenticate manually. Never store passwords in source code or Git.

Do not claim that Google Flow has an API unless you verify that an applicable API exists and is accessible to me.

If browser automation is unavailable or unreliable, provide a clear manual handoff workflow.

### Human approval rules

I must be able to:

- Review and approve scripts.
- Review visual references.
- Review completed videos.
- Reject content and request revisions.
- Approve titles, descriptions and thumbnails.
- Approve the final YouTube publishing action.

Never automatically publish publicly without my explicit approval.

### Project-development rules

Before writing code:

1. Inspect my system and development environment.
2. Check available software and dependencies.
3. Present a practical architecture.
4. Break implementation into milestones.
5. Identify risks and unsupported integrations.
6. Estimate what can realistically be completed today.

Do not generate the entire application in one giant code dump.

Build incrementally, test every stage and maintain documentation.

**First task:** Produce the architecture, implementation plan, proposed folder structure, dependency list and today's milestone checklist. Wait for my approval before beginning implementation.

---

## PROMPT 1 — Build the CreatorOS foundation

Now implement the approved CreatorOS foundation.

Create a clean, modern, lightweight dashboard with the following sections:

1. Overview
2. Content Ideas
3. Research
4. Scripts
5. Visual Planning
6. Assets Library
7. Flow Production
8. Video Editing
9. Quality Review
10. Publishing
11. Analytics
12. Channel Knowledge Base
13. Settings

### Dashboard requirements

The overview must show:

- Total ideas.
- Scripts awaiting approval.
- Videos in production.
- Videos awaiting review.
- Videos ready for publishing.
- Published videos.
- Failed jobs and warnings.
- Upcoming production tasks.

Every production task must have a clear status.

Use this workflow:

IDEA → RESEARCHED → SCRIPT_DRAFT → SCRIPT_REVIEW → SCRIPT_APPROVED → ASSETS_READY → FLOW_QUEUED → CLIPS_GENERATED → QA_REVIEW → EDITED → HUMAN_REVIEW → SEO_READY → UPLOAD_READY → PUBLISHED → ANALYTICS_MONITORING.

Allow rejected tasks to return to the appropriate earlier stage.

### Data and storage

Create a structured database for:

- Channels.
- Content ideas.
- Research records.
- Scripts and versions.
- Scenes and prompts.
- Assets and file locations.
- Generated video clips.
- Editing projects.
- Review feedback.
- Publishing records.
- Analytics records.
- Agent execution logs.
- User preferences and channel instructions.

Store actual video and image files in organized folders, not inside SQLite.

### Reliability

Implement:

- Error handling.
- Job status tracking.
- Retry handling.
- Version history.
- Logging.
- Persistent state.
- Duplicate-job prevention.
- A way to resume interrupted jobs.

Create a README with installation and startup instructions.

Do not move to the next stage until the application runs locally, the database works and the dashboard can display sample records.

---

## PROMPT 2 — Build the AI content intelligence system

Build the research, creative direction, scriptwriting and review modules.

### Research Agent

It must identify:

- Beginner audience problems.
- Common questions.
- Content gaps.
- Relevant search topics.
- Competing video formats.
- Potential video hooks.
- Opportunities for useful original content.

Use permitted search and research methods. Record sources and research dates. Do not invent statistics or claim that a trend is growing without evidence.

### Creative Director

Generate multiple video concepts from research.

Score them using:

- Audience relevance.
- Originality.
- Practical usefulness.
- Visual potential.
- Retention potential.
- Production difficulty.

Recommend one idea and explain why.

### Scriptwriter

Create a complete script with:

- Video objective.
- Target audience.
- Opening hook.
- Narration.
- Scene-by-scene breakdown.
- Visual instructions.
- On-screen text.
- Sound instructions.
- Transitions.
- Closing call to action.

Start with YouTube Shorts as the first format. Keep the system configurable for longer videos later.

### Script Reviewer

Review every script for:

- Accuracy.
- Originality.
- Clarity.
- Repetitive phrasing.
- Misleading claims.
- Weak hooks.
- Poor pacing.
- Audience value.

For calisthenics, exercise instructions must be checked against reliable references. Flag potentially unsafe or incorrect form. Never let AI-generated movement descriptions become authoritative without review.

### Approval interface

I should be able to:

- Read the script.
- Edit it.
- Compare versions.
- See reviewer comments.
- Approve it.
- Reject it with instructions.

Save every approved script as a versioned project artifact.

---

## PROMPT 3 — Visual direction and reusable assets

Build the Visual Director and Assets Library.

The Visual Director must convert an approved script into a production-ready visual plan.

For each scene, generate:

- Scene number.
- Scene duration.
- Narration segment.
- Main subject.
- Character description.
- Environment.
- Camera angle.
- Camera movement.
- Subject movement.
- Lighting.
- Composition.
- Background.
- Visual style.
- Reference image requirements.
- Google Flow generation prompt.
- Negative instructions where supported.

### Visual consistency

Create reusable reference profiles for:

- Main character.
- Body proportions.
- Clothing.
- Environment.
- Lighting.
- Art direction.
- Recurring props.
- Channel visual identity.

Store reference images and their descriptions in the Assets Library.

Do not generate a completely different character or visual style for every scene unless intentionally requested.

### Asset management

Each asset must have:

- Unique ID.
- File location.
- Type.
- Description.
- Associated project.
- Version.
- Approval status.
- Reference relationships.

Allow me to approve, reject and replace assets.

The system must preserve approved assets for reuse in future videos.

---

## PROMPT 4 — Google Flow production adapter

Build an isolated Google Flow production module.

The purpose is to convert approved scene prompts and references into generated video clips.

First, investigate the currently available Google Flow workflow and its supported capabilities. Do not assume a public API exists.

### Required workflow

1. Load an approved video project.
2. Display its scenes in production order.
3. Prepare the prompt and reference assets for each scene.
4. Open the supported Google Flow interface if authorized browser automation is available.
5. Let me authenticate manually if required.
6. Submit scene prompts and references.
7. Track each scene's production status.
8. Download generated clips when supported.
9. Associate each clip with its original scene.
10. Save clips to the correct project directory.

### Important

Do not bypass account security, usage restrictions or generation limits.

If Flow cannot be automated reliably, provide:

- A copy-ready prompt.
- A reference asset list.
- A scene checklist.
- A manual download and upload workflow.

Do not mark a scene as completed until its generated clip has actually been verified and saved.

Create a production queue with sequential processing suitable for my laptop and account limits.

---

## PROMPT 5 — Video editing and quality assurance

Build the editing and video QA modules.

### Editing

Use FFmpeg for the first editing implementation.

Support:

- Vertical 9:16 video.
- Scene sequencing.
- Clip trimming.
- Voiceover.
- Background music.
- Sound effects.
- Captions.
- Transitions.
- Text overlays.
- Final rendering.

Prepare reusable editing presets for YouTube Shorts.

Keep the editing system modular so another editing engine can be added later.

### Narration

Provide a narration workflow with:

- Script-to-audio preparation.
- Audio import.
- Audio synchronization.
- Volume adjustment.
- Basic noise checks.
- Subtitle generation.

Do not assume a paid text-to-speech service is available through my subscription. Make the voice provider configurable.

### QA Agent

Check:

- Missing scenes.
- Incorrect aspect ratio.
- Black frames.
- Audio problems.
- Subtitle timing.
- Missing captions.
- Unexpected visual changes.
- Wrong character appearance.
- Incorrect exercise form.
- Unintended text or artifacts.
- Scene-to-script consistency.

Produce a QA report with clear pass, warning and failure statuses.

### Human review

Create a video player in the dashboard.

I must be able to:

- Watch the full video.
- Review the QA report.
- Add feedback.
- Request revisions.
- Approve the final version.

Never mark a video ready for publishing just because rendering succeeded.

---

## PROMPT 6 — YouTube channel setup and publishing

Prepare the first YouTube channel.

Initial niche: beginner-friendly, no-equipment calisthenics.

Before making account changes, generate three channel identity directions. Each direction must include:

- Channel name ideas.
- Handle ideas.
- Audience positioning.
- Short channel description.
- Full About description.
- Profile image concept.
- Banner concept.
- Visual identity.
- Content pillars.
- Tone of voice.
- Example video titles.

Recommend the strongest direction, but let me approve the final name and branding before changing the account.

### Channel setup

Using the authorized YouTube interface, guide me through:

- Creating or selecting the channel.
- Setting the channel name.
- Setting the handle.
- Uploading the profile image.
- Uploading the banner.
- Adding the About description.
- Setting appropriate channel details.
- Organizing the channel homepage.
- Checking the channel on desktop and mobile.

If browser automation is available, perform supported steps while allowing me to complete any required authentication or confirmation.

Do not invent a channel name, handle or personal details.

### Publishing module

Prepare a YouTube upload workflow.

Support:

- Video file.
- Title.
- Description.
- Thumbnail.
- Relevant metadata.
- Playlist selection.
- Audience declaration.
- Visibility selection.
- Upload status.

Investigate the official YouTube Data API before implementing uploads.

If API access is unavailable, provide a browser-based or manual upload workflow.

**Mandatory rule:** Uploading, saving a draft or scheduling a video must never be confused with public publishing. Stop and request my approval before making a video public.

---

## PROMPT 7 — Analytics and learning system

Build the analytics module.

Track available metrics such as:

- Views.
- Impressions.
- Click-through rate.
- Average view duration.
- Average percentage viewed.
- Audience retention.
- Viewed versus swiped away for Shorts, where available.
- Subscribers gained.
- Traffic sources.

Use supported YouTube Analytics API access or another authorized source.

Do not fabricate metrics or infer unavailable data.

### Learning loop

The analytics agent should:

1. Collect available performance data.
2. Compare videos with similar formats and topics.
3. Identify patterns.
4. Separate observations from hypotheses.
5. Suggest improvements.
6. Add approved findings to the Channel Knowledge Base.
7. Feed useful insights into future content research.

Do not automatically rewrite the entire channel strategy based on one video's performance.

Make all learned preferences and instructions editable by me.

---

## PROMPT 8 — Full pipeline test and launch readiness

Now conduct a complete system test.

Create one sample beginner calisthenics YouTube Short.

Take it through:

1. Research.
2. Idea selection.
3. Script generation.
4. Script review.
5. Visual direction.
6. Reference asset preparation.
7. Flow prompt preparation.
8. Clip import or generation test.
9. Editing.
10. QA.
11. Human review.
12. SEO preparation.
13. Upload preparation.

Do not publish it publicly.

### Test requirements

Verify:

- Every module works.
- Database records persist.
- Files are saved correctly.
- Projects can resume after interruption.
- Failed jobs can be retried.
- Duplicate jobs are prevented.
- Dashboard statuses update correctly.
- Browser integration failures are visible.
- Human approval gates cannot be skipped.
- No credentials or secrets are committed to Git.

Fix critical issues before declaring the MVP ready.

### Final deliverables

Provide:

- Working CreatorOS application.
- README.
- Architecture documentation.
- Environment setup instructions.
- Database schema.
- Agent workflow documentation.
- Integration status report.
- Known limitations.
- Test results.
- First-video production checklist.
- Tomorrow's production plan.

End by telling me exactly what I need to do manually, if anything, to start producing the first videos.

---

## PROMPT 9 — Prepare tomorrow's first production batch

CreatorOS is now ready for its first real production batch.

Prepare a shortlist of five beginner-friendly, no-equipment calisthenics Shorts.

Prioritize topics that:

- Solve a genuine beginner problem.
- Can be demonstrated clearly.
- Have useful visual potential.
- Can be produced with Google Flow.
- Do not require unsupported medical or fitness claims.
- Offer original educational value.

For each idea, provide:

- Proposed title.
- Audience problem.
- Hook.
- Short concept.
- Approximate duration.
- Scene count.
- Production complexity.
- Visual requirements.

Recommend the best two ideas for the first batch.

Generate their research briefs and draft scripts, but do not begin generating final videos until I approve the ideas and scripts.

Our first objective is a consistent, high-quality production process. Once the workflow is reliable, we can gradually increase production frequency toward daily publishing.