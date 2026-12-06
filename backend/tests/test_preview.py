"""Preview mode: stop at preview_ready with script + audio, then approve (→ final video) or regenerate
(→ a new preview). Fake Qwen and fake voice: no AI spend."""

import json
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import delete, select

from app.ai.openrouter import ChatResult
from app.config import settings
from app.db import SessionLocal
from app.models import Job, JobState, Output, Upload
from app.pipeline import auto
from app.v1 import service, socket as vsocket, tool_defs
from app.v1.results import build_result
from tests.test_api_v1 import KEY, SCRIPT, FakeQueue, api_settings, body, client, purge, run, v  # noqa: F401

H = {"X-API-Key": KEY}


def test_mode_is_optional_final_by_default_and_checked():
    req, errors = v(body())
    assert not errors and req.mode == "final"
    req, _ = v(body(mode=None))
    assert req.mode == "final"
    req, _ = v(body(mode="preview"))
    assert req.mode == "preview"
    _, errors = v(body(mode="draft"))
    assert errors["mode"] == "Must be one of: final, preview."


def test_tool_definitions_have_mode_and_approve():
    names = [t["function"]["name"] for t in tool_defs.openai_tools()]
    assert "approve_voiceover" in names
    assert tool_defs.request_schema()["properties"]["mode"]["enum"] == ["final", "preview"]
    regen = next(t for t in tool_defs.openai_tools() if t["function"]["name"] == "regenerate_voiceover")
    assert "preview_ready" in regen["function"]["description"]


# --- end to end ---------------------------------------------------------------------------

SCRIPT_V2 = json.loads(json.dumps(SCRIPT))
SCRIPT_V2["segments"][0].update(text="Weekends begin by the rooftop pool.", spoken="Weekends begin by the rooftop pool.")


def _fakes(monkeypatch):
    from app.ai import json_call
    real_call_json = json_call.call_json
    script_calls = []

    async def fake_chat(messages, *, schema_name=None, **kw):
        if schema_name == "script":
            script_calls.append(1)
        content = {
            "scenes": {"scenes": [{"start": 0, "end": 10, "label": "colour bars", "what_is_shown": "Colour bars."}]},
            "script": SCRIPT if len(script_calls) <= 1 else SCRIPT_V2,
            "rewrite": {"text": "A rooftop pool.", "spoken": "A rooftop pool.", "spoken_roman": None, "note": None},
            "fact_audit": {"claims": []},
        }[schema_name]
        return ChatResult(content=json.dumps(content), model="fake", cost_usd=0.0)

    async def call_json_fake(*a, **kw):
        kw["chat_fn"] = fake_chat
        return await real_call_json(*a, **kw)
    for mod in ("app.pipeline.generate", "app.pipeline.rewrite", "app.pipeline.quality"):
        monkeypatch.setattr(f"{mod}.call_json", call_json_fake)
    monkeypatch.setattr(settings, "tts_model", "fake")


def _video(tmp_path) -> Path:
    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=25:duration=10", "-f", "lavfi", "-i", "sine=frequency=1000:duration=10",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
    return src


async def _result(jid: str) -> tuple[Job, dict]:
    async with SessionLocal() as s:
        job = await s.get(Job, uuid.UUID(jid))
        return job, await build_result(s, job)


async def _final_events(pubsub) -> list[str]:
    got = []
    for _ in range(10):
        msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.3)
        if msg:
            got.append(json.loads(msg["data"])["event"])
    return got


