"""Timing numbers for the script brief (BUILD_SPEC.md → Exact length matching)."""

from dataclasses import asdict, dataclass

SPEAK_FROM = 0.3
END_MARGIN = 1.0
MIN_WINDOW = 2.0

# Starting speaking rates (words per second). Phase 4 replaces these with measured averages.
DEFAULT_WPS = {"english": 2.5, "hinglish": 2.3, "hindi": 2.2}


class BudgetError(Exception):
    """The video can't hold a voiceover; worded for the user."""


@dataclass
class Budget:
    video_seconds: float
    speak_from: float
    speak_until: float
    speaking_seconds: float
    words_per_second: float
    word_budget: int
    hook_seconds: float
    selling_points_min: int
    selling_points_max: int

    def as_dict(self) -> dict:
        return asdict(self)


def compute_budget(duration_s: float, language: str, measured_wps: float | None = None) -> Budget:
    speak_until = round(duration_s - END_MARGIN, 1)
    window = round(speak_until - SPEAK_FROM, 1)
    if window < MIN_WINDOW:
        raise BudgetError(
            f"This video is too short for a voiceover ({duration_s:.1f} s). It needs at least "
            f"{MIN_WINDOW + SPEAK_FROM + END_MARGIN:.1f} s."
        )
    wps = measured_wps or DEFAULT_WPS[language]
    hook = round(min(10.0, max(3.0, duration_s * 0.10)), 1)
    hook = min(hook, window)
    lo = max(1, round(2 * duration_s / 60))
    hi = max(lo, round(3 * duration_s / 60))
    return Budget(
        video_seconds=round(duration_s, 2),
        speak_from=SPEAK_FROM,
        speak_until=speak_until,
        speaking_seconds=window,
        words_per_second=round(wps, 2),
        word_budget=round(window * wps),
        hook_seconds=hook,
        selling_points_min=lo,
        selling_points_max=hi,
    )
