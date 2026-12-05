"""Stage 115 回歸測試：百項工具響應式限高捲動托盤、暗色透明棋盤格、無障礙焦點外框與全站 ?v=N 快取同步守衛。"""

from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage115_bounded_tool_trays_dark_checkerboard_and_focus_visible() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    pdf_grid_block = css.split(".pdf-tool-grid {", 1)[1].split("}", 1)[0]
    assert "max-height:" in pdf_grid_block and "overflow-y: auto" in pdf_grid_block

    tb_subtabs_block = css.split(".tb-subtabs {", 1)[1].split("}", 1)[0]
    assert "max-height:" in tb_subtabs_block and "overflow-y: auto" in tb_subtabs_block

    assert ':root[data-theme="dark"] .tb-checkerboard-canvas' in css
    assert ".tb-tab:focus-visible" in css and ".pdf-tool-btn:focus-visible" in css
    assert ".offline-banner" in css.split("@media print", 1)[1]


def test_stage115_all_versioned_static_assets_100pct_synced_with_sw_js() -> None:
    """確保 index.html、admin.html、app.js、toolbox.js 引用的每個 ?v=N 靜態資源皆與 sw.js SHELL_ASSETS 完全同步（admin.js 除外）。"""
    sw_text = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    sw_versions = dict(re.findall(r'"/static/([a-z0-9_.-]+\.(?:css|js))\?v=(\d+)"', sw_text))
    assert "admin.js" not in sw_versions
    assert len(sw_versions) >= 8

    for fname in ("index.html", "admin.html", "app.js", "toolbox.js"):
        src = (STATIC_DIR / fname).read_text(encoding="utf-8")
        refs = re.findall(r'(?:/static/|\./)([a-z0-9_.-]+\.(?:css|js))\?v=(\d+)', src)
        for asset, ver in refs:
            if asset == "admin.js":
                continue
            assert asset in sw_versions, f"{fname} references {asset}?v={ver}, missing from sw.js"
            assert sw_versions[asset] == ver, (
                f"Version mismatch for {asset}: {fname} uses ?v={ver}, sw.js uses ?v={sw_versions[asset]}"
            )
