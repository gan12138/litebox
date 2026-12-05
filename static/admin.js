// 輕匣 LiteBox — 專屬管理控制台腳本（僅管理員角色可載入與編輯）

const LLM_PROVIDER_DEFAULTS = {
  openai: {
    baseUrl: "https://api.openai.com/v1",
    models: ["gpt-4.1-mini", "gpt-4o", "qwen-vl-max"],
  },
  gemini: {
    baseUrl: "https://generativelanguage.googleapis.com/v1beta",
    models: ["gemini-2.5-flash", "gemini-2.5-pro"],
  },
  anthropic: {
    baseUrl: "https://api.anthropic.com",
    models: ["claude-sonnet-4-6", "claude-opus-4-6"],
  },
};

const state = {
  tab: "overview",
  adminUser: null,
  overview: null,
  users: [],
  invites: [],
  clearKeyFlag: false,
  queuePollTimer: null,
  auditSearchTimer: null,
};

const $ = (sel) => document.querySelector(sel);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(bytes)) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDate(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function showToast(msg, isError = false) {
  const box = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

async function withSubmitLock(formEl, fn) {
  const btn = formEl?.querySelector?.('button[type="submit"]');
  if (btn?.disabled) return;
  if (btn) btn.disabled = true;
  try {
    await fn();
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...opts });
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : null;
  if ((res.status === 401 || res.status === 403) && url.startsWith("/api/admin/")) {
    showAdminLoginGate(data?.detail || "管理員權限已失效，請重新登入。");
    throw new Error(data?.detail || "未授權存取");
  }
  if (!res.ok) {
    throw new Error(data?.detail || `請求失敗（HTTP ${res.status}）`);
  }
  return data;
}

function stopQueuePolling() {
  if (state.queuePollTimer) {
    clearInterval(state.queuePollTimer);
    state.queuePollTimer = null;
  }
  if (state.auditSearchTimer) {
    clearTimeout(state.auditSearchTimer);
    state.auditSearchTimer = null;
  }
}

function showAdminLoginGate(msg = "") {
  stopQueuePolling();
  state.adminUser = null;
  $("#admin-main").classList.add("hidden");
  $("#admin-who-badge").classList.add("hidden");
  $("#admin-login-overlay").classList.remove("hidden");
  const errEl = $("#admin-login-error");
  if (msg) {
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  } else {
    errEl.classList.add("hidden");
  }
  setTimeout(() => $("#admin-login-user").focus(), 50);
}

function hideAdminLoginGate() {
  $("#admin-login-overlay").classList.add("hidden");
  $("#admin-main").classList.remove("hidden");
}

// === 分頁切換 ===
function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".admin-nav-btn").forEach((b) => {
    const on = b.dataset.tab === tab;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", String(on));
  });
  ["overview", "tiers", "llm", "users", "invites", "audit"].forEach((name) => {
    $(`#tab-${name}`)?.classList.toggle("hidden", name !== tab);
  });
  if (tab === "overview" && state.adminUser) refreshAdminQueueOnly();
  if (tab === "users") loadUsers();
  if (tab === "invites") loadInvites();
  if (tab === "audit") loadAuditLogs();
}

const adminNavBtns = Array.from(document.querySelectorAll(".admin-nav-btn"));
adminNavBtns.forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  btn.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const idx = adminNavBtns.indexOf(btn);
    let next = idx;
    if (e.key === "ArrowRight") next = (idx + 1) % adminNavBtns.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + adminNavBtns.length) % adminNavBtns.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = adminNavBtns.length - 1;
    adminNavBtns[next].focus();
    switchTab(adminNavBtns[next].dataset.tab);
  });
});

// === 登入與登出 ===
$("#admin-login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("#admin-login-error");
  const btn = $("#admin-login-submit");
  errEl.classList.add("hidden");
  btn.disabled = true;
  try {
    await apiFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("#admin-login-user").value.trim(),
        password: $("#admin-login-pass").value,
        admin_only: true,
      }),
    });
    $("#admin-login-pass").value = "";
    await bootAdmin();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

$("#admin-logout-btn").addEventListener("click", async () => {
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // 即使網路暫斷亦清空後台狀態
  }
  showAdminLoginGate("已登出管理控制台。");
});

$("#admin-refresh-btn").addEventListener("click", async () => {
  const btn = $("#admin-refresh-btn");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    await loadOverview();
    if (state.tab === "users") await loadUsers();
    if (state.tab === "invites") await loadInvites();
    if (state.tab === "audit") await loadAuditLogs();
    showToast("已重新載入最新狀態");
  } catch (err) {
    showToast(err.message || "重新載入失敗", true);
  } finally {
    btn.disabled = false;
  }
});

// === 總覽與設定填入 ===
function renderLLMChips(provider) {
  const meta = LLM_PROVIDER_DEFAULTS[provider] || LLM_PROVIDER_DEFAULTS.openai;
  $("#cfg-llm-url").placeholder = meta.baseUrl;
  $("#adm-llm-chips").innerHTML = meta.models
    .map((m) => `<button type="button" class="chip-btn" data-adm-model="${escapeHtml(m)}">${escapeHtml(m)}</button>`)
    .join("");
}

