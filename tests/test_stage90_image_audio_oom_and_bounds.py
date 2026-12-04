from __future__ import annotations

import io
import json
import math
import shutil
import subprocess
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app

from app.converters import find_ffmpeg
from app.converters.audio_conv import (
    _clamp_audio_fade,
    _clamp_audio_gain_db,
    _clamp_audio_speed,
    _clamp_sample_rate,
    _sanitize_ffmpeg_reason,
)
from app.converters.image_conv import (
    MAX_ANIM_RGBA_BYTES,
    _compute_anim_safe_max_dim,
    _normalize_high_bit_depth,
    _save_animated_sequence,
)
from app.queue_manager import JobCancelledError


def _login_admin(client) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": "owner_admin", "password": "OwnerSecret123!"},
    )
    assert resp.status_code == 200, resp.text


def _wait_job(client, job_id: str, timeout: float = 25.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        data = r.json()["job"]
        if data["status"] in ("done", "error", "cancelled"):
            return data
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not settle in {timeout}s")


def _make_wav_bytes(duration_sec: float = 0.4, sample_rate: int = 16000) -> bytes:
    n_frames = int(duration_sec * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        samples = bytearray()
        for i in range(n_frames):
            val = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            samples.extend(val.to_bytes(2, "little", signed=True))
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def test_anim_safe_max_dim_clamps_huge_1080p_animation():
    # 1920x1080 x 180 frames RGBA = ~1.49 GB -> 必須自動微縮保護 1C1G RAM
    eff_max, clamped = _compute_anim_safe_max_dim(1920, 1080, 180, 0, "webp")
    assert clamped is True
    assert 64 <= eff_max < 1000
    ratio = eff_max / 1920.0
    w_est = int(1920 * ratio)
    h_est = int(1080 * ratio)
    assert 180 * w_est * h_est * 4 <= MAX_ANIM_RGBA_BYTES * 1.05

    # 小尺寸動畫不應被無謂縮放
    eff_small, clamped_small = _compute_anim_safe_max_dim(320, 240, 20, 0, "gif")
    assert clamped_small is False
    assert eff_small == 0

    # WebP 超長拼接圖強制 <= 16383
    eff_webp, _ = _compute_anim_safe_max_dim(20000, 100, 2, 0, "webp")
    assert eff_webp <= 16383


def test_save_animated_sequence_budget_clamp_and_cancellation(tmp_path: Path):
    src_gif = tmp_path / "anim.gif"
    frames = [
        Image.new("RGB", (320, 240), (220, 40, 40)),
        Image.new("RGB", (320, 240), (40, 200, 80)),
        Image.new("RGB", (320, 240), (40, 80, 220)),
        Image.new("RGB", (320, 240), (220, 200, 40)),
    ]
    frames[0].save(src_gif, save_all=True, append_images=frames[1:], duration=80, loop=0)

    out_webp = tmp_path / "out.webp"
    # 設定極嚴格記憶體預算（200 KB）驗證確實自動縮小影格
    with Image.open(src_gif) as im:
        cnt, (ow, oh), clamped = _save_animated_sequence(
            im,
            out_webp,
            "webp",
            quality=75,
            max_dim=0,
            rotate_deg=0,
            max_rgba_bytes=200 * 1024,
        )
    assert cnt == 4
    assert clamped is True
    assert max(ow, oh) < 320
    assert out_webp.is_file() and out_webp.stat().st_size > 0

    # 驗證 job.is_cancelled() 會立即中止動態解碼
    class _CancelledJob:
        def is_cancelled(self) -> bool:
            return True

    with Image.open(src_gif) as im:
        with pytest.raises(JobCancelledError):
            _save_animated_sequence(
                im,
                tmp_path / "cancelled.webp",
                "webp",
                quality=75,
                max_dim=0,
                rotate_deg=0,
                job=_CancelledJob(),  # type: ignore[arg-type]
            )


def test_static_transparent_png_to_gif_flattens_to_white_not_black():
    with TestClient(app) as client:
        _login_admin(client)
        rgba = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        for x in range(25, 55):
            for y in range(25, 55):
                rgba.putpixel((x, y), (220, 30, 30, 255))
        buf = io.BytesIO()
        rgba.save(buf, format="PNG")

        res = client.post(
            "/api/jobs",
            files={"file": ("logo_alpha.png", buf.getvalue(), "image/png")},
            data={"action": "convert", "target_format": "gif", "options_json": "{}"},
        )
        assert res.status_code == 202, res.text
        job = _wait_job(client, res.json()["job"]["id"])
        assert job["status"] == "done", job

        dl = client.get(f"/api/jobs/{job['id']}/download")
        assert dl.status_code == 200
        with Image.open(io.BytesIO(dl.content)) as gif_img:
            rgb = gif_img.convert("RGB")
            # 原本完全透明的四個角落應呈現乾淨白底而非黑底光暈
            corner = rgb.getpixel((2, 2))
            center = rgb.getpixel((40, 40))
            assert corner[0] >= 245 and corner[1] >= 245 and corner[2] >= 245, f"unexpected corner color: {corner}"
            assert center[0] >= 200 and center[1] <= 60, f"unexpected center color: {center}"


def test_float_mode_nan_does_not_crash():
    img = Image.new("F", (4, 4), 1.0)
    img.putpixel((0, 0), float("nan"))
    norm = _normalize_high_bit_depth(img)
    assert norm.mode == "L"
    assert norm.size == (4, 4)


def test_audio_bounds_clamp_sample_rate_nan_bool_and_path_scrub():
    assert _clamp_sample_rate(None, 44100) == 44100
    assert _clamp_sample_rate(True, 44100) == 44100
    assert _clamp_sample_rate("bad", 24000) == 24000
    assert _clamp_sample_rate(0, 44100) == 44100
    assert _clamp_sample_rate(-8000, 44100) == 44100
    assert _clamp_sample_rate(1000, 44100) == 8000
    assert _clamp_sample_rate(9999999, 44100) == 48000
    assert _clamp_sample_rate(24000, 44100) == 24000

    assert _clamp_audio_speed(True) == 1.0
    assert _clamp_audio_fade(False) == 0.0
    assert _clamp_audio_gain_db(True) == 0.0
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            _clamp_audio_speed(bad)
        with pytest.raises(ValueError):
            _clamp_audio_fade(bad)
        with pytest.raises(ValueError):
            _clamp_audio_gain_db(bad)

    scrubbed = _sanitize_ffmpeg_reason("Error opening input /tmp/litebox/jobs/abc123/secret.mp3: Invalid")
    assert "/tmp/litebox" not in scrubbed
    assert "<file>" in scrubbed


def test_audio_extreme_sample_rate_clamped_end_to_end():
    if not find_ffmpeg():
        pytest.skip("ffmpeg unavailable")
    with TestClient(app) as client:
        _login_admin(client)
        wav_bytes = _make_wav_bytes()
        res = client.post(
            "/api/jobs",
            files={"file": ("tone.wav", wav_bytes, "audio/wav")},
            data={
                "action": "convert",
                "target_format": "mp3",
                "options_json": json.dumps({"sample_rate": 9999999}),
            },
        )
        assert res.status_code == 202, res.text
        job = _wait_job(client, res.json()["job"]["id"])
        assert job["status"] == "done", job


def test_streamless_audio_conversion_returns_friendly_zhtw_error(tmp_path: Path):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    # 產生純視訊、完全無音訊軌的合法 MP4 檔，作為 .m4a 送進音訊轉換器驗證錯誤提示友善且無路徑洩漏
    silent_mp4 = tmp_path / "video_only.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x64:d=0.4",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(silent_mp4),
        ],
        check=True,
    )
    with TestClient(app) as client:
        _login_admin(client)
        res = client.post(
            "/api/jobs",
            files={"file": ("no_audio_track.m4a", silent_mp4.read_bytes(), "audio/mp4")},
            data={"action": "convert", "target_format": "mp3", "options_json": "{}"},
        )
        assert res.status_code == 202, res.text
        job = _wait_job(client, res.json()["job"]["id"])
        assert job["status"] == "error", job
        err = job.get("error") or ""
        assert "不含有效的音訊軌" in err, err
        assert "/tmp" not in err and "/var/" not in err
