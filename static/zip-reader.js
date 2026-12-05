// 輕匣 LiteBox — 純前端零依賴 ZIP 檢視與選擇性解壓引擎（支援 Stored=0 與 Deflate=8，0% VPS CPU）
// 100% 於使用者瀏覽器沙箱內執行，絕不觸碰後端伺服器，內建防壓縮炸彈膨脹比警示與路徑穿越淨化。

const SIG_EOCD = 0x06054b50;
const SIG_CDFH = 0x02014b50;
const SIG_LFH = 0x04034b50;

const MAX_SAFE_ENTRY_BYTES = 256 * 1024 * 1024;
const MAX_SAFE_RATIO = 120;
const RATIO_CHECK_MIN_BYTES = 5 * 1024 * 1024;
const MAX_INSPECT_ENTRIES = 10000;

// IEEE 802.3 標準 CRC-32 查表（用於驗證 ZIP 抽出資料完整性）
const CRC32_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    tbl[i] = c >>> 0;
  }
  return tbl;
})();

/** 計算位元組陣列的標準 IEEE 802.3 CRC-32（無號 32-bit 整數）。 */
export function computeCrc32(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let crc = 0xffffffff;
  for (let i = 0; i < arr.length; i++) {
    crc = CRC32_TABLE[(crc ^ arr[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function decodeUtf8OrLatin1(bytes, isUtf8Flag) {
  if (typeof TextDecoder !== "undefined") {
    try {
      return new TextDecoder("utf-8", { fatal: !isUtf8Flag }).decode(bytes);
    } catch {
      try {
        return new TextDecoder("latin1").decode(bytes);
      } catch {
        // fallback below
      }
    }
  }
  let s = "";
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return s;
}

/** 淨化 ZIP 內部路徑，移除 ../、BiDi 偽裝控制字元與跨平台非法檔名字元。 */
export function safeZipEntryBasename(rawPath) {
  const clean = String(rawPath || "entry")
    .replace(/\\/g, "/")
    // 移除 C0/C1 控制字元與 Unicode BiDi/RTLO 偽裝副檔名控制碼
    .replace(/[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "");
  const parts = clean.split("/").filter((p) => p && p !== "." && p !== "..");
  let base = (parts[parts.length - 1] || "")
    .replace(/[:*?"<>|]/g, "_")
    .trim()
    .replace(/[. ]+$/g, "");
  if (!base || /^\.+$/.test(base)) return "file.bin";
  if (base.length > 180) {
    const dot = base.lastIndexOf(".");
    if (dot > 0 && base.length - dot <= 16) {
      const ext = base.slice(dot);
      base = base.slice(0, 180 - ext.length) + ext;
    } else {
      base = base.slice(0, 180);
    }
  }
  return base;
}

/** 解析 ZIP 二進位緩衝區的中央目錄（不立即解壓，毫秒級列出全部項目、壓縮率與風險標記，並防萬筆目錄炸彈卡死頁面）。 */
export function inspectZipArchive(arrayBuffer, options = {}) {
  const bytes = arrayBuffer instanceof Uint8Array ? arrayBuffer : new Uint8Array(arrayBuffer);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const len = bytes.byteLength;
  if (len < 22) throw new Error("檔案過小，不是有效的 ZIP 壓縮檔。");

  // 由檔尾向前搜尋 End of Central Directory (最多 65557 bytes)
  const minPos = Math.max(0, len - 65557);
  let eocdOff = -1;
  for (let pos = len - 22; pos >= minPos; pos--) {
    if (view.getUint32(pos, true) === SIG_EOCD) {
      const commentLen = view.getUint16(pos + 20, true);
      if (pos + 22 + commentLen === len) {
        eocdOff = pos;
        break;
      }
    }
  }
  if (eocdOff < 0) throw new Error("找不到 ZIP 中央目錄結尾標記（檔案可能損毀或為分片壓縮檔）。");

  const entryCount = view.getUint16(eocdOff + 10, true);
  const cdSize = view.getUint32(eocdOff + 12, true);
  const cdOffset = view.getUint32(eocdOff + 16, true);
  if (cdOffset === 0xffffffff || entryCount === 0xffff) {
    throw new Error("目前瀏覽器檢視器暫不支援超過 4 GB 的 ZIP64 格式。");
  }
  if (cdOffset + cdSize > len) {
    throw new Error("ZIP 中央目錄偏移異常，檔案可能未下載完整。");
  }

  const maxEntries =
    Number.isFinite(options?.maxEntries) && options.maxEntries > 0
      ? Math.min(MAX_INSPECT_ENTRIES, Math.floor(options.maxEntries))
      : MAX_INSPECT_ENTRIES;
  const limitCount = Math.min(entryCount, maxEntries);
  const entries = [];
  let ptr = cdOffset;
  let totalCompressed = 0;
  let totalUncompressed = 0;

  for (let i = 0; i < limitCount && ptr + 46 <= len; i++) {
    if (view.getUint32(ptr, true) !== SIG_CDFH) break;
    const flags = view.getUint16(ptr + 8, true);
    const method = view.getUint16(ptr + 10, true);
    const crc = view.getUint32(ptr + 16, true);
    const compSize = view.getUint32(ptr + 20, true);
    const uncompSize = view.getUint32(ptr + 24, true);
    const nameLen = view.getUint16(ptr + 28, true);
    const extraLen = view.getUint16(ptr + 30, true);
    const commentLen = view.getUint16(ptr + 32, true);
    const localHeaderOff = view.getUint32(ptr + 42, true);
    if (ptr + 46 + nameLen + extraLen + commentLen > len) break;

    const nameBytes = bytes.subarray(ptr + 46, ptr + 46 + nameLen);
    const isUtf8 = Boolean(flags & 0x0800);
    const name = decodeUtf8OrLatin1(nameBytes, isUtf8);
    const isDir = name.endsWith("/");
    const encrypted = Boolean(flags & 0x0001);
    const ratio = compSize > 0 ? uncompSize / compSize : 1;
    const suspicious = !isDir && (uncompSize > MAX_SAFE_ENTRY_BYTES || (uncompSize > RATIO_CHECK_MIN_BYTES && ratio > MAX_SAFE_RATIO));

    if (!isDir) {
      totalCompressed += compSize;
      totalUncompressed += uncompSize;
    }

    entries.push({
      index: i,
      name,
      safeName: safeZipEntryBasename(name),
      isDir,
      encrypted,
      method,
      methodLabel: method === 0 ? "STORE" : method === 8 ? "DEFLATE" : `M${method}`,
      crc32: crc >>> 0,
      compressedSize: compSize,
      uncompressedSize: uncompSize,
      localHeaderOff,
      suspicious,
    });

    ptr += 46 + nameLen + extraLen + commentLen;
  }

  return {
    entries,
    fileCount: entries.filter((e) => !e.isDir).length,
    totalCompressed,
    totalUncompressed,
    hasSuspicious: entries.some((e) => e.suspicious),
    truncated: entryCount > limitCount,
    totalEntriesDeclared: entryCount,
  };
}

/**
 * 以串流方式解壓 deflate-raw，並行寫入與讀取防止超過高水位背壓死鎖，
 * 並於超過安全位元組上限或異常膨脹比時立即中止（防偽造標頭的 ZIP 炸彈 OOM）。
 */
export async function decompressDeflateRawBounded(
  compressed,
  {
    maxBytes = MAX_SAFE_ENTRY_BYTES,
    compressedBytes = 0,
    maxRatio = MAX_SAFE_RATIO,
    ratioMinBytes = RATIO_CHECK_MIN_BYTES,
    streamFactory = null,
  } = {}
) {
  let ds;
  if (typeof streamFactory === "function") {
    ds = streamFactory();
  } else {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("此瀏覽器不支援原生 DecompressionStream('deflate-raw')，請改用新版 Chrome / Safari / Edge / Firefox。");
    }
    ds = new DecompressionStream("deflate-raw");
  }
  const writer = ds.writable.getWriter();
  const reader = ds.readable.getReader();

  // 並行寫入與讀取，避免壓縮資料大於 64 KB 時 writable 背壓與 readable 互鎖
  const writePromise = (async () => {
    try {
      await writer.write(compressed);
      await writer.close();
    } catch {
      // 讀取端中止或串流損毀時由讀取端負責拋錯
    }
  })();

  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      const chunk = value instanceof Uint8Array ? value : new Uint8Array(value);
      total += chunk.byteLength;
      if (total > maxBytes) {
        try { await reader.cancel("size-limit-exceeded"); } catch {}
        try { await writer.abort("size-limit-exceeded"); } catch {}
        throw new Error("解壓後資料超過瀏覽器安全上限，已即時中止以防壓縮炸彈。");
      }
      if (compressedBytes > 0 && total > ratioMinBytes && total / compressedBytes > maxRatio) {
        try { await reader.cancel("ratio-limit-exceeded"); } catch {}
        try { await writer.abort("ratio-limit-exceeded"); } catch {}
        throw new Error("解壓串流膨脹比異常過高，已即時中止以防偽造標頭壓縮炸彈。");
      }
      chunks.push(chunk);
    }
  } finally {
    try { reader.releaseLock(); } catch {}
  }
  await writePromise;

  const out = new Uint8Array(total);
  let pos = 0;
  for (const ch of chunks) {
    out.set(ch, pos);
    pos += ch.byteLength;
  }
  return out;
}

/** 自 ZIP 緩衝區安全解壓單一指定項目並校驗 CRC-32，回傳 Uint8Array。 */
export async function extractZipEntryBytes(arrayBuffer, entry, options = {}) {
  if (!entry || entry.isDir) throw new Error("此項目為資料夾，無檔案內容可解壓。");
  if (entry.encrypted) throw new Error("此 ZIP 項目已加密，瀏覽器免上傳檢視器暫不支援密碼解壓。");
  if (entry.suspicious) throw new Error("偵測到異常膨脹比或超大項目，已阻擋解壓以保護瀏覽器記憶體。");

  const maxBytes = Number.isFinite(options.maxBytes) && options.maxBytes > 0 ? options.maxBytes : MAX_SAFE_ENTRY_BYTES;
  const verifyCrc = options.verifyCrc !== false;

  const bytes = arrayBuffer instanceof Uint8Array ? arrayBuffer : new Uint8Array(arrayBuffer);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const off = entry.localHeaderOff;
  if (off + 30 > bytes.byteLength || view.getUint32(off, true) !== SIG_LFH) {
    throw new Error("ZIP 項目本機標頭損毀。");
  }
  const nameLen = view.getUint16(off + 26, true);
  const extraLen = view.getUint16(off + 28, true);
  const dataStart = off + 30 + nameLen + extraLen;
  const dataEnd = dataStart + entry.compressedSize;
  if (dataEnd > bytes.byteLength) throw new Error("ZIP 項目資料區段不完整。");

  const compressed = bytes.subarray(dataStart, dataEnd);
  let out;
  if (entry.method === 0) {
    if (compressed.byteLength > maxBytes) {
      throw new Error("解壓後資料超過瀏覽器安全上限，已即時中止。");
    }
    out = new Uint8Array(compressed);
  } else if (entry.method === 8) {
    out = await decompressDeflateRawBounded(compressed, {
      maxBytes,
      compressedBytes: entry.compressedSize,
      streamFactory: options.streamFactory,
    });
  } else {
    throw new Error(`不支援的 ZIP 壓縮演算法（method=${entry.method}），僅支援 STORE(0) 與 DEFLATE(8)。`);
  }

  if (verifyCrc && typeof entry.crc32 === "number") {
    const actualCrc = computeCrc32(out);
    if (actualCrc !== (entry.crc32 >>> 0)) {
      throw new Error(
        `ZIP 項目 CRC-32 校驗失敗（預期 0x${(entry.crc32 >>> 0).toString(16).padStart(8, "0")}，實得 0x${actualCrc.toString(16).padStart(8, "0")}），檔案可能損毀或遭竄改。`
      );
    }
  }
  return out;
}
