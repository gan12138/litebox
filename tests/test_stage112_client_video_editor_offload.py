"""Stage 112 回歸測試：純瀏覽器零 VPS 算力短片 WebM 壓縮與編修計畫（剪輯長片、旋轉裁切偶數對齊、倍速、目標 MB 碼率與資源釋放守衛）。"""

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


def test_stage112_local_video_encode_plan_trim_spatial_speed_and_target_mb() -> None:
    """驗證從 5 分鐘長片擷取 20 秒片段、2× 倍速、90° 旋轉 + 9:16 裁切偶數對齊與 Discord 8MB 碼率精算。"""
    js = r"""
import { computeLocalVideoEncodePlan } from "./local-engines.js";

// 5 分鐘 1920x1080 影片，只剪 120s~140s（20s）並 2x 加速（輸出 10s）、90° 旋轉 + 9:16 裁切 + 目標 8MB
const clipPlan = computeLocalVideoEncodePlan(1920, 1080, 300, {
  startSec: 120,
  endSec: 140,
  speed: 2.0,
  rotateDeg: 90,
  flip: "hflip",
  aspect: "9:16",
  maxHeight: 720,
  fps: 30,
  mute: false,
  targetSizeMb: 2.0,
});

// 未剪輯的 120 秒長片應友善拒收
let longErr = "";
try {
  computeLocalVideoEncodePlan(1280, 720, 120, { speed: 1.0 });
} catch (e) {
  longErr = e.message;
}

// 靜音 + 超低目標大小應安全下限夾限（180 kbps）
const tinyPlan = computeLocalVideoEncodePlan(1281, 721, 30, {
  mute: true,
  targetSizeMb: 0.1,
  fps: 60,
});

print(JSON.stringify({ clipPlan, longErr, tinyPlan }));
"""
    res = _run_jsc_module(js)
    p = res["clipPlan"]
    assert p["startSec"] == 120 and p["endSec"] == 140
    assert p["clipDur"] == 20 and p["speed"] == 2 and p["outDur"] == 10
    assert p["width"] % 2 == 0 and p["height"] % 2 == 0
    assert p["height"] <= 720 and p["width"] < p["height"]  # 9:16 直式
    assert p["fps"] == 30
    assert p["audioBitsPerSecond"] == 96_000
    # 2 MB * 8 * 1024 * 1024 * 0.88 / 10s - 96000 ≈ 1,380,395 bps
    assert 1_300_000 <= p["videoBitsPerSecond"] <= 1_450_000

    assert "60 秒" in res["longErr"]

    t = res["tinyPlan"]
    assert t["width"] % 2 == 0 and t["height"] % 2 == 0
    assert t["fps"] == 30  # clamped to <= 30
    assert t["audioBitsPerSecond"] == 0
    assert t["videoBitsPerSecond"] == 180_000


def test_stage112_local_video_compressor_cleanup_guards_and_app_wiring() -> None:
    """靜態守衛：確認 compressVideoLocallyWebm 具備完整 Canvas/MediaStream/AudioContext 釋放與逾時保護。"""
    eng_js = (STATIC_DIR / "local-engines.js").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    block = eng_js.split("export async function compressVideoLocallyWebm", 1)[1].split("export function pixelateRgbaRect", 1)[0]
    assert "releaseCanvas(canvas)" in block
    assert "releaseCanvas(stageCanvas)" in block
    assert "getTracks().forEach" in block
    assert "cancelAnimationFrame" in block
    assert "createMediaStreamDestination" in block
    assert "guardTimer" in block

    assert "targetSizeMb: Number(item.targetSizeMb || 0)" in app_js
    assert "rotateDeg: Number(item.videoRotate || 0)" in app_js
    assert "res.hasAudio" in app_js
