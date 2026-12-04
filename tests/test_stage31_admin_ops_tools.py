"""Stage 31 管理後台營運神器（SQLite VACUUM 壓實、審計日誌防公式注入 CSV 匯出、脫敏系統診斷報告）測試。"""
from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient


def test_stage31_admin_db_optimize_audit_csv_and_diagnostics():
    from app.main import app
    from app.runtime_config import db

    # 刻意寫入一筆開頭含 '=' 公式注入風險的審計紀錄，驗證匯出 CSV 自動加單引號中和
    db.log_audit("@tester", "formula_probe", "=CMD|' /C calc'!A0", "127.0.0.1")

    with TestClient(app) as client:
        # 1. 未登入訪客一律遭拒
        assert client.post("/api/admin/db/optimize").status_code == 403
        assert client.get("/api/admin/audit/export").status_code == 403
        assert client.get("/api/admin/diagnostics").status_code == 403

        # 2. 登入管理員
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 3. 壓實最佳化 SQLite 並確認 PRAGMA quick_check 通過
        r_opt = client.post("/api/admin/db/optimize")
        assert r_opt.status_code == 200, r_opt.text
        opt = r_opt.json()
        assert opt["ok"] is True
        assert opt["quick_check_ok"] is True
        assert opt["after_bytes"] > 0

        # 4. 匯出審計日誌 CSV（含 UTF-8 BOM、no-store 與公式注入中和）
        r_csv = client.get("/api/admin/audit/export", params={"action": "formula_probe"})
        assert r_csv.status_code == 200
        assert "no-store" in (r_csv.headers.get("cache-control") or "")
        assert r_csv.content.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(r_csv.content.decode("utf-8-sig"))))
        assert rows[0][0] == "ID"
        assert len(rows) >= 2
        assert rows[1][2] == "'@tester"  # 開頭 '@' 也應被中和
        assert rows[1][4].startswith("'=")  # 開頭 '=' 公式注入被安全中和

        # 5. 脫敏系統診斷包：包含關鍵健康指標且絕不洩漏任何密碼或金鑰明文
        r_diag = client.get("/api/admin/diagnostics")
        assert r_diag.status_code == 200, r_diag.text
        assert "no-store" in (r_diag.headers.get("cache-control") or "")
        diag = r_diag.json()
        assert diag["db"]["ok"] is True
        assert diag["system_health"]["ocr_isolated"] is True
        assert "engines" in diag and "storage" in diag and "counts" in diag
        raw_text = r_diag.text
        assert "OwnerSecret123!" not in raw_text
        assert "password_hash" not in raw_text
