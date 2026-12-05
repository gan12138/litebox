from __future__ import annotations

import asyncio
import logging
import math
import mimetypes
import os
import re
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.auth import (
    Actor,
    auth_manager,
    get_actor,
    require_admin,
    require_logged_in,
    require_portal_access,
)
from app.config import BASE_DIR, settings
from app.converters import classify_extension, detect_capabilities, execute_job, normalize_ext
from app.db import today_str
from app.queue_manager import JobRecord, QueueFullError, job_queue
from app.runtime_config import _is_local_llm_url, db, runtime_config
from app.storage import (
    FileTooLargeError,
    StorageFullError,
    sanitize_filename,
    storage_manager,
    validate_file_magic,
)
from app.system_health import check_memory_pressure, get_system_health

logger = logging.getLogger("litebox")

STATIC_DIR = BASE_DIR / "static"
if not STATIC_DIR.is_dir():
    STATIC_DIR = Path(__file__).resolve().parent / "static"


async def _background_sweeper() -> None:
    """背景定期清理排程：按設定間隔巡檢並清除逾時暫存檔案。"""
    ticks = 0
    while True:
        try:
            await asyncio.sleep(settings.cleanup_interval_seconds)
            storage_manager.sweep_expired(
                active_job_ids=job_queue.active_job_ids(),
                on_expired=job_queue.mark_expired,
            )
            ticks += 1
            if ticks % 60 == 0:
                db.checkpoint_wal()
            if ticks % 360 == 0:
                db.prune_old_usage(keep_days=30)
        except asyncio.CancelledError:
            break
        except Exception:
            continue


def _refund_cancelled_job(job: JobRecord) -> None:
    """當仍在排隊中尚未執行的任務被取消時，原子性退還一次該使用者當日被扣減的配額。"""
    if not job.quota_key:
        return
    charge = job.claim_refund_charge()
    if not charge:
        return
    db.refund_usage(
        job.quota_key,
        server_jobs=int(charge.get("server_jobs", 0)),
        llm_jobs=int(charge.get("llm_jobs", 0)),
        llm_pages=int(charge.get("llm_pages", 0)),
        day=job.quota_day or None,
    )


def _refund_failed_non_llm_job(job: JobRecord) -> None:
    """非外部付費 LLM 任務若於處理過程失敗或被中止，原子性退還一次當日 server_jobs 次數避免使用者白損額度。"""
    if not job.quota_key or not job.quota_charge:
        return
    if int(job.quota_charge.get("llm_jobs", 0)) > 0:
        return
    charge = job.claim_refund_charge()
    if not charge:
        return
    db.refund_usage(
        job.quota_key,
        server_jobs=int(charge.get("server_jobs", 0)),
        day=job.quota_day or None,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 啟動即清空殘留暫存，避免異常重啟留下孤兒檔案
    storage_manager.purge_all()
    if not db.quick_check():
        logger.error("SQLite PRAGMA quick_check 回報異常，建議立即檢視資料庫或還原備份！")
    db.prune_old_usage(keep_days=30)
    # 僅在伺服器環境變數明確配置時初始化管理員帳號
    if settings.admin_enabled and settings.admin_password:
        db.bootstrap_admin(settings.admin_username, settings.admin_password)
    runtime_config.reload()
    job_queue.start(
        execute_job,
        on_cancel_queued=_refund_cancelled_job,
        on_job_failed=_refund_failed_non_llm_job,
    )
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
        # 優雅關機前收斂 SQLite WAL 回主檔，確保容器重啟零資料遺失
        db.checkpoint_wal()


app = FastAPI(
    title="輕匣 LiteBox",
    version="3.5.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

_GZIP_SKIP_EXACT = {"/api/jobs/download-batch", "/api/admin/db/backup"}
_GZIP_SKIP_SUFFIXES = (
    "/download",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".avif",
    ".ico",
    ".woff",
    ".woff2",
    ".mp4",
    ".webm",
    ".mp3",
    ".m4a",
    ".zip",
    ".pdf",
    ".db",
)


class SmartGZipMiddleware:
    """僅對文字／JSON／JS／CSS／SVG 啟用 GZip，自動略過二進位檔案下載與已壓縮媒體，省下 1C1G CPU 並保留 Content-Length 下載進度條。"""

    def __init__(self, app: Any, minimum_size: int = 1024, compresslevel: int = 5) -> None:
        self.app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = (scope.get("path") or "").lower()
            if path in _GZIP_SKIP_EXACT or path.endswith(_GZIP_SKIP_SUFFIXES):
                await self.app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


# 智慧 GZip 壓縮：節省 70–80% JS / CSS / JSON 出站頻寬，且不對已壓縮檔案下載重複耗費 1C1G CPU
app.add_middleware(SmartGZipMiddleware, minimum_size=1024, compresslevel=5)


_REQ_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,32}$")


@app.exception_handler(Exception)
async def global_unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    req_id = getattr(request.state, "request_id", "") or uuid.uuid4().hex[:12]
    logger.exception("Unhandled exception [req=%s] on %s %s", req_id, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        headers={"X-Request-ID": req_id},
        content={"detail": f"伺服器處理時發生非預期錯誤，請稍後再試（追蹤碼：{req_id}）。"},
    )

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "worker-src 'self' blob:; "
    "connect-src 'self' blob:; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


@app.middleware("http")
async def security_and_csrf_middleware(request: Request, call_next):
    raw_rid = (request.headers.get("x-request-id") or "").strip()
    req_id = raw_rid if _REQ_ID_RE.match(raw_rid) else uuid.uuid4().hex[:12]
    request.state.request_id = req_id

    # 1. 對跨站偽造的可變 API 請求進行縱深 CSRF 檢驗（Origin / Origin: null / Sec-Fetch-Site / Referer）
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
        trusted_proxy = auth_manager.is_trusted_proxy_request(request)
        expected_host = (
            (request.headers.get("x-forwarded-host") if trusted_proxy else "")
            or request.headers.get("host")
            or request.url.netloc
            or ""
        ).split(",")[0].strip().lower()

        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            return JSONResponse(
                status_code=403,
                headers={"X-Request-ID": req_id},
                content={"detail": "拒絕跨站來源請求（Sec-Fetch-Site: cross-site）。"},
            )

        origin = (request.headers.get("origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                return JSONResponse(
                    status_code=403,
                    headers={"X-Request-ID": req_id},
                    content={"detail": "拒絕匿名沙箱跨站來源請求（Origin: null）。"},
                )
            origin_host = (urlparse(origin).netloc or "").lower()
            if not origin_host or (expected_host and origin_host != expected_host):
                return JSONResponse(
                    status_code=403,
                    headers={"X-Request-ID": req_id},
                    content={"detail": "拒絕跨站來源請求（Origin 與主機位址不相符）。"},
                )
        else:
            referer = (request.headers.get("referer") or "").strip()
            if referer:
                ref_host = (urlparse(referer).netloc or "").lower()
                if not ref_host or (expected_host and ref_host != expected_host):
                    return JSONResponse(
                        status_code=403,
                        headers={"X-Request-ID": req_id},
                        content={"detail": "拒絕跨站來源請求（Referer 與主機位址不相符）。"},
                    )

    resp = await call_next(request)
    # 2. 附加標準安全防護標頭與智慧靜態快取策略（降低重複請求消耗 1C1G 資源）
    path = request.url.path
    if path.startswith("/static/") and request.query_params.get("v"):
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif path.startswith("/api/") or path == settings.admin_path:
        resp.headers.setdefault("Cache-Control", "no-store")
    elif path in ("/", "/sw.js", "/manifest.json"):
        resp.headers.setdefault("Cache-Control", "no-cache")

    resp.headers.setdefault("X-Request-ID", req_id)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), display-capture=(self), geolocation=()")
    resp.headers.setdefault("Content-Security-Policy", _CSP_HEADER)
    if auth_manager.is_https_request(request):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# ------------------------------------------------------------------
# Pydantic 請求模型
# ------------------------------------------------------------------
class RegisterPayload(BaseModel):
    username: str
    password: str
    email: str = ""
    invite_code: str = ""


class LoginPayload(BaseModel):
    username: str = ""
    password: str
    admin_only: bool = False


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str


class LLMTestPayload(BaseModel):
    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    model: str = ""


class AdminCreateUserPayload(BaseModel):
    username: str
    password: str
    email: str = ""
    can_use_preset_llm: bool = True
    custom_max_file_size_mb: int | None = None
    custom_daily_jobs_limit: int | None = None
    custom_daily_llm_limit: int | None = None
    custom_daily_llm_pages_limit: int | None = None
    note: str = ""


class AdminUpdateUserPayload(BaseModel):
    is_active: bool | None = None
    can_use_preset_llm: bool | None = None
    email: str | None = None
    clear_email: bool = False
    custom_max_file_size_mb: int | None = None
    clear_custom_max_file_size_mb: bool = False
    custom_daily_jobs_limit: int | None = None
    clear_custom_daily_jobs_limit: bool = False
    custom_daily_llm_limit: int | None = None
    clear_custom_daily_llm_limit: bool = False
    custom_daily_llm_pages_limit: int | None = None
    clear_custom_daily_llm_pages_limit: bool = False
    note: str | None = None


class AdminResetPasswordPayload(BaseModel):
    new_password: str


class AdminCreateInvitePayload(BaseModel):
    code: str = ""
    max_uses: int = 1
    expires_days: int | None = None
    note: str = ""


class AdminToggleInvitePayload(BaseModel):
    is_active: bool


class BatchDownloadPayload(BaseModel):
    job_ids: list[str]
    delete_after: bool = False


# ------------------------------------------------------------------
# 輔助函式
# ------------------------------------------------------------------
_DISP_STRIP_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]+")


