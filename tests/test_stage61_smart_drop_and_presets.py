"""Stage 61 智慧拖放導流、重複檔防呆與一鍵實戰情境預設測試。"""
from __future__ import annotations

import io
import json
import re
import subprocess
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc_module(js_snippet: str) -> dict:
    src = (STATIC / "text-tools.js").read_text(encoding="utf-8")
    # 轉成無 export 可在 JSC 直接執行的函式集合
    stripped = re.sub(r"^\s*export\s+", "", src, flags=re.MULTILINE)
    script = stripped + "\n" + js_snippet
    if not Path(JSC).is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    proc = subprocess.run([JSC, "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC error:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_smart_local_drop_routes_map_to_real_toolbox_tools():
    res = _run_jsc_module(
        r"""
        const cases = ["zip", ".MD", "markdown", "lbxenc", "srt", "vtt", "lrc", "json", "env", "yaml", "yml", "exe", "pdf"];
        const out = {};
        for (const ext of cases) {
          out[ext] = resolveLocalDropRoute(ext);
        }
        print(JSON.stringify(out));
        """
    )
    assert res["zip"]["tool"] == "zip-lab"
    assert res[".MD"]["tool"] == "md-viewer"
    assert res["markdown"]["tool"] == "md-viewer"
    assert res["lbxenc"]["tool"] == "file-vault"
    assert res["srt"]["tool"] == "subtitle"
    assert res["vtt"]["tool"] == "subtitle"
    assert res["lrc"]["tool"] == "subtitle"
    assert res["json"]["tool"] == "config-conv"
    assert res["env"]["tool"] == "config-conv"
    assert res["yaml"]["tool"] == "config-conv"
    assert res["yml"]["tool"] == "config-conv"
    assert res["exe"] is None
    assert res["pdf"] is None

    # 確保所有導流目標 tool ID 都真實存在於 toolbox.js 的分頁與面板中
    tb = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    tb_tabs = set(re.findall(r'data-tb="([a-z0-9-]+)"', tb))
    for ext, route in res.items():
        if route is not None:
            assert route["tool"] in tb_tabs, f"Route for {ext} points to missing toolbox tool {route['tool']}"


def test_quick_scenario_presets_apply_valid_parameters():
    res = _run_jsc_module(
        r"""
        const imgPresets = getQuickScenarioPresets("image", "png");
        const vidPresets = getQuickScenarioPresets("video", "mov");
        const audPresets = getQuickScenarioPresets("audio", "m4a");
        const pdfPresets = getQuickScenarioPresets("document", "pdf");
        const txtPresets = getQuickScenarioPresets("document", "txt");

        const imgItem = { category: "image", normExt: "png" };
        const imgLabel = applyQuickScenarioPreset(imgItem, "img-id-200kb");

        const vidMov = { category: "video", normExt: "mov" };
        applyQuickScenarioPreset(vidMov, "vid-line-10mb");

        const vidMp4 = { category: "video", normExt: "mp4" };
        applyQuickScenarioPreset(vidMp4, "vid-line-10mb");

        const vidReels = { category: "video", normExt: "mp4" };
        applyQuickScenarioPreset(vidReels, "vid-reels-916");

        const audItem = { category: "audio", normExt: "m4a", audioSpeed: 1.5, audioNormalize: true, trimStart: "00:05" };
        applyQuickScenarioPreset(audItem, "aud-wav-local");

        const pdfItem = { category: "document", normExt: "pdf" };
        applyQuickScenarioPreset(pdfItem, "doc-pdf-word");

        print(JSON.stringify({
          counts: {
            img: imgPresets.length,
            vid: vidPresets.length,
            aud: audPresets.length,
            pdf: pdfPresets.length,
            txt: txtPresets.length,
          },
          imgLabel,
          imgItem,
          vidMov,
          vidMp4,
          vidReels,
          audItem,
          pdfItem,
        }));
        """
    )
    # Stage 114 已為影片擴充 2 組本地零 VPS 情境（6 組）並新增純文字文件 3 組情境
    assert res["counts"]["img"] >= 4
    assert res["counts"]["vid"] >= 6
    assert res["counts"]["aud"] >= 3
    assert res["counts"]["pdf"] >= 3
    assert res["counts"]["txt"] >= 3
    assert res["imgLabel"] == "證件上傳 ≤200KB"
    assert res["imgItem"]["target"] == "jpg"
    assert res["imgItem"]["targetKb"] == 200
    assert res["imgItem"]["maxDim"] == 1600
    assert res["imgItem"]["stripExif"] is True

    # MOV 轉 LINE 10MB 應自動轉為相容性最高的 MP4；MP4 則走 compress
    assert res["vidMov"]["action"] == "convert"
    assert res["vidMov"]["target"] == "mp4"
    assert res["vidMov"]["targetSizeMb"] == 10
    assert res["vidMp4"]["action"] == "compress"
    assert res["vidMp4"]["target"] == "mp4"

    assert res["vidReels"]["videoAspect"] == "9:16"
    assert res["vidReels"]["maxHeight"] == 1080

    # 音訊免上傳轉 WAV 會鎖定 1x 速度並啟用本地 Web Audio 峰值正規化（0% VPS）
    assert res["audItem"]["target"] == "wav"
    assert res["audItem"]["audioNormalize"] is True
    assert res["audItem"]["audioSpeed"] == 1
    assert res["audItem"]["trimStart"] == ""

    assert res["pdfItem"]["target"] == "docx"
    assert res["pdfItem"]["pdfMode"] == "auto"


def test_backend_still_strictly_rejects_zip_and_md_with_400():
    """核心產品不變量：前端智慧導流不影響後端嚴格拒收 .zip 與 .md。"""
    from app import main as main_mod

    with TestClient(main_mod.app) as client:
        r_zip = client.post(
            "/api/jobs",
            files={"file": ("pack.zip", io.BytesIO(b"PK\x03\x04"), "application/zip")},
            data={"target_format": "pdf"},
        )
        assert r_zip.status_code == 400
        r_md = client.post(
            "/api/jobs",
            files={"file": ("readme.md", io.BytesIO(b"# hello"), "text/markdown")},
            data={"target_format": "pdf"},
        )
        assert r_md.status_code == 400
