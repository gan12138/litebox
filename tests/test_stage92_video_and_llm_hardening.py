"""Stage 92 回歸測試：影片與 Vision LLM 管線 1C1G 記憶體保護、NaN/bool 邊界與錯誤去識別化。"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.converters import find_ffmpeg
from app.converters.llm_vision import (
    LLMConfig,
    _compute_safe_vision_dpi,
    _encode_pil_for_vision,
    call_vision_llm,
    convert_image_to_docx_via_llm,
)
from app.converters.video_conv import (
    _clamp_target_size_mb,
    _clamp_video_rotate,
    _clamp_video_speed,
    _safe_nonneg_int,
    _sanitize_video_ffmpeg_reason,
    build_video_ffmpeg_cmd,
    parse_timecode,
)
from app.queue_manager import JobCancelledError


def test_video_parse_timecode_and_bounds_guard_nan_inf_bool() -> None:
    assert parse_timecode(12.5) == 12.5
    assert parse_timecode(0) == 0.0
    assert parse_timecode("01:05.5") == 65.5
    assert parse_timecode(True) is None
    assert parse_timecode(None) is None
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            parse_timecode(bad)
        with pytest.raises(ValueError):
            _clamp_video_speed(bad)
        with pytest.raises(ValueError):
            _clamp_target_size_mb(bad)

    assert _clamp_video_speed(True) == 1.0
    assert _clamp_target_size_mb(True) == 0.0
    assert _clamp_video_rotate(False) == 0
    assert _clamp_video_rotate("90") == 90
    assert _safe_nonneg_int(True, max_val=60) == 0
    assert _safe_nonneg_int("abc", max_val=60) == 0
    assert _safe_nonneg_int(float("nan"), max_val=60) == 0
    assert _safe_nonneg_int(120, max_val=60) == 60

    scrubbed = _sanitize_video_ffmpeg_reason("Error reading /tmp/litebox_jobs/u1/movie.mp4: Invalid data")
    assert "/tmp/litebox_jobs" not in scrubbed
    assert "<file>" in scrubbed


def test_video_gif_and_webp_clamp_both_width_and_height_with_real_ffmpeg(tmp_path: Path) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")

    # 產生極端窄長直拍影片 120x960（寬<=320 但高度遠高於寬度）
    tall_mp4 = tmp_path / "tall.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1d4ed8:s=120x960:d=0.6",
            "-r",
            "10",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(tall_mp4),
        ],
        check=True,
    )

    out_gif = tmp_path / "tall.gif"
    cmd, _, _ = build_video_ffmpeg_cmd(
        ffmpeg, tall_mp4, out_gif, "gif", preset_key="tiny", max_height=320
    )
    vf_arg = cmd[cmd.index("-vf") + 1]
    assert "force_original_aspect_ratio=decrease" in vf_arg

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    with Image.open(out_gif) as gif_img:
        w, h = gif_img.size
        # tiny width=320 -> max_gif_h = 480，原本 960px 高必須被壓回 <= 480px 防 1C1G OOM
        assert h <= 480, f"expected height <= 480, got {w}x{h}"
        assert w <= 320


def test_vision_safe_dpi_clamps_huge_engineering_poster() -> None:
    # 標準 A4 (595x842 pt = 8.26x11.69 in) 應保持清晰 ~158 DPI
    dpi_a4 = _compute_safe_vision_dpi(595.0, 842.0)
    assert 140 <= dpi_a4 <= 170

    # 100 英吋巨型工程圖紙 (7200x5000 pt) 必須自動降 DPI 避免渲染 >600 MB pixmap
    dpi_poster = _compute_safe_vision_dpi(7200.0, 5000.0)
    assert dpi_poster == 36
    # 確認像素最長邊僅 ~3600 px 以內而非 17000 px
    assert (7200.0 / 72.0) * dpi_poster <= 3700


def test_vision_encode_palette_transparency_and_image_error_guards(tmp_path: Path) -> None:
    # 透明調色盤 P 模式圖必須合成白底而非黑底
    rgba = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    for x in range(15, 25):
        for y in range(15, 25):
            rgba.putpixel((x, y), (20, 40, 200, 255))
    pal = rgba.convert("P")
    pal.info["transparency"] = pal.getpixel((0, 0))
    jpg_bytes = _encode_pil_for_vision(pal)
    with Image.open(io.BytesIO(jpg_bytes)) as out_im:
        corner = out_im.convert("RGB").getpixel((1, 1))
        assert corner[0] >= 240 and corner[1] >= 240 and corner[2] >= 240

    # 損毀圖檔必須回傳友善繁中 ValueError
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not-a-valid-image")
    with pytest.raises(ValueError, match="損毀"):
        convert_image_to_docx_via_llm(
            broken,
            tmp_path / "out.docx",
            llm_override={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4.1-mini",
                "api_key": "sk-test",
            },
            allow_server_fallback=False,
        )

    # 已取消任務不觸發後續處理，立即拋出 JobCancelledError
    class _CancelledJob:
        def is_cancelled(self) -> bool:
            return True

    with pytest.raises(JobCancelledError):
        convert_image_to_docx_via_llm(
            broken,
            tmp_path / "out2.docx",
            llm_override={
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4.1-mini",
                "api_key": "sk-test",
            },
            allow_server_fallback=False,
            job=_CancelledJob(),
        )


def test_call_vision_llm_request_error_never_leaks_query_secret(monkeypatch) -> None:
    def _boom(*args, **kwargs):
        raise httpx.ConnectError("connection refused to secret?key=TOP_SECRET_999")

    monkeypatch.setattr("app.converters.llm_vision._call_openai_compat", _boom)
    cfg = LLMConfig(
        provider="openai",
        base_url="https://api.example.com/v1?key=TOP_SECRET_999",
        api_key="sk-secret",
        model="gpt-4.1-mini",
        timeout_seconds=5,
        max_pages=5,
    )
    with pytest.raises(RuntimeError) as exc_info:
        call_vision_llm(cfg, "hello", max_retries=0)
    msg = str(exc_info.value)
    assert "TOP_SECRET_999" not in msg
    assert "https://api.example.com" in msg
