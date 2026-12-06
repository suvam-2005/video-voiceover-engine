"""A finished run always unlocks the page; stuck jobs are released. No paid calls."""

import types

from datetime import datetime, timedelta, timezone

import pytest
from redis.asyncio import Redis
from sqlalchemy import select, update

from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobEvent, JobState, Output, ScriptVersion, Voicing
from app.pipeline import generate, settle
from tests.test_review import cleanup, make_job, run


async def _redis():
    return Redis.from_url(settings.redis_url, decode_responses=True)


async def _state(jid):
    async with SessionLocal() as s:
        return (await s.get(Job, jid)).state


async def _events(jid):
    async with SessionLocal() as s:
        return (await s.scalars(select(JobEvent).where(JobEvent.job_id == jid).order_by(JobEvent.id))).all()


async def _age(jid, minutes: int):
    """Make the job look idle: its last state change and every event `minutes` ago."""
    old = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    async with SessionLocal() as s:
        await s.execute(update(Job).where(Job.id == jid).values(updated_at=old))
        await s.execute(update(JobEvent).where(JobEvent.job_id == jid).values(created_at=old))
        await s.commit()


async def _set(jid, **values):
    async with SessionLocal() as s:
        await s.execute(update(Job).where(Job.id == jid).values(**values))
        await s.commit()


# --- the cause: the state must be saved before the last event ---------------------------------

def test_state_is_saved_before_the_event_the_page_refreshes_on(tmp_path, monkeypatch):
    """The bug: the last event went out while the job was still "generating"; the page refreshed on it,
    saw "generating", and no later event came. Now the state is committed first."""
    seen = {}
    real_emit = settle.emit

    async def spy(redis, jid, stage, status, message, **kw):
        seen["state_at_emit"] = await _state(jid)
        return await real_emit(redis, jid, stage, status, message, **kw)

    monkeypatch.setattr(settle, "emit", spy)

    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            await _set(jid, state=JobState.GENERATING)

            async def voiced(*a, **k):
                return None

            monkeypatch.setattr(generate, "voice_version", voiced)
            await generate._voice_then_review(await _redis(), jid, 1, types.SimpleNamespace(voice_override=None))
            assert seen["state_at_emit"] == JobState.REVIEW
            last = (await _events(jid))[-1]
            assert last.stage == "state" and last.status == "done" and "Ready for review" in last.message
        finally:
            await cleanup(pid, jid)

    run(go())


def test_an_unexpected_error_after_the_script_still_ends_in_review_with_a_warning(tmp_path, monkeypatch):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            await _set(jid, state=JobState.GENERATING)

            async def broken(*a, **k):
                raise OSError("disk full")

            monkeypatch.setattr(generate, "voice_version", broken)
            await generate._voice_then_review(await _redis(), jid, 1, types.SimpleNamespace(voice_override=None))
            async with SessionLocal() as s:
                job = await s.get(Job, jid)
            assert job.state == JobState.REVIEW and "Voice it" in job.error
            last = (await _events(jid))[-1]
            assert last.status == "failed" and "OSError" in last.message
        finally:
            await cleanup(pid, jid)

    run(go())


