"""Stage 53: Video & Audio FFmpeg pipeline hardening (trim bounds, odd dims, aspect poster, corrupt errors)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app.converters import audio_conv, video_conv
from app.converters.audio_conv import find_ffmpeg
from app.queue_manager import JobRecord


def _mk_job(tmp: Path, cat: str, inp: Path, orig_name: str, tgt: str, opts: dict | None = None) -> JobRecord:
    return JobRecord(
        id="feed12345678",
        category=cat,
        action="convert",
        original_filename=orig_name,
        source_ext=inp.suffix.lstrip("."),
        target_ext=tgt,
        original_size=inp.stat().st_size,
        job_dir=tmp,
        input_path=inp,
        options=opts or {},
    )


def test_video_trim_bounds_clamping_and_aspect_poster(tmp_path: Path):
    ffmpeg = find_ffmpeg()
    assert ffmpeg
    src = tmp_path / "in_clip.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "testsrc=size=320x180:duration=2.0:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(src),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # 1. trim_start beyond duration must raise clear Traditional Chinese ValueError
    with pytest.raises(ValueError, match="已超出影片總長度"):
        video_conv.process_video(_mk_job(tmp_path, "video", src, "clip.mp4", "mp4", {"trim_start": "0:15"}))

    # 2. trim_end beyond duration clamps cleanly and succeeds
    res = video_conv.process_video(
        _mk_job(tmp_path, "video", src, "clip.mp4", "mp4", {"trim_start": "0:00.5", "trim_end": "0:45"})
    )
    assert Path(res["output_path"]).stat().st_size > 0

    # 3. 1:1 aspect crop honored on storyboard poster .jpg
    res_jpg = video_conv.process_video(
        _mk_job(tmp_path, "video", src, "clip.mp4", "jpg", {"video_aspect": "1:1"})
    )
    with Image.open(res_jpg["output_path"]) as im:
        # 3x3 grid of 1:1 tiles -> nearly square output
        assert abs(im.width - im.height) <= 20


def test_video_odd_dimensions_to_even_h264_and_corrupt_mp4_error(tmp_path: Path):
    ffmpeg = find_ffmpeg()
    assert ffmpeg
    # Generate odd-dimension 321x241 WebM (valid VP8, would crash naive libx264 yuv420p!)
    odd_webm = tmp_path / "in_odd.webm"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=green:s=321x241:d=1.0:r=10",
            "-c:v", "libvpx", "-b:v", "200k",
            str(odd_webm),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    res = video_conv.process_video(_mk_job(tmp_path, "video", odd_webm, "odd.webm", "mp4", {}))
    out_mp4 = Path(res["output_path"])
    assert out_mp4.stat().st_size > 0
    probe = video_conv.probe_video_info(ffmpeg, out_mp4)
    assert probe.width and probe.width % 2 == 0
    assert probe.height and probe.height % 2 == 0

    # Corrupted MP4 yields friendly Traditional Chinese error without raw path leak
    bad_mp4 = tmp_path / "in_corrupt.mp4"
    bad_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom_truncated_garbage")
    with pytest.raises(ValueError, match="損毀"):
        video_conv.process_video(_mk_job(tmp_path, "video", bad_mp4, "corrupt.mp4", "mp4", {}))


def test_audio_trim_bounds_and_corrupt_wav_error(tmp_path: Path):
    ffmpeg = find_ffmpeg()
    assert ffmpeg
    src_wav = tmp_path / "in_tone.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=520:duration=2.5", str(src_wav)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # trim_start >= duration rejected cleanly
    with pytest.raises(ValueError, match="已超出音檔總長度"):
        audio_conv.process_audio(_mk_job(tmp_path, "audio", src_wav, "tone.wav", "mp3", {"trim_start": "0:10"}))

    # trim_end > duration clamps cleanly + fade + speed succeeds
    res = audio_conv.process_audio(
        _mk_job(
            tmp_path,
            "audio",
            src_wav,
            "tone.wav",
            "mp3",
            {"trim_start": "0:00.5", "trim_end": "0:30", "audio_fade": 0.5, "audio_speed": 1.25},
        )
    )
    assert Path(res["output_path"]).stat().st_size > 0

    # Corrupted WAV raises clean Traditional Chinese ValueError
    bad_wav = tmp_path / "in_bad.wav"
    bad_wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEjunk_not_audio")
    with pytest.raises(ValueError, match="損毀"):
        audio_conv.process_audio(_mk_job(tmp_path, "audio", bad_wav, "bad.wav", "mp3", {}))
