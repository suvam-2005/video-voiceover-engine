"""Hindi-led Hinglish in every path: the share check, the voiced form, the voice gate. No paid calls."""

import types

import pytest

from app.ai.json_call import ReplyError
from app.pipeline import quality, reel, voice
from app.pipeline.script import HINGLISH_HINT

NAMES = quality.neutral_words("Seabreeze Residences", "Example Developers", "Candolim, Goa", "kan-DOH-lim")

# The API job's lines (mostly English sentences) and Hindi-led lines in the REEL_STYLE section 5 style.
ENGLISH_LED = [
    "कुछ addresses सिर्फ होती नहीं... feel होती हैं।",
    "Seabreeze Residences — Example Developers' first sea-facing project in Candolim, Goa.",
    "Imagine waking up to sea views from every home. Two to four bedroom apartments. Penthouses "
    "with private pools. A rooftop infinity pool.",
]
HINDI_LED = [
    "सोचिए, हर सुबह आँख खुले और सामने हो panoramic sea view।",
    "यहाँ पे आपको मिलेंगे दो से चार bedroom apartments, और penthouses अपने private pool के साथ।",
    "देखिए कितना खुला है सब कुछ — घर, wellness, बाज़ार, सब बस थोड़ी दूरी पर।",
    "अभी WhatsApp कीजिए, plus nine one, nine zero zero zero zero, zero zero zero zero zero पे।",
]


def test_hindi_share_of_english_led_and_hindi_led_lines():
    assert quality.hindi_share(ENGLISH_LED, NAMES) < 0.5
    assert quality.hindi_share(HINDI_LED, NAMES) >= 0.6


def test_english_written_in_devanagari_counts_as_english():
    line = ["वीकेंड पे रेसिडेंशियल अपार्टमेंट्स देखिए"]  # three English words in Devanagari, two Hindi
    assert quality.devanagari_share(line) == 1.0
    assert quality.hindi_share(line) == 0.4


def test_numbers_and_names_count_neither_way():
    assert quality.hindi_share(["Seabreeze, nine zero zero zero zero, देखिए"], NAMES) == 1.0
    assert quality.hindi_share(["दो सौ homes"], NAMES) == 0.0  # Hindi numbers do not pad the share


def _reel(spokens: list[str]):
    lines = [{"part": "hook", "text": "x", "spoken": spokens[0], "spoken_roman": "x"}]
    lines += [{"part": "proof", "text": "x", "spoken": s, "spoken_roman": "x"} for s in spokens[1:-1]]
    lines += [{"part": "aside", "text": "Wah.", "spoken": "वाह।", "spoken_roman": "Wah."},
              {"part": "tagline", "text": "Ghar jaisa.", "spoken": "घर जैसा।", "spoken_roman": "Ghar jaisa."},
              {"part": "cta", "text": "x", "spoken": spokens[-1], "spoken_roman": "x"}]
    return reel.ReelIn.model_validate({"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [],
                                       "lines": lines})


def _check(script):
    reel.check_reel(script, language="hinglish", project_name="Seabreeze Residences", pronunciation=None,
                    allowed_claims=None, facts_sources=[""], max_beats=2, neutral=NAMES)


def test_english_led_reel_is_sent_back():
    with pytest.raises(ReplyError) as e:
        _check(_reel(ENGLISH_LED + ["WhatsApp us on nine zero zero zero zero, zero zero zero zero zero."]))
    assert any("Hindi-led" in p and "yahan pe aapko milega" in p for p in e.value.problems)


def test_hindi_led_reel_passes_the_share_check():
    try:
        _check(_reel(HINDI_LED))
    except ReplyError as e:
        assert not any("Hindi-led" in p for p in e.value.problems), e.value.problems


def test_synced_hinglish_is_checked_too():
    from app.pipeline.script import ScriptIn, check_reply
    segs = [{"component": c, "start": i * 3, "end": i * 3 + 3, "scene": "", "text": "x", "spoken": s,
             "spoken_roman": "x"}
            for i, (c, s) in enumerate(zip(["hook", "project_introduction", "call_to_action"],
                                           ["Imagine your weekend never ends.", "One to five bedroom apartments.",
                                            "Call us today."]))]
    script = ScriptIn.model_validate({"hook_category": "x", "hook_reason": "x", "central_proposition": "x",
                                      "segments": segs, "accuracy_notes": []})
    with pytest.raises(ReplyError) as e:
        check_reply(script, language="hinglish", project_name="P", pronunciation=None, neutral=set())
    assert any("Hindi-led" in p for p in e.value.problems)


