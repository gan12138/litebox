"""Stage 78 永久靜態守衛測試：跨檔 CSS 變數檢查、後端審計事件與管理端篩選器／標籤 100% 同步、列印與無障礙樣式守衛。"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
STATIC_DIR = ROOT / "static"


def _collect_backend_audit_actions() -> set[str]:
    actions: set[str] = set()
    for py_file in APP_DIR.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "log_audit"
            ):
                if (
                    len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                ):
                    actions.add(node.args[1].value)
                for kw in node.keywords:
                    if (
                        kw.arg == "action"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        actions.add(kw.value.value)
    return actions


def test_zero_undefined_css_vars_across_all_static_html_js_and_css() -> None:
    """跨全站靜態 HTML / JS / CSS 掃描所有 var(--...)，杜絕亮／暗雙主題失效的拼錯變數。"""
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css))
    assert len(defined) >= 20

    offenders: dict[str, list[str]] = {}
    for path in sorted(STATIC_DIR.iterdir()):
        if path.suffix not in (".html", ".js", ".css"):
            continue
        text = path.read_text(encoding="utf-8")
        used = set(re.findall(r"var\((--[a-z0-9-]+)", text))
        missing = sorted(used - defined)
        if missing:
            offenders[path.name] = missing
    assert offenders == {}, f"偵測到未定義 CSS 變數引用: {offenders}"


def test_admin_audit_filter_and_labels_100pct_match_backend_log_audit() -> None:
    """所有後端 db.log_audit() 發出的事件類型，皆須 100% 同步收錄於管理端篩選下拉選單與繁中標籤對照表。"""
    backend_actions = _collect_backend_audit_actions()
    assert len(backend_actions) >= 18

    admin_html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    m_sel = re.search(
        r'<select id="audit-action-filter"[^>]*>(.*?)</select>',
        admin_html,
        flags=re.DOTALL,
    )
    assert m_sel is not None, "admin.html 缺少 #audit-action-filter"
    html_options = {
        opt for opt in re.findall(r'<option value="([^"]*)">', m_sel.group(1)) if opt
    }
    assert backend_actions <= html_options, (
        f"admin.html 審計篩選器漏列後端事件: {sorted(backend_actions - html_options)}"
    )

    admin_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    m_map = re.search(
        r"const AUDIT_ACTION_LABELS\s*=\s*\{(.*?)\};",
        admin_js,
        flags=re.DOTALL,
    )
    assert m_map is not None, "admin.js 缺少 AUDIT_ACTION_LABELS"
    js_labels = set(re.findall(r"\b([a-z][a-z0-9_]+)\s*:\s*\"", m_map.group(1)))
    assert backend_actions <= js_labels, (
        f"admin.js AUDIT_ACTION_LABELS 漏列後端事件: {sorted(backend_actions - js_labels)}"
    )


def test_styles_include_print_reduced_motion_and_dual_color_scheme() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert "color-scheme: light;" in css
    assert "color-scheme: dark;" in css
    assert "@media print" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
