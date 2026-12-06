# Video Voiceover API

Send a property video and a few facts; get back the finished video with an AI voiceover, a separate MP3 of the voice, and the script. Everything runs automatically: the engine watches the video, writes a script for the buyer type and language you choose, voices it, fits it to the video's exact length, and merges it in.

- **Base URL:** whatever `PUBLIC_BASE_URL` is on the server (locally `http://localhost:8000`). All endpoints are under `/v1/`.
- **Ways in:** REST (`POST /v1/voiceovers`) or Socket.IO (event `voiceover:create`). Both take the same JSON.
- **Ways out:** live Socket.IO events, a signed webhook, and polling (`GET /v1/voiceovers/{id}`). Use any or all.
- **Time:** roughly 1–3 minutes per minute of video, after any queue wait.
- **Cost:** about $0.02–0.03 per minute of video in AI calls (shown in every result).

---

## 1. Authentication

Every call (except `GET /v1/health` and the signed download links) needs an API key:

- REST: header `X-API-Key: <key>`
- Socket.IO: connect with `auth={"api_key": "<key>"}` (or the same `X-API-Key` header)

Keys live in the server's `.env` as `API_KEYS=name:key,othername:otherkey`, so each orchestrator has its own key and only sees its own jobs. A missing or wrong key gives `401 unauthorized` (REST) or a refused connection (Socket.IO).

---

## 2. The request

```json
{
  "video_url": "https://cdn.example.com/seabreeze-tour.mp4",
  "icp": "first_time_buyer",
  "language": "hindi",
  "project": {
    "facts": {
      "project_name": "Seabreeze Residences",
      "developer": "Example Developers",
      "location": "Candolim, Goa",
      "property_type": "2 and 3 BHK apartments",
      "highlights": "Rooftop pool; 5 minutes from the metro",
      "possession": "Ready to move",
      "price_payment": "From ₹45 lakh"
    }
  },
  "cta": "site_visit",
  "contact": "+91 90000 00000",
  "voice": "Kore",
  "pronunciation": "SEE-breez",
  "style": "reel",
  "mood": "luxurious",
  "music": "auto",
  "instruction": "Keep it warm; mention the pool early.",
  "callback_url": "https://orchestrator.example.com/hooks/voiceover",
  "client_reference": "campaign-42/video-7",
  "idempotency_key": "c42-v7-hindi-ftb"
}
```

