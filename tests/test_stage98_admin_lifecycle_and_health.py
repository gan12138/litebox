"""Stage 98 回歸測試：管理控制台輪詢停止／會話收口、Swap 與記憶體高壓預警、ARIA 分頁無障礙與模型清單一致化。"""

from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_admin_js_stops_polling_on_logout_and_pagehide_and_shows_swap_pressure() -> None:
    admin_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    assert "function stopQueuePolling()" in admin_js
    assert "stopQueuePolling();\n  state.adminUser = null;" in admin_js
    assert 'window.addEventListener("pagehide", stopQueuePolling)' in admin_js
    assert 'if (e.key === "Escape")' in admin_js
    assert "swap_total_mb" in admin_js
    assert "記憶體臨界" in admin_js
    assert "記憶體偏高" in admin_js

    # 確保 admin.js 永遠不進 Service Worker SHELL_ASSETS 快取
    sw_js = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    shell_block = sw_js.split("SHELL_ASSETS", 1)[1].split("];", 1)[0]
    assert "admin.js" not in shell_block


def test_admin_html_tabs_aria_and_consistent_anthropic_models() -> None:
    admin_html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    tabs = re.findall(r'<button[^>]*class="admin-nav-btn[^"]*"[^>]*>', admin_html)
    assert len(tabs) == 6
    for tag in tabs:
        assert 'role="tab"' in tag, tag
        assert "aria-selected=" in tag, tag

    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    admin_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    assert "claude-opus-4-8" not in app_js
    assert '["claude-sonnet-4-6", "claude-opus-4-6"]' in app_js
    assert '["claude-sonnet-4-6", "claude-opus-4-6"]' in admin_js
