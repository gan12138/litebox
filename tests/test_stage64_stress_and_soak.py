"""Stage 64 多使用者併發排程、原子退額、記憶體機密抹除、暫存零殘留與 SQLite WAL 壓測。"""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from app.config import settings as base_settings
from app.db import Database
from app.queue_manager import JobRecord, SerialJobQueue
from app.storage import TempStorageManager


def _make_job(
    queue: SerialJobQueue,
    storage: TempStorageManager,
    *,
    owner_id: str,
    owner_role: str,
    created_at: float,
    options: dict | None = None,
) -> JobRecord:
    jid = queue.new_job_id()
    jdir = storage.create_job_dir(jid)
    in_p = jdir / "in_sample.txt"
    in_p.write_text("hello litebox", encoding="utf-8")
    return JobRecord(
        id=jid,
        category="document",
        action="convert",
        original_filename=f"{owner_role}_{jid[:4]}.txt",
        source_ext="txt",
        target_ext="pdf",
        original_size=13,
        job_dir=jdir,
        input_path=in_p,
        owner_id=owner_id,
        owner_role=owner_role,
        owner_label=owner_id,
        quota_key=f"q:{owner_id}",
        quota_charge={"server_jobs": 1, "llm_jobs": 0, "llm_pages": 0},
        options=dict(options or {}),
        created_at=created_at,
    )


def test_priority_fifo_reordering_privacy_and_zero_temp_leak(tmp_path: Path):
    cfg = replace(base_settings, temp_dir=tmp_path / "tmp", max_queue_size=20, file_ttl_minutes=5, job_timeout_seconds=10)
    storage = TempStorageManager(cfg)
    queue = SerialJobQueue(cfg=cfg, storage=storage)

    gate = threading.Event()
    started_first = threading.Event()
    executed_order: list[str] = []
    refunded_ids: list[str] = []

    def _executor(job: JobRecord) -> dict:
        executed_order.append(job.owner_role)
        if job.options.get("block"):
            started_first.set()
            gate.wait(timeout=3.0)
        out_p = job.job_dir / "out.pdf"
        out_p.write_bytes(b"%PDF-1.4\n%%EOF")
        return {"output_path": str(out_p), "output_filename": "out.pdf", "engine_used": "test"}

    def _refund(job: JobRecord) -> None:
        if job.claim_refund_charge():
            refunded_ids.append(job.id)

    async def _run() -> None:
        queue.start(_executor, on_cancel_queued=_refund, on_job_failed=_refund)
        try:
            t0 = time.time()
            # 1. 先塞一筆阻塞任務佔住單工 worker
            j_block = _make_job(queue, storage, owner_id="u_block", owner_role="guest", created_at=t0, options={"block": True})
            queue.enqueue(j_block)
            assert await asyncio.to_thread(started_first.wait, 2.0)

            # 2. 依序提交 guest → user → admin 與一筆含機密選項的待取消任務
            j_guest = _make_job(queue, storage, owner_id="g1", owner_role="guest", created_at=t0 + 1)
            j_user = _make_job(queue, storage, owner_id="u1", owner_role="user", created_at=t0 + 2)
            j_admin = _make_job(queue, storage, owner_id="a1", owner_role="admin", created_at=t0 + 3)
            j_secret = _make_job(
                queue,
                storage,
                owner_id="u2",
                owner_role="user",
                created_at=t0 + 4,
                options={"pdf_password": "top-secret-pw", "llm_config": {"api_key": "sk-123"}, "redact_terms": "身分證"},
            )
            queue.enqueue(j_guest)
            queue.enqueue(j_user)
            queue.enqueue(j_admin)
            queue.enqueue(j_secret)

            # 驗證跨使用者隱私隔離：訪客 g1 看共用佇列快照不得看見別人的檔名或 job_id
            snap = queue.get_shared_queue_snapshot(viewer_owner_id="g1", viewer_role="guest", include_private=False)
            for slot in snap["waiting"]:
                if not slot["is_mine"]:
                    assert "job_id" not in slot
                    assert "original_filename" not in slot
                    assert "owner_label" not in slot

            # 驗證 priority 排程順序：admin -> user -> user(secret) -> guest
            assert queue._pending_order == [j_admin.id, j_user.id, j_secret.id, j_guest.id]

            # 取消排隊中的 j_secret，驗證：立即抹除記憶體機密＋刪除暫存目錄＋只退一次額度
            ok, state = queue.cancel_job(j_secret.id)
            assert ok and state == "queued_cancelled"
            assert "pdf_password" not in j_secret.options
            assert "llm_config" not in j_secret.options
            assert "redact_terms" not in j_secret.options
            assert not j_secret.job_dir.exists()
            # 重複呼叫 refund 必須被 claim_refund_charge() 攔截（最多退一次）
            _refund(j_secret)
            assert refunded_ids == [j_secret.id]

            # 同時對執行中任務呼叫 cancel_job，模擬「快完成瞬間被取消」競態
            ok_r, st_r = queue.cancel_job(j_block.id)
            assert ok_r and st_r == "running_cancelling"
            gate.set()

            # 等待所有任務排乾
            for _ in range(100):
                if queue.get_queue_stats()["queued_count"] == 0 and not queue.get_queue_stats()["processing"]:
                    break
                await asyncio.sleep(0.02)

            # j_block 在執行完成前已被取消，不應變成 done，應為 cancelled 且目錄已清空、已退額一次
            assert j_block.status == "cancelled"
            assert not j_block.job_dir.exists()
            assert refunded_ids.count(j_block.id) == 1

            # 其餘三筆依 priority 順序執行：admin -> user -> guest，且原始輸入檔已被刪除
            assert executed_order == ["guest", "admin", "user", "guest"]
            for j in (j_admin, j_user, j_guest):
                assert j.status == "done"
                assert not j.input_path.exists()
                assert j.output_path is not None and j.output_path.exists()
                queue.delete_job(j.id)
                assert not j.job_dir.exists()

            # 暫存資料夾應為 100% 乾淨零殘留
            assert list(storage.temp_dir.iterdir()) == []
        finally:
            await queue.stop()

    asyncio.run(_run())


def test_sqlite_wal_concurrent_quota_and_audit_soak(tmp_path: Path):
    db = Database(tmp_path / "soak.db", secret_key="stage64-soak-secret")

    def _worker(i: int) -> bool:
        ok, _ = db.try_consume_quota(
            "soak_user",
            daily_jobs_limit=30,
            use_preset_llm=False,
            llm_pages=0,
            daily_llm_jobs_limit=0,
            daily_llm_pages_limit=0,
            global_daily_llm_pages_limit=0,
        )
        db.log_audit(f"w{i}", "soak_event", detail=f"idx={i}", ip="127.0.0.1")
        return ok

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(45)))

    # 45 次併發搶 30 筆配額：必須精準放行 30 次、拒絕 15 次，零鎖死錯誤！
    assert sum(1 for r in results if r) == 30
    assert sum(1 for r in results if not r) == 15
    usage = db.get_daily_usage("soak_user")
    assert usage["server_jobs"] == 30

    # 退還 5 次後應精準為 25，且永不小於 0
    db.refund_usage("soak_user", server_jobs=5)
    assert db.get_daily_usage("soak_user")["server_jobs"] == 25
    db.refund_usage("soak_user", server_jobs=999)
    assert db.get_daily_usage("soak_user")["server_jobs"] == 0
    assert db.quick_check() is True
