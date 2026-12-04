"""零第三方依賴的 1C1G VPS 系統資源健康度遙測模組。

專為輕量容器與低階 VPS 設計：
- 直接讀取標準庫 resource / Linux /proc / cgroup v1 & v2，不引入 psutil。
- 實時回報主行程 RSS 記憶體、容器/系統 RAM、Swap、CPU 負載與運行時間。
- 驗證待機不變量（主行程絕不載入 rapidocr / onnxruntime）。
"""
from __future__ import annotations

import os
import resource
import sys
import time
from pathlib import Path
from typing import Any

APP_START_TIME = time.time()


def get_process_rss_mb() -> float:
    """回傳目前主 FastAPI Python 行程的實際常駐記憶體（MB）。"""
    # Linux 精準讀取 /proc/self/status 中的 VmRSS（當前即時值，而非歷史峰值）
    proc_status = Path("/proc/self/status")
    if proc_status.is_file():
        try:
            for line in proc_status.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(int(parts[1]) / 1024.0, 1)
        except OSError:
            pass

    # macOS / 其他 POSIX 回退：ru_maxrss（macOS 為 bytes，Linux 為 KB）
    try:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform == "darwin":
            return round(rss / (1024.0 * 1024.0), 1)
        return round(rss / 1024.0, 1)
    except Exception:
        return 0.0


def _read_int_file(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if raw.isdigit():
            return int(raw)
    except OSError:
        pass
    return None


def _get_cgroup_memory() -> tuple[int, int] | None:
    """於 Docker / 容器內讀取實際 cgroup 記憶體用量與上限（bytes）。"""
    # cgroup v2
    cur_v2 = _read_int_file(Path("/sys/fs/cgroup/memory.current"))
    max_v2 = _read_int_file(Path("/sys/fs/cgroup/memory.max"))
    if cur_v2 is not None and max_v2 is not None and 0 < max_v2 < (1 << 60):
        return cur_v2, max_v2

    # cgroup v1
    cur_v1 = _read_int_file(Path("/sys/fs/cgroup/memory/memory.usage_in_bytes"))
    max_v1 = _read_int_file(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
    if cur_v1 is not None and max_v1 is not None and 0 < max_v1 < (1 << 60):
        return cur_v1, max_v1
    return None


def _get_host_memory() -> dict[str, float | None]:
    mem_total_mb: float | None = None
    mem_used_mb: float | None = None
    swap_total_mb: float | None = None
    swap_used_mb: float | None = None

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        vals: dict[str, int] = {}
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ":" not in line:
                    continue
                k, _, rest = line.partition(":")
                tok = rest.strip().split()
                if tok and tok[0].isdigit():
                    vals[k] = int(tok[0])  # KB
            if "MemTotal" in vals:
                total_kb = vals["MemTotal"]
                avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
                mem_total_mb = round(total_kb / 1024.0, 1)
                mem_used_mb = round(max(0, total_kb - avail_kb) / 1024.0, 1)
            if "SwapTotal" in vals:
                st_kb = vals["SwapTotal"]
                sf_kb = vals.get("SwapFree", 0)
                swap_total_mb = round(st_kb / 1024.0, 1)
                swap_used_mb = round(max(0, st_kb - sf_kb) / 1024.0, 1)
        except OSError:
            pass
    else:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                mem_total_mb = round((pages * page_size) / (1024.0 * 1024.0), 1)
        except (ValueError, OSError, AttributeError):
            pass

    return {
        "mem_total_mb": mem_total_mb,
        "mem_used_mb": mem_used_mb,
        "swap_total_mb": swap_total_mb,
        "swap_used_mb": swap_used_mb,
    }


def get_system_health() -> dict[str, Any]:
    """回傳給管理控制台顯示的輕量 1C1G 系統資源遙測快照。"""
    rss_mb = get_process_rss_mb()
    cg = _get_cgroup_memory()
    host = _get_host_memory()

    if cg is not None:
        used_b, limit_b = cg
        mem_used_mb = round(used_b / (1024.0 * 1024.0), 1)
        mem_limit_mb = round(limit_b / (1024.0 * 1024.0), 1)
        mem_source = "cgroup"
    else:
        mem_used_mb = host["mem_used_mb"]
        mem_limit_mb = host["mem_total_mb"]
        mem_source = "host"

    mem_pct: float | None = None
    if mem_used_mb is not None and mem_limit_mb and mem_limit_mb > 0:
        mem_pct = round(min(100.0, (mem_used_mb / mem_limit_mb) * 100.0), 1)

    try:
        la = os.getloadavg()
        load_avg = [round(la[0], 2), round(la[1], 2), round(la[2], 2)]
    except (OSError, AttributeError):
        load_avg = None

    return {
        "process_rss_mb": rss_mb,
        "memory_used_mb": mem_used_mb,
        "memory_limit_mb": mem_limit_mb,
        "memory_pct": mem_pct,
        "memory_source": mem_source,
        "swap_used_mb": host["swap_used_mb"],
        "swap_total_mb": host["swap_total_mb"],
        "load_avg": load_avg,
        "cpu_count": os.cpu_count() or 1,
        "uptime_seconds": max(0, int(time.time() - APP_START_TIME)),
        "ocr_isolated": not ("rapidocr" in sys.modules or "onnxruntime" in sys.modules),
    }
