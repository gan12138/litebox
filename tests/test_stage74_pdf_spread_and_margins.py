"""Stage 74 PDF 瑞士刀擴充至 32 項（#31 跨頁對半拆單頁 split_spread＋#32 裝訂／筆記擴邊留白 add_margins）測試。"""
from __future__ import annotations

import time

import pymupdf
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_spread_pdf() -> bytes:
    doc = pymupdf.open()
    try:
        # 第 1 頁：直向封面（不應被誤拆）
        cover = doc.new_page(width=595, height=842)
        cover.insert_text((72, 120), "BOOK_COVER", fontsize=16)
        # 第 2 頁：橫向跨頁雙欄書頁（左半頁 LEFT_HALF，右半頁 RIGHT_HALF）
        spread = doc.new_page(width=842, height=595)
        spread.insert_text((80, 120), "LEFT_HALF", fontsize=16)
        spread.insert_text((520, 120), "RIGHT_HALF", fontsize=16)
        return doc.tobytes()
    finally:
        doc.close()


def _wait_done(client: TestClient, job_id: str) -> dict:
    for _ in range(80):
        st = client.get(f"/api/jobs/{job_id}").json()["job"]
        if st["status"] in ("done", "error", "cancelled"):
            return st
        time.sleep(0.05)
    raise AssertionError("job timed out")


def test_pdf_split_spread_ltr_rtl_and_add_margins_preserve_vector_text():
    assert "split_spread" in VALID_PDF_TOOLS
    assert "add_margins" in VALID_PDF_TOOLS
    assert len(VALID_PDF_TOOLS) >= 32

    pdf_bytes = _make_spread_pdf()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 左→右（橫排書）：封面原樣保留，跨頁拆成 LEFT_HALF -> RIGHT_HALF
        r_ltr = client.post(
            "/api/pdf-tools",
            files=[("files", ("book.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "split_spread", "spread_direction": "ltr"},
        )
        assert r_ltr.status_code == 202, r_ltr.text
        st_ltr = _wait_done(client, r_ltr.json()["job"]["id"])
        assert st_ltr["status"] == "done", st_ltr
        dl_ltr = client.get(f"/api/jobs/{st_ltr['id']}/download?delete_after=true")
        with pymupdf.open(stream=dl_ltr.content, filetype="pdf") as out_ltr:
            assert len(out_ltr) == 3
            assert "BOOK_COVER" in out_ltr[0].get_text()
            assert "LEFT_HALF" in out_ltr[1].get_text()
            assert "RIGHT_HALF" not in out_ltr[1].get_text()
            assert "RIGHT_HALF" in out_ltr[2].get_text()
            assert abs(out_ltr[1].rect.width - 421.0) < 2.0

        # 2. 右→左（臺灣直排書／漫畫）：跨頁拆成 RIGHT_HALF -> LEFT_HALF
        r_rtl = client.post(
            "/api/pdf-tools",
            files=[("files", ("manga.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "split_spread", "spread_direction": "rtl"},
        )
        assert r_rtl.status_code == 202, r_rtl.text
        st_rtl = _wait_done(client, r_rtl.json()["job"]["id"])
        assert st_rtl["status"] == "done", st_rtl
        dl_rtl = client.get(f"/api/jobs/{st_rtl['id']}/download?delete_after=true")
        with pymupdf.open(stream=dl_rtl.content, filetype="pdf") as out_rtl:
            assert len(out_rtl) == 3
            assert "BOOK_COVER" in out_rtl[0].get_text()
            assert "RIGHT_HALF" in out_rtl[1].get_text()
            assert "LEFT_HALF" in out_rtl[2].get_text()

        # 3. 右側康乃爾筆記留白欄 (+68mm ≈ +192.75pt) 且無損保留向量可選文字
        r_m = client.post(
            "/api/pdf-tools",
            files=[("files", ("notes.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "add_margins", "margin_preset": "notes-right", "page_range": "1"},
        )
        assert r_m.status_code == 202, r_m.text
        st_m = _wait_done(client, r_m.json()["job"]["id"])
        assert st_m["status"] == "done", st_m
        dl_m = client.get(f"/api/jobs/{st_m['id']}/download?delete_after=true")
        with pymupdf.open(stream=dl_m.content, filetype="pdf") as out_m:
            assert len(out_m) == 2
            assert out_m[0].rect.width > 595 + 185
            assert abs(out_m[0].rect.height - 842) < 2
            assert "BOOK_COVER" in out_m[0].get_text()
            # 第 2 頁未在 page_range 內應保持原寬 842
            assert abs(out_m[1].rect.width - 842) < 2
