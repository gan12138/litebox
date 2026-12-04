// 輕匣 LiteBox — 模組化零建置前端工作台（含瀏覽器本地照片分流與閱後即焚倒數）

const FORMAT_CATALOG = {
  document: {
    label: "文件",
    inputs: ["pdf", "doc", "docx", "ppt", "pptx"],
    outputs: ["pdf", "docx", "doc", "pptx", "ppt"],
    presets: [
      { value: "high", label: "高畫質" },
      { value: "balanced", label: "均衡（推薦）" },
      { value: "small", label: "極致瘦身" },
    ],
  },
  image: {
    label: "照片",
    inputs: ["heic", "heif", "jpg", "jpeg", "png", "webp", "avif", "gif", "bmp", "tiff", "tif", "ico"],
    outputs: ["jpg", "webp", "png", "avif", "heic", "gif", "bmp", "tiff", "ico", "docx"],
    presets: [
      { value: "high", label: "高畫質 88%" },
      { value: "balanced", label: "均衡 75%（推薦）" },
      { value: "small", label: "省空間 56%" },
    ],
  },
  audio: {
    label: "語音",
    inputs: ["m4a", "caf", "aac", "mp3", "wav", "ogg", "opus", "flac", "aiff", "aif", "amr", "wma", "webm", "3gp"],
    outputs: ["mp3", "m4a", "opus", "ogg", "wav", "aac", "flac", "caf", "aiff"],
    presets: [
      { value: "high", label: "高音質 192k" },
      { value: "balanced", label: "均衡 128k" },
      { value: "voice", label: "語音壓縮 64k 單聲道" },
      { value: "tiny", label: "極致語音 32k 單聲道" },
    ],
  },
};

const EXT_ALIAS = { jpeg: "jpg", heif: "heic", tif: "tiff", aif: "aiff" };
const BROWSER_DEC_EXTS = new Set(["jpg", "jpeg", "png", "webp", "bmp"]);
const QUALITY_MAP = { high: 0.88, balanced: 0.75, small: 0.56 };

const LLM_STORAGE_KEY = "litebox_llm_cfg_v1";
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
    models: ["claude-opus-4-8", "claude-sonnet-4-6"],
  },
};

function loadSavedLLM() {
  try {
    const rawSess = sessionStorage.getItem(LLM_STORAGE_KEY);
    if (rawSess) return { ...JSON.parse(rawSess), sessionOnly: true };
    const rawLocal = localStorage.getItem(LLM_STORAGE_KEY);
    if (rawLocal) return { ...JSON.parse(rawLocal), sessionOnly: false };
  } catch {
    // ignore storage errors
  }
  return { provider: "openai", baseUrl: "", model: "", apiKey: "", sessionOnly: false };
}

function saveLLMToStorage(cfg) {
  localStorage.removeItem(LLM_STORAGE_KEY);
  sessionStorage.removeItem(LLM_STORAGE_KEY);
  if (!cfg.model && !cfg.apiKey && !cfg.baseUrl) return;
  const payload = JSON.stringify({
    provider: cfg.provider || "openai",
    baseUrl: cfg.baseUrl || "",
    model: cfg.model || "",
    apiKey: cfg.apiKey || "",
  });
  if (cfg.sessionOnly) sessionStorage.setItem(LLM_STORAGE_KEY, payload);
  else localStorage.setItem(LLM_STORAGE_KEY, payload);
}

const state = {
  mode: "all",
  info: null,
  llm: loadSavedLLM(),
  staged: [], // { uid, file, name, ext, normExt, category, action, target, preset, pdfMode, maxDim, stripExif }
  localJobs: [], // 瀏覽器本地完成結果
  serverJobs: [], // VPS 後端任務
  pollTimer: null,
  countdownTimer: null,
  isSubmitting: false,
};

const $ = (sel) => document.querySelector(sel);

// === 工具函式 ===
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(bytes)) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatCountdown(sec) {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function showToast(msg, isError = false) {
  const box = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function getExt(filename) {
  const idx = filename.lastIndexOf(".");
  return idx > 0 ? filename.slice(idx + 1).toLowerCase() : "";
}

function normalizeExt(ext) {
  return EXT_ALIAS[ext] || ext;
}

function classifyExt(ext) {
  for (const [cat, meta] of Object.entries(FORMAT_CATALOG)) {
    if (meta.inputs.includes(ext)) return cat;
  }
  return null;
}

function pickDefaultTarget(category, normExt, action) {
  if (action === "compress") return normExt;
  if (category === "document") {
    return normExt === "pdf" ? "docx" : "pdf";
  }
  if (category === "image") {
    if (normExt === "heic") return "jpg";
    if (normExt === "jpg") return "webp";
    return "jpg";
  }
  if (category === "audio") {
    if (normExt === "mp3") return "m4a";
    return "mp3";
  }
  return normExt;
}

function canRunInBrowser(item) {
  const enabled = $("#opt-local-image").checked;
  if (!enabled || item.category !== "image") return false;
  if (!BROWSER_DEC_EXTS.has(item.ext)) return false;
  const tgt = item.action === "compress" ? item.normExt : item.target;
  // JPG / WebP 輸出直接在瀏覽器 Canvas 處理；PNG 僅在有縮放時走本地，否則走後端智慧調色盤壓縮效果好很多
  if (tgt === "jpg" || tgt === "webp") return true;
  if (tgt === "png" && Number(item.maxDim) > 0) return true;
  return false;
}

// === API 封裝 ===
async function apiFetch(url, opts = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...opts });
  if (res.status === 401 && !url.includes("/api/auth/")) {
    showAuthModal();
    throw new Error("存取憑證已失效，請重新輸入密碼。");
  }
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : null;
  if (!res.ok) {
    throw new Error(data?.detail || `請求失敗（HTTP ${res.status}）`);
  }
  return data;
}

