"""Real ffmpeg on generated audio (no AI): trim, loudness, tempo, fade, assembly."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.pipeline import audio


def run(coro):
    return asyncio.run(coro)


def tone(path: Path, *, lead: float, speech: float, tail: float, volume: float = 0.3, freq: int = 300) -> Path:
    """A 'clip': `lead` s silence, `speech` s tone, `tail` s silence — like a TTS reply."""
    total = lead + speech + tail
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
         "-i", f"sine=frequency={freq}:sample_rate=24000:duration={speech}",
         "-af", f"volume={volume},adelay={int(lead * 1000)},apad=whole_dur={total}",
         "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(path)],
        check=True,
    )
    return path


def test_trim_keeps_80_ms_at_each_end(tmp_path):
    src = tone(tmp_path / "a.wav", lead=0.5, speech=1.0, tail=0.6)
    out = tmp_path / "t.wav"
    run(audio.trim_silence(src, out))
    length = run(audio.duration(out))
    assert length == pytest.approx(1.0 + 2 * audio.PAD_S, abs=0.03)
    lead, trail = run(audio.leading_trailing_silence(out))
    assert lead == pytest.approx(audio.PAD_S, abs=0.02)
    assert trail == pytest.approx(audio.PAD_S, abs=0.02)


def test_trim_leaves_a_clip_without_silence_alone(tmp_path):
    src = tone(tmp_path / "a.wav", lead=0, speech=1.2, tail=0)
    out = tmp_path / "t.wav"
    run(audio.trim_silence(src, out))
    assert run(audio.duration(out)) == pytest.approx(1.2, abs=0.03)


def test_loudness_evened_out_between_quiet_and_loud_clips(tmp_path):
    quiet = tone(tmp_path / "q.wav", lead=0, speech=3.0, tail=0, volume=0.03)
    loud = tone(tmp_path / "l.wav", lead=0, speech=3.0, tail=0, volume=0.8)
    before = abs(run(audio.mean_volume_db(quiet)) - run(audio.mean_volume_db(loud)))
    run(audio.finish_clip(quiet, tmp_path / "q2.wav"))
    run(audio.finish_clip(loud, tmp_path / "l2.wav"))
    after = abs(run(audio.mean_volume_db(tmp_path / "q2.wav")) - run(audio.mean_volume_db(tmp_path / "l2.wav")))
    assert before > 25
    assert after < 2


def test_atempo_speeds_up_by_the_factor(tmp_path):
    src = tone(tmp_path / "a.wav", lead=0, speech=2.2, tail=0)
    run(audio.finish_clip(src, tmp_path / "f.wav", tempo=1.10))
    assert run(audio.duration(tmp_path / "f.wav")) == pytest.approx(2.0, abs=0.03)


def test_fade_cut_at_slot_end(tmp_path):
    src = tone(tmp_path / "a.wav", lead=0, speech=3.0, tail=0)
    run(audio.finish_clip(src, tmp_path / "f.wav", tempo=1.15, cut_at=2.0))
    assert run(audio.duration(tmp_path / "f.wav")) == pytest.approx(2.0, abs=0.03)


@pytest.mark.parametrize("video_s", [30.0, 60.0, 120.0, 73.05])
def test_assembled_track_matches_video_length_within_50_ms(tmp_path, video_s):
    clips = []
    start = 0.3
    i = 0
    while start + 4 < video_s - 1.0:
        clip = tone(tmp_path / f"c{i}.wav", lead=0.08, speech=3.0, tail=0.08, freq=300 + 20 * i)
        clips.append((clip, start))
        start += 5.0
        i += 1
    length = run(audio.assemble(clips, video_s, tmp_path / "track.wav", tmp_path / "track.mp3"))
    assert abs(length - video_s) <= audio.TRACK_TOLERANCE_S
    assert (tmp_path / "track.mp3").stat().st_size > 1000
    # The first line starts where it was placed: silence before it = start + its own 80 ms pad.
    lead, _ = run(audio.leading_trailing_silence(tmp_path / "track.wav"))
    assert lead == pytest.approx(0.3 + 0.08, abs=0.03)


def test_assembly_pads_when_clips_end_early_and_trims_when_they_spill(tmp_path):
    short = tone(tmp_path / "s.wav", lead=0, speech=1.0, tail=0)
    assert abs(run(audio.assemble([(short, 0.3)], 20.0, tmp_path / "a.wav", tmp_path / "a.mp3")) - 20.0) <= 0.05
    spill = tone(tmp_path / "p.wav", lead=0, speech=5.0, tail=0)
    assert abs(run(audio.assemble([(spill, 8.0)], 10.0, tmp_path / "b.wav", tmp_path / "b.mp3")) - 10.0) <= 0.05


def test_assembly_with_many_lines(tmp_path):
    clips = [(tone(tmp_path / f"c{i}.wav", lead=0, speech=0.5, tail=0), 0.3 + i * 0.7) for i in range(40)]
    assert abs(run(audio.assemble(clips, 30.0, tmp_path / "t.wav", tmp_path / "t.mp3")) - 30.0) <= 0.05


def test_padding_to_the_video_length_is_reliable(tmp_path):
    """Regression: padding after the mix (apad) sometimes stopped at the last clip, depending on the
    order ffmpeg's input threads ended (about 1 run in 25: "8.24 s but the video is 10.00 s").
    Same shape as the captured failure: 3 clips, the last ending 1.76 s before the end."""
    clips = [(tone(tmp_path / f"c{i}.wav", lead=0.08, speech=d, tail=0.08), s)
             for i, (s, d) in enumerate([(0.3, 2.08), (3.0, 2.5), (6.0, 2.08)])]

    async def many():
        return [await audio.assemble(clips, 10.0, tmp_path / "t.wav", tmp_path / "t.mp3") for _ in range(60)]
    assert all(abs(x - 10.0) <= 0.05 for x in run(many()))
