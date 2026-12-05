// 輕匣 LiteBox v3.0 — 模組化零建置前端工作台（影片引擎 + 瀏覽器極限本地分流 + PDF 工具箱 + 本地百寶箱 + 預設 AI 視覺）
import { encodeFramesToGifBlob } from "./gif-encoder.js?v=3";
import {
  buildImagesPdfBlob,
  buildZipStoredBlob,
  canOfferLocalWebmClip,
  compressVideoLocallyWebm,
  createVideoGifLocally,
  createVideoStoryboardLocally,
  detectClientCapabilities,
  extractOfficeMediaToZipLocally,
  getLocalSavings,
  inspectPdfFileLocally,
  parseClientTimecodeSec,
  probeMediaInBrowser,
  processAudioJobLocally,
  processImageLocally as runLocalImageEngine,
  processTextDocumentLocally,
  recordLocalSavings,
  resetLocalSavings,
  shouldRunImageToDocxLocally,
} from "./local-engines.js?v=36";
import {
  applyQuickScenarioPreset,
  buildToolDeepLinkUrl,
  copyTextSafe,
  decideServerPollAction,
  getQuickScenarioPresets,
  parseDeepLinkTarget,
  prioritizeRecentCommands,
  recordRecentToolEntry,
  resolveLocalDropRoute,
  searchCommandItems,
  summarizeStagingSplit,
} from "./text-tools.js?v=30";

const FORMAT_CATALOG = {
  document: {
    label: "文件",
    inputs: ["pdf", "doc", "docx", "ppt", "pptx", "txt", "csv", "html", "htm"],
    outputs: ["pdf", "docx", "doc", "pptx", "ppt", "txt"],
    presets: [
      { value: "high", label: "高畫質" },
      { value: "balanced", label: "均衡（推薦）" },
      { value: "small", label: "極致瘦身" },
    ],
  },
  image: {
    label: "照片",
    inputs: ["heic", "heif", "jpg", "jpeg", "png", "webp", "avif", "gif", "bmp", "tiff", "tif", "ico", "svg"],
    outputs: ["jpg", "webp", "png", "avif", "heic", "gif", "bmp", "tiff", "ico", "pdf", "docx"],
    presets: [
      { value: "high", label: "高畫質 88%" },
      { value: "balanced", label: "均衡 75%（推薦）" },
      { value: "small", label: "省空間 56%" },
    ],
  },
  audio: {
    label: "語音",
    inputs: ["m4a", "caf", "aac", "mp3", "wav", "ogg", "opus", "flac", "aiff", "aif", "amr", "wma"],
    outputs: ["mp3", "m4a", "opus", "ogg", "wav", "aac", "flac", "caf", "aiff"],
    presets: [
      { value: "copy", label: "無損剪輯／不重編碼（近零 CPU）" },
      { value: "high", label: "高音質 192k" },
      { value: "balanced", label: "均衡 128k" },
      { value: "voice", label: "語音壓縮 64k 單聲道" },
      { value: "tiny", label: "極致語音 32k 單聲道" },
    ],
  },
  video: {
    label: "影片",
    inputs: ["mp4", "mov", "mkv", "webm", "avi", "m4v", "flv", "wmv", "ts", "mpeg", "mpg", "3gp"],
    outputs: ["mp4", "webm", "mov", "mkv", "gif", "webp", "jpg", "mp3", "m4a", "opus", "wav"],
    presets: [
      { value: "remux", label: "極速無損換殼（近零 CPU）" },
      { value: "high", label: "高畫質 1080p" },
      { value: "balanced", label: "均衡壓縮 720p（推薦）" },
      { value: "small", label: "輕量分享 480p" },
      { value: "tiny", label: "極致瘦身 360p" },
    ],
  },
};

const EXT_ALIAS = { jpeg: "jpg", heif: "heic", tif: "tiff", aif: "aiff", m4v: "mp4", mpg: "mpeg", htm: "html" };
const BROWSER_DEC_IMG_EXTS = new Set(["jpg", "jpeg", "png", "webp", "bmp", "gif", "ico", "avif", "svg"]);
const BROWSER_DEC_AUD_EXTS = new Set(["wav", "mp3", "m4a", "aac", "ogg", "flac", "opus", "aiff", "aif"]);
const BROWSER_DEC_VID_EXTS = new Set(["mp4", "m4v", "webm", "mov"]);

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
    models: ["claude-sonnet-4-6", "claude-opus-4-6"],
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
  clientCaps: { canvasWebp: true, canvasAvif: false, webAudio: true, videoRecorderMime: "", decompressionStream: false },
  auth: null, // /api/auth/status
  info: null, // /api/info
  sharedQueue: null, // /api/queue 即時共用排隊快照
  llm: loadSavedLLM(),
  staged: [],
  uploadingJobs: [], // 點擊開始處理後立刻顯示本地／上傳進度，杜絕任務短暫消失
  localJobs: [],
  serverJobs: [],
  serverJobsFetchSeq: 0,
  serverJobsAppliedSeq: 0,
  serverJobsMutEpoch: 0,
  recentServerJobIds: new Set(),
  jobFilter: "all",
  pdfTool: "merge",
  pdfFiles: [],
  pollTimer: null,
  idleQueueTimer: null,
  countdownTimer: null,
  isSubmitting: false,
  authTab: "login",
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
  setTimeout(() => el.remove(), 3800);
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
  if (category === "document") return normExt === "pdf" ? "docx" : "pdf";
  if (category === "image") {
    if (normExt === "svg") return "png";
    if (normExt === "heic") return "jpg";
    if (normExt === "jpg") return "webp";
    return "jpg";
  }
  if (category === "audio") return normExt === "mp3" ? "m4a" : "mp3";
  if (category === "video") return normExt === "mp4" ? "gif" : "mp4";
  return normExt;
}

function updateLocalSavingsBadge() {
  const chip = $("#local-savings-chip");
  if (!chip) return;
  const s = getLocalSavings();
  if (s.count > 0) {
    chip.textContent = `已本地處理 ${s.count} 檔 · 省下 VPS ${formatBytes(s.savedBytes)} 流量`;
    chip.title = "點擊可歸零本機省流統計";
    chip.classList.remove("hidden");
  } else {
    chip.classList.add("hidden");
  }
}

const PREFS_STORAGE_KEY = "litebox_prefs_v1";
function restoreUserPrefs() {
  try {
    const raw = localStorage.getItem(PREFS_STORAGE_KEY);
    if (!raw) return;
    const p = JSON.parse(raw);
    if (typeof p.burnAfter === "boolean" && $("#opt-burn-after")) $("#opt-burn-after").checked = p.burnAfter;
    if (typeof p.localFirst === "boolean" && $("#opt-local-image")) $("#opt-local-image").checked = p.localFirst;
  } catch {
    // ignore storage errors
  }
}
function saveUserPrefs() {
  try {
    localStorage.setItem(
      PREFS_STORAGE_KEY,
      JSON.stringify({
        burnAfter: Boolean($("#opt-burn-after")?.checked),
        localFirst: Boolean($("#opt-local-image")?.checked),
      })
    );
  } catch {
    // ignore storage errors
  }
}

function isLocalUrl(url) {
  return /localhost|127\.0\.0\.1|host\.docker\.internal/i.test(url || "");
}

function currentPolicy() {
  return (
    state.info?.policy || {
      role: "guest",
      max_file_size_mb: 10,
      daily_jobs_limit: 3,
      allowed_categories: ["image", "document"],
      allow_ocr: false,
      allow_byok_llm: false,
      user_preset_llm_granted: false,
      can_use_preset_llm: false,
      daily_llm_jobs_limit: 0,
      daily_llm_pages_limit: 0,
      llm_max_pages: 15,
    }
  );
}

function isCategoryAllowed(cat) {
  return currentPolicy().allowed_categories.includes(cat);
}

function hasByokLLM() {
  if (!currentPolicy().allow_byok_llm) return false;
  return Boolean(state.llm.model && (state.llm.apiKey || isLocalUrl(state.llm.baseUrl)));
}

function hasPresetLLM() {
  return Boolean(state.info?.llm?.server_configured && currentPolicy().can_use_preset_llm);
}

function isLLMReady() {
  return hasPresetLLM() || hasByokLLM();
}

function canRunInBrowser(item) {
  const enabled = $("#opt-local-image")?.checked;
  // SVG 一律強制瀏覽器沙箱處理（杜絕伺服器 XXE/SSRF）；使用者顯式選用「本機直接嵌圖進 Word」亦於本地完成
  const forceLocalSvg = item.category === "image" && item.normExt === "svg";
  const forceLocalEmbedDocx =
    item.category === "image" &&
    item.action === "convert" &&
    item.target === "docx" &&
    shouldRunImageToDocxLocally(item);
  if (!enabled && !forceLocalSvg && !forceLocalEmbedDocx) return false;

  if (item.category === "image") {
    if (!isCategoryAllowed("image")) return false;
    if (!BROWSER_DEC_IMG_EXTS.has(item.ext)) return false;
    // SVG 永遠強制於瀏覽器沙箱本地處理，杜絕伺服器端 SVG XXE/SSRF 風險
    if (item.normExt === "svg") {
      const tgt = item.action === "compress" ? "svg" : item.target;
      return ["svg", "png", "jpg", "webp", "avif", "bmp", "gif", "ico", "pdf", "docx"].includes(tgt);
    }
    // 照片轉 Word 僅在 pdfMode === "embed" 時走本機嵌圖；若選 OCR 或 AI 視覺高還原，必須交給伺服器辨識
    const tgt = item.action === "compress" ? item.normExt : item.target;
    if (tgt === "docx") return shouldRunImageToDocxLocally(item);
    // 去白邊（autoTrim）與掃描增強（docEnhance）已全數實作純 JS 本地像素引擎，僅「保留 EXIF」才須交由伺服器 Pillow 處理
    if (item.stripExif === false) return false;
    // 動態 GIF 轉 WebP 或壓縮 GIF 交由伺服器 Pillow 逐幀保留完整動畫（瀏覽器 Canvas 僅能繪製第 1 幀）
    if (item.normExt === "gif" && (tgt === "webp" || tgt === "gif")) return false;
    if (tgt === "jpg" || tgt === "bmp" || tgt === "gif" || tgt === "ico" || tgt === "pdf") return true;
    if (tgt === "webp") return Boolean(state.clientCaps.canvasWebp);
    if (tgt === "avif") return Boolean(state.clientCaps.canvasAvif);
    if (tgt === "png") {
      // 支援瀏覽器原生 CompressionStream 時，連同格式 PNG 調色盤壓縮亦 100% 本地零上傳完成！
      return (
        Boolean(state.clientCaps.compressionStream) ||
        item.normExt !== "png" ||
        Number(item.maxDim) > 0 ||
        Number(item.rotateDeg) > 0
      );
    }
    return false;
  }

  if (item.category === "audio") {
    if (!state.clientCaps.webAudio) return false;
    if (!BROWSER_DEC_AUD_EXTS.has(item.ext)) return false;
    // 音量增益與淡入淡出已下放瀏覽器本地 Web Audio 引擎；僅變速（保留音調 atempo）與無損串流剪輯交由伺服器
    if (Number(item.audioSpeed || 1) !== 1 || item.preset === "copy") {
      return false;
    }
    const tgt = item.action === "compress" ? item.normExt : item.target;
    return tgt === "wav";
  }

  if (item.category === "document") {
    if (!isCategoryAllowed("document")) return false;
    const tgt = item.action === "compress" ? item.normExt : item.target;
    if (
      item.action === "compress" &&
      (item.normExt === "docx" || item.normExt === "pptx") &&
      tgt === item.normExt &&
      Boolean(state.clientCaps.decompressionStream) &&
      item.file.size <= 35 * 1024 * 1024
    ) {
      return true;
    }
    if (item.file.size > 15 * 1024 * 1024) return false;
    if (item.normExt === "html" && tgt === "txt") return true;
    if (item.normExt === "csv" && tgt === "txt") return true;
    if (
      item.action === "convert" &&
      (item.normExt === "docx" || item.normExt === "pptx") &&
      tgt === "txt" &&
      Boolean(state.clientCaps.decompressionStream)
    ) {
      return true;
    }
    if ((item.normExt === "txt" || item.normExt === "csv" || item.normExt === "html") && tgt === "docx" && item.file.size <= 4 * 1024 * 1024) {
      return true;
    }
    if (item.action === "compress" && ["txt", "csv", "html"].includes(item.normExt)) return true;
    return false;
  }

  if (item.category === "video") {
    if (!BROWSER_DEC_VID_EXTS.has(item.ext)) return false;
    const tgt = item.action === "compress" ? item.normExt : item.target;

    // 1) 影片 → 3×3 分鏡縮圖海報（.JPG，完整支援剪輯／旋轉／翻轉／比例裁切）：免上傳大影片，直接在瀏覽器抽 9 幀合成！
    if (item.action === "convert" && tgt === "jpg") {
      return true;
    }
    // 2) 影片 → 提取音軌（.WAV，≤ 80 MB）：直接於瀏覽器 Web Audio 原生解碼音軌！
    if (
      item.action === "convert" &&
      tgt === "wav" &&
      state.clientCaps.webAudio &&
      item.file.size <= 80 * 1024 * 1024 &&
      !item.muteVideo &&
      Number(item.videoSpeed || 1) === 1
    ) {
      return true;
    }
    // 2.5) 短片（≤ 12 秒、≤ 40 MB）→ 動態 GIF（含剪輯／倍速／旋轉／翻轉／9:16 裁切）：瀏覽器抽幀＋純 JS LZW 直接合成，省下 100% FFmpeg 算力！
    if (item.action === "convert" && tgt === "gif" && item.file.size <= 40 * 1024 * 1024) {
      const tStart = parseClientTimecodeSec(item.trimStart) || 0;
      const tEnd = parseClientTimecodeSec(item.trimEnd);
      const probedDur = Number(item.mediaMeta?.duration || 0);
      const span =
        tEnd !== null && tEnd > tStart
          ? tEnd - tStart
          : probedDur > 0
          ? Math.max(0, probedDur - tStart)
          : 0;
      if (span > 0 && span <= 12.2) {
        return true;
      }
    }
    // 3) 選配瀏覽器本地短片 WebM 壓縮（完整支援長片剪輯 ≤60s 片段／旋轉／翻轉／比例裁切／倍速／目標 MB 與音軌保留）
    if (!item.localVideoWebm) return false;
    return canOfferLocalWebmClip(item, Boolean(state.clientCaps.videoRecorderMime));
  }

  return false;
}

// === API 封裝 ===
async function apiFetch(url, opts = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...opts });
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : null;
  if (res.status === 401 && !url.includes("/api/auth/")) {
    openAuthModal("login");
    throw new Error(data?.detail || "請先登入帳號以使用此服務。");
  }
  if (!res.ok) {
    throw new Error(data?.detail || `請求失敗（HTTP ${res.status}）`);
  }
  return data;
}

// === 認證彈窗與身分切換 ===
function switchAuthTab(tab) {
  const regMode = state.auth?.registration_mode || "open";
  const effectiveTab = tab === "register" && regMode === "closed" ? "login" : tab;
  state.authTab = effectiveTab;

  $("#tab-login-btn").classList.toggle("active", effectiveTab === "login");
  $("#tab-login-btn").setAttribute("aria-selected", String(effectiveTab === "login"));
  $("#tab-register-btn").classList.toggle("active", effectiveTab === "register");
  $("#tab-register-btn").setAttribute("aria-selected", String(effectiveTab === "register"));

  $("#login-form").classList.toggle("hidden", effectiveTab !== "login");
  $("#register-form").classList.toggle("hidden", effectiveTab !== "register");
  $("#login-error").classList.add("hidden");
  $("#register-error").classList.add("hidden");
}

function openAuthModal(tab = "login") {
  const regMode = state.auth?.registration_mode || state.info?.registration?.registration_mode || "open";
  const guestAllowed = state.auth?.guest_enabled ?? state.info?.registration?.guest_enabled ?? true;
  const reqEmail = state.auth?.require_email ?? state.info?.registration?.require_email ?? false;

  $("#auth-close-btn").classList.toggle("hidden", !guestAllowed && !state.auth?.authenticated);
  $("#tab-register-btn").classList.toggle("hidden", regMode === "closed");
  $("#auth-tabs").style.gridTemplateColumns = regMode === "closed" ? "1fr" : "1fr 1fr";
  $("#auth-closed-note").classList.toggle("hidden", regMode !== "closed");

  $("#reg-invite-wrap").classList.toggle("hidden", regMode !== "invite");
  $("#reg-invite-code").required = regMode === "invite";
  $("#reg-email").required = Boolean(reqEmail);
  $("#reg-email-label").textContent = reqEmail
    ? "電子郵件（必填）"
    : "電子郵件（選填，預留未來郵件驗證）";

  $("#auth-subtitle").textContent = guestAllowed
    ? "登入或註冊以解鎖更大單檔上限、全部分類與預設 AI 引擎"
    : "目前僅開放會員使用，請先登入或註冊帳號";

  switchAuthTab(tab);
  $("#auth-overlay").classList.remove("hidden");
  setTimeout(() => {
    (state.authTab === "register" ? $("#reg-username") : $("#login-username")).focus();
  }, 50);
}

function closeAuthModal() {
  const guestAllowed = state.auth?.guest_enabled ?? true;
  if (!guestAllowed && !state.auth?.authenticated) return;
  $("#auth-overlay").classList.add("hidden");
}

$("#auth-close-btn").addEventListener("click", closeAuthModal);
$("#auth-overlay").addEventListener("click", (e) => {
  if (e.target === $("#auth-overlay")) closeAuthModal();
});
$("#tab-login-btn").addEventListener("click", () => switchAuthTab("login"));
$("#tab-register-btn").addEventListener("click", () => switchAuthTab("register"));
$("#open-auth-btn").addEventListener("click", () => openAuthModal("login"));

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("#login-error");
  const btn = $("#login-submit");
  errEl.classList.add("hidden");
  btn.disabled = true;
  try {
    await apiFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("#login-username").value.trim(),
        password: $("#login-password").value,
      }),
    });
    $("#login-password").value = "";
    $("#auth-overlay").classList.add("hidden");
    showToast("登入成功，已套用你的會員權限與配額");
    await bootWorkbench();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

$("#register-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("#register-error");
  const btn = $("#register-submit");
  errEl.classList.add("hidden");

  const pw = $("#reg-password").value;
  const pw2 = $("#reg-password-confirm").value;
  if (pw !== pw2) {
    errEl.textContent = "兩次輸入的密碼不一致。";
    errEl.classList.remove("hidden");
    return;
  }

  btn.disabled = true;
  try {
    await apiFetch("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("#reg-username").value.trim(),
        email: $("#reg-email").value.trim(),
        password: pw,
        invite_code: $("#reg-invite-code").value.trim(),
      }),
    });
    $("#reg-password").value = "";
    $("#reg-password-confirm").value = "";
    $("#auth-overlay").classList.add("hidden");
    showToast("註冊成功！歡迎使用輕匣 LiteBox");
    await bootWorkbench();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

$("#logout-btn").addEventListener("click", async () => {
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
    state.serverJobs = [];
    state.staged = [];
    renderStaging();
    renderJobs();
    showToast("已登出帳號");
    await bootWorkbench();
  } catch (err) {
    showToast(err.message, true);
  }
});

// === 個人帳號與修改密碼彈窗 ===
function openAccountModal() {
  const user = state.info?.account?.user;
  if (!user) return;
  const pol = currentPolicy();
  const usage = state.info?.usage || {};
  const roleLabel = user.role === "admin" ? "管理員" : "註冊會員";
  $("#account-modal-sub").textContent = `@${user.username}（${roleLabel}）${user.email ? ` · ${user.email}` : ""}`;

  const jobsText = pol.daily_jobs_limit === 0 ? `${usage.server_jobs ?? 0} / 無上限` : `${usage.server_jobs ?? 0} / ${pol.daily_jobs_limit} 次`;
  const aiText =
    user.role === "admin"
      ? `${usage.llm_pages ?? 0} 頁（無上限）`
      : !pol.user_preset_llm_granted
      ? "未開通"
      : pol.daily_llm_pages_limit === 0
      ? `${usage.llm_pages ?? 0} 頁（不限）`
      : `${usage.llm_pages ?? 0} / ${pol.daily_llm_pages_limit} 頁`;

  $("#account-summary").innerHTML = `
    <div class="account-stat">
      <span class="account-stat-label">單檔上傳上限</span>
      <span class="account-stat-val mono">${pol.max_file_size_mb} MB</span>
    </div>
    <div class="account-stat">
      <span class="account-stat-label">今日後端處理次數</span>
      <span class="account-stat-val mono">${jobsText}</span>
    </div>
    <div class="account-stat">
      <span class="account-stat-label">預設 AI 視覺額度（今日）</span>
      <span class="account-stat-val mono">${aiText}</span>
    </div>
    <div class="account-stat">
      <span class="account-stat-label">電子郵件狀態</span>
      <span class="account-stat-val">${user.email ? escapeHtml(user.email) : "未綁定（選填）"}</span>
    </div>
  `;
  $("#cpw-error").classList.add("hidden");
  $("#change-pw-form").reset();
  $("#account-overlay").classList.remove("hidden");
}

