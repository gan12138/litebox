"""Stage 33 跨使用者隱私隔離全端點稽核、批次打包磁碟容量保護與工具篩選完整性測試。"""
from __future__ import annotations

import io
import time
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color).save(buf, format="PNG")
    return buf.getvalue()


def test_stage33_cross_user_privacy_isolation_all_job_endpoints():
    """永久隱私守衛：驗證會員 B 與訪客對會員 A 的所有任務端點（查詢/下載/批次打包/取消/刪除/共用佇列）皆完全隔離。"""
    from app.main import app
    from app.runtime_config import db

    ts = int(time.time() * 1000) % 1_000_000
    ua, ub = f"priv_a_{ts}", f"priv_b_{ts}"
    db.create_user(ua, "SecretPassA1!", role="user")
    db.create_user(ub, "SecretPassB1!", role="user")

    with TestClient(app) as client_a:
        client_b = TestClient(app)
        client_guest = TestClient(app)
        assert client_a.post("/api/auth/login", json={"username": ua, "password": "SecretPassA1!"}).status_code == 200
        assert client_b.post("/api/auth/login", json={"username": ub, "password": "SecretPassB1!"}).status_code == 200

        # A 上傳機密檔案
        ra = client_a.post(
            "/api/jobs",
            files={"file": ("top_secret_salary.png", _png_bytes((10, 20, 30)), "image/png")},
            data={"action": "convert", "target_format": "webp"},
        )
        assert ra.status_code == 202, ra.text
        jid_a = ra.json()["job"]["id"]

        # B 也上傳自己的檔案
        rb = client_b.post(
            "/api/jobs",
            files={"file": ("b_own_file.png", _png_bytes((200, 100, 50)), "image/png")},
            data={"action": "convert", "target_format": "webp"},
        )
        assert rb.status_code == 202, rb.text
        jid_b = rb.json()["job"]["id"]

        # 等待兩筆完成
        deadline = time.time() + 15.0
        while time.time() < deadline:
            sa = client_a.get(f"/api/jobs/{jid_a}").json()["job"]["status"]
            sb = client_b.get(f"/api/jobs/{jid_b}").json()["job"]["status"]
            if sa == "done" and sb == "done":
                break
            time.sleep(0.1)
        assert sa == "done" and sb == "done"

        # 1. 跨使用者存取 A 的單筆端點一律 404（絕不回 200/403 暴露存在性）
        for intruder in (client_b, client_guest):
            assert intruder.get(f"/api/jobs/{jid_a}").status_code == 404
            assert intruder.get(f"/api/jobs/{jid_a}/download").status_code == 404
            assert intruder.post(f"/api/jobs/{jid_a}/cancel").status_code == 404
            assert intruder.delete(f"/api/jobs/{jid_a}").status_code == 404
            assert intruder.post("/api/jobs/download-batch", json={"job_ids": [jid_a]}).status_code == 404

        # 2. 混合夾帶攻擊：B 嘗試在批次打包中夾帶 A 的 job_id → 只能拿到 B 自己的 1 個檔案，絕不混入 A 的檔
        r_mix = client_b.post("/api/jobs/download-batch", json={"job_ids": [jid_b, jid_a]})
        assert r_mix.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_mix.content), "r") as zf:
            names = zf.namelist()
            assert len(names) == 1
            assert "b_own_file" in names[0]
            assert "top_secret" not in " ".join(names)

        # 3. 公開狀態與共用佇列絕不洩漏 A 的檔名或帳號
        for intruder in (client_b, client_guest):
            q_text = intruder.get("/api/queue/shared").text
            assert "top_secret_salary" not in q_text
            assert jid_a not in q_text
            assert ua not in q_text


def test_stage33_batch_download_enforces_disk_capacity_guard():
    """驗證 POST /api/jobs/download-batch 寫入暫存 ZIP 前必須檢查 1C1G 磁碟容量閘道，不足時回傳 507。"""
    from app.main import app, storage_manager
    from app.storage import StorageFullError

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        r = client.post(
            "/api/jobs",
            files={"file": ("disk_test.png", _png_bytes((80, 90, 100)), "image/png")},
            data={"action": "convert", "target_format": "webp"},
        )
        assert r.status_code == 202
        jid = r.json()["job"]["id"]
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if client.get(f"/api/jobs/{jid}").json()["job"]["status"] == "done":
                break
            time.sleep(0.1)

        with patch.object(storage_manager, "check_capacity", side_effect=StorageFullError("暫存空間不足")):
            resp = client.post("/api/jobs/download-batch", json={"job_ids": [jid]})
            assert resp.status_code == 507
            assert "暫存空間不足" in resp.json()["detail"]
