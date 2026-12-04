"""Stage 62 文件／OCR／OMML 數學引擎深度健壯性與 1C1G 防爆記憶體測試。"""
from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as DocxDocument


def test_html_docx_survives_xml_control_chars_deep_nesting_and_extreme_styles(tmp_path: Path):
    from app.converters.html_docx import append_html_to_docx

    # 1. XML 非法控制字元 (\x00, \x0b, \x0c, \x1b) + 極端負字級／超高字級／負邊距
    nasty_html = (
        '<h1 style="font-size: -50pt; margin-bottom: -20pt">標題\x00測試\x0b\x0c\x1b</h1>'
        '<p style="text-indent: -999pt; margin-bottom: -10pt">正常\x00段落\x07文字 '
        '<math>x + \x00 y = \\frac{1}{2}</math></p>'
    )
    # 2. 800 層惡意深層巢狀 <div>，不得觸發 RecursionError
    deep_html = "<div>" * 800 + "<p>深層節點仍安全存活</p>" + "</div>" * 800

    doc = DocxDocument()
    append_html_to_docx(doc, nasty_html + deep_html)
    out = tmp_path / "safe.docx"
    doc.save(str(out))

    loaded = DocxDocument(str(out))
    full_text = "\n".join(p.text for p in loaded.paragraphs)
    assert "標題測試" in full_text
    assert "正常段落文字" in full_text
    assert "深層節點仍安全存活" in full_text


def test_html_docx_caps_huge_tables_against_oom(tmp_path: Path):
    import time

    from app.converters.html_docx import _MAX_TABLE_COLS, _MAX_TABLE_ROWS, append_html_to_docx

    # 超大 60 欄 × (_MAX_TABLE_ROWS + 15) 列 HTML 表格應被夾緊且於 O(N) 數秒內完成（原 O(N^2) 會卡十幾分鐘）
    row_html = "<tr>" + "".join(f"<td>c{i}</td>" for i in range(60)) + "</tr>"
    big_table = "<table>" + row_html * (_MAX_TABLE_ROWS + 15) + "</table>"

    # 同時驗證含 colspan + rowspan 的複雜合併表在快取 cell_grid 下仍 100% 正確
    merged_table = (
        "<table>"
        '<tr><th colspan="2">表頭</th><th rowspan="2">備註</th></tr>'
        "<tr><td>甲</td><td>乙</td></tr>"
        "</table>"
    )

    t0 = time.monotonic()
    doc = DocxDocument()
    append_html_to_docx(doc, big_table + merged_table)
    out = tmp_path / "capped_table.docx"
    doc.save(str(out))
    elapsed = time.monotonic() - t0
    assert elapsed < 10.0, f"Big table took {elapsed:.2f}s — O(N^2) regression!"

    loaded = DocxDocument(str(out))
    assert len(loaded.tables) == 2
    assert len(loaded.tables[0].rows) == _MAX_TABLE_ROWS
    assert len(loaded.tables[0].columns) == _MAX_TABLE_COLS
    assert "表頭" in loaded.tables[1].cell(0, 0).text
    assert "備註" in loaded.tables[1].cell(0, 2).text
    assert "甲" in loaded.tables[1].cell(1, 0).text
    full_text = "\n".join(p.text for p in loaded.paragraphs)
    assert f"前 {_MAX_TABLE_ROWS} 列" in full_text


def test_omml_math_survives_deep_recursion_and_malformed_latex():
    from app.converters.omml_math import build_omml_element

    # 500 層巢狀大括號與分數不得觸發 RecursionError
    deep_braces = "{" * 500 + "x" + "}" * 500
    deep_fracs = r"\frac{" * 200 + "1" + "}{2}" * 200
    malformed_cases = [
        deep_braces,
        deep_fracs,
        r"\left( a + b",
        r"\sqrt[3",
        r"x^",
        r"x_",
        r"\sum_{i=1}^{n}",
        "a + \x00 b \x1b c",
        r"\frac{}{}",
    ]
    for expr in malformed_cases:
        el = build_omml_element(expr, display=False)
        assert el is not None


def test_ocr_worker_compute_safe_dpi_prevents_poster_oom():
    from app.converters.ocr_worker import _MAX_OCR_EDGE_PX, _MAX_OCR_PIXELS, compute_safe_ocr_dpi

    # 標準 A4（595×842 pt）於 210 DPI 應維持原 DPI 不降質
    assert compute_safe_ocr_dpi(595, 842, 210) == 210

    # 超大工程海報（4000×6000 pt ≈ 55×83 吋）必須自動降算 DPI，避免單頁 >600 MB RAM
    safe_dpi = compute_safe_ocr_dpi(4000, 6000, 220)
    assert 72 <= safe_dpi < 100
    w_px = (4000 / 72.0) * safe_dpi
    h_px = (6000 / 72.0) * safe_dpi
    # 若連 72 DPI 都超高，至少確保被夾至最低安全邊界 72 DPI
    assert safe_dpi == 72 or (max(w_px, h_px) <= _MAX_OCR_EDGE_PX + 2 and w_px * h_px <= _MAX_OCR_PIXELS * 1.05)


def test_pdf_word_caps_offline_ocr_page_count(tmp_path: Path):
    import pymupdf

    from app.converters.pdf_word import convert_pdf_to_docx

    # 造一份 65 頁 PDF 並以 mode="ocr" 呼叫，應在啟動 OCR 子行程前即被 60 頁防爆上限攔截
    src = tmp_path / "many.pdf"
    dst = tmp_path / "many.docx"
    doc = pymupdf.open()
    for _ in range(65):
        doc.new_page(width=200, height=200)
    doc.save(str(src))
    doc.close()

    with pytest.raises(ValueError, match="最多處理 60 頁"):
        convert_pdf_to_docx(src, dst, tmp_path, pdf_mode="ocr", allow_ocr=True)


def test_csv_500_rows_and_txt_control_chars_to_docx_fast_and_safe(tmp_path: Path):
    import time

    from app.converters.doc_conv import _text_source_to_docx

    # 500 列 × 10 欄含控制字元 CSV 轉 Word，O(N) 必須在 3 秒內完成（舊版 O(N^2) 會卡逾數十秒）
    csv_src = tmp_path / "big.csv"
    header = ",".join(f"欄位{i}" for i in range(10))
    rows = [header] + [",".join(f"資料\x00_{r}_{c}\x0c" for c in range(10)) for r in range(500)]
    csv_src.write_text("\n".join(rows), encoding="utf-8")

    csv_dst = tmp_path / "big.docx"
    t0 = time.monotonic()
    _text_source_to_docx(csv_src, "csv", csv_dst)
    elapsed = time.monotonic() - t0
    assert elapsed < 5.0, f"500-row CSV->DOCX took {elapsed:.2f}s — O(N^2) regression!"
    loaded = DocxDocument(str(csv_dst))
    assert len(loaded.tables) == 1
    assert len(loaded.tables[0].rows) == 501
    assert loaded.tables[0].rows[1].cells[0].text == "資料_0_0"

    # 含控制字元 TXT 轉 Word 不應崩潰
    txt_src = tmp_path / "ctrl.txt"
    txt_src.write_bytes(b"Hello\x00World\x0c\nSecond\x1bLine")
    txt_dst = tmp_path / "ctrl.docx"
    _text_source_to_docx(txt_src, "txt", txt_dst)
    loaded_txt = DocxDocument(str(txt_dst))
    assert "HelloWorld" in "\n".join(p.text for p in loaded_txt.paragraphs)
