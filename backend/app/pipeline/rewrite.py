"""Qwen: shorten or extend one segment to fit its slot (Phase 4 measure-and-fix loop).
The reply goes through the same number conversion and per-line checks as the script."""

import json
from pathlib import Path

from pydantic import BaseModel, Field

from app.ai.json_call import ReplyError, call_json
from app.pipeline import quality
from app.pipeline.script import SegmentIn, check_segment, pronunciation_section, word_count
from app.pipeline.spoken_numbers import fix_segments

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

REWRITE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text", "spoken", "spoken_roman", "note"],
    "properties": {
        "text": {"type": "string"},
        "spoken": {"type": "string"},
        "spoken_roman": {"type": ["string", "null"]},
        "note": {"type": ["string", "null"]},
    },
}


class RewriteIn(BaseModel):
    text: str = Field(min_length=1)
    spoken: str = Field(min_length=1)
    spoken_roman: str | None = None
    note: str | None = None  # what of the marketer's note couldn't be followed, if anything


def build_messages(
    seg: dict,
    *,
    mode: str,  # shorter | longer | rewrite ("Regenerate this line")
    target: int,
    language: str,
    pronunciation: str | None,
    project_name: str | None,
    project_facts_md: str | None,
    instruction: str | None = None,
) -> list[dict]:
    direction = {
        "shorter": "shorter",
        "longer": "a little longer",
        "rewrite": "rewritten as the marketer's note asks" if instruction else "freshly reworded with the same meaning",
    }[mode]
    # With a note, the slot gives a maximum, not a target: "make it shorter" must be able to win.
    length_rule = (
        f"use at most {target} words in `text` (words separated by spaces); fewer is fine, "
        "especially if the note asks for a shorter line."
        if mode == "rewrite"
        else f"write about {target} words in `text` (words separated by spaces)."
    )
    # Plain replace, not str.format: the prompt contains a JSON example with braces.
    system = (
        (PROMPTS / "rewrite.md").read_text(encoding="utf-8")
        .replace("{direction}", direction)
        .replace("{length_rule}", length_rule)
    )
    brief = {
        "language": language,
        "scene": seg.get("scene", ""),
        "component": seg.get("component"),
        "current_words": word_count(seg["text"]),
        "target_words": target,
        "line": {"text": seg["text"], "spoken": seg["spoken"], "spoken_roman": seg.get("spoken_roman")},
    }
    parts = ["```json", json.dumps(brief, ensure_ascii=False, indent=2), "```"]
    parts += pronunciation_section(pronunciation, project_name)
    if instruction:
        parts += [
            "", f"Marketer's note for this line: {instruction}",
            "Follow the note unless it breaks the rules above (for example, a claim the project facts don't support); "
            "then follow the rules instead.",
        ]
    if mode != "shorter" and project_facts_md:
        # Extending or rewriting can need material; shortening works from the line itself.
        parts += ["", "## Project facts", "", project_facts_md.strip()]
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(parts)}]


def make_parser(seg: dict, *, mode: str, index: int, language: str, project_name, pronunciation, allowed_claims,
                claim_ctx: dict | None = None):
    original_words = word_count(seg["text"])

    def parse(data) -> tuple[dict, list[str]]:
        r = RewriteIn.model_validate(data)
        new = SegmentIn(
            component=seg["component"], start=seg["start"], end=seg["end"], scene=seg.get("scene", ""),
            text=r.text, spoken=r.spoken, spoken_roman=r.spoken_roman,
        )
        notes = fix_segments([new], language)
        problems = check_segment(
            index, new, language=language, project_name=project_name,
            pronunciation=pronunciation, allowed_claims=allowed_claims, claim_ctx=claim_ctx,
        )
        n = word_count(new.text)
        if mode == "rewrite" and new.text.strip() == seg["text"].strip() and new.spoken.strip() == seg["spoken"].strip():
            problems.append("The line is unchanged; rewrite it.")
        if mode == "shorter" and n >= original_words:
            problems.append(f"The line still has {n} words; it must be shorter than {original_words}.")
        if mode == "longer" and n <= original_words:
            problems.append(f"The line has {n} words; it must be longer than {original_words}.")
        if problems:
            raise ReplyError(problems)
        out = {**seg, "text": new.text, "spoken": new.spoken, "spoken_roman": new.spoken_roman}
        if mode == "rewrite":
            out["rewrite_note"] = (r.note or "").strip() or None
        return out, notes

    return parse


async def rewrite_segment(
    seg: dict,
    *,
    index: int,
    mode: str,
    target: int,
    language: str,
    pronunciation: str | None,
    project_name: str | None,
    project_facts_md: str | None,
    allowed_claims: set[str] | None,
    instruction: str | None = None,
    on_result=None,
    chat_fn=None,
) -> tuple[dict, list[str], list]:
    """Returns (rewritten segment, number auto-fix notes, ChatResults)."""
    kwargs = {"chat_fn": chat_fn} if chat_fn else {}
    (new_seg, notes), results = await call_json(
        build_messages(
            seg, mode=mode, target=target, language=language, pronunciation=pronunciation,
            project_name=project_name, project_facts_md=project_facts_md, instruction=instruction,
        ),
        json_schema=REWRITE_SCHEMA,
        schema_name="rewrite",
        parse=make_parser(
            seg, mode=mode, index=index, language=language, project_name=project_name,
            pronunciation=pronunciation, allowed_claims=allowed_claims,
            claim_ctx=quality.claim_context(None, [project_facts_md or ""]),
        ),
        on_result=on_result,
        temperature=0.4,
        max_tokens=2000,
        **kwargs,
    )
    return new_seg, notes, results
