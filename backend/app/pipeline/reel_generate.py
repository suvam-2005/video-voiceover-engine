"""Change 2: write a reel-style script version (story-first) and choose its music.

Called by generate.generate_script after the frames and scene list, when job.style == "reel".
Qwen calls: the script (1, plus retries on broken rules) and the music brief (1, skipped when the
music is "none", a fixed mood, or reused from the previous version)."""

import json
import uuid

from sqlalchemy import func, select

from app.ai.json_call import call_json
from app.db import SessionLocal
from app.facts import CTAS, FIELDS_BY_KEY
from app.models import AICall, Job, Project, ScriptVersion, VoiceRate, Voicing
from app import moods
from app.music import choose
from app.music.library import MOODS, disabled_ids, load_library
from app.pipeline import quality, reel
from app.pipeline.claims import allowed_groups
from app.pipeline.events import DONE, STARTED, emit
from app.pipeline.factcheck import fact_values, unverified_numbers
from app.pipeline.script import word_count
from app.pipeline.spoken_numbers import fix_segments

STAGE_MUSIC = "music"


def rate_key(language: str, form: str = "spoken") -> str:
    """Speaking rate is learned per voice AND style: a reel read is brisker than a synced one."""
    base = "hinglish_roman" if form == "spoken_roman" else language
    return f"{base}:reel"


async def measured_wps(language: str, voice: str) -> float | None:
    async with SessionLocal() as session:
        row = await session.get(VoiceRate, (rate_key(language), voice))
    return row.avg_words_per_s if row and row.samples > 0 else None


def music_mode(job: Job) -> str | dict:
    """"auto" | "none" | {"mood": id}. Default: reel → auto, synced → none."""
    req = job.music_request
    if req is None:
        return "auto" if job.style == "reel" else "none"
    return req


def brief_for(job: Job, project: Project, icp: dict, scenes: list, budget: reel.ReelBudget, project_name: str | None,
              previous: dict | None = None, instruction: str | None = None, avoid: dict | None = None) -> str:
    supplement = project.supplement_facts or {}
    return reel.build_brief(
        icp=icp, language=job.language, budget=budget, scenes=scenes or [], project_facts_md=project.knowledge_md or "",
        supplement=supplement, supplement_labels={k: f["label"] for k, f in FIELDS_BY_KEY.items()},
        cta_label=CTAS[job.answers["cta"]], contact=job.answers["contact"], pronunciation=project.pronunciation,
        project_name=project_name, extra_direction=job.instruction, previous=previous, instruction=instruction,
        tone=(moods.get(job.mood) or {}).get("script_tone"), avoid=avoid,
    )


def _text_words(script) -> int:
    return sum(word_count(l.text) for l in script.lines if l.part != "beat")


async def lengthen_if_short(redis, jid: uuid.UUID, *, script, system: str, brief: str, parse, budget: reel.ReelBudget,
                            recorder, label: str):
    """A script well under the word budget leaves the end of the video with music only: one rewrite asks
    for about the budget (facts or non-factual sensory phrasing only; the fact audit runs after). If that
    fails, the original is kept and the length warning stays."""
    words = _text_words(script)
    if not reel.too_short(words, budget):
        return script
    await emit(redis, jid, "writing", STARTED, f"{label} — {words} words for a {budget.word_budget}-word budget, "
               "asking for a fuller script", percent=60)
    current = {"hook_formula": script.hook_formula, "central_proposition": script.central_proposition,
               "lines": [l.model_dump() for l in script.lines], "accuracy_notes": script.accuracy_notes}
    try:
        longer, _ = await call_json(
            reel.lengthen_messages(system, brief, current, words, budget.word_budget),
            json_schema=reel.REEL_SCHEMA, schema_name="reel_script", parse=parse, on_result=recorder("lengthen"),
            temperature=0.5, max_tokens=16000)
    except Exception:  # noqa: BLE001 — keep the first script; the warning reports the length
        return script
    return longer if _text_words(longer) > words else script


def claim_ctx_for(project: Project, sources: list[str]) -> dict | None:
    return quality.claim_context(project.facts, sources, project.supplement_facts,
                                 (project.file_check or {}).get("found"))


