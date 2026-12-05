"""Stage 121: 照片轉 Word (OCR / AI / 本機嵌圖) 路由修正與 SVG 安全淨化永不回退原檔驗證。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENGINES_JS = ROOT / "static" / "local-engines.js"
APP_JS = ROOT / "static" / "app.js"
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


def test_should_run_image_to_docx_locally_routing_matrix():
    """一般照片轉 Word 選 OCR/LLM 必走伺服器；選 embed 或來源為 SVG 必走本地。"""
    js = f"""
    import {{ shouldRunImageToDocxLocally }} from "{LOCAL_ENGINES_JS}";
    const out = {{
      jpg_llm: shouldRunImageToDocxLocally({{ normExt: "jpg", pdfMode: "llm" }}),
      jpg_ocr: shouldRunImageToDocxLocally({{ normExt: "jpg", pdfMode: "ocr" }}),
      png_auto: shouldRunImageToDocxLocally({{ normExt: "png", pdfMode: "auto" }}),
      webp_empty: shouldRunImageToDocxLocally({{ normExt: "webp", pdfMode: "" }}),
      jpg_embed: shouldRunImageToDocxLocally({{ normExt: "jpg", pdfMode: "embed" }}),
      png_EMBED: shouldRunImageToDocxLocally({{ normExt: "png", pdfMode: " EMBED " }}),
      svg_llm: shouldRunImageToDocxLocally({{ normExt: "svg", pdfMode: "llm" }}),
      svg_ocr: shouldRunImageToDocxLocally({{ normExt: "svg", pdfMode: "ocr" }}),
      svg_embed: shouldRunImageToDocxLocally({{ normExt: "svg", pdfMode: "embed" }}),
      null_item: shouldRunImageToDocxLocally(null),
    }};
    print(JSON.stringify(out));
    """
    res = _run_jsc_module(js)
    assert res["jpg_llm"] is False
    assert res["jpg_ocr"] is False
    assert res["png_auto"] is False
    assert res["webp_empty"] is False
    assert res["jpg_embed"] is True
    assert res["png_EMBED"] is True
    assert res["svg_llm"] is True
    assert res["svg_ocr"] is True
    assert res["svg_embed"] is True
    assert res["null_item"] is False


def test_process_image_locally_defers_ocr_and_llm_docx_to_server():
    """processImageLocally 遇到照片轉 Word (ocr/llm) 必須立刻回傳 null 讓流程交給伺服器。"""
    js = f"""
    import {{ processImageLocally }} from "{LOCAL_ENGINES_JS}";
    async function main() {{
      const fakeFile = {{ size: 1024, text: async () => "" }};
      const rOcr = await processImageLocally(
        {{ action: "convert", normExt: "jpg", target: "docx", pdfMode: "ocr", name: "doc.jpg", file: fakeFile }},
        {{}}
      );
      const rLlm = await processImageLocally(
        {{ action: "convert", normExt: "png", target: "docx", pdfMode: "llm", name: "doc.png", file: fakeFile }},
        {{}}
      );
      print(JSON.stringify({{ rOcr, rLlm }}));
    }}
    main();
    """
    res = _run_jsc_module(js)
    assert res["rOcr"] is None
    assert res["rLlm"] is None


def test_svg_sanitizer_hardening_and_legitimate_preservation():
    """驗證 sanitizeSvgText 可防堵嵌套 script、斜線事件處理器、XXE DOCTYPE/ENTITY 與危險 href，同時不傷正常 SVG。"""
    js = f"""
    import {{ sanitizeSvgText, optimizeSvgText }} from "{LOCAL_ENGINES_JS}";
    const nestedScript = '<svg><scr<script></script>ipt>alert(1)</script><circle r="5"/></svg>';
    const slashEvent = '<svg/onload=alert(1)><rect/onclick="evil()" width="10" height="10"/></svg>';
    const xxeSvg = '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg><text>safe</text></svg>';
    const selfClosing = '<svg><script src="x.js"/><foreignObject/><iframe src="http://x"/><path d="M0 0 L5 5"/></svg>';
    const badHref = '<svg><a href="javascript:alert(1)" xlink:href="data:text/html,<script>1</script>">x</a><use href="data:image/svg+xml,foo"/></svg>';
    const goodSvg = '<svg viewBox="0 0 24 24"><defs><linearGradient id="g1"/></defs><a href="https://example.com/only=1"><path d="M0 0 L10 10" fill="url(#g1)"/></a><use xlink:href="#g1"/></svg>';
    print(JSON.stringify({{
      nested: sanitizeSvgText(nestedScript),
      slash: sanitizeSvgText(slashEvent),
      xxe: sanitizeSvgText(xxeSvg),
      selfClose: sanitizeSvgText(selfClosing),
      badHref: sanitizeSvgText(badHref),
      good: optimizeSvgText(goodSvg),
    }}));
    """
    res = _run_jsc_module(js)
    assert "<script" not in res["nested"].lower()
    assert "alert(1)" not in res["nested"]
    assert '<circle r="5"/>' in res["nested"]

    assert "onload" not in res["slash"].lower()
    assert "onclick" not in res["slash"].lower()
    assert 'width="10"' in res["slash"]

    assert "DOCTYPE" not in res["xxe"]
    assert "ENTITY" not in res["xxe"]
    assert "<text>safe</text>" in res["xxe"]

    assert "<script" not in res["selfClose"].lower()
    assert "<foreignobject" not in res["selfClose"].lower()
    assert "<iframe" not in res["selfClose"].lower()
    assert '<path d="M0 0 L5 5"/>' in res["selfClose"]

    assert "javascript:" not in res["badHref"].lower()
    assert "data:text/html" not in res["badHref"].lower()
    assert "data:image/svg+xml" not in res["badHref"].lower()

    assert 'href="https://example.com/only=1"' in res["good"]
    assert 'xlink:href="#g1"' in res["good"]
    assert 'd="M0 0 L10 10"' in res["good"]


def test_svg_compress_never_falls_back_to_unsanitized_raw_file():
    """即使模擬原檔尺寸標記小於輸出，SVG 壓縮也必須輸出淨化後內容，絕不可退回未淨化原檔。"""
    js = f"""
    globalThis.Blob = class MockBlob {{
      constructor(parts, opts) {{
        this._text = parts.map((p) => String(p)).join("");
        this.size = this._text.length;
        this.type = opts?.type || "";
      }}
      async text() {{ return this._text; }}
    }};
    globalThis.URL = {{ createObjectURL: () => "blob:mock-svg" }};
    import {{ processImageLocally }} from "{LOCAL_ENGINES_JS}";
    async function main() {{
      const rawMalicious = '<svg/onload=alert(1)><script>pwn()</script><rect width="12" height="12"/></svg>';
      const tinySizeFile = {{
        size: 1, // 故意小於淨化後長度，測試是否會錯誤回退原檔
        text: async () => rawMalicious,
      }};
      const res = await processImageLocally(
        {{ action: "compress", normExt: "svg", target: "svg", name: "icon.svg", file: tinySizeFile }},
        {{}}
      );
      const outText = await res.blob.text();
      print(JSON.stringify({{ outText, note: res.note, engine: res.engine_used }}));
    }}
    main();
    """
    res = _run_jsc_module(js)
    assert "<script" not in res["outText"].lower()
    assert "onload" not in res["outText"].lower()
    assert "pwn()" not in res["outText"]
    assert '<rect width="12" height="12"/>' in res["outText"]
    assert "安全淨化" in res["note"]


def test_app_js_wires_img_to_docx_modes_and_sandbox_svg():
    """靜態檢查 app.js 與 local-engines.js 確保路由守門員與三模式 UI 完整接線。"""
    app_src = APP_JS.read_text(encoding="utf-8")
    eng_src = LOCAL_ENGINES_JS.read_text(encoding="utf-8")

    assert "shouldRunImageToDocxLocally" in app_src
    assert 'if (tgt === "docx") return shouldRunImageToDocxLocally(item);' in app_src
    assert "forceLocalSvg" in app_src
    assert "forceLocalEmbedDocx" in app_src
    assert 'value="embed"' in app_src
    assert "本機直接嵌圖進 Word（0% VPS・免登入）" in app_src
    assert "minBlob.size < item.file.size ? minBlob : item.file" not in eng_src
