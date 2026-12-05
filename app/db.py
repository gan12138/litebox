"""輕量級 SQLite 資料持久化層（專為 1C1G 低階 VPS 最佳化，零額外第三方依賴）。

負責管理：
- 使用者帳號（含預留 Email 欄位與驗證狀態，方便日後接入郵件驗證）
- 系統動態設定（支援管理端熱更新與 API Key 靜態加密儲存）
- 邀請碼（控制註冊開放與名額）
- 每日用量與原子配額扣減（防併發超刷、自動清除 30 天前舊紀錄）
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,31}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INVITE_CODE_RE = re.compile(r"^[A-Z0-9_-]{4,32}$")

PBKDF2_ITERATIONS = 260_000
# 固定格式虛擬雜湊（同為 260,000 次迭代），帳號不存在時仍執行等耗時 PBKDF2 以阻斷帳號枚舉計時側通道
_DUMMY_PASSWORD_HASH = (
    f"pbkdf2_sha256${PBKDF2_ITERATIONS}$"
    "00112233445566778899aabbccddeeff$"
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)


def hash_password(password: str) -> str:
    """使用標準庫 PBKDF2-HMAC-SHA256 雜湊密碼，無額外記憶體峰值，適合 1C1G 環境。"""
    if len(password) < 6 or len(password) > 128:
        raise ValueError("密碼長度須介於 6 至 128 個字元之間。")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """常數時間比對密碼雜湊，防時序攻擊與超長密碼 PBKDF2 CPU DoS。"""
    if not password or not stored_hash or len(password) > 256 or "\x00" in password:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        if iterations < 10_000 or iterations > 2_000_000:
            return False
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except (ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(dk, expected)


def _derive_crypto_keys(master_secret: str) -> tuple[bytes, bytes]:
    raw = master_secret.encode("utf-8")
    enc_key = hmac.new(raw, b"litebox-secret-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(raw, b"litebox-secret-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        chunk_len = min(len(block), len(data) - offset)
        for i in range(chunk_len):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += chunk_len
        counter += 1
    return bytes(out)


def encrypt_secret(plaintext: str, master_secret: str) -> str:
    """純標準庫 Encrypt-then-MAC 加密（HMAC-SHA256 CTR + HMAC-SHA256 驗證標籤）。"""
    if not plaintext:
        return ""
    enc_key, mac_key = _derive_crypto_keys(master_secret)
    nonce = secrets.token_bytes(16)
    ct = _xor_keystream(enc_key, nonce, plaintext.encode("utf-8"))
    tag = hmac.new(mac_key, b"enc1" + nonce + ct, hashlib.sha256).digest()
    return f"enc1${nonce.hex()}${ct.hex()}${tag.hex()}"


def decrypt_secret(ciphertext: str, master_secret: str) -> str:
    """解密並驗證完整性；若密鑰更換或格式不符則安全回傳空字串。"""
    if not ciphertext:
        return ""
    if not ciphertext.startswith("enc1$"):
        return ""
    parts = ciphertext.split("$")
    if len(parts) != 4:
        return ""
    try:
        nonce = bytes.fromhex(parts[1])
        ct = bytes.fromhex(parts[2])
        tag = bytes.fromhex(parts[3])
    except ValueError:
        return ""
    enc_key, mac_key = _derive_crypto_keys(master_secret)
    expected_tag = hmac.new(mac_key, b"enc1" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        return ""
    try:
        return _xor_keystream(enc_key, nonce, ct).decode("utf-8")
    except UnicodeDecodeError:
        return ""


def mask_secret(raw: str) -> str:
    """將 API 金鑰遮罩為安全顯示字串（絕不明文下發至前端）。"""
    clean = (raw or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••••••"
    return f"{clean[:4]}••••{clean[-4:]}"


def validate_username(username: str) -> str:
    clean = (username or "").strip()
    if not USERNAME_RE.match(clean):
        raise ValueError("帳號名稱需為 3–32 碼英數字、底線或連字號，且須以英數字開頭。")
    return clean


def validate_email(email: str | None, *, required: bool = False) -> str | None:
    clean = (email or "").strip().lower()
    if not clean:
        if required:
            raise ValueError("請填寫電子郵件信箱。")
        return None
    if len(clean) > 120 or not EMAIL_RE.match(clean):
        raise ValueError("電子郵件格式不正確。")
    return clean


def _escape_like(text: str) -> str:
    """跳脫 SQLite LIKE 萬用字元（%、_、\\），避免搜尋底線或百分比時誤配整張表。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def today_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d")


def _row_to_user_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "email": row["email"] or "",
        "email_verified": bool(row["email_verified"]),
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "can_use_preset_llm": bool(row["can_use_preset_llm"]),
        "custom_max_file_size_mb": row["custom_max_file_size_mb"],
        "custom_daily_jobs_limit": row["custom_daily_jobs_limit"],
        "custom_daily_llm_limit": row["custom_daily_llm_limit"],
        "custom_daily_llm_pages_limit": row["custom_daily_llm_pages_limit"],
        "session_version": int(row["session_version"]),
        "created_at": float(row["created_at"]),
        "last_login_at": float(row["last_login_at"]) if row["last_login_at"] is not None else None,
        "note": row["note"] or "",
    }


