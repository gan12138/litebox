"""Stage 146: 最終 v3.5.0 發布簽核 — 設定載入／路徑防禦與文件相對連結完整度驗證。"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.config import _load_dotenv, _normalize_admin_path

ROOT = Path(__file__).resolve().parent.parent


def test_normalize_admin_path_blocks_reserved_and_malformed_paths() -> None:
    assert _normalize_admin_path("/console-9527") == "/console-9527"
    assert _normalize_admin_path("ops_panel/") == "/ops_panel"
    for bad in ("/", "/api", "/api/users", "/static", "/static/app.js", "/sw.js", "/manifest.json", "//evil", "/../etc"):
        assert _normalize_admin_path(bad) == "/admin", f"{bad} 應安全回退至 /admin"


def test_load_dotenv_preserves_password_hash_and_strips_inline_comments(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        '\ufeff# comment\n'
        'export LITEBOX_TEST_PW="sec#ret!123"\n'
        'LITEBOX_TEST_HASH=abc#def   # trailing comment\n'
        'LITEBOX_TEST_PORT=8080 # inline note\n',
        encoding="utf-8",
    )
    for k in ("LITEBOX_TEST_PW", "LITEBOX_TEST_HASH", "LITEBOX_TEST_PORT"):
        monkeypatch.delenv(k, raising=False)
    _load_dotenv(env_file)
    assert os.environ["LITEBOX_TEST_PW"] == "sec#ret!123"
    assert os.environ["LITEBOX_TEST_HASH"] == "abc#def"
    assert os.environ["LITEBOX_TEST_PORT"] == "8080"


def test_all_project_docs_have_zero_broken_relative_links() -> None:
    docs = [
        ROOT / "README.md",
        ROOT / "README.zh-TW.md",
        ROOT / ".agents" / "skills" / "litebox-project" / "SKILL.md",
        ROOT / ".agents" / "skills" / "litebox-project" / "references" / "architecture-and-pitfalls.md",
    ]
    broken: list[tuple[str, str]] = []
    for d in docs:
        text = d.read_text(encoding="utf-8")
        for m in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", text):
            href = m.group(1).strip()
            if href.startswith(("http://", "https://", "#", "mailto:")):
                continue
            target = (d.parent / href.split("#")[0]).resolve()
            if not target.exists():
                broken.append((str(d.relative_to(ROOT)), href))
    assert not broken, f"文件含斷鏈：{broken}"
