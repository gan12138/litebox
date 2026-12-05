"""Stage 36 瀏覽器端音訊增益、淡入淡出與多段音訊合併跨語言（JSC → Python wave）驗證測試。"""
from __future__ import annotations

import base64
import io
import json
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

import pytest

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def test_stage36_client_audio_gain_fade_and_merge_cross_verified_by_python_wave():
    """在 JSC 產生經增益、淡入淡出與 0.5s 靜音間隔合併的 WAV，並由 Python wave 模組逐樣本驗證。"""
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")

    with tempfile.TemporaryDirectory(prefix="lb_stage36_") as td:
        tdir = Path(td)
        shutil.copy2(STATIC_DIR / "local-engines.js", tdir / "local-engines.js")
        driver = tdir / "driver.mjs"
        driver.write_text(
            """
import {
  applyGainAndFadeToChannels,
  mergePcmTracks,
  encodePcmChannelsToWavBytes,
} from "./local-engines.js";

const sr = 16000;
// Track 1: 0.5s 固定振幅 0.4；套用 +6 dB（約 2x → 0.8）與前後 0.1s 淡入淡出
const t1 = new Float32Array(sr * 0.5).fill(0.4);
applyGainAndFadeToChannels([t1], sr, { gainDb: 6, fadeSec: 0.1 });
if (Math.abs(t1[0]) > 0.001) throw new Error("fade-in start must be ~0, got " + t1[0]);
if (Math.abs(t1[t1.length - 1]) > 0.001) throw new Error("fade-out end must be ~0");
const midVal = t1[Math.floor(t1.length / 2)];
if (midVal < 0.72 || midVal > 0.86) throw new Error("+6dB mid amplitude wrong: " + midVal);

// Track 2: 0.5s 固定振幅 -0.5；兩段以 0.5s 靜音間隔合併 → 總長應為 1.5s (24000 frames)
const t2 = new Float32Array(sr * 0.5).fill(-0.5);
const merged = mergePcmTracks([[t1], [t2]], sr, { mono: true, gapSec: 0.5 });
if (merged.length !== 24000) throw new Error("expected 24000 frames, got " + merged.length);

const wavBytes = encodePcmChannelsToWavBytes(merged.channels, merged.sampleRate);
// 純 JS Base64 輸出供 Python wave 跨語言驗證
const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
let b64 = "";
for (let i = 0; i < wavBytes.length; i += 3) {
  const a = wavBytes[i];
  const b = i + 1 < wavBytes.length ? wavBytes[i + 1] : 0;
  const c = i + 2 < wavBytes.length ? wavBytes[i + 2] : 0;
  b64 += chars[a >> 2] + chars[((a & 3) << 4) | (b >> 4)];
  b64 += i + 1 < wavBytes.length ? chars[((b & 15) << 2) | (c >> 6)] : "=";
  b64 += i + 2 < wavBytes.length ? chars[c & 63] : "=";
}
print(JSON.stringify({ ok: true, durationSec: merged.durationSec, wavB64: b64 }));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_BIN), "-m", str(driver)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"JSC 失敗：{proc.stdout}\n{proc.stderr}"
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        assert data["ok"] is True
        assert abs(data["durationSec"] - 1.5) < 0.01

        wav_raw = base64.b64decode(data["wavB64"])
        with wave.open(io.BytesIO(wav_raw), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 16000
            assert wf.getnframes() == 24000
            pcm = struct.unpack("<24000h", wf.readframes(24000))
            # Track 1 中央 (+6 dB ~ 0.8 * 32767 ≈ 26150)
            assert 23000 <= pcm[4000] <= 29000
            # 中間 0.5s 靜音間隔 (frame 8000..15999) 嚴格為 0
            assert all(s == 0 for s in pcm[8100:15900])
            # Track 2 (-0.5 * 32768 ≈ -16384)
            assert -17000 <= pcm[20000] <= -15500
