"""Stage 14 企業級 1C1G 韌性與運維測試：
1. GZipMiddleware 出站壓縮驗證（大幅節省 VPS 頻寬）
2. 智慧靜態長效快取與敏感路由 no-store 標頭
3. 主動 OOM 記憶體壓力守衛（記憶體達臨界水位回 503 而非被 OOM Killer 強殺）
4. SQLite WAL 線上原子熱備份（僅限管理員、下載後可被 sqlite3 正常讀取）
5. 系統設定 JSON 匯出（不洩漏原始金鑰）與一鍵還原預設值（保留加密金鑰）
6. 近 7 日用量趨勢 API
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient


def test_stage14_gzip_cache_headers_and_oom_memory_guard(monkeypatch):
    from app import main as main_mod
    from app import system_health

    with TestClient(main_mod.app) as client:
        # 1. 版本化靜態資源 immutable 長效快取 + GZip 壓縮
        r_js = client.get("/static/app.js?v=15", headers={"Accept-Encoding": "gzip"})
        assert r_js.status_code == 200
        assert "immutable" in (r_js.headers.get("cache-control") or "")
        assert "max-age=31536000" in (r_js.headers.get("cache-control") or "")
        assert r_js.headers.get("content-encoding") == "gzip"

        # 2. 根頁面與 Service Worker 使用 no-cache 確保更新不卡舊版
        r_root = client.get("/")
        assert r_root.status_code == 200
        assert "no-cache" in (r_root.headers.get("cache-control") or "")
        assert re.search(r"/static/theme\.js\?v=\d+", r_root.text)

        # 3. 模擬 1C1G 容器記憶體達 97%（僅剩 25 MB），驗證主動 OOM 守衛回 503
        monkeypatch.setattr(
            system_health,
            "get_system_health",
            lambda: {
                "process_rss_mb": 420.0,
                "memory_used_mb": 825.0,
                "memory_limit_mb": 850.0,
                "memory_pct": 97.1,
                "memory_source": "cgroup",
            },
        )
        r_oom = client.post(
            "/api/jobs",
            files={"file": ("tiny.txt", b"hello litebox", "text/plain")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_oom.status_code == 503, r_oom.text
        assert "記憶體水位偏高" in r_oom.json()["detail"]

        r_oom_pdf = client.post(
            "/api/pdf-tools",
            files=[("files", ("doc.pdf", b"%PDF-1.4\n%%EOF", "application/pdf"))],
            data={"tool": "strip_meta"},
        )
        assert r_oom_pdf.status_code == 503, r_oom_pdf.text


def test_stage14_admin_db_backup_settings_export_reset_and_trend(tmp_path: Path):
    from app.main import app

    # 非管理員不可存取熱備份、匯出與趨勢
    anon = TestClient(app)
    assert anon.get("/api/admin/db/backup").status_code in (401, 403)
    assert anon.get("/api/admin/settings/export").status_code in (401, 403)
    assert anon.get("/api/admin/usage/trend").status_code in (401, 403)

    with TestClient(app) as client:
        r_login = client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"})
        assert r_login.status_code == 200

        # 確認 /api/admin/* 強制帶 no-store
        r_ov = client.get("/api/admin/overview")
        assert r_ov.status_code == 200
        assert "no-store" in (r_ov.headers.get("cache-control") or "")

        # 1. 線上原子 SQLite 熱備份
        r_bak = client.get("/api/admin/db/backup")
        assert r_bak.status_code == 200
        assert r_bak.content[:16] == b"SQLite format 3\x00"
        assert "attachment" in (r_bak.headers.get("content-disposition") or "")
        bak_file = tmp_path / "restored.db"
        bak_file.write_bytes(r_bak.content)
        conn = sqlite3.connect(str(bak_file))
        try:
            users = conn.execute("SELECT username, role FROM users WHERE role = 'admin'").fetchall()
            assert any(u[0] == "owner_admin" for u in users)
        finally:
            conn.close()

        # 2. 修改公告與加密金鑰，驗證匯出絕不外洩明文金鑰
        r_put = client.put(
            "/api/admin/settings",
            json={
                "site_announcement": "Stage 14 維護測試公告",
                "llm_api_key": "sk-stage14-super-secret-value-9999",
            },
        )
        assert r_put.status_code == 200

        r_exp = client.get("/api/admin/settings/export")
        assert r_exp.status_code == 200
        assert "sk-stage14-super-secret-value-9999" not in r_exp.text
        exp_json = r_exp.json()
        assert exp_json["settings"]["site_announcement"] == "Stage 14 維護測試公告"
        assert exp_json["settings"]["has_llm_api_key"] is True

        # 3. 還原預設值（保留加密金鑰）
        r_rst = client.post("/api/admin/settings/reset-defaults?keep_llm_key=true")
        assert r_rst.status_code == 200
        rst_cfg = r_rst.json()["settings"]
        assert rst_cfg["site_announcement"] == ""
        assert rst_cfg["has_llm_api_key"] is True

        # 清理測試用金鑰還原乾淨狀態
        client.put("/api/admin/settings", json={"clear_llm_api_key": True})

        # 4. 近 7 日用量趨勢
        r_tr = client.get("/api/admin/usage/trend?days=7")
        assert r_tr.status_code == 200
        tr = r_tr.json()
        assert tr["days"] == 7
        assert len(tr["trend"]) == 7
        assert all("day" in item and "server_jobs" in item for item in tr["trend"])
