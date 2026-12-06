"""Phase 6: file names, script text, merge/download endpoints, cleanup (real DB; fake queue)."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import httpx
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.config import settings
from app.db import SessionLocal, engine
from app.main import app
from app.models import Job, JobState, Output, Project, ScriptVersion, Voicing
from app.pipeline.delivery_tasks import cleanup_old_jobs
from app.pipeline.deliver import ascii_fallback, file_base, safe_part, script_text


def run(coro):
    async def wrapped():
        try:
            return await coro
        finally:
            await engine.dispose()
    return asyncio.run(wrapped())


# --- names and script -------------------------------------------------------------------

def test_file_base_examples():
    kw = dict(voice="Kore", form="spoken", keep_original=True, clash=False)
    assert file_base("Seabreeze", "first_time_buyer", "hindi", 3, **kw) == "Seabreeze_FirstTimeBuyer_Hindi_v3"
    assert file_base("Seabreeze Heights (Phase 2)", "nri_home_buyer", "english", 1, **kw) == \
        "SeabreezeHeightsPhase2_NRIHomeBuyer_English_v1"
    assert file_base("Seabreeze", "second_home", "hinglish", 2, **{**kw, "form": "spoken_roman"}) == \
        "Seabreeze_SecondHome_Hinglish_v2_Roman"


def test_file_base_adds_voice_and_sound_when_a_version_already_has_an_output():
    assert file_base("Seabreeze", "first_time_buyer", "hindi", 6, voice="Puck", form="spoken",
                     keep_original=False, clash=True) == "Seabreeze_FirstTimeBuyer_Hindi_v6_Puck_VoiceOnly"


def test_hindi_project_names_kept_with_ascii_fallback():
    assert safe_part("रिवेंज़ा हाइट्स") == "रिवेंज़ाहाइट्स"
    assert ascii_fallback("रिवेंज़ा_FirstTimeBuyer_Hindi_v1.mp4") == "_FirstTimeBuyer_Hindi_v1.mp4"
    assert safe_part("   ") == "Project"


def test_script_text_written_form_with_timestamps():
    segs = [
        {"start": 7.6, "final_s": 6.9, "end": 15.5, "text": "Second line."},
        {"start": 0.3, "final_s": 5.77, "end": 7.6, "text": " First line. "},
    ]
    txt = script_text(project_name="Seabreeze", icp_name="First-time buyer", language="hindi", version=6,
                      voice="Kore", form_label=None, duration_s=73.05, segments=segs)
    assert txt == (
        "Seabreeze — First-time buyer — Hindi — version 6\n"
        "Voice: Kore · Video length 1:13\n\n"
        "[00:00.3 – 00:06.1]\nFirst line.\n\n"
        "[00:07.6 – 00:14.5]\nSecond line.\n"
    )


# --- endpoints ---------------------------------------------------------------------

class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, *args):
        self.jobs.append(args)


async def client():
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.arq = FakeQueue()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


SEGS = [{"index": 1, "start": 0.3, "end": 4.0, "final_s": 3.5, "component": "hook", "scene": "",
         "text": "Line one, as voiced.", "spoken": "x", "spoken_roman": None, "clip": "seg01.wav", "flag": None}]


async def make_job(tmp: Path, *, state=JobState.READY_TO_MERGE, chosen=True, has_audio=True):
    (tmp / "track.wav").write_bytes(b"RIFF....WAVE")
    (tmp / "track.mp3").write_bytes(b"ID3fake-mp3")
    async with SessionLocal() as s:
        p = Project(name="Seabreeze", knowledge_md="- Project Name: Seabreeze")
        s.add(p)
        await s.flush()
        j = Job(project_id=p.id, video_path=str(tmp / "input.mp4"), duration_s=15.0, has_audio=has_audio, state=state,
                icp="first_time_buyer", language="hindi", answers={"cta": "site_visit", "contact": "+91 90000 00000"})
        s.add(j)
        await s.flush()
        s.add(ScriptVersion(job_id=j.id, version=3, script={"icp": "first_time_buyer", "icp_name": "First-time buyer",
                                                           "language": "hindi", "segments": SEGS}))
        v = Voicing(job_id=j.id, version=3, voice="Kore", form="spoken", status="done", segments=SEGS,
                    wav_path=str(tmp / "track.wav"), mp3_path=str(tmp / "track.mp3"), duration_s=15.0)
        s.add(v)
        await s.flush()
        if chosen:
            j.chosen_voicing_id = v.id
        await s.commit()
        return p.id, j.id, v.id


async def cleanup(pid, jid):
    async with SessionLocal() as s:
        await s.execute(delete(Job).where(Job.id == jid))
        await s.execute(delete(Project).where(Project.id == pid))
        await s.commit()


def test_merge_needs_a_chosen_voicing_and_queues_the_task(tmp_path):
    async def go():
        pid, jid, vid = await make_job(tmp_path, chosen=False)
        try:
            async with await client() as c:
                r = await c.post(f"/jobs/{jid}/merge", json={"keep_original_audio": True})
                assert r.status_code == 409 and "Proceed first" in r.json()["detail"]
                async with SessionLocal() as s:
                    (await s.get(Job, jid)).chosen_voicing_id = vid
                    await s.commit()
                r = await c.post(f"/jobs/{jid}/merge", json={"keep_original_audio": True})
                assert r.status_code == 200
                assert r.json()["file_base"] == "Seabreeze_FirstTimeBuyer_Hindi_v3"
                assert app.state.arq.jobs[-1][0] == "merge_task"
                # Merging now: every other action waits.
                r = await c.post(f"/jobs/{jid}/merge", json={"keep_original_audio": False})
                assert r.json()["detail"] == "Still working on the last request — wait for it to finish."
                assert (await c.post(f"/jobs/{jid}/regenerate", json={})).status_code == 409
        finally:
            await cleanup(pid, jid)
    run(go())


def test_merge_again_keeps_earlier_outputs_and_avoids_name_clash(tmp_path):
    async def go():
        pid, jid, vid = await make_job(tmp_path, state=JobState.DONE)
        try:
            async with SessionLocal() as s:
                s.add(Output(job_id=jid, voicing_id=vid, version=3, voice="Kore", form="spoken",
                             keep_original_audio=True, status="done", file_base="Seabreeze_FirstTimeBuyer_Hindi_v3"))
                await s.commit()
            async with await client() as c:
                r = await c.post(f"/jobs/{jid}/merge", json={"keep_original_audio": False})
                assert r.json()["file_base"] == "Seabreeze_FirstTimeBuyer_Hindi_v3_Kore_VoiceOnly"
                job = (await c.get(f"/jobs/{jid}")).json()
            assert [o["file_base"] for o in job["outputs"]] == [
                "Seabreeze_FirstTimeBuyer_Hindi_v3_Kore_VoiceOnly", "Seabreeze_FirstTimeBuyer_Hindi_v3"]
        finally:
            await cleanup(pid, jid)
    run(go())


def test_no_sound_video_never_keeps_original_audio(tmp_path):
    async def go():
        pid, jid, _ = await make_job(tmp_path, has_audio=False)
        try:
            async with await client() as c:
                await c.post(f"/jobs/{jid}/merge", json={"keep_original_audio": True})
            async with SessionLocal() as s:
                o = await s.scalar(select(Output).where(Output.job_id == jid))
                assert o.keep_original_audio is False
        finally:
            await cleanup(pid, jid)
    run(go())


def test_downloads_have_sensible_names(tmp_path):
    async def go():
        pid, jid, vid = await make_job(tmp_path, state=JobState.DONE)
        mp4 = tmp_path / "output.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
        try:
            async with SessionLocal() as s:
                o = Output(job_id=jid, voicing_id=vid, version=3, voice="Kore", form="spoken", keep_original_audio=True,
                           status="done", file_base="Seabreeze_FirstTimeBuyer_Hindi_v3", path=str(mp4))
                s.add(o)
                await s.commit()
                oid = o.id
            async with await client() as c:
                inline = await c.get(f"/jobs/{jid}/outputs/{oid}/video")
                assert inline.headers["content-disposition"].startswith("inline;")
                dl = await c.get(f"/jobs/{jid}/outputs/{oid}/video?download=1")
                assert dl.headers["content-type"] == "video/mp4"
                assert 'attachment; filename="Seabreeze_FirstTimeBuyer_Hindi_v3.mp4"' in dl.headers["content-disposition"]
                mp3 = await c.get(f"/jobs/{jid}/outputs/{oid}/voice.mp3")
                assert mp3.content == b"ID3fake-mp3" and "Seabreeze_FirstTimeBuyer_Hindi_v3.mp3" in unquote(
                    mp3.headers["content-disposition"])
                txt = await c.get(f"/jobs/{jid}/outputs/{oid}/script.txt")
                assert txt.text.startswith("Seabreeze — First-time buyer — Hindi — version 3")
                assert "[00:00.3 – 00:03.8]\nLine one, as voiced." in txt.text
                assert (await c.get(f"/jobs/{jid}/outputs/99999/video")).status_code == 404
        finally:
            await cleanup(pid, jid)
    run(go())


# --- cleanup -----------------------------------------------------------------------

def test_cleanup_removes_only_old_jobs_inside_storage(tmp_path):
    storage = tmp_path / "storage"
    outside = tmp_path / "keep-me.txt"
    outside.write_text("not in storage/jobs")

    async def go():
        now = datetime.now(timezone.utc)
        ids = {}
        async with SessionLocal() as s:
            p = Project(name="P6 Cleanup Test")
            s.add(p)
            await s.flush()
            for name, age_days in (("old", 10), ("recent", 2)):
                j = Job(project_id=p.id, video_path="x", state=JobState.DONE)
                s.add(j)
                await s.flush()
                j.updated_at = now - timedelta(days=age_days)
                ids[name] = j.id
                folder = storage / "jobs" / str(j.id)
                folder.mkdir(parents=True)
                (folder / "input.mp4").write_bytes(b"video")
            await s.commit()
            pid = p.id
        try:
            assert await cleanup_old_jobs(0, storage, now) == []  # off
            assert (storage / "jobs" / str(ids["old"])).exists()
            removed = await cleanup_old_jobs(7, storage, now)
            assert ids["old"] in removed and ids["recent"] not in removed
            assert not (storage / "jobs" / str(ids["old"])).exists()
            assert (storage / "jobs" / str(ids["recent"]) / "input.mp4").exists()
            assert outside.exists()
            async with SessionLocal() as s:
                old = await s.get(Job, ids["old"])
                assert old is not None and old.files_removed_at is not None  # records kept
                assert (await s.get(Job, ids["recent"])).files_removed_at is None
            assert ids["old"] not in await cleanup_old_jobs(7, storage, now)  # not twice
        finally:
            async with SessionLocal() as s:
                await s.execute(delete(Job).where(Job.project_id == pid))
                await s.execute(delete(Project).where(Project.id == pid))
                await s.commit()
    run(go())
