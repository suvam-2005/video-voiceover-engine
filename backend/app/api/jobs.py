import asyncio
import json
import shutil
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.projects import last_cta, project_source
from app.config import settings
from app.db import SessionLocal
from app.facts import (
    CTAS,
    LANGUAGES,
    MAX_LEN,
    FactsError,
    clean,
    contact_problem,
    merge_extras,
    validate_new_facts,
    validate_supplement,
)
from app.icps import ICPS_BY_ID
from app import moods
from app.pipeline import quality
from app.music.library import MOODS
from app.ai.tts import VOICES
from app.models import AICall, Job, JobEvent, JobState, Output, Project, ScriptVersion, Voicing, WebhookDelivery
from app.pipeline import filecheck
from app.pipeline.events import DONE, channel, emit, event_to_dict
from app.pipeline.knowledge import render_knowledge_md
from app.pipeline.deliver import ascii_fallback, file_base, script_text
from app.pipeline.voice import FORM_LABEL

router = APIRouter(prefix="/jobs", tags=["jobs"])

CHUNK = 1024 * 1024
PING_EVERY_S = 15


def _job_dir(job_id: uuid.UUID) -> Path:
    return Path(settings.storage_dir) / "jobs" / str(job_id)


def _too_big() -> HTTPException:
    return HTTPException(413, f"This file is larger than {settings.max_upload_mb} MB.")


@router.post("", status_code=201)
async def create_job(
    request: Request,
    file: UploadFile = File(...),
    project_id: str | None = Form(None),
) -> dict:
    """Save the upload for a project and queue the probe. Returns only the job id;
    the worker reads the video and reports through the event stream."""
    try:
        pid = uuid.UUID(project_id or "")
    except ValueError:
        raise HTTPException(422, "Choose or create a project before uploading.")
    async with SessionLocal() as session:
        if await session.get(Project, pid) is None:
            raise HTTPException(404, "That project no longer exists. Choose another one.")

    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + CHUNK:
        raise _too_big()

    job_id = uuid.uuid4()
    job_dir = _job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    video_path = job_dir / "input.mp4"

    size = 0
    try:
        with video_path.open("wb") as out:
            while chunk := await file.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise _too_big()
                out.write(chunk)
    except BaseException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    if size == 0:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(400, "The uploaded file is empty.")

    async with SessionLocal() as session:
        session.add(
            Job(
                id=job_id,
                project_id=pid,
                video_path=str(video_path),
                original_filename=file.filename,
                size_bytes=size,
                state=JobState.UPLOADED,
            )
        )
        await session.commit()

    await request.app.state.arq.enqueue_job("probe_video", str(job_id))
    return {"job_id": str(job_id)}


def _voicing_view(job_id: uuid.UUID, v: Voicing) -> dict:
    base = f"/jobs/{job_id}/voicings/{v.id}"
    return {
        "id": v.id,
        "voice": v.voice,
        "form": v.form,
        "status": v.status,
        "error": v.error,
        "duration_s": v.duration_s,
        "cost_usd": v.cost_usd,
        "has_red_flags": v.has_red_flags,
        "based_on_id": v.based_on_id,
        "note": v.note,
        "track_url": f"{base}/track.mp3" if v.status == "done" else None,
        # Change 2: reel voicings — the mix is the track; voice and music on their own too.
        "style": v.style,
        "music": ({k: v.music.get(k) for k in ("track_id", "mood", "bpm", "energy", "brief", "note", "placeholder",
                                               "looped")}
                  | {"voice_url": f"{base}/voice.mp3", "music_url": f"{base}/music.mp3"}
                  if v.music and v.status == "done" else None),
        "segments": [
            {**s, "clip_url": f"{base}/seg/{s['index']}.wav"} for s in (v.segments or [])
        ],
        "created_at": v.created_at.isoformat(),
    }


def _script_view(job_id: uuid.UUID, sv: ScriptVersion, voicings: list[Voicing]) -> dict:
    return {
        "version": sv.version,
        "created_at": sv.created_at.isoformat(),
        **sv.script,
        "hindi_share": quality.script_hindi_share(sv.script),
        "instruction": sv.instruction,
        "voicings": [_voicing_view(job_id, v) for v in voicings],
    }


