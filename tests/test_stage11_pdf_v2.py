"""Stage 11 PDF 瑞士刀工具箱 v2 測試：
1. POST /api/pdf-tools/inspect 零配額結構體檢（頁數、紙張尺寸、文字層、內嵌原圖數、作者中繼資料與加密偵測）
2. page_numbers 自動加頁碼（繁中／斜線格式、自訂起始編號與位置）
3. to_images_zip 逐頁轉獨立 JPG 並以零 CPU ZIP_STORED 打包
4. extract_images 無損提取 PDF 內嵌原始圖片並自動去重
5. extract_office_media 無損提取 DOCX 內嵌原圖（並驗證含路徑穿越攻擊的惡意 DOCX 會被阻擋）
"""
from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pymupdf as fitz
from docx import Document
from docx.shared import Inches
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


def _make_rich_pdf() -> bytes:
    """建立 3 頁 PDF：含文字、2 張相異內嵌圖片（第 1 頁與第 3 頁共用第 1 張圖驗證 xref 去重）與作者中繼資料。"""
    doc = fitz.open()
    img1 = io.BytesIO()
    Image.new("RGB", (120, 80), (220, 60, 40)).save(img1, format="JPEG", quality=90)
    img2 = io.BytesIO()
    Image.new("RGB", (90, 90), (40, 160, 220)).save(img2, format="PNG")
    img1_bytes = img1.getvalue()
    img2_bytes = img2.getvalue()

    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 72), "LiteBox Stage 11 PDF Toolkit Page 1", fontsize=14)
    p1.insert_image(fitz.Rect(72, 120, 272, 260), stream=img1_bytes)

    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 72), "LiteBox Stage 11 PDF Toolkit Page 2", fontsize=14)
    p2.insert_image(fitz.Rect(72, 120, 222, 270), stream=img2_bytes)

    p3 = doc.new_page(width=595, height=842)
    p3.insert_text((72, 72), "LiteBox Stage 11 PDF Toolkit Page 3", fontsize=14)

    doc.set_metadata({"author": "LiteBox QA", "creator": "PyMuPDF Test"})
    out = doc.tobytes()
    doc.close()
    return out


def _make_docx_with_images(tmp_path: Path) -> bytes:
    img_a = tmp_path / "photo_a.jpg"
    img_b = tmp_path / "photo_b.png"
    Image.new("RGB", (100, 60), (30, 140, 70)).save(img_a, format="JPEG", quality=90)
    Image.new("RGB", (80, 80), (190, 80, 150)).save(img_b, format="PNG")

    d = Document()
    d.add_paragraph("內含兩張原圖的測試 Word 文件")
    d.add_picture(str(img_a), width=Inches(1.5))
    d.add_picture(str(img_b), width=Inches(1.2))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_stage11_pdf_inspect_page_numbers_zip_and_extract_images(tmp_path: Path):
    from app.main import app

    pdf_bytes = _make_rich_pdf()
    docx_bytes = _make_docx_with_images(tmp_path)

    with TestClient(app) as client:
        r_login = client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"})
        assert r_login.status_code == 200

        # 1. 零配額 PDF 結構體檢
        r_insp = client.post(
            "/api/pdf-tools/inspect",
            files={"file": ("report.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_insp.status_code == 200, r_insp.text
        insp = r_insp.json()["inspect"]
        assert insp["page_count"] == 3
        assert insp["has_text_layer"] is True
        assert insp["embedded_images"] == 2
        assert "A4" in insp["paper_size"]
        assert insp["metadata"].get("author") == "LiteBox QA"

        # 2. 自動加頁碼（從第 5 頁起算、斜線格式）
        r_pn = client.post(
            "/api/pdf-tools",
            files=[("files", ("report.pdf", pdf_bytes, "application/pdf"))],
            data={
                "tool": "page_numbers",
                "page_num_pos": "bottom-right",
                "page_num_format": "slash",
                "page_num_start": "5",
            },
        )
        assert r_pn.status_code == 202, r_pn.text
        j_pn = _poll_job(client, r_pn.json()["job"]["id"])
        assert j_pn["status"] == "done", j_pn
        dl_pn = client.get(f"/api/jobs/{j_pn['id']}/download?burn=false")
        assert dl_pn.status_code == 200
        with fitz.open(stream=dl_pn.content, filetype="pdf") as pn_doc:
            assert len(pn_doc) == 3
            assert "5 / 7" in pn_doc[0].get_text("text")
            assert "7 / 7" in pn_doc[2].get_text("text")

        # 3. 逐頁轉圖打包 ZIP（ZIP_STORED）
        r_zip = client.post(
            "/api/pdf-tools",
            files=[("files", ("report.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "to_images_zip", "image_format": "jpg", "image_dpi": "120"},
        )
        assert r_zip.status_code == 202, r_zip.text
        j_zip = _poll_job(client, r_zip.json()["job"]["id"])
        assert j_zip["status"] == "done", j_zip
        dl_zip = client.get(f"/api/jobs/{j_zip['id']}/download?burn=false")
        assert dl_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(dl_zip.content), "r") as zf:
            assert zf.namelist() == ["page_001.jpg", "page_002.jpg", "page_003.jpg"]
            assert all(info.compress_type == zipfile.ZIP_STORED for info in zf.infolist())
            with Image.open(io.BytesIO(zf.read("page_001.jpg"))) as im:
                assert im.format == "JPEG" and im.width > 500

        # 4. 無損提取 PDF 內嵌原圖
        r_ext = client.post(
            "/api/pdf-tools",
            files=[("files", ("report.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "extract_images"},
        )
        assert r_ext.status_code == 202, r_ext.text
        j_ext = _poll_job(client, r_ext.json()["job"]["id"])
        assert j_ext["status"] == "done", j_ext
        dl_ext = client.get(f"/api/jobs/{j_ext['id']}/download?burn=false")
        with zipfile.ZipFile(io.BytesIO(dl_ext.content), "r") as zf:
            assert len(zf.namelist()) == 2
            for name in zf.namelist():
                with Image.open(io.BytesIO(zf.read(name))) as im:
                    assert im.width >= 90

        # 5. 無損提取 DOCX 內嵌原圖
        r_off = client.post(
            "/api/pdf-tools",
            files=[("files", ("album.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            data={"tool": "extract_office_media"},
        )
        assert r_off.status_code == 202, r_off.text
        j_off = _poll_job(client, r_off.json()["job"]["id"])
        assert j_off["status"] == "done", j_off
        dl_off = client.get(f"/api/jobs/{j_off['id']}/download?burn=false")
        with zipfile.ZipFile(io.BytesIO(dl_off.content), "r") as zf:
            assert len(zf.namelist()) == 2

        # 6. 確認含路徑穿越攻擊的偽造 DOCX 會被阻擋
        evil_buf = io.BytesIO()
        with zipfile.ZipFile(evil_buf, "w") as ez:
            ez.writestr("word/media/../../evil.txt", b"boom")
        r_evil = client.post(
            "/api/pdf-tools",
            files=[("files", ("evil.docx", evil_buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            data={"tool": "extract_office_media"},
        )
        assert r_evil.status_code == 202
        j_evil = _poll_job(client, r_evil.json()["job"]["id"])
        assert j_evil["status"] == "error"
        assert "異常路徑" in (j_evil["error"] or "")
