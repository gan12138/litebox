// 輕匣 LiteBox — 純前端零依賴文字、資料與開發者工具引擎（0% VPS CPU / RAM）
// 100% 無 DOM 依賴，可由瀏覽器與 JavaScriptCore 離線單元測試直接執行

/** 解析符合 RFC 4180 的 CSV 字串為二維陣列（支援引號內逗號、換行、跳脫 "" 與 UTF-8 BOM）。 */
export function parseCsv(rawText) {
  const text = String(rawText ?? "").replace(/^\uFEFF/, "");
  if (!text.trim()) return [];

  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"' && field === "") {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }

  if (field !== "" || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => r.length > 1 || (r.length === 1 && r[0].trim() !== ""));
}

/** 將二維陣列序列化為符合 RFC 4180 的 CSV 字串。 */
export function toCsv(rows) {
  const escCell = (val) => {
    const s = val == null ? "" : typeof val === "object" ? JSON.stringify(val) : String(val);
    if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
    return s;
  };
  return rows.map((r) => r.map(escCell).join(",")).join("\n");
}

/** CSV 字串轉 JSON 物件陣列（首列為欄位鍵名）。 */
export function csvToJson(csvText) {
  const rows = parseCsv(csvText);
  if (rows.length === 0) throw new Error("CSV 內容為空，無法轉換。");
  const headers = rows[0].map((h, idx) => {
    const clean = String(h || "").trim();
    return clean || `col_${idx + 1}`;
  });
  const records = [];
  for (let r = 1; r < rows.length; r++) {
    const obj = {};
    for (let c = 0; c < headers.length; c++) {
      obj[headers[c]] = rows[r][c] ?? "";
    }
    records.push(obj);
  }
  return { headers, rows: rows.slice(1), records, json: JSON.stringify(records, null, 2) };
}

/** JSON 物件陣列（或二維陣列）轉 CSV 字串。 */
export function jsonToCsv(jsonText) {
  let parsed;
  try {
    parsed = JSON.parse(String(jsonText || ""));
  } catch (err) {
    throw new Error(`JSON 語法錯誤：${err.message}`);
  }
  if (!Array.isArray(parsed) || parsed.length === 0) {
    throw new Error("請輸入非空的 JSON 陣列（例如 [{\"name\":\"輕匣\",\"cpu\":\"1C1G\"}]）。");
  }
  if (Array.isArray(parsed[0])) {
    const csv = toCsv(parsed);
    return { headers: parsed[0].map(String), rows: parsed.slice(1), csv };
  }
  const keySet = [];
  const seen = new Set();
  for (const item of parsed) {
    if (item && typeof item === "object" && !Array.isArray(item)) {
      for (const k of Object.keys(item)) {
        if (!seen.has(k)) {
          seen.add(k);
          keySet.push(k);
        }
      }
    }
  }
  if (keySet.length === 0) throw new Error("JSON 陣列內沒有可轉換的欄位物件。");
  const bodyRows = parsed.map((item) => keySet.map((k) => (item && typeof item === "object" ? item[k] ?? "" : "")));
  const csv = toCsv([keySet, ...bodyRows]);
  return { headers: keySet, rows: bodyRows, csv };
}

/** LCS 逐行文字差異比對器（超過上限時自動保護避免單頁卡頓）。 */
export function diffLinesLcs(oldText, newText, maxLines = 600) {
  const a = String(oldText ?? "").replace(/\r\n/g, "\n").split("\n");
  const b = String(newText ?? "").replace(/\r\n/g, "\n").split("\n");
  if (a.length === 1 && a[0] === "" && b.length === 1 && b[0] === "") {
    return { ops: [], added: 0, removed: 0, unchanged: 0, truncated: false };
  }

  const truncated = a.length > maxLines || b.length > maxLines;
  const la = truncated ? a.slice(0, maxLines) : a;
  const lb = truncated ? b.slice(0, maxLines) : b;

  // 先剝離首尾完全相同的行，大幅減少 DP 表尺寸與記憶體
  let start = 0;
  while (start < la.length && start < lb.length && la[start] === lb[start]) start++;
  let endA = la.length - 1;
  let endB = lb.length - 1;
  while (endA >= start && endB >= start && la[endA] === lb[endB]) {
    endA--;
    endB--;
  }

  const ops = [];
  let added = 0;
  let removed = 0;
  let unchanged = 0;

  for (let i = 0; i < start; i++) {
    ops.push({ type: "eq", oldLine: i + 1, newLine: i + 1, text: la[i] });
    unchanged++;
  }

  const m = endA - start + 1;
  const n = endB - start + 1;

  if (m > 0 || n > 0) {
    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        if (la[start + i] === lb[start + j]) {
          dp[i][j] = dp[i + 1][j + 1] + 1;
        } else {
          dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
        }
      }
    }
    let i = 0;
    let j = 0;
    while (i < m && j < n) {
      if (la[start + i] === lb[start + j]) {
        ops.push({ type: "eq", oldLine: start + i + 1, newLine: start + j + 1, text: la[start + i] });
        unchanged++;
        i++;
        j++;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) {
        ops.push({ type: "del", oldLine: start + i + 1, newLine: null, text: la[start + i] });
        removed++;
        i++;
      } else {
        ops.push({ type: "add", oldLine: null, newLine: start + j + 1, text: lb[start + j] });
        added++;
        j++;
      }
    }
    while (i < m) {
      ops.push({ type: "del", oldLine: start + i + 1, newLine: null, text: la[start + i] });
      removed++;
      i++;
    }
    while (j < n) {
      ops.push({ type: "add", oldLine: null, newLine: start + j + 1, text: lb[start + j] });
      added++;
      j++;
    }
  }

  const tailCount = la.length - 1 - endA;
  for (let k = 0; k < tailCount; k++) {
    const oi = endA + 1 + k;
    const ni = endB + 1 + k;
    ops.push({ type: "eq", oldLine: oi + 1, newLine: ni + 1, text: la[oi] });
    unchanged++;
  }

  return { ops, added, removed, unchanged, truncated };
}

/** 計算中英文字數、行數、UTF-8 位元組數與預估閱讀秒數。 */
export function computeTextStats(text) {
  const s = String(text ?? "");
  const chars = [...s].length;
  const noSpaceChars = [...s.replace(/\s/g, "")].length;
  const cjkMatches = s.match(/[\u4E00-\u9FFF\u3400-\u4DBF\u3040-\u30FF\uAC00-\uD7AF]/g);
  const cjkCount = cjkMatches ? cjkMatches.length : 0;
  const enMatches = s.match(/[A-Za-z0-9_]+/g);
  const enWords = enMatches ? enMatches.length : 0;
  const lines = s === "" ? 0 : s.replace(/\r\n/g, "\n").split("\n").length;
  const utf8Bytes = new TextEncoder().encode(s).length;
  const readSec = Math.max(0, Math.ceil((cjkCount / 380 + enWords / 220) * 60));
  return { chars, noSpaceChars, cjkCount, enWords, lines, utf8Bytes, readSec };
}

/** 無取模偏差的密碼學安全隨機密碼產生器（支援 Web Crypto getRandomValues）。 */
export function generateSecurePassword(options = {}, randomBytesProvider = null) {
  const length = Math.max(8, Math.min(64, Number(options.length) || 16));
  const useUpper = options.upper !== false;
  const useLower = options.lower !== false;
  const useDigits = options.digits !== false;
  const useSymbols = Boolean(options.symbols);
  const excludeAmbiguous = Boolean(options.excludeAmbiguous);

  const filterAmbig = (str) => (excludeAmbiguous ? str.replace(/[O0Il1|]/g, "") : str);
  const groups = [];
  if (useUpper) groups.push(filterAmbig("ABCDEFGHIJKLMNOPQRSTUVWXYZ"));
  if (useLower) groups.push(filterAmbig("abcdefghijklmnopqrstuvwxyz"));
  if (useDigits) groups.push(filterAmbig("0123456789"));
  if (useSymbols) groups.push("!@#$%^&*()-_=+[]{}:;,.?");

  const activeGroups = groups.filter((g) => g.length > 0);
  if (activeGroups.length === 0) activeGroups.push("abcdefghijklmnopqrstuvwxyz0123456789");
  const pool = activeGroups.join("");

  const fillRandom = (buf) => {
    if (typeof randomBytesProvider === "function") {
      randomBytesProvider(buf);
    } else if (typeof crypto !== "undefined" && crypto.getRandomValues) {
      crypto.getRandomValues(buf);
    } else {
      for (let i = 0; i < buf.length; i++) buf[i] = Math.floor(Math.random() * 256);
    }
  };

  const pickChar = (charset) => {
    const maxUnbiased = Math.floor(256 / charset.length) * charset.length;
    const tmp = new Uint8Array(4);
    while (true) {
      fillRandom(tmp);
      for (let i = 0; i < tmp.length; i++) {
        if (tmp[i] < maxUnbiased) return charset[tmp[i] % charset.length];
      }
    }
  };

  // 先確保每個勾選字元群組至少出現一次，再補滿長度並使用 Fisher-Yates 洗牌
  const chars = activeGroups.map((g) => pickChar(g));
  while (chars.length < length) chars.push(pickChar(pool));

  for (let i = chars.length - 1; i > 0; i--) {
    const tmp = new Uint8Array(1);
    const maxU = Math.floor(256 / (i + 1)) * (i + 1);
    let r = 0;
    while (true) {
      fillRandom(tmp);
      if (tmp[0] < maxU) {
        r = tmp[0] % (i + 1);
        break;
      }
    }
    [chars[i], chars[r]] = [chars[r], chars[i]];
  }

  const password = chars.join("");
  const entropyBits = Math.round(length * Math.log2(pool.length));
  const strength =
    entropyBits >= 90 ? "極強" : entropyBits >= 65 ? "強" : entropyBits >= 45 ? "中等" : "偏弱";
  return { password, entropyBits, strength, poolSize: pool.length };
}

/** 顏色格式雙向換算（HEX → RGB / HSL）。 */
export function hexToColorFormats(rawHex) {
  let clean = String(rawHex || "").trim().replace(/^#/, "");
  if (clean.length === 3) clean = clean.split("").map((c) => c + c).join("");
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) throw new Error("請輸入有效的 6 碼 HEX 色碼（如 #1D4ED8）。");

  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);

  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const d = max - min;
  const l = (max + min) / 2;
  let h = 0;
  let s = 0;
  if (d !== 0) {
    s = d / (1 - Math.abs(2 * l - 1));
    if (max === rn) h = 60 * (((gn - bn) / d) % 6);
    else if (max === gn) h = 60 * ((bn - rn) / d + 2);
    else h = 60 * ((rn - gn) / d + 4);
    if (h < 0) h += 360;
  }

  const hex = `#${clean.toUpperCase()}`;
  return {
    hex,
    rgb: `rgb(${r}, ${g}, ${b})`,
    hsl: `hsl(${Math.round(h)}, ${Math.round(s * 100)}%, ${Math.round(l * 100)}%)`,
    r,
    g,
    b,
  };
}

// === 純 JS 字幕檔（SRT / WebVTT / LRC）解析、時間軸平移與格式互轉 ===

function parseSubTimeMs(raw) {
  const m = String(raw || "")
    .trim()
    .match(/^(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})$/);
  if (!m) return null;
  const hh = m[1] ? Number(m[1]) : 0;
  const mm = Number(m[2]);
  const ss = Number(m[3]);
  const ms = Number(m[4].padEnd(3, "0"));
  return ((hh * 60 + mm) * 60 + ss) * 1000 + ms;
}

function formatSubTime(msTotal, sep = ",") {
  const clamped = Math.max(0, Math.round(msTotal));
  const ms = clamped % 1000;
  const totalSec = Math.floor(clamped / 1000);
  const ss = totalSec % 60;
  const mm = Math.floor(totalSec / 60) % 60;
  const hh = Math.floor(totalSec / 3600);
  return (
    String(hh).padStart(2, "0") +
    ":" +
    String(mm).padStart(2, "0") +
    ":" +
    String(ss).padStart(2, "0") +
    sep +
    String(ms).padStart(3, "0")
  );
}

/** 自動辨識並解析 SRT、WebVTT 或 LRC 歌詞時間軸為標準字幕陣列 `[{startMs, endMs, text}]`。 */
export function parseSubtitles(rawText) {
  const clean = String(rawText ?? "").replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").trim();
  if (!clean) throw new Error("字幕內容為空，請貼上或載入 .SRT / .VTT / .LRC 檔案。");

  const lines = clean.split("\n");
  // 偵測 LRC 格式（行首 [mm:ss.xx]）
  const lrcRe = /^\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\](.*)$/;
  const lrcMatches = lines.filter((l) => lrcRe.test(l.trim()));
  if (lrcMatches.length >= 1 && !clean.includes("-->")) {
    const rawCues = [];
    for (const line of lines) {
      const m = line.trim().match(lrcRe);
      if (!m) continue;
      const startMs = (Number(m[1]) * 60 + Number(m[2])) * 1000 + Number((m[3] || "0").padEnd(3, "0"));
      const txt = m[4].trim();
      if (txt) rawCues.push({ startMs, endMs: startMs + 3000, text: txt });
    }
    rawCues.sort((a, b) => a.startMs - b.startMs);
    for (let i = 0; i < rawCues.length - 1; i++) {
      rawCues[i].endMs = Math.max(rawCues[i].startMs + 400, rawCues[i + 1].startMs);
    }
    if (rawCues.length === 0) throw new Error("無法從 LRC 中解析有效歌詞時間戳。");
    return { format: "lrc", cues: rawCues };
  }

  const isVtt = /^WEBVTT\b/i.test(clean);
  const blocks = clean.split(/\n{2,}/);
  const cues = [];
  for (const blk of blocks) {
    const bl = blk.split("\n").map((s) => s.trimEnd()).filter((s) => s.length > 0);
    if (bl.length === 0) continue;
    if (/^WEBVTT\b/i.test(bl[0]) || /^NOTE\b/i.test(bl[0]) || /^STYLE\b/i.test(bl[0])) continue;
    const arrowIdx = bl.findIndex((l) => l.includes("-->"));
    if (arrowIdx < 0) continue;
    const [leftRaw, rightRaw] = bl[arrowIdx].split("-->");
    const startMs = parseSubTimeMs(leftRaw);
    const endToken = (rightRaw || "").trim().split(/\s+/)[0];
    const endMs = parseSubTimeMs(endToken);
    if (startMs == null || endMs == null) continue;
    const text = bl.slice(arrowIdx + 1).join("\n").trim();
    if (!text) continue;
    cues.push({ startMs, endMs: Math.max(startMs + 50, endMs), text });
  }
  if (cues.length === 0) {
    throw new Error("找不到有效的字幕時間軸（請確認為標準 SRT、WebVTT 或 LRC 格式）。");
  }
  return { format: isVtt ? "vtt" : "srt", cues };
}

/** 將全部字幕時間軸平移指定毫秒數（支援正數延後／負數提前，自動下限夾至 00:00:00）。 */
export function shiftSubtitles(cues, offsetMs) {
  const delta = Math.round(Number(offsetMs) || 0);
  return cues.map((c) => {
    const dur = Math.max(50, c.endMs - c.startMs);
    const startMs = Math.max(0, c.startMs + delta);
    return { startMs, endMs: Math.max(startMs + 50, c.endMs + delta > startMs ? c.endMs + delta : startMs + dur), text: c.text };
  });
}

/** 序列化字幕陣列為 SRT / WebVTT / LRC / 純文字逐字稿。 */
export function formatSubtitles(cues, targetFormat = "srt") {
  const fmt = String(targetFormat || "srt").toLowerCase();
  if (fmt === "txt") {
    return cues.map((c) => c.text.replace(/<[^>]+>/g, "").trim()).filter(Boolean).join("\n");
  }
  if (fmt === "lrc") {
    return cues
      .map((c) => {
        const totalCs = Math.floor(Math.max(0, c.startMs) / 10);
        const cs = totalCs % 100;
        const totalSec = Math.floor(totalCs / 100);
        const ss = totalSec % 60;
        const mm = Math.floor(totalSec / 60);
        const singleLine = c.text.replace(/\s*\n\s*/g, " ");
        return `[${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}.${String(cs).padStart(2, "0")}]${singleLine}`;
      })
      .join("\n");
  }
  if (fmt === "vtt") {
    const body = cues
      .map((c) => `${formatSubTime(c.startMs, ".")} --> ${formatSubTime(c.endMs, ".")}\n${c.text}`)
      .join("\n\n");
    return `WEBVTT\n\n${body}\n`;
  }
  return (
    cues
      .map((c, i) => `${i + 1}\n${formatSubTime(c.startMs, ",")} --> ${formatSubTime(c.endMs, ",")}\n${c.text}`)
      .join("\n\n") + "\n"
  );
}

// === 純 JS 離線開發者瑞士刀（JWT 解碼／URL 解析／Cron 繁中解釋／Regex 安全測試） ===

const _B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

