"""Change 2: voice a reel script as ONE continuous take, fit it, then mix it with the music.

1. Split only at [BEAT] markers (each becomes BEAT_S of silence) or, when a part has more than
   ~75 s of speech, at a line boundary (SENTENCE_GAP_S pause). At most MAX_CALLS TTS calls.
2. Fit the whole take into the speaking window: atempo up to MAX_TEMPO; still too long →
   Qwen shortens the whole script (max 2 tries) and it's re-voiced; still too long → MAX_TEMPO +
   fade at the window's end + a red flag. Too short is fine: the music fills.
3. Voice track (exact video length), music bed (trimmed/looped, fade out), voice + music mix.
   The voicing's wav/mp3 = the MIX (what merge uses); voice and music files are in `music`."""

import copy
import json
import uuid
from pathlib import Path

from app.ai.json_call import call_json
from app.ai.openrouter import AIError
from app.ai.tts import FAKE_MODEL, speak
from app.db import SessionLocal
from app.facts import CTAS
from app.icps import ICPS_BY_ID
from app.models import Job, Project, ScriptVersion, VoiceRate, Voicing
from app.music.library import MOODS, load_library
from app.music.mixdown import build_bed, mix_voice_and_music
from app.pipeline import audio, quality, reel, timing
from app.pipeline.audio import PAD_S
from app.pipeline.claims import allowed_groups
from app.pipeline.events import DONE, STARTED, emit
from app.pipeline.reel_generate import brief_for, claim_ctx_for, estimate_timings, rate_key, segments_view
from app.pipeline.script import word_count
from app.pipeline.spoken_numbers import fix_segments

MAX_CALLS = 3
LONG_PART_S = 75.0
SENTENCE_GAP_S = 0.35
MAX_TEMPO = 1.08
MAX_SHORTENS = 2

REEL_BASE = ("Energetic, confident Indian real-estate reel host. Upbeat, smiling, conversational. Brisk pace with "
             "natural pauses at full stops. Emphasise numbers and the project name.")
REEL_BY_ICP = {
    "lifestyle_upgrade": "Polished and aspirational, slightly slower, warm.",
    "second_home": "Polished and aspirational, slightly slower, warm.",
    "family_upgrade": "Warm, friendly, excited for them.",
    "first_time_buyer": "Warm, friendly, excited for them.",
    "first_time_investor": "Crisp, confident, fact-forward.",
    "seasoned_investor": "Crisp, confident, fact-forward.",
    "nri_investment": "Crisp, confident, fact-forward.",
    "nri_home_buyer": "Warm and reassuring, like a friend back home.",
}


# With a chosen Mood only the neutral part of the base line is kept; the mood's tone line sets the energy.
REEL_NEUTRAL = ("Indian real-estate reel host. Conversational, with natural pauses at full stops. "
                "Emphasise numbers and the project name.")


def reel_instructions(icp_id: str, voice_tone: str | None = None) -> str:
    """REEL_STYLE.md section 8: base line + the ICP's line. With a Mood: the neutral base + the mood's tone."""
    if voice_tone:
        return f"{REEL_NEUTRAL} {voice_tone}"
    return f"{REEL_BASE} {REEL_BY_ICP.get(icp_id, '')}".strip()


def split_parts(lines: list[dict], form: str, wps: float) -> list[dict]:
    """[{"lines": [idx...], "text": str, "gap_after": seconds}] — split at beats, then long parts."""
    parts, cur = [], []
    for i, l in enumerate(lines):
        if l["part"] == "beat":
            if cur:
                parts.append({"lines": cur, "gap_after": reel.BEAT_S})
            cur = []
        else:
            cur.append(i)
    if cur:
        parts.append({"lines": cur, "gap_after": 0.0})

    def est(idx: list[int]) -> float:
        return sum(word_count(lines[i]["text"]) for i in idx) / max(wps, 0.5)

    changed = True
    while changed and len(parts) < MAX_CALLS:
        changed = False
        longest = max(range(len(parts)), key=lambda k: est(parts[k]["lines"]))
        p = parts[longest]
        if est(p["lines"]) > LONG_PART_S and len(p["lines"]) > 1:
            # split at the line boundary closest to the middle (by words)
            total, acc, cut = est(p["lines"]), 0.0, 1
            for k, i in enumerate(p["lines"][:-1], 1):
                acc += word_count(lines[i]["text"]) / max(wps, 0.5)
                if acc >= total / 2:
                    cut = k
                    break
            a = {"lines": p["lines"][:cut], "gap_after": SENTENCE_GAP_S}
            b = {"lines": p["lines"][cut:], "gap_after": p["gap_after"]}
            parts[longest:longest + 1] = [a, b]
            changed = True
    for p in parts:
        p["text"] = " ".join((lines[i].get(form) or lines[i]["spoken"]).strip() for i in p["lines"])
    parts[-1]["gap_after"] = 0.0
    return parts