| Field | Required | Meaning and allowed values |
|---|---|---|
| `video_url` | one of these two | Public `http(s)` URL of the finished video (no voiceover yet). Max **5 minutes** and **500 MB**. Private/internal addresses are refused (see §9). |
| `upload_id` | one of these two | Instead of a URL: the id from `POST /v1/uploads`. Single use, valid 24 hours. |
| `icp` | yes | Buyer type: `first_time_buyer`, `family_upgrade`, `lifestyle_upgrade`, `first_time_investor`, `seasoned_investor`, `nri_investment`, `nri_home_buyer`, `second_home`. |
| `language` | yes | `english`, `hindi`, `hinglish`. |
| `project` | yes | Exactly one of `facts` (preferred) or `knowledge_md`. See the table below. |
| `cta` | yes | Call to action: `whatsapp`, `site_visit`, `brochure`, `pricing`. |
| `contact` | yes | A 10-digit Indian mobile number (with or without +91), a website, or an email. `whatsapp` and `site_visit` need a mobile number. |
| `voice` | no | One of the 30 Gemini voices (default from server settings). Suggested: Kore (firm), Puck (upbeat), Charon (informative), Aoede (breezy). |
| `pronunciation` | no | How to say names, e.g. `SEE-breez` (the project name) or `Candolim = "kan-DOH-lim"`. Changes only what the voice says; the written script keeps the normal spelling. |
| `style` | no | `reel` (default): a story-first social-media reel: a hook, stacked facts, one friendly aside, a short tagline and the call to action, read in **one continuous take** over background music. `synced`: the older line-by-line voiceover timed to each scene (no music by default). |
| `mood` | no | How the voiceover **feels**; default `auto`. It sets three things: the music (which library music moods may be used), the voice's tone (replaces the buyer type's tone line) and the script's tone. The buyer type (`icp`) still decides which facts and benefits lead; every facts and compliance rule still applies. Values: `auto` (today's behaviour, from the buyer type and video) · `energetic` (Energetic & exciting: feel-good uplifting or modern confident music, brisk smiling voice, slightly faster) · `luxurious` (Luxurious & elegant: elegant cinematic music, polished slower voice) · `warm` (Warm & emotional: homecoming piano or warm acoustic pop) · `calm` (Calm & relaxed: chill tropical music, soft unhurried voice, slower) · `professional` (Confident & professional: minimal tech or modern confident, fact-led) · `family` (Happy & family-friendly: feel-good or warm acoustic pop) · `indian` (Indian touch: global Indian music). With `music: "none"` the mood still shapes the voice and script; in `synced` style it sets only the voice and script tone. |
| `music` | no | `"auto"` (default for `reel`): a track from the built-in library chosen for the video, the `mood` and the buyer type. `"none"` (default for `synced`): no music. Or `{"mood": "…"}`, one of `warm_acoustic_pop`, `feelgood_uplifting`, `elegant_cinematic`, `modern_confident`, `minimal_tech`, `global_indian`, `homecoming_piano`, `chill_tropical`; this expert override wins over the music the `mood` would choose (the mood still sets the voice and script tone). The engine never calls a music service per video: tracks come from a library built once. |
| `keep_original_audio` | no | With music the default is `false` (voice + music only); `true` keeps the video's own sound very low (about 8%) under them. Without music the default is `true`: the video's sound stays, levelled, at 20% under the voice and ~40% in pauses; `false` = voice only. |
| `mode` | no | `final` (default): run straight through to the finished video. `preview`: stop when the script and the voiceover audio (voice + music for reels) are ready, at status `preview_ready`, so a person can listen first; then `POST …/approve` makes the final video, or `POST …/regenerate` makes another preview. See §3a. |
| `instruction` | no | Extra direction for the script (max 1,000 characters). It can't add facts that aren't in `project`. |
| `callback_url` | no | Where to POST the signed final result (§6). |
| `client_reference` | no | Your own id; returned in every response, event and webhook. |
| `idempotency_key` | no (recommended) | Same key + same body within 24 h returns the existing job instead of a duplicate. Same key + different body → `409 idempotency_conflict`. Also accepted as an `Idempotency-Key` header. |

**`project.facts` fields**

| Field | Required | Example |
|---|---|---|
| `project_name` | yes | Seabreeze Residences |
| `developer` | yes | Example Developers |
| `location` | yes | Candolim, Goa |
| `property_type` | yes | 2 and 3 BHK apartments |
| `highlights` | yes | Rooftop pool; 5 minutes from the metro |
| `possession` | no | Ready to move / December 2028 (left out, null or blank: the script says nothing about possession) |
| `price_payment` | no | From ₹45 lakh, 20:80 plan |
| `rera` | no | WBRERA/P/KOL/2025/001234 |
| `track_record` | no | 25 years, 40 projects delivered |
| `must_not_say` | no | Don't mention the price |
| `demand_data` | no | Only used for `first_time_investor`, `seasoned_investor`, `nri_investment` |
| `nri_support` | no | Only used for `nri_investment`, `nri_home_buyer` |
| `views` | no | Only used for `second_home` |

**`project.knowledge_md`** is the alternative: the full text of the project's `video_generation.md`. The engine checks it has the 5 key facts; if any are missing the job fails with `missing_facts` (listing them) and you resend with `project.facts_supplement`, e.g. `{"possession": "Ready to move"}`. With `knowledge_md`, `project.name` sets the name used in file names.

Unknown fields are refused (so typos are caught early).

---

Optional fields may be left out or sent as `null`; both mean "use the default". Unknown or misspelled
fields are refused with `422 validation_error`. Ready requests: `GET /v1/examples` (no key needed) and
the files in `examples/`. Try every endpoint in the browser at `/docs` (Swagger; click **Authorize** and
paste your key).

## 3. Endpoints

### `POST /v1/voiceovers/validate` — check without creating

Same JSON as create. Runs every check (fields, facts rules, contact rule, and the URL guard on the address only — nothing is downloaded). Creates nothing and spends nothing.

```json
200 {"valid": true}
422 {"error": {"code": "validation_error", "message": "Some fields need attention.",
               "fields": {"project.facts.developer": "Please fill this in.",
                          "contact": "Site visit needs a mobile number: 10 digits, with or without +91 (for example +91 90000 00000)."}}}
```