function _decodeBase64UrlToUtf8(b64url) {
  const clean = String(b64url || "")
    .trim()
    .replace(/-/g, "+")
    .replace(/_/g, "/");
  if (!clean || !/^[A-Za-z0-9+/=]+$/.test(clean)) {
    throw new Error("Base64URL 字串格式無效");
  }
  const padded = clean + "=".repeat((4 - (clean.length % 4)) % 4);
  const bytes = [];
  for (let i = 0; i < padded.length; i += 4) {
    const a = _B64_CHARS.indexOf(padded[i]);
    const b = _B64_CHARS.indexOf(padded[i + 1]);
    const c = padded[i + 2] === "=" ? -1 : _B64_CHARS.indexOf(padded[i + 2]);
    const d = padded[i + 3] === "=" ? -1 : _B64_CHARS.indexOf(padded[i + 3]);
    if (a < 0 || b < 0) throw new Error("Base64URL 解碼失敗");
    bytes.push((a << 2) | (b >> 4));
    if (c >= 0) bytes.push(((b & 15) << 4) | (c >> 2));
    if (d >= 0) bytes.push(((c & 3) << 6) | d);
  }
  // 純 JS UTF-8 解碼（支援繁體中文與 Emoji）
  let out = "";
  for (let i = 0; i < bytes.length; ) {
    const b0 = bytes[i++];
    if (b0 < 0x80) {
      out += String.fromCharCode(b0);
    } else if ((b0 & 0xe0) === 0xc0 && i < bytes.length) {
      const b1 = bytes[i++];
      out += String.fromCharCode(((b0 & 0x1f) << 6) | (b1 & 0x3f));
    } else if ((b0 & 0xf0) === 0xe0 && i + 1 < bytes.length) {
      const b1 = bytes[i++];
      const b2 = bytes[i++];
      out += String.fromCharCode(((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f));
    } else if ((b0 & 0xf8) === 0xf0 && i + 2 < bytes.length) {
      const b1 = bytes[i++];
      const b2 = bytes[i++];
      const b3 = bytes[i++];
      const cp = ((b0 & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f);
      out += String.fromCodePoint(cp);
    } else {
      out += "\uFFFD";
    }
  }
  return out;
}

/** 100% 本地解碼 JWT（僅檢視 Header / Payload 與過期狀態，絕不上傳、不驗簽）。 */
export function decodeJwtLocal(token, nowMs = Date.now()) {
  const raw = String(token || "").trim().replace(/^Bearer\s+/i, "");
  const parts = raw.split(".");
  if (parts.length !== 3) {
    throw new Error("JWT 必須由三段「Header.Payload.Signature」以句點分隔組成。");
  }
  let header;
  let payload;
  try {
    header = JSON.parse(_decodeBase64UrlToUtf8(parts[0]));
  } catch {
    throw new Error("無法解析 JWT Header（非有效 Base64URL JSON）。");
  }
  try {
    payload = JSON.parse(_decodeBase64UrlToUtf8(parts[1]));
  } catch {
    throw new Error("無法解析 JWT Payload（非有效 Base64URL JSON）。");
  }

  const nowSec = Math.floor(nowMs / 1000);
  const claims = {};
  for (const key of ["iat", "nbf", "exp"]) {
    if (typeof payload?.[key] === "number" && Number.isFinite(payload[key])) {
      claims[key] = new Date(payload[key] * 1000).toISOString();
    }
  }
  const hasExp = typeof payload?.exp === "number" && Number.isFinite(payload.exp);
  const expired = hasExp ? payload.exp < nowSec : null;
  const remainingSec = hasExp ? payload.exp - nowSec : null;

  return {
    header,
    payload,
    signatureLength: parts[2].length,
    claims,
    expired,
    remainingSec,
  };
}

/** 純 JS URL 與查詢參數解析器（免依賴 DOM 與瀏覽器 URL 物件）。 */
export function parseUrlQuery(rawInput) {
  const raw = String(rawInput || "").trim();
  if (!raw) throw new Error("請輸入網址或查詢字串（例如 https://example.com/api?a=1&b=中文）。");

  const decodePart = (s) => {
    const plusFixed = String(s).replace(/\+/g, " ");
    try {
      return decodeURIComponent(plusFixed);
    } catch {
      return plusFixed;
    }
  };

  let protocol = "";
  let host = "";
  let pathname = "";
  let queryStr = "";
  let hash = "";

  let work = raw;
  const hashIdx = work.indexOf("#");
  if (hashIdx >= 0) {
    hash = work.slice(hashIdx);
    work = work.slice(0, hashIdx);
  }
  const qIdx = work.indexOf("?");
  if (qIdx >= 0) {
    queryStr = work.slice(qIdx + 1);
    work = work.slice(0, qIdx);
  }

  if (!raw.startsWith("?")) {
    const schemeMatch = work.match(/^([a-zA-Z][a-zA-Z0-9+.-]*:)\/\/([^/]+)(\/.*)?$/);
    if (schemeMatch) {
      protocol = schemeMatch[1].toLowerCase();
      host = schemeMatch[2];
      pathname = schemeMatch[3] || "/";
    } else if (/^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?::\d+)?(\/.*)?$/.test(work)) {
      protocol = "https:";
      const slashIdx = work.indexOf("/");
      host = slashIdx >= 0 ? work.slice(0, slashIdx) : work;
      pathname = slashIdx >= 0 ? work.slice(slashIdx) : "/";
    } else if (work.includes("=") && !work.includes("/")) {
      queryStr = work;
    } else {
      throw new Error("網址格式無法解析，請確認是否包含合法主機名稱或查詢字串。");
    }
  }

  const params = [];
  if (queryStr) {
    for (const pair of queryStr.split("&")) {
      if (!pair) continue;
      const eq = pair.indexOf("=");
      if (eq < 0) {
        params.push({ key: decodePart(pair), value: "" });
      } else {
        params.push({ key: decodePart(pair.slice(0, eq)), value: decodePart(pair.slice(eq + 1)) });
      }
    }
  }
  return { protocol, host, pathname, hash, params };
}

const _CRON_DOW_NAMES = ["週日", "週一", "週二", "週三", "週四", "週五", "週六", "週日"];

function _describeCronField(field, unit, minVal, maxVal, names = null) {
  const f = field.trim();
  if (f === "*") return `每${unit}`;
  const stepMatch = f.match(/^\*\/(\d+)$/);
  if (stepMatch) {
    const step = Number(stepMatch[1]);
    if (step < 1 || step > maxVal) throw new Error(`無效的步進值：${f}`);
    return `每隔 ${step} ${unit}`;
  }
  const rangeMatch = f.match(/^(\d+)-(\d+)(?:\/(\d+))?$/);
  if (rangeMatch) {
    const a = Number(rangeMatch[1]);
    const b = Number(rangeMatch[2]);
    if (a < minVal || b > maxVal || a > b) throw new Error(`範圍超出上限：${f}`);
    const aTxt = names ? names[a] ?? a : `${a}`;
    const bTxt = names ? names[b] ?? b : `${b}`;
    const stepTxt = rangeMatch[3] ? `（每隔 ${rangeMatch[3]} ${unit}）` : "";
    return `${aTxt} 至 ${bTxt}${names ? "" : unit}${stepTxt}`;
  }
  if (/^\d+(,\d+)*$/.test(f)) {
    const nums = f.split(",").map(Number);
    for (const n of nums) {
      if (n < minVal || n > maxVal) throw new Error(`數值 ${n} 超出合理範圍 [${minVal}..${maxVal}]`);
    }
    const labels = nums.map((n) => (names ? names[n] ?? n : `${n}`));
    return names ? labels.join("、") : `第 ${labels.join("、")} ${unit}`;
  }
  throw new Error(`無法辨識 Cron 欄位「${f}」`);
}

/** 繁體中文解釋標準 5 欄 Cron 排程表達式（分 時 日 月 週）。 */
export function explainCronZh(expr) {
  const parts = String(expr || "").trim().split(/\s+/).filter(Boolean);
  if (parts.length !== 5) {
    throw new Error("請輸入標準 5 欄 Cron 表達式（分 時 日 月 週），例如：*/5 * * * * 或 0 9 * * 1-5。");
  }
  const [minF, hourF, domF, monF, dowF] = parts;
  const minTxt = _describeCronField(minF, "分", 0, 59);
  const hourTxt = _describeCronField(hourF, "點", 0, 23);
  const domTxt = _describeCronField(domF, "日", 1, 31);
  const monTxt = _describeCronField(monF, "月", 1, 12);
  const dowTxt = _describeCronField(dowF, "天", 0, 7, _CRON_DOW_NAMES);

  // 針對最常見寫法產出自然語句摘要
  let summary = "";
  if (minF === "*" && hourF === "*" && domF === "*" && monF === "*" && dowF === "*") {
    summary = "每分鐘執行一次";
  } else if (/^\*\/\d+$/.test(minF) && hourF === "*" && domF === "*" && monF === "*" && dowF === "*") {
    summary = `${minTxt}鐘執行一次`;
  } else if (/^\d+$/.test(minF) && /^\d+$/.test(hourF)) {
    const hh = hourF.padStart(2, "0");
    const mm = minF.padStart(2, "0");
    const dateScope =
      dowF !== "*"
        ? `每週 ${dowTxt}`
        : domF !== "*" && monF !== "*"
        ? `每年 ${monTxt} ${domTxt}`
        : domF !== "*"
        ? `每月 ${domTxt}`
        : "每日";
    summary = `${dateScope} ${hh}:${mm} 執行`;
  } else {
    summary = `於 ${monTxt}・${domTxt}（${dowTxt}）的 ${hourTxt} ${minTxt} 執行`;
  }

  return {
    summary,
    fields: { minute: minTxt, hour: hourTxt, dayOfMonth: domTxt, month: monTxt, dayOfWeek: dowTxt },
  };
}

/** 純本地正規表達式安全測試器（附長度與命中上限防呆）。 */
export function safeTestRegex(pattern, flags, text, maxMatches = 200) {
  const pat = String(pattern ?? "");
  if (!pat) throw new Error("請輸入正規表達式（Pattern）。");
  const cleanFlags = String(flags || "g").replace(/[^gimsuy]/g, "");
  const effFlags = cleanFlags.includes("g") ? cleanFlags : `${cleanFlags}g`;
  const src = String(text ?? "");
  if (src.length > 50000) {
    throw new Error("測試文字長度超過 50,000 字元上限，請縮減內容。");
  }
  let re;
  try {
    re = new RegExp(pat, effFlags);
  } catch (err) {
    throw new Error(`正規表達式語法錯誤：${err.message}`);
  }

  const matches = [];
  let m;
  let guard = 0;
  while ((m = re.exec(src)) !== null) {
    matches.push({
      match: m[0],
      index: m.index,
      groups: m.slice(1),
    });
    if (m[0].length === 0) re.lastIndex++;
    if (++guard >= maxMatches) break;
  }
  return { count: matches.length, truncated: guard >= maxMatches, matches };
}

// === 純 JS 防 XSS Markdown 轉換器與獨立列印 HTML 封裝（0% VPS，零 DOM，可測試） ===

function _escHtmlMd(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function _safeHref(rawUrl) {
  // rawUrl 可能已經過前段 _escHtmlMd 處理，先還原 &amp; 避免雙重跳脫 &amp;amp; 破壞查詢參數網址
  const u = String(rawUrl || "")
    .replace(/&amp;/g, "&")
    .trim();
  // 僅放行 http(s)://、mailto:、頁內 # 錨點與同站單斜線 /path（嚴格阻斷 //evil.com 協定相對跳轉與 javascript:/data:）
  if (/^(?:https?:\/\/|mailto:|#|\/(?!\/))/i.test(u)) return _escHtmlMd(u);
  return "#";
}

function _renderInlineMd(text) {
  // 先清除 NUL 字元避免與內部佔位符碰撞，再將行內程式碼抽離成佔位符，避免內容被粗斜體或連結誤解析
  const codeSpans = [];
  let s = String(text ?? "")
    .replace(/\u0000/g, "")
    .replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeSpans.push(`<code>${_escHtmlMd(code)}</code>`) - 1;
      return `\u0000CODE${idx}\u0000`;
    });
  s = _escHtmlMd(s);
  // 連結 [label](url)（支援單層括號網址，僅放行 http/https/mailto/# 協定，嚴格阻斷 javascript: / data: XSS）
  s = s.replace(/\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)/g, (_, label, url) => {
    return `<a href="${_safeHref(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSpans[Number(i)] || "");
  return s;
}

/** 將 Markdown 純文字轉為安全消毒後的 HTML 片段（嚴格跳脫所有原始 HTML 標籤與危險連結）。 */
export function renderMarkdownSafeHtml(mdText) {
  const src = String(mdText ?? "").replace(/^\uFEFF/, "").replace(/\r\n/g, "\n");
  if (!src.trim()) return "";
  const lines = src.split("\n");
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // 圍欄程式碼區塊 ```
    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim().replace(/[^a-zA-Z0-9_+-]/g, "");
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const cls = lang ? ` class="lang-${lang}"` : "";
      out.push(`<pre><code${cls}>${_escHtmlMd(codeLines.join("\n"))}</code></pre>`);
      continue;
    }

    // 分隔線
    if (/^(?:---+|\*\*\*+|___+)$/.test(trimmed)) {
      out.push("<hr />");
      i++;
      continue;
    }

    // 標題 # - ####
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      const lvl = hMatch[1].length;
      out.push(`<h${lvl}>${_renderInlineMd(hMatch[2])}</h${lvl}>`);
      i++;
      continue;
    }

    // 引用 >
    if (trimmed.startsWith(">")) {
      const qLines = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      out.push(`<blockquote>${qLines.map(_renderInlineMd).join("<br />")}</blockquote>`);
      continue;
    }

    // 表格 | a | b |
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      const parseRow = (rowStr) =>
        rowStr
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => _renderInlineMd(c.trim()));
      const headers = parseRow(lines[i]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        bodyRows.push(parseRow(lines[i]));
        i++;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${bodyRows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody>`;
      out.push(`<table>${thead}${tbody}</table>`);
      continue;
    }

    // 無序清單 - / *
    if (/^[-*+]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        items.push(`<li>${_renderInlineMd(lines[i].trim().replace(/^[-*+]\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // 有序清單 1.
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${_renderInlineMd(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // 一般段落
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith("```") &&
      !lines[i].trim().startsWith("#") &&
      !lines[i].trim().startsWith(">") &&
      !/^(?:---+|\*\*\*+|___+)$/.test(lines[i].trim()) &&
      !/^[-*+]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim())
    ) {
      pLines.push(lines[i].trim());
      i++;
    }
    out.push(`<p>${pLines.map(_renderInlineMd).join("<br />")}</p>`);
  }

  return out.join("\n");
}

/** 封裝成可離線開啟且具備列印排版 CSS 的獨立繁中 HTML 檔案。 */
export function buildStandaloneMarkdownHtml(mdText, title = "文件匯出") {
  const body = renderMarkdownSafeHtml(mdText);
  const safeTitle = _escHtmlMd(title);
  return `<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;" />
<title>${safeTitle}</title>
<style>
  body { font-family: "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", system-ui, sans-serif; color: #0f172a; background: #fff; line-height: 1.75; max-width: 820px; margin: 32px auto; padding: 0 22px; }
  h1, h2, h3, h4 { color: #0f172a; line-height: 1.35; margin-top: 1.4em; }
  h1 { border-bottom: 2px solid #2563eb; padding-bottom: 6px; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; background: #f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 0.9em; }
  pre { background: #0f172a; color: #f8fafc; padding: 14px 16px; border-radius: 8px; overflow-x: auto; }
  pre code { background: transparent; color: inherit; padding: 0; }
  blockquote { border-left: 4px solid #2563eb; background: #f8fafc; margin: 12px 0; padding: 10px 14px; color: #334155; }
  table { border-collapse: collapse; width: 100%; margin: 14px 0; }
  th, td { border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }
  th { background: #eff6ff; font-weight: 600; }
  hr { border: none; border-top: 1px solid #cbd5e1; margin: 20px 0; }
  a { color: #1d4ed8; }
  @media print { body { margin: 0; max-width: none; } }
</style>
</head>
<body>
${body}
</body>
</html>`;
}

/** 產出 Favicon 全套 ZIP 所需的 site.webmanifest 與 HTML <head> 引用片段。 */
export function buildFaviconKitMeta(appName = "My Web App", themeColor = "#1D4ED8") {
  const safeName = String(appName || "My Web App").trim().slice(0, 60);
  const safeColor = /^#[0-9a-fA-F]{6}$/.test(String(themeColor || "")) ? themeColor : "#1D4ED8";
  const manifestJson = JSON.stringify(
    {
      name: safeName,
      short_name: safeName,
      icons: [
        { src: "/android-chrome-192x192.png", sizes: "192x192", type: "image/png" },
        { src: "/android-chrome-512x512.png", sizes: "512x512", type: "image/png" },
      ],
      theme_color: safeColor,
      background_color: "#ffffff",
      display: "standalone",
    },
    null,
    2
  );
  const headHtml = [
    `<link rel="icon" href="/favicon.ico" sizes="any" />`,
    `<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png" />`,
    `<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png" />`,
    `<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png" />`,
    `<link rel="manifest" href="/site.webmanifest" />`,
    `<meta name="theme-color" content="${safeColor}" />`,
  ].join("\n");
  return { manifestJson, headHtml };
}

// === 純 JS 零上傳文字／日誌個資與 API Key 一鍵脫敏器（0% VPS CPU，零 DOM，可測試） ===
export function redactSensitiveText(rawText, opts = {}) {
  let out = String(rawText ?? "");
  const counts = { secrets: 0, email: 0, phone: 0, twId: 0, card: 0, ip: 0, custom: 0 };

  const applyRule = (re, tag, key) => {
    out = out.replace(re, () => {
      counts[key]++;
      return tag;
    });
  };

  if (opts.secrets !== false) {
    // 常見雲端與 AI 金鑰前綴（OpenAI sk-/sk-proj-、Google AIza、GitHub ghp_/gho_、AWS AKIA、Bearer Token）
    applyRule(/\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b/g, "[API_KEY_REDACTED]", "secrets");
    out = out.replace(/(Bearer\s+)[A-Za-z0-9._-]{16,}/gi, (_, pfx) => {
      counts.secrets++;
      return `${pfx}[TOKEN_REDACTED]`;
    });
  }

  if (opts.email !== false) {
    applyRule(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[EMAIL_REDACTED]", "email");
  }

  if (opts.phone !== false) {
    // 臺灣手機 09xx-xxx-xxx 與帶區碼市話 02-xxxx-xxxx
    applyRule(/\b09\d{2}[-\s]?\d{3}[-\s]?\d{3}\b/g, "[PHONE_REDACTED]", "phone");
    applyRule(/\b0[2-8][-\s]?\d{3,4}[-\s]?\d{4}\b/g, "[PHONE_REDACTED]", "phone");
  }

  if (opts.twId !== false) {
    applyRule(/\b[A-Z][1289]\d{8}\b/g, "[TW_ID_REDACTED]", "twId");
  }

  if (opts.card !== false) {
    applyRule(/\b(?:\d{4}[-\s]?){3}\d{4}\b/g, "[CARD_REDACTED]", "card");
  }

  if (opts.ip) {
    applyRule(/\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b/g, "[IP_REDACTED]", "ip");
  }

  const customRaw = String(opts.customTerms || "");
  if (customRaw.trim()) {
    const terms = customRaw
      .split(/[,，\n\r;；]+/)
      .map((t) => t.trim())
      .filter((t) => t.length >= 2)
      .slice(0, 30);
    for (const term of terms) {
      const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const re = new RegExp(escaped, "gi");
      out = out.replace(re, () => {
        counts.custom++;
        return "[REDACTED]";
      });
    }
  }

  const totalRedacted = Object.values(counts).reduce((a, b) => a + b, 0);
  return { output: out, totalRedacted, counts };
}

// === 純 JS PDF 複製斷行修復、全半形轉換、行去重排序與 Data-URI 解析（0% VPS CPU） ===

const _CJK_CHAR_RE = /[\u3000-\u303F\u3400-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/;

/** 智慧合併從 PDF 複製出來的異常硬斷行：保留空行段落與清單開頭，中文字間無縫接合、英文字間自動補空白並癒合連字號。 */
export function smartJoinPdfLineBreaks(rawText) {
  const clean = String(rawText ?? "").replace(/^\uFEFF/, "").replace(/\r\n/g, "\n");
  const lines = clean.split("\n");
  const outParas = [];
  let buf = "";

  const flush = () => {
    if (buf) {
      outParas.push(buf.trim());
      buf = "";
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      flush();
      continue;
    }
    // 清單項目或標題編號（1. / (a) / • / - ）另起新行不與上段合併
    if (/^(?:[•·▪▸\-*+]|\(?\d+[.)]|\([a-zA-Z]\)|第[一二三四五六七八九十\d]+[章節條項])\s*/.test(line) && buf) {
      flush();
    }
    if (!buf) {
      buf = line;
    } else if (/[a-zA-Z]-$/.test(buf) && /^[a-zA-Z]/.test(line)) {
      // 英文跨行連字號（e.g. "coun-" + "terexample" → "counterexample"）
      buf = buf.slice(0, -1) + line;
    } else {
      const prevChar = buf[buf.length - 1];
      const nextChar = line[0];
      if (_CJK_CHAR_RE.test(prevChar) && _CJK_CHAR_RE.test(nextChar)) {
        buf += line;
      } else {
        buf += " " + line;
      }
    }
  }
  flush();
  return outParas.join("\n\n");
}

/** 英數全形 ↔ 半形轉換（toHalf：全形英數與全形空白轉半形；toFull：半形英數轉全形）。 */
export function convertFullHalfWidth(text, mode = "toHalf") {
  const s = String(text ?? "");
  if (mode === "toFull") {
    return s.replace(/[!-~]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) + 0xfee0));
  }
  return s
    .replace(/\u3000/g, " ")
    .replace(/[\uFF01-\uFF5E]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xfee0));
}

/** 逐行去除前後空白、去除空行、去重複行與排序。 */
export function cleanAndSortLines(text, opts = {}) {
  let lines = String(text ?? "").replace(/\r\n/g, "\n").split("\n");
  if (opts.trim !== false) lines = lines.map((l) => l.trim());
  if (opts.dropEmpty !== false) lines = lines.filter((l) => l.length > 0);
  const beforeCount = lines.length;
  if (opts.dedupe) {
    const seen = new Set();
    lines = lines.filter((l) => {
      const k = opts.caseInsensitive ? l.toLowerCase() : l;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });
  }
  if (opts.sort === "asc") lines = [...lines].sort((a, b) => a.localeCompare(b, "zh-Hant"));
  else if (opts.sort === "desc") lines = [...lines].sort((a, b) => b.localeCompare(a, "zh-Hant"));
  else if (opts.sort === "reverse") lines = [...lines].reverse();

  return {
    output: lines.join("\n"),
    beforeCount,
    afterCount: lines.length,
    removedCount: Math.max(0, beforeCount - lines.length),
  };
}

const _MIME_TO_EXT = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
  "image/svg+xml": "svg",
  "image/x-icon": "ico",
  "image/bmp": "bmp",
  "application/pdf": "pdf",
  "audio/wav": "wav",
  "audio/mpeg": "mp3",
  "text/plain": "txt",
  "application/json": "json",
};

/** 解析 data:<mime>;base64,<payload> 字串並回傳型別、建議副檔名與精確位元組長度估算。 */
export function parseDataUriMeta(rawUri) {
  const s = String(rawUri || "").trim();
  const m = s.match(/^data:([^;,]+)?(?:;charset=[^;,]+)?(;base64)?,([\s\S]*)$/i);
  if (!m) throw new Error("不是有效的 Data-URI 格式（應以 data:<mime>;base64,... 開頭）。");
  const mime = (m[1] || "application/octet-stream").toLowerCase().trim();
  const isBase64 = Boolean(m[2]);
  const payload = m[3].replace(/\s+/g, "");
  const pad = payload.endsWith("==") ? 2 : payload.endsWith("=") ? 1 : 0;
  const byteEstimate = isBase64 ? Math.max(0, Math.floor((payload.length * 3) / 4) - pad) : payload.length;
  const ext = _MIME_TO_EXT[mime] || "bin";
  return { mime, isBase64, payload, byteEstimate, ext };
}

// === 純 JS 影音碼率／儲存容量／印刷 DPI 精準換算引擎（0% VPS CPU，零 DOM，可測試） ===

/** 依影片秒數與目標 MB 計算建議視訊碼率（預留 7% 封裝開銷）與建議解析度。 */
export function computeVideoBitrateBudget(durationSec, targetMb, audioKbps = 96) {
  const dur = Math.max(1, Number(durationSec) || 60);
  const mb = Math.max(0.5, Number(targetMb) || 10);
  const aud = Math.max(0, Math.min(320, Number(audioKbps) || 0));
  const totalKbps = Math.floor((mb * 1024 * 1024 * 8 * 0.93) / (dur * 1000));
  const videoKbps = Math.max(80, totalKbps - aud);
  const recommendedRes =
    videoKbps >= 2200 ? "1080p" : videoKbps >= 900 ? "720p" : videoKbps >= 380 ? "480p" : "360p";
  return {
    durationSec: dur,
    targetMb: mb,
    totalKbps,
    audioKbps: aud,
    videoKbps,
    recommendedRes,
  };
}

/** 計算像素尺寸於指定 DPI 下的實體印刷尺寸（mm / cm / inch）與總百萬像素。 */
export function computePrintSize(pxW, pxH, dpi = 300) {
  const w = Math.max(1, Math.round(Number(pxW) || 1920));
  const h = Math.max(1, Math.round(Number(pxH) || 1080));
  const d = Math.max(72, Math.min(1200, Number(dpi) || 300));
  const inchW = Number((w / d).toFixed(2));
  const inchH = Number((h / d).toFixed(2));
  const mmW = Number((inchW * 25.4).toFixed(1));
  const mmH = Number((inchH * 25.4).toFixed(1));
  const megapixels = Number(((w * h) / 1_000_000).toFixed(2));
  return { pxW: w, pxH: h, dpi: d, inchW, inchH, mmW, mmH, megapixels };
}

/** 二進位（KiB/MiB/GiB）與十進位（KB/MB/GB）儲存容量與常見頻寬傳輸時間換算。 */
export function convertStorageBytes(bytes) {
  const b = Math.max(0, Number(bytes) || 0);
  const bits = b * 8;
  return {
    bytes: b,
    kb: Number((b / 1000).toFixed(2)),
    mb: Number((b / 1e6).toFixed(3)),
    gb: Number((b / 1e9).toFixed(4)),
    kib: Number((b / 1024).toFixed(2)),
    mib: Number((b / 1048576).toFixed(3)),
    gib: Number((b / 1073741824).toFixed(4)),
    secAt10Mbps: Number((bits / 10e6).toFixed(1)),
    secAt100Mbps: Number((bits / 100e6).toFixed(2)),
    secAt1Gbps: Number((bits / 1e9).toFixed(3)),
  };
}

/** 全站 ⌘K / Ctrl+K 指令面板純函式多關鍵字評分搜尋（零 DOM、支援中英文混合查詢）。 */
export function searchCommandItems(items, query, limit = 16) {
  const list = Array.isArray(items) ? items : [];
  const cap = Math.max(1, Math.min(60, Number(limit) || 16));
  const raw = String(query || "").trim().toLowerCase();
  if (!raw) {
    return list.slice(0, cap);
  }
  const tokens = raw.split(/\s+/).filter(Boolean);
  const scored = [];
  for (let i = 0; i < list.length; i++) {
    const it = list[i];
    const title = String(it.title || "").toLowerCase();
    const desc = String(it.desc || "").toLowerCase();
    const kw = String(it.kw || "").toLowerCase();
    const cat = String(it.cat || "").toLowerCase();
    const hay = `${title} ${desc} ${kw} ${cat}`;
    let ok = true;
    let score = 0;
    for (const tok of tokens) {
      if (!hay.includes(tok)) {
        ok = false;
        break;
      }
      if (title === tok) score += 120;
      else if (title.startsWith(tok)) score += 60;
      else if (title.includes(tok)) score += 35;
      else if (kw.includes(tok)) score += 18;
      else score += 10;
    }
    if (ok) scored.push({ item: it, score, idx: i });
  }
  scored.sort((a, b) => b.score - a.score || a.idx - b.idx);
  return scored.slice(0, cap).map((s) => s.item);
}

// === 純 JS 離線 .env / JSON / Docker YAML / Query 設定檔互轉（0% VPS CPU，絕不上傳密鑰） ===
export function parseEnvText(rawText) {
  const out = {};
  const lines = String(rawText || "").replace(/\r\n?/g, "\n").split("\n");
  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const clean = trimmed.startsWith("export ") ? trimmed.slice(7).trim() : trimmed;
    const eqIdx = clean.indexOf("=");
    if (eqIdx <= 0) continue;
    const key = clean.slice(0, eqIdx).trim();
    if (!key) continue;
    let val = clean.slice(eqIdx + 1).trim();
    if (val.length >= 2 && val.startsWith('"') && val.endsWith('"')) {
      val = val
        .slice(1, -1)
        .replace(/\\n/g, "\n")
        .replace(/\\r/g, "\r")
        .replace(/\\t/g, "\t")
        .replace(/\\"/g, '"')
        .replace(/\\\\/g, "\\");
    } else if (val.length >= 2 && val.startsWith("'") && val.endsWith("'")) {
      val = val.slice(1, -1);
    } else {
      const commentIdx = val.search(/\s+#/);
      if (commentIdx >= 0) val = val.slice(0, commentIdx).trim();
    }
    out[key] = val;
  }
  return out;
}

export function objectToEnvText(obj, { sortKeys = false } = {}) {
  const keys = Object.keys(obj || {});
  if (sortKeys) keys.sort();
  return keys
    .map((k) => {
      const v = obj[k] == null ? "" : typeof obj[k] === "object" ? JSON.stringify(obj[k]) : String(obj[k]);
      const needsQuote = /[\s#"'\n\r]/.test(v) || v === "";
      if (!needsQuote) return `${k}=${v}`;
      const escaped = v
        .replace(/\\/g, "\\\\")
        .replace(/"/g, '\\"')
        .replace(/\n/g, "\\n")
        .replace(/\r/g, "\\r");
      return `${k}="${escaped}"`;
    })
    .join("\n");
}

export function objectToYamlEnvText(obj, { sortKeys = false } = {}) {
  const keys = Object.keys(obj || {});
  if (sortKeys) keys.sort();
  const lines = ["environment:"];
  for (const k of keys) {
    const v = obj[k] == null ? "" : typeof obj[k] === "object" ? JSON.stringify(obj[k]) : String(obj[k]);
    const escaped = v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n");
    lines.push(`  - ${k}="${escaped}"`);
  }
  return lines.join("\n");
}

export function convertConfigFormat(rawText, fromFmt, toFmt, opts = {}) {
  const src = String(rawText || "").trim();
  if (!src) throw new Error("請先貼上要轉換的設定檔內容。");
  let obj = {};
  if (fromFmt === "env") {
    obj = parseEnvText(src);
  } else if (fromFmt === "json") {
    const parsed = JSON.parse(src);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("JSON 來源必須為鍵值物件（例如 {\"PORT\": \"8000\"}）。");
    }
    obj = parsed;
  } else if (fromFmt === "yaml-env") {
    const normalized = src
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((ln) => ln.replace(/^\s*-\s+/, "").trim())
      .filter((ln) => ln && !ln.startsWith("#") && ln !== "environment:")
      .map((ln) => {
        if (ln.includes("=")) return ln;
        const col = ln.indexOf(":");
        if (col > 0) return `${ln.slice(0, col).trim()}=${ln.slice(col + 1).trim()}`;
        return ln;
      })
      .join("\n");
    obj = parseEnvText(normalized);
  } else if (fromFmt === "query") {
    const q = src.replace(/^\?/, "");
    for (const part of q.split("&")) {
      if (!part) continue;
      const idx = part.indexOf("=");
      const k = decodeURIComponent((idx >= 0 ? part.slice(0, idx) : part).replace(/\+/g, " "));
      const v = idx >= 0 ? decodeURIComponent(part.slice(idx + 1).replace(/\+/g, " ")) : "";
      if (k) obj[k] = v;
    }
  } else {
    throw new Error(`不支援的來源格式：${fromFmt}`);
  }

  const keys = Object.keys(obj);
  if (keys.length === 0) throw new Error("未偵測到任何有效的 KEY=VALUE 設定項目。");
  const ordered = {};
  const finalKeys = opts.sortKeys ? [...keys].sort() : keys;
  for (const k of finalKeys) ordered[k] = obj[k];

  let output = "";
  if (toFmt === "env") {
    output = objectToEnvText(ordered);
  } else if (toFmt === "json") {
    output = JSON.stringify(ordered, null, 2);
  } else if (toFmt === "yaml-env") {
    output = objectToYamlEnvText(ordered);
  } else if (toFmt === "query") {
    output = finalKeys
      .map((k) => `${encodeURIComponent(k)}=${encodeURIComponent(ordered[k] == null ? "" : String(ordered[k]))}`)
      .join("&");
  } else {
    throw new Error(`不支援的目標格式：${toFmt}`);
  }
  return { output, count: finalKeys.length };
}

/** 偵測主工作台不需上傳 VPS 的本地專屬格式（ZIP / Markdown / .lbxenc / 字幕 / 設定檔 / TSV / SQL / XML / CSS / LOG），智慧導流至零算力百寶箱並可自動預填文字。 */
const LOCAL_DROP_ROUTES = {
  zip: {
    tool: "zip-lab",
    fileInputId: "tb-zr-input",
    note: "ZIP 免上傳至伺服器！已開啟本地「ZIP 檢視與打包」並自動載入內容",
  },
  md: {
    tool: "md-viewer",
    fillId: "tb-md-input",
    note: "Markdown 免上傳！已為你開啟本地「Markdown 預覽匯出」並自動載入內容",
  },
  markdown: {
    tool: "md-viewer",
    fillId: "tb-md-input",
    note: "Markdown 免上傳！已為你開啟本地「Markdown 預覽匯出」並自動載入內容",
  },
  lbxenc: {
    tool: "file-vault",
    fileInputId: "tb-vault-input",
    note: "偵測到輕匣加密檔 (.lbxenc)！已開啟本地「AES 檔案加密保險箱」並自動載入待解密",
  },
  srt: {
    tool: "subtitle",
    fillId: "tb-sub-text",
    note: "字幕檔免上傳！已開啟本地「字幕轉檔與調軸」並自動載入內容",
  },
  vtt: {
    tool: "subtitle",
    fillId: "tb-sub-text",
    note: "字幕檔免上傳！已開啟本地「字幕轉檔與調軸」並自動載入內容",
  },
  lrc: {
    tool: "subtitle",
    fillId: "tb-sub-text",
    note: "歌詞字幕免上傳！已開啟本地「字幕轉檔與調軸」並自動載入內容",
  },
  json: {
    tool: "config-conv",
    fillId: "tb-cfg-in",
    presetSelectId: "tb-cfg-from",
    presetSelectVal: "json",
    note: "JSON 免上傳！已開啟本地「ENV / JSON / YAML 互轉」並自動載入內容",
  },
  env: {
    tool: "config-conv",
    fillId: "tb-cfg-in",
    presetSelectId: "tb-cfg-from",
    presetSelectVal: "env",
    note: "機密設定檔絕不離機！已開啟本地「ENV / JSON / YAML 互轉」並自動載入內容",
  },
  yaml: {
    tool: "config-conv",
    fillId: "tb-cfg-in",
    presetSelectId: "tb-cfg-from",
    presetSelectVal: "yaml-env",
    note: "設定檔免上傳！已開啟本地「ENV / JSON / YAML 互轉」並自動載入內容",
  },
  yml: {
    tool: "config-conv",
    fillId: "tb-cfg-in",
    presetSelectId: "tb-cfg-from",
    presetSelectVal: "yaml-env",
    note: "設定檔免上傳！已開啟本地「ENV / JSON / YAML 互轉」並自動載入內容",
  },
  tsv: {
    tool: "csv-pivot",
    fillId: "tb-piv-in",
    note: "Excel TSV 免上傳！已開啟本地「CSV／Excel 樞紐分組彙總」並自動載入資料",
  },
  sql: {
    tool: "code-fmt",
    fillId: "tb-cf-in",
    presetSelectId: "tb-cf-lang",
    presetSelectVal: "sql",
    note: "SQL 查詢檔免上傳！已開啟本地「SQL / XML / CSS 格式化」並自動載入內容",
  },
  xml: {
    tool: "code-fmt",
    fillId: "tb-cf-in",
    presetSelectId: "tb-cf-lang",
    presetSelectVal: "xml",
    note: "XML 檔免上傳！已開啟本地「SQL / XML / CSS 格式化」並自動載入內容",
  },
  css: {
    tool: "code-fmt",
    fillId: "tb-cf-in",
    presetSelectId: "tb-cf-lang",
    presetSelectVal: "css",
    note: "CSS 樣式表免上傳！已開啟本地「SQL / XML / CSS 格式化」並自動載入內容",
  },
  log: {
    tool: "pii-mask",
    fillId: "tb-pii-in",
    note: "系統日誌免上傳！已開啟本地「文字個資脫敏器」並自動載入內容",
  },
  ics: {
    tool: "card-ics",
    note: "行事曆檔免上傳！已開啟本地「電子名片 VCF・行事曆 ICS」零算力工具",
  },
  vcf: {
    tool: "card-ics",
    note: "名片檔免上傳！已開啟本地「電子名片 VCF・行事曆 ICS」零算力工具",
  },
};

export function resolveLocalDropRoute(ext) {
  const clean = String(ext || "").trim().toLowerCase().replace(/^\./, "");
  return LOCAL_DROP_ROUTES[clean] || null;
}

/** 彙總待處理佇列中「瀏覽器零 VPS 本地處理」與「伺服器佇列」分流統計，供送出前即時呈現透明省流效益。 */
export function summarizeStagingSplit(items = []) {
  let localCount = 0;
  let serverCount = 0;
  let localBytes = 0;
  let serverBytes = 0;
  for (const it of Array.isArray(items) ? items : []) {
    const sz = Math.max(0, Number(it?.size) || 0);
    if (it?.isLocal) {
      localCount += 1;
      localBytes += sz;
    } else {
      serverCount += 1;
      serverBytes += sz;
    }
  }
  const total = localCount + serverCount;
  const allLocal = total > 0 && serverCount === 0;
  let text = "";
  let startLabel = `開始處理（${total} 個檔案）`;
  if (total === 0) {
    text = "";
  } else if (allLocal) {
    text = `⚡ 全數 ${localCount} 檔本機零上傳（0% VPS・不扣額度）`;
    startLabel = `⚡ 本機零上傳處理（${localCount} 個檔案）`;
  } else if (localCount > 0) {
    text = `⚡ ${localCount} 檔本機零上傳 ＋ ☁️ ${serverCount} 檔走伺服器佇列`;
    startLabel = `開始處理（${localCount} 本地＋${serverCount} 雲端）`;
  } else {
    text = `☁️ ${serverCount} 檔將由伺服器單工佇列處理`;
  }
  return { localCount, serverCount, total, localBytes, serverBytes, allLocal, text, startLabel };
}

/** 依檔案分類回傳一鍵實戰情境快捷預設（全於瀏覽器端套用參數，零 VPS 負擔）。 */
const SCENARIO_PRESETS = {
  image: [
    { id: "img-id-200kb", label: "證件 ≤200KB" },
    { id: "img-web-webp", label: "網頁 WebP" },
    { id: "img-doc-scan", label: "文件白底掃描" },
    { id: "img-to-pdf", label: "轉單頁 PDF" },
  ],
  video: [
    { id: "vid-line-10mb", label: "LINE/Discord ≤10MB" },
    { id: "vid-local-webm", label: "本機 0% VPS 壓 WebM" },
    { id: "vid-reels-916", label: "9:16 社群直片" },
    { id: "vid-mp3-audio", label: "純抽 MP3" },
    { id: "vid-gif-clip", label: "轉動圖 GIF" },
    { id: "vid-storyboard-jpg", label: "本機 3×3 分鏡圖" },
  ],
  audio: [
    { id: "aud-voice-tiny", label: "會議語音極小" },
    { id: "aud-podcast-mp3", label: "標準響度 MP3" },
    { id: "aud-wav-local", label: "免上傳轉 WAV" },
  ],
  document_pdf: [
    { id: "doc-pdf-small", label: "Email 極致瘦身" },
    { id: "doc-pdf-word", label: "轉可編輯 Word" },
    { id: "doc-pdf-txt", label: "抽純文字 TXT" },
  ],
  document_office: [
    { id: "doc-office-compress", label: "本機瘦身 (0% VPS)" },
    { id: "doc-office-pdf", label: "轉正式 PDF" },
    { id: "doc-office-txt", label: "本機抽純文字 (0% VPS)" },
  ],
  document_text: [
    { id: "doc-text-docx", label: "本機轉 Word (0% VPS)" },
    { id: "doc-text-pdf", label: "排版轉 PDF" },
    { id: "doc-text-minify", label: "本機精簡瘦身 (0% VPS)" },
  ],
};

export function getQuickScenarioPresets(category, normExt = "") {
  if (category === "document") {
    const ext = String(normExt || "").toLowerCase();
    if (ext === "pdf") return SCENARIO_PRESETS.document_pdf;
    if (ext === "docx" || ext === "pptx") return SCENARIO_PRESETS.document_office;
    if (ext === "txt" || ext === "csv" || ext === "html") return SCENARIO_PRESETS.document_text;
    return [];
  }
  return SCENARIO_PRESETS[category] || [];
}

export function applyQuickScenarioPreset(item, presetId) {
  if (!item || typeof item !== "object") return null;
  switch (presetId) {
    case "img-id-200kb":
      item.action = "convert";
      item.target = "jpg";
      item.preset = "balanced";
      item.targetKb = 200;
      item.maxDim = 1600;
      item.stripExif = true;
      item.docEnhance = false;
      item.autoTrim = false;
      return "證件上傳 ≤200KB";
    case "img-web-webp":
      item.action = "convert";
      item.target = "webp";
      item.preset = "balanced";
      item.maxDim = 1920;
      item.targetKb = 0;
      item.stripExif = true;
      return "網頁極速 WebP";
    case "img-doc-scan":
      item.action = "convert";
      item.target = "jpg";
      item.preset = "high";
      item.docEnhance = true;
      item.autoTrim = true;
      item.stripExif = true;
      item.targetKb = 0;
      return "文件白底掃描";
    case "img-to-pdf":
      item.action = "convert";
      item.target = "pdf";
      item.preset = "high";
      item.stripExif = true;
      item.targetKb = 0;
      return "轉單頁 PDF";
    case "vid-line-10mb":
      item.action = item.normExt === "mp4" ? "compress" : "convert";
      item.target = "mp4";
      item.preset = "balanced";
      item.targetSizeMb = 10;
      item.maxHeight = 720;
      item.videoAspect = "";
      item.localVideoWebm = false;
      return "LINE / Discord ≤10MB";
    case "vid-local-webm":
      item.action = "convert";
      item.target = "webm";
      item.preset = "balanced";
      item.maxHeight = 480;
      item.targetSizeMb = 8;
      item.muteVideo = false;
      item.localVideoWebm = true;
      return "瀏覽器 0% VPS 壓縮 WebM（≤8MB）";
    case "vid-reels-916":
      item.action = "convert";
      item.target = "mp4";
      item.preset = "balanced";
      item.videoAspect = "9:16";
      item.maxHeight = 1080;
      item.targetSizeMb = 0;
      item.localVideoWebm = false;
      return "9:16 社群直片";
    case "vid-mp3-audio":
      item.action = "convert";
      item.target = "mp3";
      item.preset = "balanced";
      item.targetSizeMb = 0;
      item.localVideoWebm = false;
      return "純抽 MP3 音軌";
    case "vid-gif-clip":
      item.action = "convert";
      item.target = "gif";
      item.preset = "small";
      item.maxHeight = 480;
      item.targetSizeMb = 0;
      item.localVideoWebm = false;
      return "轉動圖 GIF";
    case "vid-storyboard-jpg":
      item.action = "convert";
      item.target = "jpg";
      item.preset = "balanced";
      item.targetSizeMb = 0;
      item.localVideoWebm = false;
      return "本機 3×3 分鏡縮圖海報";
    case "aud-voice-tiny":
      item.action = "convert";
      item.target = "m4a";
      item.preset = "voice";
      item.audioNormalize = true;
      return "會議語音極小檔";
    case "aud-podcast-mp3":
      item.action = "convert";
      item.target = "mp3";
      item.preset = "balanced";
      item.audioNormalize = true;
      return "標準響度 MP3";
    case "aud-wav-local":
      item.action = "convert";
      item.target = "wav";
      item.preset = "balanced";
      item.audioNormalize = true;
      item.audioSpeed = 1;
      item.audioFade = 0;
      item.audioGainDb = 0;
      item.trimStart = "";
      item.trimEnd = "";
      return "瀏覽器免上傳轉 WAV";
    case "doc-pdf-small":
      item.action = "compress";
      item.target = "pdf";
      item.preset = "small";
      return "Email 極致瘦身";
    case "doc-pdf-word":
      item.action = "convert";
      item.target = "docx";
      item.preset = "balanced";
      item.pdfMode = "auto";
      return "轉可編輯 Word";
    case "doc-pdf-txt":
      item.action = "convert";
      item.target = "txt";
      item.preset = "balanced";
      return "抽純文字 TXT";
    case "doc-office-compress":
      item.action = "compress";
      item.target = item.normExt || "docx";
      item.preset = "balanced";
      return "瀏覽器本機 Office 媒體瘦身";
    case "doc-office-pdf":
      item.action = "convert";
      item.target = "pdf";
      item.preset = "high";
      return "轉正式 PDF";
    case "doc-office-txt":
      item.action = "convert";
      item.target = "txt";
      item.preset = "balanced";
      return "瀏覽器本機抽純文字";
    case "doc-text-docx":
      item.action = "convert";
      item.target = "docx";
      item.preset = "balanced";
      return "瀏覽器本機轉 Word (.DOCX)";
    case "doc-text-pdf":
      item.action = "convert";
      item.target = "pdf";
      item.preset = "high";
      return "排版轉 PDF";
    case "doc-text-minify":
      item.action = "compress";
      item.target = item.normExt || "txt";
      item.preset = "balanced";
      return "瀏覽器本機精簡瘦身";
    default:
      return null;
  }
}

// === 工具 #35：離線標準條碼產生器（Code 128-B & EAN-13，100% ISO 規範、零外部相依） ===
const CODE128_PATTERNS = [
  "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
  "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
  "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
  "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
  "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
  "231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
  "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
  "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
  "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
  "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
  "114131", "311141", "411131", "211412", "211214", "211232", "2331112",
];

function _widthsToBits(pattern) {
  let bits = "";
  for (let i = 0; i < pattern.length; i++) {
    const w = Number(pattern[i]);
    bits += (i % 2 === 0 ? "1" : "0").repeat(w);
  }
  return bits;
}

export function encodeCode128B(rawText) {
  const text = String(rawText ?? "");
  if (!text) throw new Error("請輸入要產生 Code 128 條碼的文字或編號。");
  if (text.length > 80) throw new Error("Code 128 單筆內容請不超過 80 字元以確保可掃描。");
  const values = [];
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    if (code < 32 || code > 126) {
      throw new Error(`Code 128-B 僅支援標準英數字與可見 ASCII 符號（不支援字元「${text[i]}」）。`);
    }
    values.push(code - 32);
  }
  const startCode = 104; // Start Code B
  let sum = startCode;
  for (let i = 0; i < values.length; i++) sum += values[i] * (i + 1);
  const checksum = sum % 103;
  const seq = [startCode, ...values, checksum, 106];
  const bits = seq.map((idx) => _widthsToBits(CODE128_PATTERNS[idx])).join("");
  return { format: "CODE128", bits, display: text, checksum, symbolCount: seq.length };
}

const EAN_L = [
  "0001101", "0011001", "0010011", "0111101", "0100011",
  "0110001", "0101111", "0111011", "0110111", "0001011",
];
const EAN_R = EAN_L.map((s) => s.replace(/[01]/g, (b) => (b === "1" ? "0" : "1")));
const EAN_G = EAN_R.map((s) => s.split("").reverse().join(""));
const EAN13_PARITY = [
  "LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
  "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL",
];

export function computeEan13CheckDigit(digits12) {
  let sum = 0;
  for (let i = 0; i < 12; i++) {
    const d = Number(digits12[i]);
    sum += i % 2 === 0 ? d : d * 3;
  }
  return (10 - (sum % 10)) % 10;
}

export function encodeEan13(rawDigits) {
  const clean = String(rawDigits ?? "").replace(/[\s-]/g, "");
  if (!/^\d{12,13}$/.test(clean)) {
    throw new Error("EAN-13 請輸入 12 位數字（自動補算檢核碼）或 13 位完整數字。");
  }
  const body12 = clean.slice(0, 12);
  const expected = computeEan13CheckDigit(body12);
  if (clean.length === 13 && Number(clean[12]) !== expected) {
    throw new Error(`EAN-13 第 13 位檢核碼錯誤（輸入為 ${clean[12]}，正確應為 ${expected}）。`);
  }
  const full = `${body12}${expected}`;
  const parity = EAN13_PARITY[Number(full[0])];
  let bits = "101"; // Start guard
  for (let i = 0; i < 6; i++) {
    const d = Number(full[i + 1]);
    bits += parity[i] === "L" ? EAN_L[d] : EAN_G[d];
  }
  bits += "01010"; // Center guard
  for (let i = 7; i < 13; i++) {
    bits += EAN_R[Number(full[i])];
  }
  bits += "101"; // End guard
  return {
    format: "EAN13",
    bits,
    display: `${full[0]} ${full.slice(1, 7)} ${full.slice(7)}`,
    fullDigits: full,
    checkDigit: expected,
  };
}

export function renderBarcodeSvg(encoded, opts = {}) {
  const bits = String(encoded?.bits || "");
  if (!bits) throw new Error("缺少條碼位元資料。");
  const modW = Math.max(1, Math.min(6, Number(opts.barWidth) || 2));
  const barH = Math.max(36, Math.min(220, Number(opts.height) || 84));
  const showText = opts.showText !== false;
  const fg = String(opts.fg || "#0f172a");
  const bg = String(opts.bg || "#ffffff");
  const quiet = 10;
  const padY = 12;
  const textArea = showText ? 26 : 0;
  const totalW = (bits.length + quiet * 2) * modW;
  const totalH = padY * 2 + barH + textArea;
  const isEan13 = encoded.format === "EAN13";

  const rects = [];
  let i = 0;
  while (i < bits.length) {
    if (bits[i] !== "1") {
      i++;
      continue;
    }
    const isGuard = isEan13 && (i < 3 || (i >= 45 && i < 50) || i >= 92);
    let j = i + 1;
    while (j < bits.length && bits[j] === "1") {
      const nextGuard = isEan13 && (j < 3 || (j >= 45 && j < 50) || j >= 92);
      if (nextGuard !== isGuard) break;
      j++;
    }
    const x = (quiet + i) * modW;
    const w = (j - i) * modW;
    const h = isGuard && showText ? barH + 8 : barH;
    rects.push(`<rect x="${x}" y="${padY}" width="${w}" height="${h}" fill="${fg}" />`);
    i = j;
  }

  const label = _escHtmlMd(opts.caption || encoded.display || "");
  const textEl = showText
    ? `<text x="${Math.round(totalW / 2)}" y="${padY + barH + 20}" text-anchor="middle" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="14" font-weight="600" fill="${fg}">${label}</text>`
    : "";

  const svg = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${totalW}" height="${totalH}" viewBox="0 0 ${totalW} ${totalH}">`,
    bg !== "transparent" ? `  <rect width="100%" height="100%" fill="${bg}" />` : "",
    ...rects.map((r) => `  ${r}`),
    textEl ? `  ${textEl}` : "",
    "</svg>",
  ]
    .filter(Boolean)
    .join("\n");
  return { svg, width: totalW, height: totalH };
}

// === 工具 #36：JSON 深度語意比對（忽略鍵順序）、扁平路徑提取與 TS / Python 型別產生 ===
function _isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

export function diffJsonSemantic(leftVal, rightVal, maxChanges = 400) {
  const changes = [];
  let truncated = false;

  function walk(a, b, path, depth) {
    if (changes.length >= maxChanges) {
      truncated = true;
      return;
    }
    if (depth > 32) return;
    if (Object.is(a, b)) return;
    const label = path || "$";

    if (_isPlainObj(a) && _isPlainObj(b)) {
      const keys = [...new Set([...Object.keys(a), ...Object.keys(b)])].sort();
      for (const k of keys) {
        const nextPath = path ? `${path}.${k}` : k;
        if (!(k in a)) {
          changes.push({ path: nextPath, type: "added", before: undefined, after: b[k] });
        } else if (!(k in b)) {
          changes.push({ path: nextPath, type: "removed", before: a[k], after: undefined });
        } else {
          walk(a[k], b[k], nextPath, depth + 1);
        }
        if (changes.length >= maxChanges) {
          truncated = true;
          return;
        }
      }
      return;
    }

    if (Array.isArray(a) && Array.isArray(b)) {
      const len = Math.max(a.length, b.length);
      for (let i = 0; i < len; i++) {
        const nextPath = `${label}[${i}]`;
        if (i >= a.length) {
          changes.push({ path: nextPath, type: "added", before: undefined, after: b[i] });
        } else if (i >= b.length) {
          changes.push({ path: nextPath, type: "removed", before: a[i], after: undefined });
        } else {
          walk(a[i], b[i], nextPath, depth + 1);
        }
        if (changes.length >= maxChanges) {
          truncated = true;
          return;
        }
      }
      return;
    }

    changes.push({ path: label, type: "changed", before: a, after: b });
  }

  walk(leftVal, rightVal, "", 0);
  const stats = { added: 0, removed: 0, changed: 0, equal: changes.length === 0 };
  for (const ch of changes) stats[ch.type]++;
  return { changes, stats, truncated };
}

function _toPascalCase(raw, fallback = "Item") {
  const cleaned = String(raw || "")
    .replace(/[^a-zA-Z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join("");
  if (!cleaned) return fallback;
  return /^\d/.test(cleaned) ? `T${cleaned}` : cleaned;
}

export function jsonToTypeScript(value, rootName = "Root") {
  const defs = [];
  const usedNames = new Set();

  function allocName(hint) {
    let base = _toPascalCase(hint, "Item");
    let name = base;
    let n = 2;
    while (usedNames.has(name)) {
      name = `${base}${n++}`;
    }
    usedNames.add(name);
    return name;
  }

  function infer(val, hint, depth) {
    if (val === null) return "null";
    if (typeof val === "string") return "string";
    if (typeof val === "number") return "number";
    if (typeof val === "boolean") return "boolean";
    if (depth > 16) return "unknown";

    if (Array.isArray(val)) {
      if (val.length === 0) return "unknown[]";
      if (val.every(_isPlainObj)) {
        const merged = {};
        const keyCounts = {};
        for (const row of val) {
          for (const [k, v] of Object.entries(row)) {
            keyCounts[k] = (keyCounts[k] || 0) + 1;
            if (!(k in merged) || merged[k] === null) merged[k] = v;
          }
        }
        const elemName = emitInterface(merged, `${hint}Item`, depth + 1, keyCounts, val.length);
        return `${elemName}[]`;
      }
      const types = [...new Set(val.map((el) => infer(el, `${hint}Item`, depth + 1)))];
      return types.length === 1 ? `${types[0]}[]` : `(${types.join(" | ")})[]`;
    }

    if (_isPlainObj(val)) {
      return emitInterface(val, hint, depth + 1);
    }
    return "unknown";
  }

  function emitInterface(obj, hint, depth, keyCounts = null, totalRows = 1) {
    const name = allocName(hint);
    const lines = [`export interface ${name} {`];
    for (const [k, v] of Object.entries(obj)) {
      const safeKey = /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(k) ? k : JSON.stringify(k);
      const opt = keyCounts && keyCounts[k] < totalRows ? "?" : "";
      const t = infer(v, k, depth);
      lines.push(`  ${safeKey}${opt}: ${t};`);
    }
    lines.push("}");
    defs.push(lines.join("\n"));
    return name;
  }

  const rootClean = _toPascalCase(rootName, "Root");
  if (_isPlainObj(value)) {
    emitInterface(value, rootClean, 0);
  } else {
    const t = infer(value, rootClean, 0);
    defs.push(`export type ${rootClean} = ${t};`);
  }
  return defs.reverse().join("\n\n");
}

export function jsonToPythonDataclass(value, rootName = "Root") {
  const defs = [];
  const usedNames = new Set();

  function allocName(hint) {
    let base = _toPascalCase(hint, "Item");
    let name = base;
    let n = 2;
    while (usedNames.has(name)) name = `${base}${n++}`;
    usedNames.add(name);
    return name;
  }

  function infer(val, hint, depth) {
    if (val === null) return "Any | None";
    if (typeof val === "boolean") return "bool";
    if (typeof val === "number") return Number.isInteger(val) ? "int" : "float";
    if (typeof val === "string") return "str";
    if (depth > 16) return "Any";

    if (Array.isArray(val)) {
      if (val.length === 0) return "list[Any]";
      if (val.every(_isPlainObj)) {
        const merged = {};
        for (const row of val) {
          for (const [k, v] of Object.entries(row)) {
            if (!(k in merged) || merged[k] === null) merged[k] = v;
          }
        }
        return `list[${emitClass(merged, `${hint}Item`, depth + 1)}]`;
      }
      const types = [...new Set(val.map((el) => infer(el, `${hint}Item`, depth + 1)))];
      return `list[${types.join(" | ")}]`;
    }

    if (_isPlainObj(val)) return emitClass(val, hint, depth + 1);
    return "Any";
  }

  function emitClass(obj, hint, depth) {
    const name = allocName(hint);
    const entries = Object.entries(obj);
    const lines = ["@dataclass", `class ${name}:`];
    if (entries.length === 0) {
      lines.push("    pass");
    } else {
      for (const [k, v] of entries) {
        const pyField = k.replace(/[^a-zA-Z0-9_]/g, "_").replace(/^(\d)/, "f_$1") || "field";
        lines.push(`    ${pyField}: ${infer(v, k, depth)}`);
      }
    }
    defs.push(lines.join("\n"));
    return name;
  }

  const rootClean = _toPascalCase(rootName, "Root");
  const header = "from __future__ import annotations\nfrom dataclasses import dataclass\nfrom typing import Any\n";
  if (_isPlainObj(value)) {
    emitClass(value, rootClean, 0);
  } else {
    defs.push(`${rootClean} = ${infer(value, rootClean, 0)}`);
  }
  return `${header}\n${defs.join("\n\n")}`;
}

export function flattenJsonPaths(value, maxLines = 500) {
  const out = [];
  function walk(v, path, depth) {
    if (out.length >= maxLines || depth > 24) return;
    if (_isPlainObj(v)) {
      const keys = Object.keys(v);
      if (keys.length === 0) {
        out.push(`${path || "$"} = {}`);
        return;
      }
      for (const k of keys) walk(v[k], path ? `${path}.${k}` : k, depth + 1);
    } else if (Array.isArray(v)) {
      if (v.length === 0) {
        out.push(`${path || "$"} = []`);
        return;
      }
      for (let i = 0; i < v.length; i++) walk(v[i], `${path || "$"}[${i}]`, depth + 1);
    } else {
      out.push(`${path || "$"} = ${JSON.stringify(v)}`);
    }
  }
  walk(value, "", 0);
  return out;
}

/** 跨 HTTPS 與自架內網純 HTTP 環境的安全文字複製工具（自動降級 textarea + execCommand）。 */
export async function copyTextSafe(text) {
  const str = String(text ?? "");
  if (!str) return false;
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(str);
      return true;
    } catch {
      // 內網 HTTP 或瀏覽器權限受限時自動降級
    }
  }
  if (typeof document !== "undefined" && document.body) {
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
  return false;
}

// === 工具 #37：萬用表格互轉工坊（Excel TSV / CSV / Markdown 表格 / HTML / JSON / SQL INSERT，0% VPS） ===
function _parseCsvLines(text, delimiter = ",") {
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell);
      cell = "";
    } else if (ch === "\r" && text[i + 1] === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
      i++;
    } else if (ch === "\n" || ch === "\r") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += ch;
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows.filter((r) => r.some((c) => c.trim() !== ""));
}

export function parseDelimitedOrMarkdownTable(rawText) {
  const src = String(rawText || "").replace(/^\uFEFF/, "").trim();
  if (!src) throw new Error("請先貼上 Excel 複製內容（TSV）、CSV 或 Markdown 表格。");
  const lines = src.replace(/\r\n?/g, "\n").split("\n").filter((l) => l.trim() !== "");
  if (lines.length === 0) throw new Error("未偵測到有效表格資料列。");

  // 1. 偵測 Markdown 管線表格（第 2 列為 |---|---| 分隔線）
  if (lines.length >= 2 && lines[0].includes("|") && /^\s*\|?[\s:|\-]+\|?\s*$/.test(lines[1]) && lines[1].includes("-")) {
    const parseMdRow = (line) =>
      line
        .trim()
        .replace(/^\|/, "")
        .replace(/\|$/, "")
        .split("|")
        .map((c) => c.trim().replace(/\\\|/g, "|"));
    const headers = parseMdRow(lines[0]);
    const rows = lines.slice(2).map(parseMdRow);
    const colCount = Math.max(headers.length, ...rows.map((r) => r.length));
    const normHeaders = Array.from({ length: colCount }, (_, i) => headers[i] || `col_${i + 1}`);
    const normRows = rows.map((r) => Array.from({ length: colCount }, (_, i) => r[i] ?? ""));
    return { headers: normHeaders, rows: normRows, detectedFormat: "markdown" };
  }

  // 2. 自動判斷 TSV（Excel / Google Sheets 直接複製）或 CSV
  const firstLine = lines[0];
  const tabCount = (firstLine.match(/\t/g) || []).length;
  const commaCount = (firstLine.match(/,/g) || []).length;
  const delim = tabCount > 0 && tabCount >= commaCount ? "\t" : ",";
  const parsed = _parseCsvLines(src, delim);
  if (!parsed.length) throw new Error("無法解析表格內容。");
  const colCount = Math.max(...parsed.map((r) => r.length));
  const headers = Array.from({ length: colCount }, (_, i) => (parsed[0][i] || "").trim() || `col_${i + 1}`);
  const rows = parsed.slice(1).map((r) => Array.from({ length: colCount }, (_, i) => (r[i] ?? "").trim()));
  return { headers, rows, detectedFormat: delim === "\t" ? "tsv" : "csv" };
}

function _coerceScalar(v) {
  if (v === "") return "";
  if (v === "true") return true;
  if (v === "false") return false;
  if (v === "null") return null;
  if (/^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && v.length <= 15) return Number(v);
  return v;
}

export function convertTableToFormat(table, targetFmt, opts = {}) {
  const headers = table?.headers || [];
  const rows = table?.rows || [];
  if (!headers.length) throw new Error("表格缺少欄位標題。");

  if (targetFmt === "markdown") {
    const escMd = (s) => String(s ?? "").replace(/\|/g, "\\|").replace(/\r?\n/g, "<br>");
    const head = `| ${headers.map(escMd).join(" | ")} |`;
    const sep = `| ${headers.map(() => "---").join(" | ")} |`;
    const body = rows.map((r) => `| ${r.map(escMd).join(" | ")} |`);
    return [head, sep, ...body].join("\n");
  }

  if (targetFmt === "csv" || targetFmt === "tsv") {
    const delim = targetFmt === "tsv" ? "\t" : ",";
    const escCell = (v) => {
      const s = String(v ?? "");
      if (targetFmt === "tsv") return s.replace(/\t/g, " ").replace(/\r?\n/g, " ");
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    return [headers, ...rows].map((r) => r.map(escCell).join(delim)).join("\n");
  }

  if (targetFmt === "json") {
    const objs = rows.map((r) => {
      const o = {};
      headers.forEach((h, i) => {
        o[h] = opts.autoType !== false ? _coerceScalar(r[i] ?? "") : (r[i] ?? "");
      });
      return o;
    });
    return JSON.stringify(objs, null, 2);
  }

  if (targetFmt === "html") {
    const thead = `  <thead>\n    <tr>${headers.map((h) => `<th>${_escHtmlMd(h)}</th>`).join("")}</tr>\n  </thead>`;
    const tbody = `  <tbody>\n${rows
      .map((r) => `    <tr>${r.map((c) => `<td>${_escHtmlMd(c)}</td>`).join("")}</tr>`)
      .join("\n")}\n  </tbody>`;
    return `<table>\n${thead}\n${tbody}\n</table>`;
  }

  if (targetFmt === "sql") {
    const tblName = String(opts.tableName || "records").replace(/[^a-zA-Z0-9_]/g, "_") || "records";
    const colsSql = headers.map((h) => `"${String(h).replace(/"/g, '""')}"`).join(", ");
    return rows
      .map((r) => {
        const vals = r
          .map((cell) => {
            const c = _coerceScalar(cell ?? "");
            if (c === null) return "NULL";
            if (typeof c === "number") return String(c);
            if (typeof c === "boolean") return c ? "TRUE" : "FALSE";
            return `'${String(cell ?? "").replace(/'/g, "''")}'`;
          })
          .join(", ");
        return `INSERT INTO ${tblName} (${colsSql}) VALUES (${vals});`;
      })
      .join("\n");
  }

  throw new Error(`不支援的目標表格格式：${targetFmt}`);
}

// === 工具 #39：繁中盤古之白・全形標點校正・AI 輸出淨化排版器（0% VPS） ===
export function formatZhTypeset(rawText, opts = {}) {
  const panguSpace = opts.panguSpace !== false;
  const zhPunct = opts.zhPunct !== false;
  const stripAiMarkdown = Boolean(opts.stripAiMarkdown);
  const tidyBlankLines = opts.tidyBlankLines !== false;

  let text = String(rawText ?? "").replace(/\r\n?/g, "\n");
  let mdStripped = 0;
  let spacesAdded = 0;
  let punctFixed = 0;

  // 1. 暫時保護 URL 不受標點／空格替換誤傷
  const protectedTokens = [];
  const protect = (re) => {
    text = text.replace(re, (m) => {
      const idx = protectedTokens.length;
      protectedTokens.push(m);
      return `\uE000TOK${idx}\uE001`;
    });
  };
  protect(/https?:\/\/[^\s)）\]】"'>]+/g);

  // 2. 可選：清除 ChatGPT / Gemini / Claude 常見的 Markdown 記號轉乾淨 LINE/Word 貼文
  if (stripAiMarkdown) {
    const beforeMd = text;
    text = text
      .replace(/^#{1,6}\s+(.+)$/gm, "$1")
      .replace(/\*\*([^*\n]+)\*\*/g, "$1")
      .replace(/__([^_\n]+)__/g, "$1")
      .replace(/`([^`\n]+)`/g, "$1")
      .replace(/^(\s*)[-*]\s+/gm, "$1• ");
    if (text !== beforeMd) mdStripped = 1;
  }

  // 3. 盤古之白：中文與英數之間補 1 個半形空白（完全冪等，重複執行不疊加空格）
  if (panguSpace) {
    text = text.replace(/([\u4e00-\u9fff])([A-Za-z0-9])/g, (_, a, b) => {
      spacesAdded++;
      return `${a} ${b}`;
    });
    text = text.replace(/([A-Za-z0-9])([\u4e00-\u9fff])/g, (_, a, b) => {
      spacesAdded++;
      return `${a} ${b}`;
    });
  }

  // 4. 臺灣繁中標點校正（保護 3.14 小數點、10:30 時間、純英文句與網址）
  if (zhPunct) {
    // 先將含中文內容的括號轉全形，使後續「）!」能被正確辨識
    text = text.replace(/\(([^()\n]*[\u4e00-\u9fff][^()\n]*)\)/g, (_, inner) => {
      punctFixed += 2;
      return `（${inner.trim()}）`;
    });
    const map = { ",": "，", ";": "；", ":": "：", "!": "！", "?": "？" };
    // (a) 緊接在中文字或全形右括號／引號後的半形標點
    text = text.replace(/([\u4e00-\u9fff）》」』】])\s*([,;:!?])(?=\s*[\u4e00-\u9fffA-Za-z0-9\n]|$)/g, (_, ch, p) => {
      punctFixed++;
      return `${ch}${map[p]}`;
    });
    // (b) 中英混排中「英數字＋半形標點＋中文字」（如 Word,速度 -> Word，速度）
    text = text.replace(/([A-Za-z0-9])\s*([,;!?:])\s*(?=[\u4e00-\u9fff])/g, (_, ch, p) => {
      punctFixed++;
      return `${ch}${map[p]}`;
    });
  }

  // 5. 整理行尾空白與過多空行
  if (tidyBlankLines) {
    text = text
      .split("\n")
      .map((ln) => ln.replace(/[ \t]+$/g, ""))
      .join("\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  // 還原受保護的 URL
  text = text.replace(/\uE000TOK(\d+)\uE001/g, (_, idx) => protectedTokens[Number(idx)] ?? "");

  return {
    output: text,
    stats: { spacesAdded, punctFixed, mdStripped, chars: text.length },
  };
}

// === 全站 70 項工具「最近使用（LRU）」紀錄與 ⌘K 優先置頂引擎（0% VPS） ===
export function recordRecentToolEntry(existingList, entry, maxItems = 6) {
  const kind = String(entry?.kind || "").trim();
  const target = String(entry?.target || "").trim();
  if (!kind || !target) return Array.isArray(existingList) ? existingList.slice(0, maxItems) : [];
  const key = `${kind}:${target}`;
  const clean = Array.isArray(existingList)
    ? existingList.filter((it) => it && `${it.kind}:${it.target}` !== key)
    : [];
  const next = [
    { kind, target, title: String(entry.title || target).slice(0, 48), ts: Number(entry.ts) || Date.now() },
    ...clean,
  ];
  return next.slice(0, Math.max(1, Math.min(12, maxItems)));
}

export function prioritizeRecentCommands(catalog, recentList, query, limit = 18) {
  const q = String(query || "").trim();
  if (q) return searchCommandItems(catalog, q, limit);
  const recent = Array.isArray(recentList) ? recentList : [];
  const byKey = new Map();
  for (const item of catalog || []) {
    byKey.set(`${item.kind}:${item.target}`, item);
  }
  const pinned = [];
  const seen = new Set();
  for (const r of recent) {
    const k = `${r.kind}:${r.target}`;
    const found = byKey.get(k);
    if (found && !seen.has(k)) {
      seen.add(k);
      pinned.push({ ...found, cat: "最近使用" });
    }
  }
  const rest = [];
  for (const item of catalog || []) {
    const k = `${item.kind}:${item.target}`;
    if (!seen.has(k)) rest.push(item);
  }
  return [...pinned, ...rest].slice(0, limit);
}

// === 工具 41：純 JS RFC 4648 Base32 + RFC 2104 HMAC-SHA1 + RFC 6238 TOTP 離線 2FA 引擎（內網 HTTP 可用，0% VPS） ===
const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export function decodeBase32(input) {
  const clean = String(input || "")
    .toUpperCase()
    .replace(/[\s-]+/g, "")
    .replace(/=+$/g, "");
  if (!clean) throw new Error("請輸入 Base32 密鑰或 otpauth:// 連結。");
  let bits = 0;
  let value = 0;
  const out = [];
  for (let i = 0; i < clean.length; i++) {
    const idx = BASE32_ALPHABET.indexOf(clean[i]);
    if (idx < 0) {
      throw new Error(`Base32 密鑰包含非法字元「${clean[i]}」（僅允許 A–Z 與 2–7）。`);
    }
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      out.push((value >>> bits) & 0xff);
    }
  }
  if (out.length === 0) throw new Error("Base32 密鑰長度不足。");
  return new Uint8Array(out);
}

export function encodeBase32(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bits = 0;
  let value = 0;
  let out = "";
  for (let i = 0; i < arr.length; i++) {
    value = (value << 8) | arr[i];
    bits += 8;
    while (bits >= 5) {
      bits -= 5;
      out += BASE32_ALPHABET[(value >>> bits) & 31];
    }
  }
  if (bits > 0) {
    out += BASE32_ALPHABET[(value << (5 - bits)) & 31];
  }
  return out;
}

export function sha1Bytes(data) {
  const msg = data instanceof Uint8Array ? data : new Uint8Array(data);
  const len = msg.length;
  const bitLen = len * 8;
  const totalLen = ((len + 9 + 63) >> 6) << 6;
  const buf = new Uint8Array(totalLen);
  buf.set(msg);
  buf[len] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(totalLen - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(totalLen - 4, bitLen >>> 0, false);

  let h0 = 0x67452301;
  let h1 = 0xefcdab89;
  let h2 = 0x98badcfe;
  let h3 = 0x10325476;
  let h4 = 0xc3d2e1f0;
  const w = new Uint32Array(80);

  for (let off = 0; off < totalLen; off += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(off + i * 4, false);
    for (let i = 16; i < 80; i++) {
      const t = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16];
      w[i] = ((t << 1) | (t >>> 31)) >>> 0;
    }
    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;
    for (let i = 0; i < 80; i++) {
      let f;
      let k;
      if (i < 20) {
        f = (b & c) | (~b & d);
        k = 0x5a827999;
      } else if (i < 40) {
        f = b ^ c ^ d;
        k = 0x6ed9eba1;
      } else if (i < 60) {
        f = (b & c) | (b & d) | (c & d);
        k = 0x8f1bbcdc;
      } else {
        f = b ^ c ^ d;
        k = 0xca62c1d6;
      }
      const temp = ((((a << 5) | (a >>> 27)) >>> 0) + f + e + k + w[i]) >>> 0;
      e = d;
      d = c;
      c = ((b << 30) | (b >>> 2)) >>> 0;
      b = a;
      a = temp;
    }
    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
  }

  const out = new Uint8Array(20);
  const ov = new DataView(out.buffer);
  ov.setUint32(0, h0, false);
  ov.setUint32(4, h1, false);
  ov.setUint32(8, h2, false);
  ov.setUint32(12, h3, false);
  ov.setUint32(16, h4, false);
  return out;
}

export function hmacSha1Bytes(keyBytes, msgBytes) {
  let key = keyBytes instanceof Uint8Array ? keyBytes : new Uint8Array(keyBytes);
  const msg = msgBytes instanceof Uint8Array ? msgBytes : new Uint8Array(msgBytes);
  if (key.length > 64) key = sha1Bytes(key);
  const blockKey = new Uint8Array(64);
  blockKey.set(key);

  const inner = new Uint8Array(64 + msg.length);
  for (let i = 0; i < 64; i++) inner[i] = blockKey[i] ^ 0x36;
  inner.set(msg, 64);
  const innerHash = sha1Bytes(inner);

  const outer = new Uint8Array(64 + 20);
  for (let i = 0; i < 64; i++) outer[i] = blockKey[i] ^ 0x5c;
  outer.set(innerHash, 64);
  return sha1Bytes(outer);
}

export function parseOtpAuthUri(raw) {
  const s = String(raw || "").trim();
  if (!s) throw new Error("請輸入 Base32 密鑰或 otpauth://totp/... 連結。");
  if (/^otpauth:\/\//i.test(s)) {
    const m = /^otpauth:\/\/([a-z]+)\/([^?]+)(?:\?(.*))?$/i.exec(s);
    if (!m) throw new Error("otpauth:// URI 格式不正確。");
    const kind = m[1].toLowerCase();
    if (kind !== "totp") {
      throw new Error(`目前僅支援 otpauth://totp/...（收到 ${kind}）。`);
    }
    const label = decodeURIComponent(m[2] || "").trim();
    const qs = m[3] || "";
    const params = {};
    for (const part of qs.split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      const k = decodeURIComponent((eq >= 0 ? part.slice(0, eq) : part).trim()).toLowerCase();
      const v = decodeURIComponent((eq >= 0 ? part.slice(eq + 1) : "").trim());
      params[k] = v;
    }
    if (!params.secret) throw new Error("otpauth URI 缺少 secret 參數。");
    const algo = (params.algorithm || "SHA1").toUpperCase();
    if (algo !== "SHA1") {
      throw new Error(`此離線計算器目前支援標準 SHA1（URI 指定 ${algo}）。`);
    }
    const digits = params.digits === "8" ? 8 : 6;
    const periodNum = Number(params.period || 30);
    const period = Number.isFinite(periodNum) && periodNum >= 10 && periodNum <= 120 ? Math.round(periodNum) : 30;
    const issuer = params.issuer || (label.includes(":") ? label.split(":")[0].trim() : "");
    return {
      secretBase32: params.secret.toUpperCase().replace(/[\s-]+/g, "").replace(/=+$/g, ""),
      digits,
      period,
      issuer,
      label,
    };
  }
  return {
    secretBase32: s.toUpperCase().replace(/[\s-]+/g, "").replace(/=+$/g, ""),
    digits: 6,
    period: 30,
    issuer: "",
    label: "",
  };
}

export function computeHotpSha1(secretBytes, counter, digits = 6) {
  const c = Math.max(0, Math.floor(Number(counter) || 0));
  const cBuf = new Uint8Array(8);
  const view = new DataView(cBuf.buffer);
  view.setUint32(0, Math.floor(c / 0x100000000), false);
  view.setUint32(4, c >>> 0, false);
  const digest = hmacSha1Bytes(secretBytes, cBuf);
  const offset = digest[19] & 0x0f;
  const binCode =
    ((digest[offset] & 0x7f) << 24) |
    ((digest[offset + 1] & 0xff) << 16) |
    ((digest[offset + 2] & 0xff) << 8) |
    (digest[offset + 3] & 0xff);
  const d = digits === 8 ? 8 : 6;
  return String(binCode % 10 ** d).padStart(d, "0");
}

export function computeTotp(rawSecretOrUri, nowMs = Date.now(), opts = {}) {
  const parsed = parseOtpAuthUri(rawSecretOrUri);
  const digits = opts.digits === 8 || (!opts.digits && parsed.digits === 8) ? 8 : 6;
  const rawPeriod = Number(opts.period ?? parsed.period ?? 30);
  const period = Number.isFinite(rawPeriod) && rawPeriod >= 10 && rawPeriod <= 120 ? Math.round(rawPeriod) : 30;
  const secretBytes = decodeBase32(parsed.secretBase32);
  const unixSec = Math.floor(Number(nowMs) / 1000);
  const counter = Math.floor(unixSec / period);
  const elapsed = ((unixSec % period) + period) % period;
  const remainingSec = period - elapsed;
  const code = computeHotpSha1(secretBytes, counter, digits);
  const nextCode = computeHotpSha1(secretBytes, counter + 1, digits);
  const issuer = parsed.issuer || "LiteBox";
  const account = parsed.label || "Account";
  const otpauthUri =
    `otpauth://totp/${encodeURIComponent(account)}?secret=${parsed.secretBase32}` +
    `&issuer=${encodeURIComponent(issuer)}&digits=${digits}&period=${period}`;
  return {
    code,
    nextCode,
    remainingSec,
    period,
    digits,
    counter,
    issuer: parsed.issuer,
    label: parsed.label,
    secretBase32: parsed.secretBase32,
    otpauthUri,
  };
}

// === 工具 42：WCAG 2.1 無障礙色彩對比度檢測、自動修正與漸層 CSS 工坊（0% VPS） ===
export function parseHexColor(hex) {
  let s = String(hex || "").trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(s)) {
    s = s[0] + s[0] + s[1] + s[1] + s[2] + s[2];
  }
  if (!/^[0-9a-fA-F]{6}$/.test(s)) return null;
  const n = parseInt(s, 16);
  return {
    r: (n >> 16) & 255,
    g: (n >> 8) & 255,
    b: n & 255,
    hex: `#${s.toLowerCase()}`,
  };
}

