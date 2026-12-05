"""Stage 126: .ZIP / .LBXENC 二進位拖放直達自動載入與待處理區零 VPS 分流摘要驗證。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parent.parent
TEXT_TOOLS_JS = ROOT / "static" / "text-tools.js"
TOOLBOX_JS = ROOT / "static" / "toolbox.js"
APP_JS = ROOT / "static" / "app.js"
INDEX_HTML = ROOT / "static" / "index.html"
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


def test_summarize_staging_split_all_modes():
    """驗證 summarizeStagingSplit 在空佇列、全本地、混合分流與純伺服器四種情境皆精確計算並產出清晰繁中文案。"""
    js = f"""
    import {{ summarizeStagingSplit }} from "{TEXT_TOOLS_JS}";
    print(JSON.stringify({{
      empty: summarizeStagingSplit([]),
      allLocal: summarizeStagingSplit([{{ isLocal: true, size: 1024 }}, {{ isLocal: true, size: 2048 }}]),
      mixed: summarizeStagingSplit([{{ isLocal: true, size: 500 }}, {{ isLocal: false, size: 9000 }}, {{ isLocal: true, size: 700 }}]),
      allServer: summarizeStagingSplit([{{ isLocal: false, size: 4000 }}]),
    }}));
    """
    res = _run_jsc_module(js)
    assert res["empty"]["total"] == 0
    assert res["empty"]["allLocal"] is False
    assert res["empty"]["text"] == ""

    assert res["allLocal"]["localCount"] == 2
    assert res["allLocal"]["serverCount"] == 0
    assert res["allLocal"]["localBytes"] == 3072
    assert res["allLocal"]["allLocal"] is True
    assert "0% VPS" in res["allLocal"]["text"]
    assert "本機零上傳處理" in res["allLocal"]["startLabel"]

    assert res["mixed"]["localCount"] == 2
    assert res["mixed"]["serverCount"] == 1
    assert res["mixed"]["localBytes"] == 1200
    assert res["mixed"]["serverBytes"] == 9000
    assert res["mixed"]["allLocal"] is False
    assert "2 檔本機零上傳" in res["mixed"]["text"]
    assert "1 檔走伺服器佇列" in res["mixed"]["text"]

    assert res["allServer"]["localCount"] == 0
    assert res["allServer"]["serverCount"] == 1
    assert res["allServer"]["allLocal"] is False
    assert "伺服器單工佇列" in res["allServer"]["text"]


def test_binary_drop_routes_exist_and_target_ids_match_toolbox_dom():
    """確認 zip / lbxenc 拖放路由具備 fileInputId，且所有路由 DOM ID 皆存在於 toolbox.js。"""
    js = f"""
    import {{ resolveLocalDropRoute }} from "{TEXT_TOOLS_JS}";
    print(JSON.stringify({{
      zip: resolveLocalDropRoute(".ZIP"),
      lbxenc: resolveLocalDropRoute("lbxenc"),
      md: resolveLocalDropRoute("md"),
      json: resolveLocalDropRoute("json"),
    }}));
    """
    res = _run_jsc_module(js)
    tb_src = TOOLBOX_JS.read_text(encoding="utf-8")
    app_src = APP_JS.read_text(encoding="utf-8")
    html_src = INDEX_HTML.read_text(encoding="utf-8")

    assert res["zip"]["tool"] == "zip-lab"
    assert res["zip"]["fileInputId"] == "tb-zr-input"
    assert res["lbxenc"]["tool"] == "file-vault"
    assert res["lbxenc"]["fileInputId"] == "tb-vault-input"

    assert 'id="tb-zr-input"' in tb_src
    assert 'id="tb-vault-input"' in tb_src
    assert 'addEventListener("litebox:drop-file"' in tb_src
    assert "zrBuffer = null;" in tb_src
    assert "litebox:drop-file" in app_src
    assert "summarizeStagingSplit" in app_src
    assert 'id="staging-split-pill"' in html_src


def test_backend_still_strictly_rejects_zip_and_md_uploads_with_400():
    """安全不變量：前端雖支援本地拖放直達 .zip/.md 百寶箱，後端 POST /api/jobs 仍必須永遠以 HTTP 400 拒收。"""
    with TestClient(app) as client:
        for fname, content in [("archive.zip", b"PK\x03\x04fake"), ("readme.md", b"# hello")]:
            r = client.post(
                "/api/jobs",
                files={"file": (fname, content, "application/octet-stream")},
                data={"action": "convert", "target_format": "pdf"},
            )
            assert r.status_code == 400, f"Expected 400 for {fname}, got {r.status_code}: {r.text}"
