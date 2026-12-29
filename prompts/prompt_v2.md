Kivn Studio — Upgrade Plan
Prepared from your workflow sketch, pending log and test log · 27 December 2026
The goal
Your first 34-second Short took about 3 hours. The next version should ask for your judgment twice and do the carrying (copying, downloading, importing, tagging) itself.
Proposed targets, to check against real timings: under 45 minutes of your time per Short after Phase 3, and under 20 minutes after Phase 5. Waiting for generation is not counted.
The new workflow
Step	Who	What happens
1. Pick	Kivn	Reads the Channel Brain and proposes 3 ideas, with one recommended
2. Plan	Kivn	Builds one Production Packet: script, scenes, angles, environment, character, prompts, voiceover lines, title, description, thumbnail prompt
Gate 1	You	Approve or swap the idea, check exercise form, see the clip count and credit use
3. Voice	Kivn	Kokoro generates each line first, which fixes each scene’s length
4. Generate	Kivn, plus your clicks in Flow	Prompts are queued and pasted; downloads are saved and attached to scenes
5. Assemble	Kivn	Clips, voice, captions and music are rendered with automatic QA
Gate 2	You	Watch the video, check form and packaging
6. Publish	Kivn, then you	Studio is filled in; you click Publish
7. Learn	Kivn	Results and your corrections go back into the Channel Brain
The biggest change in order: audio comes before video. You then generate clips to fit the narration instead of repairing timing in the editor.
1. The Channel Brain
The brain is not a new model. It is the channel’s memory, stored locally, from which every prompt is built.
Part	Holds
Channel Bible	Audience, promise (no-equipment calisthenics, faceless), content pillars, tone, delivery style, what the channel never does
Visual Kit	Character sheet with front, side and three-quarter references; 2–3 fixed environments; camera angles per exercise; color and lighting
Exercise Library	Each movement: correct cues, common mistakes, easier and harder versions, best viewing angle. You verify each entry once
Voice Kit	Kokoro voice, speed, pronunciation list, sentence style
Memory	Every published video, hook and topic; results; your rejections and the reasons
Rules:
• Each stage receives only the parts it needs, so prompts stay short.
• Kivn suggests a new rule after a rejection or result, and it is saved only when you accept it.
• New ideas are compared with past videos so the channel does not repeat itself.
That last rule matters for income. YouTube does not monetize mass-produced, generic or repetitive content, including AI content made from generic templates (summary of the policy). Give every video its own teaching point, such as one specific mistake and its fix.
2. Research, simplified
You type one line, or nothing. Kivn builds the prompt from the Bible and Memory and returns 3 ideas, each with a hook, a teaching point, why it fits, and source links. Any competitor number without a source is shown as unverified.
Deep competitor research becomes a separate monthly task. It updates the Bible: which formats and hooks competitors use, what they miss, and where your angle differs.
Channel setup is a one-time wizard: positioning, name and handle, description, visual identity, first 10 ideas, and account linking. Your log still lists the youtube_main role and channel link cleanup as pending, so do that first.
Bring your own research
Paste text, upload files or add links, including your own competitor analysis. Kivn sorts it into the categories below and shows what it would add or change. Nothing enters the Channel Brain until you accept it.
Each entry keeps its source (you, a competitor page or AI) and date. Your research takes priority over AI suggestions, and conflicts are shown side by side.
Category	What it answers	Refresh
Audience	Who watches, and what they struggle with	Quarterly
Competitors	Who else covers this, their formats and hooks, the gaps	Monthly
Ideas and hooks	Topics to make and ways to open them	Weekly
Exercise form and safety	Correct cues, mistakes, easier versions	When adding a movement
Visual style	Character, environments, angles, pacing	When the look changes
Titles and SEO	Search phrases, title and thumbnail patterns	Monthly
Music and sound	Moods, tempo, voice style	When the style changes
3. Image and video generation
Every prompt is assembled from fixed blocks plus scene details:
[character, verbatim] + [environment] + [camera angle and framing] + [movement, start and end position] + [lighting and style] + [duration, aspect ratio] + [avoid list]
Generate a still for each scene first, check it, then animate it. A bad still is cheaper to redo than a bad clip.
Remove spoken dialogue and voice instructions from Flow prompts when Kokoro is narrating. Ask for no speech.
Downloads. A likely cause of the trouble: a browser driven by Playwright keeps downloads in temporary files and deletes them when it closes. Kivn should catch each download, save it to the project inbox, run ffprobe and attach it to the active scene. Also watch your normal Downloads folder for manual saves.
The Send and Approve clicks. Keep them for now. Automating Google’s sites can break its terms and put the account at risk. With prompts queued and imports automatic, each scene should need only those clicks.
4. Audio architecture
1.  The script is split into one line per scene, each with a target length.
2.  Text is cleaned for speech (numbers, abbreviations, exercise names).
3.  Kokoro renders one WAV per line, one at a time to suit your i3 laptop.
4.  Unchanged lines are reused; only edited lines are rendered again.
5.  If a line is too long, adjust speed slightly or shorten the sentence.
6.  A timing file records every duration. It drives clip requests, captions and editing.
Background music with Google Flow Music
Your Editing tab already builds a Flow Music prompt. The add-on completes the loop:
1.  Kivn builds the prompt from the video’s mood, length and Music and sound notes, asking for instrumental music with no vocals.
2.  It opens Flow Music with the prompt pasted, and you click generate.
3.  The download is captured, checked and saved to a music library with its prompt, date and your plan.
4.  The track is added to the timeline, lowered under the voice and faded at the end.
Keep a few approved tracks for each mood and reuse them. That saves time and gives the channel a recognizable sound. Before monetizing, check that your plan includes commercial use: Google’s help pages reportedly list it for Google AI Plus and Pro, and free-plan rights are unclear.
5. Editing
• One button builds the timeline from the timing file. Your timeline editor is then only for fixes.
• Captions come from the script and timing file, on by default for Shorts.
• Music drops in volume under the voice.
• Shorts open straight on the hook, with no intro card.
• QA checks missing scenes, black frames, length, loudness and caption overflow.
6. Packaging and publishing
Title, description, tags and thumbnail prompt arrive inside the Production Packet and are refreshed only if the script changes. For Shorts, keep the thumbnail quick, since many viewers reach them by swiping.
Kivn fills in YouTube Studio and stops at Publish, so your one click is the publish button. This keeps the last action with you. YouTube also restricts automated access, so treat browser filling as a risk you are accepting.
Gate 2 checklist: form and body movement look correct, voice matches the action, altered or synthetic content disclosure is set where the footage looks realistic, and title matches what the video shows.
7. Running everything from Kivn
Kivn uses only the websites you already use, in its own browser. Kokoro and FFmpeg stay as the local tools already in your app. You press a button in Kivn, it opens the site, pastes the prompt, reads the reply and shows it to you. You do not need to open Antigravity to make a video.
Site	Used for
Gemini, ChatGPT, Claude	Research, ideas, scripts, prompts, SEO and analysis
Google Flow	Images, thumbnails and video clips
Google Flow Music	Background music
YouTube and YouTube Studio	Competitor videos, publishing and analytics
If a site changes and a step fails, Kivn pauses, shows what happened and lets you paste the result by hand.
8. A simpler interface
The screen should always answer one question: what do I do next?
Area	What is there
Home	Videos waiting for you, each with one next-action button
Videos	All videos and the calendar
Channel Brain	Research by category, visual, voice and music kits
Settings	Accounts, browser sessions, logs and advanced tools
Inside a video, the nine tabs become four steps: Plan, Create, Review, Publish. Plan holds Gate 1 and Review holds Gate 2.
• One main button per screen, with other actions tucked into a menu.
• Plain statuses such as “Needs your approval” or “Waiting for clips” in place of internal stage names.
• Manual paste, re-tagging and other fallbacks appear when something fails, or under Advanced.
• A progress bar shows the current step and what is missing.
9. Analytics and improvement over time
Kivn opens YouTube Studio in your linked channel account and reads each video’s analytics page at 24 hours, 7 days and 28 days. It saves a screenshot with the numbers so you can check them. Anything it cannot read stays blank.
Signal	Likely area to fix
Many viewers swipe away	First frame and hook
Viewers leave midway	Pacing, scene length, repetition
Good retention, few views	Topic, title, keywords
Views but few subscribers	Channel promise and ending
Kivn turns these into proposed changes to the next scripts, with the evidence shown. You accept or reject each one. Treat patterns from fewer than about 10 videos as guesses. For published videos it can suggest new titles or descriptions, never silent edits.
10. Content and creative engines
Engine	What it does	Output
Trend	Finds videos doing far better than usual for their channel, and their keywords	Outlier list with links
Creative	Works out why each worked, then proposes your own version	3 concepts
Script	Writes the script and scene prompts from the chosen concept	Production Packet
The Script engine stops at Gate 1 and waits for you.
Borrow the pattern (hook type, structure, pacing), not the script, footage or title. Kivn flags drafts that are too close to a source or to your past videos. Kivn gets trend data by searching YouTube in the browser and reading the public view counts on competitor channels.
Build order and Antigravity prompts
Build one phase at a time and make one real video after each. Since there is no Git repository, copy the project folder before each phase.
Paste this above every prompt:
Work on Kivn Studio. Read pending-log.md, manual-test-log.md and architecture.md first. Browser only: Gemini, ChatGPT, Claude, Google Flow, Google Flow Music, YouTube and YouTube Studio, plus the local Kokoro and FFmpeg. No APIs, no command-line AI tools, no CSV steps. Keep: zero API keys, one worker at a time (i3, 8 GB), local storage with 0700 permissions, no Git. Propose a short plan and wait for my OK. Add tests, keep existing tests passing, and update both logs.
Phase 1: Remove the carrying
Capture Playwright download events and save files into a per-project inbox. Also watch a configurable Downloads folder. Verify with ffprobe and attach to the active scene, with one-click re-tagging. Add a Flow queue screen showing the current scene, its prompt and references, and a Next button. Never click Flow’s Send or Approve buttons. Record time spent in each project stage and show it per video.
Phase 2: Channel Brain
Add a Channel Brain for each channel: Channel Bible, Visual Kit, Exercise Library, Voice Kit and Memory. Seed it from existing approved Calkith Training assets and research, marked for my review. Build all prompts through one function that selects only the parts each stage needs. Rejections ask for a reason and may propose a rule that I accept or discard. Warn when a new idea resembles a past video.
Also in this phase: let me import my own research and competitor analysis (pasted text, .md, .txt, .pdf, .docx, links). Sort it into Audience, Competitors, Ideas and hooks, Exercise form and safety, Visual style, Titles and SEO, and Music and sound. Show a preview of additions and conflicts, keep source and date, and save only what I accept.
Phase 3B: Simpler interface
Simplify navigation to Home, Videos, Channel Brain and Settings. Replace the nine project tabs with Plan, Create, Review and Publish. Give each screen one main action, use plain-language statuses and move fallbacks under Advanced. Keep every existing function reachable. Show me screen mockups and where each current feature will move before changing code.
Phase 3: Two gates and one packet
Replace the current approval steps with two gates. Gate 1, before any generation: idea, script, scenes, prompts, voiceover lines, credit estimate and exercise-form checkbox on one screen. Gate 2, after editing: video, thumbnail, SEO and disclosure. Editing an approved item reopens its gate. Generate the Production Packet as validated JSON, with one automatic repair attempt. Run every AI task from Kivn buttons through the existing Gemini, ChatGPT and Claude browser adapters, with manual paste as fallback.
Phase 4: Audio first and auto-edit
Restructure Kokoro TTS: per-scene lines, text cleanup, pronunciation list, cached WAV files and a timing file. Use the timing file for clip lengths, captions and a one-click timeline with music ducking. Remove dialogue from Flow prompts when Kokoro is selected.
Also add a Google Flow Music add-on: build an instrumental prompt from the video’s mood and length, open Flow Music with it pasted, and leave the generate click to me. Capture the download into a reusable music library with prompt, date and plan, then add it to the timeline with ducking and fade-out.
Phase 5: Publish and learn
Fill YouTube Studio from the approved Gate 2 package and stop at Publish. Save the published URL. Read analytics from YouTube Studio in the browser, link results to each video’s hook and topic, and propose Memory updates for my approval. Never invent metrics.
Phase 6: Analytics loop
Store per-video snapshots at 24 hours, 7 days and 28 days by reading each video’s YouTube Studio analytics pages in the browser, with a screenshot of each. Remind me on Home when one is due. Show views, viewed versus swiped away, average view duration, percentage viewed and subscribers gained where available. Propose evidence-backed changes for me to accept, label small samples, and never invent or estimate a metric.
Phase 7: Trend and creative engines
Add a Trend screen: search YouTube in the browser, read public view counts from competitor channels and rank videos by how far they beat their channel’s usual views. From one, propose 3 original concepts with keywords, then send the chosen one to the Script engine and Gate 1. Flag close copies. Everything runs from Kivn buttons.
Decisions for you
• Faceless character: one recurring character with the face kept out of frame, or a visible animated character? The first keeps the channel clearly faceless.
• Publishing rhythm: how many Shorts a week can you review properly? Start with 2 or 3.
• Flow clicks: keep them manual, as planned here, unless you decide the account risk is worth it after measuring the time they take.