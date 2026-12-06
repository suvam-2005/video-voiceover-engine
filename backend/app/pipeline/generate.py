"""Phase 3 pipeline: project-file check → frames → scenes → script.

Plain backend steps in a fixed order; Qwen is called only for the file check
(uploaded files, once per file), the scene list (once per video) and the script.
"""

import json
import logging
import uuid
from pathlib import Path

from sqlalchemy import func, select

from app.ai.json_call import call_json
from app.ai.openrouter import AIError, ChatResult
from app.db import SessionLocal
from app.facts import CTAS, FIELDS_BY_KEY, LANGUAGES
from app.icps import ICPS_BY_ID
from app.models import AICall, Job, JobState, Project, ScriptVersion, VoiceRate
from app.pipeline import filecheck, reel_generate, scenes as scenes_mod
from app import moods
from app.pipeline import quality, settle
from app.pipeline.reel import ReelBudgetError
from app.pipeline import script as script_mod
from app.pipeline.budget import BudgetError, compute_budget
from app.pipeline.claims import allowed_groups
from app.pipeline.events import DONE, FAILED, STARTED, emit
from app.pipeline.factcheck import fact_values, unverified_numbers
from app.pipeline.frames import FrameError, pull_frames
from app.pipeline.spoken_numbers import fix_segments
from app.pipeline.voice import VoiceFailed, default_voice, voice_version

log = logging.getLogger(__name__)
NL = "\n"

SHORT_NAMES = {
    "project_name": "project name",
    "developer": "developer",
    "location": "location",
    "property_type": "property type",
    "highlights": "highlights",
    "possession": "possession",
}


class StepFailed(Exception):
    def __init__(self, stage: str, message: str, detail: str | None = None):
        super().__init__(message)
        self.stage, self.message, self.detail = stage, message, detail


# --- cost logging --------------------------------------------------------------

async def record_call(job_id: uuid.UUID, version: int | None, kind: str, r: ChatResult, ok: bool) -> None:
    async with SessionLocal() as session:
        session.add(
            AICall(
                job_id=job_id, version=version, kind=kind, model=r.model,
                prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens,
                cost_usd=r.cost_usd, generation_id=r.generation_id, ms=r.ms, ok=ok,
            )
        )
        await session.commit()


def cost_line(results: list[ChatResult]) -> str:
    """e.g. 'qwen/qwen3.8-flash · 23,410 tokens in / 612 out · $0.0042 · 8.1 s'"""
    if not results:
        return ""
    tin = sum(r.prompt_tokens for r in results)
    tout = sum(r.completion_tokens for r in results)
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    cost = f"${sum(costs):.4f}" if costs else "cost not reported"
    secs = sum(r.ms for r in results) / 1000
    calls = f" · {len(results)} calls" if len(results) > 1 else ""
    notes = "".join(f"\n{n}" for r in results for n in r.notes)
    return f"{results[0].model} · {tin:,} tokens in / {tout:,} out · {cost} · {secs:.1f} s{calls}{notes}"


def _recorder(job_id: uuid.UUID, version: int | None, kind: str):
    async def on_result(r: ChatResult, ok: bool) -> None:
        await record_call(job_id, version, kind, r, ok)

    return on_result


# --- project file check (uploaded files) ----------------------------------------

def _names(keys: list[str]) -> str:
    return ", ".join(SHORT_NAMES.get(k, k) for k in keys)


async def check_project_file(redis, job_id: uuid.UUID, project_id: uuid.UUID, version: int | None = None) -> Project:
    """Run the 6-fact check on an uploaded file if not done for this file yet.
    Raises StepFailed if the AI call fails."""
    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
    if project is None or project.facts is not None or not project.knowledge_md or filecheck.is_current(project):
        return project

    stage, msg = "file_check", "Checking the project file"
    await emit(redis, job_id, stage, STARTED, msg, percent=0)
    try:
        found, results = await call_json(
            filecheck.build_messages(project.knowledge_md),
            json_schema=filecheck.CHECK_SCHEMA,
            schema_name="facts_check",
            parse=filecheck.parse,
            on_result=_recorder(job_id, version, "file_check"),
            temperature=0,
            max_tokens=2000,
        )
    except AIError as e:
        raise StepFailed(stage, f"{msg} — {e}")

    async with SessionLocal() as session:
        project = await session.get(Project, project_id)
        project.file_check = filecheck.result_for(project.knowledge_md, found)
        await session.commit()

    missing = project.file_check["missing"]
    found_lines = "\n".join(f"{SHORT_NAMES[k]}: {v or '— missing'}" for k, v in found.items())
    detail = f"{found_lines}\n\n{cost_line(results)}"
    if missing:
        await emit(redis, job_id, stage, DONE, f"{msg} — missing: {_names(missing)}", detail=detail, percent=100)
    else:
        await emit(redis, job_id, stage, DONE, f"{msg} — all 5 key facts found", detail=detail, percent=100)
    return project


