"""Stage 63 零算力百寶箱擴充至 36 項（#35 ISO 標準條碼 Code 128-B / EAN-13＋#36 JSON 語意 Diff 與 TS / Python 型別產生）測試。"""
from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc(snippet: str) -> dict:
    src = (STATIC / "text-tools.js").read_text(encoding="utf-8")
    stripped = re.sub(r"^\s*export\s+", "", src, flags=re.MULTILINE)
    if not Path(JSC).is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    proc = subprocess.run([JSC, "-e", stripped + "\n" + snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC error:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_code128_and_ean13_iso_compliance_in_jsc():
    data = _run_jsc(
        r"""
        // 1. 驗證 CODE128 全部 107 個編碼表符合 ISO/IEC 15417（前 106 個不重複、6 位加總 = 11；停止碼 7 位加總 = 13）
        const patSet = new Set(CODE128_PATTERNS.slice(0, 106));
        const allValid11 = CODE128_PATTERNS.slice(0, 106).every((p) => {
          if (p.length !== 6) return false;
          let sum = 0;
          for (const ch of p) sum += Number(ch);
          return sum === 11;
        });
        const stopSum = CODE128_PATTERNS[106].split("").reduce((a, c) => a + Number(c), 0);

        // 2. 編碼 Code 128-B
        const c128 = encodeCode128B("LITEBOX-2026");
        const svg128 = renderBarcodeSvg(c128, { barWidth: 2, height: 80, showText: true });

        let badC128Err = "";
        try { encodeCode128B("中文不支援"); } catch (e) { badC128Err = e.message; }

        // 3. 編碼 EAN-13（自動補算檢核碼＋實測真實 ISBN-13 978-0-14-300723-4）
        const isbn = encodeEan13("978-0-14-300723-4");
        const tw12 = encodeEan13("471008841234");
        const svgEan = renderBarcodeSvg(isbn, { barWidth: 2, height: 80, showText: true });

        let badEanErr = "";
        try { encodeEan13("9780143007235"); } catch (e) { badEanErr = e.message; }

        print(JSON.stringify({
          unique106: patSet.size,
          allValid11,
          stopLen: CODE128_PATTERNS[106].length,
          stopSum,
          c128BitLen: c128.bits.length,
          c128Checksum: c128.checksum,
          svg128Ok: svg128.svg.startsWith("<svg") && svg128.svg.includes("LITEBOX-2026") && svg128.svg.includes("<rect"),
          badC128Err,
          isbnBitsLen: isbn.bits.length,
          isbnStart: isbn.bits.slice(0, 3),
          isbnMid: isbn.bits.slice(45, 50),
          isbnEnd: isbn.bits.slice(92),
          isbnCheck: isbn.checkDigit,
          twFullLen: tw12.fullDigits.length,
          svgEanOk: svgEan.svg.includes("9 780143 007234"),
          badEanErr,
        }));
        """
    )
    assert data["unique106"] == 106
    assert data["allValid11"] is True
    assert data["stopLen"] == 7
    assert data["stopSum"] == 13
    # (Start + 12 chars + Checksum) * 11 + Stop(13) = 14*11 + 13 = 167
    assert data["c128BitLen"] == 167
    assert data["svg128Ok"] is True
    assert "ASCII" in data["badC128Err"]

    assert data["isbnBitsLen"] == 95
    assert data["isbnStart"] == "101"
    assert data["isbnMid"] == "01010"
    assert data["isbnEnd"] == "101"
    assert data["isbnCheck"] == 4
    assert data["twFullLen"] == 13
    assert data["svgEanOk"] is True
    assert "正確應為 4" in data["badEanErr"]


def test_json_semantic_diff_and_ts_python_typegen_in_jsc():
    data = _run_jsc(
        r"""
        const a = { b: 2, a: 1, user: { name: "Ada", roles: ["guest", "editor"] }, legacy: true };
        const sameDiffOrder = { legacy: true, user: { roles: ["guest", "editor"], name: "Ada" }, a: 1, b: 2 };
        const b = { a: 1, b: 99, user: { name: "Ada", roles: ["admin", "editor"], active: true }, extra: [1, 2] };

        const eqRes = diffJsonSemantic(a, sameDiffOrder);
        const diffRes = diffJsonSemantic(a, b);
        const tsOut = jsonToTypeScript(b, "OrderResp");
        const pyOut = jsonToPythonDataclass(b, "OrderResp");
        const paths = flattenJsonPaths({ a: 1, items: [{ sku: "X1" }] });

        print(JSON.stringify({ eqRes, diffRes, tsOut, pyOut, paths }));
        """
    )
    assert data["eqRes"]["stats"]["equal"] is True
    assert data["diffRes"]["stats"] == {"added": 2, "removed": 1, "changed": 2, "equal": False}
    change_map = {c["path"]: c["type"] for c in data["diffRes"]["changes"]}
    assert change_map["b"] == "changed"
    assert change_map["legacy"] == "removed"
    assert change_map["extra"] == "added"
    assert change_map["user.active"] == "added"
    assert change_map["user.roles[0]"] == "changed"

    # TypeScript interface 結構檢查
    assert "export interface OrderResp {" in data["tsOut"]
    assert "export interface User {" in data["tsOut"]
    assert "roles: string[];" in data["tsOut"]

    # Python dataclass 必須通過真實 Python AST 語法解析！
    tree = ast.parse(data["pyOut"])
    cls_names = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    assert "OrderResp" in cls_names and "User" in cls_names

    assert data["paths"] == ['a = 1', 'items[0].sku = "X1"']


def test_toolbox_reaches_36_zero_vps_tools():
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tabs = re.findall(r'data-tb="([a-z0-9-]+)"', tb)
    panes = re.findall(r'data-tb-pane="([a-z0-9-]+)"', tb)
    assert len(tabs) >= 36
    assert set(tabs) == set(panes)
    assert "barcode-gen" in tabs
    assert "json-studio" in tabs
