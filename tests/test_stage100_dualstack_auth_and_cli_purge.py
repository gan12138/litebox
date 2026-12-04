"""Stage 100 回歸測試：Linux 雙棧 IPv4-mapped IPv6 反代信任與歸一化、精準 Retry-After、litebox purge CLI 與 URI 編碼安全還原。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.auth import AuthManager, RATE_LIMIT_MAX_FAILURES, RATE_LIMIT_WINDOW_SECONDS

ROOT = Path(__file__).resolve().parent.parent


def _fake_req(peer: str, headers: dict[str, str] | None = None, scheme: str = "http"):
    norm = {k.lower(): v for k, v in (headers or {}).items()}
    return SimpleNamespace(
        client=SimpleNamespace(host=peer),
        headers=norm,
        url=SimpleNamespace(scheme=scheme),
    )


def test_dualstack_ipv4_mapped_ipv6_proxy_trust_and_ip_normalization() -> None:
    mgr = AuthManager()

    # 雙棧 Linux 容器/本機反代 (::ffff:127.0.0.1 / ::ffff:172.18.0.1) 必須被視為受信任私網代理
    assert mgr._is_trusted_proxy_peer("::ffff:127.0.0.1") is True
    assert mgr._is_trusted_proxy_peer("::ffff:172.18.0.1") is True
    assert mgr._is_trusted_proxy_peer("::ffff:10.0.0.2") is True
    assert mgr._is_trusted_proxy_peer("::ffff:8.8.8.8") is False

    # IPv4-mapped IPv6 必須歸一化為標準 IPv4，防止雙表記法繞過訪客限額與限流
    assert mgr._parse_valid_ip("::ffff:203.0.113.9") == "203.0.113.9"
    assert mgr._parse_valid_ip("fe80::1%eth0") == "fe80::1"

    req = _fake_req(
        "::ffff:127.0.0.1",
        headers={
            "x-forwarded-for": "::ffff:198.51.100.42, ::ffff:172.18.0.1",
            "x-forwarded-proto": "https",
        },
    )
    assert mgr.is_trusted_proxy_request(req) is True
    assert mgr.client_ip(req) == "198.51.100.42"
    assert mgr._is_https(req) is True

    # 直連公網雙棧訪客亦應歸一化為同一 IPv4
    direct_v6 = _fake_req("::ffff:203.0.113.9", headers={"x-forwarded-for": "1.1.1.1"})
    assert mgr.is_trusted_proxy_request(direct_v6) is False
    assert mgr.client_ip(direct_v6) == "203.0.113.9"


def test_login_rate_limit_emits_dynamic_retry_after() -> None:
    mgr = AuthManager()
    req = _fake_req("203.0.113.77")
    old_ts = time.time() - 200  # 200 秒前失敗 -> 剩餘應約 ~100 秒而非寫死 300 秒
    mgr._failures["203.0.113.77"] = [old_ts + i for i in range(RATE_LIMIT_MAX_FAILURES)]
    with pytest.raises(HTTPException) as exc_info:
        mgr.check_login_rate_limit(req)
    assert exc_info.value.status_code == 429
    ra = int((exc_info.value.headers or {}).get("Retry-After", "0"))
    assert 80 <= ra <= 115 < RATE_LIMIT_WINDOW_SECONDS


def test_cli_purge_and_hash_path_db_restore(tmp_path: Path) -> None:
    temp_dir = tmp_path / "tmp"
    db_path = tmp_path / "db" / "litebox.db"
    env = {
        **os.environ,
        "TEMP_DIR": str(temp_dir),
        "DB_PATH": str(db_path),
        "APP_SECRET_KEY": "stage100-cli-secret-key-0123456789abcdef",
    }

    # 先放置一筆暫存檔案驗證 litebox purge --json 可獨立清理並正確計算釋放位元組
    stale_dir = temp_dir / "deadbeef12345678"
    stale_dir.mkdir(parents=True, exist_ok=True)
    (stale_dir / "stale.bin").write_bytes(b"A" * 4096)

    p_purge = subprocess.run(
        [sys.executable, "-m", "app", "purge", "--json"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert p_purge.returncode == 0, p_purge.stderr
    purge_out = json.loads(p_purge.stdout)
    assert purge_out["ok"] is True
    assert purge_out["purged_entries"] >= 1
    assert purge_out["reclaimed_bytes"] >= 4096
    assert not stale_dir.exists()

    # 測試含 '#' 符號的備份路徑（未正確 URI 編碼會造成 sqlite3 URI 開檔失敗）
    tricky_backup = tmp_path / "backups" / "snap#1%test.db"
    p_bak = subprocess.run(
        [sys.executable, "-m", "app", "db-backup", "--out", str(tricky_backup), "--json"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert p_bak.returncode == 0, p_bak.stderr
    assert tricky_backup.is_file()

    p_res = subprocess.run(
        [sys.executable, "-m", "app", "db-restore", "--from", str(tricky_backup), "--json"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert p_res.returncode == 0, f"STDOUT: {p_res.stdout}\nSTDERR: {p_res.stderr}"
    res_out = json.loads(p_res.stdout)
    assert res_out["ok"] is True and res_out["quick_check_ok"] is True
