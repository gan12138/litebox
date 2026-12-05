from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request, Response

from app.config import Settings, settings as default_settings
from app.db import Database
from app.runtime_config import RuntimeConfigManager, db as default_db, runtime_config as default_runtime

SESSION_COOKIE_NAME = "litebox_session"
GUEST_COOKIE_NAME = "litebox_guest"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 天長效登入
RATE_LIMIT_WINDOW_SECONDS = 300
RATE_LIMIT_MAX_FAILURES = 8
RATE_LIMIT_MAX_ACCOUNT_FAILURES = 12
REGISTER_WINDOW_SECONDS = 900
REGISTER_MAX_PER_IP = 6
LLM_TEST_WINDOW_SECONDS = 300
LLM_TEST_MAX_PER_IP = 20
_MAX_RATE_BUCKETS = 512

_TRUSTED_PROXY_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


@dataclass
class Actor:
    role: str  # guest | user | admin
    user: dict[str, Any] | None
    owner_id: str  # user:<id> 或 guest:<guest_id>（用於嚴格隔離任務清單與下載權限）
    quota_key: str  # user:<id> 或 guest_ip:<hash>（用於防清除 Cookie 繞過訪客日配額）
    guest_id: str | None
    ip: str

    @property
    def is_authenticated(self) -> bool:
        return self.user is not None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin" and self.user is not None


