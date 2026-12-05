"""Stage 128: 圖片／音訊／影片三大媒體引擎 Inf/NaN 防護、目標體積即時取消、AVIF 8192px 上限與中繼影像釋放驗證。"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.converters.audio_conv import _clamp_sample_rate
from app.converters.image_conv import _save_to_target_kb, process_image
from app.converters.video_conv import _clamp_video_rotate
from app.queue_manager import JobCancelledError, JobRecord


def _make_job(tmp_path: Path, src: Path, target_ext: str, options: dict | None = None) -> JobRecord:
    return JobRecord(
        id="a1b2c3d4e5f60001",
        category="image",
        action="convert",
        original_filename=src.name,
        source_ext=src.suffix.lstrip("."),
        target_ext=target_ext,
        original_size=src.stat().st_size,
        job_dir=tmp_path,
        input_path=src,
        options=options or {},
    )


def test_audio_and_video_int_clamps_handle_inf_and_nan_without_overflow():
    """音訊取樣率與影片旋轉角傳入 Inf / NaN 絕不可拋出未捕獲的 OverflowError。"""
    for bad in ("inf", "-inf", "nan", float("inf"), float("-inf"), float("nan"), True, False):
        assert _clamp_sample_rate(bad) == 44100

    for bad in ("inf", "-inf", "nan", float("inf"), float("-inf"), float("nan")):
        with pytest.raises(ValueError, match="影片旋轉角度"):
            _clamp_video_rotate(bad)
    assert _clamp_video_rotate(90) == 90
    assert _clamp_video_rotate("270") == 270


def test_image_process_handles_inf_nan_options_and_full_transform_pipeline(tmp_path: Path):
    """圖片轉換遇到 Inf/NaN 選項參數不拋 OverflowError，且旋轉＋去白邊＋掃描增強＋目標體積／ICO／PDF 皆正常輸出。"""
    src = tmp_path / "doc_border.png"
    im = Image.new("RGBA", (240, 180), (255, 255, 255, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((40, 30, 200, 150), fill=(25, 65, 180, 255))
    im.save(src, format="PNG")
    im.close()

    # 1. Inf/NaN 選項安全降級
    job_inf = _make_job(
        tmp_path,
        src,
        "jpg",
        options={
            "quality": "inf",
            "max_dimension": "nan",
            "target_kb": "inf",
            "rotate_deg": "inf",
        },
    )
    res_inf = process_image(job_inf)
    assert res_inf["output_path"].is_file()
    assert res_inf["output_path"].stat().st_size > 100

    # 2. 旋轉 + 去白邊 + 掃描增強 + 目標 KB
    job_enh = _make_job(
        tmp_path,
        src,
        "jpg",
        options={"rotate_deg": 90, "auto_trim": True, "doc_enhance": True, "target_kb": 15},
    )
    res_enh = process_image(job_enh)
    assert res_enh["output_path"].is_file()
    assert res_enh["output_path"].stat().st_size <= 15 * 1024
    assert "已旋轉 90°" in (res_enh["note"] or "")
    assert "已套用文件掃描高對比增強" in (res_enh["note"] or "")

    # 3. ICO 與 PDF 輸出驗證
    res_ico = process_image(_make_job(tmp_path, src, "ico"))
    assert res_ico["output_path"].is_file()
    res_pdf = process_image(_make_job(tmp_path, src, "pdf"))
    assert res_pdf["output_path"].read_bytes().startswith(b"%PDF-")


def test_save_to_target_kb_honors_immediate_cancellation(tmp_path: Path):
    """目標 KB 多次編碼迴圈收到取消旗標時必須立即中止並拋出 JobCancelledError。"""
    src = tmp_path / "c.png"
    im = Image.new("RGB", (320, 320), (80, 120, 200))
    im.save(src, format="PNG")
    job = _make_job(tmp_path, src, "jpg")
    job.cancel_event.set()
    try:
        with pytest.raises(JobCancelledError):
            _save_to_target_kb(im, tmp_path / "out.jpg", "JPEG", 12, job=job)
    finally:
        im.close()


def test_avif_clamps_ultrawide_image_to_8192px_for_1c1g_safety(tmp_path: Path):
    """超過 8192px 的超長／超寬圖片輸出 AVIF 時自動等比縮放至 ≤ 8192px 保護 1C1G 編碼器記憶體。"""
    src = tmp_path / "tall.png"
    im = Image.new("RGB", (32, 9000), (20, 80, 160))
    im.save(src, format="PNG")
    im.close()

    job = _make_job(tmp_path, src, "avif", options={"preset": "small"})
    res = process_image(job)
    assert res["output_path"].is_file()
    assert "AVIF 1C1G 安全尺寸上限" in (res["note"] or "")
    with Image.open(res["output_path"]) as out_im:
        assert max(out_im.size) <= 8192
