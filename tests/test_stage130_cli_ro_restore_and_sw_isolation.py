"""Stage 130: 唯讀備份掛載安全還原（?mode=ro）、doctor 零預載重型引擎檢查與 Service Worker 自訂後台隔離驗證。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app.db import Database

ROOT = Path(__file__).resolve().parent.parent
SW_JS = ROOT / "static" / "sw.js"


def test_cli_db_restore_works_from_strictly_readonly_backup_mount(tmp_path: Path):
    """即使來源備份位於 0500 唯讀資料夾且檔案權限 0400，litebox db-restore 仍可順利透過 ?mode=ro 還原。"""
    ro_dir = tmp_path / "ro_mount"
    ro_dir.mkdir()
    src_db_path = ro_dir / "backup_source.db"
    src_db = Database(src_db_path, "a" * 64)
    src_db.create_user("ro_member", "SafePass123!", role="user")
    src_db.checkpoint_wal()
    # 移除 WAL 副檔並把備份檔與所在目錄全部鎖為嚴格唯讀
    for suf in ("-wal", "-shm"):
        Path(f"{src_db_path}{suf}").unlink(missing_ok=True)

    target_db_path = tmp_path / "live" / "litebox.db"
    target_db = Database(target_db_path, "a" * 64)
    target_db.checkpoint_wal()

    os.chmod(src_db_path, 0o400)
    os.chmod(ro_dir, 0o500)
    try:
        env = os.environ.copy()
        env["DB_PATH"] = str(target_db_path)
        env["TEMP_DIR"] = str(tmp_path / "tmp")
        proc = subprocess.run(
            [sys.executable, "-m", "app.cli", "db-restore", "--from", str(src_db_path), "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0, f"db-restore failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        data = json.loads(proc.stdout)
        assert data["ok"] is True
        assert data["quick_check_ok"] is True

        restored_db = Database(target_db_path, "a" * 64)
        user = restored_db.get_user_by_username("ro_member")
        assert user is not None and user["username"] == "ro_member"
    finally:
        # 恢復權限讓 pytest tmp_path 可正常清理
        os.chmod(ro_dir, 0o700)
        os.chmod(src_db_path, 0o600)


def test_cli_doctor_reports_lazy_heavy_isolation_ok():
    """真實獨立行程執行 litebox doctor --json，確認重型套件延遲載入檢查為 ok 且零異常。"""
    proc = subprocess.run(
        [sys.executable, "-m", "app.cli", "doctor", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"doctor failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["fail_count"] == 0
    checks = {c["key"]: c for c in data["checks"]}
    assert checks["ocr_isolation"]["level"] == "ok"
    assert checks["lazy_heavy_isolation"]["level"] == "ok"


def test_sw_js_protects_custom_admin_path_and_returns_clean_offline_503():
    """Service Worker 排除 admin.html/admin.js、僅對根路徑提供離線主殼回退（不劫持隱藏 ADMIN_PATH）。"""
    src = SW_JS.read_text(encoding="utf-8")
    assert 'url.pathname.includes("admin.js")' in src
    assert 'url.pathname.includes("admin.html")' in src
    assert 'event.request.mode === "navigate"' not in src
    assert 'url.pathname === "/" || url.pathname === "/index.html"' in src
    assert "status: 503" in src
