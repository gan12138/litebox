from __future__ import annotations

import asyncio
import gc
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.config import Settings, settings as default_settings
from app.storage import TempStorageManager, storage_manager as default_storage


@dataclass
class JobRecord:
    id: str
    category: str
    action: str
    original_filename: str
    source_ext: str
    target_ext: str
    original_size: int
    job_dir: Path
    input_path: Path
    options: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"  # queued | processing | done | error | expired | deleted
    output_filename: str | None = None
    output_path: Path | None = None
    output_size: int | None = None
    engine_used: str | None = None
    note: str | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    expires_at: float = 0.0

    def to_dict(self, queue_position: int | None = None) -> dict[str, Any]:
        now = time.time()
        remaining = max(0, int(self.expires_at - now)) if self.expires_at else 0
        delta_pct: float | None = None
        if self.output_size is not None and self.original_size > 0:
            delta_pct = round(((self.output_size - self.original_size) / self.original_size) * 100, 1)
        return {
            "id": self.id,
            "status": self.status,
            "category": self.category,
            "action": self.action,
            "original_filename": self.original_filename,
            "source_ext": self.source_ext,
            "target_ext": self.target_ext,
            "original_size": self.original_size,
            "output_filename": self.output_filename,
            "output_size": self.output_size,
            "delta_pct": delta_pct,
            "engine_used": self.engine_used,
            "note": self.note,
            "error": self.error,
            "queue_position": queue_position,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "expires_at": self.expires_at,
            "remaining_seconds": remaining,
            "download_url": f"/api/jobs/{self.id}/download" if self.status == "done" else None,
        }


class QueueFullError(RuntimeError):
    """佇列等待任務已滿。"""


class SerialJobQueue:
    """專為 1C1G VPS 設計的單工排隊佇列：同一時間只執行 1 個轉檔任務，防記憶體爆衝。"""

    def __init__(
        self,
        cfg: Settings | None = None,
        storage: TempStorageManager | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self.storage = storage or default_storage
        self.jobs: dict[str, JobRecord] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=self.cfg.max_queue_size)
        self._pending_order: list[str] = []
        self._current_job_id: str | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._executor_fn: Callable[[JobRecord], dict[str, Any]] | None = None

    def start(self, executor_fn: Callable[[JobRecord], dict[str, Any]]) -> None:
        self._executor_fn = executor_fn
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop(), name="litebox-worker")

    async def stop(self) -> None:
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None

    def new_job_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def active_job_ids(self) -> set[str]:
        active = set(self._pending_order)
        if self._current_job_id:
            active.add(self._current_job_id)
        return active

    def enqueue(self, job: JobRecord) -> JobRecord:
        if self._queue.full():
            raise QueueFullError(
                f"目前排隊任務已達上限（{self.cfg.max_queue_size} 個），請等待現有任務完成後再上傳。"
            )
        job.expires_at = job.created_at + self.cfg.file_ttl_seconds
        self.jobs[job.id] = job
        self._pending_order.append(job.id)
        self._queue.put_nowait(job.id)
        return job

    def get_job(self, job_id: str) -> JobRecord | None:
        return self.jobs.get(job_id)

    def get_queue_position(self, job_id: str) -> int | None:
        if job_id == self._current_job_id:
            return 0
        try:
            return self._pending_order.index(job_id) + 1
        except ValueError:
            return None

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        ordered = sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)[:limit]
        return [j.to_dict(queue_position=self.get_queue_position(j.id)) for j in ordered]

    def get_queue_stats(self) -> dict[str, Any]:
        return {
            "processing": self._current_job_id is not None,
            "current_job_id": self._current_job_id,
            "queued_count": len(self._pending_order),
            "max_queue_size": self.cfg.max_queue_size,
        }

    def mark_expired(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if job and job.status in ("done", "error"):
            job.status = "expired"
            job.output_path = None

    def delete_job(self, job_id: str) -> bool:
        """手動刪除或閱後即焚：若任務未在執行中，立即清除磁碟檔案並更新狀態。"""
        job = self.jobs.get(job_id)
        if not job:
            return False
        if job_id == self._current_job_id:
            return False
        if job_id in self._pending_order:
            self._pending_order.remove(job_id)
        self.storage.delete_job_dir(job_id)
        job.status = "deleted"
        job.output_path = None
        return True

    def purge_all_idle(self) -> int:
        active = self.active_job_ids()
        removed = self.storage.purge_all(skip_job_ids=active)
        for jid, job in list(self.jobs.items()):
            if jid not in active:
                if job.status in ("done", "error"):
                    job.status = "deleted"
                    job.output_path = None
        self._prune_old_metadata()
        return removed

    def _prune_old_metadata(self, keep_max: int = 40) -> None:
        if len(self.jobs) <= keep_max:
            return
        active = self.active_job_ids()
        ordered = sorted(self.jobs.values(), key=lambda j: j.created_at)
        for job in ordered:
            if len(self.jobs) <= keep_max:
                break
            if job.id not in active and job.status in ("deleted", "expired", "error"):
                self.jobs.pop(job.id, None)

    async def _worker_loop(self) -> None:
        while True:
            job_id = await self._queue.get()
            try:
                if job_id in self._pending_order:
                    self._pending_order.remove(job_id)
                job = self.jobs.get(job_id)
                if not job or job.status in ("deleted", "expired"):
                    continue
                if self._executor_fn is None:
                    job.status = "error"
                    job.error = "轉檔引擎尚未初始化。"
                    continue

                self._current_job_id = job_id
                job.status = "processing"
                job.started_at = time.time()

                try:
                    result = await asyncio.wait_for(
                        asyncio.to_thread(self._executor_fn, job),
                        timeout=self.cfg.job_timeout_seconds,
                    )
                    output_path = Path(result["output_path"])
                    if not output_path.is_file():
                        raise RuntimeError("轉檔完成但找不到輸出檔案。")

                    job.output_path = output_path
                    job.output_filename = result.get("output_filename") or output_path.name
                    job.output_size = output_path.stat().st_size
                    job.engine_used = result.get("engine_used")
                    job.note = result.get("note")
                    job.status = "done"
                except asyncio.TimeoutError:
                    job.status = "error"
                    job.error = f"處理超過 {self.cfg.job_timeout_seconds} 秒逾時已中止，請縮小檔案或分批處理。"
                    self.storage.delete_job_dir(job_id)
                except Exception as exc:
                    job.status = "error"
                    job.error = str(exc) or "處理檔案時發生未知錯誤。"
                    self.storage.delete_job_dir(job_id)
                finally:
                    # 任務結束立刻抹除記憶體中的外部 API Key，絕不殘留
                    if job.options:
                        job.options.pop("llm_config", None)
                    # 轉檔完立刻刪除原始上傳檔，直接省下 50% 暫存空間！
                    if job.input_path and job.input_path != job.output_path:
                        try:
                            job.input_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    job.finished_at = time.time()
                    job.expires_at = job.finished_at + self.cfg.file_ttl_seconds
                    self._current_job_id = None
                    gc.collect()
                    self._prune_old_metadata()
            finally:
                self._queue.task_done()


job_queue = SerialJobQueue()
