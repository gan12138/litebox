"""Stage 137: 全體前端 JS 語法／ESM 匯入匯出／DOM ID 永久守護與管理後台防連點／例外保護回歸測試。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


def test_all_static_js_files_parse_cleanly_in_jsc() -> None:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    for js_path in sorted(STATIC_DIR.glob("*.js")):
        src = js_path.read_text(encoding="utf-8")
        cleaned = re.sub(r"^\s*import\s+[\s\S]*?;\s*$", "", src, flags=re.MULTILINE)
        cleaned = re.sub(r"\bexport\s+default\s+", "", cleaned)
        cleaned = re.sub(r"\bexport\s+(?=(?:async\s+)?function\b|const\b|let\b|var\b|class\b)", "", cleaned)
        cleaned = re.sub(r"\bexport\s*\{[^}]*\}\s*;?", "", cleaned)
        proc = subprocess.run(
            [str(JSC_BIN), "-e", f"if (false) {{\n{cleaned}\n}}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc.returncode == 0, f"{js_path.name} 語法檢查失敗：{proc.stderr.strip()}"


def test_all_static_esm_named_imports_match_target_exports() -> None:
    exports_map: dict[str, set[str]] = {}
    for js_path in sorted(STATIC_DIR.glob("*.js")):
        src = js_path.read_text(encoding="utf-8")
        exps = set(
            re.findall(
                r"\bexport\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)",
                src,
            )
        )
        for blk in re.findall(r"\bexport\s*\{([^}]+)\}", src):
            for item in blk.split(","):
                item = item.strip()
                if item:
                    exps.add(item.split(" as ")[-1].strip())
        exports_map[js_path.name] = exps

    missing_all: list[str] = []
    for js_path in sorted(STATIC_DIR.glob("*.js")):
        src = js_path.read_text(encoding="utf-8")
        for m in re.finditer(r"import\s*\{([^}]+)\}\s*from\s*[\"']\./([^\"'?]+)", src):
            names = [x.strip().split(" as ")[0].strip() for x in m.group(1).split(",") if x.strip()]
            target = m.group(2)
            for name in names:
                if name not in exports_map.get(target, set()):
                    missing_all.append(f"{js_path.name} -> {target}:{name}")

    assert not missing_all, f"偵測到 ESM 匯入缺漏：{missing_all}"


def test_zero_dangling_dom_id_lookups_in_workbench_and_admin() -> None:
    def _collect_ids(paths: list[Path]) -> set[str]:
        ids: set[str] = set()
        for p in paths:
            src = p.read_text(encoding="utf-8")
            ids.update(re.findall(r"""\bid=["']([A-Za-z0-9_-]+)["']""", src))
            ids.update(re.findall(r"""\.id\s*=\s*["']([A-Za-z0-9_-]+)["']""", src))
        return ids

    index_ids = _collect_ids(
        [STATIC_DIR / "index.html", STATIC_DIR / "app.js", STATIC_DIR / "toolbox.js", STATIC_DIR / "text-tools.js"]
    )
    admin_ids = _collect_ids([STATIC_DIR / "admin.html", STATIC_DIR / "admin.js"])

    for fname, valid_ids in (("app.js", index_ids), ("toolbox.js", index_ids), ("admin.js", admin_ids)):
        src = (STATIC_DIR / fname).read_text(encoding="utf-8")
        used = set(re.findall(r"""\$\(\s*["']#([A-Za-z0-9_-]+)["']\s*\)""", src))
        used.update(re.findall(r"""getElementById\(\s*["']([A-Za-z0-9_-]+)["']\s*\)""", src))
        used.update(re.findall(r"""querySelector\(\s*["']#([A-Za-z0-9_-]+)["']\s*\)""", src))
        dangling = sorted(i for i in used if i not in valid_ids)
        assert not dangling, f"{fname} 存在懸空 DOM ID 查詢：{dangling}"


def test_admin_console_submit_locks_error_handling_and_lifecycle() -> None:
    admin_js = (STATIC_DIR / "admin.js").read_text(encoding="utf-8")
    admin_html = (STATIC_DIR / "admin.html").read_text(encoding="utf-8")
    sw_js = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")

    # 7 張後台表單皆套用 withSubmitLock 防止連點重複送出
    assert "async function withSubmitLock(" in admin_js
    assert admin_js.count("await withSubmitLock(") >= 7

    # loadUsers / loadInvites 皆具 try/catch 例外保護
    for fn_name in ("loadUsers", "loadInvites"):
        m = re.search(rf"async function {fn_name}\(\) \{{([\s\S]*?)\n\}}", admin_js)
        assert m is not None and "try {" in m.group(1) and "catch (" in m.group(1)

    # stopQueuePolling 清理 auditSearchTimer（且置於 state 無 TDZ 風險）
    assert "state.auditSearchTimer" in admin_js
    assert "clearTimeout(state.auditSearchTimer)" in admin_js

    # visibilitychange 回前景刷新、彈窗遮罩點擊關閉、自改密碼續期提示
    assert 'document.addEventListener("visibilitychange"' in admin_js
    assert '$("#edit-user-overlay").addEventListener("click"' in admin_js
    assert '$("#reset-pw-overlay").addEventListener("click"' in admin_js
    assert "目前連線已自動續期" in admin_js

    # 版本同步且 sw.js 的 SHELL_ASSETS 維持排除 admin 資源（且 fetch 攔截主動放行）
    assert "/static/admin.js?v=13" in admin_html
    shell_m = re.search(r"const SHELL_ASSETS\s*=\s*\[([\s\S]*?)\];", sw_js)
    assert shell_m is not None
    assert "admin.js" not in shell_m.group(1)
    assert "admin.html" not in shell_m.group(1)
