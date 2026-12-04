"""Stage 17 PDF 工具箱 v3 實測：
1. nup（多頁合一 2合1 / 4合1 純向量講義縮印）
2. remove_blank（自動偵測並移除掃描件全白頁，且全白 PDF 友善攔截）
3. crop_margins（無損自動收緊四周過寬白邊 CropBox）
4. grayscale（彩色 PDF 轉清晰純灰階省墨列印版）
"""
from __future__ import annotations

import io
import time

import pymupdf as fitz
from fastapi.testclient import TestClient
from PIL import Image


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


def _make_4page_pdf_with_blank_and_margins() -> bytes:
    """建立 4 頁 PDF：第 1、3、4 頁含彩色區塊與居中文字（大留白），第 2 頁為全白空白頁。"""
    doc = fitz.open()
    for idx in range(4):
        page = doc.new_page(width=595, height=842)
        if idx == 1:
            continue  # 第 2 頁刻意留全白
        page.draw_rect(fitz.Rect(180, 220, 415, 340), color=(0.9, 0.1, 0.1), fill=(0.15, 0.45, 0.92))
        page.insert_text((200, 390), f"LiteBox PDF v3 Content Page {idx + 1}", fontsize=14, color=(0.1, 0.5, 0.1))
    out = doc.tobytes()
    doc.close()
    return out


def test_stage17_pdf_nup_remove_blank_crop_margins_and_grayscale():
    from app.main import app

    pdf_bytes = _make_4page_pdf_with_blank_and_margins()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. N-up 2合1（4 頁 -> 2 張 A4 橫向向量講義）
        r_nup = client.post(
            "/api/pdf-tools",
            files=[("files", ("slides.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "nup", "nup_layout": "2up"},
        )
        assert r_nup.status_code == 202, r_nup.text
        j_nup = _poll_job(client, r_nup.json()["job"]["id"])
        assert j_nup["status"] == "done", j_nup
        dl_nup = client.get(f"/api/jobs/{j_nup['id']}/download?burn=false")
        with fitz.open(stream=dl_nup.content, filetype="pdf") as d:
            assert len(d) == 2
            assert d[0].rect.width > d[0].rect.height  # A4 橫向
            assert "Page 1" in d[0].get_text("text")  # 向量文字完整保留

        # 2. 自動移除空白頁（4 頁 -> 3 頁，第 2 頁移除）
        r_rb = client.post(
            "/api/pdf-tools",
            files=[("files", ("scan.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "remove_blank"},
        )
        assert r_rb.status_code == 202
        j_rb = _poll_job(client, r_rb.json()["job"]["id"])
        assert j_rb["status"] == "done", j_rb
        assert "移除 1 張空白頁" in (j_rb["note"] or "")
        dl_rb = client.get(f"/api/jobs/{j_rb['id']}/download?burn=false")
        with fitz.open(stream=dl_rb.content, filetype="pdf") as d:
            assert len(d) == 3

        # 3. 無損自動裁切白邊（第 1 頁 CropBox 應顯著小於原 595x842）
        r_crop = client.post(
            "/api/pdf-tools",
            files=[("files", ("paper.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "crop_margins", "page_range": "1, 3"},
        )
        assert r_crop.status_code == 202
        j_crop = _poll_job(client, r_crop.json()["job"]["id"])
        assert j_crop["status"] == "done", j_crop
        dl_crop = client.get(f"/api/jobs/{j_crop['id']}/download?burn=false")
        with fitz.open(stream=dl_crop.content, filetype="pdf") as d:
            assert d[0].rect.width < 400 and d[0].rect.height < 320

        # 4. 灰階省墨列印版（確認輸出像素完全為灰階 R==G==B）
        r_gray = client.post(
            "/api/pdf-tools",
            files=[("files", ("color.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "grayscale", "page_range": "1", "image_dpi": "120"},
        )
        assert r_gray.status_code == 202
        j_gray = _poll_job(client, r_gray.json()["job"]["id"])
        assert j_gray["status"] == "done", j_gray
        dl_gray = client.get(f"/api/jobs/{j_gray['id']}/download?burn=false")
        with fitz.open(stream=dl_gray.content, filetype="pdf") as d:
            assert len(d) == 1
            pix = d[0].get_pixmap(alpha=False)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            # 取原亮藍方塊位置確認已轉為灰階 (R==G==B)
            px = im.getpixel((int(im.width * 0.5), int(im.height * 0.33)))
            assert abs(px[0] - px[1]) <= 2 and abs(px[1] - px[2]) <= 2, f"應為純灰階，實際 RGB={px}"
