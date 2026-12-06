"""Music brief (Qwen) and track selection (Change 2).

Brief: Qwen picks mood + energy + tempo range from the ICP's default mood and what the video
shows. Selection: the best enabled track for that brief, never one used in the project's last
5 jobs while another choice exists."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from app.ai.json_call import ReplyError, call_json
from app.music.library import ICP_MOOD, MOODS, NEIGHBOURS

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
RECENT_JOBS = 5

BRIEF_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["mood", "energy", "bpm_min", "bpm_max", "reason"],
    "properties": {
        "mood": {"type": "string", "enum": list(MOODS)},
        "energy": {"type": "integer"},
        "bpm_min": {"type": "integer"},
        "bpm_max": {"type": "integer"},
        "reason": {"type": "string"},
    },
}


class BriefIn(BaseModel):
    mood: str
    energy: int = Field(ge=1, le=5)
    bpm_min: int = Field(ge=40, le=200)
    bpm_max: int = Field(ge=40, le=220)
    reason: str = ""


def fallback_brief(icp_id: str, mood: str | None = None, why: str = "default mood for this buyer type",
                   allowed: list[str] | None = None) -> dict:
    default = ICP_MOOD.get(icp_id, "warm_acoustic_pop")
    if allowed and default not in allowed:
        default = allowed[0]
    return {"mood": mood or default, "energy": 3, "bpm_min": 80, "bpm_max": 130, "reason": why, "source": "default"}


def brief_messages(icp: dict, language: str, duration_s: float, scenes: list[dict],
                   allowed: list[str] | None = None, mood_label: str | None = None) -> list[dict]:
    """`allowed`: the library moods the voiceover's Mood permits (None = any, the ICP default applies)."""
    cuts_per_min = round(len(scenes) / max(duration_s / 60, 0.1), 1)
    shown = "\n".join(f"- {s.get('label', '')}: {s.get('what_is_shown', '')}" for s in scenes[:40])
    ids = allowed or list(MOODS)
    moods = "\n".join(f"- {mid}: {MOODS[mid][0]}" for mid in ids)
    if allowed:
        head = (f"ICP: {icp['name']}\nRequested feel: {mood_label}. Choose ONLY from the mood ids below "
                f"(first = best default); still set energy and tempo from the video's pace.")
    else:
        head = f"ICP: {icp['name']} (default mood: {ICP_MOOD.get(icp['id'])})"
    user = (
        f"{head}\nLanguage: {language}\n"
        f"Video length: {duration_s:.0f} s, scene changes per minute: {cuts_per_min}\n\n"
        f"Mood ids:\n{moods}\n\nWhat the video shows:\n{shown or '- (no scene list)'}"
    )
    return [{"role": "system", "content": (PROMPTS / "music_brief.md").read_text(encoding="utf-8")},
            {"role": "user", "content": user}]


def brief_schema(allowed: list[str] | None = None) -> dict:
    schema = json.loads(json.dumps(BRIEF_SCHEMA))
    schema["properties"]["mood"]["enum"] = list(allowed or MOODS)
    return schema


def parse_brief(data, allowed: list[str] | None = None) -> dict:
    b = BriefIn.model_validate(data)
    ids = list(allowed or MOODS)
    if b.mood not in ids:
        raise ReplyError([f"mood must be one of: {', '.join(ids)}"])
    lo, hi = sorted((b.bpm_min, b.bpm_max))
    return {"mood": b.mood, "energy": b.energy, "bpm_min": lo, "bpm_max": hi, "reason": b.reason.strip(),
            "source": "qwen"}


async def music_brief(icp: dict, language: str, duration_s: float, scenes: list[dict], *,
                      allowed: list[str] | None = None, mood_label: str | None = None,
                      on_result=None, chat_fn=None) -> tuple[dict, list]:
    """Returns (brief, ChatResults). Falls back to the default mood if Qwen fails.
    `allowed` limits the brief to the Mood's library moods (None = any)."""
    kwargs = {"chat_fn": chat_fn} if chat_fn else {}
    try:
        brief, results = await call_json(
            brief_messages(icp, language, duration_s, scenes, allowed, mood_label),
            json_schema=brief_schema(allowed), schema_name="music_brief",
            parse=lambda d: parse_brief(d, allowed), on_result=on_result, temperature=0.3, max_tokens=400, **kwargs)
        return brief, results
    except Exception:  # noqa: BLE001 — a music brief must never fail the video
        why = ("first music mood for the chosen Mood" if allowed else "default mood for this buyer type")
        return fallback_brief(icp["id"], why=f"{why} (the music brief didn't answer)", allowed=allowed), []


@dataclass
class Choice:
    track: dict
    note: str  # how it was chosen, for the step details


def _tiebreak(seed: str, track_id: str) -> int:
    return int(hashlib.sha256(f"{seed}:{track_id}".encode()).hexdigest()[:8], 16)


def _score(t: dict, brief: dict) -> float:
    energy = abs(int(t.get("energy", 3)) - brief["energy"]) * 2.0
    bpm = int(t.get("bpm", 100))
    outside = max(0, brief["bpm_min"] - bpm, bpm - brief["bpm_max"])
    return energy + outside / 10.0


def select_track(tracks: list[dict], brief: dict, *, disabled: set[str], recent: list[str], seed: str,
                 allowed: list[str] | None = None) -> Choice | None:
    """Best enabled track for the brief. `allowed` = the library moods the voiceover's Mood permits
    (the brief's mood is always first; None = only the brief's mood). Order of preference:
       1. the brief's mood, not used in the last RECENT_JOBS jobs of this project;
       2. the Mood's other allowed library moods, not used recently;
       3. the brief's mood even if used recently: the least recently used one (a mood can have
          fewer tracks than the no-repeat window), then the other allowed moods the same way;
       4. only when no allowed mood has an enabled track: the nearest moods, unused first."""
    enabled = [t for t in tracks if t["id"] not in disabled]
    if not enabled:
        return None
    recent_set = set(recent[:RECENT_JOBS])

    def best(pool: list[dict]) -> dict:
        return min(pool, key=lambda t: (_score(t, brief), _tiebreak(seed, t["id"])))

    mood = brief["mood"]
    order_moods = [mood] + [m for m in (allowed or []) if m != mood]
    fresh = [t for t in enabled if t["id"] not in recent_set]
    for i, m in enumerate(order_moods):
        pool = [t for t in fresh if t["mood"] == m]
        if pool:
            return Choice(best(pool), f"best match in {MOODS[m][0]}" if i == 0 else
                          f"every {MOODS[mood][0]} track was used recently, so the Mood's other music: {MOODS[m][0]}")
    order = {tid: i for i, tid in enumerate(recent)}  # recent is newest first
    for m in order_moods:
        reused = [t for t in enabled if t["mood"] == m]
        if reused:
            return Choice(max(reused, key=lambda t: (order.get(t["id"], -1), _tiebreak(seed, t["id"]))),
                          f"every {MOODS[m][0]} track was used recently; reusing the least recent")
    for n in NEIGHBOURS.get(mood, []):
        near = [t for t in fresh if t["mood"] == n] or [t for t in enabled if t["mood"] == n]
        if near:
            return Choice(best(near), f"no enabled {MOODS[mood][0]} track, so the nearest mood ({MOODS[n][0]})")
    return Choice(best(fresh or enabled), "no track in that mood; closest available")
