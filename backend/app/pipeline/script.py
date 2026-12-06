"""Qwen call 2: write the script. System prompt = SKILL.md + engine_addendum.md."""

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.json_call import ReplyError
from app.pipeline.budget import Budget
from app.pipeline import quality
from app.pipeline.claims import unsupported_claims
from app.pipeline.factcheck import URL_OR_EMAIL

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

COMPONENTS = (
    "hook",
    "audience_connection",
    "project_introduction",
    "value_demonstration",
    "proof_and_reassurance",
    "call_to_action",
)
Component = Literal[
    "hook", "audience_connection", "project_introduction",
    "value_demonstration", "proof_and_reassurance", "call_to_action",
]

SCRIPT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["hook_category", "hook_reason", "central_proposition", "segments", "accuracy_notes"],
    "properties": {
        "hook_category": {"type": "string"},
        "hook_reason": {"type": "string"},
        "central_proposition": {"type": "string"},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["component", "start", "end", "scene", "text", "spoken", "spoken_roman"],
                "properties": {
                    "component": {"type": "string", "enum": list(COMPONENTS)},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "scene": {"type": "string"},
                    "text": {"type": "string"},
                    "spoken": {"type": "string"},
                    "spoken_roman": {"type": ["string", "null"]},
                },
            },
        },
        "accuracy_notes": {"type": "array", "items": {"type": "string"}},
    },
}


class SegmentIn(BaseModel):
    component: Component
    start: float
    end: float
    scene: str
    text: str = Field(min_length=1)
    spoken: str = Field(min_length=1)
    spoken_roman: str | None = None


class ScriptIn(BaseModel):
    hook_category: str = Field(min_length=1)
    hook_reason: str = ""
    central_proposition: str = ""
    segments: list[SegmentIn] = Field(min_length=2)
    accuracy_notes: list[str] = []


def system_prompt() -> str:
    """SKILL.md word for word, then the engine addendum. Read from disk on every call."""
    skill = (PROMPTS / "SKILL.md").read_text(encoding="utf-8")
    addendum = (PROMPTS / "engine_addendum.md").read_text(encoding="utf-8")
    return f"{skill.rstrip()}\n\n---\n\n{addendum.strip()}\n"


LANGUAGE_NAMES = {"english": "English", "hindi": "Hindi", "hinglish": "Hinglish"}


HINGLISH_HINT = ('Hinglish here means HINDI-LED Hinglish: Hindi sentence structure, verbs, connectors and feelings; English only for property terms and everyday English words (BHK, apartment, penthouse, sea view, clubhouse, location, site visit, WhatsApp). About 60% of the words in Hindi (under 50% is sent back).')


