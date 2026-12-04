from __future__ import annotations

import glob
import io
import os
import subprocess
import time
from pathlib import Path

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
        yield c


def test_static_pwa_and_info(client: TestClient):
    for path in ("/", "/manifest.json", "/sw.js", "/icon.svg", "/static/styles.css", "/static/app.js"):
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
    assert body["limits"]["max_file_size_mb"] == 100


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




