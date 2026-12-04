"""Stage 97 回歸測試：修復 .amr 語音檔遭 #! 誤殺、補齊 caf/aiff/flv/wmv 檔頭、lstat symlink 防護與佇列去敏／收口加固。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.queue_manager import JobRecord, SerialJobQueue
from app.storage import TempStorageManager, validate_file_magic


def test_amr_magic_allowed_while_shell_script_blocked(tmp_path: Path) -> None:
    amr_nb = tmp_path / "voice.amr"
    amr_nb.write_bytes(b"#!AMR\n\x3c\x55\xaa\x00" * 4)
    validate_file_magic(amr_nb, "amr")

    amr_wb = tmp_path / "voice_wb.amr"
    amr_wb.write_bytes(b"#!AMR-WB\n\x12\x34\x56\x78" * 4)
    validate_file_magic(amr_wb, "amr")

    evil_sh = tmp_path / "fake.amr"
    evil_sh.write_bytes(b"#!/bin/sh\necho pwned\n")
    with pytest.raises(ValueError, match="可執行檔或腳本"):
        validate_file_magic(evil_sh, "amr")

    bad_amr = tmp_path / "plain.amr"
    bad_amr.write_bytes(b"just plain text")
    with pytest.raises(ValueError, match="AMR"):
        validate_file_magic(bad_amr, "amr")

    # 同步驗證 POST /api/jobs 接收合法 .amr 檔頭時回 202（不再於上傳階段誤殺回 400）
    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "owner_admin", "password": "OwnerSecret123!"},
        ).status_code == 200
        res = client.post(
            "/api/jobs",
            files={"file": ("memo.amr", amr_nb.read_bytes(), "audio/amr")},
            data={"action": "convert", "target_format": "mp3", "options_json": "{}"},
        )
        assert res.status_code == 202, res.text


def test_caf_aiff_flv_wmv_magic_validation(tmp_path: Path) -> None:
    valid_samples = {
        "caf": b"caff\x00\x01\x00\x00desc\x00\x00\x00\x00",
        "aiff": b"FORM\x00\x00\x00\x20AIFFCOMM\x00\x00",
        "aif": b"FORM\x00\x00\x00\x20AIFCCOMM\x00\x00",
        "flv": b"FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00",
        "wmv": b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c",
    }
    for ext, payload in valid_samples.items():
        ok_p = tmp_path / f"ok.{ext}"
        ok_p.write_bytes(payload)
        validate_file_magic(ok_p, ext)

        bad_p = tmp_path / f"bad.{ext}"
        bad_p.write_bytes(b"NOT_A_VALID_MEDIA_FILE_HEADER_123456")
        with pytest.raises(ValueError):
            validate_file_magic(bad_p, ext)


def test_temp_usage_ignores_symlink_target_size(tmp_path: Path) -> None:
    outside = tmp_path / "outside_huge.bin"
    outside.write_bytes(b"X" * 200_000)

    class _FakeCfg:
        temp_dir = tmp_path / "temp_root"
        max_file_size_mb = 10
        max_file_size_bytes = 10 * 1024 * 1024
        max_temp_dir_bytes = 50 * 1024 * 1024
        max_temp_dir_mb = 50
        min_free_disk_bytes = 1024
        min_free_disk_mb = 1
        file_ttl_minutes = 20
        file_ttl_seconds = 1200
        job_timeout_seconds = 60

    mgr = TempStorageManager(cfg=_FakeCfg())  # type: ignore[arg-type]
    jdir = mgr.create_job_dir("abcdef1234567890")
    link = jdir / "evil_link.bin"
    link.symlink_to(outside)

    # lstat 只計 symlink 自身極小長度，絕不跟隨把外部 200 KB 算入暫存用量
    used = mgr.get_temp_usage_bytes()
    assert used < 10_000, f"expected symlink not followed, got {used}"


def test_queue_error_sanitization_and_zero_remaining_on_failed_job(tmp_path: Path) -> None:
    class _FakeCfg:
        temp_dir = tmp_path / "tmp"
        max_queue_size = 6
        queue_mode = "priority"
        queue_public_status = True
        file_ttl_minutes = 20
        file_ttl_seconds = 1200
        job_timeout_seconds = 10

    cfg = _FakeCfg()
    mgr = TempStorageManager(cfg=cfg)  # type: ignore[arg-type]
    q = SerialJobQueue(cfg=cfg, storage=mgr)  # type: ignore[arg-type]

    jid = "a1b2c3d4e5f60708"
    jdir = mgr.create_job_dir(jid)
    inp = jdir / "bad.bin"
    inp.write_bytes(b"123")
    rec = JobRecord(
        id=jid,
        category="document",
        action="convert",
        original_filename="bad.bin",
        source_ext="txt",
        target_ext="pdf",
        original_size=3,
        job_dir=jdir,
        input_path=inp,
        options={"pdf_password": "secret", "llm_config": {"api_key": "sk-1"}},
    )

    # 1. 路徑去敏涵蓋 Docker /app/data/tmp、/Users、/home 與 resolve()
    san = q._sanitize_job_error(
        f"Failed at {jdir.resolve()}/in.pdf and /app/data/tmp/x/a.pdf and /Users/alice/priv.txt",
        rec,
    )
    assert "/app/data/tmp" not in san
    assert "/Users/alice" not in san
    assert str(jdir.resolve()) not in san
    assert "<temp>" in san

    # 2. 失敗任務結束後 remaining_seconds 必須歸零且機密已抹除
    async def _run_failed():
        q.start(lambda _job: (_ for _ in ()).throw(RuntimeError("boom at /home/vps/secret.bin")))
        try:
            q.enqueue(rec)
            for _ in range(60):
                if rec.status in ("done", "error", "cancelled"):
                    break
                await asyncio.sleep(0.02)
        finally:
            await q.stop()

    asyncio.run(_run_failed())
    assert rec.status == "error"
    assert "/home/vps" not in (rec.error or "")
    assert rec.to_dict()["remaining_seconds"] == 0
    assert "pdf_password" not in rec.options
    assert "llm_config" not in rec.options
