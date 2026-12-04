"""Stage 88 跨語言回歸測試：GIF89a 252–255 精細灰階命中（零綠偏色）、Pillow 實地解碼驗收、主題跨分頁同步與百寶箱 pagehide 記憶體回收。"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def _find_jsc() -> str:
    for candidate in (
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
        shutil.which("jsc") or "",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.skip("JavaScriptCore (jsc) 不可用")
    raise RuntimeError("unreachable")


def _run_jsc_module(js_code: str) -> dict:
    jsc = _find_jsc()
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".mjs",
        dir=STATIC_DIR,
        encoding="utf-8",
        delete=True,
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [jsc, "-m", Path(tmp.name).name],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(STATIC_DIR),
        )
        assert proc.returncode == 0, f"jsc 執行失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
        assert lines, f"jsc 無輸出:\nSTDERR:\n{proc.stderr}"
        return json.loads(lines[-1])


def test_gif_encoder_hits_extra_neutral_grays_and_decodes_cleanly_in_pillow() -> None:
    js = r"""
import { quantizeRgbaToGifIndices, encodeFramesToGifBytes } from "./gif-encoder.js";

// 4 個精準中性灰階像素 [48, 112, 176, 224]，關閉抖動時應精準命中索引 252, 253, 254, 255
const grayRow = new Uint8Array([
  48, 48, 48, 255,
  112, 112, 112, 255,
  176, 176, 176, 255,
  224, 224, 224, 255,
]);
const idx = Array.from(quantizeRgbaToGifIndices(grayRow, 4, 1, { dither: false }));

// 產生 2 幀 8x8 動畫 GIF（第 1 幀灰階 48，第 2 幀灰階 224）
const f1 = new Uint8Array(8 * 8 * 4);
const f2 = new Uint8Array(8 * 8 * 4);
for (let i = 0; i < 64; i++) {
  f1[i * 4] = 48; f1[i * 4 + 1] = 48; f1[i * 4 + 2] = 48; f1[i * 4 + 3] = 255;
  f2[i * 4] = 224; f2[i * 4 + 1] = 224; f2[i * 4 + 2] = 224; f2[i * 4 + 3] = 255;
}
const gifBytes = Array.from(encodeFramesToGifBytes([{ rgba: f1, delayMs: 120 }, { rgba: f2, delayMs: 150 }], {
  width: 8,
  height: 8,
  dither: false,
}));

// 驗證截斷影格會安全報錯
let shortErr = "";
try {
  quantizeRgbaToGifIndices(new Uint8Array(10), 8, 8);
} catch (e) {
  shortErr = String(e.message || e);
}

print(JSON.stringify({ idx, gifBytes, shortErr }));
"""
    res = _run_jsc_module(js)
    assert res["idx"] == [252, 253, 254, 255]
    assert "長度不足" in res["shortErr"]

    with Image.open(io.BytesIO(bytes(res["gifBytes"]))) as im:
        assert im.format == "GIF"
        assert im.size == (8, 8)
        assert getattr(im, "is_animated", False) is True
        assert getattr(im, "n_frames", 1) == 2

        im.seek(0)
        assert im.convert("RGB").getpixel((4, 4)) == (48, 48, 48)
        im.seek(1)
        assert im.convert("RGB").getpixel((4, 4)) == (224, 224, 224)


def test_toolbox_pagehide_revokes_previews_and_theme_syncs_across_tabs() -> None:
    tb_js = (STATIC_DIR / "toolbox.js").read_text(encoding="utf-8")
    assert 'window.addEventListener("pagehide"' in tb_js
    for var_name in (
        "audPreviewUrl",
        "vfUrl",
        "sqOutUrl",
        "sqOrigUrl",
        "svgPreviewUrl",
        "gifPreviewUrl",
        "micResultUrl",
        "amOutUrl",
        "srecUrl",
    ):
        assert var_name in tb_js.split('window.addEventListener("pagehide"')[1]

    theme_js = (STATIC_DIR / "theme.js").read_text(encoding="utf-8")
    assert 'window.addEventListener("storage"' in theme_js
