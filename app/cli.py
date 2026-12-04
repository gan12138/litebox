"""輕匣 LiteBox 命令列啟動入口（`litebox` / `python -m app`）。"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import urllib.request
import webbrowser

__version__ = "3.0.0"


def _open_browser_when_ready(url: str, timeout: float = 12.0) -> None:
    health_url = f"{url.rstrip('/')}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def _cmd_check() -> int:
    from pathlib import Path

    from app.config import settings
    from app.converters import detect_capabilities
    from app.runtime_config import db, runtime_config
    from app.storage import storage_manager
    from app.system_health import get_system_health

    rt = runtime_config.get()
    caps = detect_capabilities()
    eng = caps["engines"]
    health = get_system_health()
    disk = storage_manager.get_disk_stats()
    db_ok = db.quick_check()
    db_file = Path(settings.db_path)
    wal_file = Path(f"{settings.db_path}-wal")
    db_kb = round(db_file.stat().st_size / 1024, 1) if db_file.is_file() else 0.0
    wal_kb = round(wal_file.stat().st_size / 1024, 1) if wal_file.is_file() else 0.0

    print(f"輕匣 LiteBox v{__version__} — 1C1G 系統環境與健康自檢")
    print("-" * 54)
    labels = [
        ("Apple HEIC / 照片 (pillow-heif)", eng["pillow_heif"]),
        ("AVIF / WebP 影像", eng["pillow_avif"] and eng["pillow_webp"]),
        ("FFmpeg 語音 / 影片 / Apple CAF", eng["ffmpeg"]),
        ("PyMuPDF / PDF 工具箱 / pdf2docx", eng["pymupdf"] and eng["pdf2docx"]),
        ("PP-OCRv6 離線辨識 (獨立子行程)", eng["rapidocr"]),
        ("LibreOffice Headless (完整 Office)", eng["libreoffice"]),
        ("Ghostscript (PDF 深度壓縮)", eng["ghostscript"]),
    ]
    for name, ok in labels:
        status = "就緒" if ok else "未安裝（啟用輕量備援）"
        print(f"  [{'OK' if ok else '--'}] {name:<36} {status}")
    print("-" * 54)
    ocr_tag = "已隔離（零常駐 ONNX）" if health["ocr_isolated"] else "警告：主行程已載入 ONNX"
    mem_str = (
        f"{health['memory_used_mb']} / {health['memory_limit_mb']} MB ({health['memory_pct']}% · {health['memory_source']})"
        if health["memory_used_mb"] is not None and health["memory_limit_mb"]
        else f"主機總記憶體 {health['memory_limit_mb'] or '未知'} MB"
    )
    print(f"  主行程 RSS：{health['process_rss_mb']} MB | OCR 記憶體隔離：{ocr_tag}")
    print(f"  記憶體概況：{mem_str} | CPU 核心數：{health['cpu_count']}")
    free_mb = round(disk["disk_free_bytes"] / (1024 * 1024), 1)
    print(f"  磁碟可用空間：{free_mb} MB | 暫存上限：{rt.max_temp_dir_mb} MB | TTL：{rt.file_ttl_minutes} 分鐘")
    db_status = "正常" if db_ok else "異常（請檢查）"
    print(f"  資料庫：{settings.db_path}（{db_status} · 主檔 {db_kb} KB / WAL {wal_kb} KB）")
    print(f"  訪客上限：{rt.guest_max_file_size_mb} MB（{rt.guest_daily_jobs} 次/日）| 會員上限：{rt.user_max_file_size_mb} MB（{rt.user_daily_jobs or '不限'} 次/日）")
    admin_info = f"已啟用（路徑：{settings.admin_path}）" if settings.admin_enabled else "已關閉（設 ADMIN_ENABLED=true 與 ADMIN_PASSWORD 開啟）"
    print(f"  專屬管理後台：{admin_info}")
    print(f"  代理 IP 信任：{settings.trust_proxy_headers} | 影片重編碼上限：{rt.video_max_duration_seconds}s")
    llm_info = f"{rt.llm_provider} / {rt.llm_model}" if rt.preset_llm_ready else "未預設（可於管理後台設定）"
    print(f"  預設 Vision LLM：{llm_info}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="litebox",
        description="輕匣 LiteBox — 專為 1C1G VPS 與個人使用打造的輕量文件、照片、語音轉檔壓縮工具箱",
    )
    parser.add_argument("-V", "--version", action="version", version=f"輕匣 LiteBox {__version__}")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "check"],
        help="serve（預設）：啟動網頁服務；check：檢查本機轉檔引擎與設定",
    )
    parser.add_argument("--host", default=None, help="監聽位址（預設 127.0.0.1，部署 VPS 可設 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="監聽埠號（預設讀 .env PORT 或 8000）")
    parser.add_argument("--no-open", action="store_true", help="啟動後不自動開啟瀏覽器")
    parser.add_argument("--reload", action="store_true", help="開發模式自動重載")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return _cmd_check()

    from app.config import settings

    host = args.host or os.environ.get("HOST") or "127.0.0.1"
    port = args.port or settings.port
    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"http://{browser_host}:{port}"

    print(f"輕匣 LiteBox v{__version__} 啟動中：{url}")
    if not args.no_open and host in ("127.0.0.1", "localhost", "0.0.0.0"):
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        workers=1,
        limit_concurrency=20,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
