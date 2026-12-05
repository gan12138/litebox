"""Stage 107 回歸測試：PDF 瑞士刀（40 項）與 Office 壓縮引擎的頁碼炸彈、解壓炸彈、調色盤透明白底與全工具取消稽核。"""

from __future__ import annotations

import ast
import io
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from app.converters.doc_conv import _compress_ooxml
from app.converters.pdf_tools import (
    _tool_encrypt,
    _tool_extract_office_media,
    _tool_images_to_pdf,
    _tool_repair_clean,
    parse_page_spec,
)
from app.queue_manager import JobCancelledError, JobRecord


def _dummy_job(tmp_path: Path, cancelled: bool = False) -> JobRecord:
    src = tmp_path / "dummy.pdf"
    if not src.exists():
        doc = fitz.open()
        doc.new_page(width=200, height=200)
        doc.save(str(src))
        doc.close()
    rec = JobRecord(
        id="a1b2c3d4e5f6",
        category="document",
        action="pdf_tool",
        original_filename="dummy.pdf",
        source_ext="pdf",
        target_ext="pdf",
        original_size=100,
        job_dir=tmp_path,
        input_path=src,
    )
    if cancelled:
        rec.cancel_event.set()
    return rec


def test_stage107_parse_page_spec_blocks_amplification_bomb_and_friendly_errors() -> None:
    """頁碼解析應阻擋重複範圍放大炸彈與過長語句，且非數字範圍須回傳繁體中文錯誤。"""
    with pytest.raises(ValueError, match="頁碼表達式項目過多"):
        parse_page_spec(",".join(["1"] * 205), total_pages=10)

    with pytest.raises(ValueError, match="選取總頁數過多"):
        parse_page_spec(",".join(["1-100"] * 12), total_pages=100)

    with pytest.raises(ValueError, match="無法辨識頁碼範圍"):
        parse_page_spec("abc-def", total_pages=10)

    assert parse_page_spec("1-3, 5", total_pages=6) == [0, 1, 2, 4]


def test_stage107_images_to_pdf_white_matte_palette_png_and_corrupt_guard(tmp_path: Path) -> None:
    """透明調色盤 PNG 轉 PDF 須以純白背景合成（非黑底），損毀圖檔與超高像素炸彈應回傳繁中錯誤。"""
    # 建立透明調色盤 P 模式 PNG（索引 0 為透明）
    pal_img = Image.new("P", (40, 40), 0)
    pal_img.putpalette([0, 0, 0, 220, 40, 40] + [0] * (256 * 3 - 6))
    pal_img.info["transparency"] = 0
    for x in range(15, 25):
        for y in range(15, 25):
            pal_img.putpixel((x, y), 1)
    pal_path = tmp_path / "trans_pal.png"
    pal_img.save(pal_path, format="PNG", transparency=0)

    out_pdf = tmp_path / "out.pdf"
    job = _dummy_job(tmp_path)
    _tool_images_to_pdf([pal_path], out_pdf, job)
    assert out_pdf.is_file()

    # 渲染成圖片確認原本透明角落為接近純白（RGB > 240），而非黑底
    doc = fitz.open(str(out_pdf))
    try:
        pix = doc[0].get_pixmap(dpi=72)
        corner_rgb = pix.pixel(10, 10)
        assert corner_rgb[0] > 240 and corner_rgb[1] > 240 and corner_rgb[2] > 240, f"Unexpected dark corner: {corner_rgb}"
    finally:
        doc.close()

    # 損毀圖片檔應回傳友善繁中錯誤
    bad_img = tmp_path / "corrupt.png"
    bad_img.write_bytes(b"\x89PNG\r\n\x1a\nCORRUPT_PAYLOAD")
    with pytest.raises(ValueError, match="解碼失敗"):
        _tool_images_to_pdf([bad_img], tmp_path / "bad_out.pdf", job)


def test_stage107_corrupt_office_zip_returns_friendly_zh_and_cleans_output(tmp_path: Path) -> None:
    """損毀的 DOCX/PPTX 在原圖提取與 OOXML 壓縮時須回傳友善繁中錯誤且不遺留破損輸出檔。"""
    bad_docx = tmp_path / "broken.docx"
    bad_docx.write_bytes(b"PK\x03\x04NOT_A_VALID_ZIP_STRUCTURE")
    out_zip = tmp_path / "media.zip"
    out_comp = tmp_path / "compressed.docx"
    job = _dummy_job(tmp_path)

    with pytest.raises(ValueError, match="不是有效的 DOCX|封裝已損毀"):
        _tool_extract_office_media(bad_docx, out_zip, job)
    assert not out_zip.exists()

    with pytest.raises(ValueError, match="封裝已損毀"):
        _compress_ooxml(bad_docx, out_comp, "balanced", job=job)
    assert not out_comp.exists()


def test_stage107_all_40_pdf_tools_honor_cancellation_and_finally_cleanup(tmp_path: Path) -> None:
    """AST 靜態稽核全數 40 項 PDF 工具皆含 is_cancelled() 檢查與 finally 資源釋放，並實測取消生效。"""
    src_path = Path(__file__).resolve().parent.parent / "app" / "converters" / "pdf_tools.py"
    src = src_path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    tool_funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("_tool_")]
    assert len(tool_funcs) >= 40

    missing_cancel = []
    missing_finally = []
    for node in tool_funcs:
        seg = ast.get_source_segment(src, node) or ""
        if "is_cancelled" not in seg:
            missing_cancel.append(node.name)
        if ("_safe_open_pdf" in seg or "fitz.open(" in seg) and "finally:" not in seg:
            missing_finally.append(node.name)
    assert missing_cancel == [], f"Missing cancellation checks: {missing_cancel}"
    assert missing_finally == [], f"Missing finally cleanup: {missing_finally}"

    # 實測加密與修復工具於已取消任務上立即拋出 JobCancelledError
    cancelled_job = _dummy_job(tmp_path, cancelled=True)
    with pytest.raises(JobCancelledError):
        _tool_encrypt(cancelled_job.input_path, tmp_path / "enc.pdf", "secret123", job=cancelled_job)
    with pytest.raises(JobCancelledError):
        _tool_repair_clean(cancelled_job.input_path, tmp_path / "rep.pdf", "", job=cancelled_job)