def shown_voicings(voicings: list[Voicing]) -> list[Voicing]:
    """One voicing per (voice, form): the newest, except a failed retry doesn't hide a working track.
    (Same rule as the screen's voice tabs.)"""
    by_key: dict[tuple[str, str], Voicing] = {}
    for v in sorted(voicings, key=lambda v: v.id):
        prev = by_key.get((v.voice, v.form))
        if prev and prev.status == "done" and v.status == "failed":
            continue
        by_key[(v.voice, v.form)] = v
    return list(by_key.values())


async def _versions_summary(session, job: Job) -> list[dict]:
    """Every script version, newest first, with what made it and what it cost
    (script + voices + line regenerates; version 1 also carries the one-off scene list)."""
    svs = (await session.scalars(
        select(ScriptVersion).where(ScriptVersion.job_id == job.id).order_by(ScriptVersion.version.desc())
    )).all()
    costs = dict((await session.execute(
        select(AICall.version, func.coalesce(func.sum(AICall.cost_usd), 0.0))
        .where(AICall.job_id == job.id).group_by(AICall.version)
    )).all())
    all_voicings = (await session.scalars(select(Voicing).where(Voicing.job_id == job.id))).all()
    out = []
    for sv in svs:
        mine = [v for v in all_voicings if v.version == sv.version]
        shown = shown_voicings(mine)
        out.append({
            "version": sv.version,
            "created_at": sv.created_at.isoformat(),
            "hook_category": sv.script.get("hook_category"),
            "language": sv.script.get("language"),
            "icp_name": sv.script.get("icp_name"),
            "instruction": sv.instruction,
            "mode": sv.script.get("regenerate_mode"),  # note | different | None (normal Generate)
            "regenerated_from": sv.script.get("regenerated_from"),
            "voices": [{"voice": v.voice, "form": v.form, "status": v.status, "has_red_flags": v.has_red_flags}
                       for v in shown],
            "has_red_flags": any(v.status == "done" and v.has_red_flags for v in shown),
            "line_regenerates": sum(1 for v in mine if v.based_on_id),
            "cost_usd": round(float(costs.get(sv.version, 0) or 0), 6),
            "chosen": job.chosen_voicing_id is not None and any(v.id == job.chosen_voicing_id for v in mine),
        })
    return out


def _output_view(job_id: uuid.UUID, o: Output) -> dict:
    base = f"/jobs/{job_id}/outputs/{o.id}"
    done = o.status == "done"
    return {
        "id": o.id, "version": o.version, "voice": o.voice, "form": o.form,
        "keep_original_audio": o.keep_original_audio, "status": o.status, "video_mode": o.video_mode,
        "note": o.note, "error": o.error, "file_base": o.file_base, "duration_s": o.duration_s,
        "size_bytes": o.size_bytes, "created_at": o.created_at.isoformat(),
        "video_url": f"{base}/video" if done else None,
        "download_video_url": f"{base}/video?download=1" if done else None,
        "download_voice_url": f"{base}/voice.mp3" if done else None,
        "download_script_url": f"{base}/script.txt" if done else None,
    }


