"""Stage 125: LLM 模組零重型預載、混淆 IP/CRLF/模型路徑注入 SSRF 防護與暫存符號連結安全清理。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from app.config import settings as default_settings
from app.converters import llm_vision
from app.storage import TempStorageManager

ROOT = Path(__file__).resolve().parent.parent


def test_importing_llm_vision_and_validating_url_loads_zero_heavy_modules():
    """匯入 llm_vision 並執行 validate_llm_base_url 不得把 pymupdf / PIL / docx 載入常駐記憶體。"""
    code = """
import json, sys
from app.converters.llm_vision import validate_llm_base_url
validate_llm_base_url("https://api.openai.com/v1", allow_private_hosts=False)
heavy = ["pymupdf", "fitz", "PIL", "docx", "rapidocr", "onnxruntime", "numpy", "cv2"]
loaded = [m for m in heavy if m in sys.modules]
print(json.dumps({"loaded": loaded}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["loaded"] == [], f"Unexpected heavy modules loaded by llm_vision: {payload['loaded']}"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://2852039166/latest/meta-data",  # 十進位 169.254.169.254
        "http://2130706433/v1",  # 十進位 127.0.0.1
        "http://0x7f000001/v1",  # 十六進位 127.0.0.1
        "http://0177.0.0.1/v1",  # 八進位 127.0.0.1
        "http://127.1/v1",  # 簡寫 IPv4
        "https://api.openai.com/v1\r\nX-Inject: 1",  # CRLF
    ],
)
def test_validate_llm_base_url_blocks_obfuscated_ips_and_crlf(bad_url: str):
    with pytest.raises(ValueError):
        llm_vision.validate_llm_base_url(bad_url, allow_private_hosts=False)
    with pytest.raises(ValueError):
        llm_vision.validate_llm_base_url(bad_url, allow_private_hosts=True)


def test_validate_llm_base_url_blocks_ipv6_zone_id_from_dns(monkeypatch):
    """DNS 回傳帶 %eth0 區段尾碼的 link-local IPv6 時絕不可因解析例外而漏檢。"""
    def fake_getaddrinfo(host, port, type=0):
        return [(10, 1, 6, "", ("fe80::1%eth0", port, 0, 2))]

    monkeypatch.setattr(llm_vision.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ValueError, match="SSRF"):
        llm_vision.validate_llm_base_url("https://evil-rebind.example.com/v1", allow_private_hosts=False)


def test_resolve_llm_config_blocks_model_path_injection_and_key_crlf():
    """攔截模型名稱路徑穿越／查詢注入與 API Key 換行標頭注入，同時放行合法模型識別碼。"""
    for bad_model in ("../../admin", "gemini-2.5?key=evil", "gpt-4o#frag", "gpt-4o\r\nX-A: 1", "bad model"):
        with pytest.raises(ValueError, match="模型名稱"):
            llm_vision.resolve_llm_config(
                {"provider": "gemini", "api_key": "valid-key", "model": bad_model},
                allow_server_fallback=False,
            )

    with pytest.raises(ValueError, match="API Key"):
        llm_vision.resolve_llm_config(
            {"provider": "openai", "api_key": "sk-test\r\nX-Evil: 1", "model": "gpt-4o-mini"},
            allow_server_fallback=False,
        )

    for ok_model in (
        "gpt-4o-mini",
        "models/gemini-2.5-flash",
        "claude-3-5-sonnet-20241022",
        "qwen/qwen2.5-vl-72b-instruct:free",
    ):
        cfg = llm_vision.resolve_llm_config(
            {"provider": "openai", "api_key": "sk-ok", "model": ok_model},
            allow_server_fallback=False,
        )
        assert cfg.model == ok_model


def test_storage_sweep_and_purge_unlink_directory_symlinks_without_touching_target(tmp_path: Path):
    """暫存目錄若出現指向外部目錄的符號連結，sweep_expired 與 purge_all 必須只移除連結本身而不刪外部目標。"""
    outside = tmp_path / "outside_important"
    outside.mkdir()
    precious = outside / "keep.txt"
    precious.write_text("DO NOT DELETE", encoding="utf-8")

    cfg = replace(default_settings, temp_dir=tmp_path / "tmp_work")
    storage = TempStorageManager(cfg=cfg)
    storage.ensure_dir()

    link1 = storage.temp_dir / "sym_expired"
    os.symlink(outside, link1, target_is_directory=True)
    assert link1.is_symlink()

    removed_sweep = storage.sweep_expired(ttl_override_seconds=0)
    assert removed_sweep >= 1
    assert not link1.exists() and not link1.is_symlink()
    assert precious.is_file() and precious.read_text(encoding="utf-8") == "DO NOT DELETE"

    link2 = storage.temp_dir / "sym_purge"
    os.symlink(outside, link2, target_is_directory=True)
    assert link2.is_symlink()

    removed_purge = storage.purge_all()
    assert removed_purge >= 1
    assert not link2.exists() and not link2.is_symlink()
    assert precious.is_file() and precious.read_text(encoding="utf-8") == "DO NOT DELETE"