def fit_plan(speech_s: list[float], gaps: float, window_s: float) -> tuple[str, float]:
    """("fits" | "tempo" | "shorten", tempo). speech_s = trimmed part lengths."""
    need = sum(speech_s) + gaps
    if need <= window_s + 0.05:
        return "fits", 1.0
    avail = window_s - gaps
    tempo = sum(speech_s) / max(avail, 0.1)
    if tempo <= MAX_TEMPO:
        return "tempo", round(tempo, 4)
    return "shorten", MAX_TEMPO


async def _voice_parts(parts, voice, instructions, out_dir: Path, attempt: int, ledger: list):
    """TTS each part (sequentially: max 3) and trim. Returns trimmed paths and lengths."""
    paths, lengths = [], []
    for k, p in enumerate(parts, 1):
        raw = out_dir / f"take{attempt}_part{k}_raw.wav"
        trimmed = out_dir / f"take{attempt}_part{k}.wav"
        res = await speak(p["text"], voice, instructions, raw)
        await audio.trim_silence(raw, trimmed)
        secs = await audio.duration(trimmed)
        ledger.append((res, secs))
        paths.append(trimmed)
        lengths.append(secs)
    return paths, lengths


async def _shorten(job: Job, project: Project, sv_script: dict, lines: list[dict], budget: reel.ReelBudget,
                   measured: float, form: str, chat_fn=None) -> tuple[list[dict], list]:
    """Qwen rewrites the whole script shorter; same checks as the first write, then the fact audit."""
    icp = ICPS_BY_ID[job.icp]
    name = (project.facts or {}).get("project_name") or (project.supplement_facts or {}).get("project_name") or (
        ((project.file_check or {}).get("found") or {}).get("project_name"))
    supplement = project.supplement_facts or {}
    sources = [project.knowledge_md or "", job.answers["contact"]] + [v for v in supplement.values() if v]
    allowed = allowed_groups(sources)
    claim_ctx = claim_ctx_for(project, sources)
    avoid = sv_script.get("avoid")
    words = sum(word_count(l["text"]) for l in lines if l["part"] != "beat")
    target = max(10, int(words * (budget.speak_seconds / max(measured, 0.1)) * 0.95))

    def parse(data):
        s = reel.ReelIn.model_validate(data)
        fix_segments([l for l in s.lines if l.part != "beat"], job.language)
        reel.check_reel(s, language=job.language, project_name=name, pronunciation=project.pronunciation,
                        allowed_claims=allowed, facts_sources=sources, max_beats=budget.max_beats,
                        claim_ctx=claim_ctx, avoid=avoid, neutral=quality.neutral_for(project, name))
        return s

    current = {"hook_formula": sv_script.get("hook_formula"), "lines": [
        {k: l.get(k) for k in ("part", "text", "spoken", "spoken_roman")} for l in lines]}
    kwargs = {"chat_fn": chat_fn} if chat_fn else {}
    messages = reel.shorten_messages(reel.system_prompt(), brief_for(job, project, icp, job.scenes or [], budget, name,
                                                                     avoid=avoid),
                                     current, target, measured, budget.speak_seconds)
    s, results = await call_json(messages, json_schema=reel.REEL_SCHEMA, schema_name="reel_script", parse=parse,
                                 temperature=0.4, max_tokens=16000, **kwargs)

    async def fix(script, bad):
        idx = [i for i, l in enumerate(script.lines, 1) if l.part != "beat"]
        bad = [{**c, "line": idx[c["line"] - 1]} for c in bad]
        cur = {"hook_formula": script.hook_formula, "lines": [l.model_dump() for l in script.lines]}
        msgs = messages[:-1] + [{"role": "user", "content": messages[-1]["content"] + quality.fix_section(bad)
                                 + "\n## Current script\n```json\n" + json.dumps(cur, ensure_ascii=False) + "\n```\n"}]
        new, more = await call_json(msgs, json_schema=reel.REEL_SCHEMA, schema_name="reel_script", parse=parse,
                                    temperature=0.4, max_tokens=16000, **kwargs)
        results.extend(more)
        return new

    s, report, audit_results = await quality.audit_and_fix(
        lines_of=lambda x: [l.text for l in x.lines if l.part != "beat"], fix=fix,
        facts_md="\n\n".join(x for x in sources if x), facts_text="\n".join(sources), contact=job.answers["contact"],
        cta_label=CTAS[job.answers["cta"]], script=s, chat_fn=chat_fn)
    results.extend(audit_results)
    return estimate_timings([l.model_dump() for l in s.lines], budget), results


