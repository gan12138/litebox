"""Stage 34 全管線即時中止（OCR/Office 子行程）與 Vision LLM 退避重試／逐頁中止測試。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import patch

import fitz
import httpx
import pytest

from app.queue_manager import JobCancelledError, JobRecord


def _dummy_job(tmp_path: Path) -> JobRecord:
    p = tmp_path / "dummy.pdf"
    p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return JobRecord(
        id="c" * 16,
        category="document",
        action="convert",
        original_filename="dummy.pdf",
        source_ext="pdf",
        target_ext="docx",
        original_size=16,
        job_dir=tmp_path,
        input_path=p,
    )


def test_stage34_doc_run_cmd_immediate_cancel_kills_subprocess(tmp_path: Path):
    """驗證 doc_conv._run_cmd（供 LibreOffice / Ghostscript / textutil 共用）在收到取消訊號時於 1 秒內殺除子行程。"""
    import sys
    from app.converters.doc_conv import _run_cmd

    job = _dummy_job(tmp_path)

    def _cancel_soon():
        time.sleep(0.2)
        job.request_cancel()

    t = threading.Thread(target=_cancel_soon, daemon=True)
    t.start()
    t0 = time.monotonic()
    with pytest.raises(JobCancelledError):
        _run_cmd([sys.executable, "-c", "import time; time.sleep(30)"], timeout=15, job=job)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0, f"子行程未即時中止，耗時 {elapsed:.2f}s"


def test_stage34_ocr_subprocess_cancels_immediately_when_job_cancelled(tmp_path: Path):
    """驗證 _run_ocr_subprocess 會在任務預先取消或執行中取消時立刻拋出 JobCancelledError。"""
    from app.converters.pdf_word import _run_ocr_subprocess

    job = _dummy_job(tmp_path)
    job.request_cancel()
    with pytest.raises(JobCancelledError):
        _run_ocr_subprocess(job.input_path, [0], tmp_path, job=job)


def test_stage34_llm_retry_on_429_and_no_retry_on_401():
    """驗證 Vision LLM 遇 429 限流時自動退避重試成功，遇 401 權限錯誤則立刻失敗不浪費重試。"""
    from app.converters.llm_vision import LLMConfig, call_vision_llm

    cfg = LLMConfig(
        provider="openai",
        base_url="https://api.openai.com/v1",
        api_key="sk-test-dummy",
        model="gpt-4.1-mini",
        timeout_seconds=10,
        max_pages=10,
    )

    # 1. 第 1 次 429 + Retry-After: 0.2，第 2 次 200 → 自動恢復成功
    calls = {"n": 0}

    def _fake_post_429_then_ok(self, url, **kwargs):
        calls["n"] += 1
        req = httpx.Request("POST", url)
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.2"}, text="rate limited", request=req)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "<p>Recovered OK</p>"}}]},
            request=req,
        )

    with patch.object(httpx.Client, "post", _fake_post_429_then_ok):
        out = call_vision_llm(cfg, "hello", max_retries=2)
    assert out == "<p>Recovered OK</p>"
    assert calls["n"] == 2

    # 2. 永久 401 驗證錯誤：不可重試（呼叫次數嚴格為 1）
    calls_401 = {"n": 0}

    def _fake_post_401(self, url, **kwargs):
        calls_401["n"] += 1
        req = httpx.Request("POST", url)
        return httpx.Response(401, text="invalid key", request=req)

    with patch.object(httpx.Client, "post", _fake_post_401):
        with pytest.raises(RuntimeError, match="401"):
            call_vision_llm(cfg, "hello", max_retries=2)
    assert calls_401["n"] == 1


def test_stage34_llm_pdf_stops_calling_api_after_cancel_and_tracks_progress(tmp_path: Path):
    """驗證多頁 PDF 在第 1 頁完成後收到中止訊號時，立刻停止第 2–4 頁 AI 呼叫節省 Token。"""
    from app.converters.llm_vision import convert_pdf_to_docx_via_llm

    pdf_path = tmp_path / "multi.pdf"
    doc = fitz.open()
    for i in range(4):
        doc.new_page().insert_text((50, 80), f"Page {i + 1}")
    doc.save(str(pdf_path))
    doc.close()

    job = _dummy_job(tmp_path)
    out_docx = tmp_path / "out.docx"
    seen_calls = {"n": 0}

    def _fake_call(cfg, prompt, image_bytes=None, mime="image/jpeg", *, job=None, max_retries=2):
        seen_calls["n"] += 1
        # 第 1 頁執行中模擬使用者按下中止按鈕
        if job is not None:
            job.request_cancel()
        return "<p>Page 1 restored</p>"

    override = {
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-test-dummy",
        "model": "gpt-4.1-mini",
    }
    with patch("app.converters.llm_vision.call_vision_llm", side_effect=_fake_call):
        with pytest.raises(JobCancelledError):
            convert_pdf_to_docx_via_llm(
                pdf_path,
                out_docx,
                llm_override=override,
                allow_server_fallback=False,
                job=job,
            )

    assert seen_calls["n"] == 1, f"取消後仍繼續呼叫了 {seen_calls['n']} 次 API！"
    assert job.progress_pct is not None and job.progress_pct >= 10
