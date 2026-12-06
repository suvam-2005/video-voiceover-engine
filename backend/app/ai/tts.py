"""Gemini TTS via OpenRouter's /audio/speech. The reply is raw audio bytes: written
straight to a file, never parsed as JSON.

Dev only: TTS_MODEL=fake makes a tone clip whose length follows the word count, so
the timing pipeline can be exercised end to end without paying for speech.
"""

import asyncio
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.ai.openrouter import AIError, _error_for
from app.config import settings

TIMEOUT_S = 120
FAKE_MODEL = "fake"
FAKE_WPS = 2.4  # fake voice speaking rate
FAKE_PAD_S = 0.35  # silence the fake voice adds at each end, like a real TTS reply
# Google bills Gemini TTS at about 25 audio tokens per second (spec: 60 s ≈ 1,500 tokens).
AUDIO_TOKENS_PER_S = 25

# All voices OpenRouter lists for google/gemini-3.8-flash-lite-tts.
VOICES = [
    "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
    "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
    "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
]
# Starting suggestions (Google's own one-word descriptions); judge them by ear.
SUGGESTED = {"Kore": "Firm", "Puck": "Upbeat", "Charon": "Informative", "Aoede": "Breezy"}

BASE_INSTRUCTIONS = "Indian real-estate ad voiceover."


def instructions_for(icp: dict, voice_tone: str | None = None) -> str:
    """Base line + the ICP's tone line, or the Mood's voice tone, which replaces it."""
    return f"{BASE_INSTRUCTIONS} {voice_tone or icp.get('tone', 'Warm, confident. Clear and unhurried.')}"


@dataclass
class SpeechResult:
    path: Path
    model: str
    generation_id: str | None
    chars: int
    ms: int


async def speak(text: str, voice: str, instructions: str, out: Path, model: str | None = None) -> SpeechResult:
    """Voice `text` into a WAV file at `out`."""
    model = model or settings.tts_model
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    if model == FAKE_MODEL:
        await _fake_speech(text, out)
        return SpeechResult(out, model, None, len(text), int((time.monotonic() - started) * 1000))

    if not settings.openrouter_api_key:
        raise AIError("No OpenRouter key yet. Paste it into OPENROUTER_API_KEY in .env and restart.")
    body = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "wav",
        "instructions": instructions,
    }
    headers = {"Authorization": f"Bearer {settings.openrouter_api_key}", "X-Title": "Video Voiceover Engine"}
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        resp = None
        for attempt in range(2):  # one quiet retry on network errors / 5xx
            try:
                resp = await client.post(f"{settings.openrouter_base_url}/audio/speech", json=body, headers=headers)
            except httpx.HTTPError:
                if attempt == 0:
                    await asyncio.sleep(2)
                    continue
                raise AIError("The voice service did not respond. Try again.")
            if resp.status_code >= 500 and attempt == 0:
                await asyncio.sleep(2)
                continue
            break
    if resp.status_code != 200:
        if resp.status_code == 402:
            raise AIError("The OpenRouter account doesn't have enough credits for voice calls.")
        raise AIError(str(_error_for(resp.status_code, resp.text)).replace("script service", "voice service"))
    if not resp.headers.get("content-type", "").startswith("audio/") or not resp.content:
        raise AIError("The voice service sent something that isn't audio. Try again.")
    out.write_bytes(resp.content)  # raw bytes, never parsed as JSON
    return SpeechResult(
        path=out,
        model=model,
        generation_id=resp.headers.get("x-generation-id"),
        chars=len(text),
        ms=int((time.monotonic() - started) * 1000),
    )


async def lookup_cost(generation_id: str | None, attempts: int = 4) -> float | None:
    """Exact cost from OpenRouter's generation stats (they can lag a few seconds)."""
    if not generation_id or not settings.openrouter_api_key:
        return None
    headers = {"Authorization": f"Bearer {settings.openrouter_api_key}"}
    async with httpx.AsyncClient(timeout=30) as client:
        for i in range(attempts):
            try:
                r = await client.get(
                    f"{settings.openrouter_base_url}/generation", params={"id": generation_id}, headers=headers
                )
                if r.status_code == 200:
                    cost = (r.json().get("data") or {}).get("total_cost")
                    if cost is not None:
                        return float(cost)
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(1.5 * (i + 1))
    return None


def estimate_cost(audio_seconds: float, chars: int) -> float:
    """Fallback when the lookup fails: audio tokens at the output price, text at the input price.
    Prices for gemini-3.8-flash-lite-tts on OpenRouter: $6/M audio, $0.50/M input (≈4 chars/token)."""
    return audio_seconds * AUDIO_TOKENS_PER_S * 6e-6 + (chars / 4) * 0.5e-6


async def _fake_speech(text: str, out: Path) -> None:
    seconds = max(0.4, len(text.split()) / FAKE_WPS)
    total = seconds + 2 * FAKE_PAD_S
    with tempfile.TemporaryDirectory() as tmp:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=24000:duration={seconds:.3f}",
            "-af", f"volume=0.3,adelay={int(FAKE_PAD_S * 1000)},apad=whole_dur={total:.3f}",
            "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(Path(tmp) / "f.wav"),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise AIError(f"Fake voice failed: {err.decode()[:200]}")
        out.write_bytes((Path(tmp) / "f.wav").read_bytes())
