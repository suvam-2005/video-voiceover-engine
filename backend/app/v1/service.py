"""Create / regenerate / cancel API jobs — shared by REST and Socket.IO."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, select

from app.config import settings
from app.db import SessionLocal
from app.facts import CTAS
from app.models import IdempotencyKey, Job, JobState, Project, ScriptVersion, Upload
from app.pipeline.events import STARTED, emit
from app.pipeline.knowledge import render_knowledge_md
from app.v1.errors import V1Error, validation_error
from app.v1.request import VoiceoverRequest, request_hash, validate
from app.v1.results import api_status, build_result

API_QUEUE = "arq:api"
IDEMPOTENCY_TTL = timedelta(hours=24)
ACTIVE = (JobState.QUEUED,)
FINAL = (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


def result_channel(job_id) -> str:
    """Redis channel for final API events (the console feed uses job:{id})."""
    return f"vo:{job_id}"


async def publish_final(redis, job_id, event: str) -> None:
    await redis.publish(result_channel(job_id), json.dumps({"event": event, "id": str(job_id)}))


async def refresh_positions(redis) -> None:
    """Number queued API jobs 1..N (oldest first) and tell each one whose position changed."""
    async with SessionLocal() as session:
        queued = (await session.scalars(
            select(Job).where(Job.source == "api", Job.state == JobState.QUEUED).order_by(Job.queued_at, Job.created_at)
        )).all()
        changed = []
        for i, job in enumerate(queued, 1):
            if job.queue_position != i:
                job.queue_position = i
                changed.append((job.id, i))
        await session.commit()
    for jid, pos in changed:
        await emit(redis, jid, "queue", STARTED, f"Queued — position {pos}", percent=0)


async def queue_counts() -> dict:
    async with SessionLocal() as session:
        queued = await session.scalar(select(func.count()).where(Job.source == "api", Job.state == JobState.QUEUED))
        running = await session.scalar(select(func.count()).where(
            Job.source == "api", Job.state.notin_([JobState.QUEUED, JobState.PREVIEW_READY, *FINAL])))
    return {"running": running or 0, "queued": queued or 0, "max_concurrent": settings.max_concurrent_jobs,
            "max_queued": settings.max_queued_jobs}


async def create(body, caller: str, redis, arq, *, header_idempotency_key: str | None = None) -> tuple[int, dict]:
    """Validate and queue. Returns (http status, response body). Raises V1Error."""
    req, errors = await validate(body, caller, header_idempotency_key=header_idempotency_key)
    if errors:
        raise validation_error(errors)

    if req.idempotency_key:
        existing = await _idempotent(caller, req)
        if existing:
            return 200, existing

    if (await queue_counts())["queued"] >= settings.max_queued_jobs:
        raise V1Error(429, "queue_full", f"The queue is full ({settings.max_queued_jobs} waiting). Try again later.")

    job_id = await _store(req, caller)
    await arq.enqueue_job("api_pipeline", str(job_id), 1, None, _queue_name=API_QUEUE)
    await refresh_positions(redis)
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        return 202, {"id": str(job_id), "status": api_status(job), "queue_position": job.queue_position,
                     "client_reference": job.client_reference, "duplicate": False}


async def _idempotent(caller: str, req: VoiceoverRequest) -> dict | None:
    h = request_hash(req.raw)
    async with SessionLocal() as session:
        row = await session.get(IdempotencyKey, (caller, req.idempotency_key))
        if row and row.created_at < datetime.now(timezone.utc) - IDEMPOTENCY_TTL:
            await session.delete(row)
            await session.commit()
            return None
        if row is None:
            return None
        if row.request_hash != h:
            raise V1Error(409, "idempotency_conflict",
                          "This idempotency_key was already used with a different request.")
        job = await session.get(Job, row.job_id)
        return {"id": str(job.id), "status": api_status(job), "queue_position": job.queue_position,
                "client_reference": job.client_reference, "duplicate": True}


async def _store(req: VoiceoverRequest, caller: str) -> uuid.UUID:
    job_id = uuid.uuid4()
    job_dir = Path(settings.storage_dir) / "jobs" / str(job_id)
    now = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        project = Project(
            name=req.project_name, hidden=True, pronunciation=req.pronunciation,
            facts=req.facts, knowledge_md=render_knowledge_md(req.facts) if req.facts else req.knowledge_md,
            supplement_facts=req.facts_supplement or None,
        )
        session.add(project)
        await session.flush()
        session.add(Job(
            id=job_id, project_id=project.id, video_path=str(job_dir / "input.mp4"), state=JobState.QUEUED,
            original_filename=None, icp=req.icp, language=req.language,
            answers={"cta": req.cta, "contact": req.contact}, source="api", api_client=caller,
            client_reference=req.client_reference, request=req.raw, callback_url=req.callback_url,
            voice_override=req.voice, keep_original_audio=req.keep_original_audio, instruction=req.instruction,
            style=req.style, music_request=req.music, mood=req.mood,
            hinglish_form=req.hinglish_form, mode=req.mode,
            queued_at=now,
        ))
        if req.upload_id:
            up = await session.get(Upload, req.upload_id, with_for_update=True)
            if up is None or up.used_by_job:
                raise validation_error({"upload_id": "This upload_id was already used by another request."})
            up.used_by_job = job_id
        if req.idempotency_key:
            session.add(IdempotencyKey(api_client=caller, key=req.idempotency_key,
                                       request_hash=request_hash(req.raw), job_id=job_id))
        await session.commit()
    return job_id


async def get_for_caller(session, job_id: str, caller: str) -> Job:
    try:
        jid = uuid.UUID(str(job_id))
    except ValueError:
        raise V1Error(404, "not_found", "No voiceover with that id.")
    job = await session.get(Job, jid)
    if job is None or job.source != "api" or job.api_client != caller:
        raise V1Error(404, "not_found", "No voiceover with that id.")
    return job


async def regenerate(job_id: str, caller: str, instruction, redis, arq) -> dict:
    if instruction is not None and not isinstance(instruction, str):
        raise validation_error({"instruction": "Must be a string."})
    instruction = (instruction or "").strip() or None
    if instruction and len(instruction) > 1000:
        raise validation_error({"instruction": "Keep it under 1000 characters."})
    async with SessionLocal() as session:
        job = await get_for_caller(session, job_id, caller)
        if job.state not in (JobState.DONE, JobState.FAILED, JobState.PREVIEW_READY):
            raise V1Error(409, "busy", "Still working on the last request — wait for it to finish.")
        last = await session.scalar(select(func.max(ScriptVersion.version)).where(ScriptVersion.job_id == job.id))
        if not last:
            raise V1Error(409, "nothing_to_regenerate",
                          "This voiceover never got a script. Send a new request instead.")
        if (await queue_counts())["queued"] >= settings.max_queued_jobs:
            raise V1Error(429, "queue_full", f"The queue is full ({settings.max_queued_jobs} waiting). Try again later.")
        job.state, job.queued_at, job.queue_position = JobState.QUEUED, datetime.now(timezone.utc), None
        job.error = job.error_code = None
        job.finished_at = None
        job.warnings = None
        job.cancel_requested = False
        version = last + 1
        await session.commit()
        jid = job.id
    await arq.enqueue_job("api_pipeline", str(jid), version, {"from_version": last, "instruction": instruction},
                          _queue_name=API_QUEUE)
    await refresh_positions(redis)
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        return {"id": str(jid), "status": api_status(job), "version": version, "queue_position": job.queue_position,
                "client_reference": job.client_reference}


async def approve(job_id: str, caller: str, redis, arq) -> dict:
    """Preview mode: the previewed version is accepted; queue the merge into the final video."""
    async with SessionLocal() as session:
        job = await get_for_caller(session, job_id, caller)
        if job.state != JobState.PREVIEW_READY or not job.chosen_voicing_id:
            raise V1Error(409, "not_in_preview",
                          f"Only a voiceover waiting at preview_ready can be approved; this one is {api_status(job)}.")
        if (await queue_counts())["queued"] >= settings.max_queued_jobs:
            raise V1Error(429, "queue_full", f"The queue is full ({settings.max_queued_jobs} waiting). Try again later.")
        job.state, job.queued_at, job.queue_position = JobState.QUEUED, datetime.now(timezone.utc), None
        await session.commit()
        jid = job.id
    await arq.enqueue_job("api_approve", str(jid), _queue_name=API_QUEUE)
    await refresh_positions(redis)
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        version = await session.scalar(select(func.max(ScriptVersion.version)).where(ScriptVersion.job_id == jid))
        return {"id": str(jid), "status": api_status(job), "version": version, "queue_position": job.queue_position,
                "client_reference": job.client_reference}


async def cancel(job_id: str, caller: str, redis) -> dict:
    async with SessionLocal() as session:
        job = await get_for_caller(session, job_id, caller)
        if job.state in FINAL:
            raise V1Error(409, "already_finished", f"This voiceover is already {api_status(job)}.")
        if job.state in (JobState.QUEUED, JobState.PREVIEW_READY):
            why = "Cancelled at the preview." if job.state == JobState.PREVIEW_READY else "Cancelled before it started."
            job.state, job.error_code, job.error = JobState.CANCELLED, "cancelled", why
            job.finished_at, job.queue_position = datetime.now(timezone.utc), None
            await session.commit()
            from app.v1.webhooks import schedule_webhook  # local import: avoids a cycle
            await publish_final(redis, job.id, "failed")
            await schedule_webhook(job.id, "voiceover.failed")
            await refresh_positions(redis)
        else:
            job.cancel_requested = True
            await session.commit()
        result = await build_result(session, job)
    return result
