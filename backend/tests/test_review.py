"""Phase 5: regenerate brief, proceed + red-flag gate, one-action-at-a-time lock, versions list,
and "Regenerate this line" end to end (real DB, Redis and ffmpeg; fake voice, fake Qwen, fake queue)."""

import asyncio
import re
import shutil
import uuid
from pathlib import Path

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.ai.openrouter import ChatResult
from app.config import settings
from app.db import SessionLocal, engine
from app.main import app
from app.models import AICall, Job, JobEvent, JobState, Project, ScriptVersion, Voicing
from app.pipeline import audio
from app.pipeline.budget import compute_budget
from app.pipeline.script import build_brief, regenerate_section
from app.pipeline.voice import regenerate_line, voice_form


def run(coro):
    """One event loop per test; dispose the pool so the next test's loop starts clean."""
    async def wrapped():
        try:
            return await coro
        finally:
            await engine.dispose()
    return asyncio.run(wrapped())


# --- brief ---------------------------------------------------------------------------

PREV = {"hook_category": "Price and affordability", "segments": [
    {"component": "hook", "start": 0.3, "end": 4, "text": "Your first home from ₹45 lakh."},
    {"component": "call_to_action", "start": 4, "end": 9, "text": "Book a site visit."},
]}


def test_send_applies_the_note_and_keeps_the_rest():
    out = "\n".join(regenerate_section(PREV, "Make the opening about the pool"))
    assert "Apply this change, keep what was not mentioned:" in out
    assert "> Make the opening about the pool" in out
    assert "Your first home from ₹45 lakh." in out and "Price and affordability" in out
    assert "breaks the facts rules" in out


def test_skip_asks_for_a_clearly_different_version():
    out = "\n".join(regenerate_section(PREV, None))
    assert "Write a clearly different version: different hook category or angle, same facts." in out
    assert 'Do not reuse the opening "Price and affordability"' in out


def test_brief_only_has_the_section_when_regenerating():
    kw = dict(icp={"name": "First-time buyer", "focus": "x"}, language="english", budget=compute_budget(10, "english"),
              scenes=[], project_facts_md="- Project Name: X", supplement=None, supplement_labels={},
              cta_label="Site visit", contact="+91 90000 00000", pronunciation=None, project_name=None)
    assert "Previous version" not in build_brief(**kw)
    assert "## Previous version (regenerate)" in build_brief(**kw, previous=PREV, instruction=None)


# --- fixtures: a job with a script and voicings, built straight in the DB ---------------

SEGMENTS = [
    {"component": "hook", "start": 0.3, "end": 4.0, "scene": "aerial", "text": "Your first home is here.",
     "spoken": "Your first home is here.", "spoken_roman": None},
    {"component": "value_demonstration", "start": 4.0, "end": 9.0, "scene": "pool",
     "text": "A rooftop pool for slow evenings.", "spoken": "A rooftop pool for slow evenings.", "spoken_roman": None},
    {"component": "call_to_action", "start": 9.0, "end": 13.5, "scene": "card", "text": "Book a site visit today.",
     "spoken": "Book a site visit today.", "spoken_roman": None},
]


async def make_job(tmp: Path) -> tuple[uuid.UUID, uuid.UUID]:
    async with SessionLocal() as s:
        p = Project(name="P5 Test Project", knowledge_md="- Project Name: Test Homes\n- Location: Test Nagar",
                    facts={"project_name": "Test Homes"})
        s.add(p)
        await s.flush()
        j = Job(project_id=p.id, video_path=str(tmp / "input.mp4"), duration_s=15.0, state=JobState.REVIEW,
                icp="first_time_buyer", language="english", answers={"cta": "site_visit", "contact": "+91 90000 00000"},
                scenes=[{"start": 0, "end": 15, "label": "x", "what_is_shown": "x"}])
        s.add(j)
        await s.flush()
        s.add(ScriptVersion(job_id=j.id, version=1, script={
            "hook_category": "Lifestyle", "segments": SEGMENTS, "language": "english", "icp": "first_time_buyer",
            "icp_name": "First-time buyer", "budget": compute_budget(15.0, "english").as_dict(), "accuracy_notes": [],
            "warnings": [], "unverified_numbers": [], "word_count": 16, "cost_usd": 0.001}))
        await s.commit()
        return p.id, j.id