function closeAccountModal() {
  $("#account-overlay").classList.add("hidden");
}

$("#account-btn").addEventListener("click", openAccountModal);
$("#account-close-btn").addEventListener("click", closeAccountModal);
$("#account-overlay").addEventListener("click", (e) => {
  if (e.target === $("#account-overlay")) closeAccountModal();
});

$("#change-pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("#cpw-error");
  const btn = $("#cpw-submit");
  errEl.classList.add("hidden");

  const cur = $("#cpw-current").value;
  const nw = $("#cpw-new").value;
  const nw2 = $("#cpw-confirm").value;
  if (nw !== nw2) {
    errEl.textContent = "兩次輸入的新密碼不一致。";
    errEl.classList.remove("hidden");
    return;
  }
  btn.disabled = true;
  try {
    await apiFetch("/api/auth/change-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: cur, new_password: nw }),
    });
    closeAccountModal();
    showToast("密碼已更新，其他裝置的舊登入已自動失效");
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

// === AI 視覺引擎彈窗 ===
function updateLLMBadge() {
  const dot = $("#llm-dot");
  const label = $("#llm-btn-label");
  const srv = state.info?.llm;
  if (hasByokLLM()) {
    dot.classList.remove("off", "warn");
    label.textContent = `自訂 AI · ${state.llm.model.slice(0, 14)}`;
  } else if (hasPresetLLM()) {
    dot.classList.remove("off", "warn");
    label.textContent = `預設 AI · ${(srv?.model || "就緒").slice(0, 14)}`;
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
  const pol = currentPolicy();
  const srv = state.info?.llm;
  const usage = state.info?.usage;
  const banner = $("#llm-server-banner");
  const guestCta = $("#llm-guest-cta");
  const byokBox = $("#llm-byok-fields");

  if (hasPresetLLM()) {
    const remPages =
      usage?.daily_llm_pages_remaining === null || usage?.daily_llm_pages_remaining === undefined
        ? "不限頁數"
        : `今日剩餘 ${usage.daily_llm_pages_remaining} 頁`;
    banner.textContent = `已開通伺服器預設 AI 視覺引擎：${srv.provider} / ${srv.model}（單檔上限 ${srv.max_pages} 頁・${remPages}）。下方留空即可直接使用預設服務。`;
    banner.classList.remove("hidden");
    guestCta.classList.add("hidden");
  } else if (!state.info?.account?.authenticated) {
    banner.classList.add("hidden");
    guestCta.classList.remove("hidden");
  } else if (!pol.user_preset_llm_granted) {
    banner.textContent = "你的帳號目前未開通伺服器預設 AI 視覺權限，可聯繫管理員開通，或在下方填入你自己的 API Key 使用。";
    banner.classList.remove("hidden");
    guestCta.classList.add("hidden");
  } else {
    banner.classList.add("hidden");
    guestCta.classList.add("hidden");
  }

  const allowByok = Boolean(pol.allow_byok_llm);
  byokBox.classList.toggle("hidden", !allowByok);
  $("#llm-clear-btn").classList.toggle("hidden", !allowByok);
  $("#llm-save-btn").classList.toggle("hidden", !allowByok);
  $("#llm-test-btn").classList.toggle("hidden", !allowByok && !hasPresetLLM());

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
$("#llm-open-auth-btn").addEventListener("click", () => {
  closeLLMModal();
  openAuthModal("register");
});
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
    const allowByok = Boolean(currentPolicy().allow_byok_llm);
    const body = allowByok
      ? {
          provider: $("#llm-provider").value,
          base_url: $("#llm-base-url").value.trim(),
          model: $("#llm-model").value.trim(),
          api_key: $("#llm-api-key").value.trim(),
        }
      : { provider: "", base_url: "", model: "", api_key: "" };
    const data = await apiFetch("/api/llm/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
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
  showToast("已清除本機瀏覽器的個人 LLM 設定");
});

$("#llm-form").addEventListener("submit", (e) => {
  e.preventDefault();
  if (!currentPolicy().allow_byok_llm) {
    closeLLMModal();
    return;
  }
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
  showToast("已儲存個人外部 AI 引擎設定");
});

// === 啟動與系統狀態渲染 ===
function renderTopbarAuth() {
  const auth = state.auth;
  const isAuthed = Boolean(auth?.authenticated && auth?.user);
  const isAdmin = Boolean(isAuthed && auth.user.role === "admin");

  $("#open-auth-btn").classList.toggle("hidden", isAuthed);
  $("#account-btn").classList.toggle("hidden", !isAuthed);
  $("#logout-btn").classList.toggle("hidden", !isAuthed);

  if (isAuthed) {
    $("#account-btn-name").textContent = `@${auth.user.username}`;
  }

  const adminBtn = $("#admin-link-btn");
  if (isAdmin && auth.admin_panel_url) {
    adminBtn.href = auth.admin_panel_url;
    adminBtn.classList.remove("hidden");
  } else {
    adminBtn.classList.add("hidden");
  }

  $("#purge-btn").textContent = isAdmin ? "清空全站暫存" : "清除我的暫存";
}

function renderTierBar() {
  const info = state.info;
  if (!info) return;

  const ann = $("#announcement-banner");
  if (info.announcement) {
    ann.textContent = `公告：${info.announcement}`;
    ann.classList.remove("hidden");
  } else {
    ann.classList.add("hidden");
  }

  const pol = currentPolicy();
  const usage = info.usage || {};
  const reg = info.registration || {};
  const acc = info.account || {};
  const left = $("#tier-bar-left");
  const right = $("#tier-bar-right");

  const catLabels = pol.allowed_categories
    .map((c) => FORMAT_CATALOG[c]?.label || c)
    .join("、") || "無";

  if (acc.role === "admin") {
    left.innerHTML = `
      <span class="badge badge-admin">管理員 @${escapeHtml(acc.user?.username || "admin")}</span>
      <span>無次數限制 · 單檔上限 <strong class="mono">${pol.max_file_size_mb} MB</strong> · 全功能開放</span>
    `;
    right.innerHTML = acc.admin_panel_url
      ? `<a class="btn btn-subtle btn-sm" href="${escapeHtml(acc.admin_panel_url)}">開啟管理控制台 →</a>`
      : "";
  } else if (acc.authenticated) {
    const jobsPart =
      pol.daily_jobs_limit === 0
        ? "今日處理不限次數"
        : `今日剩餘 <strong class="mono">${usage.daily_jobs_remaining ?? 0} / ${pol.daily_jobs_limit}</strong> 次`;
    let aiPart = "";
    if (hasPresetLLM()) {
      const remPages =
        usage.daily_llm_pages_remaining === null || usage.daily_llm_pages_remaining === undefined
          ? "不限頁數"
          : `剩餘 ${usage.daily_llm_pages_remaining} 頁`;
      aiPart = ` · <span class="badge badge-local">預設 AI 可用（${remPages}）</span>`;
    } else if (pol.user_preset_llm_granted && !info.llm?.preset_ready_on_server) {
      aiPart = ` · 預設 AI 尚未配置`;
    }
    left.innerHTML = `
      <span class="badge badge-member">會員 @${escapeHtml(acc.user?.username || "")}</span>
      <span>單檔上限 <strong class="mono">${pol.max_file_size_mb} MB</strong> · ${jobsPart}${aiPart}</span>
    `;
    right.innerHTML = `<button type="button" class="btn btn-ghost btn-sm" id="tier-account-btn">帳號與密碼</button>`;
    $("#tier-account-btn").addEventListener("click", openAccountModal);
  } else {
    const jobsPart =
      pol.daily_jobs_limit === 0
        ? "後端處理不限次數"
        : `今日後端剩餘 <strong class="mono">${usage.daily_jobs_remaining ?? 0} / ${pol.daily_jobs_limit}</strong> 次`;
    left.innerHTML = `
      <span class="badge badge-guest">訪客試用中</span>
      <span>${jobsPart} · 單檔上限 <strong class="mono">${pol.max_file_size_mb} MB</strong> · 開放：${escapeHtml(catLabels)}</span>
    `;
    const aiPromo = reg.preset_llm_available_for_members ? "與預設 AI 引擎" : "與完整功能";
    const ctaText =
      reg.registration_mode === "closed"
        ? `登入解鎖 ${reg.member_max_file_size_mb} MB ${aiPromo}`
        : `登入 / 註冊解鎖 ${reg.member_max_file_size_mb} MB ${aiPromo}`;
    right.innerHTML = `<button type="button" class="btn btn-subtle btn-sm" id="tier-upgrade-btn">${escapeHtml(ctaText)}</button>`;
    $("#tier-upgrade-btn").addEventListener("click", () =>
      openAuthModal(reg.registration_mode === "closed" ? "login" : "register")
    );
  }

  $("#tier-bar").classList.remove("hidden");

  // 標記需登入才開放的分類頁籤
  document.querySelectorAll("[data-lock-cat]").forEach((tag) => {
    const cat = tag.dataset.lockCat;
    const locked = !isCategoryAllowed(cat);
    tag.classList.toggle("hidden", !locked);
    tag.closest(".mode-tab")?.classList.toggle("is-locked", locked);
  });
}

function roleTierLabel(role) {
  if (role === "admin") return "管理員";
  if (role === "user") return "會員";
  return "訪客";
}

function actionLabel(cat, action) {
  if (action === "pdf_tool") return "PDF 工具箱";
  const catName = FORMAT_CATALOG[cat]?.label || cat;
  return action === "compress" ? `${catName}壓縮` : `${catName}轉換`;
}

function formatWaitShort(sec) {
  if (!sec || sec <= 0) return "即將開始";
  if (sec < 60) return `約 ${sec} 秒`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return s > 0 ? `約 ${m} 分 ${s} 秒` : `約 ${m} 分鐘`;
}

function renderSharedQueueBar(sq) {
  if (!sq) return;
  state.sharedQueue = sq;
  const bar = $("#shared-queue-bar");
  const left = $("#sq-head-left");
  const right = $("#sq-head-right");
  const rail = $("#sq-rail");

  const modeText = sq.mode === "priority" ? "會員優先排隊" : "先到先處理 (FIFO)";
  const busy = Boolean(sq.processing || sq.queued_count > 0);
  bar.classList.remove("hidden");
  bar.classList.toggle("is-busy", busy);

  if (!busy) {
    const capText = sq.my_max_pending === 0 ? "不限" : `${sq.my_max_pending} 筆`;
    left.innerHTML = `
      <span class="pulse-dot"></span>
      <strong>共用排隊進程：閒置中</strong>
      <span style="color:var(--ink-muted);">目前無排隊，上傳後立即處理</span>
    `;
    right.innerHTML = `
      <span class="badge badge-server">模式：${modeText}</span>
      <span>個人同時上限 ${capText}</span>
    `;
    rail.classList.add("hidden");
    rail.innerHTML = "";
    return;
  }

  let myHint = "";
  if (sq.current?.is_mine) {
    myHint = `<span class="badge badge-local">你的任務正在處理中</span>`;
  } else if (sq.my_first_position != null) {
    myHint = `<span class="badge badge-cat">你的順位 #${sq.my_first_position}（${formatWaitShort(sq.my_first_wait_seconds)}）</span>`;
  }

  left.innerHTML = `
    <span class="pulse-dot busy"></span>
    <strong>共用排隊進程處理中</strong>
    <span class="mono" style="color:var(--ink-secondary);">${sq.processing ? "1 執行中" : "0 執行中"} · 排隊 ${sq.queued_count} / ${sq.max_queue_size}</span>
    ${myHint}
  `;
  right.innerHTML = `
    <span class="badge badge-server">${modeText}</span>
    <span>新任務預估 ${formatWaitShort(sq.estimated_new_wait_seconds)}</span>
  `;

  const slots = [];
  if (sq.current) {
    const c = sq.current;
    const label = c.is_mine
      ? `處理中・你的任務 (${escapeHtml(c.original_filename || "")})`
      : `處理中・${escapeHtml(actionLabel(c.category, c.action))}（${roleTierLabel(c.owner_role)}）`;
    slots.push(`
      <span class="queue-slot is-running ${c.is_mine ? "is-mine" : ""}">
        <span class="queue-slot-name">${label}</span>
        <span class="mono">${c.elapsed_seconds}s</span>
      </span>
    `);
  }

  for (const w of sq.waiting || []) {
    const label = w.is_mine
      ? `#${w.position} 你的任務 (${escapeHtml(w.original_filename || "")})`
      : `#${w.position} ${escapeHtml(actionLabel(w.category, w.action))}（${roleTierLabel(w.owner_role)}）`;
    slots.push(`
      <span class="queue-slot ${w.is_mine ? "is-mine" : ""}">
        <span class="queue-slot-name">${label}</span>
        <span class="mono">~${w.estimated_wait_seconds}s</span>
      </span>
    `);
  }

  if (slots.length > 0) {
    rail.innerHTML = slots.join("");
    rail.classList.remove("hidden");
  } else {
    rail.classList.add("hidden");
    rail.innerHTML = "";
  }
}

async function loadSystemInfo() {
  const info = await apiFetch("/api/info");
  state.info = info;
  updateStorageMeter(info.storage);
  updateEnginePopover(info.capabilities, info.queue);
  updateLLMBadge();
  renderTierBar();
  if (info.shared_queue) renderSharedQueueBar(info.shared_queue);
  $("#limit-hint").textContent = `目前身分單檔上限 ${info.limits.max_file_size_mb} MB`;
  $("#ttl-chip").textContent = `TTL ${info.limits.ttl_minutes}m`;
}

async function bootWorkbench() {
  try {
    state.auth = await apiFetch("/api/auth/status");
    renderTopbarAuth();

    if (!state.auth.authenticated && !state.auth.guest_enabled) {
      $("#tier-bar").classList.add("hidden");
      openAuthModal("login");
      return;
    }

    await loadSystemInfo();
    await refreshServerJobs();
    syncOfflineBanner(false);
    startPolling();
  } catch (err) {
    if (!navigator.onLine) {
      syncOfflineBanner(true);
    } else {
      syncOfflineBanner(true);
      showToast(err.message || "無法連線至伺服器，已可優先使用本地零算力工具", true);
    }
  }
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
  const c = state.clientCaps || {};
  const serverItems = [
    { name: "Apple HEIC / 照片", ok: eng.pillow_heif },
    { name: "AVIF / WebP 影像", ok: eng.pillow_avif && eng.pillow_webp },
    { name: "FFmpeg 語音 / 影片 / CAF", ok: eng.ffmpeg },
    { name: "PyMuPDF / 40 項 PDF 瑞士刀", ok: eng.pymupdf && eng.pdf2docx },
    { name: "PP-OCRv6 離線辨識（子行程隔離）", ok: eng.rapidocr },
    { name: "LibreOffice (Office)", ok: eng.libreoffice },
    { name: "Ghostscript (PDF 壓縮)", ok: eng.ghostscript },
  ];
  const localItems = [
    {
      name: "本地影像（JPG/WebP/PNG8/AVIF/PDF）",
      ok: Boolean(c.canvasWebp || c.compressionStream),
      okLabel: c.canvasAvif ? "全能就緒" : "0% VPS",
    },
    {
      name: "本地 Office 瘦身／抽字／原圖提取",
      ok: Boolean(c.decompressionStream),
      okLabel: "0% VPS",
    },
    {
      name: "本地短片編修（WebM / GIF / 分鏡）",
      ok: Boolean(c.videoRecorderMime),
      okLabel: "0% VPS",
    },
    {
      name: "本地音訊處理（Web Audio → WAV）",
      ok: Boolean(c.webAudio),
      okLabel: "0% VPS",
    },
    {
      name: "本地離線百寶箱（60 項 · 全站 100 工具）",
      ok: true,
      okLabel: "完全離線",
    },
  ];
  const renderRow = (i) =>
    `<div class="engine-item"><span>${escapeHtml(i.name)}</span><span class="${
      i.ok ? "engine-state-ok" : "engine-state-off"
    }">${escapeHtml(i.ok ? i.okLabel || "就緒" : "備援模式")}</span></div>`;

  $("#engine-list").innerHTML =
    serverItems.map(renderRow).join("") +
    `<div class="engine-item" style="margin-top:6px; padding-top:6px; border-top:1px dashed var(--border-crisp); font-weight:600; color:var(--ink-secondary);"><span>瀏覽器零 VPS 本地引擎</span><span class="badge badge-local">省算力</span></div>` +
    localItems.map(renderRow).join("");

  const dot = $("#engine-dot");
  if (!eng.libreoffice || !eng.ghostscript) {
    dot.classList.add("warn");
    $("#engine-hint").textContent =
      "瀏覽器優先分擔影像／Office 瘦身／短片／60 項離線工具；伺服器部分 Office/PDF 採輕量備援，部署 Docker 後自動啟用完整 LibreOffice + Ghostscript。";
  } else {
    dot.classList.remove("warn");
    $("#engine-hint").textContent = "瀏覽器本地零算力引擎與伺服器引擎皆已就緒，單工排隊保護 1C1G 記憶體穩定運作。";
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

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const pop = $("#engine-popover");
    if (pop && !pop.classList.contains("hidden")) {
      pop.classList.add("hidden");
      $("#engine-btn")?.setAttribute("aria-expanded", "false");
    }
  }
});

$("#purge-btn").addEventListener("click", async () => {
  const btn = $("#purge-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/storage/purge", { method: "POST" });
    updateStorageMeter(res.storage);
    await refreshServerJobs();
    const label = res.scope === "global" ? "全站暫存" : "你的暫存紀錄";
    showToast(`已清空${label}（清除 ${res.purged_count} 筆暫存目錄）`);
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
    all: [
      ...FORMAT_CATALOG.document.inputs,
      ...FORMAT_CATALOG.image.inputs,
      ...FORMAT_CATALOG.audio.inputs,
      ...FORMAT_CATALOG.video.inputs,
    ],
    document: FORMAT_CATALOG.document.inputs,
    image: FORMAT_CATALOG.image.inputs,
    audio: FORMAT_CATALOG.audio.inputs,
    video: FORMAT_CATALOG.video.inputs,
  };
  const exts = map[state.mode] || map.all;
  const acceptList = exts.map((e) => `.${e}`);
  if (state.mode === "image" || state.mode === "all") acceptList.push("image/*");
  if (state.mode === "audio" || state.mode === "all") acceptList.push("audio/*");
  if (state.mode === "video" || state.mode === "all") acceptList.push("video/*");
  input.setAttribute("accept", acceptList.join(","));

  const descMap = {
    all: "支援文件（PDF/Word/PPT）、照片（HEIC/JPG/PNG/WebP/AVIF）、語音（M4A/CAF/MP3/Opus）與影片（MP4/MOV/MKV/GIF/抽音軌）",
    document: "支援 PDF、DOC、DOCX、PPT、PPTX 互相轉換與 PDF / Office 檔案瘦身壓縮",
    image: "支援 Apple HEIC/HEIF、JPG、PNG、WebP、AVIF、GIF、BMP、TIFF、ICO 互轉、旋轉、轉 PDF 與畫質尺寸壓縮",
    audio: "支援 Apple M4A / CAF / AAC、MP3、WAV、OGG、Opus、FLAC、AIFF、AMR 互轉與單聲道語音壓縮（轉 WAV 自動本地處理）",
    video: "支援 MP4、MOV、MKV、WebM、AVI、TS、3GP 極速無損換殼、720p/480p/360p 壓縮、剪輯、靜音、動態 GIF/WebP 與抽音軌",
  };
  if (descMap[state.mode]) $("#drop-desc").textContent = descMap[state.mode];
}

async function syncActivePanelVisibility() {
  const isPdfTools = state.mode === "pdf-tools";
  const isToolbox = state.mode === "toolbox";
  const isConverter = !isPdfTools && !isToolbox;

  $("#drop-panel")?.classList.toggle("hidden", !isConverter);
  $("#staging-section")?.classList.toggle("hidden", !isConverter || state.staged.length === 0);
  $("#pdf-tools-panel")?.classList.toggle("hidden", !isPdfTools);
  $("#toolbox-panel")?.classList.toggle("hidden", !isToolbox);
  $("#jobs-section")?.classList.toggle("hidden", isToolbox);

  if (isToolbox) {
    const root = $("#toolbox-root");
    if (root && root.dataset.mounted !== "1") {
      try {
        const mod = await import("./toolbox.js?v=63");
        mod.mountLocalToolbox(root, {
          showToast,
          onSavingsUpdate: updateLocalSavingsBadge,
        });
      } catch (err) {
        root.textContent = `載入本地百寶箱失敗：${err.message}`;
      }
    }
  }
}

document.querySelectorAll(".mode-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset.mode;
    const reqCat = mode === "pdf-tools" ? "document" : mode === "toolbox" || mode === "all" ? null : mode;
    if (reqCat && !isCategoryAllowed(reqCat)) {
      showToast(`「${FORMAT_CATALOG[reqCat]?.label || reqCat}」處理需登入會員後使用`, true);
      if (!state.info?.account?.authenticated) openAuthModal("login");
      return;
    }
    document.querySelectorAll(".mode-tab").forEach((b) => {
      b.classList.remove("active");
      b.setAttribute("aria-selected", "false");
    });
    btn.classList.add("active");
    btn.setAttribute("aria-selected", "true");
    state.mode = mode;
    updateAcceptAttr();
    syncActivePanelVisibility();
  });
});

