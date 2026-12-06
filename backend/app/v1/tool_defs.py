"""AI tool definitions for the orchestrator (OpenAI function calling + Anthropic tool use).

Generated from the same lists the API validates against, so they can't drift:
    docker compose exec -T api python -m app.v1.tool_defs openai    > tools/openai_tools.json
    docker compose exec -T api python -m app.v1.tool_defs anthropic > tools/anthropic_tools.json
tests/test_api_v1.py checks the files in tools/ match.
"""

import json
import sys

from app.ai.tts import SUGGESTED, VOICES
from app.facts import CTAS, EXTRA_KEYS, FIELDS, LANGUAGES, OPTIONAL_KEYS, REQUIRED_KEYS
from app.icps import ICPS
from app import moods
from app.music.library import MOODS

ICP_HELP = "; ".join(f"{i['id']} = {i['name']} (leans on: {i['focus']})" for i in ICPS)
EXTRA_FOR = {k: [i["id"] for i in ICPS if k in i["extra_fields"]] for k in EXTRA_KEYS}


def _fact_props() -> dict:
    props = {}
    for f in FIELDS:
        k = f["key"]
        if k in REQUIRED_KEYS:
            note = "REQUIRED."
        elif k in OPTIONAL_KEYS:
            note = "Optional; omit or null if unknown."
        else:
            note = f"Optional; only used for icp {', '.join(EXTRA_FOR[k])}."
        props[k] = {"type": ["string", "null"] if k not in REQUIRED_KEYS else "string",
                    "description": f"{f['label']}. {note} Example: {f.get('placeholder', '').removeprefix('e.g. ')}"}
    props["must_not_say"]["description"] += " Things the script must avoid saying."
    return props


def request_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["icp", "language", "project", "cta", "contact"],
        "properties": {
            "video_url": {"type": "string", "description":
                "Public http(s) URL of the finished property video (no voiceover yet). Max 5 minutes, 500 MB. "
                "Private/internal addresses are refused. Send exactly one of video_url or upload_id."},
            "upload_id": {"type": "string", "description":
                "Instead of video_url: the id returned by POST /v1/uploads after uploading the file. Single use."},
            "icp": {"type": "string", "enum": [i["id"] for i in ICPS], "description":
                f"Who the video is for (Ideal Customer Profile). Pick the one that matches the campaign: {ICP_HELP}."},
            "language": {"type": "string", "enum": list(LANGUAGES), "description":
                "Voiceover language. english = Indian English; hindi = everyday Hindi (written in Devanagari by "
                "the engine); hinglish = Hindi-English mix as in Indian property ads."},
            "project": {
                "type": "object", "additionalProperties": False,
                "description": "The project facts the script may use. Send EXACTLY ONE of facts or knowledge_md. "
                               "Never invent facts: the script only says what is here.",
                "properties": {
                    "facts": {"type": "object", "additionalProperties": False, "properties": _fact_props(),
                              "required": list(REQUIRED_KEYS),
                              "description": "Structured facts (preferred). The 5 required ones must be filled."},
                    "knowledge_md": {"type": "string", "description":
                        "Alternative to facts: the full text of the project's video_generation.md. If it lacks any "
                        "of the 5 key facts, the job fails with error missing_facts listing them; then resend with "
                        "facts_supplement."},
                    "facts_supplement": {"type": "object", "description":
                        f"Only with knowledge_md: values for missing key facts. Allowed keys: {', '.join(REQUIRED_KEYS)}."},
                    "name": {"type": "string", "description":
                        "Only with knowledge_md: project name for file names (facts.project_name is used otherwise)."},
                },
            },
            "cta": {"type": "string", "enum": list(CTAS), "description":
                "Call to action at the end: " + "; ".join(f"{k} = {v}" for k, v in CTAS.items()) + "."},
            "contact": {"type": "string", "description":
                "Contact the script says/shows: a 10-digit Indian mobile number (with or without +91), a website, "
                "or an email. whatsapp and site_visit need a mobile number."},
            "voice": {"type": "string", "enum": list(VOICES), "description":
                "Optional narrator voice (default from the engine's settings). Suggested: "
                + ", ".join(f"{k} ({v.lower()})" for k, v in SUGGESTED.items()) + "."},
            "pronunciation": {"type": "string", "description":
                "Optional: how to say names the voice may get wrong, e.g. 'Candolim = \"kan-DOH-lim\"' "
                "(text without '=' means how to say the project name). Changes only what the voice says; "
                "the written script keeps the normal spelling."},
            "style": {"type": "string", "enum": ["reel", "synced"], "description":
                "Optional, default 'reel': a story-first social-media reel voiceover (hook, stacked facts, "
                "tagline, call to action) read in one continuous take over background music. 'synced' = the "
                "older line-by-line voiceover timed to each scene, no music by default."},
            "mood": {"type": "string", "enum": list(moods.MOOD_IDS), "description":
                "Optional, default 'auto': how the voiceover should FEEL. It sets the music style, the voice's "
                "tone and the script's tone; the buyer type (icp) still decides which facts and benefits lead. "
                "Choices: " + "; ".join(f"{m['id']} = {m['label']}: {m['description']}" for m in moods.options())
                + " With music 'none' the mood still shapes the voice and script; in 'synced' style it sets only "
                "the voice and script tone."},
            "hinglish_style": {"type": "string", "enum": ["devanagari_mix", "all_roman"], "description":
                "Optional, Hinglish only, default 'devanagari_mix': the voice reads the Hindi words written in "
                "Devanagari, so they sound Hindi (recommended). 'all_roman' voices everything from Roman letters; "
                "use it only if explicitly wanted. Hinglish scripts are Hindi-led (about 60% Hindi words)."},
            "music": {"description":
                "Optional background music. 'auto' (default for reel) picks a track from the built-in library "
                "to suit the video, the mood and the buyer type; 'none' (default for synced) = no music; or, for "
                "experts, {\"mood\": <library music mood>} to force one library music mood (this wins over "
                "the music the 'mood' field would choose).",
                "oneOf": [{"type": "string", "enum": ["auto", "none"]},
                          {"type": "object", "additionalProperties": False, "required": ["mood"],
                           "properties": {"mood": {"type": "string", "enum": list(MOODS)}}}]},
            "mode": {"type": "string", "enum": ["final", "preview"], "description":
                "Optional, default 'final': run straight through to the finished video. 'preview' stops when the "
                "script and the voiceover audio (voice + music) are ready: status becomes 'preview_ready' with "
                "preview.audio_url and the script, so the user can listen first. Then call approve_voiceover to "
                "make the final video, or regenerate_voiceover for another version (which also stops at "
                "preview_ready)."},
            "keep_original_audio": {"type": "boolean", "description":
                "Optional: keep the video's own sound quietly underneath. Default false when there is music "
                "(then it stays very low, about 8%), true when there is none (it dips while the voice speaks)."},
            "instruction": {"type": "string", "description":
                "Optional extra direction for the script, max 1000 characters, e.g. 'Mention the pool early; "
                "warm tone.' It can't add facts that aren't in project."},
            "callback_url": {"type": "string", "description":
                "Optional https URL to receive the signed final result (webhook)."},
            "client_reference": {"type": "string", "description":
                "Optional: your own id for this request; returned in every message about it."},
            "idempotency_key": {"type": "string", "description":
                "Optional but recommended: a unique key for this request so a retry never creates a duplicate."},
        },
    }


