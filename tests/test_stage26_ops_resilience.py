"""Stage 26 營運級觀測性、SQLite 完整性體檢與 Graceful Shutdown 防殭屍進程測試。"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient


def test_stage26_request_id_health_db_quick_check():
    from app.main import app
    from app.runtime_config import db

    assert db.quick_check() is True

    with TestClient(app) as client:
        # 1. 自動產生 12 碼 X-Request-ID
        r1 = client.get("/api/health")
        assert r1.status_code == 200
        assert r1.json() == {"status": "ok"}  # 匿名端點不洩漏任何內部細節
        rid1 = r1.headers.get("x-request-id")
        assert rid1 and len(rid1) == 12

        # 2. 接受安全格式的客戶端 X-Request-ID，並自動過濾非法標頭防 CRLF / 注入
        r2 = client.get("/api/health", headers={"X-Request-ID": "trace-2026_abc"})
        assert r2.headers.get("x-request-id") == "trace-2026_abc"

        r3 = client.get("/api/health", headers={"X-Request-ID": "bad id!!<script>"})
        assert r3.headers.get("x-request-id") != "bad id!!<script>"
        assert len(r3.headers.get("x-request-id") or "") == 12

        # 3. 管理員存取 /api/health 應含 db_ok 與 system_health
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        r_adm = client.get("/api/health")
        assert r_adm.status_code == 200
        body = r_adm.json()
        assert body["db_ok"] is True
        assert "system_health" in body


def test_stage26_graceful_shutdown_kills_active_subprocess_and_refunds_queued(tmp_path: Path):
    """驗證伺服器關機呼叫 job_queue.stop() 時，立即終止執行中子行程防殭屍進程，並退還排隊中任務配額。"""
    from dataclasses import replace
    from app.queue_manager import JobCancelledError, JobRecord, SerialJobQueue
    from app.storage import TempStorageManager
    from app.config import settings as default_settings

    cfg = replace(default_settings, temp_dir=tmp_path / "tmp")
    sm = TempStorageManager(cfg)
    jq = SerialJobQueue(cfg, sm)

    spawned_pids: list[int] = []
    refunded_ids: list[str] = []

    def _slow_exec(job: JobRecord):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=True,
        )
        spawned_pids.append(proc.pid)
        job.register_process(proc)
        try:
            while proc.poll() is None:
                if job.is_cancelled():
                    raise JobCancelledError("關機中止")
                time.sleep(0.05)
        finally:
            job.unregister_process(proc)
        return {"output_path": job.input_path, "output_filename": "x.txt", "engine_used": "test"}

    async def _run():
        jq.start(_slow_exec, on_cancel_queued=lambda j: refunded_ids.append(j.id))

        d1 = sm.create_job_dir("a" * 16)
        f1 = d1 / "in1.txt"
        f1.write_text("1")
        j1 = JobRecord(
            id="a" * 16, category="document", action="convert",
            original_filename="in1.txt", source_ext="txt", target_ext="pdf",
            original_size=1, job_dir=d1, input_path=f1, owner_id="u1",
        )
        d2 = sm.create_job_dir("b" * 16)
        f2 = d2 / "in2.txt"
        f2.write_text("2")
        j2 = JobRecord(
            id="b" * 16, category="document", action="convert",
            original_filename="in2.txt", source_ext="txt", target_ext="pdf",
            original_size=1, job_dir=d2, input_path=f2, owner_id="u2",
        )

        jq.enqueue(j1)
        jq.enqueue(j2)

        # 等到第一個子行程實際啟動
        deadline = time.time() + 5.0
        while not spawned_pids and time.time() < deadline:
            await asyncio.sleep(0.05)
        assert len(spawned_pids) == 1

        # 觸發優雅關機
        await jq.stop()

        # 等待 OS 回收 PID，確認 0 殭屍殘留
        pid = spawned_pids[0]
        await asyncio.sleep(0.15)
        alive = True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
        assert alive is False, f"關機後子行程 PID {pid} 仍存活！"
        assert "b" * 16 in refunded_ids

    asyncio.run(_run())
