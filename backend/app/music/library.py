"""Background music library (Change 2): moods, the track list, and disabled tracks.

The library is <MUSIC_LIBRARY_DIR>/library.json (built once with tools/music_gen/lyria_build.py)."""

import json
from pathlib import Path

from app.config import settings
from app.db import SessionLocal
from app.models import AppSetting

# mood id → (label, default ICP)
MOODS: dict[str, tuple[str, str]] = {
    "warm_acoustic_pop": ("warm acoustic pop", "first_time_buyer"),
    "feelgood_uplifting": ("feel-good uplifting", "family_upgrade"),
    "elegant_cinematic": ("elegant cinematic", "lifestyle_upgrade"),
    "modern_confident": ("modern confident electronic", "first_time_investor"),
    "minimal_tech": ("sleek minimal tech", "seasoned_investor"),
    "global_indian": ("modern global, Indian touch", "nri_investment"),
    "homecoming_piano": ("warm homecoming piano", "nri_home_buyer"),
    "chill_tropical": ("chill breezy tropical", "second_home"),
}
ICP_MOOD = {icp: mood for mood, (_, icp) in MOODS.items()}
# Closest moods, used when every track of the chosen mood is disabled or used recently.
NEIGHBOURS: dict[str, list[str]] = {
    "warm_acoustic_pop": ["feelgood_uplifting", "homecoming_piano", "chill_tropical"],
    "feelgood_uplifting": ["warm_acoustic_pop", "chill_tropical", "modern_confident"],
    "elegant_cinematic": ["homecoming_piano", "global_indian", "minimal_tech"],
    "modern_confident": ["minimal_tech", "feelgood_uplifting", "global_indian"],
    "minimal_tech": ["modern_confident", "elegant_cinematic", "global_indian"],
    "global_indian": ["homecoming_piano", "modern_confident", "elegant_cinematic"],
    "homecoming_piano": ["global_indian", "warm_acoustic_pop", "elegant_cinematic"],
    "chill_tropical": ["warm_acoustic_pop", "feelgood_uplifting", "homecoming_piano"],
}
DISABLED_KEY = "music_disabled"

_cache: dict = {"key": None, "lib": None}


def library_dir() -> Path:
    return Path(settings.music_library_dir)


def load_library() -> dict:
    """{"tracks": [... each with "path"], "placeholder": False}. Cached until the file changes.

    ("placeholder" stays in the shape for the console; the test-tone placeholders were removed.)"""
    path = library_dir() / "library.json"
    if not path.exists():
        return {"tracks": [], "placeholder": False}
    key = (str(path), path.stat().st_mtime)
    if _cache["key"] == key:
        return _cache["lib"]
    data = json.loads(path.read_text(encoding="utf-8"))
    tracks = []
    for t in data.get("tracks", []):
        if t.get("mood") in MOODS:
            tracks.append({**t, "path": str(path.parent / t["file"])})
    lib = {"tracks": tracks, "placeholder": False}
    _cache.update(key=key, lib=lib)
    return lib


async def disabled_ids() -> set[str]:
    async with SessionLocal() as session:
        row = await session.get(AppSetting, DISABLED_KEY)
    return set(json.loads(row.value)) if row else set()


async def set_disabled(track_id: str, disabled: bool) -> set[str]:
    async with SessionLocal() as session:
        row = await session.get(AppSetting, DISABLED_KEY, with_for_update=True)
        ids = set(json.loads(row.value)) if row else set()
        ids = (ids | {track_id}) if disabled else (ids - {track_id})
        if row is None:
            session.add(AppSetting(key=DISABLED_KEY, value=json.dumps(sorted(ids))))
        else:
            row.value = json.dumps(sorted(ids))
        await session.commit()
    return ids
