"""Phase 4 pipeline: voice each segment, fit it to its slot, assemble the track.

For each spoken form (Hinglish: "spoken" = Devanagari mix and "spoken_roman" = All Roman):
  1. Generating voice: one TTS call per segment from that form, in parallel, same voice.
  2. Checking timing: trim silence (80 ms kept), measure, then timing.decide() per clip:
     atempo / shorten with Qwen and re-voice / extend / flag / fade.
  3. Building the audio track: loudness-normalised clips placed at their start times,
     padded to the exact video length, WAV + MP3, checked within 0.05 s.
Then the measured speaking rate is added to voice_rates.
"""

import asyncio
import copy
import logging
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select, update

from app.ai.openrouter import AIError, ChatResult
from app.ai.tts import (
    AUDIO_TOKENS_PER_S, FAKE_MODEL, SpeechResult, estimate_cost, instructions_for, lookup_cost, speak,
)
from app.config import settings
from app.db import SessionLocal
from app.icps import ICPS_BY_ID
from app.models import AICall, AppSetting, Job, JobState, Project, ScriptVersion, VoiceRate, Voicing
from app.pipeline import audio, timing
from app.pipeline.audio import PAD_S, AudioError
from app.pipeline.budget import DEFAULT_WPS
from app.pipeline.claims import allowed_groups
from app.pipeline.factcheck import fact_values, unverified_numbers
from app.pipeline.events import DONE, FAILED, STARTED, emit
from app.pipeline.rewrite import rewrite_segment
from app.pipeline.script import word_count
from app.pipeline.timing import Decision, FixState, Kind

log = logging.getLogger(__name__)

TTS_CONCURRENCY = 4
FORM_LABEL = {"spoken": "Devanagari mix", "spoken_roman": "All Roman"}


class VoiceFailed(Exception):
    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage, self.message = stage, message


# --- settings -------------------------------------------------------------------------

async def default_voice() -> str:
    async with SessionLocal() as session:
        row = await session.get(AppSetting, "default_voice")
    return row.value if row else settings.tts_voice


async def hinglish_style() -> str:
    """Which spoken form Hinglish is voiced in by default ("spoken" = Devanagari mix)."""
    async with SessionLocal() as session:
        row = await session.get(AppSetting, "hinglish_style")
    return row.value if row and row.value in FORM_LABEL else "spoken"


async def forms_for(language: str, form: str | None = None, job: Job | None = None) -> list[str]:
    """Forms to voice: the one asked for; else for Hinglish: API jobs use their request's form (the
    Devanagari mix unless All Roman was asked for), console jobs the Settings style; else "spoken"."""
    if form:
        return [form]
    if language != "hinglish":
        return ["spoken"]
    if job is not None and job.source == "api":
        return [job.hinglish_form or "spoken"]
    return [await hinglish_style()]


def rate_key(language: str, form: str) -> str:
    return "hinglish_roman" if form == "spoken_roman" else language


async def run_all(coros) -> list:
    """Like gather, but if one fails the others are cancelled (no stray calls or events after a failure)."""
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(c) for c in coros]
    except ExceptionGroup as eg:
        raise eg.exceptions[0] from None
    return [t.result() for t in tasks]


# --- one clip ----------------------------------------------------------------------

@dataclass
class Take:
    seg: dict
    raw: Path
    trimmed: Path
    measured: float
    speech: SpeechResult


@dataclass
class Ledger:
    """Every paid call in this voicing, for cost logging."""
    speech: list[tuple[SpeechResult, float]] = field(default_factory=list)  # (result, audio seconds)
    chat: list[ChatResult] = field(default_factory=list)


def project_name_of(project: Project) -> str | None:
    return (project.facts or {}).get("project_name") or (
        (project.supplement_facts or {}).get("project_name")
        or ((project.file_check or {}).get("found") or {}).get("project_name")
    )


def fact_sources(job: Job, project: Project) -> list[str]:
    supplement = project.supplement_facts or {}
    return [project.knowledge_md or "", (job.answers or {}).get("contact", "")] + [v for v in supplement.values() if v]


