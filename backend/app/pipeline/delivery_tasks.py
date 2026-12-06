"""Phase 6 worker tasks: merge the chosen voice into the video; clean up old job files."""

import logging
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobState, Output, Voicing
from app.pipeline.events import DONE, FAILED, STARTED, emit
from app.pipeline.merge import MergeError, inspect, merge, plan_video
from app.pipeline.probe import format_duration

log = logging.getLogger(__name__)

STAGE_MERGE = "merge"


async def merge_task(ctx: dict, job_id: str, output_id: int) -> None:
    """arq task (console): merge, then the job is done (or back to ready_to_merge on failure)."""
    await run_merge(ctx["redis"], uuid.UUID(job_id), output_id)


async def run_merge(redis, jid: uuid.UUID, output_id: int) -> bool:
    """Merge output `output_id`. Returns True on success (the feed shows the steps either way)."""
    job_id = str(jid)
    message = "Adding the voice to your video"
    try:
        async with SessionLocal() as session:
            job = await session.get(Job, jid)
            out = await session.get(Output, output_id)
            voicing = await session.get(Voicing, out.voicing_id)
        video = Path(job.video_path)
        target = video.parent / "outputs" / str(output_id) / "output.mp4"

        info = await inspect(video)
        plan = plan_video(info)
        keep = out.keep_original_audio and bool(job.has_audio) and info.audio_streams > 0
        reel = voicing.style == "reel"
        mixed = reel and bool(voicing.music)
        if reel:
            sound = ("voice and music, original sound very low" if keep else "voice and music") if mixed else (
                "voice, original sound very low" if keep else "voice only")
        else:
            sound = "original sound kept quietly under the voice" if keep else "voice only"
        await emit(redis, jid, STAGE_MERGE, STARTED, f"{message} — {plan.reason}, {sound}", percent=0)

        result = await merge(video, Path(voicing.wav_path), target, out.keep_original_audio, bool(job.has_audio),
                             mixed=mixed)

        async with SessionLocal() as session:
            o = await session.get(Output, output_id)
            o.status, o.path, o.video_mode, o.note = "done", str(target), result.mode, result.note
            o.duration_s, o.size_bytes = round(result.duration_s, 3), result.size_bytes
            j = await session.get(Job, jid)
            j.state, j.error = JobState.DONE, None
            await session.commit()
        await emit(
            redis, jid, STAGE_MERGE, DONE,
            f"{message} — {format_duration(result.duration_s)}, {result.size_bytes / 1_048_576:.1f} MB",
            detail=f"{result.note[:1].upper()}{result.note[1:]}.\nLength {result.duration_s:.2f} s "
                   f"(original {info.duration_s:.2f} s) · one audio track · AAC 192k",
            percent=100,
        )
        await emit(redis, jid, "done", DONE, "Done — ready to watch and download", percent=100)
        return True
    except Exception as e:
        if isinstance(e, MergeError):
            msg = f"{message} — {e}"
        else:
            log.exception("merge failed for %s", job_id)
            msg = f"{message} — something went wrong ({type(e).__name__})."
        async with SessionLocal() as session:
            o = await session.get(Output, output_id)
            if o:
                o.status, o.error = "failed", msg
            j = await session.get(Job, jid)
            if j:
                j.state, j.error = JobState.READY_TO_MERGE, msg
            await session.commit()
        await emit(redis, jid, STAGE_MERGE, FAILED, msg, percent=0)
        return False


# --- cleanup ----------------------------------------------------------------------------

async def cleanup_old_jobs(days: int, storage_dir: str | Path, now: datetime | None = None) -> list[uuid.UUID]:
    """Delete the files of jobs with no activity for `days` days. Keeps the database records and
    marks the job "files removed". Only ever deletes folders inside <storage>/jobs/."""
    if days <= 0:
        return []
    now = now or datetime.now(timezone.utc)
    root = (Path(storage_dir) / "jobs").resolve()
    removed: list[uuid.UUID] = []
    async with SessionLocal() as session:
        old = (await session.scalars(
            select(Job).where(Job.updated_at < now - timedelta(days=days), Job.files_removed_at.is_(None),
                              Job.state.notin_([JobState.GENERATING, JobState.MERGING]))
        )).all()
        for job in old:
            folder = (root / str(job.id)).resolve()
            if folder.parent != root:  # never outside storage/jobs/
                log.warning("cleanup: skipping %s, outside %s", folder, root)
                continue
            if folder.exists():
                shutil.rmtree(folder)
            job.files_removed_at = now
            removed.append(job.id)
        await session.commit()
    if removed:
        log.info("cleanup: removed files of %d job(s) older than %d days", len(removed), days)
    return removed


async def cleanup_task(ctx: dict) -> None:
    """arq cron (daily). Only registered when CLEANUP_AFTER_DAYS > 0."""
    await cleanup_old_jobs(settings.cleanup_after_days, settings.storage_dir)