async def _job_view(session, job: Job) -> dict:
    project = await session.get(Project, job.project_id) if job.project_id else None
    latest = await session.scalar(
        select(ScriptVersion).where(ScriptVersion.job_id == job.id).order_by(ScriptVersion.version.desc()).limit(1)
    )
    versions = await session.scalar(select(func.count()).where(ScriptVersion.job_id == job.id))
    total_cost = await session.scalar(
        select(func.coalesce(func.sum(AICall.cost_usd), 0.0)).where(AICall.job_id == job.id)
    )
    voicings = (
        await session.scalars(
            select(Voicing).where(Voicing.job_id == job.id, Voicing.version == latest.version).order_by(Voicing.id)
        )
    ).all() if latest else []
    chosen = await session.get(Voicing, job.chosen_voicing_id) if job.chosen_voicing_id else None
    outputs = (await session.scalars(
        select(Output).where(Output.job_id == job.id).order_by(Output.id.desc())
    )).all()
    return {
        "id": str(job.id),
        "project_id": str(job.project_id) if job.project_id else None,
        "project": (
            {
                "id": str(project.id),
                "name": project.name,
                "source": project_source(project),
                "has_file": bool(project.knowledge_md),
                "pronunciation": project.pronunciation,
                "facts": project.facts,
                "last_cta": await last_cta(session, project.id, exclude_job=job.id),
                # Uploaded files only: has the 6-fact check run, and what's still missing.
                "file_checked": filecheck.is_current(project) if project.facts is None else True,
                "missing_facts": filecheck.still_missing(project) if project.facts is None else [],
                "supplement_facts": project.supplement_facts,
            }
            if project
            else None
        ),
        "script": _script_view(job.id, latest, voicings) if latest else None,
        "versions_list": await _versions_summary(session, job),
        "outputs": [_output_view(job.id, o) for o in outputs],
        "source": job.source,
        "style": job.style,
        "music_request": job.music_request,
        "mood": job.mood or "auto",
        "voice_override": job.voice_override,
        "instruction": job.instruction,
        # Console jobs: reminders kept on the job (e.g. "test contact number"); API jobs show them under api.
        "notes": (job.warnings or []) if job.source != "api" else [],
        "api": (
            {"client": job.api_client, "client_reference": job.client_reference, "request": job.request,
             "callback_url": job.callback_url, "error_code": job.error_code, "warnings": job.warnings or [],
             "queue_position": job.queue_position,
             "finished_at": job.finished_at.isoformat() if job.finished_at else None,
             "webhooks": [
                 {"event": d.event, "version": d.version, "attempt": d.attempt, "status_code": d.status_code,
                  "ok": d.ok, "error": d.error, "time": d.created_at.isoformat(),
                  "next_attempt_at": d.next_attempt_at.isoformat() if d.next_attempt_at else None}
                 for d in (await session.scalars(
                     select(WebhookDelivery).where(WebhookDelivery.job_id == job.id).order_by(WebhookDelivery.id)
                 )).all()
             ]}
            if job.source == "api" else None
        ),
        "files_removed_at": job.files_removed_at.isoformat() if job.files_removed_at else None,
        "chosen": (
            {"voicing_id": chosen.id, "version": chosen.version, "voice": chosen.voice, "form": chosen.form,
             "red_flags_acknowledged": job.red_flags_acknowledged}
            if chosen else None
        ),
        "versions": versions or 0,
        "cost_usd": round(float(total_cost or 0), 6),
        "answers": job.answers,
        "state": job.state,
        "error": job.error,
        "original_filename": job.original_filename,
        "size_bytes": job.size_bytes,
        "duration_s": job.duration_s,
        "width": job.width,
        "height": job.height,
        "has_audio": job.has_audio,
        "icp": job.icp,
        "language": job.language,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
    }


@router.get("")
async def list_jobs(source: str = "api", limit: int = 20) -> list[dict]:
    """Console: recent jobs from the API (newest first)."""
    async with SessionLocal() as session:
        rows = (await session.scalars(
            select(Job).where(Job.source == source).order_by(Job.created_at.desc()).limit(min(limit, 100))
        )).all()
        out = []
        for j in rows:
            cost = await session.scalar(
                select(func.coalesce(func.sum(AICall.cost_usd), 0.0)).where(AICall.job_id == j.id))
            out.append({"id": str(j.id), "client": j.api_client, "client_reference": j.client_reference,
                        "state": j.state, "error_code": j.error_code, "language": j.language, "icp": j.icp,
                        "created_at": j.created_at.isoformat(), "cost_usd": round(float(cost or 0), 6)})
        return out


@router.get("/{job_id}")
async def get_job(job_id: uuid.UUID) -> dict:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found.")
        return await _job_view(session, job)


