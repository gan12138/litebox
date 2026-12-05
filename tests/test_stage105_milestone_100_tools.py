"""Stage 105 回歸測試（百項專精工具里程碑）：#59 CSS clamp() 流體字級與字階 ＋ #60 離線 CSV/TSV/Markdown 樞紐分組彙總（40 PDF + 60 本地 = 100 工具）。"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.converters.pdf_tools import VALID_PDF_TOOLS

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


def test_stage105_css_fluid_clamp_and_modular_type_scale() -> None:
    """驗證 CSS clamp() 線性插值精度、反向大小邊界安全與黃金比例模組化字階。"""
    js = r"""
import { computeFluidClampCss, computeModularTypeScale } from "./text-tools.js";

const normal = computeFluidClampCss({ minPx: 16, maxPx: 32, minVw: 400, maxVw: 1200, rootPx: 16 });
const inverted = computeFluidClampCss({ minPx: 32, maxPx: 16, minVw: 400, maxVw: 1200, rootPx: 16 });
const golden = computeModularTypeScale({ basePx: 16, ratio: 1.618, rootPx: 16 });

let invalidErr = "";
try {
  computeFluidClampCss({ minPx: 16, maxPx: 24, minVw: 1200, maxVw: 800, rootPx: 16 });
} catch (e) {
  invalidErr = e.message;
}

print(JSON.stringify({ normal, inverted, golden, invalidErr }));
"""
    res = _run_jsc_module(js)

    # slope = (32 - 16) / (1200 - 400) = 0.02 => 2vw; intercept = (16 - 8)/16 = 0.5rem
    n = res["normal"]
    assert n["clampCss"] == "clamp(1rem, 0.5rem + 2vw, 2rem)"
    assert n["declaration"] == "font-size: clamp(1rem, 0.5rem + 2vw, 2rem);"
    pv_by_vw = {p["vw"]: p["px"] for p in n["previews"]}
    assert pv_by_vw[375] == 16.0  # clamped below minVw
    assert pv_by_vw[1440] == 32.0  # clamped above maxVw
    assert pv_by_vw[1024] == 28.48  # 16 + 0.02 * (1024 - 400) = 28.48

    # 即使 minPx > maxPx，clamp(low, val, high) 仍保證 low <= high 且為負斜率
    assert res["inverted"]["clampCss"].startswith("clamp(1rem, ")
    assert " - 2vw, 2rem)" in res["inverted"]["clampCss"]

    # 黃金比例字階
    steps = {s["name"]: s for s in res["golden"]["steps"]}
    assert steps["base"]["px"] == 16
    assert abs(steps["lg"]["px"] - 25.89) < 0.02
    assert "--text-base: 1rem;" in res["golden"]["cssVars"]
    assert "大於" in res["invalidErr"]


def test_stage105_csv_tsv_pivot_summary_and_excel_formula_injection_guard() -> None:
    """驗證 CSV/TSV/Markdown 樞紐分組統計精度、純筆數模式與 Excel 公式注入防護。"""
    js = r"""
import {
  parseDelimitedOrMarkdownTable,
  computePivotGroupSummary,
  pivotSummaryToCsv,
  pivotSummaryToMarkdown,
} from "./text-tools.js";

const csvText = [
  '部門,項目,金額',
  '研發部,主機,"NT$4,200"',
  '研發部,退費,-200',
  '行銷部,廣告,"$10,000"',
  '=CMD|calc,惡意測試,500',
  '研發部,文字缺值,N/A',
].join("\n");

const table = parseDelimitedOrMarkdownTable(csvText);
const sumMode = computePivotGroupSummary(table, { groupColIndex: 0, valueColIndex: 2, sortBy: "sum_desc" });
const countMode = computePivotGroupSummary(table, { groupColIndex: 0, valueColIndex: -1, sortBy: "count_desc" });
const outCsv = pivotSummaryToCsv(sumMode);
const outMd = pivotSummaryToMarkdown(sumMode);

// Excel TSV 測試
const tsvTable = parseDelimitedOrMarkdownTable("城市\t營收\n台北\t1200\n台中\t800\n台北\t800");
const tsvSum = computePivotGroupSummary(tsvTable, { groupColIndex: 0, valueColIndex: 1, sortBy: "sum_desc" });

print(JSON.stringify({ sumMode, countMode, outCsv, outMd, tsvSum }));
"""
    res = _run_jsc_module(js)
    sm = res["sumMode"]
    assert sm["totalRows"] == 5
    assert sm["totalGroups"] == 3
    # 總和 = 4200 - 200 + 10000 + 500 = 14500
    assert sm["grandSum"] == 14500
    assert sm["groups"][0]["key"] == "行銷部" and sm["groups"][0]["sum"] == 10000
    rd = next(g for g in sm["groups"] if g["key"] == "研發部")
    assert rd["rowCount"] == 3 and rd["validCount"] == 2
    assert rd["sum"] == 4000 and rd["min"] == -200 and rd["max"] == 4200 and rd["avg"] == 2000

    # 純筆數模式（研發部 3 筆佔 60%）
    assert res["countMode"]["groups"][0]["key"] == "研發部"
    assert res["countMode"]["groups"][0]["sharePct"] == 60

    # CSV 輸出具 UTF-8 BOM、保護 =CMD 公式注入，同時保留合法負數 -200
    assert res["outCsv"].startswith("\uFEFF")
    assert "'=CMD|calc," in res["outCsv"]
    assert ",-200," in res["outCsv"]

    # Markdown 輸出含管線表格
    assert "| 部門 | 筆數 |" in res["outMd"]
    assert "| 行銷部 | 1 | 10000 |" in res["outMd"]

    # Excel TSV 解析
    assert res["tsvSum"]["groups"][0]["key"] == "台北"
    assert res["tsvSum"]["groups"][0]["sum"] == 2000
    assert res["tsvSum"]["groups"][0]["sharePct"] == 71.43


def test_stage105_milestone_100_specialized_tools_parity() -> None:
    """驗證達成 40 PDF + 60 本地零算力 = 100 項專精工具里程碑，且 Tab/Pane/⌘K 100% 同步。"""
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    cmdk_block = app_js.split("const CMDK_LOCAL_TOOLS = [", 1)[1].split("];", 1)[0]
    cmdk_ids = set(re.findall(r'\{\s*id:\s*"([a-z0-9-]+)"', cmdk_block))

    assert len(VALID_PDF_TOOLS) >= 40
    assert len(tabs) >= 60
    assert len(VALID_PDF_TOOLS) + len(tabs) >= 100
    assert tabs == panes
    assert tabs == cmdk_ids
    assert "css-scale" in tabs and "csv-pivot" in tabs