def _safe_finite_float(val: Any, default: float, lo: float, hi: float) -> float:
    """過濾 NaN / ±Inf 與極端數值，防止惡意表單浮點值破壞 JSON 序列化或轉檔計算。"""
    if isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def _build_content_disposition(filename: str) -> str:
    clean = _DISP_STRIP_RE.sub("", str(filename or "download")).strip() or "download"
    ascii_fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;' else "_" for c in clean)
    ascii_fallback = ascii_fallback.strip("_") or "download"
    if ascii_fallback.startswith("."):
        ascii_fallback = f"download{ascii_fallback}"
    encoded = quote(clean, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _public_user_view(user: dict[str, Any] | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "email_verified": user["email_verified"],
        "role": user["role"],
        "can_use_preset_llm": user["can_use_preset_llm"],
    }


def _build_usage_summary(actor: Actor, policy: dict[str, Any]) -> dict[str, Any]:
    rt = runtime_config.get()
    u = db.get_daily_usage(actor.quota_key)
    g = db.get_global_daily_stats()
    jobs_lim = policy["daily_jobs_limit"]
    llm_jobs_lim = policy["daily_llm_jobs_limit"]
    llm_pages_lim = policy["daily_llm_pages_limit"]
    global_pages_lim = rt.global_daily_llm_pages

    return {
        "server_jobs": u["server_jobs"],
        "llm_jobs": u["llm_jobs"],
        "llm_pages": u["llm_pages"],
        "daily_jobs_remaining": None if jobs_lim == 0 else max(0, jobs_lim - u["server_jobs"]),
        "daily_llm_jobs_remaining": None if llm_jobs_lim == 0 else max(0, llm_jobs_lim - u["llm_jobs"]),
        "daily_llm_pages_remaining": None if llm_pages_lim == 0 else max(0, llm_pages_lim - u["llm_pages"]),
        "global_llm_pages_remaining": (
            None if (global_pages_lim == 0 or actor.is_admin) else max(0, global_pages_lim - g["llm_pages"])
        ),
    }


def _category_label(cat: str) -> str:
    return {"document": "文件", "image": "照片", "audio": "語音", "video": "影片"}.get(cat, cat)


# ------------------------------------------------------------------
# 靜態頁面與專屬管理端頁面路由
# ------------------------------------------------------------------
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
    return FileResponse(
        STATIC_DIR / "icon.svg",
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def _serve_admin_page() -> FileResponse:
    if not auth_manager.cfg.admin_enabled:
        raise HTTPException(status_code=404, detail="找不到此頁面。")
    return FileResponse(STATIC_DIR / "admin.html", headers={"Cache-Control": "no-store"})


app.add_api_route(settings.admin_path, _serve_admin_page, methods=["GET"], include_in_schema=False)


# ------------------------------------------------------------------
# 健康檢查與認證端點
# ------------------------------------------------------------------
@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health(request: Request) -> Response:
    no_store = {"Cache-Control": "no-store"}
    db_ok = db.quick_check()
    if request.method == "HEAD":
        return Response(status_code=200 if db_ok else 503, headers=no_store)
    if not db_ok:
        return JSONResponse(status_code=503, headers=no_store, content={"status": "degraded", "db_ok": False})
    actor = auth_manager.resolve_actor(request)
    if actor.is_admin:
        return JSONResponse(
            headers=no_store,
            content={
                "status": "ok",
                "db_ok": True,
                "version": app.version,
                "storage": storage_manager.get_disk_stats(),
                "queue": job_queue.get_queue_stats(include_job_id=True),
                "system_health": get_system_health(),
            },
        )
    return JSONResponse(headers=no_store, content={"status": "ok"})


@app.get("/api/auth/status")
async def auth_status(actor: Actor = Depends(get_actor)) -> dict[str, Any]:
    rt = runtime_config.get()
    admin_url = auth_manager.cfg.admin_path if (actor.is_admin and auth_manager.cfg.admin_enabled) else None
    return {
        "authenticated": actor.is_authenticated,
        "role": actor.role,
        "user": _public_user_view(actor.user),
        "guest_enabled": rt.guest_enabled,
        "registration_mode": rt.registration_mode,
        "require_email": rt.require_email,
        "admin_panel_url": admin_url,
    }


@app.post("/api/auth/register", status_code=201)
async def auth_register(
    payload: RegisterPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    rt = runtime_config.get()
    if rt.registration_mode == "closed":
        raise HTTPException(status_code=403, detail="目前暫停開放註冊，請聯繫管理員。")

    ip = auth_manager.check_register_rate_limit(request)
    invite = payload.invite_code if rt.registration_mode == "invite" else None
    reserved = {auth_manager.cfg.admin_username, "admin", "root", "system", "guest"}

    try:
        user = db.create_user(
            payload.username,
            payload.password,
            email=payload.email or None,
            require_email=rt.require_email,
            role="user",
            is_active=True,
            can_use_preset_llm=rt.user_default_preset_llm,
            invite_code=invite,
            reserved_usernames=reserved,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    auth_manager.record_registration(ip)
    auth_manager.set_user_session_cookie(response, request, user)
    return {"ok": True, "user": _public_user_view(user)}


@app.post("/api/auth/login")
async def auth_login(
    payload: LoginPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    identifier = payload.username.strip()
    ip = auth_manager.check_login_rate_limit(request, identifier)
    if not identifier:
        raise HTTPException(status_code=400, detail="請輸入帳號名稱或電子郵件。")

    try:
        user = db.authenticate_user(identifier, payload.password)
    except PermissionError as exc:
        auth_manager.record_login_failure(ip, identifier)
        raise HTTPException(status_code=403, detail=str(exc))

    if user is None:
        auth_manager.record_login_failure(ip, identifier)
        db.log_audit(identifier, "login_failed", "帳號或密碼錯誤", ip)
        raise HTTPException(status_code=401, detail="帳號或密碼不正確，請重新輸入。")

    if payload.admin_only:
        if not auth_manager.cfg.admin_enabled:
            raise HTTPException(status_code=404, detail="找不到此頁面。")
        if user["role"] != "admin":
            auth_manager.record_login_failure(ip, identifier)
            db.log_audit(f"@{user['username']}", "admin_login_denied", "非管理員嘗試登入管理端", ip)
            raise HTTPException(status_code=403, detail="此入口僅限管理員帳號登入。")

    auth_manager.clear_login_failures(ip, identifier)
    auth_manager.set_user_session_cookie(response, request, user)
    if user["role"] == "admin":
        db.log_audit(f"@{user['username']}", "admin_login", "管理員登入成功", ip)
    admin_url = (
        auth_manager.cfg.admin_path if (user["role"] == "admin" and auth_manager.cfg.admin_enabled) else None
    )
    return {"ok": True, "user": _public_user_view(user), "admin_panel_url": admin_url}


@app.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    auth_manager.clear_session_cookie(response, request)
    return {"ok": True}


@app.post("/api/auth/change-password")
async def auth_change_password(
    payload: ChangePasswordPayload,
    request: Request,
    response: Response,
    actor: Actor = Depends(require_logged_in),
) -> dict[str, bool]:
    assert actor.user is not None
    auth_manager.check_rate_limit(
        f"chpw:{actor.owner_id}",
        limit=10,
        window_seconds=300,
        detail="修改密碼嘗試過於頻繁，請 5 分鐘後再試。",
    )
    verified = db.authenticate_user(actor.user["username"], payload.current_password)
    if verified is None:
        raise HTTPException(status_code=400, detail="目前密碼不正確。")
    try:
        updated = db.reset_user_password(actor.user["id"], payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.log_audit(
        f"@{actor.user['username']}",
        "password_changed",
        "使用者主動變更密碼（已失效所有舊 Session）",
        auth_manager.client_ip(request),
    )
    auth_manager.set_user_session_cookie(response, request, updated)
    return {"ok": True}


# ------------------------------------------------------------------
# 系統資訊與外部 LLM 測試
# ------------------------------------------------------------------
@app.get("/api/info")
async def system_info(actor: Actor = Depends(require_portal_access)) -> dict[str, Any]:
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    usage = _build_usage_summary(actor, policy)
    caps = detect_capabilities()
    admin_url = auth_manager.cfg.admin_path if (actor.is_admin and auth_manager.cfg.admin_enabled) else None

    return {
        "app": "輕匣 LiteBox",
        "version": "3.5.0",
        "capabilities": caps,
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
        "queue": job_queue.get_queue_stats(),
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role=actor.role,
            include_private=actor.is_admin,
            max_owner_pending=policy["max_pending_jobs"],
        ),
        "announcement": rt.site_announcement,
        "account": {
            "authenticated": actor.is_authenticated,
            "role": actor.role,
            "user": _public_user_view(actor.user),
            "admin_panel_url": admin_url,
        },
        "policy": policy,
        "usage": usage,
        "registration": {
            "guest_enabled": rt.guest_enabled,
            "registration_mode": rt.registration_mode,
            "require_email": rt.require_email,
            "member_max_file_size_mb": rt.user_max_file_size_mb,
            "member_daily_jobs": rt.user_daily_jobs,
            "preset_llm_available_for_members": rt.preset_llm_ready,
        },
        "limits": {
            "max_file_size_mb": policy["max_file_size_mb"],
            "max_temp_dir_mb": rt.max_temp_dir_mb,
            "min_free_disk_mb": rt.min_free_disk_mb,
            "ttl_minutes": rt.file_ttl_minutes,
            "max_queue_size": rt.max_queue_size,
            "job_timeout_seconds": rt.job_timeout_seconds,
            "video_max_duration_seconds": rt.video_max_duration_seconds,
        },
        "llm": {
            "server_configured": bool(policy["can_use_preset_llm"]),
            "preset_ready_on_server": rt.preset_llm_ready,
            "provider": rt.llm_provider if policy["can_use_preset_llm"] else "",
            "model": rt.llm_model if policy["can_use_preset_llm"] else "",
            "max_pages": rt.llm_max_pages,
            "allow_byok": policy["allow_byok_llm"],
        },
    }


@app.post("/api/llm/test")
async def test_llm_endpoint(
    payload: LLMTestPayload,
    request: Request,
    actor: Actor = Depends(require_portal_access),
) -> dict[str, Any]:
    from app.converters.llm_vision import test_llm_connection

    auth_manager.check_llm_test_rate_limit(request)
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)

    ov_key = payload.api_key.strip()
    ov_url = payload.base_url.strip()
    ov_model = payload.model.strip()
    ov_provider = payload.provider.strip()
    is_local_ov = _is_local_llm_url(ov_url)
    has_byok = bool(ov_key) or is_local_ov

    if has_byok:
        if not policy["allow_byok_llm"]:
            raise HTTPException(status_code=403, detail="目前身分未開放自訂外部 AI 引擎，請先登入或註冊帳號。")
        override = {
            "provider": ov_provider,
            "base_url": ov_url,
            "api_key": ov_key,
            "model": ov_model,
            "_allow_private_url": bool(actor.is_admin or auth_manager.cfg.allow_local_byok_llm),
        }
        allow_fallback = False
    else:
        if not policy["can_use_preset_llm"]:
            raise HTTPException(
                status_code=403,
                detail="伺服器預設 AI 視覺模型僅限已授權的登入會員使用，請先登入或填入自己的 API Key。",
            )
        override = None
        allow_fallback = True

    try:
        return await asyncio.to_thread(
            test_llm_connection, override, allow_server_fallback=allow_fallback
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ------------------------------------------------------------------
# 共用排隊進程即時狀態 API（匿名隱私保護）
# ------------------------------------------------------------------
@app.get("/api/queue")
async def get_shared_queue(actor: Actor = Depends(require_portal_access)) -> dict[str, Any]:
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role=actor.role,
            include_private=actor.is_admin,
            max_owner_pending=policy["max_pending_jobs"],
        ),
        "queue": job_queue.get_queue_stats(),
    }


# ------------------------------------------------------------------
# 轉檔與壓縮任務 API（嚴格依 owner_id 隔離）
# ------------------------------------------------------------------
@app.get("/api/jobs")
async def list_jobs(actor: Actor = Depends(require_portal_access)) -> dict[str, Any]:
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "jobs": job_queue.list_jobs(owner_id=actor.owner_id),
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
        "queue": job_queue.get_queue_stats(),
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role=actor.role,
            include_private=actor.is_admin,
            max_owner_pending=policy["max_pending_jobs"],
        ),
        "usage": _build_usage_summary(actor, policy),
    }


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, actor: Actor = Depends(require_portal_access)) -> dict[str, Any]:
    job = job_queue.get_job(job_id)
    if not job or (job.owner_id != actor.owner_id and not actor.is_admin):
        raise HTTPException(status_code=404, detail="找不到該筆任務紀錄（可能已逾期清除）。")
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "job": job.to_dict(
            queue_position=job_queue.get_queue_position(job_id),
            estimated_wait_seconds=job_queue.estimate_wait_for_job(job_id),
        ),
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
        "queue": job_queue.get_queue_stats(),
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role=actor.role,
            include_private=actor.is_admin,
            max_owner_pending=policy["max_pending_jobs"],
        ),
        "usage": _build_usage_summary(actor, policy),
    }