function populateSettingsForms(cfg) {
  state.clearKeyFlag = false;

  // 系統保護、排隊模式與公告
  $("#cfg-announcement").value = cfg.site_announcement || "";
  $("#cfg-queue-mode").value = cfg.queue_mode || "priority";
  $("#cfg-queue-max").value = cfg.max_queue_size;
  $("#cfg-guest-pending").value = cfg.guest_max_pending_jobs ?? 1;
  $("#cfg-user-pending").value = cfg.user_max_pending_jobs ?? 4;
  $("#cfg-queue-public").checked = cfg.queue_public_status !== false;
  $("#cfg-ttl").value = cfg.file_ttl_minutes;
  $("#cfg-max-temp").value = cfg.max_temp_dir_mb;
  $("#cfg-min-disk").value = cfg.min_free_disk_mb;
  $("#cfg-timeout").value = cfg.job_timeout_seconds;
  if ($("#cfg-video-dur")) $("#cfg-video-dur").value = cfg.video_max_duration_seconds ?? 600;

  // 訪客規則
  $("#cfg-guest-enabled").checked = Boolean(cfg.guest_enabled);
  $("#cfg-guest-mb").value = cfg.guest_max_file_size_mb;
  $("#cfg-guest-jobs").value = cfg.guest_daily_jobs;
  document.querySelectorAll('input[name="guest_cat"]').forEach((cb) => {
    cb.checked = (cfg.guest_allowed_categories || []).includes(cb.value);
  });
  $("#cfg-guest-ocr").checked = Boolean(cfg.guest_allow_ocr);
  $("#cfg-guest-byok").checked = Boolean(cfg.guest_allow_byok_llm);

  // 會員與註冊規則
  $("#cfg-reg-mode").value = cfg.registration_mode || "open";
  $("#cfg-req-email").checked = Boolean(cfg.require_email);
  $("#cfg-user-mb").value = cfg.user_max_file_size_mb;
  $("#cfg-user-jobs").value = cfg.user_daily_jobs;
  document.querySelectorAll('input[name="user_cat"]').forEach((cb) => {
    cb.checked = (cfg.user_allowed_categories || []).includes(cb.value);
  });
  $("#cfg-user-ocr").checked = Boolean(cfg.user_allow_ocr);
  $("#cfg-user-byok").checked = Boolean(cfg.user_allow_byok_llm);
  $("#cfg-user-default-llm").checked = Boolean(cfg.user_default_preset_llm);

  // 預設大模型服務
  $("#cfg-llm-enabled").checked = Boolean(cfg.preset_llm_enabled);
  $("#cfg-llm-provider").value = cfg.llm_provider || "openai";
  $("#cfg-llm-url").value = cfg.llm_base_url || "";
  $("#cfg-llm-model").value = cfg.llm_model || "";
  $("#cfg-llm-key").value = "";
  $("#cfg-llm-max-pages").value = cfg.llm_max_pages;
  $("#cfg-llm-timeout").value = cfg.llm_timeout_seconds;
  $("#cfg-llm-user-jobs").value = cfg.user_daily_llm_jobs;
  $("#cfg-llm-user-pages").value = cfg.user_daily_llm_pages;
  $("#cfg-llm-global-pages").value = cfg.global_daily_llm_pages;
  renderLLMChips(cfg.llm_provider || "openai");

  const badge = $("#adm-llm-ready-badge");
  if (cfg.preset_llm_ready) {
    badge.className = "badge badge-local";
    badge.textContent = `就緒 · ${cfg.llm_provider} / ${cfg.llm_model}`;
  } else if (!cfg.preset_llm_enabled) {
    badge.className = "badge badge-server";
    badge.textContent = "已手動停用";
  } else {
    badge.className = "badge badge-warn";
    badge.textContent = "尚未填妥模型與金鑰";
  }

  $("#adm-llm-key-status").textContent = cfg.has_llm_api_key
    ? `目前已加密儲存金鑰：${cfg.llm_api_key_masked}（留空儲存將保留此金鑰）`
    : "目前尚未設定伺服器 API Key（若使用本機 Ollama 可留空）。";
}

function formatUptime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s % 60}s`;
}

function renderSystemHealth(h) {
  const strip = $("#sys-health-strip");
  if (!strip || !h) return;
  const ramText =
    h.memory_used_mb != null && h.memory_limit_mb
      ? `${h.memory_used_mb} / ${h.memory_limit_mb} MB (${h.memory_pct ?? 0}% · ${h.memory_source === "cgroup" ? "容器" : "主機"})`
      : h.memory_limit_mb
      ? `總計 ${h.memory_limit_mb} MB`
      : "—";
  const loadText = Array.isArray(h.load_avg) ? h.load_avg.join(" / ") : "—";
  const swapText =
    h.swap_total_mb != null && h.swap_total_mb > 0
      ? `${h.swap_used_mb ?? 0} / ${h.swap_total_mb} MB`
      : null;
  const memPct = Number(h.memory_pct ?? 0);
  const ramBadge =
    h.memory_pct == null
      ? ""
      : memPct >= 92
      ? `<span class="badge badge-err">記憶體臨界 ${memPct}%</span>`
      : memPct >= 82
      ? `<span class="badge badge-warn">記憶體偏高 ${memPct}%</span>`
      : "";
  const ocrBadge = h.ocr_isolated
    ? `<span class="badge badge-local">OCR 子行程隔離正常</span>`
    : `<span class="badge badge-warn">主行程已載入 OCR</span>`;
  strip.innerHTML = `
    <span class="badge badge-cat">1C1G 系統即時健康度</span>
    <span class="health-metric">主行程 RSS：<strong class="mono">${h.process_rss_mb ?? 0} MB</strong></span>
    <span class="health-metric">記憶體：<strong class="mono">${escapeHtml(ramText)}</strong></span>
    ${swapText ? `<span class="health-metric">Swap：<strong class="mono">${escapeHtml(swapText)}</strong></span>` : ""}
    <span class="health-metric">CPU Load：<strong class="mono">${escapeHtml(loadText)}</strong>（${h.cpu_count || 1} 核）</span>
    <span class="health-metric">運行時間：<strong class="mono">${formatUptime(h.uptime_seconds)}</strong></span>
    ${ramBadge}
    ${ocrBadge}
  `;
  strip.classList.remove("hidden");
}

function renderOverview(data) {
  const s = data.users_summary || {};
  const t = data.today_global || {};
  const st = data.storage || {};
  const q = data.queue || {};
  const cfg = data.settings || {};
  const meta = data.admin_meta || {};

  const globalLim = cfg.global_daily_llm_pages === 0 ? "不限" : `${cfg.global_daily_llm_pages} 頁`;
  $("#kpi-grid").innerHTML = `
    <div class="kpi-card">
      <span class="kpi-label">註冊會員數</span>
      <span class="kpi-value mono">${s.active ?? 0} / ${s.total ?? 0}</span>
      <span class="kpi-sub">開通預設 AI：${s.llm_enabled ?? 0} 人</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">今日後端任務數</span>
      <span class="kpi-value mono">${t.server_jobs ?? 0}</span>
      <span class="kpi-sub">今日活躍來源：${t.active_actors ?? 0} · 上傳 ${formatBytes(t.bytes_uploaded ?? 0)}</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">今日預設 AI 頁數</span>
      <span class="kpi-value mono">${t.llm_pages ?? 0} / ${globalLim}</span>
      <span class="kpi-sub">今日呼叫 ${t.llm_jobs ?? 0} 次</span>
    </div>
    <div class="kpi-card">
      <span class="kpi-label">暫存區與資料庫</span>
      <span class="kpi-value mono">${formatBytes(st.temp_used_bytes ?? 0)}</span>
      <span class="kpi-sub">上限 ${Math.round((st.temp_limit_bytes || 0) / 1048576)} MB · SQLite ${formatBytes(meta.db_size_bytes ?? 0)}</span>
    </div>
  `;

  const modeLabel = (q.mode || cfg.queue_mode) === "priority" ? "會員優先" : "FIFO 先到先得";
  $("#ov-queue-pill").textContent = q.processing
    ? `處理中（排隊 ${q.queued_count} / ${q.max_queue_size} · ${modeLabel}）`
    : `共用進程閒置（上限 ${q.max_queue_size} · ${modeLabel}）`;

  renderSystemHealth(data.system_health);
  renderAdminQueueLive(data.shared_queue);

  const eng = data.capabilities?.engines || {};
  const items = [
    { name: "Apple HEIC / 照片", ok: eng.pillow_heif },
    { name: "AVIF / WebP 影像", ok: eng.pillow_avif && eng.pillow_webp },
    { name: "FFmpeg 語音 / 影片 / CAF", ok: eng.ffmpeg },
    { name: "PyMuPDF / pdf2docx", ok: eng.pymupdf && eng.pdf2docx },
    { name: "PP-OCRv6 離線辨識", ok: eng.rapidocr },
    { name: "LibreOffice (Office)", ok: eng.libreoffice },
    { name: "Ghostscript (PDF 壓縮)", ok: eng.ghostscript },
  ];
  $("#ov-engines").innerHTML = items
    .map(
      (i) =>
        `<div class="engine-item"><span>${escapeHtml(i.name)}</span><span class="${
          i.ok ? "engine-state-ok" : "engine-state-off"
        }">${i.ok ? "就緒" : "備援模式"}</span></div>`
    )
    .join("");
}

