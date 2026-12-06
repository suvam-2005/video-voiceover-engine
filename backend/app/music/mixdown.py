"""Music bed and voice + music mix (Change 2).

Bed: the chosen track trimmed (or looped with a bar-aligned crossfade) to exactly the video's
length, fading out over the last FADE_S seconds.
Mix: the bed is split into a steady base (its level under speech) plus a "lift" that a
sidechain compressor keyed by the voice pulls down while she speaks. So the music is at full
level before the first word, in [BEAT] pauses and after the CTA, and at MUSIC_UNDER_VOICE under
speech, whatever the voice's level (same idea as Phase 6's background ducking)."""

from pathlib import Path

from app.pipeline.audio import TRACK_TOLERANCE_S, AudioError, _run, duration

RATE = 48000
FADE_S = 1.5
MUSIC_UNDER_VOICE = 0.18  # bed level while the voice speaks (bed is levelled to -16 LUFS)
DUCK_ATTACK_MS = 150
DUCK_RELEASE_MS = 500
CROSSFADE_MAX_S = 3.0
_FMT = f"aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"


def loop_points(track_s: float, bpm: float) -> tuple[float, float]:
    """(loop start, crossfade length): loop from the first bar boundary after ~4 s (skips the
    intro), crossfade 2 bars (capped)."""
    bar = 4 * 60.0 / max(bpm, 40)
    start_bars = max(1, round(4.0 / bar))
    start = min(start_bars * bar, track_s / 3)
    return round(start, 3), round(min(2 * bar, CROSSFADE_MAX_S, track_s / 4), 3)


async def build_bed(track: Path, bpm: float, total_s: float, out_wav: Path, fade_s: float = FADE_S) -> dict:
    """Write the bed (exactly total_s long). Returns {"looped": bool, "loops": n}."""
    track_s = await duration(track)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    d = f"{total_s:.3f}"
    fade = f"afade=t=out:st={max(0.0, total_s - fade_s):.3f}:d={fade_s}"
    if track_s >= total_s + 0.05:
        await _run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(track),
                   "-af", f"{_FMT},atrim=end={d},{fade},apad=whole_dur={d},atrim=end={d}",
                   "-c:a", "pcm_s16le", str(out_wav))
        return {"looped": False, "loops": 0}

    start, xf = loop_points(track_s, bpm)
    piece = track_s - start  # each repeat adds (piece - xf) seconds
    repeats = 1
    while track_s + repeats * (piece - xf) < total_s + 0.5:
        repeats += 1
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(track)]
    for _ in range(repeats):
        args += ["-ss", f"{start:.3f}", "-i", str(track)]
    chain = [f"[0:a]{_FMT}[a0]"] + [f"[{i}:a]{_FMT}[s{i}]" for i in range(1, repeats + 1)]
    prev = "a0"
    for i in range(1, repeats + 1):
        chain.append(f"[{prev}][s{i}]acrossfade=d={xf:.3f}:c1=tri:c2=tri[x{i}]")
        prev = f"x{i}"
    chain.append(f"[{prev}]atrim=end={d},{fade},apad=whole_dur={d},atrim=end={d}[out]")
    await _run(*args, "-filter_complex", ";".join(chain), "-map", "[out]", "-c:a", "pcm_s16le", str(out_wav))
    return {"looped": True, "loops": repeats}


async def mix_voice_and_music(voice_wav: Path, bed_wav: Path, total_s: float, out_wav: Path, out_mp3: Path,
                              under: float = MUSIC_UNDER_VOICE) -> float:
    """Voice on top of the ducked bed, exactly total_s long. Returns the WAV length."""
    d = f"{total_s:.3f}"
    graph = ";".join([
        f"[0:a]{_FMT},apad=whole_dur={d},atrim=end={d},asplit=2[vo][sc]",
        f"[1:a]{_FMT},apad=whole_dur={d},atrim=end={d},asplit=2[bgA][bgB]",
        f"[bgB][sc]sidechaincompress=threshold=0.003:ratio=20:attack={DUCK_ATTACK_MS}:release={DUCK_RELEASE_MS}"
        f":knee=2:makeup=1[lifted]",
        f"[bgA]volume={under:.3f}[base]",
        f"[lifted]volume={1 - under:.3f}[lift]",
        f"[base][lift][vo]amix=inputs=3:normalize=0:duration=longest,atrim=end={d}[out]",
    ])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    await _run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(voice_wav), "-i", str(bed_wav),
               "-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_s16le", "-ar", str(RATE), str(out_wav))
    await _run("ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(out_wav), "-c:a", "libmp3lame", "-b:a", "192k",
               str(out_mp3))
    length = await duration(out_wav)
    if abs(length - total_s) > TRACK_TOLERANCE_S:
        raise AudioError(f"The voice + music mix is {length:.2f} s but the video is {total_s:.2f} s.")
    return length
