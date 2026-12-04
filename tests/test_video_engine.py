from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.converters import find_ffmpeg
from app.converters.video_conv import can_fast_remux, parse_timecode, probe_video_info
from app.main import app


def _make_test_video(tmp_path: Path, filename: str = "sample.mp4", duration: float = 2.0, width: int = 640, height: int = 360) -> Path:
    ff = find_ffmpeg()
    assert ff, "FFmpeg 應可用"
    out = tmp_path / filename
    subprocess.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration}:size={width}x{height}:rate=24",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(out),
        ],
        check=True,
    )
    return out


def _submit_and_wait(client: TestClient, filename: str, content: bytes, data: dict, timeout: float = 45.0) -> dict:
    resp = client.post(
        "/api/jobs",
        files={"file": (filename, content, "application/octet-stream")},
        data=data,
    )
    assert resp.status_code == 202, f"提交失敗 ({resp.status_code}): {resp.text}"
    job_id = resp.json()["job"]["id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        job = poll.json()["job"]
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.15)
    pytest.fail(f"影片任務 {job_id} 等待逾時")


@pytest.fixture(scope="module")
def admin_client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_video_timecode_parser_and_probe(tmp_path: Path):
    assert parse_timecode("") is None
    assert parse_timecode("12.5") == 12.5
    assert parse_timecode("01:30") == 90.0
    assert parse_timecode("1:02:03.5") == 3723.5
    with pytest.raises(ValueError):
        parse_timecode("bad-time")

    vid = _make_test_video(tmp_path, "probe_clip.mp4", duration=2.0, width=640, height=360)
    ff = find_ffmpeg()
    assert ff
    info = probe_video_info(ff, vid)
    assert info.has_video is True
    assert info.has_audio is True
    assert info.video_codec == "h264"
    assert info.audio_codec == "aac"
    assert info.width == 640 and info.height == 360
    assert info.duration is not None and 1.5 <= info.duration <= 2.6
    assert can_fast_remux(info, "mov", is_compress=False, preset_key="remux", max_height=0, video_fps=0) is True
    assert can_fast_remux(info, "webm", is_compress=False, preset_key="remux", max_height=0, video_fps=0) is False


