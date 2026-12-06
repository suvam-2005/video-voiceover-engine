"""Phase 6 merge on generated videos (real ffmpeg, no AI): copy vs re-encode, sound options,
ducking, final checks."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from app.pipeline import merge as m

D = 10.0  # test video length


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def has_encoder(name: str) -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return f" {name} " in out


def video(path: Path, *, vcodec=("libx264", "-pix_fmt", "yuv420p"), audio: str | None = "music",
          audio_s: float = D, extra_in: list[str] | None = None) -> Path:
    """Test video: colour bars; 'music' = steady 1 kHz tone (easy to isolate from the 300 Hz 'voice')."""
    args = ["-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=25:duration={D}"]
    if audio == "music":
        args += ["-f", "lavfi", "-i", f"sine=frequency=1000:sample_rate=48000:duration={audio_s}"]
    elif audio == "silent":
        args += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={audio_s}"]
    args += ["-c:v", vcodec[0], *vcodec[1:]]
    if audio:
        args += ["-c:a", "libopus" if path.suffix == ".webm" else "aac", "-af", "volume=0.5"]
    ff(*args, str(path))
    return path


def voice(path: Path, speak_from=2.0, speak_to=5.0) -> Path:
    """Voice track like Phase 4's: 24 kHz mono WAV, exactly D long, 'speech' (300 Hz) from 2 s to 5 s."""
    ff("-f", "lavfi", "-i", f"sine=frequency=300:sample_rate=24000:duration={speak_to - speak_from}",
       "-af", f"volume=0.5,adelay={int(speak_from * 1000)},apad=whole_dur={D}", "-t", str(D),
       "-ac", "1", "-c:a", "pcm_s16le", str(path))
    return path


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def streams(path, kind):
    return [s for s in probe(path)["streams"] if s["codec_type"] == kind]


def band_rms_db(path: Path, start: float, end: float, freq: int) -> float:
    """RMS level (dB) of one frequency band in a time window: isolates the 'music' from the 'voice'."""
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-ss", str(start), "-t", str(end - start), "-i", str(path), "-vn",
         "-af", f"bandpass=f={freq}:width_type=q:w=8,bandpass=f={freq}:width_type=q:w=8,volumedetect",
         "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(out.split("mean_volume:")[1].split("dB")[0])


def run_merge(src, tmp, keep=True, has_audio=True):
    out = tmp / "out.mp4"
    return asyncio.run(m.merge(src, voice(tmp / "voice.wav"), out, keep, has_audio)), out


def check_basics(src: Path, out: Path):
    assert abs(float(probe(out)["format"]["duration"]) - float(probe(src)["format"]["duration"])) <= m.TOLERANCE_S
    assert len(streams(out, "video")) == 1
    assert len(streams(out, "audio")) == 1


# --- video: copy or re-encode ----------------------------------------------------------

def test_h264_mp4_is_copied_keep_sound(tmp_path):
    src = video(tmp_path / "in.mp4")
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    assert r.mode == "copy" and r.note.startswith("copying the video as is")
    assert "kept at 20% under the voice, 40% in pauses" in r.note
    assert streams(out, "video")[0]["codec_name"] == "h264"
    assert streams(out, "audio")[0]["codec_name"] == "aac" and streams(out, "audio")[0]["sample_rate"] == "48000"


def test_h264_in_mov_is_copied_into_mp4(tmp_path):
    src = video(tmp_path / "in.mov")
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    assert r.mode == "copy" and "mp4" in probe(out)["format"]["format_name"]


