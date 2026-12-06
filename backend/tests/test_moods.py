"""Mood question: the mapping, music limited to the mood, voice and script tone, override precedence,
auto unchanged, API and console. No paid calls."""

import asyncio
import json
import types
import uuid

import pytest

from app import moods
from app.ai.tts import instructions_for
from app.icps import ICPS_BY_ID
from app.music import choose
from app.music.library import MOODS as LIBRARY
from app.pipeline import reel, reel_generate
from app.pipeline.reel_voice import REEL_BY_ICP, reel_instructions
from app.pipeline.script import pronunciation_entries, tone_section

ICP = ICPS_BY_ID["second_home"]


# --- the mapping (prompts/moods.json) ---------------------------------------------------------

def test_moods_json_is_valid_and_complete():
    m = moods.load()
    assert tuple(m) == moods.MOOD_IDS
    for mid, cfg in m.items():
        assert cfg["label"] and cfg["ai_description"]
        if mid != "auto":
            assert cfg["music_moods"] and all(x in LIBRARY for x in cfg["music_moods"])
            assert cfg["voice_tone"] and cfg["script_tone"] and 0.8 <= cfg["wps_factor"] <= 1.2


def test_mapping_matches_what_was_agreed():
    m = moods.load()
    assert m["energetic"]["music_moods"] == ["feelgood_uplifting", "modern_confident"]
    assert m["luxurious"]["music_moods"] == ["elegant_cinematic"]
    assert m["warm"]["music_moods"] == ["homecoming_piano", "warm_acoustic_pop"]
    assert m["calm"]["music_moods"] == ["chill_tropical"]
    assert m["professional"]["music_moods"] == ["minimal_tech", "modern_confident"]
    assert m["family"]["music_moods"] == ["feelgood_uplifting", "warm_acoustic_pop"]
    assert m["indian"]["music_moods"] == ["global_indian"]
    assert m["calm"]["wps_factor"] < 1 < m["energetic"]["wps_factor"]
    assert m["luxurious"]["voice_tone"] == "Polished, slower, refined, confident."


@pytest.mark.parametrize("broken, words", [
    ({"moods": {"auto": {"label": "a", "ai_description": "b"}}}, "exactly these moods"),
    (lambda d: d["moods"]["calm"].update(music_moods=["rock"]) or d, "unknown library moods"),
    (lambda d: d["moods"]["calm"].pop("voice_tone") and d, "missing voice_tone"),
    (lambda d: d["moods"]["calm"].update(wps_factor=2) or d, "wps_factor"),
])
def test_bad_config_gives_a_clear_error(broken, words):
    data = json.loads(moods.PATH.read_text(encoding="utf-8"))
    data = broken(data) if callable(broken) else broken
    with pytest.raises(moods.MoodConfigError, match=words):
        moods.validate(data)


def test_auto_is_todays_behaviour():
    assert moods.get("auto") is None and moods.get(None) is None
    assert moods.snapshot("auto") == {"id": "auto", "label": "Auto (recommended)"}


# --- music limited to the mood's library moods ------------------------------------------------

def tr(tid, mood, bpm=110, energy=3):
    return {"id": tid, "mood": mood, "bpm": bpm, "energy": energy}


LIB = ([tr(f"fu-0{i}", "feelgood_uplifting", 118, 4) for i in range(1, 4)]
       + [tr(f"fi-0{i}", "modern_confident", 110, 3) for i in range(1, 3)]
       + [tr("lu-01", "elegant_cinematic", 84, 2), tr("fb-01", "warm_acoustic_pop", 96, 3)])
ENERGETIC = moods.get("energetic")["music_moods"]
BRIEF = {"mood": "feelgood_uplifting", "energy": 4, "bpm_min": 110, "bpm_max": 125}