class InputsBody(BaseModel):
    style: str = "reel"  # Change 2: reel | synced
    music: str | dict | None = None  # "auto" | "none" | {"mood": id}; None = the style's default
    mood: str = "auto"  # Mood question
    voice: str | None = None  # the first voice (None = the default voice in Settings)
    instruction: str | None = None  # standing extra direction for every script of this video
    icp: str | None = None
    language: str | None = None
    cta: str | None = None
    contact: str | None = None
    facts: dict | None = None


def _invalid(fields: dict[str, str]) -> HTTPException:
    return HTTPException(422, {"message": "Some answers need attention.", "fields": fields})


BUSY = "Still working on the last request — wait for it to finish."
IDLE_STATES = (JobState.AWAITING_INPUTS, JobState.REVIEW, JobState.READY_TO_MERGE, JobState.DONE)
BUSY_STATES = (JobState.GENERATING, JobState.MERGING)


async def _lock_idle(session, job_id: uuid.UUID, not_ready: str) -> Job:
    """One action per job at a time: lock the row; refuse while anything is running."""
    job = await session.get(Job, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(404, "Job not found.")
    if job.source == "api":
        raise HTTPException(409, "This job was created through the API and is view-only here.")
    if job.state in BUSY_STATES:
        raise HTTPException(409, BUSY)
    if job.state not in IDLE_STATES:
        raise HTTPException(409, not_ready)
    return job


@router.post("/{job_id}/inputs")
async def set_inputs(job_id: uuid.UUID, body: InputsBody, request: Request) -> dict:
    """ICP, language, project facts (only if the project has no file yet, or a
    never-asked ICP extra field), and the call to action."""
    errors: dict[str, str] = {}
    if body.style not in ("reel", "synced"):
        errors["style"] = "Choose reel or synced."
    music = body.music
    if music is not None and not (music in ("auto", "none") or (isinstance(music, dict) and music.get("mood") in MOODS)):
        errors["music"] = "Choose automatic, no music, or a mood."
    if body.mood not in moods.MOOD_IDS:
        errors["mood"] = "Choose a mood."
    voice = clean(body.voice)
    if voice and voice not in VOICES:
        errors["voice"] = "Choose one of the listed voices."
    instruction = clean(body.instruction)
    if instruction and len(instruction) > MAX_INSTRUCTION:
        errors["instruction"] = f"Keep it under {MAX_INSTRUCTION} characters."
    icp = ICPS_BY_ID.get(body.icp or "")
    if icp is None:
        errors["icp"] = "Choose who this video is for."
    if body.language not in LANGUAGES:
        errors["language"] = "Choose a language."
    if body.cta not in CTAS:
        errors["cta"] = "Choose a call to action."
    contact = clean(body.contact)
    if not contact:
        errors["contact"] = "Please fill this in."
    elif len(contact) > MAX_LEN:
        errors["contact"] = "That's too long."
    elif problem := contact_problem(contact, body.cta):
        errors["contact"] = problem

    saved_file = False
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "Inputs can only be set once the video has been read.")
        if job.project_id is None:
            raise HTTPException(409, "This video isn't linked to a project. Upload it again under a project.")
        project = await session.get(Project, job.project_id, with_for_update=True)

        new_facts = None
        supplement = None
        if icp is not None:
            try:
                if not project.knowledge_md:
                    new_facts = validate_new_facts(body.facts or {}, icp)
                elif project.facts is not None:
                    merged, changed = merge_extras(project.facts, body.facts or {}, icp)
                    new_facts = merged if changed else None
                elif missing := filecheck.still_missing(project):
                    # Uploaded file missing some of the 5 required facts: ask only for those.
                    supplement = validate_supplement(body.facts or {}, missing)
            except FactsError as e:
                errors.update(e.fields)
        if errors:
            raise _invalid(errors)

        if new_facts is not None:
            project.facts = new_facts
            project.knowledge_md = render_knowledge_md(new_facts)
            saved_file = True
        if supplement:
            project.supplement_facts = {**(project.supplement_facts or {}), **supplement}
        job.icp = icp["id"]
        job.language = body.language
        job.answers = {"cta": body.cta, "contact": contact}
        job.style, job.music_request, job.mood = body.style, music, body.mood
        job.voice_override, job.instruction = voice or None, instruction or None
        job.state = JobState.AWAITING_INPUTS
        job.error = None
        await session.commit()
        await session.refresh(job)
        view = await _job_view(session, job)

    if saved_file:
        await emit(
            request.app.state.redis, job_id, "save_facts", DONE,
            "Saving project facts — saved as video_generation.md",
            detail=f"Project: {project.name}", percent=100,
        )
    if supplement:
        await emit(
            request.app.state.redis, job_id, "save_facts", DONE,
            "Saving project facts — added the missing facts next to the uploaded file",
            detail=", ".join(supplement), percent=100,
        )
    return view


