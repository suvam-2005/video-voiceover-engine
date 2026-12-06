"""REST API for the AI orchestrator: /v1/..."""

import json
import secrets
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Job, Output, Project, ScriptVersion, Upload, Voicing
from app.pipeline.deliver import ascii_fallback, script_text
from app.pipeline.voice import FORM_LABEL
from app.v1 import service
from app.v1.errors import V1Error, validation_error
from app.v1.request import validate
from app.v1.results import build_result
from app.v1.security import require_api_key, verify_file_sig

router = APIRouter(prefix="/v1", tags=["api"])
UPLOAD_TTL = timedelta(hours=24)


async def _json(request: Request):
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise V1Error(400, "invalid_json", "The request body isn't valid JSON.")


@router.get("/health")
async def health() -> dict:
    return {"status": "ok", "queue": await service.queue_counts(),
            "ai_configured": bool(settings.openrouter_api_key and settings.qwen_model and settings.tts_model)}


def _body_doc(summary: str) -> dict:
    """Swagger only: the request body's schema and the ready examples (the route reads raw JSON itself,
    so unknown fields can be refused with a clear message)."""
    from app.v1.examples import EXAMPLES
    from app.v1.tool_defs import request_schema
    return {"requestBody": {"required": True, "description": summary, "content": {"application/json": {
        "schema": request_schema(),
        "examples": {k: {"summary": v["label"], "value": v["body"]} for k, v in EXAMPLES.items()}}}}}


@router.get("/examples")
async def examples() -> dict:
    """Ready example requests (no key needed): {name: {label, body}}. Replace upload_id before sending."""
    from app.v1.examples import EXAMPLES
    return EXAMPLES


@router.post("/voiceovers", status_code=202, openapi_extra=_body_doc(
    "Start a voiceover. Upload the video first with POST /v1/uploads and put its upload_id here."))
async def create_voiceover(request: Request, caller: str = Depends(require_api_key),
                           idempotency_key: str | None = Header(default=None)) -> JSONResponse:
    status, body = await service.create(await _json(request), caller, request.app.state.redis,
                                        request.app.state.arq, header_idempotency_key=idempotency_key)
    return JSONResponse(body, status_code=status)


@router.post("/voiceovers/validate", openapi_extra=_body_doc("Same body as POST /v1/voiceovers; nothing is created."))
async def validate_voiceover(request: Request, caller: str = Depends(require_api_key)) -> dict:
    """Every check, nothing created, nothing downloaded, no money spent."""
    _, errors = await validate(await _json(request), caller)
    if errors:
        raise validation_error(errors)
    return {"valid": True}


@router.get("/voiceovers/{job_id}")
async def get_voiceover(job_id: str, caller: str = Depends(require_api_key)) -> dict:
    async with SessionLocal() as session:
        job = await service.get_for_caller(session, job_id, caller)
        return await build_result(session, job)


@router.post("/voiceovers/{job_id}/regenerate")
async def regenerate_voiceover(job_id: str, request: Request, caller: str = Depends(require_api_key)) -> JSONResponse:
    raw = await request.body()
    body = await _json(request) if raw.strip() else {}
    if not isinstance(body, dict) or set(body) - {"instruction"}:
        raise validation_error({"(body)": "Send {} or {\"instruction\": \"...\"}."})
    result = await service.regenerate(job_id, caller, body.get("instruction"), request.app.state.redis,
                                      request.app.state.arq)
    return JSONResponse(result, status_code=202)


@router.post("/voiceovers/{job_id}/approve")
async def approve_voiceover(job_id: str, request: Request, caller: str = Depends(require_api_key)) -> JSONResponse:
    """Preview mode: accept the previewed version and make the final video (status → processing → done)."""
    raw = await request.body()
    body = await _json(request) if raw.strip() else {}
    if body != {}:
        raise validation_error({"(body)": "Send no body or {}."})
    result = await service.approve(job_id, caller, request.app.state.redis, request.app.state.arq)
    return JSONResponse(result, status_code=202)


@router.post("/voiceovers/{job_id}/cancel")
async def cancel_voiceover(job_id: str, request: Request, caller: str = Depends(require_api_key)) -> dict:
    return await service.cancel(job_id, caller, request.app.state.redis)


