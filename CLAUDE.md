# Video Voiceover Engine — Project Rules

## The main rule: one phase at a time

- The build has 7 phases, defined in `BUILD_SPEC.md` → "Build phases".
- Work on **one phase only**. Plan it, get approval, build it, then **stop**.
- After finishing a phase, give the user: what was built, how to run it, and the exact test steps from the spec. Then wait.
- Do **not** start the next phase, or add anything from a later phase, until the user says the current phase passed testing.
- If something from a later phase seems needed now, ask first; leave a stub at most.
- Commit after each phase passes, with the message "Phase N: <name>".

## Source documents (read before each phase)

| File | Role |
| --- | --- |
| `BUILD_SPEC.md` | The single source of truth for what to build: flow, API, DB tables, folder layout, phases. |
| `SKILL.md` | The script-writing system prompt. Copied **word for word** into `backend/app/prompts/SKILL.md`. Never rewrite or "improve" it; product-specific changes go in `engine_addendum.md`. |
| `video_generation.md` | Master schema for a project's knowledge file. Its 7-component list is overridden: **SKILL.md's 6 components win.** |

If the spec is unclear or two documents conflict, ask; don't guess.

## Stack (fixed — don't swap without asking)

- Backend: FastAPI (Python), arq worker on Redis, PostgreSQL.
- Frontend: React + Vite + TypeScript + Tailwind.
- Everything runs in Docker Compose; ffmpeg/ffprobe live in the backend image (not required on the host).
- AI: one OpenRouter key. Script = Qwen (`QWEN_MODEL`), voice = Gemini TTS (`TTS_MODEL`). Model names and voice always come from `.env`, never hard-coded.

## Engineering rules

- Follow the folder layout, endpoints, job states, table names and event shape in `BUILD_SPEC.md` exactly.
- The pipeline is plain backend code with fixed steps; the AI is only called where the spec says (2 Qwen calls per script, 1 TTS call per segment).
- Every pipeline step emits a progress event `{stage, status, message, detail, percent, time}`: saved to `job_events` **and** published on Redis. User-facing messages are plain English, like the examples in the spec.
- Timing fixes are done in ffmpeg (`atempo`, padding), never via a TTS speed setting.
- TTS replies are raw audio bytes: write to file, never parse as JSON. Request `wav`, convert to MP3 with ffmpeg.
- Hindi is written in Devanagari (no language field exists in the TTS API).
- Never invent project facts in prompts, fixtures or test data.
- Secrets live in `.env` (git-ignored); keep a `.env.example` with empty values.
- Upload cap: `MAX_VIDEO_SECONDS` (300 s for v1).
- Job files live under `storage/jobs/{job_id}/`.

## Changes after Phase 6 (before Phase 7)

The same rule applies: one change at a time, plan → approval → build → stop for testing → commit.

- **Change 1 of 2 — API tool for the AI orchestrator.** REST (`/v1/...`) and Socket.IO requests, fully automatic flow (script → voice → fit → red-flag rescue → auto-proceed → merge), results by Socket.IO events, signed webhook and polling, signed download links, API keys, queue with positions, validate-only call, AI tool definitions (OpenAI + Anthropic) in `tools/`, `API.md`, test client. The web page stays as an internal testing console; API jobs are view-only there. Spec of record: the approved Change 1 plan in this conversation.
- **Change 2 of 2 — background music chosen from the video's content, and a shift from line-by-line sync to storytelling.** Not started. Keep Change 1's API stable for it: the files, summary, cost, warnings, notes and status/events are the promise; `script.format` details may change; only add fields.

## Later phases

Notes agreed with the user for phases not yet started. Do them in that phase, not before.

- **Phase 3:** when a project's video_generation.md was uploaded, check it has the 5 required facts (name, developer, location, property type/configurations, highlights). Possession is optional (user decision, 2026-12-05): left out, the script says nothing about it. If any are missing, ask only for those before writing the script.

## Working style

- Keep changes inside this folder.
- Prefer small, readable modules over clever abstractions.
- Add tests where the spec asks for them (e.g. `timing.py` unit tests in Phase 4).
- Run the stack and verify a phase works before reporting it done; report failures honestly.
- Only commit at the end of a passed phase (see above), or when asked. Never push unless asked.