@router.post("/{job_id}/generate")
async def generate(job_id: uuid.UUID, request: Request) -> dict:
    """Start script version N+1 with the current inputs."""
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "The video must be read before a script can be written.")
        version = await _next_version_or_refuse(session, job)
        job.state = JobState.GENERATING
        job.error = None
        await session.commit()

    await request.app.state.arq.enqueue_job("generate_script", str(job_id), version)
    return {"version": version}


async def _next_version_or_refuse(session, job: Job) -> int:
    """Everything a script needs (inputs, contact, project facts); returns the next version number."""
    if not (job.icp and job.language and job.answers):
        raise HTTPException(409, "Save the inputs first.")
    if problem := contact_problem(job.answers.get("contact"), job.answers.get("cta")):
        raise HTTPException(409, f"Fix the contact first (Change inputs): {problem}")
    project = await session.get(Project, job.project_id) if job.project_id else None
    if project is None or not project.knowledge_md:
        raise HTTPException(409, "Save the project facts first.")
    if project.facts is None and (missing := filecheck.still_missing(project)):
        raise HTTPException(409, f"Add the facts missing from the project file first: {', '.join(missing)}.")
    last = await session.scalar(select(func.max(ScriptVersion.version)).where(ScriptVersion.job_id == job.id))
    return (last or 0) + 1


MAX_INSTRUCTION = 1000


class RegenerateBody(BaseModel):
    instruction: str | None = None  # None / empty = Skip ("a clearly different version")
    from_version: int | None = None  # default: the latest version


@router.post("/{job_id}/regenerate")
async def regenerate(job_id: uuid.UUID, body: RegenerateBody, request: Request) -> dict:
    """Phase 5: new version from a previous one — apply a note (Send) or a different angle (Skip)."""
    instruction = clean(body.instruction)
    if instruction and len(instruction) > MAX_INSTRUCTION:
        raise HTTPException(422, {"message": "That note is too long.",
                                  "fields": {"instruction": f"Keep it under {MAX_INSTRUCTION} characters."}})
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "There's no script to regenerate yet.")
        q = select(ScriptVersion.version).where(ScriptVersion.job_id == job_id)
        q = q.where(ScriptVersion.version == body.from_version) if body.from_version else q.order_by(ScriptVersion.version.desc())
        from_version = await session.scalar(q.limit(1))
        if from_version is None:
            raise HTTPException(409, "There's no script to regenerate yet.")
        version = await _next_version_or_refuse(session, job)
        job.state = JobState.GENERATING
        job.error = None
        await session.commit()
    regen = {"from_version": from_version, "instruction": instruction}
    await request.app.state.arq.enqueue_job("generate_script", str(job_id), version, regen)
    return {"version": version, "from_version": from_version, "mode": "note" if instruction else "different"}


class VoiceBody(BaseModel):
    voice: str
    version: int | None = None
    # Hinglish only: "spoken" (Devanagari mix) or "spoken_roman" (All Roman). None = the default style.
    form: str | None = None


