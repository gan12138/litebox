"""Stage 111 回歸測試：純瀏覽器零 VPS 算力 DOCX / PPTX 內嵌媒體智慧瘦身引擎（XML 原壓縮串流位元直拷＋Python python-docx/testzip 雙重交叉驗證）。"""

from __future__ import annotations

import base64
import io
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from PIL import Image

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


def _make_real_docx_with_big_jpeg() -> tuple[bytes, bytes]:
    """用 python-docx 建立真實 Word 檔（含 DEFLATE XML + 繁中表格 + >30KB JPEG），再產生一張較小縮圖供模擬瀏覽器重編碼。"""
    big_im = Image.new("RGB", (600, 600))
    px = big_im.load()
    for y in range(600):
        for x in range(600):
            px[x, y] = ((x * 7 + y * 3) % 256, (x * 11 ^ y * 5) % 256, (x * 13 + y * 17) % 256)
    big_jpg_buf = io.BytesIO()
    big_im.save(big_jpg_buf, format="JPEG", quality=98)
    big_jpg = big_jpg_buf.getvalue()
    assert len(big_jpg) > 30_000

    small_jpg_buf = io.BytesIO()
    big_im.resize((200, 200)).save(small_jpg_buf, format="JPEG", quality=55)
    small_jpg = small_jpg_buf.getvalue()
    assert len(small_jpg) < len(big_jpg) // 3

    doc = DocxDocument()
    doc.add_heading("輕匣 LiteBox 純瀏覽器 OOXML 瘦身驗證", level=1)
    doc.add_paragraph("這段繁體中文段落與 XML 必須以原壓縮串流位元級保留。")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "欄位"
    tbl.cell(0, 1).text = "數值"
    tbl.cell(1, 0).text = "VPS CPU"
    tbl.cell(1, 1).text = "0%"
    doc.add_picture(io.BytesIO(big_jpg))

    raw_buf = io.BytesIO()
    doc.save(raw_buf)
    # 讓 word/media/*.jpeg 以 STORE 寫入（模擬實際媒體段且讓 JSC 不需 Web DecompressionStream），XML 保持真實 DEFLATE(8)
    mixed_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw_buf.getvalue()), "r") as zin:
        with zipfile.ZipFile(mixed_buf, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                ct = zipfile.ZIP_STORED if item.filename.startswith("word/media/") else zipfile.ZIP_DEFLATED
                zout.writestr(item.filename, data, compress_type=ct)
    return mixed_buf.getvalue(), small_jpg


def test_stage111_client_ooxml_compressor_roundtrip_verified_by_python_docx() -> None:
    """驗證瀏覽器壓縮引擎保留 DEFLATE XML 串流並瘦身媒體後，輸出檔 100% 通過 zipfile.testzip() 與 python-docx 讀取。"""
    orig_docx, small_jpg = _make_real_docx_with_big_jpeg()
    orig_b64 = base64.b64encode(orig_docx).decode("ascii")
    small_b64 = base64.b64encode(small_jpg).decode("ascii")

    js = f"""
import * as zipMod from "./zip-reader.js";
import {{ compressOoxmlArchiveBytes }} from "./local-engines.js";

const ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
function b64ToU8(b64) {{
  const clean = b64.replace(/=+$/, "");
  const out = [];
  for (let i = 0; i < clean.length; i += 4) {{
    const a = ALPHA.indexOf(clean[i]);
    const b = ALPHA.indexOf(clean[i + 1]);
    const c = i + 2 < clean.length ? ALPHA.indexOf(clean[i + 2]) : 0;
    const d = i + 3 < clean.length ? ALPHA.indexOf(clean[i + 3]) : 0;
    out.push((a << 2) | (b >> 4));
    if (i + 2 < clean.length) out.push(((b & 15) << 4) | (c >> 2));
    if (i + 3 < clean.length) out.push(((c & 3) << 6) | d);
  }}
  return new Uint8Array(out);
}}
function u8ToB64(u8) {{
  let s = "";
  for (let i = 0; i < u8.length; i += 3) {{
    const a = u8[i], b = i + 1 < u8.length ? u8[i + 1] : 0, c = i + 2 < u8.length ? u8[i + 2] : 0;
    const t = (a << 16) | (b << 8) | c;
    s += ALPHA[(t >>> 18) & 63] + ALPHA[(t >>> 12) & 63];
    s += i + 1 < u8.length ? ALPHA[(t >>> 6) & 63] : "=";
    s += i + 2 < u8.length ? ALPHA[t & 63] : "=";
  }}
  return s;
}}

const origU8 = b64ToU8("{orig_b64}");
const smallU8 = b64ToU8("{small_b64}");

const shrunk = await compressOoxmlArchiveBytes(origU8, "balanced", {{
  zipMod,
  recompressMedia: async () => smallU8,
}});

// 若重編碼後反而變大，應自動保留原檔（keptOriginal = true）
const noGain = await compressOoxmlArchiveBytes(origU8, "balanced", {{
  zipMod,
  recompressMedia: async (raw) => new Uint8Array(raw.byteLength + 1000),
}});

print(JSON.stringify({{
  mediaCompressed: shrunk.mediaCompressed,
  keptOriginal: shrunk.keptOriginal,
  outB64: u8ToB64(shrunk.outBytes),
  noGainKept: noGain.keptOriginal,
  noGainLen: noGain.outBytes.byteLength,
  origLen: origU8.byteLength,
}}));
"""
    res = _run_jsc_module(js)
    assert res["mediaCompressed"] == 1
    assert res["keptOriginal"] is False
    assert res["noGainKept"] is True
    assert res["noGainLen"] == res["origLen"]

    out_docx = base64.b64decode(res["outB64"])
    assert len(out_docx) < len(orig_docx) * 0.6

    # 1. Python 標準庫 zipfile.testzip() 驗證全部 XML (DEFLATE) 與圖片 (STORE) CRC-32 與串流 100% 合法
    with zipfile.ZipFile(io.BytesIO(out_docx), "r") as zf:
        assert zf.testzip() is None
        xml_info = zf.getinfo("word/document.xml")
        assert xml_info.compress_type == zipfile.ZIP_DEFLATED

    # 2. Python python-docx 實際開啟還原後 Word 檔，驗證標題、段落與表格 100% 完整
    parsed = DocxDocument(io.BytesIO(out_docx))
    all_text = "\n".join(p.text for p in parsed.paragraphs)
    assert "輕匣 LiteBox 純瀏覽器 OOXML 瘦身驗證" in all_text
    assert "原壓縮串流位元級保留" in all_text
    assert parsed.tables[0].cell(1, 0).text == "VPS CPU"
    assert parsed.tables[0].cell(1, 1).text == "0%"


def test_stage111_app_routes_docx_pptx_compression_locally() -> None:
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'item.action === "compress"' in app_js
    assert "35 * 1024 * 1024" in app_js
    assert "processTextDocumentLocally(item, state.clientCaps)" in app_js
