"""Stage 145: QR SVG 水平連程合併像素等價性／NaN 防呆與 CSS 變數／HTML 唯一 ID／零行內腳本永久守護。"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
QR_JS = STATIC_DIR / "qr.js"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def test_qr_runlength_svg_exact_matrix_equivalence_and_nan_guard() -> None:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    src = QR_JS.read_text(encoding="utf-8")
    cleaned = re.sub(r"\bexport\s+(?=(?:async\s+)?function\b|const\b)", "", src)
    script = f"""
{cleaned}
const qr = encodeQrMatrix("https://litebox.example.com/v3.5?mode=zero-vps&lang=zh-TW");
const svg = renderQrToSvg(qr, 4);
const svgNan = renderQrToSvg(qr, NaN, "javascript:bad", "bad()color");
const svgNeg = renderQrToSvg(qr, -5);

// 還原 SVG 內的連程 <rect> 逐像素比對原始矩陣
const grid = Array.from({{ length: qr.size }}, () => new Int8Array(qr.size));
const re = /<rect x="(\\d+)" y="(\\d+)" width="(\\d+)" height="1"\\/>/g;
let m;
let rectCount = 0;
let darkCount = 0;
while ((m = re.exec(svg)) !== null) {{
  rectCount++;
  const x = Number(m[1]) - 4;
  const y = Number(m[2]) - 4;
  const w = Number(m[3]);
  for (let k = 0; k < w; k++) grid[y][x + k] = 1;
}}
let mismatch = 0;
for (let r = 0; r < qr.size; r++) {{
  for (let c = 0; c < qr.size; c++) {{
    if (qr.modules[r][c]) darkCount++;
    if (grid[r][c] !== qr.modules[r][c]) mismatch++;
  }}
}}
print(JSON.stringify({{
  size: qr.size,
  darkCount,
  rectCount,
  mismatch,
  nanHasNaN: svgNan.includes("NaN"),
  nanHasSafeColors: svgNan.includes('fill="#ffffff"') && svgNan.includes('fill="#0f172a"'),
  negViewBox: svgNeg.includes(`viewBox="0 0 ${{qr.size}} ${{qr.size}}"`),
}}));
"""
    proc = subprocess.run([str(JSC_BIN), "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"JSC 執行失敗:\n{proc.stderr}"
    res = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
    assert res["mismatch"] == 0, f"連程合併 SVG 像素與原矩陣不一致：{res}"
    # 連程合併應顯著減少 <rect> 節點數（至少減少 35%）
    assert res["rectCount"] <= int(res["darkCount"] * 0.65), res
    assert res["nanHasNaN"] is False
    assert res["nanHasSafeColors"] is True
    assert res["negViewBox"] is True


def test_css_custom_properties_html_unique_ids_and_zero_inline_scripts() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", css))
    used = set(re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", css))
    for fname in ("index.html", "admin.html", "app.js", "toolbox.js", "admin.js"):
        used.update(re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", (STATIC_DIR / fname).read_text(encoding="utf-8")))
    undef = sorted(used - defined)
    assert not undef, f"偵測到未定義 CSS 變數：{undef}"

    for html_name in ("index.html", "admin.html"):
        raw = (STATIC_DIR / html_name).read_text(encoding="utf-8")
        ids = re.findall(r"""\bid=["']([A-Za-z0-9_-]+)["']""", raw)
        seen: set[str] = set()
        dups = sorted({x for x in ids if x in seen or seen.add(x)})
        assert not dups, f"{html_name} 含重複 HTML ID：{dups}"

        inline_scripts = [
            s.strip()
            for s in re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", raw, flags=re.IGNORECASE)
            if s.strip()
        ]
        assert not inline_scripts, f"{html_name} 違反 CSP script-src 'self' 含行內腳本"
