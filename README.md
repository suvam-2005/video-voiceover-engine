# Video Voiceover Engine

Give it a real-estate video and the project's facts. It writes a script for the buyer you choose,
voices it, adds background music, and gives you back:

- the **finished video** (MP4) with the voiceover (and music) on it,
- the **voiceover audio** (MP3),
- the **script** (TXT), plus notes on anything it left out and why.

Scripts follow two rule books: `SKILL.md` decides what is true and relevant for the buyer type,
`REEL_STYLE.md` decides how the story is told. Every claim is checked against the project facts
before the voice is made.

You can use it two ways:

- **As a platform**: the web console at http://localhost:5173 (a person clicks through it).
- **As a tool**: an AI orchestrator calls the API (`/v1/...`) and gets the files back automatically.
  A separate test chat app that does this is in the companion repo `video-voiceover-engine-test`.

Stack: FastAPI (Python) + an arq worker on Redis + PostgreSQL, a React (Vite, TypeScript, Tailwind)
console, ffmpeg for audio and video, and one OpenRouter key for the AI (Qwen for scripts, Gemini TTS for
the voice). All of it runs in Docker Compose.

The examples use **Seabreeze Residences by Example Developers (Goa)**: a made-up sample project. It
is not a real project or developer, and the phone number `+91 90000 00000` is a placeholder.

---

## 1. Set up, start, stop

Everything runs in Docker. You need Docker Desktop (or Docker Engine with Compose); nothing else on
your computer.

### First-time setup

