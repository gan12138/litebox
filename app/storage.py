from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Iterable

from fastapi import UploadFile

from app.config import Settings, settings as default_settings
from app.runtime_config import runtime_config

CHUNK_SIZE = 256 * 1024  # 256 KB 串流讀寫，避免低階 VPS 瞬間吃光記憶體
_UNSAFE_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]+')
_SAFE_JOB_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")


class StorageFullError(RuntimeError):
    """暫存空間或磁碟剩餘容量不足。"""


class FileTooLargeError(ValueError):
    """單一檔案超出允許大小上限。"""


_EXEC_BIN_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"#!",
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
)

_HTML_OR_SCRIPT_PREFIXES = (
    b"<!doctype html",
    b"<html",
    b"<script",
    b"<?php",
)

_WIN_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


_AMR_VALID_PREFIXES = (
    b"#!AMR\n",
    b"#!AMR-WB\n",
    b"#!AMR_MC1.0\n",
    b"#!AMR-WB_MC1.0\n",
)


def validate_file_magic(path: Path, normalized_ext: str) -> None:
    """輕量級檔案標頭檢驗（僅讀前 4 KB），攔截偽造副檔名的可執行檔／腳本／損毀檔。"""
    try:
        with path.open("rb") as fp:
            head = fp.read(4096)
    except OSError:
        raise ValueError("無法讀取上傳的檔案內容。")
    if not head:
        raise ValueError("上傳的檔案內容為空。")

    ext = normalized_ext.lower().lstrip(".")
    # RFC 4867 標準 AMR 語音檔以 #!AMR\n 開頭，須於 Shebang 封殺規則前精準識別放行
    is_valid_amr = ext == "amr" and head.startswith(_AMR_VALID_PREFIXES)
    for bad in _EXEC_BIN_PREFIXES:
        if bad == b"#!" and is_valid_amr:
            continue
        if head.startswith(bad):
            raise ValueError(f"偵測到不合法的可執行檔或腳本內容，無法以 .{ext.upper()} 格式處理。")

    # 先剝除 UTF-8 BOM 再比對腳本／網頁標頭，阻斷以 BOM 前綴繞過 <?php / <script 偵測
    bom_stripped = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    stripped_low = bom_stripped.lstrip().lower()
    for bad in _HTML_OR_SCRIPT_PREFIXES:
        if stripped_low.startswith(bad):
            # 合法 .html/.htm 允許 <!doctype html / <html，但仍攔截 PHP 與非 HTML 檔偽裝
            if ext in ("html", "htm") and bad in (b"<!doctype html", b"<html"):
                continue
            raise ValueError(f"檔案內容為網頁／腳本而非有效的 .{ext.upper()} 檔案，已攔截。")

    if ext == "pdf":
        if b"%PDF-" not in head[:1024]:
            raise ValueError("此檔案缺少有效的 PDF 檔頭（%PDF-），可能已損毀或副檔名不符。")
    elif ext in ("docx", "pptx"):
        if not head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise ValueError(f"此檔案不是有效的 .{ext.upper()}（OOXML）封裝格式，可能已損毀或副檔名不符。")
    elif ext == "png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("此檔案不是有效的 PNG 影像檔頭。")
    elif ext in ("jpg", "jpeg"):
        if not head.startswith(b"\xff\xd8\xff"):
            raise ValueError("此檔案不是有效的 JPEG 影像檔頭。")
    elif ext == "gif":
        if not head.startswith((b"GIF87a", b"GIF89a")):
            raise ValueError("此檔案不是有效的 GIF 影像檔頭。")
    elif ext == "webp":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            raise ValueError("此檔案不是有效的 WebP 影像檔頭。")
    elif ext == "bmp":
        if not head.startswith(b"BM"):
            raise ValueError("此檔案不是有效的 BMP 影像檔頭。")
    elif ext in ("tiff", "tif"):
        if not head.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
            raise ValueError("此檔案不是有效的 TIFF 影像檔頭。")
    elif ext == "ico":
        if not head.startswith((b"\x00\x00\x01\x00", b"\x00\x00\x02\x00")):
            raise ValueError("此檔案不是有效的 ICO 圖示檔頭。")
    elif ext == "svg":
        if b"<svg" not in stripped_low:
            raise ValueError("此檔案缺少有效的 SVG 標籤（<svg），可能不是有效的向量圖檔。")
    elif ext == "wav":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
            raise ValueError("此檔案不是有效的 WAV 音訊檔頭。")
    elif ext == "avi":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"AVI "):
            raise ValueError("此檔案不是有效的 AVI 影片檔頭。")
    elif ext == "flac":
        if not head.startswith(b"fLaC"):
            raise ValueError("此檔案不是有效的 FLAC 音訊檔頭。")
    elif ext in ("ogg", "opus"):
        if not head.startswith(b"OggS"):
            raise ValueError(f"此檔案不是有效的 .{ext.upper()}（Ogg）音訊檔頭。")
    elif ext in ("webm", "mkv"):
        if not head.startswith(b"\x1a\x45\xdf\xa3"):
            raise ValueError(f"此檔案不是有效的 .{ext.upper()}（EBML／Matroska）封裝檔頭。")
    elif ext in ("mp4", "m4a", "m4v", "mov", "3gp", "heic", "heif", "avif"):
        if len(head) < 12 or head[4:8] not in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"):
            raise ValueError(f"此檔案不是有效的 .{ext.upper()}（ISO BMFF）封裝檔頭。")
    elif ext == "amr":
        if not is_valid_amr:
            raise ValueError("此檔案不是有效的 AMR（RFC 4867）語音檔頭。")
    elif ext == "caf":
        if not head.startswith(b"caff"):
            raise ValueError("此檔案不是有效的 Apple CAF 語音檔頭。")
    elif ext in ("aiff", "aif"):
        if not (len(head) >= 12 and head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC")):
            raise ValueError("此檔案不是有效的 AIFF 音訊檔頭。")
    elif ext == "flv":
        if not head.startswith(b"FLV"):
            raise ValueError("此檔案不是有效的 FLV 影片檔頭。")
    elif ext == "wmv":
        if not head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
            raise ValueError("此檔案不是有效的 WMV（ASF）影片檔頭。")


def sanitize_filename(filename: str, fallback: str = "file") -> str:
    """保留 Unicode（含繁體中文）檔名，徹底清除路徑穿越、Null Byte、Windows 保留名稱與超長位元組。"""
    raw = str(filename or fallback).replace("\x00", "").replace("\\", "/")
    base = raw.rsplit("/", 1)[-1]
    cleaned = _UNSAFE_CHARS_RE.sub("_", base).strip(" .")
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = fallback
    stem = Path(cleaned).stem.strip(" .") or fallback
    suffix = Path(cleaned).suffix[:16].lower()
    if stem.upper() in _WIN_RESERVED_STEMS:
        stem = f"_{stem}"
    # 嚴格依 UTF-8 位元組長度截斷（≤ 150 bytes），防止大量 4-byte Emoji 觸發 Linux ext4 ENAMETOOLONG
    encoded = stem.encode("utf-8")
    if len(encoded) > 150:
        stem = encoded[:150].decode("utf-8", errors="ignore").rstrip(" .") or fallback
    return f"{stem}{suffix}"


class TempStorageManager:
    """三層防爆暫存管理器：啟動清空、TTL 定時巡檢、上傳前容量閘道。"""

    def __init__(self, cfg: Settings | None = None) -> None:
        self._custom_cfg = cfg is not None
        self.cfg = cfg or default_settings
        self.temp_dir = self.cfg.temp_dir
        self.ensure_dir()

    def _rt(self):
        return self.cfg if self._custom_cfg else runtime_config.get()

    def ensure_dir(self) -> None:
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_job_dir(self, job_id: str) -> Path:
        if not _SAFE_JOB_ID_RE.match(job_id):
            raise ValueError("無效的任務編號。")
        candidate = (self.temp_dir / job_id).resolve()
        if candidate.parent != self.temp_dir.resolve():
            raise ValueError("非法的暫存路徑。")
        return candidate

    def create_job_dir(self, job_id: str) -> Path:
        self.ensure_dir()
        job_dir = self._resolve_job_dir(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_dir

    def delete_job_dir(self, job_id: str) -> bool:
        try:
            job_dir = self._resolve_job_dir(job_id)
        except ValueError:
            return False
        if not job_dir.exists():
            return False
        shutil.rmtree(job_dir, ignore_errors=True)
        return True

    def purge_all(self, skip_job_ids: Iterable[str] = ()) -> int:
        """清除暫存資料夾內所有非執行中的子目錄與殘留檔案。"""
        self.ensure_dir()
        skip_set = set(skip_job_ids)
        removed = 0
        for entry in list(self.temp_dir.iterdir()):
            if entry.name in skip_set:
                continue
            try:
                if entry.is_symlink():
                    entry.unlink(missing_ok=True)
                elif entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
        return removed

    def get_temp_usage_bytes(self) -> int:
        self.ensure_dir()
        total = 0
        for root, _, files in os.walk(self.temp_dir, followlinks=False):
            for fname in files:
                try:
                    st = (Path(root) / fname).lstat()
                    total += st.st_size
                except OSError:
                    pass
        return total

    def get_dir_count(self) -> int:
        self.ensure_dir()
        try:
            return sum(1 for entry in self.temp_dir.iterdir() if entry.is_dir() and not entry.is_symlink())
        except OSError:
            return 0

    def get_disk_stats(self, max_file_size_mb: int | None = None) -> dict:
        self.ensure_dir()
        rt = self._rt()
        usage = shutil.disk_usage(self.temp_dir)
        temp_used = self.get_temp_usage_bytes()
        eff_max_mb = max_file_size_mb if max_file_size_mb is not None else getattr(rt, "user_max_file_size_mb", self.cfg.max_file_size_mb)
        return {
            "temp_used_bytes": temp_used,
            "temp_limit_bytes": rt.max_temp_dir_bytes,
            "disk_free_bytes": usage.free,
            "disk_total_bytes": usage.total,
            "min_free_disk_bytes": rt.min_free_disk_bytes,
            "max_file_size_bytes": eff_max_mb * 1024 * 1024,
            "ttl_minutes": rt.file_ttl_minutes,
            "active_dirs": self.get_dir_count(),
        }

    def sweep_expired(
        self,
        active_job_ids: set[str] | None = None,
        on_expired: Callable[[str], None] | None = None,
        ttl_override_seconds: int | None = None,
    ) -> int:
        """刪除超過 TTL 的暫存目錄；執行中任務除非超過 2 倍 TTL（殭屍防呆）否則略過。"""
        self.ensure_dir()
        rt = self._rt()
        active = active_job_ids or set()
        now = time.time()
        ttl = rt.file_ttl_seconds if ttl_override_seconds is None else ttl_override_seconds
        zombie_ttl = max(ttl * 2, rt.job_timeout_seconds * 2)
        removed = 0

        for entry in list(self.temp_dir.iterdir()):
            try:
                mtime = entry.lstat().st_mtime
                if entry.is_dir() and not entry.is_symlink():
                    for walk_root, walk_dirs, walk_files in os.walk(entry, followlinks=False):
                        root_p = Path(walk_root)
                        for name in (*walk_dirs, *walk_files):
                            try:
                                sub_mtime = (root_p / name).lstat().st_mtime
                                if sub_mtime > mtime:
                                    mtime = sub_mtime
                            except OSError:
                                pass
            except OSError:
                continue

            age = now - mtime
            is_active = entry.name in active
            limit = zombie_ttl if is_active else ttl
            if age >= limit:
                is_real_dir = entry.is_dir() and not entry.is_symlink()
                try:
                    if is_real_dir:
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                    removed += 1
                    if on_expired and is_real_dir:
                        on_expired(entry.name)
                except OSError:
                    pass
        return removed

    def check_capacity(
        self,
        incoming_bytes: int = 0,
        active_job_ids: set[str] | None = None,
        on_expired: Callable[[str], None] | None = None,
    ) -> None:
        """上傳前檢查磁碟與暫存上限；若空間偏緊會先嘗試立即巡檢清理過期檔。"""
        self.ensure_dir()
        rt = self._rt()
        disk = shutil.disk_usage(self.temp_dir)
        temp_used = self.get_temp_usage_bytes()

        needs_sweep = (
            disk.free - incoming_bytes < rt.min_free_disk_bytes
            or temp_used + incoming_bytes > rt.max_temp_dir_bytes
        )
        if needs_sweep:
            self.sweep_expired(active_job_ids=active_job_ids, on_expired=on_expired)
            disk = shutil.disk_usage(self.temp_dir)
            temp_used = self.get_temp_usage_bytes()

        if disk.free - incoming_bytes < rt.min_free_disk_bytes:
            free_mb = round(disk.free / (1024 * 1024), 1)
            raise StorageFullError(
                f"伺服器剩餘磁碟空間不足（目前僅剩 {free_mb} MB，安全底線 {rt.min_free_disk_mb} MB），請稍後再試或請管理員清空暫存。"
            )
        if temp_used + incoming_bytes > rt.max_temp_dir_bytes:
            used_mb = round(temp_used / (1024 * 1024), 1)
            raise StorageFullError(
                f"暫存資料夾已達容量上限（已使用 {used_mb} / {rt.max_temp_dir_mb} MB），請稍後再試。"
            )

    async def save_upload_streaming(
        self,
        upload_file: UploadFile,
        dest_path: Path,
        max_bytes: int | None = None,
    ) -> int:
        """分塊串流寫入上傳檔案並嚴格限制大小，杜絕記憶體暴增。"""
        limit = self.cfg.max_file_size_bytes if max_bytes is None else max_bytes
        written = 0
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with dest_path.open("wb") as out:
                while True:
                    chunk = await upload_file.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > limit:
                        limit_mb = max(1, round(limit / (1024 * 1024)))
                        raise FileTooLargeError(
                            f"檔案大小超過目前身分的單檔上限（{limit_mb} MB）。"
                        )
                    out.write(chunk)
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise
        finally:
            await upload_file.close()

        if written == 0:
            dest_path.unlink(missing_ok=True)
            raise ValueError("上傳的檔案內容為空。")
        return written


storage_manager = TempStorageManager()