async def run_fact_audit(redis, jid: uuid.UUID, *, job: Job, project: Project, script, system: str, brief: str,
                         parse, sources: list[str], recorder, label: str):
    """Fact audit of a reel script (ReelIn); unsupported claims are rewritten with the same checks.
    Returns (script, report)."""
    await emit(redis, jid, "audit", STARTED, f"Checking every claim against the facts{label}", percent=0)

    def lines_of(s):
        return [l.text for l in s.lines if l.part != "beat"]

    rounds = {"n": 0}

    async def fix(s, bad):
        rounds["n"] += 1
        await emit(redis, jid, "audit", STARTED, f"Checking every claim against the facts{label} — rewriting "
                   f"{len(bad)} claim(s) the facts don't support (round {rounds['n']})", percent=50)
        current = {"hook_formula": s.hook_formula, "central_proposition": s.central_proposition,
                   "lines": [l.model_dump() for l in s.lines], "accuracy_notes": s.accuracy_notes}
        # line numbers in the audit skip beats: map them back to the script's own lines
        idx = [i for i, l in enumerate(s.lines, 1) if l.part != "beat"]
        bad = [{**c, "line": idx[c["line"] - 1]} for c in bad]
        new, _ = await call_json(
            [{"role": "system", "content": system},
             {"role": "user", "content": brief + quality.fix_section(bad) + "\n## Current script\n```json\n"
              + json.dumps(current, ensure_ascii=False, indent=2) + "\n```\n"}],
            json_schema=reel.REEL_SCHEMA, schema_name="reel_script", parse=parse, on_result=recorder("fact_fix"),
            temperature=0.4, max_tokens=16000)
        return new

    script, report, _ = await quality.audit_and_fix(
        lines_of=lines_of, fix=fix, facts_md="\n\n".join(x for x in sources if x), facts_text="\n".join(sources),
        contact=job.answers["contact"], cta_label=CTAS[job.answers["cta"]], script=script,
        on_result=recorder("fact_audit"))
    await emit(redis, jid, "audit", DONE, f"Checking every claim against the facts{label} — "
               + quality.audit_summary(report), detail=quality.audit_detail(report["claims"], report["fixed"],
                                                                            report["rounds"], report.get("notes")), percent=100)
    return script, report


def estimate_timings(lines: list[dict], budget: reel.ReelBudget) -> list[dict]:
    """Planned start/end for each line (for display only; the voice is one take). Beats = BEAT_S."""
    words = [max(1, word_count(l["text"])) if l["part"] != "beat" else 0 for l in lines]
    n_beats = sum(1 for l in lines if l["part"] == "beat")
    speech_s = max(1.0, budget.speak_seconds - n_beats * budget.beat_seconds)
    per_word = speech_s / max(1, sum(words))
    t, out = budget.speak_from, []
    for l, w in zip(lines, words):
        dur = budget.beat_seconds if l["part"] == "beat" else w * per_word
        out.append({**l, "start": round(t, 2), "end": round(t + dur, 2)})
        t += dur
    return out


def segments_view(lines: list[dict]) -> list[dict]:
    """The lines as synced-style `segments` (component = part), so the existing script view,
    script TXT and API `lines` keep working. Beats are left out."""
    return [{"component": l["part"], "start": l["start"], "end": l["end"], "scene": "", "text": l["text"],
             "spoken": l["spoken"], "spoken_roman": l.get("spoken_roman")} for l in lines if l["part"] != "beat"]


async def recent_tracks(job: Job, project: Project) -> list[str]:
    """Track ids used by the project's last RECENT_JOBS other jobs, newest first.
    Console: same project. API: same caller + same project name."""
    async with SessionLocal() as session:
        q = (select(Voicing.job_id, Voicing.music["track_id"].astext, Voicing.created_at)
             .join(Job, Job.id == Voicing.job_id)
             .where(Voicing.music.is_not(None), Voicing.job_id != job.id))
        if job.source == "api":
            q = q.join(Project, Project.id == Job.project_id).where(
                Job.api_client == job.api_client, func.lower(Project.name) == (project.name or "").lower())
        else:
            q = q.where(Job.project_id == job.project_id)
        rows = (await session.execute(q.order_by(Voicing.created_at.desc()).limit(200))).all()
    seen_jobs: list = []
    tracks: list[str] = []
    for job_id, track_id, _ in rows:
        if job_id not in seen_jobs:
            if len(seen_jobs) >= choose.RECENT_JOBS:
                break
            seen_jobs.append(job_id)
        if track_id and track_id not in tracks:
            tracks.append(track_id)
    return tracks


