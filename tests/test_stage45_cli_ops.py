"""Stage 45: CLI VPS operations (`check --json`, `doctor`, `db-backup`, `db-optimize`)."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path

from app.cli import main as cli_main


def test_cli_check_json_output(capsys):
    code = cli_main(["check", "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["healthy"] is True
    assert data["health"]["ocr_isolated"] is True
    assert data["database"]["quick_check_ok"] is True
    assert isinstance(data["disk_free_mb"], float)


def test_cli_doctor_text_and_json(capsys):
    code = cli_main(["doctor"])
    assert code == 0
    text = capsys.readouterr().out
    assert "深度診斷 (doctor)" in text
    assert "SQLite 資料庫完整性" in text
    assert "OCR 記憶體隔離" in text

    code2 = cli_main(["doctor", "--json"])
    assert code2 == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["fail_count"] == 0
    keys = {c["key"] for c in payload["checks"]}
    assert {"sqlite_integrity", "ocr_isolation", "idle_rss", "disk_free", "ffmpeg_engine", "cjk_font"}.issubset(keys)


def test_cli_db_backup_atomic_verified_and_0600(tmp_path: Path, capsys):
    out_file = tmp_path / "snap.db"
    code = cli_main(["db-backup", "--out", str(out_file), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert Path(payload["backup_path"]) == out_file.resolve()
    assert out_file.is_file()
    assert payload["size_bytes"] > 0

    # Zero leftover temp files
    assert not list(tmp_path.glob("*.tmp.*"))

    # POSIX 0600 permission check
    if os.name == "posix":
        mode = stat.S_IMODE(out_file.stat().st_mode)
        assert mode & 0o077 == 0, f"Backup file permissions too open: {oct(mode)}"

    # Backup DB integrity check
    conn = sqlite3.connect(str(out_file))
    try:
        row = conn.execute("PRAGMA quick_check;").fetchone()
        assert row and str(row[0]).lower() == "ok"
    finally:
        conn.close()


def test_cli_db_backup_rotation(tmp_path: Path, monkeypatch, capsys):
    """Default backup directory enforces --keep N rotation to protect 1C1G disks."""
    from dataclasses import replace

    from app.config import settings
    from app.db import Database

    temp_db_path = tmp_path / "litebox.db"
    temp_db = Database(temp_db_path, secret_key="test-rotation-secret-key")
    monkeypatch.setattr("app.config.settings", replace(settings, db_path=temp_db_path))
    monkeypatch.setattr("app.runtime_config.db", temp_db)

    backups_dir = tmp_path / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    # Seed 3 older fake backups with distinct mtimes
    for idx in range(3):
        old = backups_dir / f"litebox-2025010{idx + 1}-000000.db"
        old.write_bytes(b"old")
        os.utime(old, (1700000000 + idx * 100, 1700000000 + idx * 100))

    code = cli_main(["db-backup", "--keep", "2", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["pruned_count"] == 2
    remaining = list(backups_dir.glob("litebox-*.db"))
    assert len(remaining) == 2


def test_cli_db_optimize_json(capsys):
    code = cli_main(["db-optimize", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["quick_check_ok"] is True
    assert payload["after_bytes"] > 0
