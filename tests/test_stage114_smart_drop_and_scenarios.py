"""Stage 114 回歸測試：全類型一鍵零 VPS 情境快捷預設與 18 種智慧拖放自動預填路由完整度驗證。"""

from __future__ import annotations

import json
import re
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


def test_stage114_smart_drop_routes_and_prefill_ids_match_real_toolbox_dom() -> None:
    """全部 18 種智慧拖放路由的工具 ID、自動預填輸入框 ID 與語言下拉 ID 皆須 100% 對應真實 toolbox.js DOM。"""
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    real_tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb_js))
    real_ids = set(re.findall(r'id="([a-zA-Z0-9_-]+)"', tb_js))

    exts = [
        "zip", "md", "markdown", "lbxenc", "srt", "vtt", "lrc",
        "json", "env", "yaml", "yml", "tsv", "sql", "xml", "css", "log", "ics", "vcf",
    ]
    js = f"""
import {{ resolveLocalDropRoute }} from "./text-tools.js";
const exts = {json.dumps(exts)};
const routes = Object.fromEntries(exts.map((e) => [e, resolveLocalDropRoute(e)]));
print(JSON.stringify({{ routes }}));
"""
    res = _run_jsc_module(js)
    routes = res["routes"]
    for ext, r in routes.items():
        assert r is not None, f"Missing route for .{ext}"
        assert r["tool"] in real_tabs, f".{ext} routes to unknown tab {r['tool']}"
        if r.get("fillId"):
            assert r["fillId"] in real_ids, f".{ext} fillId {r['fillId']} missing in toolbox.js"
        if r.get("presetSelectId"):
            assert r["presetSelectId"] in real_ids, f".{ext} presetSelectId {r['presetSelectId']} missing"

    assert routes["tsv"]["tool"] == "csv-pivot" and routes["tsv"]["fillId"] == "tb-piv-in"
    assert routes["sql"]["tool"] == "code-fmt" and routes["sql"]["presetSelectVal"] == "sql"
    assert routes["log"]["tool"] == "pii-mask" and routes["log"]["fillId"] == "tb-pii-in"


def test_stage114_quick_scenarios_cover_office_text_and_zero_vps_video() -> None:
    """驗證 DOCX/PPTX、TXT/CSV/HTML、影片本機 WebM 與 3×3 分鏡一鍵情境參數皆正確套用。"""
    js = r"""
import { getQuickScenarioPresets, applyQuickScenarioPreset } from "./text-tools.js";

const officeList = getQuickScenarioPresets("document", "pptx");
const textList = getQuickScenarioPresets("document", "html");
const videoList = getQuickScenarioPresets("video", "mp4");

const pptItem = { category: "document", normExt: "pptx", action: "convert", target: "pdf", preset: "high" };
const pptLbl = applyQuickScenarioPreset(pptItem, "doc-office-compress");

const htmlItem = { category: "document", normExt: "html", action: "convert", target: "pdf", preset: "high" };
const htmlLbl = applyQuickScenarioPreset(htmlItem, "doc-text-docx");

const vidItem = { category: "video", normExt: "mp4", action: "convert", target: "mp4", localVideoWebm: false, targetSizeMb: 0 };
const vidLbl = applyQuickScenarioPreset(vidItem, "vid-local-webm");

const sbItem = { category: "video", normExt: "mp4", action: "compress", target: "mp4", localVideoWebm: true };
const sbLbl = applyQuickScenarioPreset(sbItem, "vid-storyboard-jpg");

print(JSON.stringify({
  officeIds: officeList.map((x) => x.id),
  textIds: textList.map((x) => x.id),
  videoIds: videoList.map((x) => x.id),
  pptItem, pptLbl,
  htmlItem, htmlLbl,
  vidItem, vidLbl,
  sbItem, sbLbl,
}));
"""
    res = _run_jsc_module(js)
    assert "doc-office-compress" in res["officeIds"] and "doc-office-txt" in res["officeIds"]
    assert "doc-text-docx" in res["textIds"] and "doc-text-minify" in res["textIds"]
    assert "vid-local-webm" in res["videoIds"] and "vid-storyboard-jpg" in res["videoIds"]

    assert res["pptItem"]["action"] == "compress" and res["pptItem"]["target"] == "pptx"
    assert res["htmlItem"]["action"] == "convert" and res["htmlItem"]["target"] == "docx"
    assert res["vidItem"]["localVideoWebm"] is True and res["vidItem"]["target"] == "webm" and res["vidItem"]["targetSizeMb"] == 8
    assert res["sbItem"]["target"] == "jpg" and res["sbItem"]["localVideoWebm"] is False
