// 輕匣 LiteBox — 純前端零依賴 ZIP 檢視與選擇性解壓引擎（支援 Stored=0 與 Deflate=8，0% VPS CPU）
// 100% 於使用者瀏覽器沙箱內執行，絕不觸碰後端伺服器，內建防壓縮炸彈膨脹比警示與路徑穿越淨化。

const SIG_EOCD = 0x06054b50;
const SIG_CDFH = 0x02014b50;
const SIG_LFH = 0x04034b50;

const MAX_SAFE_ENTRY_BYTES = 256 * 1024 * 1024;
const MAX_SAFE_RATIO = 120;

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

/** 淨化 ZIP 內部路徑，移除 ../ 與前導斜線，防止匯出檔名異常。 */
export function safeZipEntryBasename(rawPath) {
  const clean = String(rawPath || "entry").replace(/\\/g, "/").replace(/\x00/g, "");
  const parts = clean.split("/").filter((p) => p && p !== "." && p !== "..");
  return parts[parts.length - 1] || "file.bin";
}

/** 解析 ZIP 二進位緩衝區的中央目錄（不立即解壓，毫秒級列出全部項目、壓縮率與風險標記）。 */
export function inspectZipArchive(arrayBuffer) {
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

  const entries = [];
  let ptr = cdOffset;
  let totalCompressed = 0;
  let totalUncompressed = 0;

  for (let i = 0; i < entryCount && ptr + 46 <= len; i++) {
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

    const nameBytes = bytes.subarray(ptr + 46, ptr + 46 + nameLen);
    const isUtf8 = Boolean(flags & 0x0800);
    const name = decodeUtf8OrLatin1(nameBytes, isUtf8);
    const isDir = name.endsWith("/");
    const encrypted = Boolean(flags & 0x0001);
    const ratio = compSize > 0 ? uncompSize / compSize : 1;
    const suspicious = !isDir && (uncompSize > MAX_SAFE_ENTRY_BYTES || (uncompSize > 5 * 1024 * 1024 && ratio > MAX_SAFE_RATIO));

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
  };
}

/** 自 ZIP 緩衝區安全解壓單一指定項目，回傳 Uint8Array。 */
export async function extractZipEntryBytes(arrayBuffer, entry) {
  if (!entry || entry.isDir) throw new Error("此項目為資料夾，無檔案內容可解壓。");
  if (entry.encrypted) throw new Error("此 ZIP 項目已加密，瀏覽器免上傳檢視器暫不支援密碼解壓。");
  if (entry.suspicious) throw new Error("偵測到異常膨脹比或超大項目，已阻擋解壓以保護瀏覽器記憶體。");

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
  if (entry.method === 0) {
    return new Uint8Array(compressed);
  }
  if (entry.method === 8) {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("此瀏覽器不支援原生 DecompressionStream('deflate-raw')，請改用新版 Chrome / Safari / Edge / Firefox。");
    }
    const ds = new DecompressionStream("deflate-raw");
    const writer = ds.writable.getWriter();
    writer.write(compressed);
    writer.close();
    const ab = await new Response(ds.readable).arrayBuffer();
    const out = new Uint8Array(ab);
    if (out.byteLength > MAX_SAFE_ENTRY_BYTES) {
      throw new Error("解壓後資料超過瀏覽器安全上限，已中止。");
    }
    return out;
  }
  throw new Error(`不支援的 ZIP 壓縮演算法（method=${entry.method}），僅支援 STORE(0) 與 DEFLATE(8)。`);
}
