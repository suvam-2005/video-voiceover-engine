"""Build the music library ONCE with Google Lyria via OpenRouter (Change 2, Part A).

Runs inside the api container (has ffmpeg, httpx and OPENROUTER_API_KEY):

  docker compose run --rm --no-deps -v ./music_library:/out api \
      python /tools/music_gen/lyria_build.py --out /out --samples        # 8 samples, one per mood
  ... --out /out                                                        # the rest (resumable)

- Plan from moods.py (8 moods x 8 tracks), model google/lyria-3-pro-preview.
- Resumable: tracks already accepted (or waiting for review) are skipped.
- Each call: up to 5 tries with backoff on 429/5xx/timeouts/empty replies.
- Spending cap (--cap, default $8): stops before a call that could pass it. Real cost per call
  is read from OpenRouter's generation stats (falls back to the list price).
- QC per track: length >= 90 s, clipping, long silences, abrupt ending (ffmpeg), and vocals
  (Qwen 3.8 Omni listens to the track; "possible" goes to the review list). A failed track is
  regenerated with a varied prompt, at most 2 retries.
- Accepted tracks: levelled to -16 LUFS (true peak -1.5 dB), 320 kbps MP3, recorded in library.json.
"""

import argparse
import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import moods  # noqa: E402

API = "https://openrouter.ai/api/v1"
LYRIA = "google/lyria-3-pro-preview"
LISTENER = "qwen/qwen3.8-omni-flash"
LIST_PRICE = 0.08  # $ per full song (OpenRouter, Google AI Studio)
BACKOFF_S = [10, 20, 40, 80, 160]
MAX_TRIES = 5
QC_RETRIES = 2
MIN_LENGTH_S = 90
TARGET_LUFS = -16.0
SOURCE = "lyria-3-pro-preview via OpenRouter"


class FormatUnknown(Exception):
    """A 200 reply with no audio we can find: stop the whole build (don't burn money)."""


class Blocked(Exception):
    """Google refused this prompt (e.g. RECITATION: too close to existing music). Not billed; try a variation."""

    def __init__(self, reason: str, cost: float):
        super().__init__(reason)
        self.reason, self.cost = reason, cost


BLOCK_REASONS = {"RECITATION": "blocked by Google: too close to existing music (RECITATION)"}


# --- OpenRouter ---------------------------------------------------------------------------

def headers() -> dict:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set.")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": "Video Voiceover Engine"}


