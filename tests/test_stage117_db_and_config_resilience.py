"""Stage 117 回歸測試：SQLite 1C1G WAL 截斷與快取上限、審計日誌防控制字元注入、UTF-8 BOM .env 載入與管理路徑／PORT 防呆。"""

from __future__ import annotations

import os
from pathlib import Path

from app.config import _env_int, _load_dotenv, _normalize_admin_path
from app.db import Database


def test_stage117_sqlite_pragmas_and_audit_log_control_char_sanitization(tmp_path: Path) -> None:
    """驗證 SQLite 啟用 WAL、2MB 快取上限、200 頁 WAL 自動截斷，且審計日誌濾除換行與 BiDi 控制字元。"""
    db = Database(tmp_path / "stage117.db", secret_key="s" * 40)
    conn = db._connect()
    try:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA cache_size;").fetchone()[0]) == -2000
        assert int(conn.execute("PRAGMA wal_autocheckpoint;").fetchone()[0]) == 200
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
    finally:
        conn.close()

    db.log_audit(
        "admin\r\nFAKE_ROW",
        "login\x00test",
        "detail with \u202eRLO and\nnewline\x07bell",
        "127.0.0.1\r\n",
    )
    rows = db.list_audit_logs(limit=5)
    assert len(rows) == 1
    r = rows[0]
    for field in (r["actor"], r["action"], r["detail"], r["ip"]):
        assert "\r" not in field and "\n" not in field and "\x00" not in field and "\u202e" not in field


def test_stage117_dotenv_utf8_bom_admin_path_and_port_clamping(tmp_path: Path, monkeypatch) -> None:
    """驗證 Windows Notepad UTF-8 BOM .env 首行不會失效、管理路徑防雙斜線與保留路由、PORT 夾限 1–65535。"""
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"\xef\xbb\xbfSTAGE117_BOM_FIRST=hello_bom\nSTAGE117_SECOND=ok # inline comment\n")
    monkeypatch.delenv("STAGE117_BOM_FIRST", raising=False)
    monkeypatch.delenv("STAGE117_SECOND", raising=False)
    _load_dotenv(env_file)
    assert os.environ.get("STAGE117_BOM_FIRST") == "hello_bom"
    assert os.environ.get("STAGE117_SECOND") == "ok"

    assert _normalize_admin_path("/my-ops") == "/my-ops"
    assert _normalize_admin_path("/console//secret") == "/admin"
    assert _normalize_admin_path("/health") == "/admin"
    assert _normalize_admin_path("/docs") == "/admin"
    assert _normalize_admin_path("/openapi.json") == "/admin"

    monkeypatch.setenv("STAGE117_PORT", "999999")
    assert _env_int("STAGE117_PORT", 8000, minimum=1, maximum=65535) == 65535
    monkeypatch.setenv("STAGE117_PORT", "-5")
    assert _env_int("STAGE117_PORT", 8000, minimum=1, maximum=65535) == 1
    monkeypatch.setenv("STAGE117_PORT", "not_a_number")
    assert _env_int("STAGE117_PORT", 8000, minimum=1, maximum=65535) == 8000
