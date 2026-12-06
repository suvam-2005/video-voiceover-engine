"""Change 2: reel-style script — one continuous story (REEL_STYLE.md on top of SKILL.md).

System prompt = SKILL.md + REEL_STYLE.md + reel_addendum.md (read from disk every call).
Hard rules (retry): structure (hook first, CTA last, exactly one tagline/aside/CTA, beat rules),
no "Welcome to…" opening, REEL_STYLE section 7 claims only when the facts state them, plus the
per-line checks shared with the synced style (reputation words, pronunciation, scripts).
Soft rules (warnings): >= 4 concrete specifics, price in the first ~10% when given, word budget."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.json_call import ReplyError
from app.pipeline.claims import facts_values_text
from app.pipeline.factcheck import extract_numbers
from app.pipeline import quality
from app.pipeline.script import _LATIN, _strip_addresses, check_segment, pronunciation_section, tone_section, word_count

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

SPEAK_FROM = 1.2  # music has its full-level moment first
END_MARGIN = 1.5  # speech ends 1-2 s before the video does
BEAT_S = 1.5
MAX_BEATS = 2
MIN_WINDOW = 4.0
DEFAULT_WPS = {"english": 3.0, "hinglish": 2.9, "hindi": 2.8}

PARTS = ("hook", "offer", "proof", "location", "aside", "kicker", "tagline", "cta", "beat")
Part = Literal["hook", "offer", "proof", "location", "aside", "kicker", "tagline", "cta", "beat"]

REEL_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["hook_formula", "central_proposition", "lines", "accuracy_notes"],
    "properties": {
        "hook_formula": {"type": "string"},
        "central_proposition": {"type": "string"},
        "lines": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["part", "text", "spoken", "spoken_roman"],
            "properties": {
                "part": {"type": "string", "enum": list(PARTS)},
                "text": {"type": "string"}, "spoken": {"type": "string"},
                "spoken_roman": {"type": ["string", "null"]},
            }}},
        "accuracy_notes": {"type": "array", "items": {"type": "string"}},
    },
}


class ReelLine(BaseModel):
    part: Part
    text: str = Field(min_length=1)
    spoken: str = Field(min_length=1)
    spoken_roman: str | None = None


class ReelIn(BaseModel):
    hook_formula: str = ""
    central_proposition: str = ""
    lines: list[ReelLine] = Field(min_length=3)
    accuracy_notes: list[str] = []


class ReelBudgetError(Exception):
    pass


@dataclass
class ReelBudget:
    video_seconds: float
    speak_from: float
    speak_until: float
    speak_seconds: float
    words_per_second: float
    word_budget: int
    beat_seconds: float
    max_beats: int

    def as_dict(self) -> dict:
        return asdict(self)


def reel_budget(duration_s: float, language: str, measured_wps: float | None = None,
                wps_factor: float = 1.0) -> ReelBudget:
    """`wps_factor`: the Mood's small speed change (calm slower, energetic faster), applied to the
    learned (or default) rate."""
    until = round(duration_s - END_MARGIN, 2)
    window = round(until - SPEAK_FROM, 2)
    if window < MIN_WINDOW:
        raise ReelBudgetError(f"This video is too short for a reel voiceover ({duration_s:.1f} s).")
    wps = (measured_wps or DEFAULT_WPS[language]) * (wps_factor or 1.0)
    max_beats = 0 if window < 15 else (1 if window < 40 else MAX_BEATS)
    # Plan for one beat (when allowed); it's taken out of the speaking time.
    words = round((window - (BEAT_S if max_beats else 0)) * wps)
    return ReelBudget(round(duration_s, 2), SPEAK_FROM, until, window, round(wps, 2), words, BEAT_S, max_beats)


def system_prompt() -> str:
    parts = [(PROMPTS / n).read_text(encoding="utf-8").strip() for n in ("SKILL.md", "REEL_STYLE.md", "reel_addendum.md")]
    return "\n\n---\n\n".join(parts) + "\n"


def property_summary(scenes: list[dict]) -> str:
    """What the property is, from the scene list (no timings: lines are not synced to scenes)."""
    seen, out = set(), []
    for s in scenes:
        key = s.get("label", "").lower()
        if key and key not in seen:
            seen.add(key)
            out.append(f"- {s.get('label')}: {s.get('what_is_shown', '')}")
    return "\n".join(out[:25]) or "- (no scene list)"


HINGLISH_HINT = ('Hinglish here means HINDI-LED Hinglish: Hindi sentence structure, verbs, connectors and feelings; English only for property terms and everyday English words (BHK, apartment, penthouse, sea view, clubhouse, location, site visit, WhatsApp). About 60% of the words in Hindi (under 50% is sent back).')


def build_brief(*, icp: dict, language: str, budget: ReelBudget, scenes: list[dict], project_facts_md: str,
                supplement: dict | None, supplement_labels: dict, cta_label: str, contact: str,
                pronunciation: str | None, project_name: str | None, extra_direction: str | None = None,
                previous: dict | None = None, instruction: str | None = None, tone: str | None = None,
                avoid: dict | None = None) -> str:
    numbers = {"video_seconds": budget.video_seconds, "speak_seconds": budget.speak_seconds,
               "word_budget": budget.word_budget, "words_per_second": budget.words_per_second,
               "max_beats": budget.max_beats, "beat_seconds": budget.beat_seconds}
    parts = [
        "# Brief", "", "## Audience (ICP)", f"{icp['name']}. Focus: {icp['focus']}", "",
        "## Language", f"`{language}`" + (f" — {HINGLISH_HINT}" if language == "hinglish" else ""), "", "## Length", "```json", json.dumps(numbers, indent=2), "```", "",
        "## What the property is (from the video; do NOT time lines to it)", property_summary(scenes), "",
        "## Call to action", f"Campaign objective / CTA: {cta_label}", f"Contact to show or say: {contact}",
    ]
    parts += tone_section(tone)
    parts += quality.avoid_section(avoid)
    parts += pronunciation_section(pronunciation, project_name)
    parts += ["", "## Project facts (video_generation.md)", "", project_facts_md.strip()]
    if supplement:
        parts += ["", "## Added by the marketer (missing from the file above)", ""]
        parts += [f"- {supplement_labels.get(k, k)}: {v}" for k, v in supplement.items() if v]
    if extra_direction:
        parts += ["", "## Extra direction from the requester", "", f"> {extra_direction}", "",
                  "Follow it unless it breaks the facts or compliance rules; then say so in `accuracy_notes`."]
    if previous:
        lines = [{"part": l.get("part"), "text": l.get("text")} for l in previous.get("lines", [])]
        parts += ["", "## Previous version (regenerate)", f"Hook formula used: {previous.get('hook_formula', '')}",
                  "```json", json.dumps(lines, ensure_ascii=False, indent=2), "```", ""]
        parts += ([f"Apply this change, keep what was not mentioned:", f"> {instruction}"] if instruction else
                  ["Write a clearly different version: a different hook formula or angle, same facts."])
    return "\n".join(parts) + "\n"


# --- REEL_STYLE section 7: claims allowed only when the facts state them -----------------

CLAIM_RULES: list[tuple[str, re.Pattern, re.Pattern | None]] = [
    ("limited inventory", re.compile(
        r"limited (inventory|units|homes|flats)|only \w+ (units|homes|flats|apartments) left|few (units|homes) left|"
        r"selling fast|last few (units|homes)|लिमिटेड", re.I),
     re.compile(r"limited|units left|inventory|sold out|\d+\s*(units|homes|flats)", re.I)),
    ("pre-launch / launch offer", re.compile(r"pre-?launch|launch (offer|price)|प्री-?लॉन्च", re.I),
     re.compile(r"pre-?launch|launch (offer|price)", re.I)),
    ("record claim", re.compile(
        r"\b(tallest|largest|biggest|highest)\b|\w+'s first\b|first[- ]ever|first of its kind|सबसे (ऊँचा|ऊंचा|बड़ा)", re.I),
     re.compile(r"tallest|largest|biggest|highest|first", re.I)),
    ("investment / appreciation promise", re.compile(
        r"appreciat|great investment|guaranteed returns?|assured returns?|returns? (of|up to)|"
        r"(value|price)s? will (rise|grow|double|go up)|रिटर्न", re.I), None),  # never allowed as a promise
    ("offer / discount", re.compile(r"\bdiscount|\boffers?\b|cashback|free (parking|modular|gold|registration)|"
                                    r"ऑफ़र|ऑफर|डिस्काउंट", re.I),
     re.compile(r"discount|offer|cashback|free", re.I)),
]
WELCOME = re.compile(r"^\s*(welcome to|presenting|introducing|स्वागत|पेश है)", re.I)


def claim_problems(text: str, facts_text: str) -> list[str]:
    out = []
    for name, said, allowed_by in CLAIM_RULES:
        m = said.search(text or "")
        if m and not (allowed_by and allowed_by.search(facts_text or "")):
            out.append(f'"{m.group(0)}" is a {name} claim the project facts don\'t support. Remove it.')
    return out


def check_reel(script: ReelIn, *, language: str, project_name: str | None, pronunciation: str | None,
               allowed_claims: set[str] | None, facts_sources: list[str], max_beats: int,
               claim_ctx: dict | None = None, avoid: dict | None = None, neutral: set[str] | None = None) -> None:
    """Rules worth a retry. `claim_ctx`: developer + the developer's own claims; `avoid`: hooks and
    taglines already used in the project."""
    problems: list[str] = []
    parts = [l.part for l in script.lines]
    if parts[0] != "hook":
        problems.append("The first line must be the hook.")
    if parts[-1] != "cta":
        problems.append("The last line must be the CTA (one action, no facts after it).")
    for p in ("tagline", "aside", "cta"):
        if parts.count(p) != 1:
            problems.append(f"There must be exactly one {p} line (found {parts.count(p)}).")
    if "hook" in parts and parts.count("hook") > 1:
        problems.append("Use a single hook line.")
    beats = [i for i, p in enumerate(parts) if p == "beat"]
    if len(beats) > max_beats:
        problems.append(f"Use at most {max_beats} [BEAT] pause(s) for this length.")
    if any(i in (0, len(parts) - 1) or (i + 1 < len(parts) and parts[i + 1] == "beat") for i in beats):
        problems.append("A [BEAT] can't be first, last or next to another [BEAT].")
    if "tagline" in parts and "cta" in parts and parts.index("tagline") > parts.index("cta"):
        problems.append("The tagline comes before the CTA.")
    first = next((l for l in script.lines if l.part != "beat"), None)
    if first and (WELCOME.search(first.text) or WELCOME.search(first.spoken)):
        problems.append('Never open with "Welcome to…" or "Presenting…". Start with a hook formula.')

    facts_text = facts_values_text(facts_sources)
    for i, line in enumerate(script.lines, 1):
        if line.part == "beat":
            continue
        problems += check_segment(i, line, language=language, project_name=project_name,
                                  pronunciation=pronunciation, allowed_claims=allowed_claims, claim_ctx=claim_ctx)
        if language == "hindi" and _LATIN.search(_strip_addresses(line.text)):
            latin = sorted(set(re.findall(r"[A-Za-z][A-Za-z'.-]*", _strip_addresses(line.text))))[:6]
            problems.append(f"Line {i}: Hindi `text` must be in Devanagari too (only website/email addresses may "
                            f"use Latin letters). Found: {', '.join(latin)}.")
        for pr in claim_problems(f"{line.text} {line.spoken} {line.spoken_roman or ''}", facts_text):
            problems.append(f"Line {i}: {pr}")
    hook = next((l.text for l in script.lines if l.part == "hook"), None)
    tagline = next((l.text for l in script.lines if l.part == "tagline"), None)
    problems += quality.variety_problems(hook, tagline, avoid)
    if language == "hinglish":
        problems += quality.hinglish_problems([l.spoken for l in script.lines if l.part != "beat"], neutral)
    if problems:
        raise ReplyError(problems)


def reel_warnings(script: ReelIn, budget: ReelBudget, facts: dict | None) -> list[str]:
    lines = [l for l in script.lines if l.part != "beat"]
    words = sum(word_count(l.text) for l in lines)
    out = []
    if budget.word_budget and abs(words - budget.word_budget) / budget.word_budget > 0.10:
        out.append(f"Script is {words} words; the budget is {budget.word_budget}.")
    specifics = sum(quality.count_specifics(l.text) for l in lines if l.part in ("offer", "proof", "location"))
    if specifics < 4:
        out.append(f"Only {specifics} concrete numbers or specifics (REEL_STYLE asks for at least 4).")
    price = (facts or {}).get("price_payment")
    if price:
        price_numbers = {f.value for f in extract_numbers(price)}
        seen, early = 0, False
        limit = max(1, int(words * 0.15))
        for l in lines:
            for f in extract_numbers(l.text):
                if f.value in price_numbers and seen <= limit:
                    early = True
            seen += word_count(l.text)
        if not early:
            out.append("The price is given in the facts but isn't in the first ~10% of the script.")
    return out


MIN_FILL = 0.85  # a script under 85% of the word budget gets one lengthen rewrite


def too_short(words: int, budget: ReelBudget) -> bool:
    return bool(budget.word_budget) and words < budget.word_budget * MIN_FILL


def lengthen_messages(system: str, brief: str, script: dict, words: int, budget_words: int) -> list[dict]:
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": brief + (
            f"\n\n## Lengthen\nThe script below is {words} words but must fill the time: rewrite it to about "
            f"{budget_words} words in `text`. Keep the hook, the tagline, the aside, the CTA, the beats and every "
            f"rule above. Add length only with facts from the project facts that are not used yet, or with "
            f"emotional or sensory phrasing that states nothing checkable. Never invent facts, places, distances "
            f"or amenities to fill time.\n"
            f"```json\n{json.dumps(script, ensure_ascii=False, indent=2)}\n```")},
    ]


def shorten_messages(system: str, brief: str, script: dict, target_words: int, measured_s: float,
                     window_s: float) -> list[dict]:
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": brief + (
            f"\n\n## Shorten\nThe script below took {measured_s:.1f} s to speak but only {window_s:.1f} s are "
            f"available. Rewrite it to about {target_words} words in `text`, keeping the hook, the tagline, the "
            f"aside, the CTA, the beats and every rule above. Cut whole phrases rather than cramming.\n"
            f"```json\n{json.dumps(script, ensure_ascii=False, indent=2)}\n```")},
    ]
