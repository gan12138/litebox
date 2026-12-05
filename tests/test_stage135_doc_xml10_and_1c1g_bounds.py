"""Stage 135: 文件／PDF 轉換引擎 XML 1.0 非法字元淨化、1C1G 頁數與像素炸彈上限、PIL 釋放與即時取消回歸測試。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest
from docx import Document as DocxDocument
from PIL import Image

from app.converters import doc_conv, html_docx, pdf_word
from app.queue_manager import JobCancelledError


class _FakeJob:
    def __init__(self, cancelled: bool = False) -> None:
        self._cancelled = cancelled
        self.progress_pct = 0
        self.progress_detail = ""

    def is_cancelled(self) -> bool:
        return self._cancelled


def test_txt_csv_html_to_docx_strips_xml10_nonchars_preserves_emoji(tmp_path: Path) -> None:
    # 1) TXT 含 \ufffe / \uffff / NUL 與合法四位元組 Emoji
    txt_src = tmp_path / "dirty.txt"
    txt_src.write_text("繁中測試\ufffe\uffff\x00火箭🚀正常\n第二行\x0b乾淨", encoding="utf-8")
    txt_dst = tmp_path / "dirty_txt.docx"
    doc_conv._text_source_to_docx(txt_src, "txt", txt_dst)
    d1 = DocxDocument(str(txt_dst))
    joined1 = "\n".join(p.text for p in d1.paragraphs)
    assert "火箭🚀正常" in joined1
    assert "\ufffe" not in joined1 and "\uffff" not in joined1 and "\x00" not in joined1

    # 2) CSV 含 \ufffe / \uffff
    csv_src = tmp_path / "dirty.csv"
    csv_src.write_text("品項,備註\n咖啡\ufffe,熱賣🚀\uffff\n", encoding="utf-8")
    csv_dst = tmp_path / "dirty_csv.docx"
    doc_conv._text_source_to_docx(csv_src, "csv", csv_dst)
    d2 = DocxDocument(str(csv_dst))
    cell_texts = [c.text for row in d2.tables[0].rows for c in row.cells]
    assert "咖啡" in cell_texts
    assert "熱賣🚀" in cell_texts

    # 3) HTML 含 numeric entity &#65534; / &#65535; 與 Emoji
    html_src = tmp_path / "dirty.html"
    html_src.write_text("<html><body><p>標題&#65534;&#65535;🚀內文</p></body></html>", encoding="utf-8")
    html_dst = tmp_path / "dirty_html.docx"
    doc_conv._text_source_to_docx(html_src, "html", html_dst)
    d3 = DocxDocument(str(html_dst))
    joined3 = "\n".join(p.text for p in d3.paragraphs)
    assert "標題🚀內文" in joined3


def test_pdf_word_and_html_docx_clean_xml_helpers_strip_surrogates_and_nonchars() -> None:
    dirty = "輕匣\ud800\ufffe\uffff\x07🚀OK"
    assert pdf_word._clean_text(dirty) == "輕匣🚀OK"
    assert html_docx._xml_safe_text(dirty) == "輕匣🚀OK"


def test_text_sources_to_pdf_enforce_max_render_pages_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doc_conv, "MAX_RENDER_PDF_PAGES", 2)

    # 1) 超長 TXT -> PDF 上限 2 頁
    txt_src = tmp_path / "long.txt"
    txt_src.write_text("\n".join(f"第 {i} 行純文字測試內容" for i in range(400)), encoding="utf-8")
    txt_pdf = tmp_path / "long_txt.pdf"
    _, note = doc_conv._text_source_to_pdf(txt_src, "txt", txt_pdf)
    with fitz.open(str(txt_pdf)) as doc:
        assert len(doc) == 2
    assert "安全上限" in note

    # 2) 非 CJK 超長 HTML (fitz.Story) -> PDF 上限 2 頁
    en_html = tmp_path / "long_en.html"
    en_html.write_text("<html><body>" + "".join(f"<p>Paragraph line {i} testing bounds.</p>" for i in range(300)) + "</body></html>", encoding="utf-8")
    en_pdf = tmp_path / "long_en.pdf"
    _, en_note = doc_conv._text_source_to_pdf(en_html, "html", en_pdf)
    with fitz.open(str(en_pdf)) as doc:
        assert len(doc) == 2
    assert "安全上限" in en_note

    # 3) 繁中結構化超長 HTML -> PDF 上限 2 頁
    zh_html = tmp_path / "long_zh.html"
    zh_html.write_text("<html><body>" + "".join(f"<p>繁體中文段落測試第 {i} 段內容</p>" for i in range(300)) + "</body></html>", encoding="utf-8")
    zh_pdf = tmp_path / "long_zh.pdf"
    _, zh_note = doc_conv._text_source_to_pdf(zh_html, "html", zh_pdf)
    with fitz.open(str(zh_pdf)) as doc:
        assert len(doc) == 2
    assert "安全上限" in zh_note

    # 4) 超長 CSV -> PDF 上限 2 頁
    csv_src = tmp_path / "long.csv"
    csv_src.write_text("A,B,C\n" + "\n".join(f"{i},項目{i},資料{i}" for i in range(250)), encoding="utf-8")
    csv_pdf = tmp_path / "long_csv.pdf"
    _, csv_note = doc_conv._text_source_to_pdf(csv_src, "csv", csv_pdf)
    with fitz.open(str(csv_pdf)) as doc:
        assert len(doc) == 2
    assert "安全上限" in csv_note

    # 5) 即時取消檢核
    with pytest.raises(JobCancelledError):
        doc_conv._text_source_to_pdf(txt_src, "txt", tmp_path / "cancelled.pdf", job=_FakeJob(cancelled=True))


def test_pdf_to_docx_page_caps_and_prescan_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_src = tmp_path / "four_pages.pdf"
    doc = fitz.open()
    for i in range(4):
        p = doc.new_page()
        p.insert_text((72, 72), f"Page {i + 1} hello world sample content here.")
    doc.save(str(pdf_src))
    doc.close()

    # 1) 超過總頁數上限立即拒絕
    monkeypatch.setattr(pdf_word, "MAX_PDF_TO_DOCX_PAGES", 3)
    with pytest.raises(ValueError, match="單次轉 Word 安全上限"):
        pdf_word.convert_pdf_to_docx(pdf_src, tmp_path / "o1.docx", tmp_path, pdf_mode="auto")

    # 2) layout 模式超過版面上限立即拒絕
    monkeypatch.setattr(pdf_word, "MAX_PDF_TO_DOCX_PAGES", 10)
    monkeypatch.setattr(pdf_word, "MAX_PDF_TO_DOCX_LAYOUT_PAGES", 2)
    with pytest.raises(ValueError, match="版面保留模式單次上限"):
        pdf_word.convert_pdf_to_docx(pdf_src, tmp_path / "o2.docx", tmp_path, pdf_mode="layout")

    # 3) 預掃描階段偵測取消立即拋出 JobCancelledError
    with pytest.raises(JobCancelledError):
        pdf_word.convert_pdf_to_docx(
            pdf_src, tmp_path / "o3.docx", tmp_path, pdf_mode="auto", job=_FakeJob(cancelled=True)
        )


def test_compress_ooxml_and_pdf_pymupdf_respect_pixel_cap_and_close_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1) 建立含大圖 PNG（RGBA）之 DOCX，確認 _compress_ooxml 可正常壓縮且無殘留例外
    img = Image.new("RGBA", (600, 600), (40, 120, 220, 200))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    img.close()
    raw_png = png_buf.getvalue()
    # 補入雜訊讓 PNG > 16KB 觸發重壓縮分支
    import os
    noisy = Image.frombytes("RGBA", (240, 240), os.urandom(240 * 240 * 4))
    noisy_buf = io.BytesIO()
    noisy.save(noisy_buf, format="PNG")
    noisy.close()

    docx_src = tmp_path / "sample.docx"
    with zipfile.ZipFile(docx_src, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/media/image1.png", noisy_buf.getvalue())

    docx_dst = tmp_path / "sample_out.docx"
    engine, _ = doc_conv._compress_ooxml(docx_src, docx_dst, "balanced")
    assert "OOXML" in engine
    assert docx_dst.is_file() and docx_dst.stat().st_size > 0

    # 2) _compress_pdf_pymupdf 遇到像素超過 MAX_OOXML_IMAGE_PIXELS 時安全略過不崩潰
    pdf_src = tmp_path / "img.pdf"
    pdoc = fitz.open()
    page = pdoc.new_page()
    rgb_img = Image.frombytes("RGB", (200, 200), os.urandom(200 * 200 * 3))
    jpg_buf = io.BytesIO()
    rgb_img.save(jpg_buf, format="JPEG", quality=98)
    rgb_img.close()
    page.insert_image(fitz.Rect(50, 50, 250, 250), stream=jpg_buf.getvalue())
    pdoc.save(str(pdf_src))
    pdoc.close()

    monkeypatch.setattr(doc_conv, "MAX_OOXML_IMAGE_PIXELS", 10_000)  # 200*200 = 40,000 > 10,000
    pdf_dst = tmp_path / "img_out.pdf"
    doc_conv._compress_pdf_pymupdf(pdf_src, pdf_dst, max_dpi=130, jpeg_q=68)
    with fitz.open(str(pdf_dst)) as out_doc:
        assert len(out_doc) == 1
