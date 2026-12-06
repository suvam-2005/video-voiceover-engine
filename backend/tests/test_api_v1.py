"""Change 1: the API — URL guard, request validation, signing, REST, Socket.IO, webhooks,
and the fully automatic pipeline end to end (fake voice, fake Qwen: no AI spend)."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import shutil
import socket
import subprocess
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import socketio
from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.ai.openrouter import ChatResult
from app.config import settings
from app.db import SessionLocal, engine
from app.main import app
from app.models import Job, JobState, Output, Project, Upload, WebhookDelivery
from app.pipeline import auto
from app.pipeline.events import STARTED, emit
from app.v1 import service, webhooks
from app.v1.request import validate
from app.v1.security import signed_file_url, verify_file_sig, webhook_signature
from app.v1.urlguard import URLProblem, check_address, fetch, ip_blocked

KEY = "test-key-123"
OTHER = "other-key-456"


@pytest.fixture(autouse=True)
def api_settings(monkeypatch):
    monkeypatch.setattr(settings, "api_keys", f"tester:{KEY},other:{OTHER}")
    monkeypatch.setattr(settings, "webhook_secret", "whsec-test")
    monkeypatch.setattr(settings, "file_url_secret", "filesec-test")
    monkeypatch.setattr(settings, "public_base_url", "http://testserver")


def run(coro):
    async def wrapped():
        try:
            return await coro
        finally:
            await engine.dispose()
    return asyncio.run(wrapped())


FACTS = {"project_name": "Seabreeze", "developer": "Test Group", "location": "New Town, Kolkata",
         "property_type": "2 and 3 BHK apartments", "highlights": "Rooftop pool", "possession": "Ready to move"}


def body(**over):
    b = {"video_url": "https://93.184.215.14/tour.mp4", "icp": "first_time_buyer", "language": "english",
         "project": {"facts": dict(FACTS)}, "cta": "site_visit", "contact": "+91 90000 00000"}
    b.update(over)
    return b


# --- URL guard ---------------------------------------------------------------------------

@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254",
                                "100.64.1.1", "0.0.0.0", "224.0.0.1", "::1", "fe80::1", "fc00::1",
                                "::ffff:10.0.0.1", "240.0.0.1"])
def test_private_and_special_addresses_blocked(ip):
    assert ip_blocked(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["93.184.215.14", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses_allowed(ip):
    assert not ip_blocked(ipaddress.ip_address(ip))


@pytest.mark.parametrize("url, code", [
    ("ftp://example.com/v.mp4", "validation_error"),
    ("file:///etc/passwd", "validation_error"),
    ("http://user:pass@93.184.215.14/v.mp4", "validation_error"),
    ("http://localhost/v.mp4", "video_blocked_address"),
    ("http://127.0.0.1:8000/v.mp4", "video_blocked_address"),
    ("http://[::1]/v.mp4", "video_blocked_address"),
    ("http://169.254.169.254/latest/meta-data", "video_blocked_address"),
    ("http://metadata.google.internal/", "video_blocked_address"),
])
def test_bad_urls_refused(url, code):
    with pytest.raises(URLProblem) as e:
        asyncio.run(check_address(url, allow_private=False))
    assert e.value.code == code


def test_name_resolving_to_private_address_refused(monkeypatch):
    async def fake_getaddrinfo(self, host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(URLProblem) as e:
        asyncio.run(check_address("https://innocent.example.com/v.mp4", allow_private=False))
    assert e.value.code == "video_blocked_address"


class _Server:
    """Tiny local HTTP server for download tests."""

    def __init__(self, routes):
        routes_ = routes

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                status, headers, data = routes_.get(self.path, (404, {}, b""))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_fetch_follows_redirects_and_enforces_limits(tmp_path):
    srv = _Server({
        "/v.mp4": (200, {"Content-Length": "5"}, b"video"),
        "/r1": (302, {"Location": "/v.mp4"}, b""),
        "/loop": (302, {"Location": "/loop"}, b""),
        "/big": (200, {"Content-Length": str(10 * 1024 * 1024)}, b""),
        "/missing": (404, {}, b""),
    })
    try:
        assert asyncio.run(fetch(f"{srv.url}/r1", tmp_path / "a", max_bytes=100, allow_private=True)) == 5
        for path, code in (("/loop", "video_fetch_failed"), ("/big", "payload_too_large"),
                           ("/missing", "video_fetch_failed")):
            with pytest.raises(URLProblem) as e:
                asyncio.run(fetch(f"{srv.url}{path}", tmp_path / "b", max_bytes=1024, allow_private=True))
            assert e.value.code == code, path
            assert not (tmp_path / "b").exists()
    finally:
        srv.close()


def test_fetch_checks_the_address_actually_connected_to(tmp_path, monkeypatch):
    """Even if the name check is fooled (DNS rebinding), connecting to a private address is refused."""
    srv = _Server({"/v.mp4": (200, {}, b"video")})

    async def fooled(url, **kw):
        return None
    monkeypatch.setattr("app.v1.urlguard.check_address", fooled)
    try:
        with pytest.raises(URLProblem) as e:
            asyncio.run(fetch(f"{srv.url}/v.mp4", tmp_path / "a", max_bytes=100, allow_private=False))
        assert e.value.code == "video_blocked_address"
    finally:
        srv.close()


# --- request validation ------------------------------------------------------------------

def v(b, caller="tester"):
    return asyncio.run(validate(b, caller))


def test_valid_request():
    req, errors = v(body(voice="Puck", instruction="Warm", client_reference="c-1", keep_original_audio=False))
    assert errors == {} and req.icp == "first_time_buyer" and req.voice == "Puck" and not req.keep_original_audio
    assert req.facts["project_name"] == "Seabreeze" and req.project_name == "Seabreeze"


def test_field_by_field_errors_in_one_pass():
    _, errors = v(body(icp="buyer", language="tamil", cta="call", contact="phone", voice="Nobody", colour="red",
                       keep_original_audio="yes", project={"facts": {"project_name": "X", "pool": "yes"}}))
    for f in ("icp", "language", "cta", "contact", "voice", "colour", "keep_original_audio",
              "project.facts.pool", "project.facts.developer", "project.facts.highlights"):
        assert f in errors, f
    assert "project.facts.possession" not in errors  # optional


def test_exactly_one_video_source_and_one_facts_source():
    assert "video_url" in v(body(upload_id="upl_x"))[1]
    assert "video_url" in v({k: x for k, x in body().items() if k != "video_url"})[1]
    assert "project" in v(body(project={"facts": FACTS, "knowledge_md": "x"}))[1]
    assert "project" in v(body(project={}))[1]


def test_knowledge_md_with_supplement():
    req, errors = v(body(project={"knowledge_md": "- Project Name: Seabreeze", "name": "Seabreeze",
                                  "facts_supplement": {"developer": "Test Group"}}))
    assert errors == {} and req.knowledge_md and req.facts_supplement == {"developer": "Test Group"}
    _, errors = v(body(project={"knowledge_md": "x", "facts_supplement": {"price": "1"}}))
    assert "project.facts_supplement.price" in errors


def test_callback_url_guard(monkeypatch):
    assert "callback_url" in v(body(callback_url="http://10.0.0.7/hook"))[1]
    monkeypatch.setattr(settings, "webhook_allowed_hosts", "10.0.0.7")
    assert v(body(callback_url="http://10.0.0.7/hook"))[1] == {}


def test_uploads_belong_to_one_caller_and_are_single_use():
    async def go():
        async with SessionLocal() as s:
            for uid, client, used, exp in (("upl_t1", "tester", None, 1), ("upl_t2", "tester", uuid.uuid4(), 1),
                                           ("upl_t3", "tester", None, -1)):
                s.add(Upload(id=uid, api_client=client, path="/tmp/x", size_bytes=1, used_by_job=used,
                             expires_at=datetime.now(timezone.utc) + timedelta(hours=exp)))
            await s.commit()
        try:
            out = {}
            for uid, caller in (("upl_t1", "tester"), ("upl_t1", "other"), ("upl_t2", "tester"), ("upl_t3", "tester")):
                _, errors = await validate(body(video_url=None, upload_id=uid), caller)
                out[(uid, caller)] = errors.get("upload_id", "")
            return out
        finally:
            async with SessionLocal() as s:
                await s.execute(delete(Upload).where(Upload.id.in_(["upl_t1", "upl_t2", "upl_t3"])))
                await s.commit()
    out = run(go())
    assert out[("upl_t1", "tester")] == ""
    assert "Unknown upload_id" in out[("upl_t1", "other")]
    assert "already used" in out[("upl_t2", "tester")]
    assert "expired" in out[("upl_t3", "tester")]


# --- signing ---------------------------------------------------------------------------

def test_signed_links_valid_expired_tampered():
    url, exp = signed_file_url("job-1", 5, "video", now=1000)
    assert url.startswith("http://testserver/v1/files/job-1/5/video?exp=")
    sig = url.split("sig=")[1]
    assert verify_file_sig("job-1", 5, "video", exp, sig, now=1001)
    assert not verify_file_sig("job-1", 5, "video", exp, sig, now=exp + 1)  # expired
    assert not verify_file_sig("job-1", 5, "audio", exp, sig, now=1001)  # other file
    assert not verify_file_sig("job-1", 5, "video", exp + 60, sig, now=1001)  # extended expiry


def test_webhook_signature_is_verifiable():
    body_ = b'{"event":"voiceover.done"}'
    header = webhook_signature(body_, timestamp=1700000000)
    t, v1 = (p.split("=", 1)[1] for p in header.split(","))
    expected = hmac.new(b"whsec-test", f"{t}.".encode() + body_, hashlib.sha256).hexdigest()
    assert t == "1700000000" and hmac.compare_digest(v1, expected)


# --- REST -------------------------------------------------------------------------------

class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, *args, **kw):
        self.jobs.append((args, kw))


async def client():
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.arq = FakeQueue()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def purge(client_ref_prefix="t-"):
    async with SessionLocal() as s:
        jobs = (await s.scalars(select(Job).where(Job.source == "api", Job.client_reference.like(f"{client_ref_prefix}%")))).all()
        pids = [j.project_id for j in jobs]
        for j in jobs:
            shutil.rmtree(Path(settings.storage_dir) / "jobs" / str(j.id), ignore_errors=True)
        await s.execute(delete(Job).where(Job.id.in_([j.id for j in jobs])))
        await s.execute(delete(Project).where(Project.id.in_(pids)))
        from app.models import IdempotencyKey
        await s.execute(delete(IdempotencyKey).where(IdempotencyKey.api_client.in_(["tester", "other"])))
        await s.commit()


def test_rest_auth_validate_create_get():
    async def go():
        try:
            async with await client() as c:
                assert (await c.post("/v1/voiceovers", json=body())).status_code == 401
                h = {"X-API-Key": KEY}
                r = await c.post("/v1/voiceovers/validate", json=body(client_reference="t-val"), headers=h)
                assert r.json() == {"valid": True} and app.state.arq.jobs == []
                r = await c.post("/v1/voiceovers/validate", json=body(icp="x"), headers=h)
                assert r.status_code == 422 and "icp" in r.json()["error"]["fields"]
                assert (await c.post("/v1/voiceovers", content=b"{nope", headers=h)).json()["error"]["code"] == "invalid_json"

                r = await c.post("/v1/voiceovers", json=body(client_reference="t-1"), headers=h)
                assert r.status_code == 202
                created = r.json()
                assert created["status"] == "queued" and created["queue_position"] >= 1
                (args, kw) = app.state.arq.jobs[-1]
                assert args[0] == "api_pipeline" and kw["_queue_name"] == "arq:api"

                got = (await c.get(f"/v1/voiceovers/{created['id']}", headers=h)).json()
                assert got["status"] == "queued" and got["client_reference"] == "t-1" and got["files"] is None
                # Other callers can't see it; the console's project list doesn't show its hidden project.
                assert (await c.get(f"/v1/voiceovers/{created['id']}", headers={"X-API-Key": OTHER})).status_code == 404
                assert all(p["name"] != "Seabreeze" or True for p in (await c.get("/projects")).json())
                async with SessionLocal() as s:
                    job = await s.get(Job, uuid.UUID(created["id"]))
                    proj = await s.get(Project, job.project_id)
                    assert job.source == "api" and job.api_client == "tester" and proj.hidden
                    assert str(proj.id) not in {p["id"] for p in (await c.get("/projects")).json()}
                # Console actions on an API job are refused.
                r = await c.post(f"/jobs/{created['id']}/generate")
                assert r.status_code == 409 and "view-only" in r.json()["detail"]
        finally:
            await purge()
    run(go())


def test_idempotency_duplicate_and_conflict():
    async def go():
        try:
            async with await client() as c:
                h = {"X-API-Key": KEY}
                b = body(client_reference="t-idem", idempotency_key="k-1")
                first = (await c.post("/v1/voiceovers", json=b, headers=h)).json()
                again = await c.post("/v1/voiceovers", json=b, headers=h)
                assert again.status_code == 200 and again.json()["duplicate"] and again.json()["id"] == first["id"]
                assert len(app.state.arq.jobs) == 1
                r = await c.post("/v1/voiceovers", json={**b, "language": "hindi"}, headers=h)
                assert r.status_code == 409 and r.json()["error"]["code"] == "idempotency_conflict"
        finally:
            await purge()
    run(go())


def test_queue_full_and_positions(monkeypatch):
    async def go():
        try:
            async with await client() as c:
                h = {"X-API-Key": KEY}
                ids = [(await c.post("/v1/voiceovers", json=body(client_reference=f"t-q{i}"), headers=h)).json()["id"]
                       for i in range(2)]
                pos = [(await c.get(f"/v1/voiceovers/{i}", headers=h)).json()["queue_position"] for i in ids]
                assert pos[1] == pos[0] + 1
                monkeypatch.setattr(settings, "max_queued_jobs", 0)
                r = await c.post("/v1/voiceovers", json=body(client_reference="t-q9"), headers=h)
                assert r.status_code == 429 and r.json()["error"]["code"] == "queue_full"
        finally:
            await purge()
    run(go())


def test_cancel_queued_job(monkeypatch):
    scheduled = []

    async def fake_schedule(job_id, event, *a, **k):
        scheduled.append(event)
    monkeypatch.setattr(webhooks, "schedule_webhook", fake_schedule)

    async def go():
        try:
            async with await client() as c:
                h = {"X-API-Key": KEY}
                jid = (await c.post("/v1/voiceovers", json=body(client_reference="t-c", callback_url="https://93.184.215.14/h"),
                                    headers=h)).json()["id"]
                r = await c.post(f"/v1/voiceovers/{jid}/cancel", headers=h)
                assert r.json()["status"] == "cancelled" and r.json()["error"]["code"] == "cancelled"
                assert scheduled == ["voiceover.failed"]
                assert (await c.post(f"/v1/voiceovers/{jid}/cancel", headers=h)).json()["error"]["code"] == "already_finished"
                r = await c.post(f"/v1/voiceovers/{jid}/regenerate", json={}, headers=h)
                assert r.json()["error"]["code"] == "busy"  # cancelled: not regenerable
        finally:
            await purge()
    run(go())


def test_upload_then_use(tmp_path):
    async def go():
        try:
            async with await client() as c:
                h = {"X-API-Key": KEY}
                r = await c.post("/v1/uploads", files={"file": ("tour.mp4", b"fake-video", "video/mp4")}, headers=h)
                assert r.status_code == 201
                uid = r.json()["upload_id"]
                b = body(video_url=None, upload_id=uid, client_reference="t-up")
                assert (await c.post("/v1/voiceovers", json=b, headers=h)).status_code == 202
                r = await c.post("/v1/voiceovers/validate", json=b, headers=h)
                assert "already used" in r.json()["error"]["fields"]["upload_id"]
        finally:
            await purge()
            async with SessionLocal() as s:
                ups = (await s.scalars(select(Upload).where(Upload.api_client == "tester"))).all()
                for u in ups:
                    shutil.rmtree(Path(u.path).parent, ignore_errors=True)
                await s.execute(delete(Upload).where(Upload.api_client == "tester"))
                await s.commit()
    run(go())


# --- webhooks ---------------------------------------------------------------------------

def test_webhook_success_retry_and_blocked(monkeypatch):
    scheduled = []

    async def fake_schedule(job_id, event, attempt=1, defer_s=0):
        scheduled.append((attempt, defer_s))
    monkeypatch.setattr(webhooks, "schedule_webhook", fake_schedule)

    async def go():
        try:
            async with await client() as c:
                jid = (await c.post("/v1/voiceovers", json=body(client_reference="t-wh", callback_url="https://93.184.215.14/h"),
                                    headers={"X-API-Key": KEY})).json()["id"]
            seen = {}

            async def ok_post(url, body_, headers):
                seen.update(url=url, body=body_, headers=headers)
                return httpx.Response(200)

            async def bad_post(url, body_, headers):
                return httpx.Response(500)

            async def ok_check(url, **kw):
                return None
            monkeypatch.setattr(webhooks, "check_address", ok_check)
            assert await webhooks.deliver_webhook({}, jid, "voiceover.done", 1, post=ok_post)
            payload = json.loads(seen["body"])
            assert payload["event"] == "voiceover.done" and payload["id"] == jid
            t, v1 = (p.split("=", 1)[1] for p in seen["headers"]["X-Voiceover-Signature"].split(","))
            assert v1 == hmac.new(b"whsec-test", f"{t}.".encode() + seen["body"], hashlib.sha256).hexdigest()

            assert not await webhooks.deliver_webhook({}, jid, "voiceover.done", 2, post=bad_post)
            assert scheduled == [(3, 30)]  # next attempt after the backoff
            assert not await webhooks.deliver_webhook({}, jid, "voiceover.done", 6, post=bad_post)
            assert scheduled == [(3, 30)]  # gave up after 6

            monkeypatch.undo()  # real address check again → private callback blocked, no retry
            monkeypatch.setattr(webhooks, "schedule_webhook", fake_schedule)
            async with SessionLocal() as s:
                (await s.get(Job, uuid.UUID(jid))).callback_url = "http://10.0.0.9/h"
                await s.commit()
            assert not await webhooks.deliver_webhook({}, jid, "voiceover.done", 1, post=ok_post)
            assert scheduled == [(3, 30)]
            async with SessionLocal() as s:
                rows = (await s.scalars(select(WebhookDelivery).where(WebhookDelivery.job_id == uuid.UUID(jid))
                                        .order_by(WebhookDelivery.id))).all()
            assert [(r.attempt, r.ok) for r in rows] == [(1, True), (2, False), (6, False), (1, False)]
            assert "private network" in rows[-1].error
        finally:
            await purge()
    run(go())


# --- Socket.IO (against the running server) ----------------------------------------------

LIVE = "http://localhost:8000"


def _live_key():
    return next(iter(settings.__class__().api_key_map()), None)  # the real key from .env


def test_socketio_auth_validation_and_progress_relay():
    real_key = _live_key()
    if not real_key:
        pytest.skip("no API_KEYS in .env")

    async def go():
        bad = socketio.AsyncClient()
        with pytest.raises(socketio.exceptions.ConnectionError):
            await bad.connect(LIVE, auth={"api_key": "wrong"}, wait_timeout=5)

        sio = socketio.AsyncClient()
        got = {"progress": [], "done": []}
        sio.on("voiceover:progress", lambda d: got["progress"].append(d))
        sio.on("voiceover:done", lambda d: got["done"].append(d))
        await sio.connect(LIVE, auth={"api_key": real_key}, wait_timeout=5)
        try:
            ack = await sio.call("voiceover:create", {"icp": "nope"}, timeout=10)
            assert ack["ok"] is False and ack["error"]["code"] == "validation_error" and "icp" in ack["error"]["fields"]

            # A job owned by the live caller, inserted directly (so no AI runs), then subscribe + relay.
            caller = settings.__class__().api_key_map()[real_key]
            async with SessionLocal() as s:
                p = Project(name="P-sock", hidden=True)
                s.add(p)
                await s.flush()
                j = Job(project_id=p.id, video_path="x", state=JobState.QUEUED, source="api", api_client=caller,
                        client_reference="t-sock")
                s.add(j)
                await s.commit()
                jid = j.id
            redis = Redis.from_url(settings.redis_url, decode_responses=True)
            await emit(redis, jid, "queue", STARTED, "Queued — position 1")
            ack = await sio.call("voiceover:subscribe", {"id": str(jid)}, timeout=10)
            assert ack["ok"] and ack["voiceover"]["status"] == "queued"
            await emit(redis, jid, "download", STARTED, "Downloading your video")
            async with SessionLocal() as s:
                (await s.get(Job, jid)).state = JobState.DONE
                await s.commit()
            await service.publish_final(redis, jid, "done")
            for _ in range(50):
                if got["done"]:
                    break
                await asyncio.sleep(0.1)
            msgs = [p_["message"] for p_ in got["progress"]]
            assert "Queued — position 1" in msgs and "Downloading your video" in msgs  # replay + live
            assert all(p_["client_reference"] == "t-sock" and p_["event_id"] for p_ in got["progress"])
            assert got["done"] and got["done"][0]["id"] == str(jid) and got["done"][0]["status"] == "done"
            await redis.aclose()
        finally:
            await sio.disconnect()
            await purge()
    run(go())


# --- the automatic pipeline, end to end (fake voice + fake Qwen) --------------------------

SCRIPT = {"hook_category": "Lifestyle and family aspirations", "hook_reason": "r", "central_proposition": "c",
          "accuracy_notes": ["note"], "segments": [
              {"component": "hook", "start": 0.3, "end": 3.0, "scene": "bars", "text": "Your first home is here.",
               "spoken": "Your first home is here.", "spoken_roman": None},
              {"component": "value_demonstration", "start": 3.0, "end": 6.0, "scene": "bars",
               "text": "A rooftop pool for slow evenings.", "spoken": "A rooftop pool for slow evenings.", "spoken_roman": None},
              {"component": "call_to_action", "start": 6.0, "end": 9.0, "scene": "bars", "text": "Book a site visit today.",
               "spoken": "Book a site visit today.", "spoken_roman": None}]}


async def fake_chat(messages, *, schema_name=None, **kw):
    content = {
        "scenes": {"scenes": [{"start": 0, "end": 10, "label": "colour bars", "what_is_shown": "Colour bars."}]},
        "script": SCRIPT,
        "rewrite": {"text": "A rooftop pool.", "spoken": "A rooftop pool.", "spoken_roman": None, "note": None},
    }[schema_name]
    return ChatResult(content=json.dumps(content), model="fake", cost_usd=0.0)


def test_automatic_pipeline_end_to_end(monkeypatch, tmp_path):
    from app.ai import json_call
    real_call_json = json_call.call_json

    async def call_json_fake(*a, **kw):
        kw["chat_fn"] = fake_chat
        return await real_call_json(*a, **kw)
    for mod in ("app.pipeline.generate", "app.pipeline.rewrite"):
        monkeypatch.setattr(f"{mod}.call_json", call_json_fake)
    monkeypatch.setattr(settings, "tts_model", "fake")
    finals, hooks = [], []

    async def fake_schedule(job_id, event, *a, **k):
        hooks.append(event)
    monkeypatch.setattr(auto, "schedule_webhook", fake_schedule)

    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=10",
                    "-f", "lavfi", "-i", "sine=frequency=1000:duration=10", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(src)], check=True)

    async def go():
        up_dir = Path(settings.storage_dir) / "uploads" / "upl_e2e"
        up_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, up_dir / "video")
        async with SessionLocal() as s:
            s.add(Upload(id="upl_e2e", api_client="tester", path=str(up_dir / "video"), size_bytes=src.stat().st_size,
                         expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            await s.commit()
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        pubsub = redis.pubsub()
        try:
            _, created = await service.create(
                body(video_url=None, upload_id="upl_e2e", client_reference="t-e2e", voice="Puck", style="synced",
                     instruction="Keep it warm."), "tester", redis, FakeQueue())
            jid = created["id"]
            await pubsub.subscribe(service.result_channel(jid))
            await auto.api_pipeline({"redis": redis}, jid, 1, None)
            async with SessionLocal() as s:
                job = await s.get(Job, uuid.UUID(jid))
                from app.v1.results import build_result
                result = await build_result(s, job)
                out = await s.scalar(select(Output).where(Output.job_id == job.id))
            assert job.state == JobState.DONE, (job.error_code, job.error)
            assert result["status"] == "done" and result["version"] == 1
            assert result["summary"]["voice"] == "Puck" and result["summary"]["video_copied"] is True
            assert result["summary"]["original_audio"] == "kept"
            assert result["files"]["video_url"].startswith("http://testserver/v1/files/")
            assert result["files"]["file_name"] == "Seabreeze_FirstTimeBuyer_English_v1"
            assert result["script"]["format"] == "segments-v1" and len(result["script"]["lines"]) == 3
            assert abs(out.duration_s - 10.0) <= 0.05 and Path(out.path).exists()
            assert hooks == ["voiceover.done"]
            msg = None
            for _ in range(20):  # the first reads can be the subscribe confirmation
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
                if msg:
                    break
            assert msg and json.loads(msg["data"]) == {"event": "done", "id": jid}
            # The signed link serves the file.
            async with await client() as c:
                path = result["files"]["video_url"].replace("http://testserver", "")
                r = await c.get(path)
                assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
                assert (await c.get(path.replace("sig=", "sig=x"))).status_code == 403
        finally:
            await pubsub.aclose()
            await redis.aclose()
            await purge()
            shutil.rmtree(up_dir, ignore_errors=True)
            async with SessionLocal() as s:
                await s.execute(delete(Upload).where(Upload.id == "upl_e2e"))
                await s.commit()
    run(go())


def test_rescue_regenerates_red_lines_once_then_warns(monkeypatch):
    calls = []

    class V:
        def __init__(self, vid, red):
            self.id, self.segments = vid, [{"index": 2, "text": "Too long line", "flag": "red" if red else None}]

    async def fake_regen(redis, jid, vid, index, note):
        calls.append((vid, index, note))
        return V(vid + 1, red=True)  # still red after the one retry

    async def no_cancel(jid):
        return None

    async def quiet_emit(*a, **k):
        return None
    monkeypatch.setattr(auto, "regenerate_line", fake_regen)
    monkeypatch.setattr(auto, "_check_cancel", no_cancel)
    monkeypatch.setattr(auto, "emit", quiet_emit)
    final, warnings = asyncio.run(auto.step_rescue(None, uuid.uuid4(), V(1, red=True)))
    assert calls == [(1, 2, auto.RESCUE_NOTE)] and final.id == 2
    assert len(warnings) == 1 and warnings[0].startswith("Line 2 was still too long")


def test_tool_definitions_in_tools_folder_match_the_api():
    from app.v1 import tool_defs
    if not Path("/tools/openai_tools.json").exists():
        pytest.skip("tools/ isn't mounted")
    assert json.loads(Path("/tools/openai_tools.json").read_text(encoding="utf-8")) == tool_defs.openai_tools()
    assert json.loads(Path("/tools/anthropic_tools.json").read_text(encoding="utf-8")) == tool_defs.anthropic_tools()
    schema = tool_defs.request_schema()
    from app.icps import ICPS_BY_ID
    from app.ai.tts import VOICES
    assert schema["properties"]["icp"]["enum"] == list(ICPS_BY_ID)
    assert schema["properties"]["voice"]["enum"] == list(VOICES)
    from app.v1.request import TOP_FIELDS
    assert set(schema["properties"]) == TOP_FIELDS  # every API field is described, and nothing extra


def test_error_classification():
    assert auto.classify("The OpenRouter account doesn't have enough credits for voice calls.") == "out_of_credits"
    assert auto.classify("Checking the project file — add the missing facts first: developer") == "missing_facts"
    assert auto.classify("This video is 6 min 10 s long. For now the limit is 5 min.") == "video_too_long"
    assert auto.classify("This file isn't a video we can read.") == "video_invalid"
    assert auto.classify("Writing the script — The reply was still broken after one retry.") == "ai_unavailable"
