from __future__ import annotations

import concurrent.futures
import io
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.converters import detect_capabilities, find_ffmpeg
from app.main import app
from app.queue_manager import job_queue
from app.runtime_config import db as app_db
from app.storage import storage_manager
from app.system_health import get_system_health


@pytest.fixture(scope="module")
def admin_client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_1c1g_ocr_isolation_and_audit_log_bounded_cap(admin_client: TestClient):
    # 1. 驗證主 FastAPI 行程始終未匯入 rapidocr / onnxruntime（守住 ~55 MB 待機記憶體不變量）
    caps = detect_capabilities()
    assert caps["engines"]["rapidocr"] is True
    assert "rapidocr" not in sys.modules
    assert "onnxruntime" not in sys.modules
    health = get_system_health()
    assert health["ocr_isolated"] is True

    # 2. 驗證審計日誌嚴格受 500 筆上限裁剪，永不撐爆 1C1G 硬碟
    for i in range(540):
        app_db.log_audit("stress", "burst_event", f"entry #{i}", "127.0.0.1", max_rows=500)

    conn = sqlite3.connect(str(app_db.db_path))
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
        assert cnt <= 500, f"審計日誌應限制於 500 筆以內，實際：{cnt}"
    finally:
        conn.close()


def test_concurrent_burst_enforces_strict_single_worker_concurrency(admin_client: TestClient, monkeypatch):
    """模擬多執行緒瞬間併發提交 6 筆任務，驗證單工佇列尖峰併發恆等於 1、全數成功且無暫存洩漏。"""
    active_now = 0
    peak_active = 0
    lock = threading.Lock()
    orig_exec = job_queue._executor_fn
    assert orig_exec is not None

    def _tracked_exec(job):
        nonlocal active_now, peak_active
        with lock:
            active_now += 1
            if active_now > peak_active:
                peak_active = active_now
        try:
            time.sleep(0.05)
            return orig_exec(job)
        finally:
            with lock:
                active_now -= 1

    monkeypatch.setattr(job_queue, "_executor_fn", _tracked_exec)

    buf = io.BytesIO()
    Image.new("RGB", (120, 90), (40, 120, 190)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    def _submit_one(idx: int) -> str:
        r = admin_client.post(
            "/api/jobs",
            files={"file": (f"burst_{idx}.png", png_bytes, "image/png")},
            data={"action": "convert", "target_format": "webp"},
        )
        assert r.status_code == 202, r.text
        return r.json()["job"]["id"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        job_ids = list(pool.map(_submit_one, range(6)))

    deadline = time.time() + 20.0
    for jid in job_ids:
        while time.time() < deadline:
            st = admin_client.get(f"/api/jobs/{jid}").json()["job"]["status"]
            if st == "done":
                break
            assert st != "error"
            time.sleep(0.05)
        dl = admin_client.get(f"/api/jobs/{jid}/download?delete_after=true")
        assert dl.status_code == 200

    assert peak_active == 1, f"1C1G 單工排隊尖峰併發數必須嚴格為 1，實際：{peak_active}"
    # 確認閱後即焚後所有該批暫存目錄皆已刪除
    for jid in job_ids:
        assert not (storage_manager.temp_dir / jid).exists()


def test_real_ffmpeg_subprocess_cancel_leaves_zero_orphan_process(admin_client: TestClient, tmp_path: Path):
    """對真實執行中的 FFmpeg 影片轉碼子行程送出取消，驗證 2 秒內徹底中止、子行程已死且暫存目錄已清除。"""
    ff = find_ffmpeg()
    assert ff, "FFmpeg 應可用"

    # 產生一段 8 秒測試影片並轉為較吃計算量的 1080p WebM，確保能精準攔截在執行中狀態
    src_mp4 = tmp_path / "cancel_target.mp4"
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=8:size=1280x720:rate=24",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(src_mp4),
        ],
        check=True,
    )

    r_sub = admin_client.post(
        "/api/jobs",
        files={"file": ("cancel_target.mp4", src_mp4.read_bytes(), "video/mp4")},
        data={"action": "convert", "target_format": "webm", "preset": "high"},
    )
    assert r_sub.status_code == 202, r_sub.text
    jid = r_sub.json()["job"]["id"]
    job_obj = job_queue.get_job(jid)
    assert job_obj is not None

    # 等待 FFmpeg 子行程啟動註冊
    proc_ref = None
    deadline = time.time() + 10.0
    while time.time() < deadline:
        with job_obj._proc_lock:
            if job_obj._active_proc is not None:
                proc_ref = job_obj._active_proc
                break
        if job_obj.status in ("done", "error", "cancelled"):
            break
        time.sleep(0.03)

    if proc_ref is not None:
        r_cancel = admin_client.post(f"/api/jobs/{jid}/cancel")
        assert r_cancel.status_code == 200
        # 驗證 2.5 秒內任務狀態轉為 cancelled 且 FFmpeg 子行程已完全終止
        stop_deadline = time.time() + 2.5
        while time.time() < stop_deadline:
            if job_obj.status == "cancelled" and proc_ref.poll() is not None:
                break
            time.sleep(0.05)
        assert job_obj.status == "cancelled"
        assert proc_ref.poll() is not None, "FFmpeg 子行程未在取消後立即終止（孤兒進程風險）"
        assert not (storage_manager.temp_dir / jid).exists()
    else:
        # 極高速機器上若已完成，也確保無異常與可清理
        assert job_obj.status == "done"
        admin_client.delete(f"/api/jobs/{jid}")