### `POST /v1/voiceovers` — create

```json
202 {"id": "4f0c…", "status": "queued", "queue_position": 1, "client_reference": "campaign-42/video-7", "duplicate": false}
200 {"id": "4f0c…", "status": "processing", …, "duplicate": true}     ← same idempotency_key again
```

### `GET /v1/voiceovers/{id}` — status and result

Returns the voiceover object (§5) at any time. Download links are fresh on every call.

### `POST /v1/voiceovers/{id}/regenerate` — new version

Body `{}` or `{"instruction": "Shorter opening, mention the metro"}`. With an instruction the change is applied and everything else kept; without, a clearly different version is written (different opening angle, same facts). It reuses the video analysis, then runs script → voice → fit → merge again and produces a new final video. Only for jobs that are `done`, `preview_ready`, or `failed` after the script was written. In preview mode the new version stops at `preview_ready` again instead of making a video.

```json
202 {"id": "4f0c…", "status": "queued", "version": 2, "queue_position": 1, "client_reference": "…"}
```

### `POST /v1/voiceovers/{id}/approve` — preview mode: make the final video

No body (or `{}`). Only for a voiceover at `preview_ready`: it merges exactly the previewed version into the video. The status goes `queued` → `processing` → `done`, with the usual `voiceover:done` event and `voiceover.done` webhook. Anything else gives `409 not_in_preview`.

```json
202 {"id": "4f0c…", "status": "queued", "version": 2, "queue_position": 1, "client_reference": "…"}
```

### `POST /v1/voiceovers/{id}/cancel`

A queued job, or one waiting at `preview_ready`, is cancelled at once; a running one stops at the next step. Either way the final status is `cancelled` (event `voiceover:failed` and webhook `voiceover.failed` with code `cancelled`).

### `POST /v1/uploads` — upload a video first

`multipart/form-data` with a `file` field (max 500 MB). Never send video bytes over Socket.IO.

```json
201 {"upload_id": "upl_Qk3…", "size_bytes": 23581409, "expires_at": "2026-12-06T10:00:00+00:00"}
```

### `GET /v1/previews/{…}/audio?exp=…&sig=…` — preview audio

The `preview.audio_url` link (MP3: voice and music for reels, voice only for synced). Signed and time-limited like the download links; a preview link never opens a final file, and the reverse.

### `GET /v1/files/{…}?exp=…&sig=…` — download links

The `files.*_url` links in results. No API key needed: the signature is the permission, and they expire (default 24 hours, `DOWNLOAD_URL_TTL_HOURS`). An expired or altered link gives `403 link_expired_or_invalid`; get fresh links from `GET /v1/voiceovers/{id}`.

### `GET /v1/health` — no key needed

```json
{"status": "ok", "queue": {"running": 1, "queued": 3, "max_concurrent": 2, "max_queued": 50}, "ai_configured": true}
```

### 3a. Preview mode, step by step

```
POST /v1/voiceovers {"mode": "preview", …}   → queued → processing (script, voice, music)
                                              → preview_ready   (event voiceover:preview_ready, webhook voiceover.preview_ready)
   listen to preview.audio_url, read script
   ├─ POST …/regenerate {"instruction"?}     → queued → processing → preview_ready (version + 1)
   ├─ POST …/approve                         → queued → processing (merge) → done (voiceover:done, files.*)
   └─ POST …/cancel                          → cancelled
```

A voiceover waiting at `preview_ready` takes no job slot and waits until you act. The preview link lasts as long as the download links (24 h by default); `GET /v1/voiceovers/{id}` always returns a fresh one. `files` stays `null` until it is approved and done. A preview-mode voiceover regenerated after it is done goes back to `preview_ready`.

---

## 4. Status and steps

`status` is one of `queued` → `processing` → `done` | `failed` | `cancelled`; in preview mode `processing` → `preview_ready` comes first, and approve continues to `done`.

While waiting: `queue_position` (1 = next). While working: `stage` shows the current step. The steps, in order, with the same wording as the progress events:

