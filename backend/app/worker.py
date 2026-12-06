"""Background worker (arq on Redis). Heavy pipeline steps run here."""

import logging
import os
import uuid

from arq import cron
from arq.connections import RedisSettings

from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobState, Project
from app.pipeline.events import DONE, FAILED, STARTED, emit
from app.pipeline.generate import StepFailed, check_project_file, generate_script
from app.pipeline.probe import ProbeError, format_duration, probe_video_file
from app.pipeline.delivery_tasks import cleanup_task, merge_task
from app.pipeline.voice import line_task, voice_task
from app.v1.webhooks import deliver_webhook

log = logging.getLogger(__name__)

STAGE_PROBE = "probe"
READING = "Reading your video"


async def _fail(job_id: uuid.UUID, error: str) -> None:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        if job:
            job.state = JobState.FAILED
            job.error = error
            await session.commit()


async def probe_video(ctx: dict, job_id: str) -> None:
    redis = ctx["redis"]
    jid = uuid.UUID(job_id)

    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        if job is None:
            log.warning("probe_video: job %s not found", job_id)
            return
        video_path, size_bytes = job.video_path, job.size_bytes

    await emit(redis, jid, STAGE_PROBE, STARTED, READING, percent=0)

    try:
        info = await probe_video_file(video_path)
        if info.duration_s > settings.max_video_seconds:
            raise ProbeError(
                f"This video is {format_duration(info.duration_s)} long. "
                f"For now the limit is {format_duration(settings.max_video_seconds)}."
            )
    except ProbeError as e:
        await _fail(jid, str(e))
        await emit(redis, jid, STAGE_PROBE, FAILED, f"{READING} — {e}", percent=0)
        return
    except Exception as e:  # unexpected: log the real error, show a plain one
        log.exception("probe_video failed for %s", job_id)
        msg = "Something went wrong while reading your video."
        await _fail(jid, f"{msg} ({type(e).__name__})")
        await emit(redis, jid, STAGE_PROBE, FAILED, f"{READING} — {msg}", detail=type(e).__name__, percent=0)
        return

    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        job.duration_s = info.duration_s
        job.width = info.width
        job.height = info.height
        job.has_audio = info.has_audio
        job.state = JobState.AWAITING_INPUTS
        job.error = None
        await session.commit()

    size_mb = (size_bytes or os.path.getsize(video_path)) / 1_048_576
    detail = (
        f"Exact length: {info.duration_s:.2f} s\n"
        f"Picture: {info.width}×{info.height} ({info.orientation}), {info.video_codec}\n"
        f"Sound: {info.audio_codec or 'none'}\n"
        f"File size: {size_mb:.1f} MB"
    )
    await emit(redis, jid, STAGE_PROBE, DONE, f"{READING} — {info.summary()}", detail=detail, percent=100)
    await _report_project_file(redis, jid)


async def _report_project_file(redis, jid: uuid.UUID) -> None:
    """Step 5 of the user flow: is there a video_generation.md for this project?"""
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        project = await session.get(Project, job.project_id) if job and job.project_id else None
    if project is None:
        return
    stage, message = "project_file", "Looking for the project file"
    if project.facts is not None:
        await emit(redis, jid, stage, DONE, f"{message} — found", detail="Saved earlier from the question form.", percent=100)
    elif project.knowledge_md:
        await emit(redis, jid, stage, DONE, f"{message} — found", detail="Uploaded with the project.", percent=100)
    else:
        await emit(redis, jid, stage, DONE, f"{message} — not found, a few quick questions needed", percent=100)
        return

    # Uploaded file: check now for the 5 required facts so the inputs panel can ask
    # for any that are missing. Generate repeats the check if this one failed.
    if project.facts is None:
        try:
            await check_project_file(redis, jid, project.id)
        except StepFailed as e:
            await emit(redis, jid, e.stage, FAILED, e.message, detail=e.detail, percent=0)


class WorkerSettings:
    functions = [probe_video, generate_script, voice_task, line_task, merge_task, deliver_webhook]
    # Daily cleanup of old job files, only when CLEANUP_AFTER_DAYS > 0 (off locally).
    cron_jobs = [cron(cleanup_task, hour=3, minute=0)] if settings.cleanup_after_days > 0 else []
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    health_check_interval = 10
    max_tries = 1
    job_timeout = 1800  # script + voicing (Hinglish: two forms) for videos up to 5 minutes
