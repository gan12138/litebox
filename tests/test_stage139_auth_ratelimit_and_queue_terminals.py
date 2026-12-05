"""Stage 139: 限流跨視窗安全淘汰、精準 Retry-After 與佇列終止態（逾期／刪除／逾時／失敗）機密與進度清理回歸測試。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.auth import AuthManager, _MAX_RATE_BUCKETS
from app.config import settings as default_settings
from app.queue_manager import JobRecord, SerialJobQueue
from app.storage import TempStorageManager


def test_generic_rate_limit_global_sweep_preserves_longer_window_entries_and_exact_retry_after() -> None:
    mgr = AuthManager()
    now = time.time()

    # 預先埋入一個 600s 長視窗、已過 120s 的高頻封鎖桶，與超過上限的短暫探測鍵
    mgr._generic_limits["long:victim"] = [now - 120.0] * 10
    for i in range(_MAX_RATE_BUCKETS + 20):
        mgr._generic_limits[f"probe:{i}"] = [now - 10.0]

    # 以 60s 短視窗呼叫觸發全域淘汰，不可誤把 120s 前的 600s 桶當過期清光
    mgr.check_rate_limit("short:caller", limit=5, window_seconds=60)
    assert "long:victim" in mgr._generic_limits
    assert len(mgr._generic_limits["long:victim"]) == 10

    # 驗證 Retry-After 反映真實剩餘秒數（600 - 120 ≈ 480s，遠小於完整 600s）
    with pytest.raises(HTTPException) as exc_info:
        mgr.check_rate_limit("long:victim", limit=10, window_seconds=600)
    assert exc_info.value.status_code == 429
    ra = int((exc_info.value.headers or {})["Retry-After"])
    assert 470 <= ra <= 485


def test_queue_mark_expired_and_delete_zero_expires_and_scrub_secrets(tmp_path: Path) -> None:
    cfg = replace(default_settings, temp_dir=tmp_path / "tmp_jobs")
    storage = TempStorageManager(cfg=cfg)
    q = SerialJobQueue(cfg=cfg, storage=storage)

    def _seed(status: str) -> JobRecord:
        jid = q.new_job_id()
        jdir = storage.create_job_dir(jid)
        inp = jdir / "in.pdf"
        inp.write_bytes(b"%PDF-1.4")
        rec = JobRecord(
            id=jid,
            category="document",
            action="convert",
            original_filename="secret.pdf",
            source_ext="pdf",
            target_ext="docx",
            original_size=8,
            job_dir=jdir,
            input_path=inp,
            owner_id="user:1",
            status=status,
            expires_at=time.time() + 600,
            progress_detail="處理中 80%",
            options={"llm_config": {"api_key": "sk-secret"}, "pdf_password": "pw", "redact_terms": "SSN"},
        )
        q.jobs[jid] = rec
        return rec

    r1 = _seed("done")
    q.mark_expired(r1.id)
    assert r1.status == "expired"
    assert r1.expires_at == 0.0
    assert r1.progress_detail is None
    assert r1.to_dict()["remaining_seconds"] == 0
    assert "llm_config" not in r1.options and "pdf_password" not in r1.options and "redact_terms" not in r1.options

    r2 = _seed("done")
    assert q.delete_job(r2.id) is True
    assert r2.status == "deleted"
    assert r2.expires_at == 0.0
    assert r2.progress_detail is None
    assert r2.to_dict()["remaining_seconds"] == 0
    assert "llm_config" not in r2.options


def test_queue_clears_progress_detail_on_timeout_and_exception(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = replace(default_settings, temp_dir=tmp_path / "tmp_jobs", job_timeout_seconds=1)
        storage = TempStorageManager(cfg=cfg)
        q = SerialJobQueue(cfg=cfg, storage=storage)

        def _exec(job: JobRecord) -> dict:
            job.progress_detail = "正在編碼 65%"
            if job.action == "timeout_case":
                time.sleep(2.0)
            raise RuntimeError("模擬轉檔錯誤")

        q.start(_exec)
        try:
            # 1) 一般例外清除 progress_detail
            jid1 = q.new_job_id()
            d1 = storage.create_job_dir(jid1)
            f1 = d1 / "a.txt"
            f1.write_text("hi")
            j1 = JobRecord(
                id=jid1, category="document", action="err_case", original_filename="a.txt",
                source_ext="txt", target_ext="pdf", original_size=2, job_dir=d1, input_path=f1, owner_id="guest:1"
            )
            q.enqueue(j1)
            for _ in range(40):
                if j1.status in ("done", "error", "cancelled"):
                    break
                await asyncio.sleep(0.05)
            assert j1.status == "error"
            assert j1.progress_detail is None

            # 2) 逾時清除 progress_detail
            jid2 = q.new_job_id()
            d2 = storage.create_job_dir(jid2)
            f2 = d2 / "b.txt"
            f2.write_text("hi")
            j2 = JobRecord(
                id=jid2, category="document", action="timeout_case", original_filename="b.txt",
                source_ext="txt", target_ext="pdf", original_size=2, job_dir=d2, input_path=f2, owner_id="guest:1"
            )
            q.enqueue(j2)
            for _ in range(50):
                if j2.status in ("done", "error", "cancelled"):
                    break
                await asyncio.sleep(0.05)
            assert j2.status == "error"
            assert "逾時" in (j2.error or "")
            assert j2.progress_detail is None
        finally:
            await q.stop()

    asyncio.run(_run())