class ClipFitter:
    """Voice one line and fit it to its slot (timing.decide loop). Shared by the full voicing
    and by "Regenerate this line"."""

    def __init__(self, redis, jid: uuid.UUID, *, job: Job, project: Project, sv: ScriptVersion,
                 voice: str, form: str, out_dir: Path, timing_stage: str, label: str, chat_fn=None):
        self.redis, self.jid, self.job, self.project = redis, jid, job, project
        self.voice, self.form, self.out_dir = voice, form, out_dir
        self.language = sv.script["language"]
        self.instructions = instructions_for(ICPS_BY_ID[sv.script["icp"]],
                                             (sv.script.get("mood") or {}).get("voice_tone"))
        self.timing_stage, self.label = timing_stage, label
        self.project_name = project_name_of(project)
        self.allowed = allowed_groups(fact_sources(job, project))
        self.ledger = Ledger()
        self.sem = asyncio.Semaphore(TTS_CONCURRENCY)
        self.chat_fn = chat_fn
        out_dir.mkdir(parents=True, exist_ok=True)

    async def take(self, i: int, seg: dict, attempt: int) -> Take:
        raw = self.out_dir / f"seg{i:02d}_t{attempt}_raw.wav"
        trimmed = self.out_dir / f"seg{i:02d}_t{attempt}.wav"
        async with self.sem:
            res = await speak(seg[self.form], self.voice, self.instructions, raw)
        await audio.trim_silence(raw, trimmed)
        measured = await audio.duration(trimmed)
        self.ledger.speech.append((res, await audio.duration(raw)))
        return Take(seg, raw, trimmed, measured, res)

    async def rewrite(self, seg: dict, *, index: int, mode: str, target: int, instruction: str | None = None):
        new_seg, fixes, results = await rewrite_segment(
            seg, index=index, mode=mode, target=target, language=self.language,
            pronunciation=self.project.pronunciation, project_name=self.project_name,
            project_facts_md=self.project.knowledge_md, allowed_claims=self.allowed,
            instruction=instruction, chat_fn=self.chat_fn,
        )
        self.ledger.chat += results
        return new_seg, fixes

    async def fix(self, i: int, t: Take, slot: float, attempt0: int = 0, allow_extend: bool = True) -> dict:
        """Run the measure-and-fix loop on a first take; returns the segment result.
        allow_extend=False: a short line stays short (a line regenerated with the marketer's note)."""
        state = FixState(extended=not allow_extend)
        first_take = t
        notes: list[str] = []
        label = self.label
        while True:
            d: Decision = timing.decide(t.measured, slot, state)
            if d.kind in (Kind.SHORTEN, Kind.STRICT_SHORTEN, Kind.EXTEND):
                strict = d.kind == Kind.STRICT_SHORTEN
                longer = d.kind == Kind.EXTEND
                words = word_count(t.seg["text"])
                target = (timing.extend_target(words, t.measured, slot) if longer
                          else timing.shorten_target(words, t.measured, slot, strict=strict))
                gap = abs(t.measured - slot)
                msg = (f"Checking timing{label} — segment {i} was {gap:.1f} s short, adding a few words" if longer
                       else f"Checking timing{label} — segment {i} ran {gap:.1f} s long, "
                            f"{'shortening it more' if strict else 'shortening it'}")
                await emit(self.redis, self.jid, self.timing_stage, STARTED, msg)
                try:
                    new_seg, fixes = await self.rewrite(t.seg, index=i, mode="longer" if longer else "shorter",
                                                        target=target)
                except AIError as e:
                    # A failed rewrite must not fail the whole track (the API flow has no human to retry):
                    # extending is optional; for shortening, move on to the next fallback (tempo, then fade).
                    notes.append(f"Couldn't {'extend' if longer else 'shorten'} the line ({e}).")
                    if longer:
                        state.extended = True
                    elif strict:
                        state.strict_done = True
                    else:
                        state.shortens = timing.MAX_SHORTENS
                    continue
                notes += fixes
                attempt = attempt0 + state.shortens + int(state.strict_done) + int(state.extended) + 1
                new = await self.take(i, new_seg, attempt)
                if longer:
                    state.extended = True
                    if timing.keep_extended(new.measured / slot):
                        t = new
                    else:
                        notes.append("Extended take ran long; kept the original.")
                elif strict:
                    state.strict_done = True
                    t = new
                else:
                    state.shortens += 1
                    t = new
                continue

            final = self.out_dir / f"seg{i:02d}.wav"
            cut = timing.cut_at(slot) if d.kind == Kind.FADE else None
            await audio.finish_clip(t.trimmed, final, tempo=d.tempo, cut_at=cut)
            flag = "red" if d.kind == Kind.FADE else ("amber" if d.kind == Kind.TEMPO_FLAG else None)
            return {
                **t.seg,
                "index": i,
                "slot_s": slot,
                "first_take_s": round(first_take.measured, 3),
                "first_take_words": word_count(first_take.seg["text"]),
                "take_s": round(t.measured, 3),
                "final_s": round(await audio.duration(final), 3),
                "tempo": d.tempo,
                "shortens": state.shortens + int(state.strict_done),
                "extended": state.extended and t is not first_take,
                "rewritten": t is not first_take,
                "flag": flag,
                "outcome": d.kind.value,
                "notes": notes,
                "clip": final.name,
            }


