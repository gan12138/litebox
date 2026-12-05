"""Stage 123: 零重型套件載入之引擎能力偵測＋TTL 快取、反代 HTTPS Cookie 偵測與佇列清理強化。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from app.auth import AuthManager
from app.config import settings as default_settings
from app.converters import clear_capabilities_cache, detect_capabilities
from app.queue_manager import JobRecord, SerialJobQueue
from app.storage import TempStorageManager

ROOT = Path(__file__).resolve().parent.parent


def test_api_info_keeps_zero_heavy_modules_loaded_in_fresh_process():
    """真實獨立子行程驗證：啟動 app 並連打 5 次 /api/info 後，PIL / pillow_heif / pymupdf / rapidocr 仍 100% 未載入。"""
    code = """
import json, sys
from fastapi.testclient import TestClient
from app.main import app

with TestClient(app) as client:
    for _ in range(5):
        r = client.get("/api/info")
        assert r.status_code == 200, r.text
    eng = r.json()["capabilities"]["engines"]

heavy = ["PIL", "pillow_heif", "pymupdf", "fitz", "pdf2docx", "rapidocr", "onnxruntime", "numpy", "cv2", "docx", "pptx"]
loaded = [m for m in heavy if m in sys.modules]
print(json.dumps({"loaded": loaded, "engines": eng}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["loaded"] == [], f"Unexpected heavy modules loaded on /api/info: {payload['loaded']}"
    assert payload["engines"]["pillow_webp"] is True
    assert payload["engines"]["pillow_avif"] is True
    assert payload["engines"]["pillow_heif"] is True
    assert payload["engines"]["pymupdf"] is True
    assert payload["engines"]["pdf2docx"] is True


def test_detect_capabilities_ttl_cache_and_defensive_copy(monkeypatch):
    """驗證 detect_capabilities() 具備 TTL 快取、支援 force_refresh 且回傳獨立複本防外部污染。"""
    import app.converters as conv_mod

    clear_capabilities_cache()
    calls = {"n": 0}
    orig_find_ff = conv_mod.find_ffmpeg

    def counting_ff():
        calls["n"] += 1
        return orig_find_ff()

    monkeypatch.setattr(conv_mod, "find_ffmpeg", counting_ff)
    try:
        c1 = detect_capabilities()
        c2 = detect_capabilities()
        c3 = detect_capabilities()
        assert calls["n"] == 1
        assert c1 == c2 == c3

        # 外部竄改回傳 dict 不得影響快取
        c1["engines"]["ffmpeg"] = not c1["engines"]["ffmpeg"]
        c1["formats"]["image"]["inputs"].append("evil")
        c4 = detect_capabilities()
        assert c4["engines"]["ffmpeg"] == c2["engines"]["ffmpeg"]
        assert "evil" not in c4["formats"]["image"]["inputs"]

        # force_refresh 觸發重新探測
        detect_capabilities(force_refresh=True)
        assert calls["n"] == 2
    finally:
        clear_capabilities_cache()


def test_auth_is_https_supports_rfc7239_and_rejects_untrusted_public_peer():
    """受信任反代支援 X-Forwarded-Proto / X-Forwarded-Scheme / RFC 7239 Forwarded；公網直連偽造標頭必須拒絕。"""
    am = AuthManager(cfg=replace(default_settings, trust_proxy_headers="auto"))

    def make_req(peer: str, headers: dict[str, str], scheme: str = "http"):
        return SimpleNamespace(
            url=SimpleNamespace(scheme=scheme),
            client=SimpleNamespace(host=peer),
            headers={k.lower(): v for k, v in headers.items()},
        )

    assert am._is_https(make_req("127.0.0.1", {"X-Forwarded-Proto": "https"})) is True
    assert am._is_https(make_req("127.0.0.1", {"X-Forwarded-Scheme": "https"})) is True
    assert am._is_https(
        make_req("172.18.0.2", {"Forwarded": 'for=198.51.100.2;proto="https";host=box.example.com'})
    ) is True
    assert am._is_https(make_req("127.0.0.1", {"Forwarded": "for=1.2.3.4;proto=http"})) is False

    # 公網未受信任來源不可透過偽造標頭切換 HTTPS 判定
    assert am._is_https(make_req("203.0.113.9", {"X-Forwarded-Proto": "https"})) is False
    assert am._is_https(make_req("203.0.113.9", {"X-Forwarded-Scheme": "https"})) is False
    assert am._is_https(make_req("203.0.113.9", {"Forwarded": "proto=https"})) is False
    # 直連 TLS 仍判定為 True
    assert am._is_https(make_req("203.0.113.9", {}, scheme="https")) is True


def test_queue_purge_for_owner_scrubs_secrets_and_resets_expiry(tmp_path: Path):
    """purge_for_owner 必須同步抹除敏感選項並將過期時間歸零，且不波及其他擁有者。"""
    cfg = replace(default_settings, temp_dir=tmp_path / "tmp")
    storage = TempStorageManager(cfg=cfg)
    storage.ensure_dir()
    q = SerialJobQueue(cfg=cfg, storage=storage)

    jid1 = q.new_job_id()
    d1 = storage.create_job_dir(jid1)
    f1 = d1 / "in.pdf"
    f1.write_bytes(b"%PDF-1.4")
    job1 = JobRecord(
        id=jid1,
        category="document",
        action="pdf_tool",
        original_filename="a.pdf",
        source_ext="pdf",
        target_ext="pdf",
        original_size=8,
        job_dir=d1,
        input_path=f1,
        owner_id="user:1",
        status="done",
        expires_at=time.time() + 600,
        options={"pdf_password": "topsecret", "llm_config": {"api_key": "sk-test"}, "redact_terms": ["A123456789"]},
    )

    jid2 = q.new_job_id()
    d2 = storage.create_job_dir(jid2)
    f2 = d2 / "in2.pdf"
    f2.write_bytes(b"%PDF-1.4")
    job2 = JobRecord(
        id=jid2,
        category="document",
        action="pdf_tool",
        original_filename="b.pdf",
        source_ext="pdf",
        target_ext="pdf",
        original_size=8,
        job_dir=d2,
        input_path=f2,
        owner_id="user:2",
        status="done",
        expires_at=time.time() + 600,
    )

    q.jobs[jid1] = job1
    q.jobs[jid2] = job2

    removed = q.purge_for_owner("user:1")
    assert removed == 1
    assert job1.status == "deleted"
    assert job1.expires_at == 0.0
    assert "pdf_password" not in job1.options
    assert "llm_config" not in job1.options
    assert "redact_terms" not in job1.options
    assert not d1.exists()

    # user:2 完全不受影響
    assert job2.status == "done"
    assert d2.exists()