1. Clone the repo and open a terminal in its folder.
2. Copy `.env.example` to `.env` and fill in at least:
   - `OPENROUTER_API_KEY`: your OpenRouter key (https://openrouter.ai/keys).
   - `POSTGRES_PASSWORD`: a strong password you choose, **and the same password** in place of
     `CHANGE_ME` in `DATABASE_URL`.
   - `API_KEYS`: at least one caller key for the API, e.g. `orchestrator:<long random string>`.
   - `WEBHOOK_SECRET` and `FILE_URL_SECRET`: two different long random strings.

   To make a random value: `python -c "import secrets; print(secrets.token_hex(24))"`.
3. Download the music library: `bash tools/get_music.sh` (see "Music library" below for Windows).
   Until you do, reel videos are made without music (keeping the video's own sound under the voice),
   with a warning.
4. Start it: `docker compose up -d --build`. The database tables are created on the first start.

### Everyday commands

| What | Command (in this folder) |
|---|---|
| First start | `docker compose up -d --build` |
| Start | `docker compose up -d` |
| Stop | `docker compose stop` |
| See what's running | `docker compose ps` |
| Logs | `docker compose logs -f api worker` |
| Update after pulling new code | `docker compose up -d --build` (database changes apply on start) |

Then open:

- Console: http://localhost:5173
- API: http://localhost:8000 (health: http://localhost:8000/v1/health)
- API docs you can try in the browser (Swagger): http://localhost:8000/docs
  (click **Authorize**, paste your API key, then "Try it out" on any `/v1` endpoint)

Containers restart by themselves if they crash or stop responding.

### Settings (`.env`)

Copy `.env.example` to `.env` and fill it in. Never share or commit `.env` (it is in `.gitignore`).
Every setting is listed in `.env.example` with a short comment.

| Setting | What it is |
|---|---|
| `OPENROUTER_API_KEY` | **Required.** The one AI key (scripts, voice, checks). |
| `QWEN_MODEL`, `QWEN_REASONING`, `TTS_MODEL`, `TTS_VOICE` | Which AI models, how much the script model thinks, and the default voice. Model names always come from here, never from the code. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL` | **Required.** The database login. Choose your own strong password and use it in both `POSTGRES_PASSWORD` and `DATABASE_URL`. |
| `REDIS_URL`, `STORAGE_DIR`, `MUSIC_LIBRARY_DIR` | Queue address and folders inside the containers (keep the defaults with Docker Compose). |
| `API_KEYS` | **Required for the API.** Keys for callers, as `name:key` pairs, comma-separated. Each orchestrator gets its own. |
| `WEBHOOK_SECRET` | Signs webhook calls so the orchestrator can check they came from here. |
| `FILE_URL_SECRET` | Signs the time-limited download links. Keep it private. |
| `PUBLIC_BASE_URL` | This server's address, used in download links (default `http://localhost:8000`). |
| `MAX_VIDEO_SECONDS`, `MAX_UPLOAD_MB` | Video limits (5 minutes, 500 MB). |
| `MAX_CONCURRENT_JOBS`, `MAX_QUEUED_JOBS` | How many API jobs run at once (2) and may wait (50). |
| `DOWNLOAD_URL_TTL_HOURS` | How long download links work (24 h). |
| `VIDEO_FETCH_TIMEOUT_S` | How long to wait when downloading a `video_url` (120 s). |
| `WEBHOOK_ALLOWED_HOSTS` | Webhook hosts allowed even on private addresses (e.g. an orchestrator on the same server). |
| `CLEANUP_AFTER_DAYS` | Delete job files after this many days without activity (0 = never). |

Restart after changing `.env`: `docker compose up -d`.

### Music library (not in git)

Background music comes from a library of AI-generated instrumental tracks, built once with
`tools/music_gen/lyria_build.py` (see `music_library/README.md`). The engine never calls a music
service per video.

- **In git:** `music_library/library.json` (every track's mood, tempo, length, source and prompt) and
  `music_library/README.md`.
- **Not in git:** the MP3 files themselves (`music_library/*.mp3`, and the `_raw/` build folder), because
  of their size. They are attached to the GitHub Release
  [`music-library-v1`](https://github.com/suvam-2005/video-voiceover-engine/releases/tag/music-library-v1)
  as `music_library_v1.zip` (57 MP3s + `library.json`, about 400 MB). You can also build your own library
  with the script.
- **Download them** into `music_library/` with:

  ```bash
  bash tools/get_music.sh
  ```

  It downloads the zip, checks its SHA-256 and unzips it (with `unzip`, or Python if `unzip` isn't
  installed). Files with the same names are replaced. No restart is needed.

  **Windows:** run the same command in Git Bash, or in PowerShell from the repo folder:

  ```powershell
  $ProgressPreference = 'SilentlyContinue'   # makes the download much faster
  $zip = "$env:TEMP\music_library_v1.zip"
  Invoke-WebRequest https://github.com/suvam-2005/video-voiceover-engine/releases/download/music-library-v1/music_library_v1.zip -OutFile $zip
  (Get-FileHash $zip -Algorithm SHA256).Hash   # should be 97A9AB3134473D08931CEAB9F5BD2E72D0EA36D084EBD6F4DD28F7680C4EAA8E
  Expand-Archive $zip -DestinationPath music_library -Force
  Remove-Item $zip
  ```
- **If a track's MP3 is missing**, the job doesn't fail: the voiceover is made **without music**.
  If the video has its own sound, that sound is **kept and ducked under the voice** (as for a video
  without music: quiet while the voice speaks, louder in the pauses). The warning "Music track … is
  missing from the library; made without music. The video's original sound is kept, ducked under the
  voice." appears in the live feed, in the job details (the console) and in the API result's
  `warnings` (the second sentence only when the sound is kept). A request that explicitly sends
  `"keep_original_audio": false` still gets voice only.

### Deploying to a server

- Use your **own strong, unique passwords and secrets** on the server: `POSTGRES_PASSWORD` (and the
  same in `DATABASE_URL`), `API_KEYS`, `WEBHOOK_SECRET`, `FILE_URL_SECRET`. **Never use example values.**
- Set `PUBLIC_BASE_URL` to the server's public address (download links use it) and put HTTPS in front.
- Don't publish the database or Redis ports; only the API (8000) needs to be reachable, and the console
  (5173) only if you want it to be.
- Set `CLEANUP_AFTER_DAYS` (e.g. 7) so old job files are deleted.

---

## 2. Using it as a platform (the console)

1. Open http://localhost:5173. Choose or create a **project** (fill in its facts once, or upload its
   `video_generation.md`). The project also holds the **pronunciation** guide, e.g. `Candolim = "kan-DOH-lim"`.
2. **Upload the video.** The console reads it (length, picture, sound).
3. **Inputs**: buyer type (ICP), language, **mood**, voiceover style (Reel or Synced), background
   music (On/Off), call to action and contact, and optionally the voice and an extra direction for
   the script. Save, then **Generate**.
4. Watch the steps live: reading the facts, choosing the music, writing the script, checking every
   claim against the facts, voicing, timing, mixing.
5. **Review**: read the script, play "Voice + music", "Voice only" and "Music only". Ask for a change
   ("Send" with a note) or a different version ("Skip"). Try another voice.
6. **Proceed** with the version you like, then **merge**: choose whether to keep the video's own sound
   (off by default when there is music), and download the video, MP3 and TXT.

Extra pages (top right): **Music library** (listen, switch a track off), **API tester** (section 4),
and **Settings** (default voice, Hinglish style).

---

## 3. Using it as a tool (an AI orchestrator)

Every call needs the header `X-API-Key: <your key>`.

1. **Video**: upload it with `POST /v1/uploads` (form field `file`) → you get an `upload_id`.
   Or pass a public `video_url` instead (private-network addresses are refused).
2. **Start**: `POST /v1/voiceovers` with the JSON request (section 5) → `202 {"id": "…", "status": "queued"}`.
   Check a request first, for free, with `POST /v1/voiceovers/validate`.
3. **Follow it**, any of:
   - **Socket.IO** on the same port (path `/socket.io`): connect with `auth={"api_key": "…"}`, emit
     `voiceover:subscribe {id}` (or create with `voiceover:create`), receive `voiceover:progress`,
     then `voiceover:done` or `voiceover:failed`.
   - **Webhook**: put a `callback_url` in the request. You get `voiceover.done` / `voiceover.failed`,
     signed with `WEBHOOK_SECRET` (header `X-Voiceover-Signature: t=…,v1=…`, HMAC-SHA256 of `t.body`).
   - **Polling**: `GET /v1/voiceovers/{id}`.
4. **Result**: the voiceover object (section 6) with signed download links for the MP4, MP3 and TXT.

Also: `POST /v1/voiceovers/{id}/regenerate` (a new version, optionally with an `instruction`),
`POST /v1/voiceovers/{id}/cancel`, `GET /v1/examples` (ready requests).

**Preview mode** (listen before the video is made): add `"mode": "preview"` to the request. The job
stops when the script and the voice + music audio are ready: status `preview_ready`, event
`voiceover:preview_ready` (and webhook `voiceover.preview_ready`) with the script and
`preview.audio_url`. It then waits, without taking a job slot. Next:
- `POST /v1/voiceovers/{id}/approve` (no body) → the final video is made → `voiceover:done`.
- `POST /v1/voiceovers/{id}/regenerate` with `{"instruction": "…"}` or `{}` (fresh angle) →
  a new version, back to `preview_ready`.
- `POST /v1/voiceovers/{id}/cancel` → cancelled.

**Tool definitions for AI agents** are in `tools/`: `openai_tools.json` (function calling) and
`anthropic_tools.json` (tool use). They describe every field and value. Full API details: `API.md`.

**Ready requests** are in `examples/` (`request_minimal.json`, `request_full.json`, `request_hindi.json`,
`request_hinglish.json`, `request_music_off.json`, `request_preview.json`, `request_synced.json`). Replace `upload_id`, then
send them with Postman, curl, the API tester page, or the test client:

```
docker compose exec api python /tools/voiceover_client.py --key YOUR_KEY \
    --file /storage/my_video.mp4 --request /examples/request_hinglish.json
```

---

## 4. The API tester page

Console → **API tester** (top right). No code needed:

1. Paste your API key (kept only in this browser tab).
2. Choose a video: it is uploaded with `/v1/uploads` and the `upload_id` is filled in for you.
3. Pick a ready example from the list (minimal, full, Hindi, Hinglish, music off, preview, synced) and edit the JSON.
4. **Validate** (free, nothing is created) or **Send** (starts a real job).
5. Watch the live Socket.IO events, then the final result JSON with clickable download links.
   With `"mode": "preview"` it first shows the preview: an audio player, **Approve** and
   **Regenerate** (with an optional instruction).

---

## 5. The request (JSON)

Required fields must be sent. **Optional fields can be left out or sent as `null`: the default
applies (or the feature is skipped) and nothing breaks.** **Unknown or misspelled fields are refused**
with a `422 validation_error` naming the field, so a typo never goes unnoticed.

| Field | Type | Required | Allowed values | Default when left out |
|---|---|---|---|---|
| `upload_id` | string | one of these two | from `POST /v1/uploads` (single use, yours only) | — |
| `video_url` | string | one of these two | public `http(s)` URL of the video | — |
| `icp` | string | **yes** | `first_time_buyer`, `family_upgrade`, `lifestyle_upgrade`, `first_time_investor`, `seasoned_investor`, `nri_investment`, `nri_home_buyer`, `second_home` | — |
| `language` | string | **yes** | `hinglish`, `hindi`, `english` (we recommend Hinglish or Hindi for Indian buyers) | — |
| `project` | object | **yes** | `{"facts": {...}}` **or** `{"knowledge_md": "..."}`; optional `name` | — |
| `cta` | string | **yes** | `whatsapp` (WhatsApp enquiry), `site_visit`, `brochure`, `pricing` | — |
| `contact` | string | **yes** | 10-digit Indian mobile (with or without +91), website or email; `whatsapp` and `site_visit` need a mobile | — |
| `hinglish_style` | string | no | Hinglish only: `devanagari_mix` (Hindi words written in Devanagari for the voice, so they sound Hindi) or `all_roman` (only if you really want it) | `devanagari_mix` |
| `mood` | string | no | `auto`, `energetic`, `luxurious`, `warm`, `calm`, `professional`, `family`, `indian` | `auto` |
| `style` | string | no | `reel` (story-first, one take, music), `synced` (line by line to the scenes) | `reel` |
| `music` | string or object | no | `"auto"`, `"none"`, or `{"mood": "<library music mood>"}` (expert override) | `"auto"` for reel, `"none"` for synced |
| `keep_original_audio` | boolean | no | `true` / `false` | `false` with music (voice + music only), `true` without music (also when a missing music file means no music) |
| `voice` | string | no | one of the 30 Gemini voices, e.g. `Kore` (firm), `Puck` (upbeat), `Charon` (informative), `Aoede` (breezy) | server default (`TTS_VOICE`) |
| `pronunciation` | string | no | how to say names, e.g. `Candolim = "kan-DOH-lim"` (several: separate with `;`); text without `=` means how to say the project name (max 200). **Voice only:** the spoken text uses this spelling, the written script always keeps the normal spelling | none |
| `mode` | string | no | `final` (straight to the video) or `preview` (stop at `preview_ready` with the script and audio; then approve or regenerate) | `final` |
| `instruction` | string | no | extra direction for the script, e.g. "Mention the pools early" (can't add facts; max 1000) | none |
| `callback_url` | string | no | public `http(s)` address for the webhook | no webhook |
| `client_reference` | string | no | your own label, sent back in every event (max 200) | none |
| `idempotency_key` | string | no | same key + same body returns the earlier job instead of a new one (max 200); also accepted as the `Idempotency-Key` header | none |

**`project.facts`**: each fact is a string, or `null` to skip an optional one.

| Fact | Required | Notes |
|---|---|---|
| `project_name`, `developer`, `location`, `property_type`, `highlights` | **yes** | The 5 key facts. Mark a developer's own claim like "(developer's own claim)" and the script will name the developer when it uses it. |
| `possession` | no | **Optional.** Possession status or date, e.g. "Ready to move". Left out, `null` or blank = the script says nothing about possession. |
| `price_payment`, `rera`, `track_record`, `must_not_say` | no | Left out or `null` = the script says nothing about it. |
| `demand_data` | no | Used for `first_time_investor`, `seasoned_investor`, `nri_investment`. |
| `nri_support` | no | Used for `nri_investment`, `nri_home_buyer`. |
| `views` | no | Used for `second_home`. |

**`project.knowledge_md`**: the full text of a `video_generation.md` file instead of `facts`. If it lacks
some key facts the job fails with `missing_facts`; resend with `project.facts_supplement` holding only those.

### Minimal example (only the required fields)

```json
{
  "upload_id": "upl_REPLACE_WITH_YOUR_UPLOAD_ID",
  "icp": "second_home",
  "language": "hinglish",
  "project": {"facts": {
    "project_name": "Seabreeze Residences",
    "developer": "Example Developers",
    "location": "Candolim, Goa",
    "property_type": "2 and 3 BHK apartments and 4 BHK penthouses with private pools, 180 homes across three mid-rise buildings",
    "highlights": "Sea views from every home; rooftop infinity pool; the beach a short walk away; clubhouse with gym and co-working space; the first sea-facing project by Example Developers in Goa (developer's own claim)"
  }},
  "cta": "whatsapp",
  "contact": "+91 90000 00000"
}
```

### Full example (every field)

```json
{
  "upload_id": "upl_REPLACE_WITH_YOUR_UPLOAD_ID",
  "icp": "lifestyle_upgrade",
  "language": "hinglish",
  "project": {"name": "Seabreeze", "facts": {
    "project_name": "Seabreeze Residences",
    "developer": "Example Developers",
    "location": "Candolim, Goa",
    "property_type": "2 and 3 BHK apartments and 4 BHK penthouses with private pools, 180 homes across three mid-rise buildings",
    "highlights": "Sea views from every home; rooftop infinity pool; the beach a short walk away; clubhouse with gym and co-working space; the first sea-facing project by Example Developers in Goa (developer's own claim)",
    "possession": null, "price_payment": null, "rera": null, "track_record": null, "must_not_say": null, "views": null
  }},
  "cta": "whatsapp",
  "contact": "+91 90000 00000",
  "voice": "Kore",
  "pronunciation": "Candolim = \"kan-DOH-lim\"",
  "style": "reel",
  "mood": "luxurious",
  "hinglish_style": "devanagari_mix",
  "music": "auto",
  "mode": "final",
  "keep_original_audio": false,
  "instruction": "Mention the private pools early.",
  "callback_url": "https://example.com/hooks/voiceover",
  "client_reference": "seabreeze/full-example",
  "idempotency_key": "seabreeze-full-example-001"
}
```

The contact `+91 90000 00000` in these examples is a **test number**: replace it before real use.
(`video_url` is the other video source; send it instead of `upload_id`.)

---

## 6. The response

`POST /v1/voiceovers` answers `202 {"id": "…", "status": "queued", "queue_position": 1, ...}`.
When finished, the voiceover object (from `GET /v1/voiceovers/{id}`, `voiceover:done` or the webhook):

```json
{
  "id": "4f0c2c1e-…",
  "status": "done",
  "client_reference": "seabreeze/full-example",
  "version": 1,
  "files": {
    "video_url": "http://localhost:8000/v1/files/4f0c…/12/video?exp=…&sig=…",
    "audio_url": "http://localhost:8000/v1/files/4f0c…/12/audio?exp=…&sig=…",
    "script_url": "http://localhost:8000/v1/files/4f0c…/12/script?exp=…&sig=…",
    "file_name": "Seabreeze_LifestyleUpgrade_Hinglish_Luxurious_v1",
    "expires_at": "…"
  },
  "summary": {
    "language": "hinglish", "icp": "lifestyle_upgrade", "voice": "Kore",
    "voiceover_style": "reel",
    "mood": {"id": "luxurious", "label": "Luxurious & elegant", "music_moods": ["elegant_cinematic"]},
    "music": {"track_id": "lu-02", "mood": "elegant_cinematic", "bpm": 122, "energy": 3},
    "duration_s": 73.05, "original_audio": "removed"
  },
  "cost_usd": {"total": 0.0262, "script": 0.0131, "voice": 0.0126, "other": 0.0005},
  "warnings": [],
  "accuracy_notes": ["No price mentioned — not available in project facts."],
  "script": {"format": "reel-v1", "lines": [{"component": "hook", "text": "…", "spoken": "…"}]},
  "error": null
}
```

`status` is one of `queued`, `processing`, `preview_ready` (preview mode only), `done`, `failed`, `cancelled`. All fields: `API.md` section 5.

### Error codes

Request errors look like `{"error": {"code": "…", "message": "…", "fields": {…}}}`:

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_json` | The body isn't JSON |
| 401 | `unauthorized` | Missing or wrong API key |
| 403 | `link_expired_or_invalid` | Download link expired or altered |
| 404 | `not_found` | No such voiceover for your key |
| 409 | `idempotency_conflict` | Same idempotency_key, different body |
| 409 | `busy` / `already_finished` / `nothing_to_regenerate` / `not_in_preview` | Action not possible right now |
| 413 | `payload_too_large` | Upload over the size limit |
| 422 | `validation_error` | Field problems (including unknown fields), listed in `fields` |
| 429 | `queue_full` | Too many jobs waiting |

A failed job has one of: `video_fetch_failed`, `video_blocked_address`, `payload_too_large`,
`video_invalid`, `video_too_long`, `missing_facts`, `out_of_credits`, `ai_unavailable`, `cancelled`,
`internal_error`.

---

## 7. Buyer types, moods, languages

**Buyer types (`icp`)**: who the video is for; decides which facts and benefits lead.

| `icp` | Who | The script leans on |
|---|---|---|
| `first_time_buyer` | First-time buyer | Owning a first home, manageable budget, trusted developer, RERA |
| `family_upgrade` | Family upgrade (1 → 2 → 3 BHK) | More space, kids' facilities, schools nearby, safety |
| `lifestyle_upgrade` | Lifestyle upgrade (₹2–5 Cr) | Design, privacy, quality finishes, premium address |
| `first_time_investor` | First-time investor | Clear pricing, location growth drivers, developer trust; no promised returns |
| `seasoned_investor` | Seasoned investor | Hard numbers: price per sq ft, payment plan, documented demand |
| `nri_investment` | NRIs (investment) | Buying from abroad with confidence, transparent process |
| `nri_home_buyer` | NRI home buyers | A home to come back to, family nearby, hassle-free remote purchase |
| `second_home` | Second home | Getaway feel, nature, views, weekend living |

**Moods (`mood`)**: how it feels (music, voice tone, script tone). Edit them in `backend/app/prompts/moods.json`.

| `mood` | Feel |
|---|---|
| `auto` | Default: chosen from the buyer type and the video |
| `energetic` | Energetic & exciting: brisk, smiling voice; feel-good or modern confident music |
| `luxurious` | Luxurious & elegant: polished, slower voice; elegant cinematic music; no hype |
| `warm` | Warm & emotional: sincere voice; gentle piano or warm acoustic music; home and family |
| `calm` | Calm & relaxed: soft, unhurried voice; chill tropical music; ease and escape |
| `professional` | Confident & professional: measured voice; minimal tech music; numbers first |
| `family` | Happy & family-friendly: bright voice; feel-good or warm acoustic music |
| `indian` | Indian touch: warm conversational voice; modern music with sitar, flute or tabla |

**Languages**: `hinglish` (Hindi-led Hindi-English mix, as Indian property reels speak: Hindi sentences,
verbs and feelings, English only for property terms like BHK, penthouse, sea view; about 60% Hindi, and a
script under 50% Hindi is rewritten), `hindi` (written in Devanagari), `english`. The result's
`summary.hindi_share` shows the share of Hindi words (0–1). Our clients are in India, so Hinglish or Hindi is usually the right choice.

---

## 8. Costs

Typical AI cost per video: **about $0.02–0.04** (script and checks ≈ $0.01, voice ≈ $0.01, music
choice ≈ $0.0005). A new version costs about the same again. Music costs nothing per video.

Where to see it:

- Console: on every script version and on the job.
- API: `cost_usd` in the result (`total`, `script`, `voice`, `other`).
- Every AI call is logged in the database table `ai_calls`.

---

## 9. Tests

With the stack running:

```
docker compose exec api python -m pytest -q
```

The tests use a fake AI and a fake voice (no OpenRouter calls, no cost) and the stack's own database and
Redis; they take about 3 minutes. They don't need the music MP3s.

---

## 10. Project files

| Path | What it is |
|---|---|
| `backend/app/` | The API, the worker and the pipeline (`pipeline/`), the `/v1` API (`v1/`), prompts (`prompts/`) |
| `backend/tests/` | The tests |
| `frontend/` | The web console |
| `tools/` | AI tool definitions, the test client, the music library builder, `get_music.sh` (downloads the music) |
| `examples/` | Ready API requests |
| `music_library/` | `library.json` (in git) and the MP3s (not in git; from the `music-library-v1` release) |
| `SKILL.md`, `REEL_STYLE.md` | The script rules (what is true and relevant; how the story is told) |
| `video_generation.md` | The schema for a project's facts file |
| `BUILD_SPEC.md`, `API.md` | The build spec and the full API reference |

---

## License

Copyright © 2026 Neonexus Innovations. **All rights reserved.** The code is public so you can read it;
it is not open source. You may not copy, modify, distribute or use it without written permission. See
[`LICENSE`](LICENSE).
