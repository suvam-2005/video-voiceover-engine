"""Change 1: the fully automatic pipeline for API jobs (no human steps).

Named steps, in order, with a cancel check between each:
  download → read → (facts check) → scenes → script → voice → fit → rescue → proceed → merge → notify
Preview mode (job.mode == "preview") stops after rescue at preview_ready; api_approve then runs
proceed → merge → notify. Regenerate in preview mode ends at preview_ready again.
The middle steps reuse the console pipeline unchanged (generate_script voices and fits).
Change 2 can insert "choose music" or swap "fit" without touching the API.
"""

import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobState, Output, Project, ScriptVersion, Upload, Voicing
from app.pipeline.deliver import file_base
from app.pipeline.delivery_tasks import run_merge
from app.pipeline.events import DONE, FAILED, STARTED, emit
from app.pipeline.generate import generate_script
from app.pipeline.reel_voice import keeps_original_when_music_missing, music_warnings
from app.pipeline.voice import FORM_LABEL, VoiceFailed, default_voice, forms_for, regenerate_line
from app.v1.service import publish_final, refresh_positions
from app.v1.urlguard import URLProblem, fetch
from app.v1.webhooks import schedule_webhook

log = logging.getLogger(__name__)

RESCUE_NOTE = "Make this line shorter so it fits its time."


class Cancelled(Exception):
    pass


class ApiFailed(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def classify(message: str | None, stage: str | None = None) -> str:
    """Map a pipeline failure message to an API error code."""
    m = (message or "").lower()
    if "credits" in m:
        return "out_of_credits"
    if "missing facts" in m or "add the missing facts" in m:
        return "missing_facts"
    if "limit is" in m:
        return "video_too_long"
    if "isn't a video" in m or "no video picture" in m or "couldn't tell how long" in m or "picture size" in m:
        return "video_invalid"
    if "openrouter" in m or "service" in m or "reply" in m:
        return "ai_unavailable"
    return "internal_error"


async def _job(jid: uuid.UUID) -> Job:
    async with SessionLocal() as session:
        return await session.get(Job, jid)


async def _check_cancel(jid: uuid.UUID) -> None:
    if (await _job(jid)).cancel_requested:
        raise Cancelled()


async def _set(jid: uuid.UUID, **values) -> None:
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        for k, v in values.items():
            setattr(job, k, v)
        await session.commit()


# --- steps -------------------------------------------------------------------------------

async def step_download(redis, jid: uuid.UUID) -> None:
    job = await _job(jid)
    dest = Path(job.video_path)
    request = job.request or {}
    if request.get("upload_id"):
        await emit(redis, jid, "download", STARTED, "Taking your uploaded video", percent=0)
        async with SessionLocal() as session:
            up = await session.get(Upload, request["upload_id"])
            src = Path(up.path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), dest)
            size = dest.stat().st_size
            j = await session.get(Job, jid)
            j.original_filename, j.size_bytes = up.original_filename, size
            await session.commit()
        await emit(redis, jid, "download", DONE, f"Taking your uploaded video — {size / 1_048_576:.1f} MB", percent=100)
        return
    url = request["video_url"]
    await emit(redis, jid, "download", STARTED, "Downloading your video", percent=0)
    try:
        size = await fetch(url, dest, max_bytes=settings.max_upload_mb * 1024 * 1024)
    except URLProblem as e:
        await emit(redis, jid, "download", FAILED, f"Downloading your video — {e.message}", percent=0)
        raise ApiFailed(e.code, e.message)
    await _set(jid, size_bytes=size, original_filename=url.rsplit("/", 1)[-1][:200] or None)
    await emit(redis, jid, "download", DONE, f"Downloading your video — {size / 1_048_576:.1f} MB", percent=100)


async def step_read(redis, jid: uuid.UUID) -> None:
    from app.worker import probe_video  # the console's "Reading your video" step

    await probe_video({"redis": redis}, str(jid))
    job = await _job(jid)
    if job.state == JobState.FAILED:
        raise ApiFailed(classify(job.error), job.error or "The video couldn't be read.")