function rgbToHexStr(r, g, b) {
  const clamp = (v) => Math.max(0, Math.min(255, Math.round(v)));
  return (
    "#" +
    clamp(r).toString(16).padStart(2, "0") +
    clamp(g).toString(16).padStart(2, "0") +
    clamp(b).toString(16).padStart(2, "0")
  );
}

function relativeLuminance({ r, g, b }) {
  const lin = (c) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function computeWcagContrast(fgHex, bgHex) {
  const fg = parseHexColor(fgHex);
  const bg = parseHexColor(bgHex);
  if (!fg || !bg) throw new Error("請輸入合法的 3 碼或 6 碼 HEX 色碼（如 #1D4ED8）。");
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  const aaNormal = ratio >= 4.5;
  const aaLarge = ratio >= 3.0;
  const aaaNormal = ratio >= 7.0;
  const aaaLarge = ratio >= 4.5;
  const grade = aaaNormal ? "AAA" : aaNormal ? "AA" : aaLarge ? "AA 大字" : "未通過";
  return {
    fg: fg.hex,
    bg: bg.hex,
    ratio: Number(ratio.toFixed(2)),
    aaNormal,
    aaLarge,
    aaaNormal,
    aaaLarge,
    grade,
  };
}

export function suggestAccessibleColor(fgHex, bgHex, targetRatio = 4.5) {
  const fg = parseHexColor(fgHex);
  const bg = parseHexColor(bgHex);
  if (!fg || !bg) throw new Error("請輸入合法的 HEX 色碼。");
  const base = computeWcagContrast(fg.hex, bg.hex);
  if (base.ratio >= targetRatio) return { hex: fg.hex, ratio: base.ratio, changed: false };

  const searchDir = (targetVal) => {
    let lo = 0;
    let hi = 1;
    let best = null;
    for (let i = 0; i < 16; i++) {
      const mid = (lo + hi) / 2;
      const candHex = rgbToHexStr(
        fg.r + (targetVal - fg.r) * mid,
        fg.g + (targetVal - fg.g) * mid,
        fg.b + (targetVal - fg.b) * mid
      );
      const r = computeWcagContrast(candHex, bg.hex).ratio;
      if (r >= targetRatio) {
        best = { hex: candHex, ratio: r, drift: mid };
        hi = mid;
      } else {
        lo = mid;
      }
    }
    return best;
  };

  const darker = searchDir(0);
  const lighter = searchDir(255);
  if (darker && lighter) {
    const pick = darker.drift <= lighter.drift ? darker : lighter;
    return { hex: pick.hex, ratio: pick.ratio, changed: true };
  }
  if (darker) return { hex: darker.hex, ratio: darker.ratio, changed: true };
  if (lighter) return { hex: lighter.hex, ratio: lighter.ratio, changed: true };

  const blackR = computeWcagContrast("#000000", bg.hex).ratio;
  const whiteR = computeWcagContrast("#ffffff", bg.hex).ratio;
  return blackR >= whiteR
    ? { hex: "#000000", ratio: blackR, changed: true }
    : { hex: "#ffffff", ratio: whiteR, changed: true };
}

export function buildCssGradient(type = "linear", angle = 135, stops = ["#1d4ed8", "#7c3aed"]) {
  const cleanStops = (Array.isArray(stops) ? stops : [])
    .map((s) => parseHexColor(s)?.hex)
    .filter(Boolean);
  if (cleanStops.length < 2) throw new Error("漸層至少需要 2 個合法色碼。");
  const deg = Math.max(0, Math.min(360, Math.round(Number(angle) || 0)));
  const stopText = cleanStops
    .map((hex, i) => `${hex} ${Math.round((i * 100) / (cleanStops.length - 1))}%`)
    .join(", ");
  const value = type === "radial" ? `radial-gradient(circle, ${stopText})` : `linear-gradient(${deg}deg, ${stopText})`;
  return {
    value,
    css: `background: ${value};`,
  };
}

// === 工具 44：離線日期區間、工作天、全球時區與工時／片長加總計算器（0% VPS） ===
const ZH_WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];

