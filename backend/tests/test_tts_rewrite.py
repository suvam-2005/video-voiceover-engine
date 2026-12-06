import asyncio
import json

import httpx
import pytest

from app.ai import tts
from app.ai.json_call import ReplyError
from app.ai.openrouter import AIError, ChatResult
from app.config import settings
from app.pipeline import audio
from app.pipeline.rewrite import make_parser, rewrite_segment


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake_server(monkeypatch):
    """Route tts.py's httpx calls to a handler; returns the list of requests seen."""
    seen = []
    state = {"handler": None}
    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(lambda req: (seen.append(req), state["handler"](req))[1])
        return real(*a, **kw)

    monkeypatch.setattr(tts.httpx, "AsyncClient", client)
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(settings, "tts_model", "google/gemini-3.8-flash-lite-tts")
    return seen, state


WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 40  # bytes are written as-is, not parsed


def test_speech_saved_as_raw_bytes_with_the_right_request(fake_server, tmp_path):
    seen, state = fake_server
    state["handler"] = lambda req: httpx.Response(200, content=WAV, headers={
        "content-type": "audio/wav", "x-generation-id": "gen-tts-123"})
    r = run(tts.speak("दो BHK घर", "Kore", "Indian real-estate ad voiceover. Warm.", tmp_path / "a.wav"))
    assert (tmp_path / "a.wav").read_bytes() == WAV
    assert r.generation_id == "gen-tts-123"
    body = json.loads(seen[0].content)
    assert seen[0].url.path.endswith("/audio/speech")
    assert body == {"model": "google/gemini-3.8-flash-lite-tts", "input": "दो BHK घर", "voice": "Kore",
                    "response_format": "wav", "instructions": "Indian real-estate ad voiceover. Warm."}


def test_out_of_credits_is_a_plain_message(fake_server, tmp_path):
    _, state = fake_server
    state["handler"] = lambda req: httpx.Response(402, json={"error": {"message": "maximum cost exceeds"}})
    with pytest.raises(AIError, match="enough credits for voice calls"):
        run(tts.speak("x", "Kore", "y", tmp_path / "a.wav"))


def test_non_audio_reply_rejected(fake_server, tmp_path):
    _, state = fake_server
    state["handler"] = lambda req: httpx.Response(200, json={"oops": True})
    with pytest.raises(AIError, match="isn't audio"):
        run(tts.speak("x", "Kore", "y", tmp_path / "a.wav"))


def test_cost_lookup(fake_server):
    seen, state = fake_server
    state["handler"] = lambda req: httpx.Response(200, json={"data": {"total_cost": 0.00042}})
    assert run(tts.lookup_cost("gen-tts-123")) == 0.00042
    assert seen[0].url.params["id"] == "gen-tts-123"
    assert run(tts.lookup_cost(None)) is None


def test_cost_estimate_for_60_s():
    # 60 s ≈ 1,500 audio tokens × $6/M ≈ $0.009, plus a little for the text.
    assert tts.estimate_cost(60, 800) == pytest.approx(0.009 + 200 * 0.5e-6)


def test_instructions_use_the_icp_tone():
    assert tts.instructions_for({"tone": "Direct, crisp and factual."}) == (
        "Indian real-estate ad voiceover. Direct, crisp and factual."
    )


def test_fake_voice_length_follows_word_count(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "tts_model", "fake")
    run(tts.speak(" ".join(["word"] * 12), "Kore", "", tmp_path / "f.wav"))
    assert run(audio.duration(tmp_path / "f.wav")) == pytest.approx(12 / tts.FAKE_WPS + 2 * tts.FAKE_PAD_S, abs=0.03)


# --- rewrite (shorten / extend one line) --------------------------------------------

SEG = {"component": "value_demonstration", "start": 5.0, "end": 12.0, "scene": "pool",
       "text": "A rooftop pool where every evening slows down and the whole family can unwind together",
       "spoken": "A rooftop pool where every evening slows down and the whole family can unwind together",
       "spoken_roman": None}


def parser(mode="shorter", allowed=frozenset(), language="english"):
    return make_parser(SEG, mode=mode, index=3, language=language, project_name=None,
                       pronunciation=None, allowed_claims=set(allowed))


def test_rewrite_shorter_accepted_and_numbers_fixed():
    new, notes = parser()({"text": "A rooftop pool for 2 BHK families", "spoken": "A rooftop pool for 2 BHK families",
                           "spoken_roman": None})
    assert new["spoken"] == "A rooftop pool for two BHK families"
    assert new["start"] == 5.0 and new["scene"] == "pool"
    assert notes


def test_rewrite_must_actually_be_shorter_or_longer():
    with pytest.raises(ReplyError, match="must be shorter"):
        parser()({"text": SEG["text"], "spoken": SEG["spoken"], "spoken_roman": None})
    with pytest.raises(ReplyError, match="must be longer"):
        parser("longer")({"text": "A pool", "spoken": "A pool", "spoken_roman": None})


def test_rewrite_rejects_claim_words():
    with pytest.raises(ReplyError, match="premium"):
        parser()({"text": "A premium rooftop pool", "spoken": "A premium rooftop pool", "spoken_roman": None})


def test_rewrite_retries_once_then_succeeds():
    replies = [
        json.dumps({"text": SEG["text"], "spoken": SEG["spoken"], "spoken_roman": None}),  # not shorter
        json.dumps({"text": "A rooftop pool to unwind", "spoken": "A rooftop pool to unwind", "spoken_roman": None}),
    ]
    calls = []

    async def chat_fn(messages, **kw):
        calls.append(messages)
        return ChatResult(content=replies[len(calls) - 1], model="fake", cost_usd=0.0001)

    new, notes, results = run(rewrite_segment(
        SEG, index=3, mode="shorter", target=5, language="english", pronunciation=None, project_name=None,
        project_facts_md=None, allowed_claims=set(), chat_fn=chat_fn,
    ))
    assert new["text"] == "A rooftop pool to unwind" and len(results) == 2
    assert "about 5 words" in calls[0][0]["content"]
    assert "Project facts" not in calls[0][1]["content"]  # shortening doesn't need them
