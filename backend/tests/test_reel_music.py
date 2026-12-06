"""Change 2: reel style + background music (no AI, no paid calls; real ffmpeg for the audio)."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.ai.json_call import ReplyError
from app.music import choose
from app.music.mixdown import FADE_S, build_bed, loop_points, mix_voice_and_music
from app.pipeline import reel
from app.pipeline.reel_voice import MAX_TEMPO, fit_plan, reel_instructions, split_parts

# --- music brief ----------------------------------------------------------------------------

ICP = {"id": "family_upgrade", "name": "Family upgrade", "focus": "space"}


def test_music_brief_parses_and_orders_bpm():
    b = choose.parse_brief({"mood": "elegant_cinematic", "energy": 2, "bpm_min": 100, "bpm_max": 80, "reason": " x "})
    assert b == {"mood": "elegant_cinematic", "energy": 2, "bpm_min": 80, "bpm_max": 100, "reason": "x",
                 "source": "qwen"}


def test_music_brief_falls_back_to_the_icp_mood_when_qwen_fails():
    async def broken(*a, **k):
        raise RuntimeError("down")

    brief, results = asyncio.run(choose.music_brief(ICP, "english", 30, [], chat_fn=broken))
    assert brief["mood"] == "feelgood_uplifting" and brief["energy"] == 3 and brief["source"] == "default"
    assert results == []


def test_brief_prompt_mentions_cut_rate_and_default_mood():
    msgs = choose.brief_messages(ICP, "hindi", 60, [{"label": "Lobby", "what_is_shown": "marble"}] * 12)
    user = msgs[1]["content"]
    assert "default mood: feelgood_uplifting" in user and "scene changes per minute: 12.0" in user


# --- track selection ------------------------------------------------------------------------

def tr(tid, mood, bpm=100, energy=3):
    return {"id": tid, "mood": mood, "bpm": bpm, "energy": energy}


TRACKS = [tr("fu-01", "feelgood_uplifting", 118, 4), tr("fu-02", "feelgood_uplifting", 100, 3),
          tr("fu-03", "feelgood_uplifting", 104, 3), tr("fb-01", "warm_acoustic_pop", 96, 3),
          tr("lu-01", "elegant_cinematic", 84, 2)]
BRIEF = {"mood": "feelgood_uplifting", "energy": 3, "bpm_min": 95, "bpm_max": 110}


def test_selection_scores_mood_energy_and_bpm():
    c = choose.select_track(TRACKS, BRIEF, disabled=set(), recent=[], seed="job1")
    assert c.track["id"] in ("fu-02", "fu-03")  # energy 3, in range; fu-01 is energy 4 and 118 BPM


def test_selection_tie_break_is_stable_per_job():
    a = choose.select_track(TRACKS, BRIEF, disabled=set(), recent=[], seed="job-a").track["id"]
    assert all(choose.select_track(TRACKS, BRIEF, disabled=set(), recent=[], seed="job-a").track["id"] == a
               for _ in range(5))
    picks = {choose.select_track(TRACKS, BRIEF, disabled=set(), recent=[], seed=f"job-{i}").track["id"]
             for i in range(30)}
    assert picks == {"fu-02", "fu-03"}  # equal scores: different jobs spread over both


def test_selection_skips_disabled_tracks():
    c = choose.select_track(TRACKS, BRIEF, disabled={"fu-02", "fu-03"}, recent=[], seed="x")
    assert c.track["id"] == "fu-01"


def test_no_repeat_of_the_projects_last_tracks_stays_in_the_mood():
    # every feel-good track was used recently: reuse the least recent one, don't switch mood
    c = choose.select_track(TRACKS, BRIEF, disabled=set(), recent=["fu-02", "fu-03", "fu-01"], seed="x")
    assert c.track["id"] == "fu-01" and "least recent" in c.note


def test_small_mood_smaller_than_the_no_repeat_window_reuses_its_least_recent_track():
    # minimal tech has 5 tracks = the 5-job window; modern confident (a neighbour) has fresh tracks
    si = [tr(f"si-0{i}", "minimal_tech", 120, 3) for i in range(1, 6)]
    fi = [tr(f"fi-0{i}", "modern_confident", 110, 3) for i in range(1, 7)]
    brief = {"mood": "minimal_tech", "energy": 3, "bpm_min": 110, "bpm_max": 125}
    recent = ["si-03", "si-01", "si-05", "si-02", "si-04"]  # newest first: si-04 is the least recent
    c = choose.select_track(si + fi, brief, disabled=set(), recent=recent, seed="job")
    assert c.track["id"] == "si-04" and c.track["mood"] == "minimal_tech" and "least recent" in c.note
    # with one track disabled, the least recent of the remaining ones
    c = choose.select_track(si + fi, brief, disabled={"si-04"}, recent=recent, seed="job")
    assert c.track["id"] == "si-02"
    # the next job (si-04 now newest) moves on to the next least recent
    c = choose.select_track(si + fi, brief, disabled=set(), recent=["si-04"] + recent[:4], seed="job2")
    assert c.track["id"] == "si-02"


def test_nearest_mood_only_when_the_mood_has_no_enabled_track():
    off = {"fu-01", "fu-02", "fu-03"}
    c = choose.select_track(TRACKS, BRIEF, disabled=off, recent=[], seed="x")
    assert c.track["id"] == "fb-01" and "nearest mood" in c.note


def test_only_the_last_five_jobs_count_as_recent():
    recent = ["a", "b", "c", "d", "e", "fu-02"]  # fu-02 is 6th: allowed again
    c = choose.select_track([tr("fu-02", "feelgood_uplifting")], BRIEF, disabled=set(), recent=recent, seed="x")
    assert c.track["id"] == "fu-02" and "best match" in c.note


def test_reuses_the_least_recent_when_everything_was_used():
    tracks = [tr("fu-01", "feelgood_uplifting"), tr("fu-02", "feelgood_uplifting")]
    c = choose.select_track(tracks, BRIEF, disabled=set(), recent=["fu-02", "fu-01"], seed="x")
    assert c.track["id"] == "fu-01" and "least recent" in c.note


def test_no_tracks_means_no_music():
    assert choose.select_track(TRACKS, BRIEF, disabled={t["id"] for t in TRACKS}, recent=[], seed="x") is None


# --- reel budget, checks, warnings -----------------------------------------------------------

def test_reel_budget_window_and_rates():
    b = reel.reel_budget(30.0, "english")
    assert (b.speak_from, b.speak_until, b.speak_seconds) == (1.2, 28.5, 27.3)
    assert b.words_per_second == 3.0 and b.max_beats == 1
    assert b.word_budget == round((27.3 - 1.5) * 3.0)
    assert reel.reel_budget(30, "hinglish").words_per_second == 2.9
    assert reel.reel_budget(30, "hindi").words_per_second == 2.8
    assert reel.reel_budget(60, "hindi", measured_wps=3.2).words_per_second == 3.2
    assert reel.reel_budget(60, "english").max_beats == 2
    assert reel.reel_budget(12, "english").max_beats == 0
    with pytest.raises(reel.ReelBudgetError):
        reel.reel_budget(5, "english")


def L(part, text, spoken=None):
    return {"part": part, "text": text, "spoken": spoken or text, "spoken_roman": None}


GOOD = [L("hook", "Your own 3 BHK in New Town?"), L("beat", "[BEAT]"), L("offer", "Seabreeze has 2 and 3 BHK homes."),
        L("proof", "A rooftop pool. Ready to move."), L("aside", "Honestly, I'd move in tomorrow."),
        L("tagline", "Space to grow."), L("cta", "Book your site visit today.")]
FACTS_SRC = ["Seabreeze, 2 and 3 BHK apartments in New Town, Kolkata. Rooftop pool. Ready to move."]


def check(lines, facts=FACTS_SRC, max_beats=2):
    s = reel.ReelIn.model_validate({"hook_formula": "ICP question", "central_proposition": "x", "lines": lines,
                                    "accuracy_notes": []})
    reel.check_reel(s, language="english", project_name="Seabreeze", pronunciation=None, allowed_claims=set(),
                    facts_sources=facts, max_beats=max_beats)


def problems(lines, **kw) -> str:
    with pytest.raises(ReplyError) as e:
        check(lines, **kw)
    return " ".join(e.value.problems)


def test_good_reel_passes():
    check(GOOD)


def test_cta_must_be_last_and_single():
    assert "last line must be the CTA" in problems(GOOD[:-1] + [GOOD[-1], L("proof", "Pool.")])
    assert "exactly one cta" in problems(GOOD + [L("cta", "Call now.")])


def test_exactly_one_tagline_and_aside():
    assert "exactly one tagline" in problems([l for l in GOOD if l["part"] != "tagline"])
    assert "exactly one aside" in problems(GOOD[:4] + [GOOD[4], GOOD[4]] + GOOD[5:])


def test_no_welcome_opening():
    lines = [L("hook", "Welcome to Seabreeze, New Town.")] + GOOD[1:]
    assert "Welcome to" in problems(lines)


def test_beat_rules():
    assert "at most 0" in problems(GOOD, max_beats=0)
    two = GOOD[:1] + [L("beat", "[BEAT]"), L("beat", "[BEAT]")] + GOOD[2:]
    assert "next to another" in problems(two)


@pytest.mark.parametrize("claim", ["Only 10 units left!", "Pre-launch price ends soon.",
                                   "Kolkata's tallest tower.", "Great investment, prices will double.",
                                   "Launch offer: free modular kitchen."])
def test_section_7_claims_need_the_facts(claim):
    lines = GOOD[:3] + [L("proof", claim)] + GOOD[3:]
    assert "claim the project facts don't support" in problems(lines)


def test_section_7_claim_allowed_when_the_facts_say_it():
    lines = GOOD[:3] + [L("proof", "Pre-launch price for early buyers.")] + GOOD[3:]
    check(lines, facts=FACTS_SRC + ["Pre-launch price available for early buyers."])


def test_appreciation_is_never_promised_even_if_mentioned():
    lines = GOOD[:3] + [L("proof", "Values will double by 2030.")] + GOOD[3:]
    assert "investment / appreciation" in problems(lines, facts=FACTS_SRC + ["Prices will double"])


def test_hindi_text_must_be_devanagari():
    roman = [L("hook", "Kehte hain pehla ghar sapne mein milta hai.", "कहते हैं पहला घर सपने में मिलता है।")]
    lines = roman + [L(l["part"], "रिवेंज़ा", "रिवेंज़ा") for l in GOOD[1:]]
    lines[1] = L("beat", "[BEAT]")
    s = reel.ReelIn.model_validate({"lines": lines})
    with pytest.raises(ReplyError) as e:
        reel.check_reel(s, language="hindi", project_name="Seabreeze", pronunciation=None, allowed_claims=set(),
                        facts_sources=FACTS_SRC, max_beats=2)
    assert "Line 1: Hindi `text` must be in Devanagari" in " ".join(e.value.problems)
    assert not any(p.startswith("Line 2") or p.startswith("Line 3") for p in e.value.problems)


def test_warnings_for_few_specifics_late_price_and_budget():
    s = reel.ReelIn.model_validate({"lines": GOOD})
    b = reel.reel_budget(30, "english")
    w = " ".join(reel.reel_warnings(s, b, {"price_payment": "Starting ₹45 lakh"}))
    assert "concrete numbers" in w and "price" in w and "budget" in w


def test_property_summary_has_no_timings():
    out = reel.property_summary([{"start": 0, "end": 3, "label": "Lobby", "what_is_shown": "marble"},
                                 {"start": 3, "end": 6, "label": "lobby", "what_is_shown": "again"}])
    assert out == "- Lobby: marble"


def test_system_prompt_stacks_skill_reel_style_and_addendum():
    p = reel.system_prompt()
    assert p.index("REEL_STYLE") > 0 and "Engine addendum: reel-style" in p
    root = Path(__file__).resolve().parent.parent / "app" / "prompts"
    assert (root / "SKILL.md").read_text(encoding="utf-8").strip() in p


# --- one take: splitting and fitting ------------------------------------------------------

def test_split_only_at_beats():
    parts = split_parts(GOOD, "spoken", 3.0)
    assert len(parts) == 2 and parts[0]["gap_after"] == reel.BEAT_S and parts[-1]["gap_after"] == 0
    assert parts[0]["text"] == "Your own 3 BHK in New Town?"
    assert "[BEAT]" not in " ".join(p["text"] for p in parts)


def test_long_speech_splits_at_a_sentence_and_caps_calls():
    long = [L("hook", "Hook here.")] + [L("proof", " ".join(["word"] * 40)) for _ in range(8)] + [
        L("aside", "Wow."), L("tagline", "Short line."), L("cta", "Call now.")]
    parts = split_parts(long, "spoken", 3.0)  # ~330 words ≈ 110 s
    assert 2 <= len(parts) <= 3
    assert parts[0]["gap_after"] == 0.35


def test_fit_plan():
    assert fit_plan([10, 8], 1.5, 20) == ("fits", 1.0)
    d, t = fit_plan([10.5, 9], 1.5, 20)  # 19.5 s in 18.5 s = 1.054x
    assert d == "tempo" and 1.0 < t <= MAX_TEMPO
    assert fit_plan([14, 9], 1.5, 20)[0] == "shorten"


def test_voice_direction_from_reel_style_section_8():
    assert reel_instructions("nri_home_buyer").startswith("Energetic, confident Indian real-estate reel host.")
    assert reel_instructions("nri_home_buyer").endswith("like a friend back home.")
    assert "fact-forward" in reel_instructions("seasoned_investor")


# --- music bed and mix (real ffmpeg) -----------------------------------------------------

def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def length(p: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(p)], capture_output=True, text=True).stdout)


def band_db(path: Path, start: float, end: float, freq: int) -> float:
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-ss", str(start), "-t", str(end - start), "-i", str(path),
         "-af", f"bandpass=f={freq}:width_type=q:w=8,bandpass=f={freq}:width_type=q:w=8,volumedetect",
         "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(out.split("mean_volume:")[1].split("dB")[0])


def tone(path: Path, seconds: float, freq=1000, vol=0.3):
    ff("-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={seconds}", "-af", f"volume={vol}",
       "-ac", "2", str(path))
    return path


def voice_track(path: Path, total: float, spans: list[tuple[float, float]]) -> Path:
    """300 Hz 'voice' at the given spans, silence elsewhere, exactly `total` long."""
    expr = "+".join(f"between(t,{a},{b})" for a, b in spans)
    ff("-f", "lavfi", "-i", f"aevalsrc='0.5*sin(2*PI*300*t)*({expr})':s=48000:d={total}", "-ac", "1", str(path))
    return path


def test_bed_is_exact_length_and_fades_out(tmp_path):
    bed = tmp_path / "bed.wav"
    info = asyncio.run(build_bed(tone(tmp_path / "t.wav", 30), 100, 20.0, bed))
    assert not info["looped"] and abs(length(bed) - 20.0) < 0.05
    steady, last = band_db(bed, 10, 15, 1000), band_db(bed, 20 - 0.3, 20, 1000)
    assert steady - last > 12  # faded out over the last 1.5 s
    assert abs(band_db(bed, 20 - FADE_S - 1.0, 20 - FADE_S, 1000) - steady) < 1.5  # not before


def test_short_track_loops_with_a_crossfade_and_no_gap(tmp_path):
    bed = tmp_path / "bed.wav"
    info = asyncio.run(build_bed(tone(tmp_path / "t.wav", 12), 120, 40.0, bed))
    assert info["looped"] and info["loops"] >= 3 and abs(length(bed) - 40.0) < 0.05
    start, xf = loop_points(12, 120)
    assert start == 4.0 and xf == 3.0  # bar = 2 s: loop from bar 2, crossfade 2 bars capped at 3 s
    steady = band_db(bed, 1, 3, 1000)
    for a in range(0, 36, 2):  # no dropouts anywhere before the fade (a crossfaded tone stays steady)
        assert abs(band_db(bed, a, a + 2, 1000) - steady) < 3.5, a


def test_mix_levels_full_before_voice_in_beats_and_after_cta(tmp_path):
    total = 20.0
    voice = voice_track(tmp_path / "v.wav", total, [(1.2, 7.0), (8.5, 15.0)])  # beat 7.0–8.5, CTA ends 15
    bed = tmp_path / "bed.wav"
    asyncio.run(build_bed(tone(tmp_path / "t.wav", 30), 100, total, bed))
    mix_wav, mix_mp3 = tmp_path / "mix.wav", tmp_path / "mix.mp3"
    n = asyncio.run(mix_voice_and_music(voice, bed, total, mix_wav, mix_mp3))
    assert abs(n - total) < 0.05 and mix_mp3.exists()
    before = band_db(mix_wav, 0.0, 1.1, 1000)
    under = band_db(mix_wav, 2.5, 6.5, 1000)
    beat = band_db(mix_wav, 7.7, 8.4, 1000)
    after = band_db(mix_wav, 16.0, 18.0, 1000)
    assert before - under > 10, (before, under)  # ducked to ~18% (≈ -15 dB)
    assert beat - under > 6, (beat, under)  # swells in the [BEAT] pause (500 ms release)
    assert after - under > 10, (after, under)  # full again after the CTA
    assert abs(before - after) < 1.5
    assert band_db(mix_wav, 2.5, 6.5, 300) > under  # the voice sits on top


# --- API defaults ------------------------------------------------------------------------

def test_api_defaults_reel_with_music_and_no_original_sound():
    from tests.test_api_v1 import body, v
    req, errors = v(body())
    assert not errors and (req.style, req.music, req.keep_original_audio) == ("reel", "auto", False)
    req, _ = v(body(style="synced"))
    assert (req.music, req.keep_original_audio) == ("none", True)
    req, _ = v(body(music={"mood": "chill_tropical"}, keep_original_audio=True))
    assert req.music == {"mood": "chill_tropical"} and req.keep_original_audio is True
    _, errors = v(body(style="fast", music={"mood": "rock"}))
    assert set(errors) >= {"style", "music"}
