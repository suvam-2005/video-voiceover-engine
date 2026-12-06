"""API keys (X-API-Key), signed download links, webhook signatures."""

import hashlib
import hmac
import time
from urllib.parse import urlencode

from fastapi import Security
from fastapi.security import APIKeyHeader

from app.config import settings
from app.v1.errors import V1Error


def caller_for_key(key: str | None) -> str | None:
    """API key → caller name (from API_KEYS), or None."""
    if not key:
        return None
    for known, name in settings.api_key_map().items():
        if hmac.compare_digest(known, key):
            return name
    return None


# A security scheme (not a plain header) so Swagger at /docs shows an "Authorize" box for the key.
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False,
                              description="Your API key (one of the keys in API_KEYS on the server).")


async def require_api_key(x_api_key: str | None = Security(api_key_header)) -> str:
    caller = caller_for_key(x_api_key)
    if caller is None:
        raise V1Error(401, "unauthorized", "Missing or wrong API key. Send it in the X-API-Key header.")
    return caller


# --- signed download links -------------------------------------------------------------

def _secret(value: str, what: str) -> bytes:
    if not value:
        raise RuntimeError(f"{what} is not set in .env")
    return value.encode()


def _file_sig(job_id: str, output_id: int, kind: str, exp: int) -> str:
    msg = f"{job_id}:{output_id}:{kind}:{exp}".encode()
    return hmac.new(_secret(settings.file_url_secret, "FILE_URL_SECRET"), msg, hashlib.sha256).hexdigest()


def signed_file_url(job_id: str, output_id: int, kind: str, now: float | None = None) -> tuple[str, int]:
    """Time-limited link to an output file (kind: video | audio | script). Returns (url, expires_unix)."""
    exp = int((now or time.time()) + settings.download_url_ttl_hours * 3600)
    query = urlencode({"exp": exp, "sig": _file_sig(job_id, output_id, kind, exp)})
    return f"{settings.public_base_url.rstrip('/')}/v1/files/{job_id}/{output_id}/{kind}?{query}", exp


def signed_preview_url(job_id: str, voicing_id: int, now: float | None = None) -> tuple[str, int]:
    """Preview mode: time-limited link to the previewed audio (voice + music for reels). Signed as kind
    "preview" so it can never open a finished-output file, and vice versa."""
    exp = int((now or time.time()) + settings.download_url_ttl_hours * 3600)
    query = urlencode({"exp": exp, "sig": _file_sig(job_id, voicing_id, "preview", exp)})
    return f"{settings.public_base_url.rstrip('/')}/v1/previews/{job_id}/{voicing_id}/audio?{query}", exp


def verify_file_sig(job_id: str, output_id: int, kind: str, exp: int, sig: str, now: float | None = None) -> bool:
    if exp < (now or time.time()):
        return False
    return hmac.compare_digest(_file_sig(job_id, output_id, kind, exp), sig or "")


# --- webhooks ------------------------------------------------------------------------

def webhook_signature(body: bytes, timestamp: int | None = None) -> str:
    """'t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<body>">' with WEBHOOK_SECRET."""
    t = int(timestamp if timestamp is not None else time.time())
    mac = hmac.new(_secret(settings.webhook_secret, "WEBHOOK_SECRET"), f"{t}.".encode() + body, hashlib.sha256)
    return f"t={t},v1={mac.hexdigest()}"
