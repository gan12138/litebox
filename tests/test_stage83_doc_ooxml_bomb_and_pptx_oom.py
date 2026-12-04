"""Stage 83 回歸測試：OOXML 偽造標頭串流 ZIP 炸彈阻斷、PDF→PPTX 120 頁上限與海報防 OOM、備忘稿 XML 控制字元淨化與純文字轉 Word 行數保護。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import docx
import pymupdf as fitz
import pytest
from PIL import Image
from pptx import Presentation

from app.converters import doc_conv
from app.converters.doc_conv import (
    _pdf_to_pptx,
    _read_zip_member_bounded,
    _text_source_to_docx,
)


def test_read_zip_member_bounded_stops_deflate_bomb_mid_stream(tmp_path: Path) -> None:
    zpath = tmp_path / "bomb.docx"
    payload = b"LiteBox0" * (64 * 1024)  # 512 KB，壓縮後僅 ~1 KB
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("word/media/bomb.bin", payload)

    with zipfile.ZipFile(zpath, "r") as zin:
        info = zin.getinfo("word/media/bomb.bin")
        # 即使壓縮後僅 ~1 KB，串流讀取器超過 max_bytes=128 KB 須於中途立即中止
        with pytest.raises(ValueError, match="壓縮炸彈"):
            _read_zip_member_bounded(zin, info, max_bytes=128 * 1024)

        # 足夠上限時正常完整讀出
        ok = _read_zip_member_bounded(zin, info, max_bytes=1024 * 1024)
        assert ok == payload


def test_pdf_to_pptx_caps_pages_clamps_giant_poster_and_sanitizes_notes(tmp_path: Path) -> None:
    # 1. 超過 120 頁應在渲染任何投影片前即拒絕保護 1C1G RAM
    huge_pdf = tmp_path / "huge.pdf"
    doc = fitz.open()
    for _ in range(125):
        doc.new_page(width=595, height=842)
    doc.save(str(huge_pdf))
    doc.close()

    with pytest.raises(ValueError, match="120 頁"):
        _pdf_to_pptx(huge_pdf, tmp_path / "huge.pptx")

    # 2. 超大工程海報（4000×3000 pt）＋非法控制字元應安全夾緊至 ≤ 2048 px 並成功產出 PPTX
    poster_pdf = tmp_path / "poster.pdf"
    pdoc = fitz.open()
    page = pdoc.new_page(width=4000, height=3000)
    page.insert_text((200, 300), "Engineering Poster\x07\x0cSafe Notes", fontsize=48)
    pdoc.save(str(poster_pdf))
    pdoc.close()

    out_pptx = tmp_path / "poster.pptx"
    eng, note = _pdf_to_pptx(poster_pdf, out_pptx)
    assert "python-pptx" in eng
    assert "1 頁" in note

    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == 1
    pic_shapes = [s for s in prs.slides[0].shapes if s.shape_type == 13]
    assert len(pic_shapes) == 1
    with Image.open(io.BytesIO(pic_shapes[0].image.blob)) as im:
        assert max(im.size) <= 2048 + 2
    notes_txt = prs.slides[0].notes_slide.notes_text_frame.text
    assert "Engineering Poster" in notes_txt
    assert "\x07" not in notes_txt and "\x0c" not in notes_txt


def test_txt_to_docx_caps_huge_line_count_without_oom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doc_conv, "MAX_TXT_TO_DOCX_LINES", 40)
    src = tmp_path / "many.txt"
    src.write_text("\n".join(f"第 {i} 行內容\x00" for i in range(120)), encoding="utf-8")
    dst = tmp_path / "many.docx"

    _, note = _text_source_to_docx(src, "txt", dst)
    assert "40" in note
    d = docx.Document(str(dst))
    assert len(d.paragraphs) == 41  # 40 行＋1 行截斷提示
    assert "已省略" in d.paragraphs[-1].text
