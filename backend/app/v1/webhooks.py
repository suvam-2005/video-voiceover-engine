"""Signed webhooks with retries: POST the final result to the job's callback_url."""

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from arq import create_pool
from arq.connections import RedisSettings

from app.config import settings
from app.db import SessionLocal
from app.models import Job, WebhookDelivery
from app.v1.results import build_result
from app.v1.security import webhook_signature
from app.v1.urlguard import URLProblem, check_address

log = logging.getLogger(__name__)

# Deliveries are short, so they run on the console worker's queue and never take a voiceover slot.
TIMEOUT_S = 10
BACKOFF_S = [10, 30, 120, 600, 1800]  # waits before attempts 2..6
MAX_ATTEMPTS = len(BACKOFF_S) + 1
_pool = None


async def _arq():
    global _pool
    if _pool is None:
        _pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    return _pool


async def schedule_webhook(job_id: uuid.UUID, event: str, attempt: int = 1, defer_s: int = 0) -> None:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
    if not job or not job.callback_url:
        return
    pool = await _arq()
    await pool.enqueue_job("deliver_webhook", str(job_id), event, attempt,
                           _defer_by=timedelta(seconds=defer_s) if defer_s else None)


def allowed_hosts() -> set[str]:
    return {h.strip().lower() for h in settings.webhook_allowed_hosts.split(",") if h.strip()}


async def deliver_webhook(ctx: dict, job_id: str, event: str, attempt: int = 1, post=None) -> bool:
    """arq task. `post` is injectable for tests."""
    jid = uuid.UUID(job_id)
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        if not job or not job.callback_url:
            return False
        result = await build_result(session, job)
    url = job.callback_url
    body = json.dumps({"event": event, **result}, ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "VideoVoiceoverEngine/1.0",
        "X-Voiceover-Event": event,
        "X-Voiceover-Delivery": f"{job_id}:{result.get('version')}:{event}",
        "X-Voiceover-Attempt": str(attempt),
        "X-Voiceover-Signature": webhook_signature(body),
    }
    status_code, error, ok, no_retry = None, None, False, False
    try:
        await check_address(url, allow_private=False, allowed_hosts=allowed_hosts())
        if post is None:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:
                r = await client.post(url, content=body, headers=headers)
        else:
            r = await post(url, body, headers)
        status_code, ok = r.status_code, 200 <= r.status_code < 300
        if not ok:
            error = f"HTTP {r.status_code}"
    except URLProblem as e:
        error = e.message
        no_retry = True  # never retry a blocked address
    except (httpx.HTTPError, OSError) as e:
        error = f"{type(e).__name__}: {e}"[:300]

    retry = not ok and not no_retry and attempt < MAX_ATTEMPTS
    wait = BACKOFF_S[attempt - 1] if retry else None
    async with SessionLocal() as session:
        session.add(WebhookDelivery(
            job_id=jid, event=event, version=result.get("version"), attempt=attempt, url=url,
            status_code=status_code, ok=ok, error=error,
            next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=wait) if wait else None,
        ))
        await session.commit()
    if retry:
        await schedule_webhook(jid, event, attempt + 1, defer_s=wait)
    elif not ok:
        log.warning("webhook for %s gave up after %d attempts: %s", job_id, attempt, error)
    return ok
