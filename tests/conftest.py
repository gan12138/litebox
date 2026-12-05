"""全域測試隔離設定：在任何測試模組匯入 app 前，確保暫存目錄與 SQLite 皆指向臨時路徑。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

_PYTEST_ROOT = Path(tempfile.mkdtemp(prefix="litebox_pytest_root_"))
os.environ.setdefault("TEMP_DIR", str(_PYTEST_ROOT / "tmp"))
os.environ.setdefault("DB_PATH", str(_PYTEST_ROOT / "db" / "litebox_test.db"))
os.environ.setdefault("APP_SECRET_KEY", "pytest-isolated-secret-key-0123456789abcdef")
os.environ.setdefault("ADMIN_ENABLED", "true")
os.environ.setdefault("ADMIN_USERNAME", "owner_admin")
os.environ.setdefault("ADMIN_PASSWORD", "OwnerSecret123!")
os.environ.setdefault("ADMIN_PATH", "/admin")


@pytest.fixture(scope="module", autouse=True)
def _reset_guest_quota_and_rate_limits_between_modules():
    """跨測試模組間重置訪客每日用量與記憶體限流桶，避免累積 300+ 測試觸發 429 跨模組干擾（絕不提前匯入重模組）。"""
    yield
    rt_mod = sys.modules.get("app.runtime_config")
    if rt_mod is not None and hasattr(rt_mod, "db"):
        with rt_mod.db._connect() as conn:
            conn.execute("DELETE FROM daily_usage WHERE actor_key LIKE 'guest%'")
            conn.commit()
    auth_mod = sys.modules.get("app.auth")
    if auth_mod is not None and hasattr(auth_mod, "auth_manager"):
        am = auth_mod.auth_manager
        for attr in ("_failures", "_registrations", "_llm_tests", "_generic_limits"):
            bucket = getattr(am, attr, None)
            if isinstance(bucket, dict):
                bucket.clear()