@app.post("/api/jobs", status_code=202)
async def create_job(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    action: str = Form("convert"),
    target_format: str = Form(""),
    preset: str = Form("balanced"),
    quality: str = Form(""),
    max_dimension: int = Form(0),
    target_kb: int = Form(0),
    rotate_deg: int = Form(0),
    auto_trim: bool = Form(False),
    doc_enhance: bool = Form(False),
    strip_exif: bool = Form(True),
    bitrate: str = Form(""),
    mono: str = Form(""),
    audio_normalize: bool = Form(False),
    audio_speed: float = Form(1.0),
    audio_fade: float = Form(0.0),
    audio_gain_db: float = Form(0.0),
    compress_output: bool = Form(False),
    pdf_mode: str = Form("auto"),
    max_height: int = Form(0),
    trim_start: str = Form(""),
    trim_end: str = Form(""),
    mute_video: bool = Form(False),
    video_fps: int = Form(0),
    video_rotate: int = Form(0),
    video_speed: float = Form(1.0),
    video_aspect: str = Form(""),
    video_flip: str = Form(""),
    target_size_mb: float = Form(0.0),
    llm_provider: str = Form(""),
    llm_base_url: str = Form(""),
    llm_api_key: str = Form(""),
    llm_model: str = Form(""),
    actor: Actor = Depends(require_portal_access),
) -> JSONResponse:
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)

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

    # 1. 分類功能權限檢查
    if category not in policy["allowed_categories"]:
        await file.close()
        allowed_labels = "、".join(_category_label(c) for c in policy["allowed_categories"]) or "無"
        if actor.role == "guest":
            raise HTTPException(
                status_code=403,
                detail=f"訪客模式目前僅開放「{allowed_labels}」處理，請登入或註冊帳號以解鎖「{_category_label(category)}」功能。",
            )
        raise HTTPException(
            status_code=403,
            detail=f"目前會員權限未開放「{_category_label(category)}」分類，請聯繫管理員。",
        )

    # 2. OCR 與 LLM 進階模式權限檢查
    clean_pdf_mode = pdf_mode.lower().strip() or "auto"
    is_doc_to_word = (
        clean_action == "convert"
        and category == "document"
        and source_ext in ("pdf", "ppt", "pptx")
        and target_ext in ("docx", "doc")
    )
    is_img_to_word = clean_action == "convert" and category == "image" and target_ext == "docx"
    is_llm_job = clean_pdf_mode == "llm" and (is_doc_to_word or is_img_to_word)
    is_explicit_ocr = (is_doc_to_word and clean_pdf_mode == "ocr") or (
        is_img_to_word and clean_pdf_mode != "llm"
    )

    if is_explicit_ocr and not policy["allow_ocr"]:
        await file.close()
        raise HTTPException(
            status_code=403,
            detail="目前身分未開放離線 OCR 辨識，請登入或註冊帳號以使用。",
        )

    use_server_llm = False
    llm_cfg: dict[str, str] | None = None
    if is_llm_job:
        ov_key = llm_api_key.strip()
        ov_url = llm_base_url.strip()
        is_local_ov = _is_local_llm_url(ov_url)
        has_byok = bool(ov_key) or is_local_ov

        if has_byok:
            if not policy["allow_byok_llm"]:
                await file.close()
                raise HTTPException(
                    status_code=403,
                    detail="目前身分未開放自訂外部 AI 引擎，請先登入或註冊帳號。",
                )
            llm_cfg = {
                "provider": llm_provider.strip(),
                "base_url": ov_url,
                "api_key": ov_key,
                "model": llm_model.strip(),
                "_allow_private_url": bool(actor.is_admin or auth_manager.cfg.allow_local_byok_llm),
            }
            use_server_llm = False
        else:
            if not actor.is_authenticated:
                await file.close()
                raise HTTPException(
                    status_code=403,
                    detail="伺服器預設 AI 視覺模型僅限註冊會員使用，請先登入或註冊帳號。",
                )
            if not policy["user_preset_llm_granted"]:
                await file.close()
                raise HTTPException(
                    status_code=403,
                    detail="你的帳號尚未開通伺服器預設 AI 視覺權限，可聯繫管理員或於右上角「AI 引擎」填入自己的 API Key。",
                )
            if not rt.preset_llm_ready:
                await file.close()
                raise HTTPException(
                    status_code=400,
                    detail="伺服器尚未啟用或未設定預設 AI 視覺模型，請於右上角「AI 引擎」填入自己的 API Key。",
                )
            use_server_llm = True
            llm_cfg = None  # 強制走伺服器預設設定，杜絕前端覆寫 base_url 外洩金鑰

    # 3. 上傳前快速檢查單人同時排隊上限與共用佇列水位（避免白費磁碟串流寫入）
    max_own_pending = int(policy.get("max_pending_jobs", 0) or 0)
    if max_own_pending > 0 and actor.role != "admin":
        if job_queue.count_owner_active_jobs(actor.owner_id) >= max_own_pending:
            await file.close()
            if actor.role == "guest":
                raise HTTPException(
                    status_code=429,
                    detail=f"共用排隊模式下，訪客同時僅能排隊處理 {max_own_pending} 筆任務，請等待目前任務完成後再提交（登入會員可排隊更多筆）。",
                )
            raise HTTPException(
                status_code=429,
                detail=f"你目前在共用佇列中的任務已達個人上限（{max_own_pending} 筆），請等待部分完成後再提交。",
            )
    if actor.role != "admin" and job_queue.get_queue_stats()["queued_count"] >= rt.max_queue_size:
        await file.close()
        raise HTTPException(
            status_code=429,
            detail=f"目前全站共用排隊任務已達上限（{rt.max_queue_size} 筆），請稍候片刻再提交。",
        )

    # 3.5 主動 OOM 記憶體壓力守衛（1C1G 記憶體臨界時先 GC 回收，仍不足則回 503 防止整機被 OOM Killer 強殺）
    mem_ok, mem_msg = check_memory_pressure()
    if not mem_ok:
        await file.close()
        raise HTTPException(status_code=503, detail=mem_msg)

    # 4. 上傳前檢查 Content-Length 預估大小與磁碟安全水位（超大檔案直接 413 拒收，避免白費磁碟 I/O）
    max_bytes = policy["max_file_size_mb"] * 1024 * 1024
    raw_cl = (request.headers.get("content-length") or "").strip()
    if raw_cl.isdigit():
        # multipart 封裝額外保留 256 KB 標頭餘量
        if int(raw_cl) > max_bytes + 262_144:
            await file.close()
            detail = f"檔案大小超過目前身分的單檔上限（{policy['max_file_size_mb']} MB）。"
            if actor.role == "guest":
                detail = f"{detail} 登入或註冊帳號可提升單檔上限至 {rt.user_max_file_size_mb} MB。"
            raise HTTPException(status_code=413, detail=detail)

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
    quota_consumed = False
    llm_pages_charged = 0

    try:
        written = await storage_manager.save_upload_streaming(file, input_path, max_bytes=max_bytes)
        validate_file_magic(input_path, source_ext)
        storage_manager.check_capacity(
            incoming_bytes=0,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )

        # 4. 若使用伺服器預設 LLM，於入隊前快速讀取實際頁數並精準扣減頁數配額（延遲載入 PyMuPDF 維持極低冷啟動記憶體）
        if use_server_llm:
            if source_ext == "pdf":
                from app.converters.pdf_tools import _safe_open_pdf

                pdf_probe = _safe_open_pdf(input_path)
                try:
                    llm_pages_charged = len(pdf_probe)
                finally:
                    pdf_probe.close()
                if llm_pages_charged <= 0:
                    raise ValueError("PDF 檔案沒有任何頁面。")
                if llm_pages_charged > rt.llm_max_pages:
                    raise ValueError(
                        f"此 PDF 共 {llm_pages_charged} 頁，超過預設 AI 視覺單檔頁數上限（{rt.llm_max_pages} 頁）。"
                    )
            else:
                llm_pages_charged = 1

        # 5. 原子檢查與扣減每日配額（管理員限額為 0 = 無上限，仍記錄統計）
        ok_quota, quota_msg = db.try_consume_quota(
            actor.quota_key,
            daily_jobs_limit=policy["daily_jobs_limit"],
            use_preset_llm=use_server_llm,
            llm_pages=llm_pages_charged,
            daily_llm_jobs_limit=policy["daily_llm_jobs_limit"],
            daily_llm_pages_limit=policy["daily_llm_pages_limit"],
            global_daily_llm_pages_limit=0 if actor.is_admin else rt.global_daily_llm_pages,
            bytes_uploaded=written,
            is_guest=(actor.role == "guest"),
        )
        if not ok_quota:
            storage_manager.delete_job_dir(job_id)
            raise HTTPException(status_code=429, detail=quota_msg)
        quota_consumed = True

        mono_val: bool | None = None
        if mono.lower().strip() == "true":
            mono_val = True
        elif mono.lower().strip() == "false":
            mono_val = False

        options: dict[str, Any] = {
            "preset": preset.lower().strip() or "balanced",
            "quality": quality.strip() or None,
            "max_dimension": max(0, int(max_dimension or 0)),
            "target_kb": max(0, min(20480, int(target_kb or 0))),
            "rotate_deg": int(rotate_deg or 0) % 360,
            "auto_trim": bool(auto_trim),
            "doc_enhance": bool(doc_enhance),
            "strip_exif": bool(strip_exif),
            "bitrate": bitrate.strip() or None,
            "mono": mono_val,
            "audio_normalize": bool(audio_normalize),
            "audio_speed": _safe_finite_float(audio_speed, 1.0, 0.5, 2.0),
            "audio_fade": _safe_finite_float(audio_fade, 0.0, 0.0, 10.0),
            "audio_gain_db": _safe_finite_float(audio_gain_db, 0.0, -24.0, 24.0),
            "compress_output": bool(compress_output),
            "pdf_mode": clean_pdf_mode,
            "max_height": max(0, int(max_height or 0)),
            "trim_start": trim_start.strip(),
            "trim_end": trim_end.strip(),
            "mute_video": bool(mute_video),
            "video_fps": max(0, int(video_fps or 0)),
            "video_rotate": int(video_rotate or 0) % 360,
            "video_speed": _safe_finite_float(video_speed, 1.0, 0.25, 4.0),
            "video_aspect": video_aspect.strip(),
            "video_flip": video_flip.strip(),
            "target_size_mb": _safe_finite_float(target_size_mb, 0.0, 0.0, 2048.0),
            "llm_config": llm_cfg,
            "allow_ocr": bool(policy["allow_ocr"]),
            "allow_server_llm": bool(use_server_llm),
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
            owner_id=actor.owner_id,
            owner_role=actor.role,
            owner_label=f"@{actor.user['username']}" if actor.user else "訪客",
            quota_key=actor.quota_key,
            quota_charge={
                "server_jobs": 1,
                "llm_jobs": 1 if use_server_llm else 0,
                "llm_pages": llm_pages_charged,
            },
            quota_day=today_str(),
            options=options,
        )
        job_queue.enqueue(record, max_owner_pending=max_own_pending)

        # 將可能由 get_actor 寫入的 Set-Cookie（如訪客隔離 Cookie）保留至回應中
        out_resp = JSONResponse(
            status_code=202,
            content={
                "job": record.to_dict(
                    queue_position=job_queue.get_queue_position(job_id),
                    estimated_wait_seconds=job_queue.estimate_wait_for_job(job_id),
                ),
                "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
                "queue": job_queue.get_queue_stats(),
                "shared_queue": job_queue.get_shared_queue_snapshot(
                    viewer_owner_id=actor.owner_id,
                    viewer_role=actor.role,
                    include_private=actor.is_admin,
                    max_owner_pending=max_own_pending,
                ),
                "usage": _build_usage_summary(actor, policy),
            },
        )
        for k, v in response.raw_headers:
            if k.lower() == b"set-cookie":
                out_resp.raw_headers.append((k, v))
        return out_resp
    except HTTPException:
        if quota_consumed:
            db.refund_usage(
                actor.quota_key,
                server_jobs=1,
                llm_jobs=1 if use_server_llm else 0,
                llm_pages=llm_pages_charged,
            )
        storage_manager.delete_job_dir(job_id)
        raise
    except FileTooLargeError as exc:
        storage_manager.delete_job_dir(job_id)
        detail = str(exc)
        if actor.role == "guest":
            detail = f"{detail} 登入或註冊帳號可提升單檔上限至 {rt.user_max_file_size_mb} MB。"
        raise HTTPException(status_code=413, detail=detail)
    except StorageFullError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=507, detail=str(exc))
    except QueueFullError as exc:
        if quota_consumed:
            db.refund_usage(
                actor.quota_key,
                server_jobs=1,
                llm_jobs=1 if use_server_llm else 0,
                llm_pages=llm_pages_charged,
            )
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=429, detail=str(exc))
    except ValueError as exc:
        if quota_consumed:
            db.refund_usage(
                actor.quota_key,
                server_jobs=1,
                llm_jobs=1 if use_server_llm else 0,
                llm_pages=llm_pages_charged,
            )
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("接收上傳檔案失敗 [job=%s]", job_id)
        if quota_consumed:
            db.refund_usage(
                actor.quota_key,
                server_jobs=1,
                llm_jobs=1 if use_server_llm else 0,
                llm_pages=llm_pages_charged,
            )
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=500, detail="接收檔案時發生非預期系統錯誤，請稍後再試。")
    finally:
        try:
            await file.close()
        except Exception:
            pass