def _labels(language: str, form: str, voice: str) -> dict:
    hinglish = language == "hinglish"
    suffix = "_roman" if form == "spoken_roman" else ""
    return {
        "label": f" ({FORM_LABEL[form]})" if hinglish else "",
        "voice_label": f" ({FORM_LABEL[form]}, {voice})" if hinglish else f" ({voice})",
        "voice": f"voice{suffix}", "timing": f"timing{suffix}", "track": f"track{suffix}",
    }


async def _fail_voicing(redis, jid, vid: int, version: int, ledger: Ledger, current: dict, e: Exception):
    if isinstance(e, (AIError, AudioError)):
        msg = f"{current['message']} — {e}"
    else:
        log.exception("voicing failed for %s", jid)
        msg = f"{current['message']} — something went wrong ({type(e).__name__})."
    await _log_costs(jid, version, ledger)
    async with SessionLocal() as session:
        v = await session.get(Voicing, vid)
        v.status, v.error = "failed", msg
        await session.commit()
    await emit(redis, jid, current["stage"], FAILED, msg, percent=0)
    raise VoiceFailed(current["stage"], msg) from e


# --- the pipeline for one form -------------------------------------------------------

async def voice_form(
    redis, jid: uuid.UUID, *, job: Job, project: Project, sv: ScriptVersion, voice: str, form: str, chat_fn=None,
) -> Voicing:
    language = sv.script["language"]
    L = _labels(language, form, voice)
    label, voice_label = L["label"], L["voice_label"]
    current = {"stage": L["voice"], "message": f"Generating voice{label}"}

    # Hinglish in the Devanagari mix: the voiced text must be mostly Devanagari, or the voice reads English.
    if language == "hinglish" and form == "spoken":
        from app.pipeline import quality
        spoken = [x["spoken"] for x in (sv.script.get("lines") or sv.script.get("segments") or [])
                  if x.get("part") != "beat"]
        share = quality.devanagari_share(spoken, quality.neutral_for(project))
        if share is not None and share < quality.HINDI_MIN:
            msg = (f"Generating voice{label} — not voiced: only {round(share * 100)}% of this Hinglish script is "
                   "Hindi, so it would sound English. Regenerate the script.")
            await emit(redis, jid, L["voice"], FAILED, msg, percent=0)
            raise VoiceFailed(L["voice"], msg)

    if sv.script.get("format") == "reel-v1":  # Change 2: one take + music
        return await _voice_reel_form(redis, jid, job=job, project=project, sv=sv, voice=voice, form=form,
                                      L=L, current=current, chat_fn=chat_fn)

    segs: list[dict] = copy.deepcopy(sv.script["segments"])
    n = len(segs)
    slots = timing.slots([s["start"] for s in segs], sv.script["budget"]["speak_until"])

    async with SessionLocal() as session:
        voicing = Voicing(job_id=jid, version=sv.version, voice=voice, form=form, status="running")
        session.add(voicing)
        await session.commit()
        await session.refresh(voicing)
    vid = voicing.id
    out_dir = Path(job.video_path).parent / "voice" / f"v{sv.version}_{voice}_{form}_{vid}"
    fitter = ClipFitter(redis, jid, job=job, project=project, sv=sv, voice=voice, form=form, out_dir=out_dir,
                        timing_stage=L["timing"], label=label, chat_fn=chat_fn)

    try:
        # 1. First takes, in parallel.
        await emit(redis, jid, L["voice"], STARTED, f"Generating voice{voice_label} — segment 0 of {n}", percent=0)
        done = 0

        async def first(i: int) -> Take:
            nonlocal done
            t = await fitter.take(i, segs[i - 1], 0)
            done += 1
            await emit(redis, jid, L["voice"], STARTED,
                       f"Generating voice{voice_label} — segment {done} of {n}", percent=round(100 * done / n))
            return t

        firsts = await run_all([first(i) for i in range(1, n + 1)])
        await emit(redis, jid, L["voice"], DONE, f"Generating voice{voice_label} — {n} segments", percent=100)

        # 2. Timing: measure and fix each clip.
        current.update(stage=L["timing"], message=f"Checking timing{label}")
        await emit(redis, jid, L["timing"], STARTED, current["message"], percent=0)
        results = await run_all([fitter.fix(i, t, slots[i - 1]) for i, t in enumerate(firsts, 1)])
        await emit(
            redis, jid, L["timing"], DONE, f"Checking timing{label} — {_outcome_counts(results)}",
            detail="\n".join(_segment_line(r) for r in results), percent=100,
        )

        # 3. Build the track.
        current.update(stage=L["track"], message=f"Building the audio track{label}")
        v = await _build_and_save(redis, jid, job, vid, sv.version, out_dir, results, fitter.ledger, L, voice)
        if firsts[0].speech.model != FAKE_MODEL:  # only learn rates from real voices
            await _update_rate(rate_key(language, form), voice, firsts)
        return v
    except Exception as e:  # reported in the feed, then re-raised as VoiceFailed
        await _fail_voicing(redis, jid, vid, sv.version, fitter.ledger, current, e)