def test_brief_offers_only_the_moods_allowed():
    msgs = choose.brief_messages(ICP, "english", 60, [], ["elegant_cinematic"], "Luxurious & elegant")
    user = msgs[1]["content"]
    assert "Requested feel: Luxurious & elegant" in user and "- elegant_cinematic" in user
    assert "chill_tropical" not in user and "default mood" not in user
    assert choose.brief_schema(["elegant_cinematic"])["properties"]["mood"]["enum"] == ["elegant_cinematic"]
    assert choose.brief_schema()["properties"]["mood"]["enum"] == list(LIBRARY)  # auto: unchanged
    with pytest.raises(Exception, match="must be one of: elegant_cinematic"):
        choose.parse_brief({"mood": "chill_tropical", "energy": 2, "bpm_min": 70, "bpm_max": 90},
                           ["elegant_cinematic"])


def test_failed_brief_falls_back_inside_the_mood():
    async def broken(*a, **k):
        raise RuntimeError("down")
    brief, _ = asyncio.run(choose.music_brief(ICP, "english", 60, [], allowed=["elegant_cinematic"],
                                              mood_label="Luxurious & elegant", chat_fn=broken))
    assert brief["mood"] == "elegant_cinematic"  # second_home's own default is chill tropical


def test_track_comes_from_the_brief_mood_first():
    c = choose.select_track(LIB, BRIEF, disabled=set(), recent=[], seed="j", allowed=ENERGETIC)
    assert c.track["mood"] == "feelgood_uplifting"


def test_other_allowed_mood_is_preferred_before_reusing_a_track():
    recent = ["fu-01", "fu-02", "fu-03"]
    c = choose.select_track(LIB, BRIEF, disabled=set(), recent=recent, seed="j", allowed=ENERGETIC)
    assert c.track["mood"] == "modern_confident" and "other music" in c.note


def test_reuse_stays_inside_the_mood_when_everything_was_used():
    recent = ["fi-01", "fu-01", "fu-02", "fi-02", "fu-03"]  # newest first; fu-03 least recent
    c = choose.select_track(LIB, BRIEF, disabled=set(), recent=recent, seed="j", allowed=ENERGETIC)
    assert c.track["id"] == "fu-03" and "least recent" in c.note


def test_auto_selection_is_unchanged():
    recent = ["fu-01", "fu-02", "fu-03"]
    c = choose.select_track(LIB, BRIEF, disabled=set(), recent=recent, seed="j")  # no mood limit
    assert c.track["mood"] == "feelgood_uplifting" and "least recent" in c.note


# --- pick_music: precedence -----------------------------------------------------------------

def _job(**kw):
    base = dict(id=uuid.uuid4(), icp="second_home", language="english", duration_s=60, style="reel",
                music_request=None, mood="auto", source="console", api_client=None, project_id=None)
    return types.SimpleNamespace(**{**base, **kw})


@pytest.fixture
def fake_music(monkeypatch):
    seen = {}

    async def no_emit(*a, **k):
        seen.setdefault("events", []).append(a[3] if len(a) > 3 else "")

    async def brief(icp, language, duration, scenes, *, allowed=None, mood_label=None, on_result=None):
        seen["allowed"], seen["label"] = allowed, mood_label
        return {"mood": (allowed or ["chill_tropical"])[0], "energy": 2, "bpm_min": 70, "bpm_max": 110,
                "reason": "test", "source": "qwen"}, []

    async def nothing(*a, **k):
        return set() if not a else []

    monkeypatch.setattr(reel_generate, "emit", no_emit)
    monkeypatch.setattr(reel_generate.choose, "music_brief", brief)
    monkeypatch.setattr(reel_generate, "disabled_ids", lambda: nothing())
    monkeypatch.setattr(reel_generate, "recent_tracks", lambda job, project: nothing(1))
    monkeypatch.setattr(reel_generate, "load_library", lambda: {"placeholder": False, "tracks": LIB + [
        tr("sh-01", "chill_tropical", 100, 2)]})
    return seen


def pick(job):
    return asyncio.run(reel_generate.pick_music(None, job.id, 1, job, None, ICP, [], None, None))


def test_mood_limits_the_music(fake_music):
    m = pick(_job(mood="luxurious"))
    assert fake_music["allowed"] == ["elegant_cinematic"] and fake_music["label"] == "Luxurious & elegant"
    assert m["mood"] == "elegant_cinematic" and m["track_id"] == "lu-01" and m["allowed_moods"] == ["elegant_cinematic"]