async def _learn_rate(language: str, form: str, voice: str, lines: list[dict], parts, lengths,
                      wps_factor: float = 1.0) -> None:
    """Stores the voice's BASE rate: the measured rate with the Mood's speed factor taken out, so every
    mood keeps learning one rate per voice and style."""
    words = sum(word_count(lines[i]["text"]) for p in parts for i in p["lines"])
    seconds = sum(max(0.1, s - 2 * PAD_S) for s in lengths)
    if not words or seconds <= 0:
        return
    words = words / (wps_factor or 1.0)
    key = rate_key(language, form)
    async with SessionLocal() as session:
        row = await session.get(VoiceRate, (key, voice))
        if row is None:
            row = VoiceRate(language=key, voice=voice, avg_words_per_s=0, samples=0)
            session.add(row)
        row.avg_words_per_s, row.samples = timing.update_rate(row.avg_words_per_s, row.samples, words / seconds,
                                                               len(parts))
        await session.commit()


def line_results(lines: list[dict], parts, starts: list[float], lengths: list[float], tempo: float,
                 shortens: int, red: bool, clips: list[str]) -> list[dict]:
    """Per-line entries for the voicing (estimated positions inside each part, by characters)."""
    out, index = [], 0
    for p, start, length, clip in zip(parts, starts, lengths, clips):
        chars = [max(1, len(lines[i]["text"])) for i in p["lines"]]
        total = sum(chars)
        t = start
        for i, c in zip(p["lines"], chars):
            index += 1
            dur = length * c / total
            l = lines[i]
            out.append({
                "index": index, "component": l["part"], "start": round(t, 2), "end": round(t + dur, 2),
                "scene": "", "text": l["text"], "spoken": l["spoken"], "spoken_roman": l.get("spoken_roman"),
                "slot_s": round(dur, 2), "first_take_s": round(dur, 2), "final_s": round(dur, 2),
                "tempo": tempo, "shortens": shortens, "extended": False, "rewritten": shortens > 0,
                "flag": "red" if red else None, "outcome": "fade" if red else ("tempo" if tempo > 1.001 else "keep"),
                "notes": [], "clip": clip,
            })
            t += dur
    return out


MISSING_MUSIC = "is missing from the library; made without music"


KEPT_SOUND = "The video's original sound is kept, ducked under the voice."


def missing_music_warning(track_id: str, keeps_sound: bool = False) -> str:
    return f"Music track {track_id} {MISSING_MUSIC}." + (f" {KEPT_SOUND}" if keeps_sound else "")


def keeps_original_when_music_missing(job) -> bool:
    """Without music the default is to keep the video's own sound (ducked, as in Phase 6), if it has
    any; a caller who explicitly sent keep_original_audio=false still gets voice only."""
    return bool(job.has_audio) and (getattr(job, "request", None) or {}).get("keep_original_audio") is not False


def music_warnings(voicing) -> list[str]:
    """The missing-music warning kept in a voicing's note, for the job's warnings."""
    return [part for part in (getattr(voicing, "note", None) or "").split(" · ") if MISSING_MUSIC in part]