export function parseYmdDate(str) {
  const m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(String(str || "").trim());
  if (!m) throw new Error("日期格式須為 YYYY-MM-DD（例如 2026-12-05）。");
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) {
    throw new Error(`無效的日曆日期：${str}`);
  }
  return dt;
}

export function formatUtcYmd(dt) {
  const y = String(dt.getUTCFullYear()).padStart(4, "0");
  const m = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const d = String(dt.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function diffCalendarDates(startStr, endStr) {
  const d1 = parseYmdDate(startStr);
  const d2 = parseYmdDate(endStr);
  const diffMs = d2.getTime() - d1.getTime();
  const direction = diffMs >= 0 ? 1 : -1;
  const a = diffMs >= 0 ? d1 : d2;
  const b = diffMs >= 0 ? d2 : d1;
  const totalDays = Math.round((b.getTime() - a.getTime()) / 86400000);

  // O(1) 精算不含終點的週一～週五工作天數（起始日隔天至終止日，含終止日；同日為 0）
  const fullWeeks = Math.floor(totalDays / 7);
  const remDays = totalDays % 7;
  let businessDays = fullWeeks * 5;
  let startDow = a.getUTCDay();
  for (let i = 1; i <= remDays; i++) {
    const dow = (startDow + i) % 7;
    if (dow !== 0 && dow !== 6) businessDays++;
  }
  const weekendDays = totalDays - businessDays;

  // 精算自然年／月／日差
  let years = b.getUTCFullYear() - a.getUTCFullYear();
  let months = b.getUTCMonth() - a.getUTCMonth();
  let days = b.getUTCDate() - a.getUTCDate();
  if (days < 0) {
    const prevMonthLastDay = new Date(Date.UTC(b.getUTCFullYear(), b.getUTCMonth(), 0)).getUTCDate();
    days += prevMonthLastDay;
    months -= 1;
  }
  if (months < 0) {
    months += 12;
    years -= 1;
  }

  return {
    start: formatUtcYmd(d1),
    end: formatUtcYmd(d2),
    startWeekday: ZH_WEEKDAYS[d1.getUTCDay()],
    endWeekday: ZH_WEEKDAYS[d2.getUTCDay()],
    direction,
    totalDays,
    businessDays,
    weekendDays,
    weeks: fullWeeks,
    remDays,
    years,
    months,
    days,
  };
}

export function addBusinessDays(startStr, deltaBusinessDays) {
  const dt = parseYmdDate(startStr);
  const n = Math.trunc(Number(deltaBusinessDays) || 0);
  if (Math.abs(n) > 10000) throw new Error("工作天增減上限為 ±10,000 天。");
  const cur = new Date(dt.getTime());
  const step = n >= 0 ? 1 : -1;
  let left = Math.abs(n);
  let calendarDelta = 0;
  while (left > 0) {
    cur.setUTCDate(cur.getUTCDate() + step);
    calendarDelta += step;
    const dow = cur.getUTCDay();
    if (dow !== 0 && dow !== 6) left--;
  }
  return {
    date: formatUtcYmd(cur),
    weekday: ZH_WEEKDAYS[cur.getUTCDay()],
    businessDelta: n,
    calendarDelta,
  };
}

export function sumDurationLines(rawText) {
  const lines = String(rawText || "")
    .split(/[\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  let totalSec = 0;
  let count = 0;
  const skipped = [];

  for (const ln of lines) {
    // 支援 HH:MM:SS、MM:SS、或 1.5h / 45m / 30s
    const colon = /^(\d{1,4}):(\d{1,2})(?::(\d{1,2}(?:\.\d+)?))?$/.exec(ln);
    if (colon) {
      if (colon[3] !== undefined) {
        totalSec += Number(colon[1]) * 3600 + Number(colon[2]) * 60 + Number(colon[3]);
      } else {
        totalSec += Number(colon[1]) * 60 + Number(colon[2]);
      }
      count++;
      continue;
    }
    const unit = /^(\d+(?:\.\d+)?)\s*(h|hr|hrs|小時|m|min|mins|分|分鐘|s|sec|secs|秒)$/i.exec(ln);
    if (unit) {
      const v = Number(unit[1]);
      const u = unit[2].toLowerCase();
      if (u.startsWith("h") || u === "小時") totalSec += v * 3600;
      else if (u.startsWith("m") || u.startsWith("分")) totalSec += v * 60;
      else totalSec += v;
      count++;
      continue;
    }
    skipped.push(ln);
  }

  const rounded = Math.round(totalSec);
  const hh = Math.floor(rounded / 3600);
  const mm = Math.floor((rounded % 3600) / 60);
  const ss = rounded % 60;
  return {
    count,
    skipped,
    totalSeconds: Number(totalSec.toFixed(2)),
    hms: `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`,
    totalMinutes: Number((totalSec / 60).toFixed(2)),
    decimalHours: Number((totalSec / 3600).toFixed(2)),
  };
}

export function formatWorldClocks(nowMs = Date.now()) {
  const dt = new Date(Number(nowMs));
  const zones = [
    { label: "臺北 / 香港 / 新加坡", tz: "Asia/Taipei", fallbackOffset: 8 },
    { label: "東京 / 首爾", tz: "Asia/Tokyo", fallbackOffset: 9 },
    { label: "雪梨", tz: "Australia/Sydney", fallbackOffset: 11 },
    { label: "UTC 世界協調時", tz: "UTC", fallbackOffset: 0 },
    { label: "倫敦", tz: "Europe/London", fallbackOffset: 0 },
    { label: "紐約（美東）", tz: "America/New_York", fallbackOffset: -5 },
    { label: "舊金山（美西）", tz: "America/Los_Angeles", fallbackOffset: -8 },
  ];
  return zones.map((z) => {
    try {
      const fmt = new Intl.DateTimeFormat("zh-TW", {
        timeZone: z.tz,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      });
      return { label: z.label, tz: z.tz, time: fmt.format(dt) };
    } catch {
      const shifted = new Date(dt.getTime() + z.fallbackOffset * 3600000);
      return {
        label: z.label,
        tz: z.tz,
        time: `${formatUtcYmd(shifted)} ${String(shifted.getUTCHours()).padStart(2, "0")}:${String(shifted.getUTCMinutes()).padStart(2, "0")}`,
      };
    }
  });
}

// === 工具 45：離線電子名片 vCard 3.0 (.VCF) 與 RFC 5545 行事曆邀請 (.ICS) 產生器（0% VPS） ===
function _escVcardIcs(text) {
  return String(text || "")
    .replace(/\\/g, "\\\\")
    .replace(/\r\n|\r|\n/g, "\\n")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,");
}

export function buildVcard3Text({ fullName = "", org = "", title = "", phone = "", email = "", url = "", note = "" } = {}) {
  const fn = String(fullName || "").trim();
  if (!fn) throw new Error("請填寫聯絡人姓名。");
  const lines = [
    "BEGIN:VCARD",
    "VERSION:3.0",
    `FN;CHARSET=UTF-8:${_escVcardIcs(fn)}`,
    `N;CHARSET=UTF-8:${_escVcardIcs(fn)};;;;`,
  ];
  if (String(org || "").trim()) lines.push(`ORG;CHARSET=UTF-8:${_escVcardIcs(org.trim())}`);
  if (String(title || "").trim()) lines.push(`TITLE;CHARSET=UTF-8:${_escVcardIcs(title.trim())}`);
  if (String(phone || "").trim()) lines.push(`TEL;TYPE=CELL,VOICE:${String(phone).trim().replace(/[\r\n]+/g, "")}`);
  if (String(email || "").trim()) lines.push(`EMAIL;TYPE=INTERNET:${String(email).trim().replace(/[\r\n]+/g, "")}`);
  if (String(url || "").trim()) lines.push(`URL:${String(url).trim().replace(/[\r\n]+/g, "")}`);
  if (String(note || "").trim()) lines.push(`NOTE;CHARSET=UTF-8:${_escVcardIcs(note.trim())}`);
  lines.push("END:VCARD");
  return `${lines.join("\r\n")}\r\n`;
}

function _formatIcsLocalStamp(rawLocal) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(rawLocal || "").trim());
  if (!m) throw new Error("請選擇合法的開始與結束日期時間（YYYY-MM-DDTHH:MM）。");
  const sec = m[6] || "00";
  return `${m[1]}${m[2]}${m[3]}T${m[4]}${m[5]}${sec}`;
}

export function buildIcsEventText({
  summary = "",
  startLocal = "",
  endLocal = "",
  location = "",
  description = "",
  uid = "",
  nowMs = Date.now(),
} = {}) {
  const title = String(summary || "").trim();
  if (!title) throw new Error("請填寫活動或會議標題。");
  const dtStart = _formatIcsLocalStamp(startLocal);
  const dtEnd = _formatIcsLocalStamp(endLocal);
  if (dtEnd < dtStart) throw new Error("結束時間不可早於開始時間。");

  const now = new Date(Number(nowMs));
  const dtStamp =
    `${now.getUTCFullYear()}${String(now.getUTCMonth() + 1).padStart(2, "0")}${String(now.getUTCDate()).padStart(2, "0")}T` +
    `${String(now.getUTCHours()).padStart(2, "0")}${String(now.getUTCMinutes()).padStart(2, "0")}${String(now.getUTCSeconds()).padStart(2, "0")}Z`;
  const cleanUid = (String(uid || "").trim() || `litebox-${dtStamp}-${Math.random().toString(16).slice(2, 10)}@local`).replace(/[\r\n\s]+/g, "");

  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//LiteBox//Offline Calendar Studio//ZH-TW",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "BEGIN:VEVENT",
    `UID:${cleanUid}`,
    `DTSTAMP:${dtStamp}`,
    `DTSTART:${dtStart}`,
    `DTEND:${dtEnd}`,
    `SUMMARY:${_escVcardIcs(title)}`,
  ];
  if (String(location || "").trim()) lines.push(`LOCATION:${_escVcardIcs(location.trim())}`);
  if (String(description || "").trim()) lines.push(`DESCRIPTION:${_escVcardIcs(description.trim())}`);
  lines.push("END:VEVENT", "END:VCALENDAR");
  return `${lines.join("\r\n")}\r\n`;
}

// === 工具 46：IPv4 CIDR 子網路計算・Linux chmod 權限・BigInt 大數進制互轉（0% VPS） ===
function _intToIpv4(n) {
  const u = n >>> 0;
  return `${(u >>> 24) & 255}.${(u >>> 16) & 255}.${(u >>> 8) & 255}.${u & 255}`;
}

export function calculateIpv4Cidr(cidrInput) {
  const raw = String(cidrInput || "").trim();
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:\/(\d{1,2}))?$/.exec(raw);
  if (!m) throw new Error("請輸入合法的 IPv4 或 CIDR（例如 192.168.1.42/24）。");
  const octets = [Number(m[1]), Number(m[2]), Number(m[3]), Number(m[4])];
  if (octets.some((o) => o < 0 || o > 255)) throw new Error("IPv4 每個區段須介於 0 至 255。");
  const prefix = m[5] !== undefined ? Number(m[5]) : 24;
  if (prefix < 0 || prefix > 32) throw new Error("CIDR 前綴長度須介於 /0 至 /32。");

  const ipInt = (((octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]) >>> 0);
  const maskInt = prefix === 0 ? 0 : ((0xffffffff << (32 - prefix)) >>> 0);
  const wildcardInt = (~maskInt) >>> 0;
  const networkInt = (ipInt & maskInt) >>> 0;
  const broadcastInt = (networkInt | wildcardInt) >>> 0;
  const totalAddresses = prefix === 0 ? 4294967296 : (2 ** (32 - prefix));

  let usableHosts;
  let firstHost;
  let lastHost;
  if (prefix === 32) {
    usableHosts = 1;
    firstHost = _intToIpv4(networkInt);
    lastHost = _intToIpv4(networkInt);
  } else if (prefix === 31) {
    // RFC 3021 點對點鏈路
    usableHosts = 2;
    firstHost = _intToIpv4(networkInt);
    lastHost = _intToIpv4(broadcastInt);
  } else {
    usableHosts = Math.max(0, totalAddresses - 2);
    firstHost = _intToIpv4((networkInt + 1) >>> 0);
    lastHost = _intToIpv4((broadcastInt - 1) >>> 0);
  }

  let scope = "公網 IPv4";
  if (octets[0] === 10 || (octets[0] === 172 && octets[1] >= 16 && octets[1] <= 31) || (octets[0] === 192 && octets[1] === 168)) {
    scope = "私網（RFC 1918）";
  } else if (octets[0] === 127) {
    scope = "本機環回（Loopback）";
  } else if (octets[0] === 100 && octets[1] >= 64 && octets[1] <= 127) {
    scope = "電信級私網（CGNAT RFC 6598）";
  } else if (octets[0] === 169 && octets[1] === 254) {
    scope = "連結本地（Link-Local / 雲端中繼資料段）";
  }

  return {
    cidr: `${_intToIpv4(networkInt)}/${prefix}`,
    ip: _intToIpv4(ipInt),
    prefix,
    mask: _intToIpv4(maskInt),
    wildcard: _intToIpv4(wildcardInt),
    network: _intToIpv4(networkInt),
    broadcast: _intToIpv4(broadcastInt),
    firstHost,
    lastHost,
    totalAddresses,
    usableHosts,
    scope,
  };
}