// === 認證流程 ===
function showAuthModal() {
  $("#auth-overlay").classList.remove("hidden");
  setTimeout(() => $("#auth-password").focus(), 50);
}

function hideAuthModal() {
  $("#auth-overlay").classList.add("hidden");
  $("#auth-error").classList.add("hidden");
  $("#auth-password").value = "";
}

async function initAuthAndBoot() {
  try {
    const auth = await apiFetch("/api/auth/status");
    if (auth.auth_enabled) {
      $("#logout-btn").classList.remove("hidden");
    }
    if (auth.auth_enabled && !auth.authenticated) {
      showAuthModal();
      return;
    }
    hideAuthModal();
    await loadSystemInfo();
    await refreshServerJobs();
    startPolling();
  } catch (err) {
    showToast(err.message || "無法連線至伺服器", true);
  }
}

$("#auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw = $("#auth-password").value;
  const errEl = $("#auth-error");
  const btn = $("#auth-submit");
  errEl.classList.add("hidden");
  btn.disabled = true;
  try {
    await apiFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: pw }),
    });
    hideAuthModal();
    showToast("已解鎖進入工作台");
    await loadSystemInfo();
    await refreshServerJobs();
    startPolling();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

$("#logout-btn").addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" });
  showAuthModal();
});

function isLLMReady() {
  const srv = state.info?.llm;
  if (srv?.server_configured) return true;
  const localHost = /localhost|127\.0\.0\.1|host\.docker\.internal/i.test(state.llm.baseUrl || "");
  return Boolean(state.llm.model && (state.llm.apiKey || localHost));
}

function updateLLMBadge() {
  const dot = $("#llm-dot");
  const label = $("#llm-btn-label");
  const srv = state.info?.llm;
  if (state.llm.model && (state.llm.apiKey || /localhost|127\.0\.0\.1/i.test(state.llm.baseUrl || ""))) {
    dot.classList.remove("off", "warn");
    label.textContent = `AI · ${state.llm.model.slice(0, 18)}`;
  } else if (srv?.server_configured) {
    dot.classList.remove("off", "warn");
    label.textContent = `AI · ${srv.model.slice(0, 18)}`;
  } else {
    dot.classList.add("off");
    label.textContent = "AI 引擎";
  }
}

function renderLLMQuickModels(provider) {
  const meta = LLM_PROVIDER_DEFAULTS[provider] || LLM_PROVIDER_DEFAULTS.openai;
  $("#llm-base-url").placeholder = meta.baseUrl;
  $("#llm-quick-models").innerHTML = meta.models
    .map((m) => `<button type="button" class="chip-btn" data-quick-model="${escapeHtml(m)}">${escapeHtml(m)}</button>`)
    .join("");
}

function openLLMModal() {
  const srv = state.info?.llm;
  const banner = $("#llm-server-banner");
  if (srv?.server_configured) {
    banner.textContent = `伺服器 .env 已預設接入：${srv.provider} / ${srv.model}（單次上限 ${srv.max_pages} 頁；下方留空即可直接使用，填寫則優先使用本機設定）`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const prov = state.llm.provider || "openai";
  $("#llm-provider").value = prov;
  $("#llm-base-url").value = state.llm.baseUrl || "";
  $("#llm-model").value = state.llm.model || "";
  $("#llm-api-key").value = state.llm.apiKey || "";
  $("#llm-session-only").checked = Boolean(state.llm.sessionOnly);
  $("#llm-test-result").classList.add("hidden");
  renderLLMQuickModels(prov);
  $("#llm-overlay").classList.remove("hidden");
}

function closeLLMModal() {
  $("#llm-overlay").classList.add("hidden");
}

$("#llm-btn").addEventListener("click", openLLMModal);
$("#llm-close-btn").addEventListener("click", closeLLMModal);
$("#llm-overlay").addEventListener("click", (e) => {
  if (e.target === $("#llm-overlay")) closeLLMModal();
});

$("#llm-provider").addEventListener("change", () => {
  const prov = $("#llm-provider").value;
  renderLLMQuickModels(prov);
  const defaults = Object.values(LLM_PROVIDER_DEFAULTS).map((x) => x.baseUrl);
  const curUrl = $("#llm-base-url").value.trim();
  if (!curUrl || defaults.includes(curUrl)) {
    $("#llm-base-url").value = LLM_PROVIDER_DEFAULTS[prov].baseUrl;
  }
});

$("#llm-quick-models").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-quick-model]");
  if (!btn) return;
  $("#llm-model").value = btn.dataset.quickModel;
});

