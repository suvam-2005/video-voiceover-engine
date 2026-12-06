"""Qwen call 1: frames → scene list [{start, end, label, what_is_shown}]."""

import base64
from pathlib import Path

from pydantic import BaseModel, Field

from app.ai.json_call import ReplyError

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MIN_SCENE_S = 0.3

SCENES_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scenes"],
    "properties": {
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["start", "end", "label", "what_is_shown"],
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "label": {"type": "string"},
                    "what_is_shown": {"type": "string"},
                },
            },
        }
    },
}


class SceneIn(BaseModel):
    start: float
    end: float
    label: str = Field(min_length=1)
    what_is_shown: str = Field(min_length=1)


class ScenesIn(BaseModel):
    scenes: list[SceneIn] = Field(min_length=1)


def build_messages(frames: list[tuple[float, Path]], duration: float) -> list[dict]:
    content: list[dict] = [
        {"type": "text", "text": f"The video is {duration:.1f} seconds long. {len(frames)} frames follow."}
    ]
    for t, path in frames:
        b64 = base64.b64encode(path.read_bytes()).decode()
        content.append({"type": "text", "text": f"Frame at {t:.1f} s"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    return [
        {"role": "system", "content": (PROMPTS / "scenes.md").read_text(encoding="utf-8")},
        {"role": "user", "content": content},
    ]


def tidy_scenes(raw: list[dict] | list[SceneIn], duration: float) -> list[dict]:
    """Sort, clamp to [0, duration], make contiguous, merge slivers."""
    items = [s if isinstance(s, SceneIn) else SceneIn(**s) for s in raw]
    items = sorted(items, key=lambda s: (s.start, s.end))
    out: list[dict] = []
    for s in items:
        start = max(0.0, min(s.start, duration))
        end = max(0.0, min(s.end, duration))
        if end <= start:
            continue
        out.append({"start": start, "end": end, "label": s.label.strip(), "what_is_shown": s.what_is_shown.strip()})
    if not out:
        raise ReplyError(["No usable scenes: every scene had end <= start or was outside the video."])

    # Contiguous: first starts at 0, last ends at duration, and a gap or overlap
    # between neighbours is split at its midpoint (kept inside both scenes' range).
    out[0]["start"] = 0.0
    out[-1]["end"] = duration
    for prev, cur in zip(out, out[1:]):
        b = (prev["end"] + cur["start"]) / 2
        b = max(prev["start"], min(b, cur["end"]))
        prev["end"] = cur["start"] = b

    # Merge slivers into the previous scene (or the next one, for the first).
    merged: list[dict] = []
    for s in out:
        if merged and s["end"] - s["start"] < MIN_SCENE_S:
            merged[-1]["end"] = s["end"]
        else:
            merged.append(s)
    if len(merged) > 1 and merged[0]["end"] - merged[0]["start"] < MIN_SCENE_S:
        merged[1]["start"] = 0.0
        merged.pop(0)

    for s in merged:
        s["start"], s["end"] = round(s["start"], 2), round(s["end"], 2)
    return merged


def parse_reply(duration: float):
    def parse(data) -> list[dict]:
        return tidy_scenes(ScenesIn.model_validate(data).scenes, duration)

    return parse


def summary(scenes: list[dict], show: int = 4) -> str:
    """'found 9 scenes (aerial view, lobby, pool, 2 BHK interior…)'"""
    labels: list[str] = []
    for s in scenes:
        if s["label"].lower() not in (l.lower() for l in labels):
            labels.append(s["label"])
    shown = ", ".join(labels[:show]) + ("…" if len(labels) > show else "")
    n = len(scenes)
    return f"found {n} scene{'s' if n != 1 else ''} ({shown})"