export function computeChmodFromOctal(octalInput) {
  const clean = String(octalInput || "").trim().replace(/^0(?=\d{3}$)/, "");
  if (!/^[0-7]{3}$/.test(clean)) {
    throw new Error("chmod 八進位權限須為 3 碼 0–7（例如 600、644、755）。");
  }
  const digits = [Number(clean[0]), Number(clean[1]), Number(clean[2])];
  const sym = digits
    .map((d) => `${d & 4 ? "r" : "-"}${d & 2 ? "w" : "-"}${d & 1 ? "x" : "-"}`)
    .join("");
  return {
    octal: clean,
    padded: `0${clean}`,
    symbolic: sym,
    command: `chmod ${clean}`,
    bits: digits.map((d) => ({ r: Boolean(d & 4), w: Boolean(d & 2), x: Boolean(d & 1) })),
  };
}

export function convertIntegerBases(rawStr, fromBase = 10) {
  const base = Number(fromBase);
  if (![2, 8, 10, 16].includes(base)) throw new Error("僅支援 2 / 8 / 10 / 16 進位。");
  let s = String(rawStr || "").trim().replace(/[\s_]+/g, "");
  if (!s) throw new Error("請輸入要轉換的整數。");
  let neg = false;
  if (s.startsWith("-")) {
    neg = true;
    s = s.slice(1);
  } else if (s.startsWith("+")) {
    s = s.slice(1);
  }
  if (base === 16 && /^0x/i.test(s)) s = s.slice(2);
  else if (base === 2 && /^0b/i.test(s)) s = s.slice(2);
  else if (base === 8 && /^0o/i.test(s)) s = s.slice(2);

  const validators = { 2: /^[01]+$/, 8: /^[0-7]+$/, 10: /^[0-9]+$/, 16: /^[0-9a-fA-F]+$/ };
  if (!validators[base].test(s)) throw new Error(`輸入內容不是合法的 ${base} 進位整數。`);

  let n;
  if (base === 10) n = BigInt(s);
  else if (base === 16) n = BigInt(`0x${s}`);
  else if (base === 2) n = BigInt(`0b${s}`);
  else n = BigInt(`0o${s}`);

  const prefix = neg && n !== 0n ? "-" : "";
  const bin = n.toString(2);
  return {
    bin: `${prefix}${bin}`,
    oct: `${prefix}${n.toString(8)}`,
    dec: `${prefix}${n.toString(10)}`,
    hex: `${prefix}${n.toString(16).toUpperCase()}`,
    bitLength: n === 0n ? 1 : bin.length,
  };
}

// === 工具 #47：離線報價單／請款單純淨列印引擎（0% VPS，機密報價絕不離機） ===
function _escInvoiceHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function _roundMoney(n, decimals = 0) {
  const f = 10 ** decimals;
  return Math.round((Number(n) + Number.EPSILON) * f) / f;
}

function _fmtMoney(n, currency = "NT$", decimals = 0) {
  const rounded = _roundMoney(Number.isFinite(n) ? n : 0, decimals);
  const fixed = decimals > 0 ? rounded.toFixed(decimals) : String(Math.round(rounded));
  const [intPart, decPart] = fixed.split(".");
  const withCommas = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const body = decPart !== undefined ? `${withCommas}.${decPart}` : withCommas;
  return `${currency} ${body}`;
}

export function parseInvoiceItemLines(rawText) {
  const lines = String(rawText || "").split(/\r?\n/);
  const items = [];
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    let parts;
    if (line.includes("|")) {
      parts = line.split("|").map((s) => s.trim());
    } else if (line.includes("\t")) {
      parts = line.split("\t").map((s) => s.trim());
    } else {
      parts = line.split(",").map((s) => s.trim());
    }
    const name = parts[0] || "";
    if (!name) continue;
    let qty = 1;
    let unit = "式";
    let unitPrice = 0;
    if (parts.length >= 4) {
      qty = Number(String(parts[1]).replace(/,/g, ""));
      unit = parts[2] || "式";
      unitPrice = Number(String(parts[3]).replace(/,/g, ""));
    } else if (parts.length === 3) {
      qty = Number(String(parts[1]).replace(/,/g, ""));
      unitPrice = Number(String(parts[2]).replace(/,/g, ""));
    } else if (parts.length === 2) {
      unitPrice = Number(String(parts[1]).replace(/,/g, ""));
    }
    if (!Number.isFinite(qty) || qty < 0) qty = 0;
    if (!Number.isFinite(unitPrice) || unitPrice < 0) unitPrice = 0;
    items.push({ name, qty, unit, unitPrice });
  }
  return items;
}

export function computeInvoiceTotals(items, opts = {}) {
  const list = Array.isArray(items) ? items : [];
  const rawRate = Number(opts.taxRate ?? 5);
  const taxRate = Number.isFinite(rawRate) ? Math.max(0, Math.min(30, rawRate)) : 5;
  const taxIncluded = Boolean(opts.taxIncluded);
  const decimals = opts.decimals ? Math.max(0, Math.min(2, Math.trunc(Number(opts.decimals)))) : 0;
  const rawDiscount = Number(opts.discount ?? 0);
  const discount = Number.isFinite(rawDiscount) ? Math.max(0, rawDiscount) : 0;

  const computedItems = list.map((it) => {
    const qty = Number.isFinite(Number(it.qty)) ? Math.max(0, Number(it.qty)) : 0;
    const unitPrice = Number.isFinite(Number(it.unitPrice)) ? Math.max(0, Number(it.unitPrice)) : 0;
    const amount = _roundMoney(qty * unitPrice, decimals);
    return {
      name: String(it.name || "").trim(),
      qty,
      unit: String(it.unit || "式").trim() || "式",
      unitPrice,
      amount,
    };
  });

  const subtotal = _roundMoney(
    computedItems.reduce((acc, it) => acc + it.amount, 0),
    decimals
  );
  const appliedDiscount = _roundMoney(Math.min(subtotal, discount), decimals);
  const afterDiscount = _roundMoney(Math.max(0, subtotal - appliedDiscount), decimals);

  let taxableBase = afterDiscount;
  let taxAmount = 0;
  let grandTotal = afterDiscount;

  if (taxRate > 0) {
    if (taxIncluded) {
      taxableBase = _roundMoney(afterDiscount / (1 + taxRate / 100), decimals);
      taxAmount = _roundMoney(afterDiscount - taxableBase, decimals);
      grandTotal = afterDiscount;
    } else {
      taxableBase = afterDiscount;
      taxAmount = _roundMoney(afterDiscount * (taxRate / 100), decimals);
      grandTotal = _roundMoney(afterDiscount + taxAmount, decimals);
    }
  }

  return {
    items: computedItems,
    subtotal,
    discount: appliedDiscount,
    taxRate,
    taxIncluded,
    taxableBase,
    taxAmount,
    grandTotal,
    decimals,
  };
}

export function buildInvoicePlainText(docData = {}) {
  const currency = String(docData.currency || "NT$").trim() || "NT$";
  const decimals = currency === "US$" ? 2 : 0;
  const calc = computeInvoiceTotals(docData.items || [], {
    taxRate: docData.taxRate,
    taxIncluded: docData.taxIncluded,
    discount: docData.discount,
    decimals,
  });
  const lines = [
    `【${docData.docTitle || "報價單"}】${docData.docNo ? `單號：${docData.docNo}` : ""}`.trim(),
    `日期：${docData.issueDate || ""}${docData.dueDate ? `  ｜  有效／到期日：${docData.dueDate}` : ""}`.trim(),
  ];
  if (docData.sellerName) lines.push(`開立單位：${docData.sellerName}${docData.sellerTaxId ? `（統編 ${docData.sellerTaxId}）` : ""}`);
  if (docData.buyerName) lines.push(`客戶名稱：${docData.buyerName}${docData.buyerTaxId ? `（統編 ${docData.buyerTaxId}）` : ""}`);
  lines.push("----------------------------------------");
  calc.items.forEach((it, idx) => {
    lines.push(`${idx + 1}. ${it.name}｜${it.qty} ${it.unit} × ${_fmtMoney(it.unitPrice, currency, decimals)} ＝ ${_fmtMoney(it.amount, currency, decimals)}`);
  });
  lines.push("----------------------------------------");
  lines.push(`小計：${_fmtMoney(calc.subtotal, currency, decimals)}`);
  if (calc.discount > 0) lines.push(`折扣：-${_fmtMoney(calc.discount, currency, decimals)}`);
  if (calc.taxRate > 0) {
    lines.push(`${calc.taxIncluded ? "內含" : "營業"}稅（${calc.taxRate}%）：${_fmtMoney(calc.taxAmount, currency, decimals)}`);
  }
  lines.push(`合計總金額：${_fmtMoney(calc.grandTotal, currency, decimals)}`);
  if (docData.notes && String(docData.notes).trim()) {
    lines.push("", "備註／匯款資訊：", String(docData.notes).trim());
  }
  return lines.join("\n");
}