function renderAdminQueueLive(sq) {
  const box = $("#ov-queue-live");
  if (!box) return;
  if (!sq || (!sq.current && (!sq.waiting || sq.waiting.length === 0))) {
    box.innerHTML = `<div class="empty-state" style="padding:12px;">目前全站共用排隊進程閒置中，沒有正在執行或排隊的任務。</div>`;
    return;
  }
  const rows = [];
  if (sq.current) {
    const c = sq.current;
    const route = `${(c.source_ext || "").toUpperCase()} → ${(c.target_ext || "").toUpperCase()}`;
    rows.push(`
      <div class="admin-queue-row is-running">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <span class="badge badge-cat">執行中</span>
          <span class="badge ${c.owner_role === "admin" ? "badge-admin" : c.owner_role === "user" ? "badge-member" : "badge-guest"}">${escapeHtml(c.owner_label || c.owner_role)}</span>
          <strong class="file-name">${escapeHtml(c.original_filename || "")}</strong>
          <span class="mono" style="font-size:11.5px; color:var(--ink-muted);">${escapeHtml(route)}</span>
        </div>
        <div class="inline-actions">
          <span class="mono" style="font-size:12px; color:var(--accent-cobalt);">已執行 ${c.elapsed_seconds}s · 預估剩餘 ~${c.estimated_remaining_seconds}s</span>
          <button type="button" class="btn btn-danger-ghost btn-sm" data-admin-cancel-job="${escapeHtml(c.job_id || "")}" data-is-running="1">強制中止</button>
        </div>
      </div>
    `);
  }
  for (const w of sq.waiting || []) {
    const route = `${(w.source_ext || "").toUpperCase()} → ${(w.target_ext || "").toUpperCase()}`;
    rows.push(`
      <div class="admin-queue-row">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <span class="count-pill mono">#${w.position}</span>
          <span class="badge ${w.owner_role === "admin" ? "badge-admin" : w.owner_role === "user" ? "badge-member" : "badge-guest"}">${escapeHtml(w.owner_label || w.owner_role)}</span>
          <strong class="file-name">${escapeHtml(w.original_filename || "")}</strong>
          <span class="mono" style="font-size:11.5px; color:var(--ink-muted);">${escapeHtml(route)}</span>
        </div>
        <div class="inline-actions">
          <span class="mono" style="font-size:12px; color:var(--ink-muted);">已等 ${w.waiting_seconds}s · 預估 ~${w.estimated_wait_seconds}s</span>
          <button type="button" class="btn btn-danger-ghost btn-sm" data-admin-cancel-job="${escapeHtml(w.job_id || "")}">取消排隊</button>
        </div>
      </div>
    `);
  }
  box.innerHTML = rows.join("");
}

async function refreshAdminQueueOnly() {
  if (document.hidden || navigator.onLine === false || state.tab !== "overview" || !state.adminUser) return;
  try {
    const data = await apiFetch("/api/admin/queue");
    const q = data.queue || {};
    const modeLabel = q.mode === "priority" ? "會員優先" : "FIFO 先到先得";
    $("#ov-queue-pill").textContent = q.processing
      ? `處理中（排隊 ${q.queued_count} / ${q.max_queue_size} · ${modeLabel}）`
      : `共用進程閒置（上限 ${q.max_queue_size} · ${modeLabel}）`;
    renderAdminQueueLive(data.shared_queue);
    if (data.system_health) renderSystemHealth(data.system_health);
  } catch {
    // ignore transient poll errors
  }
}

