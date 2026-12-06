"""A pronunciation guide changes only the voiced text (`spoken`, `spoken_roman`), never the written
`text`. Each path that accepts lines from the AI is driven with a reply whose `text` leaked the
pronunciation spelling; the written text must come out with the normal spelling.

Paths: synced script, reel script, reel lengthen, reel shorten, line rewrite (shorter / longer /
rewrite), and the fact-audit rewrite (reel writing and reel shorten).
The sample project is fictional: Seabreeze Residences by Example Developers, Candolim, Goa."""

import asyncio
import functools
import json
import re
import types
import uuid

import pytest

from app.ai import json_call
from app.ai.openrouter import ChatResult
from app.pipeline import quality, reel, reel_generate, reel_voice
from app.pipeline.rewrite import rewrite_segment
from app.pipeline.script import ScriptIn, check_reply, keep_written_spelling, pronunciation_entries

PRON = 'Candolim = "kan-DOH-lim"'
NAME = "Seabreeze Residences"
FACTS = "- Project Name: Seabreeze Residences\n- Developer: Example Developers\n- Location: Candolim, Goa"
SOUND = re.compile(r"kan[\s-]?doh[\s-]?lim", re.I)


def run(coro):
    return asyncio.run(coro)


def written_ok(texts: list[str]) -> None:
    joined = " ".join(texts)
    assert not SOUND.search(joined), joined
    assert "Candolim" in joined, joined


def reel_reply(words: int = 0, leak: str = "kan-DOH-lim") -> str:
    """A reel script that passes the reel rules, with the pronunciation spelling in `text`."""
    extra = " ".join(["sea"] * words)
    return json.dumps({"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [], "lines": [
        {"part": "hook", "text": f"{leak[0].upper()}{leak[1:]} wakes up to the sea.",
         "spoken": "kan-DOH-lim wakes up to the sea.", "spoken_roman": None},
        {"part": "proof", "text": f"Three mid-rise buildings in {leak}. {extra}".strip(),
         "spoken": "Three mid-rise buildings in kan-DOH-lim.", "spoken_roman": None},
        {"part": "aside", "text": "Every morning, the sea.", "spoken": "Every morning, the sea.", "spoken_roman": None},
        {"part": "tagline", "text": "Two views. One address.", "spoken": "Two views. One address.",
         "spoken_roman": None},
        {"part": "cta", "text": "WhatsApp us today.", "spoken": "WhatsApp us today.", "spoken_roman": None}]})


class FakeAI:
    """Replies in order to script calls; the fact audit gets `audits` in order (then 'all supported')."""

    def __init__(self, scripts: list[str], audits: list[list[dict]] | None = None):
        self.scripts, self.audits, self.calls = list(scripts), list(audits or []), []

    async def __call__(self, messages, **kw):
        self.calls.append(kw.get("schema_name"))
        if kw.get("schema_name") == "fact_audit":
            claims = self.audits.pop(0) if self.audits else []
            return ChatResult(content=json.dumps({"claims": claims}), model="fake", cost_usd=0)
        return ChatResult(content=self.scripts.pop(0), model="fake", cost_usd=0)


def reel_parse(language="english", budget=None):
    budget = budget or reel.reel_budget(73, language)

    def parse(data):
        s = reel.ReelIn.model_validate(data)
        reel_generate.fix_segments([l for l in s.lines if l.part != "beat"], language)
        reel.check_reel(s, language=language, project_name=NAME, pronunciation=PRON, allowed_claims=None,
                        facts_sources=[FACTS], max_beats=budget.max_beats)
        return s
    return parse


UNSUPPORTED = [{"line": 3, "quote": "Every morning", "category": "other", "supported": False, "fact": ""}]


# --- the fixer itself --------------------------------------------------------------------------

@pytest.mark.parametrize("leak", ["kan-DOH-lim", "Kan-DOH-lim", "Kan-Doh-Lim", "kanDOHlim", "kan DOH lim",
                                  "KAN-DOH-LIM"])