export function buildInvoiceHtml(docData = {}) {
  const docTitle = String(docData.docTitle || "報價單 Quotation").trim() || "報價單";
  const currency = String(docData.currency || "NT$").trim() || "NT$";
  const decimals = currency === "US$" ? 2 : 0;
  const calc = computeInvoiceTotals(docData.items || [], {
    taxRate: docData.taxRate,
    taxIncluded: docData.taxIncluded,
    discount: docData.discount,
    decimals,
  });

  const rowsHtml = calc.items.length
    ? calc.items
        .map(
          (it, idx) => `
      <tr>
        <td class="c">${idx + 1}</td>
        <td>${_escInvoiceHtml(it.name)}</td>
        <td class="r">${_escInvoiceHtml(it.qty)} ${_escInvoiceHtml(it.unit)}</td>
        <td class="r">${_escInvoiceHtml(_fmtMoney(it.unitPrice, currency, decimals))}</td>
        <td class="r"><strong>${_escInvoiceHtml(_fmtMoney(it.amount, currency, decimals))}</strong></td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="c muted">（尚未填入明細項目）</td></tr>`;

  const notesHtml = String(docData.notes || "").trim()
    ? `<section class="notes"><h3>備註與匯款資訊</h3><p>${_escInvoiceHtml(docData.notes).replace(/\r?\n/g, "<br>")}</p></section>`
    : "";

  const html = `<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;" />
<title>${_escInvoiceHtml(docTitle)}${docData.docNo ? ` - ${_escInvoiceHtml(docData.docNo)}` : ""}</title>
<style>
  @page { size: A4; margin: 14mm; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 28px; font-family: -apple-system, BlinkMacSystemFont, "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif; color: #0f172a; background: #f8fafc; line-height: 1.55; }
  .sheet { max-width: 794px; margin: 0 auto; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 34px 38px; box-shadow: 0 8px 24px rgba(15,23,42,0.06); }
  .head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; border-bottom: 2px solid #0f172a; padding-bottom: 16px; margin-bottom: 20px; }
  h1 { margin: 0; font-size: 26px; letter-spacing: 0.04em; }
  .meta { text-align: right; font-size: 13px; color: #334155; }
  .meta div { margin-bottom: 3px; }
  .parties { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 22px; }
  .party { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 14px; font-size: 13px; }
  .party h2 { margin: 0 0 6px; font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 0.06em; }
  .party .name { font-size: 15px; font-weight: 700; color: #0f172a; margin-bottom: 4px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 18px; }
  th { background: #0f172a; color: #ffffff; text-align: left; padding: 9px 10px; font-weight: 600; }
  td { padding: 9px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }
  tr:nth-child(even) td { background: #f8fafc; }
  .c { text-align: center; }
  .r { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .muted { color: #64748b; }
  .totals { width: 290px; margin-left: auto; font-size: 13px; }
  .totals .row { display: flex; justify-content: space-between; padding: 5px 0; border-bottom: 1px solid #e2e8f0; font-variant-numeric: tabular-nums; }
  .totals .grand { font-size: 17px; font-weight: 700; color: #0f172a; border-bottom: 2px solid #0f172a; padding: 9px 0; }
  .notes { margin-top: 22px; padding-top: 14px; border-top: 1px dashed #cbd5e1; font-size: 13px; color: #334155; }
  .notes h3 { margin: 0 0 6px; font-size: 13px; color: #0f172a; }
  .notes p { margin: 0; }
  .sign-row { display: grid; grid-template-columns: 1fr 1fr; gap: 36px; margin-top: 34px; font-size: 12px; color: #64748b; }
  .sign-box { border-top: 1px solid #94a3b8; padding-top: 6px; }
  @media print {
    body { background: #ffffff; padding: 0; }
    .sheet { border: 0; box-shadow: none; padding: 0; max-width: none; border-radius: 0; }
  }
</style>
</head>
<body>
  <article class="sheet">
    <header class="head">
      <div>
        <h1>${_escInvoiceHtml(docTitle)}</h1>
        ${docData.sellerName ? `<div style="margin-top:4px;font-size:13px;color:#475569;">${_escInvoiceHtml(docData.sellerName)}</div>` : ""}
      </div>
      <div class="meta">
        ${docData.docNo ? `<div><strong>單據編號：</strong>${_escInvoiceHtml(docData.docNo)}</div>` : ""}
        ${docData.issueDate ? `<div><strong>開立日期：</strong>${_escInvoiceHtml(docData.issueDate)}</div>` : ""}
        ${docData.dueDate ? `<div><strong>有效／付款日：</strong>${_escInvoiceHtml(docData.dueDate)}</div>` : ""}
      </div>
    </header>
    <section class="parties">
      <div class="party">
        <h2>賣方 / 開立單位</h2>
        <div class="name">${_escInvoiceHtml(docData.sellerName || "—")}</div>
        ${docData.sellerTaxId ? `<div>統一編號：${_escInvoiceHtml(docData.sellerTaxId)}</div>` : ""}
        ${docData.sellerContact ? `<div>${_escInvoiceHtml(docData.sellerContact).replace(/\r?\n/g, "<br>")}</div>` : ""}
      </div>
      <div class="party">
        <h2>買方 / 客戶資訊</h2>
        <div class="name">${_escInvoiceHtml(docData.buyerName || "—")}</div>
        ${docData.buyerTaxId ? `<div>統一編號：${_escInvoiceHtml(docData.buyerTaxId)}</div>` : ""}
        ${docData.buyerContact ? `<div>${_escInvoiceHtml(docData.buyerContact).replace(/\r?\n/g, "<br>")}</div>` : ""}
      </div>
    </section>
    <table>
      <thead>
        <tr>
          <th class="c" style="width:44px;">#</th>
          <th>項目與規格說明</th>
          <th class="r" style="width:96px;">數量</th>
          <th class="r" style="width:128px;">單價</th>
          <th class="r" style="width:136px;">金額</th>
        </tr>
      </thead>
      <tbody>${rowsHtml}</tbody>
    </table>
    <section class="totals">
      <div class="row"><span>小計</span><span>${_escInvoiceHtml(_fmtMoney(calc.subtotal, currency, decimals))}</span></div>
      ${calc.discount > 0 ? `<div class="row"><span>折扣折讓</span><span>-${_escInvoiceHtml(_fmtMoney(calc.discount, currency, decimals))}</span></div>` : ""}
      ${calc.taxRate > 0 ? `<div class="row"><span>${calc.taxIncluded ? "內含" : "營業"}稅（${calc.taxRate}%）</span><span>${_escInvoiceHtml(_fmtMoney(calc.taxAmount, currency, decimals))}</span></div>` : ""}
      <div class="row grand"><span>總計金額</span><span>${_escInvoiceHtml(_fmtMoney(calc.grandTotal, currency, decimals))}</span></div>
    </section>
    ${notesHtml}
    <footer class="sign-row">
      <div class="sign-box">開立單位經手／用印</div>
      <div class="sign-box">客戶確認簽章／日期</div>
    </footer>
  </article>
</body>
</html>`;
  return { html, totals: calc };
}

// === 工具 #48：專案目錄樹 ASCII 產生器＋檔案批次改名規則引擎（0% VPS） ===
const TREE_NOISE_NAMES = new Set([".git", "node_modules", "__pycache__", ".DS_Store", "Thumbs.db", ".venv", ".pytest_cache"]);

export function buildAsciiDirectoryTree(rawPaths, opts = {}) {
  const list = Array.isArray(rawPaths) ? rawPaths : String(rawPaths || "").split(/\r?\n/);
  const rootName = String(opts.rootName || ".").trim() || ".";
  const sortDirsFirst = opts.sortDirsFirst !== false;
  const ignoreNoise = opts.ignoreNoise !== false;
  const maxDepth = Math.max(1, Math.min(20, Number(opts.maxDepth) || 12));

  const root = { name: rootName, isDir: true, children: new Map() };
  let fileCount = 0;
  let dirCount = 0;
  let skippedNoise = 0;

  for (const item of list) {
    const normalized = String(item || "")
      .trim()
      .replace(/\\/g, "/")
      .replace(/^\.\/+/, "")
      .replace(/^\/+/, "")
      .replace(/\/+/g, "/");
    if (!normalized) continue;
    const trailingSlash = normalized.endsWith("/");
    const segs = normalized
      .replace(/\/$/, "")
      .split("/")
      .filter((s) => s && s !== "." && s !== "..");
    if (!segs.length) continue;
    if (ignoreNoise && segs.some((s) => TREE_NOISE_NAMES.has(s))) {
      skippedNoise++;
      continue;
    }
    let cur = root;
    const limit = Math.min(segs.length, maxDepth);
    for (let i = 0; i < limit; i++) {
      const seg = segs[i];
      const isDir = i < segs.length - 1 || trailingSlash;
      if (!cur.children.has(seg)) {
        cur.children.set(seg, { name: seg, isDir, children: new Map() });
        if (isDir) dirCount++;
        else fileCount++;
      } else if (isDir && !cur.children.get(seg).isDir) {
        cur.children.get(seg).isDir = true;
        fileCount = Math.max(0, fileCount - 1);
        dirCount++;
      }
      cur = cur.children.get(seg);
    }
  }

  const lines = [rootName];
  function walk(node, prefix) {
    const entries = [...node.children.values()].sort((a, b) => {
      if (sortDirsFirst && a.isDir !== b.isDir) return a.isDir ? -1 : 1;
      return a.name.localeCompare(b.name, "zh-Hant", { numeric: true });
    });
    entries.forEach((child, idx) => {
      const isLast = idx === entries.length - 1;
      const branch = isLast ? "└── " : "├── ";
      lines.push(`${prefix}${branch}${child.name}${child.isDir ? "/" : ""}`);
      if (child.isDir && child.children.size > 0) {
        walk(child, prefix + (isLast ? "    " : "│   "));
      }
    });
  }
  walk(root, "");

  return {
    tree: lines.join("\n"),
    markdown: `\`\`\`text\n${lines.join("\n")}\n\`\`\``,
    dirCount,
    fileCount,
    skippedNoise,
  };
}

function _sanitizeRenameFilename(name, fallback = "file") {
  const cleaned = String(name || "")
    .replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, "")
    .replace(/[\\/:*?"<>|]/g, "_")
    .trim()
    .replace(/^\.+/, "");
  return cleaned || fallback;
}

export function computeBatchRenamePlan(filenames, opts = {}) {
  const list = Array.isArray(filenames) ? filenames : [];
  const prefix = String(opts.prefix || "");
  const suffix = String(opts.suffix || "");
  const find = String(opts.find || "");
  const replace = String(opts.replace ?? "");
  const useRegex = Boolean(opts.useRegex);
  const caseMode = String(opts.caseMode || "keep");
  const numbering = Boolean(opts.numbering);
  const numPos = opts.numPos === "prefix" ? "prefix" : "suffix";
  const startNum = Number.isFinite(Number(opts.startNum)) ? Math.max(0, Math.trunc(Number(opts.startNum))) : 1;
  const padWidth = Number.isFinite(Number(opts.padWidth)) ? Math.max(1, Math.min(6, Math.trunc(Number(opts.padWidth)))) : 3;
  const newExtRaw = String(opts.newExt || "").trim().replace(/^\.+/, "");

  let compiledRe = null;
  if (find && useRegex) {
    if (find.length > 160) throw new Error("正規表達式過長（上限 160 字元）。");
    try {
      compiledRe = new RegExp(find, "g");
    } catch (e) {
      throw new Error(`正規表達式語法錯誤：${e.message || e}`);
    }
  }

  const used = new Set();
  const plan = [];
  let changedCount = 0;
  let collisionCount = 0;

  list.forEach((rawName, idx) => {
    const baseOnly = String(rawName || "").split(/[\\/]/).pop() || `file_${idx + 1}`;
    const dotIdx = baseOnly.lastIndexOf(".");
    let stem = dotIdx > 0 ? baseOnly.slice(0, dotIdx) : baseOnly;
    let ext = dotIdx > 0 ? baseOnly.slice(dotIdx + 1) : "";

    if (find) {
      stem = compiledRe ? stem.replace(compiledRe, replace) : stem.split(find).join(replace);
    }
    if (caseMode === "lower") stem = stem.toLowerCase();
    else if (caseMode === "upper") stem = stem.toUpperCase();
    else if (caseMode === "snake") stem = stem.trim().replace(/[\s-]+/g, "_").toLowerCase();
    else if (caseMode === "kebab") stem = stem.trim().replace(/[\s_]+/g, "-").toLowerCase();

    const seq = String(startNum + idx).padStart(padWidth, "0");
    if (numbering) {
      stem = numPos === "prefix" ? `${seq}_${stem}` : `${stem}_${seq}`;
    }
    stem = `${prefix}${stem}${suffix}`;
    if (newExtRaw) ext = newExtRaw;
    else if (caseMode === "lower") ext = ext.toLowerCase();
    else if (caseMode === "upper") ext = ext.toUpperCase();

    const safeStem = _sanitizeRenameFilename(stem, `file_${seq}`);
    const safeExt = ext ? _sanitizeRenameFilename(ext, "") : "";
    let candidate = safeExt ? `${safeStem}.${safeExt}` : safeStem;
    let deduped = false;

    if (used.has(candidate.toLowerCase())) {
      deduped = true;
      collisionCount++;
      let n = 2;
      while (used.has((safeExt ? `${safeStem}_${n}.${safeExt}` : `${safeStem}_${n}`).toLowerCase())) {
        n++;
      }
      candidate = safeExt ? `${safeStem}_${n}.${safeExt}` : `${safeStem}_${n}`;
    }
    used.add(candidate.toLowerCase());
    const changed = candidate !== baseOnly;
    if (changed) changedCount++;
    plan.push({ original: baseOnly, renamed: candidate, changed, deduped });
  });

  return { plan, changedCount, collisionCount };
}

// === 工具 #49：支票／合約繁中＆英文金融大寫金額與羅馬數字雙向換算（0% VPS） ===
const _ZH_DIGITS = ["零", "壹", "貳", "參", "肆", "伍", "陸", "柒", "捌", "玖"];
const _ZH_SMALL_UNITS = ["", "拾", "佰", "仟"];
const _ZH_BIG_UNITS = ["", "萬", "億"];

function _parseDecimalAmountStr(rawInput) {
  const clean = String(rawInput ?? "")
    .trim()
    .replace(/^(?:NT\$|US\$|HK\$|\$|￥|¥)/i, "")
    .replace(/[,\s_]+/g, "");
  if (!clean) throw new Error("請輸入金額數字（例如 123456.78）。");
  const m = clean.match(/^(-)?(\d+)(?:\.(\d+))?$/);
  if (!m) throw new Error("金額格式無效，請輸入純數字（可含千分位逗號與最多兩位小數）。");
  const neg = Boolean(m[1]);
  const intPart = m[2].replace(/^0+(?=\d)/, "");
  const rawDec = m[3] || "";
  if (intPart.length > 12) throw new Error("金額上限為 999,999,999,999.99（千億級）。");
  // 若超過 2 位小數，安全四捨五入至 2 位
  let decPadded = rawDec.slice(0, 2).padEnd(2, "0");
  let intBig = BigInt(intPart);
  if (rawDec.length > 2 && Number(rawDec[2]) >= 5) {
    let cents = Number(decPadded) + 1;
    if (cents >= 100) {
      intBig += 1n;
      cents = 0;
    }
    decPadded = String(cents).padStart(2, "0");
  }
  const finalIntStr = intBig.toString();
  if (finalIntStr.length > 12) throw new Error("四捨五入後金額超過千億上限。");
  return {
    neg: neg && (intBig > 0n || decPadded !== "00"),
    intStr: finalIntStr,
    jiao: Number(decPadded[0]),
    fen: Number(decPadded[1]),
  };
}

export function numberToZhFinancial(rawInput) {
  const { neg, intStr, jiao, fen } = _parseDecimalAmountStr(rawInput);
  const prefix = neg ? "負" : "";

  if (intStr === "0" && jiao === 0 && fen === 0) {
    return "零元整";
  }

  let zhInt = "";
  if (intStr !== "0") {
    // 由右至左每 4 位分節（個、萬、億）
    const groups = [];
    for (let end = intStr.length; end > 0; end -= 4) {
      groups.push(intStr.slice(Math.max(0, end - 4), end));
    }
    let needZeroAcrossGroup = false;
    for (let gIdx = groups.length - 1; gIdx >= 0; gIdx--) {
      const grp = groups[gIdx];
      const grpNum = Number(grp);
      if (grpNum === 0) {
        if (zhInt) needZeroAcrossGroup = true;
        continue;
      }
      // 若前一個較高節有非零值，且本節千位為 0 或跨過全零節，補一個「零」
      if (zhInt && (needZeroAcrossGroup || (grp.length === 4 && grp[0] === "0"))) {
        zhInt += "零";
      }
      needZeroAcrossGroup = false;
      let seg = "";
      let zeroPending = false;
      for (let i = 0; i < grp.length; i++) {
        const d = Number(grp[i]);
        const pos = grp.length - 1 - i;
        if (d === 0) {
          if (seg) zeroPending = true;
        } else {
          if (zeroPending) {
            seg += "零";
            zeroPending = false;
          }
          seg += _ZH_DIGITS[d] + _ZH_SMALL_UNITS[pos];
        }
      }
      zhInt += seg + _ZH_BIG_UNITS[gIdx];
    }
  }

  let out = prefix;
  if (zhInt) out += `${zhInt}元`;
  if (jiao === 0 && fen === 0) {
    out += "整";
  } else {
    if (jiao === 0) {
      if (zhInt) out += "零";
      out += `${_ZH_DIGITS[fen]}分`;
    } else if (fen === 0) {
      out += `${_ZH_DIGITS[jiao]}角整`;
    } else {
      out += `${_ZH_DIGITS[jiao]}角${_ZH_DIGITS[fen]}分`;
    }
  }
  return out;
}

const _EN_ONES = ["", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN", "ELEVEN", "TWELVE", "THIRTEEN", "FOURTEEN", "FIFTEEN", "SIXTEEN", "SEVENTEEN", "EIGHTEEN", "NINETEEN"];
const _EN_TENS = ["", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY"];
const _EN_SCALES = ["", "THOUSAND", "MILLION", "BILLION"];

function _enUnderThousand(n) {
  const parts = [];
  const h = Math.floor(n / 100);
  const rem = n % 100;
  if (h > 0) parts.push(`${_EN_ONES[h]} HUNDRED`);
  if (rem >= 20) {
    const t = Math.floor(rem / 10);
    const o = rem % 10;
    parts.push(o > 0 ? `${_EN_TENS[t]}-${_EN_ONES[o]}` : _EN_TENS[t]);
  } else if (rem > 0) {
    parts.push(_EN_ONES[rem]);
  }
  return parts.join(" ");
}

export function numberToEnFinancial(rawInput, currencyWord = "DOLLARS") {
  const { neg, intStr, jiao, fen } = _parseDecimalAmountStr(rawInput);
  const cents = jiao * 10 + fen;
  const cur = String(currencyWord || "DOLLARS").trim().toUpperCase() || "DOLLARS";
  const prefix = neg ? "MINUS " : "";

  let words = "";
  if (intStr === "0") {
    words = "ZERO";
  } else {
    const chunks = [];
    for (let end = intStr.length; end > 0; end -= 3) {
      chunks.push(Number(intStr.slice(Math.max(0, end - 3), end)));
    }
    const parts = [];
    for (let i = chunks.length - 1; i >= 0; i--) {
      if (chunks[i] === 0) continue;
      const chunkWords = _enUnderThousand(chunks[i]);
      parts.push(_EN_SCALES[i] ? `${chunkWords} ${_EN_SCALES[i]}` : chunkWords);
    }
    words = parts.join(" ");
  }

  if (cents === 0) {
    return `${prefix}${words} ${cur} ONLY`;
  }
  const centsWords = _enUnderThousand(cents);
  return `${prefix}${words} ${cur} AND ${centsWords} ${cents === 1 ? "CENT" : "CENTS"} ONLY`;
}

const _ROMAN_TABLE = [
  [1000, "M"], [900, "CM"], [500, "D"], [400, "CD"],
  [100, "C"], [90, "XC"], [50, "L"], [40, "XL"],
  [10, "X"], [9, "IX"], [5, "V"], [4, "IV"], [1, "I"],
];

export function arabicToRoman(rawNum) {
  const n = Number(String(rawNum ?? "").trim());
  if (!Number.isInteger(n) || n < 1 || n > 3999) {
    throw new Error("羅馬數字轉換僅支援 1 至 3999 的整數。");
  }
  let rem = n;
  let out = "";
  for (const [val, sym] of _ROMAN_TABLE) {
    while (rem >= val) {
      out += sym;
      rem -= val;
    }
  }
  return out;
}

export function romanToArabic(rawStr) {
  const s = String(rawStr ?? "").trim().toUpperCase();
  if (!s || !/^[MDCLXVI]+$/.test(s)) {
    throw new Error("請輸入合法的羅馬數字（僅限 I, V, X, L, C, D, M）。");
  }
  const map = { I: 1, V: 5, X: 10, L: 50, C: 100, D: 500, M: 1000 };
  let total = 0;
  for (let i = 0; i < s.length; i++) {
    const cur = map[s[i]];
    const nxt = i + 1 < s.length ? map[s[i + 1]] : 0;
    total += cur < nxt ? -cur : cur;
  }
  if (total < 1 || total > 3999 || arabicToRoman(total) !== s) {
    throw new Error(`「${s}」不是標準格式的羅馬數字（例：IV、XLII、MMXXVI）。`);
  }
  return total;
}

// === 工具 #50：離線資料統計分析與直方圖分箱引擎（0% VPS） ===
export function parseNumericSeries(rawText) {
  const tokens = String(rawText || "")
    .split(/[\s,;\t|\r\n]+/)
    .map((t) => t.trim())
    .filter(Boolean);
  const values = [];
  let skipped = 0;
  for (const tok of tokens) {
    const cleaned = tok.replace(/^(?:NT\$|US\$|HK\$|\$|￥|¥)/i, "").replace(/%$/, "").replace(/,/g, "");
    if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(cleaned)) {
      skipped++;
      continue;
    }
    const n = Number(cleaned);
    if (Number.isFinite(n)) values.push(n);
    else skipped++;
  }
  return { values, skipped };
}

function _percentileSorted(sorted, p) {
  if (!sorted.length) return 0;
  if (sorted.length === 1) return sorted[0];
  const idx = (p / 100) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo];
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
}

export function computeDescriptiveStats(rawValues, desiredBins = 0) {
  const values = (Array.isArray(rawValues) ? rawValues : []).map(Number).filter(Number.isFinite);
  if (values.length === 0) {
    throw new Error("未偵測到任何有效數值，請貼入至少 1 筆數字（支援空白、逗號或換行分隔）。");
  }
  const n = values.length;
  const sorted = [...values].sort((a, b) => a - b);
  const sum = values.reduce((a, b) => a + b, 0);
  const mean = sum / n;
  const sqDiffSum = values.reduce((acc, v) => acc + (v - mean) ** 2, 0);
  const variancePop = sqDiffSum / n;
  const stdPop = Math.sqrt(variancePop);
  const varianceSample = n > 1 ? sqDiffSum / (n - 1) : 0;
  const stdSample = Math.sqrt(varianceSample);

  const min = sorted[0];
  const max = sorted[n - 1];
  const range = max - min;
  const q1 = _percentileSorted(sorted, 25);
  const median = _percentileSorted(sorted, 50);
  const q3 = _percentileSorted(sorted, 75);
  const iqr = q3 - q1;
  const p90 = _percentileSorted(sorted, 90);
  const p95 = _percentileSorted(sorted, 95);
  const p99 = _percentileSorted(sorted, 99);

  // 計算眾數（僅出現次數 >= 2 時列出，最多回傳 5 個）
  const freq = new Map();
  let maxFreq = 0;
  for (const v of sorted) {
    const c = (freq.get(v) || 0) + 1;
    freq.set(v, c);
    if (c > maxFreq) maxFreq = c;
  }
  const modes =
    maxFreq >= 2
      ? [...freq.entries()]
          .filter(([, c]) => c === maxFreq)
          .map(([v]) => v)
          .slice(0, 5)
      : [];

  // Tukey 1.5x IQR 離群值偵測
  const lowerFence = q1 - 1.5 * iqr;
  const upperFence = q3 + 1.5 * iqr;
  const outliers = iqr > 0 ? sorted.filter((v) => v < lowerFence || v > upperFence) : [];

  // 直方圖分箱（Sturges 公式自動決定 4–14 組）
  const binCount =
    desiredBins >= 2 && desiredBins <= 24
      ? Math.trunc(desiredBins)
      : Math.max(4, Math.min(14, Math.ceil(Math.log2(n) + 1)));
  const bins = [];
  if (range === 0) {
    bins.push({ start: min, end: max, count: n });
  } else {
    const step = range / binCount;
    for (let i = 0; i < binCount; i++) {
      bins.push({ start: min + i * step, end: i === binCount - 1 ? max : min + (i + 1) * step, count: 0 });
    }
    for (const v of sorted) {
      let bIdx = Math.floor((v - min) / step);
      if (bIdx >= binCount) bIdx = binCount - 1;
      if (bIdx < 0) bIdx = 0;
      bins[bIdx].count++;
    }
  }

  return {
    count: n,
    sum,
    mean,
    median,
    modes,
    modeFreq: maxFreq >= 2 ? maxFreq : 0,
    min,
    max,
    range,
    variancePop,
    stdPop,
    varianceSample,
    stdSample,
    q1,
    q3,
    iqr,
    p90,
    p95,
    p99,
    outliers,
    bins,
  };
}

// === 工具 #51：離線萬用單位換算引擎（長度／重量／面積含臺灣坪與臺斤／溫度／速度／體積，0% VPS） ===
export const UNIT_GROUPS = {
  length: {
    label: "長度",
    units: [
      { id: "mm", name: "毫米 (mm)", factor: 0.001 },
      { id: "cm", name: "公分 (cm)", factor: 0.01 },
      { id: "m", name: "公尺 (m)", factor: 1 },
      { id: "km", name: "公里 (km)", factor: 1000 },
      { id: "in", name: "英吋 (in)", factor: 0.0254 },
      { id: "ft", name: "英尺 (ft)", factor: 0.3048 },
      { id: "tw_chi", name: "臺尺 (尺)", factor: 10 / 33 },
      { id: "mi", name: "英里 (mi)", factor: 1609.344 },
    ],
  },
  weight: {
    label: "重量",
    units: [
      { id: "mg", name: "毫克 (mg)", factor: 0.000001 },
      { id: "g", name: "公克 (g)", factor: 0.001 },
      { id: "kg", name: "公斤 (kg)", factor: 1 },
      { id: "tw_jin", name: "臺斤 (斤)", factor: 0.6 },
      { id: "oz", name: "盎司 (oz)", factor: 0.028349523125 },
      { id: "lb", name: "磅 (lb)", factor: 0.45359237 },
      { id: "t", name: "公噸 (t)", factor: 1000 },
    ],
  },
  area: {
    label: "面積",
    units: [
      { id: "m2", name: "平方公尺 (m²)", factor: 1 },
      { id: "ping", name: "臺灣坪 (坪)", factor: 400 / 121 },
      { id: "ft2", name: "平方英尺 (ft²)", factor: 0.09290304 },
      { id: "ha", name: "公頃 (ha)", factor: 10000 },
      { id: "km2", name: "平方公里 (km²)", factor: 1000000 },
    ],
  },
  temp: {
    label: "溫度",
    units: [
      { id: "c", name: "攝氏 (°C)" },
      { id: "f", name: "華氏 (°F)" },
      { id: "k", name: "克氏絕對溫度 (K)" },
    ],
  },
  speed: {
    label: "速度",
    units: [
      { id: "mps", name: "公尺/秒 (m/s)", factor: 1 },
      { id: "kmh", name: "公里/小時 (km/h)", factor: 1 / 3.6 },
      { id: "mph", name: "英里/小時 (mph)", factor: 0.44704 },
      { id: "knot", name: "節 (knot)", factor: 1852 / 3600 },
    ],
  },
  volume: {
    label: "體積容量",
    units: [
      { id: "ml", name: "毫升 (mL / cc)", factor: 0.001 },
      { id: "l", name: "公升 (L)", factor: 1 },
      { id: "cup", name: "美制量杯 (cup)", factor: 0.2365882365 },
      { id: "floz", name: "美制液盎司 (fl oz)", factor: 0.0295735295625 },
      { id: "gal", name: "美制加侖 (gal)", factor: 3.785411784 },
    ],
  },
};

export function convertUnitAll(groupKey, fromUnitId, rawVal) {
  const grp = UNIT_GROUPS[groupKey];
  if (!grp) throw new Error(`不支援的單位分類：${groupKey}`);
  const val = Number(String(rawVal ?? "").trim().replace(/,/g, ""));
  if (!Number.isFinite(val)) throw new Error("請輸入有效的數值。");

  if (groupKey === "temp") {
    let c;
    if (fromUnitId === "c") c = val;
    else if (fromUnitId === "f") c = ((val - 32) * 5) / 9;
    else if (fromUnitId === "k") c = val - 273.15;
    else throw new Error(`不支援的溫度單位：${fromUnitId}`);
    if (c < -273.15001) throw new Error("溫度不可低於絕對零度（-273.15°C / 0 K）。");
    const vals = { c, f: (c * 9) / 5 + 32, k: c + 273.15 };
    return grp.units.map((u) => ({ id: u.id, name: u.name, value: Number(vals[u.id].toFixed(6)) }));
  }

  const src = grp.units.find((u) => u.id === fromUnitId);
  if (!src) throw new Error(`不支援的來源單位：${fromUnitId}`);
  const baseVal = val * src.factor;
  return grp.units.map((u) => ({
    id: u.id,
    name: u.name,
    value: Number((baseVal / u.factor).toPrecision(10)),
  }));
}

// === 工具 #52：離線 cURL → JS fetch / Python httpx 轉換器＋HTTP 狀態碼速查（0% VPS） ===
function _tokenizeShellArgs(raw) {
  const cleaned = String(raw || "").replace(/\\\r?\n/g, " ").trim();
  const tokens = [];
  let cur = "";
  let quote = null;
  let hasToken = false;
  for (let i = 0; i < cleaned.length; i++) {
    const ch = cleaned[i];
    if (quote === "'") {
      if (ch === "'") quote = null;
      else cur += ch;
      continue;
    }
    if (quote === '"') {
      if (ch === "\\" && i + 1 < cleaned.length && ['"', "\\", "$", "`"].includes(cleaned[i + 1])) {
        cur += cleaned[++i];
      } else if (ch === '"') {
        quote = null;
      } else {
        cur += ch;
      }
      continue;
    }
    if (ch === "'" || ch === '"') {
      quote = ch;
      hasToken = true;
    } else if (ch === "\\" && i + 1 < cleaned.length) {
      cur += cleaned[++i];
      hasToken = true;
    } else if (/\s/.test(ch)) {
      if (hasToken) {
        tokens.push(cur);
        cur = "";
        hasToken = false;
      }
    } else {
      cur += ch;
      hasToken = true;
    }
  }
  if (hasToken) tokens.push(cur);
  return tokens;
}

export function parseCurlCommand(rawCmd) {
  const tokens = _tokenizeShellArgs(rawCmd);
  if (!tokens.length) throw new Error("請貼入 cURL 指令（例如 curl -X POST https://api.example.com）。");
  let idx = tokens[0].toLowerCase() === "curl" ? 1 : 0;
  let method = "";
  let url = "";
  const headers = {};
  const dataParts = [];
  let basicAuth = "";

  while (idx < tokens.length) {
    const t = tokens[idx++];
    if (t === "-X" || t === "--request") {
      method = String(tokens[idx++] || "GET").toUpperCase();
    } else if (t === "-H" || t === "--header") {
      const hLine = String(tokens[idx++] || "");
      const sep = hLine.indexOf(":");
      if (sep > 0) {
        headers[hLine.slice(0, sep).trim()] = hLine.slice(sep + 1).trim();
      }
    } else if (t === "-b" || t === "--cookie") {
      headers["Cookie"] = String(tokens[idx++] || "");
    } else if (t === "-A" || t === "--user-agent") {
      headers["User-Agent"] = String(tokens[idx++] || "");
    } else if (t === "-u" || t === "--user") {
      basicAuth = String(tokens[idx++] || "");
    } else if (["-d", "--data", "--data-raw", "--data-binary", "--data-urlencode"].includes(t)) {
      dataParts.push(String(tokens[idx++] || ""));
    } else if (t === "--url") {
      url = String(tokens[idx++] || "");
    } else if (t === "-G" || t === "--get") {
      method = "GET";
    } else if (t === "-I" || t === "--head") {
      method = "HEAD";
    } else if (t.startsWith("http://") || t.startsWith("https://")) {
      url = t;
    } else if (!t.startsWith("-") && !url && t.includes(".")) {
      url = `https://${t}`;
    }
  }

  if (!url) throw new Error("未在 cURL 指令中偵測到有效的目標網址（http:// 或 https://）。");
  const body = dataParts.length ? dataParts.join("&") : null;
  const finalMethod = method || (body !== null ? "POST" : "GET");
  let jsonBody = null;
  if (body !== null) {
    try {
      jsonBody = JSON.parse(body);
    } catch {
      jsonBody = null;
    }
  }
  return { method: finalMethod, url, headers, body, jsonBody, basicAuth };
}

export function curlToFetchCode(parsed) {
  const opts = { method: parsed.method };
  const hdrs = { ...parsed.headers };
  if (parsed.basicAuth && !Object.keys(hdrs).some((k) => k.toLowerCase() === "authorization")) {
    hdrs["Authorization"] = `Basic <base64(${parsed.basicAuth})>`;
  }
  if (Object.keys(hdrs).length) opts.headers = hdrs;
  const lines = [`const res = await fetch(${JSON.stringify(parsed.url)}, {`];
  lines.push(`  method: ${JSON.stringify(opts.method)},`);
  if (opts.headers) {
    lines.push(`  headers: ${JSON.stringify(opts.headers, null, 2).replace(/\n/g, "\n  ")},`);
  }
  if (parsed.jsonBody !== null) {
    lines.push(`  body: JSON.stringify(${JSON.stringify(parsed.jsonBody, null, 2).replace(/\n/g, "\n  ")}),`);
  } else if (parsed.body !== null) {
    lines.push(`  body: ${JSON.stringify(parsed.body)},`);
  }
  lines.push("});");
  lines.push("const data = await res.json();");
  lines.push("console.log(res.status, data);");
  return lines.join("\n");
}

function _toPyLiteral(val, indent = 0) {
  const pad = " ".repeat(indent);
  if (val === null) return "None";
  if (typeof val === "boolean") return val ? "True" : "False";
  if (typeof val === "number") return String(val);
  if (typeof val === "string") return JSON.stringify(val);
  if (Array.isArray(val)) {
    if (!val.length) return "[]";
    const items = val.map((x) => `${pad}  ${_toPyLiteral(x, indent + 2)}`);
    return `[\n${items.join(",\n")}\n${pad}]`;
  }
  const entries = Object.entries(val);
  if (!entries.length) return "{}";
  const items = entries.map(([k, v]) => `${pad}  ${JSON.stringify(k)}: ${_toPyLiteral(v, indent + 2)}`);
  return `{\n${items.join(",\n")}\n${pad}}`;
}

export function curlToPythonHttpxCode(parsed) {
  const lines = ["import httpx", ""];
  const args = [`    ${JSON.stringify(parsed.method)},`, `    ${JSON.stringify(parsed.url)},`];
  if (Object.keys(parsed.headers).length) {
    args.push(`    headers=${_toPyLiteral(parsed.headers, 4)},`);
  }
  if (parsed.basicAuth) {
    const [u, ...rest] = parsed.basicAuth.split(":");
    args.push(`    auth=(${JSON.stringify(u)}, ${JSON.stringify(rest.join(":"))}),`);
  }
  if (parsed.jsonBody !== null) {
    args.push(`    json=${_toPyLiteral(parsed.jsonBody, 4)},`);
  } else if (parsed.body !== null) {
    args.push(`    content=${JSON.stringify(parsed.body)},`);
  }
  lines.push("resp = httpx.request(");
  lines.push(...args);
  lines.push("    timeout=30.0,");
  lines.push(")");
  lines.push("print(resp.status_code, resp.text)");
  return lines.join("\n");
}

const _HTTP_REF_ENTRIES = [
  { code: "200", title: "OK", desc: "請求成功，伺服器已回傳預期內容。" },
  { code: "201", title: "Created", desc: "已成功建立新資源（常見於 POST 新增）。" },
  { code: "202", title: "Accepted", desc: "已接受請求並進入背景佇列非同步處理（如 LiteBox 轉檔任務）。" },
  { code: "204", title: "No Content", desc: "請求成功但無回應主體（常見於 DELETE）。" },
  { code: "301", title: "Moved Permanently", desc: "永久重導向至新網址（會快取）。" },
  { code: "302", title: "Found", desc: "暫時重導向。" },
  { code: "304", title: "Not Modified", desc: "資源未變更，瀏覽器可直接沿用快取。" },
  { code: "400", title: "Bad Request", desc: "參數格式錯誤或副檔名／檔案內容不合法。" },
  { code: "401", title: "Unauthorized", desc: "未登入、Session 過期或 API Key 驗證失敗。" },
  { code: "403", title: "Forbidden", desc: "已認證但權限不足（或 CSRF Origin 驗證失敗）。" },
  { code: "404", title: "Not Found", desc: "找不到目標路由或資源（可能已過期刪除）。" },
  { code: "413", title: "Payload Too Large", desc: "上傳檔案超過伺服器或反向代理（如 Nginx client_max_body_size）上限。" },
  { code: "429", title: "Too Many Requests", desc: "觸發速率限制／限流或每日配額上限，請參考 Retry-After 標頭稍後重試。" },
  { code: "500", title: "Internal Server Error", desc: "伺服器內部未預期例外。" },
  { code: "502", title: "Bad Gateway", desc: "反向代理無法連線至上游服務或上游逾時崩潰。" },
  { code: "503", title: "Service Unavailable", desc: "服務暫時過載、佇列滿載或記憶體保護觸發。" },
  { code: "504", title: "Gateway Timeout", desc: "反向代理等待上游回應逾時（建議調高 proxy_read_timeout）。" },
  { code: "507", title: "Insufficient Storage", desc: "伺服器可用磁碟空間或暫存容量不足。" },
];

export function searchHttpStatusRef(query = "") {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return _HTTP_REF_ENTRIES;
  return _HTTP_REF_ENTRIES.filter(
    (e) => e.code.includes(q) || e.title.toLowerCase().includes(q) || e.desc.toLowerCase().includes(q)
  );
}

// === 工具 #53：離線房貸本息／本金攤還表（含寬限期）與定期定額複利試算引擎（0% VPS） ===
export function computeLoanSchedule({
  principal = 10_000_000,
  annualRatePct = 2.2,
  years = 30,
  graceYears = 0,
  method = "equal_payment", // equal_payment | equal_principal
} = {}) {
  const P = Number(principal);
  const rAnnual = Number(annualRatePct);
  const y = Math.trunc(Number(years));
  const gY = Math.trunc(Number(graceYears || 0));
  if (!Number.isFinite(P) || P <= 0 || P > 1e12) throw new Error("貸款總額須大於 0。");
  if (!Number.isFinite(rAnnual) || rAnnual < 0 || rAnnual > 60) throw new Error("年利率須介於 0% 至 60%。");
  if (!Number.isFinite(y) || y < 1 || y > 50) throw new Error("貸款年期須介於 1 至 50 年。");
  if (!Number.isFinite(gY) || gY < 0 || gY >= y) throw new Error("寬限期年數須小於總貸款年期。");

  const totalMonths = y * 12;
  const graceMonths = gY * 12;
  const repayMonths = totalMonths - graceMonths;
  const r = rAnnual / 100 / 12;
  const isEqualPrincipal = method === "equal_principal";

  let balance = P;
  let totalInterest = 0;
  let totalPaid = 0;
  const schedule = [];

  // 預先計算本息平均（寬限期後）固定月付金
  let fixedPayment = 0;
  if (!isEqualPrincipal) {
    if (r === 0) {
      fixedPayment = P / repayMonths;
    } else {
      const factor = (1 + r) ** repayMonths;
      fixedPayment = (P * r * factor) / (factor - 1);
    }
  }
  const fixedPrincipal = P / repayMonths;

  for (let m = 1; m <= totalMonths; m++) {
    const interest = balance * r;
    let princPaid = 0;
    let payment = 0;
    if (m <= graceMonths) {
      princPaid = 0;
      payment = interest;
    } else if (isEqualPrincipal) {
      princPaid = m === totalMonths ? balance : Math.min(balance, fixedPrincipal);
      payment = princPaid + interest;
    } else {
      if (m === totalMonths) {
        princPaid = balance;
        payment = princPaid + interest;
      } else {
        payment = fixedPayment;
        princPaid = Math.min(balance, Math.max(0, payment - interest));
      }
    }
    balance = Math.max(0, balance - princPaid);
    totalInterest += interest;
    totalPaid += payment;
    schedule.push({
      month: m,
      payment: Math.round(payment),
      principal: Math.round(princPaid),
      interest: Math.round(interest),
      balance: Math.round(balance),
    });
  }

  const graceMonthly = graceMonths > 0 ? schedule[0].payment : 0;
  const firstRepayMonthly = schedule[graceMonths]?.payment || 0;
  const lastRepayMonthly = schedule[schedule.length - 1]?.payment || 0;

  return {
    method: isEqualPrincipal ? "equal_principal" : "equal_payment",
    principal: Math.round(P),
    annualRatePct: rAnnual,
    totalMonths,
    graceMonths,
    graceMonthly,
    firstRepayMonthly,
    lastRepayMonthly,
    totalInterest: Math.round(totalInterest),
    totalPaid: Math.round(totalPaid),
    schedule,
  };
}

export function buildLoanScheduleCsv(res) {
  const lines = ["\uFEFF期數(月),本期應繳總額,償還本金,支付利息,剩餘本金"];
  for (const row of res.schedule || []) {
    lines.push(`${row.month},${row.payment},${row.principal},${row.interest},${row.balance}`);
  }
  return `${lines.join("\n")}\n`;
}

export function computeCompoundGrowth({
  initial = 100_000,
  monthlyAdd = 10_000,
  annualRatePct = 7,
  years = 20,
} = {}) {
  const p0 = Number(initial || 0);
  const add = Number(monthlyAdd || 0);
  const rate = Number(annualRatePct || 0);
  const y = Math.trunc(Number(years || 0));
  if (!Number.isFinite(p0) || p0 < 0) throw new Error("初始本金不可為負數。");
  if (!Number.isFinite(add) || add < 0) throw new Error("每月定期投入不可為負數。");
  if (!Number.isFinite(rate) || rate < -50 || rate > 100) throw new Error("預期年化報酬率須介於 -50% 至 100%。");
  if (!Number.isFinite(y) || y < 1 || y > 80) throw new Error("投資年數須介於 1 至 80 年。");

  const r = rate / 100 / 12;
  let bal = p0;
  const months = y * 12;
  for (let m = 1; m <= months; m++) {
    bal = bal * (1 + r) + add;
  }
  const totalContributed = p0 + add * months;
  const totalGain = bal - totalContributed;
  const roiPct = totalContributed > 0 ? (totalGain / totalContributed) * 100 : 0;
  return {
    finalAmount: Math.round(bal),
    totalContributed: Math.round(totalContributed),
    totalGain: Math.round(totalGain),
    roiPct: Number(roiPct.toFixed(2)),
    years: y,
  };
}

// === 工具 #56：離線 SQL / XML / HTML / CSS 格式化與安全壓縮引擎（0% VPS） ===
function _protectQuotedStrings(src, allowSingle = true) {
  const tokens = [];
  let out = "";
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === '"' || (allowSingle && ch === "'")) {
      const q = ch;
      let j = i + 1;
      while (j < src.length) {
        if (src[j] === "\\" && j + 1 < src.length) {
          j += 2;
          continue;
        }
        if (src[j] === q) {
          // SQL 雙單引號跳脫 ''
          if (q === "'" && src[j + 1] === "'") {
            j += 2;
            continue;
          }
          j++;
          break;
        }
        j++;
      }
      const key = `__LBX_STR_${tokens.length}__`;
      tokens.push(src.slice(i, j));
      out += key;
      i = j;
    } else {
      out += ch;
      i++;
    }
  }
  return { masked: out, tokens };
}

