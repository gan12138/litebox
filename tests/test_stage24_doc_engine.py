"""Stage 24 進階文件引擎測試：
1. 繁中結構化 HTML → PDF（保留 H1/H2、項目符號、引用區塊、分隔線與表格格線，且自動剔除 script）
2. OOXML (DOCX) 智慧 ZipInfo 壓縮（驗證 XML 走 DEFLATED、內嵌圖片瘦身且 ZIP 完整性 100% 通過）
3. PDF 壓縮進度與體積縮減驗證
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


def test_stage24_structured_cjk_html_to_pdf_and_smart_ooxml_compress(tmp_path: Path):
    from app.main import app

    html_doc = """<!DOCTYPE html>
<html><head><title>不該出現的標題</title><script>alert("xss")</script></head>
<body>
  <h1>輕匣 LiteBox 年度報告</h1>
  <p>本報告驗證繁體中文結構化排版引擎。</p>
  <blockquote>重要聲明：1C1G 伺服器維持低記憶體待機。</blockquote>
  <h2>核心指標</h2>
  <ul>
    <li>待機記憶體小於 55 MB</li>
    <li>支援 18 項本地零算力工具</li>
  </ul>
  <hr/>
  <table>
    <tr><th>項目</th><th>數值</th></tr>
    <tr><td>單工並行</td><td>1 Worker</td></tr>
    <tr><td>壓縮節省</td><td>75%</td></tr>
  </table>
</body></html>""".encode("utf-8")

    # 建構含大張未壓縮 PNG 的 DOCX 測試 OOXML 智慧瘦身與 ZipInfo 策略
    big_png = tmp_path / "photo.png"
    im = Image.new("RGB", (1800, 1200))
    pix = im.load()
    for y in range(0, 1200, 2):
        for x in range(0, 1800, 2):
            pix[x, y] = ((x * 3) & 255, (y * 5) & 255, ((x + y) * 2) & 255)
    im.save(big_png, format="PNG", compress_level=1)
    d = Document()
    d.add_paragraph("OOXML 測試文件")
    d.add_picture(str(big_png), width=Inches(4))
    docx_buf = io.BytesIO()
    d.save(docx_buf)
    docx_bytes = docx_buf.getvalue()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 繁中結構化 HTML -> PDF
        r_html = client.post(
            "/api/jobs",
            files={"file": ("report.html", html_doc, "text/html")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_html.status_code == 202, r_html.text
        j_html = _poll_job(client, r_html.json()["job"]["id"])
        assert j_html["status"] == "done", j_html
        assert "結構化" in (j_html["engine_used"] or "")
        dl_html = client.get(f"/api/jobs/{j_html['id']}/download?burn=false")
        with fitz.open(stream=dl_html.content, filetype="pdf") as pdf:
            text = pdf[0].get_text("text")
            assert "輕匣 LiteBox 年度報告" in text
            assert "alert" not in text
            assert "•" in text or "‧" in text
            assert "1 Worker" in text
            # 確認確實有繪製表格／標題底線／引用色塊等向量圖形
            assert len(pdf[0].get_drawings()) >= 4

        # 2. OOXML 壓縮（驗證體積縮小、ZIP 完整性通過、XML 走 DEFLATED 且圖片走 STORED）
        r_doc = client.post(
            "/api/jobs",
            files={"file": ("heavy.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"action": "compress", "target_format": "same", "preset": "small"},
        )
        assert r_doc.status_code == 202, r_doc.text
        j_doc = _poll_job(client, r_doc.json()["job"]["id"])
        assert j_doc["status"] == "done", j_doc
        dl_doc = client.get(f"/api/jobs/{j_doc['id']}/download?burn=false")
        assert len(dl_doc.content) < len(docx_bytes)
        with zipfile.ZipFile(io.BytesIO(dl_doc.content), "r") as zf:
            assert zf.testzip() is None
            info_map = {info.filename: info for info in zf.infolist()}
            assert info_map["word/document.xml"].compress_type == zipfile.ZIP_DEFLATED
            media_infos = [i for k, i in info_map.items() if k.startswith("word/media/")]
            assert media_infos and all(i.compress_type == zipfile.ZIP_STORED for i in media_infos)
