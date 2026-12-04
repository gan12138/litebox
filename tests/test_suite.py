from __future__ import annotations

import glob
import io
import os
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

# 在載入 app 模組前隔離測試專用的暫存目錄與 SQLite 資料庫，絕不汙染工作目錄資料
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="litebox_pytest_"))
os.environ["TEMP_DIR"] = str(_TEST_ROOT / "tmp")
os.environ["DB_PATH"] = str(_TEST_ROOT / "db" / "litebox_test.db")
os.environ["APP_SECRET_KEY"] = "pytest-isolated-secret-key-0123456789abcdef"
os.environ["ADMIN_ENABLED"] = "true"
os.environ["ADMIN_USERNAME"] = "owner_admin"
os.environ["ADMIN_PASSWORD"] = "OwnerSecret123!"
os.environ["ADMIN_PATH"] = "/admin"

import numpy as np
import pillow_heif
import pymupdf as fitz
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches

from app.auth import AuthManager
from app.config import Settings
from app.converters import find_ffmpeg, find_libreoffice, find_textutil
from app.converters.pdf_word import (
    _attach_big_operator_limits,
    _cluster_spans_into_visual_lines,
    _remap_tex_font_text,
    analyze_page_quality,
)
from app.main import app
from app.storage import storage_manager

pillow_heif.register_heif_opener()


