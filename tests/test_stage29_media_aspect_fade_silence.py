"""Stage 29 影片社群比例裁切、音訊淡入淡出／增益與瀏覽器端去前後靜音驗證測試。"""
from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app.converters import find_ffmpeg
from app.converters.video_conv import probe_video_info

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _make_sample_video_mp4(dest: Path) -> None:
    ffmpeg = find_ffmpeg()
    assert ffmpeg, "測試環境需具備 FFmpeg"
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=1.5:size=640x360:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(dest),
        ],
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, proc.stderr


def _make_sample_wav(dest: Path, seconds: float = 4.0, sr: int = 16000) -> None:
    n = int(seconds * sr)
    with wave.open(str(dest), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            val = int(12000 * math.sin(2 * math.pi * 440.0 * i / sr))
            frames += struct.pack("<h", val)
        wf.writeframes(bytes(frames))


def test_stage29_video_aspect_crop_9_16_and_1_1(tmp_path: Path):
    """實測橫向 640×360 影片自動置中裁切為 9:16 直式短影音與 1:1 方形影片。"""
    from app.main import app

    src_mp4 = tmp_path / "landscape.mp4"
    _make_sample_video_mp4(src_mp4)
    video_bytes = src_mp4.read_bytes()
    ffmpeg = find_ffmpeg()
    assert ffmpeg

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        for aspect, check_fn in [
            ("9:16", lambda w, h: w < h and abs((w / h) - (9 / 16)) < 0.04),
            ("1:1", lambda w, h: w == h and w >= 180),
        ]:
            res = client.post(
                "/api/jobs",
                files={"file": ("clip.mp4", video_bytes, "video/mp4")},
                data={"action": "convert", "target_format": "mp4", "preset": "small", "video_aspect": aspect},
            )
            assert res.status_code == 202, res.text
            jid = res.json()["job"]["id"]

            deadline = time.time() + 25.0
            jd = None
            while time.time() < deadline:
                jd = client.get(f"/api/jobs/{jid}").json()["job"]
                if jd["status"] in ("done", "error"):
                    break
                time.sleep(0.15)

            assert jd and jd["status"] == "done", f"video_aspect={aspect} 失敗：{jd}"
            assert f"置中裁切 {aspect}" in (jd.get("note") or "")
            dl = client.get(f"/api/jobs/{jid}/download")
            assert dl.status_code == 200
            out_file = tmp_path / f"out_{aspect.replace(':', '_')}.mp4"
            out_file.write_bytes(dl.content)
            info = probe_video_info(ffmpeg, out_file)
            assert info.has_video and check_fn(info.width, info.height), (
                f"裁切 {aspect} 後解析度異常：{info.width}x{info.height}"
            )


def test_stage29_audio_fade_and_gain_db(tmp_path: Path):
    """實測音訊前後淡入淡出（audio_fade）與音量增益（audio_gain_db）完整管線。"""
    from app.main import app

    wav_path = tmp_path / "tone.wav"
    _make_sample_wav(wav_path, seconds=4.0)

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200
        res = client.post(
            "/api/jobs",
            files={"file": ("tone.wav", wav_path.read_bytes(), "audio/wav")},
            data={
                "action": "convert",
                "target_format": "mp3",
                "preset": "balanced",
                "audio_fade": "1",
                "audio_gain_db": "-6",
            },
        )
        assert res.status_code == 202, res.text
        jid = res.json()["job"]["id"]

        deadline = time.time() + 20.0
        jd = None
        while time.time() < deadline:
            jd = client.get(f"/api/jobs/{jid}").json()["job"]
            if jd["status"] in ("done", "error"):
                break
            time.sleep(0.1)

        assert jd and jd["status"] == "done", f"audio fade/gain 失敗：{jd}"
        note = jd.get("note") or ""
        assert "-6.0 dB" in note and "淡入淡出" in note
        assert jd["output_size"] > 2000


def test_stage29_client_find_non_silent_range_in_jsc():
    """於 JavaScriptCore 驗證瀏覽器端零算力前後靜音切除演算法精準度與全靜音安全防呆。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    with tempfile.TemporaryDirectory(prefix="lb_stage29_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "local-engines.js", tdir / "local-engines.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import { findNonSilentRange } from "./local-engines.js";

const sr = 16000;
// 1.0s 靜音 + 1.0s 有效訊號 + 1.0s 靜音（共 3.0s = 48000 samples）
const buf = new Float32Array(sr * 3);
for (let i = sr; i < sr * 2; i++) {
  buf[i] = 0.5 * Math.sin(2 * Math.PI * 440 * i / sr);
}
const r1 = findNonSilentRange([buf], sr, { thresholdDb: -38, padSec: 0.06 });
if (r1.trimmedLeadSec < 0.85 || r1.trimmedLeadSec > 1.0) throw new Error(`lead trim unexpected: ${r1.trimmedLeadSec}`);
if (r1.trimmedTailSec < 0.85 || r1.trimmedTailSec > 1.0) throw new Error(`tail trim unexpected: ${r1.trimmedTailSec}`);

// 全靜音防呆：不可切成 0 長度
const silent = new Float32Array(sr);
const r2 = findNonSilentRange([silent], sr);
if (r2.startFrame !== 0 || r2.endFrame !== sr) throw new Error("all-silent audio should preserve original range");

print(JSON.stringify({ ok: true, r1, r2 }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
