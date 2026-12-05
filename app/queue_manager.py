from __future__ import annotations

import asyncio
import gc
import os
import re
import signal
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.config import Settings, settings as default_settings
from app.runtime_config import runtime_config
from app.storage import TempStorageManager, storage_manager as default_storage
from app.system_health import trim_process_memory

# 優先權數字越小越早執行（priority 模式下：管理員 > 註冊會員 > 訪客）
ROLE_PRIORITY = {
    "admin": 0,
    "user": 1,
    "guest": 2,
}

# 各分類冷啟動預設預估耗時（秒），用於計算共用排隊進度的預估等待時間
DEFAULT_CATEGORY_SECONDS = {
    "image": 4.0,
    "audio": 7.0,
    "document": 10.0,
    "video": 25.0,
}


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
    owner_id: str = ""
    owner_role: str = "guest"  # admin | user | guest
    owner_label: str = "訪客"  # 僅供管理端監控辨識（如 @alice 或 訪客），絕不對其他使用者公開
    priority: int = 2
    quota_key: str = ""
    quota_charge: dict[str, int] = field(default_factory=dict)  # {server_jobs, llm_jobs, llm_pages}
    quota_day: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"  # queued | processing | done | error | expired | deleted
    output_filename: str | None = None
    output_path: Path | None = None
    output_size: int | None = None
    engine_used: str | None = None
    note: str | None = None
    error: str | None = None
    progress_pct: int | None = None
    progress_detail: str | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    expires_at: float = 0.0
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _active_proc: Any = field(default=None, repr=False)
    _proc_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _quota_refunded: bool = field(default=False, repr=False)

    def scrub_secrets(self) -> None:
        """立即抹除記憶體中敏感選項（外部 API Key、PDF 密碼、塗黑個資清單），避免取消或結束後殘留。"""
        if self.options:
            self.options.pop("llm_config", None)
            self.options.pop("pdf_password", None)
            self.options.pop("redact_terms", None)

    def claim_refund_charge(self) -> dict[str, int] | None:
        """原子性單次領取待退還配額明細，確保任何併發取消／逾時／關機競態下最多退還一次。"""
        with self._proc_lock:
            if self._quota_refunded or not self.quota_charge:
                return None
            self._quota_refunded = True
            return dict(self.quota_charge)

    def register_process(self, proc: Any) -> None:
        with self._proc_lock:
            self._active_proc = proc
        if self.cancel_event.is_set():
            self.kill_active_process()

    def unregister_process(self, proc: Any | None = None) -> None:
        with self._proc_lock:
            if proc is None or self._active_proc is proc:
                self._active_proc = None

    def kill_active_process(self) -> bool:
        with self._proc_lock:
            proc = self._active_proc
        if proc is None:
            return False
        try:
            if proc.poll() is not None:
                return False
            if os.name == "posix" and getattr(proc, "pid", None):
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    try:
                        proc.wait(timeout=0.5)
                    except Exception:
                        pass
                    return True
                except ProcessLookupError:
                    return False
                except Exception:
                    pass
            proc.kill()
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
            return True
        except Exception:
            return False

    def request_cancel(self) -> None:
        self.cancel_event.set()
        self.kill_active_process()

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def to_dict(
        self,
        queue_position: int | None = None,
        estimated_wait_seconds: int | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        remaining = max(0, int(self.expires_at - now)) if self.expires_at else 0
        delta_pct: float | None = None
        if self.output_size is not None and self.original_size > 0:
            delta_pct = round(((self.output_size - self.original_size) / self.original_size) * 100, 1)
        elapsed_seconds: int | None = None
        if self.status == "processing" and self.started_at is not None:
            elapsed_seconds = max(0, int(now - self.started_at))
        elif self.started_at is not None and self.finished_at is not None:
            elapsed_seconds = max(0, int(self.finished_at - self.started_at))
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
            "progress_pct": self.progress_pct,
            "progress_detail": self.progress_detail,
            "elapsed_seconds": elapsed_seconds,
            "queue_position": queue_position,
            "estimated_wait_seconds": estimated_wait_seconds,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "expires_at": self.expires_at,
            "remaining_seconds": remaining,
            "download_url": f"/api/jobs/{self.id}/download" if self.status == "done" else None,
        }


class QueueFullError(RuntimeError):
    """全站共用佇列已滿，或該使用者同時排隊任務數已達上限。"""


class JobCancelledError(RuntimeError):
    """任務在執行期間被使用者或管理員主動中止。"""


