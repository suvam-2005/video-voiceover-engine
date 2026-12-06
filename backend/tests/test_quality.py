"""Script quality: specifics in words, developer-claim attribution, hook/tagline variety, fact audit.
No paid calls (the audit's Qwen is faked)."""

import asyncio
import json
import types
import uuid


import pytest

from app.ai.json_call import ReplyError
from app.ai.openrouter import ChatResult
from app.pipeline import quality, reel
from app.pipeline.claims import facts_values_text
from app.pipeline.deliver import file_base
from app.pipeline.knowledge import render_knowledge_md
from app.pipeline.reel_voice import REEL_NEUTRAL, reel_instructions

# The Seabreeze facts as the marketer entered them (from Example Developers' site and press release).
FACTS = {
    "project_name": "Seabreeze Residences", "developer": "Example Developers", "location": "Candolim, Goa",
    "property_type": "2 to 4 bedroom apartments and penthouses with private pools, 180 homes across "
                     "three mid-rise buildings",
    "highlights": "Sea views from every home; rooftop infinity pool; the beach, cafes and a clinic "
                  "within a short walk; the first sea-facing project in Goa (developer's own claim)",
    "possession": None, "price_payment": None,
}
MD = render_knowledge_md(FACTS)
SOURCES = [MD, "+91 90000 00000"]


# --- specifics in words ------------------------------------------------------------------------

@pytest.mark.parametrize("text, n", [
    ("One hundred and eighty homes across three mid-rise buildings.", 2),
    ("Two to four bedroom apartments.", 1),
    ("180 homes, 2 to 4 bedrooms.", 3),
    ("दो और तीन BHK अपार्टमेंट", 1),
    ("Sea views from every home.", 0),
    ("What will you do there?", 0),  # "do" is not counted
])
def test_count_specifics_counts_number_words(text, n):
    assert quality.count_specifics(text) == n


def test_reel_warning_no_longer_says_zero_specifics_for_number_words():
    s = reel.ReelIn.model_validate({"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [], "lines": [
        {"part": "hook", "text": "What if?", "spoken": "What if?", "spoken_roman": None},
        {"part": "proof", "text": "One hundred and eighty homes across three mid-rise buildings. Two to four "
                                  "bedroom apartments.", "spoken": "x", "spoken_roman": None},
        {"part": "cta", "text": "WhatsApp us.", "spoken": "x", "spoken_roman": None}]})
    warnings = reel.reel_warnings(s, reel.reel_budget(20, "english"), FACTS)
    assert "Only 3 concrete numbers or specifics (REEL_STYLE asks for at least 4)." in warnings  # was "Only 0"


# --- developer's own claims ------------------------------------------------------------------

CTX = quality.claim_context(FACTS, SOURCES)


def test_developer_claims_are_found_in_the_facts():
    assert CTX["developer"] == "Example Developers"
    assert CTX["claims"] == ["the first sea-facing project in Goa"]
    assert quality.claim_context({**FACTS, "highlights": "Sea views"}, [render_knowledge_md(
        {**FACTS, "highlights": "Sea views"})]) is None  # nothing marked: nothing to check


@pytest.mark.parametrize("text", [
    "The first sea-facing project in Goa.",
    "Seabreeze Residences. The first sea-facing community in Goa.",
])
def test_unattributed_developer_claim_is_sent_back(text):
    problems = quality.attribution_problems(text, **CTX)
    assert problems and "naming Example Developers" in problems[0]


@pytest.mark.parametrize("text", [
    "Example Developers' first sea-facing launch in Goa.",
    "Candolim, Goa. Close to the water.",  # location alone doesn't state the claim
    "Sea views from every home.",
])
def test_natural_attribution_or_no_claim_is_fine(text):
    assert quality.attribution_problems(text, **CTX) == []


@pytest.mark.parametrize("text", ["This is the first one. Example Developers' own claim.",
                                  "According to the developer, it is the first sea-facing project."])
def test_clumsy_attribution_is_refused(text):
    assert any("natural ad language" in p for p in quality.attribution_problems(text, **CTX))


