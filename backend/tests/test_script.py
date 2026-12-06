import asyncio
import json

import pytest

from app.ai.json_call import ReplyError, call_json
from app.ai.openrouter import AIError, ChatResult
from app.pipeline.budget import compute_budget
from app.pipeline.script import (
    ScriptIn,
    check_reply,
    system_prompt,
    tidy_timing,
    timing_warnings,
)


def seg(component, start, end, text="Hello there", spoken="Hello there", roman=None):
    return {"component": component, "start": start, "end": end, "scene": "s", "text": text, "spoken": spoken, "spoken_roman": roman}


def script(*segments, **kw):
    return ScriptIn.model_validate({"hook_category": "Location", "segments": list(segments), **kw})


def problems(s, language="english", name=None, pron=None):
    try:
        check_reply(s, language=language, project_name=name, pronunciation=pron)
    except ReplyError as e:
        return e.problems
    return []


GOOD = [seg("hook", 0.3, 5), seg("call_to_action", 5, 9)]


def test_system_prompt_is_skill_then_addendum():
    p = system_prompt()
    assert p.startswith("---\nname: real-estate-video-storytelling")
    assert "# Engine addendum" in p
    assert p.index("Real Estate Video Storytelling Skill") < p.index("# Engine addendum")


def test_good_reply_passes():
    assert problems(script(*GOOD)) == []


def test_hook_first_and_cta_last():
    p = problems(script(seg("audience_connection", 0.3, 5), seg("hook", 5, 9)))
    assert any("first segment" in x for x in p) and any("last segment" in x for x in p)


def test_digits_in_spoken_no_longer_trigger_a_retry():
    # Converted to words by code (spoken_numbers) instead.
    s = script(seg("hook", 0.3, 5, "2 BHK", "2 BHK", ), GOOD[1])
    assert problems(s) == []
    s = script(seg("hook", 0.3, 5, "2 BHK ka ghar", "दो BHK का घर", "2 BHK ka ghar"),
               seg("call_to_action", 5, 9, "Abhi baat kijiye", "अभी बात कीजिए", "Abhi baat kijiye"))
    assert problems(s, "hinglish") == []


def test_hindi_spoken_must_be_devanagari():
    p = problems(script(seg("hook", 0.3, 5, "२ BHK घर", "दो BHK घर"), seg("call_to_action", 5, 9, "कॉल", "कॉल")), "hindi")
    assert any("Devanagari" in x and "BHK" in x for x in p)


def test_hindi_allows_website_and_email_only():
    cta = seg("call_to_action", 5, 9, "x", "अभी देखिए www.greenhomes99.in या लिखिए sales@greenhomes.in")
    assert problems(script(seg("hook", 0.3, 5, "घर", "घर"), cta), "hindi") == []
    cta_bad = seg("call_to_action", 5, 9, "x", "अभी visit कीजिए www.greenhomes.in")
    assert any("visit" in x for x in problems(script(seg("hook", 0.3, 5, "घर", "घर"), cta_bad), "hindi"))


def test_hinglish_needs_roman_and_others_dont():
    p = problems(script(*GOOD), "hinglish")
    assert any("spoken_roman" in x for x in p)
    ok = [seg("hook", 0.3, 5, "Apna ghar", "अपना घर", "Apna ghar"),
          seg("call_to_action", 5, 9, "Abhi call kijiye", "अभी call कीजिए", "Abhi call kijiye")]
    assert problems(script(*ok), "hinglish") == []
    bad = [seg("hook", 0.3, 5, "x", "x", "अपना ghar"), seg("call_to_action", 5, 9, "x", "x", "x")]
    assert any("Roman letters only" in x for x in problems(script(*bad), "hinglish"))
    assert any("must be null" in x for x in problems(script(*ok), "english"))


def test_hinglish_spoken_must_have_devanagari():
    all_roman = [seg("hook", 0.3, 5, "Apna ghar", "Apna ghar", "Apna ghar"), seg("call_to_action", 5, 9, "Call", "Call", "Call")]
    assert any("all in Roman letters" in x for x in problems(script(*all_roman), "hinglish"))


