"""Stage 50: Auth timing-oracle defense, distributed account lockout, proxy-safe HTTPS & bucket cap."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.db as db_mod
from app.auth import (
    RATE_LIMIT_MAX_ACCOUNT_FAILURES,
    _MAX_RATE_BUCKETS,
    AuthManager,
    auth_manager,
)
from app.main import app


def test_authenticate_user_runs_pbkdf2_even_for_missing_account(monkeypatch, tmp_path):
    """Non-existent usernames must still execute full PBKDF2 to defeat timing-based user enumeration."""
    test_db = db_mod.Database(tmp_path / "t.db", secret_key="timing-test-secret")
    calls: list[tuple[str, str]] = []
    orig_verify = db_mod.verify_password

    def spy_verify(password: str, stored: str) -> bool:
        calls.append((password, stored))
        return orig_verify(password, stored)

    monkeypatch.setattr(db_mod, "verify_password", spy_verify)

    res = test_db.authenticate_user("nonexistent_probe_user_999", "WrongPassword123")
    assert res is None
    assert len(calls) == 1, "verify_password must still run for missing accounts"
    assert calls[0][1].startswith(f"pbkdf2_sha256${db_mod.PBKDF2_ITERATIONS}$")


def test_distributed_multi_ip_account_lockout_with_retry_after():
    """Credential stuffing from 12 distinct IPs against one account triggers 429 + Retry-After on the 13th IP."""
    target = "distributed_victim_stage50"
    auth_manager._failures.clear()
    try:
        with TestClient(app) as client:
            for idx in range(RATE_LIMIT_MAX_ACCOUNT_FAILURES):
                resp = client.post(
                    "/api/auth/login",
                    json={"username": target, "password": "wrong-password-1"},
                    headers={"X-Forwarded-For": f"198.51.100.{idx + 10}"},
                )
                assert resp.status_code == 401

            # Brand-new 13th IP targeting the SAME account must be rate-limited!
            blocked = client.post(
                "/api/auth/login",
                json={"username": target, "password": "wrong-password-2"},
                headers={"X-Forwarded-For": "198.51.100.250"},
            )
            assert blocked.status_code == 429
            assert int(blocked.headers.get("retry-after", "0")) >= 60
            assert "暫時鎖定" in blocked.json()["detail"]
    finally:
        auth_manager._failures.clear()


def test_is_https_ignores_untrusted_public_x_forwarded_proto():
    mgr = AuthManager()

    untrusted_req = SimpleNamespace(
        url=SimpleNamespace(scheme="http"),
        client=SimpleNamespace(host="203.0.113.42"),
        headers={"x-forwarded-proto": "https"},
    )
    assert mgr._is_https(untrusted_req) is False

    trusted_req = SimpleNamespace(
        url=SimpleNamespace(scheme="http"),
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-proto": "https, http"},
    )
    assert mgr._is_https(trusted_req) is True

    direct_https = SimpleNamespace(
        url=SimpleNamespace(scheme="https"),
        client=SimpleNamespace(host="203.0.113.42"),
        headers={},
    )
    assert mgr._is_https(direct_https) is True


def test_rate_limit_buckets_strictly_bounded_under_ip_flood():
    mgr = AuthManager()
    for i in range(_MAX_RATE_BUCKETS * 2 + 50):
        mgr.check_rate_limit(f"flood_ip_{i}", limit=10, window_seconds=60)
    assert len(mgr._generic_limits) <= _MAX_RATE_BUCKETS + 1

    with pytest.raises(HTTPException) as exc:
        for _ in range(15):
            mgr.check_rate_limit("hot_key", limit=3, window_seconds=45)
    assert exc.value.status_code == 429
    assert exc.value.headers.get("Retry-After") == "45"
