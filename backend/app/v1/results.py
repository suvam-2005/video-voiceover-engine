"""The voiceover object returned by GET /v1/voiceovers/{id}, Socket.IO and webhooks.

Stable promise (Change 2 will only add fields): id, status, files, summary, cost_usd, warnings,
accuracy_notes, error. `script` carries format "segments-v1"; its shape may change."""

from app import moods
from app.pipeline import quality
from datetime import datetime, timezone

from sqlalchemy import func, select

from app.models import AICall, Job, JobEvent, JobState, Output, ScriptVersion, Voicing
from app.v1.security import signed_file_url, signed_preview_url

STATUS = {
    JobState.QUEUED: "queued",
    JobState.PREVIEW_READY: "preview_ready",
    JobState.DONE: "done",
    JobState.FAILED: "failed",
    JobState.CANCELLED: "cancelled",
}
COST_GROUPS = {"script": {"script", "scenes", "file_check", "fact_audit", "fact_fix", "lengthen"}, "voice": {"tts", "tts_estimated"}}


def api_status(job: Job) -> str:
    return STATUS.get(job.state, "processing")


async def build_result(session, job: Job) -> dict:
    sv = await session.scalar(
        select(ScriptVersion).where(ScriptVersion.job_id == job.id).order_by(ScriptVersion.version.desc()).limit(1)
    )
    version = sv.version if sv else None
    last_event = await session.scalar(
        select(JobEvent).where(JobEvent.job_id == job.id).order_by(JobEvent.id.desc()).limit(1)
    )
    output = await session.scalar(
        select(Output).where(Output.job_id == job.id, Output.status == "done").order_by(Output.id.desc()).limit(1)
    )
    voicing = await session.get(Voicing, output.voicing_id) if output and output.voicing_id else None
    status = api_status(job)
    if status == "preview_ready" and job.chosen_voicing_id:  # the previewed version, not an older final one
        voicing = await session.get(Voicing, job.chosen_voicing_id)
        output = None
    costs = dict((await session.execute(
        select(AICall.kind, func.coalesce(func.sum(AICall.cost_usd), 0.0)).where(AICall.job_id == job.id)
        .group_by(AICall.kind)
    )).all())
    total = sum(float(v or 0) for v in costs.values())
    grouped = {name: sum(float(costs.get(k, 0) or 0) for k in kinds) for name, kinds in COST_GROUPS.items()}

    files = None
    if output and status == "done" and not job.files_removed_at:
        jid = str(job.id)
        video, exp = signed_file_url(jid, output.id, "video")
        audio, _ = signed_file_url(jid, output.id, "audio")
        script, _ = signed_file_url(jid, output.id, "script")
        files = {
            "video_url": video, "audio_url": audio, "script_url": script, "file_name": output.file_base,
            "expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat(),
        }
    preview = None
    if status == "preview_ready" and voicing and not job.files_removed_at:
        url, exp = signed_preview_url(str(job.id), voicing.id)
        preview = {"version": voicing.version, "audio_url": url,
                   "expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat()}

    s = (sv.script if sv else {}) or {}
    lines = [
        {"start": seg["start"], "end": round(seg["start"] + seg.get("final_s", seg["end"] - seg["start"]), 2),
         "component": seg.get("component"), "text": seg.get("text"), "spoken": seg.get(voicing.form if voicing else "spoken")}
        for seg in ((voicing.segments if voicing else None) or s.get("segments") or [])
    ]
    unverified = (s.get("unverified_numbers") or [])
    return {
        "id": str(job.id),
        "status": status,
        "stage": {"step": last_event.stage, "message": last_event.message, "status": last_event.status}
        if last_event and status in ("queued", "processing") else None,
        "queue_position": job.queue_position if status == "queued" else None,
        "client_reference": job.client_reference,
        "version": version,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "mode": job.mode or "final",
        "files": files,
        # Preview mode (added field): set only while status is "preview_ready".
        "preview": preview,
        "summary": {
            "hook_category": s.get("hook_category"),
            "central_proposition": s.get("central_proposition"),
            "language": job.language,
            "icp": job.icp,
            "voice": voicing.voice if voicing else None,
            "style": ("devanagari_mix" if voicing.form == "spoken" else "all_roman")
            if voicing and job.language == "hinglish" else None,
            "duration_s": output.duration_s if output else job.duration_s,
            "video_copied": (output.video_mode == "copy") if output else None,
            "original_audio": ("kept" if output.keep_original_audio else "removed") if output else None,
            # Change 2 (added fields): "reel" | "synced", and the background music used (null = none).
            "voiceover_style": job.style,
            "music": ({k: (voicing.music or {}).get(k) for k in ("track_id", "mood", "bpm", "energy", "brief")}
                      if voicing and voicing.music else None),
            # Mood question (added field): the mood and the library music moods it used.
            "mood": _mood_summary(job, s, voicing),
            # Share of the voiced words that are Hindi (0–1), for Hindi and Hinglish; null for English.
            "hindi_share": quality.script_hindi_share(s),
        } if sv else None,
        "cost_usd": {"total": round(total, 6), **{k: round(v, 6) for k, v in grouped.items()},
                     "other": round(total - sum(grouped.values()), 6)},
        "warnings": list(job.warnings or []),
        "accuracy_notes": s.get("accuracy_notes") or [],
        "unverified_numbers": unverified,
        "script": {"format": s.get("format") or "segments-v1", "word_count": s.get("word_count"), "lines": lines,
                   **({"hook_formula": s.get("hook_formula"),
                       "parts": [{"part": l["part"], "text": l["text"]} for l in s.get("lines") or []]}
                      if s.get("format") == "reel-v1" else {})} if sv else None,
        "error": {"code": job.error_code or "internal_error", "message": job.error or "", "step": None}
        if status in ("failed", "cancelled") else None,
    }


def _mood_summary(job, script: dict, voicing) -> dict:
    """{id, label, music_moods}. A chosen mood lists its allowed library moods; auto lists the one used."""
    m = script.get("mood") or moods.snapshot(job.mood)
    used = (voicing.music or {}).get("mood") if voicing and voicing.music else None
    allowed = m.get("music_moods") if m.get("id") != moods.DEFAULT else ([used] if used else [])
    return {"id": m.get("id", moods.DEFAULT), "label": m.get("label") or moods.label(m.get("id")),
            "music_moods": allowed if job.style == "reel" else []}
