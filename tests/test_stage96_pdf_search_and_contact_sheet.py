"""Stage 96 回歸測試：PDF 瑞士刀 40 項里程碑（#39 全文關鍵字定位報告 search_text＋#40 純向量縮圖總覽表 contact_sheet，全站 90 項專精工具）。"""

from __future__ import annotations

import time

import pymupdf as fitz
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_14page_contract_pdf() -> bytes:
    doc = fitz.open()
    try:
        for i in range(1, 15):
            p = doc.new_page(width=595, height=842)
            p.insert_text((60, 80), f"Slide Page {i} - LiteBox Contract", fontsize=14)
            if i == 1:
                p.insert_text((60, 120), "Clause 1: Breach triggers a Penalty of 5%.", fontsize=11)
            elif i == 5:
                p.insert_text((60, 120), "Clause 5: Strict SLA uptime 99.9% and Penalty cap.", fontsize=11)
            elif i == 12:
                p.insert_text((60, 120), "Clause 12: Confidential SLA appendix details.", fontsize=11)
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


def test_search_text_and_contact_sheet_end_to_end() -> None:
    pdf_bytes = _make_14page_contract_pdf()

    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        ).status_code == 200

        # 1. 全文多關鍵字搜尋定位報告（不分大小寫）
        r1 = client.post(
            "/api/pdf-tools",
            data={
                "tool": "search_text",
                "search_terms": "penalty, SLA, NonExistentWord",
                "search_case_sensitive": "false",
            },
            files={"files": ("contract.pdf", pdf_bytes, "application/pdf")},
        )
        assert r1.status_code == 202, r1.text
        st1 = _wait_done(client, r1.json()["job"]["id"])
        assert st1["status"] == "done", st1
        assert st1["output_filename"] == "contract_search_report.txt"

        dl1 = client.get(f"/api/jobs/{st1['id']}/download")
        assert dl1.status_code == 200
        report = dl1.content.decode("utf-8")
        assert "【penalty】：共 2 處（出現於第 1, 5 頁）" in report
        assert "【SLA】：共 2 處（出現於第 5, 12 頁）" in report
        assert "【NonExistentWord】：共 0 處（未出現）" in report
        assert "[第 1 頁] 【penalty】" in report
        assert "[第 12 頁] 【SLA】" in report

        # 2. 空關鍵字必須回傳友善繁中錯誤
        r_empty = client.post(
            "/api/pdf-tools",
            data={"tool": "search_text", "search_terms": "   "},
            files={"files": ("contract.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_empty.status_code == 202
        st_empty = _wait_done(client, r_empty.json()["job"]["id"])
        assert st_empty["status"] == "error"
        assert "至少 1 組" in (st_empty.get("error") or "")

        # 3. 14 頁轉 3x4 向量無損縮圖總覽表 -> 精準 2 頁 A4（12 + 2 格）
        r2 = client.post(
            "/api/pdf-tools",
            data={"tool": "contact_sheet", "contact_grid": "3x4"},
            files={"files": ("deck.pdf", pdf_bytes, "application/pdf")},
        )
        assert r2.status_code == 202, r2.text
        st2 = _wait_done(client, r2.json()["job"]["id"])
        assert st2["status"] == "done", st2
        assert st2["output_filename"] == "deck_contact_sheet.pdf"

        dl2 = client.get(f"/api/jobs/{st2['id']}/download")
        assert dl2.status_code == 200
        sheet_doc = fitz.open(stream=dl2.content, filetype="pdf")
        try:
            assert len(sheet_doc) == 2
            t1 = sheet_doc[0].get_text()
            t2 = sheet_doc[1].get_text()
            assert "P.1" in t1 and "P.12" in t1
            assert "Slide Page 1" in t1
            assert "P.13" in t2 and "P.14" in t2
            assert "Slide Page 14" in t2
        finally:
            sheet_doc.close()


def test_stage96_milestone_40_pdf_tools_and_90_total() -> None:
    assert len(VALID_PDF_TOOLS) >= 40
    assert "search_text" in VALID_PDF_TOOLS
    assert "contact_sheet" in VALID_PDF_TOOLS
