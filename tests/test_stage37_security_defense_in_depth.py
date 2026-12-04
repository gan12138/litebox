"""Stage 37 縱深安全防護（CSRF Origin:null／Sec-Fetch-Site／Referer、COOP/CORP/HSTS 與 SQLite 0600 權限）測試。"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from fastapi.testclient import TestClient


def test_stage37_csrf_defense_in_depth_and_security_headers():
    from app.main import app

    with TestClient(app) as client:
        # 1. Origin: null（沙箱 iframe CSRF）必遭 403 攔截且附 X-Request-ID
        r_null = client.post("/api/storage/purge", headers={"Origin": "null"})
        assert r_null.status_code == 403
        assert r_null.headers.get("x-request-id")

        # 2. Sec-Fetch-Site: cross-site 必遭 403 攔截
        r_sfs = client.post("/api/storage/purge", headers={"Sec-Fetch-Site": "cross-site"})
        assert r_sfs.status_code == 403

        # 3. 無 Origin 但帶跨站 Referer 必遭 403 攔截
        r_ref = client.post("/api/storage/purge", headers={"Referer": "https://evil.example/attack"})
        assert r_ref.status_code == 403

        # 4. 同源請求應正常放行並攜帶 COOP / CORP 隔離標頭
        r_ok = client.post(
            "/api/storage/purge",
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        )
        assert r_ok.status_code == 200
        assert r_ok.headers.get("cross-origin-opener-policy") == "same-origin"
        assert r_ok.headers.get("cross-origin-resource-policy") == "same-origin"
        assert "strict-transport-security" not in r_ok.headers  # HTTP 明文下不亂發 HSTS

        # 5. 受信任反向代理帶 X-Forwarded-Proto: https 時自動加上 HSTS
        r_https = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        assert r_https.status_code == 200
        assert "max-age=31536000" in (r_https.headers.get("strict-transport-security") or "")


def test_stage37_sqlite_db_owner_only_posix_permissions(tmp_path: Path):
    """驗證新建 SQLite 目錄為 0700、主檔為 0600，防止多用戶主機旁路讀取加密密文。"""
    if os.name != "posix":
        return
    from app.db import Database

    db_dir = tmp_path / "secure_db_dir"
    db_file = db_dir / "litebox.db"
    db_inst = Database(db_file, secret_key="unit-test-secret-key")
    assert db_inst.quick_check() is True

    dir_mode = stat.S_IMODE(db_dir.stat().st_mode)
    file_mode = stat.S_IMODE(db_file.stat().st_mode)
    assert dir_mode == 0o700, f"預期目錄權限 0700，實際 {oct(dir_mode)}"
    assert file_mode == 0o600, f"預期資料庫權限 0600，實際 {oct(file_mode)}"

    # 執行 VACUUM 後權限仍須保持 0600
    res = db_inst.optimize_and_vacuum()
    assert res["quick_check_ok"] is True
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600