$("#llm-test-btn").addEventListener("click", async () => {
  const btn = $("#llm-test-btn");
  const resBox = $("#llm-test-result");
  btn.disabled = true;
  btn.textContent = "測試中…";
  resBox.classList.add("hidden");
  try {
    const data = await apiFetch("/api/llm/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider: $("#llm-provider").value,
        base_url: $("#llm-base-url").value.trim(),
        model: $("#llm-model").value.trim(),
        api_key: $("#llm-api-key").value.trim(),
      }),
    });
    resBox.className = "llm-test-result ok";
    resBox.textContent = `連線成功：${data.provider} / ${data.model}（延遲 ${data.latency_ms} ms）`;
  } catch (err) {
    resBox.className = "llm-test-result err";
    resBox.textContent = err.message || "連線測試失敗";
  } finally {
    btn.disabled = false;
    btn.textContent = "測試連線";
  }
});

$("#llm-clear-btn").addEventListener("click", () => {
  state.llm = { provider: "openai", baseUrl: "", model: "", apiKey: "", sessionOnly: false };
  saveLLMToStorage(state.llm);
  $("#llm-base-url").value = "";
  $("#llm-model").value = "";
  $("#llm-api-key").value = "";
  $("#llm-test-result").classList.add("hidden");
  updateLLMBadge();
  showToast("已清除本機瀏覽器的外部 LLM 設定");
});

$("#llm-form").addEventListener("submit", (e) => {
  e.preventDefault();
  state.llm = {
    provider: $("#llm-provider").value,
    baseUrl: $("#llm-base-url").value.trim(),
    model: $("#llm-model").value.trim(),
    apiKey: $("#llm-api-key").value.trim(),
    sessionOnly: $("#llm-session-only").checked,
  };
  saveLLMToStorage(state.llm);
  updateLLMBadge();
  closeLLMModal();
  showToast("已儲存外部 AI 視覺引擎設定");
});

// === 系統資訊、引擎狀態與空間儀表 ===
async function loadSystemInfo() {
  const info = await apiFetch("/api/info");
  state.info = info;
  updateStorageMeter(info.storage);
  updateEnginePopover(info.capabilities, info.queue);
  updateLLMBadge();
  $("#limit-hint").textContent = `單檔上限 ${info.limits.max_file_size_mb} MB`;
  $("#ttl-chip").textContent = `TTL ${info.limits.ttl_minutes}m`;
}

function updateStorageMeter(storage) {
  if (!storage) return;
  const usedMb = (storage.temp_used_bytes / (1024 * 1024)).toFixed(1);
  const limitMb = Math.round(storage.temp_limit_bytes / (1024 * 1024));
  const pct = Math.min(100, (storage.temp_used_bytes / Math.max(1, storage.temp_limit_bytes)) * 100);
  $("#storage-text").textContent = `${usedMb} / ${limitMb} MB`;
  const bar = $("#storage-bar");
  bar.style.width = `${pct.toFixed(1)}%`;
  bar.classList.remove("warn", "danger");
  if (pct >= 80) bar.classList.add("danger");
  else if (pct >= 55) bar.classList.add("warn");
}

function updateEnginePopover(caps, queue) {
  if (!caps) return;
  const eng = caps.engines;
  const items = [
    { name: "Apple HEIC / 照片", ok: eng.pillow_heif },
    { name: "AVIF / WebP 影像", ok: eng.pillow_avif && eng.pillow_webp },
    { name: "FFmpeg 語音 / CAF", ok: eng.ffmpeg },
    { name: "PyMuPDF / pdf2docx", ok: eng.pymupdf && eng.pdf2docx },
    { name: "PP-OCRv6 離線辨識", ok: eng.rapidocr },
    { name: "LibreOffice (Office)", ok: eng.libreoffice },
    { name: "Ghostscript (PDF 壓縮)", ok: eng.ghostscript },
  ];
  $("#engine-list").innerHTML = items
    .map(
      (i) =>
        `<div class="engine-item"><span>${escapeHtml(i.name)}</span><span class="${
          i.ok ? "engine-state-ok" : "engine-state-off"
        }">${i.ok ? "就緒" : "備援模式"}</span></div>`
    )
    .join("");

  const dot = $("#engine-dot");
  if (!eng.libreoffice || !eng.ghostscript) {
    dot.classList.add("warn");
    $("#engine-hint").textContent =
      "目前為本機輕量模式（部分 Office / PDF 採用內建備援引擎）；部署隨附 Docker 映像檔至 VPS 後將自動啟用完整 LibreOffice + Ghostscript。";
  } else {
    dot.classList.remove("warn");
    $("#engine-hint").textContent = "所有轉檔與壓縮引擎皆已就緒，單工排隊保護 1C1G 記憶體穩定運作。";
  }

  if (queue) {
    $("#queue-badge").textContent = queue.processing
      ? `執行中（尚有 ${queue.queued_count} 個排隊）`
      : "單工佇列閒置";
  }
}

$("#engine-btn").addEventListener("click", () => {
  const pop = $("#engine-popover");
  const open = pop.classList.toggle("hidden") === false;
  $("#engine-btn").setAttribute("aria-expanded", String(open));
});

