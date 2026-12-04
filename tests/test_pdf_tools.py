from __future__ import annotations

import io
import time
from pathlib import Path

import pillow_heif
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.converters.pdf_tools import parse_page_spec
from app.main import app
from app.queue_manager import job_queue

pillow_heif.register_heif_opener()


def _make_multipage_pdf(pages: int = 4, title_prefix: str = "Page") -> bytes:
    doc = fitz.open()
    doc.set_metadata({"author": "Secret Author", "creator": "LiteBox Test Suite", "title": "Confidential"})
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 100), f"{title_prefix} #{i + 1}", fontsize=20)
    data = doc.tobytes()
    doc.close()
    return data


def _submit_pdf_tool(client: TestClient, files: list[tuple[str, bytes]], data: dict, timeout: float = 30.0) -> dict:
    multipart = [("files", (name, content, "application/octet-stream")) for name, content in files]
    resp = client.post("/api/pdf-tools", files=multipart, data=data)
    assert resp.status_code == 202, f"提交失敗 ({resp.status_code}): {resp.text}"
    jid = resp.json()["job"]["id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{jid}")
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.08)
    pytest.fail(f"PDF 工具任務 {jid} 逾時")


@pytest.fixture(scope="module")
def admin_client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_parse_page_spec_expressions():
    assert parse_page_spec("", 4) == [0, 1, 2, 3]
    assert parse_page_spec("1-2, 4", 4) == [0, 1, 3]
    assert parse_page_spec("odd", 5) == [0, 2, 4]
    assert parse_page_spec("even", 5) == [1, 3]
    assert parse_page_spec("reverse", 3) == [2, 1, 0]
    assert parse_page_spec("!2, !4", 5) == [0, 2, 4]
    with pytest.raises(ValueError):
        parse_page_spec("1, !2", 4)
    with pytest.raises(ValueError):
        parse_page_spec("1-9", 4)


