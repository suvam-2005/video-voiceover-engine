"""Pull frames for the scene list: scene changes plus one every 3 s, capped, 512 px wide."""

import asyncio
import re
from pathlib import Path

SCENE_THRESHOLD = 0.3
EVERY_S = 3.0
MIN_GAP_S = 1.0
MAX_FRAMES = 40
WIDTH = 512
FFMPEG_TIMEOUT_S = 600

_PTS = re.compile(r"pts_time:(\d+(?:\.\d+)?)")


class FrameError(Exception):
    """Frame extraction failed; worded for the user."""


def _thin(times: list[float], keep: int) -> list[float]:
    """Keep `keep` items spread evenly across the list."""
    if keep <= 0:
        return []
    if len(times) <= keep:
        return list(times)
    if keep == 1:
        return [times[0]]
    step = (len(times) - 1) / (keep - 1)
    return [times[round(i * step)] for i in range(keep)]


def choose_times(
    duration: float,
    scene_changes: list[float],
    every: float = EVERY_S,
    min_gap: float = MIN_GAP_S,
    cap: int = MAX_FRAMES,
) -> list[float]:
    """Scene-change times first, then every-`every`-seconds fallbacks that aren't
    within `min_gap` of a chosen time. Capped at `cap`, spread evenly."""
    last = max(0.0, duration - 0.1)
    scenes: list[float] = []
    for t in sorted(t for t in scene_changes if 0 < t < duration):
        if not scenes or t - scenes[-1] >= min_gap:
            scenes.append(round(min(t, last), 2))
    scenes = _thin(scenes, cap)

    fallback: list[float] = []
    t = 0.0
    while t < duration:
        if all(abs(t - s) >= min_gap for s in scenes):
            fallback.append(round(min(t, last), 2))
        t += every
    fallback = _thin(fallback, cap - len(scenes))

    return sorted(scenes + fallback)


async def _run(*args: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), FFMPEG_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        raise FrameError("Reading frames from the video took too long.")
    return proc.returncode, err.decode("utf-8", "replace")


async def detect_scene_changes(video: str | Path) -> list[float]:
    # Downscale first: scene detection doesn't need full resolution and this is much faster.
    code, err = await _run(
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
        "-vf", f"scale=320:-2,select='gt(scene,{SCENE_THRESHOLD})',showinfo",
        "-an", "-fps_mode", "vfr", "-f", "null", "-",
    )
    if code != 0:
        raise FrameError("Couldn't look through the video for scene changes.")
    return [float(m) for m in _PTS.findall(err)]


async def extract_frames(video: str | Path, times: list[float], out_dir: Path) -> list[tuple[float, Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    sem = asyncio.Semaphore(4)

    async def one(i: int, t: float) -> tuple[float, Path] | None:
        path = out_dir / f"f{i:03d}_{t:07.2f}.jpg"
        async with sem:
            await _run(
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                "-frames:v", "1", "-vf", f"scale={WIDTH}:-2", "-q:v", "4", "-y", str(path),
            )
        return (t, path) if path.exists() and path.stat().st_size > 0 else None

    got = await asyncio.gather(*(one(i, t) for i, t in enumerate(times)))
    frames = [g for g in got if g]
    if not frames:
        raise FrameError("Couldn't pull any frames from the video.")
    return frames


async def pull_frames(video: str | Path, duration: float, out_dir: Path) -> tuple[list[tuple[float, Path]], int]:
    """Returns ([(time, path)], number of scene changes found)."""
    changes = await detect_scene_changes(video)
    times = choose_times(duration, changes)
    return await extract_frames(video, times, out_dir), len(changes)