$("#purge-btn").addEventListener("click", async () => {
  const btn = $("#purge-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/storage/purge", { method: "POST" });
    updateStorageMeter(res.storage);
    await refreshServerJobs();
    showToast(`已清空伺服器暫存（清除 ${res.purged_count} 筆暫存目錄）`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

// === 分類頁籤與拖放區 ===
function updateAcceptAttr() {
  const input = $("#file-input");
  const map = {
    all: [...FORMAT_CATALOG.document.inputs, ...FORMAT_CATALOG.image.inputs, ...FORMAT_CATALOG.audio.inputs],
    document: FORMAT_CATALOG.document.inputs,
    image: FORMAT_CATALOG.image.inputs,
    audio: FORMAT_CATALOG.audio.inputs,
  };
  const exts = map[state.mode] || map.all;
  const acceptList = exts.map((e) => `.${e}`);
  if (state.mode === "image" || state.mode === "all") acceptList.push("image/*");
  if (state.mode === "audio" || state.mode === "all") acceptList.push("audio/*");
  input.setAttribute("accept", acceptList.join(","));

  const descMap = {
    all: "支援 PDF / Word / PPT 互轉與壓縮、Apple HEIC 與各式照片、Apple CAF / M4A 與常見語音格式",
    document: "支援 PDF、DOC、DOCX、PPT、PPTX 互相轉換與 PDF / Office 檔案瘦身壓縮",
    image: "支援 Apple HEIC/HEIF、JPG、PNG、WebP、AVIF、GIF、BMP、TIFF、ICO 互轉與畫質尺寸壓縮",
    audio: "支援 Apple M4A / CAF / AAC、MP3、WAV、OGG、Opus、FLAC、AIFF、AMR 互轉與單聲道語音壓縮",
  };
  $("#drop-desc").textContent = descMap[state.mode];
}

document.querySelectorAll(".mode-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mode-tab").forEach((b) => {
      b.classList.remove("active");
      b.setAttribute("aria-selected", "false");
    });
    btn.classList.add("active");
    btn.setAttribute("aria-selected", "true");
    state.mode = btn.dataset.mode;
    updateAcceptAttr();
  });
});

const dropzone = $("#dropzone");
const fileInput = $("#file-input");

dropzone.addEventListener("click", () => fileInput.click());
dropzone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInput.click();
  }
});

dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});

dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));

dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer?.files?.length) {
    addFilesToStaging(Array.from(e.dataTransfer.files));
  }
});

fileInput.addEventListener("change", () => {
  if (fileInput.files?.length) {
    addFilesToStaging(Array.from(fileInput.files));
    fileInput.value = "";
  }
});

$("#opt-local-image").addEventListener("change", () => renderStaging());

