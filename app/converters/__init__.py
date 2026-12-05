from __future__ import annotations

import importlib.util
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from app.queue_manager import JobRecord

# 支援格式清單（刻意排除 ZIP 與 Markdown）
IMAGE_INPUT_EXTS = (
    "heic",
    "heif",
    "jpg",
    "jpeg",
    "png",
    "webp",
    "avif",
    "gif",
    "bmp",
    "tiff",
    "tif",
    "ico",
)
IMAGE_OUTPUT_EXTS = ("jpg", "png", "webp", "avif", "heic", "gif", "bmp", "tiff", "ico", "pdf", "docx")

AUDIO_INPUT_EXTS = (
    "m4a",
    "caf",
    "aac",
    "mp3",
    "wav",
    "ogg",
    "opus",
    "flac",
    "aiff",
    "aif",
    "amr",
    "wma",
)
AUDIO_OUTPUT_EXTS = ("mp3", "m4a", "wav", "ogg", "opus", "flac", "aac", "caf", "aiff")

VIDEO_INPUT_EXTS = (
    "mp4",
    "mov",
    "mkv",
    "webm",
    "avi",
    "m4v",
    "flv",
    "wmv",
    "ts",
    "mpeg",
    "mpg",
    "3gp",
)
VIDEO_OUTPUT_EXTS = ("mp4", "webm", "mov", "mkv", "gif", "webp", "jpg", "mp3", "m4a", "opus", "wav")

DOC_INPUT_EXTS = ("pdf", "doc", "docx", "ppt", "pptx", "txt", "csv", "html", "htm")
DOC_OUTPUT_EXTS = ("pdf", "docx", "doc", "pptx", "ppt", "txt")

# 40 項 PDF 瑞士刀合法工具清單（集中定義於輕量模組，避免 /api/pdf-tools 預檢提早載入 PyMuPDF／Pillow）
VALID_PDF_TOOLS = (
    "merge",
    "split",
    "rotate",
    "watermark",
    "page_numbers",
    "nup",
    "booklet",
    "remove_blank",
    "crop_margins",
    "grayscale",
    "compare_diff",
    "flatten_text",
    "encrypt",
    "decrypt",
    "sign_stamp",
    "redact_text",
    "to_image",
    "to_images_zip",
    "extract_images",
    "extract_office_media",
    "strip_meta",
    "edit_meta",
    "repair_clean",
    "interleave",
    "normalize_a4",
    "split_chunks",
    "header_footer",
    "reverse_pages",
    "insert_blank",
    "split_spread",
    "add_margins",
    "bates_stamp",
    "extract_toc_links",
    "auto_bookmarks",
    "flatten_annotations",
    "extract_tables_csv",
    "invert_dark_mode",
    "search_text",
    "contact_sheet",
    "images_to_pdf",
)

EXT_ALIASES = {
    "jpeg": "jpg",
    "heif": "heic",
    "tif": "tiff",
    "aif": "aiff",
    "m4v": "mp4",
    "mpg": "mpeg",
    "htm": "html",
}


def normalize_ext(ext: str) -> str:
    clean = ext.lower().lstrip(".").strip()
    return EXT_ALIASES.get(clean, clean)


def classify_extension(ext: str) -> str:
    raw = ext.lower().lstrip(".").strip()
    if raw in DOC_INPUT_EXTS:
        return "document"
    if raw in IMAGE_INPUT_EXTS:
        return "image"
    if raw in AUDIO_INPUT_EXTS:
        return "audio"
    if raw in VIDEO_INPUT_EXTS:
        return "video"
    raise ValueError(
        f"不支援的檔案格式「.{raw or '未知'}」。目前支援文件（PDF/DOC/DOCX/PPT/PPTX/TXT/CSV/HTML）、"
        "照片（HEIC/JPG/PNG/WebP/AVIF 等）、語音（M4A/CAF/MP3/WAV/Opus 等）與影片（MP4/MOV/MKV/WebM/AVI 等）。"
    )


def find_libreoffice() -> str | None:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    mac_path = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    if mac_path.is_file():
        return str(mac_path)
    return None


def find_ghostscript() -> str | None:
    return shutil.which("gs") or shutil.which("gswin64c")


def find_textutil() -> str | None:
    return shutil.which("textutil")


def find_ffmpeg() -> str | None:
    system_ff = shutil.which("ffmpeg")
    if system_ff:
        return system_ff
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


_CAPABILITIES_CACHE_TTL = 60.0
_capabilities_lock = threading.Lock()
_capabilities_cache: tuple[float, dict[str, Any]] | None = None


