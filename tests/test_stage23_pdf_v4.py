"""Stage 23 PDF 工具箱 v4 實測：
1. merge 自動為每份合併檔案建立可點擊書籤目錄 (TOC)
2. encrypt 支援細緻權限控制（禁止列印 / 禁止複製文字）
3. compare_diff 雙份 PDF 逐頁文字差異對照報告 (.txt)
"""
from __future__ import annotations

import time

import pymupdf as fitz
from fastapi.testclient import TestClient


def _poll_job(client: TestClient, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.1)
    raise TimeoutError(f"任務 {job_id} 逾時")


def _make_text_pdf(pages_text: list[str]) -> bytes:
    doc = fitz.open()
    for txt in pages_text:
        p = doc.new_page(width=595, height=842)
        p.insert_textbox(fitz.Rect(50, 50, 545, 790), txt, fontsize=12, fontname="helv")
    out = doc.tobytes()
    doc.close()
    return out


def test_stage23_pdf_merge_toc_granular_encrypt_and_compare_diff():
    from app.main import app

    pdf_v1 = _make_text_pdf([
        "Contract Clause 1: Price is USD 1000\nContract Clause 2: Delivery in 10 days",
        "Page 2: Standard Terms Unchanged",
    ])
    pdf_v2 = _make_text_pdf([
        "Contract Clause 1: Price is USD 1200\nContract Clause 2: Delivery in 10 days\nContract Clause 3: Bonus Warranty",
        "Page 2: Standard Terms Unchanged",
    ])

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. merge 自動建立分檔書籤目錄 (TOC)
        r_merge = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("Chapter1_Contract.pdf", pdf_v1, "application/pdf")),
                ("files", ("Chapter2_Appendix.pdf", pdf_v2, "application/pdf")),
            ],
            data={"tool": "merge"},
        )
        assert r_merge.status_code == 202, r_merge.text
        j_merge = _poll_job(client, r_merge.json()["job"]["id"])
        assert j_merge["status"] == "done", j_merge
        dl_m = client.get(f"/api/jobs/{j_merge['id']}/download?burn=false")
        with fitz.open(stream=dl_m.content, filetype="pdf") as d:
            assert len(d) == 4
            toc = d.get_toc(simple=True)
            assert toc == [[1, "Chapter1_Contract", 1], [1, "Chapter2_Appendix", 3]]

        # 2. encrypt 停用列印與複製文字權限（驗證權限位元旗標）
        r_enc = client.post(
            "/api/pdf-tools",
            files=[("files", ("secret.pdf", pdf_v1, "application/pdf"))],
            data={
                "tool": "encrypt",
                "pdf_password": "MyUserPass99",
                "allow_print": "false",
                "allow_copy": "false",
            },
        )
        assert r_enc.status_code == 202
        j_enc = _poll_job(client, r_enc.json()["job"]["id"])
        assert j_enc["status"] == "done", j_enc
        assert "禁止列印" in (j_enc["note"] or "") and "禁止複製文字" in (j_enc["note"] or "")
        dl_e = client.get(f"/api/jobs/{j_enc['id']}/download?burn=false")
        with fitz.open(stream=dl_e.content, filetype="pdf") as d:
            assert bool(d.needs_pass) is True
            assert d.authenticate("MyUserPass99") > 0
            assert not (d.permissions & fitz.PDF_PERM_PRINT)
            assert not (d.permissions & fitz.PDF_PERM_COPY)

        # 3. compare_diff 雙份 PDF 逐頁文字差異報告
        r_diff = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("contract_v1.pdf", pdf_v1, "application/pdf")),
                ("files", ("contract_v2.pdf", pdf_v2, "application/pdf")),
            ],
            data={"tool": "compare_diff"},
        )
        assert r_diff.status_code == 202, r_diff.text
        j_diff = _poll_job(client, r_diff.json()["job"]["id"])
        assert j_diff["status"] == "done", j_diff
        assert j_diff["output_filename"].endswith("_diff_report.txt")
        dl_diff = client.get(f"/api/jobs/{j_diff['id']}/download?burn=false")
        report = dl_diff.content.decode("utf-8")
        assert "共 1 / 2 頁存在文字變動" in report
        assert "-Contract Clause 1: Price is USD 1000" in report
        assert "+Contract Clause 1: Price is USD 1200" in report
        assert "+Contract Clause 3: Bonus Warranty" in report