async def step_script_and_voice(redis, jid: uuid.UUID, version: int, regen: dict | None) -> Voicing:
    await _set(jid, state=JobState.GENERATING, error=None)
    await generate_script({"redis": redis}, str(jid), version, regen)
    job = await _job(jid)
    async with SessionLocal() as session:
        sv = await session.scalar(select(ScriptVersion).where(
            ScriptVersion.job_id == jid, ScriptVersion.version == version))
        if sv is None:
            raise ApiFailed(classify(job.error), job.error or "The script couldn't be written.")
        voice = job.voice_override or await default_voice()
        form = (await forms_for(sv.script["language"], job=job))[0]
        v = await session.scalar(select(Voicing).where(
            Voicing.job_id == jid, Voicing.version == version, Voicing.voice == voice, Voicing.form == form,
            Voicing.status == "done").order_by(Voicing.id.desc()).limit(1))
        if v is None:
            failed = await session.scalar(select(Voicing).where(
                Voicing.job_id == jid, Voicing.version == version).order_by(Voicing.id.desc()).limit(1))
            msg = (failed.error if failed else None) or job.error or "The voice couldn't be made."
            raise ApiFailed(classify(msg), msg)
    return v


async def step_rescue(redis, jid: uuid.UUID, voicing: Voicing) -> tuple[Voicing, list[str]]:
    """Any line cut short gets one automatic line regenerate; still red → a warning."""
    if getattr(voicing, "style", None) == "reel":  # one take: the whole script was already shortened twice before the fade
        return voicing, music_warnings(voicing) + (
            ["The voiceover was still too long after two shorter rewrites; it is sped up slightly and "
             "fades out just before the end."] if voicing.has_red_flags else [])
    red = [s["index"] for s in voicing.segments or [] if s.get("flag") == "red"]
    current = voicing
    for index in red:
        await _check_cancel(jid)
        await emit(redis, jid, "rescue", STARTED, f"Fixing a line that was cut short — line {index}", percent=0)
        try:
            current = await regenerate_line(redis, jid, current.id, index, RESCUE_NOTE)
        except VoiceFailed:
            pass  # keep the current track; the warning below covers it
        await emit(redis, jid, "rescue", DONE, f"Fixing a line that was cut short — line {index} done", percent=100)
    still = [s for s in current.segments or [] if s.get("flag") == "red"]
    warnings = [f"Line {s['index']} was still too long after every fix and is cut short at the end of its time: "
                f"“{s['text']}”" for s in still]
    return current, warnings


async def step_proceed(redis, jid: uuid.UUID, voicing: Voicing, language: str) -> None:
    async with SessionLocal() as session:
        sv = await session.scalar(select(ScriptVersion).where(
            ScriptVersion.job_id == jid, ScriptVersion.version == voicing.version))
        sv.wav_path, sv.mp3_path = voicing.wav_path, voicing.mp3_path
        job = await session.get(Job, jid)
        job.chosen_voicing_id, job.red_flags_acknowledged = voicing.id, bool(voicing.has_red_flags)
        job.state = JobState.READY_TO_MERGE
        await session.commit()
    style = f" ({FORM_LABEL[voicing.form]})" if language == "hinglish" else ""
    await emit(redis, jid, "proceed", DONE,
               f"Proceeding — automatically chose version {voicing.version}, {voicing.voice}{style}.", percent=100)


async def step_merge(redis, jid: uuid.UUID, voicing: Voicing) -> None:
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        project = await session.get(Project, job.project_id)
        sv = await session.scalar(select(ScriptVersion).where(
            ScriptVersion.job_id == jid, ScriptVersion.version == voicing.version))
        keep = bool(job.keep_original_audio) and bool(job.has_audio)
        if music_warnings(voicing):  # the music track was missing: keep the original sound unless told not to
            keep = keeps_original_when_music_missing(job)
        out = Output(job_id=jid, voicing_id=voicing.id, version=voicing.version, voice=voicing.voice,
                     form=voicing.form, keep_original_audio=keep, status="running",
                     file_base=file_base(project.name, sv.script["icp"], sv.script["language"], voicing.version,
                                         voice=voicing.voice, form=voicing.form, keep_original=keep, clash=False,
                                         mood=job.mood))
        session.add(out)
        job.state = JobState.MERGING
        await session.commit()
        oid = out.id
    if not await run_merge(redis, jid, oid):
        job = await _job(jid)
        raise ApiFailed("internal_error", job.error or "Adding the voice to the video failed.")


# --- the tasks ---------------------------------------------------------------------------

PREVIEW_MESSAGE = "Preview ready — listen, then approve it or ask for another version"


