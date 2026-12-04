"""Stage 91 回歸測試：#47 離線報價／請款單純淨列印引擎＋#48 目錄樹與批次改名計畫引擎（48 本地 + 36 PDF = 84 項專精工具）。"""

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


def test_stage91_invoice_engine_totals_tax_and_xss_safety() -> None:
    js = r"""
import {
  parseInvoiceItemLines,
  computeInvoiceTotals,
  buildInvoicePlainText,
  buildInvoiceHtml,
} from "./text-tools.js";

const parsed = parseInvoiceItemLines([
  "# 註解行應該略過",
  "首頁切版 | 1 | 式 | 18,000",
  "API 整合\t10\t小時\t1500",
  "網域設定, 2000",
].join("\n"));

const excl = computeInvoiceTotals(parsed, { taxRate: 5, taxIncluded: false, discount: 1000 });
const incl = computeInvoiceTotals([{ name: "含稅方案", qty: 1, unit: "式", unitPrice: 10500 }], {
  taxRate: 5,
  taxIncluded: true,
});
const usd = computeInvoiceTotals([{ name: "Consulting", qty: 2.5, unit: "hr", unitPrice: 99.5 }], {
  taxRate: 0,
  decimals: 2,
});

const doc = {
  docTitle: "報價單 Quotation",
  docNo: "Q-2026-001",
  issueDate: "2026-12-05",
  dueDate: "2026-12-19",
  currency: "NT$",
  sellerName: "輕匣工作室",
  sellerTaxId: "12345678",
  buyerName: '<script>alert("xss")</script>客戶',
  items: [{ name: "<b>安全稽核</b>", qty: 2, unit: "次", unitPrice: 5000 }],
  taxRate: 5,
  taxIncluded: false,
  discount: 0,
  notes: "匯款銀行：004 臺灣銀行",
};
const htmlRes = buildInvoiceHtml(doc);
const plain = buildInvoicePlainText(doc);

print(JSON.stringify({ parsed, excl, incl, usd, html: htmlRes.html, htmlTotals: htmlRes.totals, plain }));
"""
    res = _run_jsc_module(js)
    assert len(res["parsed"]) == 3
    assert res["parsed"][0]["unitPrice"] == 18000
    assert res["parsed"][1]["qty"] == 10 and res["parsed"][1]["unit"] == "小時"
    assert res["parsed"][2]["qty"] == 1 and res["parsed"][2]["unitPrice"] == 2000

    # 18000 + 15000 + 2000 = 35000 -> -1000 = 34000 -> 5% tax = 1700 -> total 35700
    assert res["excl"]["subtotal"] == 35000
    assert res["excl"]["discount"] == 1000
    assert res["excl"]["taxAmount"] == 1700
    assert res["excl"]["grandTotal"] == 35700

    # 含稅 10500 回推 5% -> 未稅 10000, 稅額 500, 總計 10500
    assert res["incl"]["taxableBase"] == 10000
    assert res["incl"]["taxAmount"] == 500
    assert res["incl"]["grandTotal"] == 10500

    assert res["usd"]["grandTotal"] == 248.75

    # XSS 安全跳脫與純淨 A4 列印 CSS
    html = res["html"]
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert" in html
    assert "&lt;b&gt;安全稽核&lt;/b&gt;" in html
    assert "@media print" in html
    assert "NT$ 10,500" in html
    assert "合計總金額：NT$ 10,500" in res["plain"]


def test_stage91_ascii_tree_and_batch_rename_engine() -> None:
    js = r"""
import { buildAsciiDirectoryTree, computeBatchRenamePlan } from "./text-tools.js";

const treeRes = buildAsciiDirectoryTree([
  "src/app.py",
  "src/utils/io.py",
  "../evil/escape.txt",
  ".git/config",
  "node_modules/pkg/index.js",
  "README.md",
  "src/main.py",
], { rootName: "litebox/", ignoreNoise: true });

const renameRes = computeBatchRenamePlan(
  ["IMG 001.JPG", "IMG 002.JPG", "bad:name?.png", "IMG 001.JPG"],
  {
    prefix: "trip_",
    find: "IMG\\s*",
    replace: "photo_",
    useRegex: true,
    caseMode: "lower",
    numbering: true,
    startNum: 1,
    padWidth: 3,
  }
);

const collisionRes = computeBatchRenamePlan(
  ["a.txt", "b.txt", "c.txt"],
  { find: "^.*$", replace: "same", useRegex: true }
);

let badReErr = "";
try { computeBatchRenamePlan(["a.txt"], { find: "[invalid", useRegex: true }); }
catch (e) { badReErr = String(e.message || e); }

print(JSON.stringify({ treeRes, renameRes, collisionRes, badReErr }));
"""
    res = _run_jsc_module(js)
    tr = res["treeRes"]
    assert tr["skippedNoise"] == 2  # .git & node_modules
    assert tr["dirCount"] == 3  # evil, src, utils
    assert tr["fileCount"] == 5
    assert "node_modules" not in tr["tree"]
    assert "├── src/" in tr["tree"] or "└── src/" in tr["tree"]
    assert "├── " in tr["tree"] and "└── " in tr["tree"]
    assert tr["markdown"].startswith("```text\nlitebox/\n")

    rn = res["renameRes"]
    assert rn["changedCount"] == 4
    assert rn["plan"][0]["renamed"] == "trip_photo_001_001.jpg"
    assert rn["plan"][1]["renamed"] == "trip_photo_002_002.jpg"
    assert ":" not in rn["plan"][2]["renamed"] and "?" not in rn["plan"][2]["renamed"]

    col = res["collisionRes"]
    assert col["collisionCount"] == 2
    assert [p["renamed"] for p in col["plan"]] == ["same.txt", "same_2.txt", "same_3.txt"]
    assert "正規表達式語法錯誤" in res["badReErr"]


def test_stage91_reaches_84_specialized_tools_parity() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    panes = set(re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb_js))
    assert len(tabs) >= 48
    assert tabs == panes
    assert "invoice-gen" in tabs and "tree-rename" in tabs
