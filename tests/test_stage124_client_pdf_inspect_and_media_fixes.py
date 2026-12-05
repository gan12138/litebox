"""Stage 124: 純 JS 零上傳 PDF 結構即時體檢引擎、多圖合 PDF 支援 SVG 與音訊記憶體回收驗證。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENGINES_JS = ROOT / "static" / "local-engines.js"
APP_JS = ROOT / "static" / "app.js"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def _run_jsc_inspect(pdf_bytes: bytes) -> dict:
    if not Path(JSC).exists():
        pytest.skip("JavaScriptCore jsc not available")
    arr_literal = json.dumps(list(pdf_bytes))
    js = f"""
    import {{ inspectPdfBytesLocally }} from "{LOCAL_ENGINES_JS}";
    const u8 = new Uint8Array({arr_literal});
    print(JSON.stringify(inspectPdfBytesLocally(u8)));
    """
    proc = subprocess.run(
        [JSC, "-m", "-e", js],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"jsc failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_client_pdf_inspect_matches_real_multipage_a4_with_bookmarks():
    """以真實 PyMuPDF 產生 5 頁 A4 直向含文字與書籤 PDF，驗證瀏覽器本地體檢 100% 精確。"""
    doc = pymupdf.open()
    for i in range(5):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 72), f"Page {i + 1} LiteBox")
    doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 2", 3]])
    raw = doc.tobytes()
    doc.close()

    res = _run_jsc_inspect(raw)
    assert res["valid"] is True
    assert res["confident"] is True
    assert res["needs_pass"] is False
    assert res["page_count"] == 5
    assert res["paper_size"] == "A4 直向"
    assert res["has_text_layer"] is True
    assert res["has_bookmarks"] is True


def test_client_pdf_inspect_landscape_with_image_and_letter():
    """驗證 A4 橫向含內嵌圖片與 Letter 直向紙張辨識。"""
    from io import BytesIO
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (32, 32), (29, 78, 216)).save(buf, format="PNG")
    img_bytes = buf.getvalue()

    doc = pymupdf.open()
    for _ in range(2):
        p = doc.new_page(width=842, height=595)
        p.insert_image(pymupdf.Rect(20, 20, 120, 120), stream=img_bytes)
    raw_land = doc.tobytes()
    doc.close()

    res_land = _run_jsc_inspect(raw_land)
    assert res_land["confident"] is True
    assert res_land["page_count"] == 2
    assert res_land["paper_size"] == "A4 橫向"
    assert res_land["has_images"] is True

    doc2 = pymupdf.open()
    doc2.new_page(width=612, height=792)
    raw_letter = doc2.tobytes()
    doc2.close()

    res_letter = _run_jsc_inspect(raw_letter)
    assert res_letter["confident"] is True
    assert res_letter["page_count"] == 1
    assert res_letter["paper_size"] == "Letter 直向"


def test_client_pdf_inspect_detects_encrypted_pdf_and_unreadable_objstm_fallback():
    """驗證 AES-256 加密 PDF 零上傳即時偵測，以及純 ObjStm 無明文頁數時正確回報 confident=False 交給伺服器。"""
    doc = pymupdf.open()
    doc.new_page(width=595, height=842).insert_text((72, 72), "Secret")
    raw_enc = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="user123",
        owner_pw="owner456",
    )
    doc.close()

    res_enc = _run_jsc_inspect(raw_enc)
    assert res_enc["valid"] is True
    assert res_enc["confident"] is True
    assert res_enc["needs_pass"] is True

    # 偽造純壓縮 ObjStm（明文不含 /Pages /Count）必須誠實回傳 confident=False 讓前端降級問伺服器
    objstm_only = b"%PDF-1.7\n1 0 obj\n<< /Type /ObjStm /N 5 /First 20 >>\nstream\ncompressed\nendstream\nendobj\n%%EOF\n"
    res_objstm = _run_jsc_inspect(objstm_only)
    assert res_objstm["valid"] is True
    assert res_objstm["confident"] is False
    assert res_objstm["has_objstm"] is True

    # 非 PDF 檔案必須回傳 valid=False
    res_bad = _run_jsc_inspect(b"not a pdf file at all")
    assert res_bad["valid"] is False
    assert res_bad["confident"] is False


def test_build_images_pdf_svg_fix_audio_memory_fix_and_app_wiring():
    """靜態守門：buildImagesPdfBlob 統一走 renderImageToCanvas、音訊不再洩漏 decodedBuffer、app.js 完整接線。"""
    eng_src = LOCAL_ENGINES_JS.read_text(encoding="utf-8")
    app_src = APP_JS.read_text(encoding="utf-8")

    # buildImagesPdfBlob 改用 renderImageToCanvas（安全支援 SVG + EXIF + 白底）
    pdf_fn_start = eng_src.index("export async function buildImagesPdfBlob")
    pdf_fn_end = eng_src.index("// === 純 JS", pdf_fn_start)
    pdf_fn = eng_src[pdf_fn_start:pdf_fn_end]
    assert "renderImageToCanvas(entry.file" in pdf_fn
    assert "decodeImageBitmapSafe(entry.file)" not in pdf_fn

    # processAudioToWavLocally 不再回傳無謂佔記憶體的 decodedBuffer，並支援時間碼字串
    aud_start = eng_src.index("export async function processAudioToWavLocally")
    aud_end = eng_src.index("function _latin1FromBytes", aud_start)
    aud_fn = eng_src[aud_start:aud_end]
    assert "decodedBuffer" not in aud_fn
    assert "parseTimecodeToSeconds(options.trimStart)" in aud_fn

    # app.js 接線本地零上傳 PDF 體檢與 SVG 強制本地多圖合 PDF
    assert "inspectPdfFileLocally" in app_src
    assert "PDF 本地即時體檢（0% VPS・零上傳）" in app_src
    assert "hasSvgImg" in app_src