TOOLS = [
    ("create_voiceover",
     "Create a finished property video with an AI voiceover, fully automatically: the engine watches the video, "
     "writes a script for the chosen buyer type and language from the given facts, voices it, fits it to the "
     "video's exact length, and merges it in. Returns at once with an id and status 'queued'; the result takes "
     "about 1-3 minutes per minute of video. Then call get_voiceover_status with the id until status is 'done' "
     "or 'failed' (wait about 20-30 seconds between checks), or rely on the webhook. With mode 'preview' it stops "
     "earlier at status 'preview_ready' (script + audio to review) until approve_voiceover is called. Use "
     "validate_voiceover_request first if unsure the request is complete.",
     request_schema()),
    ("validate_voiceover_request",
     "Check a create_voiceover request without creating anything or spending money: runs every field, facts, "
     "contact and URL-address check (nothing is downloaded). Returns {valid: true} or field-by-field errors to fix. "
     "Use it before create_voiceover when building a request from uncertain information.",
     request_schema()),
    ("get_voiceover_status",
     "Get the status and result of a voiceover by id. status is queued (with queue_position), processing (with "
     "the current step), preview_ready (preview mode: preview.audio_url and script ready, waiting for "
     "approve_voiceover or regenerate_voiceover), done, failed or cancelled. When done, the result has time-limited download links "
     "(files.video_url MP4, files.audio_url MP3, files.script_url TXT), the script, hook_category, duration, cost, "
     "warnings and accuracy_notes. Report warnings and accuracy_notes to the user. If links have expired, call "
     "again for fresh ones. When failed, error.code says why (e.g. missing_facts, video_fetch_failed).",
     {"type": "object", "additionalProperties": False, "required": ["id"],
      "properties": {"id": {"type": "string", "description": "The voiceover id from create_voiceover."}}}),
    ("approve_voiceover",
     "Preview mode only: the user approved the previewed script and audio (status 'preview_ready'). Makes the "
     "final video from exactly that version. Returns at once (status 'queued' or 'processing'); then call "
     "get_voiceover_status until 'done' (files.video_url etc.) or 'failed'. Fails with not_in_preview if the "
     "voiceover isn't waiting at preview_ready.",
     {"type": "object", "additionalProperties": False, "required": ["id"],
      "properties": {"id": {"type": "string", "description": "The voiceover id."}}}),
    ("regenerate_voiceover",
     "Make a new version of a voiceover with a new script: allowed when it is done, preview_ready, or failed "
     "after scripting. In preview mode the new version stops at preview_ready again (listen, then approve); "
     "otherwise it runs to a new final video. With instruction, the change is applied and everything else kept (e.g. 'shorter opening, mention the "
     "metro'). Without instruction, a clearly different version is written (different opening angle, same facts). "
     "Then poll get_voiceover_status as for create_voiceover; the result's version number goes up.",
     {"type": "object", "additionalProperties": False, "required": ["id"],
      "properties": {"id": {"type": "string", "description": "The voiceover id."},
                     "instruction": {"type": "string", "description":
                         "Optional change to apply, max 1000 characters. Omit for a clearly different version."}}}),
]


def openai_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": p}} for n, d, p in TOOLS]


def anthropic_tools() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": p} for n, d, p in TOOLS]


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "openai"
    print(json.dumps(openai_tools() if which == "openai" else anthropic_tools(), ensure_ascii=False, indent=2))
