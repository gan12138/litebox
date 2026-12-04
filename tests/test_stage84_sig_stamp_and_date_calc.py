"""Stage 84 回歸測試：#43 手寫簽名／電子紅章排版幾何＋#44 日期差／閏年／工作天推算／工時加總／全球時區＋78 項專精工具同步。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _find_jsc() -> str:
    for candidate in (
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
        shutil.which("jsc") or "",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.skip("JavaScriptCore (jsc) 不可用")
    raise RuntimeError("unreachable")


def _run_jsc_module(js_code: str) -> dict:
    jsc = _find_jsc()
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".mjs",
        dir=STATIC_DIR,
        encoding="utf-8",
        delete=True,
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [jsc, "-m", Path(tmp.name).name],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(STATIC_DIR),
        )
        assert proc.returncode == 0, f"jsc 執行失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
        assert lines, f"jsc 無輸出:\nSTDERR:\n{proc.stderr}"
        return json.loads(lines[-1])


def test_seal_layout_traditional_right_to_left_and_styles() -> None:
    js = r"""
import { computeSealLayout } from "./local-engines.js";

const sq3 = computeSealLayout("王小明", "square");
const sq2 = computeSealLayout("輕匣", "square");
const rnd = computeSealLayout("輕匣科技有限公司", "round", "2026.12.05");
const rct = computeSealLayout("核准通過", "rect", "2026.12.05");
const rctNoDate = computeSealLayout("機密文件", "rect", "");

let emptyErr = "";
try { computeSealLayout("   ", "square"); } catch (e) { emptyErr = String(e.message || e); }

print(JSON.stringify({ sq3, sq2, rnd, rct, rctNoDate, emptyErr }));
"""
    res = _run_jsc_module(js)
    # 3 字自動補「印」，傳統右起直排：[0]右上、[1]右下、[2]左上、[3]左下
    assert res["sq3"]["text"] == "王小明印"
    cells = res["sq3"]["cells"]
    assert len(cells) == 4
    assert cells[0]["ch"] == "王" and cells[0]["cx"] > cells[2]["cx"] and cells[0]["cy"] < cells[1]["cy"]
    assert cells[3]["ch"] == "印" and cells[3]["cx"] < cells[0]["cx"] and cells[3]["cy"] > cells[2]["cy"]
    assert len(res["sq2"]["cells"]) == 2
    assert res["rnd"]["style"] == "round" and res["rnd"]["dateText"] == "2026.12.05"
    assert res["rct"]["height"] > res["rctNoDate"]["height"]
    assert "印章文字" in res["emptyErr"]


def test_date_diff_leap_year_business_days_duration_sum_and_world_clocks() -> None:
    js = r"""
import { diffCalendarDates, addBusinessDays, sumDurationLines, formatWorldClocks } from "./text-tools.js";

const leap = diffCalendarDates("2024-02-28", "2024-03-01");
const oneWeek = diffCalendarDates("2026-12-07", "2026-12-14");
const rev = diffCalendarDates("2026-12-14", "2026-12-07");
const friPlus1 = addBusinessDays("2026-12-04", 1);
const monMinus1 = addBusinessDays("2026-12-07", -1);
const dur = sumDurationLines("01:25:30\n42:15\n1.5h\n35m\n45s\nbad_token");
const clocks = formatWorldClocks(Date.UTC(2026, 11, 5, 0, 0, 0));

let badDateErr = "";
try { diffCalendarDates("2026-02-30", "2026-03-01"); } catch (e) { badDateErr = String(e.message || e); }

print(JSON.stringify({ leap, oneWeek, rev, friPlus1, monMinus1, dur, clocks, badDateErr }));
"""
    res = _run_jsc_module(js)
    assert res["leap"]["totalDays"] == 2
    assert res["leap"]["businessDays"] == 2
    assert res["oneWeek"]["totalDays"] == 7
    assert res["oneWeek"]["businessDays"] == 5
    assert res["oneWeek"]["weekendDays"] == 2
    assert res["rev"]["direction"] == -1 and res["rev"]["totalDays"] == 7
    assert res["friPlus1"]["date"] == "2026-12-07" and res["friPlus1"]["weekday"] == "星期一"
    assert res["monMinus1"]["date"] == "2026-12-04" and res["monMinus1"]["weekday"] == "星期五"
    assert res["dur"]["count"] == 5
    assert res["dur"]["hms"] == "04:13:30"
    assert res["dur"]["totalMinutes"] == 253.5
    assert res["dur"]["skipped"] == ["bad_token"]
    assert len(res["clocks"]) == 7
    assert "無效的日曆日期" in res["badDateErr"]


def test_stage84_reaches_78_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) == 44
    assert tabs == panes
    assert "sig-stamp" in tabs and "date-calc" in tabs
