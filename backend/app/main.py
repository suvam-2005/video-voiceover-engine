import asyncio

import socketio
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text

from app.api import jobs, meta, music, projects
from app.config import settings
from app.db import SessionLocal, engine
from app.v1 import socket as v1_socket
from app.pipeline import settle
from app.v1.errors import V1Error, v1_error_handler
from app.v1.routes import router as v1_router

app = FastAPI(title="Video Voiceover Engine")
app.include_router(meta.router)
app.include_router(projects.router)
app.include_router(jobs.router)
app.include_router(music.router)
app.include_router(v1_router)
app.add_exception_handler(V1Error, v1_error_handler)

_bridge: asyncio.Task | None = None
_tasks: list = []


async def startup() -> None:
    """Called by the ASGI wrapper below (it handles lifespan itself, so FastAPI's own lifespan wouldn't run)."""
    global _bridge
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.arq = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    v1_socket.state.redis, v1_socket.state.arq = app.state.redis, app.state.arq
    _bridge = asyncio.create_task(v1_socket.run_bridge())
    # Safety net: a job with no new event for 3 minutes while generating/merging is ended clearly.
    _tasks.append(asyncio.create_task(settle.watch_forever(app.state.redis)))


async def shutdown() -> None:
    if _bridge:
        _bridge.cancel()
    for t in _tasks:
        t.cancel()
    await app.state.arq.aclose()
    await app.state.redis.aclose()
    await engine.dispose()


@app.get("/health")
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    await app.state.redis.ping()
    return {"ok": True}


# What uvicorn serves: Socket.IO at /socket.io, everything else goes to FastAPI.
asgi = socketio.ASGIApp(v1_socket.sio, other_asgi_app=app, on_startup=startup, on_shutdown=shutdown)