def test_auto_mood_lets_the_brief_choose_any_mood(fake_music):
    m = pick(_job(mood="auto"))
    assert fake_music["allowed"] is None and m["mood"] == "chill_tropical"


def test_expert_music_override_wins_over_the_mood(fake_music):
    m = pick(_job(mood="calm", music_request={"mood": "warm_acoustic_pop"}))
    assert "allowed" not in fake_music  # no brief asked
    assert m["mood"] == "warm_acoustic_pop" and m["override"] is True


def test_music_off_still_has_a_mood(fake_music):
    job = _job(mood="calm", music_request="none")
    assert pick(job) is None
    assert reel_generate.mood_message(job, None) == "Mood: Calm & relaxed — no music"


def test_feed_line():
    job = _job(mood="luxurious")
    assert (reel_generate.mood_message(job, {"mood": "elegant_cinematic"})
            == "Mood: Luxurious & elegant — music from elegant cinematic")
    assert (reel_generate.mood_message(_job(), {"mood": "chill_tropical"})
            == "Mood: Auto — from the ICP and video — music from chill breezy tropical")
    assert "no music in synced style" in reel_generate.mood_message(_job(mood="warm", style="synced"), None)


# --- voice tone and speed ----------------------------------------------------------------------

def test_mood_voice_tone_replaces_the_icp_line():
    tone = moods.get("calm")["voice_tone"]
    text = reel_instructions("second_home", tone)
    assert text.endswith(tone) and REEL_BY_ICP["second_home"] not in text
    assert reel_instructions("second_home").endswith(REEL_BY_ICP["second_home"])  # auto: unchanged
    synced = instructions_for(ICP, tone)
    assert synced.endswith(tone) and ICP.get("tone", "") not in synced


def test_speed_factor_changes_the_word_budget():
    base = reel.reel_budget(60, "english")
    calm = reel.reel_budget(60, "english", wps_factor=0.93)
    fast = reel.reel_budget(60, "english", measured_wps=3.2, wps_factor=1.05)
    assert calm.words_per_second == round(3.0 * 0.93, 2) and calm.word_budget < base.word_budget
    assert fast.words_per_second == round(3.2 * 1.05, 2)


def test_learning_stores_the_base_rate(monkeypatch):
    from app.pipeline import reel_voice
    stored = {}

    class Row:
        avg_words_per_s, samples = 0.0, 0

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a):
            return stored.setdefault("row", Row())

        def add(self, row):
            pass

        async def commit(self):
            pass

    monkeypatch.setattr(reel_voice, "SessionLocal", Session)
    lines = [{"text": " ".join(["word"] * 28), "part": "hook"}]
    parts = [{"lines": [0], "gap_after": 0}]
    seconds = 10 + 2 * reel_voice.PAD_S  # 28 words in 10 s of speech, spoken at the calm speed
    asyncio.run(reel_voice._learn_rate("english", "spoken", "Kore", lines, parts, [seconds], wps_factor=0.93))
    assert stored["row"].avg_words_per_s == pytest.approx(2.8 / 0.93, rel=0.01)


# --- script tone -------------------------------------------------------------------------------

def _budget():
    return reel.reel_budget(60, "english")


def test_script_brief_has_the_tone_line_only_with_a_mood():
    common = dict(icp=ICP, language="english", budget=_budget(), scenes=[], project_facts_md="- x",
                  supplement=None, supplement_labels={}, cta_label="WhatsApp enquiry", contact="+91 1",
                  pronunciation=None, project_name="P")
    tone = moods.get("professional")["script_tone"]
    with_tone = reel.build_brief(**common, tone=tone)
    assert "## Tone for this video" in with_tone and tone in with_tone and "still decides which facts" in with_tone
    assert "Tone for this video" not in reel.build_brief(**common)
    assert tone_section(None) == []


