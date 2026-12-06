"""ffmpeg / ffprobe helpers for voice clips and the assembled track.
All clips are 24 kHz mono 16-bit PCM WAV (what Gemini TTS returns)."""

import asyncio
import json
from pathlib import Path

RATE = 24000
PAD_S = 0.08  # silence kept at each end of a trimmed clip, so soft word endings aren't clipped
SILENCE_DB = -45
LOUDNESS_I = -16  # LUFS, the spec's loudnorm level
FADE_S = 0.3
TRACK_TOLERANCE_S = 0.05
FFMPEG_TIMEOUT_S = 300

_PCM = ["-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le"]


class AudioError(Exception):
    """Audio processing failed; worded for the user."""


async def _run(*args: str, timeout: int = FFMPEG_TIMEOUT_S) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        raise AudioError("Audio processing took too long.")
    if proc.returncode != 0:
        raise AudioError(f"Audio processing failed: {err.decode('utf-8', 'replace')[-300:]}")
    return out.decode("utf-8", "replace") + err.decode("utf-8", "replace")


async def duration(path: Path) -> float:
    out = await _run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path))
    try:
        return float(json.loads(out[out.index("{"):])["format"]["duration"])
    except (ValueError, KeyError):
        raise AudioError(f"Couldn't read the length of {path.name}.")


async def trim_silence(src: Path, dst: Path, pad: float = PAD_S, threshold_db: int = SILENCE_DB) -> None:
    """Remove leading and trailing silence, keeping `pad` seconds at each end."""
    trim = (
        f"silenceremove=start_periods=1:start_threshold={threshold_db}dB:start_silence={pad}:detection=peak"
    )
    await _run(
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
        "-af", f"{trim},areverse,{trim},areverse", *_PCM, str(dst),
    )


async def finish_clip(src: Path, dst: Path, tempo: float = 1.0, cut_at: float | None = None) -> None:
    """Speed up (atempo), optionally cut with a fade-out at `cut_at` seconds, then normalise loudness."""
    filters: list[str] = []
    if abs(tempo - 1.0) > 1e-3:
        filters.append(f"atempo={tempo:.4f}")
    if cut_at is not None:
        filters.append(f"atrim=end={cut_at:.3f}")
        filters.append(f"afade=t=out:st={max(0.0, cut_at - FADE_S):.3f}:d={FADE_S}")
    # Single-pass loudnorm so lines voiced separately sit at the same level.
    filters.append(f"loudnorm=I={LOUDNESS_I}:TP=-1.5:LRA=11")
    filters.append(f"aresample={RATE}")
    await _run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-af", ",".join(filters), *_PCM, str(dst))


async def assemble(clips: list[tuple[Path, float]], total_s: float, wav_out: Path, mp3_out: Path) -> float:
    """Place each clip at its start time on one track, pad/trim to exactly `total_s`,
    save WAV + MP3. Returns the WAV length."""
    if not clips:
        raise AudioError("There are no voice clips to put on the track.")
    args: list[str] = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    parts: list[str] = []
    for i, (path, start) in enumerate(clips):
        args += ["-i", str(path)]
        ms = max(0, round(start * 1000))
        parts.append(f"[{i}:a]aformat=sample_rates={RATE}:channel_layouts=mono,adelay={ms}:all=1[d{i}]")
    # A silent bed of exactly `total_s` goes first and sets the length (amix duration=first).
    # Padding after the mix (apad whole_dur) was not reliable: ffmpeg 7 reads inputs on separate
    # threads, and depending on the order they ended, the track sometimes stopped at the last clip
    # (seen as "8.24 s but the video is 10.00 s" in about 1 run in 25).
    parts.insert(0, f"anullsrc=r={RATE}:cl=mono:d={total_s:.3f}[bed]")
    labels = "[bed]" + "".join(f"[d{i}]" for i in range(len(clips)))
    parts.append(f"{labels}amix=inputs={len(clips) + 1}:duration=first:normalize=0:dropout_transition=0[m]")
    parts.append(f"[m]atrim=end={total_s:.3f}[out]")
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    await _run(*args, "-filter_complex", ";".join(parts), "-map", "[out]", *_PCM, str(wav_out))
    await _run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(wav_out),
               "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_out))
    length = await duration(wav_out)
    if abs(length - total_s) > TRACK_TOLERANCE_S:
        raise AudioError(f"The audio track is {length:.2f} s but the video is {total_s:.2f} s.")
    return length


async def mean_volume_db(path: Path) -> float:
    """For tests and checks: average loudness in dB (volumedetect)."""
    out = await _run("ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-")
    for line in out.splitlines():
        if "mean_volume:" in line:
            return float(line.split("mean_volume:")[1].split("dB")[0])
    raise AudioError("Couldn't measure volume.")


async def leading_trailing_silence(path: Path, threshold_db: int = SILENCE_DB) -> tuple[float, float]:
    """For tests and the first-clip check: seconds of silence at the start and end."""
    total = await duration(path)
    out = await _run("ffmpeg", "-nostdin", "-hide_banner", "-i", str(path),
                     "-af", f"silencedetect=noise={threshold_db}dB:d=0.01", "-f", "null", "-")
    starts = [float(l.split("silence_start:")[1].split()[0]) for l in out.splitlines() if "silence_start:" in l]
    ends = [float(l.split("silence_end:")[1].split()[0]) for l in out.splitlines() if "silence_end:" in l]
    lead = ends[0] if starts and starts[0] <= 0.001 and ends else 0.0
    trail = total - starts[-1] if starts and (len(ends) < len(starts) or ends[-1] >= total - 0.005) else 0.0
    return round(lead, 3), round(trail, 3)