def test_check_reel_sends_back_an_unattributed_claim():
    s = reel.ReelIn.model_validate({"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [], "lines": [
        {"part": "hook", "text": "What if your weekend never had to end?", "spoken": "What if your weekend never had "
         "to end?", "spoken_roman": None},
        {"part": "offer", "text": "The first sea-facing project in Goa.",
         "spoken": "The first sea-facing project in Goa.", "spoken_roman": None},
        {"part": "aside", "text": "Honestly? Wow.", "spoken": "Honestly? Wow.", "spoken_roman": None},
        {"part": "tagline", "text": "Your weekend, every day.", "spoken": "Your weekend, every day.",
         "spoken_roman": None},
        {"part": "cta", "text": "WhatsApp us.", "spoken": "WhatsApp us.", "spoken_roman": None}]})
    with pytest.raises(ReplyError) as e:
        reel.check_reel(s, language="english", project_name="Seabreeze Residences", pronunciation=None,
                        allowed_claims=None, facts_sources=SOURCES, max_beats=2, claim_ctx=CTX)
    assert any("naming Example Developers" in p for p in e.value.problems)


# --- hook and tagline variety ------------------------------------------------------------------

@pytest.mark.parametrize("a, b, dup", [
    ("What if your weekend never had to end?", "What if your weekend never had to end?", True),
    ("What if your weekend never had to end?", "What if your weekends never had to end", True),
    ("Your weekend. Now permanent.", "Your weekend, made permanent.", True),
    ("Still dreaming about waking up to the sea?", "What if your weekend never had to end?", False),
    ("Your weekend. Every day.", "Sea, sky, and nothing else.", False),
])
def test_near_duplicates(a, b, dup):
    assert quality.near_duplicate(a, b) is dup


def test_reused_hook_or_tagline_is_sent_back_and_listed_in_the_brief():
    avoid = {"hooks": ["What if your weekend never had to end?"], "taglines": ["Your weekend. Now permanent."]}
    problems = quality.variety_problems("What if your weekend never had to end?", "Your weekend, made permanent.",
                                        avoid)
    assert len(problems) == 2 and "already used" in problems[0]
    assert quality.variety_problems("Still dreaming about the sea?", "Sea, sky, quiet.", avoid) == []
    brief = reel.build_brief(icp={"name": "Second home", "focus": "x"}, language="english",
                             budget=reel.reel_budget(60, "english"), scenes=[], project_facts_md=MD, supplement=None,
                             supplement_labels={}, cta_label="WhatsApp enquiry", contact="+91 1", pronunciation=None,
                             project_name="P", avoid=avoid)
    assert "don't reuse these" in brief and '- Hook: "What if your weekend never had to end?"' in brief


def test_recent_openers_reads_this_project_only(tmp_path):
    from sqlalchemy import delete

    from app.db import SessionLocal
    from app.models import Job, JobState, Project, ScriptVersion
    from tests.test_review import run

    def script(hook, tag):
        return {"lines": [{"part": "hook", "text": hook}, {"part": "tagline", "text": tag}]}

    async def go():
        async with SessionLocal() as s:
            p, other = Project(name="Q Test A"), Project(name="Q Test B")
            s.add_all([p, other])
            await s.flush()
            jobs = [Job(project_id=pid, video_path=str(tmp_path / "v.mp4"), state=JobState.REVIEW)
                    for pid in (p.id, p.id, other.id)]
            s.add_all(jobs)
            await s.flush()
            s.add_all([ScriptVersion(job_id=jobs[0].id, version=1, script=script("Hook A", "Tag A")),
                       ScriptVersion(job_id=jobs[1].id, version=1, script=script("Hook B", "Tag B")),
                       ScriptVersion(job_id=jobs[2].id, version=1, script=script("Other hook", "Other tag"))])
            await s.commit()
            ids = [j.id for j in jobs] + [p.id, other.id]
        try:
            got = await quality.recent_openers(types.SimpleNamespace(id=jobs[1].id, source="console",
                                                                     project_id=p.id), p)
            assert set(got["hooks"]) == {"Hook A", "Hook B"} and set(got["taglines"]) == {"Tag A", "Tag B"}
        finally:
            async with SessionLocal() as s:
                await s.execute(delete(Job).where(Job.id.in_(ids[:3])))
                await s.execute(delete(Project).where(Project.id.in_(ids[3:])))
                await s.commit()

    run(go())


# --- fact audit -------------------------------------------------------------------------------

FOUND_LINES = ["No commute.", "No crowds.", "A private island community designed around sea views.",
               "Close enough to reach the city."]


