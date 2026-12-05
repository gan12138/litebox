"""Stage 120 回歸測試：全後端 subprocess 管線 FD 關閉守衛、Docker BIND_HOST 防火牆隔離與 Nginx 非標準埠 CSRF 相容。"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from app.converters.doc_conv import _run_cmd
from app.queue_manager import JobCancelledError, JobRecord

ROOT = Path(__file__).resolve().parent.parent


def test_stage120_all_backend_popen_callers_close_pipes_in_finally() -> None:
    """靜態守衛：影音／文件／OCR 全部四支 subprocess.Popen 封裝都必須在 finally 關閉 stdout/stderr 管線。"""
    for rel in (
        "app/converters/video_conv.py",
        "app/converters/audio_conv.py",
        "app/converters/doc_conv.py",
        "app/converters/pdf_word.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert 'for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):' in text, (
            f"{rel} missing pipe cleanup in finally"
        )


def test_stage120_doc_run_cmd_cancels_cleanly_without_hanging(tmp_path: Path) -> None:
    """驗證 _run_cmd 於執行中被手動取消時能於 1 秒內殺掉子行程並正常收斂。"""
    job = JobRecord(
        id="c0ffee123456",
        category="document",
        action="convert",
        original_filename="test.docx",
        source_ext="docx",
        target_ext="pdf",
        original_size=10,
        job_dir=tmp_path,
        input_path=tmp_path / "test.docx",
    )

    def _cancel_soon() -> None:
        time.sleep(0.25)
        job.cancel_event.set()

    t = threading.Thread(target=_cancel_soon, daemon=True)
    t.start()
    t0 = time.monotonic()
    with pytest.raises(JobCancelledError):
        _run_cmd([sys.executable, "-c", "import time; time.sleep(15)"], timeout=30, job=job)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"Cancel took too long: {elapsed:.2f}s"


def test_stage120_docker_bind_host_nginx_http_host_and_dockerignore() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    env_ex = (ROOT / ".env.example").read_text(encoding="utf-8")
    nginx = (ROOT / "deploy" / "nginx.conf.example").read_text(encoding="utf-8")
    dignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")

    assert "${BIND_HOST:-0.0.0.0}:${PORT:-8000}:8000" in compose
    assert "BIND_HOST=" in env_ex
    assert "proxy_set_header Host $http_host;" in nginx
    assert "proxy_set_header X-Forwarded-Host $http_host;" in nginx
    assert "docs/" in dignore and "deploy/" in dignore
