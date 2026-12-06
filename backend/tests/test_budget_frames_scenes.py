import pytest

from app.ai.json_call import ReplyError
from app.pipeline.budget import BudgetError, compute_budget
from app.pipeline.frames import choose_times
from app.pipeline.scenes import summary, tidy_scenes

# --- budget -------------------------------------------------------------------------


def test_budget_60s_english():
    b = compute_budget(60, "english")
    assert (b.speak_from, b.speak_until, b.speaking_seconds) == (0.3, 59.0, 58.7)
    assert b.word_budget == round(58.7 * 2.5)
    assert b.hook_seconds == 6.0
    assert (b.selling_points_min, b.selling_points_max) == (2, 3)


def test_budget_rates_per_language_and_measured_override():
    assert compute_budget(60, "hinglish").words_per_second == 2.3
    assert compute_budget(60, "hindi").words_per_second == 2.2
    assert compute_budget(60, "hindi", measured_wps=2.05).words_per_second == 2.05


def test_hook_clamped_3_to_10_s():
    assert compute_budget(15, "english").hook_seconds == 3.0
    assert compute_budget(240, "english").hook_seconds == 10.0


def test_selling_points_scale_with_length():
    b = compute_budget(120, "english")
    assert (b.selling_points_min, b.selling_points_max) == (4, 6)
    b = compute_budget(10, "english")
    assert (b.selling_points_min, b.selling_points_max) == (1, 1)


def test_too_short_video_refused():
    with pytest.raises(BudgetError):
        compute_budget(3.0, "english")


# --- frame times --------------------------------------------------------------------


def test_fallback_every_3s_without_scene_changes():
    assert choose_times(10, []) == [0, 3, 6, 9]


def test_scene_changes_first_and_fallbacks_kept_1s_away():
    times = choose_times(10, [3.4, 6.5])
    assert times == [0, 3.4, 6.5, 9]  # 3 and 6 dropped: within 1 s of a scene change


def test_close_scene_changes_deduplicated():
    # 1.3 and 1.9 are within 1 s of 1.0, so dropped. Fallbacks 0 and 3 are exactly 1 s away, so kept.
    assert choose_times(5, [1.0, 1.3, 1.9, 4.0]) == [0, 1.0, 3, 4.0]


def test_capped_at_40():
    times = choose_times(300, [i * 0.5 + 0.25 for i in range(600)])
    assert len(times) == 40
    times = choose_times(300, [])
    assert len(times) == 40 and times[0] == 0


# --- scenes -------------------------------------------------------------------------


def S(start, end, label="x"):
    return {"start": start, "end": end, "label": label, "what_is_shown": f"{label} shot"}


def test_scenes_made_contiguous_and_clamped():
    out = tidy_scenes([S(0.5, 4, "aerial"), S(5, 9, "lobby"), S(9, 25, "pool")], 20)
    assert out[0]["start"] == 0 and out[-1]["end"] == 20
    assert out[0]["end"] == out[1]["start"] == 4.5
    assert out[1]["end"] == out[2]["start"] == 9


def test_scenes_sorted_and_slivers_merged():
    out = tidy_scenes([S(5, 10, "b"), S(0, 5, "a"), S(10, 10.1, "sliver")], 10.1)
    assert [s["label"] for s in out] == ["a", "b"]
    assert out[-1]["end"] == 10.1


def test_scenes_all_invalid_raises():
    with pytest.raises(ReplyError):
        tidy_scenes([S(5, 4)], 10)


def test_scene_summary():
    scenes = [S(0, 1, "aerial view"), S(1, 2, "lobby"), S(2, 3, "pool"), S(3, 4, "lobby"), S(4, 5, "2 BHK interior"), S(5, 6, "kitchen")]
    assert summary(scenes) == "found 6 scenes (aerial view, lobby, pool, 2 BHK interior…)"
