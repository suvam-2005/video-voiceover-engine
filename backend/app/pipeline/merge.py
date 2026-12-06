"""Phase 6: put the chosen voice track into the video (BUILD_SPEC.md → Merge with the video).

Video: copied as is when MP4 can carry it (H.264 8-bit 4:2:0, HEVC); otherwise re-encoded to H.264.
Sound:
  - voice: loudness-normalised (loudnorm, -16 LUFS).
  - keep original: first levelled to -16 LUFS with a plain gain (measured, capped), then ducked
    under the voice with sidechaincompress. The ducking is built as two halves of the levelled
    background: a fixed 20% plus a second 20% that the compressor pulls down while the voice
    speaks. So the background sits at 20% under speech and rises to 40% in pauses, before the
    first line and after the last, never lower or higher, whatever the voice's level.
  - remove original / no original sound: voice only.
Final check: output length within 0.05 s of the input, one video stream, exactly one audio track.
"""

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path

RATE = 48000
TOLERANCE_S = 0.05
LOUDNESS_I = -16.0
BG_UNDER_VOICE = 0.20  # levelled background while the voice speaks
BG_IN_PAUSES = 0.40  # …and in pauses
REEL_ORIGINAL = 0.08  # Change 2: original sound under a voice + music mix (fixed, very low)
DUCK_ATTACK_MS = 200
DUCK_RELEASE_MS = 600
MAX_BG_GAIN_DB = 20.0  # don't blow up a very quiet track's noise
SILENT_LUFS = -60.0  # quieter than this counts as no sound
TIMEOUT_S = 1800

COPYABLE = {"h264", "hevc"}
PLAYABLE_PIX = {"yuv420p", "yuvj420p"}
CODEC_NAMES = {"vp8": "VP8", "vp9": "VP9", "av1": "AV1", "prores": "ProRes", "mpeg2video": "MPEG-2",
               "mjpeg": "MJPEG", "mpeg4": "MPEG-4 Part 2", "h264": "H.264", "hevc": "HEVC"}


class MergeError(Exception):
    """Merge failed; worded for the user."""


@dataclass
class MediaInfo:
    duration_s: float
    container: str
    video_codec: str
    pix_fmt: str | None
    video_streams: int
    audio_streams: int
    video_index: int  # stream index of the first video stream


@dataclass
class VideoPlan:
    mode: str  # copy | reencode
    reason: str  # plain words for the feed
    args: list[str]