@app.post("/api/pdf-tools/inspect")
async def inspect_pdf_endpoint(
    request: Request,
    file: UploadFile = File(...),
    actor: Actor = Depends(require_portal_access),
) -> dict[str, Any]:
    """零配額快速探測 PDF 頁數、紙張大小、是否加密、文字層與內嵌原圖數，結束後立刻清除暫存。"""
    auth_manager.check_rate_limit(
        f"pdf_inspect:{auth_manager.client_ip(request)}",
        limit=30,
        window_seconds=60,
    )
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    safe_name = sanitize_filename(file.filename or "inspect.pdf")
    if Path(safe_name).suffix.lower() != ".pdf":
        await file.close()
        raise HTTPException(status_code=400, detail="僅支援探測 .PDF 檔案。")

    max_inspect_bytes = policy["max_file_size_mb"] * 1024 * 1024
    raw_cl = (request.headers.get("content-length") or "").strip()
    if raw_cl.isdigit() and int(raw_cl) > max_inspect_bytes + 262_144:
        await file.close()
        raise HTTPException(
            status_code=413,
            detail=f"檔案大小超過目前身分的單檔上限（{policy['max_file_size_mb']} MB）。",
        )

    tmp_id = job_queue.new_job_id()
    tmp_dir = storage_manager.create_job_dir(tmp_id)
    tmp_path = tmp_dir / safe_name
    try:
        written = await storage_manager.save_upload_streaming(
            file, tmp_path, max_bytes=max_inspect_bytes
        )
        validate_file_magic(tmp_path, "pdf")
        from app.converters.pdf_tools import inspect_pdf_file

        info = await asyncio.to_thread(inspect_pdf_file, tmp_path)
        info["filename"] = safe_name
        info["file_size"] = written
        return {"ok": True, "inspect": info}
    except FileTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="PDF 結構解析失敗，檔案可能已損毀或格式不完整。")
    finally:
        try:
            await file.close()
        except Exception:
            pass
        storage_manager.delete_job_dir(tmp_id)