async def pick_music(redis, jid: uuid.UUID, version: int, job: Job, project: Project, icp: dict, scenes: list,
                     previous: dict | None, recorder) -> dict | None:
    """Music brief + track. Returns the script's `music` dict, or None for no music.
    Precedence: music "none" → no music; music {"mood": library id} (expert override) → that library
    mood; else the job's Mood limits the library moods (auto = any, from the ICP and video)."""
    mode = music_mode(job)
    mood = moods.get(job.mood)
    if mode == "none":
        await emit(redis, jid, STAGE_MUSIC, DONE, "Choosing the music — no music (as requested)", percent=100)
        return None
    await emit(redis, jid, STAGE_MUSIC, STARTED, "Choosing the music", percent=0)
    results = []
    allowed = mood["music_moods"] if mood else None
    if isinstance(mode, dict) and mode.get("mood") in MOODS:
        brief = choose.fallback_brief(job.icp, mood=mode["mood"], why="mood chosen in the request")
        brief["source"] = "request"
        allowed = [mode["mood"]]
    elif previous and (previous.get("music") or {}).get("brief") and (
            not allowed or previous["music"]["brief"].get("mood") in allowed):
        brief = previous["music"]["brief"]
    else:
        brief, results = await choose.music_brief(icp, job.language, job.duration_s or 0, scenes or [],
                                                  allowed=allowed, mood_label=mood["label"] if mood else None,
                                                  on_result=recorder)
    lib = load_library()
    pick = choose.select_track(lib["tracks"], brief, disabled=await disabled_ids(),
                               recent=await recent_tracks(job, project), seed=str(jid), allowed=allowed)
    if pick is None:
        await emit(redis, jid, STAGE_MUSIC, DONE, "Choosing the music — no tracks available, voice only",
                   detail=("Every track in the library is disabled." if lib["tracks"] else
                           "The music library is empty or isn't mounted (music_library/)."), percent=100)
        return None
    t = pick.track
    label = MOODS[brief["mood"]][0]
    cost = sum(r.cost_usd or 0 for r in results)
    await emit(
        redis, jid, STAGE_MUSIC, DONE, f"Choosing the music — {label}, track {t['id']}",
        detail=(f"Brief: {label}, energy {brief['energy']}, {brief['bpm_min']}–{brief['bpm_max']} BPM"
                f" ({brief.get('source')}) — {brief.get('reason', '')}\n"
                f"Track {t['id']}: {MOODS[t['mood']][0]}, {t.get('bpm')} BPM, energy {t.get('energy')}, "
                f"{round(t.get('length_s', 0))} s — {pick.note}"
                + ("\n⚠ PLACEHOLDER music (ffmpeg tones) until the real library is approved." if lib["placeholder"]
                   else "")
                + (f"\nMusic brief cost ${cost:.4f}" if results else "")),
        percent=100,
    )
    return {"track_id": t["id"], "mood": t["mood"], "bpm": t.get("bpm"), "energy": t.get("energy"),
            "brief": brief, "note": pick.note, "placeholder": lib["placeholder"],
            "allowed_moods": allowed, "override": isinstance(mode, dict)}


def mood_message(job: Job, music: dict | None) -> str:
    """The feed line: "Mood: Luxurious & elegant — music from elegant cinematic"."""
    name = "Auto — from the ICP and video" if (job.mood or "auto") == "auto" else moods.label(job.mood)
    if job.style != "reel":
        tail = "voice and script tone (no music in synced style)" if job.mood != "auto" else "voice and script as usual"
    elif music:
        tail = f"music from {MOODS[music['mood']][0]}" + (" (music mood set in the request)" if music.get("override")
                                                           else "")
    else:
        tail = "no music"
    return f"Mood: {name} — {tail}"


def mood_detail(mood: dict, *, speed: bool = True) -> str:
    if not mood.get("voice_tone"):
        return "Voice and script tone from the ICP (today's behaviour)."
    out = [f"Voice tone: {mood['voice_tone']}", f"Script tone: {mood['script_tone']}"]
    if speed:
        out.append(f"Speaking speed ×{mood['wps_factor']}")
    return "\n".join(out)