def test_english_and_hindi_scripts_are_not_share_checked():
    assert quality.hinglish_problems([]) == []


def test_briefs_ask_for_hindi_led_hinglish():
    common = dict(budget=reel.reel_budget(60, "hinglish"), scenes=[], project_facts_md="- x", supplement=None,
                  supplement_labels={}, cta_label="WhatsApp enquiry", contact="+91 1", pronunciation=None,
                  project_name="P", icp={"name": "Second home", "focus": "x"})
    assert HINGLISH_HINT in reel.build_brief(language="hinglish", **common)
    assert HINGLISH_HINT not in reel.build_brief(language="english", **common)
    assert "60%" in HINGLISH_HINT and "Hindi sentence structure" in HINGLISH_HINT


def test_addenda_have_the_hindi_led_rules():
    for name in ("reel_addendum.md", "engine_addendum.md"):
        text = (reel.PROMPTS / name).read_text(encoding="utf-8")
        assert "HINDI-LED" in text and "dekhiye kitna spacious hai" in text and "under 50%" in text


# --- which form is voiced ---------------------------------------------------------------------

@pytest.fixture
def setting_roman(monkeypatch):
    async def roman():
        return "spoken_roman"
    monkeypatch.setattr(voice, "hinglish_style", roman)


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_api_hinglish_uses_the_devanagari_mix_even_if_the_console_setting_is_roman(setting_roman):
    api_job = types.SimpleNamespace(source="api", hinglish_form=None)
    assert run(voice.forms_for("hinglish", job=api_job)) == ["spoken"]
    assert run(voice.forms_for("hinglish", job=types.SimpleNamespace(source="api", hinglish_form="spoken"))) == [
        "spoken"]


def test_all_roman_only_when_the_request_asks(setting_roman):
    asked = types.SimpleNamespace(source="api", hinglish_form="spoken_roman")
    assert run(voice.forms_for("hinglish", job=asked)) == ["spoken_roman"]


def test_console_follows_its_setting(setting_roman):
    assert run(voice.forms_for("hinglish", job=types.SimpleNamespace(source="console"))) == ["spoken_roman"]
    assert run(voice.forms_for("english", job=types.SimpleNamespace(source="api", hinglish_form=None))) == ["spoken"]


def test_api_request_hinglish_style():
    from tests.test_examples_docs import v
    from tests.test_api_v1 import body
    req, errors = v(body())
    assert not errors and req.hinglish_form == "spoken"
    req, _ = v(body(hinglish_style="all_roman"))
    assert req.hinglish_form == "spoken_roman"
    req, _ = v(body(hinglish_style=None))
    assert req.hinglish_form == "spoken"
    _, errors = v(body(hinglish_style="roman"))
    assert "hinglish_style" in errors


# --- the voice gate ---------------------------------------------------------------------------

def test_mostly_english_hinglish_is_not_voiced(tmp_path):
    from redis.asyncio import Redis

    from app.config import settings
    from tests.test_review import cleanup, make_job
    from tests.test_review import run as db_run

    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            sv = types.SimpleNamespace(script={"language": "hinglish", "format": "reel-v1",
                                               "lines": [{"part": "proof", "spoken": s} for s in ENGLISH_LED]},
                                       version=1)
            project = types.SimpleNamespace(facts={"project_name": "Seabreeze Residences",
                                                   "developer": "Example Developers", "location": "Candolim, Goa"},
                                            supplement_facts=None, file_check=None, pronunciation=None)
            with pytest.raises(voice.VoiceFailed) as e:
                await voice.voice_form(Redis.from_url(settings.redis_url, decode_responses=True), jid,
                                       job=types.SimpleNamespace(), project=project, sv=sv, voice="Kore", form="spoken")
            assert "would sound English" in e.value.message
        finally:
            await cleanup(pid, jid)

    db_run(go())


def test_result_and_job_view_show_hindi_share():
    s = {"language": "hinglish", "lines": [{"part": "proof", "spoken": x} for x in HINDI_LED]}
    assert quality.script_hindi_share(s) >= 0.6
    assert quality.script_hindi_share({**s, "hindi_share": 0.71}) == 0.71
    assert quality.script_hindi_share({"language": "english", "lines": []}) is None
