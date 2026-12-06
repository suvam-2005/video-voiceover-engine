"""The Mood question: how a voiceover feels (music, voice tone, speed, script tone).

The mapping lives in prompts/moods.json so it can be tweaked without code changes; it is re-read
when the file changes. The ids are fixed (they are part of the API)."""

import json
from pathlib import Path

from app.music.library import MOODS as LIBRARY_MOODS

PATH = Path(__file__).resolve().parent / "prompts" / "moods.json"
MOOD_IDS = ("auto", "energetic", "luxurious", "warm", "calm", "professional", "family", "indian")
DEFAULT = "auto"
FIELDS = ("label", "ai_description", "music_moods", "voice_tone", "wps_factor", "script_tone")

_cache: dict = {"key": None, "moods": None}


class MoodConfigError(Exception):
    pass


def validate(data: dict) -> dict:
    moods = (data or {}).get("moods")
    if not isinstance(moods, dict) or set(moods) != set(MOOD_IDS):
        raise MoodConfigError(f"moods.json must define exactly these moods: {', '.join(MOOD_IDS)}")
    for mid, m in moods.items():
        need = ("label", "ai_description") if mid == DEFAULT else FIELDS
        missing = [f for f in need if not m.get(f)]
        if missing:
            raise MoodConfigError(f"moods.json: mood '{mid}' is missing {', '.join(missing)}")
        if mid == DEFAULT:
            continue
        unknown = [x for x in m["music_moods"] if x not in LIBRARY_MOODS]
        if unknown:
            raise MoodConfigError(f"moods.json: mood '{mid}' uses unknown library moods: {', '.join(unknown)}")
        if not 0.8 <= float(m["wps_factor"]) <= 1.2:
            raise MoodConfigError(f"moods.json: mood '{mid}' wps_factor must be between 0.8 and 1.2")
    return moods


def load() -> dict:
    """{mood id: {...}}, validated; cached until the file changes."""
    key = PATH.stat().st_mtime
    if _cache["key"] != key:
        _cache.update(key=key, moods=validate(json.loads(PATH.read_text(encoding="utf-8"))))
    return _cache["moods"]


def get(mood_id: str | None) -> dict | None:
    """The mood's settings plus its id; None for auto (today's behaviour)."""
    if not mood_id or mood_id == DEFAULT:
        return None
    return {"id": mood_id, **load()[mood_id]}


def label(mood_id: str | None) -> str:
    return load()[mood_id or DEFAULT]["label"]


def snapshot(mood_id: str | None) -> dict:
    """What a script version records: the mood and the exact lines it used."""
    m = get(mood_id)
    if m is None:
        return {"id": DEFAULT, "label": label(DEFAULT)}
    return {k: m[k] for k in ("id", "label", "music_moods", "voice_tone", "wps_factor", "script_tone")}


def options() -> list[dict]:
    return [{"id": mid, "label": m["label"], "description": m["ai_description"]} for mid, m in load().items()]
