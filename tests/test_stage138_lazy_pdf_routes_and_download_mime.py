"""Stage 138: PDF 路由零重型誤載入、下載端點可執行 MIME 降級與暫存符號連結計數隔離回歸測試。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings as default_settings
from app.converters import VALID_PDF_TOOLS
from app.main import app, job_queue
from app.storage import TempStorageManager

ROOT = Path(__file__).resolve().parent.parent


def test_rejected_pdf_routes_never_load_heavy_modules_in_fresh_process() -> None:
    """獨立冷啟動子行程驗證：無效 /api/pdf-tools 與偽造 /api/pdf-tools/inspect 絕不載入 PyMuPDF／PIL／pillow_heif。"""
    code = """
import io, json, sys
from fastapi.testclient import TestClient
from app.main import app

heavy = ["pymupdf", "fitz", "PIL", "pillow_heif", "pdf2docx", "app.converters.pdf_tools"]
with TestClient(app) as client:
    r1 = client.post(
        "/api/pdf-tools",
        files=[("files", ("a.pdf", io.BytesIO(b"%PDF-1.4\\n"), "application/pdf"))],
        data={"tool": "not_a_real_tool"},
    )
    r2 = client.post(
        "/api/pdf-tools/inspect",
        files={"file": ("evil.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    r3 = client.post(
        "/api/pdf-tools/inspect",
        files={"file": ("fake.pdf", io.BytesIO(b"NOT_A_PDF_HEADER"), "application/pdf")},
    )
    loaded = [m for m in heavy if m in sys.modules]
    print(json.dumps({"s1": r1.status_code, "s2": r2.status_code, "s3": r3.status_code, "loaded": loaded}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert proc.returncode == 0, f"子行程執行失敗:\n{proc.stderr}"
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    res = json.loads(lines[-1])
    assert res["s1"] == 400
    assert res["s2"] == 400
    assert res["s3"] == 400
    assert res["loaded"] == [], f"無效 PDF 請求誤載入重型套件：{res['loaded']}"


def test_download_job_downgrades_scriptable_html_and_svg_mime(tmp_path: Path) -> None:
    with TestClient(app) as client:
        # 1) HTML 同格式精簡輸出下載：Content-Type 必須降級為 application/octet-stream
        r = client.post(
            "/api/jobs",
            files={"file": ("page.html", io.BytesIO(b"<!doctype html><html><body><h1>Hi</h1></body></html>"), "text/html")},
            data={"action": "compress", "target_format": "html"},
        )
        assert r.status_code == 202, r.text
        job_id = r.json()["job"]["id"]

        # 輪詢至完成（短文字檔案毫秒內完成）
        import time

        for _ in range(40):
            st = client.get(f"/api/jobs/{job_id}").json()["job"]
            if st["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        assert st["status"] == "done", st

        dl = client.get(f"/api/jobs/{job_id}/download")
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith("application/octet-stream")
        assert "attachment;" in dl.headers.get("content-disposition", "")
        assert dl.headers.get("x-content-type-options") == "nosniff"

        # 2) 驗證 .svg 輸出亦同樣降級為 application/octet-stream
        rec = job_queue.get_job(job_id)
        assert rec is not None and rec.output_path is not None
        svg_file = rec.job_dir / "out.svg"
        svg_file.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        rec.output_path = svg_file
        rec.output_filename = "out.svg"

        dl_svg = client.get(f"/api/jobs/{job_id}/download")
        assert dl_svg.status_code == 200
        assert dl_svg.headers["content-type"].startswith("application/octet-stream")


def test_storage_get_dir_count_ignores_symlinks_and_valid_pdf_tools_count(tmp_path: Path) -> None:
    assert len(VALID_PDF_TOOLS) == 40
    temp_root = tmp_path / "temp_jobs"
    external_dir = tmp_path / "outside"
    external_dir.mkdir()
    cfg = replace(default_settings, temp_dir=temp_root)
    mgr = TempStorageManager(cfg=cfg)
    mgr.create_job_dir("abcdef12")
    (temp_root / "link_out").symlink_to(external_dir, target_is_directory=True)
    assert mgr.get_dir_count() == 1
