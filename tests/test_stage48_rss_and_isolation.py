"""Stage 48: Permanent cold-start idle RSS (< 75 MB) & zero-heavy-import isolation regression guard."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

FORBIDDEN_BOOT_MODULES = (
    "pymupdf",
    "fitz",
    "PIL",
    "docx",
    "pptx",
    "rapidocr",
    "onnxruntime",
    "numpy",
    "cv2",
    "pdf2docx",
)


def test_app_main_cold_boot_idle_rss_and_zero_heavy_imports():
    """Importing app.main in a fresh process must stay lean (< 75 MB RSS) with zero heavy libraries loaded."""
    probe = f"""
import json, sys
import app.main
from app.system_health import get_system_health
h = get_system_health()
forbidden = {list(FORBIDDEN_BOOT_MODULES)!r}
loaded = [m for m in forbidden if m in sys.modules]
print(json.dumps({{"rss": h["process_rss_mb"], "ocr_isolated": h["ocr_isolated"], "loaded": loaded}}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["ocr_isolated"] is True
    assert data["loaded"] == [], f"Heavy libraries eagerly imported at app.main boot: {data['loaded']}"
    assert data["rss"] is not None and data["rss"] < 75.0, (
        f"app.main cold-boot RSS regressed to {data['rss']} MB (budget < 75 MB)"
    )


def test_cli_check_and_doctor_subprocess_stay_lean():
    """`python -m app check --json` and `doctor --json` stay healthy and under 75 MB RSS."""
    p_check = subprocess.run(
        [sys.executable, "-m", "app", "check", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    chk = json.loads(p_check.stdout)
    assert chk["healthy"] is True
    assert chk["health"]["ocr_isolated"] is True
    assert chk["health"]["process_rss_mb"] < 75.0

    p_doc = subprocess.run(
        [sys.executable, "-m", "app", "doctor", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    doc = json.loads(p_doc.stdout)
    assert doc["ok"] is True
    assert doc["fail_count"] == 0


def test_ci_workflow_runs_check_doctor_and_pytest():
    wf = (ROOT / ".github" / "workflows" / "ci-and-docker.yml").read_text(encoding="utf-8")
    assert "litebox check" in wf
    assert "litebox doctor" in wf
    assert "pytest" in wf
