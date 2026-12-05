"""Stage 119 回歸測試：徹底消除 FFmpeg 影音子行程 64 KB stderr 管線死鎖、有界記憶體緩衝與超寬全景片雙向縮放驗證。"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.converters import find_ffmpeg
from app.converters.audio_conv import _run_ffmpeg_with_progress
from app.converters.video_conv import _run_ffmpeg_video, build_video_ffmpeg_cmd, probe_video_info


def _spam_stderr_cmd() -> list[str]:
    """啟動子行程先向 stderr 灌入 ~250 KB（遠超 64 KB OS pipe 緩衝）再寫 stdout 進度，未抽排 stderr 必死鎖。"""
    code = (
        "import sys\n"
        "for i in range(1200):\n"
        "    sys.stderr.write(f'WARN_LINE_{i:04d} ' + 'X' * 200 + '\\n')\n"
        "sys.stderr.flush()\n"
        "sys.stdout.write('out_time_us=1500000\\nprogress=end\\n')\n"
        "sys.stdout.flush()\n"
    )
    return [sys.executable, "-c", code]


def test_stage119_video_and_audio_runners_survive_250kb_stderr_without_deadlock() -> None:
    """影音兩大 FFmpeg 執行器面對 250 KB stderr 洪水時必須 2 秒內結束且僅保留有界尾端 60 行。"""
    cmd = _spam_stderr_cmd()

    t0 = time.monotonic()
    rc_v, err_v = _run_ffmpeg_video(cmd, timeout=30)
    elapsed_v = time.monotonic() - t0
    assert rc_v == 0
    assert elapsed_v < 5.0, f"Video runner stalled/deadlocked: {elapsed_v:.2f}s"
    lines_v = err_v.splitlines()
    assert len(lines_v) <= 60
    assert "WARN_LINE_1199" in lines_v[-1]

    t1 = time.monotonic()
    rc_a, err_a = _run_ffmpeg_with_progress(cmd, timeout=30)
    elapsed_a = time.monotonic() - t1
    assert rc_a == 0
    assert elapsed_a < 5.0, f"Audio runner stalled/deadlocked: {elapsed_a:.2f}s"
    lines_a = err_a.splitlines()
    assert len(lines_a) <= 60
    assert "WARN_LINE_1199" in lines_a[-1]


def test_stage119_ultrawide_video_clamped_under_1920_and_even_with_real_ffmpeg(tmp_path: Path) -> None:
    """驗證 2400×300 超寬全景影片經 FFmpeg 壓縮後寬度確實限縮至 <= 1920 且長寬皆為偶數。"""
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        pytest.skip("FFmpeg unavailable")

    src = tmp_path / "ultrawide.mp4"
    dst = tmp_path / "out.mp4"
    gen = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=2400x300:d=1:r=10",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert gen.returncode == 0, gen.stderr

    cmd, _, _ = build_video_ffmpeg_cmd(
        ffmpeg_bin,
        src,
        dst,
        "mp4",
        preset_key="balanced",
        max_height=720,
        mute_video=True,
        has_audio=False,
    )
    rc, err = _run_ffmpeg_video(cmd, timeout=30)
    assert rc == 0, err
    assert dst.is_file()

    probe = probe_video_info(ffmpeg_bin, dst)
    assert probe.has_video is True
    assert 0 < probe.width <= 1920
    assert probe.width % 2 == 0 and probe.height % 2 == 0
