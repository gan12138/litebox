"""Stage 147: 管理後台脫敏診斷端點（重型模組遙測、100 項工具統計、無 TOCTOU 競態與零洩密）測試。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_admin_diagnostics_reports_zero_heavy_modules_and_100_tools_in_fresh_process(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["DB_PATH"] = str(tmp_path / "diag.db")
    env["TEMP_DIR"] = str(tmp_path / "tmp")
    env["ADMIN_ENABLED"] = "true"
    env["ADMIN_USERNAME"] = "owner"
    env["ADMIN_PASSWORD"] = "StrongDiagPass123!"
    env["LLM_API_KEY"] = "sk-super-secret-must-never-appear"

    code = """
import json
from fastapi.testclient import TestClient
from app.main import app

with TestClient(app) as client:
    r_login = client.post("/api/auth/login", json={"username": "owner", "password": "StrongDiagPass123!", "admin_only": True})
    assert r_login.status_code == 200, r_login.text
    r_diag = client.get("/api/admin/diagnostics")
    assert r_diag.status_code == 200, r_diag.text
    raw_txt = r_diag.text
    assert "sk-super-secret-must-never-appear" not in raw_txt
    assert "StrongDiagPass123!" not in raw_txt
    print(json.dumps(r_diag.json(), ensure_ascii=False))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert proc.returncode == 0, f"診斷子行程失敗:\n{proc.stderr}"
    data = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
    assert data["app_version"] == "3.5.0"
    assert data["db"]["ok"] is True
    assert data["heavy_modules_loaded"] == []
    assert data["tools_summary"] == {
        "pdf_swiss_army": 40,
        "client_zero_vps_toolbox": 60,
        "total_specialized_tools": 100,
    }
