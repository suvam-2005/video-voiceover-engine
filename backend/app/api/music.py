"""Change 2: the music library page — list tracks, play them, disable/enable a track."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.music.library import MOODS, disabled_ids, load_library, set_disabled

router = APIRouter(prefix="/music", tags=["music"])


@router.get("/library")
async def library() -> dict:
    lib = load_library()
    off = await disabled_ids()
    tracks = [
        {k: t.get(k) for k in ("id", "mood", "icps", "bpm", "energy", "instruments", "feel", "length_s", "source",
                               "placeholder")}
        | {"mood_label": MOODS[t["mood"]][0], "disabled": t["id"] in off, "url": f"/music/tracks/{t['id']}.mp3"}
        for t in lib["tracks"]
    ]
    return {"placeholder": lib["placeholder"], "moods": {k: v[0] for k, v in MOODS.items()}, "tracks": tracks}


@router.get("/tracks/{track_id}.mp3")
async def track_file(track_id: str) -> FileResponse:
    t = next((x for x in load_library()["tracks"] if x["id"] == track_id), None)
    if t is None or not Path(t["path"]).exists():
        raise HTTPException(404, "Track not found.")
    return FileResponse(t["path"], media_type="audio/mpeg")


class DisableBody(BaseModel):
    disabled: bool


@router.post("/tracks/{track_id}/disabled")
async def disable_track(track_id: str, body: DisableBody) -> dict:
    if not any(x["id"] == track_id for x in load_library()["tracks"]):
        raise HTTPException(404, "Track not found.")
    off = await set_disabled(track_id, body.disabled)
    return {"id": track_id, "disabled": track_id in off}
