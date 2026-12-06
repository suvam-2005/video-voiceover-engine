"""Read a video's length, size and sound with ffprobe."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

PROBE_TIMEOUT_S = 60

# Codecs ffprobe reports for files that are not real video (text, subtitles, images-as-text).
NOT_VIDEO_CODECS = {"ansi", "tty", "bin_data", "text"}


class ProbeError(Exception):
    """A problem with the uploaded file, worded for the user."""


@dataclass
class VideoInfo:
    duration_s: float
    width: int
    height: int
    has_audio: bool
    video_codec: str
    audio_codec: str | None

    @property
    def orientation(self) -> str:
        if self.height > self.width:
            return "vertical"
        if self.width > self.height:
            return "horizontal"
        return "square"

    def summary(self) -> str:
        """e.g. '1 min 12 s, vertical 1080×1920, has sound'"""
        sound = "has sound" if self.has_audio else "no sound"
        return f"{format_duration(self.duration_s)}, {self.orientation} {self.width}×{self.height}, {sound}"


def format_duration(seconds: float) -> str:
    total = round(seconds)
    if total < 60:
        return f"{seconds:.1f} s" if seconds < 10 else f"{total} s"
    minutes, secs = divmod(total, 60)
    return f"{minutes} min" if secs == 0 else f"{minutes} min {secs} s"


async def run_ffprobe(path: str | Path) -> dict:
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        raise ProbeError("Reading the video took too long. The file may be damaged.")
    if proc.returncode != 0:
        raise ProbeError("This file isn't a video we can read. Please upload an MP4, MOV or similar video.")
    return json.loads(out or b"{}")


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list", []) or []:
        if "rotation" in side:
            try:
                return int(float(side["rotation"]))
            except (TypeError, ValueError):
                pass
    try:
        return int(stream.get("tags", {}).get("rotate", 0))
    except (TypeError, ValueError):
        return 0


def parse_probe(data: dict) -> VideoInfo:
    streams = data.get("streams", []) or []
    video = next(
        (
            s for s in streams
            if s.get("codec_type") == "video"
            and not s.get("disposition", {}).get("attached_pic")
            and s.get("codec_name") not in NOT_VIDEO_CODECS
        ),
        None,
    )
    if video is None:
        raise ProbeError("This file isn't a video we can read. Please upload an MP4, MOV or similar video.")

    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    try:
        duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration <= 0:
        raise ProbeError("Couldn't tell how long this video is. The file may be damaged.")

    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    if not width or not height:
        raise ProbeError("Couldn't read the picture size of this video. The file may be damaged.")
    # Phone videos are often stored sideways with a rotation flag; report what the viewer sees.
    if abs(_rotation(video)) % 180 == 90:
        width, height = height, width

    return VideoInfo(
        duration_s=round(duration, 3),
        width=width,
        height=height,
        has_audio=audio is not None,
        video_codec=video.get("codec_name", "unknown"),
        audio_codec=audio.get("codec_name") if audio else None,
    )


async def probe_video_file(path: str | Path) -> VideoInfo:
    return parse_probe(await run_ffprobe(path))