// 全域剪貼簿貼圖快捷鍵（Ctrl+V / Cmd+V 直接貼上截圖開始轉換）
window.addEventListener("paste", (e) => {
  const tag = (document.activeElement?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea") return;
  if (state.mode === "toolbox" || state.mode === "pdf-tools") return;
  const items = e.clipboardData?.items;
  if (!items) return;
  const pastedFiles = [];
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  for (const it of items) {
    if (it.kind === "file") {
      const f = it.getAsFile();
      if (f) {
        const ext = getExt(f.name) || (f.type === "image/jpeg" ? "jpg" : f.type === "image/webp" ? "webp" : "png");
        const named = f.name && f.name !== "image.png" ? f : new File([f], `剪貼簿圖片_${stamp}.${ext}`, { type: f.type });
        pastedFiles.push(named);
      }
    }
  }
  if (pastedFiles.length > 0) {
    e.preventDefault();
    addFilesToStaging(pastedFiles);
    showToast(`已從剪貼簿加入 ${pastedFiles.length} 個檔案`);
  }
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

$("#opt-local-image").addEventListener("change", () => {
  saveUserPrefs();
  renderStaging();
});
$("#opt-burn-after")?.addEventListener("change", saveUserPrefs);
$("#local-savings-chip")?.addEventListener("click", () => {
  if (!window.confirm("要歸零此瀏覽器累計的「本地省流」統計嗎？")) return;
  resetLocalSavings();
  updateLocalSavingsBadge();
  showToast("已歸零本地省流統計");
});

// 全視窗檔案拖曳遮罩（拖曳到視窗任一處放開即可直接加入佇列）
let globalDragDepth = 0;
const globalDropOverlay = $("#global-drop-overlay");
function hasDraggedFiles(e) {
  return Array.from(e.dataTransfer?.types || []).includes("Files");
}
window.addEventListener("dragenter", (e) => {
  if (!hasDraggedFiles(e)) return;
  if (state.mode === "toolbox" || state.mode === "pdf-tools") return;
  e.preventDefault();
  globalDragDepth++;
  globalDropOverlay?.classList.remove("hidden");
});
window.addEventListener("dragover", (e) => {
  if (!hasDraggedFiles(e)) return;
  if (state.mode === "toolbox" || state.mode === "pdf-tools") return;
  e.preventDefault();
});
window.addEventListener("dragleave", (e) => {
  if (!hasDraggedFiles(e)) return;
  globalDragDepth = Math.max(0, globalDragDepth - 1);
  if (globalDragDepth === 0) globalDropOverlay?.classList.add("hidden");
});
window.addEventListener("drop", (e) => {
  if (!hasDraggedFiles(e)) return;
  globalDragDepth = 0;
  globalDropOverlay?.classList.add("hidden");
  if (state.mode === "toolbox" || state.mode === "pdf-tools") return;
  // 若已由 dropzone 本身處理則避免重複加入
  if (dropzone.contains(e.target)) return;
  e.preventDefault();
  if (e.dataTransfer?.files?.length) {
    addFilesToStaging(Array.from(e.dataTransfer.files));
  }
});

function addFilesToStaging(files) {
  const pol = currentPolicy();
  const maxMb = pol.max_file_size_mb || 10;
  const maxBytes = maxMb * 1024 * 1024;
  let promptAuth = false;
  let localRouteHit = null;
  let addedCount = 0;

  for (const file of files) {
    const ext = getExt(file.name);
    const category = classifyExt(ext);
    if (!category) {
      const localRoute = resolveLocalDropRoute(ext);
      if (localRoute) {
        if (!localRouteHit) localRouteHit = { ...localRoute, file };
        continue;
      }
      showToast(`不支援的檔案格式：${file.name}`, true);
      continue;
    }
    const isDuplicate = state.staged.some(
      (s) => s.file.name === file.name && s.file.size === file.size && s.file.lastModified === file.lastModified
    );
    if (isDuplicate) {
      showToast(`已略過重複檔案：${file.name}`);
      continue;
    }
    if (!isCategoryAllowed(category)) {
      const catName = FORMAT_CATALOG[category]?.label || category;
      showToast(`目前身分未開放「${catName}」處理，請登入或註冊帳號解鎖`, true);
      if (!state.info?.account?.authenticated) promptAuth = true;
      continue;
    }
    const normExt = normalizeExt(ext);
    const defaultAction = category === "video" && normExt === "mp4" ? "compress" : "convert";
    const defaultTarget = pickDefaultTarget(category, normExt, defaultAction);
    const defaultPreset =
      category === "audio"
        ? "voice"
        : category === "video"
        ? defaultAction === "convert" && ["mov", "mkv", "ts", "m4v"].includes(ext) && defaultTarget === "mp4"
          ? "remux"
          : "balanced"
        : "balanced";
    const item = {
      uid: `st_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
      file,
      name: file.name,
      ext,
      normExt,
      category,
      action: defaultAction,
      target: defaultTarget,
      preset: defaultPreset,
      pdfMode: "auto",
      maxDim: 0,
      targetKb: 0,
      rotateDeg: 0,
      autoTrim: false,
      docEnhance: false,
      stripExif: true,
      maxHeight: 0,
      trimStart: "",
      trimEnd: "",
      muteVideo: false,
      videoRotate: 0,
      videoSpeed: 1,
      videoAspect: "",
      videoFlip: "",
      targetSizeMb: 0,
      audioNormalize: false,
      audioSpeed: 1,
      audioFade: 0,
      audioGainDb: 0,
      localVideoWebm: false,
      mediaMeta: null,
    };
    if (!canRunInBrowser(item) && file.size > maxBytes) {
      const extra = !state.info?.account?.authenticated
        ? `（登入可升至 ${state.info?.registration?.member_max_file_size_mb || 100} MB）`
        : "";
      showToast(`${file.name} 超過目前單檔上限 ${maxMb} MB${extra}`, true);
      if (!state.info?.account?.authenticated) promptAuth = true;
      continue;
    }
    state.staged.push(item);
    addedCount++;

    // 毫秒級非同步本地探測音／影片片長與解析度（完全不佔 VPS 資源）
    if (category === "video" || category === "audio") {
      probeMediaInBrowser(file, category).then((meta) => {
        if (!meta) return;
        item.mediaMeta = meta;
        if (state.staged.includes(item)) renderStaging();
      });
    }
  }
  renderStaging();
  if (localRouteHit && addedCount === 0) {
    showToast(localRouteHit.note);
    jumpToToolboxTool(localRouteHit.tool).then(async () => {
      if (!localRouteHit.file) return;
      if (localRouteHit.fileInputId) {
        const root = document.getElementById("toolbox-root");
        root?.dispatchEvent(
          new CustomEvent("litebox:drop-file", {
            detail: { fileInputId: localRouteHit.fileInputId, file: localRouteHit.file },
          })
        );
        recordLocalSavings(localRouteHit.file.size);
        updateLocalSavingsBadge();
        return;
      }
      if (!localRouteHit.fillId || localRouteHit.file.size > 2 * 1024 * 1024) return;
      try {
        const text = await localRouteHit.file.text();
        if (localRouteHit.presetSelectId && localRouteHit.presetSelectVal) {
          const sel = document.getElementById(localRouteHit.presetSelectId);
          if (sel) {
            sel.value = localRouteHit.presetSelectVal;
            sel.dispatchEvent(new Event("change", { bubbles: true }));
          }
        }
        const field = document.getElementById(localRouteHit.fillId);
        if (field) {
          field.value = text;
          field.dispatchEvent(new Event("input", { bubbles: true }));
          recordLocalSavings(localRouteHit.file.size);
          updateLocalSavingsBadge();
        }
      } catch {
        // 忽略本機讀取失敗
      }
    });
  } else if (localRouteHit) {
    showToast(`${localRouteHit.note}（已先保留其餘待轉檔清單）`);
  }
  if (promptAuth) openAuthModal("register");
}

function renderStaging() {
  const sec = $("#staging-section");
  const listEl = $("#staging-list");
  const pol = currentPolicy();
  $("#staging-count").textContent = String(state.staged.length);
  $("#start-btn").textContent = `開始處理（${state.staged.length} 個檔案）`;

  const splitPill = $("#staging-split-pill");
  if (state.staged.length === 0) {
    sec.classList.add("hidden");
    listEl.innerHTML = "";
    splitPill?.classList.add("hidden");
    return;
  }
  sec.classList.remove("hidden");
  const split = summarizeStagingSplit(
    state.staged.map((item) => ({ isLocal: canRunInBrowser(item), size: item.file?.size || 0 }))
  );
  $("#start-btn").textContent = split.startLabel;
  if (splitPill) {
    splitPill.textContent = split.text;
    splitPill.className = split.localCount > 0 ? "badge-local" : "count-pill";
    splitPill.classList.toggle("hidden", !split.text);
  }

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

  const ocrTag = pol.allow_ocr ? "" : "（需登入）";
  const llmTag = hasPresetLLM()
    ? "（伺服器預設大模型・免設 Key）"
    : hasByokLLM()
    ? "（個人外部 LLM）"
    : state.info?.account?.authenticated
    ? "（請設個人 Key 或請管理員開通）"
    : "（登入會員可用預設 AI）";

  listEl.innerHTML = state.staged
    .map((item) => {
      const meta = FORMAT_CATALOG[item.category];
      const isLocal = canRunInBrowser(item);
      const targetOpts = meta.outputs
        .map((o) => {
          let suffix = "";
          if (item.category === "image" && o === "docx") {
            suffix = item.normExt === "svg" ? "（本機轉圖嵌入 Word）" : "（OCR / AI / 本機嵌圖轉 Word）";
          } else if (item.category === "video" && ["mp3", "m4a", "opus", "wav"].includes(o)) {
            suffix = "（提取音軌・近零 CPU）";
          } else if (item.category === "video" && o === "jpg") {
            suffix = "（3×3 分鏡縮圖海報）";
          } else if (item.category === "video" && (o === "gif" || o === "webp")) {
            suffix = "（動態圖片）";
          }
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
            <option value="auto" ${item.pdfMode === "auto" ? "selected" : ""}>智慧高精度（本地原生文字${pol.allow_ocr ? "＋OCR" : ""}）</option>
            <option value="llm" ${item.pdfMode === "llm" ? "selected" : ""}>AI 視覺高還原${llmTag}</option>
            <option value="layout" ${item.pdfMode === "layout" ? "selected" : ""}>版面還原（本地 pdf2docx・防裁切）</option>
            <option value="ocr" ${item.pdfMode === "ocr" ? "selected" : ""}>強制本地 OCR（PP-OCRv6）${ocrTag}</option>
          </select>
        `
        : isImgToWord
        ? item.normExt === "svg"
          ? `
          <select class="select-input select-sm" data-uid="${item.uid}" data-field="pdfMode" aria-label="SVG 轉 Word 模式">
            <option value="embed" selected>本機向量轉圖嵌入 Word（0% VPS・沙箱安全）</option>
          </select>
        `
          : `
          <select class="select-input select-sm" data-uid="${item.uid}" data-field="pdfMode" aria-label="照片轉 Word 引擎模式">
            <option value="llm" ${item.pdfMode === "llm" ? "selected" : ""}>AI 視覺高還原（可編輯文字）${llmTag}</option>
            <option value="ocr" ${item.pdfMode === "ocr" ? "selected" : ""}>伺服器離線 OCR（PP-OCRv6）${ocrTag}</option>
            <option value="embed" ${item.pdfMode === "embed" || (item.pdfMode !== "llm" && item.pdfMode !== "ocr") ? "selected" : ""}>本機直接嵌圖進 Word（0% VPS・免登入）</option>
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
            ${
              ["jpg", "webp", "avif"].includes(item.action === "compress" ? item.normExt : item.target)
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="targetKb" aria-label="目標體積上限" title="自動二分搜尋畫質壓至指定容量以下（專治證件／表單上傳上限）">
                    <option value="0" ${!item.targetKb ? "selected" : ""}>體積不限</option>
                    <option value="100" ${item.targetKb === 100 ? "selected" : ""}>壓至 ≤ 100 KB</option>
                    <option value="200" ${item.targetKb === 200 ? "selected" : ""}>壓至 ≤ 200 KB</option>
                    <option value="500" ${item.targetKb === 500 ? "selected" : ""}>壓至 ≤ 500 KB</option>
                    <option value="1024" ${item.targetKb === 1024 ? "selected" : ""}>壓至 ≤ 1 MB</option>
                    <option value="2048" ${item.targetKb === 2048 ? "selected" : ""}>壓至 ≤ 2 MB</option>
                  </select>`
                : ""
            }
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="rotateDeg" aria-label="旋轉角度">
              <option value="0" ${item.rotateDeg === 0 ? "selected" : ""}>不旋轉</option>
              <option value="90" ${item.rotateDeg === 90 ? "selected" : ""}>順時針 90°</option>
              <option value="180" ${item.rotateDeg === 180 ? "selected" : ""}>旋轉 180°</option>
              <option value="270" ${item.rotateDeg === 270 ? "selected" : ""}>逆時針 90°</option>
            </select>
            <label class="inline-check" title="自動裁切相片四周的純色或白邊留白">
              <input type="checkbox" data-uid="${item.uid}" data-field="autoTrim" ${item.autoTrim ? "checked" : ""} />
              <span>去白邊</span>
            </label>
            <label class="inline-check" title="將手機拍攝的文件或收據強化為清晰黑白高對比掃描件">
              <input type="checkbox" data-uid="${item.uid}" data-field="docEnhance" ${item.docEnhance ? "checked" : ""} />
              <span>掃描增強</span>
            </label>
            <label class="inline-check">
              <input type="checkbox" data-uid="${item.uid}" data-field="stripExif" ${item.stripExif ? "checked" : ""} />
              <span>清 EXIF</span>
            </label>
          `
          : "";

      const audioExtras =
        item.category === "audio"
          ? `
            <span class="trim-group">
              <span>剪輯</span>
              <input type="text" class="text-input mono trim-input" data-uid="${item.uid}" data-field="trimStart" value="${escapeHtml(item.trimStart)}" placeholder="00:00" title="開始時間（秒或 MM:SS）" />
              <span>–</span>
              <input type="text" class="text-input mono trim-input" data-uid="${item.uid}" data-field="trimEnd" value="${escapeHtml(item.trimEnd)}" placeholder="結束" title="結束時間（秒或 MM:SS）" />
            </span>
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="audioSpeed" aria-label="語音倍速">
              <option value="1" ${Number(item.audioSpeed || 1) === 1 ? "selected" : ""}>原速 1x</option>
              <option value="0.75" ${Number(item.audioSpeed) === 0.75 ? "selected" : ""}>慢速 0.75x</option>
              <option value="1.25" ${Number(item.audioSpeed) === 1.25 ? "selected" : ""}>加速 1.25x</option>
              <option value="1.5" ${Number(item.audioSpeed) === 1.5 ? "selected" : ""}>加速 1.5x</option>
              <option value="2" ${Number(item.audioSpeed) === 2 ? "selected" : ""}>加速 2.0x</option>
            </select>
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="audioGainDb" aria-label="音量增益">
              <option value="0" ${Number(item.audioGainDb || 0) === 0 ? "selected" : ""}>原音量</option>
              <option value="6" ${Number(item.audioGainDb) === 6 ? "selected" : ""}>放大 +6 dB</option>
              <option value="3" ${Number(item.audioGainDb) === 3 ? "selected" : ""}>放大 +3 dB</option>
              <option value="-3" ${Number(item.audioGainDb) === -3 ? "selected" : ""}>降低 -3 dB</option>
              <option value="-6" ${Number(item.audioGainDb) === -6 ? "selected" : ""}>降低 -6 dB</option>
            </select>
            <select class="select-input select-sm" data-uid="${item.uid}" data-field="audioFade" aria-label="淡入淡出">
              <option value="0" ${Number(item.audioFade || 0) === 0 ? "selected" : ""}>無淡入淡出</option>
              <option value="1" ${Number(item.audioFade) === 1 ? "selected" : ""}>前後淡入淡出 1s</option>
              <option value="2" ${Number(item.audioFade) === 2 ? "selected" : ""}>前後淡入淡出 2s</option>
              <option value="3" ${Number(item.audioFade) === 3 ? "selected" : ""}>前後淡入淡出 3s</option>
            </select>
            <label class="inline-check" title="自動均衡過小聲的語音錄音與 Podcast 音量">
              <input type="checkbox" data-uid="${item.uid}" data-field="audioNormalize" ${item.audioNormalize ? "checked" : ""} />
              <span>音量均衡</span>
            </label>
          `
          : "";

      const effVidTarget = item.action === "compress" ? item.normExt : item.target;
      const isVidAudioOnly = item.category === "video" && ["mp3", "m4a", "opus", "wav"].includes(effVidTarget);
      const isVidPoster = item.category === "video" && effVidTarget === "jpg";
      const isVidContainer = item.category === "video" && ["mp4", "webm", "mov", "mkv"].includes(effVidTarget);
      const canOfferLocalWebm =
        BROWSER_DEC_VID_EXTS.has(item.ext) &&
        canOfferLocalWebmClip(item, Boolean(state.clientCaps.videoRecorderMime));

      const videoExtras =
        item.category === "video"
          ? `
            ${
              !isVidAudioOnly && !isVidPoster
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="maxHeight" aria-label="影片解析度上限">
                    <option value="0" ${item.maxHeight === 0 ? "selected" : ""}>跟隨等級解析度</option>
                    <option value="1080" ${item.maxHeight === 1080 ? "selected" : ""}>≤ 1080p</option>
                    <option value="720" ${item.maxHeight === 720 ? "selected" : ""}>≤ 720p</option>
                    <option value="480" ${item.maxHeight === 480 ? "selected" : ""}>≤ 480p</option>
                    <option value="360" ${item.maxHeight === 360 ? "selected" : ""}>≤ 360p</option>
                  </select>`
                : ""
            }
            ${
              isVidContainer
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="targetSizeMb" aria-label="目標檔案大小">
                    <option value="0" ${Number(item.targetSizeMb || 0) === 0 ? "selected" : ""}>不限大小</option>
                    <option value="8" ${Number(item.targetSizeMb) === 8 ? "selected" : ""}>壓至 ≤ 8 MB（Discord）</option>
                    <option value="10" ${Number(item.targetSizeMb) === 10 ? "selected" : ""}>壓至 ≤ 10 MB（LINE / Discord）</option>
                    <option value="15" ${Number(item.targetSizeMb) === 15 ? "selected" : ""}>壓至 ≤ 15 MB</option>
                    <option value="25" ${Number(item.targetSizeMb) === 25 ? "selected" : ""}>壓至 ≤ 25 MB（Email）</option>
                    <option value="50" ${Number(item.targetSizeMb) === 50 ? "selected" : ""}>壓至 ≤ 50 MB</option>
                  </select>`
                : ""
            }
            ${
              !isVidAudioOnly
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="videoRotate" aria-label="影片旋轉">
                    <option value="0" ${Number(item.videoRotate || 0) === 0 ? "selected" : ""}>不旋轉</option>
                    <option value="90" ${Number(item.videoRotate) === 90 ? "selected" : ""}>旋轉 90°</option>
                    <option value="180" ${Number(item.videoRotate) === 180 ? "selected" : ""}>旋轉 180°</option>
                    <option value="270" ${Number(item.videoRotate) === 270 ? "selected" : ""}>逆時針 90°</option>
                  </select>
                  <select class="select-input select-sm" data-uid="${item.uid}" data-field="videoFlip" aria-label="影片鏡像翻轉">
                    <option value="" ${!item.videoFlip ? "selected" : ""}>不翻轉</option>
                    <option value="hflip" ${item.videoFlip === "hflip" ? "selected" : ""}>左右鏡像</option>
                    <option value="vflip" ${item.videoFlip === "vflip" ? "selected" : ""}>上下翻轉</option>
                  </select>`
                : ""
            }
            ${
              !isVidAudioOnly && !isVidPoster
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="videoAspect" aria-label="社群比例裁切">
                    <option value="" ${!item.videoAspect ? "selected" : ""}>原比例</option>
                    <option value="9:16" ${item.videoAspect === "9:16" ? "selected" : ""}>9:16 直式短影音</option>
                    <option value="1:1" ${item.videoAspect === "1:1" ? "selected" : ""}>1:1 社群正方形</option>
                    <option value="16:9" ${item.videoAspect === "16:9" ? "selected" : ""}>16:9 寬螢幕</option>
                    <option value="4:3" ${item.videoAspect === "4:3" ? "selected" : ""}>4:3 傳統比例</option>
                  </select>`
                : ""
            }
            ${
              !isVidPoster
                ? `<select class="select-input select-sm" data-uid="${item.uid}" data-field="videoSpeed" aria-label="影片倍速">
                    <option value="1" ${Number(item.videoSpeed || 1) === 1 ? "selected" : ""}>原速 1x</option>
                    <option value="0.5" ${Number(item.videoSpeed) === 0.5 ? "selected" : ""}>慢動作 0.5x</option>
                    <option value="1.5" ${Number(item.videoSpeed) === 1.5 ? "selected" : ""}>快轉 1.5x</option>
                    <option value="2" ${Number(item.videoSpeed) === 2 ? "selected" : ""}>縮時 2.0x</option>
                  </select>`
                : ""
            }
            <span class="trim-group">
              <span>剪輯</span>
              <input type="text" class="text-input mono trim-input" data-uid="${item.uid}" data-field="trimStart" value="${escapeHtml(item.trimStart)}" placeholder="00:00" title="開始時間（秒或 MM:SS）" />
              <span>–</span>
              <input type="text" class="text-input mono trim-input" data-uid="${item.uid}" data-field="trimEnd" value="${escapeHtml(item.trimEnd)}" placeholder="結束" title="結束時間（秒或 MM:SS）" />
            </span>
            ${
              isVidContainer
                ? `<label class="inline-check">
                    <input type="checkbox" data-uid="${item.uid}" data-field="muteVideo" ${item.muteVideo ? "checked" : ""} />
                    <span>靜音</span>
                  </label>`
                : ""
            }
            ${
              canOfferLocalWebm
                ? `<label class="inline-check" title="透過瀏覽器 Canvas + Web Audio 實時編修壓縮（支援剪輯／旋轉／裁切／倍速／目標 MB 與保留音軌，不消耗 VPS 算力）">
                    <input type="checkbox" data-uid="${item.uid}" data-field="localVideoWebm" ${item.localVideoWebm ? "checked" : ""} />
                    <span>瀏覽器本地壓縮（0% VPS）</span>
                  </label>`
                : ""
            }
          `
          : "";

      let mediaMetaChip = "";
      if (item.mediaMeta) {
        const parts = [];
        if (item.mediaMeta.width && item.mediaMeta.height) parts.push(`${item.mediaMeta.width}×${item.mediaMeta.height}`);
        if (item.mediaMeta.duration) parts.push(`${item.mediaMeta.duration.toFixed(1)}s`);
        if (parts.length) mediaMetaChip = `<span class="file-size mono">${parts.join(" · ")}</span>`;
      }

      const scenarioPresets = getQuickScenarioPresets(item.category, item.normExt);
      const scenarioRow = scenarioPresets.length
        ? `<div class="scenario-row" role="group" aria-label="一鍵情境預設">
            <span class="scenario-label">一鍵情境</span>
            ${scenarioPresets
              .map(
                (p) =>
                  `<button type="button" class="scenario-chip" data-uid="${item.uid}" data-scenario="${p.id}">${escapeHtml(p.label)}</button>`
              )
              .join("")}
          </div>`
        : "";

      return `
        <div class="staged-row" data-uid="${item.uid}">
          <div class="staged-top">
            <div class="staged-name-wrap">
              <span class="badge badge-cat">${meta.label}</span>
              <span class="file-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</span>
              <span class="file-size mono">${formatBytes(item.file.size)}</span>
              ${mediaMetaChip}
              <span class="badge ${isLocal ? "badge-local" : "badge-server"}">
                ${isLocal ? "瀏覽器本地・不計次數" : "VPS 單工處理"}
              </span>
            </div>
            <button type="button" class="btn btn-ghost btn-icon" data-remove="${item.uid}" title="移除此檔">✕</button>
          </div>
          ${scenarioRow}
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
            ${audioExtras}
            ${videoExtras}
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

  const pol = currentPolicy();
  if (field === "stripExif") {
    item.stripExif = el.checked;
  } else if (field === "autoTrim") {
    item.autoTrim = el.checked;
  } else if (field === "docEnhance") {
    item.docEnhance = el.checked;
  } else if (field === "muteVideo") {
    item.muteVideo = el.checked;
  } else if (field === "audioNormalize") {
    item.audioNormalize = el.checked;
  } else if (field === "localVideoWebm") {
    item.localVideoWebm = el.checked;
  } else if (field === "maxDim" || field === "targetKb" || field === "rotateDeg" || field === "maxHeight" || field === "videoRotate") {
    item[field] = Number(el.value) || 0;
  } else if (field === "audioSpeed" || field === "videoSpeed" || field === "targetSizeMb" || field === "audioFade" || field === "audioGainDb") {
    item[field] = Number(el.value) || (field === "audioSpeed" || field === "videoSpeed" ? 1 : 0);
  } else if (field === "trimStart" || field === "trimEnd") {
    item[field] = el.value.trim();
  } else if (field === "action") {
    item.action = el.value;
    item.target = pickDefaultTarget(item.category, item.normExt, item.action);
    if (item.category === "video" && item.action === "compress" && item.preset === "remux") {
      item.preset = "balanced";
    }
  } else {
    item[field] = el.value;
    if (field === "target" && item.category === "image" && item.target === "docx") {
      item.pdfMode =
        item.normExt === "svg"
          ? "embed"
          : isLLMReady()
          ? "llm"
          : pol.allow_ocr
          ? "ocr"
          : "embed";
    }
    if (field === "pdfMode" && item.pdfMode === "ocr" && !pol.allow_ocr) {
      showToast("離線 OCR 功能需登入會員後使用", true);
      if (!state.info?.account?.authenticated) openAuthModal("login");
    }
    if (field === "pdfMode" && item.pdfMode === "llm" && !isLLMReady()) {
      if (!state.info?.account?.authenticated && !pol.allow_byok_llm) {
        showToast("登入或註冊會員即可使用伺服器預設 AI 視覺還原", true);
        openAuthModal("register");
      } else {
        showToast("請先在「AI 引擎」設定個人金鑰，或聯繫管理員開通預設 AI 服務", true);
        openLLMModal();
      }
    }
  }
  renderStaging();
});

$("#staging-list").addEventListener("click", (e) => {
  const scenarioBtn = e.target.closest("[data-scenario]");
  if (scenarioBtn) {
    const uid = scenarioBtn.dataset.uid;
    const item = state.staged.find((s) => s.uid === uid);
    if (!item) return;
    const label = applyQuickScenarioPreset(item, scenarioBtn.dataset.scenario);
    if (label) {
      renderStaging();
      showToast(`已套用一鍵情境：${label}`);
    }
    return;
  }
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

const MAX_LOCAL_JOBS = 40;

function pushLocalJob(record) {
  state.localJobs.unshift(record);
  while (state.localJobs.length > MAX_LOCAL_JOBS) {
    const evicted = state.localJobs.pop();
    if (evicted?.blobUrl) {
      try {
        URL.revokeObjectURL(evicted.blobUrl);
      } catch {
        // ignore revoke error
      }
    }
  }
}

window.addEventListener("pagehide", () => {
  stopPolling();
  for (const lj of state.localJobs) {
    if (lj?.blobUrl) {
      try {
        URL.revokeObjectURL(lj.blobUrl);
      } catch {
        // ignore
      }
    }
  }
});

// === 瀏覽器本地極速處理分派器（圖片 / 純文字文件 / Web Audio / 影片分鏡＆音軌＆WebM，零 VPS 算力＋即時進度回報） ===
async function processItemLocally(item, onProgress = null) {
  const report = (pct, detail) => {
    if (typeof onProgress === "function") onProgress(pct, detail);
  };
  if (item.category === "image") {
    const res = await runLocalImageEngine(item, state.clientCaps, { encodeFramesToGifBlob, onProgress: report });
    if (res) updateLocalSavingsBadge();
    return res;
  }
  if (item.category === "document") {
    const res = await processTextDocumentLocally(item, state.clientCaps, report);
    if (res) updateLocalSavingsBadge();
    return res;
  }
  if (item.category === "audio") {
    const res = await processAudioJobLocally(item, report);
    if (res) updateLocalSavingsBadge();
    return res;
  }
  if (item.category === "video") {
    const tgt = item.action === "compress" ? item.normExt : item.target;
    if (item.action === "convert" && tgt === "jpg") {
      const qMap = { high: 0.92, balanced: 0.86, small: 0.76, tiny: 0.72, remux: 0.86 };
      const res = await createVideoStoryboardLocally(item.file, {
        quality: qMap[item.preset] || 0.86,
        startSec: parseClientTimecodeSec(item.trimStart) || 0,
        endSec: parseClientTimecodeSec(item.trimEnd) || 0,
        rotateDeg: Number(item.videoRotate || 0),
        flip: item.videoFlip || "",
        aspect: item.videoAspect || "",
        onProgress: report,
      });
      const stem = item.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}_storyboard.jpg`;
      const blobUrl = URL.createObjectURL(res.blob);
      const deltaPct = item.file.size > 0 ? Number((((res.blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
      updateLocalSavingsBadge();
      return {
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "video",
        action: item.action,
        original_filename: item.name,
        source_ext: item.normExt,
        target_ext: "jpg",
        original_size: item.file.size,
        output_filename: outName,
        output_size: res.blob.size,
        delta_pct: deltaPct,
        engine_used: "瀏覽器 3×3 分鏡海報引擎（本地零上傳）",
        note: `${res.width}×${res.height}（原片 ${res.videoWidth}×${res.videoHeight} · ${res.duration.toFixed(1)}s）· 零上傳不扣額度`,
        created_at: Date.now() / 1000,
        blobUrl,
        blob: res.blob,
        previewType: "image",
      };
    }
    if (item.action === "convert" && tgt === "wav") {
      const res = await processAudioJobLocally(item, report);
      if (res) updateLocalSavingsBadge();
      return res;
    }
    if (item.action === "convert" && tgt === "gif") {
      const widthMap = { high: 480, balanced: 400, small: 340, tiny: 280, remux: 400 };
      const fpsMap = { high: 12, balanced: 10, small: 8, tiny: 7, remux: 10 };
      const res = await createVideoGifLocally(item.file, {
        encodeFramesToGifBlob,
        startSec: parseClientTimecodeSec(item.trimStart) || 0,
        endSec: parseClientTimecodeSec(item.trimEnd) || 0,
        speed: Number(item.videoSpeed || 1),
        fps: fpsMap[item.preset] || 10,
        maxWidth: Math.min(540, item.maxHeight ? Math.round(item.maxHeight * 1.1) : widthMap[item.preset] || 400),
        rotateDeg: Number(item.videoRotate || 0),
        flip: item.videoFlip || "",
        aspect: item.videoAspect || "",
        onProgress: report,
      });
      const stem = item.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}.gif`;
      const blobUrl = URL.createObjectURL(res.blob);
      const deltaPct = item.file.size > 0 ? Number((((res.blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
      updateLocalSavingsBadge();
      return {
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "video",
        action: item.action,
        original_filename: item.name,
        source_ext: item.normExt,
        target_ext: "gif",
        original_size: item.file.size,
        output_filename: outName,
        output_size: res.blob.size,
        delta_pct: deltaPct,
        engine_used: "瀏覽器 LZW 短片轉 GIF（本地零上傳）",
        note: `${res.width}×${res.height} · ${res.frameCount} 幀（${res.fps} fps）· 零上傳不扣額度`,
        created_at: Date.now() / 1000,
        blobUrl,
        blob: res.blob,
        previewType: "image",
      };
    }
    if (item.localVideoWebm) {
      const maxHMap = { high: 720, balanced: 480, small: 360, tiny: 360, remux: 480 };
      const bpsMap = { high: 1_200_000, balanced: 750_000, small: 450_000, tiny: 280_000, remux: 750_000 };
      const res = await compressVideoLocallyWebm(
        item.file,
        {
          maxHeight: item.maxHeight || maxHMap[item.preset] || 480,
          videoBitsPerSecond: bpsMap[item.preset] || 750_000,
          startSec: parseClientTimecodeSec(item.trimStart) || 0,
          endSec: parseClientTimecodeSec(item.trimEnd) || 0,
          rotateDeg: Number(item.videoRotate || 0),
          flip: item.videoFlip || "",
          aspect: item.videoAspect || "",
          speed: Number(item.videoSpeed || 1),
          fps: Number(item.videoFps || 24),
          mute: Boolean(item.muteVideo),
          targetSizeMb: Number(item.targetSizeMb || 0),
        },
        (pct, detail) => report(pct, detail || "正在瀏覽器即時編修壓縮 WebM…")
      );
      const stem = item.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}_local.webm`;
      const blobUrl = URL.createObjectURL(res.blob);
      const deltaPct = item.file.size > 0 ? Number((((res.blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
      const vidNoteParts = [
        `${res.width}×${res.height}`,
        `${res.duration.toFixed(1)}s`,
        res.hasAudio ? "保留音軌" : "靜音本地壓縮",
      ];
      if (res.spatialApplied) vidNoteParts.push("已套用空間編修");
      if (Number(item.targetSizeMb || 0) > 0) vidNoteParts.push(`控量目標 ≤ ${item.targetSizeMb} MB`);
      vidNoteParts.push("零上傳不扣額度");
      updateLocalSavingsBadge();
      return {
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "video",
        action: item.action,
        original_filename: item.name,
        source_ext: item.normExt,
        target_ext: "webm",
        original_size: item.file.size,
        output_filename: outName,
        output_size: res.blob.size,
        delta_pct: deltaPct,
        engine_used: "瀏覽器 MediaRecorder 編修壓縮（本地零上傳）",
        note: vidNoteParts.join(" · "),
        created_at: Date.now() / 1000,
        blobUrl,
        blob: res.blob,
        previewType: "video",
      };
    }
  }
  return null;
}

// === XHR 帶即時上傳進度條的任務提交（杜絕大檔上傳期間任務從畫面消失）===
function uploadJobWithProgress(formData, upJob) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    upJob.xhr = xhr;
    let lastPaint = 0;

    xhr.open("POST", "/api/jobs", true);
    xhr.withCredentials = true;

    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) return;
      upJob.uploaded_bytes = ev.loaded;
      upJob.upload_pct = Math.min(99, Math.max(1, Math.round((ev.loaded / Math.max(1, ev.total)) * 100)));
      const now = Date.now();
      if (now - lastPaint < 110 && upJob.upload_pct < 99) return;
      lastPaint = now;
      const bar = document.querySelector(`[data-up-bar="${upJob.id}"]`);
      const txt = document.querySelector(`[data-up-text="${upJob.id}"]`);
      if (bar) bar.style.width = `${upJob.upload_pct}%`;
      if (txt) {
        txt.textContent = `正在上傳至伺服器 ${upJob.upload_pct}%（${formatBytes(ev.loaded)} / ${formatBytes(ev.total)}）`;
      }
    };

    xhr.upload.onload = () => {
      upJob.upload_pct = 100;
      const bar = document.querySelector(`[data-up-bar="${upJob.id}"]`);
      const txt = document.querySelector(`[data-up-text="${upJob.id}"]`);
      if (bar) bar.style.width = "100%";
      if (txt) txt.textContent = "檔案已傳送完畢，正在寫入並加入共用排隊佇列…";
    };

    xhr.onload = () => {
      upJob.xhr = null;
      let data = null;
      try {
        data = JSON.parse(xhr.responseText || "null");
      } catch {
        data = null;
      }
      if (xhr.status === 401) {
        openAuthModal("login");
        reject(new Error(data?.detail || "請先登入帳號以使用此服務。"));
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        resolve(data);
      } else {
        reject(new Error(data?.detail || `上傳失敗（HTTP ${xhr.status}）`));
      }
    };

    xhr.onerror = () => {
      upJob.xhr = null;
      reject(new Error("網路連線中斷或檔案過大被反向代理攔截（若使用 Nginx 請確認 client_max_body_size）。"));
    };

    xhr.onabort = () => {
      upJob.xhr = null;
      reject(new Error("__ABORTED__"));
    };

    xhr.send(formData);
  });
}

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

// === 提交任務 ===
$("#start-btn").addEventListener("click", async () => {
  if (state.isSubmitting || state.staged.length === 0) return;

  const pol = currentPolicy();
  const needsLLM = state.staged.some(
    (s) => s.pdfMode === "llm" && s.action === "convert" && (s.target === "docx" || s.target === "doc")
  );
  if (needsLLM && !isLLMReady()) {
    if (!state.info?.account?.authenticated && !pol.allow_byok_llm) {
      showToast("請先登入或註冊帳號以使用伺服器預設 AI 視覺還原", true);
      openAuthModal("register");
    } else {
      showToast("請先於「AI 引擎」完成個人金鑰設定（或切換回本地模式）", true);
      openLLMModal();
    }
    return;
  }

  state.isSubmitting = true;
  const startBtn = $("#start-btn");
  startBtn.disabled = true;

  // 若目前篩選停在「已完成」或「失敗」，自動切回「全部」確保新送出進度卡片立即可見
  if (state.jobFilter === "done" || state.jobFilter === "error") {
    state.jobFilter = "all";
  }

  const batch = [...state.staged];
  state.staged = [];
  renderStaging();

  // 無論「瀏覽器本地零上傳」或「伺服器上傳」，點擊瞬間一律先建立即時進度卡片，杜絕任何檔案從畫面短暫消失！
  const nowSec = Date.now() / 1000;
  const plan = batch.map((item, idx) => {
    const localCandidate = canRunInBrowser(item);
    const upJob = {
      id: `${localCandidate ? "loc" : "up"}_${Date.now()}_${idx}_${Math.random().toString(16).slice(2, 6)}`,
      isUploading: true,
      isLocal: localCandidate,
      status: localCandidate ? "local_queued" : "upload_queued",
      category: item.category,
      action: item.action,
      original_filename: item.name,
      source_ext: item.normExt,
      target_ext: item.action === "compress" ? item.normExt : item.target,
      original_size: item.file.size,
      uploaded_bytes: 0,
      upload_pct: 0,
      local_pct: 0,
      local_detail: localCandidate ? "等待瀏覽器本地處理…" : "",
      error: null,
      xhr: null,
      cancelled: false,
      origItem: item,
      created_at: nowSec + idx * 0.001,
    };
    state.uploadingJobs.unshift(upJob);
    return { item, localCandidate, upJob };
  });
  renderJobs();
  const jobsSec = $("#jobs-section");
  if (jobsSec) {
    const rect = jobsSec.getBoundingClientRect();
    if (rect.top > window.innerHeight - 80 || rect.bottom < 0) {
      jobsSec.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  for (const entry of plan) {
    const { item, localCandidate, upJob } = entry;
    if (!upJob || upJob.cancelled) continue;

    if (localCandidate) {
      upJob.status = "local_processing";
      upJob.local_pct = 5;
      upJob.local_detail = "正在啟動瀏覽器零上傳引擎…";
      renderJobs();
      await new Promise((r) => setTimeout(r, 16));

      try {
        const localResult = await processItemLocally(item, (pct, detail) =>
          updateLocalJobProgress(upJob, pct, detail)
        );
        if (localResult) {
          localResult.created_at = upJob.created_at;
          state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== upJob.id);
          pushLocalJob(localResult);
          renderJobs();
          continue;
        }
      } catch {
        // 本地解碼失敗時保留同一張卡片，無縫切換為伺服器上傳進度，絕不閃爍消失
      }

      if (upJob.cancelled) continue;
      upJob.isLocal = false;
      upJob.status = "uploading";
      upJob.upload_pct = 0;
      upJob.uploaded_bytes = 0;
      upJob.local_detail = "";
      upJob.fallbackNote = "瀏覽器無法直接解碼此編碼，已自動無縫改交伺服器上傳…";
      renderJobs();
    } else {
      upJob.status = "uploading";
      renderJobs();
    }

    const formData = new FormData();
    formData.append("file", item.file);
    formData.append("action", item.action);
    formData.append("target_format", item.action === "compress" ? "same" : item.target);
    formData.append("preset", item.preset);
    formData.append("max_dimension", String(item.maxDim || 0));
    formData.append("target_kb", String(item.targetKb || 0));
    formData.append("rotate_deg", String(item.rotateDeg || 0));
    formData.append("auto_trim", item.autoTrim ? "true" : "false");
    formData.append("doc_enhance", item.docEnhance ? "true" : "false");
    formData.append("strip_exif", item.stripExif ? "true" : "false");
    formData.append("pdf_mode", item.pdfMode || "auto");
    if (item.category === "audio") {
      formData.append("trim_start", item.trimStart || "");
      formData.append("trim_end", item.trimEnd || "");
      formData.append("audio_normalize", item.audioNormalize ? "true" : "false");
      formData.append("audio_speed", String(item.audioSpeed || 1));
      formData.append("audio_fade", String(item.audioFade || 0));
      formData.append("audio_gain_db", String(item.audioGainDb || 0));
    }
    if (item.category === "video") {
      formData.append("max_height", String(item.maxHeight || 0));
      formData.append("trim_start", item.trimStart || "");
      formData.append("trim_end", item.trimEnd || "");
      formData.append("mute_video", item.muteVideo ? "true" : "false");
      formData.append("video_rotate", String(item.videoRotate || 0));
      formData.append("video_speed", String(item.videoSpeed || 1));
      formData.append("video_aspect", item.videoAspect || "");
      formData.append("video_flip", item.videoFlip || "");
      formData.append("target_size_mb", String(item.targetSizeMb || 0));
    }
    // 僅在使用者有填寫個人 BYOK 金鑰且身分允許時傳送；留空則由後端決定是否套用伺服器預設大模型
    if (item.pdfMode === "llm" && hasByokLLM()) {
      formData.append("llm_provider", state.llm.provider || "openai");
      formData.append("llm_base_url", state.llm.baseUrl || "");
      formData.append("llm_api_key", state.llm.apiKey || "");
      formData.append("llm_model", state.llm.model || "");
    }

    try {
      const res = await uploadJobWithProgress(formData, upJob);
      state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== upJob.id);
      updateStorageMeter(res.storage);
      if (state.info && res.usage) {
        state.info.usage = res.usage;
        renderTierBar();
      }
      if (res.shared_queue) renderSharedQueueBar(res.shared_queue);
      upsertServerJob(res.job);
      renderJobs();
    } catch (err) {
      if (err.message === "__ABORTED__" || upJob.cancelled) {
        state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== upJob.id);
        renderJobs();
      } else {
        upJob.status = "error";
        upJob.error = err.message || "上傳失敗";
        renderJobs();
        showToast(`${item.name}：${upJob.error}`, true);
      }
    }
  }

  state.isSubmitting = false;
  startBtn.disabled = false;
  await refreshServerJobs();
});

function upsertServerJob(job) {
  state.serverJobsMutEpoch += 1;
  state.recentServerJobIds.add(job.id);
  const idx = state.serverJobs.findIndex((j) => j.id === job.id);
  if (idx >= 0) state.serverJobs[idx] = job;
  else state.serverJobs.unshift(job);
}

// === 佇列輪詢與倒數計時 ===
async function refreshServerJobs() {
  const reqSeq = ++state.serverJobsFetchSeq;
  const mutBefore = state.serverJobsMutEpoch;
  try {
    const res = await apiFetch("/api/jobs");
    if (reqSeq < state.serverJobsAppliedSeq) return;
    state.serverJobsAppliedSeq = reqSeq;
    const freshJobs = res.jobs.filter((j) => j.status !== "deleted");
    const freshIds = new Set(freshJobs.map((j) => j.id));
    for (const id of [...state.recentServerJobIds]) {
      if (freshIds.has(id)) state.recentServerJobIds.delete(id);
    }
    if (state.serverJobsMutEpoch !== mutBefore && state.recentServerJobIds.size > 0) {
      // 請求途中有剛提交完成的新任務：保留於列表頂部，避免過期 GET /api/jobs 快照讓卡片短暫消失
      const preserved = state.serverJobs.filter(
        (j) => state.recentServerJobIds.has(j.id) && !freshIds.has(j.id)
      );
      state.serverJobs = [...preserved, ...freshJobs];
    } else {
      state.serverJobs = freshJobs;
    }
    updateStorageMeter(res.storage);
    if (res.shared_queue) renderSharedQueueBar(res.shared_queue);
    if (state.info) {
      if (res.usage) {
        state.info.usage = res.usage;
        renderTierBar();
      }
      updateEnginePopover(state.info.capabilities, res.queue);
    }
    renderJobs();
  } catch {
    // 靜默等待下次輪詢
  }
}

async function refreshSharedQueueOnly() {
  if (document.hidden) return;
  try {
    const res = await apiFetch("/api/queue");
    if (res.shared_queue) renderSharedQueueBar(res.shared_queue);
    if (state.info && res.queue) {
      updateEnginePopover(state.info.capabilities, res.queue);
    }
  } catch {
    // 靜默略過
  }
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
  if (state.idleQueueTimer) {
    clearInterval(state.idleQueueTimer);
    state.idleQueueTimer = null;
  }
  if (state.countdownTimer) {
    clearInterval(state.countdownTimer);
    state.countdownTimer = null;
  }
}

function startPolling() {
  stopPolling();

  state.pollTimer = setInterval(async () => {
    const hasActive = state.serverJobs.some((j) => j.status === "queued" || j.status === "processing");
    const queueBusy = Boolean(state.sharedQueue && (state.sharedQueue.processing || state.sharedQueue.queued_count > 0));
    const action = decideServerPollAction({
      hidden: document.hidden,
      online: navigator.onLine !== false,
      mode: state.mode,
      hasActiveServerJobs: hasActive,
      queueBusy,
      isIdleTick: false,
    });
    if (action === "jobs") {
      await refreshServerJobs();
    } else if (action === "queue") {
      await refreshSharedQueueOnly();
    }
  }, 1600);

  // 閒置時每 8 秒低頻同步共用排隊狀態；若已離線或停留在純本地百寶箱則完全靜默零請求，大幅節省 1C1G VPS 算力
  state.idleQueueTimer = setInterval(async () => {
    const hasActive = state.serverJobs.some((j) => j.status === "queued" || j.status === "processing");
    const queueBusy = Boolean(state.sharedQueue && (state.sharedQueue.processing || state.sharedQueue.queued_count > 0));
    const action = decideServerPollAction({
      hidden: document.hidden,
      online: navigator.onLine !== false,
      mode: state.mode,
      hasActiveServerJobs: hasActive,
      queueBusy,
      isIdleTick: true,
    });
    if (action === "queue") {
      await refreshSharedQueueOnly();
    }
  }, 8000);

  state.countdownTimer = setInterval(() => {
    if (document.hidden) return;
    let expiredAny = false;
    const now = Date.now() / 1000;
    document.querySelectorAll("[data-expires]").forEach((el) => {
      const exp = Number(el.dataset.expires);
      const rem = Math.max(0, Math.floor(exp - now));
      el.textContent = rem > 0 ? `${formatCountdown(rem)} 後自動銷毀` : "已逾期清除";
      el.classList.toggle("urgent", rem > 0 && rem <= 180);
      if (rem === 0) expiredAny = true;
    });
    if (expiredAny && navigator.onLine !== false) refreshServerJobs();
  }, 1000);
}

// === 渲染結果工作匣 ===
function allCombinedJobs() {
  return [...state.uploadingJobs, ...state.localJobs, ...state.serverJobs].sort(
    (a, b) => (b.created_at || 0) - (a.created_at || 0)
  );
}

function matchesJobFilter(job, filter) {
  if (filter === "active") {
    return ["queued", "processing", "uploading", "upload_queued", "local_queued", "local_processing"].includes(
      job.status
    );
  }
  if (filter === "done") return job.status === "done";
  if (filter === "local") return Boolean(job.isLocal);
  if (filter === "error") return job.status === "error" || job.status === "cancelled";
  return true;
}

function renderJobs() {
  const jobs = allCombinedJobs();
  const listEl = $("#jobs-list");
  const emptyEl = $("#jobs-empty");
  const filterBar = $("#jobs-filter-bar");
  const doneJobs = jobs.filter((j) => j.status === "done");

  $("#jobs-count").textContent = String(jobs.length);
  $("#download-all-btn").classList.toggle("hidden", doneJobs.length < 2);
  $("#clear-done-btn").classList.toggle(
    "hidden",
    jobs.filter(
      (j) => !["queued", "processing", "uploading", "upload_queued", "local_queued", "local_processing"].includes(j.status)
    ).length === 0
  );

  if (filterBar) {
    filterBar.classList.toggle("hidden", jobs.length < 2);
    const counts = {
      all: jobs.length,
      active: jobs.filter((j) => matchesJobFilter(j, "active")).length,
      done: doneJobs.length,
      local: jobs.filter((j) => Boolean(j.isLocal)).length,
      error: jobs.filter((j) => matchesJobFilter(j, "error")).length,
    };
    const labels = { all: "全部", active: "進行中", done: "已完成", local: "本地零上傳", error: "失敗／中止" };
    filterBar.querySelectorAll("[data-job-filter]").forEach((btn) => {
      const f = btn.dataset.jobFilter;
      btn.classList.toggle("active", state.jobFilter === f);
      btn.textContent = counts[f] > 0 ? `${labels[f]} (${counts[f]})` : labels[f];
    });
  }

  if (jobs.length === 0) {
    state.jobFilter = "all";
    emptyEl.textContent = "尚未有處理任務。拖曳任何支援的文件、照片、語音或影片檔到上方即可開始。";
    emptyEl.classList.remove("hidden");
    listEl.innerHTML = "";
    return;
  }

  const visible = jobs.filter((j) => matchesJobFilter(j, state.jobFilter));
  if (visible.length === 0) {
    emptyEl.textContent = "目前篩選條件下沒有任務紀錄。";
    emptyEl.classList.remove("hidden");
    listEl.innerHTML = "";
    return;
  }
  emptyEl.classList.add("hidden");
  listEl.innerHTML = visible.map((job) => renderJobCard(job)).join("");
}

$("#jobs-filter-bar")?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-job-filter]");
  if (!btn) return;
  state.jobFilter = btn.dataset.jobFilter || "all";
  renderJobs();
});

function renderJobCard(job) {
  const isLocal = Boolean(job.isLocal);
  const srcTag = (job.source_ext || "").toUpperCase();
  const dstTag = (job.target_ext || "").toUpperCase();
  const routeLabel = srcTag === dstTag ? `${srcTag} 壓縮` : `${srcTag} → ${dstTag}`;
  const stateCls =
    job.status === "done"
      ? "is-done"
      : ["processing", "uploading", "upload_queued", "local_queued", "local_processing"].includes(job.status)
      ? "is-processing"
      : job.status === "error"
      ? "is-error"
      : "";

  let bodyHtml = "";
  let actionsHtml = "";

  if (job.status === "local_queued") {
    bodyHtml = `
      <div class="progress-rail"><div class="progress-determinate is-local" style="width:0%"></div></div>
      <div class="job-foot">
        <span>等待瀏覽器本地零上傳處理…</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-sm" data-cancel-upload="${job.id}">取消</button>`;
  } else if (job.status === "local_processing") {
    const pct = Math.max(2, Math.min(99, job.local_pct || 5));
    const detail = job.local_detail ? ` · ${job.local_detail}` : "";
    bodyHtml = `
      <div class="progress-rail"><div class="progress-determinate is-local" data-local-bar="${job.id}" style="width:${pct}%"></div></div>
      <div class="job-foot">
        <span data-local-text="${job.id}">${escapeHtml(`瀏覽器本地處理 ${pct}%${detail}`)}</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
  } else if (job.status === "upload_queued") {
    bodyHtml = `
      <div class="progress-rail"><div class="progress-determinate is-upload" style="width:0%"></div></div>
      <div class="job-foot">
        <span>等待依序上傳至伺服器…</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-sm" data-cancel-upload="${job.id}">取消</button>`;
  } else if (job.status === "uploading") {
    const pct = Math.max(0, Math.min(100, job.upload_pct || 0));
    const statusLine =
      pct >= 100
        ? "檔案已傳送完畢，正在寫入並加入共用排隊佇列…"
        : pct === 0 && job.fallbackNote
        ? job.fallbackNote
        : `正在上傳至伺服器 ${pct}%（${formatBytes(job.uploaded_bytes || 0)} / ${formatBytes(job.original_size)}）`;
    bodyHtml = `
      <div class="progress-rail"><div class="progress-determinate is-upload" data-up-bar="${job.id}" style="width:${pct}%"></div></div>
      <div class="job-foot">
        <span data-up-text="${job.id}">${escapeHtml(statusLine)}</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-sm" data-cancel-upload="${job.id}">取消上傳</button>`;
  } else if (job.status === "queued") {
    const pos = job.queue_position ?? 1;
    const waitHint =
      job.estimated_wait_seconds != null ? ` · 預估等待 ${formatWaitShort(job.estimated_wait_seconds)}` : "";
    bodyHtml = `
      <div class="progress-rail"><div class="progress-indeterminate" style="opacity:0.45"></div></div>
      <div class="job-foot">
        <span>排隊等待共用進程中（順位 #${pos}${waitHint}）</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-sm" data-del-job="${job.id}" title="取消排隊並退還本次額度">取消排隊</button>`;
  } else if (job.status === "processing") {
    const hasPct = typeof job.progress_pct === "number" && job.progress_pct > 0 && job.progress_pct < 100;
    const elapsedText = typeof job.elapsed_seconds === "number" ? ` · 已耗時 ${job.elapsed_seconds}s` : "";
    const detailText = job.progress_detail ? ` · ${escapeHtml(job.progress_detail)}` : "";
    const barHtml = hasPct
      ? `<div class="progress-determinate" style="width:${job.progress_pct}%"></div>`
      : `<div class="progress-indeterminate"></div>`;
    const labelText = hasPct
      ? `正在轉換 / 壓縮 ${job.progress_pct}%${detailText}${elapsedText}`
      : `正在轉換 / 壓縮中（單工低記憶體模式${elapsedText}）${detailText}…`;
    bodyHtml = `
      <div class="progress-rail">${barHtml}</div>
      <div class="job-foot">
        <span>${labelText}</span>
        <span class="mono">${formatBytes(job.original_size)}</span>
      </div>
    `;
    actionsHtml = `<button type="button" class="btn btn-danger-ghost btn-sm" data-cancel-running="${job.id}" title="立即中止伺服器轉檔行程並釋放算力">中止處理</button>`;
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

    let previewHtml = "";
    if (isLocal && job.blobUrl) {
      if (job.previewType === "image") {
        previewHtml = `<div class="local-preview-row"><img src="${job.blobUrl}" alt="${escapeHtml(job.output_filename || "")}" class="local-preview-thumb" /></div>`;
      } else if (job.previewType === "audio") {
        previewHtml = `<div class="local-preview-row"><audio controls src="${job.blobUrl}" class="local-preview-audio"></audio></div>`;
      } else if (job.previewType === "video") {
        previewHtml = `<div class="local-preview-row"><video controls muted src="${job.blobUrl}" class="local-preview-thumb" style="max-height:110px;"></video></div>`;
      }
    }

    bodyHtml = `
      ${previewHtml}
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
  } else if (job.status === "cancelled") {
    bodyHtml = `<div class="job-foot"><span>${escapeHtml(job.error || "此任務已手動中止並釋放伺服器資源。")}</span></div>`;
    actionsHtml = `<button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" title="移除紀錄">✕</button>`;
  } else if (job.status === "error") {
    bodyHtml = `<div class="job-error-box">${escapeHtml(job.error || "處理失敗")}</div>`;
    const copyErrBtn = `<button type="button" class="btn btn-ghost btn-sm" data-copy-err="${escapeHtml(job.error || "處理失敗")}" title="複製錯誤訊息">複製錯誤</button>`;
    if (job.isUploading) {
      const retryBtn = job.origItem
        ? `<button type="button" class="btn btn-subtle btn-sm" data-retry-upload="${job.id}" title="放回待處理佇列重試">重試</button>`
        : "";
      actionsHtml = `${retryBtn}${copyErrBtn}<button type="button" class="btn btn-ghost btn-icon" data-del-upload="${job.id}" title="移除紀錄">✕</button>`;
    } else {
      actionsHtml = `${copyErrBtn}<button type="button" class="btn btn-ghost btn-icon" data-del-job="${job.id}" title="移除紀錄">✕</button>`;
    }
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
  const cancelUp = e.target.closest("[data-cancel-upload]");
  if (cancelUp) {
    const id = cancelUp.dataset.cancelUpload;
    const target = state.uploadingJobs.find((u) => u.id === id);
    if (target) {
      target.cancelled = true;
      if (target.xhr) target.xhr.abort();
      state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== id);
      renderJobs();
      showToast(target.isLocal ? "已取消本地待處理任務" : "已取消檔案上傳");
    }
    return;
  }

  const retryUp = e.target.closest("[data-retry-upload]");
  if (retryUp) {
    const id = retryUp.dataset.retryUpload;
    const failed = state.uploadingJobs.find((u) => u.id === id);
    if (failed && failed.origItem) {
      state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== id);
      state.staged.push({ ...failed.origItem, uid: `st_${Date.now()}_${Math.random().toString(16).slice(2, 8)}` });
      renderStaging();
      renderJobs();
      showToast(`已將「${failed.origItem.name}」放回待處理區，可立即重試`);
    }
    return;
  }

  const copyErr = e.target.closest("[data-copy-err]");
  if (copyErr) {
    const ok = await copyTextSafe(copyErr.dataset.copyErr || "");
    showToast(ok ? "已複製錯誤訊息" : "瀏覽器未允許存取剪貼簿", !ok);
    return;
  }

  const delUp = e.target.closest("[data-del-upload]");
  if (delUp) {
    const id = delUp.dataset.delUpload;
    state.uploadingJobs = state.uploadingJobs.filter((u) => u.id !== id);
    renderJobs();
    return;
  }

  const cancelRun = e.target.closest("[data-cancel-running]");
  if (cancelRun) {
    const id = cancelRun.dataset.cancelRunning;
    try {
      await apiFetch(`/api/jobs/${id}/cancel`, { method: "POST" });
      showToast("已送出中止訊號，正在釋放伺服器算力…");
      await refreshServerJobs();
    } catch (err) {
      showToast(err.message || "無法中止此任務", true);
    }
    return;
  }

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
      state.serverJobsMutEpoch += 1;
      state.recentServerJobIds.delete(id);
      state.serverJobs = state.serverJobs.filter((j) => j.id !== id);
      renderJobs();
      await refreshServerJobs();
    } catch {
      state.serverJobsMutEpoch += 1;
      state.recentServerJobIds.delete(id);
      state.serverJobs = state.serverJobs.filter((j) => j.id !== id);
      renderJobs();
    }
  }
});

$("#download-all-btn").addEventListener("click", async () => {
  const btn = $("#download-all-btn");
  if (btn.disabled) return;
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "打包中…";
  try {
    const done = allCombinedJobs().filter((j) => j.status === "done");
    const serverDone = done.filter((j) => !j.isLocal);
    const localDone = done.filter((j) => j.isLocal);

    // 多筆伺服器成品改採近 0% CPU 的免壓縮打包下載，避免觸發瀏覽器多重下載攔截
    if (serverDone.length >= 2) {
      const burn = $("#opt-burn-after").checked;
      try {
        const res = await fetch("/api/jobs/download-batch", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_ids: serverDone.slice(0, 20).map((j) => j.id),
            delete_after: burn,
          }),
        });
        if (!res.ok) throw new Error(`打包下載失敗（HTTP ${res.status}）`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `LiteBox_打包_${Math.min(20, serverDone.length)}檔.zip`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 4000);
        showToast(`已免壓縮打包下載 ${Math.min(20, serverDone.length)} 個檔案`);
        if (burn) setTimeout(() => refreshServerJobs(), 1400);
      } catch (err) {
        showToast(err.message || "打包下載失敗", true);
      }
    } else if (serverDone.length === 1) {
      triggerDownload(serverDone[0], false);
    }

    if (localDone.length >= 2) {
      try {
        const entries = [];
        for (const lj of localDone) {
          const b = lj.blob || (lj.blobUrl ? await (await fetch(lj.blobUrl)).blob() : null);
          if (b) entries.push({ name: lj.output_filename || "file", blob: b });
        }
        if (entries.length >= 2) {
          const zipBlob = await buildZipStoredBlob(entries);
          const url = URL.createObjectURL(zipBlob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `LiteBox_本地打包_${entries.length}檔.zip`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 4000);
          showToast(`已於瀏覽器本地打包下載 ${entries.length} 個檔案（零上傳）`);
        }
      } catch (err) {
        showToast(err.message || "本地打包失敗，改逐檔下載", true);
        localDone.forEach((job, idx) => setTimeout(() => triggerDownload(job, true), idx * 350));
      }
    } else if (localDone.length === 1) {
      triggerDownload(localDone[0], true);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = origLabel;
  }
});

$("#clear-done-btn").addEventListener("click", async () => {
  for (const lj of state.localJobs) {
    if (lj.blobUrl) URL.revokeObjectURL(lj.blobUrl);
  }
  state.localJobs = [];
  state.uploadingJobs = state.uploadingJobs.filter((u) =>
    ["uploading", "upload_queued", "local_queued", "local_processing"].includes(u.status)
  );
  if (navigator.onLine !== false && state.serverJobs.length > 0) {
    try {
      const res = await apiFetch("/api/storage/purge", { method: "POST" });
      updateStorageMeter(res.storage);
    } catch {
      // ignore
    }
    await refreshServerJobs();
  }
  renderJobs();
});

// === PDF 瑞士刀工具箱面板控制 ===
async function runPdfQuickInspect(file) {
  const bar = $("#pt-inspect-bar");
  if (!bar) return;
  if (!file || getExt(file.name) !== "pdf") {
    bar.classList.add("hidden");
    return;
  }
  bar.textContent = `正在於瀏覽器本地快速檢視 ${file.name} 結構（零上傳）…`;
  bar.classList.remove("hidden");

  // 優先於瀏覽器端進行零上傳、零 VPS 算力的 PDF 結構即時體檢（離線亦可用！）
  try {
    const localInfo = await inspectPdfFileLocally(file);
    if (localInfo.confident) {
      if (localInfo.needs_pass) {
        bar.textContent = `PDF 本地體檢（0% VPS・零上傳）：${file.name} 已受密碼保護（請選擇「解除密碼」或在對應工具輸入密碼）。`;
        return;
      }
      const parts = [
        `共 ${localInfo.page_count} 頁`,
        localInfo.paper_size || "",
        localInfo.pdf_version ? `PDF ${localInfo.pdf_version}` : "",
        localInfo.has_text_layer ? "含文字字型層" : "掃描圖片型 PDF",
      ];
      if (localInfo.has_bookmarks) parts.push("含書籤目錄");
      if (localInfo.has_forms) parts.push("含互動表單");
      if (localInfo.has_images) parts.push("含內嵌影像");
      bar.textContent = `PDF 本地即時體檢（0% VPS・零上傳）：${parts.filter(Boolean).join(" · ")}`;
      return;
    }
  } catch {
    // 本地解析失敗時退回伺服器檢視
  }

  if (navigator.onLine === false) {
    bar.textContent = "目前為離線狀態：PDF 結構體檢需連線伺服器，可改用本地零算力百寶箱。";
    bar.classList.remove("hidden");
    return;
  }
  bar.textContent = `正在由伺服器深度檢視 ${file.name} 結構（零配額）…`;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await apiFetch("/api/pdf-tools/inspect", { method: "POST", body: fd });
    const info = res.inspect || {};
    if (info.needs_pass) {
      bar.textContent = `PDF 體檢：${file.name} 已受密碼保護（請選擇「解除密碼」或在對應工具輸入密碼）。`;
      return;
    }
    const parts = [
      `共 ${info.page_count} 頁`,
      info.paper_size || "",
      info.has_text_layer ? "含可選文字層" : "掃描圖片型 PDF",
      `內嵌 ${info.embedded_images || 0} 張原圖`,
    ];
    if (info.metadata?.author) parts.push(`作者：${info.metadata.author}`);
    if (info.metadata?.creator) parts.push(`軟體：${info.metadata.creator}`);
    bar.textContent = `PDF 結構體檢（零扣次）：${parts.filter(Boolean).join(" · ")}`;
  } catch {
    bar.classList.add("hidden");
  }
}

function syncPdfToolUi() {
  const tool = state.pdfTool;
  const isMultiPdf = tool === "merge" || tool === "compare_diff" || tool === "interleave";
  const isImages = tool === "images_to_pdf";
  const isOffice = tool === "extract_office_media";
  const input = $("#pt-file-input");
  if (!input) return;

  input.multiple = isMultiPdf || isImages;
  input.accept = isImages
    ? "image/*,.heic,.heif,.tiff,.tif"
    : isOffice
    ? ".docx,.pptx"
    : ".pdf,application/pdf";
  $("#pt-pick-label").textContent = isImages
    ? "＋ 選擇多張圖片（JPG / PNG / WebP / HEIC）"
    : isOffice
    ? "＋ 選擇 1 份 DOCX 或 PPTX 檔案"
    : tool === "compare_diff"
    ? "＋ 選擇 2 份 PDF 檔案（#1 舊版、#2 新版）"
    : tool === "interleave"
    ? "＋ 選擇 2 份 PDF 檔案（#1 奇數頁正面、#2 偶數頁背面）"
    : tool === "merge"
    ? "＋ 選擇 2–20 份 PDF 檔案（合併自動建書籤）"
    : "＋ 選擇 1 份 PDF 檔案";

  $("#pt-opt-range").classList.toggle(
    "hidden",
    ![
      "split",
      "rotate",
      "watermark",
      "page_numbers",
      "header_footer",
      "insert_blank",
      "nup",
      "booklet",
      "crop_margins",
      "add_margins",
      "bates_stamp",
      "split_spread",
      "normalize_a4",
      "grayscale",
      "invert_dark_mode",
      "flatten_text",
      "extract_tables_csv",
      "search_text",
      "contact_sheet",
      "sign_stamp",
      "redact_text",
      "to_image",
      "to_images_zip",
      "extract_images",
    ].includes(tool)
  );
  $("#pt-opt-angle").classList.toggle("hidden", tool !== "rotate");
  $("#pt-opt-wm-text").classList.toggle("hidden", tool !== "watermark");
  $("#pt-opt-wm-op").classList.toggle("hidden", tool !== "watermark");
  $("#pt-opt-pagenum")?.classList.toggle("hidden", tool !== "page_numbers");
  $("#pt-opt-nup")?.classList.toggle("hidden", tool !== "nup");
  $("#pt-opt-pass").classList.toggle("hidden", !["encrypt", "decrypt"].includes(tool));
  $("#pt-opt-enc-perms")?.classList.toggle("hidden", tool !== "encrypt");
  $("#pt-opt-img-fmt").classList.toggle("hidden", !["to_image", "to_images_zip"].includes(tool));
  $("#pt-opt-stamp")?.classList.toggle("hidden", tool !== "sign_stamp");
  $("#pt-opt-redact")?.classList.toggle("hidden", tool !== "redact_text");
  $("#pt-opt-edit-meta")?.classList.toggle("hidden", tool !== "edit_meta");
  $("#pt-opt-interleave")?.classList.toggle("hidden", tool !== "interleave");
  $("#pt-opt-paper")?.classList.toggle("hidden", tool !== "normalize_a4");
  $("#pt-opt-chunks")?.classList.toggle("hidden", tool !== "split_chunks");
  $("#pt-opt-hf")?.classList.toggle("hidden", tool !== "header_footer");
  $("#pt-opt-blank")?.classList.toggle("hidden", tool !== "insert_blank");
  $("#pt-opt-spread")?.classList.toggle("hidden", tool !== "split_spread");
  $("#pt-opt-margin")?.classList.toggle("hidden", tool !== "add_margins");
  $("#pt-opt-bates")?.classList.toggle("hidden", tool !== "bates_stamp");
  $("#pt-opt-dark")?.classList.toggle("hidden", tool !== "invert_dark_mode");
  $("#pt-opt-search")?.classList.toggle("hidden", tool !== "search_text");
  $("#pt-opt-contact")?.classList.toggle("hidden", tool !== "contact_sheet");

  if (tool === "encrypt") $("#pt-pass-label").textContent = "設定加密密碼（AES-256，3–64 字元，處理完即從記憶體抹除）";
  else if (tool === "decrypt") $("#pt-pass-label").textContent = "輸入此 PDF 目前的開啟密碼";

  if (isImages || isOffice) $("#pt-inspect-bar")?.classList.add("hidden");
  renderPdfToolFiles();
}

function renderPdfToolFiles() {
  const listEl = $("#pt-file-list");
  const runBtn = $("#pt-run-btn");
  if (!listEl || !runBtn) return;

  const tool = state.pdfTool;
  const isTwoExact = tool === "compare_diff" || tool === "interleave";
  const minNeed = tool === "merge" || isTwoExact ? 2 : 1;
  runBtn.disabled = isTwoExact ? state.pdfFiles.length !== 2 : state.pdfFiles.length < minNeed;

  const canLocalBundle =
    tool === "images_to_pdf" &&
    $("#opt-local-image")?.checked &&
    state.pdfFiles.length >= 1 &&
    state.pdfFiles.every((f) => BROWSER_DEC_IMG_EXTS.has(getExt(f.name)));
  runBtn.textContent = canLocalBundle
    ? `立即於瀏覽器本地合成 PDF（${state.pdfFiles.length} 張・零上傳）`
    : `開始執行（${state.pdfFiles.length} 個檔案）`;

  if (state.pdfFiles.length === 0) {
    listEl.className = "tb-mini-list empty-state";
    listEl.textContent =
      tool === "compare_diff"
        ? "請依序選擇 2 份 PDF（#1 為舊版、#2 為新版），並可用 ↑↓ 互換順序。"
        : tool === "interleave"
        ? "請依序選擇 2 份 PDF（#1 為奇數頁正面、#2 為偶數頁背面），預設自動反轉背面頁序。"
        : tool === "merge"
        ? "請選擇至少 2 份 PDF，並可透過 ↑↓ 調整合併先後順序（自動建立分檔書籤目錄）。"
        : "尚未選取檔案。";
    return;
  }

  listEl.className = "tb-mini-list";
  const allowReorder = tool === "merge" || tool === "images_to_pdf" || tool === "compare_diff" || tool === "interleave";
  listEl.innerHTML = state.pdfFiles
    .map(
      (f, i) => `
      <div class="tb-mini-row">
        <span class="mono" style="color:var(--ink-muted);">#${i + 1}</span>
        <span class="file-name">${escapeHtml(f.name)}</span>
        <span class="mono file-size">${formatBytes(f.size)}</span>
        <div class="inline-actions" style="margin-left:auto;">
          ${
            allowReorder
              ? `<button type="button" class="btn btn-ghost btn-sm" data-pt-up="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
                 <button type="button" class="btn btn-ghost btn-sm" data-pt-down="${i}" ${i === state.pdfFiles.length - 1 ? "disabled" : ""}>↓</button>`
              : ""
          }
          <button type="button" class="btn btn-ghost btn-icon" data-pt-del="${i}">✕</button>
        </div>
      </div>`
    )
    .join("");
}

$("#pdf-tool-grid")?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-pdf-tool]");
  if (!btn) return;
  const nextTool = btn.dataset.pdfTool;
  const kindOf = (t) => (t === "images_to_pdf" ? "img" : t === "extract_office_media" ? "office" : "pdf");
  if (kindOf(state.pdfTool) !== kindOf(nextTool)) state.pdfFiles = [];
  if ((nextTool === "compare_diff" || nextTool === "interleave") && state.pdfFiles.length > 2) {
    state.pdfFiles = state.pdfFiles.slice(0, 2);
  } else if (!["merge", "images_to_pdf", "compare_diff", "interleave"].includes(nextTool) && state.pdfFiles.length > 1) {
    state.pdfFiles = state.pdfFiles.slice(0, 1);
  }
  state.pdfTool = nextTool;
  recordRecentTool("pdf", nextTool, btn.querySelector("strong")?.textContent?.trim() || nextTool);
  document.querySelectorAll("[data-pdf-tool]").forEach((b) => {
    const on = b === btn;
    b.classList.toggle("active", on);
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(on));
  });
  syncPdfToolUi();
});

