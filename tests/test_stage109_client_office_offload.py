"""Stage 109 回歸測試：純瀏覽器零 VPS 算力 DOCX/PPTX → TXT 提取與 Office 內嵌原圖無損提取打包引擎。"""

from __future__ import annotations

import base64
import io
import json
import subprocess
import tempfile
import zipfile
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


def _make_stored_docx_with_table_and_media() -> bytes:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>輕匣合約標題 &amp; 條款 &lt;v3&gt; &#x4E2D;</w:t></w:r>"
        "<w:del><w:r><w:delText>SECRET_DELETED_PRICE</w:delText></w:r></w:del></w:p>"
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>項目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>金額</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>主機月費</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>NT$300</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
        "<w:p><w:r><w:t>第一行</w:t><w:br/><w:t>第二行</w:t></w:r></w:p>"
        "</w:body></w:document>"
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/media/image1.png", b"\x89PNG\r\n\x1a\nFAKE_IMG_1")
        zf.writestr("word/media/sub/image1.png", b"\x89PNG\r\n\x1a\nFAKE_IMG_2")
    return buf.getvalue()


def _make_stored_pptx_numeric_order() -> bytes:
    def _slide(text: str) -> bytes:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>"
            "</p:sld>"
        ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        # 刻意以亂序寫入 slide10 / slide2 / slide1，測試必須依數字序 1 -> 2 -> 10 輸出
        zf.writestr("ppt/slides/slide10.xml", _slide("第十頁總結"))
        zf.writestr("ppt/slides/slide2.xml", _slide("第二頁架構 &amp; 優勢"))
        zf.writestr("ppt/slides/slide1.xml", _slide("第一頁封面"))
    return buf.getvalue()


def test_stage109_client_docx_pptx_text_and_media_offload_in_jsc() -> None:
    """於 JSC 端對端驗證 DOCX/PPTX 純文字提取（防追蹤修訂外洩、保留表格、投影片數字排序）與原圖提取打包。"""
    docx_b64 = base64.b64encode(_make_stored_docx_with_table_and_media()).decode("ascii")
    pptx_b64 = base64.b64encode(_make_stored_pptx_numeric_order()).decode("ascii")

    js = f"""
import * as zipMod from "./zip-reader.js";
import {{
  extractTextFromOfficeArchiveBytes,
  extractOfficeMediaToZipLocally,
}} from "./local-engines.js";

// JSC 無內建 Blob，提供輕量純 JS Blob shim 驗證 buildZipStoredBlob 產出的 ZIP 位元組
globalThis.Blob = class MockBlob {{
  constructor(parts) {{
    const chunks = parts.map((p) => (p instanceof Uint8Array ? p : new Uint8Array(p)));
    const total = chunks.reduce((s, c) => s + c.byteLength, 0);
    this._u8 = new Uint8Array(total);
    let off = 0;
    for (const c of chunks) {{
      this._u8.set(c, off);
      off += c.byteLength;
    }}
    this.size = total;
  }}
  async arrayBuffer() {{ return this._u8.buffer; }}
}};

function b64ToU8(b64) {{
  const alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  const clean = b64.replace(/=+$/, "");
  const out = [];
  for (let i = 0; i < clean.length; i += 4) {{
    const a = alpha.indexOf(clean[i]);
    const b = alpha.indexOf(clean[i + 1]);
    const c = i + 2 < clean.length ? alpha.indexOf(clean[i + 2]) : 0;
    const d = i + 3 < clean.length ? alpha.indexOf(clean[i + 3]) : 0;
    out.push((a << 2) | (b >> 4));
    if (i + 2 < clean.length) out.push(((b & 15) << 4) | (c >> 2));
    if (i + 3 < clean.length) out.push(((c & 3) << 6) | d);
  }}
  return new Uint8Array(out);
}}

const docxU8 = b64ToU8("{docx_b64}");
const pptxU8 = b64ToU8("{pptx_b64}");

const docxText = await extractTextFromOfficeArchiveBytes(docxU8, "docx", zipMod);
const pptxText = await extractTextFromOfficeArchiveBytes(pptxU8, "pptx", zipMod);

const fakeFile = {{ async arrayBuffer() {{ return docxU8.buffer; }} }};
const mediaRes = await extractOfficeMediaToZipLocally(fakeFile, zipMod);
const outZipInfo = zipMod.inspectZipArchive(mediaRes.blob._u8);
const outNames = outZipInfo.entries.map((e) => e.name);

print(JSON.stringify({{
  docxText,
  pptxText,
  extractedCount: mediaRes.extractedCount,
  outNames,
}}));
"""
    res = _run_jsc_module(js)

    # 1. DOCX 文字、實體、表格與追蹤修訂刪除文字隔離
    assert "輕匣合約標題 & 條款 <v3> 中" in res["docxText"]
    assert "SECRET_DELETED_PRICE" not in res["docxText"]
    assert "項目\t金額" in res["docxText"]
    assert "主機月費\tNT$300" in res["docxText"]
    assert "第一行\n第二行" in res["docxText"]

    # 2. PPTX 嚴格數字順序（1 -> 2 -> 10）
    p1 = res["pptxText"].index("--- 投影片 1 ---")
    p2 = res["pptxText"].index("--- 投影片 2 ---")
    p10 = res["pptxText"].index("--- 投影片 10 ---")
    assert p1 < p2 < p10
    assert "第二頁架構 & 優勢" in res["pptxText"]

    # 3. Office 原圖提取與同名自動去重（image1.png + image1_2.png）
    assert res["extractedCount"] == 2
    assert res["outNames"] == ["image1.png", "image1_2.png"]


def test_stage109_app_routes_docx_pptx_txt_and_office_media_locally() -> None:
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "decompressionStream" in app_js
    assert "extractOfficeMediaToZipLocally" in app_js
    assert 'item.normExt === "docx" || item.normExt === "pptx"' in app_js
