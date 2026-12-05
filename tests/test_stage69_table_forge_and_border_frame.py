"""Stage 69 零算力百寶箱擴充至 38 項（#37 萬用表格互轉工坊＋#38 無裁切留白／拍立得相框）測試。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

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


def test_table_forge_tsv_csv_markdown_html_json_sql_roundtrip_in_jsc():
    data = _run_jsc_file(
        "text-tools.js",
        r"""
        // 1. Excel 貼上 TSV -> Markdown -> 回解析 Markdown -> JSON / SQL / HTML / CSV
        const tsv = "品名\t價格\t上架\n美式'特調\t95\ttrue\n<script>x</script>,拿鐵\t120.5\tfalse";
        const p1 = parseDelimitedOrMarkdownTable(tsv);
        const md = convertTableToFormat(p1, "markdown");
        const p2 = parseDelimitedOrMarkdownTable(md);
        const jsOut = JSON.parse(convertTableToFormat(p2, "json"));
        const sqlOut = convertTableToFormat(p2, "sql", { tableName: "menu; DROP TABLE x" });
        const htmlOut = convertTableToFormat(p2, "html");
        const csvOut = convertTableToFormat(p2, "csv");
        const p3 = parseDelimitedOrMarkdownTable(csvOut);

        print(JSON.stringify({
          fmt1: p1.detectedFormat,
          fmt2: p2.detectedFormat,
          fmt3: p3.detectedFormat,
          md,
          jsOut,
          sqlOut,
          htmlOut,
          csvRows: p3.rows,
        }));
        """,
    )
    assert data["fmt1"] == "tsv"
    assert data["fmt2"] == "markdown"
    assert data["fmt3"] == "csv"
    assert "| 品名 | 價格 | 上架 |" in data["md"]
    assert data["jsOut"][0] == {"品名": "美式'特調", "價格": 95, "上架": True}
    assert data["jsOut"][1]["價格"] == 120.5
    assert data["jsOut"][1]["上架"] is False
    # SQL 表名必須淨化掉分號與空格防注入，單引號必須雙寫跳脫
    assert "INSERT INTO menu__DROP_TABLE_x" in data["sqlOut"]
    assert "'美式''特調', 95, TRUE" in data["sqlOut"]
    # HTML 輸出必須跳脫 <script>
    assert "&lt;script&gt;x&lt;/script&gt;" in data["htmlOut"]
    assert "<script>" not in data["htmlOut"]
    # CSV 內含逗號儲存格往返無損
    assert data["csvRows"][1][0] == "<script>x</script>,拿鐵"


def test_border_frame_letterbox_geometry_preserves_aspect_in_jsc():
    data = _run_jsc_file(
        "local-engines.js",
        r"""
        const landOnSquare = computeLetterboxLayout(1600, 900, 1080, 1080, 0.08, 0);
        const portOnWide = computeLetterboxLayout(900, 1600, 1920, 1080, 0.05, 0);
        const polaroid = computeLetterboxLayout(1200, 1200, 1080, 1440, 0.06, 150);
        print(JSON.stringify({ landOnSquare, portOnWide, polaroid }));
        """,
    )
    sq = data["landOnSquare"]
    assert sq["dw"] <= sq["canvasW"] and sq["dh"] <= sq["canvasH"]
    assert abs((sq["dw"] / sq["dh"]) - (1600 / 900)) < 0.02
    assert sq["dx"] > 0 and sq["dy"] > 0

    pw = data["portOnWide"]
    assert abs((pw["dw"] / pw["dh"]) - (900 / 1600)) < 0.02
    assert pw["dx"] > pw["dy"]

    pol = data["polaroid"]
    assert pol["captionY"] > pol["dy"] + pol["dh"]
    assert pol["captionY"] < pol["canvasH"]


def test_toolbox_reaches_38_zero_vps_tools():
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tabs = re.findall(r'data-tb="([a-z0-9-]+)"', tb)
    panes = re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb)
    assert len(tabs) >= 38
    assert set(tabs) == set(panes)
    assert "table-forge" in tabs
    assert "border-frame" in tabs
