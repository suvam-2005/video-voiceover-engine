"""Test client for the Video Voiceover API: send a real request end to end and watch it work.

  python voiceover_client.py --file tour.mp4 --facts facts.json --icp first_time_buyer --language hindi \
      --cta site_visit --contact "+91 90000 00000"
  python voiceover_client.py --file tour.mp4 --request ../examples/request_hinglish.json   # a ready request

With --request the JSON file is sent as it is; only the video (upload_id / video_url) and, with
--webhook-port, callback_url are filled in.

What it does:
  1. Uploads the video (--file) with POST /v1/uploads, or uses --url.
  2. Connects over Socket.IO and emits voiceover:create; prints every progress event as it arrives.
  3. Optionally runs a small webhook receiver (--webhook-port) and verifies the HMAC signature.
  With --preview (mode "preview"): on voiceover:preview_ready it prints the script, saves the preview
     MP3 and asks: [a]pprove, [r]egenerate (optional instruction) or [q]uit (the job keeps waiting).
  4. On voiceover:done, downloads the MP4, MP3 and TXT into --out and prints cost, warnings and notes.

Needs: pip install "python-socketio[asyncio_client]>=5.11" httpx   (inside the api container both are installed)
Settings: --key or VOICEOVER_API_KEY; --server or VOICEOVER_SERVER (default http://localhost:8000);
          WEBHOOK_SECRET (to verify webhooks).
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import httpx
import socketio


def parse_args():
    p = argparse.ArgumentParser(description="Send a voiceover request and watch it run.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="Local video file to upload first")
    src.add_argument("--url", help="Public http(s) URL of the video")
    facts = p.add_mutually_exclusive_group()
    facts.add_argument("--request", help="A whole request JSON file (e.g. examples/request_minimal.json)")
    facts.add_argument("--facts", help="JSON file with the project facts object")
    facts.add_argument("--md", help="video_generation.md file (knowledge_md)")
    p.add_argument("--icp")
    p.add_argument("--language", choices=["english", "hindi", "hinglish"])
    p.add_argument("--cta")
    p.add_argument("--contact")
    p.add_argument("--voice")
    p.add_argument("--pronunciation")
    p.add_argument("--instruction")
    p.add_argument("--remove-original-audio", action="store_true")
    p.add_argument("--reference", default=f"test-client-{int(time.time())}", help="client_reference")
    p.add_argument("--webhook-port", type=int, help="Run a webhook receiver on this port")
    p.add_argument("--webhook-host", default="localhost", help="Host name the server uses to reach the receiver")
    p.add_argument("--preview", action="store_true", help='mode "preview": listen first, then approve or regenerate')
    p.add_argument("--validate-only", action="store_true", help="Only call /v1/voiceovers/validate")
    p.add_argument("--out", default="voiceover_results", help="Folder for the downloaded files")
    p.add_argument("--server", default=os.environ.get("VOICEOVER_SERVER", "http://localhost:8000"))
    p.add_argument("--key", default=os.environ.get("VOICEOVER_API_KEY"))
    a = p.parse_args()
    if not a.key:
        sys.exit("Give the API key with --key or VOICEOVER_API_KEY.")
    if not a.request:
        missing = [f"--{k}" for k in ("icp", "language", "cta", "contact") if not getattr(a, k)]
        if not (a.facts or a.md):
            missing.insert(0, "--facts or --md")
        if missing:
            sys.exit(f"Give --request FILE, or all of: {', '.join(missing)}.")
    return a


def verify_signature(body: bytes, header: str, secret: str, max_age_s: int = 300) -> bool:
    try:
        parts = dict(item.split("=", 1) for item in header.split(","))
        t, sig = int(parts["t"]), parts["v1"]
    except (KeyError, ValueError):
        return False
    if abs(time.time() - t) > max_age_s:
        return False  # too old: possible replay
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


async def webhook_receiver(port: int, secret: str | None, got: asyncio.Queue):
    from aiohttp import web

    async def handle(request):
        body = await request.read()
        ok = verify_signature(body, request.headers.get("X-Voiceover-Signature", ""), secret) if secret else None
        await got.put((request.headers.get("X-Voiceover-Event"), ok, json.loads(body)))
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_post("/webhook", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner


def stamp() -> str:
    return time.strftime("%H:%M:%S")


async def main():
    a = parse_args()
    headers = {"X-API-Key": a.key}
    if a.request:
        req = json.loads(Path(a.request).read_text(encoding="utf-8"))
        req.pop("upload_id", None)
        req.pop("video_url", None)
    else:
        project = ({"facts": json.loads(Path(a.facts).read_text(encoding="utf-8"))} if a.facts
                   else {"knowledge_md": Path(a.md).read_text(encoding="utf-8")})
        req = {"icp": a.icp, "language": a.language, "project": project, "cta": a.cta, "contact": a.contact,
               "client_reference": a.reference, "idempotency_key": a.reference}
        if a.remove_original_audio:
            req["keep_original_audio"] = False
        for k in ("voice", "pronunciation", "instruction"):
            if getattr(a, k):
                req[k] = getattr(a, k)

    if a.preview:
        req["mode"] = "preview"

    async with httpx.AsyncClient(base_url=a.server, timeout=300) as http:
        if a.url:
            req["video_url"] = a.url
        elif a.validate_only:
            req["upload_id"] = "upl_not_uploaded_in_validate_only_mode"
        else:
            print(f"{stamp()}  uploading {a.file} …")
            with open(a.file, "rb") as f:
                r = await http.post("/v1/uploads", headers=headers, files={"file": (Path(a.file).name, f, "video/mp4")})
            r.raise_for_status()
            req["upload_id"] = r.json()["upload_id"]
            print(f"{stamp()}  uploaded: {req['upload_id']} ({r.json()['size_bytes'] / 1_048_576:.1f} MB)")

        if a.validate_only:
            r = await http.post("/v1/voiceovers/validate", headers=headers, json=req)
            print(json.dumps(r.json(), indent=2, ensure_ascii=False))
            return

        hooks: asyncio.Queue = asyncio.Queue()
        runner = None
        if a.webhook_port:
            runner = await webhook_receiver(a.webhook_port, os.environ.get("WEBHOOK_SECRET"), hooks)
            req["callback_url"] = f"http://{a.webhook_host}:{a.webhook_port}/webhook"
            print(f"{stamp()}  webhook receiver on port {a.webhook_port} → {req['callback_url']}")

        sio = socketio.AsyncClient(reconnection=True)
        outcomes: asyncio.Queue = asyncio.Queue()
        seen: set[int] = set()

        @sio.on("voiceover:progress")
        async def on_progress(ev):
            if ev["event_id"] in seen:
                return
            seen.add(ev["event_id"])
            mark = {"started": "…", "done": "✓", "failed": "✗"}.get(ev["status"], " ")
            print(f"{stamp()}  {mark} {ev['message']}")

        @sio.on("voiceover:done")
        async def on_done(result):
            await outcomes.put(("done", result))

        @sio.on("voiceover:failed")
        async def on_failed(data):
            await outcomes.put(("failed", data))

        @sio.on("voiceover:preview_ready")
        async def on_preview(result):
            await outcomes.put(("preview_ready", result))

        await sio.connect(a.server, auth={"api_key": a.key}, transports=["websocket"], wait_timeout=10)
        ack = await sio.call("voiceover:create", req, timeout=60)
        if not ack.get("ok"):
            print(json.dumps(ack, indent=2, ensure_ascii=False))
            await sio.disconnect()
            return
        print(f"{stamp()}  created {ack['id']} — {ack['status']}"
              + (f", position {ack['queue_position']}" if ack.get("queue_position") else "")
              + (" (duplicate of an earlier request)" if ack.get("duplicate") else ""))

        jid = ack["id"]
        while True:
            outcome, data = await outcomes.get()
            if outcome != "preview_ready":
                break
            v = data["version"]
            print(f"\n{stamp()}  PREVIEW READY — version {v}")
            for line in data["script"]["lines"]:
                print(f"           [{line.get('component') or ''}] {line.get('text')}")
            out = Path(a.out)
            out.mkdir(parents=True, exist_ok=True)
            r = await http.get(data["preview"]["audio_url"])
            r.raise_for_status()
            mp3 = out / f"preview_{jid[:8]}_v{v}.mp3"
            mp3.write_bytes(r.content)
            print(f"           listen: {mp3}")
            choice = (await asyncio.to_thread(input, "  [a]pprove, [r]egenerate or [q]uit? ")).strip().lower()
            if choice.startswith("a"):
                r = await http.post(f"/v1/voiceovers/{jid}/approve", headers=headers)
            elif choice.startswith("r"):
                note = (await asyncio.to_thread(input, "  Any specific instruction? (Enter to skip) ")).strip()
                r = await http.post(f"/v1/voiceovers/{jid}/regenerate", headers=headers,
                                    json={"instruction": note} if note else {})
            else:
                print(f"{stamp()}  left waiting at preview_ready: approve later with POST /v1/voiceovers/{jid}/approve")
                await sio.disconnect()
                return
            print(f"{stamp()}  {r.status_code} {r.json().get('status') or r.json()}")
        await sio.disconnect()
        if outcome == "failed":
            print(f"\n{stamp()}  FAILED: {data['error']['code']} — {data['error']['message']}")
        else:
            out = Path(a.out) / data["files"]["file_name"]
            out.mkdir(parents=True, exist_ok=True)
            for key, ext in (("video_url", "mp4"), ("audio_url", "mp3"), ("script_url", "txt")):
                r = await http.get(data["files"][key])
                r.raise_for_status()
                (out / f"{data['files']['file_name']}.{ext}").write_bytes(r.content)
            print(f"\n{stamp()}  DONE — version {data['version']}, {data['summary']['duration_s']:.2f} s, "
                  f"opening: {data['summary']['hook_category']}")
            print(f"           files saved in {out}")
            print(f"           cost ${data['cost_usd']['total']:.4f} (script ${data['cost_usd']['script']:.4f}, "
                  f"voice ${data['cost_usd']['voice']:.4f}, other ${data['cost_usd']['other']:.4f})")
            for w in data["warnings"]:
                print(f"           warning: {w}")
            for n in data["accuracy_notes"]:
                print(f"           note: {n}")

        if runner:
            try:
                event, verified, _ = await asyncio.wait_for(hooks.get(), 60)
                print(f"{stamp()}  webhook received: {event}, signature "
                      + ("verified ✓" if verified else "NOT verified ✗" if verified is False else "not checked (no WEBHOOK_SECRET)"))
            except TimeoutError:
                print(f"{stamp()}  no webhook arrived within 60 s")
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