async def _voice_reel_form(redis, jid, *, job, project, sv, voice, form, L, current, chat_fn=None) -> Voicing:
    from app.pipeline.reel_voice import voice_reel
    ledger = Ledger()
    labels = {**L, "current": current}
    try:
        return await voice_reel(redis, jid, job=job, project=project, sv=sv, voice=voice, form=form,
                                labels=labels, ledger=ledger, chat_fn=chat_fn)
    except Exception as e:
        if "vid" not in labels:
            raise
        await _fail_voicing(redis, jid, labels["vid"], sv.version, ledger, current, e)


async def _build_and_save(redis, jid, job: Job, vid: int, version: int, out_dir: Path, results: list[dict],
                          ledger: Ledger, L: dict, voice: str) -> Voicing:
    await emit(redis, jid, L["track"], STARTED, f"Building the audio track{L['label']}", percent=0)
    wav, mp3 = out_dir / "track.wav", out_dir / "track.mp3"
    length = await audio.assemble([(out_dir / r["clip"], r["start"]) for r in results], job.duration_s, wav, mp3)
    n_speech, n_rewrites = len(ledger.speech), len(ledger.chat)
    cost = await _log_costs(jid, version, ledger)
    red = any(r["flag"] == "red" for r in results)
    async with SessionLocal() as session:
        v = await session.get(Voicing, vid)
        v.status, v.segments, v.wav_path, v.mp3_path = "done", results, str(wav), str(mp3)
        v.duration_s, v.has_red_flags, v.cost_usd = round(length, 3), red, round(cost, 6)
        await session.commit()
    await emit(
        redis, jid, L["track"], DONE,
        f"Building the audio track{L['label']} — {length:.1f} s, matches the video",
        detail=f"Voice: {voice} · speech calls: {n_speech} · rewrites: {n_rewrites} · cost ${cost:.4f}"
               + ("\n⚑ A line was cut short; check it before Proceed." if red else ""),
        percent=100,
    )
    return v


# --- Regenerate this line (Phase 5) ------------------------------------------------------

LINE_TARGET_FILL = 0.95  # aim a rewritten line at 95% of its slot