def test_every_way_of_writing_the_sound_is_restored(leak):
    line = types.SimpleNamespace(text=f"{leak} mein pehla sea-facing project.")
    notes = keep_written_spelling(line, PRON, NAME)
    assert line.text == "Candolim mein pehla sea-facing project." and notes


def test_spoken_keeps_the_pronunciation_and_other_words_are_left_alone():
    line = types.SimpleNamespace(text="Candolim and Kandoli are not touched", spoken="kan-DOH-lim")
    assert keep_written_spelling(line, PRON, NAME) == [] and line.text == "Candolim and Kandoli are not touched"
    assert line.spoken == "kan-DOH-lim"


def test_project_name_meaning_of_the_field_is_restored_too():
    line = types.SimpleNamespace(text="Welcome home to AM-ber-vayl.")
    keep_written_spelling(line, "AM-ber-vayl", "Ambervale")
    assert line.text == "Welcome home to Ambervale."
    assert pronunciation_entries("AM-ber-vayl", "Ambervale") == [("Ambervale", "AM-ber-vayl")]


# --- every path --------------------------------------------------------------------------------

def test_synced_script_path():
    s = ScriptIn.model_validate({"hook_category": "Location", "segments": [
        {"component": "hook", "start": 0.3, "end": 5, "scene": "s", "text": "Kan-DOH-lim wakes up to the sea",
         "spoken": "kan-DOH-lim wakes up to the sea", "spoken_roman": None},
        {"component": "call_to_action", "start": 5, "end": 9, "scene": "s", "text": "WhatsApp us today",
         "spoken": "WhatsApp us today", "spoken_roman": None}]})
    check_reply(s, language="english", project_name=NAME, pronunciation=PRON)
    written_ok([x.text for x in s.segments])
    assert s.segments[0].spoken == "kan-DOH-lim wakes up to the sea"


HINGLISH = [  # (part, text with the leak, spoken, spoken_roman): the shape of the run that showed the bug
    ("hook", "Kan-DOH-lim mein samundar ke paas, ek naya ghar.",
     "kan-DOH-lim में समुंदर के पास, एक नया घर।", "kan-DOH-lim mein samundar ke paas, ek naya ghar."),
    ("proof", "Teen mid-rise buildings, aur har din samundar ka nazara.",
     "तीन mid-rise buildings, और हर दिन समुंदर का नज़ारा।", "Teen mid-rise buildings, aur har din samundar ka nazara."),
    ("aside", "Roz yeh nazara dekhna, kuch aur baat hai.", "रोज़ यह नज़ारा देखना, कुछ और बात है।",
     "Roz yeh nazara dekhna, kuch aur baat hai."),
    ("tagline", "Do nazare. Ek pata.", "दो नज़ारे। एक पता।", "Do nazare. Ek pata."),
    ("cta", "WhatsApp karein, number neeche hai.", "WhatsApp करें, नंबर नीचे है।", "WhatsApp karein, number neeche hai."),
]


def test_hinglish_reel_script_path():
    reply = {"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [],
             "lines": [{"part": p, "text": t, "spoken": s, "spoken_roman": r} for p, t, s, r in HINGLISH]}
    s = reel_parse("hinglish")(reply)
    written_ok([l.text for l in s.lines])
    assert "kan-DOH-lim" in s.lines[0].spoken and "kan-DOH-lim" in s.lines[0].spoken_roman


def test_reel_lengthen_path(monkeypatch):
    ai = FakeAI([reel_reply(words=140)])

    async def no_emit(*a, **k):
        pass
    monkeypatch.setattr(reel_generate, "emit", no_emit)
    monkeypatch.setattr(reel_generate, "call_json", functools.partial(json_call.call_json, chat_fn=ai))
    first = reel_parse()(json.loads(reel_reply(leak="Candolim")))
    out = run(reel_generate.lengthen_if_short(None, uuid.uuid4(), script=first, system="s", brief="b",
                                              parse=reel_parse(), budget=reel.reel_budget(73, "english"),
                                              recorder=lambda k: None, label="W"))
    assert out is not first and ai.calls == ["reel_script"]
    written_ok([l.text for l in out.lines])


