"""Stage 73 管理端高權限操作完整審計日誌、OWASP CSV 公式注入防護與 litebox stats CLI 測試。"""
from __future__ import annotations

import json
import subprocess
import sys

from fastapi.testclient import TestClient


def test_admin_user_and_invite_mutations_all_write_audit_logs():
    from app import main as main_mod

    with TestClient(main_mod.app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 建立／更新／重設密碼／刪除會員，每一步都應留下審計軌跡
        r_u = client.post("/api/admin/users", json={"username": "audit_u73", "password": "StrongPass73!"})
        assert r_u.status_code == 201, r_u.text
        uid = r_u.json()["user"]["id"]

        assert client.patch(f"/api/admin/users/{uid}", json={"note": "vip"}).status_code == 200
        assert client.post(f"/api/admin/users/{uid}/reset-password", json={"new_password": "NewStrongPass73!"}).status_code == 200
        assert client.delete(f"/api/admin/users/{uid}").status_code == 200

        # 2. 建立／切換／刪除邀請碼，每一步也應留下審計軌跡
        r_inv = client.post("/api/admin/invites", json={"code": "AUDIT73CODE", "max_uses": 2})
        assert r_inv.status_code == 201, r_inv.text
        assert client.patch("/api/admin/invites/AUDIT73CODE", json={"is_active": False}).status_code == 200
        assert client.delete("/api/admin/invites/AUDIT73CODE").status_code == 200

        logs = client.get("/api/admin/audit?limit=40").json()["logs"]
        actions = {row["action"] for row in logs}
        expected = {
            "user_created",
            "user_updated",
            "user_password_reset",
            "user_deleted",
            "invite_created",
            "invite_toggled",
            "invite_deleted",
        }
        assert expected.issubset(actions), f"Missing audit actions: {expected - actions}"


def test_csv_safe_cell_blocks_leading_whitespace_formula_injection():
    from app.main import _csv_safe_cell

    assert _csv_safe_cell("=CMD|' /C calc'!A0").startswith("'")
    assert _csv_safe_cell("  =1+1").startswith("'")
    assert _csv_safe_cell("\n+SUM(A1:A2)").startswith("'")
    assert _csv_safe_cell("\t@evil").startswith("'")
    assert _csv_safe_cell("normal_actor") == "normal_actor"


def test_cli_stats_json_and_text_stay_lean():
    proc = subprocess.run(
        [sys.executable, "-m", "app.cli", "stats", "--days", "7", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["days"] == 7
    assert "users" in data
    assert "totals" in data
    assert len(data["trend"]) == 7

    proc_txt = subprocess.run(
        [sys.executable, "-m", "app.cli", "stats", "--days", "3"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_txt.returncode == 0
    assert "近 3 日" in proc_txt.stdout
