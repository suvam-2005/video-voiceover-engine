# Video Voiceover Engine — Build Spec

Dec 4, 2026 · Suvam Das

## Overview

The user uploads a video of any length. The engine writes a voiceover script for the chosen ICP and language that fits the video's exact length, reads it aloud with Gemini TTS, and merges the voice into the video. Everything runs on one OpenRouter key plus ffmpeg on your server.

| Piece | Choice | Why | Rough cost per 60 s video |
| --- | --- | --- | --- |
| Orchestrator + script writer | Qwen3.8 Flash on OpenRouter (confirm the exact model slug on the models page) | Cheap ($0.15 in / $0.47 out per million tokens) and it can look at images and video, so the script can match what is on screen | Well under $0.01 |
| Voiceover | `google/gemini-3.8-flash-lite-tts` via OpenRouter's `/api/v1/audio/speech` | Cheapest Gemini voice; covers 100+ languages including Hindi | About $0.01 (60 s = 1,500 audio tokens; Google lists $6 per million until Dec 31, 2026, then $12) |
| Read video length, merge audio | ffmpeg / ffprobe | Free, runs inside your Docker container | $0 |

Backup voice model: `google/gemini-2.5-flash-tts`, if Hindi on Flash-Lite sounds weak in testing. Three facts from OpenRouter's docs shape the build:

- Gemini TTS returns raw PCM or WAV only (24 kHz mono). Asking for mp3 gives an error, so ffmpeg converts WAV to MP3.
- Tone directions go in the separate `instructions` field. Gemini 3.8 voices read the `input` text word for word, so a direction written there would be spoken aloud.
- There is no language field. The model detects the language from the script text, so Hindi must be written in Devanagari.

