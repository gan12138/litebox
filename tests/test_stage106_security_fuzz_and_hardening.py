"""Stage 106 回歸測試：後端路由深度資安模糊測試、超長密碼防 DoS、NaN/Inf 浮點清洗、BiDi 標頭防護與 PDF 輸出副檔名一致性。"""

from __future__ import annotations

import io
import math
import time
from pathlib import Path

import pymupdf as fitz
from fastapi.testclient import TestClient

from app.db import hash_password, verify_password
from app.main import _build_content_disposition, _safe_finite_float, app
from app.runtime_config import _is_local_llm_url


def _make_minimal_pdf_bytes(text: str = "LiteBox Stage 106 Test") -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((36, 60), text, fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def test_stage106_verify_password_blocks_giant_dos_payload_instantly() -> None:
    """超長密碼（如 1 MB）與含 NUL 位元組密碼應立刻拒絕，杜絕 1C1G VPS PBKDF2 CPU DoS。"""
    stored = hash_password("SecurePass123!")
    assert verify_password("SecurePass123!", stored) is True
    assert verify_password("WrongPass123!", stored) is False
    assert verify_password("SecurePass123!\x00", stored) is False

    giant_pw = "A" * (1024 * 1024)
    t0 = time.perf_counter()
    ok = verify_password(giant_pw, stored)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert ok is False
    assert elapsed_ms < 20.0, f"Giant password took too long: {elapsed_ms:.1f}ms"


def test_stage106_content_disposition_strips_bidi_rlo_and_control_chars() -> None:
    """Content-Disposition 必須同時濾除雙向文字覆寫字元（U+202E 等）與控制字元，阻斷副檔名視覺偽裝。"""
    malicious = "report_\u202efdp.exe\r\nX-Injected: 1\x07\u2066.pdf"
    header = _build_content_disposition(malicious)
    assert "\r" not in header and "\n" not in header
    assert "%E2%80%AE" not in header.upper()
    assert "%E2%81%A6" not in header.upper()
    assert "%07" not in header.upper()
    assert header.startswith('attachment; filename="')
    assert "filename*=UTF-8''" in header


def test_stage106_safe_finite_float_and_exact_local_llm_hostname() -> None:
    """驗證浮點邊界過濾 NaN/Inf/bool，以及本地 LLM URL 僅依主機名稱精確判斷而非子字串。"""
    assert _safe_finite_float(float("nan"), 1.0, 0.5, 2.0) == 1.0
    assert _safe_finite_float(float("inf"), 1.0, 0.5, 2.0) == 1.0
    assert _safe_finite_float(float("-inf"), 0.22, 0.05, 0.9) == 0.22
    assert _safe_finite_float(True, 0.22, 0.05, 0.9) == 0.22
    assert _safe_finite_float(99.0, 1.0, 0.5, 2.0) == 2.0
    assert _safe_finite_float(-5.0, 0.0, -24.0, 24.0) == -5.0

    assert _is_local_llm_url("http://127.0.0.1:11434/v1") is True
    assert _is_local_llm_url("http://localhost:8000/v1") is True
    assert _is_local_llm_url("http://host.docker.internal:11434/v1") is True
    # 惡意外部網址於查詢參數或路徑偷渡 localhost 字樣，絕對不可誤判為本機端點
    assert _is_local_llm_url("https://evil.example.com/?x=localhost") is False
    assert _is_local_llm_url("https://localhost.evil.example.com/v1") is False
    assert _is_local_llm_url("https://evil.example.com/127.0.0.1") is False


def test_stage106_e2e_adversarial_uploads_nan_floats_and_pdf_target_ext() -> None:
    """端對端驗證惡意上傳攔截、NaN/Inf 浮點安全入隊與 3 項 PDF 工具初始 target_ext 一致性。"""
    pdf_bytes = _make_minimal_pdf_bytes()
    with TestClient(app) as client:
        # 1. 不變量：.zip 與 .md 上傳至 /api/jobs 必須回傳 400
        for bad_name, content in [
            ("archive.zip", b"PK\x03\x04fakezip"),
            ("notes.md", b"# Hello Markdown"),
            ("empty.pdf", b""),
            ("fake.pdf", b"not a real pdf header at all"),
            ("bom_php.txt", b"\xef\xbb\xbf<?php system('id'); ?>"),
        ]:
            resp = client.post(
                "/api/jobs",
                files={"file": (bad_name, io.BytesIO(content), "application/octet-stream")},
                data={"action": "convert", "target_format": "pdf"},
            )
            assert resp.status_code == 400, f"{bad_name} expected 400, got {resp.status_code}: {resp.text}"

        # 2. /api/llm/test 帶入偽裝 localhost 查詢參數＋空 api_key，不得被誤當成本地 BYOK
        r_llm = client.post(
            "/api/llm/test",
            json={
                "provider": "openai",
                "base_url": "https://evil.example.com/?next=localhost",
                "api_key": "",
                "model": "gpt-4o-mini",
            },
        )
        assert r_llm.status_code in (400, 403), f"Expected 400/403, got {r_llm.status_code}: {r_llm.text}"

        # 3. /api/pdf-tools 傳入 NaN/Inf 浮點與檢驗 extract_tables_csv / extract_toc_links / search_text 初始 target_ext
        for tool_name, expected_ext in [
            ("extract_tables_csv", "csv"),
            ("extract_toc_links", "txt"),
            ("search_text", "txt"),
        ]:
            r_pdf = client.post(
                "/api/pdf-tools",
                files=[("files", ("sample.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
                data={
                    "tool": tool_name,
                    "watermark_opacity": "nan",
                    "stamp_scale": "inf",
                    "search_terms": "LiteBox",
                },
            )
            assert r_pdf.status_code == 202, f"{tool_name} failed: {r_pdf.status_code} {r_pdf.text}"
            job_data = r_pdf.json()["job"]
            assert job_data["target_ext"] == expected_ext
            jid = job_data["id"]

            # 輪詢至完成並清除，不留排隊上限佔用
            for _ in range(40):
                st = client.get(f"/api/jobs/{jid}").json()["job"]["status"]
                if st in ("done", "error", "cancelled"):
                    break
                time.sleep(0.05)
            client.delete(f"/api/jobs/{jid}")

        # 4. /api/jobs 傳入 NaN/Inf 浮點參數不應造成 JSON 500 崩潰
        r_nan = client.post(
            "/api/jobs",
            files={"file": ("doc.txt", io.BytesIO(b"hello stage 106"), "text/plain")},
            data={
                "action": "convert",
                "target_format": "pdf",
                "audio_speed": "nan",
                "audio_fade": "inf",
                "audio_gain_db": "-inf",
                "video_speed": "nan",
                "target_size_mb": "inf",
            },
        )
        assert r_nan.status_code == 202, r_nan.text
        jid2 = r_nan.json()["job"]["id"]
        for _ in range(40):
            st = client.get(f"/api/jobs/{jid2}").json()["job"]["status"]
            if st in ("done", "error", "cancelled"):
                break
            time.sleep(0.05)
        client.delete(f"/api/jobs/{jid2}")

        # 5. 多檔 PDF 失敗時（第 2 檔為假 PDF），確認回傳 400 且未遺留孤兒暫存資料夾
        from app.storage import storage_manager

        before_dirs = {p.name for p in storage_manager.temp_dir.iterdir() if p.is_dir()} if storage_manager.temp_dir.exists() else set()
        r_bad_multi = client.post(
            "/api/pdf-tools",
            files=[
                ("files", ("good.pdf", io.BytesIO(pdf_bytes), "application/pdf")),
                ("files", ("corrupt.pdf", io.BytesIO(b"NOT_A_PDF"), "application/pdf")),
            ],
            data={"tool": "merge"},
        )
        assert r_bad_multi.status_code == 400
        after_dirs = {p.name for p in storage_manager.temp_dir.iterdir() if p.is_dir()} if storage_manager.temp_dir.exists() else set()
        assert after_dirs == before_dirs