# --- generate ---------------------------------------------------------------------

async def _measured_wps(language: str) -> float | None:
    """Running average for this language with the current default voice (learned in Phase 4)."""
    voice = await default_voice()
    async with SessionLocal() as session:
        row = await session.get(VoiceRate, (language, voice))
    return row.avg_words_per_s if row and row.samples > 0 else None


def _project_name_and_pronunciation(project: Project) -> tuple[str | None, str | None]:
    if project.facts is not None:
        name = project.facts.get("project_name")
    else:
        name = (project.supplement_facts or {}).get("project_name") or (
            (project.file_check or {}).get("found", {}).get("project_name")
        )
    return name, project.pronunciation


async def generate_script(ctx: dict, job_id: str, version: int, regen: dict | None = None) -> None:
    """Write (and then voice) script `version`. `regen` (Phase 5 Regenerate):
    {"from_version": n, "instruction": str | None} — None instruction means Skip."""
    redis = ctx["redis"]
    jid = uuid.UUID(job_id)
    current = {"stage": "generate", "message": "Writing the script"}
    instruction = (regen or {}).get("instruction")
    previous_script: dict | None = None

    async def start(stage: str, message: str) -> None:
        current.update(stage=stage, message=message)
        await emit(redis, jid, stage, STARTED, message, percent=0)

    try:
        async with SessionLocal() as session:
            job = await session.get(Job, jid)
            project = await session.get(Project, job.project_id)
            if regen:
                prev = await session.scalar(select(ScriptVersion).where(
                    ScriptVersion.job_id == jid, ScriptVersion.version == regen["from_version"]))
                previous_script = prev.script if prev else None
        lang_label = LANGUAGES[job.language]
        icp = ICPS_BY_ID[job.icp]

        if regen:
            how = f"applying your note: “{instruction}”" if instruction else "a clearly different version"
            await emit(
                redis, jid, "regen", DONE,
                f"Regenerating — version {version}, {'applying your note' if instruction else 'a clearly different version'}",
                detail=f"Based on version {regen['from_version']} ({(previous_script or {}).get('hook_category', '')}); {how}.",
                percent=100,
            )

        # 1. Uploaded project file: make sure the 5 required facts are there.
        if project.facts is None:
            project = await check_project_file(redis, jid, project.id, version)
            missing = filecheck.still_missing(project)
            if missing:
                raise StepFailed(
                    "file_check",
                    f"Checking the project file — add the missing facts first: {_names(missing)}",
                )

        # 2–3. Frames and scene list, cached per video.
        if job.scenes:
            await emit(redis, jid, "frames", DONE, "Watching the video — using the frames from earlier", percent=100)
            await emit(
                redis, jid, "scenes", DONE,
                f"Understanding the scenes — using the {len(job.scenes)} scenes from earlier",
                detail=_scene_lines(job.scenes), percent=100,
            )
            scene_list = job.scenes
        else:
            await start("frames", "Watching the video")
            try:
                frames, n_changes = await pull_frames(
                    job.video_path, job.duration_s, Path(job.video_path).parent / "frames"
                )
            except FrameError as e:
                raise StepFailed("frames", f"Watching the video — {e}")
            await emit(
                redis, jid, "frames", DONE, f"Watching the video — pulled {len(frames)} frames",
                detail=f"{n_changes} scene changes detected, plus one frame every 3 s as a fallback "
                f"(max 40, 512 px wide).",
                percent=100,
            )

            await start("scenes", "Understanding the scenes")

            async def scenes_retry(problem: str) -> None:
                await emit(redis, jid, "scenes", STARTED, "Understanding the scenes — reply was incomplete, asking again", detail=problem)

            scene_list, results = await call_json(
                scenes_mod.build_messages(frames, job.duration_s),
                json_schema=scenes_mod.SCENES_SCHEMA,
                schema_name="scenes",
                parse=scenes_mod.parse_reply(job.duration_s),
                on_retry=scenes_retry,
                on_result=_recorder(jid, version, "scenes"),
                temperature=0.2,
                max_tokens=8000,
            )
            async with SessionLocal() as session:
                j = await session.get(Job, jid)
                j.scenes = scene_list
                await session.commit()
            await emit(
                redis, jid, "scenes", DONE, f"Understanding the scenes — {scenes_mod.summary(scene_list)}",
                detail=f"{_scene_lines(scene_list)}\n\n{cost_line(results)}", percent=100,
            )

        # 4. Facts and rules.
        supplement = project.supplement_facts or {}
        source = "saved from the question form" if project.facts is not None else "uploaded"
        extra = f" (+ {len([v for v in supplement.values() if v])} facts added by the marketer)" if supplement else ""
        rules = ("SKILL.md + REEL_STYLE.md + reel_addendum.md (reel style)" if job.style == "reel"
                 else "SKILL.md + engine_addendum.md")
        await emit(
            redis, jid, "facts", DONE, "Reading the project facts and storytelling rules",
            detail=f"Storytelling rules: {rules}\nProject file: {source}{extra}",
            percent=100,
        )

        # Change 2: reel style — one continuous story with music (its own writer and checks).
        if job.style == "reel":
            project_name, _ = _project_name_and_pronunciation(project)
            try:
                await reel_generate.write_reel_version(
                    redis, jid, job=job, project=project, icp=icp, scenes=scene_list, version=version,
                    previous=previous_script, instruction=instruction, regen=regen, project_name=project_name,
                    lang_label=lang_label, current=current, recorder=lambda kind: _recorder(jid, version, kind),
                )
            except ReelBudgetError as e:
                raise StepFailed("writing", f"Writing the script — {e}")
            await _voice_then_review(redis, jid, version, job)
            return

        # Mood question: synced style uses the voice and script tone only (no music, no speed change).
        mood = moods.snapshot(job.mood)
        await emit(redis, jid, "mood", DONE, reel_generate.mood_message(job, None),
                   detail=reel_generate.mood_detail(mood, speed=False), percent=100)

        # 5–6. Choose the opening and write (one Qwen call).
        current.update(stage="writing", message=f"Writing the script (version {version}, {lang_label})")
        try:
            budget = compute_budget(job.duration_s, job.language, await _measured_wps(job.language))
        except BudgetError as e:
            raise StepFailed("writing", f"{current['message']} — {e}")

        project_name, pronunciation = _project_name_and_pronunciation(project)
        contact = job.answers["contact"]
        avoid = await quality.recent_openers(job, project)
        brief = script_mod.build_brief(
            icp=icp,
            language=job.language,
            budget=budget,
            scenes=scene_list,
            project_facts_md=project.knowledge_md,
            supplement=supplement,
            supplement_labels={k: f["label"] for k, f in FIELDS_BY_KEY.items()},
            cta_label=CTAS[job.answers["cta"]],
            contact=contact,
            pronunciation=pronunciation,
            project_name=project_name,
            previous=previous_script,
            instruction=instruction,
            extra_direction=job.instruction,  # API requests: the requester's standing direction
            tone=mood.get("script_tone"),
            avoid=avoid,
        )

        fact_sources = [project.knowledge_md, contact] + [v for v in supplement.values() if v]
        allowed = allowed_groups(fact_sources)
        claim_ctx = reel_generate.claim_ctx_for(project, fact_sources)
        neutral = quality.neutral_for(project, project_name)

        auto_fixed: list[str] = []

        def parse(data):
            s = script_mod.ScriptIn.model_validate(data)
            # Digits left in spoken lines are converted here, never retried.
            auto_fixed[:] = fix_segments(s.segments, job.language)
            script_mod.check_reply(
                s, language=job.language, project_name=project_name,
                pronunciation=pronunciation, allowed_claims=allowed, claim_ctx=claim_ctx, avoid=avoid,
                neutral=neutral,
            )
            return s

        async def script_retry(problem: str) -> None:
            current.update(stage="writing", message=f"Writing the script (version {version}, {lang_label})")
            await emit(
                redis, jid, "writing", STARTED,
                f"Writing the script (version {version}, {lang_label}) — reply was incomplete, asking again",
                detail=problem,
            )

        await start("opening", f"Choosing the best opening for {icp['name']}")
        script, results = await call_json(
            [{"role": "system", "content": script_mod.system_prompt()}, {"role": "user", "content": brief}],
            json_schema=script_mod.SCRIPT_SCHEMA,
            schema_name="script",
            parse=parse,
            on_retry=script_retry,
            on_result=_recorder(jid, version, "script"),
            temperature=0.5,
            max_tokens=16000,
            attempts=3,  # the whole-script rules (Hindi-led Hinglish, variety…) get two chances to be fixed
        )
        await emit(
            redis, jid, "opening", DONE,
            f"Choosing the best opening for {icp['name']} — picked {script.hook_category}",
            detail=script.hook_reason or None, percent=100,
        )
        current.update(stage="writing")

        # Fact audit: every claim mapped to the facts; unsupported ones rewritten with the same checks.
        system = script_mod.system_prompt()
        await emit(redis, jid, "audit", STARTED, f"Checking every claim against the facts (version {version})",
                   percent=0)

        fix_rounds = {"n": 0}

        async def fix(s, bad):
            fix_rounds["n"] += 1
            await emit(redis, jid, "audit", STARTED, f"Checking every claim against the facts (version {version}) — "
                       f"rewriting {len(bad)} claim(s) the facts don't support (round {fix_rounds['n']})", percent=50)
            current_json = json.dumps(s.model_dump(), ensure_ascii=False, indent=2)
            new, _ = await call_json(
                [{"role": "system", "content": system},
                 {"role": "user", "content": brief + quality.fix_section(bad).replace("Line ", "Segment ")
                  + NL + "## Current script" + NL + "```json" + NL + current_json + NL + "```" + NL}],
                json_schema=script_mod.SCRIPT_SCHEMA, schema_name="script", parse=parse,
                on_result=_recorder(jid, version, "fact_fix"), temperature=0.4, max_tokens=16000)
            return new

        script, audit_report, _ = await quality.audit_and_fix(
            lines_of=lambda x: [seg.text for seg in x.segments], fix=fix,
            facts_md=(NL + NL).join(x for x in fact_sources if x), facts_text=NL.join(x for x in fact_sources if x),
            contact=contact, cta_label=CTAS[job.answers["cta"]], script=script,
            on_result=_recorder(jid, version, "fact_audit"))
        await emit(redis, jid, "audit", DONE, f"Checking every claim against the facts (version {version}) — "
                   + quality.audit_summary(audit_report),
                   detail=quality.audit_detail(audit_report["claims"], audit_report["fixed"], audit_report["rounds"], audit_report.get("notes")),
                   percent=100)

        # Post-process: timing, warnings, number check.
        segments, timing_notes = script_mod.tidy_timing([s.model_dump() for s in script.segments], budget)
        warnings = timing_notes + script_mod.timing_warnings(segments, budget)
        warnings += [f"Not in the facts (still there after {audit_report['rounds']} rewrites): segment {c['line']} "
                     f"“{c['quote']}”" for c in audit_report["remaining"]]
        known = fact_values(fact_sources)
        unverified = [
            {"segment": i, "number": n}
            for i, s in enumerate(segments, 1)
            for n in unverified_numbers(s["text"], known)
        ]
        words = sum(script_mod.word_count(s["text"]) for s in segments)

        async with SessionLocal() as session:
            version_cost = await session.scalar(
                select(func.coalesce(func.sum(AICall.cost_usd), 0.0)).where(
                    AICall.job_id == jid, AICall.version == version
                )
            )
            data = {
                "hook_category": script.hook_category,
                "hook_reason": script.hook_reason,
                "central_proposition": script.central_proposition,
                "segments": segments,
                "accuracy_notes": script.accuracy_notes,
                "word_count": words,
                "budget": budget.as_dict(),
                "warnings": warnings,
                "unverified_numbers": unverified,
                "auto_fixed_numbers": auto_fixed,
                "language": job.language,
                "icp": job.icp,
                "icp_name": icp["name"],
                "model": results[-1].model,
                "mood": mood,
                "avoid": avoid,
                "fact_audit": audit_report,
                "hindi_share": quality.hindi_share([s["spoken"] for s in segments], neutral)
                if job.language in ("hinglish", "hindi") else None,
                "cost_usd": round(float(version_cost or 0), 6),
            }
            if regen:
                data["regenerated_from"] = regen["from_version"]
                data["regenerate_mode"] = "note" if instruction else "different"
            session.add(ScriptVersion(job_id=jid, version=version, script=data, instruction=instruction))
            j = await session.get(Job, jid)
            j.error = None  # stays "generating" until the voice is done
            await session.commit()

        flags = []
        if unverified:
            flags.append(f"{len(unverified)} number{'s' if len(unverified) != 1 else ''} to check")
        if warnings:
            flags.append(f"{len(warnings)} timing note{'s' if len(warnings) != 1 else ''}")
        fixed_detail = ""
        if auto_fixed:
            flags.append(f"auto-fixed {len(auto_fixed)} number{'s' if len(auto_fixed) != 1 else ''} in spoken")
            fixed_detail = "\nAuto-fixed (digits → words):\n" + "\n".join(auto_fixed)
        await emit(
            redis, jid, "writing", DONE,
            f"Writing the script (version {version}, {lang_label}) — {words} words for "
            f"{round(budget.speaking_seconds)} s of speech",
            detail=f"Word budget: {budget.word_budget} ({budget.words_per_second} words/s)"
            + (f"\n{'; '.join(flags)}" if flags else "")
            + fixed_detail
            + f"\n\n{cost_line(results)}\nThis version so far: ${float(version_cost or 0):.4f}",
            percent=100,
        )

        # Voice it (Phase 4). The script is saved either way; a voice failure leaves it in review
        # with the failed step in the feed, and "Voice it" can be tried again.
        await _voice_then_review(redis, jid, version, job)

    except StepFailed as e:
        await _back_to_inputs(jid, e.message)
        await emit(redis, jid, e.stage, FAILED, e.message, detail=e.detail, percent=0)
    except AIError as e:
        msg = f"{current['message']} — {e}"
        await _back_to_inputs(jid, msg)
        await emit(redis, jid, current["stage"], FAILED, msg, percent=0)
    except Exception as e:
        log.exception("generate_script failed for %s", job_id)
        msg = f"{current['message']} — something went wrong ({type(e).__name__})."
        await _back_to_inputs(jid, msg)
        await emit(redis, jid, current["stage"], FAILED, msg, percent=0)


