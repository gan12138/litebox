"""Stage 148: CLI check / doctor / stats --json 自動化監控輸出契約最終驗證。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_cli_json_monitoring_commands_return_valid_v350_contracts() -> None:
    litebox_bin = Path(sys.executable).parent / "litebox"
    assert litebox_bin.exists()

    # 1) litebox check --json
    p_chk = subprocess.run([str(litebox_bin), "check", "--json"], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    assert p_chk.returncode == 0, p_chk.stderr
    chk = json.loads(p_chk.stdout)
    assert chk["version"] == "3.5.0"
    assert chk["healthy"] is True
    assert chk["health"]["ocr_isolated"] is True
    assert chk["database"]["quick_check_ok"] is True

    # 2) litebox doctor --json
    p_doc = subprocess.run([str(litebox_bin), "doctor", "--json"], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    assert p_doc.returncode == 0, p_doc.stderr
    doc = json.loads(p_doc.stdout)
    assert doc["version"] == "3.5.0"
    assert doc["ok"] is True
    assert doc["fail_count"] == 0
    assert len(doc["checks"]) >= 9

    # 3) litebox stats --json
    p_st = subprocess.run([str(litebox_bin), "stats", "--json"], cwd=str(ROOT), capture_output=True, text=True, timeout=20)
    assert p_st.returncode == 0, p_st.stderr
    st = json.loads(p_st.stdout)
    assert st["version"] == "3.5.0"
    assert st["days"] == 7
    assert "totals" in st and "users" in st
