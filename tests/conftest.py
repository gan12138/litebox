"""全域測試隔離設定：在任何測試模組匯入 app 前，確保暫存目錄與 SQLite 皆指向臨時路徑。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_PYTEST_ROOT = Path(tempfile.mkdtemp(prefix="litebox_pytest_root_"))
os.environ.setdefault("TEMP_DIR", str(_PYTEST_ROOT / "tmp"))
os.environ.setdefault("DB_PATH", str(_PYTEST_ROOT / "db" / "litebox_test.db"))
os.environ.setdefault("APP_SECRET_KEY", "pytest-isolated-secret-key-0123456789abcdef")
os.environ.setdefault("ADMIN_ENABLED", "true")
os.environ.setdefault("ADMIN_USERNAME", "owner_admin")
os.environ.setdefault("ADMIN_PASSWORD", "OwnerSecret123!")
os.environ.setdefault("ADMIN_PATH", "/admin")