async def regenerate_line(redis, jid: uuid.UUID, base_vid: int, index: int, instruction: str | None,
                          chat_fn=None) -> Voicing:
    """Rewrite one line (with an optional note), voice it, fit it, rebuild the track.
    Saved as a new voicing based on `base_vid`; the old one stays playable."""
    async with SessionLocal() as session:
        base = await session.get(Voicing, base_vid)
        job = await session.get(Job, jid)
        project = await session.get(Project, job.project_id)
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == jid, ScriptVersion.version == base.version)
        )
    language = sv.script["language"]
    L = _labels(language, base.form, base.voice)
    segs = copy.deepcopy(base.segments)
    seg = next(s for s in segs if s["index"] == index)
    slot = seg["slot_s"]

    note = f"Line {index} regenerated" + (f": “{instruction}”" if instruction else "")
    async with SessionLocal() as session:
        new = Voicing(job_id=jid, version=base.version, voice=base.voice, form=base.form, status="running",
                      based_on_id=base.id, note=note)
        session.add(new)
        await session.commit()
        await session.refresh(new)
    vid = new.id
    old_dir = Path(base.wav_path).parent
    out_dir = Path(job.video_path).parent / "voice" / f"v{base.version}_{base.voice}_{base.form}_{vid}"
    fitter = ClipFitter(redis, jid, job=job, project=project, sv=sv, voice=base.voice, form=base.form,
                        out_dir=out_dir, timing_stage=L["timing"], label=L["label"], chat_fn=chat_fn)
    current = {"stage": "line", "message": f"Regenerating line {index}"}
    try:
        # Other lines keep their finished clips.
        for s in segs:
            if s["index"] != index:
                shutil.copyfile(old_dir / s["clip"], out_dir / s["clip"])

        # 1. Rewrite.
        await emit(redis, jid, "line", STARTED, f"Regenerating line {index} — rewriting it", percent=0)
        wps = await _learned_wps(rate_key(language, base.form), base.voice, language)
        target = max(2, round(slot * wps * LINE_TARGET_FILL))
        rewritten, fixes = await fitter.rewrite(seg, index=index, mode="rewrite", target=target,
                                                instruction=instruction)
        unverified = unverified_numbers(rewritten["text"], fact_values(fact_sources(job, project)))
        await emit(
            redis, jid, "line", DONE,
            f"Regenerating line {index} — {word_count(rewritten['text'])} words",
            detail=(f"Your note: {instruction}\n" if instruction else "") + f"New line: {rewritten['text']}"
                   + (f"\nCouldn't follow all of the note: {rewritten['rewrite_note']}" if rewritten.get("rewrite_note") else "")
                   + (f"\n⚠ Numbers not in the project facts: {', '.join(unverified)}" if unverified else "")
                   + ("\nAuto-fixed: " + "; ".join(fixes) if fixes else ""),
            percent=100,
        )

        # 2. Voice and fit.
        current.update(stage=L["voice"], message=f"Generating voice{L['voice_label']} — line {index}")
        await emit(redis, jid, L["voice"], STARTED, current["message"], percent=0)
        t = await fitter.take(index, rewritten, 100)
        await emit(redis, jid, L["voice"], DONE, current["message"], percent=100)
        current.update(stage=L["timing"], message=f"Checking timing{L['label']}")
        await emit(redis, jid, L["timing"], STARTED, f"Checking timing{L['label']} — line {index}", percent=0)
        # With a note, the marketer's wording wins: never pad the line back out (silence is fine).
        result = await fitter.fix(index, t, slot, attempt0=100, allow_extend=not instruction)
        result.update(regenerated=True, instruction=instruction, unverified=unverified,
                      rewrite_note=rewritten.get("rewrite_note"))
        await emit(redis, jid, L["timing"], DONE, f"Checking timing{L['label']} — {_segment_line(result)}",
                   percent=100)
        results = [result if s["index"] == index else s for s in segs]

        # 3. Rebuild.
        current.update(stage=L["track"], message=f"Building the audio track{L['label']}")
        return await _build_and_save(redis, jid, job, vid, base.version, out_dir, results, fitter.ledger, L, base.voice)
    except Exception as e:
        await _fail_voicing(redis, jid, vid, base.version, fitter.ledger, current, e)


async def _learned_wps(key: str, voice: str, language: str) -> float:
    async with SessionLocal() as session:
        row = await session.get(VoiceRate, (key, voice))
    if row and row.samples > 0:
        return row.avg_words_per_s
    return DEFAULT_WPS.get(language, 2.3)


async def line_task(ctx: dict, job_id: str, voicing_id: int, index: int, instruction: str | None,
                    return_state: str) -> None:
    jid = uuid.UUID(job_id)
    try:
        await regenerate_line(ctx["redis"], jid, voicing_id, index, instruction)
    except VoiceFailed:
        pass  # already reported in the feed
    finally:
        await _restore_state(ctx["redis"], jid, return_state)


async def _restore_state(redis, jid: uuid.UUID, return_state: str) -> None:
    """State first, then an event, so the page refreshes after the change (see pipeline/settle.py)."""
    from app.pipeline.settle import set_state
    await set_state(redis, jid, return_state if return_state in RESTORABLE else JobState.REVIEW)


RESTORABLE = (JobState.REVIEW, JobState.AWAITING_INPUTS, JobState.READY_TO_MERGE)


def _outcome_counts(results: list[dict]) -> str:
    fit = sum(1 for r in results if r["outcome"] == "keep" and not r["rewritten"])
    sped = sum(1 for r in results if r["outcome"] == "tempo")
    short = sum(1 for r in results if r["shortens"])
    ext = sum(1 for r in results if r["extended"])
    flagged = sum(1 for r in results if r["flag"])
    parts = [f"{fit} fit"]
    if sped:
        parts.append(f"{sped} sped up")
    if short:
        parts.append(f"{short} shortened")
    if ext:
        parts.append(f"{ext} extended")
    if flagged:
        parts.append(f"{flagged} flagged")
    return ", ".join(parts)


