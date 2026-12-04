from __future__ import annotations

import asyncio
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.auth import auth_manager, require_auth
from app.config import BASE_DIR, settings
from app.converters import classify_extension, detect_capabilities, execute_job, normalize_ext
from app.queue_manager import JobRecord, QueueFullError, job_queue
from app.storage import (
    FileTooLargeError,
    StorageFullError,
    sanitize_filename,
    storage_manager,
)

STATIC_DIR = BASE_DIR / "static"
if not STATIC_DIR.is_dir():
    STATIC_DIR = Path(__file__).resolve().parent / "static"


async def _background_sweeper() -> None:
    """背景定期清理排程：按設定間隔巡檢並清除逾時暫存檔案。"""
    while True:
        try:
            await asyncio.sleep(settings.cleanup_interval_seconds)
            storage_manager.sweep_expired(
                active_job_ids=job_queue.active_job_ids(),
                on_expired=job_queue.mark_expired,
            )
        except asyncio.CancelledError:
            break
        except Exception:
            # 清理排程不可因單次例外中止
            continue


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 啟動即清空殘留暫存，避免異常重啟留下孤兒檔案
    storage_manager.purge_all()
    job_queue.start(execute_job)
    sweeper = asyncio.create_task(_background_sweeper(), name="litebox-sweeper")
    try:
        yield
    finally:
        sweeper.cancel()
        try:
            await sweeper
        except asyncio.CancelledError:
            pass
        await job_queue.stop()


app = FastAPI(
    title="輕匣 LiteBox",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class LoginPayload(BaseModel):
    password: str


class LLMTestPayload(BaseModel):
    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    model: str = ""


def _build_content_disposition(filename: str) -> str:
    ascii_fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename)
    ascii_fallback = ascii_fallback.strip("_") or "download"
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.json", include_in_schema=False)
async def serve_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
async def serve_sw() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/icon.svg", include_in_schema=False)
async def serve_icon() -> FileResponse:
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    if auth_manager.enabled and not auth_manager.is_authenticated(request):
        return {"status": "ok", "auth_enabled": True}
    return {
        "status": "ok",
        "auth_enabled": auth_manager.enabled,
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
    }


@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, bool]:
    return {
        "auth_enabled": auth_manager.enabled,
        "authenticated": auth_manager.is_authenticated(request),
    }


@app.post("/api/auth/login")
async def auth_login(payload: LoginPayload, request: Request, response: Response) -> dict[str, bool]:
    if not auth_manager.enabled:
        return {"ok": True, "auth_enabled": False}
    if not auth_manager.check_password(request, payload.password):
        raise HTTPException(status_code=401, detail="密碼不正確，請重新輸入。")
    auth_manager.set_session_cookie(response, request)
    return {"ok": True, "auth_enabled": True}


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> dict[str, bool]:
    auth_manager.clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/info", dependencies=[Depends(require_auth)])
async def system_info() -> dict[str, Any]:
    caps = detect_capabilities()
    return {
        "app": "輕匣 LiteBox",
        "version": "1.0.0",
        "auth_enabled": auth_manager.enabled,
        "capabilities": caps,
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
        "limits": {
            "max_file_size_mb": settings.max_file_size_mb,
            "max_temp_dir_mb": settings.max_temp_dir_mb,
            "min_free_disk_mb": settings.min_free_disk_mb,
            "ttl_minutes": settings.file_ttl_minutes,
            "max_queue_size": settings.max_queue_size,
            "job_timeout_seconds": settings.job_timeout_seconds,
        },
        "llm": {
            "server_configured": settings.server_llm_configured,
            "provider": settings.llm_provider if settings.server_llm_configured else "",
            "model": settings.llm_model if settings.server_llm_configured else "",
            "max_pages": settings.llm_max_pages,
        },
    }


@app.post("/api/llm/test", dependencies=[Depends(require_auth)])
async def test_llm_endpoint(payload: LLMTestPayload) -> dict[str, Any]:
    from app.converters.llm_vision import test_llm_connection

    override = {
        "provider": payload.provider.strip(),
        "base_url": payload.base_url.strip(),
        "api_key": payload.api_key.strip(),
        "model": payload.model.strip(),
    }
    try:
        return await asyncio.to_thread(test_llm_connection, override)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/jobs", dependencies=[Depends(require_auth)])
async def list_jobs() -> dict[str, Any]:
    return {
        "jobs": job_queue.list_jobs(),
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
    }