1. `Queued — position 3` → `Starting — a slot is free`
2. `Downloading your video — 24.3 MB` (or `Taking your uploaded video`)
3. `Reading your video — 1 min 13 s, vertical 480×608, has sound`
4. `Checking the project file — all 5 key facts found` (knowledge_md only)
5. `Watching the video — pulled 33 frames` → `Understanding the scenes — found 22 scenes (…)`
6. `Choosing the best opening for First-time buyer — picked …` → `Writing the script (version 1, Hindi) — 139 words for 72 s of speech`
7. `Generating voice (Kore) — segment 3 of 7` → `Checking timing — 4 fit, 2 sped up, 1 extended` → `Building the audio track — 73.0 s, matches the video`
8. `Fixing a line that was cut short — line 4` (only if needed, once)
9. `Proceeding — automatically chose version 1, Kore.`
10. `Adding the voice to your video — copying the video as is, original sound kept quietly under the voice`
11. `Done — ready to watch and download`

---

## 5. The voiceover object

```json
{
  "id": "4f0c2c1e-…",
  "status": "done",
  "stage": null,
  "queue_position": null,
  "client_reference": "campaign-42/video-7",
  "version": 1,
  "created_at": "2026-12-05T09:30:00+00:00",
  "finished_at": "2026-12-05T09:32:10+00:00",
  "files": {
    "video_url": "https://…/v1/files/4f0c…/12/video?exp=1796550000&sig=…",
    "audio_url": "https://…/v1/files/4f0c…/12/audio?exp=…&sig=…",
    "script_url": "https://…/v1/files/4f0c…/12/script?exp=…&sig=…",
    "file_name": "SeabreezeResidences_FirstTimeBuyer_Hindi_v1",
    "expires_at": "2026-12-06T09:32:10+00:00"
  },
  "summary": {
    "hook_category": "Lifestyle and family aspirations",
    "central_proposition": "…",
    "language": "hindi", "icp": "first_time_buyer", "voice": "Kore", "style": null,
    "duration_s": 73.05, "video_copied": true, "original_audio": "removed",
    "voiceover_style": "reel",
    "mood": {"id": "luxurious", "label": "Luxurious & elegant", "music_moods": ["elegant_cinematic"]},
    "music": {"track_id": "lu-03", "mood": "elegant_cinematic", "bpm": 76, "energy": 2,
              "brief": {"mood": "elegant_cinematic", "energy": 2, "bpm_min": 70, "bpm_max": 90,
                        "reason": "…", "source": "qwen"}}
  },
  "cost_usd": {"total": 0.0243, "script": 0.0049, "voice": 0.0114, "other": 0.008},
  "warnings": [],
  "accuracy_notes": ["Starting price not given, so no budget figure was used."],
  "unverified_numbers": [],
  "script": {"format": "reel-v1", "word_count": 139, "hook_formula": "Question that hits the ICP's wish",
             "lines": [{"start": 1.2, "end": 4.0, "component": "hook", "text": "…", "spoken": "…"}],
             "parts": [{"part": "hook", "text": "…"}, {"part": "beat", "text": "[BEAT]"}, …]},
  "error": null
}
```

- `warnings`: things worth a look, e.g. a line still cut short after the automatic fix, or "Music track … is missing from the library; made without music." when a library MP3 isn't on the server. The job still finishes without music; if the video has sound and `keep_original_audio` wasn't sent as `false`, the original sound is kept, ducked under the voice, and the warning adds "The video's original sound is kept, ducked under the voice."
- `accuracy_notes`: what the script writer left out or flagged for checking. Show these to a human before publishing.
- `unverified_numbers`: numbers in the script that weren't found in your facts.
- `summary.style`: for Hinglish, `devanagari_mix` or `all_roman` (server setting). (Unchanged; the voiceover style is `summary.voiceover_style`.)
- `summary.voiceover_style`: `reel` or `synced`. `summary.music`: the track used, or `null` for no music.
- `summary.hindi_share`: share of the voiced words that are Hindi, 0–1 (Hindi and Hinglish; `null` for English). Hinglish scripts are Hindi-led: about 0.6, never under 0.5. Added field.
- `hinglish_style` (request, optional, Hinglish only): `devanagari_mix` (default) or `all_roman`. Added field.
- `summary.mood`: `{id, label, music_moods}`. For a chosen mood, `music_moods` lists the library music moods it allows; for `auto`, the one actually used (`[]` without music or in `synced` style). Added field.
- `script.format`: `reel-v1` for reels (lines carry a `component` = hook / offer / proof / location / aside / kicker / tagline / cta; `parts` lists them in order including `[BEAT]` pauses; line times are approximate because the voice is one take), `segments-v1` for synced.
- `mode`: `final` or `preview` (from the request). Added field.
- `preview` (only while `status` is `preview_ready`): `{"version", "audio_url", "expires_at"}`. The `script` and `summary` then describe the previewed version. Added field.
- `error` (when `failed`/`cancelled`): `{"code": "…", "message": "…"}`.

