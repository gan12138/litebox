from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict

from fastapi import HTTPException, Request, Response

from app.config import Settings, settings as default_settings

SESSION_COOKIE_NAME = "litebox_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 天長效登入，方便個人裝置日常使用
RATE_LIMIT_WINDOW_SECONDS = 300
RATE_LIMIT_MAX_FAILURES = 8


class AuthManager:
    """輕量級單人存取密碼鎖（HMAC-SHA256 簽章 Cookie + 簡易暴力破解防護）。"""

    def __init__(self, cfg: Settings | None = None) -> None:
        self.cfg = cfg or default_settings
        self._failures: dict[str, list[float]] = defaultdict(list)

    @property
    def enabled(self) -> bool:
        return self.cfg.auth_enabled

    def _signing_key(self) -> bytes:
        raw = f"{self.cfg.app_secret_key}:{self.cfg.app_password}".encode("utf-8")
        return hashlib.sha256(raw).digest()

    def create_token(self) -> str:
        expiry = int(time.time()) + SESSION_MAX_AGE_SECONDS
        nonce = secrets.token_hex(12)
        payload = f"{expiry}.{nonce}"
        sig = hmac.new(self._signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_token(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token:
            return False
        parts = token.split(".")
        if len(parts) != 3:
            return False
        expiry_str, nonce, provided_sig = parts
        try:
            expiry = int(expiry_str)
        except ValueError:
            return False
        if expiry < int(time.time()):
            return False
        payload = f"{expiry_str}.{nonce}"
        expected_sig = hmac.new(
            self._signing_key(), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(provided_sig, expected_sig)

    def _client_ip(self, request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
        return request.client.host if request.client else "unknown"

    def _prune_failures(self, ip: str, now: float) -> None:
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        self._failures[ip] = [ts for ts in self._failures[ip] if ts > cutoff]
        if not self._failures[ip]:
            self._failures.pop(ip, None)

    def check_password(self, request: Request, password: str) -> bool:
        if not self.enabled:
            return True
        ip = self._client_ip(request)
        now = time.time()
        self._prune_failures(ip, now)
        if len(self._failures.get(ip, [])) >= RATE_LIMIT_MAX_FAILURES:
            raise HTTPException(
                status_code=429,
                detail="密碼嘗試次數過多，請 5 分鐘後再試。",
            )
        ok = hmac.compare_digest(password.encode("utf-8"), self.cfg.app_password.encode("utf-8"))
        if ok:
            self._failures.pop(ip, None)
            return True
        self._failures[ip].append(now)
        return False

    def set_session_cookie(self, response: Response, request: Request) -> None:
        token = self.create_token()
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")

    def is_authenticated(self, request: Request) -> bool:
        if not self.enabled:
            return True
        cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
        return self.verify_token(cookie_val)


auth_manager = AuthManager()


def require_auth(request: Request) -> None:
    if not auth_manager.is_authenticated(request):
        raise HTTPException(status_code=401, detail="請先輸入存取密碼以使用此服務。")
