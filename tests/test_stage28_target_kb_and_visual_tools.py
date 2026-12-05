"""Stage 28 圖片指定體積上限壓縮（前後端雙引擎）與截圖美化框／多圖拼圖幾何驗證測試。"""
from __future__ import annotations

import io
import json
import random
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


def _make_noisy_photo_bytes(w: int = 900, h: int = 650) -> bytes:
    """建立高頻雜訊照片（自然壓縮率低，用來嚴格測試 target_kb 二分搜尋與自動微縮）。"""
    rng = random.Random(2026)
    raw = bytes(rng.getrandbits(8) for _ in range(w * h * 3))
    img = Image.frombytes("RGB", (w, h), raw)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_stage28_backend_target_kb_jpg_and_webp():
    """驗證後端 POST /api/jobs target_kb 可將高頻照片精準壓至指定 KB 以下。"""
    from app.main import app

    png_bytes = _make_noisy_photo_bytes(800, 600)
    assert len(png_bytes) > 400_000  # 原圖 > 400 KB

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        for fmt, target_kb in [("jpg", 60), ("webp", 50)]:
            res = client.post(
                "/api/jobs",
                files={"file": ("noisy_photo.png", png_bytes, "image/png")},
                data={"action": "convert", "target_format": fmt, "target_kb": str(target_kb)},
            )
            assert res.status_code == 202, res.text
            jid = res.json()["job"]["id"]

            deadline = time.time() + 15.0
            job_data = None
            while time.time() < deadline:
                job_data = client.get(f"/api/jobs/{jid}").json()["job"]
                if job_data["status"] in ("done", "error"):
                    break
                time.sleep(0.1)

            assert job_data and job_data["status"] == "done", f"{fmt} target_kb 失敗：{job_data}"
            assert job_data["output_size"] <= target_kb * 1024, (
                f"{fmt} 輸出 {job_data['output_size']} bytes 超過目標 {target_kb * 1024} bytes"
            )
            assert f"≤ {target_kb} KB" in (job_data.get("note") or "")

            dl = client.get(f"/api/jobs/{jid}/download")
            assert dl.status_code == 200
            with Image.open(io.BytesIO(dl.content)) as out_img:
                assert out_img.width >= 200 and out_img.height >= 150


def test_stage28_client_mockup_collage_and_target_kb_in_jsc():
    """於原生 JavaScriptCore 驗證截圖美化框、5 種拼圖網格零重疊，以及瀏覽器端 target_kb 二分壓縮收斂。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage28_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "local-engines.js", tdir / "local-engines.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import {
  computeMockupFrameLayout,
  computeCollageLayout,
  encodeCanvasToTargetKb,
} from "./local-engines.js";

// 1. 截圖美化框幾何驗證
const m1 = computeMockupFrameLayout(1920, 1080, { padding: 64, radius: 16, windowBar: true });
if (m1.imgW > 1800) throw new Error("imgW should clamp to maxContentDim");
if (m1.titleBarH < 28) throw new Error("titleBarH missing");
if (m1.canvasW !== m1.cardW + 128) throw new Error("canvasW padding mismatch");
if (m1.imgY !== m1.cardY + m1.titleBarH) throw new Error("imgY offset mismatch");
if (m1.imgX + m1.imgW > m1.canvasW || m1.imgY + m1.imgH > m1.canvasH) throw new Error("image exceeds canvas");

const m2 = computeMockupFrameLayout(640, 400, { padding: 32, radius: 8, windowBar: false });
if (m2.titleBarH !== 0) throw new Error("windowBar false should have 0 titleBarH");

// 2. 五種拼圖版型零重疊與邊界守衛
const layouts = ["2x1", "1x2", "2x2", "3x1", "1x3"];
const summary = {};
for (const key of layouts) {
  const lay = computeCollageLayout(key, { gap: 16, radius: 12 });
  if (lay.cells.length !== lay.cols * lay.rows) throw new Error(`cell count mismatch for ${key}`);
  for (let i = 0; i < lay.cells.length; i++) {
    const a = lay.cells[i];
    if (a.x < 0 || a.y < 0 || a.x + a.w > lay.canvasW || a.y + a.h > lay.canvasH) {
      throw new Error(`cell out of bounds in ${key}`);
    }
    for (let j = i + 1; j < lay.cells.length; j++) {
      const b = lay.cells[j];
      const overlap = a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
      if (overlap) throw new Error(`cells ${i} and ${j} overlap in ${key}`);
    }
  }
  summary[key] = lay.cells.length;
}

// 3. 模擬 Canvas 驗證瀏覽器端 encodeCanvasToTargetKb 二分收斂演算法
const mockCanvas = {
  width: 1200,
  height: 800,
  toBlob(cb, mime, q) {
    // 模擬典型 JPEG 檔案大小曲線：隨品質 q 與像素面積單調上升
    const bytes = Math.round(this.width * this.height * 0.42 * (q * q + 0.08));
    cb({ size: bytes, type: mime });
  },
};
const res = await encodeCanvasToTargetKb(mockCanvas, "image/jpeg", 150);
if (!res || !res.blob) throw new Error("encodeCanvasToTargetKb failed");
if (res.blob.size > 150 * 1024) throw new Error(`size ${res.blob.size} > 150KB`);

print(JSON.stringify({ ok: true, mockupW: m1.canvasW, layouts: summary, convergedBytes: res.blob.size, convergedQ: res.quality }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
        assert data["layouts"] == {"2x1": 2, "1x2": 2, "2x2": 4, "3x1": 3, "1x3": 3}
        assert data["convergedBytes"] <= 150 * 1024
