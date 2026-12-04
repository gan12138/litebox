"""純前端零依賴 JS 二進位編碼器跨語言實測（使用 macOS 內建 JavaScriptCore 執行 JS，
再交由 Python zipfile / Pillow / PyMuPDF 嚴格解碼驗證二進位格式 100% 合規）。
"""
from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

pytestmark = pytest.mark.skipif(not JSC_BIN.is_file(), reason="本機無 JavaScriptCore (jsc)，略過純 JS 引擎跨語言測試")


def _stage_ascii_js_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="litebox_jsc_"))
    for js_file in STATIC_DIR.glob("*.js"):
        shutil.copy2(js_file, d / js_file.name)
    return d


def _run_jsc_in_dir(work_dir: Path, filename: str, *, module: bool = True) -> str:
    cmd = [str(JSC_BIN)]
    if module:
        cmd.append("-m")
    cmd.append(str(work_dir / filename))
    proc = subprocess.run(cmd, cwd=str(work_dir), capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise AssertionError(f"JSC 執行失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc.stdout


def test_all_static_js_files_have_valid_es_syntax():
    work_dir = _stage_ascii_js_dir()
    try:
        checker = work_dir / "_syntax_check.js"
        names = [p.name for p in sorted(STATIC_DIR.glob("*.js"))]
        lines = []
        for name in names:
            if name in ("sw.js", "theme.js"):
                stmt = f'checkSyntax("{name}");'
            else:
                stmt = f'checkModuleSyntax(readFile("{name}"));'
            lines.append(f'try {{ {stmt} }} catch (e) {{ print("ERR {name}: " + e); quit(1); }}')
        lines.append('print("SYNTAX_OK");')
        checker.write_text("\n".join(lines), encoding="utf-8")
        out = _run_jsc_in_dir(work_dir, "_syntax_check.js", module=False)
        assert "SYNTAX_OK" in out
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_crc32_zip_bmp_png8_pdf_svg_and_qr_binary_outputs():
    work_dir = _stage_ascii_js_dir()
    try:
        # 準備一張真 JPEG 供 JS buildImagesPdfBlob 封裝驗證
        jpg_buf = io.BytesIO()
        Image.new("RGB", (120, 80), (40, 120, 210)).save(jpg_buf, format="JPEG", quality=85)
        jpg_b64 = base64.b64encode(jpg_buf.getvalue()).decode("ascii")

        # 預先壓縮一份無壓縮/zlib 輔助：在 JSC 內替 CompressionStream 提供極簡儲存型 RFC1950 zlib（BTYPE=00 無壓縮區塊 + Adler32），
        # 完整驗證 encodeCanvasToPng8 的 Median-Cut 調色盤、PLTE、tRNS、IDAT、CRC32 與 IEND 規範！
        runner = work_dir / "_run_tests.mjs"
        runner.write_text(
            f"""
if (typeof TextEncoder === "undefined") {{
  globalThis.TextEncoder = class {{
    encode(str) {{
      const out = [];
      for (let i = 0; i < str.length; i++) {{
        let c = str.charCodeAt(i);
        if (c < 0x80) out.push(c);
        else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
        else if (c >= 0xd800 && c <= 0xdbff && i + 1 < str.length) {{
          const c2 = str.charCodeAt(++i);
          const cp = 0x10000 + (((c & 0x3ff) << 10) | (c2 & 0x3ff));
          out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
        }} else {{
          out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
        }}
      }}
      return new Uint8Array(out);
    }}
  }};
}}
globalThis.Blob = class {{
  constructor(parts, opts = {{}}) {{
    this.type = opts.type || "";
    const chunks = parts.map((p) => (p instanceof Uint8Array ? p : p instanceof ArrayBuffer ? new Uint8Array(p) : new TextEncoder().encode(String(p))));
    const total = chunks.reduce((s, c) => s + c.length, 0);
    const merged = new Uint8Array(total);
    let off = 0;
    for (const c of chunks) {{ merged.set(c, off); off += c.length; }}
    this._bytes = merged;
    this.size = total;
  }}
  async arrayBuffer() {{ return this._bytes.buffer; }}
}};

// 標準 RFC1950 zlib stored-block 編碼（供 headless JSC 模擬瀏覽器原生 CompressionStream('deflate')）
function zlibStored(src) {{
  let s1 = 1, s2 = 0;
  for (let i = 0; i < src.length; i++) {{
    s1 = (s1 + src[i]) % 65521;
    s2 = (s2 + s1) % 65521;
  }}
  const adler = ((s2 << 16) | s1) >>> 0;
  const maxBlk = 65535;
  const blocks = [];
  for (let off = 0; off < src.length || off === 0; off += maxBlk) {{
    const end = Math.min(src.length, off + maxBlk);
    const len = end - off;
    const isLast = end >= src.length ? 1 : 0;
    const hdr = new Uint8Array(5);
    hdr[0] = isLast;
    hdr[1] = len & 0xff; hdr[2] = (len >> 8) & 0xff;
    const nlen = (~len) & 0xffff;
    hdr[3] = nlen & 0xff; hdr[4] = (nlen >> 8) & 0xff;
    blocks.push(hdr, src.subarray(off, end));
    if (end >= src.length) break;
  }}
  const total = 2 + blocks.reduce((s, b) => s + b.length, 0) + 4;
  const out = new Uint8Array(total);
  out[0] = 0x78; out[1] = 0x01; // zlib header
  let p = 2;
  for (const b of blocks) {{ out.set(b, p); p += b.length; }}
  out[p++] = (adler >>> 24) & 0xff;
  out[p++] = (adler >>> 16) & 0xff;
  out[p++] = (adler >>> 8) & 0xff;
  out[p++] = adler & 0xff;
  return out;
}}
globalThis.CompressionStream = class {{
  constructor() {{
    this._chunks = [];
    this.writable = {{
      getWriter: () => ({{
        write: (u8) => {{ this._chunks.push(u8); }},
        close: () => {{}},
      }}),
    }};
    this.readable = this;
  }}
}};
globalThis.Response = class {{
  constructor(cs) {{ this._cs = cs; }}
  async arrayBuffer() {{
    const raw = this._cs._chunks[0] || new Uint8Array(0);
    return zlibStored(raw).buffer;
  }}
}};

function toHex(u8) {{
  let s = "";
  for (let i = 0; i < u8.length; i++) s += u8[i].toString(16).padStart(2, "0");
  return s;
}}
function fromB64(b64) {{
  const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  const lut = new Uint8Array(256);
  for (let i = 0; i < chars.length; i++) lut[chars.charCodeAt(i)] = i;
  let len = b64.length;
  let pad = b64.endsWith("==") ? 2 : b64.endsWith("=") ? 1 : 0;
  const out = new Uint8Array((len * 3) / 4 - pad);
  let p = 0;
  for (let i = 0; i < len; i += 4) {{
    const a = lut[b64.charCodeAt(i)], b = lut[b64.charCodeAt(i+1)], c = lut[b64.charCodeAt(i+2)], d = lut[b64.charCodeAt(i+3)];
    out[p++] = (a << 2) | (b >> 4);
    if (p < out.length) out[p++] = ((b & 15) << 4) | (c >> 2);
    if (p < out.length) out[p++] = ((c & 3) << 6) | d;
  }}
  return out;
}}

const eng = await import("./local-engines.js");
const qrMod = await import("./qr.js");

const crcVal = eng.crc32(new TextEncoder().encode("123456789"));

const zipBlob = await eng.buildZipStoredBlob([
  {{ name: "測試報告.txt", bytes: new TextEncoder().encode("輕匣 LiteBox ZIP 測試") }},
  {{ name: "測試報告.txt", bytes: new TextEncoder().encode("第二份同名檔") }},
]);

// 建立 32x24 漸層＋透明區塊畫布，同時驗證 BMP 與 Median-Cut PNG8 索引色編碼
const w = 32, h = 24;
const rgba = new Uint8ClampedArray(w * h * 4);
for (let y = 0; y < h; y++) {{
  for (let x = 0; x < w; x++) {{
    const i = (y * w + x) * 4;
    if (x < 4 && y < 4) {{
      rgba[i] = 0; rgba[i+1] = 0; rgba[i+2] = 0; rgba[i+3] = 0; // 透明角
    }} else {{
      rgba[i] = (x * 8) & 255;
      rgba[i+1] = (y * 10) & 255;
      rgba[i+2] = 180;
      rgba[i+3] = 255;
    }}
  }}
}}
const mockCanvas = {{ width: w, height: h, getContext: () => ({{ getImageData: () => ({{ data: rgba }}) }}) }};
const bmpBlob = eng.encodeCanvasToBmp(mockCanvas);
const png8Blob = await eng.encodeCanvasToPng8(mockCanvas, 64);

const jpgU8 = fromB64("{jpg_b64}");
const pdfBlob = await eng.buildImagesPdfBlob([{{ jpegBytes: jpgU8, width: 120, height: 80 }}], {{ pageMode: "a4" }});

const cleanSvg = eng.optimizeSvgText('<svg onload="evil()"><!-- comment --><script>alert(1)</script><rect width="10" height="10"/></svg>');

const qrShort = qrMod.encodeQrMatrix("https://example.com");
const qrCjk = qrMod.encodeQrMatrix("輕匣 LiteBox 離線 QR 測試：WIFI:T:WPA;S:HomeNet;P:Secret2026;;");
const qrLong = qrMod.encodeQrMatrix("A".repeat(170));
const qrSvg = qrMod.renderQrToSvg(qrShort);

print(JSON.stringify({{
  crcHex: crcVal.toString(16),
  zipHex: toHex(zipBlob._bytes),
  bmpHex: toHex(bmpBlob._bytes),
  png8Hex: toHex(png8Blob._bytes),
  pdfHex: toHex(pdfBlob._bytes),
  cleanSvg,
  qrVersions: [qrShort.version, qrCjk.version, qrLong.version],
  qrSvgHasRect: qrSvg.includes("<rect"),
}}));
""",
            encoding="utf-8",
        )

        out = _run_jsc_in_dir(work_dir, "_run_tests.mjs", module=True)
        res = json.loads(out.strip().splitlines()[-1])

        # 1. CRC32 標準向量
        assert res["crcHex"] == "cbf43926"

        # 2. Python zipfile 嚴格解壓驗證 JS ZIP_STORED（含繁中檔名與去重）
        zip_bytes = bytes.fromhex(res["zipHex"])
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            assert zf.testzip() is None
            assert zf.namelist() == ["測試報告.txt", "測試報告 (2).txt"]
            assert zf.read("測試報告.txt").decode("utf-8") == "輕匣 LiteBox ZIP 測試"
            assert zf.read("測試報告 (2).txt").decode("utf-8") == "第二份同名檔"

        # 3. Pillow 嚴格解碼驗證 JS 24-bit BMP（含透明合純白）
        bmp_bytes = bytes.fromhex(res["bmpHex"])
        with Image.open(io.BytesIO(bmp_bytes)) as im:
            assert im.format == "BMP" and im.size == (32, 24)
            assert im.getpixel((0, 0)) == (255, 255, 255)  # 透明角已合純白
            assert im.getpixel((10, 5)) == (80, 50, 180)

        # 4. Pillow 嚴格解碼驗證 JS Median-Cut PNG8 索引色＋透明 tRNS！
        png8_bytes = bytes.fromhex(res["png8Hex"])
        with Image.open(io.BytesIO(png8_bytes)) as pim:
            assert pim.format == "PNG"
            assert pim.mode == "P"
            assert pim.size == (32, 24)
            rgba_im = pim.convert("RGBA")
            assert rgba_im.getpixel((0, 0))[3] == 0  # 透明像素完整保留！
            assert rgba_im.getpixel((10, 5))[3] == 255

        # 5. PyMuPDF 嚴格解析驗證 JS PDF 1.4
        pdf_bytes = bytes.fromhex(res["pdfHex"])
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            assert len(doc) == 1
            assert doc[0].rect.width > doc[0].rect.height
            assert len(doc[0].get_images()) == 1

        # 6. SVG 清理與 QR 多版本矩陣
        assert "script" not in res["cleanSvg"].lower()
        assert "onload" not in res["cleanSvg"].lower()
        assert "<rect" in res["cleanSvg"]
        assert res["qrVersions"][0] >= 1 and res["qrVersions"][2] >= 8
        assert res["qrSvgHasRect"] is True
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_text_tools_csv_diff_stats_password_and_color():
    work_dir = _stage_ascii_js_dir()
    try:
        runner = work_dir / "_run_text_tools.mjs"
        runner.write_text(
            """
if (typeof TextEncoder === "undefined") {
  globalThis.TextEncoder = class {
    encode(str) {
      const out = [];
      for (let i = 0; i < str.length; i++) {
        let c = str.charCodeAt(i);
        if (c < 0x80) out.push(c);
        else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
        else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
      }
      return new Uint8Array(out);
    }
  };
}
const mod = await import("./text-tools.js");

const csvIn = '\\uFEFF姓名,部門,備註\\r\\n王小明,研發,"1C1G, ""極速"" 穩定"\\r\\n陳小美,設計,繁體中文';
const c2j = mod.csvToJson(csvIn);
const j2c = mod.jsonToCsv(c2j.json);
const reparsed = mod.parseCsv(j2c.csv);

const diff = mod.diffLinesLcs("第一行\\n舊第二行\\n第三行", "第一行\\n新第二行\\n第三行\\n第四行");
const stats = mod.computeTextStats("輕匣 LiteBox v3.0 測試");

let seed = 42;
const detRng = (buf) => {
  for (let i = 0; i < buf.length; i++) {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    buf[i] = (seed >>> 16) & 0xff;
  }
};
const pw = mod.generateSecurePassword(
  { length: 20, upper: true, lower: true, digits: true, symbols: true, excludeAmbiguous: true },
  detRng
);
const clr = mod.hexToColorFormats("#1D4ED8");

print(JSON.stringify({
  records: c2j.records,
  reparsed,
  diffSummary: { added: diff.added, removed: diff.removed, unchanged: diff.unchanged, ops: diff.ops.length },
  stats,
  pw,
  clr,
}));
""",
            encoding="utf-8",
        )
        out = _run_jsc_in_dir(work_dir, "_run_text_tools.mjs", module=True)
        res = json.loads(out.strip().splitlines()[-1])

        assert len(res["records"]) == 2
        assert res["records"][0]["姓名"] == "王小明"
        assert res["records"][0]["備註"] == '1C1G, "極速" 穩定'
        assert res["reparsed"][1][2] == '1C1G, "極速" 穩定'

        assert res["diffSummary"] == {"added": 2, "removed": 1, "unchanged": 2, "ops": 5}
        assert res["stats"]["cjkCount"] == 4
        assert res["stats"]["enWords"] == 3  # LiteBox, v3, 0

        pw = res["pw"]
        assert len(pw["password"]) == 20
        assert not any(ch in pw["password"] for ch in "O0Il1|")
        assert pw["entropyBits"] >= 90
        assert pw["strength"] == "極強"

        assert res["clr"]["hex"] == "#1D4ED8"
        assert res["clr"]["rgb"] == "rgb(29, 78, 216)"
        assert res["clr"]["hsl"].startswith("hsl(224,")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_stage16_mosaic_crop_and_palette_extractor():
    work_dir = _stage_ascii_js_dir()
    try:
        runner = work_dir / "_run_stage16.mjs"
        runner.write_text(
            """
const eng = await import("./local-engines.js");

// 建立 20x20 畫布：左半亮紅 (240, 20, 20)、右半亮藍 (20, 60, 240)
const w = 20, h = 20;
const rgba = new Uint8ClampedArray(w * h * 4);
for (let y = 0; y < h; y++) {
  for (let x = 0; x < w; x++) {
    const i = (y * w + x) * 4;
    if (x < 10) { rgba[i] = 240; rgba[i+1] = 20; rgba[i+2] = 20; rgba[i+3] = 255; }
    else { rgba[i] = 20; rgba[i+1] = 60; rgba[i+2] = 240; rgba[i+3] = 255; }
  }
}

const palette = eng.extractDominantPaletteFromRgba(rgba, 4);

// 對橫跨紅藍邊界的 (6..14, 0..8) 執行 8px 馬賽克 -> 區塊內像素應平均為一致的紫色調
eng.pixelateRgbaRect(rgba, w, h, { x: 6, y: 0, w: 8, h: 8 }, { blockSize: 8, mode: "mosaic" });
const pA = [rgba[(0 * w + 6) * 4], rgba[(0 * w + 6) * 4 + 1], rgba[(0 * w + 6) * 4 + 2]];
const pB = [rgba[(7 * w + 13) * 4], rgba[(7 * w + 13) * 4 + 1], rgba[(7 * w + 13) * 4 + 2]];

// 對左下角 (0..6, 14..20) 執行 blackout
eng.pixelateRgbaRect(rgba, w, h, { x: 0, y: 14, w: 6, h: 6 }, { mode: "blackout" });
const blk = [rgba[(16 * w + 2) * 4], rgba[(16 * w + 2) * 4 + 1], rgba[(16 * w + 2) * 4 + 2]];

// 社群比例裁切：1920x1080 裁成 1:1 靠右 (100%) 應得 x=840, y=0, w=1080, h=1080
const cropSq = eng.computeAspectCropRect(1920, 1080, 1, 1, 100, 50);
const cropVert = eng.computeAspectCropRect(1920, 1080, 9, 16, 50, 50);

print(JSON.stringify({ palette, pA, pB, blk, cropSq, cropVert }));
""",
            encoding="utf-8",
        )
        out = _run_jsc_in_dir(work_dir, "_run_stage16.mjs", module=True)
        res = json.loads(out.strip().splitlines()[-1])

        hexes = [c["hex"] for c in res["palette"]]
        assert len(hexes) == 2
        assert "#F01414" in hexes and "#143CF0" in hexes
        assert res["pA"] == res["pB"] and res["pA"][0] == 130  # 紅藍各半平均 = (240+20)/2
        assert res["blk"] == [15, 23, 42]
        assert res["cropSq"] == {"x": 840, "y": 0, "w": 1080, "h": 1080}
        assert res["cropVert"]["h"] == 1080 and res["cropVert"]["w"] == 608
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_stage18_animated_gif89a_lzw_and_subtitles():
    """以 JavaScriptCore 執行純 JS LZW GIF89a 動態編碼器，再由 Python Pillow 嚴格逐幀解碼驗證！"""
    work_dir = _stage_ascii_js_dir()
    try:
        runner = work_dir / "_run_stage18.mjs"
        runner.write_text(
            """
globalThis.Blob = class {
  constructor(parts, opts = {}) {
    this.type = opts.type || "";
    const chunks = parts.map((p) => (p instanceof Uint8Array ? p : new Uint8Array(p)));
    const total = chunks.reduce((s, c) => s + c.length, 0);
    const merged = new Uint8Array(total);
    let off = 0;
    for (const c of chunks) { merged.set(c, off); off += c.length; }
    this._bytes = merged;
    this.size = total;
  }
};
function toHex(u8) {
  let s = "";
  for (let i = 0; i < u8.length; i++) s += u8[i].toString(16).padStart(2, "0");
  return s;
}

const gifMod = await import("./gif-encoder.js");
const txtMod = await import("./text-tools.js");

const w = 24, h = 16;
function makeSolid(r, g, b) {
  const arr = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i++) {
    arr[i * 4] = r; arr[i * 4 + 1] = g; arr[i * 4 + 2] = b; arr[i * 4 + 3] = 255;
  }
  return arr;
}
const gifBlob = gifMod.encodeFramesToGifBlob(
  [
    { rgba: makeSolid(255, 0, 0), delayMs: 120 },
    { rgba: makeSolid(0, 255, 0), delayMs: 240 },
    { rgba: makeSolid(0, 0, 255), delayMs: 360 },
  ],
  { width: w, height: h, dither: false }
);

const srtIn = "1\\n00:00:01,000 --> 00:00:03,500\\n第一句繁中字幕\\n\\n2\\n00:00:04,000 --> 00:00:06,250\\n第二句字幕";
const parsedSrt = txtMod.parseSubtitles(srtIn);
const shifted = txtMod.shiftSubtitles(parsedSrt.cues, 1500);
const outVtt = txtMod.formatSubtitles(shifted, "vtt");
const outTxt = txtMod.formatSubtitles(shifted, "txt");

const lrcIn = "[00:00.50]開頭歌詞\\n[00:05.20]副歌開始";
const parsedLrc = txtMod.parseSubtitles(lrcIn);
const shiftedBack = txtMod.shiftSubtitles(parsedLrc.cues, -1000);
const outSrtFromLrc = txtMod.formatSubtitles(shiftedBack, "srt");

print(JSON.stringify({
  gifHex: toHex(gifBlob._bytes),
  srtCount: parsedSrt.cues.length,
  outVtt,
  outTxt,
  outSrtFromLrc,
}));
""",
            encoding="utf-8",
        )
        out = _run_jsc_in_dir(work_dir, "_run_stage18.mjs", module=True)
        res = json.loads(out.strip().splitlines()[-1])

        # 1. Python Pillow 嚴格解碼驗證純 JS GIF89a 動畫與逐幀色彩／延遲
        gif_bytes = bytes.fromhex(res["gifHex"])
        assert gif_bytes[:6] == b"GIF89a"
        with Image.open(io.BytesIO(gif_bytes)) as im:
            assert im.format == "GIF"
            assert im.size == (24, 16)
            assert im.is_animated is True
            assert im.n_frames == 3

            expected = [
                ((255, 0, 0), 120),
                ((0, 255, 0), 240),
                ((0, 0, 255), 360),
            ]
            for idx, (exp_rgb, exp_dur) in enumerate(expected):
                im.seek(idx)
                assert im.info.get("duration") == exp_dur, f"第 {idx} 幀延遲不符：{im.info}"
                px = im.convert("RGB").getpixel((12, 8))
                assert px == exp_rgb, f"第 {idx} 幀像素不符：預期 {exp_rgb}，實際 {px}"

        # 2. 驗證字幕 SRT -> VTT (+1.5s) / TXT 與 LRC -> SRT (-1.0s 下限夾 0)
        assert res["srtCount"] == 2
        assert res["outVtt"].startswith("WEBVTT")
        assert "00:00:02.500 --> 00:00:05.000" in res["outVtt"]
        assert res["outTxt"] == "第一句繁中字幕\n第二句字幕"
        assert "00:00:00,000 -->" in res["outSrtFromLrc"]
        assert "副歌開始" in res["outSrtFromLrc"]
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_stage19_zip_reader_cross_language_and_bomb_guard():
    """以 Python zipfile 建構標準 STORE + DEFLATE 壓縮檔（含繁中路徑、路徑穿越與高膨脹炸彈），交由 JS zip-reader.js 解析驗證！"""
    work_dir = _stage_ascii_js_dir()
    try:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("文件/繁中說明.txt", "輕匣本地解壓 STORED 成功".encode("utf-8"), compress_type=zipfile.ZIP_STORED)
            zf.writestr("nested/../../evil_path.txt", b"safe-basename-check", compress_type=zipfile.ZIP_STORED)
            # 10 MB 全零高壓縮比項目（壓縮後僅 ~10 KB，膨脹比 > 1000x）驗證前端自動標記 suspicious 攔截！
            zf.writestr("bomb_zeros.bin", b"\x00" * (10 * 1024 * 1024), compress_type=zipfile.ZIP_DEFLATED)
        zip_hex = zbuf.getvalue().hex()

        runner = work_dir / "_run_stage19.mjs"
        runner.write_text(
            f"""
if (typeof TextDecoder === "undefined") {{
  globalThis.TextDecoder = class {{
    decode(u8) {{
      let s = "";
      for (let i = 0; i < u8.length; i++) {{
        const b = u8[i];
        if (b < 0x80) s += String.fromCharCode(b);
        else if ((b & 0xe0) === 0xc0) s += String.fromCharCode(((b & 0x1f) << 6) | (u8[++i] & 0x3f));
        else if ((b & 0xf0) === 0xe0) s += String.fromCharCode(((b & 0x0f) << 12) | ((u8[++i] & 0x3f) << 6) | (u8[++i] & 0x3f));
      }}
      return s;
    }}
  }};
}}
function fromHex(hex) {{
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}}
const zr = await import("./zip-reader.js");
const raw = fromHex("{zip_hex}");
const info = zr.inspectZipArchive(raw);

const txtEntry = info.entries.find((e) => e.name.includes("繁中說明"));
const evilEntry = info.entries.find((e) => e.name.includes("evil_path"));
const bombEntry = info.entries.find((e) => e.name.includes("bomb_zeros"));

const extractedTxt = new TextDecoder().decode(await zr.extractZipEntryBytes(raw, txtEntry));
let bombBlocked = false;
try {{
  await zr.extractZipEntryBytes(raw, bombEntry);
}} catch (err) {{
  bombBlocked = String(err.message).includes("阻擋");
}}

print(JSON.stringify({{
  fileCount: info.fileCount,
  hasSuspicious: info.hasSuspicious,
  extractedTxt,
  evilSafeName: evilEntry.safeName,
  bombSuspicious: bombEntry.suspicious,
  bombBlocked,
}}));
""",
            encoding="utf-8",
        )
        out = _run_jsc_in_dir(work_dir, "_run_stage19.mjs", module=True)
        res = json.loads(out.strip().splitlines()[-1])

        assert res["fileCount"] == 3
        assert res["hasSuspicious"] is True
        assert res["extractedTxt"] == "輕匣本地解壓 STORED 成功"
        assert res["evilSafeName"] == "evil_path.txt"
        assert res["bombSuspicious"] is True
        assert res["bombBlocked"] is True
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_js_stage22_id_photo_4x6_sheet_layouts():
    """驗證臺灣 2 吋護照(8張)、2 吋半身(6張)、1 吋(10張) 與美簽(6張) 300 DPI 4×6 排版無越界零重疊。"""
    work_dir = _stage_ascii_js_dir()
    try:
        runner = work_dir / "_run_stage22.mjs"
        runner.write_text(
            """
const eng = await import("./local-engines.js");
const specs = ["tw_2inch_id", "tw_2inch_half", "tw_1inch", "us_visa"];
const out = {};
for (const k of specs) {
  out[k] = eng.computeIdPhotoSheetLayout(k, 300);
}
print(JSON.stringify(out));
""",
            encoding="utf-8",
        )
        raw = _run_jsc_in_dir(work_dir, "_run_stage22.mjs", module=True)
        res = json.loads(raw.strip().splitlines()[-1])

        assert res["tw_2inch_id"]["count"] == 8
        assert res["tw_2inch_half"]["count"] == 6
        assert res["tw_1inch"]["count"] == 10
        assert res["us_visa"]["count"] == 6

        for key, lay in res.items():
            assert lay["sheetW"] == 1800 and lay["sheetH"] == 1200
            tiles = lay["tiles"]
            for idx, t in enumerate(tiles):
                assert t["x"] >= 0 and t["y"] >= 0, f"{key} 越界: {t}"
                assert t["x"] + t["w"] <= lay["sheetW"], f"{key} 右緣越界: {t}"
                assert t["y"] + t["h"] <= lay["sheetH"], f"{key} 底緣越界: {t}"
                for other in tiles[idx + 1 :]:
                    overlap_x = t["x"] < other["x"] + other["w"] and other["x"] < t["x"] + t["w"]
                    overlap_y = t["y"] < other["y"] + other["h"] and other["y"] < t["y"] + t["h"]
                    assert not (overlap_x and overlap_y), f"{key} 照片重疊: {t} vs {other}"
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)





