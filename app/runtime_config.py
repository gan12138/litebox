"""執行期動態設定層：以 .env 作為基礎預設值，由 SQLite system_settings 即時熱覆寫。

所有管理端調整（訪客限額、會員限額、預設大模型設定、系統安全水位）修改後免重啟立即生效。
"""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from app.config import Settings, settings as default_settings
from app.db import Database, mask_secret

ALL_CATEGORIES = ("document", "image", "audio", "video")
VALID_REG_MODES = ("open", "invite", "closed")
VALID_LLM_PROVIDERS = ("openai", "gemini", "anthropic")
VALID_QUEUE_MODES = ("fifo", "priority")
_UI_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _clamp_int(val: Any, default: int, minimum: int, maximum: int) -> int:
    # Python 的 bool 是 int 子類；嚴格拒收 bool 與 NaN/±Inf，防止誤變 0 或拋出 OverflowError
    if isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        n = int(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(minimum, min(maximum, n))


def _clean_text_field(val: Any, max_len: int) -> str:
    return _UI_CTRL_RE.sub("", str(val or "")).strip()[:max_len]


def _coerce_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return default


def _clean_categories(val: Any, default: tuple[str, ...]) -> list[str]:
    if not isinstance(val, (list, tuple, set)):
        return list(default)
    out = [str(c).strip().lower() for c in val if str(c).strip().lower() in ALL_CATEGORIES]
    # 保持固定順序與去重
    return [c for c in ALL_CATEGORIES if c in out]


def _is_local_llm_url(url: str) -> bool:
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1", "host.docker.internal")


@dataclass
class RuntimeConfig:
    # 訪客規則（未登入）
    guest_enabled: bool = True
    guest_max_file_size_mb: int = 10
    guest_daily_jobs: int = 3
    guest_allowed_categories: list[str] = field(default_factory=lambda: ["image", "document"])
    guest_allow_ocr: bool = False
    guest_allow_byok_llm: bool = False

    # 會員與註冊規則
    registration_mode: str = "open"  # open | invite | closed
    require_email: bool = False
    user_max_file_size_mb: int = 100
    user_daily_jobs: int = 50  # 0 = 不限
    user_allowed_categories: list[str] = field(default_factory=lambda: ["document", "image", "audio", "video"])
    user_allow_ocr: bool = True
    user_allow_byok_llm: bool = True
    user_default_preset_llm: bool = True
    user_daily_llm_jobs: int = 10  # 0 = 不限
    user_daily_llm_pages: int = 30  # 0 = 不限
    global_daily_llm_pages: int = 200  # 0 = 不限

    # 伺服器預設 Vision LLM 服務
    preset_llm_enabled: bool = True
    llm_provider: str = "openai"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_pages: int = 15
    llm_timeout_seconds: int = 90

    # 1C1G 系統保護參數（熱調整）
    file_ttl_minutes: int = 20
    max_temp_dir_mb: int = 512
    min_free_disk_mb: int = 500
    job_timeout_seconds: int = 600
    video_max_duration_seconds: int = 600
    max_queue_size: int = 12
    # 共用排隊模式設定（單一共享後端進程排程）
    queue_mode: str = "priority"  # fifo（先到先處理）| priority（管理員 > 會員 > 訪客）
    queue_public_status: bool = True  # 是否於主工作台顯示匿名共用排隊進度
    guest_max_pending_jobs: int = 1  # 單一訪客最多同時在佇列中（執行＋排隊）的任務數
    user_max_pending_jobs: int = 4  # 單一會員最多同時在佇列中（執行＋排隊）的任務數（0=不限）
    site_announcement: str = ""

    @property
    def preset_llm_ready(self) -> bool:
        if not self.preset_llm_enabled or not self.llm_model:
            return False
        return bool(self.llm_api_key) or _is_local_llm_url(self.llm_base_url)

    @property
    def file_ttl_seconds(self) -> int:
        return self.file_ttl_minutes * 60

    @property
    def max_temp_dir_bytes(self) -> int:
        return self.max_temp_dir_mb * 1024 * 1024

    @property
    def min_free_disk_bytes(self) -> int:
        return self.min_free_disk_mb * 1024 * 1024

    def to_admin_dict(self) -> dict[str, Any]:
        return {
            "guest_enabled": self.guest_enabled,
            "guest_max_file_size_mb": self.guest_max_file_size_mb,
            "guest_daily_jobs": self.guest_daily_jobs,
            "guest_allowed_categories": list(self.guest_allowed_categories),
            "guest_allow_ocr": self.guest_allow_ocr,
            "guest_allow_byok_llm": self.guest_allow_byok_llm,
            "registration_mode": self.registration_mode,
            "require_email": self.require_email,
            "user_max_file_size_mb": self.user_max_file_size_mb,
            "user_daily_jobs": self.user_daily_jobs,
            "user_allowed_categories": list(self.user_allowed_categories),
            "user_allow_ocr": self.user_allow_ocr,
            "user_allow_byok_llm": self.user_allow_byok_llm,
            "user_default_preset_llm": self.user_default_preset_llm,
            "user_daily_llm_jobs": self.user_daily_llm_jobs,
            "user_daily_llm_pages": self.user_daily_llm_pages,
            "global_daily_llm_pages": self.global_daily_llm_pages,
            "preset_llm_enabled": self.preset_llm_enabled,
            "preset_llm_ready": self.preset_llm_ready,
            "llm_provider": self.llm_provider,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "has_llm_api_key": bool(self.llm_api_key),
            "llm_api_key_masked": mask_secret(self.llm_api_key),
            "llm_max_pages": self.llm_max_pages,
            "llm_timeout_seconds": self.llm_timeout_seconds,
            "file_ttl_minutes": self.file_ttl_minutes,
            "max_temp_dir_mb": self.max_temp_dir_mb,
            "min_free_disk_mb": self.min_free_disk_mb,
            "job_timeout_seconds": self.job_timeout_seconds,
            "video_max_duration_seconds": self.video_max_duration_seconds,
            "max_queue_size": self.max_queue_size,
            "queue_mode": self.queue_mode,
            "queue_public_status": self.queue_public_status,
            "guest_max_pending_jobs": self.guest_max_pending_jobs,
            "user_max_pending_jobs": self.user_max_pending_jobs,
            "site_announcement": self.site_announcement,
        }

    def policy_for_actor(self, user: dict[str, Any] | None) -> dict[str, Any]:
        """計算指定身分（訪客 / 註冊會員 / 管理員）的即時有效權限與配額上限。"""
        if user is None:
            return {
                "role": "guest",
                "max_file_size_mb": self.guest_max_file_size_mb,
                "daily_jobs_limit": self.guest_daily_jobs,
                "allowed_categories": list(self.guest_allowed_categories),
                "allow_ocr": self.guest_allow_ocr,
                "allow_byok_llm": self.guest_allow_byok_llm,
                "user_preset_llm_granted": False,
                "can_use_preset_llm": False,
                "daily_llm_jobs_limit": 0,
                "daily_llm_pages_limit": 0,
                "llm_max_pages": self.llm_max_pages,
                "max_pending_jobs": self.guest_max_pending_jobs,
            }

        if user["role"] == "admin":
            return {
                "role": "admin",
                "max_file_size_mb": max(self.user_max_file_size_mb, 200),
                "daily_jobs_limit": 0,  # 管理員不限次數
                "allowed_categories": list(ALL_CATEGORIES),
                "allow_ocr": True,
                "allow_byok_llm": True,
                "user_preset_llm_granted": True,
                "can_use_preset_llm": self.preset_llm_ready,
                "daily_llm_jobs_limit": 0,
                "daily_llm_pages_limit": 0,
                "llm_max_pages": self.llm_max_pages,
                "max_pending_jobs": 0,  # 管理員不受單人排隊數量上限限制
            }

        max_mb = (
            int(user["custom_max_file_size_mb"])
            if user.get("custom_max_file_size_mb") is not None and int(user["custom_max_file_size_mb"]) > 0
            else self.user_max_file_size_mb
        )
        daily_jobs = (
            int(user["custom_daily_jobs_limit"])
            if user.get("custom_daily_jobs_limit") is not None
            else self.user_daily_jobs
        )
        daily_llm_jobs = (
            int(user["custom_daily_llm_limit"])
            if user.get("custom_daily_llm_limit") is not None
            else self.user_daily_llm_jobs
        )
        daily_llm_pages = (
            int(user["custom_daily_llm_pages_limit"])
            if user.get("custom_daily_llm_pages_limit") is not None
            else self.user_daily_llm_pages
        )
        granted = bool(user.get("can_use_preset_llm", True))
        return {
            "role": "user",
            "max_file_size_mb": max(1, min(500, max_mb)),
            "daily_jobs_limit": max(0, daily_jobs),
            "allowed_categories": list(self.user_allowed_categories),
            "allow_ocr": self.user_allow_ocr,
            "allow_byok_llm": self.user_allow_byok_llm,
            "user_preset_llm_granted": granted,
            "can_use_preset_llm": granted and self.preset_llm_ready,
            "daily_llm_jobs_limit": max(0, daily_llm_jobs),
            "daily_llm_pages_limit": max(0, daily_llm_pages),
            "llm_max_pages": self.llm_max_pages,
            "max_pending_jobs": self.user_max_pending_jobs,
        }


class RuntimeConfigManager:
    """線程安全的動態設定管理器：啟動載入 SQLite 覆寫，管理端更新即時生效。"""

    def __init__(self, db: Database, base_cfg: Settings | None = None) -> None:
        self.db = db
        self.base = base_cfg or default_settings
        self._lock = threading.RLock()
        self._current = self._build_from_db()

    def _build_from_db(self) -> RuntimeConfig:
        raw = self.db.get_all_settings()
        base = self.base

        # 若資料庫明確存有 llm_api_key（包含清空後的空字串），以資料庫為準；否則沿用 .env
        if "llm_api_key" in raw:
            llm_api_key = str(raw["llm_api_key"] or "").strip()
        else:
            llm_api_key = base.llm_api_key

        provider = str(raw.get("llm_provider", base.llm_provider) or "openai").strip().lower()
        if provider not in VALID_LLM_PROVIDERS:
            provider = "openai"

        reg_mode = str(raw.get("registration_mode", "open") or "open").strip().lower()
        if reg_mode not in VALID_REG_MODES:
            reg_mode = "open"

        q_mode = str(raw.get("queue_mode", "priority") or "priority").strip().lower()
        if q_mode not in VALID_QUEUE_MODES:
            q_mode = "priority"

        return RuntimeConfig(
            guest_enabled=_coerce_bool(raw.get("guest_enabled"), True),
            guest_max_file_size_mb=_clamp_int(raw.get("guest_max_file_size_mb"), 10, 1, 200),
            guest_daily_jobs=_clamp_int(raw.get("guest_daily_jobs"), 3, 0, 1000),
            guest_allowed_categories=_clean_categories(
                raw.get("guest_allowed_categories"), ("image", "document")
            ),
            guest_allow_ocr=_coerce_bool(raw.get("guest_allow_ocr"), False),
            guest_allow_byok_llm=_coerce_bool(raw.get("guest_allow_byok_llm"), False),
            registration_mode=reg_mode,
            require_email=_coerce_bool(raw.get("require_email"), False),
            user_max_file_size_mb=_clamp_int(raw.get("user_max_file_size_mb"), base.max_file_size_mb, 1, 500),
            user_daily_jobs=_clamp_int(raw.get("user_daily_jobs"), 50, 0, 10000),
            user_allowed_categories=_clean_categories(
                raw.get("user_allowed_categories"), ALL_CATEGORIES
            ),
            user_allow_ocr=_coerce_bool(raw.get("user_allow_ocr"), True),
            user_allow_byok_llm=_coerce_bool(raw.get("user_allow_byok_llm"), True),
            user_default_preset_llm=_coerce_bool(raw.get("user_default_preset_llm"), True),
            user_daily_llm_jobs=_clamp_int(raw.get("user_daily_llm_jobs"), 10, 0, 1000),
            user_daily_llm_pages=_clamp_int(raw.get("user_daily_llm_pages"), 30, 0, 5000),
            global_daily_llm_pages=_clamp_int(raw.get("global_daily_llm_pages"), 200, 0, 20000),
            preset_llm_enabled=_coerce_bool(raw.get("preset_llm_enabled"), True),
            llm_provider=provider,
            llm_base_url=str(raw.get("llm_base_url", base.llm_base_url) or "").strip(),
            llm_api_key=llm_api_key,
            llm_model=_clean_text_field(raw.get("llm_model", base.llm_model), 120),
            llm_max_pages=_clamp_int(raw.get("llm_max_pages"), base.llm_max_pages, 1, 100),
            llm_timeout_seconds=_clamp_int(raw.get("llm_timeout_seconds"), base.llm_timeout_seconds, 15, 300),
            file_ttl_minutes=_clamp_int(raw.get("file_ttl_minutes"), base.file_ttl_minutes, 1, 1440),
            max_temp_dir_mb=_clamp_int(raw.get("max_temp_dir_mb"), base.max_temp_dir_mb, 64, 4096),
            min_free_disk_mb=_clamp_int(raw.get("min_free_disk_mb"), base.min_free_disk_mb, 100, 10240),
            job_timeout_seconds=_clamp_int(raw.get("job_timeout_seconds"), base.job_timeout_seconds, 30, 1800),
            video_max_duration_seconds=_clamp_int(raw.get("video_max_duration_seconds"), 600, 30, 3600),
            max_queue_size=_clamp_int(raw.get("max_queue_size"), base.max_queue_size, 1, 50),
            queue_mode=q_mode,
            queue_public_status=_coerce_bool(raw.get("queue_public_status"), True),
            guest_max_pending_jobs=_clamp_int(raw.get("guest_max_pending_jobs"), 1, 1, 10),
            user_max_pending_jobs=_clamp_int(raw.get("user_max_pending_jobs"), 4, 0, 20),
            site_announcement=_clean_text_field(raw.get("site_announcement", ""), 300),
        )

    def get(self) -> RuntimeConfig:
        with self._lock:
            return self._current

    def reload(self) -> RuntimeConfig:
        with self._lock:
            self._current = self._build_from_db()
            return self._current

    def update(self, payload: dict[str, Any]) -> RuntimeConfig:
        """驗證並持久化管理端提交的設定變更（敏感金鑰自動加密落盤）。"""
        with self._lock:
            cur = self._current
            updates: dict[str, Any] = {}
            secret_keys: set[str] = set()

            bool_fields = (
                "guest_enabled",
                "guest_allow_ocr",
                "guest_allow_byok_llm",
                "require_email",
                "user_allow_ocr",
                "user_allow_byok_llm",
                "user_default_preset_llm",
                "preset_llm_enabled",
                "queue_public_status",
            )
            for f in bool_fields:
                if f in payload and payload[f] is not None:
                    updates[f] = _coerce_bool(payload[f], getattr(cur, f))

            int_bounds = {
                "guest_max_file_size_mb": (1, 200),
                "guest_daily_jobs": (0, 1000),
                "user_max_file_size_mb": (1, 500),
                "user_daily_jobs": (0, 10000),
                "user_daily_llm_jobs": (0, 1000),
                "user_daily_llm_pages": (0, 5000),
                "global_daily_llm_pages": (0, 20000),
                "llm_max_pages": (1, 100),
                "llm_timeout_seconds": (15, 300),
                "file_ttl_minutes": (1, 1440),
                "max_temp_dir_mb": (64, 4096),
                "min_free_disk_mb": (100, 10240),
                "job_timeout_seconds": (30, 1800),
                "video_max_duration_seconds": (30, 3600),
                "max_queue_size": (1, 50),
                "guest_max_pending_jobs": (1, 10),
                "user_max_pending_jobs": (0, 20),
            }
            for f, (lo, hi) in int_bounds.items():
                if f in payload and payload[f] is not None:
                    updates[f] = _clamp_int(payload[f], getattr(cur, f), lo, hi)

            if "guest_allowed_categories" in payload and payload["guest_allowed_categories"] is not None:
                updates["guest_allowed_categories"] = _clean_categories(payload["guest_allowed_categories"], ())
            if "user_allowed_categories" in payload and payload["user_allowed_categories"] is not None:
                cats = _clean_categories(payload["user_allowed_categories"], ALL_CATEGORIES)
                if not cats:
                    raise ValueError("會員至少須開放一項檔案分類。")
                updates["user_allowed_categories"] = cats

            if "registration_mode" in payload and payload["registration_mode"] is not None:
                mode = str(payload["registration_mode"]).strip().lower()
                if mode not in VALID_REG_MODES:
                    raise ValueError("無效的註冊模式，僅支援 open、invite 或 closed。")
                updates["registration_mode"] = mode

            if "queue_mode" in payload and payload["queue_mode"] is not None:
                qm = str(payload["queue_mode"]).strip().lower()
                if qm not in VALID_QUEUE_MODES:
                    raise ValueError("無效的排隊模式，僅支援 fifo 或 priority。")
                updates["queue_mode"] = qm

            if "llm_provider" in payload and payload["llm_provider"] is not None:
                prov = str(payload["llm_provider"]).strip().lower()
                if prov not in VALID_LLM_PROVIDERS:
                    raise ValueError("不支援的 LLM 協議，僅支援 openai、gemini 或 anthropic。")
                updates["llm_provider"] = prov

            if "llm_base_url" in payload and payload["llm_base_url"] is not None:
                burl = _clean_text_field(payload["llm_base_url"], 500)
                if burl:
                    from app.converters.llm_vision import validate_llm_base_url

                    validate_llm_base_url(burl, allow_private_hosts=True)
                updates["llm_base_url"] = burl

            if "llm_model" in payload and payload["llm_model"] is not None:
                model_clean = _clean_text_field(payload["llm_model"], 120)
                if model_clean and (
                    any(tok in model_clean for tok in ("?", "#", ".."))
                    or any(ch.isspace() for ch in model_clean)
                ):
                    raise ValueError("視覺模型名稱不可包含空白、?、# 或路徑跳脫字元（..）。")
                updates["llm_model"] = model_clean

            if "site_announcement" in payload and payload["site_announcement"] is not None:
                updates["site_announcement"] = _clean_text_field(payload["site_announcement"], 300)

            # API Key 處理：明確傳 clear_llm_api_key=True 時清空；傳非空 llm_api_key 時加密更新；留空則維持原狀
            if _coerce_bool(payload.get("clear_llm_api_key"), False):
                updates["llm_api_key"] = ""
                secret_keys.add("llm_api_key")
            elif payload.get("llm_api_key") is not None and str(payload["llm_api_key"]).strip():
                raw_key = str(payload["llm_api_key"]).strip()
                if any(ch in raw_key for ch in ("\r", "\n", "\x00")):
                    raise ValueError("LLM API Key 含有非法控制字元或換行符號。")
                updates["llm_api_key"] = raw_key
                secret_keys.add("llm_api_key")

            if updates:
                self.db.set_settings_bulk(updates, secret_keys=secret_keys)
            self._current = self._build_from_db()
            return self._current

    def reset_to_defaults(self, *, keep_llm_key: bool = True) -> RuntimeConfig:
        """清除資料庫中的動態覆寫並恢復至 .env／內建預設值（預設保留已加密的 LLM API Key）。"""
        with self._lock:
            self.db.clear_settings(keep_secret_keys=keep_llm_key)
            self._current = self._build_from_db()
            return self._current


db = Database(default_settings.db_path, default_settings.app_secret_key)
runtime_config = RuntimeConfigManager(db, default_settings)
