from __future__ import annotations

import importlib.util
import shutil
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


def detect_capabilities() -> dict[str, Any]:
    from PIL import features as pil_features

    heif_ok = False
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        heif_ok = True
    except Exception:
        heif_ok = False

    lo_bin = find_libreoffice()
    gs_bin = find_ghostscript()
    ff_bin = find_ffmpeg()
    tu_bin = find_textutil()
    # 使用 find_spec 偵測而不直接 import，確保主服務待機零 ONNX 記憶體開銷
    rapidocr_ok = bool(
        importlib.util.find_spec("rapidocr") and importlib.util.find_spec("onnxruntime")
    )

    return {
        "engines": {
            "libreoffice": bool(lo_bin),
            "ghostscript": bool(gs_bin),
            "ffmpeg": bool(ff_bin),
            "textutil": bool(tu_bin),
            "pillow_heif": heif_ok,
            "pillow_avif": bool(pil_features.check("avif")),
            "pillow_webp": bool(pil_features.check("webp")),
            "pymupdf": True,
            "pdf2docx": True,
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
