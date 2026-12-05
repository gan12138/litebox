"""Stage 142: RuntimeConfig 數值防呆／模型名稱過濾與全體 Shell 腳本語法及防 PID 誤殺驗證。"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from app.config import settings as default_settings
from app.db import Database
from app.runtime_config import RuntimeConfigManager, _clamp_int

ROOT = Path(__file__).resolve().parent.parent


def test_clamp_int_handles_inf_nan_and_bool_without_overflow() -> None:
    assert _clamp_int(float("inf"), 12, 1, 50) == 12
    assert _clamp_int(float("-inf"), 12, 1, 50) == 12
    assert _clamp_int(float("nan"), 12, 1, 50) == 12
    assert _clamp_int(False, 3, 0, 100) == 3
    assert _clamp_int(True, 3, 0, 100) == 3
    assert _clamp_int("999", 12, 1, 50) == 50
    assert _clamp_int("-5", 12, 1, 50) == 1


def test_runtime_config_rejects_malicious_llm_model_and_accepts_valid_slashes(tmp_path: Path) -> None:
    db_file = tmp_path / "rt.db"
    cfg = replace(default_settings, db_path=db_file, temp_dir=tmp_path / "tmp")
    mgr = RuntimeConfigManager(Database(db_file, cfg.app_secret_key), cfg)

    # 合法 OpenRouter / 官方模型名稱（可含單斜線）應放行
    updated = mgr.update({"llm_model": "openai/gpt-4.1-mini"})
    assert updated.llm_model == "openai/gpt-4.1-mini"

    # 含查詢參數、錨點、路徑跳脫或空白之惡意模型名立即拒絕
    for bad in ("gemini-2.5?key=leak", "gpt-4o#frag", "../../admin", "model with space"):
        with pytest.raises(ValueError, match="視覺模型名稱"):
            mgr.update({"llm_model": bad})


def test_all_shell_scripts_pass_bash_syntax_and_pid_safety() -> None:
    scripts = [
        ROOT / "deploy" / "vps-setup.sh",
        ROOT / "scripts" / "build_mac_app.sh",
        ROOT / "scripts" / "stop_litebox.sh",
    ]
    for sh in scripts:
        proc = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True, timeout=10)
        assert proc.returncode == 0, f"{sh.name} bash 語法錯誤：{proc.stderr}"

    build_sh = (ROOT / "scripts" / "build_mac_app.sh").read_text(encoding="utf-8")
    stop_sh = (ROOT / "scripts" / "stop_litebox.sh").read_text(encoding="utf-8")
    assert "<string>3.5.0</string>" in build_sh
    assert 'grep -qiE "litebox|uvicorn"' in stop_sh