$("#ov-queue-refresh-btn").addEventListener("click", async () => {
  await refreshAdminQueueOnly();
  showToast("已刷新共用排隊狀態");
});

$("#ov-queue-live").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-admin-cancel-job]");
  if (!btn) return;
  const jid = btn.dataset.adminCancelJob;
  if (!jid) return;
  const isRunning = btn.dataset.isRunning === "1";
  if (isRunning && !confirm("確定要立即強制中止這個正在執行中的轉檔行程嗎？")) return;
  try {
    const res = await apiFetch(`/api/admin/queue/${encodeURIComponent(jid)}/cancel`, { method: "POST" });
    renderAdminQueueLive(res.shared_queue);
    showToast(isRunning ? "已送出強制中止訊號，正在回收子行程與 1C1G 算力" : "已取消該排隊任務並自動退還使用者當日額度");
  } catch (err) {
    showToast(err.message, true);
  }
});

async function loadUsageTrend() {
  const box = $("#ov-trend-box");
  if (!box) return;
  try {
    const res = await apiFetch("/api/admin/usage/trend?days=7");
    const rows = res.trend || [];
    const maxJobs = Math.max(1, ...rows.map((r) => r.server_jobs || 0));
    box.innerHTML = rows
      .map((r) => {
        const pct = Math.round(((r.server_jobs || 0) / maxJobs) * 100);
        return `
          <div style="display:grid; grid-template-columns:86px minmax(0, 1fr) auto; align-items:center; gap:10px; font-size:12px;">
            <span class="mono" style="color:var(--ink-muted);">${escapeHtml(r.day)}</span>
            <div class="meter-track" style="height:8px;">
              <div class="meter-fill" style="width:${r.server_jobs > 0 ? Math.max(4, pct) : 0}%;"></div>
            </div>
            <span class="mono" style="color:var(--ink-secondary); white-space:nowrap;">${r.server_jobs} 筆 · AI ${r.llm_pages} 頁 · ${formatBytes(r.bytes_uploaded)}</span>
          </div>`;
      })
      .join("");
  } catch {
    box.innerHTML = `<div class="empty-state" style="padding:10px;">暫時無法載入近 7 日用量趨勢。</div>`;
  }
}

async function loadOverview() {
  const data = await apiFetch("/api/admin/overview");
  state.overview = data;
  renderOverview(data);
  populateSettingsForms(data.settings);
  await loadUsageTrend();
}

$("#ov-db-opt-btn")?.addEventListener("click", async () => {
  const btn = $("#ov-db-opt-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/admin/db/optimize", { method: "POST" });
    showToast(
      `資料庫最佳化完成：${formatBytes(res.before_bytes)} → ${formatBytes(res.after_bytes)}（回收 ${formatBytes(res.reclaimed_bytes)} · 體檢${res.quick_check_ok ? "正常" : "異常"}）`
    );
    await loadOverview();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

async function copyTextSafeAdmin(text) {
  const str = String(text ?? "");
  if (!str) return false;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(str);
      return true;
    } catch {
      // HTTP 內網降級
    }
  }
  const ta = document.createElement("textarea");
  ta.value = str;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = Boolean(document.execCommand("copy"));
  } catch {
    ok = false;
  } finally {
    document.body.removeChild(ta);
  }
  return ok;
}

$("#ov-diag-copy-btn")?.addEventListener("click", async () => {
  const btn = $("#ov-diag-copy-btn");
  btn.disabled = true;
  try {
    const diag = await apiFetch("/api/admin/diagnostics");
    const text = JSON.stringify(diag, null, 2);
    if (await copyTextSafeAdmin(text)) {
      showToast("已複製脫敏系統診斷報告 JSON（不含任何金鑰或密碼）");
    } else {
      const blob = new Blob([text], { type: "application/json" });
      const u = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = u;
      a.download = "litebox_diagnostics.json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(u), 2000);
      showToast("已下載脫敏系統診斷報告 JSON");
    }
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#ov-cfg-import-input")?.addEventListener("change", async (e) => {
  const f = e.target.files?.[0];
  e.target.value = "";
  if (!f) return;
  if (f.size > 512 * 1024) {
    showToast("設定快照檔過大（上限 512 KB）。", true);
    return;
  }
  try {
    const parsed = JSON.parse(await f.text());
    if (!confirm(`確定要從「${f.name}」還原系統設定嗎？（既有加密 AI API Key 會自動保留不受影響）`)) return;
    const res = await apiFetch("/api/admin/settings/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    populateSettingsForms(res.settings);
    showToast(`已安全匯入 ${res.imported_fields} 項系統設定（既有加密 AI 金鑰已保留）`);
    await loadOverview();
  } catch (err) {
    showToast(err.message || "匯入設定 JSON 失敗，請確認檔案格式", true);
  }
});

$("#ov-cfg-reset-btn")?.addEventListener("click", async () => {
  if (!confirm("確定要將全站動態設定還原為初始預設值嗎？（已儲存的加密 AI API Key 會自動保留）")) return;
  const btn = $("#ov-cfg-reset-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/admin/settings/reset-defaults?keep_llm_key=true", { method: "POST" });
    populateSettingsForms(res.settings);
    showToast("已還原系統設定至預設值（AI 金鑰已保留）");
    await loadOverview();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

// === 儲存系統設定 / 權限分級 / 預設大模型 ===
$("#ov-purge-btn").addEventListener("click", async () => {
  const btn = $("#ov-purge-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/admin/storage/purge", { method: "POST" });
    showToast(`已清空全站閒置暫存（${res.purged_count} 筆目錄）並清理 ${res.pruned_usage_rows} 筆過期紀錄`);
    await loadOverview();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#system-settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    try {
      const res = await apiFetch("/api/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site_announcement: $("#cfg-announcement").value.trim(),
          queue_mode: $("#cfg-queue-mode").value,
          max_queue_size: Number($("#cfg-queue-max").value),
          guest_max_pending_jobs: Number($("#cfg-guest-pending").value),
          user_max_pending_jobs: Number($("#cfg-user-pending").value),
          queue_public_status: $("#cfg-queue-public").checked,
          file_ttl_minutes: Number($("#cfg-ttl").value),
          max_temp_dir_mb: Number($("#cfg-max-temp").value),
          min_free_disk_mb: Number($("#cfg-min-disk").value),
          job_timeout_seconds: Number($("#cfg-timeout").value),
          video_max_duration_seconds: Number($("#cfg-video-dur")?.value || 600),
        }),
      });
      populateSettingsForms(res.settings);
      await refreshAdminQueueOnly();
      showToast("排隊模式與系統保護參數已即時生效");
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

$("#tiers-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const guestCats = [...document.querySelectorAll('input[name="guest_cat"]:checked')].map((el) => el.value);
    const userCats = [...document.querySelectorAll('input[name="user_cat"]:checked')].map((el) => el.value);
    try {
      const res = await apiFetch("/api/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          guest_enabled: $("#cfg-guest-enabled").checked,
          guest_max_file_size_mb: Number($("#cfg-guest-mb").value),
          guest_daily_jobs: Number($("#cfg-guest-jobs").value),
          guest_allowed_categories: guestCats,
          guest_allow_ocr: $("#cfg-guest-ocr").checked,
          guest_allow_byok_llm: $("#cfg-guest-byok").checked,
          registration_mode: $("#cfg-reg-mode").value,
          require_email: $("#cfg-req-email").checked,
          user_max_file_size_mb: Number($("#cfg-user-mb").value),
          user_daily_jobs: Number($("#cfg-user-jobs").value),
          user_allowed_categories: userCats,
          user_allow_ocr: $("#cfg-user-ocr").checked,
          user_allow_byok_llm: $("#cfg-user-byok").checked,
          user_default_preset_llm: $("#cfg-user-default-llm").checked,
        }),
      });
      populateSettingsForms(res.settings);
      showToast("訪客與會員限額規則已即時生效");
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

$("#cfg-llm-provider").addEventListener("change", () => {
  const prov = $("#cfg-llm-provider").value;
  renderLLMChips(prov);
  const defaults = Object.values(LLM_PROVIDER_DEFAULTS).map((x) => x.baseUrl);
  const curUrl = $("#cfg-llm-url").value.trim();
  if (!curUrl || defaults.includes(curUrl)) {
    $("#cfg-llm-url").value = LLM_PROVIDER_DEFAULTS[prov].baseUrl;
  }
});

$("#adm-llm-chips").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-adm-model]");
  if (!btn) return;
  $("#cfg-llm-model").value = btn.dataset.admModel;
});

