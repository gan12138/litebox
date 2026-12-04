"""Stage 89 回歸測試：PDF 瑞士刀 #35 自動生成階層目錄書籤（auto_bookmarks）＋#36 表單與註解永久扁平化鎖定（flatten_annotations）。"""

from __future__ import annotations

import time

import pymupdf as fitz
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_structured_doc_pdf() -> bytes:
    doc = fitz.open()
    try:
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((60, 90), "Chapter 1 Overview", fontsize=18)
        p1.insert_text((60, 125), "This is standard body text paragraph explaining the project.", fontsize=11)
        p1.insert_text((60, 145), "More detailed body sentences keep the median font size at 11pt.", fontsize=11)
        p1.insert_text((60, 185), "1.1 Architecture Details", fontsize=14)
        p1.insert_text((60, 215), "Detailed explanation of zero-VPS client engines and low RSS.", fontsize=11)

        p2 = doc.new_page(width=595, height=842)
        p2.insert_text((60, 90), "Chapter 2 Deployment", fontsize=18)
        p2.insert_text((60, 125), "Deploy on any 1C1G VPS using Docker Compose with single worker.", fontsize=11)
        p2.insert_text((60, 145), "Memory stays under 50MB at idle with rapidocr isolated.", fontsize=11)

        p3 = doc.new_page(width=595, height=842)
        p3.insert_text((60, 90), "2.1 Security Guard", fontsize=14)
        p3.insert_text((60, 125), "All API routes emit no-store and strict CSP script-src self.", fontsize=11)
        return doc.tobytes()
    finally:
        doc.close()


def _make_form_and_annot_pdf() -> bytes:
    doc = fitz.open()
    try:
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 80), "Confidential HR Form", fontsize=14)
        p.add_highlight_annot(fitz.Rect(60, 66, 220, 84))
        w = fitz.Widget()
        w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        w.field_name = "signer"
        w.field_value = "Signed by LiteBox"
        w.rect = fitz.Rect(60, 110, 280, 136)
        p.add_widget(w)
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


def test_auto_bookmarks_and_flatten_annotations_end_to_end() -> None:
    doc_bytes = _make_structured_doc_pdf()
    form_bytes = _make_form_and_annot_pdf()

    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        ).status_code == 200

        # 1. 自動生成階層目錄書籤
        r1 = client.post(
            "/api/pdf-tools",
            data={"tool": "auto_bookmarks"},
            files={"files": ("manual.pdf", doc_bytes, "application/pdf")},
        )
        assert r1.status_code == 202, r1.text
        st1 = _wait_done(client, r1.json()["job"]["id"])
        assert st1["status"] == "done", st1
        assert st1["output_filename"] == "manual_bookmarked.pdf"

        dl1 = client.get(f"/api/jobs/{st1['id']}/download")
        assert dl1.status_code == 200
        out1 = fitz.open(stream=dl1.content, filetype="pdf")
        try:
            toc = out1.get_toc()
            assert len(toc) == 4, toc
            assert toc[0] == [1, "Chapter 1 Overview", 1]
            assert toc[1] == [2, "1.1 Architecture Details", 1]
            assert toc[2] == [1, "Chapter 2 Deployment", 2]
            assert toc[3] == [2, "2.1 Security Guard", 3]
        finally:
            out1.close()

        # 2. 表單與註解永久扁平化鎖定
        r2 = client.post(
            "/api/pdf-tools",
            data={"tool": "flatten_annotations"},
            files={"files": ("hr_form.pdf", form_bytes, "application/pdf")},
        )
        assert r2.status_code == 202, r2.text
        st2 = _wait_done(client, r2.json()["job"]["id"])
        assert st2["status"] == "done", st2
        assert st2["output_filename"] == "hr_form_flattened.pdf"
        assert "1 個互動表單" in st2["note"]

        dl2 = client.get(f"/api/jobs/{st2['id']}/download")
        assert dl2.status_code == 200
        out2 = fitz.open(stream=dl2.content, filetype="pdf")
        try:
            assert len(list(out2[0].widgets() or [])) == 0
            assert len(list(out2[0].annots() or [])) == 0
            assert "Signed by LiteBox" in out2[0].get_text()
        finally:
            out2.close()


def test_stage89_pdf_toolkit_reaches_36_tools() -> None:
    assert len(VALID_PDF_TOOLS) == 36
    assert "auto_bookmarks" in VALID_PDF_TOOLS
    assert "flatten_annotations" in VALID_PDF_TOOLS