def test_preview_then_regenerate_then_approve(monkeypatch, tmp_path):
    _fakes(monkeypatch)
    hooks = []

    async def fake_schedule(job_id, event, *a, **k):
        hooks.append(event)
    monkeypatch.setattr(auto, "schedule_webhook", fake_schedule)
    src = _video(tmp_path)

    async def go():
        up_dir = Path(settings.storage_dir) / "uploads" / "upl_preview"
        up_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, up_dir / "video")
        async with SessionLocal() as s:
            s.add(Upload(id="upl_preview", api_client="tester", path=str(up_dir / "video"),
                         size_bytes=src.stat().st_size, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            await s.commit()
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        pubsub = redis.pubsub()
        try:
            _, created = await service.create(
                body(video_url=None, upload_id="upl_preview", client_reference="t-preview", voice="Puck",
                     style="synced", mode="preview"), "tester", redis, FakeQueue())
            jid = created["id"]
            await pubsub.subscribe(service.result_channel(jid))

            # 1. It stops at the preview: script + audio, no video yet.
            await auto.api_pipeline({"redis": redis}, jid, 1, None)
            job, result = await _result(jid)
            assert job.state == JobState.PREVIEW_READY, (job.error_code, job.error)
            assert result["status"] == "preview_ready" and result["mode"] == "preview" and result["files"] is None
            assert result["preview"]["version"] == 1 and "/v1/previews/" in result["preview"]["audio_url"]
            assert result["script"]["lines"][0]["text"] == "Your first home is here."
            assert result["summary"]["voice"] == "Puck"
            async with SessionLocal() as s:
                assert (await s.scalar(select(Output).where(Output.job_id == job.id))) is None
            assert hooks == ["voiceover.preview_ready"]
            assert await _final_events(pubsub) == ["preview_ready"]

            async with await client() as c:
                # The signed preview link plays the audio; tampered → 403.
                path = result["preview"]["audio_url"].replace("http://testserver", "")
                r = await c.get(path)
                assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content
                assert (await c.get(path.replace("sig=", "sig=x"))).status_code == 403
                # A preview signature never opens a finished-output file.
                assert (await c.get(path.replace("/v1/previews/", "/v1/files/"))).status_code == 403

                # 2. Regenerate from the preview → queued for version 2.
                r = await c.post(f"/v1/voiceovers/{jid}/regenerate", json={}, headers=H)
                assert r.status_code == 202 and r.json()["version"] == 2
                (args, kw) = c._transport.app.state.arq.jobs[-1]
                assert args[:2] == ("api_pipeline", jid) and args[2] == 2
            await auto.api_pipeline({"redis": redis}, jid, 2, {"from_version": 1, "instruction": None})
            job, result = await _result(jid)
            assert job.state == JobState.PREVIEW_READY, (job.error_code, job.error)
            assert result["preview"]["version"] == 2 and result["version"] == 2
            assert result["script"]["lines"][0]["text"] == "Weekends begin by the rooftop pool."
            assert hooks == ["voiceover.preview_ready"] * 2

            async with await client() as c:
                # 3. Approve → queued for the merge.
                r = await c.post(f"/v1/voiceovers/{jid}/approve", content=b"{nope", headers=H)
                assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_json"
                r = await c.post(f"/v1/voiceovers/{jid}/approve", headers=H)
                assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["version"] == 2
                (args, kw) = c._transport.app.state.arq.jobs[-1]
                assert args == ("api_approve", jid) and kw["_queue_name"] == "arq:api"
                again = await c.post(f"/v1/voiceovers/{jid}/approve", headers=H)
                assert again.status_code == 409 and again.json()["error"]["code"] == "not_in_preview"
            await auto.api_approve({"redis": redis}, jid)
            job, result = await _result(jid)
            assert job.state == JobState.DONE, (job.error_code, job.error)
            assert result["status"] == "done" and result["preview"] is None and result["version"] == 2
            assert result["files"]["file_name"].endswith("_v2")
            assert hooks == ["voiceover.preview_ready", "voiceover.preview_ready", "voiceover.done"]
            async with SessionLocal() as s:
                out = await s.scalar(select(Output).where(Output.job_id == job.id))
            assert out.version == 2 and out.voicing_id == job.chosen_voicing_id and Path(out.path).exists()
        finally:
            await pubsub.aclose()
            await redis.aclose()
            await purge()
            shutil.rmtree(up_dir, ignore_errors=True)
            async with SessionLocal() as s:
                await s.execute(delete(Upload).where(Upload.id == "upl_preview"))
                await s.commit()
    run(go())


async def _job_in(state: str, ref: str) -> str:
    """A queued API job moved straight to `state` (no pipeline run)."""
    async with await client() as c:
        jid = (await c.post("/v1/voiceovers", json=body(client_reference=ref, mode="preview"), headers=H)).json()["id"]
    async with SessionLocal() as s:
        job = await s.get(Job, uuid.UUID(jid))
        job.state, job.queue_position = state, None
        await s.commit()
    return jid


def test_approve_only_from_preview_and_cancel_at_preview(monkeypatch):
    sent = []

    async def fake_schedule(job_id, event, *a, **k):
        sent.append(event)
    from app.v1 import webhooks
    monkeypatch.setattr(webhooks, "schedule_webhook", fake_schedule)

    async def go():
        try:
            jid = await _job_in(JobState.QUEUED, "t-pv-a")
            async with await client() as c:
                r = await c.post(f"/v1/voiceovers/{jid}/approve", headers=H)
                assert r.status_code == 409 and r.json()["error"]["code"] == "not_in_preview"
            jid = await _job_in(JobState.PREVIEW_READY, "t-pv-b")
            async with await client() as c:
                r = await c.post(f"/v1/voiceovers/{jid}/approve", headers=H)
                assert r.status_code == 409  # no previewed voicing recorded
                r = await c.post(f"/v1/voiceovers/{jid}/cancel", headers=H)
                assert r.json()["status"] == "cancelled" and r.json()["error"]["message"] == "Cancelled at the preview."
            assert sent == ["voiceover.failed"]
        finally:
            await purge()
    run(go())


def test_previews_do_not_take_a_running_slot():
    async def go():
        try:
            before = (await service.queue_counts())["running"]
            await _job_in(JobState.PREVIEW_READY, "t-pv-slot")
            assert (await service.queue_counts())["running"] == before
            await _job_in(JobState.GENERATING, "t-pv-slot2")
            assert (await service.queue_counts())["running"] == before + 1
        finally:
            await purge()
    run(go())


def test_socket_bridge_sends_preview_ready(monkeypatch):
    emitted = []

    async def fake_emit(event, data, **kw):
        emitted.append((event, data["status"]))
    monkeypatch.setattr(vsocket.sio, "emit", fake_emit)

    async def go():
        try:
            jid = await _job_in(JobState.PREVIEW_READY, "t-pv-sock")
            vsocket._job_cache.clear()
            await vsocket._handle(f"vo:{jid}", json.dumps({"event": "preview_ready", "id": jid}))
            assert emitted == [("voiceover:preview_ready", "preview_ready")]
        finally:
            await purge()
    run(go())
