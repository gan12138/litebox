"""Stage 59: PDF Toolkit #27 (split_chunks ZIP) & #28 (header_footer vector stamps)."""

from __future__ import annotations

import datetime
import io
import time
import zipfile

import pymupdf
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_n_page_pdf(n: int) -> bytes:
    doc = pymupdf.open()
    try:
        for i in range(1, n + 1):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 120), f"BODY_PAGE_{i}", fontsize=14)
        return doc.tobytes()
    finally:
        doc.close()


def _wait_job(client: TestClient, job_id: str) -> dict:
    for _ in range(80):
        st = client.get(f"/api/jobs/{job_id}").json()["job"]
        if st["status"] in ("done", "error", "cancelled"):
            return st
        time.sleep(0.05)
    raise AssertionError("job timed out")


def test_pdf_split_chunks_zip_and_100_chunk_guard():
    assert "split_chunks" in VALID_PDF_TOOLS
    assert "header_footer" in VALID_PDF_TOOLS
    assert len(VALID_PDF_TOOLS) >= 28

    pdf5 = _make_n_page_pdf(5)
    pdf105 = _make_n_page_pdf(105)

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        # 5 pages / chunk_size=2 -> 3 PDFs in ZIP (2, 2, 1 pages)
        resp = client.post(
            "/api/pdf-tools",
            files=[("files", ("report.pdf", pdf5, "application/pdf"))],
            data={"tool": "split_chunks", "chunk_size": "2"},
        )
        assert resp.status_code == 202
        job = _wait_job(client, resp.json()["job"]["id"])
        assert job["status"] == "done", job
        raw_zip = client.get(f"/api/jobs/{job['id']}/download").content

        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            names = sorted(zf.namelist())
            assert len(names) == 3
            assert names[0].endswith("_p001-002.pdf")
            assert names[1].endswith("_p003-004.pdf")
            assert names[2].endswith("_p005.pdf")
            counts = []
            for nm in names:
                d = pymupdf.open(stream=zf.read(nm), filetype="pdf")
                counts.append(len(d))
                d.close()
            assert counts == [2, 2, 1]

        # 105 pages with chunk_size=1 exceeds 100-file cap cleanly
        resp_cap = client.post(
            "/api/pdf-tools",
            files=[("files", ("big.pdf", pdf105, "application/pdf"))],
            data={"tool": "split_chunks", "chunk_size": "1"},
        )
        assert resp_cap.status_code == 202
        job_cap = _wait_job(client, resp_cap.json()["job"]["id"])
        assert job_cap["status"] == "error"
        assert "上限 100 份" in (job_cap.get("error") or "")


def test_pdf_header_footer_interpolates_variables_and_rejects_empty():
    pdf3 = _make_n_page_pdf(3)
    today = datetime.date.today().isoformat()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        # Empty header & footer rejected cleanly
        resp_empty = client.post(
            "/api/pdf-tools",
            files=[("files", ("doc.pdf", pdf3, "application/pdf"))],
            data={"tool": "header_footer", "header_text": "", "footer_text": ""},
        )
        assert resp_empty.status_code == 202
        job_empty = _wait_job(client, resp_empty.json()["job"]["id"])
        assert job_empty["status"] == "error"
        assert "頁首" in (job_empty.get("error") or "")

        # Valid CJK + ASCII variable header/footer
        resp = client.post(
            "/api/pdf-tools",
            files=[("files", ("doc.pdf", pdf3, "application/pdf"))],
            data={
                "tool": "header_footer",
                "header_text": "LiteBox Confidential {date}",
                "footer_text": "Page {page} / {total}",
            },
        )
        assert resp.status_code == 202
        job = _wait_job(client, resp.json()["job"]["id"])
        assert job["status"] == "done", job
        raw_out = client.get(f"/api/jobs/{job['id']}/download").content
        doc = pymupdf.open(stream=raw_out, filetype="pdf")
        try:
            assert len(doc) == 3
            for i in range(3):
                txt = doc[i].get_text()
                assert f"BODY_PAGE_{i + 1}" in txt
                assert today in txt
                assert f"Page {i + 1} / 3" in txt
        finally:
            doc.close()
