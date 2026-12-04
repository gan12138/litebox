"""Stage 79 回歸測試：PDF 瑞士刀 #33 流水號／證物編號印章（bates_stamp）＋#34 目錄書籤與超連結總覽抽取（extract_toc_links）。"""

from __future__ import annotations

import time

import pymupdf as fitz
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_sample_pdf_bytes() -> bytes:
    doc = fitz.open()
    try:
        for i in range(1, 4):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 100), f"LiteBox Stage 79 Page {i} Body", fontsize=14)
        doc.set_toc([
            [1, "第一章 專案總覽", 1],
            [2, "1.1 系統架構", 2],
            [1, "第二章 附錄參考", 3],
        ])
        doc[0].insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 130, 260, 150),
            "uri": "https://litebox.example.com/docs",
        })
        doc[1].insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 130, 260, 150),
            "uri": "mailto:security@litebox.example.com",
        })
        doc[1].insert_link({
            "kind": fitz.LINK_GOTO,
            "from": fitz.Rect(72, 170, 200, 190),
            "page": 2,
        })
        doc.set_metadata({"title": "輕匣測試合約書", "author": "LiteBox QA"})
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


def test_bates_stamp_and_extract_toc_links_end_to_end() -> None:
    pdf_bytes = _make_sample_pdf_bytes()

    with TestClient(app) as client:
        r_login = client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        )
        assert r_login.status_code == 200

        # 1. ASCII 前綴＋指定第 1、3 頁（第 2 頁原樣不動）
        r1 = client.post(
            "/api/pdf-tools",
            data={
                "tool": "bates_stamp",
                "bates_prefix": "EXH-",
                "bates_start": "101",
                "bates_digits": "4",
                "bates_position": "bottom-right",
                "page_range": "1,3",
            },
            files={"files": ("contract.pdf", pdf_bytes, "application/pdf")},
        )
        assert r1.status_code == 202, r1.text
        st1 = _wait_done(client, r1.json()["job"]["id"])
        assert st1["status"] == "done", st1
        assert "EXH-0101" in st1["note"] and "EXH-0102" in st1["note"]
        dl1 = client.get(f"/api/jobs/{st1['id']}/download")
        assert dl1.status_code == 200
        doc1 = fitz.open(stream=dl1.content, filetype="pdf")
        try:
            assert len(doc1) == 3
            assert "EXH-0101" in doc1[0].get_text() and "Page 1 Body" in doc1[0].get_text()
            assert "EXH-" not in doc1[1].get_text() and "Page 2 Body" in doc1[1].get_text()
            assert "EXH-0102" in doc1[2].get_text() and "Page 3 Body" in doc1[2].get_text()
        finally:
            doc1.close()

        # 2. 繁體中文前綴＋左上角全份編號
        r2 = client.post(
            "/api/pdf-tools",
            data={
                "tool": "bates_stamp",
                "bates_prefix": "證物-",
                "bates_start": "5",
                "bates_digits": "3",
                "bates_position": "top-left",
            },
            files={"files": ("contract.pdf", pdf_bytes, "application/pdf")},
        )
        assert r2.status_code == 202, r2.text
        st2 = _wait_done(client, r2.json()["job"]["id"])
        assert st2["status"] == "done", st2
        assert "證物-005" in st2["note"] and "證物-007" in st2["note"]
        dl2 = client.get(f"/api/jobs/{st2['id']}/download")
        assert dl2.status_code == 200 and len(dl2.content) > 500

        # 3. 階層目錄書籤＋外部超連結總覽抽取
        r3 = client.post(
            "/api/pdf-tools",
            data={"tool": "extract_toc_links"},
            files={"files": ("manual.pdf", pdf_bytes, "application/pdf")},
        )
        assert r3.status_code == 202, r3.text
        st3 = _wait_done(client, r3.json()["job"]["id"])
        assert st3["status"] == "done", st3
        assert st3["output_filename"] == "manual_toc_links.txt"
        dl3 = client.get(f"/api/jobs/{st3['id']}/download")
        assert dl3.status_code == 200
        text = dl3.content.decode("utf-8")
        assert "輕匣測試合約書" in text
        assert "- 第一章 專案總覽 …… 第 1 頁" in text
        assert "  - 1.1 系統架構 …… 第 2 頁" in text
        assert "[第 1 頁] https://litebox.example.com/docs" in text
        assert "[第 2 頁] mailto:security@litebox.example.com" in text
        assert "內部跳轉連結：1 處" in text


def test_stage79_pdf_toolkit_reaches_34_tools() -> None:
    assert len(VALID_PDF_TOOLS) >= 34
    assert "bates_stamp" in VALID_PDF_TOOLS
    assert "extract_toc_links" in VALID_PDF_TOOLS
