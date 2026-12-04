"""Stage 99 回歸測試：瀏覽器端影片空間變換（旋轉／鏡像／9:16 比例裁切）下放 3×3 分鏡與短片 GIF 零上傳引擎＋Safari 首幀防逾時。"""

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


def test_stage99_compute_video_spatial_plan_geometry_and_dual_bounds() -> None:
    js = r"""
import { computeVideoSpatialPlan } from "./local-engines.js";

const pRot916 = computeVideoSpatialPlan(1920, 1080, {
  rotateDeg: 90,
  flip: "hflip",
  aspect: "9:16",
  maxWidth: 400,
  maxHeight: 600,
});
const pSq = computeVideoSpatialPlan(1920, 1080, {
  aspect: "1:1",
  maxWidth: 400,
});
const pTall = computeVideoSpatialPlan(240, 2000, {
  maxWidth: 400,
  maxHeight: 600,
});
const pCrop916FromWide = computeVideoSpatialPlan(1920, 1080, {
  aspect: "9:16",
  maxWidth: 400,
  maxHeight: 600,
});

print(JSON.stringify({ pRot916, pSq, pTall, pCrop916FromWide }));
"""
    res = _run_jsc_module(js)
    r1 = res["pRot916"]
    assert r1["needsStage"] is True
    assert r1["stageW"] == 1080 and r1["stageH"] == 1920
    assert r1["outHeight"] == 600 and r1["outWidth"] == 338

    r2 = res["pSq"]
    assert r2["needsStage"] is False
    assert r2["crop"]["sx"] == 420 and r2["crop"]["sw"] == 1080 and r2["crop"]["sh"] == 1080
    assert r2["outWidth"] == 400 and r2["outHeight"] == 400

    r3 = res["pTall"]
    assert r3["outHeight"] == 600 and r3["outWidth"] <= 80

    r4 = res["pCrop916FromWide"]
    assert r4["crop"]["sw"] == 608 and r4["crop"]["sh"] == 1080
    assert r4["outHeight"] == 600 and r4["outWidth"] == 338


def test_stage99_spatial_offload_and_safari_seek_wired() -> None:
    le_js = (STATIC_DIR / "local-engines.js").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "async function _seekVideoSafe(" in le_js
    assert "releaseCanvas(stageCanvas)" in le_js
    assert 'if (item.action === "convert" && tgt === "jpg") {' in app_js
    assert 'if (item.action === "convert" && tgt === "gif" && item.file.size <= 40 * 1024 * 1024) {' in app_js
    assert "rotateDeg: Number(item.videoRotate || 0)" in app_js
