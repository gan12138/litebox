"""Stage 116 回歸測試：1C1G VPS 節能輪詢狀態機、pagehide/offline 停表、防雙擊打包下載與純本地清空零請求。"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
JSC_BIN = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
)


def _run_jsc_module(js_code: str) -> dict:
    if not JSC_BIN.is_file():
        pytest.skip("macOS JavaScriptCore (jsc) unavailable")
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".mjs", dir=STATIC_DIR, encoding="utf-8", delete=True
    ) as tmp:
        tmp.write(js_code)
        tmp.flush()
        proc = subprocess.run(
            [str(JSC_BIN), "-m", Path(tmp.name).name],
            cwd=str(STATIC_DIR),
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert proc.returncode == 0, f"JSC failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_stage116_decide_server_poll_action_eliminates_idle_vps_waste() -> None:
    """離線、背景分頁、或停留在純本地百寶箱且無伺服器任務時皆必須回傳 none（零 VPS 請求）。"""
    js = r"""
import { decideServerPollAction } from "./text-tools.js";

const cases = {
  hiddenActive: decideServerPollAction({ hidden: true, online: true, mode: "all", hasActiveServerJobs: true }),
  offlineActive: decideServerPollAction({ hidden: false, online: false, mode: "all", hasActiveServerJobs: true }),
  toolboxIdle: decideServerPollAction({ hidden: false, online: true, mode: "toolbox", hasActiveServerJobs: false, queueBusy: false, isIdleTick: true }),
  toolboxBusyOther: decideServerPollAction({ hidden: false, online: true, mode: "toolbox", hasActiveServerJobs: false, queueBusy: true, isIdleTick: false }),
  toolboxOwnActive: decideServerPollAction({ hidden: false, online: true, mode: "toolbox", hasActiveServerJobs: true, isIdleTick: false }),
  workbenchIdleTick: decideServerPollAction({ hidden: false, online: true, mode: "all", hasActiveServerJobs: false, queueBusy: false, isIdleTick: true }),
  workbenchQueueBusy: decideServerPollAction({ hidden: false, online: true, mode: "pdf-tools", hasActiveServerJobs: false, queueBusy: true, isIdleTick: false }),
  workbenchActiveJob: decideServerPollAction({ hidden: false, online: true, mode: "convert", hasActiveServerJobs: true, isIdleTick: false }),
};
print(JSON.stringify(cases));
"""
    res = _run_jsc_module(js)
    assert res["hiddenActive"] == "none"
    assert res["offlineActive"] == "none"
    assert res["toolboxIdle"] == "none"
    assert res["toolboxBusyOther"] == "none"
    assert res["toolboxOwnActive"] == "jobs"
    assert res["workbenchIdleTick"] == "queue"
    assert res["workbenchQueueBusy"] == "queue"
    assert res["workbenchActiveJob"] == "jobs"


def test_stage116_app_wiring_stop_polling_batch_lock_and_local_only_clear() -> None:
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "function stopPolling()" in app_js
    assert "decideServerPollAction(" in app_js
    assert 'btn.textContent = "打包中…"' in app_js
    assert "state.serverJobs.length > 0" in app_js
    assert "目前為離線狀態：PDF 結構體檢需連線伺服器" in app_js