async def _voice_then_review(redis, jid: uuid.UUID, version: int, job: Job) -> None:
    """Voice the new version, then ALWAYS end in review (state saved first, then an event, so the page
    unlocks). A voice failure is already in the feed; the script stays and "Voice it" can be tried again.
    Anything unexpected after that is caught too: review with a warning, never stuck on "Working"."""
    warning = None
    try:
        await voice_version(redis, jid, version, job.voice_override)  # None = the default voice
    except VoiceFailed:
        pass
    except Exception as e:  # noqa: BLE001
        log.exception("voicing failed after the script for %s", jid)
        warning = f"The voice step stopped unexpectedly ({type(e).__name__}). The script is saved: press Voice it."
    finally:
        await settle.set_state(redis, jid, JobState.REVIEW,
                               warning or settle.READY_MESSAGE[JobState.REVIEW],
                               status=FAILED if warning else DONE, stage="voice" if warning else "state",
                               error=warning)


def _scene_lines(scene_list: list[dict]) -> str:
    return "\n".join(f"{s['start']:.1f}–{s['end']:.1f} s  {s['label']}: {s['what_is_shown']}" for s in scene_list)


async def _back_to_inputs(jid: uuid.UUID, error: str) -> None:
    """A failed run leaves the video and inputs intact: back to review if a script exists
    (e.g. a failed Regenerate), otherwise back to awaiting_inputs."""
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        if job:
            has_script = await session.scalar(select(func.count()).where(ScriptVersion.job_id == jid))
            job.state = JobState.REVIEW if has_script else JobState.AWAITING_INPUTS
            job.error = error
            await session.commit()
