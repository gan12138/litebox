"""Stage 32 離線 Markdown 安全渲染（防 XSS）與 Favicon 全套元資料測試。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage32_markdown_xss_defense_and_favicon_meta_in_jsc():
    """驗證純 JS Markdown 引擎正確渲染結構元素並徹底攔截 <script> / onerror / javascript: XSS，以及 Favicon manifest 合法性。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage32_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "text-tools.js", tdir / "text-tools.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import {
  renderMarkdownSafeHtml,
  buildStandaloneMarkdownHtml,
  buildFaviconKitMeta,
} from "./text-tools.js";

const md = [
  "# 測試標題 **粗體** 與 `code`",
  "",
  "> 引用內容 <script>alert(1)</script>",
  "",
  "- 項目一 [安全連結](https://example.com/a)",
  "- 項目二 [惡意連結](javascript:alert(1))",
  "- 圖片注入 <img src=x onerror=alert(2)>",
  "",
  "| 名稱 | 數值 |",
  "| --- | --- |",
  "| 輕匣 | 100 |",
  "",
  "```js",
  "const x = '<script>raw</script>';",
  "```",
].join("\\n");

const html = renderMarkdownSafeHtml(md);
if (!html.includes("<h1>測試標題 <strong>粗體</strong> 與 <code>code</code></h1>")) {
  throw new Error("heading render failed: " + html);
}
if (!html.includes("<table>") || !html.includes("<td>輕匣</td>")) {
  throw new Error("table render failed");
}
if (/<script\\b/i.test(html) || /<img\\b/i.test(html) || /javascript:/i.test(html)) {
  throw new Error("XSS payload leaked into rendered HTML: " + html);
}
if (!html.includes("&lt;img src=x onerror=alert(2)&gt;")) {
  throw new Error("raw img tag was not escaped to inert text");
}
if (!html.includes('<a href="#" target="_blank" rel="noopener noreferrer">惡意連結</a></li>')) {
  throw new Error("javascript: link with parens not cleanly neutralized: " + html);
}
if (!html.includes('href="https://example.com/a"')) {
  throw new Error("safe https link missing");
}

const fullDoc = buildStandaloneMarkdownHtml(md, "<script>t</script>");
if (!fullDoc.startsWith("<!DOCTYPE html>") || fullDoc.includes("<title><script>")) {
  throw new Error("standalone doc title not escaped");
}

const fav = buildFaviconKitMeta("輕匣測試", "#2563EB");
const manifest = JSON.parse(fav.manifestJson);
if (manifest.name !== "輕匣測試" || manifest.icons.length !== 2 || manifest.theme_color !== "#2563EB") {
  throw new Error("favicon manifest invalid");
}
if (!fav.headHtml.includes("apple-touch-icon.png") || !fav.headHtml.includes("favicon.ico")) {
  throw new Error("favicon head snippet incomplete");
}

print(JSON.stringify({ ok: true, htmlLen: html.length, icons: manifest.icons.length }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True


def test_stage32_backend_still_rejects_md_and_zip_uploads():
    """核心不變量守衛：即使本地百寶箱支援離線 Markdown 與 ZIP，後端 POST /api/jobs 仍須嚴格回傳 400。"""
    from app.main import app

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        r_md = client.post(
            "/api/jobs",
            files={"file": ("readme.md", b"# Hello", "text/markdown")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_md.status_code == 400
        r_zip = client.post(
            "/api/jobs",
            files={"file": ("archive.zip", b"PK\x03\x04dummy", "application/zip")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r_zip.status_code == 400
