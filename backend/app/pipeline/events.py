"""Progress events: saved to `job_events` and published on Redis.

Event shape (BUILD_SPEC.md): {stage, status, message, detail, percent, time}
plus the row `id`, which the SSE stream uses to replay and de-duplicate.
"""

import json
import uuid

from redis.asyncio import Redis

from app.db import SessionLocal
from app.models import JobEvent

STARTED, DONE, FAILED = "started", "done", "failed"


def channel(job_id: uuid.UUID | str) -> str:
    return f"job:{job_id}"


def event_to_dict(ev: JobEvent) -> dict:
    return {
        "id": ev.id,
        "stage": ev.stage,
        "status": ev.status,
        "message": ev.message,
        "detail": ev.detail,
        "percent": ev.percent,
        "time": ev.created_at.isoformat(),
    }


async def emit(
    redis: Redis,
    job_id: uuid.UUID | str,
    stage: str,
    status: str,
    message: str,
    detail: str | None = None,
    percent: int | None = None,
) -> dict:
    async with SessionLocal() as session:
        ev = JobEvent(
            job_id=uuid.UUID(str(job_id)),
            stage=stage,
            status=status,
            message=message,
            detail=detail,
            percent=percent,
        )
        session.add(ev)
        await session.commit()
        await session.refresh(ev)

    payload = event_to_dict(ev)
    await redis.publish(channel(job_id), json.dumps(payload))
    return payload