// PDF 工具箱分類計數、即時搜尋、無障礙鍵盤導覽與直達連結
let activePdfCat = "all";
const pdfToolSearchEl = $("#pdf-tool-search");
const pdfSearchEmptyEl = $("#pdf-search-empty");
const pdfToolButtonsAll = Array.from(document.querySelectorAll("#pdf-tool-grid [data-pdf-tool]"));

const pdfCatCounts = { all: pdfToolButtonsAll.length };
pdfToolButtonsAll.forEach((btn) => {
  const c = btn.dataset.pdfCat || "other";
  pdfCatCounts[c] = (pdfCatCounts[c] || 0) + 1;
  btn.setAttribute("role", "radio");
  btn.setAttribute("aria-checked", String(btn.classList.contains("active")));
});
document.querySelectorAll("[data-pdf-filter]").forEach((pill) => {
  const key = pill.dataset.pdfFilter || "all";
  const baseLabel = pill.textContent.replace(/\s*\(\d+\)\s*$/, "").trim();
  pill.textContent = `${baseLabel} (${pdfCatCounts[key] || 0})`;
});

function applyPdfToolFilter() {
  const q = (pdfToolSearchEl?.value || "").trim().toLowerCase();
  let visibleCount = 0;
  pdfToolButtonsAll.forEach((btn) => {
    const catOk = activePdfCat === "all" || btn.dataset.pdfCat === activePdfCat;
    const hay = `${btn.textContent} ${btn.dataset.pdfTool || ""}`.toLowerCase();
    const kwOk = !q || hay.includes(q);
    const show = catOk && kwOk;
    btn.classList.toggle("hidden", !show);
    if (show) visibleCount += 1;
  });
  pdfSearchEmptyEl?.classList.toggle("hidden", visibleCount > 0);
}