$("#adm-llm-clear-key").addEventListener("click", () => {
  state.clearKeyFlag = true;
  $("#cfg-llm-key").value = "";
  $("#adm-llm-key-status").textContent = "已標記清空金鑰，點擊「儲存預設大模型設定」後生效。";
});

$("#adm-llm-test-btn").addEventListener("click", async () => {
  const btn = $("#adm-llm-test-btn");
  const resBox = $("#adm-llm-test-res");
  btn.disabled = true;
  btn.textContent = "測試連線中…";
  resBox.classList.add("hidden");
  try {
    const data = await apiFetch("/api/admin/llm/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider: $("#cfg-llm-provider").value,
        base_url: $("#cfg-llm-url").value.trim(),
        model: $("#cfg-llm-model").value.trim(),
        api_key: $("#cfg-llm-key").value.trim(),
      }),
    });
    resBox.className = "llm-test-result ok";
    resBox.textContent = `連線成功：${data.provider} / ${data.model}（延遲 ${data.latency_ms} ms，回應：${data.sample_reply}）`;
  } catch (err) {
    resBox.className = "llm-test-result err";
    resBox.textContent = err.message || "連線測試失敗";
  } finally {
    btn.disabled = false;
    btn.textContent = "測試連線（驗證目前或已存設定）";
  }
});