def test_api_jobs_get_no_review_event_mid_pipeline(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            await _set(jid, state=JobState.GENERATING, source="api")
            before = len(await _events(jid))
            await settle.set_state(await _redis(), jid, JobState.REVIEW)
            assert await _state(jid) == JobState.REVIEW and len(await _events(jid)) == before
        finally:
            await cleanup(pid, jid)

    run(go())


# --- the safety net: no new event for 3 minutes ---------------------------------------------

def test_a_quiet_generating_job_with_a_script_goes_back_to_review_with_try_again(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            async with SessionLocal() as s:
                s.add(Voicing(job_id=jid, version=1, voice="Kore", form="spoken", status="running"))
                await s.commit()
            await _set(jid, state=JobState.GENERATING)
            await _age(jid, 4)
            assert jid in await settle.stuck_jobs()
            assert await settle.release(await _redis(), jid) == JobState.REVIEW
            async with SessionLocal() as s:
                job = await s.get(Job, jid)
                v = await s.scalar(select(Voicing).where(Voicing.job_id == jid))
            assert "stopped responding" in job.error and "Try again" in job.error
            assert v.status == "failed"
            last = (await _events(jid))[-1]
            assert (last.stage, last.status) == ("writing", "failed")  # → the inputs' "Try again" button
        finally:
            await cleanup(pid, jid)

    run(go())


def test_a_quiet_job_without_a_script_goes_back_to_the_inputs(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            async with SessionLocal() as s:
                await s.execute(ScriptVersion.__table__.delete().where(ScriptVersion.job_id == jid))
                await s.commit()
            await _set(jid, state=JobState.GENERATING)
            await _age(jid, 5)
            assert await settle.release(await _redis(), jid) == JobState.AWAITING_INPUTS
        finally:
            await cleanup(pid, jid)

    run(go())


def test_a_quiet_merge_goes_back_to_ready_to_merge(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            async with SessionLocal() as s:
                s.add(Output(job_id=jid, version=1, voice="Kore", form="spoken", status="running", file_base="x",
                             keep_original_audio=False))
                await s.commit()
            await _set(jid, state=JobState.MERGING)
            await _age(jid, 4)
            assert await settle.release(await _redis(), jid) == JobState.READY_TO_MERGE
            async with SessionLocal() as s:
                o = await s.scalar(select(Output).where(Output.job_id == jid))
            assert o.status == "failed"
        finally:
            await cleanup(pid, jid)

    run(go())


def test_a_quiet_api_job_fails_with_a_clear_message(tmp_path, monkeypatch):
    sent = []

    async def no_webhook(jid, event):
        sent.append(event)

    import app.v1.webhooks as webhooks
    monkeypatch.setattr(webhooks, "schedule_webhook", no_webhook)

    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            await _set(jid, state=JobState.GENERATING, source="api")
            await _age(jid, 4)
            assert await settle.release(await _redis(), jid) == JobState.FAILED
            async with SessionLocal() as s:
                job = await s.get(Job, jid)
            assert job.error_code == "internal_error" and "stopped responding" in job.error
            assert sent == ["voiceover.failed"]
        finally:
            await cleanup(pid, jid)

    run(go())


@pytest.mark.parametrize("state", [JobState.GENERATING, JobState.MERGING])
def test_a_job_with_a_recent_event_is_left_alone(tmp_path, state):
    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            await _set(jid, state=state)
            await _age(jid, 10)
            await settle.emit(await _redis(), jid, "voice", "started", "Generating voice")  # fresh progress
            assert jid not in await settle.stuck_jobs()
            await _age(jid, 2)  # 2 minutes quiet: still under the 3-minute limit
            assert jid not in await settle.stuck_jobs()
        finally:
            await cleanup(pid, jid)

    run(go())


def test_review_and_finished_jobs_are_never_touched(tmp_path):
    async def go():
        pid, jid = await make_job(tmp_path)  # in review
        try:
            await _age(jid, 60)
            assert jid not in await settle.stuck_jobs()
            assert await settle.release(await _redis(), jid) is None
        finally:
            await cleanup(pid, jid)

    run(go())


# --- pronunciation: a project's guide reaches every new job's script ---------------------------

def test_project_pronunciation_goes_into_the_reel_brief():
    from app.pipeline import reel, reel_generate
    project = types.SimpleNamespace(supplement_facts=None, knowledge_md="- Project Name: Seabreeze",
                                    pronunciation='Candolim = "kan-DOH-lim"', facts={})
    job = types.SimpleNamespace(language="hinglish", answers={"cta": "whatsapp", "contact": "+91 90000 00000"},
                                instruction=None, mood="auto")
    brief = reel_generate.brief_for(job, project, {"name": "Second home", "focus": "x"}, [],
                                    reel.reel_budget(60, "hinglish"), "Seabreeze")
    assert '"Candolim" is pronounced "kan-DOH-lim"' in brief