@router.post("/uploads")
async def upload_video(request: Request, file: UploadFile = File(...),
                       caller: str = Depends(require_api_key)) -> JSONResponse:
    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1024 * 1024:
        raise V1Error(413, "payload_too_large", f"The file is larger than {settings.max_upload_mb} MB.")
    upload_id = f"upl_{secrets.token_urlsafe(16)}"
    folder = Path(settings.storage_dir) / "uploads" / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "video"
    size = 0
    try:
        with path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise V1Error(413, "payload_too_large", f"The file is larger than {settings.max_upload_mb} MB.")
                out.write(chunk)
        if size == 0:
            raise V1Error(422, "validation_error", "The uploaded file is empty.", {"file": "The file is empty."})
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    expires = datetime.now(timezone.utc) + UPLOAD_TTL
    async with SessionLocal() as session:
        session.add(Upload(id=upload_id, api_client=caller, path=str(path), original_filename=file.filename,
                           size_bytes=size, expires_at=expires))
        await session.commit()
    return JSONResponse({"upload_id": upload_id, "size_bytes": size, "expires_at": expires.isoformat()},
                        status_code=201)


@router.get("/previews/{job_id}/{voicing_id}/audio")
async def preview_audio(job_id: str, voicing_id: int, exp: int = 0, sig: str = "") -> Response:
    """Preview mode: the previewed audio (voice + music for reels). No API key: the signature is the permission."""
    if not verify_file_sig(job_id, voicing_id, "preview", exp, sig):
        raise V1Error(403, "link_expired_or_invalid", "This preview link has expired or isn't valid. "
                                                      "Get a fresh one from GET /v1/voiceovers/{id}.")
    async with SessionLocal() as session:
        voicing = await session.get(Voicing, voicing_id)
    if (voicing is None or str(voicing.job_id) != job_id or voicing.status != "done" or not voicing.mp3_path
            or not Path(voicing.mp3_path).exists()):
        raise V1Error(404, "not_found", "The preview audio is no longer available.")
    return FileResponse(voicing.mp3_path, media_type="audio/mpeg",
                        headers={"Content-Disposition": f'inline; filename="preview_v{voicing.version}.mp3"'})


def _disposition(name: str) -> str:
    from urllib.parse import quote
    return f"attachment; filename=\"{ascii_fallback(name)}\"; filename*=UTF-8''{quote(name)}"


@router.get("/files/{job_id}/{output_id}/{kind}")
async def signed_file(job_id: str, output_id: int, kind: str, exp: int = 0, sig: str = "") -> Response:
    """Time-limited download links from the result object. No API key: the signature is the permission."""
    if kind not in ("video", "audio", "script") or not verify_file_sig(job_id, output_id, kind, exp, sig):
        raise V1Error(403, "link_expired_or_invalid", "This download link has expired or isn't valid. "
                                                      "Get a fresh one from GET /v1/voiceovers/{id}.")
    async with SessionLocal() as session:
        out = await session.get(Output, output_id)
        if out is None or str(out.job_id) != job_id or out.status != "done":
            raise V1Error(404, "not_found", "File not found.")
        voicing = await session.get(Voicing, out.voicing_id) if out.voicing_id else None
        job = await session.get(Job, uuid.UUID(job_id))
        if kind == "video":
            if not out.path or not Path(out.path).exists():
                raise V1Error(404, "not_found", "The video file is no longer available.")
            return FileResponse(out.path, media_type="video/mp4",
                                headers={"Content-Disposition": _disposition(f"{out.file_base}.mp4")})
        if kind == "audio":
            if not voicing or not voicing.mp3_path or not Path(voicing.mp3_path).exists():
                raise V1Error(404, "not_found", "The voice file is no longer available.")
            return FileResponse(voicing.mp3_path, media_type="audio/mpeg",
                                headers={"Content-Disposition": _disposition(f"{out.file_base}.mp3")})
        project = await session.get(Project, job.project_id)
        sv = await session.scalar(select(ScriptVersion).where(
            ScriptVersion.job_id == job.id, ScriptVersion.version == out.version))
    language = sv.script.get("language", "")
    text = script_text(project_name=project.name, icp_name=sv.script.get("icp_name", ""), language=language,
                       version=out.version, voice=out.voice,
                       form_label=FORM_LABEL[out.form] if language == "hinglish" else None,
                       duration_s=job.duration_s or 0, segments=(voicing.segments if voicing else []) or [])
    return Response(text, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": _disposition(f"{out.file_base}.txt")})
