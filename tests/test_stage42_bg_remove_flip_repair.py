"""Stage 42 影片鏡像翻轉、PDF 無損修復清理、純 JS BFS 智慧去背與碼率／DPI 換算測試。"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

import fitz
from fastapi.testclient import TestClient

from app.converters import find_ffmpeg

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage42_video_flip_and_pdf_repair_clean(tmp_path: Path):
    from app.main import app

    ffmpeg = find_ffmpeg()
    assert ffmpeg
    src_mp4 = tmp_path / "selfie.mp4"
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=12",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(src_mp4),
        ],
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, proc.stderr

    doc = fitz.open()
    doc.new_page().insert_text((72, 90), "Repair Clean Intact Text")
    pdf_bytes = doc.tobytes()
    doc.close()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 影片左右鏡像翻轉
        r_vid = client.post(
            "/api/jobs",
            files={"file": ("selfie.mp4", src_mp4.read_bytes(), "video/mp4")},
            data={"action": "convert", "target_format": "mp4", "preset": "small", "video_flip": "hflip"},
        )
        assert r_vid.status_code == 202, r_vid.text
        jid_v = r_vid.json()["job"]["id"]
        deadline = time.time() + 20.0
        jv = None
        while time.time() < deadline:
            jv = client.get(f"/api/jobs/{jid_v}").json()["job"]
            if jv["status"] in ("done", "error"):
                break
            time.sleep(0.15)
        assert jv and jv["status"] == "done", jv
        assert "左右鏡像翻轉" in (jv.get("note") or "")
        assert jv["output_size"] > 1000

        # 2. PDF 無損修復與垃圾清理
        r_pdf = client.post(
            "/api/pdf-tools",
            files={"files": ("dirty.pdf", pdf_bytes, "application/pdf")},
            data={"tool": "repair_clean"},
        )
        assert r_pdf.status_code == 202, r_pdf.text
        jid_p = r_pdf.json()["job"]["id"]
        deadline = time.time() + 15.0
        jp = None
        while time.time() < deadline:
            jp = client.get(f"/api/jobs/{jid_p}").json()["job"]
            if jp["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jp and jp["status"] == "done", jp
        out_pdf = fitz.open(stream=client.get(f"/api/jobs/{jid_p}/download").content, filetype="pdf")
        try:
            assert "Repair Clean Intact Text" in out_pdf[0].get_text("text")
        finally:
            out_pdf.close()


def test_stage42_client_bfs_bg_remove_and_unit_calcs_in_jsc():
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage42_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "local-engines.js", tdir / "local-engines.js")
        shutil.copy2(STATIC_DIR / "text-tools.js", tdir / "text-tools.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import { removeBackgroundRgba } from "./local-engines.js";
import { computeVideoBitrateBudget, computePrintSize, convertStorageBytes } from "./text-tools.js";

// 建立 40x40 白底，中間畫一個封閉深藍空心框 (10..29)，內部 (14..25) 保持純白
function makeRingImage() {
  const w = 40, h = 40;
  const rgba = new Uint8ClampedArray(w * h * 4).fill(255);
  for (let y = 10; y < 30; y++) {
    for (let x = 10; x < 30; x++) {
      const isBorder = x < 14 || x >= 26 || y < 14 || y >= 26;
      if (isBorder) {
        const i = (y * w + x) * 4;
        rgba[i] = 20; rgba[i + 1] = 40; rgba[i + 2] = 160; rgba[i + 3] = 255;
      }
    }
  }
  return rgba;
}

// 1. 邊緣連通去背（floodFill: true）：外部變透明、藍框不透明、封閉內部白色完整受保護！
const imgFlood = makeRingImage();
const s1 = removeBackgroundRgba(imgFlood, 40, 40, { bgColor: [255, 255, 255], tolerance: 25, feather: 8, floodFill: true });
const outerAlpha = imgFlood[0 * 4 + 3];
const ringAlpha = imgFlood[(11 * 40 + 11) * 4 + 3];
const innerWhiteAlpha = imgFlood[(20 * 40 + 20) * 4 + 3];
if (outerAlpha !== 0) throw new Error("outer background should be transparent");
if (ringAlpha !== 255) throw new Error("blue ring should stay opaque");
if (innerWhiteAlpha !== 255) throw new Error("inner enclosed white should be protected by floodFill, got alpha=" + innerWhiteAlpha);

// 2. 全圖去背（floodFill: false）：連封閉內圈白色也變透明（適合印章／簽名）
const imgGlobal = makeRingImage();
removeBackgroundRgba(imgGlobal, 40, 40, { bgColor: [255, 255, 255], tolerance: 25, feather: 8, floodFill: false });
if (imgGlobal[(20 * 40 + 20) * 4 + 3] !== 0) throw new Error("global mode should clear inner white too");

// 3. 碼率、印刷 A4 DPI 與容量換算
const vb = computeVideoBitrateBudget(120, 25, 96);
if (vb.videoKbps < 1000 || vb.recommendedRes !== "720p") throw new Error("bitrate budget unexpected: " + JSON.stringify(vb));
const ps = computePrintSize(2480, 3508, 300);
if (Math.abs(ps.mmW - 210) > 1 || Math.abs(ps.mmH - 297) > 1) throw new Error("A4 DPI calc wrong: " + JSON.stringify(ps));
const st = convertStorageBytes(104857600);
if (st.mib !== 100) throw new Error("100 MiB conversion wrong: " + JSON.stringify(st));

print(JSON.stringify({ ok: true, cleared: s1.clearedPixels, videoKbps: vb.videoKbps, a4: [ps.mmW, ps.mmH] }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