function _restoreQuotedStrings(str, tokens) {
  return str.replace(/__LBX_STR_(\d+)__/g, (_, idx) => tokens[Number(idx)] ?? "");
}

const _SQL_MAJOR_CLAUSES = [
  "LEFT OUTER JOIN",
  "RIGHT OUTER JOIN",
  "FULL OUTER JOIN",
  "INNER JOIN",
  "LEFT JOIN",
  "RIGHT JOIN",
  "CROSS JOIN",
  "GROUP BY",
  "ORDER BY",
  "INSERT INTO",
  "DELETE FROM",
  "UNION ALL",
  "SELECT",
  "FROM",
  "WHERE",
  "HAVING",
  "LIMIT",
  "OFFSET",
  "VALUES",
  "UPDATE",
  "SET",
  "JOIN",
  "UNION",
];

const _SQL_KEYWORDS_UPPER = [
  ..._SQL_MAJOR_CLAUSES,
  "AND",
  "OR",
  "ON",
  "AS",
  "IN",
  "NOT",
  "NULL",
  "IS",
  "LIKE",
  "BETWEEN",
  "CASE",
  "WHEN",
  "THEN",
  "ELSE",
  "END",
  "DISTINCT",
  "ASC",
  "DESC",
  "CREATE",
  "TABLE",
  "INDEX",
  "PRIMARY",
  "KEY",
];

export function formatSqlSafe(rawSql) {
  const src = String(rawSql || "").trim();
  if (!src) return "";
  const { masked, tokens } = _protectQuotedStrings(src, true);
  let s = masked.replace(/\s+/g, " ").trim();
  for (const kw of _SQL_KEYWORDS_UPPER) {
    const re = new RegExp(`\\b${kw.replace(/\s+/g, "\\s+")}\\b`, "gi");
    s = s.replace(re, kw);
  }
  for (const clause of _SQL_MAJOR_CLAUSES) {
    const re = new RegExp(`\\s+\\b(${clause.replace(/\s+/g, "\\s+")})\\b`, "g");
    s = s.replace(re, "\n$1");
  }
  s = s.replace(/\s+\b(AND|OR)\b/g, "\n  $1");
  s = s.replace(/,\s*/g, ",\n  ");
  return _restoreQuotedStrings(s, tokens).trim();
}

export function minifySqlSafe(rawSql) {
  const src = String(rawSql || "").trim();
  if (!src) return "";
  const { masked, tokens } = _protectQuotedStrings(src, true);
  const compact = masked
    .replace(/--[^\r\n]*/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\s+/g, " ")
    .replace(/\s*([(),;])\s*/g, "$1")
    .trim();
  return _restoreQuotedStrings(compact, tokens);
}

const _HTML_VOID_TAGS = new Set([
  "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
]);

