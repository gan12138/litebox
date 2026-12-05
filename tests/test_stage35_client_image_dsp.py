"""Stage 35 16-bit 灰階 PNG 轉檔修復與瀏覽器端去白邊／掃描增強純 JS 像素演算法測試。"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from fastapi.testclient import TestClient
from PIL import Image

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage35_backend_16bit_png_not_blown_out_to_white():
    """驗證 16-bit 灰階 PNG（I;16 中灰 32768）轉為 JPG/WebP 後維持正確中灰 (~128)，不再截斷成全白 255。"""
    from app.main import app

    im16 = Image.new("I;16", (64, 64), 32768)
    buf = io.BytesIO()
    im16.save(buf, format="PNG")
    png16_bytes = buf.getvalue()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        res = client.post(
            "/api/jobs",
            files={"file": ("depth16.png", png16_bytes, "image/png")},
            data={"action": "convert", "target_format": "jpg", "preset": "high"},
        )
        assert res.status_code == 202, res.text
        jid = res.json()["job"]["id"]
        deadline = time.time() + 10.0
        while time.time() < deadline:
            jd = client.get(f"/api/jobs/{jid}").json()["job"]
            if jd["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd["status"] == "done", jd
        dl = client.get(f"/api/jobs/{jid}/download")
        assert dl.status_code == 200
        with Image.open(io.BytesIO(dl.content)) as out_im:
            r, g, b = out_im.convert("RGB").getpixel((32, 32))
            assert 118 <= r <= 138 and 118 <= g <= 138 and 118 <= b <= 138, f"16-bit 灰階異常：{(r, g, b)}"


def test_stage35_client_auto_trim_and_doc_scan_enhance_in_jsc():
    """於 JavaScriptCore 驗證純 JS 自動去白邊（含純色防呆）與文件掃描高對比增強演算法。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage35_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "local-engines.js", tdir / "local-engines.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import {
  computeAutoTrimBounds,
  enhanceDocumentScanRgba,
} from "./local-engines.js";

// 1. 100x100 白底中間畫一個 30x24 深藍方塊於 (35, 40)
const w = 100, h = 100;
const rgba = new Uint8ClampedArray(w * h * 4);
for (let i = 0; i < rgba.length; i += 4) {
  rgba[i] = 255; rgba[i + 1] = 255; rgba[i + 2] = 255; rgba[i + 3] = 255;
}
for (let y = 40; y < 64; y++) {
  for (let x = 35; x < 65; x++) {
    const idx = (y * w + x) * 4;
    rgba[idx] = 20; rgba[idx + 1] = 40; rgba[idx + 2] = 120;
  }
}
const b1 = computeAutoTrimBounds(rgba, w, h, 18);
if (!b1.trimmed) throw new Error("expected trimmed=true");
if (b1.x !== 33 || b1.y !== 38 || b1.w !== 34 || b1.h !== 28) {
  throw new Error("unexpected trim bounds: " + JSON.stringify(b1));
}

// 2. 純色白圖不可誤裁
const solid = new Uint8ClampedArray(w * h * 4).fill(255);
const b2 = computeAutoTrimBounds(solid, w, h, 18);
if (b2.trimmed) throw new Error("solid image should not be trimmed");

// 3. 低對比黃灰紙張掃描增強：淺紙底 (195,190,175) 與灰字 (105,105,105) → 拉伸成黑字配白底
const scan = new Uint8ClampedArray(40 * 40 * 4);
for (let p = 0; p < 1600; p++) {
  const i = p * 4;
  if (p < 200) {
    scan[i] = 105; scan[i + 1] = 105; scan[i + 2] = 105; scan[i + 3] = 255;
  } else {
    scan[i] = 195; scan[i + 1] = 190; scan[i + 2] = 175; scan[i + 3] = 255;
  }
}
enhanceDocumentScanRgba(scan, 40, 40);
const darkText = scan[0];
const lightPaper = scan[1000 * 4];
if (scan[0] !== scan[1] || scan[1] !== scan[2]) throw new Error("output must be grayscale");
if (darkText > 30 || lightPaper < 230) {
  throw new Error(`scan contrast insufficient: dark=${darkText}, light=${lightPaper}`);
}

print(JSON.stringify({ ok: true, trim: b1, darkText, lightPaper }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