async def step_preview(redis, jid: uuid.UUID, voicing: Voicing, warnings: list[str]) -> None:
    """Preview mode: keep the voiced version and wait for approve (or regenerate / cancel)."""
    await _set(jid, state=JobState.PREVIEW_READY, chosen_voicing_id=voicing.id,
               red_flags_acknowledged=bool(voicing.has_red_flags), warnings=warnings, error=None, error_code=None)
    await emit(redis, jid, "preview", DONE, PREVIEW_MESSAGE, percent=100,
               detail=f"Version {voicing.version} · {voicing.voice}")


async def _start(redis, jid: uuid.UUID, message: str) -> Job | None:
    job = await _job(jid)
    if job is None or job.state == JobState.CANCELLED:
        return None  # cancelled while queued
    await _set(jid, state=JobState.GENERATING, queue_position=None)
    await refresh_positions(redis)
    await emit(redis, jid, "queue", DONE, message, percent=100)
    return job


async def _run(redis, jid: uuid.UUID, body, warnings: list[str]) -> None:
    """Run `body()` (which returns the final event name) and end the job in a clear state, then notify."""
    event = "voiceover.failed"
    try:
        event = await body()
    except Cancelled:
        await _set(jid, state=JobState.CANCELLED, finished_at=datetime.now(timezone.utc), error_code="cancelled",
                   error="Cancelled by the caller.", warnings=warnings)
        await emit(redis, jid, "cancel", FAILED, "Cancelled — stopped at the caller's request", percent=0)
    except ApiFailed as e:
        await _set(jid, state=JobState.FAILED, finished_at=datetime.now(timezone.utc), error_code=e.code,
                   error=e.message, warnings=warnings)
    except Exception as e:  # noqa: BLE001
        log.exception("api pipeline failed for %s", jid)
        await _set(jid, state=JobState.FAILED, finished_at=datetime.now(timezone.utc), error_code="internal_error",
                   error=f"Something went wrong ({type(e).__name__}).", warnings=warnings)
        await emit(redis, jid, "pipeline", FAILED, f"Something went wrong ({type(e).__name__}).", percent=0)
    finally:
        await publish_final(redis, jid, {"voiceover.done": "done", "voiceover.preview_ready": "preview_ready"}
                            .get(event, "failed"))
        await schedule_webhook(jid, event)
        await refresh_positions(redis)


async def _finish(redis, jid: uuid.UUID, voicing: Voicing, language: str, warnings: list[str]) -> str:
    await step_proceed(redis, jid, voicing, language)
    await _check_cancel(jid)
    await step_merge(redis, jid, voicing)
    await _set(jid, state=JobState.DONE, finished_at=datetime.now(timezone.utc), warnings=warnings,
               error=None, error_code=None)
    return "voiceover.done"


async def api_pipeline(ctx: dict, job_id: str, version: int, regen: dict | None = None) -> None:
    redis = ctx["redis"]
    jid = uuid.UUID(job_id)
    job = await _start(redis, jid, "Starting — a slot is free")
    if job is None:
        return
    warnings: list[str] = []

    async def body() -> str:
        await _check_cancel(jid)
        if version == 1:
            await step_download(redis, jid)
            await _check_cancel(jid)
            await step_read(redis, jid)
            await _check_cancel(jid)
        voicing = await step_script_and_voice(redis, jid, version, regen)
        await _check_cancel(jid)
        voicing, found = await step_rescue(redis, jid, voicing)
        warnings.extend(found)  # same list _run saves on failure
        await _check_cancel(jid)
        if job.mode == "preview":
            await step_preview(redis, jid, voicing, warnings)
            return "voiceover.preview_ready"
        return await _finish(redis, jid, voicing, job.language, warnings)

    await _run(redis, jid, body, warnings)


async def api_approve(ctx: dict, job_id: str) -> None:
    """Preview mode, after POST .../approve: merge the previewed version into the final video."""
    redis = ctx["redis"]
    jid = uuid.UUID(job_id)
    job = await _start(redis, jid, "Approved — adding the voice to the video")
    if job is None:
        return
    warnings = list(job.warnings or [])

    async def body() -> str:
        async with SessionLocal() as session:
            voicing = await session.get(Voicing, job.chosen_voicing_id) if job.chosen_voicing_id else None
        if voicing is None or voicing.status != "done":
            raise ApiFailed("internal_error", "The previewed version is no longer available. Regenerate it.")
        await _check_cancel(jid)
        return await _finish(redis, jid, voicing, job.language, warnings)

    await _run(redis, jid, body, warnings)
