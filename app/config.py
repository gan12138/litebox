from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(env_path: Path) -> None:
    """輕量載入 .env 檔案，不額外引入第三方套件。"""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


BASE_DIR = Path(__file__).resolve().parent.parent
_load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    app_password: str
    app_secret_key: str
    host: str
    port: int
    temp_dir: Path
    file_ttl_minutes: int
    cleanup_interval_seconds: int
    max_file_size_mb: int
    max_temp_dir_mb: int
    min_free_disk_mb: int
    job_timeout_seconds: int
    max_queue_size: int
    # 選配外部 Vision LLM 設定（留空則完全停用，或由使用者於前端按需填寫）
    llm_provider: str = "openai"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_pages: int = 15
    llm_timeout_seconds: int = 90

    @property
    def auth_enabled(self) -> bool:
        return bool(self.app_password)

    @property
    def server_llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_model)

    @property
    def file_ttl_seconds(self) -> int:
        return self.file_ttl_minutes * 60

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def max_temp_dir_bytes(self) -> int:
        return self.max_temp_dir_mb * 1024 * 1024

    @property
    def min_free_disk_bytes(self) -> int:
        return self.min_free_disk_mb * 1024 * 1024


def load_settings() -> Settings:
    temp_raw = os.environ.get("TEMP_DIR", "./data/tmp").strip() or "./data/tmp"
    temp_path = Path(temp_raw)
    if not temp_path.is_absolute():
        temp_path = (BASE_DIR / temp_path).resolve()

    secret = os.environ.get("APP_SECRET_KEY", "").strip() or secrets.token_hex(32)
    return Settings(
        app_password=os.environ.get("APP_PASSWORD", "").strip(),
        app_secret_key=secret,
        host=os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_env_int("PORT", 8000, minimum=1),
        temp_dir=temp_path,
        file_ttl_minutes=_env_int("FILE_TTL_MINUTES", 20, minimum=1),
        cleanup_interval_seconds=_env_int("CLEANUP_INTERVAL_SECONDS", 60, minimum=5),
        max_file_size_mb=_env_int("MAX_FILE_SIZE_MB", 100, minimum=1),
        max_temp_dir_mb=_env_int("MAX_TEMP_DIR_MB", 512, minimum=32),
        min_free_disk_mb=_env_int("MIN_FREE_DISK_MB", 500, minimum=50),
        job_timeout_seconds=_env_int("JOB_TIMEOUT_SECONDS", 180, minimum=15),
        max_queue_size=_env_int("MAX_QUEUE_SIZE", 12, minimum=1),
        llm_provider=(os.environ.get("LLM_PROVIDER", "openai").strip().lower() or "openai"),
        llm_base_url=os.environ.get("LLM_BASE_URL", "").strip(),
        llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
        llm_model=os.environ.get("LLM_MODEL", "").strip(),
        llm_max_pages=_env_int("LLM_MAX_PAGES", 15, minimum=1),
        llm_timeout_seconds=_env_int("LLM_TIMEOUT_SECONDS", 90, minimum=15),
    )


settings = load_settings()