class SerialJobQueue:
    """專為 1C1G VPS 設計的全站共用單工排隊引擎：

    - 全站所有訪客、會員與管理員共用單一背景執行進程（concurrency = 1），嚴守 1C1G 記憶體上限。
    - 支援兩種排隊模式即時熱切換：
      * fifo：先到先處理（純公平排隊）
      * priority：會員優先（管理員 > 註冊會員 > 訪客，同級內依提交時間先到先處理）
    - 內建單人同時排隊數量上限（防止單一使用者佔滿整個共用佇列）與滾動預估等待秒數。
    """

    def __init__(
        self,
        cfg: Settings | None = None,
        storage: TempStorageManager | None = None,
    ) -> None:
        self._custom_cfg = cfg is not None
        self.cfg = cfg or default_settings
        self.storage = storage or default_storage
        self.jobs: dict[str, JobRecord] = {}
        self._pending_order: list[str] = []
        self._current_job_id: str | None = None
        self._wake_event: asyncio.Event | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._worker_loop: asyncio.AbstractEventLoop | None = None
        self._executor_fn: Callable[[JobRecord], dict[str, Any]] | None = None
        self._on_cancel_queued: Callable[[JobRecord], None] | None = None
        self._on_job_failed: Callable[[JobRecord], None] | None = None
        self._recent_durations: dict[str, deque[float]] = {
            "image": deque(maxlen=10),
            "audio": deque(maxlen=10),
            "document": deque(maxlen=10),
            "video": deque(maxlen=10),
        }

    def _rt(self):
        return self.cfg if self._custom_cfg else runtime_config.get()

    def _queue_mode(self) -> str:
        return getattr(self._rt(), "queue_mode", "priority")

    def start(
        self,
        executor_fn: Callable[[JobRecord], dict[str, Any]],
        *,
        on_cancel_queued: Callable[[JobRecord], None] | None = None,
        on_job_failed: Callable[[JobRecord], None] | None = None,
    ) -> None:
        self._executor_fn = executor_fn
        self._on_cancel_queued = on_cancel_queued
        self._on_job_failed = on_job_failed
        self._worker_loop = asyncio.get_running_loop()
        self._wake_event = asyncio.Event()
        if self._pending_order:
            self._wake_event.set()
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop_run(), name="litebox-shared-queue")

    async def stop(self) -> None:
        """優雅關機：立即終止執行中的 FFmpeg／OCR 子行程群組避免殭屍進程，並退還尚未執行之排隊任務配額。"""
        # 1. 立即終止正在執行中的子行程（os.killpg SIGKILL），防止重啟期間子進程持續搶佔 1C1G CPU
        running_job = self.jobs.get(self._current_job_id) if self._current_job_id else None
        if running_job is not None:
            running_job.request_cancel()

        # 2. 退還仍在排隊等待但因關機中止的任務配額
        while self._pending_order:
            jid = self._pending_order.pop(0)
            pj = self.jobs.get(jid)
            if pj and pj.status == "queued":
                pj.status = "cancelled"
                pj.expires_at = 0.0
                pj.scrub_secrets()
                if self._on_cancel_queued:
                    try:
                        self._on_cancel_queued(pj)
                    except Exception:
                        pass
                self.storage.delete_job_dir(jid)

        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await asyncio.wait_for(self._worker_task, timeout=2.5)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

        # 若執行中任務於逾時前仍未完整走完 finally，補做最終機密抹除、退額（原子單次）與暫存清理
        if running_job is not None and running_job.status == "processing":
            running_job.status = "cancelled"
            running_job.finished_at = time.time()
            running_job.expires_at = 0.0
            running_job.scrub_secrets()
            self.storage.delete_job_dir(running_job.id)
            if self._on_job_failed:
                try:
                    self._on_job_failed(running_job)
                except Exception:
                    pass

        self._worker_task = None
        self._wake_event = None
        self._current_job_id = None

    def _signal_worker(self) -> None:
        ev = self._wake_event
        if ev is None:
            return
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        if self._worker_loop and self._worker_loop.is_running() and cur_loop is not self._worker_loop:
            self._worker_loop.call_soon_threadsafe(ev.set)
        else:
            ev.set()

    def new_job_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def active_job_ids(self) -> set[str]:
        active = set(self._pending_order)
        if self._current_job_id:
            active.add(self._current_job_id)
        return active

    def count_owner_active_jobs(self, owner_id: str) -> int:
        if not owner_id:
            return 0
        count = 0
        if self._current_job_id:
            cur = self.jobs.get(self._current_job_id)
            if cur and cur.owner_id == owner_id:
                count += 1
        for jid in self._pending_order:
            job = self.jobs.get(jid)
            if job and job.owner_id == owner_id:
                count += 1
        return count

    def _sort_pending(self) -> None:
        mode = self._queue_mode()
        if mode == "priority":
            self._pending_order.sort(
                key=lambda jid: (
                    self.jobs[jid].priority if jid in self.jobs else 99,
                    self.jobs[jid].created_at if jid in self.jobs else float("inf"),
                )
            )
        else:
            self._pending_order.sort(
                key=lambda jid: self.jobs[jid].created_at if jid in self.jobs else float("inf")
            )

    def reorder_pending(self) -> None:
        """管理端切換排隊模式（fifo / priority）後立即重新排列等待中的共用佇列。"""
        self._pending_order = [jid for jid in self._pending_order if jid in self.jobs and self.jobs[jid].status == "queued"]
        self._sort_pending()

    def _estimate_category_seconds(self, category: str) -> float:
        hist = self._recent_durations.get(category)
        if hist:
            return max(1.0, sum(hist) / len(hist))
        return DEFAULT_CATEGORY_SECONDS.get(category, 6.0)

    def _estimate_current_remaining(self) -> float:
        if not self._current_job_id:
            return 0.0
        cur = self.jobs.get(self._current_job_id)
        if not cur or cur.started_at is None:
            return 0.0
        est_total = self._estimate_category_seconds(cur.category)
        elapsed = max(0.0, time.time() - cur.started_at)
        return max(1.0, est_total - elapsed)

    def estimate_wait_for_job(self, job_id: str) -> int | None:
        if job_id == self._current_job_id:
            return 0
        try:
            idx = self._pending_order.index(job_id)
        except ValueError:
            return None
        wait = self._estimate_current_remaining()
        for ahead_id in self._pending_order[:idx]:
            ahead = self.jobs.get(ahead_id)
            if ahead:
                wait += self._estimate_category_seconds(ahead.category)
        return max(1, int(round(wait)))

    def estimate_wait_for_new(self, role: str = "guest") -> int:
        if not self._current_job_id and not self._pending_order:
            return 0
        wait = self._estimate_current_remaining()
        mode = self._queue_mode()
        my_prio = ROLE_PRIORITY.get(role, 2)
        for jid in self._pending_order:
            j = self.jobs.get(jid)
            if not j:
                continue
            if mode == "priority" and j.priority > my_prio:
                continue
            wait += self._estimate_category_seconds(j.category)
        return max(1, int(round(wait)))

    def enqueue(self, job: JobRecord, *, max_owner_pending: int = 0) -> JobRecord:
        rt = self._rt()
        # 1. 先檢查單一使用者的同時排隊上限（防單人佔滿全站共用佇列）
        if max_owner_pending > 0 and job.owner_role != "admin":
            own_active = self.count_owner_active_jobs(job.owner_id)
            if own_active >= max_owner_pending:
                if job.owner_role == "guest":
                    raise QueueFullError(
                        f"共用排隊模式下，訪客同時僅能排隊處理 {max_owner_pending} 筆任務，請等待目前任務完成後再提交（登入會員可排隊更多筆）。"
                    )
                raise QueueFullError(
                    f"你目前已有 {own_active} 筆任務在共用佇列中（個人上限 {max_owner_pending} 筆），請等待部分完成後再提交。"
                )

        # 2. 檢查全站共用佇列總上限（管理員允許緊急插隊不受總等待上限阻塞）
        if job.owner_role != "admin" and len(self._pending_order) >= rt.max_queue_size:
            raise QueueFullError(
                f"目前全站共用排隊任務已達上限（{rt.max_queue_size} 筆），請稍候片刻再提交。"
            )

        job.priority = ROLE_PRIORITY.get(job.owner_role, 2)
        job.expires_at = job.created_at + rt.file_ttl_seconds
        self.jobs[job.id] = job
        self._pending_order.append(job.id)
        self._sort_pending()
        self._signal_worker()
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

    def list_jobs(self, *, owner_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        items = self.jobs.values()
        if owner_id is not None:
            items = [j for j in items if j.owner_id == owner_id]
        ordered = sorted(items, key=lambda j: j.created_at, reverse=True)[:limit]
        return [
            j.to_dict(
                queue_position=self.get_queue_position(j.id),
                estimated_wait_seconds=self.estimate_wait_for_job(j.id),
            )
            for j in ordered
        ]

    def get_queue_stats(self, *, include_job_id: bool = False) -> dict[str, Any]:
        rt = self._rt()
        stats: dict[str, Any] = {
            "processing": self._current_job_id is not None,
            "queued_count": len(self._pending_order),
            "max_queue_size": rt.max_queue_size,
            "mode": self._queue_mode(),
        }
        if include_job_id:
            stats["current_job_id"] = self._current_job_id
        return stats

    def get_shared_queue_snapshot(
        self,
        *,
        viewer_owner_id: str = "",
        viewer_role: str = "guest",
        include_private: bool = False,
        max_owner_pending: int = 0,
    ) -> dict[str, Any]:
        """產生全站共用排隊進程的即時快照。

        隱私保護：
        - 當 include_private=False（一般訪客／會員）時，其他使用者的任務絕不回傳 job_id、檔名或帳號，
          僅回傳匿名分類、身分層級（管理員／會員／訪客）與預估秒數。
        - 自己的任務與管理端檢視（include_private=True）才顯示完整檔名與識別資訊。
        """
        rt = self._rt()
        now = time.time()
        mode = self._queue_mode()
        public_enabled = getattr(rt, "queue_public_status", True)

        current_slot: dict[str, Any] | None = None
        if self._current_job_id:
            cur = self.jobs.get(self._current_job_id)
            if cur:
                is_mine = bool(viewer_owner_id and cur.owner_id == viewer_owner_id)
                elapsed = max(0, int(now - cur.started_at)) if cur.started_at else 0
                rem_est = max(1, int(round(self._estimate_current_remaining())))
                current_slot = {
                    "is_mine": is_mine,
                    "category": cur.category,
                    "action": cur.action,
                    "owner_role": cur.owner_role,
                    "elapsed_seconds": elapsed,
                    "estimated_remaining_seconds": rem_est,
                }
                if is_mine or include_private:
                    current_slot["job_id"] = cur.id
                    current_slot["original_filename"] = cur.original_filename
                    current_slot["source_ext"] = cur.source_ext
                    current_slot["target_ext"] = cur.target_ext
                if include_private:
                    current_slot["owner_label"] = cur.owner_label

        waiting_slots: list[dict[str, Any]] = []
        my_first_position: int | None = None
        my_first_wait: int | None = None
        running_wait = self._estimate_current_remaining()

        for idx, jid in enumerate(self._pending_order):
            j = self.jobs.get(jid)
            if not j:
                continue
            pos = idx + 1
            est_wait = max(1, int(round(running_wait)))
            is_mine = bool(viewer_owner_id and j.owner_id == viewer_owner_id)
            if is_mine and my_first_position is None:
                my_first_position = pos
                my_first_wait = est_wait

            if public_enabled or is_mine or include_private:
                slot: dict[str, Any] = {
                    "position": pos,
                    "is_mine": is_mine,
                    "category": j.category,
                    "action": j.action,
                    "owner_role": j.owner_role,
                    "priority": j.priority,
                    "estimated_wait_seconds": est_wait,
                    "waiting_seconds": max(0, int(now - j.created_at)),
                }
                if is_mine or include_private:
                    slot["job_id"] = j.id
                    slot["original_filename"] = j.original_filename
                    slot["source_ext"] = j.source_ext
                    slot["target_ext"] = j.target_ext
                if include_private:
                    slot["owner_label"] = j.owner_label
                waiting_slots.append(slot)

            running_wait += self._estimate_category_seconds(j.category)

        return {
            "shared_worker": True,
            "mode": mode,
            "public_status_enabled": public_enabled,
            "processing": self._current_job_id is not None,
            "queued_count": len(self._pending_order),
            "total_active": (1 if self._current_job_id else 0) + len(self._pending_order),
            "max_queue_size": rt.max_queue_size,
            "my_active_count": self.count_owner_active_jobs(viewer_owner_id),
            "my_max_pending": max_owner_pending,
            "my_first_position": my_first_position,
            "my_first_wait_seconds": my_first_wait,
            "estimated_new_wait_seconds": self.estimate_wait_for_new(viewer_role),
            "current": current_slot if (public_enabled or include_private or (current_slot and current_slot["is_mine"])) else None,
            "waiting": waiting_slots,
        }

    def mark_expired(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if job and job.status in ("done", "error"):
            job.status = "expired"
            job.output_path = None
            job.expires_at = 0.0
            job.progress_detail = None
            job.scrub_secrets()

    def delete_job(self, job_id: str) -> bool:
        """手動刪除、取消排隊或閱後即焚：若任務仍在排隊中取消，自動觸發退還配額回呼。"""
        job = self.jobs.get(job_id)
        if not job:
            return False
        if job_id == self._current_job_id:
            return False
        was_queued = False
        if job_id in self._pending_order:
            self._pending_order.remove(job_id)
            was_queued = True
        self.storage.delete_job_dir(job_id)
        job.status = "deleted"
        job.output_path = None
        job.expires_at = 0.0
        job.progress_detail = None
        job.scrub_secrets()
        if was_queued and self._on_cancel_queued:
            try:
                self._on_cancel_queued(job)
            except Exception:
                pass
        return True

    def cancel_job(self, job_id: str, *, allow_running: bool = True) -> tuple[bool, str]:
        """取消排隊中任務（退額並刪除），或在 allow_running=True 時立即中止執行中的子行程釋放 1C1G 算力。"""
        job = self.jobs.get(job_id)
        if not job:
            return False, "not_found"
        if job.status == "queued":
            ok = self.delete_job(job_id)
            return ok, ("queued_cancelled" if ok else "conflict")
        if job_id == self._current_job_id and job.status == "processing":
            if not allow_running:
                return False, "running"
            job.progress_detail = "正在中止處理並釋放伺服器資源…"
            job.request_cancel()
            return True, "running_cancelling"
        return False, "not_cancellable"

    def purge_for_owner(self, owner_id: str) -> int:
        """僅清除指定擁有者名下所有非執行中、非排隊中的暫存任務，不影響其他使用者。"""
        active = self.active_job_ids()
        removed = 0
        for jid, job in list(self.jobs.items()):
            if job.owner_id != owner_id or jid in active:
                continue
            if self.storage.delete_job_dir(jid):
                removed += 1
            job.scrub_secrets()
            if job.status in ("done", "error", "expired", "cancelled"):
                job.status = "deleted"
                job.output_path = None
                job.expires_at = 0.0
        self._prune_old_metadata()
        return removed

    def purge_all_idle(self) -> int:
        active = self.active_job_ids()
        removed = self.storage.purge_all(skip_job_ids=active)
        for jid, job in list(self.jobs.items()):
            if jid not in active:
                job.scrub_secrets()
                if job.status in ("done", "error", "expired", "cancelled"):
                    job.status = "deleted"
                    job.output_path = None
                    job.expires_at = 0.0
        self._prune_old_metadata()
        return removed

    def _prune_old_metadata(self, keep_max: int = 60, hard_max: int = 240) -> None:
        now = time.time()
        active = self.active_job_ids()
        # 1. 即時將已過期的 done 任務轉為 expired 並回收暫存檔，不等 60 秒巡檢（保留 error 狀態供使用者查閱失敗原因）
        for jid, job in list(self.jobs.items()):
            if jid not in active and job.status == "done" and job.expires_at > 0 and now >= job.expires_at:
                job.status = "expired"
                job.output_path = None
                job.expires_at = 0.0
                self.storage.delete_job_dir(jid)

        if len(self.jobs) <= keep_max:
            return
        ordered = sorted(self.jobs.values(), key=lambda j: j.created_at)
        for job in ordered:
            if len(self.jobs) <= keep_max:
                break
            if job.id not in active and job.status in ("deleted", "expired", "error", "cancelled"):
                self.jobs.pop(job.id, None)

        # 2. 硬上限保護（防極端瞬間暴量任務導致記憶體字典無限膨脹）
        if len(self.jobs) > hard_max:
            for job in ordered:
                if len(self.jobs) <= hard_max:
                    break
                if job.id not in active and job.id in self.jobs:
                    self.storage.delete_job_dir(job.id)
                    self.jobs.pop(job.id, None)

    def _sanitize_job_error(self, raw_msg: str, job: JobRecord) -> str:
        """縱深防禦：確保任何例外訊息絕不外洩伺服器暫存目錄或家目錄路徑。"""
        msg = (raw_msg or "").strip()
        if not msg:
            return "處理檔案時發生未知錯誤。"
        candidates = [str(job.job_dir), str(self.storage.temp_dir)]
        for p in (job.job_dir, self.storage.temp_dir):
            try:
                candidates.append(str(p.resolve()))
            except OSError:
                pass
        for sensitive in sorted(set(candidates), key=len, reverse=True):
            if sensitive and sensitive in msg:
                msg = msg.replace(sensitive, "<temp>")
        msg = re.sub(
            r"(?:/(?:tmp|var/folders|private/var/folders|app/data/tmp|Users|home)/[^\s'\"`]+)",
            "<temp>",
            msg,
        )
        return msg[:400]

    def _pop_next_job_id(self) -> str | None:
        while self._pending_order:
            self._sort_pending()
            jid = self._pending_order.pop(0)
            job = self.jobs.get(jid)
            if job and job.status == "queued":
                return jid
        return None

    async def _worker_loop_run(self) -> None:
        assert self._wake_event is not None
        while True:
            job_id = self._pop_next_job_id()
            if job_id is None:
                self._wake_event.clear()
                # 二次檢查避免 clear 前瞬間入隊漏喚醒
                if self._pending_order:
                    continue
                await self._wake_event.wait()
                continue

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

            rt = self._rt()
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(self._executor_fn, job),
                    timeout=rt.job_timeout_seconds,
                )
                if job.is_cancelled():
                    raise JobCancelledError("任務已手動中止。")
                output_path = Path(result["output_path"])
                if not output_path.is_file():
                    raise RuntimeError("轉檔完成但找不到輸出檔案。")

                job.output_path = output_path
                job.output_filename = result.get("output_filename") or output_path.name
                job.output_size = output_path.stat().st_size
                job.engine_used = result.get("engine_used")
                job.note = result.get("note")
                job.progress_pct = 100
                job.progress_detail = None
                job.status = "done"

                # 記錄實際耗時供共用排隊預估等待時間使用
                dur = max(0.5, time.time() - job.started_at)
                if job.category in self._recent_durations:
                    self._recent_durations[job.category].append(dur)
            except JobCancelledError:
                job.status = "cancelled"
                job.error = "任務已手動中止並釋放伺服器資源。"
                job.progress_detail = None
                self.storage.delete_job_dir(job_id)
                if self._on_job_failed:
                    try:
                        self._on_job_failed(job)
                    except Exception:
                        pass
            except asyncio.TimeoutError:
                job.request_cancel()
                job.status = "error"
                job.error = f"處理超過 {rt.job_timeout_seconds} 秒逾時已中止，請縮小檔案或分批處理。"
                job.progress_detail = None
                self.storage.delete_job_dir(job_id)
                if self._on_job_failed:
                    try:
                        self._on_job_failed(job)
                    except Exception:
                        pass
            except Exception as exc:
                if job.is_cancelled():
                    job.status = "cancelled"
                    job.error = "任務已手動中止並釋放伺服器資源。"
                    job.progress_detail = None
                else:
                    job.status = "error"
                    job.error = self._sanitize_job_error(str(exc), job)
                    job.progress_detail = None
                self.storage.delete_job_dir(job_id)
                if self._on_job_failed:
                    try:
                        self._on_job_failed(job)
                    except Exception:
                        pass
            finally:
                job.unregister_process()
                # 任務結束立刻抹除記憶體中的外部 API Key、PDF 密碼與個資塗黑關鍵字，絕不殘留
                job.scrub_secrets()
                extra_paths: list[Path] = []
                if job.options:
                    extra_paths = [Path(p) for p in (job.options.pop("extra_input_paths", None) or [])]
                # 轉檔完立刻刪除所有原始上傳檔，直接省下 50% 以上暫存空間！
                out_resolved = None
                if job.output_path:
                    try:
                        out_resolved = job.output_path.resolve()
                    except OSError:
                        out_resolved = job.output_path
                for src_p in [job.input_path, *extra_paths]:
                    if not src_p:
                        continue
                    try:
                        src_resolved = src_p.resolve()
                    except OSError:
                        src_resolved = src_p
                    if src_p != job.output_path and (out_resolved is None or src_resolved != out_resolved):
                        try:
                            src_p.unlink(missing_ok=True)
                        except OSError:
                            pass
                job.finished_at = time.time()
                # 僅已完成可下載的任務保留 TTL 倒數；失敗／取消的任務已即時刪除暫存，remaining_seconds 歸零
                if job.status == "done":
                    job.expires_at = job.finished_at + self._rt().file_ttl_seconds
                else:
                    job.expires_at = 0.0
                self._current_job_id = None
                trim_process_memory()
                self._prune_old_metadata()


job_queue = SerialJobQueue()
