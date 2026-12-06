"""A music track listed in library.json whose MP3 is missing (the MP3s aren't in git) never fails the
job: the voiceover is made without music, with the same warning in the live feed, the job details
(the voicing's note) and the API result's warnings. Without music, the video's own sound is kept and
ducked under the voice (as in Phase 6) unless the caller explicitly sent keep_original_audio=false."""

import pytest

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.ai.openrouter import ChatResult
from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobEvent, JobState, Output, Upload, Voicing
from app.pipeline import auto
from app.pipeline.reel_voice import KEPT_SOUND, keeps_original_when_music_missing, missing_music_warning, music_warnings
from app.v1 import service
from tests.test_api_v1 import FakeQueue, body, purge, run

TRACK = "zz-test-01"  # listed in the test library, no MP3 on disk
WARNING = f"Music track {TRACK} is missing from the library; made without music."
WARNING_KEPT = f"{WARNING} The video's original sound is kept, ducked under the voice."

REEL = {"hook_formula": "Question", "central_proposition": "A first home with a rooftop pool.", "accuracy_notes": [],
        "lines": [
            {"part": "hook", "text": "Still renting?", "spoken": "Still renting?", "spoken_roman": None},
            {"part": "proof", "text": "A rooftop pool.", "spoken": "A rooftop pool.", "spoken_roman": None},
            {"part": "aside", "text": "Yes.", "spoken": "Yes.", "spoken_roman": None},
            {"part": "tagline", "text": "Space to grow.", "spoken": "Space to grow.", "spoken_roman": None},
            {"part": "cta", "text": "Book a visit.", "spoken": "Book a visit.", "spoken_roman": None}]}


async def fake_chat(messages, *, schema_name=None, **kw):
    content = {
        "scenes": {"scenes": [{"start": 0, "end": 10, "label": "colour bars", "what_is_shown": "Colour bars."}]},
        "music_brief": {"mood": "warm_acoustic_pop", "energy": 3, "bpm_min": 80, "bpm_max": 110, "reason": "r"},
        "reel_script": REEL,
        "fact_audit": {"claims": []},
    }[schema_name]
    return ChatResult(content=json.dumps(content), model="fake", cost_usd=0.0)


def test_warning_text_and_how_it_is_read_back():
    assert missing_music_warning(TRACK) == WARNING
    assert missing_music_warning(TRACK, keeps_sound=True) == WARNING_KEPT and KEPT_SOUND in WARNING_KEPT
    V0 = type("V0", (), {"note": WARNING_KEPT})
    assert music_warnings(V0()) == [WARNING_KEPT]

    class V:
        note = f"Script shortened 1× to fit · {WARNING}"
    assert music_warnings(V()) == [WARNING]
    V.note = "Script shortened 1× to fit"
    assert music_warnings(V()) == []


@pytest.mark.parametrize("has_audio, request_keep, keeps", [
    (True, None, True),     # default: keep the original sound
    (True, False, False),   # the caller said no: voice only
    (True, True, True),
    (False, None, False),   # nothing to keep
])
def test_when_the_original_sound_is_kept(has_audio, request_keep, keeps):
    req = {} if request_keep is None else {"keep_original_audio": request_keep}
    job = type("J", (), {"has_audio": has_audio, "request": req})()
    assert keeps_original_when_music_missing(job) is keeps


@pytest.mark.parametrize("request_keep, warning, original", [
    (None, WARNING_KEPT, "kept"),     # left out: the original sound is kept, ducked under the voice
    (False, WARNING, "removed"),      # explicitly false: voice only
])
def test_missing_music_file_makes_the_video_without_music(monkeypatch, tmp_path, request_keep, warning, original):
    from app.ai import json_call
    real_call_json = json_call.call_json

    async def call_json_fake(*a, **kw):
        kw["chat_fn"] = fake_chat
        return await real_call_json(*a, **kw)
    for mod in ("app.pipeline.generate", "app.pipeline.rewrite", "app.pipeline.reel_generate",
                "app.pipeline.reel_voice", "app.pipeline.quality", "app.music.choose"):
        monkeypatch.setattr(f"{mod}.call_json", call_json_fake)
    monkeypatch.setattr(settings, "tts_model", "fake")

    async def no_webhook(*a, **k):
        pass
    monkeypatch.setattr(auto, "schedule_webhook", no_webhook)

    library = tmp_path / "music_library"
    library.mkdir()
    (library / "library.json").write_text(json.dumps({"source": "test", "tracks": [
        {"id": TRACK, "file": f"{TRACK}.mp3", "mood": "warm_acoustic_pop", "icps": ["first_time_buyer"],
         "bpm": 96, "energy": 3, "length_s": 120.0}]}), encoding="utf-8")
    monkeypatch.setattr(settings, "music_library_dir", str(library))

    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=25:duration=10", "-f", "lavfi", "-i", "sine=frequency=1000:duration=10",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)

    async def go():
        up_dir = Path(settings.storage_dir) / "uploads" / "upl_nomusic"
        up_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, up_dir / "video")
        async with SessionLocal() as s:
            s.add(Upload(id="upl_nomusic", api_client="tester", path=str(up_dir / "video"),
                         size_bytes=src.stat().st_size, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            await s.commit()
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        try:
            _, created = await service.create(
                body(video_url=None, upload_id="upl_nomusic", client_reference="t-nomusic", style="reel",
                     music="auto", **({} if request_keep is None else {"keep_original_audio": request_keep})),
                "tester", redis, FakeQueue())
            jid = created["id"]
            await auto.api_pipeline({"redis": redis}, jid, 1, None)
            async with SessionLocal() as s:
                job = await s.get(Job, __import__("uuid").UUID(jid))
                from app.v1.results import build_result
                result = await build_result(s, job)
                voicing = await s.get(Voicing, job.chosen_voicing_id)
                out = await s.scalar(select(Output).where(Output.job_id == job.id))
                events = (await s.scalars(select(JobEvent).where(JobEvent.job_id == job.id))).all()
            # the job finished (it used to fail with "Music track … is missing from the library.")
            assert job.state == JobState.DONE, (job.error_code, job.error)
            assert result["status"] == "done" and result["files"]["video_url"]
            # API result warnings (exact text)
            assert result["warnings"] == [warning]
            # job details: the voicing has no music and its note carries the warning
            assert voicing.music is None and warning in (voicing.note or "")
            assert result["summary"]["music"] is None
            # live feed
            assert any(warning in (e.message or "") for e in events)
            assert any(warning in (e.detail or "") for e in events if e.status == "done")
            # the original sound: kept and ducked (Phase 6 levels), or removed when the caller said so
            assert result["summary"]["original_audio"] == original
            assert out.keep_original_audio is (original == "kept")
            if original == "kept":
                assert "under the voice" in out.note and "in pauses" in out.note
            else:
                assert "voice only" in out.note
            # the final video exists and matches the video length
            assert out and Path(out.path).exists() and abs(out.duration_s - 10.0) <= 0.05
        finally:
            await redis.aclose()
            await purge("t-nomusic")
            shutil.rmtree(up_dir, ignore_errors=True)
            async with SessionLocal() as s:
                await s.execute(delete(Upload).where(Upload.id == "upl_nomusic"))
                await s.commit()
    run(go())
