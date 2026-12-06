"""Ending a run: save the job's new state FIRST, then send an event.

The console refreshes the job whenever an event arrives. If the last event is sent before the state is
saved, the page reads the old "generating" state, gets no further event, and stays on "Working…".
So every run ends here: commit the state, then emit a short "state" event.

The stuck-job safety net also lives here: a job "generating" or "merging" with no new event for
STUCK_AFTER seconds is ended in a clear state with a plain message (see release_stuck_jobs).
"""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Job, JobEvent, JobState, Output, ScriptVersion, Voicing
from app.pipeline.events import DONE, FAILED, emit

log = logging.getLogger(__name__)

READY_MESSAGE = {
    JobState.REVIEW: "Ready for review — listen, then Proceed or Regenerate",
    JobState.AWAITING_INPUTS: "Ready — check the inputs and generate again",
    JobState.READY_TO_MERGE: "Ready to merge",
}

STUCK_AFTER = 180  # seconds without a new event while generating / merging
CHECK_EVERY = 30


async def set_state(redis, jid: uuid.UUID, state: str, message: str | None = None, *, stage: str = "state",
                    status: str = DONE, detail: str | None = None, error: str | None = None) -> None:
    """Commit the job's state (and error), then emit the event that tells the page to refresh."""
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        if job is None:
            return
        job.state = state
        job.error = error
        api = job.source == "api"
        await session.commit()
    if api and stage == "state":
        return  # API jobs carry on automatically; their callers get the final result instead
    await emit(redis, jid, stage, status, message or READY_MESSAGE.get(state, "Ready"), detail=detail,
               percent=100 if status == DONE else 0)


# --- safety net ------------------------------------------------------------------------------

STUCK_MESSAGE = ("This step stopped responding (no progress for {minutes} minutes), so it was stopped. "
                 "Nothing you entered is lost: press Try again.")


async def stuck_jobs(now: datetime | None = None, after_s: int = STUCK_AFTER) -> list[uuid.UUID]:
    """Jobs generating / merging whose newest event (or last state change) is older than after_s."""
    now = now or datetime.now(timezone.utc)
    async with SessionLocal() as session:
        last_event = (select(JobEvent.job_id, func.max(JobEvent.created_at).label("at"))
                      .group_by(JobEvent.job_id).subquery())
        rows = (await session.execute(
            select(Job.id, Job.updated_at, last_event.c.at).outerjoin(last_event, last_event.c.job_id == Job.id)
            .where(Job.state.in_([JobState.GENERATING, JobState.MERGING])))).all()
    limit = now - timedelta(seconds=after_s)
    return [jid for jid, updated, at in rows if max(x for x in (updated, at) if x is not None) < limit]


async def release(redis, jid: uuid.UUID, after_s: int = STUCK_AFTER) -> str | None:
    """End one stuck job in a clear state. Returns the new state (None if it moved on meanwhile)."""
    msg = STUCK_MESSAGE.format(minutes=round(after_s / 60))
    async with SessionLocal() as session:
        job = await session.get(Job, jid, with_for_update=True)
        if job is None or job.state not in (JobState.GENERATING, JobState.MERGING):
            return None
        if job.source == "api":
            job.state, job.error, job.error_code = JobState.FAILED, msg, "internal_error"
            job.finished_at = datetime.now(timezone.utc)
            stage = "pipeline"
        elif job.state == JobState.MERGING:
            running = await session.scalars(select(Output).where(Output.job_id == jid, Output.status == "running"))
            for o in running:
                o.status, o.error = "failed", msg
            job.state, job.error = JobState.READY_TO_MERGE, msg
            stage = "merge"
        else:
            has_script = await session.scalar(select(func.count()).where(ScriptVersion.job_id == jid))
            running = await session.scalars(select(Voicing).where(Voicing.job_id == jid, Voicing.status == "running"))
            for v in running:
                v.status, v.error = "failed", msg
            # With a script the work is kept (review: "Voice it" / Regenerate); without one, back to the inputs.
            job.state, job.error = (JobState.REVIEW if has_script else JobState.AWAITING_INPUTS), msg
            stage = "writing"  # a failed "writing" step shows the inputs' "Try again" button
        new_state = job.state
        source = job.source
        await session.commit()
    await emit(redis, jid, stage, FAILED, msg, percent=0)
    if source == "api":
        from app.v1.service import publish_final, refresh_positions
        from app.v1.webhooks import schedule_webhook
        await publish_final(redis, jid, "failed")
        await schedule_webhook(jid, "voiceover.failed")
        await refresh_positions(redis)
    log.warning("released stuck job %s → %s", jid, new_state)
    return new_state


async def release_stuck_jobs(redis, after_s: int = STUCK_AFTER) -> list[uuid.UUID]:
    released = []
    for jid in await stuck_jobs(after_s=after_s):
        if await release(redis, jid, after_s):
            released.append(jid)
    return released


async def watch_forever(redis) -> None:
    """Runs in the api process (always up, unlike a worker that may be the thing that died)."""
    while True:
        try:
            await release_stuck_jobs(redis)
        except Exception:  # noqa: BLE001 — the safety net must never stop
            log.exception("stuck-job check failed")
        await asyncio.sleep(CHECK_EVERY)