@app.post("/api/pdf-tools", status_code=202)
async def create_pdf_tool_job(
    request: Request,
    response: Response,
    files: list[UploadFile] = File(...),
    tool: str = Form(...),
    page_range: str = Form(""),
    rotate_angle: int = Form(90),
    watermark_text: str = Form(""),
    watermark_opacity: float = Form(0.22),
    page_num_pos: str = Form("bottom-center"),
    page_num_format: str = Form("slash"),
    page_num_start: int = Form(1),
    nup_layout: str = Form("2up"),
    pdf_password: str = Form(""),
    allow_print: bool = Form(True),
    allow_copy: bool = Form(True),
    image_format: str = Form("jpg"),
    image_dpi: int = Form(144),
    stamp_position: str = Form("bottom-right"),
    stamp_scale: float = Form(0.24),
    redact_terms: str = Form(""),
    redact_auto_pii: bool = Form(False),
    meta_title: str = Form(""),
    meta_author: str = Form(""),
    meta_subject: str = Form(""),
    meta_keywords: str = Form(""),
    reverse_second: bool = Form(True),
    paper_size: str = Form("a4-auto"),
    chunk_size: int = Form(1),
    header_text: str = Form(""),
    footer_text: str = Form(""),
    blank_mode: str = Form("after_each"),
    spread_direction: str = Form("ltr"),
    margin_preset: str = Form("binding-left"),
    bates_prefix: str = Form("EXH-"),
    bates_start: int = Form(1),
    bates_digits: int = Form(4),
    bates_position: str = Form("bottom-right"),
    dark_style: str = Form("soft_slate"),
    search_terms: str = Form(""),
    search_case_sensitive: bool = Form(False),
    contact_grid: str = Form("3x4"),
    actor: Actor = Depends(require_portal_access),
) -> JSONResponse:
    """低耗能 PDF 瑞士刀工具箱：合併、拆分擷取、旋轉、浮水印、自動加頁碼、加解密、長圖／逐頁 ZIP、原圖提取、清中繼資料與多圖合 PDF。"""
    from app.converters import IMAGE_INPUT_EXTS, VALID_PDF_TOOLS

    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    clean_tool = (tool or "").lower().strip()

    async def _close_all() -> None:
        for uf in files:
            try:
                await uf.close()
            except Exception:
                pass

    if clean_tool not in VALID_PDF_TOOLS:
        await _close_all()
        raise HTTPException(status_code=400, detail=f"不支援的 PDF 工具操作：{clean_tool}")

    if not files or len(files) > 20:
        await _close_all()
        raise HTTPException(status_code=400, detail="單次請上傳 1 至 20 個檔案。")

    if clean_tool == "merge" and len(files) < 2:
        await _close_all()
        raise HTTPException(status_code=400, detail="PDF 合併至少需要上傳 2 份 PDF 檔案。")
    if clean_tool == "compare_diff" and len(files) != 2:
        await _close_all()
        raise HTTPException(status_code=400, detail="PDF 文字差異比對請剛好上傳 2 份 PDF 檔案（舊版與新版）。")
    if clean_tool == "interleave" and len(files) != 2:
        await _close_all()
        raise HTTPException(status_code=400, detail="雙面掃描交錯合併請剛好上傳 2 份 PDF 檔案（正面奇數頁與背面偶數頁）。")
    if clean_tool == "sign_stamp" and len(files) != 2:
        await _close_all()
        raise HTTPException(status_code=400, detail="PDF 電子簽名／蓋章請提供 1 份 PDF 與 1 張簽名／印章圖檔。")

    required_cat = "image" if clean_tool == "images_to_pdf" else "document"
    if required_cat not in policy["allowed_categories"]:
        await _close_all()
        raise HTTPException(
            status_code=403,
            detail=f"目前身分未開放「{_category_label(required_cat)}」處理，請先登入或註冊帳號。",
        )

    # 預檢檔名副檔名
    safe_names: list[str] = []
    norm_exts: list[str] = []
    if clean_tool == "sign_stamp":
        for idx, uf in enumerate(files):
            sname = sanitize_filename(uf.filename or f"file_{idx + 1}")
            raw_ext = Path(sname).suffix.lstrip(".").lower()
            if idx == 0 and raw_ext != "pdf":
                await _close_all()
                raise HTTPException(status_code=400, detail=f"第一個檔案「{sname}」必須為 .PDF。")
            if idx == 1 and raw_ext not in {"png", "jpg", "jpeg", "webp"}:
                await _close_all()
                raise HTTPException(status_code=400, detail=f"簽名／印章檔「{sname}」僅支援 PNG / JPG / WebP 格式。")
            safe_names.append(sname)
            norm_exts.append(normalize_ext(raw_ext))
    else:
        if clean_tool == "images_to_pdf":
            expected_exts = set(IMAGE_INPUT_EXTS)
            expected_label = "圖片格式"
        elif clean_tool == "extract_office_media":
            expected_exts = {"docx", "pptx"}
            expected_label = "DOCX / PPTX"
        else:
            expected_exts = {"pdf"}
            expected_label = "PDF"
        for idx, uf in enumerate(files):
            sname = sanitize_filename(uf.filename or f"file_{idx + 1}")
            raw_ext = Path(sname).suffix.lstrip(".").lower()
            if raw_ext not in expected_exts:
                await _close_all()
                raise HTTPException(status_code=400, detail=f"檔案「{sname}」不是支援的 {expected_label}。")
            safe_names.append(sname)
            norm_exts.append(normalize_ext(raw_ext))

    # 檢查個人排隊上限、全站佇列上限與磁碟水位
    max_own_pending = int(policy.get("max_pending_jobs", 0) or 0)
    if max_own_pending > 0 and actor.role != "admin":
        if job_queue.count_owner_active_jobs(actor.owner_id) >= max_own_pending:
            await _close_all()
            raise HTTPException(
                status_code=429,
                detail=f"你目前在共用佇列中的任務已達個人上限（{max_own_pending} 筆），請等待部分完成後再提交。",
            )
    if actor.role != "admin" and job_queue.get_queue_stats()["queued_count"] >= rt.max_queue_size:
        await _close_all()
        raise HTTPException(status_code=429, detail=f"目前全站共用排隊任務已達上限（{rt.max_queue_size} 筆），請稍候再試。")

    mem_ok, mem_msg = check_memory_pressure()
    if not mem_ok:
        await _close_all()
        raise HTTPException(status_code=503, detail=mem_msg)

    max_single_bytes = policy["max_file_size_mb"] * 1024 * 1024
    max_batch_bytes = max_single_bytes if actor.role == "guest" else min(max_single_bytes * 2, 200 * 1024 * 1024)
    raw_cl = (request.headers.get("content-length") or "").strip()
    if raw_cl.isdigit() and int(raw_cl) > max_batch_bytes + 524_288:
        await _close_all()
        raise HTTPException(
            status_code=413,
            detail=f"多檔合計大小超過目前身分的批次上限（{round(max_batch_bytes / 1048576)} MB）。",
        )

    try:
        storage_manager.check_capacity(
            incoming_bytes=0,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )
    except StorageFullError as exc:
        await _close_all()
        raise HTTPException(status_code=507, detail=str(exc))

    job_id = job_queue.new_job_id()
    job_dir = storage_manager.create_job_dir(job_id)
    quota_consumed = False
    saved_paths: list[Path] = []
    total_written = 0

    try:
        for idx, (uf, sname, next_ext) in enumerate(zip(files, safe_names, norm_exts)):
            dest_p = job_dir / f"in_{idx:02d}_{sname}"
            remaining_budget = max_batch_bytes - total_written
            if remaining_budget <= 0:
                raise FileTooLargeError(f"多檔合計大小超過批次上限（{round(max_batch_bytes / 1048576)} MB）。")
            w = await storage_manager.save_upload_streaming(
                uf, dest_p, max_bytes=min(max_single_bytes, remaining_budget)
            )
            validate_file_magic(dest_p, next_ext)
            saved_paths.append(dest_p)
            total_written += w

        storage_manager.check_capacity(
            incoming_bytes=0,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )

        ok_quota, quota_msg = db.try_consume_quota(
            actor.quota_key,
            daily_jobs_limit=policy["daily_jobs_limit"],
            use_preset_llm=False,
            llm_pages=0,
            daily_llm_jobs_limit=0,
            daily_llm_pages_limit=0,
            global_daily_llm_pages_limit=0,
            bytes_uploaded=total_written,
            is_guest=(actor.role == "guest"),
        )
        if not ok_quota:
            storage_manager.delete_job_dir(job_id)
            raise HTTPException(status_code=429, detail=quota_msg)
        quota_consumed = True

        clean_img_fmt = image_format.lower().strip()
        if clean_img_fmt not in ("jpg", "png", "webp"):
            clean_img_fmt = "jpg"
        if clean_tool == "to_image":
            out_ext = clean_img_fmt
        elif clean_tool in ("to_images_zip", "extract_images", "extract_office_media", "split_chunks"):
            out_ext = "zip"
        elif clean_tool in ("compare_diff", "flatten_text", "extract_toc_links", "search_text"):
            out_ext = "txt"
        elif clean_tool == "extract_tables_csv":
            out_ext = "csv"
        else:
            out_ext = "pdf"

        display_name = (
            f"{Path(safe_names[0]).stem}_等{len(safe_names)}檔.pdf"
            if len(safe_names) > 1
            else safe_names[0]
        )
        src_ext_label = (
            "img"
            if clean_tool == "images_to_pdf"
            else (norm_exts[0] if clean_tool == "extract_office_media" else "pdf")
        )
        record = JobRecord(
            id=job_id,
            category="document",
            action="pdf_tool",
            original_filename=display_name,
            source_ext=src_ext_label,
            target_ext=out_ext,
            original_size=total_written,
            job_dir=job_dir,
            input_path=saved_paths[0],
            owner_id=actor.owner_id,
            owner_role=actor.role,
            owner_label=f"@{actor.user['username']}" if actor.user else "訪客",
            quota_key=actor.quota_key,
            quota_charge={"server_jobs": 1, "llm_jobs": 0, "llm_pages": 0},
            quota_day=today_str(),
            options={
                "tool": clean_tool,
                "extra_input_paths": [str(p) for p in saved_paths[1:]],
                "input_names": safe_names,
                "page_range": page_range.strip(),
                "rotate_angle": int(rotate_angle or 90),
                "watermark_text": watermark_text.strip()[:80],
                "watermark_opacity": _safe_finite_float(watermark_opacity, 0.22, 0.05, 0.9),
                "page_num_pos": page_num_pos.strip(),
                "page_num_format": page_num_format.strip(),
                "page_num_start": int(page_num_start or 1),
                "nup_layout": nup_layout.strip(),
                "pdf_password": pdf_password,
                "allow_print": bool(allow_print),
                "allow_copy": bool(allow_copy),
                "image_format": clean_img_fmt,
                "image_dpi": int(image_dpi or 144),
                "stamp_position": stamp_position.strip(),
                "stamp_scale": _safe_finite_float(stamp_scale, 0.24, 0.05, 0.8),
                "redact_terms": redact_terms.strip()[:600],
                "redact_auto_pii": bool(redact_auto_pii),
                "meta_title": meta_title.strip()[:200],
                "meta_author": meta_author.strip()[:200],
                "meta_subject": meta_subject.strip()[:200],
                "meta_keywords": meta_keywords.strip()[:200],
                "reverse_second": bool(reverse_second),
                "paper_size": paper_size.strip()[:32],
                "chunk_size": max(1, min(200, int(chunk_size or 1))),
                "header_text": header_text.strip()[:120],
                "footer_text": footer_text.strip()[:120],
                "blank_mode": blank_mode.strip()[:32],
                "spread_direction": spread_direction.strip()[:16],
                "margin_preset": margin_preset.strip()[:32],
                "bates_prefix": bates_prefix.strip()[:32],
                "bates_start": max(1, min(999_999, int(bates_start or 1))),
                "bates_digits": max(2, min(8, int(bates_digits or 4))),
                "bates_position": bates_position.strip()[:24],
                "dark_style": dark_style.strip()[:24],
                "search_terms": search_terms.strip()[:600],
                "search_case_sensitive": bool(search_case_sensitive),
                "contact_grid": contact_grid.strip()[:12],
            },
        )
        job_queue.enqueue(record, max_owner_pending=max_own_pending)

        out_resp = JSONResponse(
            status_code=202,
            content={
                "job": record.to_dict(
                    queue_position=job_queue.get_queue_position(job_id),
                    estimated_wait_seconds=job_queue.estimate_wait_for_job(job_id),
                ),
                "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
                "queue": job_queue.get_queue_stats(),
                "shared_queue": job_queue.get_shared_queue_snapshot(
                    viewer_owner_id=actor.owner_id,
                    viewer_role=actor.role,
                    include_private=actor.is_admin,
                    max_owner_pending=max_own_pending,
                ),
                "usage": _build_usage_summary(actor, policy),
            },
        )
        for k, v in response.raw_headers:
            if k.lower() == b"set-cookie":
                out_resp.raw_headers.append((k, v))
        return out_resp
    except HTTPException:
        if quota_consumed:
            db.refund_usage(actor.quota_key, server_jobs=1)
        storage_manager.delete_job_dir(job_id)
        raise
    except FileTooLargeError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=413, detail=str(exc))
    except StorageFullError as exc:
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=507, detail=str(exc))
    except QueueFullError as exc:
        if quota_consumed:
            db.refund_usage(actor.quota_key, server_jobs=1)
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=429, detail=str(exc))
    except ValueError as exc:
        if quota_consumed:
            db.refund_usage(actor.quota_key, server_jobs=1)
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("PDF 工具接收檔案失敗 [job=%s]", job_id)
        if quota_consumed:
            db.refund_usage(actor.quota_key, server_jobs=1)
        storage_manager.delete_job_dir(job_id)
        raise HTTPException(status_code=500, detail="PDF 工具接收檔案時發生非預期系統錯誤，請稍後再試。")
    finally:
        await _close_all()


