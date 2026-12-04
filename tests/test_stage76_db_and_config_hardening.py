"""Stage 76 回歸測試：資料庫設定重設保護、SQL LIKE 跳脫、最後啟用管理員保護、邀請碼併發競態與 .env/.secret_key 權限。"""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import pytest

from app.config import _load_dotenv, _load_or_create_secret_key
from app.db import Database, verify_password


def _make_db(tmp_path: Path) -> Database:
    return Database(tmp_path / "db" / "litebox.db", "stage76-test-secret-key-0123456789abcdef")


def test_clear_settings_preserves_bootstrap_admin_fingerprint(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    admin = db.bootstrap_admin("owner_one", "InitPass123!")
    assert admin is not None

    # 站長於管理後台更改管理員密碼
    db.reset_user_password(admin["id"], "NewOwnerPass999!")
    db.set_settings_bulk({"guest_daily_jobs_limit": 7, "llm_api_key": "sk-keep-me"}, secret_keys={"llm_api_key"})

    # 即使點「重設為預設值」（含 keep_secret_keys=True 與 False）皆不可清掉 _bootstrap_admin_fp
    db.clear_settings(keep_secret_keys=True)
    assert db.get_all_settings().get("llm_api_key") == "sk-keep-me"
    db.bootstrap_admin("owner_one", "InitPass123!")
    assert db.authenticate_user("owner_one", "NewOwnerPass999!") is not None
    assert db.authenticate_user("owner_one", "InitPass123!") is None

    db.clear_settings(keep_secret_keys=False)
    db.bootstrap_admin("owner_one", "InitPass123!")
    assert db.authenticate_user("owner_one", "NewOwnerPass999!") is not None
    assert db.authenticate_user("owner_one", "InitPass123!") is None


def test_like_wildcard_escaping_in_users_and_audit_logs(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    db.create_user("alice_dev", "Pass123456!", note="normal")
    db.create_user("alice1dev", "Pass123456!", note="normal")
    db.create_user("bobtest", "Pass123456!", note="quota 100% ok")
    db.create_user("bobother", "Pass123456!", note="quota 100X ok")

    under_matches = [u["username"] for u in db.list_users(search="_")]
    assert under_matches == ["alice_dev"]

    pct_matches = [u["username"] for u in db.list_users(search="%")]
    assert pct_matches == ["bobtest"]

    db.log_audit("admin", "settings_updated", "cpu 50% cap", "127.0.0.1")
    db.log_audit("admin", "settings_updated", "cpu 50X cap", "127.0.0.1")
    audit_pct = db.list_audit_logs(q="50%")
    assert len(audit_pct) == 1
    assert audit_pct[0]["detail"] == "cpu 50% cap"


def test_delete_user_protects_last_active_admin_even_with_disabled_admin(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    a1 = db.create_user("admin_one", "Pass123456!", role="admin")
    a2 = db.create_user("admin_two", "Pass123456!", role="admin")

    # 停用 admin_two 後，admin_one 成為系統中最後一位「啟用中」管理員
    db.update_user(a2["id"], is_active=False)

    with pytest.raises(ValueError, match="最後一位啟用中"):
        db.delete_user(a1["id"])

    # 已停用的備用管理員則可正常刪除
    assert db.delete_user(a2["id"]) is True
    assert db.get_user_by_id(a1["id"]) is not None


def test_verify_password_rejects_absurd_pbkdf2_iterations() -> None:
    fake_low = "pbkdf2_sha256$10$00112233445566778899aabbccddeeff$" + "00" * 32
    fake_dos = "pbkdf2_sha256$999999999$00112233445566778899aabbccddeeff$" + "00" * 32
    assert verify_password("anything", fake_low) is False
    assert verify_password("anything", fake_dos) is False


def test_concurrent_single_use_invite_code_atomic_race(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    db.create_invite_code(code="ONE-SHOT", max_uses=1, note="race test")

    barrier = threading.Barrier(8)
    ok_users: list[str] = []
    errors: list[str] = []
    guard = threading.Lock()

    def _worker(idx: int) -> None:
        barrier.wait()
        try:
            u = db.create_user(f"racer_{idx}", "RacePass123!", invite_code="ONE-SHOT")
            with guard:
                ok_users.append(u["username"])
        except ValueError as exc:
            with guard:
                errors.append(str(exc))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert len(ok_users) == 1
    assert len(errors) == 7
    assert all("上限" in e for e in errors)
    inv = [i for i in db.list_invite_codes() if i["code"] == "ONE-SHOT"][0]
    assert inv["used_count"] == 1


def test_backup_to_path_atomic_0600_and_concurrent_safe(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    db.create_user("backup_user", "Pass123456!")

    out_dir = tmp_path / "backups"
    barrier = threading.Barrier(4)
    errs: list[Exception] = []

    def _run(i: int) -> None:
        barrier.wait()
        try:
            db.backup_to_path(out_dir / f"snap_{i}.db")
        except Exception as exc:
            errs.append(exc)

    threads = [threading.Thread(target=_run, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errs
    leftovers = list(out_dir.glob(".*.tmp.*"))
    assert leftovers == []
    for i in range(4):
        snap = out_dir / f"snap_{i}.db"
        assert snap.is_file()
        if os.name == "posix":
            assert stat.S_IMODE(snap.stat().st_mode) == 0o600
        restored = Database(snap, db.secret_key)
        assert restored.quick_check() is True
        assert restored.get_user_by_username("backup_user") is not None


def test_dotenv_parsing_and_secret_key_0600(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# 註解行",
                "export STAGE76_EXPORTED=hello_world",
                "STAGE76_PORT=8080 # 行尾註解",
                "STAGE76_HASH_PASS=P@ss#1234",
                'STAGE76_QUOTED="value with # hash"',
                "STAGE76_ASYM=tail_quote'",
            ]
        ),
        encoding="utf-8",
    )
    keys = [
        "STAGE76_EXPORTED",
        "STAGE76_PORT",
        "STAGE76_HASH_PASS",
        "STAGE76_QUOTED",
        "STAGE76_ASYM",
    ]
    for k in keys:
        monkeypatch.delenv(k, raising=False)

    _load_dotenv(env_file)
    assert os.environ["STAGE76_EXPORTED"] == "hello_world"
    assert os.environ["STAGE76_PORT"] == "8080"
    assert os.environ["STAGE76_HASH_PASS"] == "P@ss#1234"
    assert os.environ["STAGE76_QUOTED"] == "value with # hash"
    assert os.environ["STAGE76_ASYM"] == "tail_quote'"

    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    db_path = tmp_path / "secure_dir" / "litebox.db"
    sec1 = _load_or_create_secret_key(db_path)
    sec2 = _load_or_create_secret_key(db_path)
    assert sec1 == sec2 and len(sec1) == 64
    key_file = db_path.parent / ".secret_key"
    assert key_file.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(db_path.parent.stat().st_mode) == 0o700
