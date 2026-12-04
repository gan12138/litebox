from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.main import app


def _submit_and_wait(client: TestClient, filename: str, content: bytes, data: dict, headers: dict | None = None, timeout: float = 30.0) -> dict:
    resp = client.post(
        "/api/jobs",
        headers=headers or {},
        files={"file": (filename, content, "application/octet-stream")},
        data=data,
    )
    assert resp.status_code == 202, f"提交失敗 ({resp.status_code}): {resp.text}"
    jid = resp.json()["job"]["id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{jid}", headers=headers or {})
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.08)
    pytest.fail(f"任務 {jid} 等待逾時")


@pytest.fixture(scope="module")
def admin_client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_text_csv_html_conversions_and_pdf_text_extraction(admin_client: TestClient):
    # 1. TXT -> PDF -> TXT（繁體中文完整往返）
    txt_content = "輕匣 LiteBox v3.0 測試文件\n第二行內容：1C1G 低耗能純文字排版。\n".encode("utf-8")
    j_pdf = _submit_and_wait(admin_client, "readme_tw.txt", txt_content, {"action": "convert", "target_format": "pdf"})
    assert j_pdf["status"] == "done", j_pdf
    pdf_bytes = admin_client.get(f"{j_pdf['download_url']}?delete_after=true").content
    assert pdf_bytes[:5] == b"%PDF-"

    j_txt = _submit_and_wait(admin_client, "readme_tw.pdf", pdf_bytes, {"action": "convert", "target_format": "txt"})
    assert j_txt["status"] == "done", j_txt
    extracted = admin_client.get(f"{j_txt['download_url']}?delete_after=true").content.decode("utf-8")
    assert "LiteBox" in extracted

    # 2. CSV -> DOCX（建立原生 Word 表格）
    csv_bytes = "姓名,分類,狀態\n小明,照片,完成\n小華,影片,排隊\n".encode("utf-8")
    j_csv_docx = _submit_and_wait(admin_client, "report.csv", csv_bytes, {"action": "convert", "target_format": "docx"})
    assert j_csv_docx["status"] == "done", j_csv_docx
    docx_bytes = admin_client.get(f"{j_csv_docx['download_url']}?delete_after=true").content
    d = DocxDocument(io.BytesIO(docx_bytes))
    assert len(d.tables) == 1 and len(d.tables[0].rows) == 3
    assert d.tables[0].cell(1, 0).text.strip() == "小明"

    # 3. HTML -> TXT（應安全剝除 <script> 標籤）
    html_bytes = b"<!DOCTYPE html><html><body><h1>Title</h1><script>alert('xss')</script><p>Safe text</p></body></html>"
    j_html_txt = _submit_and_wait(admin_client, "page.html", html_bytes, {"action": "convert", "target_format": "txt"})
    assert j_html_txt["status"] == "done", j_html_txt
    html_out = admin_client.get(f"{j_html_txt['download_url']}?delete_after=true").content.decode("utf-8")
    assert "Title" in html_out and "Safe text" in html_out
    assert "alert" not in html_out


def test_image_auto_trim_and_doc_enhance(admin_client: TestClient):
    # 建立四周具厚白邊的測試圖（600x400，中央有效內容 200x120）
    im = Image.new("RGB", (600, 400), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((200, 140, 400, 260), fill=(40, 90, 160))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    j = _submit_and_wait(
        admin_client,
        "receipt_scan.png",
        png_bytes,
        {"action": "convert", "target_format": "jpg", "auto_trim": "true", "doc_enhance": "true"},
    )
    assert j["status"] == "done", j
    assert "去白邊" in (j["note"] or "")
    assert "掃描" in (j["note"] or "")
    dl = admin_client.get(f"{j['download_url']}?delete_after=true")
    assert dl.status_code == 200
    with Image.open(io.BytesIO(dl.content)) as out:
        # 裁切白邊後尺寸應遠小於原本 600x400
        assert out.width < 240 and out.height < 160


def test_zero_cpu_batch_zip_download_and_privacy_isolation(admin_client: TestClient):
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (20, 120, 220)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    j1 = _submit_and_wait(admin_client, "dup.png", png_bytes, {"action": "convert", "target_format": "jpg"})
    j2 = _submit_and_wait(admin_client, "dup.png", png_bytes, {"action": "convert", "target_format": "jpg"})
    assert j1["status"] == "done" and j2["status"] == "done"

    # 其他訪客嘗試打包管理員的 job_id 必須回 404（絕不可洩漏他人成品）
    guest = TestClient(app)
    r_priv = guest.post(
        "/api/jobs/download-batch",
        headers={"x-forwarded-for": "203.0.113.188"},
        json={"job_ids": [j1["id"], j2["id"]], "delete_after": False},
    )
    assert r_priv.status_code == 404

    # 擁有者批次打包下載（ZIP_STORED 免壓縮、自動處理重複檔名並閱後即焚）
    r_zip = admin_client.post(
        "/api/jobs/download-batch",
        json={"job_ids": [j1["id"], j2["id"]], "delete_after": True},
    )
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert "dup.jpg" in names and "dup (2).jpg" in names
        assert all(info.compress_type == zipfile.ZIP_STORED for info in zf.infolist())

    # 閱後即焚驗證
    assert admin_client.get(j1["download_url"]).status_code == 404
    assert admin_client.get(j2["download_url"]).status_code == 404


def test_failed_non_llm_job_auto_refunds_quota_and_audit_logs(admin_client: TestClient):
    # 1. 確保訪客有 2 次日配額
    assert admin_client.put("/api/admin/settings", json={"guest_enabled": True, "guest_daily_jobs": 2}).status_code == 200

    guest = TestClient(app)
    g_headers = {"x-forwarded-for": "203.0.113.199"}
    before_jobs = guest.get("/api/info", headers=g_headers).json()["usage"]["server_jobs"]

    # 上傳已損毀的偽 PNG（通過 PNG 魔術字開頭但實際解碼失敗）觸發處理失敗 -> 應自動退還配額
    corrupt_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    j_fail = _submit_and_wait(
        guest,
        "broken.png",
        corrupt_png,
        {"action": "convert", "target_format": "jpg"},
        headers=g_headers,
    )
    assert j_fail["status"] == "error"
    after_jobs = guest.get("/api/info", headers=g_headers).json()["usage"]["server_jobs"]
    assert after_jobs == before_jobs, f"失敗的非 LLM 任務應自動退還配額：{before_jobs} vs {after_jobs}"

    # 2. 驗證安全與管理審計日誌紀錄與權限保護
    assert guest.get("/api/admin/audit", headers=g_headers).status_code == 403
    bad_login = TestClient(app).post(
        "/api/auth/login",
        headers={"x-forwarded-for": "203.0.113.201"},
        json={"username": "nonexistent_intruder", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    audit = admin_client.get("/api/admin/audit?limit=30")
    assert audit.status_code == 200
    logs = audit.json()["logs"]
    actions = {item["action"] for item in logs}
    assert "settings_updated" in actions
    assert "login_failed" in actions

    # 還原訪客日配額
    admin_client.put("/api/admin/settings", json={"guest_daily_jobs": 3})
