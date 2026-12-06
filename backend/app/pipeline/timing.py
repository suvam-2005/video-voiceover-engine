"""Timing decisions for voice clips (BUILD_SPEC.md → Exact length matching).
Pure functions, no I/O: the voice pipeline measures, this module decides.

Per clip, comparing its measured length with its slot:
  fits                          → keep (or extend once if more than 25% short)
  up to 10% long                → atempo, exactly as much as needed (≤ 1.10×)
  more than 10% long            → shorten with Qwen and re-voice, up to 2 times
  then still ≤ 15% long         → atempo up to 1.15× and flag (amber)
  then still more               → one stricter shorten (20% under what fits)
  then still more than 15% long → 1.15× + fade out at the slot end, flag red
"""

import math
from dataclasses import dataclass
from enum import Enum

GAP_S = 0.15  # a line may run into the pause after it, but stops this long before the next line
MIN_SLOT_S = 0.5
TEMPO_MAX = 1.10
TEMPO_FLAG_MAX = 1.15
SHORT_RATIO = 0.75  # more than 25% short → extend
MAX_SHORTENS = 2
STRICT_FACTOR = 0.8  # stricter shorten: 20% fewer words than the slot needs
EPS = 1e-6


class Kind(str, Enum):
    KEEP = "keep"
    TEMPO = "tempo"
    SHORTEN = "shorten"
    EXTEND = "extend"
    TEMPO_FLAG = "tempo_flag"
    STRICT_SHORTEN = "strict_shorten"
    FADE = "fade"


@dataclass
class Decision:
    kind: Kind
    tempo: float = 1.0


@dataclass
class FixState:
    shortens: int = 0
    strict_done: bool = False
    extended: bool = False


def slots(starts: list[float], speak_until: float, gap: float = GAP_S) -> list[float]:
    """Seconds each line may use: up to the next line's start minus `gap`; the last runs to speak_until."""
    out: list[float] = []
    for i, start in enumerate(starts):
        limit = starts[i + 1] - gap if i + 1 < len(starts) else speak_until
        out.append(round(max(MIN_SLOT_S, limit - start), 3))
    return out


def decide(measured: float, slot: float, state: FixState) -> Decision:
    ratio = measured / slot
    if ratio <= 1.0 + EPS:
        if ratio < SHORT_RATIO and not state.extended:
            return Decision(Kind.EXTEND)
        return Decision(Kind.KEEP)
    if ratio <= TEMPO_MAX + EPS:
        return Decision(Kind.TEMPO, round(ratio, 4))
    if state.shortens < MAX_SHORTENS:
        return Decision(Kind.SHORTEN)
    if ratio <= TEMPO_FLAG_MAX + EPS:
        return Decision(Kind.TEMPO_FLAG, round(ratio, 4))
    if not state.strict_done:
        return Decision(Kind.STRICT_SHORTEN)
    return Decision(Kind.FADE, TEMPO_FLAG_MAX)


def words_that_fit(words: int, measured: float, slot: float) -> float:
    """At this take's speaking rate, how many words fill the slot."""
    return words * slot / measured


def shorten_target(words: int, measured: float, slot: float, strict: bool = False) -> int:
    fit = words_that_fit(words, measured, slot)
    target = math.floor(fit * STRICT_FACTOR) if strict else math.floor(fit) - 1
    return max(1, min(target, words - 1))


def extend_target(words: int, measured: float, slot: float) -> int:
    """'Add a few words': aim for about 90% of the slot, at least 2 more words."""
    return max(words + 2, math.floor(words_that_fit(words, measured, slot) * 0.9))


def keep_extended(new_ratio: float) -> bool:
    """After extending, keep the new take only if it still fits; otherwise go back to the shorter one."""
    return new_ratio <= 1.0 + EPS


def cut_at(slot: float) -> float:
    """Where a too-long clip (already at 1.15×) is faded out."""
    return slot


def update_rate(avg: float | None, samples: int, new_rate: float, n: int) -> tuple[float, int]:
    """Running average of words per second, weighted by number of segments."""
    if not avg or samples <= 0:
        return round(new_rate, 4), n
    total = samples + n
    return round((avg * samples + new_rate * n) / total, 4), total