def test_synced_brief_has_the_tone_line_too():
    from app.pipeline.budget import compute_budget
    from app.pipeline.script import build_brief
    b = build_brief(icp=ICP, language="english", budget=compute_budget(30, "english"), scenes=[],
                    project_facts_md="- x", supplement=None, supplement_labels={}, cta_label="c", contact="1",
                    pronunciation=None, project_name="P", tone="Soft and calm.")
    assert "## Tone for this video\nSoft and calm." in b


# --- pronunciation guide: "word = sound" entries ---------------------------------------------

def test_pronunciation_word_entries_and_project_name_meaning():
    assert pronunciation_entries('Candolim = "kan-DOH-lim"', "Seabreeze") == [("Candolim", "kan-DOH-lim")]
    assert pronunciation_entries("A = ay; B = bee", None) == [("A", "ay"), ("B", "bee")]
    assert pronunciation_entries("SEE-breez", "Seabreeze") == [("Seabreeze", "SEE-breez")]  # original meaning
    assert pronunciation_entries("Seabreeze", "Seabreeze") == [] and pronunciation_entries(None, "X") == []


def test_pronunciation_check_applies_to_the_named_word():
    from app.pipeline.script import SegmentIn, check_segment
    seg = SegmentIn(component="hook", start=0, end=3, scene="", text="In Candolim.", spoken="In Candolim.")
    problems = check_segment(1, seg, language="english", project_name="Seabreeze",
                             pronunciation='Candolim = "kan-DOH-lim"', allowed_claims=set())
    assert any("kan-DOH-lim" in p for p in problems)
    ok = SegmentIn(component="hook", start=0, end=3, scene="", text="In Candolim.", spoken="In kan-DOH-lim.")
    assert not check_segment(1, ok, language="english", project_name="Seabreeze",
                             pronunciation='Candolim = "kan-DOH-lim"', allowed_claims=set())


# --- API and console ---------------------------------------------------------------------------

def test_api_mood_default_values_and_errors():
    from tests.test_api_v1 import body, v
    req, errors = v(body())
    assert not errors and req.mood == "auto"
    req, errors = v(body(mood="luxurious", music="none"))
    assert not errors and (req.mood, req.music) == ("luxurious", "none")
    _, errors = v(body(mood="sad"))
    assert "mood" in errors and "luxurious" in errors["mood"]


def test_api_result_summary_mood():
    from app.v1.results import _mood_summary
    job = types.SimpleNamespace(mood="calm", style="reel")
    voicing = types.SimpleNamespace(music={"mood": "chill_tropical"})
    assert _mood_summary(job, {"mood": moods.snapshot("calm")}, voicing) == {
        "id": "calm", "label": "Calm & relaxed", "music_moods": ["chill_tropical"]}
    auto = types.SimpleNamespace(mood="auto", style="reel")
    assert _mood_summary(auto, {"mood": moods.snapshot("auto")}, voicing)["music_moods"] == ["chill_tropical"]
    assert _mood_summary(auto, {}, None)["music_moods"] == []


def test_tool_definitions_describe_every_mood():
    from app.v1.tool_defs import openai_tools
    text = json.dumps(openai_tools())
    for mid in moods.MOOD_IDS:
        assert mid in text
    assert "Luxurious & elegant" in text and "elegant cinematic music" in text


def test_console_inputs_save_and_show_the_mood(tmp_path):
    from tests.test_review import cleanup, client, make_job, run

    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            c = await client()
            body = {"icp": "first_time_buyer", "language": "english", "cta": "site_visit",
                    "contact": "+91 90000 00000", "style": "reel", "music": "auto"}
            r = await c.post(f"/jobs/{jid}/inputs", json={**body, "mood": "warm"})
            assert r.status_code == 200 and r.json()["mood"] == "warm"
            r = await c.post(f"/jobs/{jid}/inputs", json={**body, "mood": "angry"})
            assert r.status_code == 422 and "mood" in r.json()["detail"]["fields"]
            r = await c.get("/form-options")
            assert [m["id"] for m in r.json()["moods"]] == list(moods.MOOD_IDS)
        finally:
            await cleanup(pid, jid)

    run(go())