@pytest.mark.parametrize("line", FOUND_LINES)
def test_rule_guard_flags_the_four_unsupported_lines(line):
    flagged = quality.guard_claims([line], facts_values_text(SOURCES))
    assert flagged and not flagged[0]["supported"] and flagged[0]["source"] == "rule"


@pytest.mark.parametrize("line", ["You can just breathe here.", "That silence.", "Honestly? That kind of quiet is rare.",
                                  "The beach, cafes and a clinic, all within a short walk.",
                                  "Penthouses with private pools."])
def test_rule_guard_leaves_supported_and_emotional_lines(line):
    assert quality.guard_claims([line], facts_values_text(SOURCES)) == []


def fake_auditor(*answers):
    """Fake Qwen: returns the given audit answers in order."""
    calls = []

    async def chat(messages, **kw):
        calls.append(messages)
        return ChatResult(content=json.dumps(answers[min(len(calls), len(answers)) - 1]), model="fake", cost_usd=0.0)

    return chat, calls


def test_audit_finds_the_four_lines_even_when_qwen_misses_them():
    lines = ["What if your weekend never had to end?", "180 homes across three mid-rise buildings."] + FOUND_LINES
    chat, _ = fake_auditor({"claims": [{"line": 2, "quote": "180 homes", "category": "number",
                                        "supported": True, "fact": "180 homes"}]})
    claims, _ = asyncio.run(quality.audit(lines, facts_md=MD, facts_text="\n".join(SOURCES), contact="+91 1",
                                          cta_label="WhatsApp enquiry", chat_fn=chat))
    bad = quality.unsupported(claims)
    assert {c["line"] for c in bad} == {3, 4, 5, 6}
    assert [c for c in claims if c["line"] == 2][0]["supported"]


def test_audit_rewrites_unsupported_claims_then_checks_again():
    script = {"lines": ["Sea views from every home.", "No commute. No crowds."]}
    first = {"claims": [{"line": 1, "quote": "Sea views from every home", "category": "location", "supported": True,
                         "fact": "Sea views from every home"},
                        {"line": 2, "quote": "No commute", "category": "travel", "supported": False, "fact": ""}]}
    second = {"claims": [{"line": 1, "quote": "Sea views from every home", "category": "location", "supported": True,
                          "fact": "Sea views from every home"}]}
    chat, calls = fake_auditor(first, second)
    fixes = []

    async def fix(s, bad):
        fixes.append([c["quote"].lower() for c in bad])
        return {"lines": ["Sea views from every home.", "You can just breathe here."]}

    new, report, _ = asyncio.run(quality.audit_and_fix(
        lines_of=lambda s: s["lines"], fix=fix, facts_md=MD, facts_text="\n".join(SOURCES), contact="+91 1",
        cta_label="WhatsApp enquiry", script=script, chat_fn=chat))
    assert new["lines"][1] == "You can just breathe here."
    assert report["rounds"] == 1 and report["remaining"] == [] and len(calls) == 2
    assert "no commute" in fixes[0] and "no crowds" in fixes[0]  # the rule guard adds what the audit missed
    assert "✗" in quality.audit_detail(first["claims"], report["fixed"], 1)


def test_audit_gives_up_after_two_rewrites_and_reports_what_is_left():
    chat, calls = fake_auditor({"claims": []})

    async def fix(s, bad):
        return s  # the writer keeps the claim

    _, report, _ = asyncio.run(quality.audit_and_fix(
        lines_of=lambda s: s, fix=fix, facts_md=MD, facts_text="\n".join(SOURCES), contact="1", cta_label="x",
        script=["No crowds here."], chat_fn=chat))
    assert report["rounds"] == quality.MAX_FIX_ROUNDS and report["remaining"] and len(calls) == 3
    assert "still not in the facts" in quality.audit_summary(report)


def test_audit_prompt_lists_categories_and_allows_emotional_lines():
    msgs = quality.audit_messages(["No crowds."], MD, "+91 1", "WhatsApp enquiry")
    system = msgs[0]["content"]
    assert "exclusivity" in system and "You can just breathe here" in system and "That silence" in system
    assert "1. No crowds." in msgs[1]["content"] and "Candolim" in msgs[1]["content"]


# --- voice line and file names ------------------------------------------------------------------