def test_pdf_toolkit_merge_split_rotate_watermark_crypto_strip_and_stitch(admin_client: TestClient):
    pdf_a = _make_multipage_pdf(2, "DocA")
    pdf_b = _make_multipage_pdf(3, "DocB")

    # 1. Merge 2 PDFs (2 + 3 = 5 pages)
    j_merge = _submit_pdf_tool(
        admin_client,
        [("a.pdf", pdf_a), ("b.pdf", pdf_b)],
        {"tool": "merge"},
    )
    assert j_merge["status"] == "done", j_merge
    merged_bytes = admin_client.get(f"{j_merge['download_url']}?delete_after=true").content
    with fitz.open(stream=merged_bytes, filetype="pdf") as d:
        assert len(d) == 5
        assert "DocA #1" in d[0].get_text()
        assert "DocB #3" in d[4].get_text()

    # 2. Split / delete pages (!2, !4 from 5 pages -> 3 pages: 1, 3, 5)
    j_split = _submit_pdf_tool(
        admin_client,
        [("merged.pdf", merged_bytes)],
        {"tool": "split", "page_range": "!2, !4"},
    )
    assert j_split["status"] == "done", j_split
    split_bytes = admin_client.get(f"{j_split['download_url']}?delete_after=true").content
    with fitz.open(stream=split_bytes, filetype="pdf") as d:
        assert len(d) == 3
        assert "DocA #1" in d[0].get_text()
        assert "DocB #1" in d[1].get_text()
        assert "DocB #3" in d[2].get_text()

    # 3. Rotate page 1 by 90 degrees
    j_rot = _submit_pdf_tool(
        admin_client,
        [("split.pdf", split_bytes)],
        {"tool": "rotate", "rotate_angle": "90", "page_range": "1"},
    )
    assert j_rot["status"] == "done", j_rot
    rot_bytes = admin_client.get(f"{j_rot['download_url']}?delete_after=true").content
    with fitz.open(stream=rot_bytes, filetype="pdf") as d:
        assert d[0].rotation == 90
        assert d[1].rotation == 0

    # 4. Traditional Chinese Watermark
    j_wm = _submit_pdf_tool(
        admin_client,
        [("split.pdf", split_bytes)],
        {"tool": "watermark", "watermark_text": "僅供核對使用", "watermark_opacity": "0.25"},
    )
    assert j_wm["status"] == "done", j_wm
    wm_bytes = admin_client.get(f"{j_wm['download_url']}?delete_after=true").content
    with fitz.open(stream=wm_bytes, filetype="pdf") as d:
        assert len(d) == 3
        assert "僅供核對使用" in d[0].get_text()

    # 5. AES-256 Encrypt + verify password wiped from memory + Decrypt
    j_enc = _submit_pdf_tool(
        admin_client,
        [("secret.pdf", pdf_a)],
        {"tool": "encrypt", "pdf_password": "MyPdfPass2026"},
    )
    assert j_enc["status"] == "done", j_enc
    stored = job_queue.get_job(j_enc["id"])
    assert stored is not None and "pdf_password" not in stored.options

    enc_bytes = admin_client.get(f"{j_enc['download_url']}?delete_after=true").content
    with fitz.open(stream=enc_bytes, filetype="pdf") as d:
        assert bool(d.needs_pass) is True
        assert d.authenticate("MyPdfPass2026")

    j_dec = _submit_pdf_tool(
        admin_client,
        [("secret_protected.pdf", enc_bytes)],
        {"tool": "decrypt", "pdf_password": "MyPdfPass2026"},
    )
    assert j_dec["status"] == "done", j_dec
    dec_bytes = admin_client.get(f"{j_dec['download_url']}?delete_after=true").content
    with fitz.open(stream=dec_bytes, filetype="pdf") as d:
        assert not d.needs_pass
        assert len(d) == 2

    # 6. Strip Metadata
    j_meta = _submit_pdf_tool(
        admin_client,
        [("with_meta.pdf", pdf_a)],
        {"tool": "strip_meta"},
    )
    assert j_meta["status"] == "done", j_meta
    clean_bytes = admin_client.get(f"{j_meta['download_url']}?delete_after=true").content
    with fitz.open(stream=clean_bytes, filetype="pdf") as d:
        md = d.metadata or {}
        assert not md.get("author")
        assert not md.get("title")

    # 7. PDF -> Stitched Long Image (2 pages -> vertical PNG)
    j_img = _submit_pdf_tool(
        admin_client,
        [("pages.pdf", pdf_a)],
        {"tool": "to_image", "image_format": "png", "image_dpi": "100"},
    )
    assert j_img["status"] == "done", j_img
    img_bytes = admin_client.get(f"{j_img['download_url']}?delete_after=true").content
    with Image.open(io.BytesIO(img_bytes)) as im:
        assert im.format == "PNG"
        assert im.height > im.width * 2  # 2 張直向 A4 拼接高度遠大於寬度

    # 8. Multiple Images (HEIC + PNG) -> Single PDF
    b1 = io.BytesIO()
    Image.new("RGB", (500, 300), (20, 100, 210)).save(b1, format="HEIF", quality=80)
    b2 = io.BytesIO()
    Image.new("RGB", (300, 500), (210, 80, 40)).save(b2, format="PNG")
    j_i2p = _submit_pdf_tool(
        admin_client,
        [("p1.heic", b1.getvalue()), ("p2.png", b2.getvalue())],
        {"tool": "images_to_pdf"},
    )
    assert j_i2p["status"] == "done", j_i2p
    bundle_bytes = admin_client.get(f"{j_i2p['download_url']}?delete_after=true").content
    with fitz.open(stream=bundle_bytes, filetype="pdf") as d:
        assert len(d) == 2
        assert d[0].rect.width > d[0].rect.height  # 第 1 張橫向自動選橫式 A4
        assert d[1].rect.height > d[1].rect.width  # 第 2 張直向自動選直式 A4