def _segment_line(r: dict) -> str:
    how = {
        "keep": "fits", "tempo": f"sped up {r['tempo']:.2f}×", "tempo_flag": f"⚑ {r['tempo']:.2f}× — check",
        "fade": "⚑ cut short at the slot end — shorten this line",
    }.get(r["outcome"], r["outcome"])
    extra = (f", shortened {r['shortens']}×" if r["shortens"] else "") + (", extended" if r["extended"] else "")
    return (f"Segment {r['index']}: {r['first_take_s']:.1f} s → {r['final_s']:.1f} s in a {r['slot_s']:.1f} s slot "
            f"({how}{extra})")


async def _log_costs(jid: uuid.UUID, version: int, ledger: Ledger) -> float:
    """Exact speech cost from OpenRouter's generation stats, else an estimate; plus rewrite calls."""
    costs = await asyncio.gather(*(lookup_cost(r.generation_id) for r, _ in ledger.speech))
    total = 0.0
    async with SessionLocal() as session:
        for (r, secs), exact in zip(ledger.speech, costs):
            cost = exact if exact is not None else (0.0 if r.model == FAKE_MODEL else estimate_cost(secs, r.chars))
            total += cost
            session.add(AICall(
                job_id=jid, version=version, kind="tts" if exact is not None else "tts_estimated",
                model=r.model, prompt_tokens=r.chars, completion_tokens=round(secs * AUDIO_TOKENS_PER_S),
                cost_usd=cost, generation_id=r.generation_id, ms=r.ms, ok=True,
            ))
        for c in ledger.chat:
            total += c.cost_usd or 0
            session.add(AICall(
                job_id=jid, version=version, kind="rewrite", model=c.model, prompt_tokens=c.prompt_tokens,
                completion_tokens=c.completion_tokens, cost_usd=c.cost_usd, generation_id=c.generation_id,
                ms=c.ms, ok=True,
            ))
        await session.commit()
    ledger.speech.clear()
    ledger.chat.clear()
    return total


async def _update_rate(language_key: str, voice: str, firsts: list[Take]) -> None:
    """Natural speaking rate from the first takes (before any speed-up), into voice_rates."""
    words = sum(word_count(t.seg["text"]) for t in firsts)
    seconds = sum(max(0.1, t.measured - 2 * PAD_S) for t in firsts)
    if not words or seconds <= 0:
        return
    async with SessionLocal() as session:
        row = await session.get(VoiceRate, (language_key, voice))
        if row is None:
            row = VoiceRate(language=language_key, voice=voice, avg_words_per_s=0, samples=0)
            session.add(row)
        row.avg_words_per_s, row.samples = timing.update_rate(
            row.avg_words_per_s, row.samples, words / seconds, len(firsts)
        )
        await session.commit()


# --- entry points ----------------------------------------------------------------------

async def voice_version(
    redis, jid: uuid.UUID, version: int, voice: str | None = None, form: str | None = None
) -> None:
    """Voice one script version in every form its language needs. Raises VoiceFailed."""
    voice = voice or await default_voice()
    async with SessionLocal() as session:
        job = await session.get(Job, jid)
        project = await session.get(Project, job.project_id)
        sv = await session.scalar(
            select(ScriptVersion).where(ScriptVersion.job_id == jid, ScriptVersion.version == version)
        )
    default_form = (await forms_for(sv.script["language"], job=job))[0]
    for form in await forms_for(sv.script["language"], form, job=job):
        v = await voice_form(redis, jid, job=job, project=project, sv=sv, voice=voice, form=form)
        if form == default_form and voice == await default_voice():
            async with SessionLocal() as session:
                await session.execute(
                    update(ScriptVersion).where(ScriptVersion.id == sv.id)
                    .values(wav_path=v.wav_path, mp3_path=v.mp3_path)
                )
                await session.commit()


async def voice_task(
    ctx: dict, job_id: str, version: int, voice: str, return_state: str, form: str | None = None
) -> None:
    """arq task: 'Try another voice' / 'Voice the other style' on an existing script version."""
    jid = uuid.UUID(job_id)
    try:
        await voice_version(ctx["redis"], jid, version, voice, form)
    except VoiceFailed:
        pass  # already reported in the feed
    finally:
        await _restore_state(ctx["redis"], jid, return_state)
