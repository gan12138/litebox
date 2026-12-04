"""Stage 20 深度資安速率限制、審計日誌搜尋篩選、CLI 1C1G 健檢與真實資源基準測試。"""
from __future__ import annotations

import io
import time

from fastapi.testclient import TestClient
from PIL import Image


def _poll_job(client: TestClient, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.08)
    raise TimeoutError(f"任務 {job_id} 逾時")


def test_stage20_audit_search_rate_limits_and_zero_temp_leak():
    from app.main import app
    from app.runtime_config import db
    from app.storage import storage_manager
    from app.system_health import get_system_health

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 寫入特徵審計紀錄並測試關鍵字 q 與事件 action 篩選
        marker = f"stage20_audit_marker_{int(time.time())}"
        db.log_audit("@owner_admin", "custom_audit_evt", f"測試關鍵字 {marker}", "127.0.0.1")

        r_q = client.get(f"/api/admin/audit?q={marker}")
        assert r_q.status_code == 200
        logs_q = r_q.json()["logs"]
        assert len(logs_q) == 1 and marker in logs_q[0]["detail"]

        r_act = client.get("/api/admin/audit?action=custom_audit_evt")
        assert r_act.status_code == 200
        assert all(l["action"] == "custom_audit_evt" for l in r_act.json()["logs"])

        r_miss = client.get(f"/api/admin/audit?q={marker}&action=login_failed")
        assert r_miss.status_code == 200
        assert r_miss.json()["logs"] == []

        # 2. 驗證 /api/auth/change-password 速率限制防爆破舊密碼（第 11 次必須回 429）
        u_client = TestClient(app)
        uname = f"rluser_{int(time.time()) % 100000}"
        r_reg = u_client.post(
            "/api/auth/register",
            json={"username": uname, "password": "InitPassword123!"},
            headers={"x-forwarded-for": "198.51.100.88"},
        )
        assert r_reg.status_code == 201, r_reg.text

        statuses = []
        for _ in range(11):
            rc = u_client.post(
                "/api/auth/change-password",
                json={"current_password": "wrong_password", "new_password": "NewPassword456!"},
            )
            statuses.append(rc.status_code)
        assert statuses[:10].count(400) == 10
        assert statuses[10] == 429

        # 3. 實測 1C1G 圖片轉換延遲 + 清空暫存後零孤兒目錄殘留
        img_buf = io.BytesIO()
        Image.new("RGB", (640, 480), (45, 110, 215)).save(img_buf, format="PNG")
        t0 = time.perf_counter()
        r_job = client.post(
            "/api/jobs",
            files={"file": ("bench.png", img_buf.getvalue(), "image/png")},
            data={"action": "convert", "target_format": "webp", "preset": "balanced"},
        )
        assert r_job.status_code == 202
        j = _poll_job(client, r_job.json()["job"]["id"])
        elapsed = time.perf_counter() - t0
        assert j["status"] == "done" and elapsed < 5.0

        r_purge = client.post("/api/admin/storage/purge")
        assert r_purge.status_code == 200
        leftovers = [p for p in storage_manager.temp_dir.iterdir()] if storage_manager.temp_dir.is_dir() else []
        assert leftovers == [], f"清空暫存後不應殘留孤兒目錄：{leftovers}"

        # 4. 確認主行程始終零 ONNX/RapidOCR 載入，維持低待機記憶體不變量
        health = get_system_health()
        assert health["ocr_isolated"] is True
        assert health["process_rss_mb"] > 0


def test_stage20_cli_check_command(capsys):
    from app.cli import main as cli_main

    code = cli_main(["check"])
    assert code == 0
    captured = capsys.readouterr().out
    assert "1C1G 系統環境與健康自檢" in captured
    assert "OCR 記憶體隔離：已隔離" in captured
    assert "資料庫：" in captured
