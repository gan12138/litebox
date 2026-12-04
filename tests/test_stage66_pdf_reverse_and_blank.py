"""Stage 66 PDF 瑞士刀突破 30 項測試：#29 reverse_pages 頁序倒轉＋#30 insert_blank 筆記空白頁插入。"""
from __future__ import annotations

import time

import pymupdf
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_labeled_pdf(pages: list[tuple[str, float, float]]) -> bytes:
    doc = pymupdf.open()
    try:
        for text, w, h in pages:
            page = doc.new_page(width=w, height=h)
            page.insert_text((36, 72), text, fontsize=14)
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


def test_pdf_reverse_pages_and_insert_blank_modes():
    assert "reverse_pages" in VALID_PDF_TOOLS
    assert "insert_blank" in VALID_PDF_TOOLS
    assert len(VALID_PDF_TOOLS) >= 30

    pdf3 = _make_labeled_pdf(
        [
            ("SLIDE_ONE", 595, 842),
            ("SLIDE_TWO", 842, 595),  # 橫向頁，驗證插入空白頁也會繼承 842×595 橫向尺寸
            ("SLIDE_THREE", 595, 842),
        ]
    )

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 一鍵頁序倒轉：3 頁應變為 [SLIDE_THREE, SLIDE_TWO, SLIDE_ONE]
        r_rev = client.post(
            "/api/pdf-tools",
            files=[("files", ("slides.pdf", pdf3, "application/pdf"))],
            data={"tool": "reverse_pages"},
        )
        assert r_rev.status_code == 202, r_rev.text
        st_rev = _wait_done(client, r_rev.json()["job"]["id"])
        assert st_rev["status"] == "done", st_rev
        dl_rev = client.get(f"/api/jobs/{st_rev['id']}/download?delete_after=true")
        assert dl_rev.status_code == 200
        with pymupdf.open(stream=dl_rev.content, filetype="pdf") as out_rev:
            assert len(out_rev) == 3
            assert "SLIDE_THREE" in out_rev[0].get_text()
            assert "SLIDE_TWO" in out_rev[1].get_text()
            assert "SLIDE_ONE" in out_rev[2].get_text()

        # 2. 每頁後插空白筆記頁 (after_each)：3 頁 -> 6 頁，且第 4 頁應繼承第 3 頁（原第 2 頁橫向 842×595）尺寸
        r_each = client.post(
            "/api/pdf-tools",
            files=[("files", ("slides.pdf", pdf3, "application/pdf"))],
            data={"tool": "insert_blank", "blank_mode": "after_each"},
        )
        assert r_each.status_code == 202, r_each.text
        st_each = _wait_done(client, r_each.json()["job"]["id"])
        assert st_each["status"] == "done", st_each
        dl_each = client.get(f"/api/jobs/{st_each['id']}/download?delete_after=true")
        with pymupdf.open(stream=dl_each.content, filetype="pdf") as out_each:
            assert len(out_each) == 6
            assert "SLIDE_ONE" in out_each[0].get_text()
            assert out_each[1].get_text().strip() == ""
            assert "SLIDE_TWO" in out_each[2].get_text()
            assert out_each[3].get_text().strip() == ""
            assert abs(out_each[3].rect.width - 842) < 2 and abs(out_each[3].rect.height - 595) < 2
            assert "SLIDE_THREE" in out_each[4].get_text()
            assert out_each[5].get_text().strip() == ""

        # 3. 奇數頁雙面補偶 (pad_even)：3 頁 -> 4 頁（檔尾補 1 頁白紙）
        r_pad = client.post(
            "/api/pdf-tools",
            files=[("files", ("slides.pdf", pdf3, "application/pdf"))],
            data={"tool": "insert_blank", "blank_mode": "pad_even"},
        )
        assert r_pad.status_code == 202, r_pad.text
        st_pad = _wait_done(client, r_pad.json()["job"]["id"])
        assert st_pad["status"] == "done", st_pad
        dl_pad = client.get(f"/api/jobs/{st_pad['id']}/download?delete_after=true")
        with pymupdf.open(stream=dl_pad.content, filetype="pdf") as out_pad:
            assert len(out_pad) == 4
            assert out_pad[3].get_text().strip() == ""
