"""Stage 108 回歸測試：全站 100 項工具直達深層連結、PDF 40 工具即時搜尋、動態分類計數與鍵盤無障礙導覽。"""

from __future__ import annotations

import json
import subprocess
import tempfile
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


def test_stage108_deep_link_parse_and_build_with_injection_guard() -> None:
    """驗證深層連結別名正規化（pdf/local）、防選擇器注入過濾與標準直達 URL 組裝。"""
    js = r"""
import { parseDeepLinkTarget, buildToolDeepLinkUrl } from "./text-tools.js";

const p1 = parseDeepLinkTarget("?tab=toolbox&tool=csv-pivot");
const p2 = parseDeepLinkTarget("?tab=pdf&tool=contact_sheet");
const p3 = parseDeepLinkTarget("?tab=local&tool=id-hmac");
const pXss = parseDeepLinkTarget('?tab=toolbox&tool="]><script>alert(1)</script>');
const pUnknown = parseDeepLinkTarget("?tab=admin&tool=merge");

const u1 = buildToolDeepLinkUrl("https://litebox.example.com/", "/", "toolbox", "csv-pivot");
const u2 = buildToolDeepLinkUrl("https://litebox.example.com", "/", "pdf", "extract_tables_csv");
const u3 = buildToolDeepLinkUrl("https://litebox.example.com", "/", "toolbox", "bad[slug]");

print(JSON.stringify({ p1, p2, p3, pXss, pUnknown, u1, u2, u3 }));
"""
    res = _run_jsc_module(js)
    assert res["p1"] == {"tab": "toolbox", "tool": "csv-pivot"}
    assert res["p2"] == {"tab": "pdf-tools", "tool": "contact_sheet"}
    assert res["p3"] == {"tab": "toolbox", "tool": "id-hmac"}
    assert res["pXss"] == {"tab": "toolbox", "tool": None}
    assert res["pUnknown"] == {"tab": None, "tool": "merge"}

    assert res["u1"] == "https://litebox.example.com/?tab=toolbox&tool=csv-pivot"
    assert res["u2"] == "https://litebox.example.com/?tab=pdf-tools&tool=extract_tables_csv"
    assert res["u3"] == "https://litebox.example.com/?tab=toolbox"


def test_stage108_pdf_search_empty_state_deeplink_and_keyboard_a11y_wired() -> None:
    """驗證 PDF 40 工具搜尋列、空狀態重置、直達連結與本地百寶箱鍵盤導覽皆完整接線。"""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")

    for dom_id in ("pdf-tool-search", "pdf-search-empty", "pdf-search-reset", "pdf-copy-deeplink"):
        assert f'id="{dom_id}"' in html

    assert "applyPdfToolFilter" in app_js
    assert "parseDeepLinkTarget" in app_js
    assert "buildToolDeepLinkUrl" in app_js
    assert '"ArrowRight"' in app_js and '"ArrowLeft"' in app_js

    for tb_id in ("tb-search-empty", "tb-search-reset", "tb-copy-deeplink"):
        assert f'id="{tb_id}"' in tb_js
    assert "tbCatCounts" in tb_js
    assert '"ArrowRight"' in tb_js and '"ArrowLeft"' in tb_js
