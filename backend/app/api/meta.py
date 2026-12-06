from fastapi import APIRouter, HTTPException

from app.ai.tts import SUGGESTED, VOICES
from app.db import SessionLocal
from app import moods
from app.facts import CTAS, FIELDS, LANGUAGES
from app.icps import ICPS
from app.models import AppSetting
from app.pipeline.voice import FORM_LABEL, default_voice, hinglish_style

router = APIRouter(tags=["inputs"])


@router.get("/voices")
async def list_voices() -> dict:
    """The 30 Gemini voices, four suggested first, and the current default."""
    ordered = list(SUGGESTED) + [v for v in VOICES if v not in SUGGESTED]
    return {
        "voices": [{"id": v, "note": SUGGESTED.get(v)} for v in ordered],
        "default": await default_voice(),
    }


@router.get("/settings")
async def get_settings() -> dict:
    return {"default_voice": await default_voice(), "hinglish_style": await hinglish_style()}


@router.put("/settings")
async def put_settings(body: dict) -> dict:
    """Any of: default_voice (one of the 30 voices), hinglish_style ("spoken" | "spoken_roman")."""
    changes: dict[str, str] = {}
    if "default_voice" in body:
        if body["default_voice"] not in VOICES:
            raise HTTPException(422, {"message": "Choose one of the listed voices.", "fields": {"default_voice": "Unknown voice."}})
        changes["default_voice"] = body["default_voice"]
    if "hinglish_style" in body:
        if body["hinglish_style"] not in FORM_LABEL:
            raise HTTPException(422, {"message": "Choose a Hinglish style.", "fields": {"hinglish_style": "Unknown style."}})
        changes["hinglish_style"] = body["hinglish_style"]
    async with SessionLocal() as session:
        for key, value in changes.items():
            row = await session.get(AppSetting, key)
            if row is None:
                session.add(AppSetting(key=key, value=value))
            else:
                row.value = value
        await session.commit()
    return await get_settings()


@router.get("/icps")
async def list_icps() -> list[dict]:
    return ICPS


@router.get("/form-options")
async def form_options() -> dict:
    """Question-form fields, languages and CTA choices, so the UI is driven by one list."""
    return {
        "fields": FIELDS,
        "languages": [{"id": k, "label": v} for k, v in LANGUAGES.items()],
        "ctas": [{"id": k, "label": v} for k, v in CTAS.items()],
        "moods": moods.options(),  # Mood question (labels from prompts/moods.json)
    }
