"""Stage 141: 跨平台 Linux CI 測試相容性永久守護與 GHCR Docker Compose 安全強化對齊測試。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"


def test_every_jsc_test_file_guards_missing_macos_jsc_for_linux_ci() -> None:
    """確保所有參考 macOS JavaScriptCore (jsc) 的測試於 Linux CI（ubuntu-latest）不會硬拋 FileNotFoundError／AssertionError。"""
    offenders: list[str] = []
    for py_path in sorted(TESTS_DIR.glob("test_*.py")):
        if py_path.name == Path(__file__).name:
            continue
        src = py_path.read_text(encoding="utf-8")
        if "JavaScriptCore" not in src:
            continue
        if re.search(r"assert\s+.*(?:JSC|jsc).*\.(?:exists|is_file)\(\)", src):
            offenders.append(f"{py_path.name}: hard-asserts JSC exists")
            continue
        has_guard = (
            "pytest.skip" in src
            or "skipif" in src
            or "if not JSC_BIN.is_file():" in src
            or "if not Path(JSC).is_file():" in src
        )
        if not has_guard:
            offenders.append(f"{py_path.name}: missing skip/availability guard for macOS jsc")
    assert not offenders, f"以下測試在 Linux CI 缺少 macOS jsc 防護：{offenders}"


def test_docker_compose_ghcr_matches_1c1g_security_hardening() -> None:
    for fname in ("docker-compose.yml", "docker-compose.ghcr.yml"):
        raw = (ROOT / fname).read_text(encoding="utf-8")
        for required in (
            "init: true",
            "BIND_HOST:-0.0.0.0",
            "mem_limit: 850m",
            "memswap_limit: 1700m",
            "cpus: 0.90",
            "pids_limit: 128",
            "cap_drop:",
            "- ALL",
            "no-new-privileges:true",
            "litebox_db:/app/data/db",
            "method='HEAD'",
        ):
            assert required in raw, f"{fname} 缺少 1C1G 安全／可靠性設定：{required}"


def test_reverse_proxy_templates_preserve_host_and_large_upload_limits() -> None:
    nginx = (ROOT / "deploy" / "nginx.conf.example").read_text(encoding="utf-8")
    caddy = (ROOT / "deploy" / "Caddyfile.example").read_text(encoding="utf-8")
    assert "proxy_set_header Host $http_host;" in nginx
    assert "client_max_body_size 220m;" in nginx
    assert "max_size 220MB" in caddy