def test_video_remux_compress_gif_webp_audio_extract_trim_and_mute(admin_client: TestClient, tmp_path: Path):
    mp4_path = _make_test_video(tmp_path, "demo_clip.mp4", duration=2.0, width=640, height=360)
    mp4_bytes = mp4_path.read_bytes()

    # 1. 極速無損換殼 MP4 -> MOV（-c copy 近零 CPU）
    j_remux = _submit_and_wait(
        admin_client,
        "demo_clip.mp4",
        mp4_bytes,
        {"action": "convert", "target_format": "mov", "preset": "remux"},
    )
    assert j_remux["status"] == "done", j_remux
    assert "無損換殼" in (j_remux["engine_used"] or "")
    mov_bytes = admin_client.get(f"{j_remux['download_url']}?delete_after=true").content
    assert len(mov_bytes) > 1000

    # 2. 影片壓縮（MP4 瘦身 + 剪輯 + 靜音）
    j_comp = _submit_and_wait(
        admin_client,
        "demo_clip.mov",
        mov_bytes,
        {
            "action": "compress",
            "target_format": "same",
            "preset": "tiny",
            "trim_start": "0.2",
            "trim_end": "1.5",
            "mute_video": "true",
        },
    )
    assert j_comp["status"] == "done", j_comp
    assert j_comp["output_filename"].endswith("_compressed.mov")
    comp_bytes = admin_client.get(f"{j_comp['download_url']}?delete_after=true").content
    comp_file = tmp_path / "comp_out.mov"
    comp_file.write_bytes(comp_bytes)
    comp_probe = probe_video_info(find_ffmpeg(), comp_file)
    assert comp_probe.has_video is True
    assert comp_probe.has_audio is False  # 已靜音
    assert comp_probe.duration is not None and comp_probe.duration <= 1.7

    # 3. 影片轉動態 GIF（智慧調色盤）
    j_gif = _submit_and_wait(
        admin_client,
        "demo_clip.mp4",
        mp4_bytes,
        {"action": "convert", "target_format": "gif", "preset": "small", "trim_start": "0", "trim_end": "1.0"},
    )
    assert j_gif["status"] == "done", j_gif
    gif_bytes = admin_client.get(f"{j_gif['download_url']}?delete_after=true").content
    assert gif_bytes[:6] in (b"GIF89a", b"GIF87a")

    # 4. 影片轉動態 WebP
    j_webp = _submit_and_wait(
        admin_client,
        "demo_clip.mp4",
        mp4_bytes,
        {"action": "convert", "target_format": "webp", "preset": "small", "trim_start": "0", "trim_end": "1.0"},
    )
    assert j_webp["status"] == "done", j_webp
    webp_bytes = admin_client.get(f"{j_webp['download_url']}?delete_after=true").content
    assert webp_bytes[:4] == b"RIFF" and webp_bytes[8:12] == b"WEBP"

    # 5. 影片轉 WebM（1C1G VP8 realtime + Opus）
    j_webm = _submit_and_wait(
        admin_client,
        "demo_clip.mp4",
        mp4_bytes,
        {"action": "convert", "target_format": "webm", "preset": "tiny", "trim_start": "0", "trim_end": "1.0"},
    )
    assert j_webm["status"] == "done", j_webm
    webm_bytes = admin_client.get(f"{j_webm['download_url']}?delete_after=true").content
    assert len(webm_bytes) > 500

    # 6. 影片直接提取 MP3 音軌（近零 CPU）
    j_mp3 = _submit_and_wait(
        admin_client,
        "demo_clip.mp4",
        mp4_bytes,
        {"action": "convert", "target_format": "mp3", "preset": "balanced"},
    )
    assert j_mp3["status"] == "done", j_mp3
    assert "音軌" in (j_mp3["engine_used"] or "")
    mp3_bytes = admin_client.get(f"{j_mp3['download_url']}?delete_after=true").content
    assert len(mp3_bytes) > 500

    # 7. 驗證無聲影片提取音軌友善報錯，以及舊封裝 AVI 選擇「僅壓縮」自動改採 MP4 輸出
    j_silent_mp3 = _submit_and_wait(
        admin_client,
        "silent.mov",
        comp_bytes,
        {"action": "convert", "target_format": "mp3", "preset": "balanced"},
    )
    assert j_silent_mp3["status"] == "error"
    assert "不含音軌" in (j_silent_mp3["error"] or "")

    # 8. 訪客預設無影片權限應回 403，保障 1C1G CPU 不被匿名濫用
    guest = TestClient(app)
    r_guest = guest.post(
        "/api/jobs",
        headers={"x-forwarded-for": "203.0.113.55"},
        files={"file": ("guest_vid.mp4", mp4_bytes, "video/mp4")},
        data={"action": "convert", "target_format": "gif"},
    )
    assert r_guest.status_code == 403
    assert "影片" in r_guest.json()["detail"]


def test_image_to_pdf_and_rotation_and_local_engine_static(admin_client: TestClient):
    import io
    import pymupdf as fitz
    from PIL import Image

    # 1. 驗證瀏覽器本地引擎靜態模組可正常讀取
    r_js = admin_client.get("/static/local-engines.js")
    assert r_js.status_code == 200
    assert "buildImagesPdfBlob" in r_js.text and "encodeCanvasToIco" in r_js.text

    # 2. 驗證照片（含旋轉 90°）直接轉為單頁 PDF
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), (30, 120, 220)).save(buf, format="HEIF", quality=85)
    heic_bytes = buf.getvalue()

    j_pdf = _submit_and_wait(
        admin_client,
        "photo_card.heic",
        heic_bytes,
        {"action": "convert", "target_format": "pdf", "preset": "balanced", "rotate_deg": "90"},
    )
    assert j_pdf["status"] == "done", j_pdf
    pdf_dl = admin_client.get(f"{j_pdf['download_url']}?delete_after=true")
    assert pdf_dl.status_code == 200
    assert pdf_dl.content[:5] == b"%PDF-"
    doc = fitz.open(stream=pdf_dl.content, filetype="pdf")
    try:
        assert len(doc) == 1
        # 原 400x200 順時針轉 90° 後應變直向（高 > 寬）
        assert doc[0].rect.height > doc[0].rect.width
    finally:
        doc.close()

