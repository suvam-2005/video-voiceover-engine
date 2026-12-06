import pytest

from app.pipeline import timing
from app.pipeline.timing import FixState, Kind, decide


# --- slots ---------------------------------------------------------------------------

def test_slots_run_into_the_pause_but_stop_before_the_next_line():
    # Lines start at 0.3, 5.0 and 12.0; speaking window ends at 29.0.
    assert timing.slots([0.3, 5.0, 12.0], 29.0) == [4.55, 6.85, 17.0]


def test_slot_has_a_minimum():
    assert timing.slots([3.0, 3.2], 10.0)[0] == timing.MIN_SLOT_S


# --- decide: the spec's thresholds ---------------------------------------------------

def d(measured, slot=10.0, **state):
    return decide(measured, slot, FixState(**state))


def test_fits():
    assert d(9.0).kind == Kind.KEEP
    assert d(10.0).kind == Kind.KEEP  # exactly the slot


def test_up_to_10_percent_long_is_sped_up_exactly():
    r = d(10.5)
    assert r.kind == Kind.TEMPO and r.tempo == pytest.approx(1.05)
    assert d(11.0).kind == Kind.TEMPO and d(11.0).tempo == pytest.approx(1.10)  # boundary: still atempo


def test_more_than_10_percent_long_is_shortened_twice():
    assert d(11.01).kind == Kind.SHORTEN
    assert d(13.0, shortens=1).kind == Kind.SHORTEN
    assert d(13.0, shortens=2).kind != Kind.SHORTEN


def test_after_two_shortens_up_to_15_percent_is_tempo_and_flag():
    r = d(11.4, shortens=2)
    assert r.kind == Kind.TEMPO_FLAG and r.tempo == pytest.approx(1.14)
    assert d(11.5, shortens=2).kind == Kind.TEMPO_FLAG  # boundary 1.15


def test_still_over_15_percent_gets_one_stricter_shorten_before_any_fade():
    assert d(11.6, shortens=2).kind == Kind.STRICT_SHORTEN
    r = d(11.6, shortens=2, strict_done=True)
    assert r.kind == Kind.FADE and r.tempo == timing.TEMPO_FLAG_MAX


def test_after_a_good_shorten_normal_rules_apply_again():
    assert d(10.8, shortens=1).kind == Kind.TEMPO
    assert d(9.0, shortens=2, strict_done=True).kind == Kind.KEEP


def test_more_than_25_percent_short_is_extended_once():
    assert d(7.4).kind == Kind.EXTEND
    assert d(7.5).kind == Kind.KEEP  # exactly 25% short: fine
    assert d(5.0, extended=True).kind == Kind.KEEP


# --- word targets -------------------------------------------------------------------

def test_shorten_target_fits_the_slot_minus_one_word():
    # 30 words took 12 s in a 10 s slot → 25 words fit → aim for 24.
    assert timing.shorten_target(30, 12.0, 10.0) == 24


def test_strict_shorten_is_20_percent_under_what_fits():
    assert timing.shorten_target(30, 12.0, 10.0, strict=True) == 20


def test_shorten_target_always_cuts_at_least_one_word_and_keeps_one():
    assert timing.shorten_target(10, 10.2, 10.0) == 8  # 9.8 fit → 9 → minus one
    assert timing.shorten_target(10, 10.05, 10.0) == 8  # 9.95 fit → 9 → minus one
    assert timing.shorten_target(5, 5.01, 50.0) == 4  # never longer than the original minus one
    assert timing.shorten_target(2, 50.0, 1.0) == 1  # never below one word


def test_extend_target_adds_a_few_words():
    # 10 words took 5 s in a 10 s slot → 20 fit → aim for 90% of that.
    assert timing.extend_target(10, 5.0, 10.0) == 18
    assert timing.extend_target(10, 7.4, 10.0) == 12  # at least 2 more


def test_keep_extended_only_if_it_fits():
    assert timing.keep_extended(0.98)
    assert not timing.keep_extended(1.02)


# --- the whole loop, simulated -------------------------------------------------------

def simulate(takes: list[float], slot: float = 10.0) -> list[Kind]:
    """Feed successive take lengths through decide() the way voice.py does."""
    state, out, i = FixState(), [], 0
    while True:
        r = decide(takes[i], slot, state)
        out.append(r.kind)
        if r.kind == Kind.SHORTEN:
            state.shortens += 1
        elif r.kind == Kind.STRICT_SHORTEN:
            state.strict_done = True
        elif r.kind == Kind.EXTEND:
            state.extended = True
            if not timing.keep_extended(takes[i + 1] / slot):
                out.append(Kind.KEEP)
                return out
        else:
            return out
        i += 1


def test_loop_long_line_fixed_by_one_shorten():
    assert simulate([12.5, 10.3]) == [Kind.SHORTEN, Kind.TEMPO]


def test_loop_stubborn_line_ends_in_fade():
    assert simulate([13, 12.5, 12.0, 11.8]) == [Kind.SHORTEN, Kind.SHORTEN, Kind.STRICT_SHORTEN, Kind.FADE]


def test_loop_strict_shorten_rescues_it():
    assert simulate([13, 12.5, 12.0, 10.9]) == [Kind.SHORTEN, Kind.SHORTEN, Kind.STRICT_SHORTEN, Kind.TEMPO]


def test_loop_extension_that_runs_long_is_dropped():
    assert simulate([6.0, 10.4]) == [Kind.EXTEND, Kind.KEEP]
    assert simulate([6.0, 9.0]) == [Kind.EXTEND, Kind.KEEP]


# --- learned speaking rate ----------------------------------------------------------

def test_update_rate_running_average_weighted_by_segments():
    assert timing.update_rate(None, 0, 2.4, 6) == (2.4, 6)
    avg, n = timing.update_rate(2.4, 6, 2.0, 4)
    assert n == 10 and avg == pytest.approx(2.24)
