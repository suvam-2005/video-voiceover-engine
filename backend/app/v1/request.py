"""Validate a voiceover request (REST, Socket.IO and /validate share this).

Same rules as the console: facts form (required/optional/ICP extras), contact vs CTA, voices,
plus the URL guard (address only — nothing is downloaded here). Unknown fields are rejected,
which catches typos from AI callers early. Errors are field-by-field with dotted paths."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from app.ai.tts import VOICES
from app.config import settings
from app.db import SessionLocal
from app.facts import (
    CTAS, EXTRA_KEYS, FIELDS_BY_KEY, LANGUAGES, OPTIONAL_KEYS, REQUIRED_KEYS, FactsError, contact_problem, validate_new_facts,
)
from app.icps import ICPS_BY_ID
from app import moods
from app.music.library import MOODS
from app.models import Upload
from app.v1.urlguard import URLProblem, check_address

TOP_FIELDS = {
    "video_url", "upload_id", "icp", "language", "project", "cta", "contact", "voice", "pronunciation",
    "keep_original_audio", "instruction", "callback_url", "client_reference", "idempotency_key",
    "style", "music", "mood", "hinglish_style", "mode",
}
MODES = ("final", "preview")  # preview: stop with script + audio until POST .../approve
HINGLISH_STYLES = {"devanagari_mix": "spoken", "all_roman": "spoken_roman"}
STYLES = ("reel", "synced")  # Change 2: reel = story-first, one take, music (default)
PROJECT_FIELDS = {"facts", "knowledge_md", "facts_supplement", "name"}
FACT_FIELDS = set(REQUIRED_KEYS) | set(OPTIONAL_KEYS) | set(EXTRA_KEYS)
MAX_MD_BYTES = 1024 * 1024
LIMITS = {"pronunciation": 200, "instruction": 1000, "client_reference": 200, "idempotency_key": 200,
          "contact": 2000, "video_url": 2048, "callback_url": 2048}


@dataclass
class VoiceoverRequest:
    video_url: str | None
    upload_id: str | None
    icp: str
    language: str
    facts: dict | None  # validated form facts, or None when knowledge_md is used
    knowledge_md: str | None
    facts_supplement: dict
    project_name: str
    cta: str
    contact: str
    voice: str | None
    pronunciation: str | None
    keep_original_audio: bool
    style: str
    music: str | dict  # "auto" | "none" | {"mood": id}
    mood: str  # Mood question: "auto" or an id from prompts/moods.json
    mode: str  # "final" (default) or "preview"
    hinglish_form: str  # "spoken" (Devanagari mix, default) or "spoken_roman" (All Roman, only if asked)
    instruction: str | None
    callback_url: str | None
    client_reference: str | None
    idempotency_key: str | None
    raw: dict


def _text(value) -> str | None:
    if value is None:
        return None
    return str(value).strip() or None


def _opt(body: dict, key: str, default):
    """Optional fields: left out or null both mean "use the default"."""
    value = body.get(key)
    return default if value is None else value


def request_hash(body: dict) -> str:
    """For idempotency: the request without its idempotency key, canonical JSON."""
    clean = {k: v for k, v in body.items() if k != "idempotency_key"}
    return hashlib.sha256(json.dumps(clean, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def validate(body, caller: str, *, header_idempotency_key: str | None = None) -> tuple[VoiceoverRequest | None, dict]:
    """Returns (request, {}) when valid, else (None, {field: message})."""
    errors: dict[str, str] = {}
    if not isinstance(body, dict):
        return None, {"(body)": "The request must be a JSON object."}

    for k in body:
        if k not in TOP_FIELDS:
            errors[k] = f"Unknown field. Allowed: {', '.join(sorted(TOP_FIELDS))}."

    for k, n in LIMITS.items():
        v = body.get(k)
        if v is not None and not isinstance(v, str):
            errors[k] = "Must be a string."
        elif isinstance(v, str) and len(v) > n:
            errors[k] = f"Keep it under {n} characters."

    # Video: exactly one of video_url / upload_id.
    video_url, upload_id = _text(body.get("video_url")), _text(body.get("upload_id"))
    if bool(video_url) == bool(upload_id):
        errors["video_url"] = "Send exactly one of video_url or upload_id."
    elif video_url and "video_url" not in errors:
        try:
            await check_address(video_url)
        except URLProblem as e:
            errors["video_url"] = e.message
    elif upload_id:
        problem = await _upload_problem(upload_id, caller)
        if problem:
            errors["upload_id"] = problem

    icp = ICPS_BY_ID.get(body.get("icp")) if isinstance(body.get("icp"), str) else None
    if icp is None:
        errors["icp"] = f"Must be one of: {', '.join(ICPS_BY_ID)}."
    language = body.get("language")
    if language not in LANGUAGES:
        errors["language"] = f"Must be one of: {', '.join(LANGUAGES)}."
    cta = body.get("cta")
    if cta not in CTAS:
        errors["cta"] = f"Must be one of: {', '.join(CTAS)}."
    contact = _text(body.get("contact"))
    if not contact:
        errors["contact"] = "Please fill this in."
    elif "contact" not in errors and (problem := contact_problem(contact, cta if cta in CTAS else None)):
        errors["contact"] = problem

    voice = _text(body.get("voice"))
    if voice is not None and voice not in VOICES:
        errors["voice"] = f"Must be one of: {', '.join(VOICES)}."
    style = _opt(body, "style", "reel")
    if style not in STYLES:
        errors["style"] = "Must be one of: reel, synced."
        style = "reel"
    music = _opt(body, "music", "auto" if style == "reel" else "none")
    if isinstance(music, dict):
        if set(music) != {"mood"} or music.get("mood") not in MOODS:
            errors["music"] = f'Use "auto", "none" or {{"mood": one of: {", ".join(MOODS)}}}.'
    elif music not in ("auto", "none"):
        errors["music"] = f'Use "auto", "none" or {{"mood": one of: {", ".join(MOODS)}}}.'
    mood = _opt(body, "mood", moods.DEFAULT)
    if mood not in moods.MOOD_IDS:
        errors["mood"] = f"Must be one of: {', '.join(moods.MOOD_IDS)}."
        mood = moods.DEFAULT
    hstyle = _opt(body, "hinglish_style", "devanagari_mix")
    if hstyle not in HINGLISH_STYLES:
        errors["hinglish_style"] = "Must be one of: devanagari_mix, all_roman."
        hstyle = "devanagari_mix"
    mode = _opt(body, "mode", "final")
    if mode not in MODES:
        errors["mode"] = "Must be one of: final, preview."
        mode = "final"
    # With music the original sound is removed by default; without it, kept (Change 1 behaviour).
    keep = _opt(body, "keep_original_audio", music == "none")
    if not isinstance(keep, bool):
        errors["keep_original_audio"] = "Must be true or false."

    callback_url = _text(body.get("callback_url"))
    if callback_url and "callback_url" not in errors:
        allowed = {h.strip().lower() for h in settings.webhook_allowed_hosts.split(",") if h.strip()}
        try:
            await check_address(callback_url, allow_private=False, allowed_hosts=allowed)
        except URLProblem as e:
            errors["callback_url"] = (e.message if e.code != "video_blocked_address" else
                                      "That address points inside a private network. Add its host to "
                                      "WEBHOOK_ALLOWED_HOSTS on the server to allow it.")

    # Project facts.
    facts = knowledge_md = None
    supplement: dict = {}
    project_name = "Project"
    project = body.get("project")
    if not isinstance(project, dict):
        errors["project"] = "Send an object with either facts or knowledge_md."
    else:
        for k in project:
            if k not in PROJECT_FIELDS:
                errors[f"project.{k}"] = f"Unknown field. Allowed: {', '.join(sorted(PROJECT_FIELDS))}."
        raw_facts, raw_md = project.get("facts"), project.get("knowledge_md")
        if (raw_facts is None) == (raw_md is None):
            errors["project"] = "Send exactly one of project.facts or project.knowledge_md."
        elif raw_facts is not None:
            if not isinstance(raw_facts, dict):
                errors["project.facts"] = "Must be an object with the fact fields."
            else:
                for k, v in raw_facts.items():
                    if k not in FACT_FIELDS:
                        errors[f"project.facts.{k}"] = f"Unknown fact. Allowed: {', '.join(sorted(FACT_FIELDS))}."
                    elif v is not None and not isinstance(v, str):
                        errors[f"project.facts.{k}"] = "Must be a string (or null to skip)."
                # Check the required facts even when the icp is wrong, so every problem comes back at once.
                try:
                    facts = validate_new_facts(raw_facts, icp or {"extra_fields": []})
                except FactsError as e:
                    errors.update({f"project.facts.{k}": msg for k, msg in e.fields.items()})
                project_name = _text(raw_facts.get("project_name")) or project_name
        else:
            if not isinstance(raw_md, str) or not raw_md.strip():
                errors["project.knowledge_md"] = "Must be the non-empty text of video_generation.md."
            elif len(raw_md.encode()) > MAX_MD_BYTES:
                errors["project.knowledge_md"] = "Keep it under 1 MB."
            else:
                knowledge_md = raw_md.strip()
            raw_sup = project.get("facts_supplement") or {}
            if not isinstance(raw_sup, dict):
                errors["project.facts_supplement"] = "Must be an object."
            else:
                for k, v in raw_sup.items():
                    if k not in REQUIRED_KEYS:
                        errors[f"project.facts_supplement.{k}"] = f"Only these can be supplied: {', '.join(REQUIRED_KEYS)}."
                    elif not isinstance(v, str) or not v.strip():
                        errors[f"project.facts_supplement.{k}"] = "Must be a non-empty string."
                    else:
                        supplement[k] = v.strip()
            project_name = _text(project.get("name")) or supplement.get("project_name") or project_name
        if project.get("facts_supplement") is not None and raw_facts is not None:
            errors["project.facts_supplement"] = "Only used with project.knowledge_md."

    if errors:
        return None, errors
    return VoiceoverRequest(
        video_url=video_url, upload_id=upload_id, icp=icp["id"], language=language, facts=facts,
        knowledge_md=knowledge_md, facts_supplement=supplement, project_name=project_name[:200], cta=cta,
        contact=contact, voice=voice, pronunciation=_text(body.get("pronunciation")), keep_original_audio=keep,
        style=style, music=music, mood=mood, mode=mode, hinglish_form=HINGLISH_STYLES[hstyle],
        instruction=_text(body.get("instruction")), callback_url=callback_url,
        client_reference=_text(body.get("client_reference")),
        idempotency_key=_text(body.get("idempotency_key")) or _text(header_idempotency_key), raw=body,
    ), {}


async def _upload_problem(upload_id: str, caller: str) -> str | None:
    async with SessionLocal() as session:
        up = await session.get(Upload, upload_id)
    if up is None or up.api_client != caller:
        return "Unknown upload_id. Upload the video with POST /v1/uploads first."
    if up.used_by_job:
        return "This upload_id was already used by another request. Upload the video again."
    if up.expires_at < datetime.now(timezone.utc):
        return "This upload has expired (uploads last 24 hours). Upload the video again."
    return None


FACT_LABELS = {k: f["label"] for k, f in FIELDS_BY_KEY.items()}
