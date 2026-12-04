"""Stage 56: Admin settings export/import round-trip, secret preservation, and local-URL/SSRF guards."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.runtime_config import _is_local_llm_url, runtime_config


def test_is_local_llm_url_strict_hostname_matching():
    assert _is_local_llm_url("http://127.0.0.1:11434/v1") is True
    assert _is_local_llm_url("http://localhost:11434/v1") is True
    assert _is_local_llm_url("http://[::1]:11434/v1") is True
    assert _is_local_llm_url("http://host.docker.internal:11434/v1") is True
    assert _is_local_llm_url("https://evil-localhost.example.com/v1") is False
    assert _is_local_llm_url("https://api.openai.com/v1?ref=127.0.0.1") is False


def test_admin_settings_export_import_preserves_secret_and_blocks_metadata_ssrf():
    with TestClient(app) as client:
        # Guest cannot call import
        unauth = client.post("/api/admin/settings/import", json={"settings": {"file_ttl_minutes": 15}})
        assert unauth.status_code in (401, 403)

        # Login as owner admin
        login = client.post(
            "/api/auth/login",
            json={
                "username": settings.admin_username,
                "password": settings.admin_password,
                "admin_only": True,
            },
        )
        assert login.status_code == 200

        # Admin llm_base_url rejects cloud metadata SSRF
        bad_meta = client.put(
            "/api/admin/settings",
            json={"llm_base_url": "http://[::ffff:100.100.100.200]/latest/"},
        )
        assert bad_meta.status_code == 400

        # Seed a real encrypted API key + custom settings
        r_set = client.put(
            "/api/admin/settings",
            json={
                "llm_api_key": "sk-keep-me-intact-8888",
                "llm_model": "gpt-4.1-mini",
                "file_ttl_minutes": 25,
                "site_announcement": "Stage 56 備份測試公告",
            },
        )
        assert r_set.status_code == 200

        # Export snapshot
        exported = client.get("/api/admin/settings/export")
        assert exported.status_code == 200
        snap = exported.json()
        assert "sk-keep-me-intact-8888" not in str(snap)

        # Mutate live values
        client.put("/api/admin/settings", json={"file_ttl_minutes": 10, "site_announcement": "臨時變更"})
        assert runtime_config.get().file_ttl_minutes == 10

        # Tamper snapshot with attempt to overwrite/clear llm_api_key — MUST be ignored!
        snap["settings"]["llm_api_key"] = "sk-attacker-override"
        snap["settings"]["clear_llm_api_key"] = True
        imp = client.post("/api/admin/settings/import", json=snap)
        assert imp.status_code == 200
        body = imp.json()
        assert body["ok"] is True
        assert body["settings"]["file_ttl_minutes"] == 25
        assert body["settings"]["site_announcement"] == "Stage 56 備份測試公告"
        # Encrypted API key stayed 100% intact!
        assert runtime_config.get().llm_api_key == "sk-keep-me-intact-8888"

        # Reset cleanly for downstream tests
        client.post("/api/admin/settings/reset-defaults?keep_llm_key=false")
