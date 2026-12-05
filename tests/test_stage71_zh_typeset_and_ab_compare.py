"""Stage 71 突破 70 項專精工具里程碑（30 PDF + 40 本地零算力：#39 繁中盤古排版＋#40 Before/After 前後對比圖）測試。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from app.converters.pdf_tools import VALID_PDF_TOOLS

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc_file(filename: str, snippet: str) -> dict:
    src = (STATIC / filename).read_text(encoding="utf-8")
    stripped = re.sub(r"^\s*export\s+", "", src, flags=re.MULTILINE)
    if not Path(JSC).is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    proc = subprocess.run([JSC, "-e", stripped + "\n" + snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC error:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_zh_typeset_pangu_punct_url_protection_and_ai_strip_in_jsc():
    data = _run_jsc_file(
        "text-tools.js",
        r"""
        const sample = [
          "### 使用LiteBox指南",
          "- 支援**PDF轉Word**,速度很快(實測3.14秒,10:30完成)!",
          "- 詳見 https://example.com/path?a=1,2&b=3",
        ].join("\n");
        const r1 = formatZhTypeset(sample, { panguSpace: true, zhPunct: true, stripAiMarkdown: true });
        const r2 = formatZhTypeset(r1.output, { panguSpace: true, zhPunct: true, stripAiMarkdown: true });
        print(JSON.stringify({ out1: r1.output, out2: r2.output, stats: r1.stats }));
        """,
    )
    out = data["out1"]
    assert "使用 LiteBox 指南" in out
    assert "###" not in out
    assert "**" not in out
    assert "• 支援 PDF 轉 Word，速度很快（實測 3.14 秒，10:30 完成）！" in out
    # 網址絕不可被補空白或改全形標點破壞！
    assert "https://example.com/path?a=1,2&b=3" in out
    # 必須完全冪等
    assert data["out2"] == out


def test_ab_compare_layout_side_and_stack_geometry_in_jsc():
    data = _run_jsc_file(
        "local-engines.js",
        r"""
        const side = computeAbCompareLayout(1440, 900, "side", 6);
        const stack = computeAbCompareLayout(1080, 1350, "stack", 8);
        print(JSON.stringify({ side, stack }));
        """,
    )
    s = data["side"]
    assert s["a"]["w"] + s["divider"]["w"] + s["b"]["w"] == 1440
    assert s["b"]["x"] == s["a"]["w"] + s["divider"]["w"]
    st = data["stack"]
    assert st["a"]["h"] + st["divider"]["h"] + st["b"]["h"] == 1350
    assert st["b"]["y"] == st["a"]["h"] + st["divider"]["h"]


def test_litebox_reaches_70_specialized_tools_30_pdf_plus_40_local():
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tabs = re.findall(r'data-tb="([a-z0-9-]+)"', tb)
    panes = re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb)
    assert len(VALID_PDF_TOOLS) >= 30
    assert len(tabs) >= 40
    assert set(tabs) == set(panes)
    assert "zh-typeset" in tabs
    assert "ab-compare" in tabs
    assert len(VALID_PDF_TOOLS) + len(tabs) >= 70