$("#admin-llm-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const payload = {
      preset_llm_enabled: $("#cfg-llm-enabled").checked,
      llm_provider: $("#cfg-llm-provider").value,
      llm_base_url: $("#cfg-llm-url").value.trim(),
      llm_model: $("#cfg-llm-model").value.trim(),
      llm_max_pages: Number($("#cfg-llm-max-pages").value),
      llm_timeout_seconds: Number($("#cfg-llm-timeout").value),
      user_daily_llm_jobs: Number($("#cfg-llm-user-jobs").value),
      user_daily_llm_pages: Number($("#cfg-llm-user-pages").value),
      global_daily_llm_pages: Number($("#cfg-llm-global-pages").value),
    };
    const newKey = $("#cfg-llm-key").value.trim();
    if (newKey) {
      payload.llm_api_key = newKey;
    } else if (state.clearKeyFlag) {
      payload.clear_llm_api_key = true;
    }
    try {
      const res = await apiFetch("/api/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      populateSettingsForms(res.settings);
      showToast("伺服器預設大模型設定已加密保存並生效");
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

// === 使用者管理 ===
async function loadUsers() {
  const tbody = $("#users-tbody");
  try {
    const q = $("#user-search-input").value.trim();
    const res = await apiFetch(`/api/admin/users?search=${encodeURIComponent(q)}`);
    state.users = res.users || [];
    renderUsersTable();
  } catch (err) {
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">${escapeHtml(err.message || "無法載入帳號列表")}</td></tr>`;
    }
  }
}

function renderUsersTable() {
  const tbody = $("#users-tbody");
  if (state.users.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">目前沒有符合條件的帳號。</td></tr>`;
    return;
  }
  tbody.innerHTML = state.users
    .map((u) => {
      const isAdm = u.role === "admin";
      const overrides = [];
      if (u.custom_max_file_size_mb != null) overrides.push(`${u.custom_max_file_size_mb} MB`);
      if (u.custom_daily_jobs_limit != null) overrides.push(`日限 ${u.custom_daily_jobs_limit === 0 ? "不限" : u.custom_daily_jobs_limit} 次`);
      if (u.custom_daily_llm_pages_limit != null) overrides.push(`AI ${u.custom_daily_llm_pages_limit === 0 ? "不限" : u.custom_daily_llm_pages_limit} 頁`);
      const ovText = isAdm ? "管理員無上限" : overrides.length ? overrides.join(" · ") : "跟隨會員預設";
      const tu = u.today_usage || {};

      return `
        <tr>
          <td>
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <strong>@${escapeHtml(u.username)}</strong>
              <span class="badge ${isAdm ? "badge-admin" : "badge-member"}">${isAdm ? "管理員" : "會員"}</span>
            </div>
            <div style="font-size:11.5px; color:var(--ink-muted);">
              ${u.email ? escapeHtml(u.email) : "未填 Email"}${u.note ? ` · ${escapeHtml(u.note)}` : ""}
            </div>
          </td>
          <td>
            <span class="badge ${u.is_active ? "badge-local" : "badge-err"}">${u.is_active ? "啟用中" : "已停用"}</span>
          </td>
          <td>
            ${
              isAdm
                ? `<span class="badge badge-local">永遠開通</span>`
                : `<button type="button" class="btn btn-sm ${u.can_use_preset_llm ? "btn-subtle" : "btn-ghost"}" data-toggle-llm="${u.id}" data-val="${u.can_use_preset_llm ? "0" : "1"}">${
                    u.can_use_preset_llm ? "已開通" : "未開通"
                  }</button>`
            }
          </td>
          <td class="mono" style="font-size:12px;">${tu.server_jobs ?? 0} 次 / ${tu.llm_pages ?? 0} 頁</td>
          <td style="font-size:12px; color:var(--ink-secondary);">${escapeHtml(ovText)}</td>
          <td>
            <div class="inline-actions">
              <button type="button" class="btn btn-ghost btn-sm" data-edit-user="${u.id}">編輯</button>
              <button type="button" class="btn btn-ghost btn-sm" data-reset-pw="${u.id}">改密</button>
              ${
                !isAdm
                  ? `<button type="button" class="btn btn-ghost btn-sm" data-toggle-active="${u.id}" data-val="${u.is_active ? "0" : "1"}">${
                      u.is_active ? "停用" : "啟用"
                    }</button>
                    <button type="button" class="btn btn-danger-ghost btn-sm" data-del-user="${u.id}">刪除</button>`
                  : ""
              }
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

$("#user-search-btn").addEventListener("click", loadUsers);
$("#user-search-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    loadUsers();
  }
});

$("#toggle-add-user-btn").addEventListener("click", () => {
  $("#add-user-form").classList.toggle("hidden");
});
$("#nu-cancel-btn").addEventListener("click", () => {
  $("#add-user-form").classList.add("hidden");
});

$("#add-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const maxMbRaw = $("#nu-max-mb").value.trim();
    try {
      await apiFetch("/api/admin/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("#nu-username").value.trim(),
          password: $("#nu-password").value,
          email: $("#nu-email").value.trim(),
          can_use_preset_llm: $("#nu-preset-llm").checked,
          custom_max_file_size_mb: maxMbRaw ? Number(maxMbRaw) : null,
          note: $("#nu-note").value.trim(),
        }),
      });
      $("#add-user-form").reset();
      $("#nu-preset-llm").checked = true;
      $("#add-user-form").classList.add("hidden");
      showToast("已建立會員帳號");
      await loadUsers();
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

$("#users-tbody").addEventListener("click", async (e) => {
  const tLlm = e.target.closest("[data-toggle-llm]");
  if (tLlm) {
    const uid = Number(tLlm.dataset.toggleLlm);
    const val = tLlm.dataset.val === "1";
    try {
      await apiFetch(`/api/admin/users/${uid}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ can_use_preset_llm: val }),
      });
      showToast(val ? "已為該會員開通預設大模型權限" : "已關閉該會員預設大模型權限");
      await loadUsers();
    } catch (err) {
      showToast(err.message, true);
    }
    return;
  }

  const tAct = e.target.closest("[data-toggle-active]");
  if (tAct) {
    const uid = Number(tAct.dataset.toggleActive);
    const val = tAct.dataset.val === "1";
    try {
      await apiFetch(`/api/admin/users/${uid}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: val }),
      });
      showToast(val ? "已重新啟用帳號" : "已停用帳號並強制登出");
      await loadUsers();
    } catch (err) {
      showToast(err.message, true);
    }
    return;
  }

  const editBtn = e.target.closest("[data-edit-user]");
  if (editBtn) {
    const u = state.users.find((x) => x.id === Number(editBtn.dataset.editUser));
    if (!u) return;
    $("#eu-id").value = String(u.id);
    $("#edit-user-sub").textContent = `@${u.username}（${u.role === "admin" ? "管理員" : "會員"}）`;
    $("#eu-email").value = u.email || "";
    $("#eu-max-mb").value = u.custom_max_file_size_mb ?? "";
    $("#eu-daily-jobs").value = u.custom_daily_jobs_limit ?? "";
    $("#eu-llm-jobs").value = u.custom_daily_llm_limit ?? "";
    $("#eu-llm-pages").value = u.custom_daily_llm_pages_limit ?? "";
    $("#eu-note").value = u.note || "";
    $("#eu-active").checked = Boolean(u.is_active);
    $("#eu-active").disabled = u.role === "admin";
    $("#eu-preset-llm").checked = Boolean(u.can_use_preset_llm);
    $("#eu-preset-llm").disabled = u.role === "admin";
    $("#edit-user-overlay").classList.remove("hidden");
    return;
  }

  const rpwBtn = e.target.closest("[data-reset-pw]");
  if (rpwBtn) {
    const u = state.users.find((x) => x.id === Number(rpwBtn.dataset.resetPw));
    if (!u) return;
    $("#rpw-id").value = String(u.id);
    $("#rpw-sub").textContent = `目標帳號：@${u.username}`;
    $("#rpw-pass").value = "";
    $("#reset-pw-overlay").classList.remove("hidden");
    setTimeout(() => $("#rpw-pass").focus(), 40);
    return;
  }

  const delBtn = e.target.closest("[data-del-user]");
  if (delBtn) {
    const uid = Number(delBtn.dataset.delUser);
    const u = state.users.find((x) => x.id === uid);
    if (!confirm(`確定要永久刪除帳號「@${u?.username || uid}」嗎？此動作無法復原。`)) return;
    try {
      await apiFetch(`/api/admin/users/${uid}`, { method: "DELETE" });
      showToast("已刪除帳號");
      await loadUsers();
      await loadOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  }
});

function closeEditUserModal() {
  $("#edit-user-overlay").classList.add("hidden");
}
$("#edit-user-close").addEventListener("click", closeEditUserModal);
$("#eu-cancel").addEventListener("click", closeEditUserModal);
$("#edit-user-overlay").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) closeEditUserModal();
});

$("#edit-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const uid = Number($("#eu-id").value);
    const emailVal = $("#eu-email").value.trim();
    const maxMbVal = $("#eu-max-mb").value.trim();
    const jobsVal = $("#eu-daily-jobs").value.trim();
    const llmJobsVal = $("#eu-llm-jobs").value.trim();
    const llmPagesVal = $("#eu-llm-pages").value.trim();

    const body = {
      note: $("#eu-note").value.trim(),
    };
    if (!$("#eu-active").disabled) body.is_active = $("#eu-active").checked;
    if (!$("#eu-preset-llm").disabled) body.can_use_preset_llm = $("#eu-preset-llm").checked;

    if (emailVal) body.email = emailVal;
    else body.clear_email = true;

    if (maxMbVal !== "") body.custom_max_file_size_mb = Number(maxMbVal);
    else body.clear_custom_max_file_size_mb = true;

    if (jobsVal !== "") body.custom_daily_jobs_limit = Number(jobsVal);
    else body.clear_custom_daily_jobs_limit = true;

    if (llmJobsVal !== "") body.custom_daily_llm_limit = Number(llmJobsVal);
    else body.clear_custom_daily_llm_limit = true;

    if (llmPagesVal !== "") body.custom_daily_llm_pages_limit = Number(llmPagesVal);
    else body.clear_custom_daily_llm_pages_limit = true;

    try {
      await apiFetch(`/api/admin/users/${uid}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      closeEditUserModal();
      showToast("會員設定已更新");
      await loadUsers();
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

function closeResetPwModal() {
  $("#reset-pw-overlay").classList.add("hidden");
}
$("#rpw-close").addEventListener("click", closeResetPwModal);
$("#rpw-cancel").addEventListener("click", closeResetPwModal);
$("#reset-pw-overlay").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) closeResetPwModal();
});

