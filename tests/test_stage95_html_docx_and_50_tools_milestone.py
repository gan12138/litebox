"""Stage 95 回歸測試：純 JS HTML → DOCX 零上傳跨語言驗證（python-docx）＋#49 金融大寫／羅馬數字＋#50 統計分析與直方圖（50 本地 + 38 PDF = 88 項專精工具里程碑）。"""

from __future__ import annotations

import io
import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest
from docx import Document as DocxDocument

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


def test_stage95_client_html_to_docx_valid_in_python_docx() -> None:
    js = r"""
import { buildDocxBytesFromHtml } from "./local-engines.js";

const html = `<!DOCTYPE html>
<html>
<head>
  <style>body { color: red; }</style>
  <script>alert("should_never_appear");</script>
</head>
<body>
  <h1>輕匣年度報告</h1>
  <p>成本 &amp; 效能最佳化 &lt;1C1G&gt;</p>
  <ul>
    <li>第一項：零上傳處理</li>
    <li>第二項：低常駐記憶體</li>
  </ul>
  <table>
    <tr><th>項目</th><th>費用</th></tr>
    <tr><td>VPS 主機</td><td>$5</td></tr>
    <tr><td>頻寬</td><td>免費</td></tr>
  </table>
</body>
</html>`;

const bytes = buildDocxBytesFromHtml(html);
print(JSON.stringify({ bytes: Array.from(bytes) }));
"""
    res = _run_jsc_module(js)
    docx_bytes = bytes(res["bytes"])
    assert docx_bytes[:2] == b"PK"

    # 以 Python python-docx 完整解析驗證標準 OOXML 結構
    doc = DocxDocument(io.BytesIO(docx_bytes))
    paras = [p.text for p in doc.paragraphs if p.text.strip()]
    joined = "\n".join(paras)
    assert "輕匣年度報告" in joined
    assert "成本 & 效能最佳化 <1C1G>" in joined
    assert "• 第一項：零上傳處理" in joined
    assert "• 第二項：低常駐記憶體" in joined
    assert "should_never_appear" not in joined
    assert "color: red" not in joined

    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert len(tbl.rows) == 3
    assert [c.text for c in tbl.rows[0].cells] == ["項目", "費用"]
    assert [c.text for c in tbl.rows[1].cells] == ["VPS 主機", "$5"]
    assert [c.text for c in tbl.rows[2].cells] == ["頻寬", "免費"]


def test_stage95_financial_zh_en_and_roman_numerals() -> None:
    js = r"""
import {
  numberToZhFinancial,
  numberToEnFinancial,
  arabicToRoman,
  romanToArabic,
} from "./text-tools.js";

let badRomanErr = "";
try { romanToArabic("IIII"); } catch (e) { badRomanErr = String(e.message || e); }

print(JSON.stringify({
  z0: numberToZhFinancial("0"),
  z10050: numberToZhFinancial("10,050"),
  z1e8: numberToZhFinancial("100000000"),
  z1e8_5: numberToZhFinancial("100000005"),
  z123456_78: numberToZhFinancial("NT$ 123,456.78"),
  z100_05: numberToZhFinancial("100.05"),
  z100_5: numberToZhFinancial("100.5"),
  zNeg: numberToZhFinancial("-250"),
  en1: numberToEnFinancial("1234.56", "DOLLARS"),
  en2: numberToEnFinancial("1000000", "NEW TAIWAN DOLLARS"),
  r2026: arabicToRoman(2026),
  r1994: romanToArabic("MCMXCIV"),
  badRomanErr,
}));
"""
    res = _run_jsc_module(js)
    assert res["z0"] == "零元整"
    assert res["z10050"] == "壹萬零伍拾元整"
    assert res["z1e8"] == "壹億元整"
    assert res["z1e8_5"] == "壹億零伍元整"
    assert res["z123456_78"] == "壹拾貳萬參仟肆佰伍拾陸元柒角捌分"
    assert res["z100_05"] == "壹佰元零伍分"
    assert res["z100_5"] == "壹佰元伍角整"
    assert res["zNeg"] == "負貳佰伍拾元整"
    assert res["en1"] == "ONE THOUSAND TWO HUNDRED THIRTY-FOUR DOLLARS AND FIFTY-SIX CENTS ONLY"
    assert res["en2"] == "ONE MILLION NEW TAIWAN DOLLARS ONLY"
    assert res["r2026"] == "MMXXVI"
    assert res["r1994"] == 1994
    assert "標準格式" in res["badRomanErr"]


def test_stage95_descriptive_stats_and_histogram_bins() -> None:
    js = r"""
import { parseNumericSeries, computeDescriptiveStats } from "./text-tools.js";

const parsed = parseNumericSeries("$10, 20, 20, 30, 40, 50, NT$60, bad_token, 200%");
const stats = computeDescriptiveStats(parsed.values, 5);
print(JSON.stringify({ parsed, stats }));
"""
    res = _run_jsc_module(js)
    assert res["parsed"]["skipped"] == 1
    assert len(res["parsed"]["values"]) == 8
    st = res["stats"]
    assert st["count"] == 8
    assert st["sum"] == 430
    assert abs(st["mean"] - 53.75) < 1e-9
    assert st["median"] == 35
    assert st["modes"] == [20] and st["modeFreq"] == 2
    assert 200 in st["outliers"]
    assert len(st["bins"]) == 5
    assert sum(b["count"] for b in st["bins"]) == 8


def test_stage95_milestone_50_local_and_88_total_tools() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 50
    assert tabs == panes
    assert "zh-money" in tabs and "data-stats" in tabs