async def write_reel_version(redis, jid: uuid.UUID, *, job: Job, project: Project, icp: dict, scenes: list,
                             version: int, previous: dict | None, instruction: str | None, regen: dict | None,
                             project_name: str | None, lang_label: str, current: dict, recorder) -> dict:
    """Writes and saves the version. Returns the saved script dict. Raises AIError/ReelBudgetError.
    `recorder(kind)` returns an on_result callback that logs the AI call under that kind."""
    voice = job.voice_override or None
    from app.pipeline.voice import default_voice  # local: voice imports this module
    voice = voice or await default_voice()
    mood = moods.snapshot(job.mood)
    budget = reel.reel_budget(job.duration_s, job.language, await measured_wps(job.language, voice),
                              wps_factor=mood.get("wps_factor", 1.0))

    music = await pick_music(redis, jid, version, job, project, icp, scenes, previous, recorder("music_brief"))
    await emit(redis, jid, "mood", DONE, mood_message(job, music), detail=mood_detail(mood), percent=100)

    supplement = project.supplement_facts or {}
    fact_sources = [project.knowledge_md or "", job.answers["contact"]] + [v for v in supplement.values() if v]
    allowed = allowed_groups(fact_sources)
    claim_ctx = claim_ctx_for(project, fact_sources)
    avoid = await quality.recent_openers(job, project)
    neutral = quality.neutral_for(project, project_name)
    auto_fixed: list[str] = []

    def parse(data):
        s = reel.ReelIn.model_validate(data)
        auto_fixed[:] = fix_segments([l for l in s.lines if l.part != "beat"], job.language)
        reel.check_reel(s, language=job.language, project_name=project_name, pronunciation=project.pronunciation,
                        allowed_claims=allowed, facts_sources=fact_sources, max_beats=budget.max_beats,
                        claim_ctx=claim_ctx, avoid=avoid, neutral=neutral)
        return s

    async def on_retry(problem: str) -> None:
        await emit(redis, jid, "writing", STARTED,
                   f"Writing the script (version {version}, {lang_label}) — a rule was broken, asking again",
                   detail=problem)

    current.update(stage="writing", message=f"Writing the script (version {version}, {lang_label})")
    await emit(redis, jid, "writing", STARTED, current["message"] + " — reel style, one continuous story", percent=0)
    system = reel.system_prompt()
    brief = brief_for(job, project, icp, scenes, budget, project_name, previous, instruction, avoid)
    script, results = await call_json(
        [{"role": "system", "content": system}, {"role": "user", "content": brief}],
        json_schema=reel.REEL_SCHEMA, schema_name="reel_script", parse=parse, on_retry=on_retry,
        on_result=recorder("script"), temperature=0.6, max_tokens=16000, attempts=3,
    )
    script = await lengthen_if_short(redis, jid, script=script, system=system, brief=brief, parse=parse,
                                     budget=budget, recorder=recorder, label=current["message"])
    script, audit_report = await run_fact_audit(redis, jid, job=job, project=project, script=script, system=system,
                                                brief=brief, parse=parse, sources=fact_sources, recorder=recorder,
                                                label=f" (version {version})")

    lines = estimate_timings([l.model_dump() for l in script.lines], budget)
    warnings = reel.reel_warnings(script, budget, project.facts or supplement)
    warnings += [f"Not in the facts (still there after {audit_report['rounds']} rewrites): line {c['line']} "
                 f"“{c['quote']}”" for c in audit_report["remaining"]]
    known = fact_values(fact_sources)
    unverified = [{"segment": i, "number": n} for i, l in enumerate(segments_view(lines), 1)
                  for n in unverified_numbers(l["text"], known)]
    words = sum(word_count(l["text"]) for l in lines if l["part"] != "beat")

    async with SessionLocal() as session:
        version_cost = await session.scalar(select(func.coalesce(func.sum(AICall.cost_usd), 0.0)).where(
            AICall.job_id == jid, AICall.version == version))
        data = {
            "format": "reel-v1", "style": "reel",
            "hook_category": script.hook_formula, "hook_formula": script.hook_formula, "hook_reason": None,
            "central_proposition": script.central_proposition,
            "lines": lines, "segments": segments_view(lines),
            "accuracy_notes": script.accuracy_notes, "word_count": words, "budget": budget.as_dict(),
            "warnings": warnings, "unverified_numbers": unverified, "auto_fixed_numbers": auto_fixed,
            "language": job.language, "icp": job.icp, "icp_name": icp["name"], "model": results[-1].model,
            "music": music, "mood": mood, "avoid": avoid, "fact_audit": audit_report,
            "hindi_share": quality.hindi_share([l["spoken"] for l in lines if l["part"] != "beat"], neutral)
            if job.language in ("hinglish", "hindi") else None,
            "cost_usd": round(float(version_cost or 0), 6),
        }
        if regen:
            data["regenerated_from"] = regen["from_version"]
            data["regenerate_mode"] = "note" if instruction else "different"
        session.add(ScriptVersion(job_id=jid, version=version, script=data, instruction=instruction))
        j = await session.get(Job, jid)
        j.error = None
        await session.commit()

    beats = sum(1 for l in lines if l["part"] == "beat")
    flags = []
    if unverified:
        flags.append(f"{len(unverified)} number(s) to check")
    flags += warnings
    await emit(
        redis, jid, "writing", DONE,
        f"Writing the script (version {version}, {lang_label}) — {words} words, reel style ({script.hook_formula})",
        detail=(f"Word budget: {budget.word_budget} ({budget.words_per_second} words/s) for "
                f"{budget.speak_seconds:.1f} s of speech · {beats} beat(s)"
                + ("\n" + "\n".join(flags) if flags else "")
                + (f"\nAuto-fixed (digits → words):\n" + "\n".join(auto_fixed) if auto_fixed else "")
                + f"\nThis version so far: ${float(version_cost or 0):.4f}"),
        percent=100,
    )
    return data
