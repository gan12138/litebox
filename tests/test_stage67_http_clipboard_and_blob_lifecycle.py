"""Stage 67 自架內網 HTTP 剪貼簿降級與本地 Blob URL 生命週期防洩漏守衛測試。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"


def test_zero_raw_clipboard_calls_in_app_and_toolbox():
    """永久守衛：主工作台與 36 項本地工具不得直接呼叫 navigator.clipboard.writeText，一律走 copyTextSafe 內網 HTTP 相容層。"""
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    tb_js = (STATIC / "toolbox.js").read_text(encoding="utf-8")
    admin_js = (STATIC / "admin.js").read_text(encoding="utf-8")

    assert "navigator.clipboard" not in app_js
    assert "navigator.clipboard" not in tb_js
    # admin.js 僅在 copyTextSafeAdmin 封裝函式內部呼叫一次
    assert admin_js.count("navigator.clipboard.writeText(") == 1
    assert "function copyTextSafeAdmin" in admin_js

    # app.js 應使用 pushLocalJob 上限回收 + pagehide 釋放 Blob URL
    assert "function pushLocalJob(" in app_js
    assert "MAX_LOCAL_JOBS" in app_js
    assert 'addEventListener("pagehide"' in app_js


def test_copy_text_safe_falls_back_on_lan_http_without_navigator_clipboard():
    src = (STATIC / "text-tools.js").read_text(encoding="utf-8")
    stripped = re.sub(r"^\s*export\s+", "", src, flags=re.MULTILINE)
    snippet = r"""
    let appended = null;
    let removed = false;
    let execCalled = "";
    globalThis.navigator = {}; // 模擬純 HTTP 內網無 navigator.clipboard
    globalThis.document = {
      body: {
        appendChild(el) { appended = el; },
        removeChild(el) { if (el === appended) removed = true; },
      },
      createElement(tag) {
        return {
          tag,
          value: "",
          style: {},
          setAttribute() {},
          select() {},
        };
      },
      execCommand(cmd) { execCalled = cmd; return true; },
    };
    copyTextSafe("LAN-HTTP-SECRET-123").then((ok) => {
      print(JSON.stringify({ ok, val: appended ? appended.value : "", removed, execCalled }));
    });
    """
    if not Path(JSC).is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    proc = subprocess.run([JSC, "-e", stripped + "\n" + snippet], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC error:\n{proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data == {"ok": True, "val": "LAN-HTTP-SECRET-123", "removed": True, "execCalled": "copy"}