class Database:
    """線程安全的輕量 SQLite（WAL 模式，限制快取 2 MB）管理器。"""

    def __init__(self, db_path: Path, secret_key: str) -> None:
        self.db_path = db_path
        self.secret_key = secret_key
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()
        self._tighten_file_permissions()

    def _tighten_file_permissions(self) -> None:
        """POSIX 主機上收緊資料庫目錄（0700）與 SQLite 主檔／WAL（0600），防其他系統帳號讀取密文金鑰。"""
        if os.name != "posix":
            return
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.db_path}{suffix}")
            if p.exists():
                try:
                    os.chmod(p, 0o600)
                except OSError:
                    pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA cache_size=-2000;")  # 嚴格限制 SQLite 快取約 2 MB，保護 1C1G 記憶體
        conn.execute("PRAGMA wal_autocheckpoint=200;")  # 約 800 KB 自動 WAL 截斷，防止長跑膨脹
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        email TEXT UNIQUE COLLATE NOCASE,
                        email_verified INTEGER NOT NULL DEFAULT 0,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'user',
                        is_active INTEGER NOT NULL DEFAULT 1,
                        can_use_preset_llm INTEGER NOT NULL DEFAULT 1,
                        custom_max_file_size_mb INTEGER,
                        custom_daily_jobs_limit INTEGER,
                        custom_daily_llm_limit INTEGER,
                        custom_daily_llm_pages_limit INTEGER,
                        session_version INTEGER NOT NULL DEFAULT 1,
                        created_at REAL NOT NULL,
                        last_login_at REAL,
                        note TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS system_settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS invite_codes (
                        code TEXT PRIMARY KEY COLLATE NOCASE,
                        max_uses INTEGER NOT NULL DEFAULT 1,
                        used_count INTEGER NOT NULL DEFAULT 0,
                        is_active INTEGER NOT NULL DEFAULT 1,
                        note TEXT NOT NULL DEFAULT '',
                        created_by INTEGER,
                        created_at REAL NOT NULL,
                        expires_at REAL
                    );

                    CREATE TABLE IF NOT EXISTS daily_usage (
                        day TEXT NOT NULL,
                        actor_key TEXT NOT NULL,
                        server_jobs INTEGER NOT NULL DEFAULT 0,
                        llm_jobs INTEGER NOT NULL DEFAULT 0,
                        llm_pages INTEGER NOT NULL DEFAULT 0,
                        bytes_uploaded INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (day, actor_key)
                    );

                    CREATE INDEX IF NOT EXISTS idx_daily_usage_day ON daily_usage(day);

                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at REAL NOT NULL,
                        actor TEXT NOT NULL,
                        action TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        ip TEXT NOT NULL DEFAULT ''
                    );

                    CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action);
                    """
                )
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 管理員引導初始化（僅由伺服器 .env 觸發，防公開搶註管理員）
    # ------------------------------------------------------------------
    def bootstrap_admin(self, username: str, password: str) -> dict[str, Any] | None:
        clean_user = (username or "").strip()
        clean_pw = (password or "").strip()
        if not clean_user or not clean_pw:
            return None
        clean_user = validate_username(clean_user)
        if len(clean_pw) < 6:
            raise ValueError("ADMIN_PASSWORD 長度至少需 6 個字元。")

        pw_fingerprint = hashlib.sha256(f"{clean_user}:{clean_pw}".encode("utf-8")).hexdigest()
        now = time.time()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (clean_user,)
                ).fetchone()
                last_fp_row = conn.execute(
                    "SELECT value FROM system_settings WHERE key = '_bootstrap_admin_fp'"
                ).fetchone()
                last_fp = json.loads(last_fp_row["value"]) if last_fp_row else ""

                if existing is None:
                    pw_hash = hash_password(clean_pw)
                    cur = conn.execute(
                        """
                        INSERT INTO users (
                            username, password_hash, role, is_active, can_use_preset_llm,
                            session_version, created_at, note
                        ) VALUES (?, ?, 'admin', 1, 1, 1, ?, '由伺服器環境變數初始化的管理員')
                        """,
                        (clean_user, pw_hash, now),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO system_settings(key, value, updated_at) VALUES (?, ?, ?)",
                        ("_bootstrap_admin_fp", json.dumps(pw_fingerprint), now),
                    )
                    row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
                else:
                    # 確保其為啟用中的 admin；僅在 .env 的 ADMIN_PASSWORD 變更時同步新密碼，保留管理端改密
                    if last_fp != pw_fingerprint:
                        pw_hash = hash_password(clean_pw)
                        conn.execute(
                            """
                            UPDATE users
                            SET role = 'admin', is_active = 1, can_use_preset_llm = 1,
                                password_hash = ?, session_version = session_version + 1
                            WHERE id = ?
                            """,
                            (pw_hash, existing["id"]),
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO system_settings(key, value, updated_at) VALUES (?, ?, ?)",
                            ("_bootstrap_admin_fp", json.dumps(pw_fingerprint), now),
                        )
                    elif existing["role"] != "admin" or not existing["is_active"]:
                        conn.execute(
                            "UPDATE users SET role = 'admin', is_active = 1, can_use_preset_llm = 1 WHERE id = ?",
                            (existing["id"],),
                        )
                    row = conn.execute("SELECT * FROM users WHERE id = ?", (existing["id"],)).fetchone()
                conn.execute("COMMIT")
                return _row_to_user_dict(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 動態系統設定（JSON 欄位 + 加密金鑰）
    # ------------------------------------------------------------------
    def get_all_settings(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM system_settings").fetchall()
                result: dict[str, Any] = {}
                for r in rows:
                    k = r["key"]
                    if k.startswith("_"):
                        continue
                    raw = r["value"]
                    if raw.startswith("enc1$"):
                        result[k] = decrypt_secret(raw, self.secret_key)
                    else:
                        try:
                            result[k] = json.loads(raw)
                        except json.JSONDecodeError:
                            result[k] = raw
                return result
            finally:
                conn.close()

    def set_settings_bulk(
        self,
        updates: dict[str, Any],
        *,
        secret_keys: set[str] | frozenset[str] = frozenset(),
        delete_keys: set[str] | frozenset[str] = frozenset(),
    ) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for key in delete_keys:
                    conn.execute("DELETE FROM system_settings WHERE key = ?", (key,))
                for key, val in updates.items():
                    if key.startswith("_"):
                        continue
                    if key in secret_keys:
                        stored = encrypt_secret(str(val or ""), self.secret_key) if val else ""
                    else:
                        stored = json.dumps(val, ensure_ascii=False)
                    conn.execute(
                        "INSERT OR REPLACE INTO system_settings(key, value, updated_at) VALUES (?, ?, ?)",
                        (key, stored, now),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 使用者帳號 CRUD
    # ------------------------------------------------------------------
    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                return _row_to_user_dict(row)
            finally:
                conn.close()

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)
                ).fetchone()
                return _row_to_user_dict(row)
            finally:
                conn.close()

    def count_users(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS active,
                        SUM(CASE WHEN role = 'admin' AND is_active = 1 THEN 1 ELSE 0 END) AS admins,
                        SUM(CASE WHEN can_use_preset_llm = 1 AND is_active = 1 THEN 1 ELSE 0 END) AS llm_enabled
                    FROM users
                    """
                ).fetchone()
                return {
                    "total": int(row["total"] or 0),
                    "active": int(row["active"] or 0),
                    "admins": int(row["admins"] or 0),
                    "llm_enabled": int(row["llm_enabled"] or 0),
                }
            finally:
                conn.close()

    def list_users(self, search: str = "", limit: int = 200) -> list[dict[str, Any]]:
        day = today_str()
        q = (search or "").strip()
        with self._lock:
            conn = self._connect()
            try:
                if q:
                    like = f"%{_escape_like(q)}%"
                    rows = conn.execute(
                        """
                        SELECT u.*,
                               COALESCE(d.server_jobs, 0) AS today_jobs,
                               COALESCE(d.llm_jobs, 0) AS today_llm_jobs,
                               COALESCE(d.llm_pages, 0) AS today_llm_pages
                        FROM users u
                        LEFT JOIN daily_usage d
                            ON d.day = ? AND d.actor_key = ('user:' || u.id)
                        WHERE u.username LIKE ? ESCAPE '\\'
                           OR COALESCE(u.email, '') LIKE ? ESCAPE '\\'
                           OR u.note LIKE ? ESCAPE '\\'
                        ORDER BY CASE WHEN u.role = 'admin' THEN 0 ELSE 1 END, u.created_at DESC
                        LIMIT ?
                        """,
                        (day, like, like, like, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT u.*,
                               COALESCE(d.server_jobs, 0) AS today_jobs,
                               COALESCE(d.llm_jobs, 0) AS today_llm_jobs,
                               COALESCE(d.llm_pages, 0) AS today_llm_pages
                        FROM users u
                        LEFT JOIN daily_usage d
                            ON d.day = ? AND d.actor_key = ('user:' || u.id)
                        ORDER BY CASE WHEN u.role = 'admin' THEN 0 ELSE 1 END, u.created_at DESC
                        LIMIT ?
                        """,
                        (day, limit),
                    ).fetchall()

                out: list[dict[str, Any]] = []
                for r in rows:
                    item = _row_to_user_dict(r)
                    assert item is not None
                    item["today_usage"] = {
                        "server_jobs": int(r["today_jobs"]),
                        "llm_jobs": int(r["today_llm_jobs"]),
                        "llm_pages": int(r["today_llm_pages"]),
                    }
                    out.append(item)
                return out
            finally:
                conn.close()

    def create_user(
        self,
        username: str,
        password: str,
        *,
        email: str | None = None,
        require_email: bool = False,
        role: str = "user",
        is_active: bool = True,
        can_use_preset_llm: bool = True,
        custom_max_file_size_mb: int | None = None,
        custom_daily_jobs_limit: int | None = None,
        custom_daily_llm_limit: int | None = None,
        custom_daily_llm_pages_limit: int | None = None,
        note: str = "",
        invite_code: str | None = None,
        reserved_usernames: set[str] | frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        clean_user = validate_username(username)
        if clean_user.lower() in {r.lower() for r in reserved_usernames}:
            raise ValueError("此帳號名稱為系統保留字，請改用其他名稱。")
        clean_email = validate_email(email, required=require_email)
        pw_hash = hash_password(password)
        clean_role = "admin" if role == "admin" else "user"
        now = time.time()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if invite_code is not None:
                    code_clean = invite_code.strip().upper()
                    if not code_clean:
                        raise ValueError("目前採邀請碼註冊制，請填寫有效的邀請碼。")
                    inv = conn.execute(
                        "SELECT * FROM invite_codes WHERE code = ? COLLATE NOCASE", (code_clean,)
                    ).fetchone()
                    if inv is None or not inv["is_active"]:
                        raise ValueError("邀請碼無效或已停用。")
                    if inv["expires_at"] is not None and float(inv["expires_at"]) < now:
                        raise ValueError("此邀請碼已過期。")
                    if int(inv["max_uses"]) > 0 and int(inv["used_count"]) >= int(inv["max_uses"]):
                        raise ValueError("此邀請碼已達使用上限。")

                dup = conn.execute(
                    "SELECT id FROM users WHERE username = ? COLLATE NOCASE", (clean_user,)
                ).fetchone()
                if dup:
                    raise ValueError("此帳號名稱已被註冊，請換一個名稱。")

                if clean_email:
                    dup_email = conn.execute(
                        "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (clean_email,)
                    ).fetchone()
                    if dup_email:
                        raise ValueError("此電子郵件已被使用。")

                cur = conn.execute(
                    """
                    INSERT INTO users (
                        username, email, email_verified, password_hash, role, is_active,
                        can_use_preset_llm, custom_max_file_size_mb, custom_daily_jobs_limit,
                        custom_daily_llm_limit, custom_daily_llm_pages_limit,
                        session_version, created_at, note
                    ) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        clean_user,
                        clean_email,
                        pw_hash,
                        clean_role,
                        1 if is_active else 0,
                        1 if can_use_preset_llm else 0,
                        custom_max_file_size_mb,
                        custom_daily_jobs_limit,
                        custom_daily_llm_limit,
                        custom_daily_llm_pages_limit,
                        now,
                        (note or "").strip()[:200],
                    ),
                )

                if invite_code is not None:
                    conn.execute(
                        "UPDATE invite_codes SET used_count = used_count + 1 WHERE code = ? COLLATE NOCASE",
                        (invite_code.strip().upper(),),
                    )

                row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
                conn.execute("COMMIT")
                user = _row_to_user_dict(row)
                assert user is not None
                return user
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def authenticate_user(self, identifier: str, password: str) -> dict[str, Any] | None:
        ident = (identifier or "").strip()
        if not ident or not password:
            return None
        # 1. 短暫持鎖僅讀取帳號快照，避免 260,000 次 PBKDF2 雜湊長時間阻塞其他請求
        user_id: int | None = None
        stored_hash = _DUMMY_PASSWORD_HASH
        is_active = True
        with self._lock:
            conn = self._connect()
            try:
                if "@" in ident:
                    row = conn.execute(
                        "SELECT id, password_hash, is_active FROM users WHERE email = ? COLLATE NOCASE",
                        (ident.lower(),),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT id, password_hash, is_active FROM users WHERE username = ? COLLATE NOCASE",
                        (ident,),
                    ).fetchone()
                if row is not None:
                    user_id = int(row["id"])
                    stored_hash = str(row["password_hash"])
                    is_active = bool(row["is_active"])
            finally:
                conn.close()

        # 2. 在鎖外進行常數時間密碼比對（即使帳號不存在仍跑等量 PBKDF2，杜絕帳號枚舉計時側通道）
        password_ok = verify_password(password, stored_hash)
        if user_id is None or not password_ok:
            return None
        if not is_active:
            raise PermissionError("此帳號已被管理員停用。")

        # 3. 僅於驗證成功後短暫持鎖更新最後登入時間
        with self._lock:
            conn = self._connect()
            try:
                now = time.time()
                conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user_id))
                updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                return _row_to_user_dict(updated)
            finally:
                conn.close()

    def update_user(
        self,
        user_id: int,
        *,
        is_active: bool | None = None,
        can_use_preset_llm: bool | None = None,
        email: str | None = ...,  # type: ignore[assignment]
        custom_max_file_size_mb: int | None = ...,  # type: ignore[assignment]
        custom_daily_jobs_limit: int | None = ...,  # type: ignore[assignment]
        custom_daily_llm_limit: int | None = ...,  # type: ignore[assignment]
        custom_daily_llm_pages_limit: int | None = ...,  # type: ignore[assignment]
        note: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if row is None:
                    raise KeyError("找不到指定的使用者帳號。")

                if is_active is False and row["role"] == "admin":
                    other_admins = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?",
                        (user_id,),
                    ).fetchone()
                    if int(other_admins["cnt"]) == 0:
                        raise ValueError("無法停用系統中最後一位啟用中的管理員。")

                sets: list[str] = []
                params: list[Any] = []

                if is_active is not None:
                    sets.append("is_active = ?")
                    params.append(1 if is_active else 0)
                    if not is_active:
                        sets.append("session_version = session_version + 1")

                if can_use_preset_llm is not None:
                    sets.append("can_use_preset_llm = ?")
                    params.append(1 if can_use_preset_llm else 0)

                if email is not ...:
                    clean_email = validate_email(email, required=False)
                    if clean_email:
                        dup = conn.execute(
                            "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND id != ?",
                            (clean_email, user_id),
                        ).fetchone()
                        if dup:
                            raise ValueError("此電子郵件已被其他帳號使用。")
                    sets.append("email = ?")
                    params.append(clean_email)

                for col_name, val in (
                    ("custom_max_file_size_mb", custom_max_file_size_mb),
                    ("custom_daily_jobs_limit", custom_daily_jobs_limit),
                    ("custom_daily_llm_limit", custom_daily_llm_limit),
                    ("custom_daily_llm_pages_limit", custom_daily_llm_pages_limit),
                ):
                    if val is not ...:
                        if val is not None and val < 0:
                            raise ValueError("自訂限額不可為負數。")
                        sets.append(f"{col_name} = ?")
                        params.append(val)

                if note is not None:
                    sets.append("note = ?")
                    params.append(note.strip()[:200])

                if sets:
                    params.append(user_id)
                    conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", params)

                updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                conn.execute("COMMIT")
                user = _row_to_user_dict(updated)
                assert user is not None
                return user
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def reset_user_password(self, user_id: int, new_password: str) -> dict[str, Any]:
        pw_hash = hash_password(new_password)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
                if row is None:
                    raise KeyError("找不到指定的使用者帳號。")
                conn.execute(
                    "UPDATE users SET password_hash = ?, session_version = session_version + 1 WHERE id = ?",
                    (pw_hash, user_id),
                )
                updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                conn.execute("COMMIT")
                user = _row_to_user_dict(updated)
                assert user is not None
                return user
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def delete_user(self, user_id: int, *, acting_admin_id: int | None = None) -> bool:
        if acting_admin_id is not None and user_id == acting_admin_id:
            raise ValueError("無法刪除目前登入中的管理員帳號。")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return False
                if row["role"] == "admin" and row["is_active"]:
                    other_admins = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?",
                        (user_id,),
                    ).fetchone()
                    if int(other_admins["cnt"]) == 0:
                        raise ValueError("無法刪除系統中最後一位啟用中的管理員帳號。")
                conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 邀請碼管理
    # ------------------------------------------------------------------
    def create_invite_code(
        self,
        *,
        code: str | None = None,
        max_uses: int = 1,
        expires_days: int | None = None,
        note: str = "",
        created_by: int | None = None,
    ) -> dict[str, Any]:
        if code and code.strip():
            clean_code = code.strip().upper()
            if not INVITE_CODE_RE.match(clean_code):
                raise ValueError("邀請碼需為 4–32 碼大寫英數字、底線或連字號。")
        else:
            raw = secrets.token_hex(4).upper()
            clean_code = f"LB-{raw[:4]}-{raw[4:]}"

        max_uses_val = max(0, int(max_uses))
        now = time.time()
        expires_at = now + max(1, int(expires_days)) * 86400 if expires_days and int(expires_days) > 0 else None

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = conn.execute(
                    "SELECT code FROM invite_codes WHERE code = ? COLLATE NOCASE", (clean_code,)
                ).fetchone()
                if dup:
                    raise ValueError(f"邀請碼「{clean_code}」已存在。")
                conn.execute(
                    """
                    INSERT INTO invite_codes(code, max_uses, used_count, is_active, note, created_by, created_at, expires_at)
                    VALUES (?, ?, 0, 1, ?, ?, ?, ?)
                    """,
                    (clean_code, max_uses_val, (note or "").strip()[:120], created_by, now, expires_at),
                )
                row = conn.execute("SELECT * FROM invite_codes WHERE code = ?", (clean_code,)).fetchone()
                conn.execute("COMMIT")
                return self._invite_row_to_dict(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    @staticmethod
    def _invite_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "code": row["code"],
            "max_uses": int(row["max_uses"]),
            "used_count": int(row["used_count"]),
            "is_active": bool(row["is_active"]),
            "note": row["note"] or "",
            "created_by": row["created_by"],
            "created_at": float(row["created_at"]),
            "expires_at": float(row["expires_at"]) if row["expires_at"] is not None else None,
        }

    def list_invite_codes(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM invite_codes ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
                return [self._invite_row_to_dict(r) for r in rows]
            finally:
                conn.close()

    def toggle_invite_code(self, code: str, is_active: bool) -> dict[str, Any]:
        clean = code.strip().upper()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM invite_codes WHERE code = ? COLLATE NOCASE", (clean,)
                ).fetchone()
                if row is None:
                    raise KeyError("找不到指定的邀請碼。")
                conn.execute(
                    "UPDATE invite_codes SET is_active = ? WHERE code = ? COLLATE NOCASE",
                    (1 if is_active else 0, clean),
                )
                updated = conn.execute(
                    "SELECT * FROM invite_codes WHERE code = ? COLLATE NOCASE", (clean,)
                ).fetchone()
                conn.execute("COMMIT")
                return self._invite_row_to_dict(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def delete_invite_code(self, code: str) -> bool:
        clean = code.strip().upper()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM invite_codes WHERE code = ? COLLATE NOCASE", (clean,))
                return cur.rowcount > 0
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 每日用量統計與原子配額扣減
    # ------------------------------------------------------------------
    def get_daily_usage(self, actor_key: str, day: str | None = None) -> dict[str, int]:
        d = day or today_str()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT server_jobs, llm_jobs, llm_pages, bytes_uploaded FROM daily_usage WHERE day = ? AND actor_key = ?",
                    (d, actor_key),
                ).fetchone()
                if row is None:
                    return {"server_jobs": 0, "llm_jobs": 0, "llm_pages": 0, "bytes_uploaded": 0}
                return {
                    "server_jobs": int(row["server_jobs"]),
                    "llm_jobs": int(row["llm_jobs"]),
                    "llm_pages": int(row["llm_pages"]),
                    "bytes_uploaded": int(row["bytes_uploaded"]),
                }
            finally:
                conn.close()

    def get_global_daily_stats(self, day: str | None = None) -> dict[str, int]:
        d = day or today_str()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COALESCE(SUM(server_jobs), 0) AS server_jobs,
                        COALESCE(SUM(llm_jobs), 0) AS llm_jobs,
                        COALESCE(SUM(llm_pages), 0) AS llm_pages,
                        COALESCE(SUM(bytes_uploaded), 0) AS bytes_uploaded,
                        COUNT(*) AS active_actors
                    FROM daily_usage
                    WHERE day = ?
                    """,
                    (d,),
                ).fetchone()
                return {
                    "day": d,
                    "server_jobs": int(row["server_jobs"]),
                    "llm_jobs": int(row["llm_jobs"]),
                    "llm_pages": int(row["llm_pages"]),
                    "bytes_uploaded": int(row["bytes_uploaded"]),
                    "active_actors": int(row["active_actors"]),
                }
            finally:
                conn.close()

    def try_consume_quota(
        self,
        actor_key: str,
        *,
        daily_jobs_limit: int,
        use_preset_llm: bool,
        llm_pages: int,
        daily_llm_jobs_limit: int,
        daily_llm_pages_limit: int,
        global_daily_llm_pages_limit: int,
        bytes_uploaded: int = 0,
        is_guest: bool = False,
    ) -> tuple[bool, str]:
        """在單一 SQLite 交易內原子檢查並扣減每日配額，杜絕併發超刷。"""
        d = today_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT server_jobs, llm_jobs, llm_pages FROM daily_usage WHERE day = ? AND actor_key = ?",
                    (d, actor_key),
                ).fetchone()
                cur_jobs = int(row["server_jobs"]) if row else 0
                cur_llm_jobs = int(row["llm_jobs"]) if row else 0
                cur_llm_pages = int(row["llm_pages"]) if row else 0

                if daily_jobs_limit > 0 and cur_jobs + 1 > daily_jobs_limit:
                    conn.execute("ROLLBACK")
                    if is_guest:
                        return (
                            False,
                            f"訪客今日免費後端處理次數已達上限（{daily_jobs_limit} 次／天），請登入或註冊帳號以解鎖更高額度。",
                        )
                    return (
                        False,
                        f"今日後端處理次數已達上限（{daily_jobs_limit} 次／天），請明日再試或聯繫管理員調整額度。",
                    )

                add_llm_jobs = 1 if use_preset_llm else 0
                add_llm_pages = max(1, int(llm_pages)) if use_preset_llm else 0

                if use_preset_llm:
                    if daily_llm_jobs_limit > 0 and cur_llm_jobs + 1 > daily_llm_jobs_limit:
                        conn.execute("ROLLBACK")
                        return (
                            False,
                            f"今日預設 AI 視覺還原次數已達上限（{daily_llm_jobs_limit} 次／天），可改用本地模式或於右上角「AI 引擎」填入自己的 API Key。",
                        )
                    if daily_llm_pages_limit > 0 and cur_llm_pages + add_llm_pages > daily_llm_pages_limit:
                        rem = max(0, daily_llm_pages_limit - cur_llm_pages)
                        conn.execute("ROLLBACK")
                        return (
                            False,
                            f"本次檔案共 {add_llm_pages} 頁，超過你今日剩餘的預設 AI 視覺頁數配額（剩餘 {rem} / {daily_llm_pages_limit} 頁）。",
                        )
                    if global_daily_llm_pages_limit > 0:
                        g_row = conn.execute(
                            "SELECT COALESCE(SUM(llm_pages), 0) AS total_pages FROM daily_usage WHERE day = ?",
                            (d,),
                        ).fetchone()
                        g_pages = int(g_row["total_pages"])
                        if g_pages + add_llm_pages > global_daily_llm_pages_limit:
                            conn.execute("ROLLBACK")
                            return (
                                False,
                                "全站今日預設 AI 視覺服務總配額已滿，請明日再試，或改用本地免費模式／自填 API Key。",
                            )

                conn.execute(
                    """
                    INSERT INTO daily_usage(day, actor_key, server_jobs, llm_jobs, llm_pages, bytes_uploaded)
                    VALUES (?, ?, 1, ?, ?, ?)
                    ON CONFLICT(day, actor_key) DO UPDATE SET
                        server_jobs = server_jobs + 1,
                        llm_jobs = llm_jobs + excluded.llm_jobs,
                        llm_pages = llm_pages + excluded.llm_pages,
                        bytes_uploaded = bytes_uploaded + excluded.bytes_uploaded
                    """,
                    (d, actor_key, add_llm_jobs, add_llm_pages, max(0, int(bytes_uploaded))),
                )
                conn.execute("COMMIT")
                return True, ""
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def refund_usage(
        self,
        actor_key: str,
        *,
        server_jobs: int = 0,
        llm_jobs: int = 0,
        llm_pages: int = 0,
        day: str | None = None,
    ) -> None:
        """若任務在排隊／啟動前即失敗或被取消，安全退還配額。"""
        d = day or today_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE daily_usage
                    SET server_jobs = MAX(0, server_jobs - ?),
                        llm_jobs = MAX(0, llm_jobs - ?),
                        llm_pages = MAX(0, llm_pages - ?)
                    WHERE day = ? AND actor_key = ?
                    """,
                    (max(0, server_jobs), max(0, llm_jobs), max(0, llm_pages), d, actor_key),
                )
            finally:
                conn.close()

    def prune_old_usage(self, keep_days: int = 30) -> int:
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=max(1, keep_days))).strftime("%Y-%m-%d")
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM daily_usage WHERE day < ?", (cutoff,))
                return cur.rowcount
            finally:
                conn.close()

    def checkpoint_wal(self) -> None:
        """定期將 SQLite WAL 紀錄收斂回主檔案，防止低容量 VPS 硬碟上的 -wal 檔無限增長。"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error:
                pass
            finally:
                conn.close()

    def quick_check(self) -> bool:
        """毫秒級執行 SQLite PRAGMA quick_check，驗證資料庫結構完整未損毀。"""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("PRAGMA quick_check;").fetchone()
                return bool(row and str(row[0]).lower() == "ok")
            except sqlite3.Error:
                return False
            finally:
                conn.close()

    def backup_to_path(self, dst_path: Path) -> Path:
        """使用 SQLite 原生線上備份 API（WAL 安全、不鎖死主服務）產生原子驗證熱備份（0600 權限）。"""
        dst_path = Path(dst_path)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dst_path.with_name(f".{dst_path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
        if os.name == "posix":
            try:
                fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
            except OSError:
                pass
        with self._lock:
            src = self._connect()
            dst = sqlite3.connect(str(tmp_path), timeout=10.0)
            try:
                src.backup(dst)
                dst.commit()
                row = dst.execute("PRAGMA quick_check;").fetchone()
                if not row or str(row[0]).lower() != "ok":
                    raise RuntimeError("熱備份資料庫完整性檢核失敗")
            except Exception:
                dst.close()
                src.close()
                tmp_path.unlink(missing_ok=True)
                raise
            finally:
                try:
                    dst.close()
                except Exception:
                    pass
                try:
                    src.close()
                except Exception:
                    pass
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        try:
            os.replace(tmp_path, dst_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return dst_path

    def clear_settings(self, *, keep_secret_keys: bool = True) -> int:
        """清除使用者可調動態設定，永遠保留以底線開頭的內部狀態鍵（如 `_bootstrap_admin_fp`）。"""
        with self._lock:
            conn = self._connect()
            try:
                if keep_secret_keys:
                    cur = conn.execute(
                        "DELETE FROM system_settings WHERE key != 'llm_api_key' AND key NOT LIKE '\\_%' ESCAPE '\\'"
                    )
                else:
                    cur = conn.execute(
                        "DELETE FROM system_settings WHERE key NOT LIKE '\\_%' ESCAPE '\\'"
                    )
                return cur.rowcount
            finally:
                conn.close()

    def get_usage_trend(self, days: int = 7) -> list[dict[str, Any]]:
        """彙總最近 N 天每日後端任務數、預設 AI 頁數與上傳流量，供管理端趨勢檢視。"""
        n = max(1, min(30, int(days)))
        today = datetime.date.today()
        day_list = [(today - datetime.timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]
        start_day = day_list[0]
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT day,
                           COALESCE(SUM(server_jobs), 0) AS jobs,
                           COALESCE(SUM(llm_jobs), 0) AS llm_jobs,
                           COALESCE(SUM(llm_pages), 0) AS llm_pages,
                           COALESCE(SUM(bytes_uploaded), 0) AS bytes_uploaded,
                           COUNT(DISTINCT actor_key) AS active_subjects
                    FROM daily_usage
                    WHERE day >= ?
                    GROUP BY day
                    """,
                    (start_day,),
                ).fetchall()
            finally:
                conn.close()
        by_day = {str(r["day"]): r for r in rows}
        out: list[dict[str, Any]] = []
        for d in day_list:
            r = by_day.get(d)
            out.append(
                {
                    "day": d,
                    "server_jobs": int(r["jobs"]) if r else 0,
                    "llm_jobs": int(r["llm_jobs"]) if r else 0,
                    "llm_pages": int(r["llm_pages"]) if r else 0,
                    "bytes_uploaded": int(r["bytes_uploaded"]) if r else 0,
                    "active_subjects": int(r["active_subjects"]) if r else 0,
                }
            )
        return out

    # ------------------------------------------------------------------
    # 輕量安全與管理操作審計日誌（自動上限 500 筆，硬碟佔用 < 100 KB）
    # ------------------------------------------------------------------
    def log_audit(self, actor: str, action: str, detail: str = "", ip: str = "", max_rows: int = 500) -> None:
        now = time.time()
        clean_field = lambda s, lim: re.sub(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(s or "")).strip()[:lim]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO audit_logs(created_at, actor, action, detail, ip) VALUES (?, ?, ?, ?, ?)",
                    (
                        now,
                        clean_field(actor, 64) or "system",
                        clean_field(action, 64) or "event",
                        clean_field(detail, 240),
                        clean_field(ip, 64),
                    ),
                )
                # 嚴格限制總筆數在 max_rows 內，避免低階 VPS 磁碟無上限成長
                conn.execute(
                    """
                    DELETE FROM audit_logs
                    WHERE id NOT IN (
                        SELECT id FROM audit_logs ORDER BY id DESC LIMIT ?
                    )
                    """,
                    (max(50, int(max_rows)),),
                )
                conn.execute("COMMIT")
            except sqlite3.Error:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            finally:
                conn.close()

    def list_audit_logs(
        self,
        limit: int = 80,
        *,
        q: str = "",
        action: str = "",
    ) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        clean_q = (q or "").strip()[:80]
        clean_act = (action or "").strip()[:64]
        clauses: list[str] = []
        params: list[Any] = []
        if clean_act:
            clauses.append("action = ?")
            params.append(clean_act)
        if clean_q:
            like = f"%{_escape_like(clean_q)}%"
            clauses.append(
                "(actor LIKE ? ESCAPE '\\' OR action LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR ip LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like, like])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(lim)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT id, created_at, actor, action, detail, ip FROM audit_logs {where_sql} ORDER BY id DESC LIMIT ?",
                    params,
                ).fetchall()
                return [
                    {
                        "id": int(r["id"]),
                        "created_at": float(r["created_at"]),
                        "actor": r["actor"],
                        "action": r["action"],
                        "detail": r["detail"],
                        "ip": r["ip"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def optimize_and_vacuum(self) -> dict[str, Any]:
        """執行 SQLite PRAGMA optimize、WAL 截斷與 VACUUM 壓實，回收長期運行空間並驗證完整性。"""
        wal_path = Path(f"{self.db_path}-wal")
        before_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        wal_before = wal_path.stat().st_size if wal_path.exists() else 0
        quick_ok = False
        with self._lock:
            conn = self._connect()
            try:
                conn.isolation_level = None  # VACUUM 需於交易外執行
                conn.execute("PRAGMA optimize;")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("VACUUM;")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                row = conn.execute("PRAGMA quick_check;").fetchone()
                quick_ok = bool(row and str(row[0]).lower() == "ok")
            finally:
                conn.close()
        self._tighten_file_permissions()
        after_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        wal_after = wal_path.stat().st_size if wal_path.exists() else 0
        return {
            "before_bytes": before_bytes,
            "after_bytes": after_bytes,
            "wal_before_bytes": wal_before,
            "wal_after_bytes": wal_after,
            "reclaimed_bytes": max(0, (before_bytes + wal_before) - (after_bytes + wal_after)),
            "quick_check_ok": quick_ok,
        }
