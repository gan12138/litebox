"""Stage 81 跨語言回歸測試：純 JS 瀏覽器零算力 TXT/CSV → OOXML .DOCX（以 python-docx 實地開啟驗收）、HTML 安全精簡、Big5 編碼解碼與剪輯區間分鏡。"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import docx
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


def test_js_generated_txt_and_csv_docx_open_cleanly_in_python_docx() -> None:
    """於 JSC 生成 TXT→DOCX 與 CSV→DOCX 原始二進位，跨語言交由 python-docx 真實開啟驗收段落、表格與 XML 淨化。"""
    sample_txt = "輕匣 LiteBox 零算力 Word 測試\n包含特殊符號：<tag> & \"引號\" & '單引號'\n含非法控制字元：\x00\x07\x0b正常尾段"
    sample_csv = '品項,城市,備註\n"雲端, 1C1G","臺北","支援 ""雙引號"" & <安全>"\n輕匣,"高雄","0% VPS 算力"\n'

    js = f"""
import {{ buildDocxBytesFromText, buildDocxBytesFromCsv }} from "./local-engines.js";
const txtDocx = buildDocxBytesFromText({json.dumps(sample_txt, ensure_ascii=False)});
const csvDocx = buildDocxBytesFromCsv({json.dumps(sample_csv, ensure_ascii=False)});
print(JSON.stringify({{
  txtBytes: Array.from(txtDocx),
  csvBytes: Array.from(csvDocx),
}}));
"""
    res = _run_jsc_module(js)
    txt_bytes = bytes(res["txtBytes"])
    csv_bytes = bytes(res["csvBytes"])

    # 1. 驗證 ZIP 內部結構保留標準 OOXML 斜線路徑且 CRC 完整
    with zipfile.ZipFile(io.BytesIO(txt_bytes), "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"} <= names

    # 2. 用真實 python-docx 開啟 TXT → DOCX
    d_txt = docx.Document(io.BytesIO(txt_bytes))
    paras = [p.text for p in d_txt.paragraphs]
    assert paras[0] == "輕匣 LiteBox 零算力 Word 測試"
    assert paras[1] == '包含特殊符號：<tag> & "引號" & \'單引號\''
    assert paras[2] == "含非法控制字元：正常尾段"

    # 3. 用真實 python-docx 開啟 CSV → DOCX 表格
    d_csv = docx.Document(io.BytesIO(csv_bytes))
    assert len(d_csv.tables) == 1
    tbl = d_csv.tables[0]
    assert len(tbl.rows) == 3 and len(tbl.columns) == 3
    assert [c.text for c in tbl.rows[0].cells] == ["品項", "城市", "備註"]
    assert [c.text for c in tbl.rows[1].cells] == ["雲端, 1C1G", "臺北", '支援 "雙引號" & <安全>']
    assert [c.text for c in tbl.rows[2].cells] == ["輕匣", "高雄", "0% VPS 算力"]


def test_html_safe_minifier_smart_decoder_and_trimmed_storyboard_timestamps() -> None:
    html_in = """<!doctype html>
<!-- 多餘註解應被安全移除 -->
<html>
  <head>
    <style>
      .keep  {   color: red;  }
    </style>
  </head>
  <body>
    <p>   Hello    LiteBox   </p>
    <pre>  indent  1
    indent  2</pre>
    <script>const msg = "  keep   spaces  ";</script>
  </body>
</html>"""
    utf8_bom_bytes = list(b"\xef\xbb\xbf" + "繁體中文 UTF-8 BOM 測試".encode("utf-8"))

    js = f"""
import {{ minifyHtmlSafe, decodeTextBytesSmart, computeStoryboardTimestamps }} from "./local-engines.js";
const htmlOut = minifyHtmlSafe({json.dumps(html_in, ensure_ascii=False)});
const decoded = decodeTextBytesSmart(new Uint8Array({json.dumps(utf8_bom_bytes)}));
const fullStamps = computeStoryboardTimestamps(60, 9);
const trimStamps = computeStoryboardTimestamps(60, 9, 10, 40);
print(JSON.stringify({{ htmlOut, decoded, fullStamps, trimStamps }}));
"""
    res = _run_jsc_module(js)
    out = res["htmlOut"]
    assert len(out) < len(html_in)
    assert "多餘註解" not in out
    assert "<pre>  indent  1\n    indent  2</pre>" in out
    assert 'const msg = "  keep   spaces  ";' in out
    assert res["decoded"] == "繁體中文 UTF-8 BOM 測試"
    assert len(res["fullStamps"]) == 9 and res["fullStamps"][0] > 0 and res["fullStamps"][-1] < 60
    assert len(res["trimStamps"]) == 9
    assert all(10.0 <= t <= 40.0 for t in res["trimStamps"])
    assert res["trimStamps"] == sorted(res["trimStamps"])