async def add_voicing(jid, version=1, red=False, status="done", tmp: Path | None = None) -> int:
    async with SessionLocal() as s:
        segs = [{**seg, "index": i, "flag": "red" if red and i == 2 else None, "clip": f"seg{i:02d}.wav"}
                for i, seg in enumerate(SEGMENTS, 1)]
        v = Voicing(job_id=jid, version=version, voice="Kore", form="spoken", status=status, segments=segs,
                    has_red_flags=red, wav_path=str((tmp or Path("/tmp")) / "track.wav"),
                    mp3_path=str((tmp or Path("/tmp")) / "track.mp3"), duration_s=15.0, cost_usd=0.002)
        s.add(v)
        await s.flush()
        s.add(AICall(job_id=jid, version=version, kind="tts", model="m", cost_usd=0.002))
        await s.commit()
        return v.id


async def cleanup(pid, jid):
    async with SessionLocal() as s:
        await s.execute(delete(Job).where(Job.id == jid))
        await s.execute(delete(Project).where(Project.id == pid))
        await s.commit()


class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, *args):
        self.jobs.append(args)


async def client():
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.arq = FakeQueue()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# --- proceed ---------------------------------------------------------------------------

def test_proceed_red_flag_gate_then_ready_to_merge(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            red = await add_voicing(jid, red=True, tmp=tmp_path)
            ok = await add_voicing(jid, tmp=tmp_path)
            async with await client() as c:
                r = await c.post(f"/jobs/{jid}/proceed", json={"voicing_id": red})
                assert r.status_code == 409
                d = r.json()["detail"]
                assert d["code"] == "red_flags" and d["lines"] == [{"index": 2, "text": SEGMENTS[1]["text"]}]

                r = await c.post(f"/jobs/{jid}/proceed", json={"voicing_id": red, "acknowledge_red_flags": True})
                assert r.status_code == 200
                job = r.json()
                assert job["state"] == "ready_to_merge"
                assert job["chosen"] == {"voicing_id": red, "version": 1, "voice": "Kore", "form": "spoken",
                                         "red_flags_acknowledged": True}
                assert [v["chosen"] for v in job["versions_list"]] == [True]

                # Proceed again with another track replaces the choice.
                r = await c.post(f"/jobs/{jid}/proceed", json={"voicing_id": ok})
                assert r.json()["chosen"]["voicing_id"] == ok and not r.json()["chosen"]["red_flags_acknowledged"]
            async with SessionLocal() as s:
                sv = await s.scalar(select(ScriptVersion).where(ScriptVersion.job_id == jid))
                assert sv.wav_path == str(tmp_path / "track.wav")
                msgs = (await s.scalars(select(JobEvent.message).where(JobEvent.job_id == jid))).all()
                assert any(m.startswith("Proceeding — version 1, Kore chosen. Ready to merge.") for m in msgs)
        finally:
            await cleanup(pid, jid)
    run(go())


def test_proceed_refuses_other_jobs_tracks_and_unfinished_ones(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        pid2, jid2 = await make_job(tmp_path)
        try:
            other = await add_voicing(jid2, tmp=tmp_path)
            running = await add_voicing(jid, status="running", tmp=tmp_path)
            async with await client() as c:
                assert (await c.post(f"/jobs/{jid}/proceed", json={"voicing_id": other})).status_code == 404
                assert (await c.post(f"/jobs/{jid}/proceed", json={"voicing_id": running})).status_code == 409
        finally:
            await cleanup(pid, jid)
            await cleanup(pid2, jid2)
    run(go())


# --- one action at a time ----------------------------------------------------------

def test_every_action_refused_while_one_is_running(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            vid = await add_voicing(jid, tmp=tmp_path)
            async with SessionLocal() as s:
                (await s.get(Job, jid)).state = JobState.GENERATING
                await s.commit()
            async with await client() as c:
                calls = [
                    ("/regenerate", {"instruction": "x"}),
                    ("/voice", {"voice": "Puck"}),
                    (f"/voicings/{vid}/segments/2/regenerate", {}),
                    ("/proceed", {"voicing_id": vid}),
                    ("/generate", None),
                ]
                for path, body in calls:
                    r = await c.post(f"/jobs/{jid}{path}", json=body)
                    assert r.status_code == 409, path
                    assert r.json()["detail"] == "Still working on the last request — wait for it to finish.", path
                assert app.state.arq.jobs == []
        finally:
            await cleanup(pid, jid)
    run(go())


def test_regenerate_queues_version_2_and_locks_the_job(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            async with await client() as c:
                assert (await c.post(f"/jobs/{jid}/regenerate", json={"instruction": "x" * 1001})).status_code == 422
                r = await c.post(f"/jobs/{jid}/regenerate", json={"instruction": "  Warmer opening  "})
                assert r.json() == {"version": 2, "from_version": 1, "mode": "note"}
                assert app.state.arq.jobs[-1] == ("generate_script", str(jid), 2,
                                                  {"from_version": 1, "instruction": "Warmer opening"})
                r = await c.post(f"/jobs/{jid}/regenerate", json={"instruction": None})
                assert r.status_code == 409  # the first one is still "running"
            async with SessionLocal() as s:
                assert (await s.get(Job, jid)).state == JobState.GENERATING
        finally:
            await cleanup(pid, jid)
    run(go())


def test_versions_list_with_cost_and_line_regenerates(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            base = await add_voicing(jid, tmp=tmp_path)
            async with SessionLocal() as s:
                s.add(Voicing(job_id=jid, version=1, voice="Kore", form="spoken", status="done", segments=[],
                              based_on_id=base, note="Line 2 regenerated"))
                s.add(AICall(job_id=jid, version=1, kind="rewrite", model="m", cost_usd=0.0005))
                await s.commit()
            async with await client() as c:
                v = (await c.get(f"/jobs/{jid}/versions")).json()
            assert len(v) == 1 and v[0]["version"] == 1
            assert v[0]["cost_usd"] == pytest.approx(0.0025)
            assert v[0]["line_regenerates"] == 1 and v[0]["mode"] is None
        finally:
            await cleanup(pid, jid)
    run(go())


# --- Regenerate this line, end to end -----------------------------------------------

async def fake_chat(messages, **kw):
    """Fake Qwen for rewrites: answers with about the number of words the prompt asks for."""
    n = int(re.search(r"(?:about|at most) (\d+) words", messages[0]["content"]).group(1))
    words = " ".join(["calm"] * n)
    return ChatResult(content=f'{{"text": "{words}", "spoken": "{words}", "spoken_roman": null}}', model="fake",
                      cost_usd=0.0)


def test_regenerate_line_rebuilds_only_that_line(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "tts_model", "fake")

    async def go():
        pid, jid = await make_job(tmp_path)
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        try:
            async with SessionLocal() as s:
                job = await s.get(Job, jid)
                project = await s.get(Project, pid)
                sv = await s.scalar(select(ScriptVersion).where(ScriptVersion.job_id == jid))
            base = await voice_form(redis, jid, job=job, project=project, sv=sv, voice="Kore", form="spoken",
                                    chat_fn=fake_chat)
            base_dir = Path(base.wav_path).parent

            new = await regenerate_line(redis, jid, base.id, 2, "make it calmer", chat_fn=fake_chat)
            assert new.status == "done" and new.based_on_id == base.id
            assert new.note == "Line 2 regenerated: “make it calmer”"
            assert abs(new.duration_s - 15.0) <= audio.TRACK_TOLERANCE_S
            new_dir = Path(new.wav_path).parent
            line2 = next(s for s in new.segments if s["index"] == 2)
            assert line2["regenerated"] and line2["instruction"] == "make it calmer" and "calm" in line2["text"]
            for i in (1, 3):  # other lines keep their exact clips
                assert (new_dir / f"seg{i:02d}.wav").read_bytes() == (base_dir / f"seg{i:02d}.wav").read_bytes()
            assert (new_dir / "seg02.wav").read_bytes() != (base_dir / "seg02.wav").read_bytes()
            async with SessionLocal() as s:  # the old voicing is untouched and still playable
                old = await s.get(Voicing, base.id)
                assert old.status == "done" and Path(old.wav_path).exists()
                msgs = (await s.scalars(select(JobEvent.message).where(JobEvent.job_id == jid))).all()
            assert "Regenerating line 2 — rewriting it" in msgs
            assert any(m.startswith("Building the audio track — 15.0 s") for m in msgs)
        finally:
            await redis.aclose()
            await cleanup(pid, jid)
            shutil.rmtree(tmp_path / "voice", ignore_errors=True)
    run(go())
