"""Stage 93 回歸測試：PDF 瑞士刀 #37 PDF 表格抽成 Excel CSV（extract_tables_csv）＋#38 護眼深色夜間閱讀版（invert_dark_mode）。"""

from __future__ import annotations

import csv
import io
import time

import pymupdf as fitz
from fastapi.testclient import TestClient
from PIL import Image

from app.converters.pdf_tools import VALID_PDF_TOOLS, _safe_csv_table_cell
from app.main import app


def _make_pdf_with_real_table() -> bytes:
    doc = fitz.open()
    try:
        page = doc.new_page(width=595, height=842)
        # 繪製標準 3 列 x 3 欄向量格線表格
        x_cols = [60, 220, 380, 535]
        y_rows = [100, 140, 180, 220]
        shape = page.new_shape()
        for x in x_cols:
            shape.draw_line((x, y_rows[0]), (x, y_rows[-1]))
        for y in y_rows:
            shape.draw_line((x_cols[0], y), (x_cols[-1], y))
        shape.finish(color=(0, 0, 0), width=1.0)
        shape.commit()

        grid_text = [
            ["Item", "Delta", "Formula"],
            ["Server", "-1250.5", "=SUM(A1:A2)"],
            ["Bandwidth", "+3.5%", "Normal"],
        ]
        for r_i, row in enumerate(grid_text):
            for c_i, val in enumerate(row):
                page.insert_text((x_cols[c_i] + 10, y_rows[r_i] + 24), val, fontsize=11)

        doc.set_toc([[1, "Financial Summary", 1]])
        return doc.tobytes()
    finally:
        doc.close()


def _make_plain_paragraph_pdf() -> bytes:
    doc = fitz.open()
    try:
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), "Just a plain paragraph without any grid table.", fontsize=12)
        return doc.tobytes()
    finally:
        doc.close()


def _wait_done(client: TestClient, job_id: str) -> dict:
    for _ in range(100):
        st = client.get(f"/api/jobs/{job_id}").json()["job"]
        if st["status"] in ("done", "error", "cancelled"):
            return st
        time.sleep(0.05)
    raise AssertionError("job timed out")


def test_safe_csv_table_cell_preserves_signed_numbers_and_blocks_formulas() -> None:
    assert _safe_csv_table_cell("-1250.5") == "-1250.5"
    assert _safe_csv_table_cell("+3.5%") == "+3.5%"
    assert _safe_csv_table_cell("-1,200") == "-1,200"
    assert _safe_csv_table_cell("=SUM(A1:A9)") == "'=SUM(A1:A9)"
    assert _safe_csv_table_cell("@IMPORTXML()") == "'@IMPORTXML()"
    assert _safe_csv_table_cell("+cmd|' /C calc'!A0") == "'+cmd|' /C calc'!A0"
    assert _safe_csv_table_cell("line1\n  line2") == "line1 line2"


def test_extract_tables_csv_and_invert_dark_mode_end_to_end() -> None:
    table_pdf = _make_pdf_with_real_table()
    plain_pdf = _make_plain_paragraph_pdf()

    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        ).status_code == 200

        # 1. PDF 表格抽成 UTF-8 BOM CSV
        r1 = client.post(
            "/api/pdf-tools",
            data={"tool": "extract_tables_csv"},
            files={"files": ("finance.pdf", table_pdf, "application/pdf")},
        )
        assert r1.status_code == 202, r1.text
        st1 = _wait_done(client, r1.json()["job"]["id"])
        assert st1["status"] == "done", st1
        assert st1["output_filename"] == "finance_tables.csv"

        dl1 = client.get(f"/api/jobs/{st1['id']}/download")
        assert dl1.status_code == 200
        assert dl1.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(dl1.content.decode("utf-8-sig"))))
        assert len(rows) == 3, rows
        assert rows[0] == ["Item", "Delta", "Formula"]
        assert rows[1] == ["Server", "-1250.5", "'=SUM(A1:A2)"]
        assert rows[2] == ["Bandwidth", "+3.5%", "Normal"]

        # 2. 無表格 PDF 給友善繁中錯誤提示
        r_empty = client.post(
            "/api/pdf-tools",
            data={"tool": "extract_tables_csv"},
            files={"files": ("plain.pdf", plain_pdf, "application/pdf")},
        )
        assert r_empty.status_code == 202
        st_empty = _wait_done(client, r_empty.json()["job"]["id"])
        assert st_empty["status"] == "error"
        assert "未偵測到可抽取的結構化框線表格" in (st_empty.get("error") or "")

        # 3. 護眼深色夜間閱讀版（soft_slate 預設，繼承原目錄書籤）
        r2 = client.post(
            "/api/pdf-tools",
            data={"tool": "invert_dark_mode", "dark_style": "soft_slate"},
            files={"files": ("paper.pdf", table_pdf, "application/pdf")},
        )
        assert r2.status_code == 202, r2.text
        st2 = _wait_done(client, r2.json()["job"]["id"])
        assert st2["status"] == "done", st2
        assert st2["output_filename"] == "paper_dark.pdf"

        dl2 = client.get(f"/api/jobs/{st2['id']}/download")
        assert dl2.status_code == 200
        out_dark = fitz.open(stream=dl2.content, filetype="pdf")
        try:
            assert out_dark.get_toc() == [[1, "Financial Summary", 1]]
            pix = out_dark[0].get_pixmap(dpi=72, alpha=False)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            # 原白底角落應轉為柔和深炭（約 24 左右，絕非純白也非死黑 0）
            bg_rgb = im.getpixel((10, 10))
            assert 12 <= bg_rgb[0] <= 45 and 12 <= bg_rgb[1] <= 45 and 12 <= bg_rgb[2] <= 45, bg_rgb
        finally:
            out_dark.close()

        # 4. 純黑反相模式（pure_invert）
        r3 = client.post(
            "/api/pdf-tools",
            data={"tool": "invert_dark_mode", "dark_style": "pure_invert"},
            files={"files": ("paper2.pdf", plain_pdf, "application/pdf")},
        )
        assert r3.status_code == 202, r3.text
        st3 = _wait_done(client, r3.json()["job"]["id"])
        assert st3["status"] == "done", st3
        dl3 = client.get(f"/api/jobs/{st3['id']}/download")
        out_pure = fitz.open(stream=dl3.content, filetype="pdf")
        try:
            pix = out_pure[0].get_pixmap(dpi=72, alpha=False)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            bg_rgb = im.getpixel((10, 10))
            assert bg_rgb[0] <= 12 and bg_rgb[1] <= 12 and bg_rgb[2] <= 12, bg_rgb
        finally:
            out_pure.close()


def test_stage93_pdf_toolkit_reaches_38_tools() -> None:
    assert len(VALID_PDF_TOOLS) >= 38
    assert "extract_tables_csv" in VALID_PDF_TOOLS
    assert "invert_dark_mode" in VALID_PDF_TOOLS
