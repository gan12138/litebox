from __future__ import annotations

import io
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthManager
from app.config import Settings, settings as base_settings
from app.converters.doc_conv import _compress_ooxml
from app.converters.llm_vision import validate_llm_base_url
from app.main import app
from app.queue_manager import JobCancelledError, job_queue
from app.storage import validate_file_magic
from app.system_health import get_system_health


@pytest.fixture(scope="module")
def admin_client():
    with TestClient(app) as c:
        res = c.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!", "admin_only": True},
        )
        assert res.status_code == 200, res.text
        yield c


def test_security_headers_and_csrf_origin_guard(admin_client: TestClient):
    r = admin_client.get("/")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "same-origin"
    assert "content-security-policy" in r.headers

    # 跨站 Origin 呼叫可變 API 必須被 403 攔截
    r_csrf = admin_client.post(
        "/api/storage/purge",
        headers={"Origin": "https://evil-attacker.example"},
    )
    assert r_csrf.status_code == 403
    assert "跨站" in r_csrf.json()["detail"]

    # 同源 Origin（對應 TestClient 預設 host=testserver）應正常通過
    r_ok = admin_client.post(
        "/api/storage/purge",
        headers={"Origin": "http://testserver"},
    )
    assert r_ok.status_code == 200


def test_trusted_proxy_ip_anti_spoofing():
    from dataclasses import replace

    cfg_auto = replace(base_settings, trust_proxy_headers="auto")
    am_auto = AuthManager(cfg=cfg_auto)

    # 公網直接連線（非私網 / 非 loopback）夾帶偽造 X-Forwarded-For 時必須忽略
    req_public_spoof = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.50"),
        headers={"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"},
    )
    assert am_auto.client_ip(req_public_spoof) == "198.51.100.50"

    # 本機 Nginx / Docker 私網代理轉發則信任 X-Forwarded-For
    req_local_proxy = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "203.0.113.99, 127.0.0.1"},
    )
    assert am_auto.client_ip(req_local_proxy) == "203.0.113.99"

    req_docker_proxy = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.2"),
        headers={"x-real-ip": "203.0.113.77"},
    )
    assert am_auto.client_ip(req_docker_proxy) == "203.0.113.77"

    # never 模式下即使來自本機代理也絕不信任轉發標頭
    am_never = AuthManager(cfg=replace(base_settings, trust_proxy_headers="never"))
    assert am_never.client_ip(req_local_proxy) == "127.0.0.1"


def test_ssrf_protection_on_llm_base_url():
    # 雲端中繼資料位址不論是否允許私網一律封鎖
    for meta_url in (
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
    ):
        with pytest.raises(ValueError):
            validate_llm_base_url(meta_url, allow_private_hosts=False)
        with pytest.raises(ValueError):
            validate_llm_base_url(meta_url, allow_private_hosts=True)

    # 非管理員 BYOK（allow_private_hosts=False）封鎖 loopback 與 RFC1918 私網
    for priv_url in (
        "http://127.0.0.1:11434/v1",
        "http://localhost:8000/api/admin/overview",
        "http://10.0.0.5:8080/v1",
        "http://192.168.1.1/v1",
        "http://host.docker.internal:11434/v1",
    ):
        with pytest.raises(ValueError):
            validate_llm_base_url(priv_url, allow_private_hosts=False)

    # 管理員 / 伺服器預設設定允許本機 Ollama
    validate_llm_base_url("http://127.0.0.1:11434/v1", allow_private_hosts=True)
    validate_llm_base_url("https://api.openai.com/v1", allow_private_hosts=False)


def test_file_magic_validation_and_ooxml_zip_bomb_defense(admin_client: TestClient, tmp_path: Path):
    # 1. 偽造可執行檔 / HTML 腳本改名為 .pdf 或 .png 必須回 400
    r_html = admin_client.post(
        "/api/jobs",
        files={"file": ("fake.pdf", b"<!DOCTYPE html><html><script>alert(1)</script></html>", "application/pdf")},
        data={"action": "compress"},
    )
    assert r_html.status_code == 400
    assert "攔截" in r_html.json()["detail"] or "PDF" in r_html.json()["detail"]

    r_elf = admin_client.post(
        "/api/jobs",
        files={"file": ("evil.png", b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64, "image/png")},
        data={"action": "convert", "target_format": "jpg"},
    )
    assert r_elf.status_code == 400

    # 2. 直接測試魔術字檢查器
    bad_docx = tmp_path / "broken.docx"
    bad_docx.write_bytes(b"not a zip file at all")
    with pytest.raises(ValueError):
        validate_file_magic(bad_docx, "docx")

    # 3. 測試 OOXML 路徑穿越與超大解壓炸彈防禦
    traversal_zip = tmp_path / "traversal.docx"
    with zipfile.ZipFile(traversal_zip, "w") as zf:
        zf.writestr("../../etc/passwd", "root:x:0:0:")
    with pytest.raises(ValueError, match="路徑穿越"):
        _compress_ooxml(traversal_zip, tmp_path / "out1.docx", "balanced")

    # 構造高度壓縮的全零資料流（> 256 MB 解壓大小，僅數百 KB 磁碟佔用）觸發 ZIP 炸彈攔截
    bomb_zip = tmp_path / "bomb.docx"
    zero_chunk = b"\x00" * (16 * 1024 * 1024)  # 16 MB 單塊
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for idx in range(18):  # 18 * 16 MB = 288 MB > 256 MB 上限
            zf.writestr(f"word/media/pad_{idx}.bin", zero_chunk)
    with pytest.raises(ValueError, match="壓縮炸彈|超過安全上限"):
        _compress_ooxml(bomb_zip, tmp_path / "out2.docx", "balanced")


def test_running_job_cancellation_and_system_health_telemetry(admin_client: TestClient, monkeypatch):
    # 1. 驗證系統健康度遙測（無 psutil 依賴、確認主行程未載入 OCR）
    health = get_system_health()
    assert health["process_rss_mb"] > 0
    assert health["cpu_count"] >= 1
    assert health["ocr_isolated"] is True

    ov = admin_client.get("/api/admin/overview")
    assert ov.status_code == 200
    assert "system_health" in ov.json()
    assert ov.json()["system_health"]["ocr_isolated"] is True

    # 2. 驗證正在執行的任務可透過 POST /api/jobs/{id}/cancel 即時中止並釋放單工排隊槽
    started = threading.Event()
    orig_exec = job_queue._executor_fn
    assert orig_exec is not None

    def _cancellable_exec(job):
        if job.original_filename == "long_task.png":
            started.set()
            deadline = time.time() + 10.0
            while time.time() < deadline:
                if job.is_cancelled():
                    raise JobCancelledError("任務已中止")
                time.sleep(0.05)
        return orig_exec(job)

    monkeypatch.setattr(job_queue, "_executor_fn", _cancellable_exec)

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 80, 180)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    r_sub = admin_client.post(
        "/api/jobs",
        files={"file": ("long_task.png", png_bytes, "image/png")},
        data={"action": "convert", "target_format": "jpg"},
    )
    assert r_sub.status_code == 202
    jid = r_sub.json()["job"]["id"]
    assert started.wait(timeout=5.0), "任務未啟動執行"

    r_cancel = admin_client.post(f"/api/jobs/{jid}/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["result"] == "running_cancelling"

    deadline = time.time() + 5.0
    final_status = None
    while time.time() < deadline:
        st = admin_client.get(f"/api/jobs/{jid}").json()["job"]["status"]
        if st in ("cancelled", "error", "done"):
            final_status = st
            break
        time.sleep(0.05)
    assert final_status == "cancelled"
