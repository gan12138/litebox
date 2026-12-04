"""Stage 102 回歸測試：#53 房貸本息／本金攤還表（含寬限期 CSV）與定期定額複利試算＋#54 圓形／圓角頭像裁切幾何（94 項專精工具）。"""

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


def test_stage102_loan_amortization_grace_period_and_compound_growth() -> None:
    js = r"""
import {
  computeLoanSchedule,
  buildLoanScheduleCsv,
  computeCompoundGrowth,
} from "./text-tools.js";

const eqPay = computeLoanSchedule({
  principal: 10000000,
  annualRatePct: 2.4,
  years: 30,
  graceYears: 3,
  method: "equal_payment",
});
const eqPrin = computeLoanSchedule({
  principal: 10000000,
  annualRatePct: 2.4,
  years: 30,
  graceYears: 3,
  method: "equal_principal",
});
const zeroRate = computeLoanSchedule({
  principal: 120000,
  annualRatePct: 0,
  years: 1,
  graceYears: 0,
  method: "equal_payment",
});
const csvTxt = buildLoanScheduleCsv(zeroRate);
const cmp = computeCompoundGrowth({
  initial: 100000,
  monthlyAdd: 10000,
  annualRatePct: 6,
  years: 10,
});

print(JSON.stringify({ eqPay, eqPrin, zeroRate, csvTxt, cmp }));
"""
    res = _run_jsc_module(js)
    ep = res["eqPay"]
    epr = res["eqPrin"]
    # 1000 萬、2.4% 年利 -> 月利 0.2% -> 寬限期每月純繳息 20,000 元
    assert ep["totalMonths"] == 360 and ep["graceMonths"] == 36
    assert ep["graceMonthly"] == 20000
    assert ep["schedule"][-1]["balance"] == 0
    assert epr["schedule"][-1]["balance"] == 0
    # 本金平均攤還總利息必然低於本息平均攤還
    assert epr["totalInterest"] < ep["totalInterest"]
    assert epr["firstRepayMonthly"] > epr["lastRepayMonthly"]

    # 0% 零利率精確平分
    assert res["zeroRate"]["firstRepayMonthly"] == 10000
    assert res["zeroRate"]["totalInterest"] == 0
    assert res["csvTxt"].startswith("\ufeff期數(月),")
    assert len(res["csvTxt"].strip().splitlines()) == 13

    # 定期定額複利：10 萬 + 10000*120 = 130 萬本金，6% 年化 10 年必然 > 180 萬
    cmp = res["cmp"]
    assert cmp["totalContributed"] == 1_300_000
    assert cmp["finalAmount"] > 1_800_000
    assert cmp["totalGain"] > 500_000


def test_stage102_avatar_crop_metrics_and_94_tools_parity() -> None:
    js = r"""
import { computeAvatarCropMetrics } from "./local-engines.js";

const m1 = computeAvatarCropMetrics(1600, 1200, {
  size: 512,
  zoom: 2.0,
  offsetXPct: 50,
  offsetYPct: 50,
  radiusPct: 50,
  ringWidth: 20,
});
print(JSON.stringify({ m1 }));
"""
    res = _run_jsc_module(js)
    m = res["m1"]
    assert m["outSize"] == 512
    # min(1600,1200)=1200 / zoom 2.0 = 600 -> sx=(1600-600)/2=500, sy=(1200-600)/2=300
    assert m["sw"] == 600 and m["sh"] == 600
    assert m["sx"] == 500 and m["sy"] == 300
    assert m["cornerRadiusPx"] == 256
    assert m["innerSize"] == 472

    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 54
    assert tabs == panes
    assert "loan-calc" in tabs and "avatar-crop" in tabs
