"""Stage 40 Linux 1C1G cgroup v2/v1 Working-Set 記憶體估算、malloc_trim 與 Docker 防護測試。"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.system_health import _get_cgroup_memory, check_memory_pressure, trim_process_memory

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_stage40_cgroup_v2_subtracts_inactive_file_to_prevent_false_503(tmp_path: Path):
    """模擬 1C1G Linux Docker cgroup v2：850 MB 上限下 current=790 MB 但 inactive_file=500 MB，真實工作集僅 290 MB 不可誤判 503。"""
    mb = 1024 * 1024
    v2 = tmp_path / "cg2"
    v2.mkdir()
    (v2 / "memory.current").write_text(str(790 * mb))
    (v2 / "memory.max").write_text(str(850 * mb))
    (v2 / "memory.stat").write_text(f"anon {260 * mb}\nactive_file {30 * mb}\ninactive_file {500 * mb}\n")

    res = _get_cgroup_memory(v2_root=v2, v1_root=tmp_path / "missing_v1")
    assert res is not None
    working, limit = res
    assert working == 290 * mb
    assert limit == 850 * mb

    with patch("app.system_health._get_cgroup_memory", return_value=res):
        ok, msg = check_memory_pressure()
        assert ok is True and msg == ""


def test_stage40_cgroup_v1_real_pressure_triggers_graceful_503(tmp_path: Path):
    """模擬 cgroup v1 真實高記憶體壓力（810/850 MB = 95.3%，剩 40 MB），應優雅攔截避免 OOM Killer。"""
    mb = 1024 * 1024
    v1 = tmp_path / "cg1"
    v1.mkdir()
    (v1 / "memory.usage_in_bytes").write_text(str(820 * mb))
    (v1 / "memory.limit_in_bytes").write_text(str(850 * mb))
    (v1 / "memory.stat").write_text(f"total_inactive_file {10 * mb}\n")

    res = _get_cgroup_memory(v2_root=tmp_path / "missing_v2", v1_root=v1)
    assert res is not None
    assert res[0] == 810 * mb

    with patch("app.system_health._get_cgroup_memory", return_value=res):
        ok, msg = check_memory_pressure()
        assert ok is False
        assert "OOM" in msg


def test_stage40_trim_memory_and_docker_1c1g_hardening():
    """確認 trim_process_memory 跨平台安全執行，且 Dockerfile / docker-compose 維持所有 1C1G 保護參數。"""
    # macOS 回傳 False、Linux 回傳 bool，皆絕不拋例外
    assert isinstance(trim_process_memory(), bool)

    dockerfile = (ROOT_DIR / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MALLOC_ARENA_MAX=2" in dockerfile
    assert "--timeout-keep-alive" in dockerfile
    assert "--timeout-graceful-shutdown" in dockerfile
    assert "init: true" in compose
    assert "no-new-privileges:true" in compose
    assert "mem_limit: 850m" in compose