pdfToolSearchEl?.addEventListener("input", applyPdfToolFilter);
$("#pdf-search-reset")?.addEventListener("click", () => {
  if (pdfToolSearchEl) pdfToolSearchEl.value = "";
  activePdfCat = "all";
  document.querySelectorAll("[data-pdf-filter]").forEach((p) => {
    const on = p.dataset.pdfFilter === "all";
    p.classList.toggle("active", on);
    p.setAttribute("aria-pressed", String(on));
  });
  applyPdfToolFilter();
  pdfToolSearchEl?.focus();
});

document.querySelectorAll("[data-pdf-filter]").forEach((pill) => {
  pill.addEventListener("click", () => {
    activePdfCat = pill.dataset.pdfFilter || "all";
    document.querySelectorAll("[data-pdf-filter]").forEach((p) => {
      const on = p === pill;
      p.classList.toggle("active", on);
      p.setAttribute("aria-pressed", String(on));
    });
    applyPdfToolFilter();
  });
});

$("#pdf-tool-grid")?.addEventListener("keydown", (e) => {
  if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) return;
  const visible = pdfToolButtonsAll.filter((b) => !b.classList.contains("hidden"));
  if (!visible.length) return;
  const curIdx = visible.indexOf(document.activeElement);
  if (curIdx < 0) return;
  e.preventDefault();
  let nextIdx = curIdx;
  if (e.key === "ArrowRight" || e.key === "ArrowDown") nextIdx = (curIdx + 1) % visible.length;
  else if (e.key === "ArrowLeft" || e.key === "ArrowUp") nextIdx = (curIdx - 1 + visible.length) % visible.length;
  else if (e.key === "Home") nextIdx = 0;
  else if (e.key === "End") nextIdx = visible.length - 1;
  visible[nextIdx].focus();
  visible[nextIdx].click();
});

