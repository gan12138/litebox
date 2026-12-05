"""Stage 150: 一鍵安全更新腳本 deploy/vps-update.sh、README 更新指令與跨平台 CI 修復驗證。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent.parent
UPDATE_SCRIPT = ROOT / "deploy" / "vps-update.sh"
README_EN = (ROOT / "README.md").read_text(encoding="utf-8")
README_ZH = (ROOT / "README.zh-TW.md").read_text(encoding="utf-8")


def test_vps_update_script_syntax_executable_and_safety_guards() -> None:
    assert UPDATE_SCRIPT.exists()
    assert os.access(UPDATE_SCRIPT, os.X_OK), "deploy/vps-update.sh 必須具備可執行權限"

    src = UPDATE_SCRIPT.read_text(encoding="utf-8")
    assert "set -euo pipefail" in src
    assert "litebox db-backup" in src
    assert "git pull --ff-only" in src
    assert "docker-compose.ghcr.yml" in src
    assert "docker image prune -f" in src
    assert "/api/health" in src
    assert "litebox doctor" in src

    syntax = subprocess.run(["bash", "-n", str(UPDATE_SCRIPT)], capture_output=True, text=True, check=False)
    assert syntax.returncode == 0, f"bash -n 語法檢查失敗：{syntax.stderr}"

    helprun = subprocess.run([str(UPDATE_SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert helprun.returncode == 0
    assert "--mode auto|ghcr|build|local" in helprun.stdout

    bad = subprocess.run([str(UPDATE_SCRIPT), "--mode", "invalid"], capture_output=True, text=True, check=False)
    assert bad.returncode == 2


def test_readmes_include_one_command_updates_and_clean_env_names() -> None:
    for doc in (README_EN, README_ZH):
        assert "deploy/vps-update.sh" in doc
        assert "docker-compose.ghcr.yml pull" in doc
        assert "docker image prune -f" in doc
        assert "APP_PASSWORD" not in doc
        assert "claude-opus-4-8" not in doc