def _make_rich_image(width: int = 1200, height: int = 900) -> Image.Image:
    """產生含自然平滑漸層與細微雜訊紋理的擬真測試相片（貼近實際手機相片體積與壓縮特性）。"""
    rng = np.random.default_rng(42)
    y = np.linspace(0, 1, height, dtype=np.float32)[:, None]
    x = np.linspace(0, 1, width, dtype=np.float32)[None, :]
    r = np.clip((40 + 170 * x + 30 * np.sin(y * 9.0) + rng.normal(0, 8, (height, width))), 0, 255)
    g = np.clip((70 + 130 * y + 25 * np.cos(x * 7.0) + rng.normal(0, 8, (height, width))), 0, 255)
    b = np.clip((190 - 110 * x * y + rng.normal(0, 8, (height, width))), 0, 255)
    arr = np.stack([r, g, b], axis=-1).astype(np.uint8)
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    draw.rectangle((width // 8, height // 4, width - width // 8, height - height // 5), outline=(255, 240, 200), width=6)
    return img


def _image_bytes(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def _make_test_wav(tmp_path: Path) -> Path:
    ff = find_ffmpeg()
    assert ff, "FFmpeg 應可用"
    wav = tmp_path / "voice_memo.wav"
    subprocess.run(
        [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=520:duration=1.5", "-ar", "44100", "-ac", "2", str(wav)],
        check=True,
    )
    return wav


def _make_test_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "測試報告.pdf"
    img = _make_rich_image(1400, 1000)
    png_bytes = _image_bytes(img, "PNG")
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 70), "LiteBox PDF Conversion & Compression Test", fontsize=18)
    page.insert_text((50, 100), "輕匣測試文件：驗證 PDF 互轉與內嵌圖片壓縮能力。", fontsize=13, fontname="china-t")
    page.insert_image(fitz.Rect(50, 140, 540, 500), stream=png_bytes)
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def _make_test_docx(tmp_path: Path) -> Path:
    path = tmp_path / "企劃書.docx"
    img_path = tmp_path / "embed.png"
    _make_rich_image(1400, 1000).save(img_path, format="PNG")

    doc = DocxDocument()
    doc.add_heading("輕匣 LiteBox 文件測試", level=1)
    doc.add_paragraph("這是一份包含繁體中文、表格與大尺寸圖片的 Word 文件，用來驗證轉檔與媒體瘦身壓縮。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "項目"
    table.cell(0, 1).text = "狀態"
    table.cell(1, 0).text = "1C1G 佇列"
    table.cell(1, 1).text = "正常"
    doc.add_picture(str(img_path), width=Inches(5.0))
    doc.save(str(path))
    return path


def _make_test_pptx(tmp_path: Path) -> Path:
    path = tmp_path / "簡報.pptx"
    img_path = tmp_path / "slide_img.png"
    _make_rich_image(1400, 900).save(img_path, format="PNG")

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "輕匣 LiteBox 簡報測試"
    slide.placeholders[1].text = "驗證 PPTX 轉 PDF、轉 DOCX 以及內嵌媒體壓縮。"
    slide.shapes.add_picture(str(img_path), Inches(1.0), Inches(3.0), width=Inches(5.5))
    prs.save(str(path))
    return path


def _submit_and_wait(client: TestClient, filename: str, content: bytes, data: dict, timeout: float = 40.0) -> dict:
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
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.15)
    pytest.fail(f"任務 {job_id} ({filename}) 等待逾時")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_static_pwa_and_info(client: TestClient):
    for path in (
        "/",
        "/admin",
        "/manifest.json",
        "/sw.js",
        "/icon.svg",
        "/static/styles.css",
        "/static/app.js",
        "/static/admin.js",
    ):
        r = client.get(path)
        assert r.status_code == 200, f"{path} 回傳 {r.status_code}"

    info = client.get("/api/info")
    assert info.status_code == 200
    body = info.json()
    engines = body["capabilities"]["engines"]
    assert engines["pillow_heif"] is True
    assert engines["pillow_webp"] is True
    assert engines["pillow_avif"] is True
    assert engines["ffmpeg"] is True
    assert engines["pymupdf"] is True
    assert engines["pdf2docx"] is True
    assert engines["rapidocr"] is True
    assert body["limits"]["max_file_size_mb"] >= 100
    assert body["account"]["role"] == "admin"


def test_reject_excluded_formats(client: TestClient):
    for bad_name in ("archive.zip", "notes.md"):
        r = client.post(
            "/api/jobs",
            files={"file": (bad_name, b"hello", "application/octet-stream")},
            data={"action": "convert", "target_format": "pdf"},
        )
        assert r.status_code == 400


def test_image_heic_avif_webp_ico_and_compression(client: TestClient):
    rich = _make_rich_image(1200, 900)
    heic_bytes = _image_bytes(rich, "HEIF", quality=85)
    png_bytes = _image_bytes(rich, "PNG")

    # 1. Apple HEIC -> JPG（含縮放）
    j1 = _submit_and_wait(
        client,
        "IMG_iPhone.HEIC",
        heic_bytes,
        {"action": "convert", "target_format": "jpg", "preset": "balanced", "max_dimension": "800"},
    )
    assert j1["status"] == "done", j1
    dl1 = client.get(f"{j1['download_url']}?delete_after=true")
    assert dl1.status_code == 200
    with Image.open(io.BytesIO(dl1.content)) as out_img:
        assert out_img.format == "JPEG"
        assert max(out_img.size) == 800

    # 閱後即焚驗證：檔案下載完立即刪除
    dl1_again = client.get(j1["download_url"])
    assert dl1_again.status_code == 404

    # 2. Apple HEIC -> AVIF
    j2 = _submit_and_wait(
        client,
        "photo.heic",
        heic_bytes,
        {"action": "convert", "target_format": "avif", "preset": "small"},
    )
    assert j2["status"] == "done", j2
    assert j2["output_filename"].endswith(".avif")

    # 3. PNG -> Apple HEIC
    j3 = _submit_and_wait(
        client,
        "shot.png",
        png_bytes,
        {"action": "convert", "target_format": "heic", "preset": "balanced"},
    )
    assert j3["status"] == "done", j3
    assert j3["output_size"] < len(png_bytes)

    # 4. PNG 壓縮（智慧調色盤應明顯瘦身）
    j4 = _submit_and_wait(
        client,
        "banner.png",
        png_bytes,
        {"action": "compress", "target_format": "same", "preset": "small"},
    )
    assert j4["status"] == "done", j4
    assert j4["output_size"] < len(png_bytes)

    # 5. PNG -> ICO
    j5 = _submit_and_wait(
        client,
        "logo.png",
        png_bytes,
        {"action": "convert", "target_format": "ico", "preset": "high"},
    )
    assert j5["status"] == "done", j5
    dl5 = client.get(f"{j5['download_url']}?delete_after=true")
    assert dl5.status_code == 200
    with Image.open(io.BytesIO(dl5.content)) as ico_img:
        assert ico_img.format == "ICO"


def test_audio_apple_caf_m4a_opus_mp3_and_voice_compression(client: TestClient, tmp_path: Path):
    wav_path = _make_test_wav(tmp_path)
    wav_bytes = wav_path.read_bytes()

    # 1. WAV -> Apple CAF (ALAC)
    j_caf = _submit_and_wait(
        client,
        "memo.wav",
        wav_bytes,
        {"action": "convert", "target_format": "caf", "preset": "balanced"},
    )
    assert j_caf["status"] == "done", j_caf
    caf_dl = client.get(j_caf["download_url"])
    assert caf_dl.status_code == 200
    caf_bytes = caf_dl.content
    assert caf_bytes[:4] == b"caff"  # Apple Core Audio Format magic header

    # 2. Apple CAF -> MP3（64k 單聲道語音壓縮）
    j_mp3 = _submit_and_wait(
        client,
        "語音備忘錄.caf",
        caf_bytes,
        {"action": "convert", "target_format": "mp3", "preset": "voice"},
    )
    assert j_mp3["status"] == "done", j_mp3
    assert j_mp3["output_size"] < len(wav_bytes) * 0.25

    # 3. WAV -> Apple M4A -> Opus（32k 極致語音壓縮）
    j_m4a = _submit_and_wait(
        client,
        "meeting.wav",
        wav_bytes,
        {"action": "convert", "target_format": "m4a", "preset": "voice"},
    )
    assert j_m4a["status"] == "done", j_m4a
    m4a_bytes = client.get(f"{j_m4a['download_url']}?delete_after=true").content
    assert len(m4a_bytes) > 1000

    j_opus = _submit_and_wait(
        client,
        "meeting.m4a",
        m4a_bytes,
        {"action": "convert", "target_format": "opus", "preset": "tiny"},
    )
    assert j_opus["status"] == "done", j_opus
    assert j_opus["output_filename"].endswith(".opus")


def test_documents_convert_and_compress(client: TestClient, tmp_path: Path):
    pdf_bytes = _make_test_pdf(tmp_path).read_bytes()
    docx_bytes = _make_test_docx(tmp_path).read_bytes()
    pptx_bytes = _make_test_pptx(tmp_path).read_bytes()

    # 1. PDF 壓縮
    j_pdf_c = _submit_and_wait(
        client,
        "測試報告.pdf",
        pdf_bytes,
        {"action": "compress", "target_format": "same", "preset": "small"},
    )
    assert j_pdf_c["status"] == "done", j_pdf_c
    assert j_pdf_c["output_size"] < len(pdf_bytes)

    # 2. PDF -> DOCX
    j_p2d = _submit_and_wait(
        client,
        "測試報告.pdf",
        pdf_bytes,
        {"action": "convert", "target_format": "docx", "preset": "balanced"},
    )
    assert j_p2d["status"] == "done", j_p2d
    out_docx_bytes = client.get(f"{j_p2d['download_url']}?delete_after=true").content
    parsed_docx = DocxDocument(io.BytesIO(out_docx_bytes))
    assert len(parsed_docx.paragraphs) >= 1

    # 3. PDF -> PPTX（含備忘稿文字驗證）
    j_p2p = _submit_and_wait(
        client,
        "測試報告.pdf",
        pdf_bytes,
        {"action": "convert", "target_format": "pptx", "preset": "balanced"},
    )
    assert j_p2p["status"] == "done", j_p2p
    out_pptx_bytes = client.get(f"{j_p2p['download_url']}?delete_after=true").content
    parsed_prs = Presentation(io.BytesIO(out_pptx_bytes))
    assert len(parsed_prs.slides) == 1
    assert "LiteBox" in parsed_prs.slides[0].notes_slide.notes_text_frame.text

    # 4. DOCX 壓縮（媒體瘦身並保持合法結構）
    j_docx_c = _submit_and_wait(
        client,
        "企劃書.docx",
        docx_bytes,
        {"action": "compress", "target_format": "same", "preset": "small"},
    )
    assert j_docx_c["status"] == "done", j_docx_c
    assert j_docx_c["output_size"] < len(docx_bytes)
    comp_docx = DocxDocument(io.BytesIO(client.get(f"{j_docx_c['download_url']}?delete_after=true").content))
    assert any("輕匣" in p.text for p in comp_docx.paragraphs)

    # 5. PPTX 壓縮
    j_pptx_c = _submit_and_wait(
        client,
        "簡報.pptx",
        pptx_bytes,
        {"action": "compress", "target_format": "same", "preset": "small"},
    )
    assert j_pptx_c["status"] == "done", j_pptx_c
    assert j_pptx_c["output_size"] < len(pptx_bytes)
    comp_prs = Presentation(io.BytesIO(client.get(f"{j_pptx_c['download_url']}?delete_after=true").content))
    assert len(comp_prs.slides) == 1

    # 6. DOCX -> PDF 與 PPTX -> PDF
    j_d2pdf = _submit_and_wait(
        client,
        "企劃書.docx",
        docx_bytes,
        {"action": "convert", "target_format": "pdf", "preset": "balanced"},
    )
    assert j_d2pdf["status"] == "done", j_d2pdf
    pdf_from_docx = client.get(f"{j_d2pdf['download_url']}?delete_after=true").content
    assert pdf_from_docx.startswith(b"%PDF-")

    j_ppt2pdf = _submit_and_wait(
        client,
        "簡報.pptx",
        pptx_bytes,
        {"action": "convert", "target_format": "pdf", "preset": "balanced"},
    )
    assert j_ppt2pdf["status"] == "done", j_ppt2pdf
    pdf_from_pptx = client.get(f"{j_ppt2pdf['download_url']}?delete_after=true").content
    assert pdf_from_pptx.startswith(b"%PDF-")

    # 7. DOCX <-> PPTX 互轉
    j_d2ppt = _submit_and_wait(
        client,
        "企劃書.docx",
        docx_bytes,
        {"action": "convert", "target_format": "pptx", "preset": "balanced"},
    )
    assert j_d2ppt["status"] == "done", j_d2ppt

    j_ppt2d = _submit_and_wait(
        client,
        "簡報.pptx",
        pptx_bytes,
        {"action": "convert", "target_format": "docx", "preset": "balanced"},
    )
    assert j_ppt2d["status"] == "done", j_ppt2d

    # 8. DOC <-> DOCX（若系統有 LibreOffice 或 macOS textutil）
    if find_libreoffice() or find_textutil():
        j_to_doc = _submit_and_wait(
            client,
            "企劃書.docx",
            docx_bytes,
            {"action": "convert", "target_format": "doc", "preset": "balanced"},
        )
        assert j_to_doc["status"] == "done", j_to_doc
        doc_bytes = client.get(f"{j_to_doc['download_url']}?delete_after=true").content
        assert len(doc_bytes) > 500

        j_back_docx = _submit_and_wait(
            client,
            "legacy.doc",
            doc_bytes,
            {"action": "convert", "target_format": "docx", "preset": "balanced"},
        )
        assert j_back_docx["status"] == "done", j_back_docx


def test_storage_ttl_sweeper_and_purge(client: TestClient):
    # 先一鍵清空暫存
    purge_res = client.post("/api/storage/purge")
    assert purge_res.status_code == 200
    assert purge_res.json()["storage"]["temp_used_bytes"] == 0

    # 建立模擬逾時暫存目錄並驗證背景巡檢能正確刪除
    fake_id = "deadbeef12345678"
    d = storage_manager.create_job_dir(fake_id)
    f = d / "old.tmp"
    f.write_bytes(b"x" * 4096)
    old_ts = time.time() - 3600
    os.utime(f, (old_ts, old_ts))
    os.utime(d, (old_ts, old_ts))

    expired_ids: list[str] = []
    removed = storage_manager.sweep_expired(on_expired=expired_ids.append)
    assert removed >= 1
    assert fake_id in expired_ids
    assert not d.exists()


def test_auth_manager_token_verification(tmp_path: Path):
    cfg = Settings(
        app_password="my-secret-pin-9527",
        app_secret_key="unit-test-secret-key",
        host="127.0.0.1",
        port=8000,
        temp_dir=tmp_path,
        file_ttl_minutes=20,
        cleanup_interval_seconds=60,
        max_file_size_mb=50,
        max_temp_dir_mb=512,
        min_free_disk_mb=500,
        job_timeout_seconds=120,
        max_queue_size=12,
    )
    mgr = AuthManager(cfg)
    assert mgr.enabled is True
    token = mgr.create_token()
    assert mgr.verify_token(token) is True
    assert mgr.verify_token(token + "tampered") is False
    assert mgr.verify_token(None) is False


def _make_scanned_cjk_pdf(tmp_path: Path) -> Path:
    """製作純圖片掃描型 PDF（無任何內嵌文字層），包含繁中、簡中、英文與數學符號。"""
    fonts = (
        glob.glob("/System/Library/Fonts/*Heiti*")
        + glob.glob("/System/Library/Fonts/*Hiragino*")
        + glob.glob("/usr/share/fonts/**/wqy*.ttc", recursive=True)
    )
    assert fonts, "需要系統 CJK 字型來渲染掃描測試圖"
    img = Image.new("RGB", (1450, 680), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(fonts[0], 34)
    lines = [
        "繁體中文掃描測試：臺灣低階伺服器轉換壓縮與準確率",
        "簡體中文測試：服务器文档格式转换与自动清理",
        "LiteBox Hybrid Engine 99.5% Accuracy",
        "數學符號：x ± 0.05 × 10 = 12.5，α + β ≥ γ，π ≈ 3.14，≠ ∞",
        "金額與溫度：NT$ 12,800（含稅 5%），25.5℃",
    ]
    for idx, ln in enumerate(lines):
        draw.text((48, 50 + idx * 105), ln, fill=(15, 23, 42), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")

    pdf_path = tmp_path / "scanned_cjk.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=400)
    page.insert_image(fitz.Rect(20, 30, 575, 360), stream=buf.getvalue())
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def test_pdf_to_word_accuracy_hybrid_ocr_and_modes(client: TestClient, tmp_path: Path):
    # 1. 純掃描型繁中＋簡中＋數學符號 PDF（auto 模式自動啟動孤立子行程 PP-OCRv6）
    scanned_bytes = _make_scanned_cjk_pdf(tmp_path).read_bytes()
    j_scan = _submit_and_wait(
        client,
        "掃描合約.pdf",
        scanned_bytes,
        {"action": "convert", "target_format": "docx", "pdf_mode": "auto"},
        timeout=60.0,
    )
    assert j_scan["status"] == "done", j_scan
    assert "OCR" in (j_scan["engine_used"] or ""), j_scan
    dl_scan = client.get(f"{j_scan['download_url']}?delete_after=true")
    assert dl_scan.status_code == 200
    scan_doc = DocxDocument(io.BytesIO(dl_scan.content))
    full_text = "\n".join(p.text for p in scan_doc.paragraphs)
    for token in ("繁體中文", "臺灣", "伺服器", "準確率", "服务器", "LiteBox", "±", "×", "≥", "π", "≈", "≠", "∞", "℃"):
        assert token in full_text, f"掃描 OCR 結果缺少「{token}」，實際輸出：\n{full_text}"

    # 2. 混合型 PDF（第 1 頁原生文字＋假粗體重覆字；第 2 頁純掃描圖片）
    mixed_path = tmp_path / "mixed.pdf"
    scan_src = fitz.open(str(_make_scanned_cjk_pdf(tmp_path)))
    mixed_doc = fitz.open()
    p1 = mixed_doc.new_page(width=595, height=842)
    # 模擬中文 PDF 常見的位移疊字假粗體（偏移 0.4pt 繪製兩次）
    p1.insert_text((50, 80), "輕匣精準測試標題", fontsize=18, fontname="china-t")
    p1.insert_text((50.4, 80.2), "輕匣精準測試標題", fontsize=18, fontname="china-t")
    p1.insert_text((50, 130), "第一頁為原生清晰文字，驗證假粗體去重不會變成重覆字。", fontsize=12, fontname="china-t")
    mixed_doc.insert_pdf(scan_src)
    mixed_doc.save(str(mixed_path))
    mixed_doc.close()
    scan_src.close()

    j_mix = _submit_and_wait(
        client,
        "混合文件.pdf",
        mixed_path.read_bytes(),
        {"action": "convert", "target_format": "docx", "pdf_mode": "auto"},
        timeout=60.0,
    )
    assert j_mix["status"] == "done", j_mix
    assert "混合雙引擎" in (j_mix["engine_used"] or ""), j_mix
    mix_bytes = client.get(f"{j_mix['download_url']}?delete_after=true").content
    mix_doc = DocxDocument(io.BytesIO(mix_bytes))
    mix_text = "\n".join(p.text for p in mix_doc.paragraphs)
    assert mix_text.count("輕匣精準測試標題") == 1, f"假粗體應去重為 1 次，實際：\n{mix_text}"
    assert "原生清晰文字" in mix_text
    assert "臺灣" in mix_text and "準確率" in mix_text

    # 3. 版面還原模式（layout）在清晰原生 PDF 上正常執行
    native_bytes = _make_test_pdf(tmp_path).read_bytes()
    j_layout = _submit_and_wait(
        client,
        "layout_test.pdf",
        native_bytes,
        {"action": "convert", "target_format": "docx", "pdf_mode": "layout"},
    )
    assert j_layout["status"] == "done", j_layout
    assert "pdf2docx" in (j_layout["engine_used"] or ""), j_layout

    # 4. 強制 OCR 模式（ocr）
    j_force = _submit_and_wait(
        client,
        "force_ocr.pdf",
        scanned_bytes,
        {"action": "convert", "target_format": "docx", "pdf_mode": "ocr"},
        timeout=60.0,
    )
    assert j_force["status"] == "done", j_force
    assert "OCR" in (j_force["engine_used"] or ""), j_force

    # 5. 亂碼字型（PUA / 缺失 ToUnicode）自動偵測驗證
    garbled_doc = fitz.open()
    gp = garbled_doc.new_page(width=595, height=400)
    gp.insert_text((50, 80), "測試\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd(cid:101)(cid:102)異常編碼內容字串", fontsize=12, fontname="china-t")
    st, _ = analyze_page_quality(gp)
    garbled_doc.close()
    assert st == "garbled", f"應偵測為亂碼頁，實際為 {st}"


def test_latex_math_superscript_subscript_cmex_and_linebreaks(client: TestClient, tmp_path: Path):
    # 1. 驗證 LaTeX CMEX10 槽位映射（P / X -> ∑，Q / Y -> ∏，R / Z -> ∫）
    assert _remap_tex_font_text("P", "ABCDE+CMEX10") == "∑"
    assert _remap_tex_font_text("X", "CMEX10") == "∑"
    assert _remap_tex_font_text("Y", "LMEX10") == "∏"
    assert _remap_tex_font_text("P", "CMR10") == "P"  # 非 CMEX 字型絕不誤改

    # 2. 驗證大算子上下限綁定（display ∑ 上方 n、下方 j=1，且不誤吞右側 (12j+13)4^{j-1}）
    mock_spans = [
        {"text": "n", "bbox": (214.0, 100.0, 220.0, 107.0), "origin": (214.0, 106.0), "size": 7.0, "font": "CMMI7", "bold": False, "italic": True, "is_big_op": False, "script": None, "op_sub": [], "op_sup": []},
        {"text": "∑", "bbox": (210.0, 109.0, 224.0, 128.0), "origin": (210.0, 121.0), "size": 14.0, "font": "CMEX10", "bold": False, "italic": False, "is_big_op": True, "script": None, "op_sub": [], "op_sup": []},
        {"text": "j", "bbox": (211.0, 130.0, 215.0, 137.0), "origin": (211.0, 136.0), "size": 7.0, "font": "CMMI7", "bold": False, "italic": True, "is_big_op": False, "script": None, "op_sub": [], "op_sup": []},
        {"text": "=1", "bbox": (215.0, 130.0, 224.0, 137.0), "origin": (215.0, 136.0), "size": 7.0, "font": "CMR7", "bold": False, "italic": False, "is_big_op": False, "script": None, "op_sub": [], "op_sup": []},
        {"text": "(12j+13)4", "bbox": (228.0, 113.0, 282.0, 124.0), "origin": (228.0, 122.0), "size": 10.0, "font": "CMR10", "bold": False, "italic": False, "is_big_op": False, "script": None, "op_sub": [], "op_sup": []},
        {"text": "j-1", "bbox": (282.5, 108.0, 294.0, 115.0), "origin": (282.5, 114.5), "size": 7.0, "font": "CMMI7", "bold": False, "italic": True, "is_big_op": False, "script": None, "op_sub": [], "op_sup": []},
    ]
    bound = _attach_big_operator_limits(mock_spans, body_font_size=10.0)
    vlines = _cluster_spans_into_visual_lines(bound, body_font_size=10.0)
    assert len(vlines) == 1
    scripts = [(s["text"], s["script"]) for s in vlines[0]["spans"]]
    assert ("∑", None) in scripts
    assert ("j=1", "sub") in scripts
    assert ("n", "sup") in scripts
    assert ("j-1", "sup") in scripts

    # 3. 實測真實 PDF：驗證上下標保留、物理字距補空、短算式獨立換行、跨行連字號修復與頁尾頁碼過濾
    pdf_path = tmp_path / "math_assignment.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    # 置中標題
    page.insert_text((235, 70), "Discrete Mathematics", fontsize=15)
    # 短算式獨立行（應保留換行不可擠成同一段）
    page.insert_text((90, 130), "a", fontsize=11)
    page.insert_text((96, 133), "1", fontsize=7.5)
    page.insert_text((104, 130), "=", fontsize=11)
    page.insert_text((114, 130), "4,", fontsize=11)
    page.insert_text((90, 146), "a", fontsize=11)
    page.insert_text((96, 149), "2", fontsize=7.5)
    page.insert_text((104, 146), "=", fontsize=11)
    page.insert_text((114, 146), "12,", fontsize=11)
    # 含 3·2^n 上標與自然滿行跨行連字號 coun- / terexample.
    page.insert_text((72, 180), "Prove by induction that a", fontsize=11)
    page.insert_text((196, 183), "n", fontsize=7.5)
    page.insert_text((204, 180), "<= 3*2", fontsize=11)
    page.insert_text((238, 175), "n", fontsize=7.5)
    page.insert_text((246, 180), "for every natural number n >= 1, or give a coun-", fontsize=11)
    page.insert_text((72, 195), "terexample.", fontsize=11)
    # 頁尾置中頁碼（應過濾）
    page.insert_text((294, 790), "1", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()

    job = _submit_and_wait(
        client,
        "math_assignment.pdf",
        pdf_path.read_bytes(),
        {"action": "convert", "target_format": "docx", "pdf_mode": "auto"},
    )
    assert job["status"] == "done", job
    out_bytes = client.get(f"{job['download_url']}?delete_after=true").content
    out_doc = DocxDocument(io.BytesIO(out_bytes))
    paras = [p.text.strip() for p in out_doc.paragraphs if p.text.strip()]

    # 驗證短算式沒有被擠成一行
    assert any("a1 = 4," in p and "a2" not in p for p in paras), f"a1=4 應獨立成行：{paras}"
    assert any("a2 = 12," in p and "a1" not in p for p in paras), f"a2=12 應獨立成行：{paras}"
    # 驗證跨行連字號修復為 counterexample.
    assert any("counterexample." in p for p in paras), f"應修復跨行連字號：{paras}"
    # 驗證頁尾純頁碼 '1' 未汙染正文
    assert "1" not in paras, f"頁尾頁碼不應出現在正文：{paras}"
    # 驗證真實 Word 上標與下標屬性存在
    all_runs = [r for p in out_doc.paragraphs for r in p.runs]
    assert any(r.font.subscript and "1" in r.text for r in all_runs), "應保留 a₁ 下標"
    assert any(r.font.superscript and "n" in r.text for r in all_runs), "應保留 2ⁿ 上標"


def test_html_to_docx_nested_boxes_shading_and_llm_protocols(client: TestClient, tmp_path: Path, monkeypatch):
    from docx.oxml.ns import qn

    from app.converters.html_docx import append_html_to_docx
    from app.converters.llm_vision import LLMConfig, call_vision_llm
    from app.queue_manager import job_queue

    # 1. 驗證 HTML -> 原生 Word 重建（模擬 HKU SPACE 課程文件：置中標題、外框表單、巢狀 C|C|I|T|4|0|2|1 格線、灰底表頭、表內多層清單、數學上下標）
    sample_html = """```html
    <h1 style="text-align:center">HKU SPACE Community College</h1>
    <p style="text-align:center"><strong>Course Title: Discrete Mathematics</strong></p>
    <table border="1">
      <tr>
        <td>Course Code:</td>
        <td>
          <table border="1">
            <tr><td>C</td><td>C</td><td>I</td><td>T</td><td>4</td><td>0</td><td>2</td><td>1</td></tr>
          </table>
        </td>
      </tr>
      <tr><td colspan="2"><strong>Aims and Objective</strong></td></tr>
      <tr>
        <td colspan="2">
          <ol>
            <li>Logic and Proofs
              <ul>
                <li>Propositional Logic &amp; a<sub>n</sub> ≤ 3 · 2<sup>n</sup></li>
              </ul>
            </li>
          </ol>
        </td>
      </tr>
      <tr>
        <td style="background-color:#CCCCCC; text-align:center"><strong>Description</strong></td>
        <td style="background-color:#CCCCCC; text-align:center"><strong>Weighting</strong></td>
      </tr>
      <tr><td>Assignments</td><td style="text-align:center">40%</td></tr>
    </table>
    <div style="border:1px solid #333"><p><u>09.01.2026</u></p></div>
    ```"""

    doc = DocxDocument()
    append_html_to_docx(doc, sample_html)
    buf = io.BytesIO()
    doc.save(buf)
    reopened = DocxDocument(io.BytesIO(buf.getvalue()))

    # 應包含主表單表格 + 獨立框線 div 表格
    assert len(reopened.tables) == 2
    main_tbl = reopened.tables[0]
    assert len(main_tbl.rows) == 5
    # 驗證第 1 列第 2 格內嵌了 1×8 的 C|C|I|T|4|0|2|1 巢狀框線表格！
    nested_tables = main_tbl.cell(0, 1).tables
    assert len(nested_tables) == 1
    assert [c.text.strip() for c in nested_tables[0].rows[0].cells] == ["C", "C", "I", "T", "4", "0", "2", "1"]

    # 驗證灰底儲存格 OOXML shading 已寫入
    shd = main_tbl.cell(3, 0)._tc.tcPr.find(qn("w:shd"))
    assert shd is not None and shd.get(qn("w:fill")) == "CCCCCC"

    # 驗證表內清單與數學上下標存在
    cell_runs = [r for p in main_tbl.cell(2, 0).paragraphs for r in p.runs]
    assert any(r.font.subscript and "n" in r.text for r in cell_runs)
    assert any(r.font.superscript and "n" in r.text for r in cell_runs)

    # 2. 驗證三大協議（OpenAI 相容、Gemini 原生、Anthropic 原生）請求格式與回應解析
    captured_requests: list[tuple[str, dict, dict]] = []

    class _FakeResp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self.text = "ok"
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, json=None, headers=None):
            captured_requests.append((url, json, headers))
            if "generateContent" in url:
                return _FakeResp({"candidates": [{"content": {"parts": [{"text": sample_html}]}}]})
            if "/messages" in url:
                return _FakeResp({"content": [{"type": "text", "text": sample_html}]})
            return _FakeResp({"choices": [{"message": {"content": sample_html}}]})

    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    r_openai = call_vision_llm(LLMConfig("openai", "https://api.example.com/v1", "sk-test", "gpt-4.1-mini"), "test", b"jpg")
    assert "HKU SPACE" in r_openai
    r_gemini = call_vision_llm(LLMConfig("gemini", "https://generativelanguage.googleapis.com/v1beta", "AIza-test", "gemini-2.5-flash"), "test", b"jpg")
    assert "HKU SPACE" in r_gemini
    r_claude = call_vision_llm(LLMConfig("anthropic", "https://api.anthropic.com", "sk-ant-test", "claude-opus-4-8"), "test", b"jpg")
    assert "HKU SPACE" in r_claude
    # 確認 Gemini 金鑰是走 Header x-goog-api-key 而非網址明文
    gemini_req = [r for r in captured_requests if "generateContent" in r[0]][0]
    assert "AIza-test" not in gemini_req[0]
    assert gemini_req[2]["x-goog-api-key"] == "AIza-test"

    # 3. 端對端測試 POST /api/llm/test 與 PDF/照片 走外部 LLM 轉 Word（並驗證 API Key 任務後即從記憶體清除）
    t_res = client.post(
        "/api/llm/test",
        json={"provider": "openai", "base_url": "https://api.example.com/v1", "api_key": "sk-live", "model": "gpt-4.1-mini"},
    )
    assert t_res.status_code == 200 and t_res.json()["ok"] is True

    pdf_bytes = _make_test_pdf(tmp_path).read_bytes()
    j_llm_pdf = _submit_and_wait(
        client,
        "course_doc.pdf",
        pdf_bytes,
        {
            "action": "convert",
            "target_format": "docx",
            "pdf_mode": "llm",
            "llm_provider": "gemini",
            "llm_api_key": "secret-ephemeral-key",
            "llm_model": "gemini-2.5-flash",
        },
    )
    assert j_llm_pdf["status"] == "done", j_llm_pdf
    assert "外部 AI 視覺還原" in (j_llm_pdf["engine_used"] or "")
    # 確認記憶體中 job.options 的 llm_config 金鑰已立刻清除
    stored_job = job_queue.get_job(j_llm_pdf["id"])
    assert stored_job is not None and "llm_config" not in stored_job.options

    # 4. 端對端測試 Apple HEIC 照片 -> 外部 AI 視覺 OCR 轉 Word
    heic_bytes = _image_bytes(_make_rich_image(600, 400), "HEIF", quality=80)
    j_img_llm = _submit_and_wait(
        client,
        "handout.heic",
        heic_bytes,
        {
            "action": "convert",
            "target_format": "docx",
            "pdf_mode": "llm",
            "llm_provider": "anthropic",
            "llm_api_key": "secret-ant",
            "llm_model": "claude-opus-4-8",
        },
    )
    assert j_img_llm["status"] == "done", j_img_llm
    assert j_img_llm["output_filename"].endswith(".docx")
    img_docx_bytes = client.get(f"{j_img_llm['download_url']}?delete_after=true").content
    img_doc = DocxDocument(io.BytesIO(img_docx_bytes))
    assert len(img_doc.tables) == 2


def test_omml_native_math_equations_and_html_linebreaks_indent():
    from app.converters.html_docx import append_html_to_docx
    from app.converters.omml_math import M_NS

    # 測試同時包含：<math> 行內公式、<math display="block"> 獨立大算子公式、
    # <br> 換行、`\n&nbsp;&nbsp;&nbsp;&nbsp;` 換行縮排、CSS margin-left 縮排、欄寬百分比與裸露 `<`
    html_sample = """
    <p style="margin-left:24pt">1. (15 points) Sequence <math>a_n</math> with <math>0 < x < 1</math>:</p>
    <p style="margin-left:40pt">a<sub>1</sub> = 4,<br>a<sub>2</sub> = 12,<br><math>a_n = \\sum_{j=1}^{n-1} a_j + 6 - \\min(2, n - 2)\\text{, for all natural numbers } n \\ge 3.</math></p>
    <p>(a) Let A be the smallest set.
    &nbsp;&nbsp;&nbsp;&nbsp;<math>10 \\in A</math>.
    &nbsp;&nbsp;&nbsp;&nbsp;If <math>x \\in A</math>, then <math>x + 8 \\in A</math>.</p>
    <math display="block">\\sum_{j=1}^{n} (12j + 13)4^{j-1} = (4n + 3)4^n - 3,</math>
    <p>Fraction test: <math>\\frac{n(n+1)}{2} + \\sqrt{x^2 + 1}</math></p>
    <table border="1">
      <tr><td style="width:28%">Course Code:</td><td style="width:72%">CCIT4021</td></tr>
    </table>
    """

    doc = DocxDocument()
    append_html_to_docx(doc, html_sample)
    buf = io.BytesIO()
    doc.save(buf)

    reopened = DocxDocument(io.BytesIO(buf.getvalue()))
    body_xml = reopened.element.xml

    # 1. 驗證 Word 原生 OMML 數學節點全部產生（oMath, oMathPara, nary+ctrlPr, sSup, sSub, f, rad）
    assert f"{{{M_NS}}}oMath" in body_xml or "m:oMath" in body_xml
    assert "oMathPara" in body_xml
    assert "nary" in body_xml
    assert "ctrlPr" in body_xml
    assert "sSup" in body_xml
    assert "sSub" in body_xml
    assert ":f>" in body_xml
    assert ":rad>" in body_xml
    assert "∑" in body_xml and " ∈ " in body_xml and "0" in body_xml and "&lt;" in body_xml
    # 驗證 \text{, for all natural numbers } 完整保留空格（不再變 forallnaturalnumbers）
    assert ", for all natural numbers " in body_xml
    assert "forallnaturalnumbers" not in body_xml

    # 2. 驗證 <br> 與 `\n&nbsp;&nbsp;&nbsp;&nbsp;` 拆成獨立段落（不再全部黏在同一段）
    para_texts = [p.text for p in reopened.paragraphs]
    assert any("a1 = 4," in t and "a2 = 12," not in t for t in para_texts), f"a1=4 應獨立分段：{para_texts}"
    assert any("a2 = 12," in t and "a1 = 4," not in t for t in para_texts), f"a2=12 應獨立分段：{para_texts}"
    assert any("(a) Let A be the smallest set." in t and "If" not in t for t in para_texts), f"條件應獨立分段：{para_texts}"
    # 確認已設定實際 Word 左縮排（而非殘留 \u00a0\u00a0\u00a0\u00a0）
    assert all("\u00a0\u00a0" not in t for t in para_texts)
    assert any(p.paragraph_format.left_indent is not None and p.paragraph_format.left_indent.pt >= 18 for p in reopened.paragraphs)
    # 驗證表格欄寬百分比 tcW 已寫入
    assert 'w:w="1400"' in body_xml and 'w:type="pct"' in body_xml


def test_guest_tiered_limits_size_quota_categories_and_ocr(client: TestClient, tmp_path: Path):
    """驗證未登入訪客的單檔上限、分類限制、OCR/LLM 封鎖、每日次數上限與防清 Cookie 繞過。"""
    # 管理端先確保訪客預設規則（1 MB 單檔上限方便測試 413、每日限 2 次、僅開照片與文件、關 OCR 與 BYOK）
    upd = client.put(
        "/api/admin/settings",
        json={
            "guest_enabled": True,
            "guest_max_file_size_mb": 1,
            "guest_daily_jobs": 2,
            "guest_allowed_categories": ["image", "document"],
            "guest_allow_ocr": False,
            "guest_allow_byok_llm": False,
        },
    )
    assert upd.status_code == 200

    guest = TestClient(app)
    guest_headers = {"x-forwarded-for": "203.0.113.10"}

    info = guest.get("/api/info", headers=guest_headers)
    assert info.status_code == 200
    ibody = info.json()
    assert ibody["account"]["role"] == "guest"
    assert ibody["limits"]["max_file_size_mb"] == 1
    assert ibody["policy"]["daily_jobs_limit"] == 2
    assert ibody["policy"]["allow_ocr"] is False
    assert ibody["policy"]["can_use_preset_llm"] is False
    assert ibody["llm"]["server_configured"] is False

    # 1. 訪客上傳未開放的語音分類 -> 403
    wav_bytes = _make_test_wav(tmp_path).read_bytes()
    r_audio = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("voice.wav", wav_bytes, "application/octet-stream")},
        data={"action": "convert", "target_format": "mp3"},
    )
    assert r_audio.status_code == 403

    # 2. 訪客請求離線 OCR（照片轉 Word / PDF 強制 OCR）與預設 LLM -> 403
    small_png = _image_bytes(_make_rich_image(120, 90), "PNG")
    r_img_ocr = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("scan.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "docx", "pdf_mode": "ocr"},
    )
    assert r_img_ocr.status_code == 403

    pdf_bytes = _make_test_pdf(tmp_path).read_bytes()
    r_pdf_ocr = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("doc.pdf", pdf_bytes, "application/octet-stream")},
        data={"action": "convert", "target_format": "docx", "pdf_mode": "ocr"},
    )
    assert r_pdf_ocr.status_code == 403

    r_pdf_llm = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("doc.pdf", pdf_bytes, "application/octet-stream")},
        data={"action": "convert", "target_format": "docx", "pdf_mode": "llm"},
    )
    assert r_pdf_llm.status_code == 403

    # 訪客不可呼叫 /api/llm/test 探測伺服器預設 LLM
    r_llm_test = guest.post("/api/llm/test", headers=guest_headers, json={})
    assert r_llm_test.status_code == 403

    # 3. 訪客超過 1 MB 單檔上限 -> 413 且提示登入升級
    oversized = b"\x00" * (1024 * 1024 + 65536)
    r_big = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("huge.png", oversized, "application/octet-stream")},
        data={"action": "convert", "target_format": "jpg"},
    )
    assert r_big.status_code == 413
    assert "登入" in r_big.json()["detail"]

    # 4. 訪客依序執行 2 次允許的後端任務成功，第 3 次（即使清 Cookie）依同 IP 遭 429 攔截
    for idx in range(2):
        r_ok = guest.post(
            "/api/jobs",
            headers=guest_headers,
            files={"file": (f"ok_{idx}.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "webp"},
        )
        assert r_ok.status_code == 202, r_ok.text
        jid = r_ok.json()["job"]["id"]
        deadline = time.time() + 15.0
        while time.time() < deadline:
            st = guest.get(f"/api/jobs/{jid}", headers=guest_headers).json()["job"]["status"]
            if st in ("done", "error"):
                break
            time.sleep(0.05)

    r_limit = guest.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("third.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "webp"},
    )
    assert r_limit.status_code == 429

    # 清空 Cookie 另建訪客客戶端但維持同 IP，仍必須受日配額攔截
    guest_fresh_cookie = TestClient(app)
    r_bypass = guest_fresh_cookie.post(
        "/api/jobs",
        headers=guest_headers,
        files={"file": ("bypass.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "webp"},
    )
    assert r_bypass.status_code == 429

    # 還原訪客預設值
    client.put("/api/admin/settings", json={"guest_max_file_size_mb": 10, "guest_daily_jobs": 3})


def test_registration_invite_codes_and_multi_user_isolation(client: TestClient):
    """驗證公開註冊、邀請碼註冊、關閉註冊，以及多使用者間嚴格的任務與檔案隱私隔離。"""
    client.put(
        "/api/admin/settings",
        json={"registration_mode": "open", "user_max_file_size_mb": 100, "user_daily_jobs": 50},
    )

    alice = TestClient(app)
    bob = TestClient(app)

    # 1. 禁止註冊保留帳號名稱
    r_res = alice.post(
        "/api/auth/register",
        json={"username": "owner_admin", "password": "Password123"},
    )
    assert r_res.status_code == 400

    # 2. Alice 與 Bob 註冊登入
    r_a = alice.post(
        "/api/auth/register",
        json={"username": "alice_user", "password": "AlicePass123", "email": "alice@example.com"},
    )
    assert r_a.status_code == 201 and r_a.json()["user"]["role"] == "user"

    r_b = bob.post(
        "/api/auth/register",
        json={"username": "bob_user", "password": "BobPass123"},
    )
    assert r_b.status_code == 201 and r_b.json()["user"]["role"] == "user"

    # 驗證註冊會員取得更高的單檔上限（100 MB）與全部分類權限
    a_info = alice.get("/api/info").json()
    assert a_info["limits"]["max_file_size_mb"] == 100
    assert set(a_info["policy"]["allowed_categories"]) == {"document", "image", "audio", "video"}
    assert a_info["policy"]["allow_ocr"] is True

    # 3. 多使用者任務與檔案隱私隔離
    small_png = _image_bytes(_make_rich_image(120, 90), "PNG")
    j_alice = _submit_and_wait(alice, "alice_secret.png", small_png, {"action": "convert", "target_format": "jpg"})
    j_bob = _submit_and_wait(bob, "bob_photo.png", small_png, {"action": "convert", "target_format": "webp"})
    assert j_alice["status"] == "done" and j_bob["status"] == "done"

    alice_ids = {j["id"] for j in alice.get("/api/jobs").json()["jobs"]}
    bob_ids = {j["id"] for j in bob.get("/api/jobs").json()["jobs"]}
    assert j_alice["id"] in alice_ids and j_bob["id"] not in alice_ids
    assert j_bob["id"] in bob_ids and j_alice["id"] not in bob_ids

    # Bob 不可檢視、下載或刪除 Alice 的檔案
    assert bob.get(f"/api/jobs/{j_alice['id']}").status_code == 404
    assert bob.get(f"/api/jobs/{j_alice['id']}/download").status_code == 404
    assert bob.delete(f"/api/jobs/{j_alice['id']}").status_code == 404

    # Bob 清空暫存僅清除自己的檔案，絕不影響 Alice 的成果檔
    b_purge = bob.post("/api/storage/purge")
    assert b_purge.status_code == 200 and b_purge.json()["scope"] == "self"
    assert alice.get(f"{j_alice['download_url']}?delete_after=true").status_code == 200

    # 4. 切換為邀請碼註冊制
    client.put("/api/admin/settings", json={"registration_mode": "invite"})
    charlie = TestClient(app)
    assert charlie.post("/api/auth/register", json={"username": "charlie_1", "password": "Password123"}).status_code == 400

    inv_res = client.post("/api/admin/invites", json={"code": "VIP-2026", "max_uses": 1, "note": "測試單次碼"})
    assert inv_res.status_code == 201
    r_c = charlie.post(
        "/api/auth/register",
        json={"username": "charlie_1", "password": "Password123", "invite_code": "vip-2026"},
    )
    assert r_c.status_code == 201

    # 單次邀請碼用完後無法再次使用
    dave = TestClient(app)
    assert dave.post(
        "/api/auth/register",
        json={"username": "dave_2", "password": "Password123", "invite_code": "VIP-2026"},
    ).status_code == 400

    # 5. 切換為關閉註冊制：公開註冊回 403，但管理員仍可手動建號
    client.put("/api/admin/settings", json={"registration_mode": "closed"})
    assert dave.post("/api/auth/register", json={"username": "dave_2", "password": "Password123"}).status_code == 403
    r_admin_create = client.post(
        "/api/admin/users",
        json={"username": "dave_vip", "password": "DavePass123", "can_use_preset_llm": False, "custom_max_file_size_mb": 150},
    )
    assert r_admin_create.status_code == 201

    client.put("/api/admin/settings", json={"registration_mode": "open"})


def test_preset_llm_member_access_quotas_encryption_and_byok_safety(client: TestClient, tmp_path: Path, monkeypatch):
    """驗證伺服器預設大模型加密儲存、遮罩回傳、授權會員免填 Key 使用、每日配額熔斷與防 BYOK 竊取金鑰。"""
    from app.runtime_config import db as app_db

    # 1. 管理端設定預設大模型與配額（每會員每日限 1 次 / 2 頁）
    upd = client.put(
        "/api/admin/settings",
        json={
            "preset_llm_enabled": True,
            "llm_provider": "openai",
            "llm_base_url": "https://preset-llm.example.com/v1",
            "llm_model": "gpt-4.1-mini",
            "llm_api_key": "sk-preset-secret-key-9527",
            "user_daily_llm_jobs": 1,
            "user_daily_llm_pages": 2,
            "global_daily_llm_pages": 10,
        },
    )
    assert upd.status_code == 200
    adm_cfg = upd.json()["settings"]
    assert adm_cfg["preset_llm_ready"] is True
    assert adm_cfg["has_llm_api_key"] is True
    assert adm_cfg["llm_api_key_masked"] == "sk-p••••9527"
    assert "sk-preset-secret-key-9527" not in str(adm_cfg)

    # 驗證資料庫內實際落盤為 enc1$ 加密密文，絕非明文
    conn = sqlite3.connect(str(app_db.db_path))
    try:
        row = conn.execute("SELECT value FROM system_settings WHERE key = 'llm_api_key'").fetchone()
        assert row is not None and row[0].startswith("enc1$")
        assert "sk-preset-secret-key-9527" not in row[0]
    finally:
        conn.close()

    # 攔截 httpx 確認送往外部的 URL 與 Authorization Header
    sent_calls: list[tuple[str, dict]] = []

    class _FakeResp:
        status_code = 200
        text = "ok"

        def json(self):
            return {"choices": [{"message": {"content": "<p>Preset LLM Reconstructed OK</p>"}}]}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, json=None, headers=None):
            sent_calls.append((url, headers or {}))
            return _FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    # 2. 已授權會員（alice_user）免填 Key 直接使用預設大模型成功
    alice = TestClient(app)
    assert alice.post("/api/auth/login", json={"username": "alice_user", "password": "AlicePass123"}).status_code == 200
    a_info = alice.get("/api/info").json()
    assert a_info["llm"]["server_configured"] is True
    assert a_info["llm"]["model"] == "gpt-4.1-mini"
    assert "sk-preset-secret-key-9527" not in str(a_info)

    small_png = _image_bytes(_make_rich_image(200, 140), "PNG")
    j_ok = _submit_and_wait(
        alice,
        "notes.png",
        small_png,
        {"action": "convert", "target_format": "docx", "pdf_mode": "llm"},
    )
    assert j_ok["status"] == "done", j_ok
    assert sent_calls and sent_calls[-1][0].startswith("https://preset-llm.example.com/v1")
    assert sent_calls[-1][1].get("Authorization") == "Bearer sk-preset-secret-key-9527"

    # 3. 同日第 2 次呼叫預設大模型觸發會員每日次數上限（429）
    r_over = alice.post(
        "/api/jobs",
        files={"file": ("notes2.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "docx", "pdf_mode": "llm"},
    )
    assert r_over.status_code == 429

    # 4. 未開通預設大模型權限的會員（dave_vip）不可存取預設模型，且夾帶惡意 base_url 也無法外洩伺服器金鑰
    dave = TestClient(app)
    assert dave.post("/api/auth/login", json={"username": "dave_vip", "password": "DavePass123"}).status_code == 200
    assert dave.get("/api/info").json()["limits"]["max_file_size_mb"] == 150  # 順便驗證個別單檔覆寫生效
    r_denied = dave.post(
        "/api/jobs",
        files={"file": ("notes.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "docx", "pdf_mode": "llm", "llm_base_url": "https://evil.example.com/v1"},
    )
    assert r_denied.status_code == 403
    assert all("evil.example.com" not in url for url, _ in sent_calls)

    # 5. 管理端測試連線成功並清除測試金鑰
    t_adm = client.post("/api/admin/llm/test", json={})
    assert t_adm.status_code == 200 and t_adm.json()["ok"] is True
    client.put("/api/admin/settings", json={"clear_llm_api_key": True})


def test_owner_admin_security_password_invalidation_and_disable_switch(client: TestClient, monkeypatch):
    """驗證只有管理員可開啟與編輯管理端、停權／改密立即踢出舊 Session，以及 ADMIN_ENABLED=false 時徹底回 404。"""
    from dataclasses import replace
    from app.auth import auth_manager

    # 1. 一般會員存取管理端 API 一律 403，且無法以 admin_only 登入
    bob = TestClient(app)
    assert bob.post("/api/auth/login", json={"username": "bob_user", "password": "BobPass123"}).status_code == 200
    assert bob.get("/api/admin/overview").status_code == 403
    assert bob.put("/api/admin/settings", json={"guest_daily_jobs": 999}).status_code == 403
    assert bob.get("/api/admin/users").status_code == 403
    assert bob.post("/api/auth/login", json={"username": "bob_user", "password": "BobPass123", "admin_only": True}).status_code == 403
    assert bob.get("/api/auth/status").json()["admin_panel_url"] is None

    # 2. 管理員重設 Bob 密碼後，Bob 舊 Cookie 立即失效
    users = client.get("/api/admin/users?search=bob_user").json()["users"]
    bob_id = users[0]["id"]
    assert client.post(f"/api/admin/users/{bob_id}/reset-password", json={"new_password": "NewBobPass456"}).status_code == 200
    assert bob.get("/api/auth/status").json()["authenticated"] is False

    # 用新密碼重新登入後，管理員將 Bob 停用 -> 立即失效且無法再登入
    assert bob.post("/api/auth/login", json={"username": "bob_user", "password": "NewBobPass456"}).status_code == 200
    assert client.patch(f"/api/admin/users/{bob_id}", json={"is_active": False}).status_code == 200
    assert bob.get("/api/auth/status").json()["authenticated"] is False
    assert bob.post("/api/auth/login", json={"username": "bob_user", "password": "NewBobPass456"}).status_code == 403

    # 3. 管理端關閉訪客模式後，未登入訪客存取 /api/info 立即回 401
    client.put("/api/admin/settings", json={"guest_enabled": False})
    guest = TestClient(app)
    assert guest.get("/api/info").status_code == 401
    client.put("/api/admin/settings", json={"guest_enabled": True})
    assert guest.get("/api/info").status_code == 200

    # 4. 伺服器端 ADMIN_ENABLED=false 時，即使擁有者已登入管理員，/admin 與 /api/admin/* 皆回 404
    disabled_cfg = replace(auth_manager.cfg, admin_enabled=False)
    monkeypatch.setattr(auth_manager, "cfg", disabled_cfg)
    assert client.get("/admin").status_code == 404
    assert client.get("/api/admin/overview").status_code == 404


def test_shared_queue_mode_priority_fifo_caps_privacy_and_cancel_refund(client: TestClient, monkeypatch):
    """驗證全站共用排隊進程：會員優先插隊、即時切換 FIFO、單人同時排隊上限、匿名隱私保護與取消排隊退還配額。"""
    import threading
    from app.queue_manager import job_queue

    # 確保管理端排隊設定為會員優先、訪客同時限 1 筆、會員同時限 4 筆
    upd = client.put(
        "/api/admin/settings",
        json={
            "queue_mode": "priority",
            "queue_public_status": True,
            "guest_enabled": True,
            "guest_daily_jobs": 5,
            "guest_max_pending_jobs": 1,
            "user_max_pending_jobs": 4,
            "max_queue_size": 12,
        },
    )
    assert upd.status_code == 200

    # 用門檻事件暫時卡住第一筆正在執行的任務，精準驗證多人共用排隊狀態
    started_blocker = threading.Event()
    release_blocker = threading.Event()
    completion_order: list[str] = []
    orig_exec = job_queue._executor_fn
    assert orig_exec is not None

    def _gated_exec(job):
        if job.original_filename == "blocker.png":
            started_blocker.set()
            release_blocker.wait(timeout=8.0)
        res = orig_exec(job)
        completion_order.append(job.original_filename)
        return res

    monkeypatch.setattr(job_queue, "_executor_fn", _gated_exec)

    small_png = _image_bytes(_make_rich_image(120, 90), "PNG")
    guest = TestClient(app)
    guest_headers = {"x-forwarded-for": "198.51.100.88"}
    alice = TestClient(app)
    assert alice.post("/api/auth/login", json={"username": "alice_user", "password": "AlicePass123"}).status_code == 200

    try:
        # 1. 提交阻擋任務進入「執行中」
        r_blk = client.post(
            "/api/jobs",
            files={"file": ("blocker.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "jpg"},
        )
        assert r_blk.status_code == 202
        assert started_blocker.wait(timeout=5.0), "共用排隊進程未啟動第一筆任務"

        # 2. 依序提交：訪客 G1 -> 會員 M1 -> 管理員 A1
        r_g1 = guest.post(
            "/api/jobs",
            headers=guest_headers,
            files={"file": ("guest_first.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "jpg"},
        )
        assert r_g1.status_code == 202, r_g1.text
        g1_id = r_g1.json()["job"]["id"]
        g_usage_before_cancel = r_g1.json()["usage"]["server_jobs"]

        # 驗證單一訪客同時排隊上限（guest_max_pending_jobs = 1）-> 第 2 筆同時提交被 429 攔截
        r_g2 = guest.post(
            "/api/jobs",
            headers=guest_headers,
            files={"file": ("guest_hog.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "jpg"},
        )
        assert r_g2.status_code == 429

        r_m1 = alice.post(
            "/api/jobs",
            files={"file": ("member_second.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "jpg"},
        )
        assert r_m1.status_code == 202
        m1_id = r_m1.json()["job"]["id"]

        r_a1 = client.post(
            "/api/jobs",
            files={"file": ("admin_third.png", small_png, "application/octet-stream")},
            data={"action": "convert", "target_format": "jpg"},
        )
        assert r_a1.status_code == 202
        a1_id = r_a1.json()["job"]["id"]

        # 3. 驗證 priority 模式下排序為：管理員 A1 (#1) > 會員 M1 (#2) > 訪客 G1 (#3)
        adm_q = client.get("/api/admin/queue").json()["shared_queue"]
        assert adm_q["mode"] == "priority"
        assert [w["job_id"] for w in adm_q["waiting"]] == [a1_id, m1_id, g1_id]
        assert adm_q["waiting"][1]["owner_label"] == "@alice_user"

        # 4. 驗證一般會員透過 /api/queue 看見共用進度，但絕對看不到其他人的檔名、job_id 或帳號
        alice_q = alice.get("/api/queue").json()["shared_queue"]
        assert alice_q["processing"] is True
        assert alice_q["queued_count"] == 3
        assert alice_q["my_first_position"] == 2
        for slot in alice_q["waiting"]:
            if slot["is_mine"]:
                assert slot["original_filename"] == "member_second.png"
                assert slot["job_id"] == m1_id
            else:
                assert "original_filename" not in slot
                assert "job_id" not in slot
                assert "owner_label" not in slot
        assert "blocker.png" not in str(alice_q)
        assert "guest_first.png" not in str(alice_q)
        assert "admin_third.png" not in str(alice_q)

        # 5. 管理端即時熱切換為 FIFO 模式 -> 排隊順序立即依提交時間變為 [G1, M1, A1]
        assert client.put("/api/admin/settings", json={"queue_mode": "fifo"}).status_code == 200
        adm_q_fifo = client.get("/api/admin/queue").json()["shared_queue"]
        assert adm_q_fifo["mode"] == "fifo"
        assert [w["job_id"] for w in adm_q_fifo["waiting"]] == [g1_id, m1_id, a1_id]

        # 切回 priority 模式 -> 立即恢復 [A1, M1, G1]
        assert client.put("/api/admin/settings", json={"queue_mode": "priority"}).status_code == 200
        adm_q_prio = client.get("/api/admin/queue").json()["shared_queue"]
        assert [w["job_id"] for w in adm_q_prio["waiting"]] == [a1_id, m1_id, g1_id]

        # 6. 管理端取消排隊中的訪客任務 G1 -> 從佇列移除且自動退還訪客當日已扣次數
        r_cancel = client.post(f"/api/admin/queue/{g1_id}/cancel")
        assert r_cancel.status_code == 200
        assert [w["job_id"] for w in r_cancel.json()["shared_queue"]["waiting"]] == [a1_id, m1_id]
        g_usage_after_cancel = guest.get("/api/info", headers=guest_headers).json()["usage"]["server_jobs"]
        assert g_usage_after_cancel == max(0, g_usage_before_cancel - 1)
    finally:
        release_blocker.set()

    # 7. 等待剩餘任務完成，驗證實際執行順序為 priority：管理員 A1 先於會員 M1 完成
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if "member_second.png" in completion_order and "admin_third.png" in completion_order:
            break
        time.sleep(0.05)
    assert "admin_third.png" in completion_order and "member_second.png" in completion_order
    assert completion_order.index("admin_third.png") < completion_order.index("member_second.png")


def test_same_ip_guest_undownloaded_privacy_and_audio_timeout_tuning(client: TestClient, tmp_path: Path):
    """驗證同 IP 不同訪客對未下載檔案的嚴格隱私隔離、隱藏 current_job_id、以及 1C1G 動態語音逾時與加速參數。"""
    from app.converters.audio_conv import _build_ffmpeg_args, _effective_audio_timeout
    from app.converters.doc_conv import _effective_doc_timeout

    # 1. 驗證動態逾時連動（最高可設至 1800 秒，不再被舊版 100s/95s 寫死上限卡死）
    assert client.put("/api/admin/settings", json={"job_timeout_seconds": 1200}).status_code == 200
    assert _effective_audio_timeout() == 1190
    assert _effective_doc_timeout() == 1190
    assert client.put("/api/admin/settings", json={"job_timeout_seconds": 600}).status_code == 200

    # 2. 驗證低配 CPU 的 MP3 / Opus / FLAC 加速參數
    cmd_mp3_voice, _ = _build_ffmpeg_args("ffmpeg", Path("in.m4a"), Path("out.mp3"), "mp3", "64k", 24000, True, preset_key="voice")
    assert "-compression_level" in cmd_mp3_voice and cmd_mp3_voice[cmd_mp3_voice.index("-compression_level") + 1] == "7"
    cmd_mp3_bal, _ = _build_ffmpeg_args("ffmpeg", Path("in.m4a"), Path("out.mp3"), "mp3", "128k", 44100, False, preset_key="balanced")
    assert "-compression_level" in cmd_mp3_bal and cmd_mp3_bal[cmd_mp3_bal.index("-compression_level") + 1] == "5"

    # 3. 實測 M4A -> MP3 轉檔成功並回傳完成進度 100%
    wav_bytes = _make_test_wav(tmp_path).read_bytes()
    j_m4a = _submit_and_wait(client, "long_memo.wav", wav_bytes, {"action": "convert", "target_format": "m4a", "preset": "voice"})
    assert j_m4a["status"] == "done" and j_m4a["progress_pct"] == 100
    m4a_bytes = client.get(f"{j_m4a['download_url']}?delete_after=true").content

    j_mp3 = _submit_and_wait(client, "long_memo.m4a", m4a_bytes, {"action": "convert", "target_format": "mp3", "preset": "voice"})
    assert j_mp3["status"] == "done" and j_mp3["progress_pct"] == 100
    client.get(f"{j_mp3['download_url']}?delete_after=true")

    # 4. 驗證「轉換後未下載」在同 IP 不同訪客之間的嚴格隱私隔離（其他人完全看不到也載不到）
    same_ip = {"x-forwarded-for": "198.51.100.77"}
    guest_a = TestClient(app)
    guest_b = TestClient(app)

    small_png = _image_bytes(_make_rich_image(120, 90), "PNG")
    r_a = guest_a.post(
        "/api/jobs",
        headers=same_ip,
        files={"file": ("private_id_card.png", small_png, "application/octet-stream")},
        data={"action": "convert", "target_format": "jpg"},
    )
    assert r_a.status_code == 202, r_a.text
    a_id = r_a.json()["job"]["id"]

    deadline = time.time() + 15.0
    while time.time() < deadline:
        st = guest_a.get(f"/api/jobs/{a_id}", headers=same_ip).json()["job"]["status"]
        if st == "done":
            break
        time.sleep(0.05)

    # Guest A 刻意不下載檔案，Guest B（同 IP 但獨立簽章 Cookie）完全看不到也無法下載或清除
    b_info = guest_b.get("/api/info", headers=same_ip).json()
    assert "current_job_id" not in b_info["queue"]
    b_jobs = guest_b.get("/api/jobs", headers=same_ip).json()
    assert b_jobs["jobs"] == []
    assert "current_job_id" not in b_jobs["queue"]
    assert guest_b.get(f"/api/jobs/{a_id}", headers=same_ip).status_code == 404
    assert guest_b.get(f"/api/jobs/{a_id}/download", headers=same_ip).status_code == 404
    assert guest_b.post("/api/storage/purge", headers=same_ip).json()["purged_count"] == 0

    # Guest A 自己仍可正常下載
    assert guest_a.get(f"/api/jobs/{a_id}/download?delete_after=true", headers=same_ip).status_code == 200







