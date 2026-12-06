"""Ask for JSON, check it, and retry once with the exact problem if it's broken."""

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError

from app.ai.openrouter import AIError, ChatResult, chat


class ReplyError(Exception):
    """The reply parsed but broke a rule. `problems` are fed back to the model."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def parse_json(content: str) -> Any:
    text = _FENCE.sub("", content.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Last resort: the outermost {...}
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _describe(e: Exception, result: ChatResult | None = None) -> str:
    if result is not None and not result.content.strip():
        if result.finish_reason == "length":
            return "The reply was empty: the output limit was used up before any JSON was written."
        return "The reply was empty."
    if isinstance(e, json.JSONDecodeError):
        return f"The reply was not valid JSON ({e.msg} at character {e.pos})."
    if isinstance(e, ValidationError):
        parts = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:10]]
        return "The JSON did not match the required format: " + "; ".join(parts)
    if isinstance(e, ReplyError):
        return "The reply broke these rules: " + "; ".join(e.problems)
    return str(e)


async def call_json(
    messages: list[dict],
    *,
    json_schema: dict,
    schema_name: str,
    parse: Callable[[Any], Any],
    on_retry: Callable[[str], Awaitable[None]] | None = None,
    on_result: Callable[[ChatResult, bool], Awaitable[None]] | None = None,
    chat_fn: Callable[..., Awaitable[ChatResult]] = chat,
    attempts: int = 2,
    **chat_kwargs,
) -> tuple[Any, list[ChatResult]]:
    """Returns (parsed value, every ChatResult used). Raises AIError after the last retry fails.
    `attempts`: tries in total when a reply breaks a rule (2 = one retry)."""
    convo = list(messages)
    results: list[ChatResult] = []
    for attempt in range(attempts):
        result = await chat_fn(convo, json_schema=json_schema, schema_name=schema_name, **chat_kwargs)
        results.append(result)
        try:
            value = parse(parse_json(result.content))
        except (json.JSONDecodeError, ValidationError, ReplyError) as e:
            if on_result:
                await on_result(result, False)
            problem = _describe(e, result)
            if attempt == attempts - 1:
                retries = "one retry" if attempts == 2 else f"{attempts - 1} retries"
                raise AIError(f"The reply was still broken after {retries}. {problem}")
            if on_retry:
                await on_retry(problem)
            convo += [
                {"role": "assistant", "content": result.content},
                {
                    "role": "user",
                    "content": f"Your reply could not be used. {problem}\n"
                    "Fix these problems and reply again with the complete corrected JSON object only.",
                },
            ]
            continue
        if on_result:
            await on_result(result, True)
        return value, results
    raise AIError("Unreachable")  # pragma: no cover