def test_number_words_in_text_no_longer_trigger_a_retry():
    # Converted to digits by code (factcheck.words_to_digits) instead.
    s = script(seg("hook", 0.3, 5, "Spacious two BHK homes", "Spacious two BHK homes"), GOOD[1])
    assert problems(s) == []


def test_pronunciation_used_in_spoken():
    s = script(seg("hook", 0.3, 5, "Welcome to Ambervale", "Welcome to Ambervale"), GOOD[1])
    assert any("pronunciation" in x for x in problems(s, name="Ambervale", pron="AM-ber-vayl"))
    s = script(seg("hook", 0.3, 5, "Welcome to Ambervale", "Welcome to AM-ber-vayl"), GOOD[1])
    assert problems(s, name="Ambervale", pron="AM-ber-vayl") == []


def test_tidy_timing_clamps_and_removes_overlaps():
    b = compute_budget(20, "english")  # window 0.3–19.0
    segs, notes = tidy_timing([seg("call_to_action", 12, 25), seg("hook", 0, 5), seg("project_introduction", 4, 12)], b)
    assert [s["component"] for s in segs] == ["hook", "project_introduction", "call_to_action"]
    assert segs[0]["start"] == 0.3 and segs[1]["start"] == 5 and segs[-1]["end"] == 19.0
    assert len(notes) == 3


def test_timing_warnings():
    b = compute_budget(20, "english")  # 47 words budget
    long_text = " ".join(["word"] * 40)
    w = timing_warnings([seg("hook", 0.3, 3.3, long_text), seg("call_to_action", 3.3, 19, "short")], b)
    assert any("Segment 1 has 40 words" in x for x in w)
    assert not any("Hook is" in x for x in w)  # 3.0 s hook vs 3.0 s target
    assert not any("budget" in x for x in w)  # 41 words vs 47: within 15%


# --- JSON retry ---------------------------------------------------------------------


def fake_chat(replies):
    calls = []

    async def chat_fn(messages, **kw):
        calls.append(messages)
        return ChatResult(content=replies[len(calls) - 1], model="fake", prompt_tokens=10, completion_tokens=5, cost_usd=0.001)

    return chat_fn, calls


def parse_good(data):
    s = ScriptIn.model_validate(data)
    check_reply(s, language="english", project_name=None, pronunciation=None)
    return s


VALID = json.dumps({"hook_category": "Location", "hook_reason": "r", "central_proposition": "c", "segments": GOOD, "accuracy_notes": []})


def run(coro):
    return asyncio.run(coro)


def test_broken_json_retried_once_then_ok():
    chat_fn, calls = fake_chat(["{not json", VALID])
    retries = []

    async def on_retry(problem):
        retries.append(problem)

    value, results = run(call_json([{"role": "user", "content": "x"}], json_schema={}, schema_name="s", parse=parse_good, on_retry=on_retry, chat_fn=chat_fn))
    assert value.hook_category == "Location" and len(results) == 2 and len(retries) == 1
    # The second call sees the broken reply and the exact problem.
    assert calls[1][-2] == {"role": "assistant", "content": "{not json"}
    assert "not valid JSON" in calls[1][-1]["content"]


def test_rule_break_is_fed_back():
    bad = json.dumps({"hook_category": "L", "hook_reason": "", "central_proposition": "",
                      "segments": [seg("audience_connection", 0.3, 5), GOOD[1]], "accuracy_notes": []})
    chat_fn, calls = fake_chat([bad, VALID])
    run(call_json([], json_schema={}, schema_name="s", parse=parse_good, chat_fn=chat_fn))
    assert "The first segment must be the hook" in calls[1][-1]["content"]


def test_fenced_json_accepted():
    chat_fn, _ = fake_chat([f"```json\n{VALID}\n```"])
    value, results = run(call_json([], json_schema={}, schema_name="s", parse=parse_good, chat_fn=chat_fn))
    assert len(results) == 1


def test_gives_up_after_one_retry():
    chat_fn, calls = fake_chat(["nope", "still nope"])
    with pytest.raises(AIError):
        run(call_json([], json_schema={}, schema_name="s", parse=parse_good, chat_fn=chat_fn))
    assert len(calls) == 2
