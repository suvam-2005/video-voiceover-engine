"""Socket.IO for the AI orchestrator (same port as REST, path /socket.io).

Client → server:  voiceover:create (request JSON), voiceover:subscribe {id}, voiceover:cancel {id}
                  (each answers through the Socket.IO acknowledgement)
Server → client:  voiceover:progress, voiceover:done, voiceover:failed
Auth: connect with auth={"api_key": "..."} or an X-API-Key header.
Video bytes never travel over Socket.IO: use video_url or POST /v1/uploads.
"""

import asyncio
import json
import logging
import time
import uuid
from types import SimpleNamespace

import socketio
from redis.asyncio import Redis
from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobEvent, ScriptVersion
from app.pipeline.events import event_to_dict
from app.v1 import service
from app.v1.errors import V1Error
from app.v1.results import build_result
from app.v1.security import caller_for_key

log = logging.getLogger(__name__)

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
state = SimpleNamespace(redis=None, arq=None)  # set by app.main at startup


def room(job_id) -> str:
    return f"vo:{job_id}"


@sio.event
async def connect(sid, environ, auth):
    key = auth.get("api_key") if isinstance(auth, dict) else None
    caller = caller_for_key(key or environ.get("HTTP_X_API_KEY"))
    if caller is None:
        raise socketio.exceptions.ConnectionRefusedError(
            {"code": "unauthorized", "message": "Missing or wrong API key (auth={'api_key': ...} or X-API-Key)."})
    await sio.save_session(sid, {"caller": caller})


async def _caller(sid) -> str:
    return (await sio.get_session(sid))["caller"]


def _fail(e: V1Error) -> dict:
    return {"ok": False, **e.body()}


async def _join_and_replay(sid, job_id: str) -> None:
    """Join the job's room, then send the events so far (each has event_id for de-duplication)."""
    await sio.enter_room(sid, room(job_id))
    async with SessionLocal() as session:
        job = await session.get(Job, uuid.UUID(job_id))
        events = (await session.scalars(
            select(JobEvent).where(JobEvent.job_id == job.id).order_by(JobEvent.id))).all()
        version = await _version(session, job.id)
    for ev in events:
        await sio.emit("voiceover:progress", _progress(job, version, event_to_dict(ev)), to=sid)


@sio.on("voiceover:create")
async def on_create(sid, data):
    caller = await _caller(sid)
    try:
        _, body = await service.create(data, caller, state.redis, state.arq)
    except V1Error as e:
        return _fail(e)
    await _join_and_replay(sid, body["id"])
    return {"ok": True, **body}


@sio.on("voiceover:subscribe")
async def on_subscribe(sid, data):
    caller = await _caller(sid)
    job_id = (data or {}).get("id") if isinstance(data, dict) else None
    try:
        async with SessionLocal() as session:
            job = await service.get_for_caller(session, job_id, caller)
            result = await build_result(session, job)
    except V1Error as e:
        return _fail(e)
    await _join_and_replay(sid, str(job.id))
    return {"ok": True, "voiceover": result}


@sio.on("voiceover:cancel")
async def on_cancel(sid, data):
    caller = await _caller(sid)
    try:
        result = await service.cancel((data or {}).get("id") if isinstance(data, dict) else None, caller, state.redis)
    except V1Error as e:
        return _fail(e)
    return {"ok": True, "voiceover": result}


# --- Redis → Socket.IO bridge ------------------------------------------------------------

_job_cache: dict[str, tuple[float, Job | None]] = {}
CACHE_S = 30


async def _api_job(job_id: str) -> Job | None:
    hit = _job_cache.get(job_id)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    async with SessionLocal() as session:
        job = await session.get(Job, uuid.UUID(job_id))
    job = job if job and job.source == "api" else None
    _job_cache[job_id] = (time.monotonic(), job)
    return job


async def _version(session, jid) -> int | None:
    return await session.scalar(select(func.max(ScriptVersion.version)).where(ScriptVersion.job_id == jid))


def _progress(job: Job, version: int | None, ev: dict) -> dict:
    return {"id": str(job.id), "client_reference": job.client_reference, "version": version,
            "event_id": ev["id"], "stage": ev["stage"], "status": ev["status"], "message": ev["message"],
            "detail": ev["detail"], "percent": ev["percent"], "time": ev["time"]}


async def _handle(channel: str, data: str) -> None:
    kind, _, job_id = channel.partition(":")
    job = await _api_job(job_id)
    if job is None:
        return
    async with SessionLocal() as session:
        if kind == "job":
            await sio.emit("voiceover:progress", _progress(job, await _version(session, job.id), json.loads(data)),
                           room=room(job_id))
            return
        fresh = await session.get(Job, job.id)
        result = await build_result(session, fresh)
    event = json.loads(data).get("event")
    if event == "done":
        await sio.emit("voiceover:done", result, room=room(job_id))
    elif event == "preview_ready":
        await sio.emit("voiceover:preview_ready", result, room=room(job_id))
    else:
        await sio.emit("voiceover:failed", {"id": result["id"], "client_reference": result["client_reference"],
                                            "version": result["version"], "error": result["error"],
                                            "voiceover": result}, room=room(job_id))


async def run_bridge() -> None:
    """Forward the pipeline's Redis events (job:{id} feed, vo:{id} final) to Socket.IO rooms."""
    while True:
        r = Redis.from_url(settings.redis_url, decode_responses=True)
        pubsub = r.pubsub()
        try:
            await pubsub.psubscribe("job:*", "vo:*")
            async for msg in pubsub.listen():
                if msg.get("type") != "pmessage":
                    continue
                try:
                    await _handle(msg["channel"], msg["data"])
                except Exception:  # one bad event must not stop the bridge
                    log.exception("socket bridge: couldn't forward %s", msg.get("channel"))
        except asyncio.CancelledError:
            await pubsub.aclose()
            await r.aclose()
            raise
        except Exception:
            log.exception("socket bridge lost Redis; reconnecting")
            await asyncio.sleep(2)
        finally:
            try:
                await r.aclose()
            except Exception:
                pass
