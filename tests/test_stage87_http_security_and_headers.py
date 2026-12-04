"""Stage 87 回歸測試：全站 API no-store 快取隔離、Content-Disposition 中文後備與 CRLF 防禦、畸形 Referer CSRF 封鎖與 500 零暫存路徑外洩。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import _build_content_disposition, app
from app.storage import storage_manager


def test_content_disposition_handles_pure_cjk_crlf_and_semicolon() -> None:
    cd_cjk = _build_content_disposition("合約書.pdf")
    assert 'filename="download.pdf"' in cd_cjk
    assert "filename*=UTF-8''" in cd_cjk

    cd_inject = _build_content_disposition('evil"\r\nX-Injected: 1;foo.txt')
    assert "\r" not in cd_inject and "\n" not in cd_inject
    assert ";foo" not in cd_inject.split("; filename*=")[0]


def test_all_api_endpoints_emit_no_store_and_block_malformed_referer() -> None:
    with TestClient(app) as client:
        for ep in ("/api/info", "/api/auth/status", "/api/health"):
            r = client.get(ep)
            assert r.status_code == 200
            assert "no-store" in r.headers.get("cache-control", "").lower(), f"{ep} 缺少 no-store"
            assert r.headers.get("x-content-type-options") == "nosniff"
            assert r.headers.get("x-frame-options") == "DENY"

        # 畸形無主機 Referer 須被 CSRF 中介層以 403 攔截
        r_ref = client.post(
            "/api/auth/logout",
            headers={"Referer": "javascript:alert(1)"},
        )
        assert r_ref.status_code == 403
        assert "Referer" in r_ref.json()["detail"]


def test_upload_500_error_never_leaks_internal_temp_paths(monkeypatch) -> None:
    async def _boom(*args, **kwargs):
        raise OSError("[Errno 28] No space left on device: '/tmp/secret_vps_path/job123/file.txt'")

    monkeypatch.setattr(storage_manager, "save_upload_streaming", _boom)

    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        ).status_code == 200

        r = client.post(
            "/api/jobs",
            data={"action": "convert", "target_format": "pdf", "preset": "balanced"},
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
        assert r.status_code == 500
        body = r.text
        assert "/tmp/" not in body
        assert "secret_vps_path" not in body
        assert "非預期系統錯誤" in body
