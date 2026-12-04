"""Stage 101 回歸測試：#51 萬用單位換算（含臺灣坪／臺斤）＋#52 cURL 轉 JS fetch / Python httpx 與 HTTP 狀態碼速查（92 項專精工具）。"""

from __future__ import annotations

import ast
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


def test_stage101_unit_converter_accuracy_and_abs_zero_guard() -> None:
    js = r"""
import { convertUnitAll } from "./text-tools.js";

const area = convertUnitAll("area", "ping", "1");
const weight = convertUnitAll("weight", "tw_jin", "1");
const temp = convertUnitAll("temp", "c", "100");
let badTemp = "";
try { convertUnitAll("temp", "c", "-300"); } catch (e) { badTemp = String(e.message || e); }

print(JSON.stringify({ area, weight, temp, badTemp }));
"""
    res = _run_jsc_module(js)
    area_map = {r["id"]: r["value"] for r in res["area"]}
    assert abs(area_map["m2"] - (400 / 121)) < 1e-6
    weight_map = {r["id"]: r["value"] for r in res["weight"]}
    assert abs(weight_map["kg"] - 0.6) < 1e-9
    assert abs(weight_map["g"] - 600) < 1e-6
    temp_map = {r["id"]: r["value"] for r in res["temp"]}
    assert temp_map["f"] == 212 and abs(temp_map["k"] - 373.15) < 1e-6
    assert "絕對零度" in res["badTemp"]


def test_stage101_curl_parser_fetch_python_ast_and_http_ref() -> None:
    js = r"""
import {
  parseCurlCommand,
  curlToFetchCode,
  curlToPythonHttpxCode,
  searchHttpStatusRef,
} from "./text-tools.js";

const sample = `curl -X POST 'https://api.example.com/v1/upload?dry=1' \\
  -H 'Authorization: Bearer sec_123' \\
  -H "Content-Type: application/json" \\
  -u 'alice:p@ss' \\
  --data-raw '{"ok":true,"count":3,"empty":null}'`;

const parsed = parseCurlCommand(sample);
const fetchCode = curlToFetchCode(parsed);
const pyCode = curlToPythonHttpxCode(parsed);
const ref413 = searchHttpStatusRef("413");
const refRate = searchHttpStatusRef("限流");

print(JSON.stringify({ parsed, fetchCode, pyCode, ref413, refRate }));
"""
    res = _run_jsc_module(js)
    p = res["parsed"]
    assert p["method"] == "POST"
    assert p["url"] == "https://api.example.com/v1/upload?dry=1"
    assert p["headers"]["Authorization"] == "Bearer sec_123"
    assert p["jsonBody"] == {"ok": True, "count": 3, "empty": None}
    assert p["basicAuth"] == "alice:p@ss"

    assert 'await fetch("https://api.example.com/v1/upload?dry=1"' in res["fetchCode"]
    assert '"Authorization": "Bearer sec_123"' in res["fetchCode"]

    # 以 Python ast.parse 驗證產生的 Python httpx 程式碼 100% 語法合法
    ast.parse(res["pyCode"])
    assert "httpx.request(" in res["pyCode"]
    assert "True" in res["pyCode"] and "None" in res["pyCode"]

    assert any(e["code"] == "413" for e in res["ref413"])
    assert any(e["code"] == "429" for e in res["refRate"])


def test_stage101_reaches_92_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 52
    assert tabs == panes
    assert "unit-conv" in tabs and "http-curl" in tabs
