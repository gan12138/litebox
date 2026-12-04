"""Stage 10 影音專業進階引擎測試：
1. 音訊無損串流剪輯 (-c:a copy)、響度均衡 (dynaudnorm) 與 pitch-preserving 倍速 (atempo)
2. 舊封裝 (.avi) 壓縮 UnboundLocalError bug 修補驗證（自動升格為 .mp4）
3. 影片目標檔案大小 VBV 壓縮、90° 旋轉、2x 倍速（含無聲影片保護）
4. 影片 → .JPG 3×3 分鏡縮圖海報
"""
from __future__ import annotations

import io
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.converters import find_ffmpeg
from app.converters.audio_conv import _probe_audio_duration
from app.converters.video_conv import probe_video_info


def _poll_job(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.15)
    raise TimeoutError(f"任務 {job_id} 逾時未完成")


def _make_sample_audio(ffmpeg_bin: str, dst: Path, duration: float = 3.0) -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(dst),
    ]
    subprocess.run(cmd, check=True, timeout=15)


def _make_sample_video(ffmpeg_bin: str, dst: Path, *, duration: float = 3.0, with_audio: bool = True, size: str = "320x180") -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size={size}:rate=15",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=520:duration={duration}"]
    if dst.suffix.lower() == ".avi":
        cmd += ["-c:v", "mpeg4", "-q:v", "5"]
        if with_audio:
            cmd += ["-c:a", "libmp3lame", "-b:a", "64k"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
        if with_audio:
            cmd += ["-c:a", "aac", "-b:a", "64k"]
    cmd.append(str(dst))
    subprocess.run(cmd, check=True, timeout=20)


def test_stage10_audio_lossless_trim_normalize_and_speed(tmp_path: Path):
    ffmpeg_bin = find_ffmpeg()
    assert ffmpeg_bin, "需要 FFmpeg 執行測試"

    from app.main import app

    src_mp3 = tmp_path / "lecture.mp3"
    _make_sample_audio(ffmpeg_bin, src_mp3, duration=3.0)

    with TestClient(app) as client:
        r_login = client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"})
        assert r_login.status_code == 200, r_login.text

        # 1. 無損串流剪輯（0.5s ~ 2.0s → 約 1.5s）
        r1 = client.post(
            "/api/jobs",
            files={"file": ("lecture.mp3", src_mp3.read_bytes(), "audio/mpeg")},
            data={
                "action": "convert",
                "target_format": "mp3",
                "preset": "copy",
                "trim_start": "0.5",
                "trim_end": "2.0",
            },
        )
        assert r1.status_code == 202, r1.text
        job1 = _poll_job(client, r1.json()["job"]["id"])
        assert job1["status"] == "done", job1
        assert "無損串流剪輯" in job1["engine_used"]
        dl1 = client.get(f"/api/jobs/{job1['id']}/download?burn=false")
        assert dl1.status_code == 200
        out1 = tmp_path / "out_copy.mp3"
        out1.write_bytes(dl1.content)
        dur1 = _probe_audio_duration(ffmpeg_bin, out1)
        assert dur1 is not None and 1.1 <= dur1 <= 1.9, f"無損剪輯片長異常：{dur1}"

        # 2. 響度均衡 + 1.5x 倍速（3.0s → 約 2.0s）
        r2 = client.post(
            "/api/jobs",
            files={"file": ("lecture.mp3", src_mp3.read_bytes(), "audio/mpeg")},
            data={
                "action": "convert",
                "target_format": "m4a",
                "preset": "voice",
                "audio_normalize": "true",
                "audio_speed": "1.5",
            },
        )
        assert r2.status_code == 202, r2.text
        job2 = _poll_job(client, r2.json()["job"]["id"])
        assert job2["status"] == "done", job2
        assert "響度均衡" in (job2["note"] or "")
        assert "1.5x" in (job2["note"] or "")
        dl2 = client.get(f"/api/jobs/{job2['id']}/download?burn=false")
        assert dl2.status_code == 200
        out2 = tmp_path / "out_speed.m4a"
        out2.write_bytes(dl2.content)
        dur2 = _probe_audio_duration(ffmpeg_bin, out2)
        assert dur2 is not None and 1.7 <= dur2 <= 2.35, f"1.5x 音訊片長異常：{dur2}"


def test_stage10_video_legacy_avi_compress_target_size_rotate_speed_and_storyboard(tmp_path: Path):
    ffmpeg_bin = find_ffmpeg()
    assert ffmpeg_bin, "需要 FFmpeg 執行測試"

    from app.main import app

    avi_src = tmp_path / "legacy_clip.avi"
    mp4_src = tmp_path / "demo.mp4"
    silent_mp4 = tmp_path / "silent.mp4"
    _make_sample_video(ffmpeg_bin, avi_src, duration=2.5, with_audio=True, size="320x180")
    _make_sample_video(ffmpeg_bin, mp4_src, duration=3.0, with_audio=True, size="320x180")
    _make_sample_video(ffmpeg_bin, silent_mp4, duration=2.0, with_audio=False, size="240x160")

    with TestClient(app) as client:
        r_login = client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"})
        assert r_login.status_code == 200, r_login.text
        # 1. 回歸測試：舊封裝 .AVI 執行 compress 必須自動升格為 .MP4 且不再 UnboundLocalError
        r_avi = client.post(
            "/api/jobs",
            files={"file": ("legacy_clip.avi", avi_src.read_bytes(), "video/x-msvideo")},
            data={"action": "compress", "target_format": "same", "preset": "small"},
        )
        assert r_avi.status_code == 202, r_avi.text
        j_avi = _poll_job(client, r_avi.json()["job"]["id"])
        assert j_avi["status"] == "done", j_avi
        assert j_avi["output_filename"].endswith(".mp4")
        assert "自動改採高相容 .MP4" in (j_avi["note"] or "")

        # 2. 影片目標大小 VBV (1 MB) + 順時針 90° 旋轉 + 2.0x 倍速
        r_pro = client.post(
            "/api/jobs",
            files={"file": ("demo.mp4", mp4_src.read_bytes(), "video/mp4")},
            data={
                "action": "convert",
                "target_format": "mp4",
                "preset": "balanced",
                "target_size_mb": "1.0",
                "video_rotate": "90",
                "video_speed": "2.0",
            },
        )
        assert r_pro.status_code == 202, r_pro.text
        j_pro = _poll_job(client, r_pro.json()["job"]["id"])
        assert j_pro["status"] == "done", j_pro
        assert "90°" in (j_pro["note"] or "")
        assert "2x" in (j_pro["note"] or "")
        assert "目標 ≤ 1 MB" in (j_pro["note"] or "")
        dl_pro = client.get(f"/api/jobs/{j_pro['id']}/download?burn=false")
        assert dl_pro.status_code == 200
        assert len(dl_pro.content) < 1_048_576
        out_pro = tmp_path / "out_pro.mp4"
        out_pro.write_bytes(dl_pro.content)
        pr = probe_video_info(ffmpeg_bin, out_pro)
        assert pr.width == 180 and pr.height == 320, f"旋轉 90° 後尺寸應為 180x320，實際 {pr.width}x{pr.height}"
        assert pr.duration is not None and 1.1 <= pr.duration <= 2.0, f"2x 倍速片長異常：{pr.duration}"

        # 3. 無聲影片 2.0x 加速（確保無音軌時不會因 -af atempo 報錯）
        r_sil = client.post(
            "/api/jobs",
            files={"file": ("silent.mp4", silent_mp4.read_bytes(), "video/mp4")},
            data={
                "action": "convert",
                "target_format": "mp4",
                "preset": "small",
                "video_speed": "2.0",
            },
        )
        assert r_sil.status_code == 202, r_sil.text
        j_sil = _poll_job(client, r_sil.json()["job"]["id"])
        assert j_sil["status"] == "done", j_sil

        # 4. 影片 → .JPG 3×3 分鏡縮圖海報
        r_sb = client.post(
            "/api/jobs",
            files={"file": ("demo.mp4", mp4_src.read_bytes(), "video/mp4")},
            data={"action": "convert", "target_format": "jpg", "preset": "balanced"},
        )
        assert r_sb.status_code == 202, r_sb.text
        j_sb = _poll_job(client, r_sb.json()["job"]["id"])
        assert j_sb["status"] == "done", j_sb
        assert j_sb["output_filename"].endswith("_storyboard.jpg")
        dl_sb = client.get(f"/api/jobs/{j_sb['id']}/download?burn=false")
        assert dl_sb.status_code == 200
        with Image.open(io.BytesIO(dl_sb.content)) as sb_im:
            assert sb_im.format == "JPEG"
            assert sb_im.width >= 1200, f"3×3 分鏡圖寬度應 ≥ 1200px，實際 {sb_im.width}x{sb_im.height}"