async def _run(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        raise MergeError("Adding the voice took too long.")
    if proc.returncode != 0:
        raise MergeError(f"ffmpeg failed: {err.decode('utf-8', 'replace')[-400:]}")
    return out.decode("utf-8", "replace") + err.decode("utf-8", "replace")


async def inspect(path: Path) -> MediaInfo:
    out = await _run("ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path))
    data = json.loads(out[out.index("{"):])
    streams = data.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if not videos:
        raise MergeError("The video has no picture stream.")
    v = videos[0]
    return MediaInfo(
        duration_s=float(data.get("format", {}).get("duration") or v.get("duration") or 0),
        container=data.get("format", {}).get("format_name", ""),
        video_codec=v.get("codec_name", ""),
        pix_fmt=v.get("pix_fmt"),
        video_streams=len(videos),
        audio_streams=len(audios),
        video_index=int(v["index"]),
    )


def container_label(container: str) -> str:
    if "webm" in container or "matroska" in container:
        return "WebM" if "webm" in container else "MKV"
    if "mov" in container or "mp4" in container:
        return "MP4/MOV"
    return container or "unknown container"


def plan_video(info: MediaInfo) -> VideoPlan:
    """Copy when MP4 can carry the stream and players can show it; otherwise re-encode to H.264."""
    codec, pix = info.video_codec, info.pix_fmt
    if codec in COPYABLE and (pix in PLAYABLE_PIX or pix is None):
        if codec == "hevc":
            return VideoPlan("copy", "copying the video as is (HEVC; some desktop browsers may not play it in the page)",
                             ["-c:v", "copy", "-tag:v", "hvc1"])
        return VideoPlan("copy", "copying the video as is", ["-c:v", "copy"])
    name = CODEC_NAMES.get(codec, codec.upper() or "an unknown codec")
    why = f"{name} {pix}" if codec in COPYABLE else f"{name} in {container_label(info.container)}"
    return VideoPlan(
        "reencode", f"re-encoding to H.264 (source is {why})",
        ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"],
    )


async def measure_lufs(path: Path) -> float | None:
    """Integrated loudness of the first audio track (None if it can't be measured)."""
    out = await _run("ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-map", "0:a:0", "-vn",
                     "-af", "loudnorm=print_format=json", "-f", "null", "-")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", out, re.S)
    if not m:
        return None
    try:
        value = float(json.loads(m.group(0))["input_i"])
    except (ValueError, KeyError):
        return None
    return None if value == float("-inf") else value


def level_gain_db(lufs: float) -> float:
    """Plain gain that brings the background to -16 LUFS, capped so noise isn't blown up."""
    return max(-30.0, min(MAX_BG_GAIN_DB, LOUDNESS_I - lufs))


def audio_graph(duration: float, keep: bool, bg_gain_db: float | None, mixed: bool = False) -> str:
    """filter_complex for the sound. Input 0 = video (its first audio track), input 1 = voice
    (or, for reels, the finished voice + music mix: `mixed`, kept at its own level)."""
    d = f"{duration:.3f}"
    fmt = f"aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"
    voice = f"[1:a]{fmt},loudnorm=I={LOUDNESS_I:g}:TP=-1.5:LRA=11,aresample={RATE},apad,atrim=end={d}"
    if mixed:
        voice = f"[1:a]{fmt},apad,atrim=end={d}"
    if not keep or bg_gain_db is None:
        return f"{voice}[a]"
    if mixed:  # music already fills the pauses: the original stays very low throughout
        return ";".join([
            f"{voice}[mx]",
            f"[0:a:0]{fmt},volume={bg_gain_db:.2f}dB,volume={REEL_ORIGINAL},apad,atrim=end={d}[bg]",
            f"[mx][bg]amix=inputs=2:normalize=0:duration=longest,atrim=end={d}[a]",
        ])
    lift = BG_IN_PAUSES - BG_UNDER_VOICE
    return ";".join([
        f"{voice},asplit=2[vo][sc]",
        f"[0:a:0]{fmt},volume={bg_gain_db:.2f}dB,apad,atrim=end={d},asplit=2[bgA][bgB]",
        # The second half of the background is pulled right down while the voice speaks.
        f"[bgB][sc]sidechaincompress=threshold=0.003:ratio=20:attack={DUCK_ATTACK_MS}:release={DUCK_RELEASE_MS}"
        f":knee=2:makeup=1[bgDuck]",
        f"[bgA]volume={BG_UNDER_VOICE}[base]",
        f"[bgDuck]volume={lift:.2f}[liftd]",
        f"[base][liftd][vo]amix=inputs=3:normalize=0:duration=longest,atrim=end={d}[a]",
    ])


@dataclass
class MergeResult:
    mode: str
    note: str
    duration_s: float
    size_bytes: int


async def merge(video: Path, voice: Path, out: Path, keep_original: bool, has_audio: bool,
                mixed: bool = False) -> MergeResult:
    info = await inspect(video)
    plan = plan_video(info)
    keep = keep_original and has_audio and info.audio_streams > 0
    bg_gain = None
    sound_note = "voice and music" if mixed else "voice only"
    if keep:
        lufs = await measure_lufs(video)
        if lufs is None or lufs < SILENT_LUFS:
            keep = False
            sound_note = f"{'voice and music' if mixed else 'voice only'} (the original sound is silent)"
        else:
            bg_gain = level_gain_db(lufs)
            sound_note = (f"original sound levelled and kept at {round(REEL_ORIGINAL * 100)}% under the voice "
                          "and music" if mixed else
                          f"original sound levelled and kept at {round(BG_UNDER_VOICE * 100)}% under the voice, "
                          f"{round(BG_IN_PAUSES * 100)}% in pauses")
    elif keep_original and not has_audio:
        sound_note = f"{'voice and music' if mixed else 'voice only'} (the video has no sound)"

    out.parent.mkdir(parents=True, exist_ok=True)
    await _run(
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-i", str(voice),
        "-filter_complex", audio_graph(info.duration_s, keep, bg_gain, mixed),
        "-map", f"0:{info.video_index}", "-map", "[a]",
        *plan.args, "-c:a", "aac", "-b:a", "192k", "-ar", str(RATE),
        "-movflags", "+faststart", str(out),  # sound is trimmed to the exact length; the picture keeps every frame
    )
    await verify(video, out, info, plan.mode)
    result = await inspect(out)
    return MergeResult(plan.mode, f"{plan.reason}; {sound_note}", result.duration_s, out.stat().st_size)


async def _packet_count(path: Path, stream: str) -> int:
    out = await _run("ffprobe", "-v", "error", "-select_streams", stream, "-count_packets",
                     "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path))
    # Rotated videos add a side-data column ("250,"): take the leading number.
    first = re.match(r"\s*(\d+)", out)
    if not first:
        raise MergeError("Couldn't count the video frames to check the copy.")
    return int(first.group(1))


async def verify(src: Path, out: Path, src_info: MediaInfo, mode: str) -> None:
    info = await inspect(out)
    if abs(info.duration_s - src_info.duration_s) > TOLERANCE_S:
        raise MergeError(f"The finished video is {info.duration_s:.2f} s but the original is {src_info.duration_s:.2f} s.")
    if info.video_streams != 1:
        raise MergeError(f"The finished video has {info.video_streams} picture streams instead of one.")
    if info.audio_streams != 1:
        raise MergeError(f"The finished video has {info.audio_streams} audio tracks instead of exactly one.")
    if mode == "copy":
        if info.video_codec != src_info.video_codec:
            raise MergeError("The copied video stream changed codec.")
        if await _packet_count(src, "v:0") != await _packet_count(out, "v:0"):
            raise MergeError("The copied video lost frames.")
