"""Stage 131: Markdown 查詢參數網址修復、協定相對跳轉阻擋、NUL 防碰撞與離線匯出 HTML CSP 防護驗證。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEXT_TOOLS_JS = ROOT / "static" / "text-tools.js"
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


def test_markdown_url_ampersand_protocol_relative_nul_and_hr_fixes():
    js = f"""
    import {{ renderMarkdownSafeHtml }} from "{TEXT_TOOLS_JS}";
    print(JSON.stringify({{
      queryUrl: renderMarkdownSafeHtml("[搜尋](https://example.com/?a=1&b=2&c=3)"),
      relUrl: renderMarkdownSafeHtml("[文件](/docs?k=1&v=2)"),
      protoRel: renderMarkdownSafeHtml("[釣魚](//evil.com/steal)"),
      jsXss: renderMarkdownSafeHtml("[點我](javascript:alert(1))"),
      dataXss: renderMarkdownSafeHtml("[資料](data:text/html,<script>1</script>)"),
      nulAttack: renderMarkdownSafeHtml("prefix \\u0000CODE0\\u0000 `real`"),
      paraHr: renderMarkdownSafeHtml("第一段文字\\n---\\n第二段文字"),
    }}));
    """
    res = _run_jsc_module(js)

    # 查詢參數 & 僅跳脫一次（絕不可變 &amp;amp;）
    assert 'href="https://example.com/?a=1&amp;b=2&amp;c=3"' in res["queryUrl"]
    assert "&amp;amp;" not in res["queryUrl"]

    # 同站相對路徑允許，協定相對 //evil.com 必須阻擋
    assert 'href="/docs?k=1&amp;v=2"' in res["relUrl"]
    assert 'href="#"' in res["protoRel"]
    assert "evil.com" not in res["protoRel"]

    # javascript: / data: 必須阻擋
    assert 'href="#"' in res["jsXss"]
    assert "javascript:" not in res["jsXss"].lower()
    assert "data:text/html" not in res["dataXss"].lower()

    # NUL 佔位符碰撞不得把 <code>real</code> 複製到前面
    assert res["nulAttack"].count("<code>real</code>") == 1

    # 段落緊接 --- 必須正確切出 <hr />
    assert "<hr />" in res["paraHr"]
    assert "<p>第一段文字</p>" in res["paraHr"]
    assert "<p>第二段文字</p>" in res["paraHr"]


def test_exported_standalone_markdown_and_invoice_html_include_csp_and_escape_xss():
    js = f"""
    import {{ buildStandaloneMarkdownHtml, buildInvoiceHtml }} from "{TEXT_TOOLS_JS}";
    const mdHtml = buildStandaloneMarkdownHtml("# 標題\\n<script>alert(1)</script>", "測試<script>");
    const invHtml = buildInvoiceHtml({{
      docTitle: "報價單<script>x</script>",
      sellerName: "<b>公司</b>",
      items: [{{ name: "<img src=x onerror=alert(1)>", qty: 1, unit: "式", unitPrice: 1000 }}],
      notes: "匯款備註<script>bad()</script>",
    }});
    print(JSON.stringify({{ mdHtml, invHtml }}));
    """
    res = _run_jsc_module(js)
    inv_html = res["invHtml"]["html"] if isinstance(res["invHtml"], dict) else res["invHtml"]
    for html in (res["mdHtml"], inv_html):
        assert 'http-equiv="Content-Security-Policy"' in html
        assert "default-src 'none'" in html
        assert "<script>" not in html.lower()
        assert "<img " not in html.lower()
    assert "&lt;script&gt;" in res["mdHtml"]
    assert "&lt;img src=x onerror=alert(1)&gt;" in inv_html
