"""Stage 144: OMML 數學方程式防深層 \\sum 遞迴崩潰／XML 1.0 淨化與瀏覽器 ZIP 目錄筆數上限測試。"""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from app.converters.omml_math import build_omml_element

ROOT = Path(__file__).resolve().parent.parent
ZIP_READER_JS = ROOT / "static" / "zip-reader.js"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def test_omml_chained_sum_does_not_hit_recursion_error() -> None:
    el = build_omml_element("\\sum " * 1500, display=True)
    xml_bytes = etree.tostring(el, encoding="utf-8")
    assert b"oMathPara" in xml_bytes


def test_omml_strips_xml10_nonchars_surrogates_and_left_right_delims() -> None:
    dirty_math = "\\left\x00 x + \\text{ok\ufffe\uffff\ud800🚀} \\right\uffff"
    el = build_omml_element(dirty_math, display=False)
    xml_text = etree.tostring(el, encoding="unicode")
    assert "🚀" in xml_text
    assert "\ufffe" not in xml_text and "\uffff" not in xml_text and "\x00" not in xml_text

    # 正常公式仍完整生成原生 <m:nary> 與 <m:f>
    normal = build_omml_element(r"\sum_{i=1}^{n} \frac{1}{i^2} = \frac{\pi^2}{6}", display=True)
    norm_xml = etree.tostring(normal, encoding="unicode")
    assert "nary" in norm_xml and ":f>" in norm_xml or "}f" in str(etree.tostring(normal))


def test_zip_reader_enforces_entry_count_cap_in_jsc() -> None:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(10):
            zf.writestr(f"doc_{i:02d}.txt", f"payload {i}".encode("utf-8"))
    raw_list = list(buf.getvalue())

    src = ZIP_READER_JS.read_text(encoding="utf-8")
    cleaned = re.sub(r"\bexport\s+(?=(?:async\s+)?function\b|const\b)", "", src)
    script = f"""
{cleaned}
const bytes = new Uint8Array({json.dumps(raw_list)});
const capped = inspectZipArchive(bytes, {{ maxEntries: 3 }});
const full = inspectZipArchive(bytes);
print(JSON.stringify({{
  cappedLen: capped.entries.length,
  cappedTrunc: capped.truncated,
  cappedDecl: capped.totalEntriesDeclared,
  fullLen: full.entries.length,
  fullTrunc: full.truncated,
}}));
"""
    proc = subprocess.run([str(JSC_BIN), "-e", script], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"JSC 失敗:\n{proc.stderr}"
    res = json.loads([ln for ln in proc.stdout.splitlines() if ln.strip()][-1])
    assert res == {
        "cappedLen": 3,
        "cappedTrunc": True,
        "cappedDecl": 10,
        "fullLen": 10,
        "fullTrunc": False,
    }