function addFilesToStaging(files) {
  const maxMb = state.info?.limits?.max_file_size_mb || 100;
  const maxBytes = maxMb * 1024 * 1024;
  let rejected = 0;

  for (const file of files) {
    const ext = getExt(file.name);
    const category = classifyExt(ext);
    if (!category) {
      rejected++;
      showToast(`不支援的檔案格式：${file.name}`, true);
      continue;
    }
    const normExt = normalizeExt(ext);
    const defaultAction = "convert";
    const defaultTarget = pickDefaultTarget(category, normExt, defaultAction);
    const item = {
      uid: `st_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
      file,
      name: file.name,
      ext,
      normExt,
      category,
      action: defaultAction,
      target: defaultTarget,
      preset: category === "audio" ? "voice" : "balanced",
      pdfMode: "auto",
      maxDim: 0,
      stripExif: true,
    };
    if (!canRunInBrowser(item) && file.size > maxBytes) {
      rejected++;
      showToast(`${file.name} 超過伺服器單檔上限（${maxMb} MB）`, true);
      continue;
    }
    state.staged.push(item);
  }
  if (rejected === 0 && files.length > 0) {
    renderStaging();
  } else {
    renderStaging();
  }
}

function renderStaging() {
  const sec = $("#staging-section");
  const listEl = $("#staging-list");
  $("#staging-count").textContent = String(state.staged.length);
  $("#start-btn").textContent = `開始處理（${state.staged.length} 個檔案）`;

  if (state.staged.length === 0) {
    sec.classList.add("hidden");
    listEl.innerHTML = "";
    return;
  }
  sec.classList.remove("hidden");

  // 檢查是否所有檔案屬於同一類別（>= 2 檔）以顯示批次設定列
  const categories = new Set(state.staged.map((s) => s.category));
  const batchBar = $("#batch-bar");
  if (categories.size === 1 && state.staged.length >= 2) {
    const cat = [...categories][0];
    const meta = FORMAT_CATALOG[cat];
    batchBar.classList.remove("hidden");
    const tgtSel = $("#batch-target");
    const preSel = $("#batch-preset");
    if (tgtSel.dataset.cat !== cat) {
      tgtSel.dataset.cat = cat;
      tgtSel.innerHTML = meta.outputs.map((o) => `<option value="${o}">轉為 .${o.toUpperCase()}</option>`).join("");
      preSel.innerHTML = meta.presets.map((p) => `<option value="${p.value}">${escapeHtml(p.label)}</option>`).join("");
    }
    tgtSel.classList.toggle("hidden", $("#batch-action").value === "compress");
  } else {
    batchBar.classList.add("hidden");
  }

  listEl.innerHTML = state.staged
    .map((item) => {
      const meta = FORMAT_CATALOG[item.category];
      const isLocal = canRunInBrowser(item);
      const targetOpts = meta.outputs
        .map((o) => {
          const suffix = item.category === "image" && o === "docx" ? "（OCR 轉 Word）" : "";
          return `<option value="${o}" ${item.target === o ? "selected" : ""}>輸出 .${o.toUpperCase()}${suffix}</option>`;
        })
        .join("");
      const presetOpts = meta.presets
        .map((p) => `<option value="${p.value}" ${item.preset === p.value ? "selected" : ""}>${escapeHtml(p.label)}</option>`)
        .join("");

      const isPdfToWord =
        item.category === "document" &&
        item.action === "convert" &&
        item.normExt === "pdf" &&
        (item.target === "docx" || item.target === "doc");
      const isImgToWord = item.category === "image" && item.action === "convert" && item.target === "docx";

      const docPdfWordExtras = isPdfToWord
        ? `
          <select class="select-input select-sm" data-uid="${item.uid}" data-field="pdfMode" aria-label="PDF 轉 Word 引擎模式">
            <option value="auto" ${item.pdfMode === "auto" ? "selected" : ""}>智慧高精度（本地免費・文字＋OCR）</option>
            <option value="llm" ${item.pdfMode === "llm" ? "selected" : ""}>AI 視覺高還原（外部 LLM・框線表格／公式／OCR）</option>
            <option value="layout" ${item.pdfMode === "layout" ? "selected" : ""}>版面還原（本地 pdf2docx・防裁切）</option>
            <option value="ocr" ${item.pdfMode === "ocr" ? "selected" : ""}>強制本地 OCR（本地 PP-OCRv6）</option>
          </select>
        `
        : isImgToWord
        ? `
          <select class="select-input select-sm" data-uid="${item.uid}" data-field="pdfMode" aria-label="照片轉 Word 引擎模式">
            <option value="llm" ${item.pdfMode === "llm" ? "selected" : ""}>AI 視覺高還原（外部 LLM・框線表格／公式／OCR）</option>
            <option value="ocr" ${item.pdfMode !== "llm" ? "selected" : ""}>本地離線 OCR（PP-OCRv6・免費）</option>
          </select>
        `
        : "";

      const imageExtras =
        item.category === "image" && !isImgToWord
          ? `
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="maxDim" aria-label="最大邊長">
              <option value="0" ${item.maxDim === 0 ? "selected" : ""}>維持原尺寸</option>
              <option value="2560" ${item.maxDim === 2560 ? "selected" : ""}>長邊 ≤ 2560px</option>
              <option value="1920" ${item.maxDim === 1920 ? "selected" : ""}>長邊 ≤ 1920px</option>
              <option value="1280" ${item.maxDim === 1280 ? "selected" : ""}>長邊 ≤ 1280px</option>
              <option value="800" ${item.maxDim === 800 ? "selected" : ""}>長邊 ≤ 800px</option>
            </select>
            <label class="inline-check">
              <input type="checkbox" data-uid="${item.uid}" data-field="stripExif" ${item.stripExif ? "checked" : ""} />
              <span>清 EXIF</span>
            </label>
          `
          : "";

      return `
        <div class="staged-row" data-uid="${item.uid}">
          <div class="staged-top">
            <div class="staged-name-wrap">
              <span class="badge badge-cat">${meta.label}</span>
              <span class="file-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</span>
              <span class="file-size mono">${formatBytes(item.file.size)}</span>
              <span class="badge ${isLocal ? "badge-local" : "badge-server"}">
                ${isLocal ? "瀏覽器本地・零上傳" : "VPS 單工處理"}
              </span>
            </div>
            <button type="button" class="btn btn-ghost btn-icon" data-remove="${item.uid}" title="移除此檔">✕</button>
          </div>
          <div class="staged-controls">
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="action" aria-label="處理動作">
              <option value="convert" ${item.action === "convert" ? "selected" : ""}>轉換格式</option>
              <option value="compress" ${item.action === "compress" ? "selected" : ""}>僅壓縮（保留 .${item.normExt.toUpperCase()}）</option>
            </select>
            ${
              item.action === "convert"
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="target" aria-label="目標格式">${targetOpts}</select>`
                : ""
            }
            ${
              !isImgToWord
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="preset" aria-label="品質壓縮等級">${presetOpts}</select>`
                : ""
            }
            ${docPdfWordExtras}
            ${imageExtras}
          </div>
        </div>
      `;
    })
    .join("");
}

$("#staging-list").addEventListener("change", (e) => {
  const el = e.target;
  const uid = el.dataset.uid;
  const field = el.dataset.field;
  if (!uid || !field) return;
  const item = state.staged.find((s) => s.uid === uid);
  if (!item) return;

  if (field === "stripExif") {
    item.stripExif = el.checked;
  } else if (field === "maxDim") {
    item.maxDim = Number(el.value) || 0;
  } else if (field === "action") {
    item.action = el.value;
    item.target = pickDefaultTarget(item.category, item.normExt, item.action);
  } else {
    item[field] = el.value;
    if (field === "target" && item.category === "image" && item.target === "docx") {
      item.pdfMode = isLLMReady() ? "llm" : "ocr";
    }
    if (field === "pdfMode" && item.pdfMode === "llm" && !isLLMReady()) {
      showToast("請先完成「AI 引擎」設定以啟用外部 LLM 視覺還原", true);
      openLLMModal();
    }
  }
  renderStaging();
});

$("#staging-list").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-remove]");
  if (!btn) return;
  const uid = btn.dataset.remove;
  state.staged = state.staged.filter((s) => s.uid !== uid);
  renderStaging();
});

$("#batch-action").addEventListener("change", () => {
  $("#batch-target").classList.toggle("hidden", $("#batch-action").value === "compress");
});

$("#apply-batch-btn").addEventListener("click", () => {
  const action = $("#batch-action").value;
  const target = $("#batch-target").value;
  const preset = $("#batch-preset").value;
  for (const item of state.staged) {
    item.action = action;
    item.target = action === "compress" ? item.normExt : target;
    item.preset = preset;
  }
  renderStaging();
  showToast("已套用批次設定至全部待處理檔案");
});

$("#clear-staging-btn").addEventListener("click", () => {
  state.staged = [];
  renderStaging();
});

// === 瀏覽器本地照片極速處理（零 VPS 流量） ===
async function processImageLocally(item) {
  const targetExt = item.action === "compress" ? item.normExt : item.target;
  const mimeMap = { jpg: "image/jpeg", webp: "image/webp", png: "image/png" };
  const targetMime = mimeMap[targetExt];
  if (!targetMime) return null;

  const quality = QUALITY_MAP[item.preset] ?? 0.75;
  const bitmap = await createImageBitmap(item.file);
  try {
    let w = bitmap.width;
    let h = bitmap.height;
    if (item.maxDim > 0 && Math.max(w, h) > item.maxDim) {
      const scale = item.maxDim / Math.max(w, h);
      w = Math.max(1, Math.round(w * scale));
      h = Math.max(1, Math.round(h * scale));
    }
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (targetExt === "jpg") {
      ctx.fillStyle = "#FFFFFF";
      ctx.fillRect(0, 0, w, h);
    }
    ctx.drawImage(bitmap, 0, 0, w, h);

    const blob = await new Promise((resolve) => canvas.toBlob(resolve, targetMime, quality));
    if (!blob || blob.type !== targetMime) {
      // 例如舊版 Safari 不支援 canvas.toBlob('image/webp')，回退至伺服器處理
      return null;
    }

    const stem = item.name.replace(/\.[^.]+$/, "");
    const suffix = item.action === "compress" && targetExt === item.normExt ? "_compressed" : "";
    const outName = `${stem}${suffix}.${targetExt}`;
    const blobUrl = URL.createObjectURL(blob);
    const deltaPct = item.file.size > 0 ? Number((((blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;

    return {
      id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
      isLocal: true,
      status: "done",
      category: "image",
      action: item.action,
      original_filename: item.name,
      source_ext: item.normExt,
      target_ext: targetExt,
      original_size: item.file.size,
      output_filename: outName,
      output_size: blob.size,
      delta_pct: deltaPct,
      engine_used: "瀏覽器 Canvas（本地零上傳）",
      note: item.maxDim > 0 ? `已縮放為 ${w}×${h} · 隱私完全留在本機` : "未上傳任何資料至 VPS",
      created_at: Date.now() / 1000,
      blobUrl,
    };
  } finally {
    bitmap.close();
  }
}

// === 提交任務 ===
$("#start-btn").addEventListener("click", async () => {
  if (state.isSubmitting || state.staged.length === 0) return;

  // 若待處理清單包含「AI 視覺高還原」模式但尚未設定外部 LLM，先開啟設定彈窗引導
  const needsLLM = state.staged.some(
    (s) =>
      s.pdfMode === "llm" &&
      s.action === "convert" &&
      (s.target === "docx" || s.target === "doc")
  );
  if (needsLLM && !isLLMReady()) {
    showToast("請先設定外部 LLM 模型與 API Key（或切回本地免費模式）", true);
    openLLMModal();
    return;
  }

  state.isSubmitting = true;
  const startBtn = $("#start-btn");
  startBtn.disabled = true;

  const batch = [...state.staged];
  state.staged = [];
  renderStaging();

  for (const item of batch) {
    if (canRunInBrowser(item)) {
      try {
        const localResult = await processImageLocally(item);
        if (localResult) {
          state.localJobs.unshift(localResult);
          renderJobs();
          continue;
        }
      } catch {
        // 本地解碼失敗時自動無縫改交伺服器處理
      }
    }

    const formData = new FormData();
    formData.append("file", item.file);
    formData.append("action", item.action);
    formData.append("target_format", item.action === "compress" ? "same" : item.target);
    formData.append("preset", item.preset);
    formData.append("max_dimension", String(item.maxDim || 0));
    formData.append("strip_exif", item.stripExif ? "true" : "false");
    formData.append("pdf_mode", item.pdfMode || "auto");
    // 僅在使用者明確選用外部 LLM 模式時附帶設定，日常本地任務絕不傳送金鑰
    if (item.pdfMode === "llm" && (state.llm.model || state.llm.apiKey || state.llm.baseUrl)) {
      formData.append("llm_provider", state.llm.provider || "openai");
      formData.append("llm_base_url", state.llm.baseUrl || "");
      formData.append("llm_api_key", state.llm.apiKey || "");
      formData.append("llm_model", state.llm.model || "");
    }

    try {
      const res = await apiFetch("/api/jobs", { method: "POST", body: formData });
      updateStorageMeter(res.storage);
      upsertServerJob(res.job);
      renderJobs();
    } catch (err) {
      showToast(`${item.name}：${err.message}`, true);
    }
  }

  state.isSubmitting = false;
  startBtn.disabled = false;
  await refreshServerJobs();
});

function upsertServerJob(job) {
  const idx = state.serverJobs.findIndex((j) => j.id === job.id);
  if (idx >= 0) state.serverJobs[idx] = job;
  else state.serverJobs.unshift(job);
}

// === 佇列輪詢與倒數計時 ===
async function refreshServerJobs() {
  try {
    const res = await apiFetch("/api/jobs");
    state.serverJobs = res.jobs.filter((j) => j.status !== "deleted");
    updateStorageMeter(res.storage);
    if (state.info) {
      updateEnginePopover(state.info.capabilities, res.queue);
    }
    renderJobs();
  } catch {
    // 靜默等待下次輪詢
  }
}

function startPolling() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  if (state.countdownTimer) clearInterval(state.countdownTimer);

  state.pollTimer = setInterval(async () => {
    const hasActive = state.serverJobs.some((j) => j.status === "queued" || j.status === "processing");
    if (hasActive) {
      await refreshServerJobs();
    }
  }, 1400);

  // 每秒更新剩餘倒數時間（純本地遞減，不打 API）
  state.countdownTimer = setInterval(() => {
    let expiredAny = false;
    const now = Date.now() / 1000;
    document.querySelectorAll("[data-expires]").forEach((el) => {
      const exp = Number(el.dataset.expires);
      const rem = Math.max(0, Math.floor(exp - now));
      el.textContent = rem > 0 ? `${formatCountdown(rem)} 後自動銷毀` : "已逾期清除";
      el.classList.toggle("urgent", rem > 0 && rem <= 180);
      if (rem === 0) expiredAny = true;
    });
    if (expiredAny) {
      refreshServerJobs();
    }
  }, 1000);
}

// === 渲染結果工作匣 ===
function allCombinedJobs() {
  return [...state.localJobs, ...state.serverJobs].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
}

function renderJobs() {
  const jobs = allCombinedJobs();
  const listEl = $("#jobs-list");
  const emptyEl = $("#jobs-empty");
  const doneJobs = jobs.filter((j) => j.status === "done");

  $("#jobs-count").textContent = String(jobs.length);
  $("#download-all-btn").classList.toggle("hidden", doneJobs.length < 2);
  $("#clear-done-btn").classList.toggle("hidden", jobs.filter((j) => j.status !== "queued" && j.status !== "processing").length === 0);

  if (jobs.length === 0) {
    emptyEl.classList.remove("hidden");
    listEl.innerHTML = "";
    return;
  }
  emptyEl.classList.add("hidden");

  listEl.innerHTML = jobs.map((job) => renderJobCard(job)).join("");
}

function renderJobCard(job) {
  const isLocal = Boolean(job.isLocal);
  const srcTag = (job.source_ext || "").toUpperCase();
  const dstTag = (job.target_ext || "").toUpperCase();
  const routeLabel = srcTag === dstTag ? `${srcTag} 壓縮` : `${srcTag} → ${dstTag}`;
  const stateCls =
    job.status === "done"
      ? "is-done"
      : job.status === "processing"
      ? "is-processing"
      : job.status === "error"
      ? "is-error"
      : "";

  let bodyHtml = "";
  let actionsHtml = "";

  if (job.status === "queued") {
    const pos = job.queue_position ?? 1;
    bodyHtml = `
      <div class="progress-rail"><div class="progress-indeterminate" style="opacity:0.45"></div></div>
      <div class="job-foot">
        <span>排隊等待單工佇列中（順位 #${pos}）</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" title="取消並刪除">✕</button>`;
  } else if (job.status === "processing") {
    bodyHtml = `
      <div class="progress-rail"><div class="progress-indeterminate"></div></div>
      <div class="job-foot">
        <span>正在轉換 / 壓縮中（單工低記憶體模式）…</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
  } else if (job.status === "done") {
    const orig = Math.max(1, job.original_size || 1);
    const out = job.output_size || 0;
    const ratioPct = Math.min(100, Math.max(4, Math.round((out / orig) * 100)));
    const delta = job.delta_pct ?? 0;
    const saved = delta <= 0;
    const deltaText = delta <= 0 ? `${delta}%` : `+${delta}%`;

    const timerHtml = isLocal
      ? `<span class="burn-timer">僅暫存於瀏覽器記憶體</span>`
      : `<span class="burn-timer mono ${job.remaining_seconds <= 180 ? "urgent" : ""}" data-expires="${job.expires_at}">${formatCountdown(
          job.remaining_seconds
        )} 後自動銷毀</span>`;

    bodyHtml = `
      <div class="delta-strip">
        <div class="delta-bars">
          <div class="delta-track">
            <div class="delta-bar-after ${saved ? "" : "grew"}" style="width: ${ratioPct}%"></div>
          </div>
        </div>
        <div class="delta-numbers mono">
          <span>${formatBytes(job.original_size)} → <strong>${formatBytes(out)}</strong></span>
          <span class="delta-pct ${saved ? "saved" : "neutral"}">${deltaText}</span>
        </div>
      </div>
      <div class="job-foot">
        <span>${escapeHtml(job.engine_used || "")}${job.note ? ` · ${escapeHtml(job.note)}` : ""}</span>
        ${timerHtml}
      </div>
    `;
    actionsHtml = `
      <button type="button" class="btn btn-primary btn-sm" data-download="${job.id}" data-local="${isLocal ? "1" : "0"}">下載檔案</button>
      <button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" data-local="${isLocal ? "1" : "0"}" title="立即刪除">✕</button>
    `;
  } else if (job.status === "error") {
    bodyHtml = `<div class="job-error-box">${escapeHtml(job.error || "處理失敗")}</div>`;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" title="移除紀錄">✕</button>`;
  } else if (job.status === "expired") {
    bodyHtml = `<div class="job-foot"><span>此檔案已超過保存時限，已由背景排程自動從 VPS 刪除。</span></div>`;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" title="移除紀錄">✕</button>`;
  }

  return `
    <article class="job-card ${stateCls}" data-job-id="${job.id}">
      <div class="job-head">
        <div class="job-title-group">
          <span class="route-pill">${escapeHtml(routeLabel)}</span>
          <span class="file-name" title="${escapeHtml(job.output_filename || job.original_filename)}">${escapeHtml(
    job.output_filename || job.original_filename
  )}</span>
          <span class="badge ${isLocal ? "badge-local" : "badge-server"}">${isLocal ? "瀏覽器本地" : "VPS 處理"}</span>
        </div>
        <div class="job-actions">${actionsHtml}</div>
      </div>
      ${bodyHtml}
    </article>
  `;
}

function triggerDownload(job, isLocal) {
  if (isLocal) {
    const a = document.createElement("a");
    a.href = job.blobUrl;
    a.download = job.output_filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    return;
  }
  const burn = $("#opt-burn-after").checked;
  const url = `${job.download_url}?delete_after=${burn ? "true" : "false"}`;
  const a = document.createElement("a");
  a.href = url;
  a.download = job.output_filename || "";
  document.body.appendChild(a);
  a.click();
  a.remove();

  if (burn) {
    showToast(`已開始下載「${job.output_filename}」，伺服器暫存將於傳輸完成後立即銷毀`);
    setTimeout(() => refreshServerJobs(), 1600);
  }
}

$("#jobs-list").addEventListener("click", async (e) => {
  const dlBtn = e.target.closest("[data-download]");
  if (dlBtn) {
    const id = dlBtn.dataset.download;
    const isLocal = dlBtn.dataset.local === "1";
    const job = isLocal ? state.localJobs.find((j) => j.id === id) : state.serverJobs.find((j) => j.id === id);
    if (job) triggerDownload(job, isLocal);
    return;
  }

  const delBtn = e.target.closest("[data-del-job]");
  if (delBtn) {
    const id = delBtn.dataset.delJob;
    const isLocal = delBtn.dataset.local === "1";
    if (isLocal) {
      const target = state.localJobs.find((j) => j.id === id);
      if (target?.blobUrl) URL.revokeObjectURL(target.blobUrl);
      state.localJobs = state.localJobs.filter((j) => j.id !== id);
      renderJobs();
      return;
    }
    try {
      const res = await apiFetch(`/api/jobs/${id}`, { method: "DELETE" });
      updateStorageMeter(res.storage);
      state.serverJobs = state.serverJobs.filter((j) => j.id !== id);
      renderJobs();
    } catch {
      state.serverJobs = state.serverJobs.filter((j) => j.id !== id);
      renderJobs();
    }
  }
});

$("#download-all-btn").addEventListener("click", () => {
  const done = allCombinedJobs().filter((j) => j.status === "done");
  done.forEach((job, idx) => {
    setTimeout(() => triggerDownload(job, Boolean(job.isLocal)), idx * 350);
  });
});

$("#clear-done-btn").addEventListener("click", async () => {
  for (const lj of state.localJobs) {
    if (lj.blobUrl) URL.revokeObjectURL(lj.blobUrl);
  }
  state.localJobs = [];
  try {
    const res = await apiFetch("/api/storage/purge", { method: "POST" });
    updateStorageMeter(res.storage);
  } catch {
    // ignore
  }
  await refreshServerJobs();
  renderJobs();
});

// 註冊 PWA Service Worker
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

updateAcceptAttr();
initAuthAndBoot();
