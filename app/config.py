from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

_ADMIN_PATH_RE = re.compile(r"^/[a-zA-Z0-9][a-zA-Z0-9/_-]{1,48}$")


def _load_dotenv(env_path: Path) -> None:
    """輕量載入 .env 檔案，不額外引入第三方套件（支援 export、成對引號與行尾註解）。"""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            else:
                # 剝除未加引號的行尾註解（須以空白前導，保留密碼中的 foo#bar）
                val = re.sub(r"\s+#.*$", "", val).strip()
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def _env_int(name: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = max(minimum, int(raw))
        return min(maximum, val) if maximum is not None else val
    except ValueError:
        return default


def _env_bool_optional(name: str) -> bool | None:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return None
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return None


def _normalize_admin_path(raw: str) -> str:
    clean = (raw or "/admin").strip()
    if not clean.startswith("/"):
        clean = "/" + clean
    clean = clean.rstrip("/") or "/admin"
    reserved = {"/", "/api", "/static", "/health", "/docs", "/redoc", "/openapi.json"}
    if clean in reserved or clean.startswith(("/api/", "/static/")) or "//" in clean:
        return "/admin"
    if not _ADMIN_PATH_RE.match(clean):
        return "/admin"
    return clean


def _load_or_create_secret_key(db_path: Path) -> str:
    env_secret = os.environ.get("APP_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    key_file = db_path.parent / ".secret_key"
    try:
        if key_file.is_file():
            if os.name == "posix":
                try:
                    os.chmod(key_file, 0o600)
                except OSError:
                    pass
            existing = key_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(db_path.parent, 0o700)
            except OSError:
                pass
        generated = secrets.token_hex(32)
        if os.name == "posix":
            # 原子 0600 建檔再取代，消除 write_text + chmod 之間的短暫全域可讀競態
            tmp_key = key_file.with_name(f".secret_key.tmp.{os.getpid()}.{secrets.token_hex(4)}")
            fd = os.open(str(tmp_key), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(generated)
                os.replace(tmp_key, key_file)
            except Exception:
                tmp_key.unlink(missing_ok=True)
                raise
        else:
            key_file.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return secrets.token_hex(32)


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
    # 選配外部 Vision LLM 預設設定（可於管理端即時覆寫與加密保存）
    llm_provider: str = "openai"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_pages: int = 15
    llm_timeout_seconds: int = 90
    # SQLite 持久化資料庫與專屬管理端設定（僅由伺服器環境變數控制開關）
    db_path: Path = BASE_DIR / "data" / "db" / "litebox.db"
    admin_enabled: bool = False
    admin_path: str = "/admin"
    admin_username: str = "admin"
    admin_password: str = ""
    # 安全強化設定：代理標頭信任模式（auto | always | never）與非管理員本機 BYOK 開關
    trust_proxy_headers: str = "auto"
    allow_local_byok_llm: bool = False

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

    db_raw = os.environ.get("DB_PATH", "./data/db/litebox.db").strip() or "./data/db/litebox.db"
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    secret = _load_or_create_secret_key(db_path)

    admin_username = os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    admin_enabled_env = _env_bool_optional("ADMIN_ENABLED")
    # 明確設 ADMIN_ENABLED=false 時徹底關閉管理端；未設定時僅在設定了 ADMIN_PASSWORD 才自動開啟
    admin_enabled = admin_enabled_env if admin_enabled_env is not None else bool(admin_password)
    admin_path = _normalize_admin_path(os.environ.get("ADMIN_PATH", "/admin"))

    trust_proxy = (os.environ.get("TRUST_PROXY_HEADERS", "auto").strip().lower() or "auto")
    if trust_proxy not in ("auto", "always", "never"):
        trust_proxy = "auto"
    allow_local_byok = bool(_env_bool_optional("ALLOW_LOCAL_BYOK_LLM") or False)

    return Settings(
        app_password=os.environ.get("APP_PASSWORD", "").strip(),
        app_secret_key=secret,
        host=os.environ.get("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_env_int("PORT", 8000, minimum=1, maximum=65535),
        temp_dir=temp_path,
        file_ttl_minutes=_env_int("FILE_TTL_MINUTES", 20, minimum=1),
        cleanup_interval_seconds=_env_int("CLEANUP_INTERVAL_SECONDS", 60, minimum=5),
        max_file_size_mb=_env_int("MAX_FILE_SIZE_MB", 100, minimum=1),
        max_temp_dir_mb=_env_int("MAX_TEMP_DIR_MB", 512, minimum=32),
        min_free_disk_mb=_env_int("MIN_FREE_DISK_MB", 500, minimum=50),
        job_timeout_seconds=_env_int("JOB_TIMEOUT_SECONDS", 600, minimum=15),
        max_queue_size=_env_int("MAX_QUEUE_SIZE", 12, minimum=1),
        llm_provider=(os.environ.get("LLM_PROVIDER", "openai").strip().lower() or "openai"),
        llm_base_url=os.environ.get("LLM_BASE_URL", "").strip(),
        llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
        llm_model=os.environ.get("LLM_MODEL", "").strip(),
        llm_max_pages=_env_int("LLM_MAX_PAGES", 15, minimum=1),
        llm_timeout_seconds=_env_int("LLM_TIMEOUT_SECONDS", 90, minimum=15),
        db_path=db_path,
        admin_enabled=admin_enabled,
        admin_path=admin_path,
        admin_username=admin_username,
        admin_password=admin_password,
        trust_proxy_headers=trust_proxy,
        allow_local_byok_llm=allow_local_byok,
    )


settings = load_settings()