$("#pdf-copy-deeplink")?.addEventListener("click", async () => {
  const activeBtn = pdfToolButtonsAll.find((b) => b.dataset.pdfTool === state.pdfTool);
  const label = activeBtn?.querySelector("strong")?.textContent?.trim() || state.pdfTool;
  const url = buildToolDeepLinkUrl(window.location.origin, window.location.pathname, "pdf-tools", state.pdfTool);
  const ok = await copyTextSafe(url);
  showToast(ok ? `已複製「${label}」直達連結` : "無法寫入剪貼簿", !ok);
});

$("#pt-file-input")?.addEventListener("change", (e) => {
  const picked = Array.from(e.target.files || []);
  e.target.value = "";
  if (!picked.length) return;
  if (state.pdfTool === "merge" || state.pdfTool === "images_to_pdf") {
    state.pdfFiles.push(...picked.slice(0, Math.max(0, 20 - state.pdfFiles.length)));
  } else if (state.pdfTool === "compare_diff" || state.pdfTool === "interleave") {
    state.pdfFiles.push(...picked);
    state.pdfFiles = state.pdfFiles.slice(0, 2);
  } else {
    state.pdfFiles = [picked[0]];
  }
  renderPdfToolFiles();
  if (state.pdfFiles.length === 1 && getExt(state.pdfFiles[0].name) === "pdf") {
    runPdfQuickInspect(state.pdfFiles[0]);
  }
});

$("#pt-file-list")?.addEventListener("click", (e) => {
  const up = e.target.closest("[data-pt-up]");
  const down = e.target.closest("[data-pt-down]");
  const del = e.target.closest("[data-pt-del]");
  if (up) {
    const i = Number(up.dataset.ptUp);
    if (i > 0) [state.pdfFiles[i - 1], state.pdfFiles[i]] = [state.pdfFiles[i], state.pdfFiles[i - 1]];
    renderPdfToolFiles();
  } else if (down) {
    const i = Number(down.dataset.ptDown);
    if (i < state.pdfFiles.length - 1) [state.pdfFiles[i + 1], state.pdfFiles[i]] = [state.pdfFiles[i], state.pdfFiles[i + 1]];
    renderPdfToolFiles();
  } else if (del) {
    state.pdfFiles.splice(Number(del.dataset.ptDel), 1);
    renderPdfToolFiles();
  }
});

$("#pt-clear-btn")?.addEventListener("click", () => {
  state.pdfFiles = [];
  $("#pt-inspect-bar")?.classList.add("hidden");
  renderPdfToolFiles();
});

