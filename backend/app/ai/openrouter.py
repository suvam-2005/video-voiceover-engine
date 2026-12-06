"""Minimal OpenRouter chat client: one call in, content + usage + cost out."""

import asyncio
import re
import time
from dataclasses import dataclass, field

import httpx

from app.config import settings

TIMEOUT_S = 180
_price_cache: dict[str, tuple[float, float]] = {}


class AIError(Exception):
    """A problem talking to the AI service, worded for the user."""


@dataclass
class ChatResult:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float | None = None
    generation_id: str | None = None
    ms: int = 0
    raw_usage: dict = field(default_factory=dict)
    finish_reason: str | None = None
    notes: list[str] = field(default_factory=list)


REASONING_OFF = {"enabled": False}


def _reasoning() -> dict:
    """QWEN_REASONING: off | low | medium | high | a token cap such as 4000.
    A token cap is the safe choice: effort levels alone can let the model think
    until it hits max_tokens and write nothing."""
    level = (settings.qwen_reasoning or "").strip().lower()
    if level in ("", "off", "none", "0"):
        return REASONING_OFF
    if level.isdigit():
        return {"max_tokens": int(level)}
    return {"effort": level}


async def _model_price(client: httpx.AsyncClient, model: str) -> tuple[float, float] | None:
    """Per-token (prompt, completion) price from the public models list, cached."""
    if model in _price_cache:
        return _price_cache[model]
    try:
        r = await client.get(f"{settings.openrouter_base_url}/models", timeout=30)
        for m in r.json().get("data", []):
            p = m.get("pricing", {})
            _price_cache[m["id"]] = (float(p.get("prompt", 0)), float(p.get("completion", 0)))
    except Exception:
        return None
    return _price_cache.get(model)


def _error_for(status: int, body: str) -> AIError:
    if status == 401:
        return AIError("OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env.")
    if status == 402:
        return AIError("The OpenRouter account is out of credits.")
    if status == 429:
        return AIError("OpenRouter is rate-limiting us. Wait a minute and try again.")
    if status == 400:
        # Provider errors arrive nested and escaped; show the innermost message only.
        found = re.findall(r'\\*"message\\*"\s*:\s*\\*"([^"\\]+)', body)
        return AIError(f"OpenRouter refused the request: {found[-1] if found else body[:200]}")
    return AIError("The script service did not respond properly. Try again.")


async def chat(
    messages: list[dict],
    *,
    json_schema: dict | None = None,
    schema_name: str = "reply",
    temperature: float = 0.4,
    max_tokens: int = 16000,
    model: str | None = None,
) -> ChatResult:
    if not settings.openrouter_api_key:
        raise AIError("No OpenRouter key yet. Paste it into OPENROUTER_API_KEY in .env and restart.")
    model = model or settings.qwen_model
    if not model:
        raise AIError("QWEN_MODEL is not set in .env.")

    reasoning = _reasoning()
    body: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        # `max_tokens` here means room for the answer; a thinking cap comes on top,
        # because providers require max_tokens > thinking budget.
        "max_tokens": max_tokens + reasoning.get("max_tokens", 0),
        "usage": {"include": True},
        "reasoning": reasoning,
    }
    if json_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": json_schema},
        }
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "X-Title": "Video Voiceover Engine",
    }

    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        result = await _post(client, body, headers, model)
        if not result.content.strip() and result.finish_reason == "length" and body["reasoning"] != REASONING_OFF:
            # Thinking used the whole output allowance and nothing was written.
            # Ask once more with reasoning off; keep the wasted call's cost in the totals.
            wasted = result
            result = await _post(client, {**body, "reasoning": REASONING_OFF}, headers, model)
            result.prompt_tokens += wasted.prompt_tokens
            result.completion_tokens += wasted.completion_tokens
            result.ms += wasted.ms
            if wasted.cost_usd is not None:
                result.cost_usd = (result.cost_usd or 0) + wasted.cost_usd
            result.notes.append("First reply was all reasoning and hit the length limit; asked again with reasoning off.")
        return result


async def _post(client: httpx.AsyncClient, body: dict, headers: dict, model: str) -> ChatResult:
    started = time.monotonic()
    resp = None
    for attempt in range(2):  # one quiet retry on network errors / 5xx
        try:
            resp = await client.post(f"{settings.openrouter_base_url}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError:
            if attempt == 0:
                await asyncio.sleep(2)
                continue
            raise AIError("The script service did not respond. Try again.")
        if resp.status_code >= 500 and attempt == 0:
            await asyncio.sleep(2)
            continue
        break
    ms = int((time.monotonic() - started) * 1000)

    if resp.status_code != 200:
        raise _error_for(resp.status_code, resp.text)
    data = resp.json()
    if "error" in data:
        raise AIError(f"The AI service returned an error: {str(data['error'])[:300]}")
    try:
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
    except (KeyError, IndexError, AttributeError):
        raise AIError("The AI service sent an empty reply. Try again.")

    usage = data.get("usage") or {}
    result = ChatResult(
        content=content,
        model=data.get("model", model),
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        cost_usd=usage.get("cost"),
        generation_id=data.get("id"),
        ms=ms,
        raw_usage=usage,
        finish_reason=choice.get("finish_reason"),
    )
    if result.cost_usd is None:
        price = await _model_price(client, model)
        if price:
            result.cost_usd = result.prompt_tokens * price[0] + result.completion_tokens * price[1]
    return result