@app.post("/api/jobs/download-batch")
async def download_jobs_batch(
    payload: BatchDownloadPayload,
    actor: Actor = Depends(require_portal_access),
) -> FileResponse:
    """免壓縮（ZIP_STORED，近 0% CPU）批次打包下載自己名下已完成的多筆檔案，嚴格驗證 owner_id 隔離。"""
    auth_manager.check_rate_limit(
        f"batch_dl:{actor.owner_id}",
        limit=30,
        window_seconds=60,
        detail="批次打包頻率過高，請稍候再試。",
    )
    unique_ids = list(dict.fromkeys(jid.strip() for jid in (payload.job_ids or []) if jid and jid.strip()))
    if not unique_ids or len(unique_ids) > 20:
        raise HTTPException(status_code=400, detail="批次打包每次限選 1 至 20 筆已完成任務。")

    eligible: list[JobRecord] = []
    for jid in unique_ids:
        job = job_queue.get_job(jid)
        if not job or (job.owner_id != actor.owner_id and not actor.is_admin):
            continue
        if job.status == "done" and job.output_path and job.output_path.is_file():
            eligible.append(job)

    if not eligible:
        raise HTTPException(status_code=404, detail="找不到可供打包下載的已完成檔案。")

    total_batch_bytes = 0
    for job in eligible:
        assert job.output_path is not None
        try:
            total_batch_bytes += job.output_path.stat().st_size
        except OSError:
            pass
    if total_batch_bytes > 300 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="單次批次打包總大小上限為 300 MB，請分批選取下載。")
    try:
        storage_manager.check_capacity(
            incoming_bytes=total_batch_bytes,
            active_job_ids=job_queue.active_job_ids(),
            on_expired=job_queue.mark_expired,
        )
    except StorageFullError as exc:
        raise HTTPException(status_code=507, detail=str(exc))

    storage_manager.ensure_dir()
    fd, tmp_zip_str = tempfile.mkstemp(prefix="_batch_", suffix=".zip", dir=str(storage_manager.temp_dir))
    os.close(fd)
    tmp_zip = Path(tmp_zip_str)

    def _build_batch_zip() -> None:
        seen_names: dict[str, int] = {}
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
            for job in eligible:
                assert job.output_path is not None
                raw_name = sanitize_filename(job.output_filename or job.output_path.name)
                key = raw_name.lower()
                if key in seen_names:
                    seen_names[key] += 1
                    p = Path(raw_name)
                    arcname = f"{p.stem} ({seen_names[key]}){p.suffix}"
                else:
                    seen_names[key] = 1
                    arcname = raw_name
                zf.write(job.output_path, arcname=arcname)

    try:
        await asyncio.to_thread(_build_batch_zip)
    except Exception:
        logger.exception("批次打包檔案失敗 [owner=%s]", actor.owner_id)
        tmp_zip.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="打包檔案時發生非預期系統錯誤，請稍後再試。")

    burn_ids = [j.id for j in eligible] if payload.delete_after else []

    def _cleanup_batch() -> None:
        tmp_zip.unlink(missing_ok=True)
        for bid in burn_ids:
            job_queue.delete_job(bid)

    return FileResponse(
        path=tmp_zip,
        media_type="application/zip",
        headers={
            "Content-Disposition": _build_content_disposition(f"LiteBox_打包_{len(eligible)}檔.zip"),
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(_cleanup_batch),
    )


@app.get("/api/jobs/{job_id}/download")
async def download_job(
    job_id: str,
    delete_after: bool = Query(False),
    actor: Actor = Depends(require_portal_access),
) -> FileResponse:
    job = job_queue.get_job(job_id)
    if not job or (job.owner_id != actor.owner_id and not actor.is_admin):
        raise HTTPException(status_code=404, detail="找不到該筆任務或已逾期清除。")
    if job.status != "done" or not job.output_path or not job.output_path.is_file():
        raise HTTPException(status_code=404, detail="輸出檔案不存在或已被清除。")

    filename = job.output_filename or job.output_path.name
    media_type, _ = mimetypes.guess_type(filename)
    low_mt = (media_type or "").split(";")[0].strip().lower()
    if (
        not low_mt
        or low_mt in ("text/html", "application/xhtml+xml", "image/svg+xml")
        or "javascript" in low_mt
        or "ecmascript" in low_mt
    ):
        media_type = "application/octet-stream"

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


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job_endpoint(
    job_id: str,
    actor: Actor = Depends(require_portal_access),
) -> dict[str, Any]:
    """取消排隊中任務（退額），或立即中止正在執行中的子行程釋放 1C1G 算力。"""
    job = job_queue.get_job(job_id)
    if not job or (job.owner_id != actor.owner_id and not actor.is_admin):
        raise HTTPException(status_code=404, detail="找不到該筆任務紀錄。")
    ok, state_label = job_queue.cancel_job(job_id, allow_running=True)
    if not ok:
        raise HTTPException(status_code=409, detail="該任務已完成或無法取消。")
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "ok": True,
        "result": state_label,
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role=actor.role,
            include_private=actor.is_admin,
            max_owner_pending=policy["max_pending_jobs"],
        ),
    }