@router.post("/{job_id}/voice")
async def voice_again(job_id: uuid.UUID, body: VoiceBody, request: Request) -> dict:
    """'Try another voice': voice an existing script version without rewriting it."""
    if body.voice not in VOICES:
        raise HTTPException(422, {"message": "Choose one of the listed voices.", "fields": {"voice": "Unknown voice."}})
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "There's no script to voice yet.")
        q = select(ScriptVersion).where(ScriptVersion.job_id == job_id)
        q = q.where(ScriptVersion.version == body.version) if body.version else q.order_by(ScriptVersion.version.desc())
        sv = await session.scalar(q.limit(1))
        if sv is None:
            raise HTTPException(409, "There's no script to voice yet.")
        if body.form is not None and not (sv.script["language"] == "hinglish" and body.form in ("spoken", "spoken_roman")):
            raise HTTPException(422, "A second voice style only exists for Hinglish scripts.")
        return_state = job.state
        job.state = JobState.GENERATING
        await session.commit()
    await request.app.state.arq.enqueue_job("voice_task", str(job_id), sv.version, body.voice, return_state, body.form)
    return {"version": sv.version, "voice": body.voice, "form": body.form}


@router.get("/{job_id}/versions/{version}")
async def get_version(job_id: uuid.UUID, version: int) -> dict:
    """One script version with all its voicings (Version history → view and play it again)."""
    async with SessionLocal() as session:
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == job_id, ScriptVersion.version == version)
        )
        if sv is None:
            raise HTTPException(404, "Version not found.")
        voicings = (await session.scalars(
            select(Voicing).where(Voicing.job_id == job_id, Voicing.version == version).order_by(Voicing.id)
        )).all()
        return _script_view(job_id, sv, voicings)


@router.get("/{job_id}/versions")
async def list_versions(job_id: uuid.UUID) -> list[dict]:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found.")
        return await _versions_summary(session, job)


class LineBody(BaseModel):
    instruction: str | None = None


@router.post("/{job_id}/voicings/{voicing_id}/segments/{index}/regenerate")
async def regenerate_line(job_id: uuid.UUID, voicing_id: int, index: int, body: LineBody, request: Request) -> dict:
    """Phase 5: rewrite and re-voice one line (optional note), then rebuild that track."""
    instruction = clean(body.instruction)
    if instruction and len(instruction) > MAX_INSTRUCTION:
        raise HTTPException(422, {"message": "That note is too long.",
                                  "fields": {"instruction": f"Keep it under {MAX_INSTRUCTION} characters."}})
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "There's no voice track to change yet.")
        v = await session.get(Voicing, voicing_id)
        if v is None or v.job_id != job_id:
            raise HTTPException(404, "Voice track not found.")
        if v.status != "done":
            raise HTTPException(409, "That voice track isn't finished.")
        if not any(seg["index"] == index for seg in (v.segments or [])):
            raise HTTPException(404, "Line not found.")
        if v.style == "reel":
            raise HTTPException(409, "A reel is one continuous take. Use Regenerate to write a new version.")
        return_state = job.state
        job.state = JobState.GENERATING
        await session.commit()
    await request.app.state.arq.enqueue_job("line_task", str(job_id), voicing_id, index, instruction, return_state)
    return {"voicing_id": voicing_id, "index": index}


class ProceedBody(BaseModel):
    voicing_id: int
    acknowledge_red_flags: bool = False


@router.post("/{job_id}/proceed")
async def proceed(job_id: uuid.UUID, body: ProceedBody, request: Request) -> dict:
    """Phase 5: choose the exact voicing to merge. Red-flagged tracks need acknowledge_red_flags."""
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "There's nothing to proceed with yet.")
        v = await session.get(Voicing, body.voicing_id)
        if v is None or v.job_id != job_id:
            raise HTTPException(404, "Voice track not found.")
        if v.status != "done":
            raise HTTPException(409, "That voice track isn't finished.")
        if v.has_red_flags and not body.acknowledge_red_flags:
            red = [{"index": seg["index"], "text": seg["text"]} for seg in v.segments or [] if seg.get("flag") == "red"]
            raise HTTPException(409, {"message": "A line in this voice track was cut short.",
                                      "code": "red_flags", "lines": red})
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == job_id, ScriptVersion.version == v.version)
        )
        sv.wav_path, sv.mp3_path = v.wav_path, v.mp3_path
        job.chosen_voicing_id = v.id
        job.red_flags_acknowledged = bool(v.has_red_flags)
        job.state = JobState.READY_TO_MERGE
        job.error = None
        language = sv.script.get("language")
        await session.commit()
        await session.refresh(job)
        view = await _job_view(session, job)
    style = f" ({FORM_LABEL[v.form]})" if language == "hinglish" else ""
    await emit(
        request.app.state.redis, job_id, "proceed", DONE,
        f"Proceeding — version {v.version}, {v.voice}{style} chosen. Ready to merge.",
        detail=("You proceeded although a line was cut short." if v.has_red_flags else None),
        percent=100,
    )
    return view


