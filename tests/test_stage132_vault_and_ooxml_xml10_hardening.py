"""Stage 132: 檔案保險箱檔名／MIME 淨化、瀏覽器 OOXML Word XML 1.0 孤立代理字元防呆與 HTML 壓縮防碰撞驗證。"""

from __future__ import annotations

import io
import json
import subprocess
import zipfile
from pathlib import Path

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENGINES_JS = ROOT / "static" / "local-engines.js"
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
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_vault_unpack_sanitizes_traversal_bidi_filename_and_dangerous_mime():
    """解密保險箱封包時必須淨化路徑穿越與 BiDi RTLO 檔名、降級危險腳本 MIME，並攔截損毀 JSON。"""
    js = f"""
    import {{ packVaultPayload, unpackVaultPayload }} from "{LOCAL_ENGINES_JS}";
    const p1 = packVaultPayload("../../dir/invoice_\\u202egnp.exe", "text/html; charset=utf-8", new Uint8Array([1, 2, 3]));
    const u1 = unpackVaultPayload(p1);
    const p2 = packVaultPayload("report.pdf", "application/pdf", new Uint8Array([37, 80]));
    const u2 = unpackVaultPayload(p2);
    const p3 = packVaultPayload("logo.svg", "image/svg+xml", new Uint8Array([60]));
    const u3 = unpackVaultPayload(p3);

    // 損毀 JSON 中繼資料
    const badMeta = new Uint8Array([0, 0, 0, 5, 123, 98, 97, 100, 33, 99]);
    let badErr = "";
    try {{
      unpackVaultPayload(badMeta);
    }} catch (e) {{
      badErr = e.message;
    }}

    print(JSON.stringify({{
      u1: {{ filename: u1.filename, mimeType: u1.mimeType, len: u1.bytes.length }},
      u2: {{ filename: u2.filename, mimeType: u2.mimeType }},
      u3: {{ filename: u3.filename, mimeType: u3.mimeType }},
      badErr,
    }}));
    """
    res = _run_jsc_module(js)
    assert res["u1"]["filename"] == "invoice_gnp.exe"
    assert "\u202e" not in res["u1"]["filename"]
    assert ".." not in res["u1"]["filename"]
    assert res["u1"]["mimeType"] == "application/octet-stream"
    assert res["u1"]["len"] == 3

    assert res["u2"]["filename"] == "report.pdf"
    assert res["u2"]["mimeType"] == "application/pdf"
    assert res["u3"]["mimeType"] == "application/octet-stream"
    assert "格式損毀" in res["badErr"]


def test_browser_docx_strips_lone_surrogates_and_opens_cleanly_in_python_docx():
    """含孤立 UTF-16 代理碼位、0xFFFE/0xFFFF 與控制字元但混合合法 Emoji 的文字轉 .docx，須被 python-docx 無誤開啟。"""
    js = f"""
    import {{ buildDocxBytesFromText }} from "{LOCAL_ENGINES_JS}";
    const tricky = "輕匣測試 \\uD800壞高代理\\uDC00壞低代理\\uFFFE\\uFFFF\\x00\\x07 正常Emoji🚀 結尾";
    const bytes = buildDocxBytesFromText(tricky);
    print(JSON.stringify({{ bytes: Array.from(bytes) }}));
    """
    res = _run_jsc_module(js)
    raw = bytes(res["bytes"])

    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        assert zf.testzip() is None
    doc = Document(io.BytesIO(raw))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "輕匣測試" in full_text
    assert "正常Emoji🚀" in full_text
    assert "結尾" in full_text
    assert "\ufffe" not in full_text
    assert "\uffff" not in full_text


def test_minify_html_safe_immune_to_sentinel_collision():
    """HTML 原文若恰好包含內部佔位符字串，minifyHtmlSafe 必須自動避讓且保留 <pre> 空白。"""
    js = f"""
    import {{ minifyHtmlSafe }} from "{LOCAL_ENGINES_JS}";
    const html = "<div>  __LBX_PRE_SLOT__0__LBX_PRE_SLOT__  </div><!-- comment --><pre>  keep   spaces  </pre>";
    print(JSON.stringify({{ out: minifyHtmlSafe(html) }}));
    """
    res = _run_jsc_module(js)
    assert "__LBX_PRE_SLOT__0__LBX_PRE_SLOT__" in res["out"]
    assert "<pre>  keep   spaces  </pre>" in res["out"]
    assert "<!-- comment -->" not in res["out"]
