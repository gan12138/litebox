"""Stage 85 回歸測試：RuntimeConfig bool 誤轉防禦、控制字元淨化、litebox db-restore 安全快照還原與 doctor 密鑰健檢。"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

from app.db import Database
from app.runtime_config import RuntimeConfigManager, _clamp_int

ROOT = Path(__file__).resolve().parent.parent


def _run_cli(args: list[str], env_extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_runtime_config_rejects_bool_as_int_and_strips_ctrl_chars(tmp_path: Path) -> None:
    assert _clamp_int(False, 3, 0, 1000) == 3
    assert _clamp_int(True, 10, 1, 200) == 10
    assert _clamp_int("7", 3, 0, 1000) == 7

    db = Database(tmp_path / "rt.db", "stage85-secret-key-0123456789abcdef0123456789")
    mgr = RuntimeConfigManager(db)
    before_guest_jobs = mgr.get().guest_daily_jobs
    updated = mgr.update(
        {
            "guest_daily_jobs": False,
            "user_max_file_size_mb": True,
            "site_announcement": "公告\x00\x07\u202e維護中",
            "llm_model": "gpt-4o\x1f-mini",
        }
    )
    assert updated.guest_daily_jobs == before_guest_jobs
    assert updated.user_max_file_size_mb >= 10
    assert updated.site_announcement == "公告維護中"
    assert updated.llm_model == "gpt-4o-mini"


def test_cli_db_backup_and_safe_db_restore_with_wal_cleanup_and_invalid_reject(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "litebox.db"
    secret = "stage85-cli-restore-secret-0123456789abcdef0123456789"
    env_extra = {
        "DB_PATH": str(db_path),
        "TEMP_DIR": str(tmp_path / "tmp"),
        "APP_SECRET_KEY": secret,
    }

    # 1. 建立初始使用者 alice 並執行熱備份
    db = Database(db_path, secret)
    db.create_user("alice_snap", "Pass123456!")
    snap_path = tmp_path / "snap_v1.db"
    p_bak = _run_cli(["db-backup", "--out", str(snap_path), "--json"], env_extra)
    assert p_bak.returncode == 0, p_bak.stderr
    assert json.loads(p_bak.stdout)["ok"] is True

    # 2. 寫入新使用者 bob（產生 WAL 變更）
    db.create_user("bob_after", "Pass123456!")
    assert db.get_user_by_username("bob_after") is not None

    # 3. 嘗試還原非 LiteBox 資料庫應遭拒且不破壞現有資料
    bad_db = tmp_path / "foreign.db"
    conn = sqlite3.connect(str(bad_db))
    conn.execute("CREATE TABLE other(x INT)")
    conn.commit()
    conn.close()
    p_bad = _run_cli(["db-restore", "--from", str(bad_db), "--json"], env_extra)
    assert p_bad.returncode == 1
    assert "缺少資料表" in json.loads(p_bad.stdout)["error"]
    assert db.get_user_by_username("bob_after") is not None

    # 4. 還原合法備份：須建立 pre-restore 快照、清掉殘留 WAL 並精準回到 alice_snap 狀態
    p_res = _run_cli(["db-restore", "--from", str(snap_path), "--json"], env_extra)
    assert p_res.returncode == 0, p_res.stderr
    res_json = json.loads(p_res.stdout)
    assert res_json["ok"] is True
    assert res_json["quick_check_ok"] is True
    pre_snap = Path(res_json["pre_restore_snapshot"])
    assert pre_snap.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(db_path.stat().st_mode) == 0o600

    db_after = Database(db_path, secret)
    assert db_after.quick_check() is True
    assert db_after.get_user_by_username("alice_snap") is not None
    assert db_after.get_user_by_username("bob_after") is None

    # 還原前安全快照裡保留了 bob_after
    db_pre = Database(pre_snap, secret)
    assert db_pre.get_user_by_username("bob_after") is not None


def test_cli_doctor_warns_short_secret_and_rejects_invalid_port(tmp_path: Path) -> None:
    env_extra = {
        "DB_PATH": str(tmp_path / "d.db"),
        "TEMP_DIR": str(tmp_path / "tmp"),
        "APP_SECRET_KEY": "too-short-secret",
    }
    p_doc = _run_cli(["doctor", "--json"], env_extra)
    assert p_doc.returncode == 0
    doc = json.loads(p_doc.stdout)
    keys = {c["key"]: c["level"] for c in doc["checks"]}
    assert keys.get("secret_key_strength") == "warn"

    p_port = _run_cli(["serve", "--port", "0"], env_extra)
    assert p_port.returncode == 2