class MergeBody(BaseModel):
    keep_original_audio: bool = True  # the console sends it; reels with music default to false there


@router.post("/{job_id}/merge")
async def merge_voice(job_id: uuid.UUID, body: MergeBody, request: Request) -> dict:
    """Phase 6: put the chosen voicing into the video. Merging again adds a new output."""
    async with SessionLocal() as session:
        job = await _lock_idle(session, job_id, "Choose a voice track with Proceed first.")
        if job.files_removed_at:
            raise HTTPException(409, "This video's files were removed after the cleanup period. Upload it again.")
        v = await session.get(Voicing, job.chosen_voicing_id) if job.chosen_voicing_id else None
        if v is None or v.status != "done" or not v.wav_path or not Path(v.wav_path).exists():
            raise HTTPException(409, "Choose a voice track with Proceed first.")
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == job_id, ScriptVersion.version == v.version)
        )
        project = await session.get(Project, job.project_id)
        earlier = await session.scalar(select(func.count()).where(
            Output.job_id == job_id, Output.version == v.version, Output.status != "failed"))
        out = Output(
            job_id=job_id, voicing_id=v.id, version=v.version, voice=v.voice, form=v.form,
            keep_original_audio=body.keep_original_audio and bool(job.has_audio), status="running",
            file_base=file_base(project.name, sv.script["icp"], sv.script["language"], v.version,
                                voice=v.voice, form=v.form,
                                keep_original=body.keep_original_audio and bool(job.has_audio),
                                clash=bool(earlier), mood=job.mood),
        )
        session.add(out)
        job.state = JobState.MERGING
        job.error = None
        await session.commit()
        await session.refresh(out)
    await request.app.state.arq.enqueue_job("merge_task", str(job_id), out.id)
    return {"output_id": out.id, "file_base": out.file_base}


def _disposition(kind: str, name: str) -> str:
    return f"{kind}; filename=\"{ascii_fallback(name)}\"; filename*=UTF-8''{quote(name)}"


async def _output_for(job_id: uuid.UUID, output_id: int) -> Output:
    async with SessionLocal() as session:
        o = await session.get(Output, output_id)
    if o is None or o.job_id != job_id or o.status != "done":
        raise HTTPException(404, "Finished video not found.")
    return o


@router.get("/{job_id}/outputs/{output_id}/video")
async def output_video(job_id: uuid.UUID, output_id: int, download: bool = False) -> FileResponse:
    o = await _output_for(job_id, output_id)
    if not o.path or not Path(o.path).exists():
        raise HTTPException(404, "The video file is no longer available.")
    return FileResponse(o.path, media_type="video/mp4", headers={
        "Content-Disposition": _disposition("attachment" if download else "inline", f"{o.file_base}.mp4")})


@router.get("/{job_id}/outputs/{output_id}/voice.mp3")
async def output_voice(job_id: uuid.UUID, output_id: int) -> FileResponse:
    o = await _output_for(job_id, output_id)
    async with SessionLocal() as session:
        v = await session.get(Voicing, o.voicing_id) if o.voicing_id else None
    if v is None or not v.mp3_path or not Path(v.mp3_path).exists():
        raise HTTPException(404, "The voice file is no longer available.")
    return FileResponse(v.mp3_path, media_type="audio/mpeg",
                        headers={"Content-Disposition": _disposition("attachment", f"{o.file_base}.mp3")})