**Stability:** `id`, `status`, `files`, `summary`, `cost_usd`, `warnings`, `accuracy_notes` and `error` are the stable promise. New fields may be added (never renamed). `script` is tagged with its `format` (`reel-v1` or `segments-v1`) and its shape **may change** in a later version.

---

## 6. Webhooks

If the request has `callback_url`, the final result is POSTed there as JSON: the voiceover object (§5) plus `"event": "voiceover.done"` or `"voiceover.failed"`, and in preview mode also `"voiceover.preview_ready"` each time a preview is ready. A regenerate sends another one with the new `version`.

Headers:

```
Content-Type: application/json
X-Voiceover-Event: voiceover.done
X-Voiceover-Delivery: <id>:<version>:<event>     (use it to ignore repeats)
X-Voiceover-Attempt: 1
X-Voiceover-Signature: t=1796462455,v1=5d41402abc4b2a76b9719d911017c592…
```

**Verify the signature** (shared secret `WEBHOOK_SECRET` from the server's `.env`): compute HMAC-SHA256 of `"<t>." + raw body` and compare with `v1`; reject anything older than 5 minutes.

```python
import hashlib, hmac, time

def verify(raw_body: bytes, header: str, secret: str, max_age_s: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    t, sig = int(parts["t"]), parts["v1"]
    if abs(time.time() - t) > max_age_s:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)
```

**Retries:** anything other than a 2xx within 10 seconds is retried after 10 s, 30 s, 2 min, 10 min and 30 min (6 attempts in all). Redirects aren't followed. Callback URLs that point to private addresses are refused unless their host is listed in `WEBHOOK_ALLOWED_HOSTS` on the server (for an orchestrator on the same machine or network).

---

## 7. Socket.IO

**Compatible clients** (the server runs python-socketio 5.19 / python-engineio 4.15, Socket.IO protocol v5):

| Language | Package | Versions |
|---|---|---|
| JavaScript / Node | `socket.io-client` | **4.x** (3.x also works); 2.x does **not** |
| Python | `python-socketio` (async client needs `aiohttp`: `pip install "python-socketio[asyncio_client]"`) | **5.x** |

Same host and port as REST, default path `/socket.io`. Prefer the `websocket` transport.

**Client → server** (each answers through the Socket.IO acknowledgement):

| Event | Data | Ack |
|---|---|---|
| `voiceover:create` | the request JSON (§2) | `{"ok": true, "id", "status", "queue_position", "client_reference", "duplicate"}` or `{"ok": false, "error": {code, message, fields}}` |
| `voiceover:subscribe` | `{"id": "…"}` | `{"ok": true, "voiceover": {…}}` — then live events, after a replay of the events so far |
| `voiceover:cancel` | `{"id": "…"}` | `{"ok": true, "voiceover": {…}}` |

**Server → client:**

| Event | Data |
|---|---|
| `voiceover:progress` | `{"id", "client_reference", "version", "event_id", "stage", "status": "started"\|"done"\|"failed", "message", "detail", "percent", "time"}` |
| `voiceover:preview_ready` | the voiceover object (§5) with `preview` (preview mode) |
| `voiceover:done` | the voiceover object (§5) |
| `voiceover:failed` | `{"id", "client_reference", "version", "error": {code, message}, "voiceover": {…}}` |

You follow every job you create on that connection. After a reconnect, emit `voiceover:subscribe` for jobs you still care about; past events are replayed, so de-duplicate with `event_id`.

---

## 8. Errors

Request errors (REST status / Socket.IO ack) always look like `{"error": {"code", "message", "fields"?}}`:

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_json` | The body isn't JSON |
| 401 | `unauthorized` | Missing or wrong API key |
| 403 | `link_expired_or_invalid` | Download link expired or altered |
| 404 | `not_found` | No such voiceover for your key |
| 409 | `idempotency_conflict` | Same idempotency_key, different body |
| 409 | `busy` | Regenerate while a run is in progress |
| 409 | `not_in_preview` | Approve a voiceover that isn't waiting at `preview_ready` |
| 409 | `already_finished` / `nothing_to_regenerate` | Cancel after the end / regenerate a job that never got a script |
| 413 | `payload_too_large` | Upload over the size limit |
| 422 | `validation_error` | Field-by-field problems in `fields` |
| 429 | `queue_full` | Too many jobs waiting (`MAX_QUEUED_JOBS`) |

Job failures (in `error.code` of a `failed` result, event and webhook):

| `code` | Meaning |
|---|---|
| `video_fetch_failed` | The URL couldn't be downloaded (not found, timed out, too many redirects) |
| `video_blocked_address` | The URL (or a redirect) points inside a private network |
| `payload_too_large` | The downloaded video is over the size limit |
| `video_invalid` | Not a video, or unreadable |
| `video_too_long` | Over the length limit (5 minutes) |
| `missing_facts` | `knowledge_md` lacks key facts — resend with `facts_supplement` |
| `out_of_credits` | The server's AI account needs topping up |
| `ai_unavailable` | The AI service failed after retries — try again |
| `cancelled` | Cancelled by you |
| `internal_error` | Something else went wrong |

---

## 9. Limits and safety

- One API key per orchestrator; each sees only its own jobs.
- `MAX_CONCURRENT_JOBS` (default 2) run at once; up to `MAX_QUEUED_JOBS` (default 50) wait, with "Queued — position N" events.
- Video: 5 minutes, 500 MB. Download time limit `VIDEO_FETCH_TIMEOUT_S` (default 120 s).
- The downloader only fetches public `http(s)` addresses: loopback, private ranges, link-local/cloud-metadata, CGNAT, multicast and reserved addresses (IPv4 and IPv6) are refused, the address actually connected to is checked (DNS-rebinding safe), and redirects are re-checked (max 3).

---

## 10. Using it from an AI agent (tool definitions)

Ready-made tool definitions are in `tools/`:

- `tools/openai_tools.json` — OpenAI function-calling format
- `tools/anthropic_tools.json` — Anthropic tool-use format

Five tools: `create_voiceover` (with optional `mode: "preview"`), `validate_voiceover_request`, `get_voiceover_status`, `approve_voiceover` (preview mode), `regenerate_voiceover`. The descriptions are written for an AI: what each field means, the allowed values, and when to use each tool (validate first when unsure; poll status every 20–30 s; report warnings and accuracy notes). They are generated from the same lists the API validates against, so they stay in sync.

Your agent's tool calls map one-to-one onto the API. A small dispatcher:

```python
import httpx

API, KEY = "https://voiceover.example.com", "…"
ROUTES = {
    "create_voiceover":           ("POST", "/v1/voiceovers"),
    "validate_voiceover_request": ("POST", "/v1/voiceovers/validate"),
    "get_voiceover_status":       ("GET",  "/v1/voiceovers/{id}"),
    "approve_voiceover":          ("POST", "/v1/voiceovers/{id}/approve"),
    "regenerate_voiceover":       ("POST", "/v1/voiceovers/{id}/regenerate"),
}

def run_tool(name: str, args: dict) -> dict:
    method, path = ROUTES[name]
    body = dict(args)
    if "{id}" in path:
        path = path.format(id=body.pop("id"))
    r = httpx.request(method, API + path, headers={"X-API-Key": KEY},
                      json=body if method == "POST" else None, timeout=60)
    return r.json()  # errors come back as {"error": {...}} — give them to the model as the tool result
```

**OpenAI** (Chat Completions or Responses): pass `tools=json.load(open("tools/openai_tools.json"))`; for each tool call, run `run_tool(call.function.name, json.loads(call.function.arguments))` and send the JSON back as the tool result.

**Anthropic** (Messages API): pass `tools=json.load(open("tools/anthropic_tools.json"))`; for each `tool_use` block, run `run_tool(block.name, block.input)` and reply with a `tool_result` block containing the JSON.

---

## 11. Examples

### Python — REST + polling, and a webhook receiver

```python
import time, httpx

API, KEY = "http://localhost:8000", "your-api-key"
H = {"X-API-Key": KEY}

with open("tour.mp4", "rb") as f:                      # or use "video_url" instead
    upload = httpx.post(f"{API}/v1/uploads", headers=H, files={"file": f}, timeout=300).json()

req = {"upload_id": upload["upload_id"], "icp": "first_time_buyer", "language": "hindi",
       "project": {"facts": {"project_name": "Seabreeze Residences", "developer": "Example Developers",
                             "location": "Candolim, Goa", "property_type": "2 and 3 BHK apartments",
                             "highlights": "Rooftop pool", "possession": "Ready to move"}},
       "cta": "site_visit", "contact": "+91 90000 00000",
       "callback_url": "https://orchestrator.example.com/hooks/voiceover",
       "client_reference": "c42-v7", "idempotency_key": "c42-v7"}

job = httpx.post(f"{API}/v1/voiceovers", headers=H, json=req).json()
while (vo := httpx.get(f"{API}/v1/voiceovers/{job['id']}", headers=H).json())["status"] in ("queued", "processing"):
    print(vo["queue_position"] or (vo["stage"] or {}).get("message"))
    time.sleep(20)
print(vo["status"], vo["files"] or vo["error"])
```

```python
# Minimal webhook receiver (standard library only)
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

SECRET = "the WEBHOOK_SECRET value"

class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if not verify(raw, self.headers.get("X-Voiceover-Signature", ""), SECRET):   # verify() from §6
            self.send_response(401); self.end_headers(); return
        result = json.loads(raw)
        print(result["event"], result["id"], result["files"])
        self.send_response(200); self.end_headers()

HTTPServer(("0.0.0.0", 8080), Hook).serve_forever()
```

### Python — Socket.IO

```python
import asyncio, socketio

async def main():
    sio = socketio.AsyncClient()
    done = asyncio.get_running_loop().create_future()
    sio.on("voiceover:progress", lambda ev: print(ev["message"]))
    sio.on("voiceover:done", lambda vo: done.set_result(vo))
    sio.on("voiceover:failed", lambda data: done.set_result(data))
    await sio.connect("http://localhost:8000", auth={"api_key": "your-api-key"}, transports=["websocket"])
    ack = await sio.call("voiceover:create", req)          # req as in the REST example
    if not ack["ok"]:
        raise SystemExit(ack["error"])
    result = await done
    print(result.get("files") or result.get("error"))
    await sio.disconnect()

asyncio.run(main())
```

### JavaScript (Node) — Socket.IO

```js
// npm install socket.io-client@4
import { io } from "socket.io-client";

const socket = io("http://localhost:8000", { auth: { api_key: "your-api-key" }, transports: ["websocket"] });

socket.on("voiceover:progress", (ev) => console.log(ev.message));
socket.on("voiceover:done", (vo) => { console.log("done", vo.files.video_url); socket.close(); });
socket.on("voiceover:failed", (data) => { console.error(data.error); socket.close(); });

socket.on("connect", async () => {
  const ack = await socket.emitWithAck("voiceover:create", {
    video_url: "https://cdn.example.com/seabreeze-tour.mp4",
    icp: "first_time_buyer", language: "hindi", cta: "site_visit", contact: "+91 90000 00000",
    project: { facts: { project_name: "Seabreeze Residences", developer: "Example Developers", location: "Candolim, Goa",
                        property_type: "2 and 3 BHK apartments", highlights: "Rooftop pool",
                        possession: "Ready to move" } },
    client_reference: "c42-v7", idempotency_key: "c42-v7",
  });
  if (!ack.ok) { console.error(ack.error); socket.close(); }
  else console.log("created", ack.id, ack.status);
});
socket.on("connect_error", (err) => console.error("connect failed:", err.message));
```

---

## 12. Test client

`tools/voiceover_client.py` sends a real request end to end and prints the progress events as they arrive:

```bash
# inside the api container (everything is installed there)
docker compose exec api python /tools/voiceover_client.py \
  --key "$VOICEOVER_API_KEY" --file /storage/some/tour.mp4 --facts /tools/example_facts.json \
  --icp first_time_buyer --language hindi --cta site_visit --contact "+91 90000 00000"
```

Add `--webhook-port 8765 --webhook-host api` to also receive and verify the webhook (the host must be in `WEBHOOK_ALLOWED_HOSTS`, and `WEBHOOK_SECRET` set in the client's environment), `--preview` to listen first (it saves the preview MP3, prints the script and asks: approve, regenerate with an optional instruction, or quit), or `--validate-only` to just run the checks. The MP4, MP3 and TXT are saved under `voiceover_results/`.