def find_audio(obj) -> tuple[bytes, str] | None:
    """Find base64 audio anywhere in the reply (the Lyria reply shape isn't documented by OpenRouter)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and len(v) > 1000:
                m = re.match(r"data:audio/([\w.+-]+);base64,(.*)", v, re.S)
                if m:
                    return base64.b64decode(m.group(2)), m.group(1)
                if k in ("data", "b64_json", "audio", "base64"):
                    try:
                        raw = base64.b64decode(v, validate=False)
                    except ValueError:
                        raw = b""
                    if raw[:3] == b"ID3" or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2") or raw[:4] == b"RIFF":
                        return raw, "wav" if raw[:4] == b"RIFF" else "mp3"
            found = find_audio(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_audio(v)
            if found:
                return found
    return None


def redact(obj):
    """Copy of the reply with long strings shortened, for the debug file."""
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str) and len(obj) > 200:
        return obj[:80] + f"…[{len(obj)} chars]"
    return obj


async def generation_cost(client: httpx.AsyncClient, gen_id: str | None) -> float | None:
    if not gen_id:
        return None
    for i in range(5):
        try:
            r = await client.get(f"{API}/generation", params={"id": gen_id}, headers=headers(), timeout=30)
            if r.status_code == 200 and (r.json().get("data") or {}).get("total_cost") is not None:
                return float(r.json()["data"]["total_cost"])
        except (httpx.HTTPError, ValueError):
            pass
        await asyncio.sleep(2 + 2 * i)
    return None


def sniff(raw: bytes) -> str | None:
    if raw[:3] == b"ID3" or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if raw[:4] == b"RIFF":
        return "wav"
    if raw[:4] == b"fLaC":
        return "flac"
    if raw[:4] == b"OggS":
        return "ogg"
    return None


async def call_lyria(client: httpx.AsyncClient, prompt: str, debug_dir: Path, track_id: str) -> dict:
    """Returns {audio, ext, generation_id, cost}. Raises RuntimeError after MAX_TRIES, FormatUnknown on an audio-less 200.

    OpenRouter delivers audio output only as a stream (SSE): base64 fragments in choices[0].delta.audio.data,
    joined in order; a final chunk carries usage (cost). The stream's shape is saved for the record.
    """
    body = {"model": LYRIA, "messages": [{"role": "user", "content": prompt}], "modalities": ["text", "audio"],
            "stream": True, "usage": {"include": True}}
    last = ""
    for attempt in range(1, MAX_TRIES + 1):
        status, chunks, err_text = None, [], ""
        try:
            async with client.stream("POST", f"{API}/chat/completions", json=body, headers=headers(),
                                     timeout=httpx.Timeout(60, read=600)) as r:
                status = r.status_code
                if status != 200:
                    err_text = (await r.aread()).decode(errors="replace")
                else:
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            chunks.append(json.loads(payload))
                        except ValueError:
                            pass
        except httpx.HTTPError as e:
            last = f"{type(e).__name__}"
            status = None
        if status == 200:
            gen_id = next((c.get("id") for c in chunks if c.get("id")), None)
            cost = next((c["usage"].get("cost") for c in reversed(chunks) if c.get("usage")), None)
            error = next((c["error"] for c in chunks if c.get("error")), None)
            parts, transcript = [], []
            for c in chunks:
                for ch in c.get("choices") or []:
                    a = (ch.get("delta") or {}).get("audio") or {}
                    if a.get("data"):
                        parts.append(a["data"])
                    if a.get("transcript"):
                        transcript.append(a["transcript"])
            shape = {"chunks": len(chunks), "audio_fragments": len(parts), "first": redact(chunks[:3]),
                     "last": redact(chunks[-2:]), "transcript": "".join(transcript)[:500]}
            (debug_dir / f"{track_id}_stream_shape.json").write_text(json.dumps(shape, indent=2, ensure_ascii=False))
            blocked = next((ch.get("native_finish_reason") or "error" for c in chunks for ch in c.get("choices") or []
                            if ch.get("finish_reason") in ("error", "content_filter")), None)
            if blocked and not parts:
                raise Blocked(blocked, float(cost or 0))
            if error and not parts:
                last = f"stream error: {json.dumps(error)[:300]}"
            else:
                raw = base64.b64decode("".join(parts)) if parts else b""
                ext = sniff(raw)
                if raw and not ext:
                    (debug_dir / f"{track_id}_unknown.bin").write_bytes(raw)
                    raise FormatUnknown(f"Audio arrived ({len(raw)} bytes) but isn't mp3/wav/flac/ogg (maybe raw PCM); "
                                        f"saved {track_id}_unknown.bin and {track_id}_stream_shape.json to check")
                if raw:
                    return {"audio": raw, "ext": ext, "generation_id": gen_id, "cost": cost}
                found = next((f for f in (find_audio(c) for c in chunks) if f), None)
                if found:
                    return {"audio": found[0], "ext": found[1], "generation_id": gen_id, "cost": cost}
                raise FormatUnknown(f"Stream had no audio we could find; saved {track_id}_stream_shape.json")
        elif status is not None:
            last = f"HTTP {status}: {err_text[:300]}"
            if status in (400, 401, 402, 403):  # not worth retrying
                raise RuntimeError(last)
        if attempt < MAX_TRIES:
            wait = BACKOFF_S[attempt - 1]
            print(f"      try {attempt} failed ({last[:120]}); waiting {wait}s")
            await asyncio.sleep(wait)
    raise RuntimeError(f"unavailable after {MAX_TRIES} tries: {last[:200]}")


async def listen_for_vocals(client: httpx.AsyncClient, path: Path) -> tuple[str, str, float | None]:
    """Qwen Omni listens: returns (verdict none|possible|yes, detail, cost)."""
    with tempfile.TemporaryDirectory() as tmp:
        small = Path(tmp) / "check.mp3"
        ff("-i", str(path), "-ac", "1", "-ar", "22050", "-b:a", "48k", str(small))
        b64 = base64.b64encode(small.read_bytes()).decode()
    question = (
        "Listen to this whole music track carefully. Does it contain ANY human voice: singing, humming, choir, "
        "chanting, spoken words, whispers, or vocal chops/samples? Instruments imitating voices (synth pads, flutes) "
        'are NOT voices. Reply with JSON only: {"voice": "none" | "possible" | "yes", "kind": "…", '
        '"where": "approximate times or empty", "confidence": 0.0-1.0}'
    )
    body = {"model": LISTENER, "temperature": 0, "max_tokens": 300, "reasoning": {"enabled": False},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": question},
                {"type": "input_audio", "input_audio": {"data": b64, "format": "mp3"}}]}]}
    for attempt in range(3):
        try:
            r = await client.post(f"{API}/chat/completions", json=body, headers=headers(), timeout=180)
            if r.status_code == 200:
                data = r.json()
                text = data["choices"][0]["message"]["content"] or ""
                m = re.search(r"\{.*\}", text, re.S)
                verdict = json.loads(m.group(0)) if m else {}
                v = str(verdict.get("voice", "possible")).lower()
                conf = float(verdict.get("confidence") or 0)
                if v == "none" and conf < 0.6:
                    v = "possible"  # unsure "none" counts as borderline
                detail = f"{verdict.get('kind', '')} {verdict.get('where', '')} (confidence {conf:.2f})".strip()
                return (v if v in ("none", "possible", "yes") else "possible"), detail, (data.get("usage") or {}).get("cost")
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        await asyncio.sleep(5 * (attempt + 1))
    return "possible", "vocal check didn't answer", None


# --- ffmpeg checks --------------------------------------------------------------------------

def ff(*args: str) -> str:
    p = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-y", *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-300:])
    return p.stderr


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def rms_db(path: Path, start: float | None = None, length: float | None = None) -> float:
    args = []
    if start is not None:
        args += ["-ss", f"{start:.2f}"]
    if length is not None:
        args += ["-t", f"{length:.2f}"]
    err = ff(*args, "-i", str(path), "-af", "astats=measure_overall=RMS_level:measure_perchannel=0", "-f", "null", "-")
    vals = re.findall(r"RMS level dB:\s*(-?[\d.]+|-inf)", err)
    v = vals[-1] if vals else "-inf"
    return -120.0 if v == "-inf" else float(v)


def qc_audio(path: Path) -> tuple[list[str], dict]:
    """Returns (problems, measurements). Thresholds are deliberately simple; tune on the samples."""
    problems: list[str] = []
    length = duration(path)
    m: dict = {"length_s": round(length, 1)}
    if length < MIN_LENGTH_S:
        problems.append(f"too short ({length:.0f} s < {MIN_LENGTH_S} s)")

    err = ff("-i", str(path), "-af", "astats=measure_overall=Peak_level+Flat_factor:measure_perchannel=0",
             "-f", "null", "-")
    peak = re.findall(r"Peak level dB:\s*(-?[\d.]+)", err)
    flat = re.findall(r"Flat factor:\s*([\d.]+)", err)
    m["peak_db"] = float(peak[-1]) if peak else None
    m["flat_factor"] = float(flat[-1]) if flat else 0.0
    if m["flat_factor"] > 1.0:  # flat-topped waveform = clipping
        problems.append(f"clipping (flat factor {m['flat_factor']:.1f})")

    err = ff("-i", str(path), "-af", "silencedetect=noise=-50dB:d=2", "-f", "null", "-")
    starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", err)]
    long_silences = [s for s in starts if 3.0 < s < length - 3.0]  # ignore lead-in and the final ring-out
    m["silences"] = len(long_silences)
    if long_silences:
        problems.append(f"long silence at {long_silences[0]:.0f} s")

    overall = rms_db(path)
    tail = rms_db(path, start=max(0, length - 0.5))
    m.update(rms_db=round(overall, 1), last_half_second_db=round(tail, 1))
    if tail > overall - 12:  # still at full level in the last half-second
        problems.append(f"abrupt ending (last 0.5 s at {tail:.0f} dB vs {overall:.0f} dB average)")
    return problems, m


def level_to_mp3(src: Path, dst: Path) -> float:
    """Two-pass loudnorm to -16 LUFS / -1.5 dBTP, 320 kbps MP3. Returns the measured input loudness."""
    err = ff("-i", str(src), "-af", f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-")
    meas = json.loads(re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S).group(0))
    filt = (f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11:measured_I={meas['input_i']}:measured_TP={meas['input_tp']}"
            f":measured_LRA={meas['input_lra']}:measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}"
            ":linear=true")
    ff("-i", str(src), "-af", filt, "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "320k", str(dst))
    return float(meas["input_i"])


# --- the build -----------------------------------------------------------------------------

def load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


async def build(out: Path, only: set[str] | None, samples: bool, cap: float) -> int:
    out.mkdir(parents=True, exist_ok=True)
    raw_dir, review_dir = out / "_raw", out / "_review"
    raw_dir.mkdir(exist_ok=True)
    review_dir.mkdir(exist_ok=True)
    lib_path, state_path = out / "library.json", out / "_build_state.json"
    library = load(lib_path, {"source": SOURCE, "tracks": []})
    state = load(state_path, {"spend_usd": 0.0, "calls": [], "review": {}, "failed": {}, "rejections": {}})
    done = {t["id"] for t in library["tracks"]} | set(state["review"])

    tracks = moods.plan()
    if samples:
        tracks = [t for t in tracks if t["id"].endswith("-01")]
    if only:
        tracks = [t for t in tracks if t["id"] in only]
    todo = [t for t in tracks if t["id"] not in done]
    print(f"{len(todo)} track(s) to make; spent so far ${state['spend_usd']:.2f} of ${cap:.2f}")

    async with httpx.AsyncClient() as client:
        for t in todo:
            print(f"\n{t['id']}  {t['mood']}  {t['bpm']} BPM  energy {t['energy']}")
            for variation in range(QC_RETRIES + 1):
                if state["spend_usd"] + LIST_PRICE > cap:
                    print(f"  spending cap ${cap:.2f} reached (spent ${state['spend_usd']:.2f}); stopping")
                    save(state_path, state)
                    return 2
                prompt = moods.prompt_for(*_prompt_args(t), variation=variation)
                try:
                    res = await call_lyria(client, prompt, raw_dir, t["id"])
                except Blocked as e:
                    why = BLOCK_REASONS.get(e.reason, f"blocked by Google ({e.reason})")
                    state["spend_usd"] += e.cost
                    print(f"  v{variation}: {why}, ${e.cost:.3f}")
                    state["rejections"].setdefault(t["id"], []).append({"variation": variation, "problems": [why]})
                    save(state_path, state)
                    continue
                except FormatUnknown as e:
                    print(f"  STOP: {e}")
                    state["spend_usd"] += LIST_PRICE  # assume it was billed
                    save(state_path, state)
                    return 3
                except RuntimeError as e:
                    print(f"  generation failed: {e}")
                    state["failed"][t["id"]] = str(e)
                    break
                cost = await generation_cost(client, res["generation_id"])
                cost = cost if cost is not None else (res["cost"] or LIST_PRICE)
                state["spend_usd"] += cost
                state["calls"].append({"id": t["id"], "variation": variation, "generation_id": res["generation_id"],
                                       "cost": cost, "time": datetime.now(timezone.utc).isoformat()})
                raw = raw_dir / f"{t['id']}_v{variation}.{res['ext']}"
                raw.write_bytes(res["audio"])
                state["failed"].pop(t["id"], None)
                save(state_path, state)

                problems, meas = qc_audio(raw)
                voice, voice_detail, listen_cost = await listen_for_vocals(client, raw)
                state["spend_usd"] += listen_cost or 0
                meas["vocal_check"] = f"{voice}: {voice_detail}"
                if voice == "yes":
                    problems.append(f"vocals ({voice_detail})")
                print(f"  v{variation}: {meas['length_s']} s, ${cost:.3f}, vocals {voice}"
                      + (f", problems: {'; '.join(problems)}" if problems else ", passed"))
                if problems:
                    state["rejections"].setdefault(t["id"], []).append({"variation": variation, "problems": problems})
                    save(state_path, state)
                    continue
                entry = _entry(t, prompt, res["generation_id"], cost, meas)
                if voice == "possible":
                    target = review_dir / f"{t['id']}.mp3"
                    entry["input_lufs"] = level_to_mp3(raw, target)
                    state["review"][t["id"]] = {**entry, "file": f"_review/{t['id']}.mp3", "reason": voice_detail}
                    print(f"  → review list (possible voice: {voice_detail})")
                else:
                    target = out / f"{t['id']}.mp3"
                    entry["input_lufs"] = level_to_mp3(raw, target)
                    entry["length_s"] = round(duration(target), 1)
                    library["tracks"].append(entry)
                    library["tracks"].sort(key=lambda x: x["id"])
                    save(lib_path, library)
                    print(f"  → accepted: {target.name}")
                save(state_path, state)
                break
            else:
                state["failed"][t["id"]] = f"failed QC {QC_RETRIES + 1} times"
                save(state_path, state)
    report(library, state, cap)
    return 0


def _prompt_args(t: dict):
    desc = moods.MOODS[t["mood"]][2]
    return desc, t["bpm"], t["energy"], t["instruments"], t["feel"]


def _entry(t: dict, prompt: str, gen_id: str | None, cost: float, meas: dict) -> dict:
    return {
        "id": t["id"], "file": f"{t['id']}.mp3", "mood": t["mood"], "icps": t["icps"],
        "bpm": t["bpm"], "energy": t["energy"], "instruments": t["instruments"], "feel": t["feel"],
        "length_s": meas["length_s"], "source": SOURCE, "model": LYRIA, "prompt": prompt,
        "generation_id": gen_id, "cost_usd": round(cost, 4),
        "generated_at": datetime.now(timezone.utc).isoformat(), "qc": meas, "loudness_lufs": TARGET_LUFS,
    }


def report(library: dict, state: dict, cap: float) -> None:
    print("\n=== Report ===")
    accepted = {t["id"] for t in library["tracks"]}
    for mood, (prefix, *_rest) in moods.MOODS.items():
        ids = [f"{prefix}-{n:02d}" for n in range(1, 9)]
        acc = [i for i in ids if i in accepted]
        rev = [i for i in ids if i in state["review"]]
        fail = {i: state["failed"][i] for i in ids if i in state["failed"]}
        rej = {i: state["rejections"][i] for i in ids if i in state["rejections"]}
        if not (acc or rev or fail or rej):
            continue
        print(f"{mood}: accepted {len(acc)} {acc}; review {rev}; failed {list(fail)}")
        for i, tries in rej.items():
            for r in tries:
                print(f"    {i} v{r['variation']} rejected: {'; '.join(r['problems'])}")
        for i, why in fail.items():
            print(f"    {i} gave up: {why}")
    print(f"Total spend ${state['spend_usd']:.2f} of ${cap:.2f} cap, {len(state['calls'])} Lyria calls.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the music library with Lyria via OpenRouter.")
    ap.add_argument("--out", required=True, help="music_library folder (mounted writable)")
    ap.add_argument("--samples", action="store_true", help="only the first track of each mood (8 tracks)")
    ap.add_argument("--only", help="comma-separated track ids")
    ap.add_argument("--cap", type=float, default=8.0, help="stop if total spend would pass this ($)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and exit (no calls)")
    a = ap.parse_args()
    if a.dry_run:
        for t in moods.plan():
            if (not a.samples or t["id"].endswith("-01")) and (not a.only or t["id"] in a.only.split(",")):
                print(f"{t['id']}: {t['prompt']}")
        return
    sys.exit(asyncio.run(build(Path(a.out), set(a.only.split(",")) if a.only else None, a.samples, a.cap)))


if __name__ == "__main__":
    main()
