"""Stage 118 回歸測試：主頁瀏覽器零 VPS 引擎即時透明列表、Escape 關閉彈窗與管理端離線停表／方向鍵分頁切換。"""

from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage118_engine_popover_surfaces_client_zero_vps_engines_and_escape_close() -> None:
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "瀏覽器零 VPS 本地引擎" in app_js
    assert "本地 Office 瘦身／抽字／原圖提取" in app_js
    assert "本地短片編修（WebM / GIF / 分鏡）" in app_js
    assert "本地離線百寶箱（60 項 · 全站 100 工具）" in app_js
    assert 'e.key === "Escape"' in app_js
    assert 'setAttribute("aria-expanded", "false")' in app_js


def test_stage118_admin_offline_poll_pause_and_tab_keyboard_navigation() -> None:
    admin_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    admin_html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")

    assert "navigator.onLine === false" in admin_js
    assert 'addEventListener("offline", stopQueuePolling)' in admin_js
    assert '"ArrowRight"' in admin_js and '"ArrowLeft"' in admin_js
    m = re.search(r"admin\.js\?v=(\d+)", admin_html)
    assert m is not None and int(m.group(1)) >= 12
