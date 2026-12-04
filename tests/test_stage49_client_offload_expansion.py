"""Stage 49: Zero-VPS client offload expansion (HTML/TXT/CSV, 3x3 video storyboard, video->WAV)."""

from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = pathlib.Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


@pytest.mark.skipif(not JSC.is_file(), reason="macOS JavaScriptCore (jsc) not available")
def test_jsc_html_to_txt_normalize_and_storyboard_timestamps():
    script = """
import {
  extractPlainTextFromHtml,
  normalizeTextDocument,
  computeStoryboardTimestamps,
} from "./static/local-engines.js";

const sampleHtml = `
<!doctype html>
<html>
<head><style>body { color: red; }</style><script>alert("xss")</script></head>
<body>
  <!-- hidden comment -->
  <h1>輕匣 &amp; LiteBox</h1>
  <p>第一段&#x4e2d;文&nbsp;測試 &lt;ok&gt;</p>
  <table><tr><td>A1</td><td>B1</td></tr></table>
</body>
</html>
`;

const plain = extractPlainTextFromHtml(sampleHtml);
const norm = normalizeTextDocument("  hello   \\r\\n\\r\\n\\r\\n\\r\\nworld\\t \\r\\n\\r\\n");
const stamps = computeStoryboardTimestamps(90, 9);
const shortStamps = computeStoryboardTimestamps(0, 9);

print(JSON.stringify({ plain, norm, stamps, shortStamps }));
"""
    proc = subprocess.run([str(JSC), "-m", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip())

    plain = data["plain"]
    assert "alert" not in plain
    assert "color: red" not in plain
    assert "hidden comment" not in plain
    assert "輕匣 & LiteBox" in plain
    assert "第一段中文 測試 <ok>" in plain
    assert "A1\tB1" in plain

    assert data["norm"] == "  hello\n\nworld\n"

    stamps = data["stamps"]
    assert len(stamps) == 9
    assert stamps == sorted(stamps)
    assert stamps[0] > 0 and stamps[-1] < 90
    assert data["shortStamps"] == [0] * 9


def test_app_js_wires_new_local_offload_routes():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "createVideoStoryboardLocally" in app_js
    assert "processTextDocumentLocally" in app_js
    assert 'if (item.category === "document")' in app_js
    assert 'item.action === "convert" && tgt === "jpg"' in app_js
    assert 'item.action === "convert" && tgt === "wav"' in app_js
