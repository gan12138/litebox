"""Stage 52: PDF Toolkit #25 (interleave duplex) & #26 (normalize_a4 vector resize)."""

from __future__ import annotations

import time
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app


def _make_labeled_pdf(pages: list[tuple[str, float, float]]) -> bytes:
    doc = pymupdf.open()
    try:
        for text, w, h in pages:
            page = doc.new_page(width=w, height=h)
            page.insert_text((16, 60), text, fontsize=12)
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


def test_pdf_interleave_duplex_reverses_backs_and_handles_odd_total():
    assert "interleave" in VALID_PDF_TOOLS
    assert "normalize_a4" in VALID_PDF_TOOLS
    assert len(VALID_PDF_TOOLS) >= 26

    # 5-page duplex doc scanned on single-sided ADF: fronts = [P1, P3, P5], backs reversed = [P4, P2]
    fronts = _make_labeled_pdf([("PAGE_1", 595, 842), ("PAGE_3", 595, 842), ("PAGE_5", 595, 842)])
    backs_rev = _make_labeled_pdf([("PAGE_4", 595, 842), ("PAGE_2", 595, 842)])

    with TestClient(app) as client:
        # Reject single file with 400
        bad = client.post(
            "/api/pdf-tools",
            files=[("files", ("fronts.pdf", fronts, "application/pdf"))],
            data={"tool": "interleave"},
        )
        assert bad.status_code == 400

        resp = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("fronts.pdf", fronts, "application/pdf")),
                ("files", ("backs.pdf", backs_rev, "application/pdf")),
            ],
            data={"tool": "interleave", "reverse_second": "true"},
        )
        assert resp.status_code == 202
        job = _wait_done(client, resp.json()["job"]["id"])
        assert job["status"] == "done", job
        raw_out = client.get(f"/api/jobs/{job['id']}/download").content

        out = pymupdf.open(stream=raw_out, filetype="pdf")
        try:
            assert len(out) == 5
            texts = [out[i].get_text().strip() for i in range(5)]
            assert texts == ["PAGE_1", "PAGE_2", "PAGE_3", "PAGE_4", "PAGE_5"]
        finally:
            out.close()


def test_pdf_normalize_a4_preserves_vector_text_and_unifies_dimensions():
    # Mixed sizes: huge wide slide (1200x600) + narrow tall receipt (220x900)
    mixed = _make_labeled_pdf([
        ("WIDE_SLIDE_VECTOR", 1200, 600),
        ("TALL_RECEIPT_VECTOR", 220, 900),
    ])

    with TestClient(app) as client:
        # 1) a4-auto: slide becomes A4 landscape (~842x595), receipt becomes A4 portrait (~595x842)
        resp_auto = client.post(
            "/api/pdf-tools",
            files=[("files", ("mixed.pdf", mixed, "application/pdf"))],
            data={"tool": "normalize_a4", "paper_size": "a4-auto"},
        )
        assert resp_auto.status_code == 202
        job_a = _wait_done(client, resp_auto.json()["job"]["id"])
        assert job_a["status"] == "done", job_a
        doc_a = pymupdf.open(stream=client.get(f"/api/jobs/{job_a['id']}/download").content, filetype="pdf")
        try:
            assert len(doc_a) == 2
            assert abs(doc_a[0].rect.width - 841.89) < 1.0 and abs(doc_a[0].rect.height - 595.28) < 1.0
            assert abs(doc_a[1].rect.width - 595.28) < 1.0 and abs(doc_a[1].rect.height - 841.89) < 1.0
            assert "WIDE_SLIDE_VECTOR" in doc_a[0].get_text()
            assert "TALL_RECEIPT_VECTOR" in doc_a[1].get_text()
        finally:
            doc_a.close()

        # 2) a4-portrait: both pages forced to portrait A4 (595x842)
        resp_port = client.post(
            "/api/pdf-tools",
            files=[("files", ("mixed.pdf", mixed, "application/pdf"))],
            data={"tool": "normalize_a4", "paper_size": "a4-portrait"},
        )
        assert resp_port.status_code == 202
        job_p = _wait_done(client, resp_port.json()["job"]["id"])
        assert job_p["status"] == "done", job_p
        doc_p = pymupdf.open(stream=client.get(f"/api/jobs/{job_p['id']}/download").content, filetype="pdf")
        try:
            for i in range(2):
                assert abs(doc_p[i].rect.width - 595.28) < 1.0
                assert abs(doc_p[i].rect.height - 841.89) < 1.0
        finally:
            doc_p.close()