class AuthManager:
    """三層角色認證管理器（訪客簽章隔離 + 會員／管理員 Session Cookie + 防爆破限流）。"""

    def __init__(
        self,
        cfg: Settings | None = None,
        database: Database | None = None,
        rt_cfg: RuntimeConfigManager | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self.db = database or default_db
        self.rt = rt_cfg or default_runtime
        self._failures: dict[str, list[float]] = defaultdict(list)
        self._registrations: dict[str, list[float]] = defaultdict(list)
        self._llm_tests: dict[str, list[float]] = defaultdict(list)
        self._generic_limits: dict[str, list[float]] = defaultdict(list)

    @property
    def enabled(self) -> bool:
        return self.cfg.auth_enabled

    def _signing_key(self) -> bytes:
        raw = f"{self.cfg.app_secret_key}:{self.cfg.app_password}".encode("utf-8")
        return hashlib.sha256(raw).digest()

    def _user_signing_key(self) -> bytes:
        raw = f"{self.cfg.app_secret_key}:litebox-user-session-v2".encode("utf-8")
        return hashlib.sha256(raw).digest()

    def _guest_signing_key(self) -> bytes:
        raw = f"{self.cfg.app_secret_key}:litebox-guest-id-v2".encode("utf-8")
        return hashlib.sha256(raw).digest()

    # ------------------------------------------------------------------
    # 相容舊版單人密碼 Token 方法（保留既有單元測試相容）
    # ------------------------------------------------------------------
    def create_token(self) -> str:
        expiry = int(time.time()) + SESSION_MAX_AGE_SECONDS
        nonce = secrets.token_hex(12)
        payload = f"{expiry}.{nonce}"
        sig = hmac.new(self._signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_token(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token or len(token) > 256:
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

    # ------------------------------------------------------------------
    # 新版會員 / 管理員 Session Token（含 session_version 即時失效支援）
    # ------------------------------------------------------------------
    def create_user_token(self, user: dict[str, Any]) -> str:
        expiry = int(time.time()) + SESSION_MAX_AGE_SECONDS
        nonce = secrets.token_hex(10)
        payload = f"u.{user['id']}.{user['session_version']}.{expiry}.{nonce}"
        sig = hmac.new(self._user_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_user_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 256:
            return None
        parts = token.split(".")
        if len(parts) != 6 or parts[0] != "u":
            return None
        _, uid_str, ver_str, exp_str, nonce, provided_sig = parts
        try:
            uid = int(uid_str)
            ver = int(ver_str)
            expiry = int(exp_str)
        except ValueError:
            return None
        if expiry < int(time.time()):
            return None
        payload = f"u.{uid_str}.{ver_str}.{exp_str}.{nonce}"
        expected_sig = hmac.new(
            self._user_signing_key(), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            return None

        user = self.db.get_user_by_id(uid)
        if not user or not user["is_active"]:
            return None
        if int(user["session_version"]) != ver:
            return None
        return user

    # ------------------------------------------------------------------
    # 訪客簽章 Cookie（確保不同訪客彼此無法看到或下載對方檔案）
    # ------------------------------------------------------------------
    def create_guest_token(self) -> tuple[str, str]:
        gid = secrets.token_hex(12)
        payload = f"g.{gid}"
        sig = hmac.new(self._guest_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return gid, f"{payload}.{sig}"

    def verify_guest_token(self, token: str | None) -> str | None:
        if not token or len(token) > 256:
            return None
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "g":
            return None
        _, gid, provided_sig = parts
        if len(gid) < 12 or len(gid) > 48:
            return None
        payload = f"g.{gid}"
        expected_sig = hmac.new(
            self._guest_signing_key(), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            return None
        return gid

    # ------------------------------------------------------------------
    # IP 解析（防公網偽造 X-Forwarded-For 繞過限流與訪客配額）與限流防爆破
    # ------------------------------------------------------------------
    @staticmethod
    def _is_trusted_proxy_peer(peer_host: str) -> bool:
        """auto 模式下僅信任來自本機、私網（Docker / 本機反向代理，含雙棧 IPv4-mapped IPv6）或測試客戶端的轉發標頭。"""
        host = (peer_host or "").strip()
        if not host:
            return False
        if host in ("testclient", "localhost", "127.0.0.1", "::1"):
            return True
        try:
            addr = ipaddress.ip_address(host)
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
                addr = addr.ipv4_mapped
            return any(addr in net for net in _TRUSTED_PROXY_NETS)
        except ValueError:
            return False

    @staticmethod
    def _clean_ip_str(raw: str) -> str:
        val = (raw or "").strip().strip("[]")
        # 去除 IPv4:port 後綴（不破壞 IPv6）
        if val.count(":") == 1 and "." in val:
            val = val.split(":", 1)[0]
        # 去除 IPv6 介面區段後綴（如 fe80::1%eth0）
        if "%" in val:
            val = val.split("%", 1)[0]
        return val[:64]

    @staticmethod
    def _parse_valid_ip(raw: str) -> str | None:
        cleaned = AuthManager._clean_ip_str(raw)
        if not cleaned:
            return None
        try:
            addr = ipaddress.ip_address(cleaned)
            # 歸一化 IPv4-mapped IPv6（::ffff:1.2.3.4 → 1.2.3.4），杜絕雙表記法繞過訪客限額與限流桶
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
                addr = addr.ipv4_mapped
            return str(addr)
        except ValueError:
            return None

    def is_trusted_proxy_request(self, request: Request) -> bool:
        peer = request.client.host if request.client and request.client.host else "unknown"
        mode = getattr(self.cfg, "trust_proxy_headers", "auto")
        return mode == "always" or (mode == "auto" and self._is_trusted_proxy_peer(peer))

    def client_ip(self, request: Request) -> str:
        peer = request.client.host if request.client and request.client.host else "unknown"
        if self.is_trusted_proxy_request(request):
            raw_xff = request.headers.get("x-forwarded-for", "")
            if raw_xff:
                # 嚴格驗證 IP 語法並「由右至左」略過受信任私網代理，徹底阻斷攻擊者夾帶偽造最左端 X-Forwarded-For 繞過限流與配額
                valid_ips = [ip for part in raw_xff.split(",") if (ip := self._parse_valid_ip(part))]
                if valid_ips:
                    for candidate in reversed(valid_ips):
                        if not self._is_trusted_proxy_peer(candidate):
                            return candidate
                    # 若整條鏈皆為內網位址（如純 LAN 自架環境），回退取最左端合法內網 IP
                    return valid_ips[0]
            real_ip = self._parse_valid_ip(request.headers.get("x-real-ip", ""))
            if real_ip:
                return real_ip
        return self._parse_valid_ip(peer) or self._clean_ip_str(peer) or "unknown"

    def _guest_quota_key(self, ip: str) -> str:
        digest = hashlib.sha256(f"{self.cfg.app_secret_key}:{ip}".encode("utf-8")).hexdigest()[:16]
        return f"guest_ip:{digest}"

    def _prune_window(
        self,
        bucket: dict[str, list[float]],
        ip: str,
        now: float,
        window: int,
        *,
        global_sweep_window: int | None = None,
    ) -> None:
        cutoff = now - window
        if ip in bucket:
            bucket[ip] = [ts for ts in bucket[ip] if ts > cutoff]
            if not bucket[ip]:
                bucket.pop(ip, None)
        # 防止惡意大量隨機 IP 探測造成限流表無限膨脹吃光 1C1G 記憶體
        if len(bucket) > _MAX_RATE_BUCKETS:
            sweep_cutoff = now - (global_sweep_window if global_sweep_window is not None else window)
            for k in list(bucket.keys()):
                kept = [ts for ts in bucket[k] if ts > sweep_cutoff]
                if kept:
                    bucket[k] = kept
                else:
                    bucket.pop(k, None)
            if len(bucket) > _MAX_RATE_BUCKETS:
                # 仍超標時優先淘汰低頻單次探測鍵（防止假 IP 洪水擠掉已被鎖定的高頻暴力破解者）
                evict_order = sorted(bucket.items(), key=lambda kv: (len(kv[1]), kv[1][-1] if kv[1] else 0.0))
                for k, _ in evict_order[: len(bucket) // 2]:
                    bucket.pop(k, None)

    @staticmethod
    def _calc_retry_after(timestamps: list[float], now: float, window: int) -> int:
        if not timestamps:
            return max(1, int(window))
        return max(1, min(int(window), int(timestamps[0] + window - now) + 1))

    def check_login_rate_limit(self, request: Request, username: str = "") -> str:
        ip = self.client_ip(request)
        now = time.time()
        self._prune_window(self._failures, ip, now, RATE_LIMIT_WINDOW_SECONDS)
        if len(self._failures.get(ip, [])) >= RATE_LIMIT_MAX_FAILURES:
            oldest = self._failures[ip][0]
            retry_after = max(1, min(RATE_LIMIT_WINDOW_SECONDS, int(oldest + RATE_LIMIT_WINDOW_SECONDS - now) + 1))
            raise HTTPException(
                status_code=429,
                detail="登入失敗次數過多，請稍候數分鐘後再試。",
                headers={"Retry-After": str(retry_after)},
            )
        acct = (username or "").strip().lower()
        if acct:
            acct_key = f"acct:{acct[:64]}"
            self._prune_window(self._failures, acct_key, now, RATE_LIMIT_WINDOW_SECONDS)
            if len(self._failures.get(acct_key, [])) >= RATE_LIMIT_MAX_ACCOUNT_FAILURES:
                oldest_a = self._failures[acct_key][0]
                retry_after_a = max(
                    1, min(RATE_LIMIT_WINDOW_SECONDS, int(oldest_a + RATE_LIMIT_WINDOW_SECONDS - now) + 1)
                )
                raise HTTPException(
                    status_code=429,
                    detail="此帳號短時間內登入失敗過多，已暫時鎖定保護，請稍候數分鐘後再試。",
                    headers={"Retry-After": str(retry_after_a)},
                )
        return ip

    def record_login_failure(self, ip: str, username: str = "") -> None:
        now = time.time()
        self._failures[ip].append(now)
        acct = (username or "").strip().lower()
        if acct:
            self._failures[f"acct:{acct[:64]}"].append(now)

    def clear_login_failures(self, ip: str, username: str = "") -> None:
        self._failures.pop(ip, None)
        acct = (username or "").strip().lower()
        if acct:
            self._failures.pop(f"acct:{acct[:64]}", None)

    def check_register_rate_limit(self, request: Request) -> str:
        ip = self.client_ip(request)
        now = time.time()
        self._prune_window(self._registrations, ip, now, REGISTER_WINDOW_SECONDS)
        if len(self._registrations.get(ip, [])) >= REGISTER_MAX_PER_IP:
            retry_after = self._calc_retry_after(self._registrations[ip], now, REGISTER_WINDOW_SECONDS)
            raise HTTPException(
                status_code=429,
                detail="短時間內註冊次數過多，請稍後再試。",
                headers={"Retry-After": str(retry_after)},
            )
        return ip

    def record_registration(self, ip: str) -> None:
        self._registrations[ip].append(time.time())

    def check_llm_test_rate_limit(self, request: Request) -> None:
        ip = self.client_ip(request)
        now = time.time()
        self._prune_window(self._llm_tests, ip, now, LLM_TEST_WINDOW_SECONDS)
        if len(self._llm_tests.get(ip, [])) >= LLM_TEST_MAX_PER_IP:
            retry_after = self._calc_retry_after(self._llm_tests[ip], now, LLM_TEST_WINDOW_SECONDS)
            raise HTTPException(
                status_code=429,
                detail="AI 連線測試頻率過高，請稍後再試。",
                headers={"Retry-After": str(retry_after)},
            )
        self._llm_tests[ip].append(now)

    def check_rate_limit(
        self,
        key: str,
        *,
        limit: int = 30,
        window_seconds: int = 60,
        detail: str = "操作頻率過高，請稍後再試。",
    ) -> None:
        now = time.time()
        self._prune_window(
            self._generic_limits,
            key,
            now,
            window_seconds,
            global_sweep_window=max(window_seconds, 900),
        )
        if len(self._generic_limits.get(key, [])) >= limit:
            retry_after = self._calc_retry_after(self._generic_limits[key], now, window_seconds)
            raise HTTPException(
                status_code=429,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )
        self._generic_limits[key].append(now)

    # ------------------------------------------------------------------
    # Cookie 寫入與清除
    # ------------------------------------------------------------------
    def is_https_request(self, request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        if self.is_trusted_proxy_request(request):
            fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
            if fwd_proto == "https":
                return True
            fwd_scheme = request.headers.get("x-forwarded-scheme", "").split(",")[0].strip().lower()
            if fwd_scheme == "https":
                return True
            # RFC 7239 Forwarded: for=...;proto=https;host=...
            raw_forwarded = request.headers.get("forwarded", "")
            if raw_forwarded:
                first_hop = raw_forwarded.split(",")[0]
                for part in first_hop.split(";"):
                    k, sep, v = part.strip().partition("=")
                    if sep and k.strip().lower() == "proto" and v.strip().strip('"').lower() == "https":
                        return True
        return False

    def _is_https(self, request: Request) -> bool:
        return self.is_https_request(request)

    def set_user_session_cookie(self, response: Response, request: Request, user: dict[str, Any]) -> None:
        token = self.create_user_token(user)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=self._is_https(request),
            path="/",
        )

    def ensure_guest_cookie(self, request: Request, response: Response) -> str:
        existing = self.verify_guest_token(request.cookies.get(GUEST_COOKIE_NAME))
        if existing:
            return existing
        gid, token = self.create_guest_token()
        response.set_cookie(
            key=GUEST_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=self._is_https(request),
            path="/",
        )
        return gid

    def clear_session_cookie(self, response: Response, request: Request | None = None) -> None:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=self._is_https(request) if request is not None else False,
        )

    def resolve_actor(self, request: Request, response: Response | None = None) -> Actor:
        ip = self.client_ip(request)
        user = self.verify_user_token(request.cookies.get(SESSION_COOKIE_NAME))
        if user is not None:
            return Actor(
                role=user["role"],
                user=user,
                owner_id=f"user:{user['id']}",
                quota_key=f"user:{user['id']}",
                guest_id=None,
                ip=ip,
            )

        gid = self.verify_guest_token(request.cookies.get(GUEST_COOKIE_NAME))
        if gid is None:
            if response is not None:
                gid = self.ensure_guest_cookie(request, response)
            else:
                gid = f"ephemeral_{secrets.token_hex(8)}"
        return Actor(
            role="guest",
            user=None,
            owner_id=f"guest:{gid}",
            quota_key=self._guest_quota_key(ip),
            guest_id=gid,
            ip=ip,
        )


auth_manager = AuthManager()


def get_actor(request: Request, response: Response) -> Actor:
    return auth_manager.resolve_actor(request, response)


def require_portal_access(actor: Actor = Depends(get_actor)) -> Actor:
    if actor.role == "guest" and not default_runtime.get().guest_enabled:
        raise HTTPException(
            status_code=401,
            detail="目前未開放訪客模式，請先登入或註冊帳號以使用此服務。",
        )
    return actor


def require_logged_in(actor: Actor = Depends(get_actor)) -> Actor:
    if not actor.is_authenticated:
        raise HTTPException(status_code=401, detail="請先登入帳號以執行此操作。")
    return actor


def require_admin(actor: Actor = Depends(get_actor)) -> Actor:
    if not auth_manager.cfg.admin_enabled:
        raise HTTPException(status_code=404, detail="找不到此頁面。")
    if not actor.is_admin:
        raise HTTPException(status_code=403, detail="此功能僅限管理員權限存取。")
    return actor