def build_brief(
    *,
    icp: dict,
    language: str,
    budget: Budget,
    scenes: list[dict],
    project_facts_md: str,
    supplement: dict[str, str] | None,
    supplement_labels: dict[str, str],
    cta_label: str,
    contact: str,
    pronunciation: str | None,
    project_name: str | None,
    previous: dict | None = None,
    instruction: str | None = None,
    extra_direction: str | None = None,
    tone: str | None = None,
    avoid: dict | None = None,
) -> str:
    """`previous` is set for a Phase 5 Regenerate (see regenerate_section)."""
    numbers = {
        "video_seconds": budget.video_seconds,
        "speak_from": budget.speak_from,
        "speak_until": budget.speak_until,
        "hook_seconds": budget.hook_seconds,
        "selling_points": f"{budget.selling_points_min}-{budget.selling_points_max}"
        if budget.selling_points_max > budget.selling_points_min
        else str(budget.selling_points_min),
        "word_budget": budget.word_budget,
        "words_per_second": budget.words_per_second,
    }
    parts = [
        "# Brief",
        "",
        "## Audience (ICP)",
        f"{icp['name']}. Focus: {icp['focus']}",
        "",
        "## Language",
        f"`{language}` ({LANGUAGE_NAMES[language]})" + (f" — {HINGLISH_HINT}" if language == "hinglish" else ""),
        "",
        "## Length and timing",
        "```json",
        json.dumps(numbers, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Scene list (from the actual video)",
        "```json",
        json.dumps(scenes, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Call to action",
        f"Campaign objective / CTA: {cta_label}",
        f"Contact to show or say: {contact}",
    ]
    parts += tone_section(tone)
    parts += quality.avoid_section(avoid)
    parts += pronunciation_section(pronunciation, project_name)
    parts += ["", "## Project facts (video_generation.md)", "", project_facts_md.strip()]
    if supplement:
        parts += ["", "## Added by the marketer (missing from the file above)", ""]
        parts += [f"- {supplement_labels.get(k, k)}: {v}" for k, v in supplement.items() if v]
    if extra_direction:
        parts += [
            "", "## Extra direction from the requester", "", f"> {extra_direction}", "",
            "Follow it unless it breaks the facts rules in the addendum (for example a claim the project facts "
            "don't support). If it does, follow the rules and say so in `accuracy_notes`.",
        ]
    if previous:
        parts += regenerate_section(previous, instruction)
    return "\n".join(parts) + "\n"


def regenerate_section(previous: dict, instruction: str | None) -> list[str]:
    """Phase 5 Regenerate: the previous script, plus "apply this note" (Send) or
    "write a clearly different version" (Skip)."""
    lines = [
        {"component": s["component"], "start": s["start"], "end": s["end"], "text": s["text"]}
        for s in previous.get("segments", [])
    ]
    hook = previous.get("hook_category", "")
    out = [
        "",
        "## Previous version (regenerate)",
        f"Opening (hook category) used: {hook}",
        "```json",
        json.dumps(lines, ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    if instruction:
        out += [
            "Apply this change, keep what was not mentioned:",
            f"> {instruction}",
            "",
            "Follow the change unless it breaks the facts rules in the addendum (for example a claim the project "
            "facts don't support). If it does, follow the rules and say so in `accuracy_notes`.",
        ]
    else:
        out += [
            "Write a clearly different version: different hook category or angle, same facts. "
            f'Do not reuse the opening "{hook}" unless no other supported category exists; if you must, '
            "take a clearly different angle and say so in `accuracy_notes`.",
        ]
    return out


# --- Checks on the reply -------------------------------------------------------

_LATIN = re.compile(r"[A-Za-z]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def _strip_addresses(s: str) -> str:
    return URL_OR_EMAIL.sub(" ", s)


def check_reply(
    script: ScriptIn,
    *,
    language: str,
    project_name: str | None,
    pronunciation: str | None,
    allowed_claims: set[str] | None = None,
    claim_ctx: dict | None = None,
    avoid: dict | None = None,
    neutral: set[str] | None = None,
) -> None:
    """Rules worth a retry. Raises ReplyError listing every problem.
    `allowed_claims`: claim-word groups the project facts state (None = skip that check).
    `claim_ctx`: developer + the developer's own claims (quality.claim_context); `avoid`: recent hooks."""
    problems: list[str] = []
    segs = script.segments
    if segs[0].component != "hook":
        problems.append("The first segment must be the hook.")
    if segs[-1].component != "call_to_action":
        problems.append("The last segment must be the call_to_action.")

    if language == "hinglish" and not any(_DEVANAGARI.search(s.spoken) for s in segs):
        problems.append(
            "Hinglish `spoken` is all in Roman letters. In `spoken`, write the Hindi words in Devanagari and keep "
            "only English property words (BHK, clubhouse, RERA, the project name) in English letters. "
            "`spoken_roman` is the all-Roman form."
        )

    for i, s in enumerate(segs, 1):
        problems += check_segment(
            i, s, language=language, project_name=project_name,
            pronunciation=pronunciation, allowed_claims=allowed_claims, claim_ctx=claim_ctx,
        )
    problems += quality.variety_problems(segs[0].text if segs[0].component == "hook" else None, None, avoid)
    if language == "hinglish":
        problems += quality.hinglish_problems([s.spoken for s in segs], neutral)
    if problems:
        raise ReplyError(problems)


def check_segment(
    i: int,
    s: "SegmentIn",
    *,
    language: str,
    project_name: str | None,
    pronunciation: str | None,
    allowed_claims: set[str] | None = None,
    claim_ctx: dict | None = None,
) -> list[str]:
    """Per-line rules (shared by the script reply and the shorten/extend rewrite).
    Number formats are fixed by code (spoken_numbers.fix_segments), never checked here.
    Every path that accepts a line comes through here, so the written spelling is restored here too."""
    keep_written_spelling(s, pronunciation, project_name)
    problems: list[str] = []
    if claim_ctx:
        problems += [f"Segment {i}: {p}" for p in quality.attribution_problems(s.text, **claim_ctx)]
    if allowed_claims is not None:
        words: list[str] = []
        for form in filter(None, [s.text, s.spoken, s.spoken_roman]):
            for w in unsupported_claims(form, allowed_claims):
                if w.lower() not in (x.lower() for x in words):
                    words.append(w)
        for w in words:
            problems.append(
                f"Segment {i}: \"{w}\" is a quality or reputation word that the project facts don't state. "
                "Remove it from text and spoken."
            )
    spoken = _strip_addresses(s.spoken)
    if language == "hindi" and _LATIN.search(spoken):
        latin = sorted(set(re.findall(r"[A-Za-z][A-Za-z'.-]*", spoken)))[:6]
        problems.append(
            f"Segment {i}: Hindi `spoken` must be all Devanagari (only website/email addresses may use "
            f"Latin letters). Found: {', '.join(latin)}."
        )
    if language == "hinglish":
        if not s.spoken_roman or not s.spoken_roman.strip():
            problems.append(f"Segment {i}: Hinglish needs `spoken_roman`.")
        elif _DEVANAGARI.search(_strip_addresses(s.spoken_roman)):
            problems.append(f"Segment {i}: `spoken_roman` must use Roman letters only.")
    elif s.spoken_roman:
        problems.append(f"Segment {i}: `spoken_roman` must be null unless the language is hinglish.")
    for word, sound in pronunciation_entries(pronunciation, project_name):
        for form in filter(None, [s.spoken, s.spoken_roman]):
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", form, re.I):
                problems.append(
                    f"Segment {i}: `spoken` uses the normal spelling \"{word}\"; "
                    f"spell it as the pronunciation guide says (\"{sound}\")."
                )
                break
    return problems


def pronunciation_entries(pronunciation: str | None, project_name: str | None) -> list[tuple[str, str]]:
    """The pronunciation guide as (word, how to write it in `spoken`) pairs.
    "Word = sound" entries (separated by ; or new lines) apply to any word; text without "=" is how
    to say the project name (the original meaning of the field)."""
    p = (pronunciation or "").strip()
    if not p:
        return []
    if "=" in p:
        out = []
        for part in re.split(r"[;\n]+", p):
            if "=" in part:
                word, sound = (x.strip().strip("\"'“”‘’").strip() for x in part.split("=", 1))
                if word and sound and word.lower() != sound.lower():
                    out.append((word, sound))
        return out
    if project_name and p.lower() != project_name.strip().lower():
        return [(project_name, p)]
    return []


def _sound_pattern(sound: str) -> re.Pattern:
    """The pronunciation spelling as written in any case, with or without its hyphens/spaces
    ("kan-DOH-lim", "Kan-Doh-Lim", "kanDOHlim", "kan DOH lim")."""
    pieces = [re.escape(p) for p in re.split(r"[\s\-‐–]+", sound.strip()) if p]
    return re.compile(r"(?<!\w)" + r"[\s\-‐–]?".join(pieces) + r"(?!\w)", re.I)


def keep_written_spelling(s, pronunciation: str | None, project_name: str | None) -> list[str]:
    """A pronunciation guide changes only what the voice says (`spoken`, `spoken_roman`). If the
    pronunciation spelling leaked into the written `text`, put the normal spelling back.
    Fixed by code, never retried. Returns notes for what changed."""
    notes = []
    for word, sound in pronunciation_entries(pronunciation, project_name):
        if sound.lower() in word.lower():
            continue  # e.g. "Riva = Riva Bay": restoring would loop on the word itself
        # the sound written together can be the word itself: leave exact matches alone
        new = _sound_pattern(sound).sub(lambda m: m.group(0) if m.group(0) == word else word, s.text or "")
        if new != (s.text or ""):
            s.text = new
            notes.append(f'Written text: "{sound}" → "{word}" (the pronunciation guide is for the voice only).')
    return notes


def tone_section(tone: str | None) -> list[str]:
    """The Mood's script tone: how the script feels. The ICP still decides the facts and benefits."""
    if not tone:
        return []
    return ["", "## Tone for this video", tone,
            "This sets only how the script feels. The audience (ICP) still decides which facts and benefits lead, "
            "and every facts and compliance rule still applies."]


def pronunciation_section(pronunciation: str | None, project_name: str | None) -> list[str]:
    entries = pronunciation_entries(pronunciation, project_name)
    if not entries:
        return []
    out = ["", "## Pronunciation guide"]
    for word, sound in entries:
        out.append(f"- \"{word}\" is pronounced \"{sound}\": in every `spoken` (and `spoken_roman`) line write "
                   f"\"{sound}\", never \"{word}\". In `text`, keep the normal spelling \"{word}\".")
    return out


def tidy_timing(segments: list[dict], budget: Budget) -> tuple[list[dict], list[str]]:
    """Sort, clamp to the speaking window and remove overlaps. Returns (segments, notes)."""
    notes: list[str] = []
    segs = sorted((dict(s) for s in segments), key=lambda s: s["start"])
    lo, hi = budget.speak_from, budget.speak_until
    prev_end = lo
    for i, s in enumerate(segs, 1):
        start, end = s["start"], s["end"]
        start = max(start, prev_end, lo)
        end = min(end, hi)
        if end - start < 0.5:
            end = min(hi, start + 0.5)
        if abs(start - s["start"]) > 0.05 or abs(end - s["end"]) > 0.05:
            notes.append(f"Segment {i} timing adjusted from {s['start']:.1f}–{s['end']:.1f} s to {start:.1f}–{end:.1f} s.")
        s["start"], s["end"] = round(start, 2), round(end, 2)
        prev_end = s["end"]
    return segs, notes


def word_count(text: str) -> int:
    return len(text.split())


def timing_warnings(segments: list[dict], budget: Budget) -> list[str]:
    """Not worth a retry: Phase 4 fits length against the real audio."""
    warnings: list[str] = []
    total = sum(word_count(s["text"]) for s in segments)
    if budget.word_budget and abs(total - budget.word_budget) / budget.word_budget > 0.15:
        warnings.append(f"Script is {total} words; the budget is {budget.word_budget}.")
    for i, s in enumerate(segments, 1):
        share = (s["end"] - s["start"]) * budget.words_per_second
        n = word_count(s["text"])
        if share > 0 and n > share * 1.25 and n - share >= 2:
            warnings.append(
                f"Segment {i} has {n} words for {s['end'] - s['start']:.1f} s (about {round(share)} fit)."
            )
    hook = next((s for s in segments if s["component"] == "hook"), None)
    if hook and abs((hook["end"] - hook["start"]) - budget.hook_seconds) > 2:
        warnings.append(f"Hook is {hook['end'] - hook['start']:.1f} s; target {budget.hook_seconds:.1f} s.")
    return warnings
