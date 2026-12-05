"""Stage 140: v3.5.0 發布版號一致、CLI 維運指令與冷啟動零重型載入最終驗證。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.cli import __version__ as cli_version
from app.main import app

ROOT = Path(__file__).resolve().parent.parent


def test_version_parity_across_pyproject_cli_app_and_api_info() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, flags=re.MULTILINE)
    assert m is not None
    pkg_ver = m.group(1)
    assert pkg_ver == "3.5.0"
    assert cli_version == pkg_ver
    assert app.version == pkg_ver

    with TestClient(app) as client:
        info = client.get("/api/info").json()
        assert info["version"] == pkg_ver


def test_cli_version_check_doctor_and_cold_boot_rss() -> None:
    litebox_bin = Path(sys.executable).parent / "litebox"
    assert litebox_bin.exists()

    v = subprocess.run([str(litebox_bin), "--version"], capture_output=True, text=True, timeout=15)
    assert v.returncode == 0
    assert "3.5.0" in v.stdout

    doc = subprocess.run([str(litebox_bin), "doctor"], capture_output=True, text=True, timeout=20)
    assert doc.returncode == 0, f"litebox doctor 失敗:\n{doc.stdout}\n{doc.stderr}"
    assert "[FAIL]" not in doc.stdout

    # 獨立冷啟動子行程驗證 RSS 與零重型載入
    code = """
import json, pathlib, resource, sys
from fastapi.testclient import TestClient
from app.main import app
heavy = ["PIL", "pillow_heif", "pymupdf", "fitz", "pdf2docx", "docx", "pptx", "rapidocr", "onnxruntime", "numpy", "cv2"]
with TestClient(app) as client:
    for _ in range(3):
        r = client.get("/api/info")
        assert r.status_code == 200
rss_mb = None
proc_status = pathlib.Path("/proc/self/status")
if proc_status.exists():
    # Linux 上 getrusage().ru_maxrss 會繼承 fork 前父行程 pytest 的高水位 RSS，改讀 /proc/self/status VmHWM/VmRSS 取得子行程真實記憶體
    text = proc_status.read_text(encoding="utf-8", errors="ignore")
    for key in ("VmHWM:", "VmRSS:"):
        for ln in text.splitlines():
            if ln.startswith(key):
                parts = ln.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    rss_mb = round(int(parts[1]) / 1024, 2)
                    break
        if rss_mb is not None:
            break
if rss_mb is None:
    rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mb = round(rss_raw / (1024 * 1024) if sys.platform == "darwin" else rss_raw / 1024, 2)
loaded = [m for m in heavy if m in sys.modules]
print(json.dumps({"rss_mb": rss_mb, "loaded": loaded}))
"""
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=25)
    assert proc.returncode == 0, proc.stderr
    res = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
    assert res["loaded"] == [], f"冷啟動與 /api/info 誤載入重型模組：{res['loaded']}"
    assert res["rss_mb"] < 90.0, f"冷啟動 RSS 過高：{res['rss_mb']} MB"