@app.get("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
async def get_job(job_id: str) -> dict[str, Any]:
    job = job_queue.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到該筆任務紀錄（可能已逾期清除）。")
    return {
        "job": job.to_dict(queue_position=job_queue.get_queue_position(job_id)),
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
    }


@app.post("/api/jobs", status_code=202, dependencies=[Depends(require_auth)])
async def create_job(
    file: UploadFile = File(...),
    action: str = Form("convert"),
    target_format: str = Form(""),
    preset: str = Form("balanced"),
    quality: str = Form(""),
    max_dimension: int = Form(0),
    strip_exif: bool = Form(True),
    bitrate: str = Form(""),
    mono: str = Form(""),
    compress_output: bool = Form(False),
    pdf_mode: str = Form("auto"),
    llm_provider: str = Form(""),
    llm_base_url: str = Form(""),
    llm_api_key: str = Form(""),
    llm_model: str = Form(""),
) -> JSONResponse:
    safe_name = sanitize_filename(file.filename or "upload")
    raw_ext = Path(safe_name).suffix.lstrip(".").lower()

    try:
        category = classify_extension(raw_ext)
    except ValueError as exc:
        await file.close()
        raise HTTPException(status_code=400, detail=str(exc))

    clean_action = action.lower().strip()
    if clean_action not in ("convert", "compress"):
        await file.close()
        raise HTTPException(status_code=400, detail="無效的處理模式，僅支援 convert 或 compress。")

    source_ext = normalize_ext(raw_ext)
    if clean_action == "compress" and (not target_format or target_format.lower().strip() == "same"):
        target_ext = source_ext
    else:
        target_ext = normalize_ext(target_format) if target_format.strip() else source_ext

    # 上傳前檢查磁碟與暫存空間安全水位
    try:
        storage_manager.check_capacity(
            incoming_bytes=0,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )
    except StorageFullError as exc:
        await file.close()
        raise HTTPException(status_code=507, detail=str(exc))

    job_id = job_queue.new_job_id()
    job_dir = storage_manager.create_job_dir(job_id)
    input_path = job_dir / f"in_{safe_name}"

    try:
        written = await storage_manager.save_upload_streaming(file, input_path)
        storage_manager.check_capacity(
            incoming_bytes=0,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )

        mono_val: bool | None = None
        if mono.lower().strip() == "true":
            mono_val = True
        elif mono.lower().strip() == "false":
            mono_val = False

        llm_cfg = None
        if any(x.strip() for x in (llm_provider, llm_base_url, llm_api_key, llm_model)):
            llm_cfg = {
                "provider": llm_provider.strip(),
                "base_url": llm_base_url.strip(),
                "api_key": llm_api_key.strip(),
                "model": llm_model.strip(),
            }

        options: dict[str, Any] = {
            "preset": preset.lower().strip() or "balanced",
            "quality": quality.strip() or None,
            "max_dimension": max(0, int(max_dimension or 0)),
            "strip_exif": bool(strip_exif),
            "bitrate": bitrate.strip() or None,
            "mono": mono_val,
            "compress_output": bool(compress_output),
            "pdf_mode": pdf_mode.lower().strip() or "auto",
            "llm_config": llm_cfg,
        }

        record = JobRecord(
            id=job_id,
            category=category,
            action=clean_action,
            original_filename=safe_name,
            source_ext=source_ext,
            target_ext=target_ext,
            original_size=written,
            job_dir=job_dir,
            input_path=input_path,
            options=options,
        )
        job_queue.enqueue(record)
        return JSONResponse(
            status_code=202,
            content={
                "job": record.to_dict(queue_position=job_queue.get_queue_position(job_id)),
                "storage": storage_manager.get_disk_stats(),
                "queue": job_queue.get_queue_stats(),
            },
        )
    except FileTooLargeError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=413, detail=str(exc))
    except StorageFullError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=507, detail=str(exc))
    except QueueFullError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=429, detail=str(exc))
    except ValueError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=500, detail=f"接收檔案失敗：{exc}")


@app.get("/api/jobs/{job_id}/download", dependencies=[Depends(require_auth)])
async def download_job(
    job_id: str,
    delete_after: bool = Query(False),
) -> FileResponse:
    job = job_queue.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到該筆任務或已逾期清除。")
    if job.status != "done" or not job.output_path or not job.output_path.is_file():
        raise HTTPException(status_code=404, detail="輸出檔案不存在或已被清除。")

    filename = job.output_filename or job.output_path.name
    media_type, _ = mimetypes.guess_type(filename)
    media_type = media_type or "application/octet-stream"

    bg = BackgroundTask(job_queue.delete_job, job_id) if delete_after else None
    return FileResponse(
        path=job.output_path,
        media_type=media_type,
        headers={
            "Content-Disposition": _build_content_disposition(filename),
            "Cache-Control": "no-store",
        },
        background=bg,
    )


@app.delete("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
async def delete_job(job_id: str) -> dict[str, Any]:
    ok = job_queue.delete_job(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail="該任務正在處理中或已不存在，暫時無法刪除。")
    return {"deleted": True, "storage": storage_manager.get_disk_stats()}


@app.post("/api/storage/purge", dependencies=[Depends(require_auth)])
async def purge_storage() -> dict[str, Any]:
    removed = job_queue.purge_all_idle()
    return {
        "purged_count": removed,
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
    }