$("#reset-pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const uid = Number($("#rpw-id").value);
    try {
      await apiFetch(`/api/admin/users/${uid}/reset-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ new_password: $("#rpw-pass").value }),
      });
      closeResetPwModal();
      const isSelf = state.adminUser && Number(state.adminUser.id) === uid;
      showToast(
        isSelf
          ? "已更新管理員密碼（目前連線已自動續期，其他裝置已登出）"
          : "已重設密碼（該帳號先前登入已自動失效）"
      );
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

// === 邀請碼管理 ===
async function loadInvites() {
  const tbody = $("#invites-tbody");
  try {
    const res = await apiFetch("/api/admin/invites");
    state.invites = res.invites || [];
    renderInvitesTable();
  } catch (err) {
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">${escapeHtml(err.message || "無法載入邀請碼列表")}</td></tr>`;
    }
  }
}

function renderInvitesTable() {
  const tbody = $("#invites-tbody");
  if (state.invites.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">尚未建立任何邀請碼。</td></tr>`;
    return;
  }
  const now = Date.now() / 1000;
  tbody.innerHTML = state.invites
    .map((inv) => {
      const expired = inv.expires_at != null && inv.expires_at < now;
      const exhausted = inv.max_uses > 0 && inv.used_count >= inv.max_uses;
      let statusHtml = `<span class="badge badge-local">有效</span>`;
      if (!inv.is_active) statusHtml = `<span class="badge badge-err">已停用</span>`;
      else if (expired) statusHtml = `<span class="badge badge-warn">已過期</span>`;
      else if (exhausted) statusHtml = `<span class="badge badge-server">已用罄</span>`;

      return `
        <tr>
          <td>
            <strong class="mono">${escapeHtml(inv.code)}</strong>
            <button type="button" class="btn btn-ghost btn-sm" style="margin-left:6px; padding:2px 7px;" data-copy-inv="${escapeHtml(inv.code)}">複製</button>
          </td>
          <td class="mono">${inv.used_count} / ${inv.max_uses === 0 ? "∞" : inv.max_uses}</td>
          <td class="mono" style="font-size:12px;">${inv.expires_at ? formatDate(inv.expires_at) : "永久"}</td>
          <td style="font-size:12px; color:var(--ink-secondary);">${escapeHtml(inv.note || "—")}</td>
          <td>${statusHtml}</td>
          <td>
            <div class="inline-actions">
              <button type="button" class="btn btn-ghost btn-sm" data-toggle-inv="${escapeHtml(inv.code)}" data-val="${inv.is_active ? "0" : "1"}">${
                inv.is_active ? "停用" : "啟用"
              }</button>
              <button type="button" class="btn btn-danger-ghost btn-sm" data-del-inv="${escapeHtml(inv.code)}">刪除</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

$("#create-invite-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await withSubmitLock(e.currentTarget, async () => {
    const daysRaw = $("#inv-days").value.trim();
    try {
      const res = await apiFetch("/api/admin/invites", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code: $("#inv-code").value.trim(),
          max_uses: Number($("#inv-max-uses").value),
          expires_days: daysRaw ? Number(daysRaw) : null,
          note: $("#inv-note").value.trim(),
        }),
      });
      $("#create-invite-form").reset();
      $("#inv-max-uses").value = "1";
      showToast(`已產生邀請碼：${res.invite.code}`);
      await loadInvites();
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

$("#invites-tbody").addEventListener("click", async (e) => {
  const cp = e.target.closest("[data-copy-inv]");
  if (cp) {
    const ok = await copyTextSafeAdmin(cp.dataset.copyInv);
    showToast(ok ? `已複製邀請碼：${cp.dataset.copyInv}` : cp.dataset.copyInv);
    return;
  }

  const tg = e.target.closest("[data-toggle-inv]");
  if (tg) {
    const code = tg.dataset.toggleInv;
    const val = tg.dataset.val === "1";
    try {
      await apiFetch(`/api/admin/invites/${encodeURIComponent(code)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: val }),
      });
      showToast(val ? "已啟用邀請碼" : "已停用邀請碼");
      await loadInvites();
    } catch (err) {
      showToast(err.message, true);
    }
    return;
  }

  const del = e.target.closest("[data-del-inv]");
  if (del) {
    const code = del.dataset.delInv;
    if (!confirm(`確定刪除邀請碼「${code}」？`)) return;
    try {
      await apiFetch(`/api/admin/invites/${encodeURIComponent(code)}`, { method: "DELETE" });
      showToast("已刪除邀請碼");
      await loadInvites();
    } catch (err) {
      showToast(err.message, true);
    }
  }
});

