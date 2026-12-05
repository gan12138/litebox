"""輕匣 LiteBox 命令列啟動入口（`litebox` / `python -m app`）。"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import stat
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

__version__ = "3.5.0"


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


def _read_linux_swap_mb() -> int | None:
    """於 Linux VPS 讀取 /proc/meminfo 之 SwapTotal（MB），非 Linux 回傳 None。"""
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("SwapTotal:"):
                parts = line.split()
                if len(parts) >= 2:
                    return round(int(parts[1]) / 1024)
    except OSError:
        return None
    return None


def _cmd_check(*, as_json: bool = False) -> int:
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
    try:
        db_kb = round(db_file.stat().st_size / 1024, 1)
    except OSError:
        db_kb = 0.0
    try:
        wal_kb = round(wal_file.stat().st_size / 1024, 1)
    except OSError:
        wal_kb = 0.0
    free_mb = round(disk["disk_free_bytes"] / (1024 * 1024), 1)
    healthy = bool(db_ok and health["ocr_isolated"])

    if as_json:
        payload = {
            "version": __version__,
            "healthy": healthy,
            "engines": eng,
            "health": health,
            "disk_free_mb": free_mb,
            "max_temp_dir_mb": rt.max_temp_dir_mb,
            "file_ttl_minutes": rt.file_ttl_minutes,
            "database": {
                "path": str(settings.db_path),
                "quick_check_ok": db_ok,
                "db_kb": db_kb,
                "wal_kb": wal_kb,
            },
            "admin_enabled": settings.admin_enabled,
            "trust_proxy_headers": settings.trust_proxy_headers,
            "video_max_duration_seconds": rt.video_max_duration_seconds,
            "preset_llm_ready": rt.preset_llm_ready,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if healthy else 1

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
    print(f"  磁碟可用空間：{free_mb} MB | 暫存上限：{rt.max_temp_dir_mb} MB | TTL：{rt.file_ttl_minutes} 分鐘")
    db_status = "正常" if db_ok else "異常（請檢查）"
    print(f"  資料庫：{settings.db_path}（{db_status} · 主檔 {db_kb} KB / WAL {wal_kb} KB）")
    print(f"  訪客上限：{rt.guest_max_file_size_mb} MB（{rt.guest_daily_jobs} 次/日）| 會員上限：{rt.user_max_file_size_mb} MB（{rt.user_daily_jobs or '不限'} 次/日）")
    admin_info = f"已啟用（路徑：{settings.admin_path}）" if settings.admin_enabled else "已關閉（設 ADMIN_ENABLED=true 與 ADMIN_PASSWORD 開啟）"
    print(f"  專屬管理後台：{admin_info}")
    print(f"  代理 IP 信任：{settings.trust_proxy_headers} | 影片重編碼上限：{rt.video_max_duration_seconds}s")
    llm_info = f"{rt.llm_provider} / {rt.llm_model}" if rt.preset_llm_ready else "未預設（可於管理後台設定）"
    print(f"  預設 Vision LLM：{llm_info}")
    return 0 if healthy else 1


def _cmd_db_backup(*, out_path: str | None = None, keep: int = 7, as_json: bool = False) -> int:
    from app.config import settings
    from app.runtime_config import db

    using_default_dir = not out_path
    if out_path:
        target = Path(out_path).expanduser().resolve()
    else:
        backup_dir = Path(settings.db_path).parent / "backups"
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"litebox-{stamp}.db"

    saved = db.backup_to_path(target)
    if using_default_dir and os.name == "posix":
        try:
            os.chmod(saved.parent, 0o700)
        except OSError:
            pass
    size_bytes = saved.stat().st_size if saved.is_file() else 0
    pruned: list[str] = []

    if using_default_dir and keep > 0:
        candidates = sorted(
            saved.parent.glob("litebox-*.db"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in candidates[keep:]:
            try:
                old.unlink()
                pruned.append(old.name)
            except OSError:
                pass

    if as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "backup_path": str(saved),
                    "size_bytes": size_bytes,
                    "pruned_count": len(pruned),
                    "pruned_files": pruned,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    print(f"[OK] SQLite 熱備份完成：{saved}（{round(size_bytes / 1024, 1)} KB，權限 0600，PRAGMA quick_check 通過）")
    if pruned:
        print(f"     已自動輪替清理 {len(pruned)} 份逾額舊備份（保留最新 {keep} 份）。")
    return 0


def _cmd_db_optimize(*, as_json: bool = False) -> int:
    from app.runtime_config import db

    res = db.optimize_and_vacuum()
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("quick_check_ok") else 1

    reclaimed_kb = round(res["reclaimed_bytes"] / 1024, 1)
    after_kb = round(res["after_bytes"] / 1024, 1)
    wal_kb = round(res["wal_after_bytes"] / 1024, 1)
    tag = "OK" if res["quick_check_ok"] else "FAIL"
    print(f"[{tag}] SQLite 壓實與 WAL 截斷完成：主檔 {after_kb} KB / WAL {wal_kb} KB（回收 {reclaimed_kb} KB）")
    return 0 if res["quick_check_ok"] else 1


def _cmd_db_restore(*, src_path: str | None, as_json: bool = False) -> int:
    """安全驗證並還原 SQLite 熱備份：先檢查表結構與 quick_check、自動留存還原前快照、清除殘留 WAL 防止覆寫損毀。"""
    import secrets
    import sqlite3
    from app.config import settings
    from app.runtime_config import db

    def _fail(msg: str) -> int:
        if as_json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] 還原中止：{msg}", file=sys.stderr)
        return 1

    if not src_path or not src_path.strip():
        return _fail("請透過 --from 指定要還原的 SQLite 備份檔路徑（例如 litebox db-restore --from data/db/backups/litebox-xxx.db）。")

    backup_file = Path(src_path).expanduser().resolve()
    target_db = Path(settings.db_path).resolve()
    if not backup_file.is_file():
        return _fail(f"找不到指定的備份檔：{backup_file}")
    if backup_file == target_db:
        return _fail("來源備份檔不可與目前作用中資料庫路徑相同。")

    def _open_ro_backup() -> sqlite3.Connection:
        # 若備份檔旁不存在 -wal（標準靜態備份檔），加上 immutable=1 即可在嚴格唯讀掛載（0500 目錄 / Docker :ro）免建 -shm 直接安全讀取
        has_wal = Path(f"{backup_file}-wal").is_file()
        query = "mode=ro" if has_wal else "mode=ro&immutable=1"
        try:
            return sqlite3.connect(f"file:{uri_path}?{query}", uri=True, timeout=10.0)
        except sqlite3.OperationalError:
            if has_wal:
                return sqlite3.connect(f"file:{uri_path}?mode=ro&immutable=1", uri=True, timeout=10.0)
            raise

    # 1. 驗證備份檔完整性與核心資料表存在
    required_tables = {"users", "system_settings", "daily_usage", "audit_logs"}
    uri_path = urllib.parse.quote(str(backup_file), safe="/:")
    try:
        conn = _open_ro_backup()
        try:
            qc = conn.execute("PRAGMA quick_check;").fetchone()
            if not qc or str(qc[0]).lower() != "ok":
                return _fail("備份檔 PRAGMA quick_check 未通過，檔案可能已損毀。")
            found_tables = {
                str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            missing = sorted(required_tables - found_tables)
            if missing:
                return _fail(f"此檔案不是有效的輕匣 LiteBox 資料庫（缺少資料表：{', '.join(missing)}）。")
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return _fail(f"無法開啟備份檔進行 SQLite 驗證：{exc}")

    # 2. 自動對現有資料庫建立還原前安全快照
    pre_snap: Path | None = None
    if target_db.is_file():
        snap_dir = target_db.parent / "backups"
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        pre_snap = db.backup_to_path(snap_dir / f"pre-restore-{stamp}.db")
        if os.name == "posix":
            try:
                os.chmod(snap_dir, 0o700)
            except OSError:
                pass

    # 3. 透過 SQLite 原生 backup API 原子寫入 0600 暫存檔，清除舊 -wal/-shm 後原子覆蓋
    target_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_restore = target_db.with_name(f".{target_db.name}.restore.{os.getpid()}.{secrets.token_hex(4)}")
    if os.name == "posix":
        try:
            fd = os.open(str(tmp_restore), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        except OSError:
            pass

    try:
        src_conn = _open_ro_backup()
        dst_conn = sqlite3.connect(str(tmp_restore), timeout=10.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
            qc2 = dst_conn.execute("PRAGMA quick_check;").fetchone()
            if not qc2 or str(qc2[0]).lower() != "ok":
                raise RuntimeError("還原後暫存資料庫完整性驗證失敗")
        finally:
            dst_conn.close()
            src_conn.close()
        if os.name == "posix":
            try:
                os.chmod(tmp_restore, 0o600)
            except OSError:
                pass
        for suffix in ("-wal", "-shm"):
            Path(f"{target_db}{suffix}").unlink(missing_ok=True)
        os.replace(tmp_restore, target_db)
    except Exception as exc:
        tmp_restore.unlink(missing_ok=True)
        return _fail(f"寫入還原檔失敗：{exc}")

    restored_ok = db.quick_check()
    payload = {
        "ok": restored_ok,
        "restored_from": str(backup_file),
        "target_db": str(target_db),
        "pre_restore_snapshot": str(pre_snap) if pre_snap else None,
        "quick_check_ok": restored_ok,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if restored_ok else 1

    print(f"[OK] SQLite 資料庫還原完成：{backup_file} → {target_db}（PRAGMA quick_check 通過）")
    if pre_snap:
        print(f"     已自動留存還原前安全快照：{pre_snap}")
    return 0 if restored_ok else 1


def _detect_system_cjk_font() -> str | None:
    """純標準函式庫偵測系統繁體中文字型，避免匯入 PyMuPDF／docx 增加主行程常駐記憶體。"""
    candidates = (
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    )
    for p in candidates:
        if Path(p).is_file():
            return p
    return None


def _cmd_doctor(*, as_json: bool = False) -> int:
    from app.config import settings
    from app.converters import detect_capabilities
    from app.runtime_config import db
    from app.storage import storage_manager
    from app.system_health import get_system_health

    checks: list[dict[str, Any]] = []

    def add(key: str, level: str, title: str, detail: str) -> None:
        checks.append({"key": key, "level": level, "title": title, "detail": detail})

    # 1. SQLite 完整性
    db_ok = db.quick_check()
    add(
        "sqlite_integrity",
        "ok" if db_ok else "fail",
        "SQLite 資料庫完整性",
        "PRAGMA quick_check 通過" if db_ok else "資料庫檢查異常，請立即執行熱備份並排查磁碟",
    )

    # 2. POSIX 資料庫與 .secret_key 權限＋密鑰熵值檢查
    db_file = Path(settings.db_path)
    if os.name == "posix" and db_file.is_file():
        mode = stat.S_IMODE(db_file.stat().st_mode)
        if mode & 0o077 == 0:
            add("db_permissions", "ok", "資料庫權限隔離", f"{db_file.name} 權限 {oct(mode)}（僅擁有者可讀寫）")
        else:
            add("db_permissions", "warn", "資料庫權限過寬", f"{db_file.name} 目前權限 {oct(mode)}，建議 chmod 600")
    key_file = db_file.parent / ".secret_key"
    if os.name == "posix" and key_file.is_file():
        kmode = stat.S_IMODE(key_file.stat().st_mode)
        if kmode & 0o077 != 0:
            add("secret_key_permissions", "warn", "簽章密鑰權限過寬", f".secret_key 權限 {oct(kmode)}，建議 chmod 600")
    if len(settings.app_secret_key or "") < 32:
        add("secret_key_strength", "warn", "簽章密鑰長度偏短", "APP_SECRET_KEY 少於 32 字元，建議改為 64 碼高熵十六進位字串")

    # 3. OCR 隔離、重型套件延遲載入與主行程 RSS
    health = get_system_health()
    add(
        "ocr_isolation",
        "ok" if health["ocr_isolated"] else "fail",
        "OCR 記憶體隔離",
        f"主行程 RSS {health['process_rss_mb']} MB，未常駐 ONNX"
        if health["ocr_isolated"]
        else "主行程意外載入 ONNX/RapidOCR，1C1G 可能面臨 OOM",
    )
    heavy_candidates = (
        "PIL",
        "pillow_heif",
        "pymupdf",
        "fitz",
        "pdf2docx",
        "rapidocr",
        "onnxruntime",
        "numpy",
        "cv2",
        "docx",
        "pptx",
    )
    heavy_loaded = [m for m in heavy_candidates if m in sys.modules]
    add(
        "lazy_heavy_isolation",
        "ok" if not heavy_loaded else "warn",
        "待機重型引擎延遲載入",
        "主行程冷啟動未預載 PIL／PyMuPDF／ONNX 等重型套件（極致省 RAM）"
        if not heavy_loaded
        else f"偵測到主行程預載重型套件：{', '.join(heavy_loaded)}",
    )
    rss = float(health["process_rss_mb"] or 0.0)
    add(
        "idle_rss",
        "ok" if rss < 120.0 else "warn",
        "主行程常駐記憶體",
        f"目前 {rss} MB（1C1G 建議閒置低於 120 MB）",
    )

    # 4. Linux Swap 建議（針對 ≤ 1.5 GB VPS）
    swap_mb = _read_linux_swap_mb()
    mem_limit = health.get("memory_limit_mb")
    if swap_mb is not None:
        if mem_limit and mem_limit <= 1536 and swap_mb < 512:
            add("linux_swap", "warn", "1C1G Swap 空間偏低", f"目前 Swap {swap_mb} MB，建議配置 1–2 GB Swap 防止大檔尖峰 OOM")
        else:
            add("linux_swap", "ok", "Linux Swap 配置", f"SwapTotal {swap_mb} MB")

    # 5. 磁碟空間與暫存目錄可寫性
    storage_manager.ensure_dir()
    temp_writable = os.access(storage_manager.temp_dir, os.W_OK | os.X_OK)
    add(
        "temp_dir_writable",
        "ok" if temp_writable else "fail",
        "暫存工作目錄權限",
        f"{storage_manager.temp_dir} 可正常讀寫"
        if temp_writable
        else f"{storage_manager.temp_dir} 無法寫入，請檢查容器掛載 UID/GID 權限",
    )
    disk = storage_manager.get_disk_stats()
    free_mb = round(disk["disk_free_bytes"] / (1024 * 1024), 1)
    add(
        "disk_free",
        "ok" if free_mb >= 500 else ("warn" if free_mb >= 150 else "fail"),
        "可用磁碟空間",
        f"剩餘 {free_mb} MB（低於 150 MB 將觸發 507 防爆碟保護）",
    )

    # 6. 核心轉檔引擎 & 繁中字型
    eng = detect_capabilities()["engines"]
    add(
        "ffmpeg_engine",
        "ok" if eng["ffmpeg"] else "warn",
        "FFmpeg 影音引擎",
        "已就緒（支援影片轉檔壓縮與音訊處理）" if eng["ffmpeg"] else "未偵測到 ffmpeg，影音轉檔將停用",
    )
    cjk_font = _detect_system_cjk_font()
    add(
        "cjk_font",
        "ok" if cjk_font else "warn",
        "繁體中文字型（PDF 浮水印／文件轉檔）",
        f"已偵測 {Path(cjk_font).name}" if cjk_font else "未偵測系統中文字型，建議安裝 fonts-noto-cjk",
    )

    # 7. 管理後台密碼強度提示
    if settings.admin_enabled:
        pw_len = len(settings.admin_password or "")
        add(
            "admin_security",
            "ok" if pw_len >= 12 else "warn",
            "專屬管理後台安全性",
            f"已啟用（{settings.admin_path}，初始密碼長度 {pw_len} 字元）"
            if pw_len >= 12
            else "管理密碼偏短（建議至少 12 字元以上高熵隨機字串）",
        )

    fail_count = sum(1 for c in checks if c["level"] == "fail")
    warn_count = sum(1 for c in checks if c["level"] == "warn")

    if as_json:
        print(
            json.dumps(
                {
                    "version": __version__,
                    "ok": fail_count == 0,
                    "fail_count": fail_count,
                    "warn_count": warn_count,
                    "checks": checks,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if fail_count == 0 else 1

    print(f"輕匣 LiteBox v{__version__} — 1C1G VPS 安全與可靠性深度診斷 (doctor)")
    print("-" * 60)
    tag_map = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    for c in checks:
        print(f"  [{tag_map[c['level']]}] {c['title']}：{c['detail']}")
    print("-" * 60)
    print(f"  總結：{len(checks) - fail_count - warn_count} 項正常 / {warn_count} 項建議 / {fail_count} 項異常")
    return 0 if fail_count == 0 else 1


def _cmd_stats(*, days: int = 7, as_json: bool = False) -> int:
    """極輕量 VPS 終端運維摘要：輸出會員數、近 N 日後端任務／AI 用量趨勢與最新 5 筆安全審計事件。"""
    from app.runtime_config import db

    n_days = max(1, min(30, int(days or 7)))
    users_summary = db.count_users()
    invites = db.list_invite_codes(limit=200)
    active_invites = sum(1 for inv in invites if inv.get("is_active"))
    trend = db.get_usage_trend(days=n_days)
    recent_audits = db.list_audit_logs(limit=5)
    total_jobs = sum(int(d.get("server_jobs", 0)) for d in trend)
    total_llm_pages = sum(int(d.get("llm_pages", 0)) for d in trend)
    total_upload_mb = round(sum(int(d.get("bytes_uploaded", 0)) for d in trend) / (1024 * 1024), 2)

    payload = {
        "version": __version__,
        "days": n_days,
        "users": users_summary,
        "invites_total": len(invites),
        "invites_active": active_invites,
        "totals": {
            "server_jobs": total_jobs,
            "llm_pages": total_llm_pages,
            "upload_mb": total_upload_mb,
        },
        "trend": trend,
        "recent_audits": recent_audits,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"輕匣 LiteBox v{__version__} — 近 {n_days} 日營運與安全摘要 (stats)")
    print("-" * 58)
    print(f"  帳號概況：總計 {users_summary.get('total', 0)}（啟用 {users_summary.get('active', 0)} / 管理員 {users_summary.get('admins', 0)}）")
    print(f"  邀請碼數：總計 {len(invites)}（有效啟用 {active_invites}）")
    print(f"  近 {n_days} 日累計：後端任務 {total_jobs} 筆 | 預設 AI {total_llm_pages} 頁 | 上傳流量 {total_upload_mb} MB")
    if recent_audits:
        print("-" * 58)
        print("  最新安全／管理事件：")
        for row in recent_audits:
            ts = datetime.datetime.fromtimestamp(row["created_at"]).strftime("%m-%d %H:%M")
            print(f"    [{ts}] {row['actor']} · {row['action']} · {row['detail'][:60]}")
    return 0


def _cmd_purge(*, as_json: bool = False) -> int:
    """離線／排程維運指令：清除全部閒置暫存檔並修剪超過 30 日之舊每日用量紀錄（零啟動 Web 伺服器）。"""
    from app.runtime_config import db
    from app.storage import storage_manager

    before_bytes = storage_manager.get_temp_usage_bytes()
    purged_entries = storage_manager.purge_all()
    after_bytes = storage_manager.get_temp_usage_bytes()
    pruned_usage = db.prune_old_usage(keep_days=30)
    reclaimed_bytes = max(0, before_bytes - after_bytes)

    payload = {
        "ok": True,
        "purged_entries": purged_entries,
        "reclaimed_bytes": reclaimed_bytes,
        "remaining_temp_bytes": after_bytes,
        "pruned_usage_rows": pruned_usage,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(
        f"[OK] 已清理 {purged_entries} 筆暫存目錄／檔案（釋放 {round(reclaimed_bytes / 1024, 1)} KB），"
        f"並修剪 {pruned_usage} 筆 30 日前過期用量紀錄。"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="litebox",
        description="輕匣 LiteBox — 專為 1C1G VPS 與個人使用打造的輕量文件、照片、語音、影片轉檔壓縮工具箱",
    )
    parser.add_argument("-V", "--version", action="version", version=f"輕匣 LiteBox {__version__}")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "check", "doctor", "stats", "purge", "db-backup", "db-restore", "db-optimize"],
        help="serve（預設）：啟動服務；check：引擎與健康自檢；doctor：1C1G 安全深度診斷；stats：近 N 日用量與安全摘要；purge：清理閒置暫存與過期紀錄；db-backup：熱備份資料庫；db-restore：安全驗證並還原備份；db-optimize：資料庫壓實與 WAL 截斷",
    )
    parser.add_argument("--host", default=None, help="監聽位址（預設 127.0.0.1，部署 VPS 可設 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="監聽埠號（預設讀 .env PORT 或 8000）")
    parser.add_argument("--no-open", action="store_true", help="啟動後不自動開啟瀏覽器")
    parser.add_argument("--reload", action="store_true", help="開發模式自動重載")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以結構化 JSON 輸出結果（適用 check / doctor / stats / purge / db-backup / db-restore / db-optimize）")
    parser.add_argument("--days", type=int, default=7, help="stats 統計天數（1–30，預設 7）")
    parser.add_argument("--out", default=None, help="db-backup 輸出路徑（省略時自動寫入 data/backups/ 並自動輪替）")
    parser.add_argument("--from", dest="restore_from", default=None, help="db-restore 來源備份檔路徑（自動先檢核結構並保留還原前快照）")
    parser.add_argument("--keep", type=int, default=7, help="db-backup 使用預設目錄時保留最新份數（預設 7，設 0 不刪舊檔）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        return _cmd_check(as_json=args.as_json)
    if args.command == "doctor":
        return _cmd_doctor(as_json=args.as_json)
    if args.command == "stats":
        return _cmd_stats(days=args.days, as_json=args.as_json)
    if args.command == "purge":
        return _cmd_purge(as_json=args.as_json)
    if args.command == "db-backup":
        return _cmd_db_backup(out_path=args.out, keep=args.keep, as_json=args.as_json)
    if args.command == "db-restore":
        return _cmd_db_restore(src_path=args.restore_from, as_json=args.as_json)
    if args.command == "db-optimize":
        return _cmd_db_optimize(as_json=args.as_json)

    from app.config import settings

    host = args.host or os.environ.get("HOST") or "127.0.0.1"
    port = args.port if args.port is not None else settings.port
    if not (1 <= int(port) <= 65535):
        print(f"[FAIL] 無效的監聽埠號：{port}（合法範圍 1–65535）", file=sys.stderr)
        return 2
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
        timeout_keep_alive=5,
        timeout_graceful_shutdown=10,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