$("#pt-run-btn")?.addEventListener("click", async () => {
  if (state.pdfFiles.length === 0) return;
  const tool = state.pdfTool;
  const runBtn = $("#pt-run-btn");
  runBtn.disabled = true;

  // 若為多圖合 PDF 且全部為瀏覽器原生支援照片（或含 SVG 需沙箱安全渲染），直接於本地零上傳合成！
  const hasSvgImg = state.pdfFiles.some((f) => getExt(f.name) === "svg");
  const allLocalImg =
    tool === "images_to_pdf" &&
    ($("#opt-local-image")?.checked || hasSvgImg) &&
    state.pdfFiles.every((f) => BROWSER_DEC_IMG_EXTS.has(getExt(f.name)));

  if (allLocalImg) {
    try {
      const totalBytes = state.pdfFiles.reduce((s, f) => s + f.size, 0);
      const blob = await buildImagesPdfBlob(
        state.pdfFiles.map((file) => ({ file })),
        { pageMode: "a4", quality: 0.86 }
      );
      const blobUrl = URL.createObjectURL(blob);
      const outName = `${state.pdfFiles[0].name.replace(/\.[^.]+$/, "")}_等${state.pdfFiles.length}張.pdf`;
      recordLocalSavings(totalBytes);
      updateLocalSavingsBadge();
      pushLocalJob({
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "document",
        action: "pdf_tool",
        original_filename: outName,
        source_ext: "img",
        target_ext: "pdf",
        original_size: totalBytes,
        output_filename: outName,
        output_size: blob.size,
        delta_pct: totalBytes > 0 ? Number((((blob.size - totalBytes) / totalBytes) * 100).toFixed(1)) : 0,
        engine_used: "瀏覽器 PDF 產生器（本地零上傳）",
        note: `已於本地合併 ${state.pdfFiles.length} 張照片為 A4 PDF · 不扣額度`,
        created_at: Date.now() / 1000,
        blobUrl,
        blob,
      });
      state.pdfFiles = [];
      renderPdfToolFiles();
      renderJobs();
      showToast("已於瀏覽器本地合成 PDF，可於下方工作匣下載");
    } catch (err) {
      showToast(err.message || "本地合成 PDF 失敗", true);
    } finally {
      runBtn.disabled = state.pdfFiles.length === 0;
    }
    return;
  }

  // 若為 DOCX / PPTX 原圖提取且檔案 ≤ 40 MB 且瀏覽器支援 DecompressionStream，直接於本機無損抽離並打包 ZIP（0% VPS！）
  const canLocalOfficeMedia =
    tool === "extract_office_media" &&
    $("#opt-local-image")?.checked &&
    Boolean(state.clientCaps.decompressionStream) &&
    state.pdfFiles.length === 1 &&
    state.pdfFiles[0].size <= 40 * 1024 * 1024;

  if (canLocalOfficeMedia) {
    const srcFile = state.pdfFiles[0];
    try {
      const res = await extractOfficeMediaToZipLocally(srcFile);
      const blobUrl = URL.createObjectURL(res.blob);
      const stem = srcFile.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}_office_media.zip`;
      recordLocalSavings(srcFile.size);
      updateLocalSavingsBadge();
      pushLocalJob({
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "document",
        action: "pdf_tool",
        original_filename: srcFile.name,
        source_ext: getExt(srcFile.name),
        target_ext: "zip",
        original_size: srcFile.size,
        output_filename: outName,
        output_size: res.blob.size,
        delta_pct: srcFile.size > 0 ? Number((((res.blob.size - srcFile.size) / srcFile.size) * 100).toFixed(1)) : 0,
        engine_used: "瀏覽器純 JS OOXML 原圖提取引擎（本地零上傳）",
        note: `已無損提取 ${res.extractedCount} 張原始嵌入媒體並打包 ZIP · 零上傳不扣額度`,
        created_at: Date.now() / 1000,
        blobUrl,
        blob: res.blob,
      });
      state.pdfFiles = [];
      renderPdfToolFiles();
      renderJobs();
      showToast(`已於本機無損提取 ${res.extractedCount} 張 Office 原圖，可於下方工作匣下載`);
      runBtn.disabled = state.pdfFiles.length === 0;
      return;
    } catch (err) {
      // 若檔案確實不含媒體直接告知使用者，不浪費伺服器上傳；其餘結構異常自動退回伺服器處理
      if (String(err?.message || "").includes("沒有包含任何嵌入圖片")) {
        showToast(err.message, true);
        runBtn.disabled = state.pdfFiles.length === 0;
        return;
      }
    }
  }

  // 送往 /api/pdf-tools 透過 1C1G 單工排隊處理
  const fd = new FormData();
  for (const f of state.pdfFiles) fd.append("files", f);
  if (tool === "sign_stamp") {
    let stampFile = state.pdfStampFile || null;
    if (!stampFile) {
      if (!state.pdfSignHasStroke) {
        showToast("請先在簽名板手寫簽名，或點選「上傳印章圖」。", true);
        renderPdfToolFiles();
        return;
      }
      const sigCanvas = $("#pt-sign-canvas");
      const sigBlob = await new Promise((resolve) => sigCanvas?.toBlob(resolve, "image/png"));
      if (!sigBlob) {
        showToast("無法擷取手寫簽名內容，請重試。", true);
        renderPdfToolFiles();
        return;
      }
      stampFile = new File([sigBlob], "signature.png", { type: "image/png" });
    }
    fd.append("files", stampFile);
    fd.append("stamp_position", $("#pt-stamp-pos")?.value || "bottom-right");
    fd.append("stamp_scale", $("#pt-stamp-scale")?.value || "0.24");
  }
  fd.append("tool", tool);
  fd.append("page_range", $("#pt-page-range")?.value.trim() || "");
  fd.append("rotate_angle", $("#pt-rotate-angle")?.value || "90");
  fd.append("watermark_text", $("#pt-watermark-text")?.value.trim() || "");
  fd.append("watermark_opacity", $("#pt-watermark-op")?.value || "0.22");
  fd.append("page_num_pos", $("#pt-pagenum-pos")?.value || "bottom-center");
  fd.append("page_num_format", $("#pt-pagenum-fmt")?.value || "slash");
  fd.append("page_num_start", $("#pt-pagenum-start")?.value || "1");
  fd.append("nup_layout", $("#pt-nup-layout")?.value || "2up");
  fd.append("pdf_password", $("#pt-password")?.value || "");
  fd.append("allow_print", $("#pt-allow-print")?.checked !== false ? "true" : "false");
  fd.append("allow_copy", $("#pt-allow-copy")?.checked !== false ? "true" : "false");
  fd.append("image_format", $("#pt-img-format")?.value || "jpg");
  fd.append("image_dpi", $("#pt-img-dpi")?.value || "144");
  if (tool === "redact_text") {
    fd.append("redact_terms", $("#pt-redact-terms")?.value.trim() || "");
    fd.append("redact_auto_pii", $("#pt-redact-pii")?.checked ? "true" : "false");
  }
  if (tool === "edit_meta") {
    fd.append("meta_title", $("#pt-meta-title")?.value.trim() || "");
    fd.append("meta_author", $("#pt-meta-author")?.value.trim() || "");
    fd.append("meta_subject", $("#pt-meta-subject")?.value.trim() || "");
    fd.append("meta_keywords", $("#pt-meta-keywords")?.value.trim() || "");
  }
  if (tool === "interleave") {
    fd.append("reverse_second", $("#pt-reverse-second")?.checked !== false ? "true" : "false");
  }
  if (tool === "normalize_a4") {
    fd.append("paper_size", $("#pt-paper-size")?.value || "a4-auto");
  }
  if (tool === "split_chunks") {
    fd.append("chunk_size", $("#pt-chunk-size")?.value || "2");
  }
  if (tool === "header_footer") {
    fd.append("header_text", $("#pt-header-text")?.value.trim() || "");
    fd.append("footer_text", $("#pt-footer-text")?.value.trim() || "");
  }
  if (tool === "insert_blank") {
    fd.append("blank_mode", $("#pt-blank-mode")?.value || "after_each");
  }
  if (tool === "split_spread") {
    fd.append("spread_direction", $("#pt-spread-dir")?.value || "ltr");
  }
  if (tool === "add_margins") {
    fd.append("margin_preset", $("#pt-margin-preset")?.value || "binding-left");
  }
  if (tool === "bates_stamp") {
    fd.append("bates_prefix", $("#pt-bates-prefix")?.value.trim() || "EXH-");
    fd.append("bates_start", String(Number($("#pt-bates-start")?.value || 1)));
    fd.append("bates_digits", String(Number($("#pt-bates-digits")?.value || 4)));
    fd.append("bates_position", $("#pt-bates-pos")?.value || "bottom-right");
  }
  if (tool === "invert_dark_mode") {
    fd.append("dark_style", $("#pt-dark-style")?.value || "soft_slate");
  }
  if (tool === "search_text") {
    fd.append("search_terms", $("#pt-search-terms")?.value.trim() || "");
    fd.append("search_case_sensitive", $("#pt-search-case")?.checked ? "true" : "false");
  }
  if (tool === "contact_sheet") {
    fd.append("contact_grid", $("#pt-contact-grid")?.value || "3x4");
  }

  try {
    const res = await apiFetch("/api/pdf-tools", { method: "POST", body: fd });
    if ($("#pt-password")) $("#pt-password").value = "";
    state.pdfFiles = [];
    renderPdfToolFiles();
    updateStorageMeter(res.storage);
    if (state.info && res.usage) {
      state.info.usage = res.usage;
      renderTierBar();
    }
    if (res.shared_queue) renderSharedQueueBar(res.shared_queue);
    upsertServerJob(res.job);
    renderJobs();
    showToast("PDF 工具任務已送出，處理中…");
    await refreshServerJobs();
  } catch (err) {
    showToast(err.message || "PDF 工具提交失敗", true);
  } finally {
    renderPdfToolFiles();
  }
});

// === PDF 內建透明手寫簽名板（HTML5 Canvas Pointer Events，支援滑鼠與觸控，0% VPS CPU） ===
(() => {
  const sigCanvas = $("#pt-sign-canvas");
  if (!sigCanvas) return;
  const ctx = sigCanvas.getContext("2d");
  let drawing = false;
  let lastPt = null;
  state.pdfSignHasStroke = false;
  state.pdfStampFile = null;

  const getPos = (e) => {
    const r = sigCanvas.getBoundingClientRect();
    return {
      x: ((e.clientX - r.left) * sigCanvas.width) / Math.max(1, r.width),
      y: ((e.clientY - r.top) * sigCanvas.height) / Math.max(1, r.height),
    };
  };

  sigCanvas.addEventListener("pointerdown", (e) => {
    drawing = true;
    sigCanvas.setPointerCapture?.(e.pointerId);
    lastPt = getPos(e);
    ctx.strokeStyle = $("#pt-sign-color")?.value || "#0f172a";
    ctx.lineWidth = 3.2;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(lastPt.x, lastPt.y);
    ctx.lineTo(lastPt.x + 0.1, lastPt.y + 0.1);
    ctx.stroke();
    state.pdfSignHasStroke = true;
    state.pdfStampFile = null;
    if ($("#pt-stamp-file-label")) $("#pt-stamp-file-label").textContent = "已使用手寫簽名";
  });

  sigCanvas.addEventListener("pointermove", (e) => {
    if (!drawing || !lastPt) return;
    const p = getPos(e);
    ctx.beginPath();
    ctx.moveTo(lastPt.x, lastPt.y);
    ctx.lineTo(p.x, p.y);
    ctx.stroke();
    lastPt = p;
  });

  const endDraw = () => {
    drawing = false;
    lastPt = null;
  };
  sigCanvas.addEventListener("pointerup", endDraw);
  sigCanvas.addEventListener("pointercancel", endDraw);

  $("#pt-sign-clear")?.addEventListener("click", () => {
    ctx.clearRect(0, 0, sigCanvas.width, sigCanvas.height);
    state.pdfSignHasStroke = false;
    state.pdfStampFile = null;
    if ($("#pt-stamp-file-label")) $("#pt-stamp-file-label").textContent = "";
  });

  $("#pt-sign-dl")?.addEventListener("click", async () => {
    if (!state.pdfSignHasStroke) {
      showToast("簽名板目前為空，請先簽名再下載。", true);
      return;
    }
    const blob = await new Promise((resolve) => sigCanvas.toBlob(resolve, "image/png"));
    if (!blob) return;
    const u = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = u;
    a.download = "LiteBox_透明簽名.png";
    a.click();
    setTimeout(() => URL.revokeObjectURL(u), 3000);
    showToast("已於本地下載透明背景簽名 PNG（0% VPS）");
  });

  $("#pt-stamp-file")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    state.pdfStampFile = f;
    if ($("#pt-stamp-file-label")) $("#pt-stamp-file-label").textContent = `改用印章圖：${f.name}`;
  });
})();

// === 全站 ⌘K / Ctrl+K 快速指令面板（0% VPS 算力，自動收錄主工作台＋26 PDF＋32 百寶箱） ===
const CMDK_LOCAL_TOOLS = [
  { id: "img-bundle", title: "多圖合 PDF / 長圖", desc: "多張照片於本地合併為 PDF 或垂直長圖", kw: "pdf 長圖 拼接 合併 照片" },
  { id: "batch-zip", title: "批次壓縮／浮水印 ZIP", desc: "多圖一鍵縮放壓縮、加浮水印並打包 ZIP", kw: "批次 壓縮 浮水印 縮放 zip" },
  { id: "mockup", title: "截圖美化框", desc: "漸層背景、圓角陰影與視窗外框美化截圖", kw: "截圖 美化 漸層 陰影 macos mockup" },
  { id: "collage", title: "多圖拼圖合成", desc: "2–4 張照片 2×2 / 並排無變形拼圖", kw: "拼圖 四宮格 2x2 並排 合照 collage" },
  { id: "id-photo", title: "證件照 4×6 排版", desc: "1 吋／2 吋／護照大頭照自動排滿 4×6 沖印紙", kw: "證件照 護照 大頭照 4x6 沖印 2吋 1吋" },
  { id: "gif-maker", title: "動態 GIF 製作", desc: "多圖或短片純瀏覽器 LZW 製作循環 GIF", kw: "gif 動圖 動畫 lzw 影格" },
  { id: "squoosh", title: "畫質即時對比", desc: "滑桿即時比對原圖與 WebP/JPG 壓縮畫質與體積", kw: "畫質 對比 壓縮 squoosh webp jpg" },
  { id: "photo-studio", title: "調色濾鏡・改尺寸", desc: "亮度對比飽和復古濾鏡與精準寬高縮放", kw: "調色 濾鏡 亮度 對比 飽和度 尺寸 resize" },
  { id: "bg-remove", title: "智慧去背透明化", desc: "魔術棒 Flood-Fill 去背，白紙簽名／印章秒轉透明 PNG", kw: "去背 透明 png 簽名 印章 白底 floodfill" },
  { id: "mosaic", title: "隱私馬賽克打碼", desc: "手繪框選局部像素馬賽克或黑條遮蔽個資", kw: "馬賽克 打碼 遮蔽 隱私 黑條" },
  { id: "crop-grid", title: "裁切・九宮格・色卡", desc: "比例裁切、IG 九宮格切圖與照片主色調色盤提取", kw: "裁切 九宮格 ig 色卡 配色 調色盤" },
  { id: "svg-lab", title: "SVG 精簡／轉圖", desc: "清除 SVG 冗餘標記並匯出高解析 PNG", kw: "svg 精簡 向量 png 轉圖" },
  { id: "favicon-kit", title: "Favicon 全套圖示包", desc: "一鍵產出 8 檔網站 Favicon + Apple Touch + Manifest ZIP", kw: "favicon ico icon 網站 圖示 apple manifest" },
  { id: "social-kit", title: "社群多尺寸裁切包", desc: "1 張主圖秒切 YouTube / IG / Reels / OG / 頭像打包 ZIP", kw: "社群 封面 尺寸 裁切 youtube ig reels og 頭像 zip" },
  { id: "border-frame", title: "無裁切留白／拍立得相框", desc: "完整保留照片不裁角，套用藝廊純白／模糊背景／拍立得卡片", kw: "相框 留白 補邊 無裁切 拍立得 polaroid 模糊 背景 ig 卡片" },
  { id: "ab-compare", title: "Before/After 前後對比圖", desc: "左右並排或上下拼接前後兩張照片並加上對比標籤", kw: "對比 前後 before after 比較圖 拼圖 標籤 修改前 修改後" },
  { id: "sig-stamp", title: "手寫透明簽名・電子紅章", desc: "本機手寫透明簽名 PNG 與傳統方形私章／圓形核准章產生器", kw: "簽名 手寫 印章 紅章 電子章 私章 核准章 透明 png 合約" },
  { id: "avatar-crop", title: "圓形／圓角頭像・貼紙框", desc: "即時調整圓角、貼紙白框或漸層外環，透明 PNG/WebP 輸出並清除 EXIF", kw: "圓形 圓角 頭像 大頭貼 貼紙 外框 漸層環 透明 png avatar line ig" },
  { id: "img-slice", title: "長截圖智慧切圖 ZIP", desc: "依 IG 4:5 / 1:1 比例或固定均分無縫切分長截圖／條漫並打包 ZIP", kw: "長圖 切圖 切片 分割 條漫 長截圖 ig 輪播 4:5 zip" },
  { id: "watermark", title: "證件防盜浮水印", desc: "身分證／文件影本全圖斜向平鋪防盜字樣", kw: "證件 浮水印 防盜 身分證 影本" },
  { id: "mic-rec", title: "本地語音錄音機", desc: "瀏覽器麥克風即時錄音匯出 WAV", kw: "錄音 麥克風 語音 wav" },
  { id: "audio-trim", title: "音訊波形剪輯", desc: "視覺化波形剪輯與自動切除頭尾靜音", kw: "音訊 波形 剪輯 靜音 wav mp3" },
  { id: "audio-merge", title: "多段音訊合併", desc: "多段語音／Podcast 串接合成單一 WAV", kw: "音訊 合併 串接 拼接 podcast wav" },
  { id: "video-frame", title: "影片封面截圖", desc: "免上傳探測影片規格並精準擷取高清封面", kw: "影片 封面 截圖 mp4 探測" },
  { id: "screen-rec", title: "本地螢幕錄影機", desc: "免裝 OBS 直接錄製螢幕／視窗／分頁並下載 WebM", kw: "螢幕 錄影 錄屏 教學 畫面 webm" },
  { id: "subtitle", title: "字幕轉檔與調軸", desc: "SRT / VTT / LRC 互轉與整批時間軸平移", kw: "字幕 srt vtt lrc 歌詞 時間軸 調軸" },
  { id: "zip-lab", title: "ZIP 檢視與打包", desc: "免上傳瀏覽 ZIP 內容、單檔抽出或打包多檔", kw: "zip 壓縮 解壓 檢視 打包" },
  { id: "csv-diff", title: "CSV / 文字比對", desc: "CSV ↔ JSON 互轉、雙文本逐行 Diff 與字數統計", kw: "csv json 文字 比對 diff 字數 統計" },
  { id: "table-forge", title: "萬用表格互轉工坊", desc: "Excel TSV / CSV / Markdown 表格 / HTML / JSON / SQL 雙向互轉", kw: "表格 excel tsv csv markdown html sql insert 互轉 轉換 報表" },
  { id: "md-viewer", title: "Markdown 預覽匯出", desc: "離線安全即時預覽並匯出可列印獨立 HTML", kw: "markdown md 預覽 html 列印" },
  { id: "text-clean", title: "斷行修復・去重排序", desc: "修復 PDF 複製斷行、全半形轉換與行去重排序", kw: "pdf 斷行 修復 全形 半形 去重 排序" },
  { id: "zh-typeset", title: "繁中盤古排版・AI 淨化", desc: "中英數自動補盤古空白、全形標點校正並清除 AI Markdown 記號", kw: "盤古 排版 繁中 標點 校正 ai 貼文 markdown 清除 空格 line" },
  { id: "date-calc", title: "日期・工作天・時區・工時", desc: "自然日／工作天推算、全球時區對照與多段工時／片長加總", kw: "日期 工作天 倒數 排程 時區 timezone 工時 時間 加總 計算機" },
  { id: "card-ics", title: "電子名片 VCF・行事曆 ICS", desc: "離線產出 iPhone/Outlook 聯絡人名片 .VCF 與會議行程邀請 .ICS", kw: "名片 vcard vcf 聯絡人 行事曆 行程 會議 邀請 ics ical 日曆" },
  { id: "invoice-gen", title: "離線報價／請款單列印", desc: "含 5% 營業稅自動計算與純淨 A4 列印 PDF／獨立 HTML 報價單", kw: "報價單 請款單 收據 發票 營業稅 5% 列印 pdf html quotation invoice" },
  { id: "zh-money", title: "金融大寫金額・羅馬數字", desc: "臺灣支票合約繁中壹貳參大寫、英文合約金額與羅馬數字雙向換算", kw: "支票 大寫 金額 財務 國字 壹貳參 英文 合約 羅馬數字 roman" },
  { id: "data-stats", title: "離線統計分析・直方圖", desc: "即時計算 Mean/Median/Std/IQR/P95/P99、離群值並匯出直方圖 PNG", kw: "統計 平均 中位數 標準差 p95 p99 iqr 離群值 直方圖 histogram 數據 分析" },
  { id: "unit-conv", title: "萬用單位換算（坪／臺斤）", desc: "長度、重量、面積（含臺灣坪與臺斤）、溫度、速度與體積全量即時換算", kw: "單位 換算 坪 平方公尺 臺斤 公斤 英吋 公分 攝氏 華氏 溫度 速度 加侖" },
  { id: "loan-calc", title: "房貸攤還表・複利試算", desc: "本息／本金平均攤還（含寬限期）、省息對比 CSV 匯出與定期定額複利試算", kw: "房貸 貸款 利率 寬限期 本息攤還 本金攤還 複利 定期定額 投資 儲蓄 csv" },
  { id: "split-bill", title: "多人分帳最小轉帳結算", desc: "聚餐／旅遊多人墊付自動算出最少轉帳筆數，一鍵複製 LINE 群組對帳單", kw: "分帳 拆帳 聚餐 旅遊 AA 轉帳 結算 服務費 10% line 對帳單" },
  { id: "csv-pivot", title: "CSV／Excel 樞紐分組彙總", desc: "本機貼上或載入 CSV/TSV/Markdown 表，一鍵分組統計總和／平均／佔比並匯出 CSV", kw: "csv tsv excel 樞紐分析 pivot 分組 group by 彙總 加總 平均 佔比 報表" },
  { id: "data-uri", title: "圖片 Base64 Data-URI", desc: "圖片／檔案與 CSS/HTML Base64 Data-URI 雙向互轉", kw: "base64 datauri 圖片 編碼 解碼" },
  { id: "hash-exif", title: "雜湊與 EXIF 隱私", desc: "計算 SHA-256 校驗碼與檢視照片 GPS/EXIF 資訊", kw: "hash sha256 雜湊 exif gps 隱私" },
  { id: "pii-mask", title: "文字個資脫敏器", desc: "一鍵遮蔽 API Key、手機、Email、身分證與信用卡號", kw: "個資 脫敏 遮蔽 隱私 log api key pii" },
  { id: "file-vault", title: "AES 檔案加密保險箱", desc: "端對端 PBKDF2 + AES-256-GCM 任意檔案加密／解密", kw: "aes 加密 解密 檔案 保險箱 密碼 lbxenc gcm" },
  { id: "quick-util", title: "密碼・時間・色碼", desc: "高熵隨機密碼、Unix 時間戳與 HEX/RGB/HSL 色碼轉換", kw: "密碼 產生器 時間戳 timestamp 色碼 hex rgb hsl" },
  { id: "unit-calc", title: "碼率・容量・DPI 換算", desc: "影片目標 MB 碼率、印刷 DPI 毫米與頻寬傳輸時間換算", kw: "碼率 bitrate 容量 mb gb dpi 印刷 換算" },
  { id: "dev-kit", title: "JWT・URL・Cron・Regex", desc: "JWT 解碼、URL 參數拆解、Cron 繁中翻譯與正規測試", kw: "jwt token url cron 排程 regex 正規" },
  { id: "config-conv", title: "ENV / JSON / YAML 互轉", desc: "離線轉換 .env、JSON、Docker Compose YAML 與 Query 參數", kw: "env json yaml docker compose query 設定檔 互轉" },
  { id: "json-studio", title: "JSON 語意 Diff・型別", desc: "忽略鍵序深度比對 JSON，或一鍵產生 TypeScript / Python 型別", kw: "json diff 比對 typescript interface python dataclass 型別 路徑" },
  { id: "barcode-gen", title: "標準條碼產生器", desc: "純本地產生 ISO 標準 Code 128-B / EAN-13 條碼並下載 SVG / PNG", kw: "條碼 barcode code128 ean13 isbn 商品 物流 標籤 svg png" },
  { id: "totp-auth", title: "離線 2FA TOTP 驗證碼", desc: "純前端 RFC 6238 動態驗證碼計算／除錯，支援 otpauth://，密鑰絕不離機", kw: "2fa totp otp authenticator 驗證碼 兩步驟 base32 otpauth 安全" },
  { id: "color-wcag", title: "WCAG 對比度・漸層工坊", desc: "無障礙 AA/AAA 對比度檢測、一鍵自動修色與 CSS 線性／放射漸層產生", kw: "wcag 色彩 對比度 無障礙 aa aaa 配色 漸層 css gradient 設計" },
  { id: "net-chmod", title: "CIDR 子網路・chmod・進制", desc: "IPv4 CIDR 網段遮罩拆解、Linux chmod 權限與 BigInt 進制互轉", kw: "ip cidr 子網路 遮罩 subnet chmod linux 權限 600 755 進制 hex bin" },
  { id: "tree-rename", title: "目錄樹・批次改名打包", desc: "一鍵生成專案 ASCII/Markdown 目錄樹，並可批次改名本機打包 ZIP", kw: "目錄樹 tree ascii 專案 結構 檔案 批次 改名 重命名 rename zip 流水號" },
  { id: "http-curl", title: "cURL 轉程式碼・HTTP 速查", desc: "將含 Token 的 cURL 離線轉成 JS fetch / Python httpx 並速查 HTTP 狀態碼", kw: "curl fetch python httpx api 程式碼 轉換 http 狀態碼 413 429 502 503 速查" },
  { id: "code-fmt", title: "SQL / XML / CSS 格式化", desc: "離線美化縮排或單行壓縮 SQL、XML/HTML 與 CSS，嚴格保護引號字串", kw: "sql xml html css 格式化 美化 縮排 壓縮 minify beautify 程式碼" },
  { id: "id-hmac", title: "UUID v7 / ULID・HMAC 簽章", desc: "離線批次產生 RFC 9562 UUID v7/v4/ULID/NanoID 並計算比對 HMAC-SHA256", kw: "uuid v7 v4 ulid nanoid hmac sha256 webhook 金流 簽章 驗證 密鑰" },
  { id: "css-scale", title: "CSS clamp() 流體字級・字階", desc: "精算 RWD 響應式流體字級 clamp() 宣告與模組化字階 :root 變數尺規", kw: "css clamp 流體 字級 響應式 rwd rem px pt 字階 黃金比例 排版 typography" },
  { id: "qr-dev", title: "QR Code 與編碼", desc: "SVG/PNG QR Code（含 Wi-Fi）與 JSON/Base64 編解碼", kw: "qr qrcode 二維碼 wifi json base64" },
];

const RECENT_TOOLS_KEY = "litebox_recent_tools_v1";

function loadRecentTools() {
  try {
    const raw = localStorage.getItem(RECENT_TOOLS_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

function recordRecentTool(kind, target, title = "") {
  try {
    const next = recordRecentToolEntry(loadRecentTools(), { kind, target, title }, 6);
    localStorage.setItem(RECENT_TOOLS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors
  }
}

window.__liteboxRecordRecent = recordRecentTool;

const cmdkState = { open: false, matches: [], activeIdx: 0 };

function buildCommandCatalog() {
  const items = [
    { kind: "mode", target: "all", title: "全能轉檔工作台", desc: "自動辨識文件、照片、語音與影片", cat: "主工作台", kw: "全部 轉檔 壓縮 拖放 all" },
    { kind: "mode", target: "document", title: "文件轉檔與壓縮", desc: "PDF / Word / PPT / TXT / CSV / HTML 互轉與瘦身", cat: "主工作台", kw: "pdf word docx ppt pptx ocr ai 文件" },
    { kind: "mode", target: "image", title: "照片轉檔與控量", desc: "HEIC / AVIF / WebP / PNG / JPG / ICO 轉檔與精準控量 KB", cat: "主工作台", kw: "照片 圖片 heic webp avif jpg png kb 壓縮" },
    { kind: "mode", target: "audio", title: "語音轉檔與剪輯", desc: "M4A / CAF / MP3 / WAV / Opus 互轉、剪輯、淡入淡出與響度均衡", cat: "主工作台", kw: "語音 音訊 mp3 m4a wav caf opus 剪輯" },
    { kind: "mode", target: "video", title: "影片壓縮與編輯", desc: "MP4 / MOV / MKV / WebM / GIF / 抽音軌 / 3×3 分鏡 / 翻轉裁切", cat: "主工作台", kw: "影片 mp4 mov webm gif 壓縮 抽音軌 鏡像 裁切 9:16" },
  ];

  document.querySelectorAll("#pdf-tool-grid [data-pdf-tool]").forEach((btn) => {
    const id = btn.dataset.pdfTool;
    const title = btn.querySelector("strong")?.textContent?.trim() || id;
    const desc = btn.querySelector("span")?.textContent?.trim() || "";
    items.push({
      kind: "pdf",
      target: id,
      title: `PDF：${title}`,
      desc,
      cat: "PDF 瑞士刀",
      kw: `pdf ${id} ${title} ${desc}`,
    });
  });

  for (const t of CMDK_LOCAL_TOOLS) {
    items.push({
      kind: "toolbox",
      target: t.id,
      title: t.title,
      desc: t.desc,
      cat: "本地零算力",
      kw: `本地 離線 零算力 ${t.id} ${t.kw}`,
    });
  }

  items.push(
    { kind: "action", target: "theme", title: "切換外觀主題（自動／深色／淺色）", desc: "循環切換深淺色護眼介面", cat: "系統", kw: "深色 淺色 主題 dark light theme" },
    { kind: "action", target: "llm", title: "AI 視覺引擎設定", desc: "檢視預設模型或填寫個人 Vision LLM API Key", cat: "系統", kw: "ai llm vision ocr key 設定" },
    { kind: "action", target: "kbd", title: "檢視鍵盤快捷鍵一覽", desc: "查看 1–7 分頁、O 選檔、⌘V 貼圖與 ⌘Enter 送出", cat: "系統", kw: "快捷鍵 鍵盤 keyboard help" }
  );
  return items;
}

function renderCmdkResults() {
  const listEl = $("#cmdk-list");
  const countEl = $("#cmdk-count");
  if (!listEl) return;
  const q = $("#cmdk-input")?.value || "";
  cmdkState.matches = prioritizeRecentCommands(buildCommandCatalog(), loadRecentTools(), q, 18);
  if (cmdkState.activeIdx >= cmdkState.matches.length) cmdkState.activeIdx = 0;
  if (countEl) countEl.textContent = `${cmdkState.matches.length} 項結果`;
  if (cmdkState.matches.length === 0) {
    listEl.innerHTML = `<div class="empty-state" style="padding:18px;">找不到符合「${escapeHtml(q)}」的工具，試試看「去背」、「簽名」、「壓縮」或「AES」。</div>`;
    return;
  }
  listEl.innerHTML = cmdkState.matches
    .map(
      (it, idx) => `
      <button type="button" class="cmdk-item ${idx === cmdkState.activeIdx ? "active" : ""}" data-cmdk-idx="${idx}" role="option" aria-selected="${idx === cmdkState.activeIdx}">
        <span class="cmdk-item-main">
          <span class="cmdk-item-title">${escapeHtml(it.title)}</span>
          <span class="cmdk-item-desc">${escapeHtml(it.desc)}</span>
        </span>
        <span class="cmdk-item-cat">${escapeHtml(it.cat)}</span>
      </button>`
    )
    .join("");
}

function toggleCmdkModal(open) {
  const ov = $("#cmdk-overlay");
  if (!ov) return;
  const shouldOpen = open === undefined ? ov.classList.contains("hidden") : Boolean(open);
  cmdkState.open = shouldOpen;
  ov.classList.toggle("hidden", !shouldOpen);
  if (shouldOpen) {
    cmdkState.activeIdx = 0;
    const inp = $("#cmdk-input");
    if (inp) {
      inp.value = "";
      renderCmdkResults();
      setTimeout(() => inp.focus(), 10);
    }
  }
}

async function jumpToToolboxTool(toolId) {
  document.querySelector('.mode-tab[data-mode="toolbox"]')?.click();
  await syncActivePanelVisibility();
  const searchEl = document.querySelector("#toolbox-root input[type='search']");
  if (searchEl) searchEl.value = "";
  document.querySelector('#toolbox-root [data-tb-filter="all"]')?.click();
  const tbBtn = Array.from(document.querySelectorAll("#toolbox-root [data-tb]")).find(
    (el) => el.dataset.tb === toolId
  );
  if (tbBtn) {
    tbBtn.click();
    tbBtn.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

async function executeCmdkItem(it) {
  if (!it) return;
  toggleCmdkModal(false);
  if (it.kind === "pdf" || it.kind === "toolbox") {
    recordRecentTool(it.kind, it.target, it.title);
  }
  if (it.kind === "mode") {
    document.querySelector(`.mode-tab[data-mode="${it.target}"]`)?.click();
  } else if (it.kind === "pdf") {
    document.querySelector('.mode-tab[data-mode="pdf-tools"]')?.click();
    document.querySelector('[data-pdf-filter="all"]')?.click();
    const btn = document.querySelector(`#pdf-tool-grid [data-pdf-tool="${it.target}"]`);
    if (btn) {
      btn.click();
      btn.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  } else if (it.kind === "toolbox") {
    await jumpToToolboxTool(it.target);
  } else if (it.kind === "action") {
    if (it.target === "theme") window.LiteBoxTheme?.cycle();
    else if (it.target === "llm") openLLMModal();
    else if (it.target === "kbd") toggleKbdModal(true);
  }
}

$("#cmdk-btn")?.addEventListener("click", () => toggleCmdkModal(true));
$("#cmdk-close-btn")?.addEventListener("click", () => toggleCmdkModal(false));
$("#cmdk-overlay")?.addEventListener("click", (e) => {
  if (e.target === $("#cmdk-overlay")) toggleCmdkModal(false);
});
$("#cmdk-input")?.addEventListener("input", () => {
  cmdkState.activeIdx = 0;
  renderCmdkResults();
});
$("#cmdk-input")?.addEventListener("keydown", (e) => {
  if (!cmdkState.open) return;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    if (cmdkState.matches.length) {
      cmdkState.activeIdx = (cmdkState.activeIdx + 1) % cmdkState.matches.length;
      renderCmdkResults();
      $("#cmdk-list .cmdk-item.active")?.scrollIntoView({ block: "nearest" });
    }
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    if (cmdkState.matches.length) {
      cmdkState.activeIdx = (cmdkState.activeIdx - 1 + cmdkState.matches.length) % cmdkState.matches.length;
      renderCmdkResults();
      $("#cmdk-list .cmdk-item.active")?.scrollIntoView({ block: "nearest" });
    }
  } else if (e.key === "Enter") {
    e.preventDefault();
    executeCmdkItem(cmdkState.matches[cmdkState.activeIdx]);
  }
});
$("#cmdk-list")?.addEventListener("click", (e) => {
  const row = e.target.closest("[data-cmdk-idx]");
  if (!row) return;
  executeCmdkItem(cmdkState.matches[Number(row.dataset.cmdkIdx)]);
});

// === 全域鍵盤快捷鍵與 PWA ?tab= 深度連結 ===
function toggleKbdModal(open) {
  const ov = $("#kbd-overlay");
  if (!ov) return;
  const shouldOpen = open === undefined ? ov.classList.contains("hidden") : Boolean(open);
  ov.classList.toggle("hidden", !shouldOpen);
}
$("#kbd-help-btn")?.addEventListener("click", () => toggleKbdModal(true));
$("#kbd-close-btn")?.addEventListener("click", () => toggleKbdModal(false));
$("#kbd-overlay")?.addEventListener("click", (e) => {
  if (e.target === $("#kbd-overlay")) toggleKbdModal(false);
});

window.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
    e.preventDefault();
    toggleCmdkModal();
    return;
  }
  if (e.key === "Escape") {
    closeAuthModal();
    closeAccountModal();
    closeLLMModal();
    toggleKbdModal(false);
    toggleCmdkModal(false);
    $("#engine-popover")?.classList.add("hidden");
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
    if (state.mode === "pdf-tools" && state.pdfFiles.length > 0 && !$("#pt-run-btn")?.disabled) {
      e.preventDefault();
      $("#pt-run-btn")?.click();
    } else if (state.staged.length > 0 && !state.isSubmitting) {
      e.preventDefault();
      $("#start-btn")?.click();
    }
    return;
  }
  const activeEl = document.activeElement;
  const tag = (activeEl?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || activeEl?.isContentEditable || e.metaKey || e.ctrlKey || e.altKey) {
    return;
  }
  // 任何全螢幕彈窗開啟時不觸發背景單鍵切換分頁
  if (
    cmdkState.open ||
    !$("#auth-overlay")?.classList.contains("hidden") ||
    !$("#llm-overlay")?.classList.contains("hidden") ||
    !$("#account-overlay")?.classList.contains("hidden")
  ) {
    return;
  }

  if (e.key === "?") {
    e.preventDefault();
    toggleKbdModal();
    return;
  }
  if (e.key === "d" || e.key === "D") {
    window.LiteBoxTheme?.cycle();
    return;
  }
  if (e.key === "o" || e.key === "O") {
    e.preventDefault();
    if (state.mode === "pdf-tools") $("#pt-file-input")?.click();
    else if (state.mode !== "toolbox") $("#file-input")?.click();
    return;
  }
  if (/^[1-7]$/.test(e.key)) {
    const tabs = Array.from(document.querySelectorAll(".mode-tab"));
    const targetBtn = tabs[Number(e.key) - 1];
    if (targetBtn) targetBtn.click();
  }
});