@app.delete("/api/jobs/{job_id}")
async def delete_job(
    job_id: str,
    actor: Actor = Depends(require_portal_access),
) -> dict[str, Any]:
    job = job_queue.get_job(job_id)
    if not job or (job.owner_id != actor.owner_id and not actor.is_admin):
        raise HTTPException(status_code=404, detail="找不到該筆任務紀錄。")
    ok = job_queue.delete_job(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail="該任務正在處理中或已不存在，暫時無法刪除。")
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "deleted": True,
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
    }


@app.post("/api/storage/purge")
async def purge_storage(actor: Actor = Depends(require_portal_access)) -> dict[str, Any]:
    auth_manager.check_rate_limit(
        f"purge:{actor.owner_id}",
        limit=20,
        window_seconds=60,
        detail="清空暫存操作過於頻繁，請稍候再試。",
    )
    # 管理員清空全站閒置暫存；一般使用者與訪客僅清除自己名下的閒置任務（不影響他人）
    if actor.is_admin:
        removed = job_queue.purge_all_idle()
    else:
        removed = job_queue.purge_for_owner(actor.owner_id)
    rt = runtime_config.get()
    policy = rt.policy_for_actor(actor.user)
    return {
        "purged_count": removed,
        "scope": "global" if actor.is_admin else "self",
        "storage": storage_manager.get_disk_stats(max_file_size_mb=policy["max_file_size_mb"]),
        "queue": job_queue.get_queue_stats(),
    }


# ------------------------------------------------------------------
# 專屬管理端 API（嚴格驗證 ADMIN_ENABLED + 管理員角色）
# ------------------------------------------------------------------
@app.get("/api/admin/overview")
async def admin_overview(actor: Actor = Depends(require_admin)) -> dict[str, Any]:
    rt = runtime_config.get()
    db_size = db.db_path.stat().st_size if db.db_path.is_file() else 0
    return {
        "settings": rt.to_admin_dict(),
        "users_summary": db.count_users(),
        "today_global": db.get_global_daily_stats(),
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(include_job_id=True),
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role="admin",
            include_private=True,
            max_owner_pending=0,
        ),
        "capabilities": detect_capabilities(),
        "system_health": get_system_health(),
        "admin_meta": {
            "admin_path": auth_manager.cfg.admin_path,
            "db_size_bytes": db_size,
        },
    }


@app.get("/api/admin/queue")
async def admin_queue_status(actor: Actor = Depends(require_admin)) -> dict[str, Any]:
    return {
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role="admin",
            include_private=True,
            max_owner_pending=0,
        ),
        "queue": job_queue.get_queue_stats(include_job_id=True),
        "system_health": get_system_health(),
    }


@app.post("/api/admin/queue/{job_id}/cancel")
async def admin_cancel_queued_job(job_id: str, request: Request, actor: Actor = Depends(require_admin)) -> dict[str, Any]:
    job = job_queue.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到指定的排隊任務。")
    if job.status not in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="僅能取消排隊中或正在執行的任務。")
    ok, state_label = job_queue.cancel_job(job_id, allow_running=True)
    if not ok:
        raise HTTPException(status_code=409, detail="任務已結束或不存在，無法取消。")
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "queue_cancel",
        f"取消任務 {job_id} ({job.original_filename}) -> {state_label}",
        auth_manager.client_ip(request),
    )
    return {
        "ok": True,
        "result": state_label,
        "shared_queue": job_queue.get_shared_queue_snapshot(
            viewer_owner_id=actor.owner_id,
            viewer_role="admin",
            include_private=True,
            max_owner_pending=0,
        ),
    }


@app.put("/api/admin/settings")
async def admin_update_settings(
    payload: dict[str, Any],
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    try:
        updated = runtime_config.update(payload)
        job_queue.reorder_pending()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    changed_keys = [k for k in payload.keys() if k != "llm_api_key"][:12]
    if "llm_api_key" in payload:
        changed_keys.append("llm_api_key(已加密)")
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "settings_updated",
        f"修改欄位：{', '.join(changed_keys)}",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "settings": updated.to_admin_dict()}


