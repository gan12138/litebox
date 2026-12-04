"""Stage 43: Permanent full-stack static integrity & design-token guards.

Catches regressions across CSS custom properties, HTML/JS DOM IDs and labels,
frontend-to-backend route wiring, PDF/Toolbox tool parity, and Python AST hygiene.
"""

from __future__ import annotations

import ast
import pathlib
import re

from app.converters.pdf_tools import VALID_PDF_TOOLS
from app.main import app

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
APP_DIR = ROOT / "app"


def _defined_css_vars() -> set[str]:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    return set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", css))


def test_zero_undefined_css_custom_properties():
    """Every var(--token) across CSS/HTML/JS must resolve to a token defined in styles.css."""
    defined = _defined_css_vars()
    assert "--accent-cobalt" in defined
    assert "--border-crisp" in defined
    assert "--ink-muted" in defined

    offenders: list[str] = []
    for path in sorted(STATIC_DIR.glob("*")):
        if path.suffix not in {".css", ".html", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"var\(\s*(--[a-zA-Z0-9_-]+)", text):
            token = m.group(1)
            if token not in defined:
                line = text[: m.start()].count("\n") + 1
                offenders.append(f"{path.name}:{line} uses undefined {token}")
        for m in re.finditer(r"var\(\s*--[a-zA-Z0-9_-]+\s*,\s*var\(\s*(--[a-zA-Z0-9_-]+)", text):
            token = m.group(1)
            if token not in defined:
                line = text[: m.start()].count("\n") + 1
                offenders.append(f"{path.name}:{line} fallback uses undefined {token}")

    assert not offenders, "Undefined CSS custom properties found:\n" + "\n".join(offenders)


def test_zero_duplicate_ids_and_broken_labels():
    """No duplicate id=... attributes and every <label for=...> must point to a real id."""
    for rel in ("index.html", "admin.html", "toolbox.js"):
        text = (STATIC_DIR / rel).read_text(encoding="utf-8")
        ids = re.findall(r'\bid=["\']([a-zA-Z0-9_-]+)["\']', text)
        seen: set[str] = set()
        dups: list[str] = []
        for ident in ids:
            if ident in seen:
                dups.append(ident)
            seen.add(ident)
        assert not dups, f"Duplicate IDs in {rel}: {dups}"

        broken_labels: list[str] = []
        for m in re.finditer(r'<label[^>]*\bfor=["\']([a-zA-Z0-9_-]+)["\']', text):
            target = m.group(1)
            if target not in seen:
                line = text[: m.start()].count("\n") + 1
                broken_labels.append(f"{rel}:{line} for={target!r}")
        assert not broken_labels, "Broken <label for> found:\n" + "\n".join(broken_labels)


def test_js_id_selectors_match_dom():
    """All static #id lookups in app.js, admin.js, and toolbox.js must exist in DOM/templates."""
    idx_text = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    adm_text = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    app_text = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    adm_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    tb_text = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")

    def extract_ids(src: str) -> set[str]:
        return set(re.findall(r'\bid=["\']([a-zA-Z0-9_-]+)["\']', src))

    idx_ids = extract_ids(idx_text) | extract_ids(app_text)
    adm_ids = extract_ids(adm_text) | extract_ids(adm_js)
    tb_ids = extract_ids(tb_text) | idx_ids

    selector_re = re.compile(
        r"""(?:getElementById\(\s*["']([a-zA-Z0-9_-]+)["']"""
        r"""|querySelector\(\s*["']#([a-zA-Z0-9_-]+)["']"""
        r"""|\$\(\s*["']#([a-zA-Z0-9_-]+)["'])"""
    )

    missing: list[str] = []
    for name, src, valid in (
        ("app.js", app_text, idx_ids),
        ("admin.js", adm_js, adm_ids),
        ("toolbox.js", tb_text, tb_ids),
    ):
        for m in selector_re.finditer(src):
            ident = m.group(1) or m.group(2) or m.group(3)
            if ident not in valid:
                line = src[: m.start()].count("\n") + 1
                missing.append(f"{name}:{line} -> #{ident}")

    assert not missing, "Missing DOM IDs referenced by JS:\n" + "\n".join(missing)


def test_pdf_and_toolbox_ui_parity():
    """PDF toolkit UI buttons must match backend VALID_PDF_TOOLS 1-to-1; toolbox tabs match panes 1-to-1."""
    idx_text = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    ui_pdf = re.findall(r'data-pdf-tool="([^"]+)"', idx_text)
    assert len(ui_pdf) == len(set(ui_pdf)), "Duplicate data-pdf-tool buttons in index.html"
    assert set(ui_pdf) == set(VALID_PDF_TOOLS), (
        f"PDF UI vs backend mismatch: {set(ui_pdf) ^ set(VALID_PDF_TOOLS)}"
    )
    assert len(ui_pdf) >= 24

    tb_text = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tb_tabs = re.findall(r'data-tb="([^"]+)"', tb_text)
    tb_panes = re.findall(r'data-tb-pane="([^"]+)"', tb_text)
    assert len(tb_tabs) == len(set(tb_tabs)), "Duplicate data-tb tabs in toolbox.js"
    assert len(tb_panes) == len(set(tb_panes)), "Duplicate data-tb-pane panes in toolbox.js"
    assert set(tb_tabs) == set(tb_panes), (
        f"Toolbox tab vs pane mismatch: {set(tb_tabs) ^ set(tb_panes)}"
    )
    assert len(tb_tabs) >= 30


def test_frontend_api_routes_exist_on_backend():
    """Every concrete /api/... endpoint called by app.js or admin.js must exist on FastAPI."""
    route_patterns: list[re.Pattern[str]] = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/"):
            pat = re.sub(r"\{[^}]+\}", r"[^/]+", path)
            route_patterns.append(re.compile(f"^{pat}$"))

    # Match quoted /api/... literals (excluding prefix checks ending in '/')
    literal_re = re.compile(r"""["'`]((?:/api/[a-zA-Z0-9_.-]+(?:/(?:\$\{[^}]+\}|[a-zA-Z0-9_.-]+))*))(?:\?|\$\{[^}]*\}|["'`])""")

    unmatched: list[str] = []
    for name in ("app.js", "admin.js"):
        src = (STATIC_DIR / name).read_text(encoding="utf-8")
        for m in literal_re.finditer(src):
            raw = m.group(1)
            norm = re.sub(r"\$\{[^}]+\}", "PLACEHOLDER", raw)
            if not any(rx.match(norm) for rx in route_patterns):
                line = src[: m.start()].count("\n") + 1
                unmatched.append(f"{name}:{line} -> {raw}")

    assert not unmatched, "Frontend calls unknown backend API routes:\n" + "\n".join(unmatched)


def test_python_ast_hygiene_zero_bare_except_and_mutable_defaults():
    """Ensure clean Python hygiene across all app modules."""
    issues: list[str] = []
    for py_path in sorted(APP_DIR.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                issues.append(f"{py_path.relative_to(ROOT)}:{node.lineno} bare except:")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defaults = list(node.args.defaults) + [
                    d for d in node.args.kw_defaults if d is not None
                ]
                for default in defaults:
                    if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                        issues.append(
                            f"{py_path.relative_to(ROOT)}:{node.lineno} mutable default in {node.name}()"
                        )
    assert not issues, "Python AST hygiene issues:\n" + "\n".join(issues)
