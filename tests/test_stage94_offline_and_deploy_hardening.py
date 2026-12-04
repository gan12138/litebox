"""Stage 94 回歸測試：PWA 離線零算力橫幅、安全 URL 分頁切換、Docker CLI 入口與 1C1G 部署腳本／反代範本驗證。"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_vps_setup_script_syntax_and_special_char_password_safety(tmp_path: Path) -> None:
    script = ROOT / "deploy" / "vps-setup.sh"
    assert script.is_file()

    # 1. Bash 語法檢查零錯誤
    chk = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, timeout=10)
    assert chk.returncode == 0, chk.stderr

    # 2. 實測 set_env_kv 面對強密碼含 | & \ / $ 等 sed 殺手字元仍精確寫入且維持 0600 權限
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_SECRET_KEY=old\nADMIN_ENABLED=false\nADMIN_PASSWORD=changeme\n",
        encoding="utf-8",
    )
    os.chmod(env_file, 0o644)

    tricky_pw = r"P@ss|w0rd&123\test/ok$99"
    # 從腳本萃取 set_env_kv 函式實際執行
    text = script.read_text(encoding="utf-8")
    fn_start = text.index("set_env_kv()")
    fn_end = text.index("\n}\n", fn_start) + 3
    fn_code = text[fn_start:fn_end]

    proc = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            fn_code + '\nset_env_kv "ADMIN_PASSWORD" "$TEST_PW" "$TEST_FILE"\n',
        ],
        env={**os.environ, "TEST_PW": tricky_pw, "TEST_FILE": str(env_file)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    mode = stat.S_IMODE(env_file.stat().st_mode)
    assert mode == 0o600, oct(mode)
    lines = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines() if "=" in line)
    assert lines["ADMIN_PASSWORD"] == tricky_pw
    assert lines["APP_SECRET_KEY"] == "old"

    # 確認使用隱藏輸入 read -r -s 且持久化 swappiness
    assert "read -r -s -p" in text
    assert "99-litebox-swap.conf" in text


def test_dockerfile_cli_and_reverse_proxy_templates() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "/usr/local/bin/litebox" in dockerfile
    assert "from app.cli import main" in dockerfile
    assert "--workers\", \"1\"" in dockerfile
    assert "USER litebox" in dockerfile
    assert "method='HEAD'" in dockerfile

    caddy = (ROOT / "deploy" / "Caddyfile.example").read_text(encoding="utf-8")
    assert "220MB" in caddy
    assert "620s" in caddy
    assert "Strict-Transport-Security" in caddy

    nginx = (ROOT / "deploy" / "nginx.conf.example").read_text(encoding="utf-8")
    assert "client_max_body_size 220m;" in nginx
    assert "proxy_read_timeout 620s;" in nginx
    assert "proxy_request_buffering off;" in nginx
    assert "X-Forwarded-Proto" in nginx


def test_pwa_offline_banner_and_safe_url_tab_lookup() -> None:
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="offline-banner"' in html
    assert 'id="offline-go-toolbox-btn"' in html
    assert 'window.addEventListener("offline"' in app_js
    assert 'window.addEventListener("online"' in app_js
    assert 'el.dataset.mode === tab' in app_js
    assert 'querySelector(`.mode-tab[data-mode="${tab}"]`)' not in app_js