def test_mood_voice_keeps_only_the_neutral_base():
    text = reel_instructions("second_home", "Soft, relaxed, unhurried.")
    assert text == f"{REEL_NEUTRAL} Soft, relaxed, unhurried."
    assert "Energetic" not in text and "Brisk" not in text and "smiling" not in text
    assert reel_instructions("second_home").startswith("Energetic")  # auto: unchanged


def test_file_name_has_the_mood():
    kw = dict(voice="Kore", form="spoken", keep_original=False, clash=False)
    assert file_base("Seabreeze", "second_home", "english", 1, mood="luxurious", **kw) == \
        "Seabreeze_SecondHome_English_Luxurious_v1"
    assert file_base("Seabreeze", "second_home", "english", 1, mood="auto", **kw) == "Seabreeze_SecondHome_English_v1"
    assert file_base("Seabreeze", "second_home", "english", 1, **kw) == "Seabreeze_SecondHome_English_v1"




def test_failed_audit_call_falls_back_to_the_rules_and_never_fails_the_video():
    async def down(messages, **kw):
        raise RuntimeError("service down")

    fixes = []

    async def fix(s, bad):
        fixes.append(bad)
        return ["You can just breathe here."]

    new, report, _ = asyncio.run(quality.audit_and_fix(
        lines_of=lambda s: s, fix=fix, facts_md=MD, facts_text="\n".join(SOURCES), contact="1", cta_label="x",
        script=["No crowds here."], chat_fn=down))
    assert fixes and fixes[0][0]["source"] == "rule"  # the rule guard still caught "No crowds"
    assert new == ["You can just breathe here."] and report["remaining"] == []
    assert any("didn't answer" in n for n in report["notes"])


# --- filling the time -------------------------------------------------------------------------

def _reel(words: int):
    return reel.ReelIn.model_validate({"hook_formula": "x", "central_proposition": "x", "accuracy_notes": [], "lines": [
        {"part": "hook", "text": "Look.", "spoken": "Look.", "spoken_roman": None},
        {"part": "proof", "text": " ".join(["sea"] * words), "spoken": "x", "spoken_roman": None},
        {"part": "cta", "text": "WhatsApp us.", "spoken": "x", "spoken_roman": None}]})


@pytest.fixture
def lengthen_env(monkeypatch):
    from app.pipeline import reel_generate
    calls = []

    async def no_emit(*a, **k):
        pass

    async def fake_call_json(messages, **kw):
        calls.append(messages[-1]["content"])
        if kw.get("parse") == "fail":
            raise RuntimeError("down")
        return _reel(150), []

    monkeypatch.setattr(reel_generate, "emit", no_emit)
    monkeypatch.setattr(reel_generate, "call_json", fake_call_json)
    return reel_generate, calls


def test_short_script_gets_one_lengthen_rewrite(lengthen_env):
    rg, calls = lengthen_env
    budget = reel.reel_budget(73, "english", measured_wps=2.35, wps_factor=0.95)  # 153 words, like the luxurious run
    out = asyncio.run(rg.lengthen_if_short(None, uuid.uuid4(), script=_reel(97), system="s", brief="b", parse=None,
                                           budget=budget, recorder=lambda k: None, label="Writing"))
    assert rg._text_words(out) > 140 and len(calls) == 1
    assert "## Lengthen" in calls[0] and f"about {budget.word_budget} words" in calls[0]
    assert "Never invent facts" in calls[0]


def test_script_that_fills_the_time_is_left_alone(lengthen_env):
    rg, calls = lengthen_env
    budget = reel.reel_budget(73, "english", measured_wps=2.35, wps_factor=0.95)
    script = _reel(int(budget.word_budget * 0.9))
    assert asyncio.run(rg.lengthen_if_short(None, uuid.uuid4(), script=script, system="s", brief="b", parse=None,
                                            budget=budget, recorder=lambda k: None, label="W")) is script
    assert calls == []


def test_failed_lengthen_keeps_the_first_script(lengthen_env):
    rg, _ = lengthen_env
    budget = reel.reel_budget(73, "english")
    script = _reel(50)
    assert asyncio.run(rg.lengthen_if_short(None, uuid.uuid4(), script=script, system="s", brief="b", parse="fail",
                                            budget=budget, recorder=lambda k: None, label="W")) is script
