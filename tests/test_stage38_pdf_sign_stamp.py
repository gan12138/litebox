"""Stage 38 PDF 電子簽名／透明圖章蓋印（sign_stamp）端對端驗證測試。"""
from __future__ import annotations

import io
import time

import fitz
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw


def _make_contract_pdf(pages: int = 3) -> bytes:
    doc = fitz.open()
    for i in range(1, pages + 1):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 100), f"CONTRACT_CLAUSE_PAGE_{i}", fontsize=16)
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_transparent_sig_png() -> bytes:
    """建立含透明四周留白與中央紅色簽名筆畫的 RGBA PNG。"""
    im = Image.new("RGBA", (300, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.line([(60, 75), (140, 40), (220, 80)], fill=(220, 38, 38, 255), width=6)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_stage38_pdf_sign_stamp_default_last_page_and_all_pages():
    from app.main import app

    pdf_bytes = _make_contract_pdf(3)
    sig_bytes = _make_transparent_sig_png()

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "owner_admin", "password": "OwnerSecret123!"}).status_code == 200

        # 1. 預設留空頁碼 → 應僅蓋印於最後一頁（第 3 頁），不影響第 1、2 頁
        r1 = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("contract.pdf", pdf_bytes, "application/pdf")),
                ("files", ("signature.png", sig_bytes, "image/png")),
            ],
            data={"tool": "sign_stamp", "stamp_position": "bottom-right", "stamp_scale": "0.24"},
        )
        assert r1.status_code == 202, r1.text
        jid1 = r1.json()["job"]["id"]
        deadline = time.time() + 15.0
        jd1 = None
        while time.time() < deadline:
            jd1 = client.get(f"/api/jobs/{jid1}").json()["job"]
            if jd1["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd1 and jd1["status"] == "done", jd1
        assert "右下角" in (jd1.get("note") or "")

        dl1 = client.get(f"/api/jobs/{jid1}/download")
        assert dl1.status_code == 200
        out1 = fitz.open(stream=dl1.content, filetype="pdf")
        try:
            assert len(out1) == 3
            assert len(out1[0].get_images()) == 0
            assert len(out1[1].get_images()) == 0
            assert len(out1[2].get_images()) >= 1
            assert "CONTRACT_CLAUSE_PAGE_3" in out1[2].get_text("text")
        finally:
            out1.close()

        # 2. page_range=all → 全部 3 頁皆蓋印
        r2 = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("contract.pdf", pdf_bytes, "application/pdf")),
                ("files", ("signature.png", sig_bytes, "image/png")),
            ],
            data={"tool": "sign_stamp", "page_range": "all", "stamp_position": "bottom-left", "stamp_scale": "0.18"},
        )
        assert r2.status_code == 202, r2.text
        jid2 = r2.json()["job"]["id"]
        deadline = time.time() + 15.0
        while time.time() < deadline:
            jd2 = client.get(f"/api/jobs/{jid2}").json()["job"]
            if jd2["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert jd2["status"] == "done", jd2
        out2 = fitz.open(stream=client.get(f"/api/jobs/{jid2}/download").content, filetype="pdf")
        try:
            for pno in range(3):
                assert len(out2[pno].get_images()) >= 1
        finally:
            out2.close()

        # 3. 缺少簽名檔或型別錯誤必回 400
        r_bad1 = client.post(
            "/api/pdf-tools",
            files=[("files", ("contract.pdf", pdf_bytes, "application/pdf"))],
            data={"tool": "sign_stamp"},
        )
        assert r_bad1.status_code == 400
        r_bad2 = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("contract.pdf", pdf_bytes, "application/pdf")),
                ("files", ("bad.txt", b"not an image", "text/plain")),
            ],
            data={"tool": "sign_stamp"},
        )
        assert r_bad2.status_code == 400