function syncOfflineBanner(isOffline) {
  const banner = $("#offline-banner");
  if (!banner) return;
  banner.classList.toggle("hidden", !isOffline);
}

$("#offline-go-toolbox-btn")?.addEventListener("click", () => {
  const tbTab = Array.from(document.querySelectorAll(".mode-tab")).find((el) => el.dataset.mode === "toolbox");
  if (tbTab) tbTab.click();
});

window.addEventListener("offline", () => {
  stopPolling();
  syncOfflineBanner(true);
  showToast("已切換為離線模式：本地零算力百寶箱仍可正常使用");
});

window.addEventListener("online", () => {
  syncOfflineBanner(false);
  showToast("網路已恢復連線，正在同步伺服器狀態…");
  bootWorkbench();
});

async function applyInitialTabFromUrl() {
  try {
    const { tab, tool } = parseDeepLinkTarget(window.location.search);
    if (!tab) return;
    if (tab === "toolbox" && tool) {
      await jumpToToolboxTool(tool);
      return;
    }
    const btn = Array.from(document.querySelectorAll(".mode-tab")).find((el) => el.dataset.mode === tab);
    if (btn) btn.click();
    if (tab === "pdf-tools" && tool) {
      if (pdfToolSearchEl) pdfToolSearchEl.value = "";
      document.querySelector('[data-pdf-filter="all"]')?.click();
      const pdfBtn = pdfToolButtonsAll.find((el) => el.dataset.pdfTool === tool);
      if (pdfBtn) {
        pdfBtn.click();
        pdfBtn.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }
  } catch {
    // ignore malformed URL
  }
}

// 註冊 PWA Service Worker
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

if (typeof navigator !== "undefined" && navigator.onLine === false) {
  syncOfflineBanner(true);
}

detectClientCapabilities().then((caps) => {
  state.clientCaps = caps;
  if (state.info?.capabilities) updateEnginePopover(state.info.capabilities, null);
  renderStaging();
});
restoreUserPrefs();
updateLocalSavingsBadge();
syncPdfToolUi();
updateAcceptAttr();
// 若網址深層連結直指本地零算力百寶箱，0ms 立即開啟（離線或弱網免等 /api/info 逾時）
const initialDeepLink = parseDeepLinkTarget(window.location.search);
if (initialDeepLink.tab === "toolbox") {
  applyInitialTabFromUrl();
  bootWorkbench();
} else {
  bootWorkbench().then(applyInitialTabFromUrl);
}