def test_reel_fact_audit_rewrite_path(monkeypatch):
    ai = FakeAI([reel_reply()], audits=[UNSUPPORTED])

    async def no_emit(*a, **k):
        pass
    monkeypatch.setattr(reel_generate, "emit", no_emit)
    monkeypatch.setattr(reel_generate, "call_json", functools.partial(json_call.call_json, chat_fn=ai))
    monkeypatch.setattr(quality, "call_json", functools.partial(json_call.call_json, chat_fn=ai))
    first = reel_parse()(json.loads(reel_reply(leak="Candolim")))
    job = types.SimpleNamespace(answers={"contact": "+91 90000 00000", "cta": "whatsapp"})
    out, report = run(reel_generate.run_fact_audit(None, uuid.uuid4(), job=job, project=None, script=first,
                                                   system="s", brief="b", parse=reel_parse(), sources=[FACTS],
                                                   recorder=lambda k: None, label=""))
    assert ai.calls == ["fact_audit", "reel_script", "fact_audit"] and report["rounds"] == 1
    written_ok([l.text for l in out.lines])


def _shorten_inputs():
    project = types.SimpleNamespace(facts={"project_name": NAME, "developer": "Example Developers"},
                                    supplement_facts=None, knowledge_md=FACTS, file_check=None, pronunciation=PRON)
    job = types.SimpleNamespace(language="english", icp="second_home", instruction=None, mood="auto", scenes=[],
                                answers={"cta": "whatsapp", "contact": "+91 90000 00000"})
    lines = [{k: l[k] for k in ("part", "text", "spoken", "spoken_roman")}
             for l in json.loads(reel_reply(words=60, leak="Candolim"))["lines"]]
    return job, project, lines


def test_reel_shorten_path_and_its_fact_audit_rewrite():
    job, project, lines = _shorten_inputs()
    budget = reel.reel_budget(73, "english")
    # shorten reply leaks; the audit then flags a line; the fact-fix reply leaks again
    ai = FakeAI([reel_reply(), reel_reply(leak="Kan-Doh-Lim")], audits=[UNSUPPORTED])
    out, _ = run(reel_voice._shorten(job, project, {"hook_formula": "x"}, lines, budget, measured=80.0,
                                     form="spoken", chat_fn=ai))
    assert ai.calls == ["reel_script", "fact_audit", "reel_script", "fact_audit"]
    written_ok([l["text"] for l in out])
    assert "kan-DOH-lim" in out[0]["spoken"]


@pytest.mark.parametrize("mode,reply_text", [
    ("shorter", "Kan-DOH-lim, by the sea."),
    ("longer", "Kan-DOH-lim wakes up to the sea, with three mid-rise buildings by the water."),
    ("rewrite", "By the sea, kan-DOH-lim wakes up."),
])
def test_line_rewrite_paths(mode, reply_text):
    seg = {"component": "project_introduction", "start": 1, "end": 5, "scene": "s",
           "text": "Candolim wakes up to the sea here", "spoken": "kan-DOH-lim wakes up to the sea here",
           "spoken_roman": None}

    async def chat_fn(messages, **kw):
        return ChatResult(content=json.dumps({"text": reply_text, "spoken": reply_text.replace("Kan-", "kan-"),
                                              "spoken_roman": None, "note": None}), model="fake", cost_usd=0)

    new, _, _ = run(rewrite_segment(seg, index=2, mode=mode, target=4, language="english", pronunciation=PRON,
                                    project_name=NAME, project_facts_md=FACTS, allowed_claims=None, chat_fn=chat_fn))
    written_ok([new["text"]])
    assert "kan-DOH-lim" in new["spoken"]
