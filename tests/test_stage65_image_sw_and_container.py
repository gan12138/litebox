"""Stage 65 圖片解壓炸彈／WebP 上限／PDF 尺寸安全、Service Worker Cache-First 與容器安全設定測試。"""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from app.queue_manager import JobRecord

ROOT = Path(__file__).resolve().parent.parent


def test_image_conv_decompression_bomb_returns_friendly_zh_error(tmp_path: Path, monkeypatch):
    from app.converters import image_conv

    src = tmp_path / "bomb.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(src)

    def _raise_bomb(*_a, **_kw):
        raise Image.DecompressionBombError("Image size (99999999 pixels) exceeds limit")

    monkeypatch.setattr(Image, "open", _raise_bomb)
    job = JobRecord(
        id="0123456789abcdef",
        category="image",
        action="convert",
        original_filename="bomb.png",
        source_ext="png",
        target_ext="jpg",
        original_size=src.stat().st_size,
        job_dir=tmp_path,
        input_path=src,
    )
    with pytest.raises(ValueError) as exc_info:
        image_conv.process_image(job)
    msg = str(exc_info.value)
    assert "8,000 萬像素" in msg
    assert "exceeds limit" not in msg


def test_image_conv_clamps_tall_webp_and_pdf_mediabox(tmp_path: Path):
    import pymupdf

    from app.converters import image_conv

    # 建立一張窄而極長的拼接長圖（8×20000 px = 160,000 px，遠低於記憶體上限但超出 WebP 16383 與 PDF 14400pt 上限！）
    tall = tmp_path / "tall.png"
    Image.new("RGB", (8, 20000), (240, 240, 240)).save(tall)

    job_webp = JobRecord(
        id="1123456789abcdef",
        category="image",
        action="convert",
        original_filename="tall.png",
        source_ext="png",
        target_ext="webp",
        original_size=tall.stat().st_size,
        job_dir=tmp_path,
        input_path=tall,
    )
    res_webp = image_conv.process_image(job_webp)
    with Image.open(res_webp["output_path"]) as out_im:
        assert max(out_im.size) <= 16383
    assert "WebP 格式上限" in (res_webp["note"] or "")

    job_pdf = JobRecord(
        id="2123456789abcdef",
        category="image",
        action="convert",
        original_filename="tall.png",
        source_ext="png",
        target_ext="pdf",
        original_size=tall.stat().st_size,
        job_dir=tmp_path,
        input_path=tall,
    )
    res_pdf = image_conv.process_image(job_pdf)
    with pymupdf.open(str(res_pdf["output_path"])) as pdoc:
        rect = pdoc[0].rect
        assert max(rect.width, rect.height) <= 14400.1


def test_sw_cache_first_for_versioned_assets_and_docker_hardening():
    sw = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
    assert 'url.origin !== self.location.origin' in sw
    assert 'url.pathname.startsWith("/static/") && url.searchParams.has("v")' in sw
    assert 'caches.match("/")' in sw
    assert 'url.pathname.startsWith("/api/")' in sw
    assert 'url.pathname.startsWith("/admin")' in sw

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "method='HEAD'" in dockerfile
    assert "USER litebox" in dockerfile

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "pids_limit: 128" in compose
    assert "cap_drop:" in compose
    assert "- ALL" in compose
    assert "no-new-privileges:true" in compose
    assert "method='HEAD'" in compose