@pytest.mark.skipif(not has_encoder("libvpx-vp9"), reason="no VP9 encoder in this ffmpeg")
def test_vp9_webm_is_reencoded_to_h264(tmp_path):
    src = video(tmp_path / "in.webm", vcodec=("libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "300k"))
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    assert r.mode == "reencode" and r.note.startswith("re-encoding to H.264 (source is VP9 in WebM)")
    v = streams(out, "video")[0]
    assert v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"


def test_h264_422_is_reencoded(tmp_path):
    src = video(tmp_path / "in.mp4", vcodec=("libx264", "-pix_fmt", "yuv422p"))
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    assert r.mode == "reencode" and "H.264 yuv422p" in r.note
    assert streams(out, "video")[0]["pix_fmt"] == "yuv420p"


@pytest.mark.skipif(not has_encoder("libx265"), reason="no HEVC encoder in this ffmpeg")
def test_hevc_is_copied_with_hvc1_tag(tmp_path):
    src = video(tmp_path / "in.mp4", vcodec=("libx265", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-x265-params", "log-level=error"))
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    v = streams(out, "video")[0]
    assert r.mode == "copy" and v["codec_name"] == "hevc" and v["codec_tag_string"] == "hvc1"


def test_rotation_is_kept_when_copying(tmp_path):
    plain = video(tmp_path / "plain.mp4")
    rotated = tmp_path / "rot.mp4"
    try:
        ff("-display_rotation", "90", "-i", str(plain), "-c", "copy", str(rotated))
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg can't set display rotation")
    r, out = run_merge(rotated, tmp_path)
    side = streams(out, "video")[0].get("side_data_list", [])
    assert r.mode == "copy" and any(abs(int(s.get("rotation", 0))) == 90 for s in side)


# --- sound ------------------------------------------------------------------------------

def test_background_is_ducked_under_the_voice_and_rises_in_pauses(tmp_path):
    """Voice speaks 2–5 s. Background (1 kHz) should sit at 20% under it and about 40% elsewhere."""
    src = video(tmp_path / "in.mp4")
    _, out = run_merge(src, tmp_path)
    before = band_rms_db(out, 0.5, 1.6, 1000)  # before the first line
    under = band_rms_db(out, 3.0, 4.8, 1000)  # while the voice speaks (after the 200 ms attack)
    after = band_rms_db(out, 7.0, 9.5, 1000)  # pause after the last line (after the 600 ms release)
    assert after - under > 4.0, (before, under, after)  # 40% vs 20% ≈ +6 dB
    assert before - under > 4.0, (before, under, after)
    assert abs(before - after) < 1.5
    assert after - under < 8.0  # never ducks deeper than 20% / rises above 40%


def test_background_level_is_the_same_whatever_the_source_loudness(tmp_path):
    quiet = video(tmp_path / "q.mp4")
    loud = tmp_path / "l.mp4"
    ff("-i", str(quiet), "-c:v", "copy", "-af", "volume=6", "-c:a", "aac", str(loud))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, out_q = run_merge(quiet, tmp_path / "a")
    _, out_l = run_merge(loud, tmp_path / "b")
    # Levelled first: the pause level is within ~1.5 dB even though the sources differ by ~15 dB.
    assert abs(band_rms_db(out_q, 7.0, 9.5, 1000) - band_rms_db(out_l, 7.0, 9.5, 1000)) < 1.5


def test_remove_original_sound_is_voice_only(tmp_path):
    src = video(tmp_path / "in.mp4")
    r, out = run_merge(src, tmp_path, keep=False)
    check_basics(src, out)
    assert r.note.endswith("voice only")
    assert band_rms_db(out, 7.0, 9.5, 1000) < -70  # no music left


def test_video_without_sound_gets_the_voice(tmp_path):
    src = video(tmp_path / "in.mp4", audio=None)
    r, out = run_merge(src, tmp_path, keep=True, has_audio=False)
    check_basics(src, out)
    assert r.note.endswith("voice only (the video has no sound)")


def test_silent_original_sound_is_treated_as_no_sound(tmp_path):
    src = video(tmp_path / "in.mp4", audio="silent")
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)
    assert r.note.endswith("voice only (the original sound is silent)")


def test_original_sound_shorter_than_the_picture_still_full_length(tmp_path):
    src = video(tmp_path / "in.mp4", audio_s=4.0)
    r, out = run_merge(src, tmp_path)
    check_basics(src, out)


def test_level_gain_is_capped():
    assert m.level_gain_db(-26.0) == 10.0
    assert m.level_gain_db(-70.0) == m.MAX_BG_GAIN_DB  # a very quiet track isn't blown up
    assert m.level_gain_db(0.0) == -16.0