@app.post("/api/admin/llm/test")
async def admin_test_llm(
    payload: LLMTestPayload,
    _: Actor = Depends(require_admin),
) -> dict[str, Any]:
    from app.converters.llm_vision import test_llm_connection

    override = {
        "provider": payload.provider.strip(),
        "base_url": payload.base_url.strip(),
        "api_key": payload.api_key.strip(),
        "model": payload.model.strip(),
        "_admin_override_url": True,
    }
    try:
        return await asyncio.to_thread(test_llm_connection, override, allow_server_fallback=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/admin/users")
async def admin_list_users(
    search: str = Query("", max_length=80),
    _: Actor = Depends(require_admin),
) -> dict[str, Any]:
    return {
        "users": db.list_users(search=search),
        "summary": db.count_users(),
    }


@app.post("/api/admin/users", status_code=201)
async def admin_create_user(
    payload: AdminCreateUserPayload,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    try:
        user = await asyncio.to_thread(
            db.create_user,
            payload.username,
            payload.password,
            email=payload.email or None,
            require_email=False,
            role="user",
            is_active=True,
            can_use_preset_llm=payload.can_use_preset_llm,
            custom_max_file_size_mb=payload.custom_max_file_size_mb,
            custom_daily_jobs_limit=payload.custom_daily_jobs_limit,
            custom_daily_llm_limit=payload.custom_daily_llm_limit,
            custom_daily_llm_pages_limit=payload.custom_daily_llm_pages_limit,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "user_created",
        f"建立會員 @{user['username']} (id={user['id']})",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "user": user}


@app.patch("/api/admin/users/{user_id}")
async def admin_update_user(
    user_id: int,
    payload: AdminUpdateUserPayload,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if payload.is_active is not None:
        kwargs["is_active"] = payload.is_active
    if payload.can_use_preset_llm is not None:
        kwargs["can_use_preset_llm"] = payload.can_use_preset_llm
    if payload.clear_email:
        kwargs["email"] = None
    elif payload.email is not None:
        kwargs["email"] = payload.email
    if payload.clear_custom_max_file_size_mb:
        kwargs["custom_max_file_size_mb"] = None
    elif payload.custom_max_file_size_mb is not None:
        kwargs["custom_max_file_size_mb"] = payload.custom_max_file_size_mb
    if payload.clear_custom_daily_jobs_limit:
        kwargs["custom_daily_jobs_limit"] = None
    elif payload.custom_daily_jobs_limit is not None:
        kwargs["custom_daily_jobs_limit"] = payload.custom_daily_jobs_limit
    if payload.clear_custom_daily_llm_limit:
        kwargs["custom_daily_llm_limit"] = None
    elif payload.custom_daily_llm_limit is not None:
        kwargs["custom_daily_llm_limit"] = payload.custom_daily_llm_limit
    if payload.clear_custom_daily_llm_pages_limit:
        kwargs["custom_daily_llm_pages_limit"] = None
    elif payload.custom_daily_llm_pages_limit is not None:
        kwargs["custom_daily_llm_pages_limit"] = payload.custom_daily_llm_pages_limit
    if payload.note is not None:
        kwargs["note"] = payload.note

    try:
        updated = db.update_user(user_id, **kwargs)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if payload.is_active is False:
        job_queue.purge_for_owner(f"user:{user_id}")
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "user_updated",
        f"更新會員 @{updated['username']} (id={user_id}, 欄位={','.join(sorted(kwargs.keys())) or 'none'})",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "user": updated}


@app.post("/api/admin/users/{user_id}/reset-password")
async def admin_reset_password(
    user_id: int,
    payload: AdminResetPasswordPayload,
    request: Request,
    response: Response,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    try:
        updated = await asyncio.to_thread(db.reset_user_password, user_id, payload.new_password)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if actor.user and int(updated["id"]) == int(actor.user["id"]):
        auth_manager.set_user_session_cookie(response, request, updated)
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "user_password_reset",
        f"管理員重設 @{updated['username']} (id={user_id}) 密碼並強制登出舊工作階段",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "user": updated}


@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(
    user_id: int,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    assert actor.user is not None
    target_user = db.get_user_by_id(user_id)
    try:
        deleted = db.delete_user(user_id, acting_admin_id=actor.user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not deleted:
        raise HTTPException(status_code=404, detail="找不到指定的使用者帳號。")
    job_queue.purge_for_owner(f"user:{user_id}")
    uname = target_user["username"] if target_user else f"id={user_id}"
    db.log_audit(
        f"@{actor.user['username']}",
        "user_deleted",
        f"刪除會員 @{uname} (id={user_id})",
        auth_manager.client_ip(request),
    )
    return {"ok": True}


@app.get("/api/admin/invites")
async def admin_list_invites(_: Actor = Depends(require_admin)) -> dict[str, Any]:
    return {"invites": db.list_invite_codes()}


@app.post("/api/admin/invites", status_code=201)
async def admin_create_invite(
    payload: AdminCreateInvitePayload,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    assert actor.user is not None
    try:
        inv = db.create_invite_code(
            code=payload.code or None,
            max_uses=payload.max_uses,
            expires_days=payload.expires_days,
            note=payload.note,
            created_by=actor.user["id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.log_audit(
        f"@{actor.user['username']}",
        "invite_created",
        f"建立邀請碼 {inv['code']}（可用 {inv['max_uses']} 次）",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "invite": inv}


@app.patch("/api/admin/invites/{code}")
async def admin_toggle_invite(
    code: str,
    payload: AdminToggleInvitePayload,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    try:
        inv = db.toggle_invite_code(code, payload.is_active)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "invite_toggled",
        f"{'啟用' if payload.is_active else '停用'}邀請碼 {inv['code']}",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "invite": inv}


@app.delete("/api/admin/invites/{code}")
async def admin_delete_invite(
    code: str,
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    ok = db.delete_invite_code(code)
    if not ok:
        raise HTTPException(status_code=404, detail="找不到指定的邀請碼。")
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "invite_deleted",
        f"刪除邀請碼 {code[:32]}",
        auth_manager.client_ip(request),
    )
    return {"ok": True}


@app.post("/api/admin/storage/purge")
async def admin_purge_storage(request: Request, actor: Actor = Depends(require_admin)) -> dict[str, Any]:
    removed = job_queue.purge_all_idle()
    pruned = db.prune_old_usage(keep_days=30)
    db.checkpoint_wal()
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "storage_purged",
        f"清空 {removed} 筆暫存目錄、清理 {pruned} 筆過期用量",
        auth_manager.client_ip(request),
    )
    return {
        "ok": True,
        "purged_count": removed,
        "pruned_usage_rows": pruned,
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(),
    }


@app.get("/api/admin/audit")
async def admin_audit_logs(
    limit: int = Query(80, ge=1, le=200),
    q: str = Query("", max_length=80),
    action: str = Query("", max_length=64),
    _: Actor = Depends(require_admin),
) -> dict[str, Any]:
    return {"logs": db.list_audit_logs(limit=limit, q=q, action=action)}


@app.get("/api/admin/usage/trend")
async def admin_usage_trend(
    days: int = Query(7, ge=1, le=30),
    _: Actor = Depends(require_admin),
) -> dict[str, Any]:
    return {"days": days, "trend": db.get_usage_trend(days=days)}


@app.get("/api/admin/db/backup")
async def admin_db_backup(
    request: Request,
    actor: Actor = Depends(require_admin),
) -> FileResponse:
    """產出 WAL 一致性 SQLite 線上熱備份供管理員下載，存放於受控暫存區（0600 權限）並於傳輸完畢立即清理。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    storage_manager.ensure_dir()
    fd, tmp_name = tempfile.mkstemp(
        prefix="_db_backup_",
        suffix=".db",
        dir=str(storage_manager.temp_dir),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    try:
        await asyncio.to_thread(db.backup_to_path, tmp_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "db_backup_downloaded",
        f"下載 SQLite 線上熱備份（{tmp_path.stat().st_size} bytes）",
        auth_manager.client_ip(request),
    )
    filename = f"litebox_backup_{stamp}.db"
    return FileResponse(
        path=str(tmp_path),
        media_type="application/vnd.sqlite3",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(lambda p: p.unlink(missing_ok=True), tmp_path),
    )


@app.get("/api/admin/settings/export")
async def admin_export_settings(
    request: Request,
    actor: Actor = Depends(require_admin),
) -> JSONResponse:
    """匯出目前動態系統設定快照（嚴格遮罩且不匯出原始 API 金鑰）。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    data = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "app_version": app.version,
        "settings": runtime_config.get().to_admin_dict(),
    }
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "settings_exported",
        "匯出系統設定 JSON 快照（不含原始金鑰）",
        auth_manager.client_ip(request),
    )
    return JSONResponse(
        content=data,
        headers={
            "Content-Disposition": f'attachment; filename="litebox_settings_{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/admin/settings/import")
async def admin_import_settings(
    payload: dict[str, Any],
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    """從先前匯出的設定快照 JSON 安全還原動態系統設定（永不覆蓋或清空既有加密 LLM API Key）。"""
    raw_settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else payload
    if not isinstance(raw_settings, dict) or not raw_settings:
        raise HTTPException(status_code=400, detail="無效的設定快照 JSON，請確認檔案格式。")
    if len(raw_settings) > 100:
        raise HTTPException(status_code=400, detail="設定快照欄位數量異常過多，已拒絕匯入。")

    forbidden_keys = {
        "llm_api_key",
        "llm_api_key_masked",
        "has_llm_api_key",
        "preset_llm_ready",
        "clear_llm_api_key",
    }
    safe_subset = {k: v for k, v in raw_settings.items() if k not in forbidden_keys}
    if not safe_subset:
        raise HTTPException(status_code=400, detail="快照中未包含任何可還原的系統設定欄位。")

    try:
        updated = runtime_config.update(safe_subset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    job_queue.reorder_pending()
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "settings_imported",
        f"安全匯入系統設定快照（{len(safe_subset)} 欄，已保留既有加密 AI 金鑰）",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "imported_fields": len(safe_subset), "settings": updated.to_admin_dict()}


@app.post("/api/admin/settings/reset-defaults")
async def admin_reset_settings_defaults(
    request: Request,
    keep_llm_key: bool = Query(True),
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    """將資料庫中的動態覆寫恢復至初始預設值（預設保留已儲存之加密 LLM API Key）。"""
    updated = runtime_config.reset_to_defaults(keep_llm_key=keep_llm_key)
    job_queue.reorder_pending()
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "settings_reset_defaults",
        f"還原系統設定至預設值（保留金鑰={keep_llm_key}）",
        auth_manager.client_ip(request),
    )
    return {"ok": True, "settings": updated.to_admin_dict()}


def _csv_safe_cell(value: Any) -> str:
    """防 Excel / LibreOffice CSV 公式注入（含前導空白／換行夾帶 = + - @ 之 OWASP 防護）。"""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip(" \t\r\n")
    if text[0] in ("=", "+", "-", "@", "\t", "\r", "\n") or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return f"'{text}"
    return text


@app.post("/api/admin/db/optimize")
async def admin_db_optimize(
    request: Request,
    actor: Actor = Depends(require_admin),
) -> dict[str, Any]:
    """一鍵執行 SQLite WAL 截斷、PRAGMA optimize 與 VACUUM 壓實，回收磁碟碎片。"""
    result = await asyncio.to_thread(db.optimize_and_vacuum)
    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "db_optimized",
        f"壓實 SQLite（主檔 {result['before_bytes']} → {result['after_bytes']} B，回收 {result['reclaimed_bytes']} B）",
        auth_manager.client_ip(request),
    )
    return {"ok": True, **result}


@app.get("/api/admin/audit/export")
async def admin_export_audit_csv(
    request: Request,
    q: str = Query("", max_length=80),
    action: str = Query("", max_length=64),
    actor: Actor = Depends(require_admin),
) -> Response:
    """匯出安全與管理操作審計日誌為 UTF-8 BOM CSV（含公式注入防護）。"""
    import csv as _csv
    import io as _io

    logs = db.list_audit_logs(limit=200, q=q, action=action)
    buf = _io.StringIO()
    writer = _csv.writer(buf)
    writer.writerow(["ID", "時間 (ISO)", "操作者", "事件類型", "詳細說明", "來源 IP"])
    for row in logs:
        ts_iso = datetime.fromtimestamp(row["created_at"]).isoformat(timespec="seconds")
        writer.writerow(
            [
                row["id"],
                ts_iso,
                _csv_safe_cell(row["actor"]),
                _csv_safe_cell(row["action"]),
                _csv_safe_cell(row["detail"]),
                _csv_safe_cell(row["ip"]),
            ]
        )

    db.log_audit(
        f"@{actor.user['username']}" if actor.user else "admin",
        "audit_exported",
        f"匯出審計日誌 CSV（{len(logs)} 筆，篩選 q={q[:24]!r} action={action[:24]!r}）",
        auth_manager.client_ip(request),
    )
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="litebox_audit_{stamp}.csv"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/admin/diagnostics")
async def admin_diagnostics(
    _: Actor = Depends(require_admin),
) -> JSONResponse:
    """回傳脫敏的 1C1G 系統診斷報告（不含任何密碼、Token 或 API Key），供站長一鍵複製排查問題。"""
    import sys as _sys

    from app.converters import VALID_PDF_TOOLS

    def _safe_stat_size(p: Path) -> int:
        try:
            return p.stat().st_size
        except OSError:
            return 0

    wal_path = Path(f"{db.db_path}-wal")
    heavy_watch = ("PIL", "pillow_heif", "pymupdf", "fitz", "pdf2docx", "docx", "pptx", "rapidocr", "onnxruntime")
    bundle = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "app_version": app.version,
        "db": {
            "ok": db.quick_check(),
            "size_bytes": _safe_stat_size(db.db_path),
            "wal_size_bytes": _safe_stat_size(wal_path),
        },
        "system_health": get_system_health(),
        "heavy_modules_loaded": [m for m in heavy_watch if m in _sys.modules],
        "tools_summary": {
            "pdf_swiss_army": len(VALID_PDF_TOOLS),
            "client_zero_vps_toolbox": 60,
            "total_specialized_tools": len(VALID_PDF_TOOLS) + 60,
        },
        "storage": storage_manager.get_disk_stats(),
        "queue": job_queue.get_queue_stats(include_job_id=False),
        "engines": detect_capabilities(force_refresh=True),
        "counts": {
            "users": db.count_users(),
            "invites": len(db.list_invite_codes(limit=200)),
            "in_memory_jobs": len(job_queue.jobs),
        },
    }
    return JSONResponse(content=bundle, headers={"Cache-Control": "no-store"})
