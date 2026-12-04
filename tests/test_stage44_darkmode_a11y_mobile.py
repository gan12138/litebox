"""Stage 44: Dark-mode contrast, mobile 390x844 layout, and WAI-ARIA guards."""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


def test_dark_mode_overrides_prevent_invisible_text_and_white_cards():
    """Every light-only card/badge and white-text-on-ink surface must have a dark-mode override."""
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    required_dark_selectors = [
        '.toast',
        '.toast.error',
        '.route-pill',
        '.tb-tab.active',
        '.btn-primary',
        '.btn-danger',
        '.btn-subtle',
        '.announcement-banner',
        '.badge-admin',
        '.shared-queue-bar.is-busy',
        '.admin-queue-row.is-running',
        '.tb-checkerboard-canvas',
        '.tb-cat-pills .chip-btn.active',
    ]
    missing = [
        sel
        for sel in required_dark_selectors
        if f':root[data-theme="dark"] {sel}' not in css
    ]
    assert not missing, f"Missing dark-mode CSS overrides for: {missing}"


def test_zero_hardcoded_light_border_hex_in_styles():
    """Structural borders and progress rails must use --border-crisp rather than light-only hex."""
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    for bad_hex in ("#e7edf4", "#dce5f0", "#dbe4ee"):
        assert bad_hex not in css.lower(), f"Hardcoded light hex {bad_hex} still in styles.css"


def test_accessibility_focus_and_aria_wiring():
    """Verify focus-visible coverage, polite toast live regions, and ARIA tab/radio wiring."""
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "textarea:focus-visible" in css
    assert "a:focus-visible" in css

    idx = (STATIC / "index.html").read_text(encoding="utf-8")
    adm = (STATIC / "admin.html").read_text(encoding="utf-8")
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    tb_js = (STATIC / "toolbox.js").read_text(encoding="utf-8")

    assert 'id="toast-container" class="toast-container" aria-live="polite"' in idx
    assert 'id="toast-container" class="toast-container" aria-live="polite"' in adm
    assert 'aria-checked' in app_js and 'aria-pressed' in app_js
    assert 'aria-selected' in tb_js and 'aria-pressed' in tb_js
    assert 'tb-checkerboard-canvas' in tb_js


def test_mobile_media_query_guards_overflow():
    """Verify @media (max-width: 720px) adapts toasts, grids, search input, and pre blocks."""
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    m = re.search(r"@media\s*\(max-width:\s*720px\)\s*\{(.+?)\n\}", css, re.S)
    assert m, "Missing @media (max-width: 720px) block"
    mobile_block = m.group(1)
    for token in (".toast-container", ".tb-search-input", ".mode-tabs", ".pdf-tool-grid", ".tb-pane pre"):
        assert token in mobile_block, f"Mobile layout missing {token} adaptation"