def clear_capabilities_cache() -> None:
    """清除引擎能力快取（供單元測試或管理端強制重新偵測使用）。"""
    global _capabilities_cache
    with _capabilities_lock:
        _capabilities_cache = None


def _detect_pil_codecs_without_import(heif_ok: bool) -> tuple[bool, bool]:
    """在不主動 import PIL / pillow_heif（避免待機多佔 5–18 MB RSS）的前提下精準偵測 WebP 與 AVIF 編碼支援。"""
    if "PIL.features" in sys.modules:
        pil_features = sys.modules["PIL.features"]
        try:
            webp_ok = bool(pil_features.check("webp"))
            avif_ok = bool(pil_features.check("avif")) or heif_ok
            return webp_ok, avif_ok
        except Exception:
            pass

    pil_spec = importlib.util.find_spec("PIL")
    if not pil_spec or not pil_spec.submodule_search_locations:
        return False, False
    pil_dirs = [Path(loc) for loc in pil_spec.submodule_search_locations]
    webp_ok = any(any(d.glob("_webp*")) for d in pil_dirs if d.is_dir())
    avif_ok = any(any(d.glob("_avif*")) for d in pil_dirs if d.is_dir()) or heif_ok
    return webp_ok, avif_ok


def _clone_capabilities(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "engines": dict(data["engines"]),
        "formats": {
            cat: {
                "inputs": list(spec["inputs"]),
                "outputs": list(spec["outputs"]),
            }
            for cat, spec in data["formats"].items()
        },
    }


def detect_capabilities(*, force_refresh: bool = False) -> dict[str, Any]:
    """偵測後端轉檔引擎與格式能力（預設 60 秒 TTL 快取，且採純 find_spec 零重型套件載入）。"""
    global _capabilities_cache
    now = time.monotonic()
    if not force_refresh:
        with _capabilities_lock:
            if _capabilities_cache is not None:
                cached_at, cached_val = _capabilities_cache
                if (now - cached_at) < _CAPABILITIES_CACHE_TTL:
                    return _clone_capabilities(cached_val)

    # 全部採用 importlib.util.find_spec 偵測而不主動 import，確保 1C1G VPS 待機與純本地模式零 PIL/libheif/PyMuPDF/ONNX 記憶體開銷
    heif_ok = importlib.util.find_spec("pillow_heif") is not None
    webp_ok, avif_ok = _detect_pil_codecs_without_import(heif_ok)
    lo_bin = find_libreoffice()
    gs_bin = find_ghostscript()
    ff_bin = find_ffmpeg()
    tu_bin = find_textutil()
    pymupdf_ok = importlib.util.find_spec("pymupdf") is not None
    pdf2docx_ok = importlib.util.find_spec("pdf2docx") is not None
    rapidocr_ok = bool(
        importlib.util.find_spec("rapidocr") and importlib.util.find_spec("onnxruntime")
    )

    result = {
        "engines": {
            "libreoffice": bool(lo_bin),
            "ghostscript": bool(gs_bin),
            "ffmpeg": bool(ff_bin),
            "textutil": bool(tu_bin),
            "pillow_heif": heif_ok,
            "pillow_avif": avif_ok,
            "pillow_webp": webp_ok,
            "pymupdf": pymupdf_ok,
            "pdf2docx": pdf2docx_ok,
            "rapidocr": rapidocr_ok,
        },
        "formats": {
            "document": {
                "inputs": list(DOC_INPUT_EXTS),
                "outputs": list(DOC_OUTPUT_EXTS),
            },
            "image": {
                "inputs": list(IMAGE_INPUT_EXTS),
                "outputs": list(IMAGE_OUTPUT_EXTS),
            },
            "audio": {
                "inputs": list(AUDIO_INPUT_EXTS),
                "outputs": list(AUDIO_OUTPUT_EXTS),
            },
            "video": {
                "inputs": list(VIDEO_INPUT_EXTS),
                "outputs": list(VIDEO_OUTPUT_EXTS),
            },
        },
    }
    with _capabilities_lock:
        _capabilities_cache = (time.monotonic(), result)
    return _clone_capabilities(result)


def execute_job(job: JobRecord) -> dict[str, Any]:
    from app.converters.audio_conv import process_audio
    from app.converters.doc_conv import process_document
    from app.converters.image_conv import process_image
    from app.converters.pdf_tools import process_pdf_tool
    from app.converters.video_conv import process_video

    if job.action == "pdf_tool":
        return process_pdf_tool(job)
    if job.category == "image":
        return process_image(job)
    if job.category == "audio":
        return process_audio(job)
    if job.category == "video":
        return process_video(job)
    if job.category == "document":
        return process_document(job)
    raise ValueError(f"不支援的分類：{job.category}")