export function formatXmlHtmlSafe(rawCode, indentSize = 2) {
  const src = String(rawCode || "").trim();
  if (!src) return "";
  const padUnit = " ".repeat(Math.max(2, Math.min(4, Number(indentSize) || 2)));
  const parts = src
    .replace(/>\s+</g, "><")
    .split(/(<[^>]+>)/g)
    .map((p) => p.trim())
    .filter(Boolean);

  const lines = [];
  let depth = 0;
  for (const part of parts) {
    if (part.startsWith("</")) {
      depth = Math.max(0, depth - 1);
      lines.push(`${padUnit.repeat(depth)}${part}`);
    } else if (part.startsWith("<?") || part.startsWith("<!") || part.endsWith("/>")) {
      lines.push(`${padUnit.repeat(depth)}${part}`);
    } else if (part.startsWith("<")) {
      const m = /^<([a-zA-Z0-9:_-]+)/.exec(part);
      const tag = m ? m[1].toLowerCase() : "";
      lines.push(`${padUnit.repeat(depth)}${part}`);
      if (tag && !_HTML_VOID_TAGS.has(tag)) depth++;
    } else {
      lines.push(`${padUnit.repeat(depth)}${part}`);
    }
  }
  return lines.join("\n");
}

export function formatCssSafe(rawCss) {
  const src = String(rawCss || "").trim();
  if (!src) return "";
  const { masked, tokens } = _protectQuotedStrings(src, true);
  let s = masked
    .replace(/\/\*[\s\S]*?\*\//g, (m) => `\n${m}\n`)
    .replace(/\s+/g, " ")
    .replace(/\s*\{\s*/g, " {\n")
    .replace(/\s*;\s*/g, ";\n")
    .replace(/\s*\}\s*/g, "\n}\n");

  let depth = 0;
  const out = [];
  for (const rawLine of s.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.startsWith("}")) depth = Math.max(0, depth - 1);
    out.push(`${"  ".repeat(depth)}${line}`);
    if (line.endsWith("{")) depth++;
  }
  return _restoreQuotedStrings(out.join("\n"), tokens);
}

export function minifyCssSafe(rawCss) {
  const src = String(rawCss || "").trim();
  if (!src) return "";
  const { masked, tokens } = _protectQuotedStrings(src, true);
  const compact = masked
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\s+/g, " ")
    .replace(/\s*([{}:;,>+~])\s*/g, "$1")
    .replace(/;}/g, "}")
    .trim();
  return _restoreQuotedStrings(compact, tokens);
}

// === 工具 #57：純 JS FIPS 180-4 SHA-256 / RFC 2104 HMAC-SHA256 ＋ RFC 9562 UUID v7 / v4 / ULID / NanoID（0% VPS，支援純 HTTP 內網） ===
const _SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

function _utf8BytesPure(str) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(String(str ?? ""));
  const enc = unescape(encodeURIComponent(String(str ?? "")));
  const out = new Uint8Array(enc.length);
  for (let i = 0; i < enc.length; i++) out[i] = enc.charCodeAt(i);
  return out;
}

export function sha256BytesPure(input) {
  const data = input instanceof Uint8Array ? input : _utf8BytesPure(input);
  const bitLenHi = Math.floor((data.length * 8) / 0x100000000);
  const bitLenLo = (data.length * 8) >>> 0;
  const paddedLen = Math.ceil((data.length + 9) / 64) * 64;
  const buf = new Uint8Array(paddedLen);
  buf.set(data);
  buf[data.length] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;
  const w = new Uint32Array(64);
  const rotr = (x, n) => ((x >>> n) | (x << (32 - n))) >>> 0;

  for (let off = 0; off < paddedLen; off += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(off + i * 4, false);
    for (let i = 16; i < 64; i++) {
      const s0 = (rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3)) >>> 0;
      const s1 = (rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10)) >>> 0;
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const S1 = (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) >>> 0;
      const ch = ((e & f) ^ (~e & g)) >>> 0;
      const t1 = (h + S1 + ch + _SHA256_K[i] + w[i]) >>> 0;
      const S0 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) >>> 0;
      const maj = ((a & b) ^ (a & c) ^ (b & c)) >>> 0;
      const t2 = (S0 + maj) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0;
      d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
  }

  const digest = new Uint8Array(32);
  const dv = new DataView(digest.buffer);
  [h0, h1, h2, h3, h4, h5, h6, h7].forEach((val, idx) => dv.setUint32(idx * 4, val, false));
  return digest;
}

function _bytesToBase64Pure(u8) {
  const alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  let out = "";
  for (let i = 0; i < u8.length; i += 3) {
    const a = u8[i];
    const b = i + 1 < u8.length ? u8[i + 1] : 0;
    const c = i + 2 < u8.length ? u8[i + 2] : 0;
    const triple = (a << 16) | (b << 8) | c;
    out += alpha[(triple >>> 18) & 63];
    out += alpha[(triple >>> 12) & 63];
    out += i + 1 < u8.length ? alpha[(triple >>> 6) & 63] : "=";
    out += i + 2 < u8.length ? alpha[triple & 63] : "=";
  }
  return out;
}

export function computeHmacSha256Pure(keyInput, msgInput) {
  const keyRaw = keyInput instanceof Uint8Array ? keyInput : _utf8BytesPure(keyInput);
  const msgRaw = msgInput instanceof Uint8Array ? msgInput : _utf8BytesPure(msgInput);
  const blockKey = new Uint8Array(64);
  if (keyRaw.length > 64) {
    blockKey.set(sha256BytesPure(keyRaw));
  } else {
    blockKey.set(keyRaw);
  }
  const ipad = new Uint8Array(64 + msgRaw.length);
  const opad = new Uint8Array(64 + 32);
  for (let i = 0; i < 64; i++) {
    ipad[i] = blockKey[i] ^ 0x36;
    opad[i] = blockKey[i] ^ 0x5c;
  }
  ipad.set(msgRaw, 64);
  opad.set(sha256BytesPure(ipad), 64);
  const mac = sha256BytesPure(opad);
  const hex = [...mac].map((b) => b.toString(16).padStart(2, "0")).join("");
  return { hex, base64: _bytesToBase64Pure(mac), bytes: mac };
}

function _randomBytesSafe(n) {
  const u8 = new Uint8Array(n);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(u8);
  } else {
    for (let i = 0; i < n; i++) u8[i] = Math.floor(Math.random() * 256);
  }
  return u8;
}

function _formatUuidBytes(u8) {
  const h = [...u8].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20, 32)}`;
}

/** 產生 RFC 9562 標準時間排序 UUID v7（48-bit 毫秒時間戳 + 74-bit 加密隨機數）。 */
export function generateUuidV7(nowMs = Date.now()) {
  const ts = Math.max(0, Math.floor(Number(nowMs) || Date.now()));
  const u8 = _randomBytesSafe(16);
  u8[0] = Math.floor(ts / 0x10000000000) & 0xff;
  u8[1] = Math.floor(ts / 0x100000000) & 0xff;
  u8[2] = (ts >>> 24) & 0xff;
  u8[3] = (ts >>> 16) & 0xff;
  u8[4] = (ts >>> 8) & 0xff;
  u8[5] = ts & 0xff;
  u8[6] = (u8[6] & 0x0f) | 0x70; // version 7
  u8[8] = (u8[8] & 0x3f) | 0x80; // RFC 4122/9562 variant 10xx
  return _formatUuidBytes(u8);
}

export function generateUuidV4() {
  const u8 = _randomBytesSafe(16);
  u8[6] = (u8[6] & 0x0f) | 0x40;
  u8[8] = (u8[8] & 0x3f) | 0x80;
  return _formatUuidBytes(u8);
}

const _CROCKFORD_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";

export function generateUlid(nowMs = Date.now()) {
  let ts = Math.max(0, Math.floor(Number(nowMs) || Date.now()));
  const timeChars = new Array(10);
  for (let i = 9; i >= 0; i--) {
    timeChars[i] = _CROCKFORD_B32[ts % 32];
    ts = Math.floor(ts / 32);
  }
  const rnd = _randomBytesSafe(16);
  let rndStr = "";
  for (let i = 0; i < 16; i++) rndStr += _CROCKFORD_B32[rnd[i] & 31];
  return timeChars.join("") + rndStr;
}

const _NANOID_ALPHA = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-";

export function generateNanoId(length = 21) {
  const len = Math.max(8, Math.min(64, Math.trunc(Number(length) || 21)));
  const rnd = _randomBytesSafe(len);
  let out = "";
  for (let i = 0; i < len; i++) out += _NANOID_ALPHA[rnd[i] & 63];
  return out;
}

// === 工具 #58：多人旅遊／聚餐最小轉帳路徑分帳結算引擎（0% VPS） ===
export function parseSplitBillLines(rawText) {
  const lines = String(rawText || "").split(/\r?\n/);
  const records = [];
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const parts = line.includes("|")
      ? line.split("|").map((s) => s.trim())
      : line.includes("\t")
      ? line.split("\t").map((s) => s.trim())
      : line.split(/[,，]/).map((s) => s.trim());
    const name = parts[0] || "";
    if (!name) continue;
    const amtRaw = (parts[1] || "0").replace(/^(?:NT\$|US\$|\$|￥|¥)/i, "").replace(/,/g, "");
    const amount = Number(amtRaw);
    if (!Number.isFinite(amount) || amount < 0) {
      throw new Error(`「${name}」的金額格式無效：${parts[1] || ""}`);
    }
    records.push({ name, amount, memo: parts[2] || "" });
  }
  return records;
}

export function computeMinSettlementTransfers(records, opts = {}) {
  const list = Array.isArray(records) ? records : [];
  const serviceFeePct = Math.max(0, Math.min(30, Number(opts.serviceFeePct) || 0));
  const paidMap = new Map();

  for (const r of list) {
    const name = String(r.name || "").trim();
    if (!name) continue;
    const amt = Math.max(0, Number(r.amount) || 0);
    paidMap.set(name, (paidMap.get(name) || 0) + amt);
  }
  if (paidMap.size < 2) {
    throw new Error("至少需要 2 位參與者才能進行分帳結算（未墊付者金額填 0 即可）。");
  }

  // 以分（cent）或整數為精算單位，避免浮點誤差
  const multiplier = 1 + serviceFeePct / 100;
  const people = [...paidMap.entries()].map(([name, rawPaid]) => ({
    name,
    paid: Math.round(rawPaid * multiplier * 100) / 100,
  }));
  const totalAmount = Math.round(people.reduce((s, p) => s + p.paid, 0) * 100) / 100;
  const perPerson = Math.round((totalAmount / people.length) * 100) / 100;

  const balances = people.map((p) => ({
    name: p.name,
    paid: p.paid,
    net: Math.round((p.paid - perPerson) * 100) / 100,
  }));

  const debtors = balances
    .filter((b) => b.net < -0.009)
    .map((b) => ({ name: b.name, remain: -b.net }))
    .sort((a, b) => b.remain - a.remain);
  const creditors = balances
    .filter((b) => b.net > 0.009)
    .map((b) => ({ name: b.name, remain: b.net }))
    .sort((a, b) => b.remain - a.remain);

  const transfers = [];
  let di = 0;
  let ci = 0;
  while (di < debtors.length && ci < creditors.length) {
    const d = debtors[di];
    const c = creditors[ci];
    const amt = Math.round(Math.min(d.remain, c.remain) * 100) / 100;
    if (amt >= 0.01) {
      transfers.push({ from: d.name, to: c.name, amount: amt });
    }
    d.remain = Math.round((d.remain - amt) * 100) / 100;
    c.remain = Math.round((c.remain - amt) * 100) / 100;
    if (d.remain < 0.01) di++;
    if (c.remain < 0.01) ci++;
  }

  return {
    peopleCount: people.length,
    serviceFeePct,
    totalAmount,
    perPerson,
    balances,
    transfers,
  };
}

// === 工具 #59：離線響應式流體字級 CSS clamp() 與模組化字階尺規（0% VPS） ===
function _fmtCssNum(n, digits = 4) {
  const fixed = Number(n.toFixed(digits));
  return Object.is(fixed, -0) ? "0" : String(fixed);
}

export function computeFluidClampCss(opts = {}) {
  const minPx = Number(opts.minPx);
  const maxPx = Number(opts.maxPx);
  const minVw = Number(opts.minVw);
  const maxVw = Number(opts.maxVw);
  const rootPx = Number(opts.rootPx ?? 16);

  if (![minPx, maxPx, minVw, maxVw, rootPx].every((v) => Number.isFinite(v) && v > 0)) {
    throw new Error("字級、視窗寬度與根字體大小皆須為大於 0 的有效數值。");
  }
  if (maxVw <= minVw) {
    throw new Error("最大視窗寬度（Max Viewport）必須大於最小視窗寬度（Min Viewport）。");
  }

  const slope = (maxPx - minPx) / (maxVw - minVw);
  const slopeVw = slope * 100;
  const interceptRem = (minPx - slope * minVw) / rootPx;
  const lowPx = Math.min(minPx, maxPx);
  const highPx = Math.max(minPx, maxPx);
  const lowRem = lowPx / rootPx;
  const highRem = highPx / rootPx;

  let preferred = "";
  const iStr = _fmtCssNum(interceptRem, 4);
  const vStr = _fmtCssNum(Math.abs(slopeVw), 4);
  if (Math.abs(slopeVw) < 1e-6) {
    preferred = `${_fmtCssNum(lowRem, 4)}rem`;
  } else if (Math.abs(interceptRem) < 1e-6) {
    preferred = `${slopeVw < 0 ? "-" : ""}${vStr}vw`;
  } else {
    const sign = slopeVw >= 0 ? "+" : "-";
    preferred = `${iStr}rem ${sign} ${vStr}vw`;
  }

  const clampCss = `clamp(${_fmtCssNum(lowRem, 4)}rem, ${preferred}, ${_fmtCssNum(highRem, 4)}rem)`;
  const previews = [375, 640, 768, 1024, 1280, 1440].map((vw) => {
    const raw = minPx + slope * (vw - minVw);
    const px = Math.min(highPx, Math.max(lowPx, raw));
    return {
      vw,
      px: Number(px.toFixed(2)),
      rem: Number((px / rootPx).toFixed(4)),
    };
  });

  return {
    clampCss,
    declaration: `font-size: ${clampCss};`,
    minRem: Number(lowRem.toFixed(4)),
    maxRem: Number(highRem.toFixed(4)),
    slopeVw: Number(slopeVw.toFixed(4)),
    interceptRem: Number(interceptRem.toFixed(4)),
    previews,
  };
}

export function computeModularTypeScale(opts = {}) {
  const basePx = Number(opts.basePx ?? 16);
  const ratio = Number(opts.ratio ?? 1.25);
  const rootPx = Number(opts.rootPx ?? 16);
  if (!Number.isFinite(basePx) || basePx <= 0 || !Number.isFinite(rootPx) || rootPx <= 0) {
    throw new Error("基準字級與根字體大小須為正數。");
  }
  if (!Number.isFinite(ratio) || ratio < 1.02 || ratio > 2.5) {
    throw new Error("字階倍率需介於 1.02 至 2.50 之間。");
  }

  const tokens = [
    ["xs", -2],
    ["sm", -1],
    ["base", 0],
    ["lg", 1],
    ["xl", 2],
    ["2xl", 3],
    ["3xl", 4],
    ["4xl", 5],
    ["5xl", 6],
  ];
  const steps = tokens.map(([name, exp]) => {
    const px = Number((basePx * Math.pow(ratio, exp)).toFixed(2));
    const rem = Number((px / rootPx).toFixed(4));
    const pt = Number((px * 0.75).toFixed(2));
    const lineHeight = px >= 36 ? 1.15 : px >= 24 ? 1.25 : px >= 18 ? 1.4 : 1.6;
    return { name, exp, px, rem, pt, lineHeight };
  });

  const cssVars = [
    ":root {",
    ...steps.map((s) => `  --text-${s.name}: ${_fmtCssNum(s.rem, 4)}rem; /* ${s.px}px / lh ${s.lineHeight} */`),
    "}",
  ].join("\n");

  return { basePx, ratio, rootPx, steps, cssVars };
}

// === 工具 #60：離線 CSV / TSV / Markdown 樞紐分組彙總器（0% VPS，零資料上傳） ===
function _parsePivotNumericCell(raw) {
  const cleaned = String(raw ?? "")
    .trim()
    .replace(/^(?:NT\$|US\$|HK\$|\$|￥|¥)/i, "")
    .replace(/,/g, "")
    .replace(/%$/, "")
    .trim();
  if (!cleaned) return null;
  const n = Number(cleaned);
  return Number.isFinite(n) ? n : null;
}

function _safePivotCsvCell(val) {
  let s = String(val ?? "");
  // 防止 Excel 公式注入（保留正規負數如 -1250.5）
  if (/^[=+\-@\t\r]/.test(s) && !/^[+-]?\d+(?:\.\d+)?$/.test(s.trim())) {
    s = `'${s}`;
  }
  if (/[",\r\n]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

export function computePivotGroupSummary(table, opts = {}) {
  const headers = Array.isArray(table?.headers) ? table.headers : [];
  const rows = Array.isArray(table?.rows) ? table.rows : [];
  if (!headers.length) throw new Error("表格缺少標題欄位。");
  if (!rows.length) throw new Error("表格尚無資料列可供分組彙總。");

  const groupColIndex = Math.max(0, Math.min(headers.length - 1, Math.trunc(Number(opts.groupColIndex) || 0)));
  const rawValIdx = opts.valueColIndex === undefined || opts.valueColIndex === null ? -1 : Math.trunc(Number(opts.valueColIndex));
  const valueColIndex = rawValIdx >= 0 && rawValIdx < headers.length ? rawValIdx : -1;
  const sortBy = String(opts.sortBy || (valueColIndex >= 0 ? "sum_desc" : "count_desc"));

  const buckets = new Map();
  let grandSum = 0;
  let totalValidNumeric = 0;

  for (const row of rows) {
    const rawKey = String(row[groupColIndex] ?? "").trim();
    const key = rawKey || "(空白)";
    let b = buckets.get(key);
    if (!b) {
      b = { key, rowCount: 0, validCount: 0, sum: 0, min: Infinity, max: -Infinity };
      buckets.set(key, b);
    }
    b.rowCount += 1;
    if (valueColIndex >= 0) {
      const num = _parsePivotNumericCell(row[valueColIndex]);
      if (num !== null) {
        b.validCount += 1;
        b.sum += num;
        if (num < b.min) b.min = num;
        if (num > b.max) b.max = num;
        grandSum += num;
        totalValidNumeric += 1;
      }
    }
  }

  const totalRows = rows.length;
  const useSumShare = valueColIndex >= 0 && Math.abs(grandSum) > 1e-12;
  const groups = [...buckets.values()].map((b) => {
    const sum = Number(b.sum.toFixed(4));
    const avg = b.validCount > 0 ? Number((b.sum / b.validCount).toFixed(4)) : 0;
    const min = b.validCount > 0 ? Number(b.min.toFixed(4)) : null;
    const max = b.validCount > 0 ? Number(b.max.toFixed(4)) : null;
    const sharePct = useSumShare
      ? Number(((b.sum / grandSum) * 100).toFixed(2))
      : Number(((b.rowCount / totalRows) * 100).toFixed(2));
    return {
      key: b.key,
      rowCount: b.rowCount,
      validCount: b.validCount,
      sum,
      avg,
      min,
      max,
      sharePct,
    };
  });

  groups.sort((a, b) => {
    if (sortBy === "count_desc") return b.rowCount - a.rowCount || a.key.localeCompare(b.key, "zh-Hant");
    if (sortBy === "avg_desc") return b.avg - a.avg || b.rowCount - a.rowCount;
    if (sortBy === "key_asc") return a.key.localeCompare(b.key, "zh-Hant");
    return b.sum - a.sum || b.rowCount - a.rowCount;
  });

  return {
    groupHeader: headers[groupColIndex],
    valueHeader: valueColIndex >= 0 ? headers[valueColIndex] : null,
    groupColIndex,
    valueColIndex,
    totalRows,
    totalGroups: groups.length,
    totalValidNumeric,
    grandSum: Number(grandSum.toFixed(4)),
    grandAvg: totalValidNumeric > 0 ? Number((grandSum / totalValidNumeric).toFixed(4)) : 0,
    groups,
  };
}

export function pivotSummaryToCsv(summary) {
  const hasVal = summary.valueColIndex >= 0;
  const head = hasVal
    ? [summary.groupHeader, "筆數", "有效數值筆數", `總和 (${summary.valueHeader})`, "平均", "最小值", "最大值", "佔比 (%)"]
    : [summary.groupHeader, "筆數", "佔比 (%)"];
  const lines = [head.map(_safePivotCsvCell).join(",")];
  for (const g of summary.groups) {
    const row = hasVal
      ? [g.key, g.rowCount, g.validCount, g.sum, g.avg, g.min ?? "", g.max ?? "", g.sharePct]
      : [g.key, g.rowCount, g.sharePct];
    lines.push(row.map(_safePivotCsvCell).join(","));
  }
  return `\uFEFF${lines.join("\r\n")}\r\n`;
}

export function pivotSummaryToMarkdown(summary) {
  const escMd = (v) => String(v ?? "").replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
  const hasVal = summary.valueColIndex >= 0;
  const head = hasVal
    ? [summary.groupHeader, "筆數", `總和 (${summary.valueHeader})`, "平均", "最小", "最大", "佔比"]
    : [summary.groupHeader, "筆數", "佔比"];
  const sep = head.map((_, i) => (i === 0 ? "---" : "---:"));
  const body = summary.groups.map((g) =>
    hasVal
      ? [g.key, g.rowCount, g.sum, g.avg, g.min ?? "-", g.max ?? "-", `${g.sharePct}%`]
      : [g.key, g.rowCount, `${g.sharePct}%`]
  );
  return [
    `| ${head.map(escMd).join(" | ")} |`,
    `| ${sep.join(" | ")} |`,
    ...body.map((r) => `| ${r.map(escMd).join(" | ")} |`),
  ].join("\n");
}

// === 全站 100 項工具直達深層連結解析與產生器（防選擇器注入、離線 PWA 相容） ===
const _DEEP_LINK_TAB_ALIASES = {
  convert: "convert",
  compress: "compress",
  pdf: "pdf-tools",
  "pdf-tools": "pdf-tools",
  toolbox: "toolbox",
  local: "toolbox",
  tools: "toolbox",
};
const _SAFE_TOOL_SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;

export function parseDeepLinkTarget(searchStr) {
  const raw = String(searchStr || "").replace(/^\?/, "");
  if (!raw) return { tab: null, tool: null };
  const map = {};
  for (const part of raw.split("&")) {
    if (!part) continue;
    const eq = part.indexOf("=");
    const rawK = eq >= 0 ? part.slice(0, eq) : part;
    const rawV = eq >= 0 ? part.slice(eq + 1) : "";
    try {
      const k = decodeURIComponent(rawK.replace(/\+/g, " ")).trim().toLowerCase();
      const v = decodeURIComponent(rawV.replace(/\+/g, " ")).trim().toLowerCase();
      if (k && !(k in map)) map[k] = v;
    } catch {
      // 忽略異常百分比編碼片段
    }
  }
  const tab = _DEEP_LINK_TAB_ALIASES[map.tab || ""] || null;
  const rawTool = map.tool || "";
  const tool = _SAFE_TOOL_SLUG_RE.test(rawTool) ? rawTool : null;
  return { tab, tool };
}

export function buildToolDeepLinkUrl(origin, pathname, tab, tool = "") {
  const normTab = _DEEP_LINK_TAB_ALIASES[String(tab || "").trim().toLowerCase()] || "toolbox";
  const normTool = String(tool || "").trim().toLowerCase();
  const baseOrigin = String(origin || "").replace(/\/+$/, "");
  const cleanPath = String(pathname || "/").startsWith("/") ? String(pathname || "/") : "/";
  const parts = [`tab=${encodeURIComponent(normTab)}`];
  if (_SAFE_TOOL_SLUG_RE.test(normTool)) {
    parts.push(`tool=${encodeURIComponent(normTool)}`);
  }
  return `${baseOrigin}${cleanPath}?${parts.join("&")}`;
}

/**
 * 1C1G VPS 節能輪詢決策（純函式零 DOM）：
 * - 頁面隱藏、離線或位於 60 項純本地百寶箱且無進行中伺服器任務時，停止一切無謂輪詢（省下 >90% 閒置請求）。
 * - 回傳 "jobs"（拉完整任務與儲存水位）、"queue"（輕量共用佇列快照）或 "none"（零請求）。
 */
export function decideServerPollAction({
  hidden = false,
  online = true,
  mode = "all",
  hasActiveServerJobs = false,
  queueBusy = false,
  isIdleTick = false,
} = {}) {
  if (hidden || !online) return "none";
  if (hasActiveServerJobs) return isIdleTick ? "none" : "jobs";
  if (mode === "toolbox") return "none";
  if (isIdleTick) return queueBusy ? "none" : "queue";
  return queueBusy ? "queue" : "none";
}
