"""Stage 110 回歸測試：跨用戶嚴格隱私隔離、10 輪混合轉檔記憶體／暫存壓力測試與全套維運 CLI 閉環驗證。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pymupdf as fitz
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.storage import storage_manager
from app.system_health import get_system_health, trim_process_memory

ROOT = Path(__file__).resolve().parent.parent


def _make_pdf(text: str = "LiteBox Soak Page") -> bytes:
    doc = fitz.open()
    for i in range(2):
        page = doc.new_page(width=420, height=595)
        page.insert_text((36, 72), f"{text} #{i + 1}", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def _make_png() -> bytes:
    im = Image.new("RGB", (96, 64), (36, 99, 235))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _wait_job(client: TestClient, job_id: str, timeout_s: float = 10.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.04)
    raise AssertionError(f"Job {job_id} timed out")


def test_stage110_cross_user_strict_job_and_batch_isolation() -> None:
    """不同註冊會員之間必須嚴格隔離任務查詢、下載、批次打包、取消與刪除，絕不可越權存取。"""
    with TestClient(app) as client:
        # 1. 以管理員登入並建立兩名一般會員（免受註冊開放模式影響）
        r_adm = client.post(
            "/api/auth/login",
            json={
                "username": os.environ["ADMIN_USERNAME"],
                "password": os.environ["ADMIN_PASSWORD"],
                "admin_only": True,
            },
        )
        assert r_adm.status_code == 200, r_adm.text

        suffix = str(int(time.time() * 1000))[-6:]
        ua = f"soak_a_{suffix}"
        ub = f"soak_b_{suffix}"
        for uname in (ua, ub):
            rc = client.post(
                "/api/admin/users",
                json={"username": uname, "password": "MemberPass123!"},
            )
            assert rc.status_code == 201, rc.text

        client.post("/api/auth/logout")
        client.cookies.clear()

        # 2. 會員 A 登入、建立任務並等完成
        assert client.post("/api/auth/login", json={"username": ua, "password": "MemberPass123!"}).status_code == 200
        r_job = client.post(
            "/api/jobs",
            files={"file": ("secret_a.txt", io.BytesIO(b"Confidential A"), "text/plain")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_job.status_code == 202, r_job.text
        jid_a = r_job.json()["job"]["id"]
        done_a = _wait_job(client, jid_a)
        assert done_a["status"] == "done"

        # 3. 切換為會員 B，嘗試對會員 A 的任務做任何操作皆必須回傳 404（且列表不可見）
        client.post("/api/auth/logout")
        client.cookies.clear()
        assert client.post("/api/auth/login", json={"username": ub, "password": "MemberPass123!"}).status_code == 200

        b_jobs = client.get("/api/jobs").json()["jobs"]
        assert all(j["id"] != jid_a for j in b_jobs)
        assert client.get(f"/api/jobs/{jid_a}").status_code == 404
        assert client.get(f"/api/jobs/{jid_a}/download").status_code == 404
        assert client.post(f"/api/jobs/{jid_a}/cancel").status_code == 404
        assert client.delete(f"/api/jobs/{jid_a}").status_code == 404
        assert client.post("/api/jobs/download-batch", json={"job_ids": [jid_a]}).status_code == 404

        # 4. 切回會員 A 自己可正常下載並銷毀
        client.post("/api/auth/logout")
        client.cookies.clear()
        assert client.post("/api/auth/login", json={"username": ua, "password": "MemberPass123!"}).status_code == 200
        dl = client.get(f"/api/jobs/{jid_a}/download?delete_after=true")
        assert dl.status_code == 200 and dl.content.startswith(b"%PDF-")


def test_stage110_ten_cycle_mixed_soak_leaves_zero_temp_residue_and_ocr_isolated() -> None:
    """連續 10 輪混合轉檔與 PDF 工具壓力循環後，暫存目錄應零殘留且主行程維持 OCR 隔離。"""
    pdf_bytes = _make_pdf("Soak Stress")
    png_bytes = _make_png()

    with TestClient(app) as client:
        # 登入管理員避免訪客 15 次/日限制干擾多輪壓測
        r_adm = client.post(
            "/api/auth/login",
            json={
                "username": os.environ["ADMIN_USERNAME"],
                "password": os.environ["ADMIN_PASSWORD"],
                "admin_only": True,
            },
        )
        assert r_adm.status_code == 200

        client.post("/api/storage/purge")
        before_dirs = {p.name for p in storage_manager.temp_dir.iterdir() if p.is_dir()} if storage_manager.temp_dir.exists() else set()

        ops = [
            ("/api/jobs", {"file": ("a.txt", io.BytesIO(b"Soak TXT"), "text/plain")}, {"action": "convert", "target_format": "pdf"}),
            ("/api/jobs", {"file": ("b.html", io.BytesIO(b"<h1>Soak</h1><p>OK</p>"), "text/html")}, {"action": "convert", "target_format": "docx"}),
            ("/api/jobs", {"file": ("c.png", io.BytesIO(png_bytes), "image/png")}, {"action": "convert", "target_format": "webp"}),
            ("/api/pdf-tools", [("files", ("d.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "rotate", "rotate_angle": "90"}),
            ("/api/pdf-tools", [("files", ("e.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "watermark", "watermark_text": "SOAK"}),
            ("/api/pdf-tools", [("files", ("f.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "search_text", "search_terms": "Soak"}),
            ("/api/pdf-tools", [("files", ("g.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "contact_sheet", "contact_grid": "3x4"}),
            ("/api/pdf-tools", [("files", ("h.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "invert_dark_mode", "dark_style": "soft_slate"}),
            ("/api/pdf-tools", [("files", ("i.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "repair_clean"}),
            ("/api/pdf-tools", [("files", ("j.pdf", io.BytesIO(pdf_bytes), "application/pdf"))], {"tool": "strip_meta"}),
        ]

        for url, files_arg, data_arg in ops:
            r = client.post(url, files=files_arg, data=data_arg)
            assert r.status_code == 202, f"{url} {data_arg} failed: {r.status_code} {r.text}"
            jid = r.json()["job"]["id"]
            done = _wait_job(client, jid)
            assert done["status"] == "done", f"{url} {data_arg} job error: {done.get('error')}"
            dl = client.get(f"/api/jobs/{jid}/download?delete_after=true")
            assert dl.status_code == 200 and len(dl.content) > 10

        trim_process_memory()
        after_dirs = {p.name for p in storage_manager.temp_dir.iterdir() if p.is_dir()} if storage_manager.temp_dir.exists() else set()
        assert after_dirs == before_dirs, f"Orphan temp dirs leaked: {after_dirs - before_dirs}"

        health = get_system_health()
        assert health["ocr_isolated"] is True


def test_stage110_cli_ops_roundtrip_check_doctor_stats_optimize_purge() -> None:
    """端對端驗證 5 項核心維運 CLI（check / doctor / stats / db-optimize / purge）於隔離環境皆乾淨通過且零誤報。"""
    env = os.environ.copy()
    for args, check_fn in [
        (["check", "--json"], lambda d: d["healthy"] is True and d["health"]["ocr_isolated"] is True),
        (
            ["doctor", "--json"],
            lambda d: d["ok"] is True
            and d["fail_count"] == 0
            and any(c["key"] == "temp_dir_writable" and c["level"] == "ok" for c in d["checks"]),
        ),
        (["stats", "--json"], lambda d: "users" in d and "trend" in d),
        (["db-optimize", "--json"], lambda d: d["quick_check_ok"] is True),
        (["purge", "--json"], lambda d: d["ok"] is True and "purged_entries" in d),
    ]:
        proc = subprocess.run(
            [sys.executable, "-m", "app", *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0, f"CLI {args} failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        parsed = json.loads(proc.stdout)
        assert check_fn(parsed), f"CLI {args} unexpected output: {parsed}"
