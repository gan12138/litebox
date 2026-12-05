"""Stage 127: 統一反代 HSTS、管理端停用／刪除帳號即時清暫存與工作階段失效、受控備份檔清理與查詢長度守衛。"""

from __future__ import annotations

import io
import time

from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.main import app
from app.storage import storage_manager


def _make_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (29, 78, 216)).save(buf, format="PNG")
    return buf.getvalue()


def _wait_job(client: TestClient, job_id: str, timeout_s: float = 10.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.04)
    raise AssertionError(f"Job {job_id} timed out")


def test_hsts_header_honors_rfc7239_forwarded_and_x_forwarded_scheme():
    """受信任本機測試客戶端夾帶 RFC 7239 Forwarded: proto=https 或 X-Forwarded-Scheme: https 必須回傳 HSTS。"""
    with TestClient(app) as client:
        r1 = client.get("/api/health", headers={"Forwarded": "for=198.51.100.2;proto=https;host=box.example.com"})
        assert r1.status_code == 200
        assert "max-age=31536000" in r1.headers.get("strict-transport-security", "")

        r2 = client.get("/api/health", headers={"X-Forwarded-Scheme": "https"})
        assert r2.status_code == 200
        assert "max-age=31536000" in r2.headers.get("strict-transport-security", "")

        r3 = client.get("/api/health")
        assert r3.status_code == 200
        assert "strict-transport-security" not in {k.lower() for k in r3.headers.keys()}


def test_admin_disable_reset_delete_purges_temp_files_and_invalidates_session():
    """管理端停用／重設密碼／刪除會員時，舊 Cookie 必須即時失效且該會員暫存檔立即清空。"""
    with TestClient(app) as client:
        r_adm = client.post(
            "/api/auth/login",
            json={
                "username": settings.admin_username,
                "password": settings.admin_password,
                "admin_only": True,
            },
        )
        assert r_adm.status_code == 200, r_adm.text
        adm_cookies = dict(client.cookies)

        uname = f"s127_u_{int(time.time() * 1000) % 1000000}"
        r_new = client.post(
            "/api/admin/users",
            json={"username": uname, "password": "InitPass123!"},
        )
        assert r_new.status_code == 201, r_new.text
        uid = r_new.json()["user"]["id"]

        try:
            # 1. 會員登入並建立一筆完成任務（產生暫存目錄）
            client.cookies.clear()
            r_login = client.post("/api/auth/login", json={"username": uname, "password": "InitPass123!"})
            assert r_login.status_code == 200, r_login.text
            user_cookies_v1 = dict(client.cookies)

            r_job = client.post(
                "/api/jobs",
                files={"file": ("sample.png", _make_png(), "image/png")},
                data={"action": "convert", "target_format": "jpg", "preset": "balanced"},
            )
            assert r_job.status_code == 202, r_job.text
            jid1 = r_job.json()["job"]["id"]
            j1 = _wait_job(client, jid1)
            assert j1["status"] == "done"
            assert (storage_manager.temp_dir / jid1).is_dir()

            # 2. 管理員停用該會員 → 暫存檔立即清除、舊 Cookie 立即降回未登入
            client.cookies.clear()
            client.cookies.update(adm_cookies)
            r_dis = client.patch(f"/api/admin/users/{uid}", json={"is_active": False})
            assert r_dis.status_code == 200, r_dis.text
            assert not (storage_manager.temp_dir / jid1).exists()

            client.cookies.clear()
            client.cookies.update(user_cookies_v1)
            r_me = client.get("/api/auth/status")
            assert r_me.status_code == 200
            assert r_me.json()["authenticated"] is False

            # 3. 管理員重新啟用並重設密碼 → 舊 Cookie 仍因 session_version 遞增而永久失效
            client.cookies.clear()
            client.cookies.update(adm_cookies)
            assert client.patch(f"/api/admin/users/{uid}", json={"is_active": True}).status_code == 200
            r_rst = client.post(f"/api/admin/users/{uid}/reset-password", json={"new_password": "NewPass456!"})
            assert r_rst.status_code == 200, r_rst.text

            client.cookies.clear()
            client.cookies.update(user_cookies_v1)
            assert client.get("/api/auth/status").json()["authenticated"] is False

            # 新密碼可正常登入並建一筆任務
            r_login2 = client.post("/api/auth/login", json={"username": uname, "password": "NewPass456!"})
            assert r_login2.status_code == 200, r_login2.text
            r_job2 = client.post(
                "/api/jobs",
                files={"file": ("sample2.png", _make_png(), "image/png")},
                data={"action": "convert", "target_format": "webp", "preset": "balanced"},
            )
            assert r_job2.status_code == 202, r_job2.text
            jid2 = r_job2.json()["job"]["id"]
            assert _wait_job(client, jid2)["status"] == "done"
            assert (storage_manager.temp_dir / jid2).is_dir()

            # 4. 管理員刪除該會員 → 第二筆暫存目錄也立即刪除
            client.cookies.clear()
            client.cookies.update(adm_cookies)
            r_del = client.delete(f"/api/admin/users/{uid}")
            assert r_del.status_code == 200, r_del.text
            assert not (storage_manager.temp_dir / jid2).exists()
        finally:
            client.cookies.clear()
            client.cookies.update(adm_cookies)
            client.delete(f"/api/admin/users/{uid}")


def test_admin_db_backup_contained_and_cleaned_and_query_bounds():
    """管理端 SQLite 熱備份下載回傳合法 SQLite 檔、下載完立即清除受控暫存檔，且管理端查詢參數有長度上限。"""
    with TestClient(app) as client:
        r_adm = client.post(
            "/api/auth/login",
            json={
                "username": settings.admin_username,
                "password": settings.admin_password,
                "admin_only": True,
            },
        )
        assert r_adm.status_code == 200, r_adm.text

        r_bak = client.get("/api/admin/db/backup")
        assert r_bak.status_code == 200
        assert r_bak.content.startswith(b"SQLite format 3\x00")
        assert "no-store" in r_bak.headers.get("cache-control", "")
        # 下載完畢後受控暫存區不得殘留 _db_backup_*.db
        leftovers = list(storage_manager.temp_dir.glob("_db_backup_*.db"))
        assert leftovers == []

        # 查詢字串超過上限（80 字元）回 422
        assert client.get("/api/admin/users", params={"search": "a" * 95}).status_code == 422
        assert client.get("/api/admin/audit/export", params={"q": "x" * 95}).status_code == 422
        assert client.get("/api/admin/audit/export", params={"action": "y" * 80}).status_code == 422
