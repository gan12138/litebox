"""Stage 60 HTTP 傳輸效能、智慧 GZip、健康檢查與防呆修復測試。"""
from __future__ import annotations

import io
import time

from fastapi.testclient import TestClient


def _make_sample_pdf_bytes() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "LiteBox Stage 60 Smart GZip & Health Check Test " * 40, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def test_head_and_get_health_no_store_and_degraded(monkeypatch):
    from app import main as main_mod

    with TestClient(main_mod.app) as client:
        # 1. HEAD /api/health 供 Uptime Kuma / Nginx / Docker 使用，回 200 且 no-store、無主體
        r_head = client.head("/api/health")
        assert r_head.status_code == 200
        assert r_head.headers.get("cache-control") == "no-store"
        assert r_head.content == b""

        # 2. GET /api/health 同樣帶 no-store
        r_get = client.get("/api/health")
        assert r_get.status_code == 200
        assert r_get.headers.get("cache-control") == "no-store"
        assert r_get.json()["status"] == "ok"

        # 3. Permissions-Policy 應開放同源螢幕錄影 display-capture=(self)
        pp = r_get.headers.get("permissions-policy") or ""
        assert "display-capture=(self)" in pp
        assert "microphone=(self)" in pp
        assert "camera=()" in pp

        # 4. /icon.svg 應具備 1 天公開快取
        r_icon = client.get("/icon.svg")
        assert r_icon.status_code == 200
        assert "max-age=86400" in (r_icon.headers.get("cache-control") or "")

        # 5. DB 異常時 HEAD 與 GET 皆應回 503 且 no-store
        monkeypatch.setattr(main_mod.db, "quick_check", lambda: False)
        r_head_bad = client.head("/api/health")
        assert r_head_bad.status_code == 503
        assert r_head_bad.headers.get("cache-control") == "no-store"
        r_get_bad = client.get("/api/health")
        assert r_get_bad.status_code == 503
        assert r_get_bad.headers.get("cache-control") == "no-store"


def test_smart_gzip_compresses_text_but_skips_binary_downloads():
    from app import main as main_mod

    pdf_bytes = _make_sample_pdf_bytes()

    with TestClient(main_mod.app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        # 1. 文字靜態資產仍啟用 GZip 節省頻寬
        r_js = client.get("/static/toolbox.js?v=25", headers={"Accept-Encoding": "gzip"})
        assert r_js.status_code == 200
        assert r_js.headers.get("content-encoding") == "gzip"

        # 2. 跑一個 PDF 工具並下載二進位 PDF，確認 SmartGZipMiddleware 不重複壓縮且保留 Content-Length
        r_sub = client.post(
            "/api/pdf-tools",
            files=[("files", ("s60.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
            data={"tool": "rotate", "rotate_angle": "90"},
        )
        assert r_sub.status_code == 202, r_sub.text
        job_id = r_sub.json()["job"]["id"]

        for _ in range(80):
            st = client.get(f"/api/jobs/{job_id}").json()["job"]
            if st["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert st["status"] == "done", st

        r_dl = client.get(f"/api/jobs/{job_id}/download", headers={"Accept-Encoding": "gzip"})
        assert r_dl.status_code == 200
        assert r_dl.headers.get("content-encoding") is None
        assert r_dl.headers.get("content-length") is not None
        assert int(r_dl.headers["content-length"]) == len(r_dl.content)
        assert r_dl.content.startswith(b"%PDF")

        # 3. 批次下載 ZIP 同樣應略過 GZip，省下 1C1G CPU 並保留 Content-Length
        r_batch = client.post(
            "/api/jobs/download-batch",
            json={"job_ids": [job_id], "delete_after": True},
            headers={"Accept-Encoding": "gzip"},
        )
        assert r_batch.status_code == 200
        assert r_batch.headers.get("content-encoding") is None
        assert r_batch.headers.get("content-length") is not None
        assert r_batch.content.startswith(b"PK")


def test_pdf_tools_and_inspect_reject_oversized_content_length_before_disk():
    from app import main as main_mod

    pdf_bytes = _make_sample_pdf_bytes()
    with TestClient(main_mod.app) as client:
        # 偽造極大 Content-Length 標頭（999 MB），應直接前置 413 拒收而非落地寫入
        huge_headers = {"Content-Length": str(999 * 1024 * 1024)}
        r1 = client.post(
            "/api/pdf-tools",
            files=[("files", ("big.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
            data={"tool": "rotate", "rotate_angle": "90"},
            headers=huge_headers,
        )
        assert r1.status_code == 413, r1.text
        assert "上限" in r1.json()["detail"]

        r2 = client.post(
            "/api/pdf-tools/inspect",
            files={"file": ("big.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
            headers=huge_headers,
        )
        assert r2.status_code == 413, r2.text
        assert "上限" in r2.json()["detail"]


def test_create_job_no_duplicate_memory_pressure_crash(monkeypatch):
    """回歸測試：確認移除 create_job 重複的 check_memory_pressure / _close_all 呼叫（避免第二次觸發時 NameError）。"""
    from app import main as main_mod

    calls = 0

    def _flaky_mem():
        nonlocal calls
        calls += 1
        # 若保留舊版重複呼叫，第二次會回 False 並呼叫不存在的 _close_all() 拋出 NameError
        if calls == 1:
            return True, ""
        return False, "記憶體不足"

    monkeypatch.setattr(main_mod, "check_memory_pressure", _flaky_mem)
    with TestClient(main_mod.app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        r = client.post(
            "/api/jobs",
            files={"file": ("note.txt", io.BytesIO(b"hello litebox"), "text/plain")},
            data={"target_format": "pdf"},
        )
        assert r.status_code == 202, r.text
        assert calls == 1