async def voice_reel(redis, jid: uuid.UUID, *, job: Job, project: Project, sv: ScriptVersion, voice: str, form: str,
                     labels: dict, ledger, chat_fn=None) -> Voicing:
    """Voice one form of a reel script. `ledger` is voice.Ledger (cost logging). Raises on failure;
    the caller (voice.voice_form) reports it."""
    script = sv.script
    language = script["language"]
    budget = reel.ReelBudget(**script["budget"])
    lines = copy.deepcopy(script["lines"])
    vlabel, label = labels["voice_label"], labels["label"]

    async with SessionLocal() as session:
        v = Voicing(job_id=jid, version=sv.version, voice=voice, form=form, status="running", style="reel")
        session.add(v)
        await session.commit()
        await session.refresh(v)
    vid = v.id
    labels["vid"] = vid
    out_dir = Path(job.video_path).parent / "voice" / f"v{sv.version}_{voice}_{form}_{vid}_reel"
    out_dir.mkdir(parents=True, exist_ok=True)
    mood = script.get("mood") or {}
    instructions = reel_instructions(job.icp, mood.get("voice_tone"))
    speech_ledger: list = []
    shortens, red, tempo = 0, False, 1.0
    notes: list[str] = []

    while True:
        parts = split_parts(lines, form, budget.words_per_second)
        n = len(parts)
        labels["current"].update(stage=labels["voice"], message=f"Generating voice{vlabel}")
        await emit(redis, jid, labels["voice"], STARTED,
                   f"Generating voice{vlabel} — one take" + (f" in {n} parts" if n > 1 else ""), percent=0)
        paths, lengths = await _voice_parts(parts, voice, instructions, out_dir, shortens, speech_ledger)
        gaps = sum(p["gap_after"] for p in parts)
        await emit(redis, jid, labels["voice"], DONE,
                   f"Generating voice{vlabel} — one take, {sum(lengths) + gaps:.1f} s"
                   + (f" ({n} parts joined at the [BEAT] pauses)" if n > 1 else ""),
                   detail=f"Instructions: {instructions}", percent=100)
        if shortens == 0 and speech_ledger and speech_ledger[0][0].model != FAKE_MODEL:
            await _learn_rate(language, form, voice, lines, parts, lengths, mood.get("wps_factor", 1.0))

        labels["current"].update(stage=labels["timing"], message=f"Checking timing{label}")
        decision, tempo = fit_plan(lengths, gaps, budget.speak_seconds)
        if decision != "shorten":
            break
        if shortens >= MAX_SHORTENS:
            red = True
            notes.append(f"Still {sum(lengths) + gaps:.1f} s after {shortens} shorter rewrites: sped up "
                         f"{MAX_TEMPO}× and faded out at {budget.speak_until:.1f} s.")
            break
        await emit(redis, jid, labels["timing"], STARTED,
                   f"Checking timing{label} — {sum(lengths) + gaps:.1f} s of speech for a "
                   f"{budget.speak_seconds:.1f} s window, asking for a shorter script", percent=50)
        try:
            lines, results = await _shorten(job, project, script, lines, budget, sum(lengths) + gaps, form, chat_fn)
        except AIError as e:
            red = True
            notes.append(f"Shortening didn't work ({e}); sped up {MAX_TEMPO}× and faded out.")
            break
        ledger.chat.extend(results)
        shortens += 1

    # Place the parts: speak_from, then each part + its gap.
    finished, starts, final_lengths, t = [], [], [], budget.speak_from
    for k, (p, path) in enumerate(zip(parts, paths), 1):
        dst = out_dir / f"final_part{k}.wav"
        cut = None
        if red:
            remaining = budget.speak_until - t
            cut = max(0.5, remaining) if (await audio.duration(path)) / tempo > remaining else None
        await audio.finish_clip(path, dst, tempo=tempo, cut_at=cut)
        length = await audio.duration(dst)
        finished.append((dst, t))
        starts.append(t)
        final_lengths.append(length)
        t += length + p["gap_after"]
        if red and t >= budget.speak_until:
            break
    parts = parts[:len(finished)]
    how = ("fits" if tempo <= 1.001 else f"sped up {tempo:.2f}×") + (f", shortened {shortens}×" if shortens else "")
    await emit(redis, jid, labels["timing"], DONE,
               f"Checking timing{label} — {how}" + (" ⚑ cut short" if red else ""),
               detail=f"Speech {starts[0]:.1f}–{t:.1f} s (window {budget.speak_from:.1f}–{budget.speak_until:.1f} s)"
                      + ("\n" + "\n".join(notes) if notes else ""), percent=100)

    # Voice track, then music.
    labels["current"].update(stage=labels["track"], message=f"Mixing voice and music{label}")
    await emit(redis, jid, labels["track"], STARTED, f"Mixing voice and music{label}", percent=0)
    total = job.duration_s
    voice_wav, voice_mp3 = out_dir / "voice.wav", out_dir / "voice.mp3"
    await audio.assemble(finished, total, voice_wav, voice_mp3)

    music = dict(script.get("music") or {}) or None
    music_warning = None
    if music:
        lib = load_library()
        track = next((x for x in lib["tracks"] if x["id"] == music["track_id"]), None)
        if track is None or not Path(track["path"]).exists():
            # The MP3s aren't in git: a missing file means voice only, never a failed job.
            music_warning = missing_music_warning(music["track_id"], keeps_original_when_music_missing(job))
            await emit(redis, jid, labels["track"], STARTED, f"Mixing voice and music{label} — ⚠ {music_warning}",
                       detail="Copy the music library MP3s into music_library/ (see the README).", percent=10)
            music = None
    if music:
        bed_wav, bed_mp3 = out_dir / "music.wav", out_dir / "music.mp3"
        loop = await build_bed(Path(track["path"]), float(track.get("bpm") or 100), total, bed_wav)
        await audio._run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(bed_wav), "-c:a", "libmp3lame",
                         "-b:a", "192k", str(bed_mp3))
        mix_wav, mix_mp3 = out_dir / "mix.wav", out_dir / "mix.mp3"
        length = await mix_voice_and_music(voice_wav, bed_wav, total, mix_wav, mix_mp3)
        music.update(voice_wav=str(voice_wav), voice_mp3=str(voice_mp3), music_mp3=str(bed_mp3), looped=loop["looped"])
        main_wav, main_mp3 = mix_wav, mix_mp3
        mixed = (f"{MOODS[music['mood']][0]} track {music['track_id']}"
                 + (", looped" if loop["looped"] else "") + " · full level before the first word, in pauses and "
                 "after the CTA; ducked under the voice · fade-out over the last 1.5 s"
                 + (" · PLACEHOLDER music" if music.get("placeholder") else ""))
    else:
        length = await audio.duration(voice_wav)
        main_wav, main_mp3 = voice_wav, voice_mp3
        mixed = "no music"

    from app.pipeline.voice import _log_costs  # local import: voice imports this module
    ledger.speech.extend(speech_ledger)
    cost = await _log_costs(jid, sv.version, ledger)
    results = line_results(lines, parts, starts, final_lengths, tempo, shortens, red,
                           [p.name for p, _ in finished])
    async with SessionLocal() as session:
        v = await session.get(Voicing, vid)
        v.status, v.segments, v.wav_path, v.mp3_path = "done", results, str(main_wav), str(main_mp3)
        v.duration_s, v.has_red_flags, v.cost_usd, v.music = round(length, 3), red, round(cost, 6), music
        v.note = " · ".join(x for x in [f"Script shortened {shortens}× to fit" if shortens else None,
                                        music_warning] if x) or None
        await session.commit()
        if shortens:  # keep the script view in step with the audio
            s = await session.get(ScriptVersion, sv.id)
            s.script = {**s.script, "lines": lines, "segments": segments_view(lines),
                        "word_count": sum(word_count(l["text"]) for l in lines if l["part"] != "beat"),
                        "shortened": shortens,
                        "hindi_share": quality.hindi_share([l["spoken"] for l in lines if l["part"] != "beat"],
                                                           quality.neutral_for(project))
                        if language in ("hinglish", "hindi") else None}
            await session.commit()
    await emit(redis, jid, labels["track"], DONE,
               f"Mixing voice and music{label} — {length:.1f} s, matches the video",
               detail=f"Voice: {voice} · {mixed} · cost ${cost:.4f}"
                      + (f"\n⚠ {music_warning}" if music_warning else "")
                      + ("\n⚑ The voice was cut short; check it before Proceed." if red else ""),
               percent=100)
    async with SessionLocal() as session:
        return await session.get(Voicing, vid)