// === 安全與操作審計日誌 ===
const AUDIT_ACTION_LABELS = {
  login_failed: "登入失敗",
  admin_login: "管理員登入",
  admin_login_denied: "越權登入攔截",
  password_changed: "變更密碼",
  user_created: "建立帳號",
  user_updated: "修改帳號",
  user_password_reset: "重設帳號密碼",
  user_deleted: "刪除帳號",
  invite_created: "建立邀請碼",
  invite_toggled: "切換邀請碼",
  invite_deleted: "刪除邀請碼",
  settings_updated: "修改設定",
  settings_reset_defaults: "重設預設值",
  settings_exported: "匯出設定",
  settings_imported: "匯入設定",
  db_optimized: "壓實資料庫",
  db_backup_downloaded: "下載熱備份",
  audit_exported: "匯出日誌 CSV",
  queue_cancel: "取消佇列任務",
  storage_purged: "清空暫存",
};

const AUDIT_DANGER_ACTIONS = new Set([
  "login_failed",
  "admin_login_denied",
  "user_deleted",
  "invite_deleted",
  "storage_purged",
]);

async function loadAuditLogs() {
  const tbody = $("#audit-tbody");
  if (!tbody) return;
  try {
    const q = ($("#audit-search-input")?.value || "").trim();
    const act = ($("#audit-action-filter")?.value || "").trim();
    const qs = new URLSearchParams({ limit: "120" });
    if (q) qs.set("q", q);
    if (act) qs.set("action", act);
    const res = await apiFetch(`/api/admin/audit?${qs.toString()}`);
    const logs = res.logs || [];
    if (logs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-state">查無符合條件的安全或操作紀錄。</td></tr>`;
      return;
    }
    tbody.innerHTML = logs
      .map(
        (l) => `
        <tr>
          <td class="mono" style="font-size:12px; white-space:nowrap;">${formatDate(l.created_at)}</td>
          <td><strong>${escapeHtml(l.actor)}</strong></td>
          <td><span class="badge ${AUDIT_DANGER_ACTIONS.has(l.action) ? "badge-err" : "badge-server"}" title="${escapeHtml(l.action)}">${escapeHtml(AUDIT_ACTION_LABELS[l.action] || l.action)}</span></td>
          <td style="font-size:12px; color:var(--ink-secondary);">${escapeHtml(l.detail)}</td>
          <td class="mono" style="font-size:12px; color:var(--ink-muted);">${escapeHtml(l.ip)}</td>
        </tr>`
      )
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">${escapeHtml(err.message)}</td></tr>`;
  }
}

$("#audit-export-btn")?.addEventListener("click", () => {
  const q = ($("#audit-search-input")?.value || "").trim();
  const act = ($("#audit-action-filter")?.value || "").trim();
  const qs = new URLSearchParams();
  if (q) qs.set("q", q);
  if (act) qs.set("action", act);
  window.location.href = `/api/admin/audit/export${qs.toString() ? `?${qs.toString()}` : ""}`;
});

$("#audit-refresh-btn")?.addEventListener("click", async () => {
  await loadAuditLogs();
  showToast("已更新安全與操作日誌");
});
$("#audit-action-filter")?.addEventListener("change", loadAuditLogs);
$("#audit-search-input")?.addEventListener("input", () => {
  clearTimeout(state.auditSearchTimer);
  state.auditSearchTimer = setTimeout(loadAuditLogs, 220);
});

// === 啟動流程 ===
async function bootAdmin() {
  try {
    const auth = await apiFetch("/api/auth/status");
    if (!auth.authenticated || auth.role !== "admin") {
      const note = auth.authenticated
        ? `目前帳號（@${auth.user?.username}）非管理員，請改用管理員帳號登入。`
        : "";
      showAdminLoginGate(note);
      return;
    }
    state.adminUser = auth.user;
    $("#admin-who-badge").textContent = `@${auth.user.username}`;
    $("#admin-who-badge").classList.remove("hidden");
    hideAdminLoginGate();
    await loadOverview();
    stopQueuePolling();
    state.queuePollTimer = setInterval(refreshAdminQueueOnly, 3000);
  } catch (err) {
    showAdminLoginGate(err.message || "無法連線至伺服器");
  }
}

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeEditUserModal();
    closeResetPwModal();
  }
});
window.addEventListener("pagehide", stopQueuePolling);
window.addEventListener("offline", stopQueuePolling);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.adminUser && state.tab === "overview") {
    refreshAdminQueueOnly();
  }
});
window.addEventListener("online", () => {
  if (state.adminUser) {
    stopQueuePolling();
    state.queuePollTimer = setInterval(refreshAdminQueueOnly, 3000);
    refreshAdminQueueOnly();
  }
});

bootAdmin();
