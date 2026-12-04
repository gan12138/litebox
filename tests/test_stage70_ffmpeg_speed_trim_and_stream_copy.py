"""Stage 70 FFmpeg 影音管線真實測試：剪輯＋倍速精準輸出時長、影片零重編碼直抽音軌與音訊壓縮防變大守衛。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from app.converters import find_ffmpeg
from app.converters.audio_conv import _probe_audio_duration, process_audio
from app.converters.video_conv import probe_video_info, process_video
from app.queue_manager import JobRecord


def _gen_test_mp4(ffmpeg_bin: str, dst: Path, duration: float = 4.0) -> None:
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration}:size=160x120:rate=15",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            str(dst),
        ],
        check=True,
    )


def test_video_trim_with_slow_motion_preserves_full_doubled_duration_and_stream_copy_audio_extract(tmp_path: Path):
    ff = find_ffmpeg()
    assert ff, "FFmpeg must be available"

    src = tmp_path / "clip.mp4"
    _gen_test_mp4(ff, src, duration=4.0)

    # 1. 剪輯 0.5s~2.0s（輸入 1.5s）並設 0.5x 慢動作 -> 輸出應為 ~3.0s（修復前會被錯誤腰斬成 1.5s！）
    j_slow = JobRecord(
        id="0123456789abcd01",
        category="video",
        action="convert",
        original_filename="clip.mp4",
        source_ext="mp4",
        target_ext="mp4",
        original_size=src.stat().st_size,
        job_dir=tmp_path,
        input_path=src,
        options={"preset": "tiny", "trim_start": "0.5", "trim_end": "2.0", "video_speed": 0.5},
    )
    res_slow = process_video(j_slow)
    out_probe = probe_video_info(ff, Path(res_slow["output_path"]))
    assert out_probe.duration is not None and 2.6 <= out_probe.duration <= 3.4, f"Expected ~3.0s, got {out_probe.duration}"

    # 2. MP4 (AAC 音軌) 抽 .m4a（均衡非單聲道無變速）應直接命中零重編碼 -c:a copy！
    j_m4a = JobRecord(
        id="0123456789abcd02",
        category="video",
        action="convert",
        original_filename="clip.mp4",
        source_ext="mp4",
        target_ext="m4a",
        original_size=src.stat().st_size,
        job_dir=tmp_path,
        input_path=src,
        options={"preset": "balanced"},
    )
    res_m4a = process_video(j_m4a)
    assert "-c:a copy" in res_m4a["engine_used"]
    assert Path(res_m4a["output_path"]).stat().st_size > 500


def test_audio_trim_with_slow_speed_and_compress_never_enlarges(tmp_path: Path):
    ff = find_ffmpeg()
    assert ff

    # 先造一個極低碼率 24kbps MP3（3 秒）
    tiny_mp3 = tmp_path / "tiny.mp3"
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "24k",
            "-ac",
            "1",
            str(tiny_mp3),
        ],
        check=True,
    )

    # 1. 對極小 24k MP3 執行同格式 compress（preset="high" 192k）-> 不得越壓越大，應保底保留最小原檔
    j_comp = JobRecord(
        id="0123456789abcd03",
        category="audio",
        action="compress",
        original_filename="tiny.mp3",
        source_ext="mp3",
        target_ext="mp3",
        original_size=tiny_mp3.stat().st_size,
        job_dir=tmp_path,
        input_path=tiny_mp3,
        options={"preset": "high"},
    )
    res_comp = process_audio(j_comp)
    assert Path(res_comp["output_path"]).stat().st_size == tiny_mp3.stat().st_size
    assert "保留最小原始版本" in (res_comp["note"] or "")

    # 2. 音訊剪輯 0~1.0s 搭配 0.5x 慢速 -> 輸出長度應為 ~2.0s（修復前會被錯誤截斷成 1.0s）
    j_slow = JobRecord(
        id="0123456789abcd04",
        category="audio",
        action="convert",
        original_filename="tiny.mp3",
        source_ext="mp3",
        target_ext="wav",
        original_size=tiny_mp3.stat().st_size,
        job_dir=tmp_path,
        input_path=tiny_mp3,
        options={"preset": "balanced", "trim_start": "0", "trim_end": "1.0", "audio_speed": 0.5},
    )
    res_slow = process_audio(j_slow)
    dur = _probe_audio_duration(ff, Path(res_slow["output_path"]))
    assert dur is not None and 1.8 <= dur <= 2.2, f"Expected ~2.0s, got {dur}"