Sources: [OpenRouter TTS guide](https://openrouter.ai/docs/features/multimodal/tts) · [Google TTS pricing](https://cloud.google.com/text-to-speech/pricing) · [OpenRouter Qwen models](https://openrouter.ai/qwen/qwen-vl-plus)

## User flow

1. Upload video
2. Read video length (automatic, ffprobe)
3. Pick ICP (8 residential options)
4. Pick language (English / Hindi / Hinglish)
5. Project file (`video_generation.md`) found?
   - yes → use it
   - no → show a short question form
6. Watch the video and write the script
7. Voice it and fit it to the exact video length
8. Review: user reads the script and plays the audio
9. Proceed or Regenerate?
   - Regenerate → ask "Any specific requirement or instruction for me?" (Send or Skip) → back to step 6, new version
   - Proceed → step 10
10. Merge the voice into the video
11. User watches or downloads the final video

The live progress feed shows every step from 6 to 10 as it happens.

## Inputs the user gives

The engine asks for four things in order: ICP, language, project facts (only if `video_generation.md` is missing), and the call to action. The video length is read automatically and never asked.

### ICP list (residential)

Store these as a fixed list in the backend. Each ICP carries a short focus hint that goes into the script prompt, so Qwen knows what this buyer cares about.

| # | ICP | What the script should lean on |
| --- | --- | --- |
| 1 | First-time buyer | Owning a first home, manageable budget, trusted developer, RERA |
| 2 | Family upgrade (1 BHK → 2 BHK → 3 BHK) | More space, kids' facilities, schools nearby, safety |
| 3 | Lifestyle upgrade (₹2–5 Cr) | Design, privacy, quality finishes, premium address |
| 4 | First-time investor | Clear pricing, location growth drivers, developer trust; no promised returns |
| 5 | Seasoned investor | Hard numbers: price per sq ft, payment plan, documented demand; short and factual |
| 6 | NRIs (investment) | Buying from abroad with confidence, transparent process, developer credibility |
| 7 | NRI home buyers | A home to come back to, family nearby, hassle-free remote purchase |
| 8 | Second home | Getaway feel, nature, views, weekend living |

### Language

Three buttons: **English**, **Hindi**, **Hinglish**.

- Hindi is written fully in Devanagari, so the voice model picks up Hindi.
- Hinglish is written with Hindi words in Devanagari and English property words (BHK, clubhouse, RERA) in English letters. Test this against all-Roman Hinglish in Phase 3; keep whichever sounds more natural.

### Project facts: file first, questions only if needed

If the project has a `video_generation.md`, the engine reads it and asks nothing here. If not, it shows one short form (not a chat, one question at a time). These are the only fields from `video_generation.md` a voiceover needs:

**Required**

1. Project name
2. Developer / builder name
3. Location (locality and city)
4. Property type and configurations (for example, 2 and 3 BHK apartments)
5. Two or three highlights to mention (location, amenities, design)
6. Possession status or expected possession date
7. Call to action: WhatsApp enquiry, site visit, brochure, or pricing enquiry
8. Contact to show or say (WhatsApp number, phone, or website)

**Optional (each has a Skip button)**

1. Starting price and payment plan
2. RERA registration number
3. Developer track record (years, projects delivered)
4. Anything the script must not say

**Extra optional field by ICP**

- Investors (4, 5, 6): documented rental or demand data. Leave blank and the script says nothing about returns.
- NRIs (6, 7): NRI support offered (remote booking, NRI loans).
- Second home (8): views or natural surroundings.

The answers are saved as a small `video_generation.md` for that project, so the next video for the same project skips the form.

The skill expects a hook length and a campaign objective. The engine sets the hook automatically from video length (see Script generation) and takes the objective from required question 7.

## Script generation

Qwen is called twice per script: once to look at the video, once to write. The steps between are plain backend code, not decided by the AI. A fixed pipeline is cheaper, easier to debug, and gives clean progress messages.

### Call 1: look at the video (scene list)

Without this step, the voice could talk about the pool while the screen shows a bedroom.

1. ffmpeg pulls frames at scene changes, plus one frame every 3 s as a fallback. Cap at about 40 frames, each 512 px wide.
2. Qwen gets the frames with their timestamps and returns a scene list: `[{start, end, what_is_shown}]`.
3. The scene list is cached per video, so a regenerate does not repeat this call.

### Call 2: write the script

**System prompt** = `SKILL.md` word for word, followed by a short engine addendum. The addendum changes the parts of the skill that do not fit this product:

- **No hook-picking pause.** The skill normally offers three hook ideas and waits. Here, Qwen picks the strongest one itself and reports which category it chose. The skill already allows this when a complete script is requested.
- **Any video length.** The skill is written for 30, 45 or 60 s. The addendum gives a target length in seconds and a word budget (see Exact length). Hook = about 10% of the video, between 3 and 10 s. Use 2–3 selling points per 60 s, so a 2-minute video gets 4–6.
- **The video is fixed.** The skill's "suggested visual" column becomes "matches scene". Each line is timed to the scene list, and Qwen must not describe anything that is not on screen.
- **JSON output only**, not the skill's tables, so the backend can read it.
- **Components:** `video_generation.md` lists 7 components and the skill lists 6. The skill's 6 win.

**User prompt** = ICP name and its focus hint, language, video length, word budget, scene list, project facts (file or form answers), and CTA plus contact.

**Output shape**

```
{
  "hook_category": "Location and connectivity",
  "central_proposition": "one sentence",
  "segments": [
    {"component": "hook", "start": 0.0, "end": 4.5, "text": "...", "scene": "aerial of towers"}
  ],
  "word_count": 112,
  "accuracy_notes": ["Price left out: not in project facts"]
}
```

The UI shows the script by segment with timestamps, then the accuracy notes in a fold-out under it.

### Regenerate

Regenerate opens a box: "Any specific requirement or instruction for me?" with **Send** and **Skip**.

- **Send:** the user's note plus the previous script go into the prompt, with the line "apply this change, keep what was not mentioned".
- **Skip:** the previous script goes in with "write a clearly different version: different hook category or angle, same facts".
- Every version is saved (v1, v2, v3…), so the user can go back to an earlier one.

## Exact length matching

An AI cannot write text that speaks for exactly 47.3 s. So the engine aims close with a word budget, measures the real audio, fixes each segment that misses, and pads the final track to the exact video length.

1. **Speaking window.** Speech starts at 0.3 s and ends about 1 s before the video ends, so the last frame is not cut mid-word.
2. **Word budget.** Words = speaking seconds × speaking rate. Starting rates: English 2.5 words/s, Hinglish 2.3, Hindi 2.2. After every job, save the measured rate for that language and voice and use the running average, so budgets improve over time.
3. **One voice clip per segment.** Each segment is voiced separately (calls run in parallel), so each clip can be placed at its scene's start time. This keeps the voice in sync with what is on screen.
4. **Measure and fix each clip** with ffprobe, after trimming the silence Gemini adds at the start and end:
   - Fits its slot: keep it.
   - Up to 10% too long: speed it up slightly with ffmpeg `atempo` (at most 1.10×, which still sounds natural).
   - More than 10% too long: ask Qwen to cut that one segment by N words, then voice it again. Maximum 2 retries, then use `atempo` up to 1.15× and flag it.
   - More than 25% too short: ask Qwen to add a few words. A little silence is fine.
5. **Assemble.** Place each clip at its start time on one track, pad with silence to the exact video duration, and save as WAV and MP3.
6. **Final check.** Audio length must equal video length within 0.05 s, or the job fails with a clear message.

Do not rely on a TTS speed setting. OpenRouter's guide does not say whether Gemini honours `speed`, so all timing fixes are done in ffmpeg.

The script shown to the user is always the final, fixed version, so what they read matches what they hear.

## Voiceover and merge

### Voice call (one per segment)

```
POST https://openrouter.ai/api/v1/audio/speech
Authorization: Bearer $OPENROUTER_API_KEY

{
  "model": "google/gemini-3.8-flash-lite-tts",
  "input": "<segment text only>",
  "voice": "Kore",
  "response_format": "wav",
  "instructions": "Warm, confident Indian real-estate ad voiceover. Clear and unhurried."
}
```

- The reply is raw audio bytes. Write it straight to a file and never parse it as JSON.
- Use the same voice for every segment and every regenerate, so the video has one consistent narrator.
- Set the default voice in `.env`. A male/female choice can come later.
- The tone line in `instructions` changes by ICP. For example, it is calmer and more premium for Lifestyle upgrade, and more direct for Seasoned investor.

### Merge with the video

The video stream is copied, not re-encoded, so merging takes seconds and quality does not drop. ffprobe first checks whether the uploaded video already has sound.

**Video has no sound:**

```
ffmpeg -i input.mp4 -i voice.wav -map 0:v -map 1:a \
  -c:v copy -c:a aac -b:a 192k -movflags +faststart output.mp4
```

**Video has music or ambient sound** (default: keep it at 20% under the voice; a toggle lets the user remove it):

```
ffmpeg -i input.mp4 -i voice.wav -filter_complex \
  "[0:a]volume=0.2[bg];[1:a]loudnorm=I=-16[vo];[bg][vo]amix=inputs=2:duration=first:normalize=0[a]" \
  -map 0:v -map "[a]" -c:v copy -c:a aac -b:a 192k -movflags +faststart output.mp4
```

`loudnorm` sets the voice to a level that suits social platforms. `+faststart` lets the browser start playing before the whole file has loaded.

The result page shows a video player plus **Download video** and **Download MP3** buttons.

## Architecture

The build uses the usual stack: FastAPI, React + Vite + TypeScript + Tailwind, PostgreSQL, and Redis, all in Docker. The heavy work runs in a background worker (arq on Redis), so a page refresh or a new tab never stops a job.

### Live progress feed (Claude-style)

Every step the pipeline takes sends a progress event. The page shows these as a live list: a spinner on the current step, a tick on finished ones, and a fold-out with details, similar to how Claude shows its work.

- **How it travels:** the worker saves each event to the database and publishes it on Redis. The browser listens on `GET /jobs/{id}/events` (Server-Sent Events). On refresh, saved events are replayed first, so the list rebuilds instantly.
- **Event shape:** `{stage, status: started | done | failed, message, detail, percent, time}`
- **Errors** are shown in plain words with a **Retry this step** button, for example "Voice service did not respond. Retry?"

Example messages, in the order a user would see them:

1. Reading your video — 1 min 12 s, vertical 1080×1920, has background music
2. Looking for the project file — not found, a few quick questions needed
3. Watching the video — pulled 24 frames
4. Understanding the scenes — found 9 scenes (aerial view, lobby, pool, 2 BHK interior…)
5. Reading the project facts and storytelling rules
6. Choosing the best opening for First-time buyer — picked Location and connectivity
7. Writing the script (version 1, Hinglish) — 148 words for 70 s of speech
8. Generating voice — segment 3 of 7
9. Checking timing — segment 4 ran 1.2 s long, shortening it
10. Building the audio track — 72.0 s, matches the video
11. Adding the voice to your video
12. Done — ready to watch and download

### API endpoints

| Method | Path | Does |
| --- | --- | --- |
| GET | `/icps` | The 8 ICPs with focus hints |
| POST | `/projects` | Create a project, with optional `video_generation.md` upload |
| POST | `/jobs` | Upload a video for a project; returns job id, duration, has-sound flag |
| POST | `/jobs/{id}/inputs` | ICP, language, form answers, CTA |
| POST | `/jobs/{id}/generate` | Start script + voice (version 1) |
| POST | `/jobs/{id}/regenerate` | Body: `{instruction}` or `{instruction: null}` for Skip |
| POST | `/jobs/{id}/proceed` | Body: `{version, keep_original_audio}`; starts the merge |
| GET | `/jobs/{id}` | Current state, all script versions, output links |
| GET | `/jobs/{id}/events` | Live progress stream (SSE) |

**Job states:** uploaded → awaiting_inputs → generating → review → merging → done (or failed).

### Database tables

| Table | Main fields |
| --- | --- |
| `projects` | id, name, knowledge_md (text, nullable) |
| `jobs` | id, project_id, video_path, duration_s, has_audio, icp, language, answers (jsonb), scenes (jsonb), state |
| `script_versions` | id, job_id, version, instruction, script (jsonb), wav_path, mp3_path |
| `job_events` | id, job_id, stage, status, message, detail, created_at |
| `voice_rates` | language, voice, avg_words_per_s, samples |

### Folder layout

```
backend/
  app/main.py, api/, worker.py
  app/pipeline/  probe.py  frames.py  scenes.py  script.py
                 tts.py  timing.py  merge.py  events.py
  app/prompts/   SKILL.md  engine_addendum.md  icps.json
frontend/src/
  pages/  components/ProgressFeed.tsx  ScriptView.tsx  QuestionForm.tsx
storage/jobs/{job_id}/  input.mp4  frames/  clips/  voice_v1.wav  voice_v1.mp3  output.mp4
```

`SKILL.md` lives in the prompts folder and is loaded on every script call, so editing it changes the engine's behaviour without code changes. The backend Docker image must include ffmpeg.

## Build phases

Build in 7 phases. Each one ends with something the user can click and test. Finish and test one phase before starting the next.

1. **Skeleton and progress feed.** Docker Compose (api, worker, postgres, redis, frontend), with ffmpeg in the image. Video upload, duration read by ffprobe, job states, and the live progress feed working end to end. Test: upload a video and see "Reading your video — 1 min 12 s" appear live.
2. **Inputs.** ICP picker, language buttons, project file detection, question form, and saving the answers as `video_generation.md`.
3. **Script.** Frames to scene list, SKILL.md plus addendum prompt, and a JSON check that retries once if the reply is broken. Shows the script view. Test: one video × 3 ICPs × 3 languages.
4. **Voice and timing.** One voice clip per segment, the measure-and-fix loop, track assembly, MP3, and an audio player. Unit tests for `timing.py`. Test with 30 s, 60 s and 2 min videos: audio must match within 0.05 s.
5. **Review loop.** Proceed, Regenerate with instruction or Skip, and version history.
6. **Merge and delivery.** ffmpeg merge, keep/remove original sound toggle, player, and download buttons.
7. **Deploy to the Hostinger VPS.** Add to the existing Docker networks. Raise the upload size limit on the reverse proxy (for example, 500 MB). Auto-delete job files after 7 days.

## Risks to watch

- **Numbers and names in Hindi.** The voice may misread "2 BHK" or a project name. Have Qwen write numbers the way they should be spoken, and add an optional "how to pronounce the project name" field.
- **Made-up facts.** The skill forbids them. As a second check, the backend flags any number in the script that does not appear in the project facts.
- **Preview voice model.** Gemini 3.8 Flash-Lite TTS is a preview, and Google's price doubles on Jan 1, 2027 (still about $0.02 a minute). Keep model names in `.env` so a swap is a one-line change.
- **Very long videos.** Cap uploads at 5 minutes for the first version. Longer videos mean many more voice calls and retries.

## Settings (.env)

```
OPENROUTER_API_KEY=
QWEN_MODEL=          # exact Qwen3.8 Flash id from openrouter.ai/models
TTS_MODEL=google/gemini-3.8-flash-lite-tts
TTS_VOICE=Kore
MAX_VIDEO_SECONDS=300
```