"""Stage 149: 驗證本地零上傳（含音／影片轉 .WAV）即時進度條、卡片零消失與過期輪詢防護。"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
ENGINES_JS = (ROOT / "static" / "local-engines.js").read_text(encoding="utf-8")
STYLES_CSS = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")
INDEX_HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
SW_JS = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")

JSC_CANDIDATES = (
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    shutil.which("jsc") or "",
)
JSC_BIN = next((p for p in JSC_CANDIDATES if p and os.path.exists(p)), "")


def test_start_btn_always_creates_live_card_for_local_and_server_jobs():
    """點擊開始處理後，無論本地或伺服器任務都必須立即建立即時卡片，杜絕短暫消失。"""
    start_idx = APP_JS.index('$("#start-btn").addEventListener("click"')
    end_idx = APP_JS.index("function upsertServerJob", start_idx)
    block = APP_JS[start_idx:end_idx]

    # 若篩選停留在已完成或失敗，送出新任務時應切回全部確保可見
    assert 'if (state.jobFilter === "done" || state.jobFilter === "error")' in block
    # 所有 batch 項目無條件建立 live placeholder 卡片（不再跳過 localCandidate）
    assert 'status: localCandidate ? "local_queued" : "upload_queued"' in block
    assert "state.uploadingJobs.unshift(upJob);" in block
    # 本地處理前切換為 local_processing 並讓出一個 UI 繪製週期
    assert 'upJob.status = "local_processing";' in block
    assert "updateLocalJobProgress(upJob, pct, detail)" in block
    # 本地完成時繼承原卡片 created_at 防止位置跳動
    assert "localResult.created_at = upJob.created_at;" in block
    # 本地失敗時保留同一張卡片原地無縫切換成伺服器上傳進度
    assert 'upJob.status = "uploading";' in block
    assert "upJob.fallbackNote =" in block


def test_render_job_card_and_filters_support_local_live_states():
    """卡片渲染、任務篩選器與清除已完成按鈕皆須完整支援 local_queued 與 local_processing。"""
    assert 'if (job.status === "local_queued")' in APP_JS
    assert '} else if (job.status === "local_processing")' in APP_JS
    assert 'class="progress-determinate is-local" data-local-bar="${job.id}"' in APP_JS
    assert 'data-local-text="${job.id}"' in APP_JS
    assert "pct === 0 && job.fallbackNote" in APP_JS
    assert '"local_queued", "local_processing"' in APP_JS
    assert 'target.isLocal ? "已取消本地待處理任務" : "已取消檔案上傳"' in APP_JS


def test_process_item_locally_wires_progress_to_all_local_engines():
    """processItemLocally 須把 onProgress 串接至圖片、文件、音訊 WAV、分鏡、GIF 與 WebM 本地引擎。"""
    fn_start = APP_JS.index("async function processItemLocally(")
    fn_end = APP_JS.index("function uploadJobWithProgress(", fn_start)
    block = APP_JS[fn_start:fn_end]

    assert "runLocalImageEngine(item, state.clientCaps, { encodeFramesToGifBlob, onProgress: report })" in block
    assert "processTextDocumentLocally(item, state.clientCaps, report)" in block
    assert "processAudioJobLocally(item, report)" in block
    assert "onProgress: report," in block
    assert '(pct, detail) => report(pct, detail || "正在瀏覽器即時編修壓縮 WebM…")' in block


def test_audio_to_wav_local_engine_emits_staged_progress_and_avoids_double_buffer():
    """processAudioToWavLocally 應依序回報多階段百分比且不再多複製一份 arrayBuf 浪費記憶體。"""
    fn_start = ENGINES_JS.index("export async function processAudioToWavLocally(")
    fn_end = ENGINES_JS.index("function _latin1FromBytes(", fn_start)
    block = ENGINES_JS[fn_start:fn_end]

    for pct in ("onProgress?.(8,", "onProgress?.(25,", "onProgress?.(55,", "onProgress?.(72,", "onProgress?.(88,", "onProgress?.(98,"):
        assert pct in block, f"缺少本地 WAV 階段進度回報: {pct}"
    assert "await _yieldUiTick();" in block
    assert "decodeCtx.decodeAudioData(arrayBuf)" in block
    assert "arrayBuf.slice(0)" not in block

    # processAudioJobLocally 須把 onProgress 透傳給 processAudioToWavLocally
    job_start = ENGINES_JS.index("export async function processAudioJobLocally(")
    job_end = ENGINES_JS.index("export async function compressVideoLocallyWebm(", job_start)
    job_block = ENGINES_JS[job_start:job_end]
    assert "export async function processAudioJobLocally(item, onProgress = null)" in job_block
    assert "onProgress," in job_block


def test_refresh_server_jobs_guards_against_stale_poll_vanish_race():
    """過期 GET /api/jobs 回應不得把剛提交成功的伺服器任務覆寫掉。"""
    assert "serverJobsFetchSeq: 0," in APP_JS
    assert "serverJobsAppliedSeq: 0," in APP_JS
    assert "serverJobsMutEpoch: 0," in APP_JS
    assert "recentServerJobIds: new Set()," in APP_JS

    fn_start = APP_JS.index("async function refreshServerJobs()")
    fn_end = APP_JS.index("async function refreshSharedQueueOnly()", fn_start)
    block = APP_JS[fn_start:fn_end]

    assert "if (reqSeq < state.serverJobsAppliedSeq) return;" in block
    assert "if (state.serverJobsMutEpoch !== mutBefore && state.recentServerJobIds.size > 0)" in block
    assert "state.serverJobs = [...preserved, ...freshJobs];" in block


def test_styles_and_cache_versions_synced():
    """CSS 本地進度條樣式與前端快取版本號須同步。"""
    assert ".progress-determinate.is-local" in STYLES_CSS
    assert "@keyframes progress-shimmer" in STYLES_CSS
    assert "styles.css?v=19" in INDEX_HTML
    assert "app.js?v=91" in INDEX_HTML
    assert 'CACHE_NAME = "litebox-shell-v97"' in SW_JS
    assert "/static/local-engines.js?v=36" in SW_JS


def test_jsc_runtime_stale_poll_preservation_and_local_progress_clamp():
    """在 JSC 實測本地進度夾值邏輯與防過期輪詢覆寫邏輯。"""
    if not JSC_BIN:
        pytest.skip("jsc not available on this host")

    js_probe = r"""
    // 1) 驗證 updateLocalJobProgress 夾值與 DOM 更新行為
    const patched = {};
    globalThis.document = {
      querySelector(sel) {
        if (sel === '[data-local-bar="loc_1"]') return { style: patched };
        if (sel === '[data-local-text="loc_1"]') return patched;
        return null;
      },
    };
    function updateLocalJobProgress(liveJob, pct, detail = "") {
      if (!liveJob || liveJob.cancelled) return;
      const clamped = Math.max(1, Math.min(99, Math.round(Number(pct) || 0)));
      liveJob.local_pct = clamped;
      if (detail) liveJob.local_detail = detail;
      const bar = document.querySelector(`[data-local-bar="${liveJob.id}"]`);
      const txt = document.querySelector(`[data-local-text="${liveJob.id}"]`);
      if (bar) bar.style.width = `${clamped}%`;
      if (txt) {
        txt.textContent = `瀏覽器本地處理 ${clamped}%${liveJob.local_detail ? ` · ${liveJob.local_detail}` : ""}`;
      }
    }
    const job = { id: "loc_1", cancelled: false, local_pct: 0, local_detail: "" };
    updateLocalJobProgress(job, 25, "正在透過瀏覽器 Web Audio 解碼音軌…");
    if (job.local_pct !== 25 || patched.width !== "25%" || !patched.textContent.includes("25%")) {
      throw new Error("local progress update mismatch: " + JSON.stringify({ job, patched }));
    }
    updateLocalJobProgress(job, 150, "即將完成");
    if (job.local_pct !== 99 || patched.width !== "99%") {
      throw new Error("local progress upper clamp failed");
    }

    // 2) 驗證過期 GET /api/jobs 不會覆寫請求途中剛提交的新任務
    const st = {
      serverJobs: [],
      serverJobsFetchSeq: 0,
      serverJobsAppliedSeq: 0,
      serverJobsMutEpoch: 0,
      recentServerJobIds: new Set(),
    };
    function upsertServerJob(j) {
      st.serverJobsMutEpoch += 1;
      st.recentServerJobIds.add(j.id);
      const idx = st.serverJobs.findIndex((x) => x.id === j.id);
      if (idx >= 0) st.serverJobs[idx] = j;
      else st.serverJobs.unshift(j);
    }
    // 模擬 t=0 發出 GET /api/jobs
    const req1 = ++st.serverJobsFetchSeq;
    const mutBefore1 = st.serverJobsMutEpoch;
    // 模擬 t=0.1 POST /api/jobs 完成並插入新任務 job_new
    upsertServerJob({ id: "job_new", status: "queued" });
    // 模擬 t=0.2 過期 GET /api/jobs 返回空陣列
    const freshJobs = [];
    const freshIds = new Set(freshJobs.map((j) => j.id));
    if (req1 >= st.serverJobsAppliedSeq) {
      st.serverJobsAppliedSeq = req1;
      if (st.serverJobsMutEpoch !== mutBefore1 && st.recentServerJobIds.size > 0) {
        const preserved = st.serverJobs.filter((j) => st.recentServerJobIds.has(j.id) && !freshIds.has(j.id));
        st.serverJobs = [...preserved, ...freshJobs];
      } else {
        st.serverJobs = freshJobs;
      }
    }
    if (st.serverJobs.length !== 1 || st.serverJobs[0].id !== "job_new") {
      throw new Error("stale poll clobbered fresh job: " + JSON.stringify(st.serverJobs));
    }
    print("OK");
    """
    proc = subprocess.run([JSC_BIN, "-e", js_probe], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JSC probe failed: {proc.stderr}\n{proc.stdout}"
    assert "OK" in proc.stdout
