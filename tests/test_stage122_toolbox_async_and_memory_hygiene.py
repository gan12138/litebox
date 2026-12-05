"""Stage 122: 全站非同步 await 守門、ZIP 打包器多格式相容、圖片渲染參數正規化與記憶體回收驗證。"""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
LOCAL_ENGINES_JS = STATIC_DIR / "local-engines.js"
TOOLBOX_JS = STATIC_DIR / "toolbox.js"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc_module(js_code: str) -> dict:
    if not Path(JSC).exists():
        pytest.skip("JavaScriptCore jsc not available")
    proc = subprocess.run(
        [JSC, "-m", "-e", js_code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"jsc failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def test_zero_unawaited_exported_async_calls_across_all_static_js():
    """永久守門：全站 static/*.js 呼叫任何 export async function 時，絕不可遺漏 await／return／.then。"""
    async_fns: set[str] = set()
    for p in sorted(STATIC_DIR.glob("*.js")):
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"export\s+async\s+function\s+([A-Za-z0-9_]+)\s*\(", src):
            async_fns.add(m.group(1))
    assert "buildZipStoredBlob" in async_fns
    assert "renderImageToCanvas" in async_fns

    offenders: list[str] = []
    for p in sorted(STATIC_DIR.glob("*.js")):
        for lineno, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            stripped = ln.strip()
            if (
                stripped.startswith("//")
                or stripped.startswith("*")
                or stripped.startswith("export ")
                or stripped.startswith("import ")
            ):
                continue
            for fn in async_fns:
                if re.search(rf"\b{fn}\s*\(", ln):
                    if not re.search(
                        rf"(?:\bawait\s+(?:[A-Za-z0-9_]+\.)?{fn}\b|\breturn\s+(?:[A-Za-z0-9_]+\.)?{fn}\b|=>\s*(?:[A-Za-z0-9_]+\.)?{fn}\b|{fn}\s*\([^)]*\)\s*\.then\b)",
                        ln,
                    ):
                        offenders.append(f"{p.name}:{lineno}: {stripped}")
    assert not offenders, "發現未 await 的非同步函式呼叫：\n" + "\n".join(offenders)


def test_build_zip_stored_blob_accepts_bytes_data_blob_and_validates_in_python():
    """buildZipStoredBlob 同時相容 bytes / data / blob 欄位，並通過 Python zipfile 完整 CRC 與 UTF-8 驗算。"""
    js = f"""
    function asciiBytes(str) {{
      const u = new Uint8Array(str.length);
      for (let i = 0; i < str.length; i++) u[i] = str.charCodeAt(i) & 0xff;
      return u;
    }}
    globalThis.Blob = class MockBlob {{
      constructor(parts, opts) {{
        const chunks = parts.map((p) => (p instanceof Uint8Array ? p : asciiBytes(String(p))));
        let total = 0;
        for (const c of chunks) total += c.length;
        this._bytes = new Uint8Array(total);
        let off = 0;
        for (const c of chunks) {{ this._bytes.set(c, off); off += c.length; }}
        this.size = total;
        this.type = opts?.type || "";
      }}
      async arrayBuffer() {{ return this._bytes.buffer.slice(0); }}
    }};
    import {{ buildZipStoredBlob }} from "{LOCAL_ENGINES_JS}";
    async function main() {{
      const zipBlob = await buildZipStoredBlob([
        {{ name: "報表.txt", bytes: asciiBytes("hello bytes") }},
        {{ name: "切圖_01.txt", data: asciiBytes("hello data") }},
        {{ name: "切圖_01.txt", blob: new Blob(["duplicate name"]) }},
      ]);
      const zipBytes = new Uint8Array(await zipBlob.arrayBuffer());
      let errMsg = "";
      try {{
        await buildZipStoredBlob([{{ name: "bad.bin" }}]);
      }} catch (e) {{
        errMsg = e.message;
      }}
      print(JSON.stringify({{ bytes: Array.from(zipBytes), type: zipBlob.type, errMsg }}));
    }}
    main().catch((e) => {{ print("ERR:" + (e?.stack || e)); }});
    """
    res = _run_jsc_module(js)
    assert res["type"] == "application/zip"
    assert "缺少有效位元組內容" in res["errMsg"]

    raw_zip = bytes(res["bytes"])
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        assert zf.testzip() is None
        names = zf.namelist()
        assert len(names) == 3
        assert "報表.txt" in names
        assert "切圖_01.txt" in names
        assert "切圖_01 (2).txt" in names
        assert zf.read("報表.txt").decode("utf-8") == "hello bytes"
        assert zf.read("切圖_01.txt").decode("utf-8") == "hello data"
        assert zf.read("切圖_01 (2).txt").decode("utf-8") == "duplicate name"


def test_normalize_render_canvas_options_aliases():
    """normalizeRenderCanvasOptions 正確相容 maxDimension、fillBackground、fillBg 與浮水印別名。"""
    js = f"""
    import {{ normalizeRenderCanvasOptions }} from "{LOCAL_ENGINES_JS}";
    print(JSON.stringify({{
      legacyMax: normalizeRenderCanvasOptions({{ maxDimension: 1280 }}),
      preferMaxDim: normalizeRenderCanvasOptions({{ maxDim: 800, maxDimension: 1600 }}),
      fillWhite: normalizeRenderCanvasOptions({{ fillWhite: true }}),
      fillBg: normalizeRenderCanvasOptions({{ fillBg: "#fafafa" }}),
      fillBackground: normalizeRenderCanvasOptions({{ fillBackground: "#ffffff" }}),
      wmAliases: normalizeRenderCanvasOptions({{ watermarkTiled: false, watermarkOpacity: 0.35, watermarkColor: "#111" }}),
      wmOverride: normalizeRenderCanvasOptions({{ watermarkTiled: false, watermarkOpts: {{ tiled: true, opacity: 0.5 }} }}),
    }}));
    """
    res = _run_jsc_module(js)
    assert res["legacyMax"]["maxDim"] == 1280
    assert res["legacyMax"]["fillColor"] is None
    assert res["preferMaxDim"]["maxDim"] == 800
    assert res["fillWhite"]["fillColor"] == "#FFFFFF"
    assert res["fillBg"]["fillColor"] == "#fafafa"
    assert res["fillBackground"]["fillColor"] == "#ffffff"
    assert res["wmAliases"]["watermarkOpts"] == {"tiled": False, "opacity": 0.35, "color": "#111"}
    assert res["wmOverride"]["watermarkOpts"] == {"tiled": True, "opacity": 0.5}


def test_toolbox_and_local_engines_timer_and_canvas_lifecycle_hygiene():
    """靜態驗證 toolbox.js 與 local-engines.js 的計時器、離屏 Canvas 與 pagehide 回收閉環。"""
    tb_src = TOOLBOX_JS.read_text(encoding="utf-8")
    eng_src = LOCAL_ENGINES_JS.read_text(encoding="utf-8")

    # 1. setInterval 與 clearInterval 數量嚴格對齊，杜絕背景孤兒計時器
    set_count = len(re.findall(r"\bsetInterval\s*\(", tb_src))
    clear_count = len(re.findall(r"\bclearInterval\s*\(", tb_src))
    assert set_count == clear_count == 3

    # 2. 不再殘留已廢棄的 maxDimension 鍵名
    assert "maxDimension:" not in tb_src

    # 3. pagehide 完整回收計時器、錄音/錄屏串流、所有 ImageBitmap 與暫存 Canvas
    pagehide_block = tb_src[tb_src.rfind('addEventListener("pagehide"') :]
    for token in [
        "clearInterval(totpTimerId)",
        "stopMicStream()",
        "stopScreenRecordingCleanup()",
        "mockupBitmap",
        "psBitmap",
        "bfBmp",
        "collageEntries",
        "msBaseCanvas",
        "cgBaseCanvas",
        "idImg",
        "favSourceCanvas",
        "bgSrcCanvas",
    ]:
        assert token in pagehide_block, f"pagehide 缺少回收：{token}"

    # 4. captureVideoFrameLocally 確保成功與錯誤路徑皆釋放高解析擷取畫布
    cap_start = eng_src.index("export function captureVideoFrameLocally")
    cap_end = eng_src.index("export function computeLocalVideoEncodePlan")
    cap_body = eng_src[cap_start:cap_end]
    assert cap_body.count("releaseCanvas(") >= 2
