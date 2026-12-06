"""Worker for API jobs (Change 1): its own queue, so console testing never takes API slots."""

from arq.connections import RedisSettings

from app.config import settings
from app.pipeline.auto import api_approve, api_pipeline
from app.v1.service import API_QUEUE


class WorkerSettings:
    queue_name = API_QUEUE
    functions = [api_pipeline, api_approve]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = settings.max_concurrent_jobs  # voiceovers running at once; the rest wait ("Queued — position N")
    job_timeout = 3600
    max_tries = 1
    health_check_interval = 10