@router.get("/{job_id}/outputs/{output_id}/script.txt")
async def output_script(job_id: uuid.UUID, output_id: int) -> Response:
    o = await _output_for(job_id, output_id)
    async with SessionLocal() as session:
        v = await session.get(Voicing, o.voicing_id) if o.voicing_id else None
        job = await session.get(Job, job_id)
        project = await session.get(Project, job.project_id)
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == job_id, ScriptVersion.version == o.version)
        )
    if v is None or sv is None:
        raise HTTPException(404, "The script for this video is no longer available.")
    language = sv.script.get("language", "")
    text = script_text(
        project_name=project.name, icp_name=sv.script.get("icp_name", ""), language=language, version=o.version,
        voice=o.voice, form_label=FORM_LABEL[o.form] if language == "hinglish" else None,
        duration_s=job.duration_s or 0, segments=v.segments or [],
    )
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": _disposition("attachment", f"{o.file_base}.txt")})


async def _voicing_file(job_id: uuid.UUID, voicing_id: int) -> Voicing:
    async with SessionLocal() as session:
        v = await session.get(Voicing, voicing_id)
    if v is None or v.job_id != job_id:
        raise HTTPException(404, "Voice track not found.")
    return v


@router.get("/{job_id}/voicings/{voicing_id}/track.{ext}")
async def voicing_track(job_id: uuid.UUID, voicing_id: int, ext: str) -> FileResponse:
    v = await _voicing_file(job_id, voicing_id)
    path = {"mp3": v.mp3_path, "wav": v.wav_path}.get(ext)
    if not path or not Path(path).exists():
        raise HTTPException(404, "Voice track not found.")
    return FileResponse(path, media_type="audio/mpeg" if ext == "mp3" else "audio/wav")


@router.get("/{job_id}/voicings/{voicing_id}/{part}.mp3")
async def voicing_part(job_id: uuid.UUID, voicing_id: int, part: str) -> FileResponse:
    """Change 2: a reel voicing's voice-only or music-only MP3 (the mix is track.mp3)."""
    v = await _voicing_file(job_id, voicing_id)
    path = (v.music or {}).get({"voice": "voice_mp3", "music": "music_mp3"}.get(part, ""))
    if not path or not Path(path).exists():
        raise HTTPException(404, "Audio not found.")
    return FileResponse(path, media_type="audio/mpeg")


@router.get("/{job_id}/voicings/{voicing_id}/seg/{index}.wav")
async def voicing_segment(job_id: uuid.UUID, voicing_id: int, index: int) -> FileResponse:
    v = await _voicing_file(job_id, voicing_id)
    seg = next((s for s in (v.segments or []) if s["index"] == index), None)
    path = Path(v.wav_path or "").parent / seg["clip"] if seg else None
    if not path or not path.exists():
        raise HTTPException(404, "Voice clip not found.")
    return FileResponse(path, media_type="audio/wav")


def _sse(ev: dict) -> str:
    return f"id: {ev['id']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"


@router.get("/{job_id}/events")
async def job_events(
    job_id: uuid.UUID,
    request: Request,
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    """Live progress (Server-Sent Events). Subscribes to Redis first, then
    replays saved events, so nothing is lost between the two; duplicates are
    dropped by event id. Honours Last-Event-ID on browser reconnects."""
    async with SessionLocal() as session:
        if await session.get(Job, job_id) is None:
            raise HTTPException(404, "Job not found.")

    start_after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def stream():
        pubsub = request.app.state.redis.pubsub()
        await pubsub.subscribe(channel(job_id))
        try:
            last = start_after
            async with SessionLocal() as session:
                rows = (
                    await session.scalars(
                        select(JobEvent)
                        .where(JobEvent.job_id == job_id, JobEvent.id > last)
                        .order_by(JobEvent.id)
                    )
                ).all()
            for row in rows:
                yield _sse(event_to_dict(row))
                last = row.id
            yield ": replay done\n\n"

            while not await request.is_disconnected():
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=PING_EVERY_S)
                if msg is None:
                    yield ": ping\n\n"
                    continue
                ev = json.loads(msg["data"])
                if ev["id"] <= last:
                    continue
                last = ev["id"]
                yield _sse(ev)
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
