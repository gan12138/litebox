"""Stage 103 回歸測試：#55 長截圖智慧等高切圖幾何＋#56 離線 SQL/XML/CSS 格式化與安全壓縮（96 項專精工具）。"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
JSC_BIN = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
)


def _run_jsc_module(js_code: str) -> dict:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".mjs", dir=STATIC_DIR, encoding="utf-8", delete=True
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [str(JSC_BIN), "-m", Path(tmp.name).name],
            cwd=str(STATIC_DIR),
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert proc.returncode == 0, f"JSC failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_stage103_vertical_slice_rects_ratio_tail_merge_and_count() -> None:
    js = r"""
import { computeVerticalSliceRects } from "./local-engines.js";

const exact3 = computeVerticalSliceRects(1080, 4050, { mode: "by_ratio", ratio: "4:5" });
const tinyTail = computeVerticalSliceRects(1080, 2750, { mode: "by_ratio", ratio: "4:5" });
const split4 = computeVerticalSliceRects(1000, 1003, { mode: "by_count", count: 4 });

print(JSON.stringify({ exact3, tinyTail, split4 }));
"""
    res = _run_jsc_module(js)
    assert len(res["exact3"]) == 3
    assert sum(r["sh"] for r in res["exact3"]) == 4050
    assert all(r["sh"] == 1350 for r in res["exact3"])

    # 2750 = 1350 + 1350 + 50 (50 < 12% of 1350) -> 併入第 2 片為 2 張（1350 + 1400）
    assert len(res["tinyTail"]) == 2
    assert res["tinyTail"][0]["sh"] == 1350
    assert res["tinyTail"][1]["sh"] == 1400

    assert len(res["split4"]) == 4
    assert sum(r["sh"] for r in res["split4"]) == 1003
    assert res["split4"][-1]["sy"] + res["split4"][-1]["sh"] == 1003


def test_stage103_sql_xml_css_format_and_minify_protect_quoted_strings() -> None:
    js = r"""
import {
  formatSqlSafe,
  minifySqlSafe,
  formatXmlHtmlSafe,
  formatCssSafe,
  minifyCssSafe,
} from "./text-tools.js";

const sql = "select id, name from users where note = 'do not split select from where' and active = 1 order by id desc;";
const sqlPretty = formatSqlSafe(sql);
const sqlMini = minifySqlSafe(sqlPretty + "\n-- trailing comment");

const xmlPretty = formatXmlHtmlSafe("<root><item id='1'><img src='a.png'/><title>Hi</title></item></root>", 2);

const css = '/* comment */ .btn { color: #fff; content: "keep   spaces"; padding: 4px 8px; }';
const cssPretty = formatCssSafe(css);
const cssMini = minifyCssSafe(cssPretty);

print(JSON.stringify({ sqlPretty, sqlMini, xmlPretty, cssPretty, cssMini }));
"""
    res = _run_jsc_module(js)
    assert "SELECT id," in res["sqlPretty"]
    assert "\nFROM users\nWHERE " in res["sqlPretty"]
    assert "'do not split select from where'" in res["sqlPretty"]
    assert "trailing comment" not in res["sqlMini"]
    assert "'do not split select from where'" in res["sqlMini"]

    xml_lines = res["xmlPretty"].splitlines()
    assert xml_lines[0] == "<root>"
    assert xml_lines[1] == "  <item id='1'>"
    assert xml_lines[2] == "    <img src='a.png'/>"
    assert xml_lines[-1] == "</root>"

    assert 'content: "keep   spaces";' in res["cssPretty"]
    assert "/*" not in res["cssMini"]
    assert 'content:"keep   spaces"' in res["cssMini"]


def test_stage103_reaches_96_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 56
    assert tabs == panes
    assert "img-slice" in tabs and "code-fmt" in tabs
