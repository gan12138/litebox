// 輕匣 LiteBox — 零外部依賴瀏覽器客戶端本地分流引擎
// 將照片轉檔壓縮（JPG/WebP/PNG/AVIF/BMP/ICO/PDF）、浮水印旋轉、Web Audio 剪輯轉 WAV、
// 影片中繼資料探測、封面截圖與短片本地壓縮留在用戶端完成，最大化節省 1C1G VPS 算力與流量。

const QUALITY_MAP = { high: 0.88, balanced: 0.75, small: 0.56 };
const AUDIO_PRESET_LOCAL = {
  high: { sampleRate: 44100, mono: false, label: "高音質 44.1kHz" },
  balanced: { sampleRate: 44100, mono: false, label: "均衡 44.1kHz" },
  voice: { sampleRate: 24000, mono: true, label: "語音 24kHz 單聲道" },
  tiny: { sampleRate: 16000, mono: true, label: "極致語音 16kHz 單聲道" },
};

const SAVINGS_KEY = "litebox_local_savings_v1";

/** 行動端瀏覽器（特別是 iOS Safari 16.7 MP）安全畫布上限，避免 48MP 照片或超長拼接導致空白或閃退。 */
export const MAX_SAFE_CANVAS_PIXELS = 16_000_000;
export const MAX_SAFE_CANVAS_EDGE = 16384;

/** 計算安全畫布尺寸（同時尊重使用者 maxDim、像素總面積與單邊長度上限，純函式零 DOM）。 */
export function clampCanvasDimensions(
  rawW,
  rawH,
  maxDim = 0,
  maxPixels = MAX_SAFE_CANVAS_PIXELS,
  maxEdge = MAX_SAFE_CANVAS_EDGE
) {
  const origW = Math.max(1, Math.round(Number(rawW) || 1));
  const origH = Math.max(1, Math.round(Number(rawH) || 1));
  let w = origW;
  let h = origH;
  const dimLimit = Math.max(0, Math.round(Number(maxDim) || 0));
  if (dimLimit > 0 && Math.max(w, h) > dimLimit) {
    const sc = dimLimit / Math.max(w, h);
    w = Math.max(1, Math.round(w * sc));
    h = Math.max(1, Math.round(h * sc));
  }
  let cappedBySafeLimit = false;
  const edgeLimit = Math.max(64, Math.round(Number(maxEdge) || MAX_SAFE_CANVAS_EDGE));
  if (Math.max(w, h) > edgeLimit) {
    const sc = edgeLimit / Math.max(w, h);
    w = Math.max(1, Math.round(w * sc));
    h = Math.max(1, Math.round(h * sc));
    cappedBySafeLimit = true;
  }
  const pxLimit = Math.max(4096, Math.round(Number(maxPixels) || MAX_SAFE_CANVAS_PIXELS));
  if (w * h > pxLimit) {
    const sc = Math.sqrt(pxLimit / (w * h));
    w = Math.max(1, Math.floor(w * sc));
    h = Math.max(1, Math.floor(h * sc));
    cappedBySafeLimit = true;
  }
  return {
    width: w,
    height: h,
    cappedBySafeLimit,
    scale: Math.min(w / origW, h / origH),
  };
}

/** 立即歸零暫存 Canvas 尺寸以釋放瀏覽器 GPU／Backing Store 記憶體，防止行動端批次轉檔爆記憶體。 */
export function releaseCanvas(canvas) {
  if (!canvas) return;
  try {
    canvas.width = 0;
    canvas.height = 0;
  } catch {
    // ignore
  }
}

let _capsPromise = null;

/** 探測目前瀏覽器原生的離線編解碼能力（僅檢測一次並快取）。 */
export function detectClientCapabilities() {
  if (_capsPromise) return _capsPromise;
  _capsPromise = (async () => {
    const testCanvas = document.createElement("canvas");
    testCanvas.width = 4;
    testCanvas.height = 4;
    const ctx = testCanvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#1d4ed8";
      ctx.fillRect(0, 0, 4, 4);
    }

    const probeMime = (mime) =>
      new Promise((resolve) => {
        try {
          testCanvas.toBlob((blob) => resolve(Boolean(blob && blob.type === mime)), mime, 0.7);
        } catch {
          resolve(false);
        }
      });

    const [canvasWebp, canvasAvif] = await Promise.all([
      probeMime("image/webp"),
      probeMime("image/avif"),
    ]);

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    const webAudio = Boolean(AudioCtx && OfflineCtx);

    let videoRecorderMime = "";
    if (typeof MediaRecorder !== "undefined" && typeof HTMLCanvasElement.prototype.captureStream === "function") {
      const candidates = [
        "video/webm;codecs=vp8,opus",
        "video/webm;codecs=vp8",
        "video/webm",
        "video/mp4",
      ];
      for (const m of candidates) {
        try {
          if (MediaRecorder.isTypeSupported(m)) {
            videoRecorderMime = m;
            break;
          }
        } catch {
          // ignore
        }
      }
    }

    return {
      canvasWebp,
      canvasAvif,
      webAudio,
      videoRecorderMime,
      webCrypto: Boolean(window.crypto && window.crypto.subtle),
      compressionStream: typeof CompressionStream !== "undefined",
      decompressionStream: typeof DecompressionStream !== "undefined",
    };
  })();
  return _capsPromise;
}

// === 本地分流節省量統計 ===
export function getLocalSavings() {
  try {
    const raw = localStorage.getItem(SAVINGS_KEY);
    if (raw) {
      const obj = JSON.parse(raw);
      return {
        count: Number(obj.count) || 0,
        savedBytes: Number(obj.savedBytes) || 0,
      };
    }
  } catch {
    // ignore
  }
  return { count: 0, savedBytes: 0 };
}

export function recordLocalSavings(inputBytes) {
  const cur = getLocalSavings();
  const next = {
    count: cur.count + 1,
    savedBytes: cur.savedBytes + Math.max(0, Number(inputBytes) || 0),
  };
  try {
    localStorage.setItem(SAVINGS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
  return next;
}

export function resetLocalSavings() {
  try {
    localStorage.removeItem(SAVINGS_KEY);
  } catch {
    // ignore
  }
  return { count: 0, savedBytes: 0 };
}

// === 純 JS 二進位編碼器：24-bit BMP ===
export function encodeCanvasToBmp(canvas) {
  const w = canvas.width;
  const h = canvas.height;
  const ctx = canvas.getContext("2d");
  const { data } = ctx.getImageData(0, 0, w, h);

  const rowStride = (w * 3 + 3) & ~3;
  const pixelArraySize = rowStride * h;
  const fileSize = 54 + pixelArraySize;
  const buf = new ArrayBuffer(fileSize);
  const view = new DataView(buf);
  const bytes = new Uint8Array(buf);

  // BITMAPFILEHEADER (14 bytes)
  bytes[0] = 0x42; // 'B'
  bytes[1] = 0x4d; // 'M'
  view.setUint32(2, fileSize, true);
  view.setUint32(6, 0, true);
  view.setUint32(10, 54, true);

  // BITMAPINFOHEADER (40 bytes)
  view.setUint32(14, 40, true);
  view.setInt32(18, w, true);
  view.setInt32(22, h, true); // positive = bottom-up
  view.setUint16(26, 1, true);
  view.setUint16(28, 24, true);
  view.setUint32(30, 0, true);
  view.setUint32(34, pixelArraySize, true);
  view.setInt32(38, 2835, true);
  view.setInt32(42, 2835, true);
  view.setUint32(46, 0, true);
  view.setUint32(50, 0, true);

  let dstRowStart = 54;
  for (let y = h - 1; y >= 0; y--) {
    let dst = dstRowStart;
    const srcRow = y * w * 4;
    for (let x = 0; x < w; x++) {
      const si = srcRow + x * 4;
      const a = data[si + 3] / 255;
      // 透明底合成純白背景
      const r = Math.round(data[si] * a + 255 * (1 - a));
      const g = Math.round(data[si + 1] * a + 255 * (1 - a));
      const b = Math.round(data[si + 2] * a + 255 * (1 - a));
      bytes[dst++] = b;
      bytes[dst++] = g;
      bytes[dst++] = r;
    }
    dstRowStart += rowStride;
  }
  return new Blob([buf], { type: "image/bmp" });
}

// === 純 JS 二進位編碼器：標準多尺寸 PNG-in-ICO ===
export async function encodeCanvasToIco(srcCanvas) {
  const maxSide = Math.min(256, Math.max(srcCanvas.width, srcCanvas.height));
  const candidateSizes = [256, 128, 64, 32, 16].filter((s) => s <= maxSide);
  const sizes = candidateSizes.length ? candidateSizes : [Math.max(16, maxSide)];

  const frames = [];
  for (const side of sizes) {
    const sq = document.createElement("canvas");
    sq.width = side;
    sq.height = side;
    let pngBlob = null;
    try {
      const sctx = sq.getContext("2d");
      sctx.imageSmoothingEnabled = true;
      sctx.imageSmoothingQuality = "high";

      const scale = Math.min(side / srcCanvas.width, side / srcCanvas.height);
      const dw = Math.max(1, Math.round(srcCanvas.width * scale));
      const dh = Math.max(1, Math.round(srcCanvas.height * scale));
      const dx = Math.floor((side - dw) / 2);
      const dy = Math.floor((side - dh) / 2);
      sctx.drawImage(srcCanvas, dx, dy, dw, dh);

      pngBlob = await new Promise((resolve) => sq.toBlob(resolve, "image/png"));
    } finally {
      releaseCanvas(sq);
    }
    if (!pngBlob) continue;
    const pngBytes = new Uint8Array(await pngBlob.arrayBuffer());
    frames.push({ side, bytes: pngBytes });
  }

  if (frames.length === 0) throw new Error("無法產生 ICO 圖示影格");

  const headerSize = 6 + frames.length * 16;
  const totalBytes = headerSize + frames.reduce((acc, f) => acc + f.bytes.length, 0);
  const out = new Uint8Array(totalBytes);
  const view = new DataView(out.buffer);

  // ICONDIR header
  view.setUint16(0, 0, true);
  view.setUint16(2, 1, true); // type = 1 (ICO)
  view.setUint16(4, frames.length, true);

  let dataOffset = headerSize;
  frames.forEach((frame, idx) => {
    const entryOff = 6 + idx * 16;
    out[entryOff] = frame.side >= 256 ? 0 : frame.side;
    out[entryOff + 1] = frame.side >= 256 ? 0 : frame.side;
    out[entryOff + 2] = 0; // palette count
    out[entryOff + 3] = 0; // reserved
    view.setUint16(entryOff + 4, 1, true); // color planes
    view.setUint16(entryOff + 6, 32, true); // bits per pixel
    view.setUint32(entryOff + 8, frame.bytes.length, true);
    view.setUint32(entryOff + 12, dataOffset, true);
    out.set(frame.bytes, dataOffset);
    dataOffset += frame.bytes.length;
  });

  return new Blob([out], { type: "image/x-icon" });
}

// === 純 JS 二進位編碼器：多頁圖片轉標準 PDF 1.4（零伺服器上傳） ===
export async function buildImagesPdfBlob(imageEntries, options = {}) {
  // imageEntries: Array<{ file?: File, canvas?: HTMLCanvasElement, jpegBytes?: Uint8Array, width?: number, height?: number }>
  const pageMode = options.pageMode || "a4"; // 'a4' | 'fit'
  const marginPt = options.marginPt ?? 24;
  const jpegQuality = options.quality ?? 0.85;
  const maxDim = options.maxDim ?? 2200;

  const pages = [];
  for (const entry of imageEntries) {
    let jpegBytes = entry.jpegBytes;
    let pxW = entry.width || 0;
    let pxH = entry.height || 0;

    if (!jpegBytes) {
      let canvas = entry.canvas;
      let ownedCanvas = false;
      if (!canvas && entry.file) {
        // 統一改由 renderImageToCanvas 解碼，同時相容 SVG 向量轉圖、EXIF 自動擺正、白底去透明與 16MP 安全上限
        const rendered = await renderImageToCanvas(entry.file, { maxDim, fillWhite: true });
        canvas = rendered.canvas;
        ownedCanvas = true;
      }
      if (!canvas) continue;
      pxW = canvas.width;
      pxH = canvas.height;
      let blob = null;
      try {
        blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", jpegQuality));
      } finally {
        if (ownedCanvas) releaseCanvas(canvas);
      }
      if (!blob) continue;
      jpegBytes = new Uint8Array(await blob.arrayBuffer());
    }
    pages.push({ jpegBytes, pxW, pxH });
  }

  if (pages.length === 0) throw new Error("沒有可寫入 PDF 的有效圖片。");

  const enc = new TextEncoder();
  const chunks = [];
  let offset = 0;
  const pushBytes = (u8) => {
    chunks.push(u8);
    offset += u8.length;
  };
  const pushStr = (s) => pushBytes(enc.encode(s));

  // PDF Header + binary hint comment
  pushBytes(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34, 0x0a, 0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a]));

  // Object numbering:
  // 1 = Catalog, 2 = Pages, then for page i (0..N-1):
  // pageObj = 3 + i*3, imgObj = 4 + i*3, contentObj = 5 + i*3
  const totalObjs = 2 + pages.length * 3;
  const objOffsets = new Array(totalObjs + 1).fill(0);

  const beginObj = (id) => {
    objOffsets[id] = offset;
    pushStr(`${id} 0 obj\n`);
  };
  const endObj = () => pushStr("endobj\n");

  beginObj(1);
  pushStr("<< /Type /Catalog /Pages 2 0 R >>\n");
  endObj();

  const kidsRef = pages.map((_, idx) => `${3 + idx * 3} 0 R`).join(" ");
  beginObj(2);
  pushStr(`<< /Type /Pages /Kids [ ${kidsRef} ] /Count ${pages.length} >>\n`);
  endObj();

  pages.forEach((p, idx) => {
    const pageId = 3 + idx * 3;
    const imgId = 4 + idx * 3;
    const cntId = 5 + idx * 3;

    let pageW;
    let pageH;
    let drawW;
    let drawH;
    let drawX;
    let drawY;

    if (pageMode === "fit") {
      // 以 96 DPI 換算點數，確保瀏覽器檢視比例自然
      pageW = Math.max(72, Number(((p.pxW * 72) / 96).toFixed(2)));
      pageH = Math.max(72, Number(((p.pxH * 72) / 96).toFixed(2)));
      drawW = pageW;
      drawH = pageH;
      drawX = 0;
      drawY = 0;
    } else {
      // A4 自動依據圖片橫直向選擇直式(595x842)或橫式(842x595)
      const landscape = p.pxW > p.pxH * 1.1;
      pageW = landscape ? 841.89 : 595.28;
      pageH = landscape ? 595.28 : 841.89;
      const availW = Math.max(72, pageW - marginPt * 2);
      const availH = Math.max(72, pageH - marginPt * 2);
      const scale = Math.min(availW / p.pxW, availH / p.pxH);
      drawW = Number((p.pxW * scale).toFixed(2));
      drawH = Number((p.pxH * scale).toFixed(2));
      drawX = Number(((pageW - drawW) / 2).toFixed(2));
      drawY = Number(((pageH - drawH) / 2).toFixed(2));
    }

    const contentStream = `q\n${drawW} 0 0 ${drawH} ${drawX} ${drawY} cm\n/Im0 Do\nQ\n`;
    const contentBytes = enc.encode(contentStream);

    beginObj(pageId);
    pushStr(
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageW.toFixed(2)} ${pageH.toFixed(2)}] ` +
        `/Resources << /XObject << /Im0 ${imgId} 0 R >> >> /Contents ${cntId} 0 R >>\n`
    );
    endObj();

    beginObj(imgId);
    pushStr(
      `<< /Type /XObject /Subtype /Image /Width ${p.pxW} /Height ${p.pxH} ` +
        `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${p.jpegBytes.length} >>\nstream\n`
    );
    pushBytes(p.jpegBytes);
    pushStr("\nendstream\n");
    endObj();

    beginObj(cntId);
    pushStr(`<< /Length ${contentBytes.length} >>\nstream\n`);
    pushBytes(contentBytes);
    pushStr("endstream\n");
    endObj();
  });

  const xrefOffset = offset;
  pushStr(`xref\n0 ${totalObjs + 1}\n`);
  pushStr("0000000000 65535 f \n");
  for (let id = 1; id <= totalObjs; id++) {
    pushStr(`${String(objOffsets[id]).padStart(10, "0")} 00000 n \n`);
  }
  pushStr(
    `trailer\n<< /Size ${totalObjs + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`
  );

  return new Blob(chunks, { type: "application/pdf" });
}

// === 純 JS 標準 IEEE CRC32（供本地 ZIP 打包與 PNG8 編碼共用） ===
const CRC32_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    tbl[i] = c >>> 0;
  }
  return tbl;
})();

export function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC32_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function _utf8Bytes(str) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(String(str));
  const s = String(str);
  const out = [];
  for (let i = 0; i < s.length; i++) {
    let cp = s.codePointAt(i);
    if (cp > 0xffff) i++;
    if (cp < 0x80) out.push(cp);
    else if (cp < 0x800) out.push(0xc0 | (cp >> 6), 0x80 | (cp & 0x3f));
    else if (cp < 0x10000) out.push(0xe0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
    else out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
  }
  return new Uint8Array(out);
}

/** 純 JS 同步 ZIP_STORED 位元組建構器（可選擇保留內部斜線路徑以封裝標準 OOXML .docx）。 */
export function buildZipStoredBytes(entries, { preservePaths = false } = {}) {
  const seen = new Map();
  const prepared = [];

  for (const ent of entries) {
    const rawBytes = ent.bytes instanceof Uint8Array ? ent.bytes : new Uint8Array(ent.bytes || []);
    const origName = preservePaths
      ? String(ent.name || "file").replace(/\\+/g, "/").replace(/^\/+/, "")
      : String(ent.name || "file").replace(/[\\/]+/g, "_");
    const key = origName.toLowerCase();
    let finalName = origName;
    if (seen.has(key)) {
      const n = seen.get(key) + 1;
      seen.set(key, n);
      const dot = origName.lastIndexOf(".");
      finalName = dot > 0 ? `${origName.slice(0, dot)} (${n})${origName.slice(dot)}` : `${origName} (${n})`;
    } else {
      seen.set(key, 1);
    }
    prepared.push({
      nameBytes: _utf8Bytes(finalName),
      data: rawBytes,
      crc: crc32(rawBytes),
    });
  }

  const parts = [];
  const cdParts = [];
  let offset = 0;

  for (const item of prepared) {
    const nLen = item.nameBytes.length;
    const dLen = item.data.length;

    const lh = new Uint8Array(30 + nLen);
    const lv = new DataView(lh.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint16(4, 20, true);
    lv.setUint16(6, 0x0800, true);
    lv.setUint16(8, 0, true);
    lv.setUint16(10, 0, true);
    lv.setUint16(12, 0x5421, true);
    lv.setUint32(14, item.crc, true);
    lv.setUint32(18, dLen, true);
    lv.setUint32(22, dLen, true);
    lv.setUint16(26, nLen, true);
    lv.setUint16(28, 0, true);
    lh.set(item.nameBytes, 30);

    const ch = new Uint8Array(46 + nLen);
    const cv = new DataView(ch.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint16(4, 20, true);
    cv.setUint16(6, 20, true);
    cv.setUint16(8, 0x0800, true);
    cv.setUint16(10, 0, true);
    cv.setUint16(12, 0, true);
    cv.setUint16(14, 0x5421, true);
    cv.setUint32(16, item.crc, true);
    cv.setUint32(20, dLen, true);
    cv.setUint32(24, dLen, true);
    cv.setUint16(28, nLen, true);
    cv.setUint16(30, 0, true);
    cv.setUint16(32, 0, true);
    cv.setUint16(34, 0, true);
    cv.setUint16(36, 0, true);
    cv.setUint32(38, 0, true);
    cv.setUint32(42, offset, true);
    ch.set(item.nameBytes, 46);

    parts.push(lh, item.data);
    cdParts.push(ch);
    offset += lh.length + dLen;
  }

  let cdSize = 0;
  for (const ch of cdParts) cdSize += ch.length;

  const eocd = new Uint8Array(22);
  const ev = new DataView(eocd.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(4, 0, true);
  ev.setUint16(6, 0, true);
  ev.setUint16(8, prepared.length, true);
  ev.setUint16(10, prepared.length, true);
  ev.setUint32(12, cdSize, true);
  ev.setUint32(16, offset, true);
  ev.setUint16(20, 0, true);

  const totalLen = offset + cdSize + 22;
  const out = new Uint8Array(totalLen);
  let pos = 0;
  for (const p of parts) {
    out.set(p, pos);
    pos += p.length;
  }
  for (const ch of cdParts) {
    out.set(ch, pos);
    pos += ch.length;
  }
  out.set(eocd, pos);
  return out;
}

/** 支援混合壓縮方式（STORE=0 / DEFLATE=8）與原樣壓縮串流直拷的標準 PKZIP 封裝器（保留 OOXML 完整目錄結構）。 */
export function buildZipMixedBytes(entries) {
  const parts = [];
  const cdParts = [];
  let offset = 0;

  for (const item of entries) {
    const cleanName = String(item.name || "entry").replace(/\\/g, "/");
    const nameBytes = _utf8Bytes(cleanName);
    const data = item.data instanceof Uint8Array ? item.data : new Uint8Array(item.data || 0);
    const compLen = data.byteLength;
    const uncompLen = Number.isFinite(Number(item.uncompressedSize)) ? Number(item.uncompressedSize) >>> 0 : compLen;
    const method = Number(item.method) === 8 ? 8 : 0;
    const crc = (Number(item.crc32) >>> 0);
    const nLen = nameBytes.length;

    const lh = new Uint8Array(30 + nLen);
    const lv = new DataView(lh.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint16(4, 20, true);
    lv.setUint16(6, 0x0800, true); // UTF-8 檔名，無 Data Descriptor 位元（於此標頭直接給精確長度與 CRC）
    lv.setUint16(8, method, true);
    lv.setUint16(10, 0, true);
    lv.setUint16(12, 0x5421, true);
    lv.setUint32(14, crc, true);
    lv.setUint32(18, compLen, true);
    lv.setUint32(22, uncompLen, true);
    lv.setUint16(26, nLen, true);
    lv.setUint16(28, 0, true);
    lh.set(nameBytes, 30);

    const ch = new Uint8Array(46 + nLen);
    const cv = new DataView(ch.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint16(4, 20, true);
    cv.setUint16(6, 20, true);
    cv.setUint16(8, 0x0800, true);
    cv.setUint16(10, method, true);
    cv.setUint16(12, 0, true);
    cv.setUint16(14, 0x5421, true);
    cv.setUint32(16, crc, true);
    cv.setUint32(20, compLen, true);
    cv.setUint32(24, uncompLen, true);
    cv.setUint16(28, nLen, true);
    cv.setUint16(30, 0, true);
    cv.setUint16(32, 0, true);
    cv.setUint16(34, 0, true);
    cv.setUint16(36, 0, true);
    cv.setUint32(38, 0, true);
    cv.setUint32(42, offset, true);
    ch.set(nameBytes, 46);

    parts.push(lh, data);
    cdParts.push(ch);
    offset += lh.length + compLen;
  }

  let cdSize = 0;
  for (const ch of cdParts) cdSize += ch.length;

  const eocd = new Uint8Array(22);
  const ev = new DataView(eocd.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(4, 0, true);
  ev.setUint16(6, 0, true);
  ev.setUint16(8, entries.length, true);
  ev.setUint16(10, entries.length, true);
  ev.setUint32(12, cdSize, true);
  ev.setUint32(16, offset, true);
  ev.setUint16(20, 0, true);

  const out = new Uint8Array(offset + cdSize + 22);
  let pos = 0;
  for (const p of parts) {
    out.set(p, pos);
    pos += p.length;
  }
  for (const ch of cdParts) {
    out.set(ch, pos);
    pos += ch.length;
  }
  out.set(eocd, pos);
  return out;
}

// === 純 JS 瀏覽器端免壓縮 ZIP_STORED 批次打包器（支援 UTF-8 繁中檔名，0% VPS 流量） ===
export async function buildZipStoredBlob(entries) {
  // entries: Array<{ name: string, blob?: Blob, bytes?: Uint8Array, data?: Uint8Array }>
  const materialized = [];
  for (const ent of entries) {
    let rawBytes;
    if (ent?.bytes instanceof Uint8Array) {
      rawBytes = ent.bytes;
    } else if (ent?.data instanceof Uint8Array) {
      rawBytes = ent.data;
    } else if (ent?.bytes) {
      rawBytes = new Uint8Array(ent.bytes);
    } else if (ent?.data) {
      rawBytes = new Uint8Array(ent.data);
    } else if (ent?.blob && typeof ent.blob.arrayBuffer === "function") {
      rawBytes = new Uint8Array(await ent.blob.arrayBuffer());
    } else {
      throw new Error(`ZIP 打包項目「${ent?.name || "未知"}」缺少有效位元組內容`);
    }
    materialized.push({ name: ent.name, bytes: rawBytes });
  }
  return new Blob([buildZipStoredBytes(materialized, { preservePaths: false })], { type: "application/zip" });
}

// === 純 JS Median-Cut 索引色 PNG8 調色盤壓縮器（搭配原生 CompressionStream zlib，省 50–75% 體積） ===
function _makePngChunk(typeAscii, dataBytes) {
  const len = dataBytes.length;
  const out = new Uint8Array(12 + len);
  const view = new DataView(out.buffer);
  view.setUint32(0, len, false);
  for (let i = 0; i < 4; i++) out[4 + i] = typeAscii.charCodeAt(i);
  out.set(dataBytes, 8);
  const crcVal = crc32(out.subarray(4, 8 + len));
  view.setUint32(8 + len, crcVal, false);
  return out;
}

async function _zlibCompress(bytes) {
  if (typeof CompressionStream === "undefined") return null;
  const cs = new CompressionStream("deflate");
  const writer = cs.writable.getWriter();
  writer.write(bytes);
  writer.close();
  const ab = await new Response(cs.readable).arrayBuffer();
  return new Uint8Array(ab);
}

export async function encodeCanvasToPng8(canvas, maxColors = 256) {
  if (typeof CompressionStream === "undefined") return null;
  const w = canvas.width;
  const h = canvas.height;
  const { data } = canvas.getContext("2d").getImageData(0, 0, w, h);

  const targetColors = Math.max(16, Math.min(256, maxColors));
  // 以 5-bit RGB + 4-bit Alpha 聚類直方圖（快速且低記憶體，O(1) 像素對應）
  const hist = new Map();
  let hasTransparent = false;
  let hasSemiAlpha = false;

  for (let i = 0; i < data.length; i += 4) {
    const a = data[i + 3];
    if (a < 16) {
      hasTransparent = true;
      continue;
    }
    if (a < 250) hasSemiAlpha = true;
    const r = data[i];
    const g = data[i + 1];
    const b = data[i + 2];
    const key = ((r >> 3) << 14) | ((g >> 3) << 9) | ((b >> 3) << 4) | (a >> 4);
    let bucket = hist.get(key);
    if (!bucket) {
      bucket = { key, rSum: 0, gSum: 0, bSum: 0, aSum: 0, count: 0 };
      hist.set(key, bucket);
    }
    bucket.rSum += r;
    bucket.gSum += g;
    bucket.bSum += b;
    bucket.aSum += a;
    bucket.count++;
  }

  const buckets = [...hist.values()].map((bk) => ({
    key: bk.key,
    r: bk.rSum / bk.count,
    g: bk.gSum / bk.count,
    b: bk.bSum / bk.count,
    a: bk.aSum / bk.count,
    count: bk.count,
  }));

  const palette = [];
  if (hasTransparent) palette.push([0, 0, 0, 0]);
  const availSlots = Math.max(1, targetColors - palette.length);

  if (buckets.length <= availSlots) {
    for (const bk of buckets) {
      palette.push([Math.round(bk.r), Math.round(bk.g), Math.round(bk.b), Math.round(bk.a)]);
    }
  } else {
    // Median-Cut 分割箱體
    const makeBox = (items) => {
      let rMin = 255, rMax = 0, gMin = 255, gMax = 0, bMin = 255, bMax = 0, aMin = 255, aMax = 0;
      let total = 0;
      for (const it of items) {
        if (it.r < rMin) rMin = it.r;
        if (it.r > rMax) rMax = it.r;
        if (it.g < gMin) gMin = it.g;
        if (it.g > gMax) gMax = it.g;
        if (it.b < bMin) bMin = it.b;
        if (it.b > bMax) bMax = it.b;
        if (it.a < aMin) aMin = it.a;
        if (it.a > aMax) aMax = it.a;
        total += it.count;
      }
      const rSpan = rMax - rMin;
      const gSpan = gMax - gMin;
      const bSpan = bMax - bMin;
      const aSpan = aMax - aMin;
      const maxSpan = Math.max(rSpan, gSpan, bSpan, aSpan);
      const axis = maxSpan === gSpan ? "g" : maxSpan === rSpan ? "r" : maxSpan === bSpan ? "b" : "a";
      return { items, total, maxSpan, axis, priority: maxSpan * Math.sqrt(total) };
    };

    const boxes = [makeBox(buckets)];
    while (boxes.length < availSlots) {
      let bestIdx = -1;
      let bestPrio = 0;
      for (let i = 0; i < boxes.length; i++) {
        if (boxes[i].items.length > 1 && boxes[i].priority > bestPrio) {
          bestPrio = boxes[i].priority;
          bestIdx = i;
        }
      }
      if (bestIdx < 0) break;
      const box = boxes.splice(bestIdx, 1)[0];
      const ax = box.axis;
      box.items.sort((x, y) => x[ax] - y[ax]);
      const half = box.total / 2;
      let acc = 0;
      let splitAt = 1;
      for (let i = 0; i < box.items.length - 1; i++) {
        acc += box.items[i].count;
        if (acc >= half) {
          splitAt = i + 1;
          break;
        }
      }
      boxes.push(makeBox(box.items.slice(0, splitAt)), makeBox(box.items.slice(splitAt)));
    }

    for (const box of boxes) {
      let rs = 0, gs = 0, bs = 0, as = 0, cnt = 0;
      for (const it of box.items) {
        rs += it.r * it.count;
        gs += it.g * it.count;
        bs += it.b * it.count;
        as += it.a * it.count;
        cnt += it.count;
      }
      palette.push([Math.round(rs / cnt), Math.round(gs / cnt), Math.round(bs / cnt), Math.round(as / cnt)]);
    }
  }

  if (palette.length === 0) palette.push([255, 255, 255, 255]);

  // 建立 5-bit 顏色鍵 → 最近調色盤索引快取
  const keyToIdx = new Map();
  const startIdx = hasTransparent ? 1 : 0;
  for (const bk of buckets) {
    let bestI = startIdx < palette.length ? startIdx : 0;
    let bestDist = Infinity;
    for (let i = startIdx; i < palette.length; i++) {
      const p = palette[i];
      const dr = bk.r - p[0];
      const dg = bk.g - p[1];
      const db = bk.b - p[2];
      const da = bk.a - p[3];
      const dist = dr * dr * 0.3 + dg * dg * 0.59 + db * db * 0.11 + da * da * 0.5;
      if (dist < bestDist) {
        bestDist = dist;
        bestI = i;
      }
    }
    keyToIdx.set(bk.key, bestI);
  }

  // 寫入 PNG 掃描列（每列開頭 1 byte 濾波器型別 0 = None）
  const rawScan = new Uint8Array(h * (1 + w));
  for (let y = 0; y < h; y++) {
    const rowOut = y * (1 + w);
    rawScan[rowOut] = 0;
    const rowIn = y * w * 4;
    for (let x = 0; x < w; x++) {
      const si = rowIn + x * 4;
      const a = data[si + 3];
      if (a < 16 && hasTransparent) {
        rawScan[rowOut + 1 + x] = 0;
      } else {
        const key = ((data[si] >> 3) << 14) | ((data[si + 1] >> 3) << 9) | ((data[si + 2] >> 3) << 4) | (a >> 4);
        rawScan[rowOut + 1 + x] = keyToIdx.get(key) ?? 0;
      }
    }
  }

  const idatBytes = await _zlibCompress(rawScan);
  if (!idatBytes) return null;

  const ihdr = new Uint8Array(13);
  const iv = new DataView(ihdr.buffer);
  iv.setUint32(0, w, false);
  iv.setUint32(4, h, false);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 3; // indexed-color (PLTE)
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const plte = new Uint8Array(palette.length * 3);
  palette.forEach((p, i) => {
    plte[i * 3] = p[0];
    plte[i * 3 + 1] = p[1];
    plte[i * 3 + 2] = p[2];
  });

  const chunks = [
    new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]),
    _makePngChunk("IHDR", ihdr),
    _makePngChunk("PLTE", plte),
  ];

  if (hasTransparent || hasSemiAlpha) {
    const trns = new Uint8Array(palette.length);
    palette.forEach((p, i) => {
      trns[i] = p[3];
    });
    chunks.push(_makePngChunk("tRNS", trns));
  }

  chunks.push(_makePngChunk("IDAT", idatBytes));
  chunks.push(_makePngChunk("IEND", new Uint8Array(0)));
  return new Blob(chunks, { type: "image/png" });
}

// === 純 JS 安全 SVG 精簡與本地高解析渲染（免伺服器 XXE/SSRF 風險，0% VPS CPU） ===
export function sanitizeSvgText(svgText) {
  let out = String(svgText || "")
    .replace(/<!DOCTYPE\b[^[>]*(?:\[[\s\S]*?\])?\s*>/gi, "")
    .replace(/<!ENTITY\b[^>]*>/gi, "");
  for (let pass = 0; pass < 4; pass++) {
    const prev = out;
    // 先迭代剝除成對危險標籤，防止 <scr<script></script>ipt> 類嵌套混淆
    for (let nested = 0; nested < 4; nested++) {
      const before = out;
      out = out
        .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, "")
        .replace(/<(?:foreignObject|iframe|object|embed)\b[^>]*>[\s\S]*?<\/(?:foreignObject|iframe|object|embed)>/gi, "");
      if (out === before) break;
    }
    out = out
      .replace(/<\/?(?:script|foreignObject|iframe|object|embed)\b[^>]*\/?>/gi, "")
      .replace(/(<[a-zA-Z][a-zA-Z0-9:_-]*)\s*\/+(?=\s*on[a-z]+\s*=)/gi, "$1 ")
      .replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "")
      .replace(
        /\s(?:xlink:)?href\s*=\s*(?:"\s*(?:javascript|vbscript|data\s*:\s*(?:text\/html|image\/svg\+xml))[^"]*"|'\s*(?:javascript|vbscript|data\s*:\s*(?:text\/html|image\/svg\+xml))[^']*'|[^\s>]*(?:javascript|vbscript):[^\s>]*)/gi,
        ""
      );
    if (out === prev) break;
  }
  return out;
}

/**
 * 判斷「圖片轉 Word (.docx)」是否應交由瀏覽器本地直接嵌圖封裝（0% VPS）。
 * - SVG 一律強制於瀏覽器沙箱本地處理（防伺服器 XXE/SSRF）。
 * - 一般點陣照片僅於 pdfMode === "embed" 時走本地直接嵌圖；
 *   若為 "ocr"（PP-OCRv6）或 "llm"（AI 視覺高還原），必須交由伺服器執行辨識，絕不劫持。
 */
export function shouldRunImageToDocxLocally(item) {
  if (!item) return false;
  const normExt = String(item.normExt || item.source_ext || "").toLowerCase().trim();
  if (normExt === "svg") return true;
  const mode = String(item.pdfMode || item.pdf_mode || "").toLowerCase().trim();
  return mode === "embed";
}

export function optimizeSvgText(svgText) {
  return sanitizeSvgText(svgText)
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<metadata\b[^>]*>[\s\S]*?<\/metadata>/gi, "")
    .replace(/\s+(?:inkscape|sodipodi|sketch):[a-zA-Z0-9_-]+\s*=\s*(?:"[^"]*"|'[^']*')/g, "")
    .replace(/>\s+</g, "><")
    .replace(/\s{2,}/g, " ")
    .trim();
}

/** 正規化圖片渲染參數（統一相容 maxDim / maxDimension、fillWhite / fillBg / fillBackground 與浮水印別名）。 */
export function normalizeRenderCanvasOptions(options = {}) {
  const opts = options || {};
  const rawMax = opts.maxDim ?? opts.maxDimension ?? 0;
  const maxDim = Math.max(0, Math.round(Number(rawMax) || 0));
  let fillColor = null;
  if (typeof opts.fillBackground === "string" && opts.fillBackground.trim()) {
    fillColor = opts.fillBackground.trim();
  } else if (typeof opts.fillBg === "string" && opts.fillBg.trim()) {
    fillColor = opts.fillBg.trim();
  } else if (opts.fillWhite) {
    fillColor = "#FFFFFF";
  }
  const watermarkOpts = {
    ...(opts.watermarkTiled !== undefined ? { tiled: Boolean(opts.watermarkTiled) } : {}),
    ...(opts.watermarkOpacity !== undefined ? { opacity: Number(opts.watermarkOpacity) } : {}),
    ...(opts.watermarkColor ? { color: opts.watermarkColor } : {}),
    ...(opts.watermarkOpts || {}),
  };
  return { maxDim, fillColor, watermarkOpts };
}

export async function renderSvgFileToCanvas(file, options = {}) {
  const normOpts = normalizeRenderCanvasOptions(options);
  const raw = await file.text();
  const safeSvg = sanitizeSvgText(raw);
  const blob = new Blob([safeSvg], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  try {
    const img = await new Promise((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("無法解析此 SVG 檔案內容。"));
      el.src = url;
    });
    const scaleFactor = Math.max(1, Math.min(4, Number(options.svgScale ?? options.scale) || 2));
    const baseW = img.naturalWidth || 800;
    const baseH = img.naturalHeight || 600;
    let w = Math.min(4096, Math.max(16, Math.round(baseW * scaleFactor)));
    let h = Math.min(4096, Math.max(16, Math.round(baseH * scaleFactor)));
    const maxDim = normOpts.maxDim;
    if (maxDim > 0 && Math.max(w, h) > maxDim) {
      const sc = maxDim / Math.max(w, h);
      w = Math.max(1, Math.round(w * sc));
      h = Math.max(1, Math.round(h * sc));
    }

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (normOpts.fillColor) {
      ctx.fillStyle = normOpts.fillColor;
      ctx.fillRect(0, 0, w, h);
    }
    ctx.drawImage(img, 0, 0, w, h);
    if (options.watermarkText) drawWatermarkOnCanvas(ctx, w, h, options.watermarkText, normOpts.watermarkOpts);
    return { canvas, width: w, height: h, origWidth: baseW, origHeight: baseH };
  } finally {
    URL.revokeObjectURL(url);
  }
}

// === 圖片解碼、旋轉、翻轉、浮水印與本地轉檔 ===
export async function decodeImageBitmapSafe(file) {
  try {
    return await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    return await createImageBitmap(file);
  }
}

export function drawWatermarkOnCanvas(ctx, width, height, text, opts = {}) {
  const clean = (text || "").trim();
  if (!clean) return;
  const opacity = opts.opacity ?? 0.22;
  const color = opts.color || "#0f172a";
  const tiled = opts.tiled !== false;
  const fontSize = Math.max(14, Math.min(72, Math.round(Math.min(width, height) * (opts.sizeRatio || 0.042))));

  ctx.save();
  ctx.globalAlpha = Math.max(0.05, Math.min(0.85, opacity));
  ctx.fillStyle = color;
  ctx.font = `600 ${fontSize}px "PingFang TC", "Noto Sans TC", system-ui, sans-serif`;
  ctx.textBaseline = "middle";

  if (tiled) {
    ctx.textAlign = "center";
    const textW = ctx.measureText(clean).width;
    const stepX = Math.max(textW + fontSize * 2.4, width / 3.2);
    const stepY = Math.max(fontSize * 4.5, height / 4.2);
    const diag = Math.hypot(width, height);
    ctx.translate(width / 2, height / 2);
    ctx.rotate((-28 * Math.PI) / 180);
    for (let y = -diag / 2; y <= diag / 2; y += stepY) {
      for (let x = -diag / 2; x <= diag / 2; x += stepX) {
        ctx.fillText(clean, x, y);
      }
    }
  } else {
    ctx.textAlign = "right";
    ctx.fillText(clean, width - fontSize, height - fontSize);
  }
  ctx.restore();
}

/** 渲染來源圖片至 Canvas（支援一般圖片與 SVG、等比縮放、旋轉 90/180/270、翻轉、浮水印）。 */
export async function renderImageToCanvas(file, options = {}) {
  if (/\.svg$/i.test(file?.name || "") || file?.type === "image/svg+xml") {
    return renderSvgFileToCanvas(file, options);
  }
  const normOpts = normalizeRenderCanvasOptions(options);
  const bitmap = await decodeImageBitmapSafe(file);
  try {
    const rotate = ((Number(options.rotateDeg) || 0) % 360 + 360) % 360;
    const swapWH = rotate === 90 || rotate === 270;
    const rawW = swapWH ? bitmap.height : bitmap.width;
    const rawH = swapWH ? bitmap.width : bitmap.height;
    const clamped = clampCanvasDimensions(rawW, rawH, normOpts.maxDim);
    const w = clamped.width;
    const h = clamped.height;

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";

    if (normOpts.fillColor) {
      ctx.fillStyle = normOpts.fillColor;
      ctx.fillRect(0, 0, w, h);
    }

    ctx.save();
    ctx.translate(w / 2, h / 2);
    if (rotate) ctx.rotate((rotate * Math.PI) / 180);
    ctx.scale(options.flipH ? -1 : 1, options.flipV ? -1 : 1);
    const drawW = swapWH ? h : w;
    const drawH = swapWH ? w : h;
    ctx.drawImage(bitmap, -drawW / 2, -drawH / 2, drawW, drawH);
    ctx.restore();

    if (options.watermarkText) {
      drawWatermarkOnCanvas(ctx, w, h, options.watermarkText, normOpts.watermarkOpts);
    }

    let finalCanvas = canvas;
    let finalW = w;
    let finalH = h;
    let trimmed = false;

    if (options.autoTrim && finalW >= 16 && finalH >= 16) {
      const imgData = finalCanvas.getContext("2d").getImageData(0, 0, finalW, finalH);
      const b = computeAutoTrimBounds(imgData.data, finalW, finalH, 18);
      if (b.trimmed) {
        const tc = document.createElement("canvas");
        tc.width = b.w;
        tc.height = b.h;
        tc.getContext("2d").drawImage(finalCanvas, b.x, b.y, b.w, b.h, 0, 0, b.w, b.h);
        releaseCanvas(finalCanvas);
        finalCanvas = tc;
        finalW = b.w;
        finalH = b.h;
        trimmed = true;
      }
    }

    if (options.docEnhance) {
      const ectx = finalCanvas.getContext("2d");
      const imgData = ectx.getImageData(0, 0, finalW, finalH);
      enhanceDocumentScanRgba(imgData.data, finalW, finalH);
      ectx.putImageData(imgData, 0, 0);
    }

    return {
      canvas: finalCanvas,
      width: finalW,
      height: finalH,
      origWidth: bitmap.width,
      origHeight: bitmap.height,
      trimmed,
      cappedBySafeLimit: clamped.cappedBySafeLimit,
    };
  } finally {
    bitmap.close();
  }
}

/**
 * 瀏覽器本地照片全能轉換與壓縮（支援輸出 JPG / WebP / AVIF / PNG / BMP / ICO / PDF）。
 * 回傳 null 表示此格式需交由 VPS 後端處理（例如 Apple HEIC 或需要保留原始 EXIF 時）。
 */
export async function processImageLocally(item, caps, helpers = {}) {
  const onProgress = typeof helpers?.onProgress === "function" ? helpers.onProgress : null;
  const targetExt = item.action === "compress" ? item.normExt : item.target;
  const quality = QUALITY_MAP[item.preset] ?? 0.75;
  onProgress?.(18, "正在瀏覽器解碼與準備影像…");

  // SVG 壓縮瘦身（純文字精簡＋安全淨化，零上傳）
  if (item.normExt === "svg" && targetExt === "svg") {
    const raw = await item.file.text();
    const minified = optimizeSvgText(raw);
    // 一律輸出經 sanitizeSvgText / optimizeSvgText 淨化後的結果，絕不因體積未變小而回傳含惡意腳本的原檔
    const outBlob = new Blob([minified], { type: "image/svg+xml;charset=utf-8" });
    const stem = item.name.replace(/\.[^.]+$/, "");
    const outName = `${stem}_compressed.svg`;
    const blobUrl = URL.createObjectURL(outBlob);
    const deltaPct = item.file.size > 0 ? Number((((outBlob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
    recordLocalSavings(item.file.size);
    return {
      id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
      isLocal: true,
      status: "done",
      category: "image",
      action: item.action,
      original_filename: item.name,
      source_ext: "svg",
      target_ext: "svg",
      original_size: item.file.size,
      output_filename: outName,
      output_size: outBlob.size,
      delta_pct: deltaPct,
      engine_used: "瀏覽器 SVG 淨化精簡器（本地零上傳）",
      note:
        outBlob.size < item.file.size
          ? "已移除註解、編輯器中繼資料與腳本 · 零上傳不扣額度"
          : "已完成安全淨化（原檔已極精簡） · 零上傳不扣額度",
      created_at: Date.now() / 1000,
      blobUrl,
      blob: outBlob,
      previewType: "image",
    };
  }

  // 照片轉 Word 若選用伺服器 OCR / AI 視覺還原，絕不在此劫持為純圖片嵌入，直接交回伺服器處理
  if (targetExt === "docx" && !shouldRunImageToDocxLocally(item)) {
    return null;
  }

  const needsWhite = targetExt === "jpg" || targetExt === "bmp" || targetExt === "pdf";

  const rendered = await renderImageToCanvas(item.file, {
    maxDim: item.maxDim || 0,
    rotateDeg: item.rotateDeg || 0,
    svgScale: item.preset === "high" ? 3 : item.preset === "small" ? 1 : 2,
    fillWhite: needsWhite || Boolean(item.docEnhance),
    autoTrim: Boolean(item.autoTrim),
    docEnhance: Boolean(item.docEnhance),
    watermarkText: item.watermarkText || "",
  });

  const { canvas, width: w, height: h, trimmed: wasTrimmed, cappedBySafeLimit } = rendered;
  let blob = null;
  let engineLabel = "瀏覽器 Canvas（本地零上傳）";
  const notes = [];

  const targetKb = Math.max(0, Math.min(20480, Number(item.targetKb) || 0));

  try {
    if (targetExt === "jpg") {
      if (targetKb > 0) {
        const res = await encodeCanvasToTargetKb(canvas, "image/jpeg", targetKb);
        if (!res) return null;
        blob = res.blob;
        notes.push(`本地精準控量 ≤ ${targetKb} KB（實測 ${(blob.size / 1024).toFixed(1)} KB · Q${Math.round(res.quality * 100)}）`);
        if (res.resized) notes.push(`自動微縮至 ${res.resized.w}×${res.resized.h}`);
      } else {
        blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
        if (!blob || blob.type !== "image/jpeg") return null;
      }
    } else if (targetExt === "webp") {
      if (!caps?.canvasWebp) return null;
      if (targetKb > 0) {
        const res = await encodeCanvasToTargetKb(canvas, "image/webp", targetKb);
        if (!res) return null;
        blob = res.blob;
        notes.push(`本地精準控量 ≤ ${targetKb} KB（實測 ${(blob.size / 1024).toFixed(1)} KB · Q${Math.round(res.quality * 100)}）`);
        if (res.resized) notes.push(`自動微縮至 ${res.resized.w}×${res.resized.h}`);
      } else {
        blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", quality));
        if (!blob || blob.type !== "image/webp") return null;
      }
    } else if (targetExt === "avif") {
      if (!caps?.canvasAvif) return null;
      if (targetKb > 0) {
        const res = await encodeCanvasToTargetKb(canvas, "image/avif", targetKb);
        if (!res) return null;
        blob = res.blob;
        notes.push(`本地精準控量 ≤ ${targetKb} KB（實測 ${(blob.size / 1024).toFixed(1)} KB · Q${Math.round(res.quality * 100)}）`);
        if (res.resized) notes.push(`自動微縮至 ${res.resized.w}×${res.resized.h}`);
      } else {
        blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/avif", quality));
        if (!blob || blob.type !== "image/avif") return null;
      }
      engineLabel = "瀏覽器原生 AVIF（本地零上傳）";
    } else if (targetExt === "png") {
      const losslessBlob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      if (!losslessBlob || losslessBlob.type !== "image/png") return null;
      blob = losslessBlob;

      // 壓縮模式或省空間等級自動在瀏覽器端執行 Median-Cut 256/128 色調色盤量化並取最小檔
      const wantQuant = item.action === "compress" || item.preset === "small" || item.preset === "balanced";
      if (wantQuant && caps?.compressionStream) {
        const colors = item.preset === "small" ? 128 : 256;
        try {
          const qBlob = await encodeCanvasToPng8(canvas, colors);
          if (qBlob && qBlob.size < blob.size) {
            blob = qBlob;
            engineLabel = "瀏覽器 PNG8 智慧調色盤（本地零上傳）";
            notes.push(`已於本地套用 ${colors} 色調色盤瘦身`);
          }
        } catch {
          // 退回標準 PNG
        }
      }
    } else if (targetExt === "bmp") {
      blob = encodeCanvasToBmp(canvas);
      engineLabel = "瀏覽器 BMP 編碼器（本地零上傳）";
    } else if (targetExt === "gif") {
      if (typeof helpers.encodeFramesToGifBlob !== "function") return null;
      const rgba = canvas.getContext("2d").getImageData(0, 0, w, h).data;
      blob = helpers.encodeFramesToGifBlob([{ rgba }], { width: w, height: h, dither: true });
      engineLabel = "瀏覽器 GIF89a LZW 編碼器（本地零上傳）";
    } else if (targetExt === "ico") {
      blob = await encodeCanvasToIco(canvas);
      engineLabel = "瀏覽器多尺寸 ICO 編碼器（本地零上傳）";
      notes.push("已產生多尺寸透明正方形 ICO");
    } else if (targetExt === "pdf") {
      blob = await buildImagesPdfBlob([{ canvas }], { pageMode: "a4", quality });
      engineLabel = "瀏覽器 PDF 產生器（本地零上傳）";
      notes.push("已封裝為標準 A4 PDF");
    } else if (targetExt === "docx") {
      blob = await buildImagesDocxBlob([{ canvas, name: item.name }], { quality });
      engineLabel = "瀏覽器 OOXML Word 產生器（本地零上傳）";
      notes.push("已封裝為標準 A4 Word (.DOCX)（純圖片嵌入）");
    } else {
      return null;
    }
  } finally {
    releaseCanvas(canvas);
  }

  if (cappedBySafeLimit) notes.push(`已自動套用行動端 16MP 安全像素上限 (${w}×${h})`);

  // 若為單純壓縮且無旋轉／縮放／浮水印／去白邊／掃描增強／目標 KB 限制，結果反而大於原檔則直接保留原檔
  if (
    item.action === "compress" &&
    targetExt === item.normExt &&
    !item.maxDim &&
    !item.rotateDeg &&
    !item.watermarkText &&
    !item.autoTrim &&
    !item.docEnhance &&
    !targetKb &&
    blob.size >= item.file.size
  ) {
    blob = item.file;
    notes.push("原圖已相當精簡，保留最小版本");
  }

  if (wasTrimmed) notes.push(`本地已自動去白邊 (${w}×${h})`);
  if (item.docEnhance) notes.push("本地已套用掃描增強");
  if (item.maxDim > 0) notes.push(`尺寸 ${w}×${h}`);
  if (item.rotateDeg) notes.push(`已旋轉 ${item.rotateDeg}°`);
  if (item.watermarkText) notes.push("已加浮水印");
  notes.push("零上傳・不扣後端額度");

  const stem = item.name.replace(/\.[^.]+$/, "");
  const suffix = item.action === "compress" && targetExt === item.normExt ? "_compressed" : "";
  const outName = `${stem}${suffix}.${targetExt}`;
  const blobUrl = URL.createObjectURL(blob);
  const deltaPct = item.file.size > 0 ? Number((((blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;

  recordLocalSavings(item.file.size);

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
    engine_used: engineLabel,
    note: notes.join(" · "),
    created_at: Date.now() / 1000,
    blobUrl,
    blob,
    previewType: targetExt === "pdf" ? null : "image",
  };
}

// === 純 JS Web Audio API 音訊解碼、剪輯、降採樣、單聲道與 PCM16 WAV 編碼 ===
export function encodeAudioBufferToWav(audioBuffer) {
  const numChannels = audioBuffer.numberOfChannels;
  const sampleRate = audioBuffer.sampleRate;
  const numFrames = audioBuffer.length;
  const bytesPerSample = 2;
  const blockAlign = numChannels * bytesPerSample;
  const dataSize = numFrames * blockAlign;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeAscii = (off, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
  };

  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * blockAlign, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(36, "data");
  view.setUint32(40, dataSize, true);

  const channels = [];
  for (let ch = 0; ch < numChannels; ch++) channels.push(audioBuffer.getChannelData(ch));

  let offset = 44;
  for (let i = 0; i < numFrames; i++) {
    for (let ch = 0; ch < numChannels; ch++) {
      const sample = Math.max(-1, Math.min(1, channels[ch][i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
  }

  return new Blob([buffer], { type: "audio/wav" });
}

const _yieldUiTick = () => new Promise((r) => setTimeout(r, 16));

export async function processAudioToWavLocally(file, options = {}) {
  const onProgress = typeof options.onProgress === "function" ? options.onProgress : null;
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!AudioCtx || !OfflineCtx) throw new Error("此瀏覽器不支援 Web Audio API");

  onProgress?.(8, "正在讀取本地檔案至瀏覽器記憶體…");
  await _yieldUiTick();
  const arrayBuf = await file.arrayBuffer();
  onProgress?.(25, "正在透過瀏覽器 Web Audio 解碼音軌…");
  await _yieldUiTick();
  const decodeCtx = new AudioCtx();
  let decoded;
  try {
    decoded = await decodeCtx.decodeAudioData(arrayBuf);
  } finally {
    decodeCtx.close().catch(() => {});
  }

  onProgress?.(55, "音軌解碼完成，正在分析片段與參數…");
  await _yieldUiTick();
  const totalDur = decoded.duration;
  const parsedStart =
    typeof options.trimStart === "string" ? parseTimecodeToSeconds(options.trimStart) : Number(options.trimStart);
  let startSec = Math.max(0, Math.min(totalDur, Number.isFinite(parsedStart) ? parsedStart : 0));
  const rawEnd =
    options.trimEnd != null && options.trimEnd !== ""
      ? typeof options.trimEnd === "string"
        ? parseTimecodeToSeconds(options.trimEnd)
        : Number(options.trimEnd)
      : totalDur;
  let endSec = Math.max(startSec + 0.05, Math.min(totalDur, Number.isFinite(rawEnd) ? rawEnd : totalDur));

  if (options.trimSilence) {
    const chArrays = [];
    for (let ch = 0; ch < decoded.numberOfChannels; ch++) chArrays.push(decoded.getChannelData(ch));
    const sIdx = Math.floor(startSec * decoded.sampleRate);
    const eIdx = Math.min(decoded.length, Math.ceil(endSec * decoded.sampleRate));
    const trimmed = findNonSilentRange(chArrays, decoded.sampleRate, {
      startFrame: sIdx,
      endFrame: eIdx,
      thresholdDb: options.silenceThresholdDb ?? -38,
      padSec: 0.06,
    });
    if (trimmed.endFrame > trimmed.startFrame) {
      startSec = trimmed.startFrame / decoded.sampleRate;
      endSec = Math.max(startSec + 0.05, trimmed.endFrame / decoded.sampleRate);
    }
  }
  const clipDur = Math.max(0.05, endSec - startSec);

  const targetRate = Math.max(8000, Math.min(48000, Number(options.sampleRate) || decoded.sampleRate));
  const targetChannels = options.mono ? 1 : Math.min(2, decoded.numberOfChannels);
  const frameCount = Math.max(1, Math.ceil(clipDur * targetRate));

  const offline = new OfflineCtx(targetChannels, frameCount, targetRate);
  const src = offline.createBufferSource();
  src.buffer = decoded;

  let destNode = offline.destination;
  if (options.normalize) {
    // 計算選定片段峰值增益並限制最大放大倍數以防底噪放大
    let peak = 0;
    const sIdx = Math.floor(startSec * decoded.sampleRate);
    const eIdx = Math.min(decoded.length, Math.ceil(endSec * decoded.sampleRate));
    for (let ch = 0; ch < decoded.numberOfChannels; ch++) {
      const data = decoded.getChannelData(ch);
      for (let i = sIdx; i < eIdx; i += 4) {
        const a = Math.abs(data[i]);
        if (a > peak) peak = a;
      }
    }
    if (peak > 0.01 && peak < 0.96) {
      const gain = offline.createGain();
      gain.gain.value = Math.min(4.0, 0.95 / peak);
      gain.connect(offline.destination);
      destNode = gain;
    }
  }

  src.connect(destNode);
  src.start(0, startSec, clipDur);
  onProgress?.(72, "正在瀏覽器本地混音與重取樣…");
  await _yieldUiTick();
  const rendered = await offline.startRendering();
  const gainDb = Number(options.gainDb) || 0;
  const fadeSec = Number(options.fadeSec) || 0;
  if (Math.abs(gainDb) >= 0.1 || fadeSec >= 0.05) {
    const chs = [];
    for (let ch = 0; ch < rendered.numberOfChannels; ch++) chs.push(rendered.getChannelData(ch));
    applyGainAndFadeToChannels(chs, rendered.sampleRate, { gainDb, fadeSec });
  }
  onProgress?.(88, "正在封裝無損 16-bit WAV 檔案…");
  await _yieldUiTick();
  const blob = encodeAudioBufferToWav(rendered);
  onProgress?.(98, "即將完成本地轉換…");

  return {
    blob,
    duration: clipDur,
    origDuration: totalDur,
    sampleRate: targetRate,
    channels: targetChannels,
  };
}

function _latin1FromBytes(u8) {
  let out = "";
  const chunk = 16384;
  for (let i = 0; i < u8.length; i += chunk) {
    const sub = u8.subarray(i, Math.min(u8.length, i + chunk));
    out += String.fromCharCode.apply(null, sub);
  }
  return out;
}

function _classifyPaperSizeMm(wMm, hMm) {
  const near = (a, b, tol) => Math.abs(a - b) <= tol;
  if (near(wMm, 210, 6) && near(hMm, 297, 6)) return "A4 直向";
  if (near(wMm, 297, 6) && near(hMm, 210, 6)) return "A4 橫向";
  if (near(wMm, 297, 8) && near(hMm, 420, 8)) return "A3 直向";
  if (near(wMm, 420, 8) && near(hMm, 297, 8)) return "A3 橫向";
  if (near(wMm, 148, 5) && near(hMm, 210, 5)) return "A5 直向";
  if (near(wMm, 210, 5) && near(hMm, 148, 5)) return "A5 橫向";
  if (near(wMm, 216, 6) && near(hMm, 279, 6)) return "Letter 直向";
  if (near(wMm, 279, 6) && near(hMm, 216, 6)) return "Letter 橫向";
  return `${wMm}×${hMm} mm`;
}

/**
 * 純 JS 瀏覽器端 PDF 結構即時快速體檢（0% VPS 算力、零上傳、完全離線可用）。
 * 解析 PDF 版本、密碼加密標記（/Encrypt）、總頁數（/Type /Pages /Count）、紙張尺寸（/MediaBox）與書籤／表單／影像結構。
 * 若遇高度壓縮之 PDF 1.5+ ObjStm 無法於明文精確判讀頁數，回傳 confident: false 讓前端自動改走伺服器檢視。
 */
export function inspectPdfBytesLocally(rawBytes) {
  const u8 = rawBytes instanceof Uint8Array ? rawBytes : new Uint8Array(rawBytes || 0);
  if (u8.byteLength < 8) {
    return { valid: false, confident: false };
  }
  const headSlice = u8.subarray(0, Math.min(u8.byteLength, 1024));
  const headText = _latin1FromBytes(headSlice);
  const verMatch = headText.match(/%PDF-(\d+\.\d+)/);
  if (!verMatch) {
    return { valid: false, confident: false };
  }
  const pdfVersion = verMatch[1];

  // 大檔僅掃描頭尾各 1.5 MB（涵蓋 PDF 標頭、Pages 根節點與 trailer），避免吃爆行動裝置記憶體
  const MAX_SIDE = 1536 * 1024;
  let text = "";
  if (u8.byteLength <= MAX_SIDE * 2) {
    text = _latin1FromBytes(u8);
  } else {
    text =
      _latin1FromBytes(u8.subarray(0, MAX_SIDE)) +
      "\n" +
      _latin1FromBytes(u8.subarray(u8.byteLength - MAX_SIDE));
  }

  const needsPass = /\/Encrypt\s*(?:<<|\d+\s+\d+\s+R)/.test(text);
  const hasObjStm = /\/Type\s*\/ObjStm\b/.test(text);

  // 解析 /Type /Pages 根樹的 /Count（取最大 /Count 即為全份文件總頁數，容許鍵值先後任意排列）
  let pagesTreeCount = 0;
  const pagesDictRe = /<<[\s\S]{0,600}?\/Type\s*\/Pages\b[\s\S]{0,600}?>>/g;
  let m;
  while ((m = pagesDictRe.exec(text)) !== null) {
    const cm = m[0].match(/\/Count\s+(\d+)/);
    if (cm) {
      const n = Number(cm[1]);
      if (Number.isFinite(n) && n > pagesTreeCount && n <= 100000) {
        pagesTreeCount = n;
      }
    }
  }
  // 補充比對 /Type /Page 葉節點數（排除 /Pages）
  let leafPageCount = 0;
  if (pagesTreeCount === 0) {
    const leafMatches = text.match(/\/Type\s*\/Page(?![a-zA-Z0-9])/g);
    leafPageCount = leafMatches ? leafMatches.length : 0;
  }
  const pageCount = pagesTreeCount > 0 ? pagesTreeCount : leafPageCount;

  // 解析第一組有效 /MediaBox 判定紙張規格
  let paperSize = "";
  const mbMatch = text.match(
    /\/MediaBox\s*\[\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\]/
  );
  if (mbMatch) {
    const wPt = Math.abs(Number(mbMatch[3]) - Number(mbMatch[1]));
    const hPt = Math.abs(Number(mbMatch[4]) - Number(mbMatch[2]));
    if (wPt > 10 && hPt > 10 && wPt < 50000 && hPt < 50000) {
      paperSize = _classifyPaperSizeMm(Math.round((wPt * 25.4) / 72), Math.round((hPt * 25.4) / 72));
    }
  }

  const hasTextLayer = /\/Type\s*\/Font\b|\/BaseFont\b/.test(text);
  const hasImages = /\/Subtype\s*\/Image\b/.test(text);
  const hasBookmarks = /\/Outlines\s+\d+\s+\d+\s+R|\/Type\s*\/Outlines\b/.test(text);
  const hasForms = /\/AcroForm\b/.test(text);

  const confident = needsPass || (pageCount > 0 && (!hasObjStm || pagesTreeCount > 0));
  return {
    valid: true,
    confident,
    pdf_version: pdfVersion,
    needs_pass: needsPass,
    page_count: pageCount,
    paper_size: paperSize,
    has_text_layer: hasTextLayer,
    has_images: hasImages,
    has_bookmarks: hasBookmarks,
    has_forms: hasForms,
    has_objstm: hasObjStm,
  };
}

/** 對瀏覽器 File 物件執行切片式本地 PDF 快速體檢（大檔亦僅讀取頭尾 ≤ 3 MB，0% VPS 流量）。 */
export async function inspectPdfFileLocally(file) {
  if (!file) return { valid: false, confident: false };
  const MAX_SIDE = 1536 * 1024;
  if (file.size <= MAX_SIDE * 2) {
    const ab = await file.arrayBuffer();
    return inspectPdfBytesLocally(new Uint8Array(ab));
  }
  const [headBuf, tailBuf] = await Promise.all([
    file.slice(0, MAX_SIDE).arrayBuffer(),
    file.slice(Math.max(0, file.size - MAX_SIDE)).arrayBuffer(),
  ]);
  const combined = new Uint8Array(headBuf.byteLength + tailBuf.byteLength);
  combined.set(new Uint8Array(headBuf), 0);
  combined.set(new Uint8Array(tailBuf), headBuf.byteLength);
  return inspectPdfBytesLocally(combined);
}

export function parseTimecodeToSeconds(raw) {
  const txt = String(raw || "").trim();
  if (!txt) return null;
  const parts = txt.split(":").map((s) => Number(s));
  if (parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
  if (parts.length === 1) return parts[0];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

/** 主工作台語音轉 WAV 本地分流（零 VPS 負擔，支援剪輯、響度峰值正規化與分階段即時進度回報）。 */
export async function processAudioJobLocally(item, onProgress = null) {
  const preset = AUDIO_PRESET_LOCAL[item.preset] || AUDIO_PRESET_LOCAL.balanced;
  const trimStart = parseTimecodeToSeconds(item.trimStart);
  const trimEnd = parseTimecodeToSeconds(item.trimEnd);
  const res = await processAudioToWavLocally(item.file, {
    sampleRate: preset.sampleRate,
    mono: preset.mono,
    trimStart: trimStart ?? 0,
    trimEnd: trimEnd ?? "",
    normalize: Boolean(item.audioNormalize),
    gainDb: Number(item.audioGainDb) || 0,
    fadeSec: Number(item.audioFade) || 0,
    onProgress,
  });

  const stem = item.name.replace(/\.[^.]+$/, "");
  const suffix = item.action === "compress" && item.normExt === "wav" ? "_compressed" : "";
  const outName = `${stem}${suffix}.wav`;
  const blobUrl = URL.createObjectURL(res.blob);
  const deltaPct = item.file.size > 0 ? Number((((res.blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;

  recordLocalSavings(item.file.size);

  const noteParts = [preset.label, `片長 ${res.duration.toFixed(1)}s`];
  if (item.category === "video") noteParts.unshift("瀏覽器直接提取影片音軌");
  if (trimStart != null || trimEnd != null) noteParts.push("已剪輯");
  if (item.audioNormalize) noteParts.push("已正規化音量");
  if (Number(item.audioGainDb || 0) !== 0) noteParts.push(`增益 ${Number(item.audioGainDb) > 0 ? "+" : ""}${Number(item.audioGainDb)} dB`);
  if (Number(item.audioFade || 0) > 0) noteParts.push(`淡入淡出 ${Number(item.audioFade)}s`);
  noteParts.push("零上傳不扣額度");

  return {
    id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
    isLocal: true,
    status: "done",
    category: item.category === "video" ? "video" : "audio",
    action: item.action,
    original_filename: item.name,
    source_ext: item.normExt,
    target_ext: "wav",
    original_size: item.file.size,
    output_filename: outName,
    output_size: res.blob.size,
    delta_pct: deltaPct,
    engine_used: "瀏覽器 Web Audio（本地零上傳）",
    note: noteParts.join(" · "),
    created_at: Date.now() / 1000,
    blobUrl,
    blob: res.blob,
    previewType: "audio",
  };
}

// === 客戶端媒體快速中繼資料探測（免上傳即可預覽片長與解析度） ===
export function probeMediaInBrowser(file, kind = "video") {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const el = document.createElement(kind === "audio" ? "audio" : "video");
    el.preload = "metadata";
    el.muted = true;
    const done = (result) => {
      URL.revokeObjectURL(url);
      el.removeAttribute("src");
      el.load();
      resolve(result);
    };
    const timer = setTimeout(() => done(null), 4000);
    el.onloadedmetadata = () => {
      clearTimeout(timer);
      done({
        duration: Number.isFinite(el.duration) ? el.duration : null,
        width: el.videoWidth || 0,
        height: el.videoHeight || 0,
      });
    };
    el.onerror = () => {
      clearTimeout(timer);
      done(null);
    };
    el.src = url;
  });
}

// === 客戶端影片截圖封面擷取（100% 本地零上傳） ===
export function captureVideoFrameLocally(file, timeSec = 0.5, format = "jpg", quality = 0.88) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement("video");
    video.preload = "auto";
    video.muted = true;
    video.playsInline = true;

    const cleanup = () => {
      URL.revokeObjectURL(url);
      video.removeAttribute("src");
      video.load();
    };

    const failTimer = setTimeout(() => {
      cleanup();
      reject(new Error("讀取影片畫面逾時（瀏覽器可能不支援此影片編碼）。"));
    }, 10000);

    video.onerror = () => {
      clearTimeout(failTimer);
      cleanup();
      reject(new Error("瀏覽器無法解碼此影片格式（如 MKV/AVI/HEVC）。"));
    };

    video.onloadedmetadata = () => {
      const targetTime = Math.max(0, Math.min(Math.max(0, (video.duration || 1) - 0.05), Number(timeSec) || 0));
      video.currentTime = targetTime;
    };

    video.onseeked = () => {
      clearTimeout(failTimer);
      let canvas = null;
      try {
        const w = video.videoWidth;
        const h = video.videoHeight;
        if (!w || !h) throw new Error("無法取得有效影片畫面尺寸。");
        canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(video, 0, 0, w, h);
        const mime = format === "png" ? "image/png" : format === "webp" ? "image/webp" : "image/jpeg";
        const capturedCanvas = canvas;
        canvas.toBlob(
          (blob) => {
            releaseCanvas(capturedCanvas);
            cleanup();
            if (!blob) reject(new Error("擷取畫面失敗。"));
            else resolve({ blob, width: w, height: h, duration: video.duration, timestamp: video.currentTime });
          },
          mime,
          quality
        );
      } catch (err) {
        if (canvas) releaseCanvas(canvas);
        cleanup();
        reject(err);
      }
    };

    video.src = url;
  });
}

/**
 * 計算瀏覽器本地 WebM 影片壓縮與編修計畫（純函式零 DOM，可獨立驗證）：
 * - 支援從任意長片中擷取 ≤ 60 秒的剪輯片段（不再因原片總長 > 60s 而拒絕）
 * - 支援 90/180/270° 旋轉、鏡像翻轉、9:16/1:1/16:9/4:3 裁切與偶數像素對齊
 * - 支援 0.5×–2.0× 倍速、自訂幀率（12–30 fps）與目標 MB（如 Discord 8MB / LINE 20MB）碼率精算
 */
export function computeLocalVideoEncodePlan(videoW, videoH, durationSec, options = {}) {
  const dur = Number(durationSec);
  if (!Number.isFinite(dur) || dur <= 0.05) {
    throw new Error("無法取得有效影片片長，請改用伺服器轉檔引擎。");
  }
  const startSec = Math.max(0, Math.min(Math.max(0, dur - 0.1), Number(options.startSec) || 0));
  const rawEnd = Number(options.endSec) || 0;
  const endSec = rawEnd > startSec + 0.1 ? Math.min(dur, rawEnd) : dur;
  const clipDur = Math.max(0.1, endSec - startSec);
  const rawSpeed = Number(options.speed);
  const speed = Number.isFinite(rawSpeed) && rawSpeed > 0 ? Math.max(0.5, Math.min(2.0, rawSpeed)) : 1.0;
  const outDur = clipDur / speed;
  if (outDur > 60.5) {
    throw new Error("剪輯後輸出片長超過 60 秒，較長影片請使用 VPS 單工極速引擎（或先設定 60 秒內剪輯區間）。");
  }

  const maxHeight = Math.max(0, Math.round(Number(options.maxHeight) || 480));
  const spatial = computeVideoSpatialPlan(videoW, videoH, {
    rotateDeg: options.rotateDeg,
    flip: options.flip,
    aspect: options.aspect,
    maxHeight,
  });
  // VP8/VP9/H.264 編碼器要求偶數寬高
  const width = Math.max(16, Math.round(spatial.outWidth / 2) * 2);
  const height = Math.max(16, Math.round(spatial.outHeight / 2) * 2);
  const fps = Math.max(12, Math.min(30, Math.round(Number(options.fps) || 24)));
  const mute = Boolean(options.mute);
  const audioBitsPerSecond = mute ? 0 : 96_000;

  const targetSizeMb = Math.max(0, Number(options.targetSizeMb) || 0);
  let videoBitsPerSecond;
  if (targetSizeMb > 0) {
    const budgetBps = (targetSizeMb * 8 * 1024 * 1024 * 0.88) / outDur;
    videoBitsPerSecond = Math.max(180_000, Math.min(3_500_000, Math.round(budgetBps - audioBitsPerSecond)));
  } else {
    const fallbackBps = Number(options.videoBitsPerSecond) || 750_000;
    videoBitsPerSecond = Math.max(180_000, Math.min(3_500_000, Math.round(fallbackBps)));
  }

  return {
    startSec: Number(startSec.toFixed(3)),
    endSec: Number(endSec.toFixed(3)),
    clipDur: Number(clipDur.toFixed(3)),
    speed: Number(speed.toFixed(2)),
    outDur: Number(outDur.toFixed(3)),
    fps,
    mute,
    audioBitsPerSecond,
    videoBitsPerSecond,
    width,
    height,
    spatial,
  };
}

// === 選配：瀏覽器本地短片壓縮與編修為 WebM（Canvas + Web Audio + MediaRecorder，零 VPS 算力） ===
export async function compressVideoLocallyWebm(file, options = {}, onProgress = null) {
  const caps = await detectClientCapabilities();
  if (!caps.videoRecorderMime) {
    throw new Error("此瀏覽器不支援本地影片錄製壓縮，將改交伺服器處理。");
  }

  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.playsInline = true;
  video.preload = "auto";
  video.crossOrigin = "anonymous";

  let canvas = null;
  let stageCanvas = null;
  let stream = null;
  let audioCtx = null;
  let rafId = 0;

  const cleanup = () => {
    if (rafId) {
      try { cancelAnimationFrame(rafId); } catch {}
      rafId = 0;
    }
    if (stream) {
      try { stream.getTracks().forEach((t) => t.stop()); } catch {}
      stream = null;
    }
    if (audioCtx) {
      try { audioCtx.close().catch(() => {}); } catch {}
      audioCtx = null;
    }
    releaseCanvas(stageCanvas);
    releaseCanvas(canvas);
    stageCanvas = null;
    canvas = null;
    URL.revokeObjectURL(url);
    video.pause();
    video.removeAttribute("src");
    video.load();
  };

  try {
    await new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error("載入影片逾時")), 10000);
      video.onloadedmetadata = () => {
        clearTimeout(t);
        resolve();
      };
      video.onerror = () => {
        clearTimeout(t);
        reject(new Error("瀏覽器無法直接解碼此影片"));
      };
      video.src = url;
    });

    const plan = computeLocalVideoEncodePlan(video.videoWidth, video.videoHeight, video.duration || 0, options);
    onProgress?.(6, "影片已載入，啟動瀏覽器即時編修壓縮…");

    canvas = document.createElement("canvas");
    canvas.width = plan.width;
    canvas.height = plan.height;
    const ctx = canvas.getContext("2d");

    if (plan.spatial.needsStage) {
      stageCanvas = document.createElement("canvas");
      stageCanvas.width = plan.spatial.stageW;
      stageCanvas.height = plan.spatial.stageH;
    }

    if (plan.startSec > 0.01) {
      await _seekVideoSafe(video, plan.startSec);
    }

    // 盡可能透過 Web Audio 靜默匯流排保留原片音軌（不輸出至喇叭、完全靜音背景轉檔）
    const tracks = [...canvas.captureStream(plan.fps).getVideoTracks()];
    let hasAudio = false;
    const AudioCtx = !plan.mute && (window.AudioContext || window.webkitAudioContext);
    if (AudioCtx) {
      try {
        audioCtx = new AudioCtx();
        const mediaSrc = audioCtx.createMediaElementSource(video);
        const dest = audioCtx.createMediaStreamDestination();
        mediaSrc.connect(dest);
        const aTracks = dest.stream.getAudioTracks();
        if (aTracks.length > 0) {
          tracks.push(...aTracks);
          hasAudio = true;
          video.muted = false;
          video.volume = 1.0;
        } else {
          video.muted = true;
        }
      } catch {
        video.muted = true;
        if (audioCtx) {
          try { audioCtx.close().catch(() => {}); } catch {}
          audioCtx = null;
        }
      }
    } else {
      video.muted = true;
    }

    stream = new MediaStream(tracks);
    const recOpts = {
      mimeType: caps.videoRecorderMime,
      videoBitsPerSecond: plan.videoBitsPerSecond,
    };
    if (hasAudio) recOpts.audioBitsPerSecond = plan.audioBitsPerSecond;
    const recorder = new MediaRecorder(stream, recOpts);
    const parts = [];
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) parts.push(ev.data);
    };

    const donePromise = new Promise((resolve, reject) => {
      recorder.onstop = () => resolve(new Blob(parts, { type: caps.videoRecorderMime }));
      recorder.onerror = (ev) => reject(ev?.error || new Error("瀏覽器影片錄製編碼失敗"));
    });

    video.playbackRate = plan.speed;
    _drawVideoFrameWithPlan(ctx, video, plan.spatial, 0, 0, plan.width, plan.height, stageCanvas);
    recorder.start(250);
    await video.play();

    await new Promise((resolve, reject) => {
      let settled = false;
      const finish = (err = null) => {
        if (settled) return;
        settled = true;
        clearTimeout(guardTimer);
        video.pause();
        if (err) reject(err);
        else resolve();
      };
      const guardTimer = setTimeout(
        () => finish(new Error("瀏覽器本地影片壓縮逾時，請改用伺服器處理")),
        Math.ceil((plan.outDur + 15) * 1000)
      );
      video.onended = () => finish();
      video.onerror = () => finish(new Error("影片播放解碼中斷"));

      const drawLoop = () => {
        if (settled) return;
        if (video.currentTime >= plan.endSec - 0.03 || video.ended) {
          _drawVideoFrameWithPlan(ctx, video, plan.spatial, 0, 0, plan.width, plan.height, stageCanvas);
          finish();
          return;
        }
        if (!video.paused) {
          _drawVideoFrameWithPlan(ctx, video, plan.spatial, 0, 0, plan.width, plan.height, stageCanvas);
          if (onProgress && plan.clipDur > 0) {
            const pct = Math.round(((video.currentTime - plan.startSec) / plan.clipDur) * 100);
            onProgress(Math.max(1, Math.min(99, pct)));
          }
        }
        rafId = requestAnimationFrame(drawLoop);
      };
      rafId = requestAnimationFrame(drawLoop);
    });

    if (recorder.state !== "inactive") recorder.stop();
    const outBlob = await donePromise;
    recordLocalSavings(file.size);
    return {
      blob: outBlob,
      width: plan.width,
      height: plan.height,
      duration: plan.outDur,
      hasAudio,
      videoBitsPerSecond: plan.videoBitsPerSecond,
      spatialApplied: plan.spatial.needsStage || Boolean(plan.spatial.aspect),
    };
  } finally {
    cleanup();
  }
}

// === 純 JS 隱私馬賽克／塗黑、社群比例裁切與主色調色卡抽取（0% VPS CPU） ===

/** 對 RGBA 緩衝區指定矩形執行區塊平均馬賽克或純黑遮罩（原地修改，不配置多餘大陣列）。 */
export function pixelateRgbaRect(data, width, height, rect, { blockSize = 14, mode = "mosaic" } = {}) {
  const x0 = Math.max(0, Math.min(width, Math.floor(rect.x)));
  const y0 = Math.max(0, Math.min(height, Math.floor(rect.y)));
  const x1 = Math.max(x0, Math.min(width, Math.ceil(rect.x + rect.w)));
  const y1 = Math.max(y0, Math.min(height, Math.ceil(rect.y + rect.h)));
  if (x1 <= x0 || y1 <= y0) return data;

  if (mode === "blackout") {
    for (let y = y0; y < y1; y++) {
      for (let x = x0; x < x1; x++) {
        const i = (y * width + x) * 4;
        data[i] = 15;
        data[i + 1] = 23;
        data[i + 2] = 42;
        data[i + 3] = 255;
      }
    }
    return data;
  }

  const bs = Math.max(4, Math.min(64, Math.round(blockSize || 14)));
  for (let by = y0; by < y1; by += bs) {
    const byEnd = Math.min(y1, by + bs);
    for (let bx = x0; bx < x1; bx += bs) {
      const bxEnd = Math.min(x1, bx + bs);
      let rSum = 0, gSum = 0, bSum = 0, aSum = 0, cnt = 0;
      for (let y = by; y < byEnd; y++) {
        for (let x = bx; x < bxEnd; x++) {
          const i = (y * width + x) * 4;
          rSum += data[i];
          gSum += data[i + 1];
          bSum += data[i + 2];
          aSum += data[i + 3];
          cnt++;
        }
      }
      if (cnt === 0) continue;
      const r = Math.round(rSum / cnt);
      const g = Math.round(gSum / cnt);
      const b = Math.round(bSum / cnt);
      const a = Math.round(aSum / cnt);
      for (let y = by; y < byEnd; y++) {
        for (let x = bx; x < bxEnd; x++) {
          const i = (y * width + x) * 4;
          data[i] = r;
          data[i + 1] = g;
          data[i + 2] = b;
          data[i + 3] = a;
        }
      }
    }
  }
  return data;
}

/** 計算目標寬高比與偏移百分比（0–100%）對應的裁切矩形，保證完全落在原圖範圍內。 */
export function computeAspectCropRect(srcW, srcH, ratioW, ratioH, offsetXPct = 50, offsetYPct = 50) {
  const sw = Math.max(1, Math.floor(srcW));
  const sh = Math.max(1, Math.floor(srcH));
  if (!ratioW || !ratioH) return { x: 0, y: 0, w: sw, h: sh };
  const targetRatio = ratioW / ratioH;
  const curRatio = sw / sh;
  let cw = sw;
  let ch = sh;
  if (curRatio > targetRatio) {
    cw = Math.max(1, Math.round(sh * targetRatio));
  } else {
    ch = Math.max(1, Math.round(sw / targetRatio));
  }
  const ox = Math.max(0, Math.min(100, Number(offsetXPct ?? 50))) / 100;
  const oy = Math.max(0, Math.min(100, Number(offsetYPct ?? 50))) / 100;
  const x = Math.round((sw - cw) * ox);
  const y = Math.round((sh - ch) * oy);
  return { x, y, w: cw, h: ch };
}

/** 自 RGBA 畫布快速量化抽取代表性品牌主色調（預設 6 色，過濾近重複色相）。 */
export function extractDominantPaletteFromRgba(data, maxColors = 6) {
  const counts = new Map();
  const step = Math.max(1, Math.floor(data.length / (4 * 12000)));
  for (let i = 0; i < data.length; i += 4 * step) {
    if (data[i + 3] < 128) continue;
    const rq = data[i] >> 4;
    const gq = data[i + 1] >> 4;
    const bq = data[i + 2] >> 4;
    const key = (rq << 8) | (gq << 4) | bq;
    let bk = counts.get(key);
    if (!bk) {
      bk = { r: 0, g: 0, b: 0, n: 0 };
      counts.set(key, bk);
    }
    bk.r += data[i];
    bk.g += data[i + 1];
    bk.b += data[i + 2];
    bk.n++;
  }

  const sorted = [...counts.values()]
    .sort((a, b) => b.n - a.n)
    .map((bk) => ({
      r: Math.round(bk.r / bk.n),
      g: Math.round(bk.g / bk.n),
      b: Math.round(bk.b / bk.n),
      n: bk.n,
    }));

  const picked = [];
  for (const cand of sorted) {
    const tooClose = picked.some(
      (p) => Math.hypot(p.r - cand.r, p.g - cand.g, p.b - cand.b) < 42
    );
    if (!tooClose) {
      const hex =
        "#" +
        [cand.r, cand.g, cand.b]
          .map((v) => v.toString(16).padStart(2, "0"))
          .join("")
          .toUpperCase();
      picked.push({ ...cand, hex });
      if (picked.length >= maxColors) break;
    }
  }
  return picked;
}

// === 純 JS 證件照 300 DPI 4×6 沖印排版幾何計算（0% VPS CPU，人臉照絕不離機） ===
export const ID_PHOTO_SPECS = {
  tw_2inch_id: { label: "臺灣 2 吋身分證／護照（35×45 mm）", mmW: 35, mmH: 45 },
  tw_2inch_half: { label: "臺灣 2 吋半身照（42×47 mm）", mmW: 42, mmH: 47 },
  tw_1inch: { label: "臺灣 1 吋證件照（28×35 mm）", mmW: 28, mmH: 35 },
  us_visa: { label: "美國簽證／2×2 吋（50×50 mm）", mmW: 50, mmH: 50 },
};

/** 計算 4×6 英吋（152.4×101.6 mm）300 DPI 相紙上最密且不重疊的置中排版座標。 */
export function computeIdPhotoSheetLayout(specKey = "tw_2inch_id", dpi = 300) {
  const spec = ID_PHOTO_SPECS[specKey] || ID_PHOTO_SPECS.tw_2inch_id;
  const effDpi = Math.max(150, Math.min(600, Number(dpi) || 300));
  const sheetW = Math.round(6 * effDpi); // 1800 px @ 300 DPI
  const sheetH = Math.round(4 * effDpi); // 1200 px @ 300 DPI
  const tileW = Math.round((spec.mmW / 25.4) * effDpi);
  const tileH = Math.round((spec.mmH / 25.4) * effDpi);
  const minGap = Math.max(4, Math.round(effDpi * 0.02)); // ~6 px 裁切線間隙

  const cols = Math.max(1, Math.floor((sheetW + minGap) / (tileW + minGap)));
  const rows = Math.max(1, Math.floor((sheetH + minGap) / (tileH + minGap)));

  const gapX = cols > 1 ? Math.min(Math.round(effDpi * 0.08), Math.floor((sheetW - cols * tileW) / (cols + 1))) : 0;
  const gapY = rows > 1 ? Math.min(Math.round(effDpi * 0.08), Math.floor((sheetH - rows * tileH) / (rows + 1))) : 0;
  const gridW = cols * tileW + (cols - 1) * gapX;
  const gridH = rows * tileH + (rows - 1) * gapY;
  const startX = Math.floor((sheetW - gridW) / 2);
  const startY = Math.floor((sheetH - gridH) / 2);

  const tiles = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      tiles.push({
        x: startX + c * (tileW + gapX),
        y: startY + r * (tileH + gapY),
        w: tileW,
        h: tileH,
      });
    }
  }
  return {
    specKey,
    label: spec.label,
    dpi: effDpi,
    sheetW,
    sheetH,
    tileW,
    tileH,
    cols,
    rows,
    count: tiles.length,
    tiles,
  };
}

// === 純 JS 瀏覽器端指定體積上限壓縮（二分搜尋畫質＋溫和縮圖，0% VPS CPU） ===
export async function encodeCanvasToTargetKb(canvas, mime, targetKb) {
  const targetBytes = Math.max(8, Number(targetKb) || 0) * 1024;
  const encode = (cvs, q) =>
    new Promise((resolve) => {
      try {
        cvs.toBlob((b) => resolve(b && b.type === mime ? b : null), mime, q);
      } catch {
        resolve(null);
      }
    });

  const hiBlob = await encode(canvas, 0.9);
  if (!hiBlob) return null;
  if (hiBlob.size <= targetBytes) {
    return { blob: hiBlob, quality: 0.9, resized: null };
  }

  let lo = 0.22;
  let hi = 0.88;
  let bestBlob = hiBlob;
  let bestQ = 0.9;
  let fitBlob = null;
  let fitQ = lo;

  for (let i = 0; i < 6; i++) {
    const mid = Number(((lo + hi) / 2).toFixed(3));
    const b = await encode(canvas, mid);
    if (!b) break;
    if (b.size < bestBlob.size) {
      bestBlob = b;
      bestQ = mid;
    }
    if (b.size <= targetBytes) {
      fitBlob = b;
      fitQ = mid;
      lo = mid + 0.015;
    } else {
      hi = mid - 0.015;
    }
    if (lo > hi) break;
  }

  if (fitBlob) {
    return { blob: fitBlob, quality: fitQ, resized: null };
  }

  // 若最低畫質仍超標，進行最多 4 次 0.78x 溫和縮圖，並即時釋放每步暫存畫布避免記憶體堆疊
  let cur = canvas;
  let resized = null;
  try {
    for (let step = 0; step < 4; step++) {
      const nw = Math.max(240, Math.round(cur.width * 0.78));
      const nh = Math.max(240, Math.round(cur.height * 0.78));
      if (nw >= cur.width && nh >= cur.height) break;
      const next = document.createElement("canvas");
      next.width = nw;
      next.height = nh;
      const ctx = next.getContext("2d");
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(cur, 0, 0, nw, nh);
      if (cur !== canvas) releaseCanvas(cur);
      cur = next;
      resized = { w: nw, h: nh };

      for (const qTry of [0.64, 0.42, 0.24]) {
        const b = await encode(cur, qTry);
        if (!b) continue;
        if (b.size < bestBlob.size) {
          bestBlob = b;
          bestQ = qTry;
        }
        if (b.size <= targetBytes) {
          return { blob: b, quality: qTry, resized };
        }
      }
    }
  } finally {
    if (cur !== canvas) releaseCanvas(cur);
  }

  return { blob: bestBlob, quality: bestQ, resized };
}

// === 純 JS 截圖美化框（Screenshot Mockup Framer）幾何計算（零 DOM，可測試） ===
export function computeMockupFrameLayout(imgW, imgH, opts = {}) {
  const sw = Math.max(16, Math.round(Number(imgW) || 800));
  const sh = Math.max(16, Math.round(Number(imgH) || 500));
  const maxContent = Math.max(320, Math.min(2800, Number(opts.maxContentDim) || 1800));
  const scale = Math.max(sw, sh) > maxContent ? maxContent / Math.max(sw, sh) : 1;
  const contentW = Math.max(16, Math.round(sw * scale));
  const contentH = Math.max(16, Math.round(sh * scale));

  const pad = Math.max(0, Math.min(240, Math.round(Number(opts.padding ?? 64))));
  const showWindowBar = Boolean(opts.windowBar);
  const titleBarH = showWindowBar ? Math.max(28, Math.min(48, Math.round(Math.min(contentW, contentH) * 0.055))) : 0;
  const radius = Math.max(0, Math.min(64, Math.round(Number(opts.radius ?? 16))));

  const cardW = contentW;
  const cardH = contentH + titleBarH;
  const canvasW = cardW + pad * 2;
  const canvasH = cardH + pad * 2;

  return {
    canvasW,
    canvasH,
    pad,
    radius,
    showWindowBar,
    titleBarH,
    cardX: pad,
    cardY: pad,
    cardW,
    cardH,
    imgX: pad,
    imgY: pad + titleBarH,
    imgW: contentW,
    imgH: contentH,
  };
}

// === 純 JS 多圖拼圖合成器（Photo Collage）幾何網格計算（零 DOM，可測試） ===
export const COLLAGE_LAYOUTS = {
  "2x1": { cols: 2, rows: 1, maxPhotos: 2, defaultW: 1600, defaultH: 900, label: "2×1 左右並排" },
  "1x2": { cols: 1, rows: 2, maxPhotos: 2, defaultW: 1080, defaultH: 1440, label: "1×2 上下拼接" },
  "2x2": { cols: 2, rows: 2, maxPhotos: 4, defaultW: 1600, defaultH: 1600, label: "2×2 四宮格" },
  "3x1": { cols: 3, rows: 1, maxPhotos: 3, defaultW: 1800, defaultH: 800, label: "3×1 三聯橫幅" },
  "1x3": { cols: 1, rows: 3, maxPhotos: 3, defaultW: 1080, defaultH: 1920, label: "1×3 三格長貼" },
};

export function computeCollageLayout(layoutKey = "2x2", opts = {}) {
  const spec = COLLAGE_LAYOUTS[layoutKey] || COLLAGE_LAYOUTS["2x2"];
  const canvasW = Math.max(300, Math.min(3600, Math.round(Number(opts.width) || spec.defaultW)));
  const canvasH = Math.max(300, Math.min(3600, Math.round(Number(opts.height) || spec.defaultH)));
  const gap = Math.max(0, Math.min(80, Math.round(Number(opts.gap ?? 16))));
  const outerPad = Math.max(0, Math.min(100, Math.round(Number(opts.padding ?? gap))));
  const radius = Math.max(0, Math.min(60, Math.round(Number(opts.radius ?? 12))));

  const cellW = Math.max(16, Math.floor((canvasW - outerPad * 2 - gap * (spec.cols - 1)) / spec.cols));
  const cellH = Math.max(16, Math.floor((canvasH - outerPad * 2 - gap * (spec.rows - 1)) / spec.rows));

  const cells = [];
  for (let r = 0; r < spec.rows; r++) {
    for (let c = 0; c < spec.cols; c++) {
      cells.push({
        x: outerPad + c * (cellW + gap),
        y: outerPad + r * (cellH + gap),
        w: cellW,
        h: cellH,
        row: r,
        col: c,
      });
    }
  }
  return {
    layoutKey,
    label: spec.label,
    cols: spec.cols,
    rows: spec.rows,
    maxPhotos: spec.maxPhotos,
    canvasW,
    canvasH,
    gap,
    outerPad,
    radius,
    cells,
  };
}

// === 純 JS 音訊自動去前後靜音範圍偵測（0% VPS CPU，零 DOM，可測試） ===
export function findNonSilentRange(channelArrays, sampleRate, opts = {}) {
  const channels = Array.isArray(channelArrays) && channelArrays.length ? channelArrays : [];
  if (!channels.length || !channels[0]?.length) {
    return { startFrame: 0, endFrame: 0, trimmedLeadSec: 0, trimmedTailSec: 0 };
  }
  const sr = Math.max(1000, Number(sampleRate) || 44100);
  const totalLen = channels[0].length;
  const startBound = Math.max(0, Math.min(totalLen, Math.floor(opts.startFrame ?? 0)));
  const endBound = Math.max(startBound, Math.min(totalLen, Math.ceil(opts.endFrame ?? totalLen)));
  const thresholdDb = Number(opts.thresholdDb ?? -38);
  const threshold = Math.pow(10, thresholdDb / 20);
  const padFrames = Math.max(0, Math.round((Number(opts.padSec ?? 0.06)) * sr));

  let first = -1;
  for (let i = startBound; i < endBound; i++) {
    for (let ch = 0; ch < channels.length; ch++) {
      if (Math.abs(channels[ch][i]) >= threshold) {
        first = i;
        break;
      }
    }
    if (first >= 0) break;
  }

  if (first < 0) {
    // 全段皆低於門檻時保留原始範圍避免切空
    return { startFrame: startBound, endFrame: endBound, trimmedLeadSec: 0, trimmedTailSec: 0 };
  }

  let last = first;
  for (let i = endBound - 1; i >= first; i--) {
    let hit = false;
    for (let ch = 0; ch < channels.length; ch++) {
      if (Math.abs(channels[ch][i]) >= threshold) {
        hit = true;
        break;
      }
    }
    if (hit) {
      last = i + 1;
      break;
    }
  }

  const outStart = Math.max(startBound, first - padFrames);
  const outEnd = Math.min(endBound, last + padFrames);
  return {
    startFrame: outStart,
    endFrame: Math.max(outStart + 1, outEnd),
    trimmedLeadSec: Number(((outStart - startBound) / sr).toFixed(3)),
    trimmedTailSec: Number(((endBound - outEnd) / sr).toFixed(3)),
  };
}

// === 純 JS 圖片自動去白邊（Auto-Trim）與文件掃描高對比增強（0% VPS CPU，零 DOM，可測試） ===

/** 掃描 RGBA 影像邊緣純色／白邊並回傳裁切框（精準對應後端 Pillow _auto_trim_borders）。 */
export function computeAutoTrimBounds(rgba, width, height, tolerance = 18) {
  const w = Math.floor(Number(width) || 0);
  const h = Math.floor(Number(height) || 0);
  if (w < 16 || h < 16 || !rgba || rgba.length < w * h * 4) {
    return { x: 0, y: 0, w, h, trimmed: false };
  }
  // 以左上角像素合成純白背景作為基準背景色
  const a0 = rgba[3] / 255;
  const bgR = Math.round(rgba[0] * a0 + 255 * (1 - a0));
  const bgG = Math.round(rgba[1] * a0 + 255 * (1 - a0));
  const bgB = Math.round(rgba[2] * a0 + 255 * (1 - a0));

  let minX = w;
  let minY = h;
  let maxX = -1;
  let maxY = -1;

  for (let y = 0; y < h; y++) {
    const row = y * w * 4;
    for (let x = 0; x < w; x++) {
      const i = row + x * 4;
      const a = rgba[i + 3] / 255;
      const r = rgba[i] * a + 255 * (1 - a);
      const g = rgba[i + 1] * a + 255 * (1 - a);
      const b = rgba[i + 2] * a + 255 * (1 - a);
      const diff = 0.299 * Math.abs(r - bgR) + 0.587 * Math.abs(g - bgG) + 0.114 * Math.abs(b - bgB);
      if (diff > tolerance) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }

  if (maxX < minX || maxY < minY) {
    return { x: 0, y: 0, w, h, trimmed: false };
  }

  const left = Math.max(0, minX - 2);
  const top = Math.max(0, minY - 2);
  const right = Math.min(w, maxX + 3);
  const bottom = Math.min(h, maxY + 3);
  const nw = right - left;
  const nh = bottom - top;

  if (nw < 16 || nh < 16 || nw * nh < w * h * 0.02 || (nw >= w - 4 && nh >= h - 4)) {
    return { x: 0, y: 0, w, h, trimmed: false };
  }
  return { x: left, y: top, w: nw, h: nh, trimmed: true };
}

/** 純 JS 文件掃描增強：轉灰階、2%–98% 自動色階拉伸去暗角＋1.28x 對比增強（就地改寫 RGBA）。 */
export function enhanceDocumentScanRgba(rgba, width, height) {
  const n = Math.floor(Number(width) || 0) * Math.floor(Number(height) || 0);
  if (n <= 0 || !rgba || rgba.length < n * 4) return rgba;

  const gray = new Uint8Array(n);
  const hist = new Uint32Array(256);
  for (let p = 0; p < n; p++) {
    const i = p * 4;
    const a = rgba[i + 3] / 255;
    const r = rgba[i] * a + 255 * (1 - a);
    const g = rgba[i + 1] * a + 255 * (1 - a);
    const b = rgba[i + 2] * a + 255 * (1 - a);
    const luma = Math.max(0, Math.min(255, Math.round(0.299 * r + 0.587 * g + 0.114 * b)));
    gray[p] = luma;
    hist[luma]++;
  }

  // 計算 2% / 98% 分位點執行自動色階拉伸
  const cut = Math.floor(n * 0.02);
  let acc = 0;
  let lo = 0;
  for (let v = 0; v < 256; v++) {
    acc += hist[v];
    if (acc > cut) {
      lo = v;
      break;
    }
  }
  acc = 0;
  let hi = 255;
  for (let v = 255; v >= 0; v--) {
    acc += hist[v];
    if (acc > cut) {
      hi = v;
      break;
    }
  }
  const span = Math.max(1, hi - lo);
  const contrast = 1.28;

  for (let p = 0; p < n; p++) {
    let v = ((gray[p] - lo) * 255) / span;
    v = (v - 128) * contrast + 128;
    const clamped = v <= 0 ? 0 : v >= 255 ? 255 : Math.round(v);
    const i = p * 4;
    rgba[i] = clamped;
    rgba[i + 1] = clamped;
    rgba[i + 2] = clamped;
    rgba[i + 3] = 255;
  }
  return rgba;
}

// === 純 JS 音訊增益／淡入淡出／多軌合併串接與無 DOM PCM16 WAV 編碼（0% VPS CPU，可測試） ===

/** 對多聲道 Float32Array 就地套用音量增益（dB）與線性淡入／淡出。 */
export function applyGainAndFadeToChannels(channelArrays, sampleRate, opts = {}) {
  const channels = Array.isArray(channelArrays) ? channelArrays : [];
  if (!channels.length || !channels[0]?.length) return channels;
  const sr = Math.max(1000, Number(sampleRate) || 44100);
  const len = channels[0].length;
  const gainDb = Math.max(-20, Math.min(20, Number(opts.gainDb) || 0));
  const gainMul = Math.abs(gainDb) >= 0.1 ? Math.pow(10, gainDb / 20) : 1.0;
  const fadeSec = Math.max(0, Math.min(10, Number(opts.fadeSec) || 0));
  const fadeFrames = fadeSec >= 0.05 ? Math.min(Math.floor(len / 2), Math.round(fadeSec * sr)) : 0;

  for (let ch = 0; ch < channels.length; ch++) {
    const data = channels[ch];
    for (let i = 0; i < len; i++) {
      let s = data[i] * gainMul;
      if (fadeFrames > 0) {
        if (i < fadeFrames) {
          s *= i / fadeFrames;
        } else if (i >= len - fadeFrames) {
          s *= (len - 1 - i) / fadeFrames;
        }
      }
      if (s > 1) s = 1;
      else if (s < -1) s = -1;
      data[i] = s;
    }
  }
  return channels;
}

/** 將多段同取樣率音軌（各含 Float32Array[]）依序串接，於段間插入指定秒數靜音。 */
export function mergePcmTracks(tracks, sampleRate, opts = {}) {
  const list = Array.isArray(tracks) ? tracks.filter((t) => t && t.length && t[0]?.length) : [];
  if (!list.length) throw new Error("至少需要 1 段有效音軌才能合併。");
  const sr = Math.max(8000, Math.min(48000, Number(sampleRate) || 44100));
  const targetCh = opts.mono ? 1 : Math.min(2, Math.max(...list.map((t) => t.length)));
  const gapSec = Math.max(0, Math.min(10, Number(opts.gapSec ?? 0.5)));
  const gapFrames = Math.round(gapSec * sr);

  const totalFrames =
    list.reduce((acc, t) => acc + t[0].length, 0) + gapFrames * Math.max(0, list.length - 1);
  const out = [];
  for (let ch = 0; ch < targetCh; ch++) out.push(new Float32Array(totalFrames));

  let cursor = 0;
  for (let tIdx = 0; tIdx < list.length; tIdx++) {
    const tr = list[tIdx];
    const frames = tr[0].length;
    for (let ch = 0; ch < targetCh; ch++) {
      const dst = out[ch];
      if (targetCh === 1 && tr.length > 1) {
        const c0 = tr[0];
        const c1 = tr[1];
        for (let i = 0; i < frames; i++) dst[cursor + i] = (c0[i] + c1[i]) * 0.5;
      } else {
        const src = tr[Math.min(ch, tr.length - 1)];
        dst.set(src, cursor);
      }
    }
    cursor += frames;
    if (tIdx < list.length - 1) cursor += gapFrames;
  }

  return {
    channels: out,
    sampleRate: sr,
    length: totalFrames,
    durationSec: Number((totalFrames / sr).toFixed(3)),
  };
}

/** 無 DOM 純 JS 16-bit PCM WAV 編碼器，回傳 Uint8Array（可直接封裝成 Blob 或供單元測試驗證）。 */
export function encodePcmChannelsToWavBytes(channelArrays, sampleRate) {
  const numChannels = Math.max(1, channelArrays.length);
  const numFrames = channelArrays[0].length;
  const sr = Math.max(8000, Math.round(Number(sampleRate) || 44100));
  const bytesPerSample = 2;
  const blockAlign = numChannels * bytesPerSample;
  const dataSize = numFrames * blockAlign;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  const writeAscii = (off, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
  };
  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sr, true);
  view.setUint32(28, sr * blockAlign, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, 16, true);
  writeAscii(36, "data");
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < numFrames; i++) {
    for (let ch = 0; ch < numChannels; ch++) {
      const sample = Math.max(-1, Math.min(1, channelArrays[ch][i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
  }
  return new Uint8Array(buffer);
}

// === 純 JS 圖片智慧去背透明化魔術棒（迭代 BFS 邊緣連通去背 + 全圖容差 + 邊緣羽化，0% VPS CPU） ===
export function removeBackgroundRgba(rgba, width, height, opts = {}) {
  const w = Math.floor(Number(width) || 0);
  const h = Math.floor(Number(height) || 0);
  const totalPixels = w * h;
  if (totalPixels <= 0 || !rgba || rgba.length < totalPixels * 4) {
    return { clearedPixels: 0, totalPixels: 0 };
  }

  const bg = Array.isArray(opts.bgColor) && opts.bgColor.length >= 3
    ? [Number(opts.bgColor[0]) || 0, Number(opts.bgColor[1]) || 0, Number(opts.bgColor[2]) || 0]
    : [rgba[0], rgba[1], rgba[2]];
  const tol = Math.max(1, Math.min(180, Number(opts.tolerance ?? 32)));
  const feather = Math.max(0, Math.min(60, Number(opts.feather ?? 14)));
  const maxDist = tol + feather;
  const floodFill = opts.floodFill !== false;

  const colorDist = (pIdx) => {
    const i = pIdx * 4;
    const dr = rgba[i] - bg[0];
    const dg = rgba[i + 1] - bg[1];
    const db = rgba[i + 2] - bg[2];
    return Math.sqrt(dr * dr * 0.3 + dg * dg * 0.59 + db * db * 0.11);
  };

  let clearedPixels = 0;

  if (!floodFill) {
    // 全圖同色透明化（適用含封閉內圈的簽名、印章文字如「日」「口」「O」）
    for (let p = 0; p < totalPixels; p++) {
      const i = p * 4;
      if (rgba[i + 3] === 0) continue;
      const d = colorDist(p);
      if (d <= tol) {
        rgba[i + 3] = 0;
        clearedPixels++;
      } else if (feather > 0 && d < maxDist) {
        const ratio = (d - tol) / feather;
        rgba[i + 3] = Math.round(rgba[i + 3] * ratio);
      }
    }
    return { clearedPixels, totalPixels };
  }

  // 迭代 BFS 邊緣連通去背（絕不遞迴防堆疊溢位，完整保護主體內部白色！）
  const visited = new Uint8Array(totalPixels);
  const queue = new Int32Array(totalPixels);
  let head = 0;
  let tail = 0;

  const tryEnqueue = (pIdx) => {
    if (visited[pIdx]) return;
    const d = colorDist(pIdx);
    if (d <= maxDist) {
      visited[pIdx] = 1;
      queue[tail++] = pIdx;
    }
  };

  // 從四條外圍邊框播種
  for (let x = 0; x < w; x++) {
    tryEnqueue(x);
    tryEnqueue((h - 1) * w + x);
  }
  for (let y = 1; y < h - 1; y++) {
    tryEnqueue(y * w);
    tryEnqueue(y * w + (w - 1));
  }

  while (head < tail) {
    const cur = queue[head++];
    const i = cur * 4;
    const d = colorDist(cur);
    if (d <= tol) {
      if (rgba[i + 3] > 0) clearedPixels++;
      rgba[i + 3] = 0;
      const x = cur % w;
      const y = (cur - x) / w;
      if (x > 0) tryEnqueue(cur - 1);
      if (x + 1 < w) tryEnqueue(cur + 1);
      if (y > 0) tryEnqueue(cur - w);
      if (y + 1 < h) tryEnqueue(cur + w);
    } else if (feather > 0 && d < maxDist) {
      // 羽化邊界像素：半透明柔化且停止再往主體內部擴散
      const ratio = (d - tol) / feather;
      rgba[i + 3] = Math.round(rgba[i + 3] * ratio);
    }
  }

  return { clearedPixels, totalPixels };
}

// === 純 JS 零算力文字／HTML／CSV／OOXML DOCX 本地轉換引擎（0% VPS CPU，零 DOM 可測試） ===
function _decodeUtf8Fallback(bytes) {
  let out = "";
  let i = 0;
  while (i < bytes.length) {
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
  return out.replace(/^\uFEFF/, "");
}

export function decodeTextBytesSmart(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input || []);
  if (bytes.length === 0) return "";
  if (typeof TextDecoder === "undefined") {
    return _decodeUtf8Fallback(bytes);
  }
  if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    try { return new TextDecoder("utf-16le").decode(bytes); } catch {}
  }
  if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
    try { return new TextDecoder("utf-16be").decode(bytes); } catch {}
  }
  for (const enc of ["utf-8", "big5", "gb18030"]) {
    try {
      return new TextDecoder(enc, { fatal: true }).decode(bytes).replace(/^\uFEFF/, "");
    } catch {
      // 換下一個編碼嘗試
    }
  }
  return new TextDecoder("utf-8").decode(bytes).replace(/^\uFEFF/, "");
}

export function minifyHtmlSafe(htmlText) {
  const raw = String(htmlText || "");
  let sentinel = "__LBX_PRE_SLOT__";
  while (raw.includes(sentinel)) sentinel += "_";
  const saved = [];
  let s = raw.replace(/<(pre|script|style|textarea)\b[^>]*>[\s\S]*?<\/\1>/gi, (m) => {
    const idx = saved.length;
    saved.push(m);
    return `${sentinel}${idx}${sentinel}`;
  });
  s = s
    .replace(/<!--(?!\[if)[\s\S]*?-->/g, "")
    .replace(/\r\n?/g, "\n")
    .replace(/>\s+</g, "><")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/\n{2,}/g, "\n")
    .trim();
  const slotRe = new RegExp(`${sentinel}(\\d+)${sentinel}`, "g");
  return s.replace(slotRe, (_, idx) => saved[Number(idx)] ?? "");
}

function _stripLoneSurrogates(str) {
  let out = "";
  for (let i = 0; i < str.length; i++) {
    const code = str.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
      if (next >= 0xdc00 && next <= 0xdfff) {
        out += str[i] + str[i + 1];
        i++;
      }
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      // 捨棄無配對的低位代理碼位，避免 Word / lxml 拒絕解析 XML 1.0
    } else {
      out += str[i];
    }
  }
  return out;
}

function _xmlEscapeClean(text) {
  return _stripLoneSurrogates(String(text ?? ""))
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]/g, "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function _packOoxmlDocxBytes(bodyXml) {
  const contentTypes =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
    '<Default Extension="xml" ContentType="application/xml"/>' +
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>' +
    "</Types>";

  const rels =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>' +
    "</Relationships>";

  const docRels =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>' +
    "</Relationships>";

  const stylesXml =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' +
    '<w:docDefaults><w:rPrDefault><w:rPr>' +
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft JhengHei"/>' +
    '<w:sz w:val="22"/><w:szCs w:val="22"/>' +
    "</w:rPr></w:rPrDefault></w:docDefaults>" +
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>' +
    "</w:styles>";

  const documentXml =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' +
    bodyXml +
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>' +
    "</w:body></w:document>";

  return buildZipStoredBytes(
    [
      { name: "[Content_Types].xml", bytes: _utf8Bytes(contentTypes) },
      { name: "_rels/.rels", bytes: _utf8Bytes(rels) },
      { name: "word/_rels/document.xml.rels", bytes: _utf8Bytes(docRels) },
      { name: "word/styles.xml", bytes: _utf8Bytes(stylesXml) },
      { name: "word/document.xml", bytes: _utf8Bytes(documentXml) },
    ],
    { preservePaths: true }
  );
}

/** 純 JS RFC 4180 CSV 解析器（支援引號逗號、跳脫雙引號與換行），供 CSV → DOCX 零算力轉檔使用。 */
export function parseCsvRowsForDocx(csvText, maxRows = 500, maxCols = 20) {
  const s = String(csvText || "").replace(/^\uFEFF/, "");
  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (inQuotes) {
      if (ch === '"') {
        if (s[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      if (row.length < maxCols) row.push(field);
      field = "";
    } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && s[i + 1] === "\n") i++;
      if (row.length < maxCols) row.push(field);
      field = "";
      if (row.some((c) => c.trim() !== "")) rows.push(row);
      row = [];
      if (rows.length >= maxRows) break;
    } else {
      field += ch;
    }
  }
  if ((field.length > 0 || row.length > 0) && rows.length < maxRows) {
    if (row.length < maxCols) row.push(field);
    if (row.some((c) => c.trim() !== "")) rows.push(row);
  }
  return rows;
}

/** 純 JS 將純文字轉成 100% 標準 OOXML .docx 位元組（0% VPS CPU）。 */
export function buildDocxBytesFromText(rawText) {
  const lines = String(rawText || "").replace(/\r\n?/g, "\n").split("\n").slice(0, 10000);
  const paras = lines.map((ln) => {
    const clean = _xmlEscapeClean(ln);
    if (!clean) return "<w:p/>";
    return `<w:p><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr><w:r><w:t xml:space="preserve">${clean}</w:t></w:r></w:p>`;
  });
  return _packOoxmlDocxBytes(paras.join(""));
}

/** 純 JS 將 CSV 轉成含原生表頭底色與細格線的標準 OOXML .docx 位元組（0% VPS CPU）。 */
export function buildDocxBytesFromCsv(csvText) {
  const rows = parseCsvRowsForDocx(csvText, 500, 20);
  if (rows.length === 0) return buildDocxBytesFromText(csvText);
  const colCount = Math.max(1, ...rows.map((r) => r.length));
  const colWidthDxa = Math.max(800, Math.floor(9026 / colCount));
  const tblGrid = `<w:tblGrid>${`<w:gridCol w:w="${colWidthDxa}"/>`.repeat(colCount)}</w:tblGrid>`;
  const tblPr =
    '<w:tblPr><w:tblW w:w="5000" w:type="pct"/>' +
    '<w:tblBorders>' +
    '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    "</w:tblBorders>" +
    '<w:tblCellMar><w:top w:w="70" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>' +
    "</w:tblPr>";

  const trList = rows.map((r, rIdx) => {
    const isHdr = rIdx === 0;
    const cells = [];
    for (let c = 0; c < colCount; c++) {
      const val = _xmlEscapeClean(r[c] ?? "");
      const shd = isHdr ? '<w:shd w:val="clear" w:color="auto" w:fill="E8F0FE"/>' : "";
      const rPr = isHdr ? "<w:rPr><w:b/></w:rPr>" : "";
      cells.push(`<w:tc><w:tcPr><w:tcW w:w="${colWidthDxa}" w:type="dxa"/>${shd}</w:tcPr><w:p><w:r>${rPr}<w:t xml:space="preserve">${val}</w:t></w:r></w:p></w:tc>`);
    }
    return `<w:tr>${isHdr ? "<w:trPr><w:tblHeader/></w:trPr>" : ""}${cells.join("")}</w:tr>`;
  });
  return _packOoxmlDocxBytes(`<w:tbl>${tblPr}${tblGrid}${trList.join("")}</w:tbl><w:p/>`);
}

function _decodeHtmlEntitiesPure(str) {
  const named = {
    amp: "&",
    lt: "<",
    gt: ">",
    quot: '"',
    apos: "'",
    nbsp: " ",
    ndash: "–",
    mdash: "—",
    copy: "©",
    reg: "®",
    hellip: "…",
  };
  return String(str || "").replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (m, code) => {
    if (code[0] === "#") {
      const cp = code[1] === "x" || code[1] === "X" ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10);
      if (Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff) {
        try {
          return String.fromCodePoint(cp);
        } catch {
          return "";
        }
      }
      return "";
    }
    return named[code.toLowerCase()] ?? m;
  });
}

function _stripInlineHtml(fragment) {
  const text = String(fragment || "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "");
  return _decodeHtmlEntitiesPure(text)
    .replace(/[ \t\f\v]+/g, " ")
    .replace(/ *\n */g, "\n")
    .trim();
}

function _buildOoxmlTableFromRows(rows, firstRowIsHeader = true) {
  if (!rows.length) return "";
  const colCount = Math.max(1, Math.min(20, ...rows.map((r) => r.length)));
  const colWidthDxa = Math.max(800, Math.floor(9026 / colCount));
  const tblGrid = `<w:tblGrid>${`<w:gridCol w:w="${colWidthDxa}"/>`.repeat(colCount)}</w:tblGrid>`;
  const tblPr =
    '<w:tblPr><w:tblW w:w="5000" w:type="pct"/>' +
    '<w:tblBorders>' +
    '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>' +
    "</w:tblBorders>" +
    '<w:tblCellMar><w:top w:w="70" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>' +
    "</w:tblPr>";
  const trList = rows.slice(0, 300).map((r, rIdx) => {
    const isHdr = firstRowIsHeader && rIdx === 0;
    const cells = [];
    for (let c = 0; c < colCount; c++) {
      const val = _xmlEscapeClean(r[c] ?? "");
      const shd = isHdr ? '<w:shd w:val="clear" w:color="auto" w:fill="E8F0FE"/>' : "";
      const rPr = isHdr ? "<w:rPr><w:b/></w:rPr>" : "";
      cells.push(`<w:tc><w:tcPr><w:tcW w:w="${colWidthDxa}" w:type="dxa"/>${shd}</w:tcPr><w:p><w:r>${rPr}<w:t xml:space="preserve">${val}</w:t></w:r></w:p></w:tc>`);
    }
    return `<w:tr>${isHdr ? "<w:trPr><w:tblHeader/></w:trPr>" : ""}${cells.join("")}</w:tr>`;
  });
  return `<w:tbl>${tblPr}${tblGrid}${trList.join("")}</w:tbl><w:p/>`;
}

/**
 * 純 JS 零依賴將 HTML 文件轉為標準 ISO/IEC 29500 OOXML .docx 位元組（0% VPS CPU）。
 * 自動剝除 script/style，保留標題層級（H1–H4）、段落、清單與原生 Word 表格。
 */
export function buildDocxBytesFromHtml(htmlText) {
  let cleaned = String(htmlText || "")
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<(script|style|noscript|svg|template)\b[^>]*>[\s\S]*?<\/\1>/gi, "");

  const bodyMatch = cleaned.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  if (bodyMatch) cleaned = bodyMatch[1];

  const blocksXml = [];
  const headingSizes = { h1: 36, h2: 30, h3: 26, h4: 24 };
  // 依原文順序依序提取 table / h1-h4 / li / p / blockquote / pre
  const blockRe = /<(table|h[1-4]|li|p|blockquote|pre)\b[^>]*>([\s\S]*?)<\/\1>/gi;
  let m;
  while ((m = blockRe.exec(cleaned)) !== null && blocksXml.length < 4000) {
    const tag = m[1].toLowerCase();
    const inner = m[2];
    if (tag === "table") {
      const rows = [];
      let hasTh = false;
      const trRe = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi;
      let trM;
      while ((trM = trRe.exec(inner)) !== null && rows.length < 300) {
        const rowCells = [];
        const cellRe = /<(t[hd])\b[^>]*>([\s\S]*?)<\/\1>/gi;
        let cM;
        while ((cM = cellRe.exec(trM[1])) !== null && rowCells.length < 20) {
          if (cM[1].toLowerCase() === "th") hasTh = true;
          rowCells.push(_stripInlineHtml(cM[2]).replace(/\n+/g, " "));
        }
        if (rowCells.length) rows.push(rowCells);
      }
      if (rows.length) {
        blocksXml.push(_buildOoxmlTableFromRows(rows, hasTh || rows.length > 1));
      }
    } else if (headingSizes[tag]) {
      const txt = _xmlEscapeClean(_stripInlineHtml(inner).replace(/\n+/g, " "));
      if (!txt) continue;
      const sz = headingSizes[tag];
      blocksXml.push(
        `<w:p><w:pPr><w:spacing w:before="220" w:after="100"/></w:pPr>` +
          `<w:r><w:rPr><w:b/><w:sz w:val="${sz}"/><w:szCs w:val="${sz}"/></w:rPr>` +
          `<w:t xml:space="preserve">${txt}</w:t></w:r></w:p>`
      );
    } else if (tag === "li") {
      const txt = _xmlEscapeClean(_stripInlineHtml(inner).replace(/\n+/g, " "));
      if (!txt) continue;
      blocksXml.push(
        `<w:p><w:pPr><w:ind w:left="360"/><w:spacing w:after="80" w:line="276" w:lineRule="auto"/></w:pPr>` +
          `<w:r><w:t xml:space="preserve">• ${txt}</w:t></w:r></w:p>`
      );
    } else {
      const lines = _stripInlineHtml(inner).split("\n");
      for (const ln of lines) {
        const cleanLn = _xmlEscapeClean(ln);
        if (!cleanLn) continue;
        blocksXml.push(
          `<w:p><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr>` +
            `<w:r><w:t xml:space="preserve">${cleanLn}</w:t></w:r></w:p>`
        );
      }
    }
  }

  if (blocksXml.length === 0) {
    return buildDocxBytesFromText(extractPlainTextFromHtml(htmlText));
  }
  return _packOoxmlDocxBytes(blocksXml.join(""));
}

/**
 * 純 JS 零依賴將單張或多張圖片（JPG/PNG 位元組）封裝為標準 ISO/IEC 29500 A4 Word (.docx)，
 * 自動等比適配 A4 可列印範圍（159×232 mm），每圖獨立置中一頁（0% VPS CPU）。
 */
export function buildImagesDocxBytes(imageItems) {
  if (!Array.isArray(imageItems) || imageItems.length === 0) {
    throw new Error("至少需要 1 張圖片才能封裝 Word 文件。");
  }
  const MAX_W_EMU = 5724000; // 159 mm
  const MAX_H_EMU = 8352000; // 232 mm
  const EMU_PER_PX = 9525;   // 96 DPI

  const mediaEntries = [];
  const relEntries = [
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
  ];
  const bodyParts = [];

  imageItems.forEach((img, idx) => {
    const ext = img.ext === "png" ? "png" : "jpg";
    const rId = `rId${idx + 2}`;
    const mediaName = `image${idx + 1}.${ext}`;
    const rawW = Math.max(1, Math.round(Number(img.width) || 800));
    const rawH = Math.max(1, Math.round(Number(img.height) || 600));
    const scale = Math.min(1, MAX_W_EMU / (rawW * EMU_PER_PX), MAX_H_EMU / (rawH * EMU_PER_PX));
    const cx = Math.max(95250, Math.round(rawW * EMU_PER_PX * scale));
    const cy = Math.max(95250, Math.round(rawH * EMU_PER_PX * scale));
    const picId = idx + 1;

    mediaEntries.push({ name: `word/media/${mediaName}`, bytes: img.bytes });
    relEntries.push(
      `<Relationship Id="${rId}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/${mediaName}"/>`
    );

    if (idx > 0) {
      bodyParts.push('<w:p><w:r><w:br w:type="page"/></w:r></w:p>');
    }
    bodyParts.push(
      '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>' +
        '<wp:inline distT="0" distB="0" distL="0" distR="0">' +
        `<wp:extent cx="${cx}" cy="${cy}"/>` +
        `<wp:docPr id="${picId}" name="Picture ${picId}"/>` +
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">' +
        `<pic:pic><pic:nvPicPr><pic:cNvPr id="${picId}" name="${mediaName}"/><pic:cNvPicPr/></pic:nvPicPr>` +
        `<pic:blipFill><a:blip r:embed="${rId}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>` +
        `<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="${cx}" cy="${cy}"/></a:xfrm>` +
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>' +
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
    );
  });

  const contentTypes =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
    '<Default Extension="xml" ContentType="application/xml"/>' +
    '<Default Extension="jpg" ContentType="image/jpeg"/>' +
    '<Default Extension="png" ContentType="image/png"/>' +
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>' +
    "</Types>";

  const rootRels =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>' +
    "</Relationships>";

  const docRels =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${relEntries.join("")}</Relationships>`;

  const stylesXml =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' +
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>' +
    "</w:styles>";

  const documentXml =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' +
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ' +
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" ' +
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" ' +
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>' +
    bodyParts.join("") +
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>' +
    "</w:body></w:document>";

  return buildZipStoredBytes(
    [
      { name: "[Content_Types].xml", bytes: _utf8Bytes(contentTypes) },
      { name: "_rels/.rels", bytes: _utf8Bytes(rootRels) },
      { name: "word/_rels/document.xml.rels", bytes: _utf8Bytes(docRels) },
      { name: "word/styles.xml", bytes: _utf8Bytes(stylesXml) },
      { name: "word/document.xml", bytes: _utf8Bytes(documentXml) },
      ...mediaEntries,
    ],
    { preservePaths: true }
  );
}

/** 瀏覽器端將 1～N 張圖片（File 或 Canvas）無上傳封裝為 A4 Word (.docx) Blob。 */
export async function buildImagesDocxBlob(imageEntries, options = {}) {
  const quality = Math.max(0.6, Math.min(0.95, Number(options.quality) || 0.88));
  const prepared = [];
  for (const ent of imageEntries) {
    let canvas = ent.canvas || null;
    let ownedCanvas = false;
    try {
      if (!canvas && ent.file) {
        const rendered = await renderImageToCanvas(ent.file, { maxDim: 2200, fillBackground: "#ffffff" });
        canvas = rendered.canvas;
        ownedCanvas = true;
      }
      if (!canvas) continue;
      const jpegBlob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
      if (!jpegBlob) continue;
      const bytes = new Uint8Array(await jpegBlob.arrayBuffer());
      prepared.push({ bytes, ext: "jpg", width: canvas.width, height: canvas.height });
    } finally {
      if (ownedCanvas && canvas) releaseCanvas(canvas);
    }
  }
  const docxBytes = buildImagesDocxBytes(prepared);
  return new Blob([docxBytes], {
    type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  });
}

export function extractPlainTextFromHtml(htmlText) {
  let s = String(htmlText || "");
  s = s.replace(/<!--[\s\S]*?-->/g, "");
  s = s.replace(/<(script|style|noscript|template)\b[^>]*>[\s\S]*?<\/\1>/gi, "\n");
  s = s.replace(/<br\s*\/?>/gi, "\n");
  s = s.replace(/<\/(p|div|section|article|header|footer|h[1-6]|li|tr|blockquote|pre)>/gi, "\n");
  s = s.replace(/<\/(td|th)>/gi, "\t");
  s = s.replace(/<[^>]+>/g, "");
  const entityMap = {
    "&nbsp;": " ",
    "&amp;": "&",
    "&lt;": "<",
    "&gt;": ">",
    "&quot;": '"',
    "&#39;": "'",
    "&apos;": "'",
  };
  s = s.replace(/&(?:nbsp|amp|lt|gt|quot|#39|apos);/gi, (m) => entityMap[m.toLowerCase()] || m);
  s = s.replace(/&#x([0-9a-f]+);/gi, (_m, hex) => {
    const cp = parseInt(hex, 16);
    return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
  });
  s = s.replace(/&#([0-9]+);/g, (_m, dec) => {
    const cp = parseInt(dec, 10);
    return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
  });
  return normalizeTextDocument(s);
}

export function normalizeTextDocument(rawText) {
  const lines = String(rawText || "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((ln) => ln.replace(/[ \t]+$/g, ""));
  const out = [];
  let blankRun = 0;
  for (const ln of lines) {
    if (!ln.trim()) {
      blankRun++;
      if (blankRun <= 1 && out.length > 0) out.push("");
    } else {
      blankRun = 0;
      out.push(ln);
    }
  }
  while (out.length > 0 && !out[out.length - 1].trim()) out.pop();
  return out.length ? `${out.join("\n")}\n` : "";
}

export function decodeXmlEntitiesBasic(str) {
  return String(str || "")
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => {
      const cp = parseInt(hex, 16);
      return Number.isFinite(cp) && cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    })
    .replace(/&#(\d+);/g, (_, dec) => {
      const cp = parseInt(dec, 10);
      return Number.isFinite(cp) && cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
    })
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, "&");
}

function _extractWordParagraphText(pXml) {
  let out = "";
  const tokenRe = /<w:t(?:\s[^>]*)?>([\s\S]*?)<\/w:t>|<w:(tab|br|cr)\b[^>]*\/>/g;
  let m;
  while ((m = tokenRe.exec(pXml)) !== null) {
    if (m[1] !== undefined) {
      out += decodeXmlEntitiesBasic(m[1]);
    } else if (m[2] === "tab") {
      out += "\t";
    } else {
      out += "\n";
    }
  }
  return out.replace(/[ \t]+\n/g, "\n").trim();
}

/** 純 JS 自 DOCX word/document.xml 擷取純文字（保留段落與表格欄位，略過追蹤修訂刪除文字）。 */
export function extractPlainTextFromDocxXml(xmlText) {
  const cleaned = String(xmlText || "")
    .replace(/<w:del\b[\s\S]*?<\/w:del>/g, "")
    .replace(/<w:delText\b[\s\S]*?<\/w:delText>/g, "");
  const bodyMatch = cleaned.match(/<w:body\b[^>]*>([\s\S]*?)<\/w:body>/);
  const body = bodyMatch ? bodyMatch[1] : cleaned;

  const lines = [];
  const blockRe = /<w:tbl\b[\s\S]*?<\/w:tbl>|<w:p(?:\s[^>]*)?>[\s\S]*?<\/w:p>/g;
  let bm;
  while ((bm = blockRe.exec(body)) !== null) {
    const chunk = bm[0];
    if (chunk.startsWith("<w:tbl")) {
      const rowRe = /<w:tr\b[\s\S]*?<\/w:tr>/g;
      let rm;
      while ((rm = rowRe.exec(chunk)) !== null) {
        const cells = [];
        const cellRe = /<w:tc\b[\s\S]*?<\/w:tc>/g;
        let cm;
        while ((cm = cellRe.exec(rm[0])) !== null) {
          const cellParts = [];
          const pRe = /<w:p(?:\s[^>]*)?>[\s\S]*?<\/w:p>/g;
          let pm;
          while ((pm = pRe.exec(cm[0])) !== null) {
            const t = _extractWordParagraphText(pm[0]);
            if (t) cellParts.push(t.replace(/\n+/g, " "));
          }
          cells.push(cellParts.join(" ").trim());
        }
        if (cells.some(Boolean)) lines.push(cells.join("\t"));
      }
    } else {
      const t = _extractWordParagraphText(chunk);
      if (t) lines.push(t);
    }
  }
  return lines.length ? `${lines.join("\n")}\n` : "";
}

/** 純 JS 自 PPTX 單張投影片 XML（ppt/slides/slideN.xml）擷取純文字。 */
export function extractPlainTextFromPptxSlideXml(xmlText) {
  const lines = [];
  const pRe = /<a:p(?:\s[^>]*)?>([\s\S]*?)<\/a:p>/g;
  let pm;
  while ((pm = pRe.exec(String(xmlText || ""))) !== null) {
    let out = "";
    const tokRe = /<a:t(?:\s[^>]*)?>([\s\S]*?)<\/a:t>|<a:(tab|br)\b[^>]*\/>/g;
    let tm;
    while ((tm = tokRe.exec(pm[1])) !== null) {
      if (tm[1] !== undefined) out += decodeXmlEntitiesBasic(tm[1]);
      else if (tm[2] === "tab") out += "\t";
      else out += "\n";
    }
    const clean = out.replace(/[ \t]+\n/g, "\n").trim();
    if (clean) lines.push(clean);
  }
  return lines.join("\n");
}

/** 自本機 DOCX / PPTX 位元組陣列直接解析並抽出純文字（0% VPS 算力）。 */
export async function extractTextFromOfficeArchiveBytes(zipBytes, ext, zipMod = null) {
  const zm = zipMod || (await import("./zip-reader.js?v=3"));
  const info = zm.inspectZipArchive(zipBytes);
  const normExt = String(ext || "").toLowerCase();
  const MAX_XML_BUDGET = 30 * 1024 * 1024;
  let usedXml = 0;

  if (normExt === "docx") {
    const docEntry = info.entries.find(
      (e) => !e.isDir && e.name.replace(/\\/g, "/").toLowerCase() === "word/document.xml"
    );
    if (!docEntry || docEntry.encrypted || docEntry.suspicious || docEntry.uncompressedSize > MAX_XML_BUDGET) {
      throw new Error("DOCX 內部結構受保護或體積過大，無法於瀏覽器直接提取。");
    }
    const raw = await zm.extractZipEntryBytes(zipBytes, docEntry);
    return extractPlainTextFromDocxXml(decodeTextBytesSmart(raw));
  }

  if (normExt === "pptx") {
    const slideEntries = info.entries
      .filter((e) => !e.isDir && !e.encrypted && !e.suspicious)
      .map((e) => {
        const norm = e.name.replace(/\\/g, "/");
        const m = norm.match(/^ppt\/slides\/slide(\d+)\.xml$/i);
        return m ? { entry: e, num: parseInt(m[1], 10) } : null;
      })
      .filter(Boolean)
      .sort((a, b) => a.num - b.num);
    if (!slideEntries.length) {
      throw new Error("PPTX 內找不到有效的投影片文字結構。");
    }
    const blocks = [];
    for (const s of slideEntries) {
      usedXml += s.entry.uncompressedSize || 0;
      if (usedXml > MAX_XML_BUDGET) break;
      const raw = await zm.extractZipEntryBytes(zipBytes, s.entry);
      const slideText = extractPlainTextFromPptxSlideXml(decodeTextBytesSmart(raw));
      if (slideText) {
        blocks.push(`--- 投影片 ${s.num} ---\n${slideText}`);
      }
    }
    return blocks.length ? `${blocks.join("\n\n")}\n` : "";
  }

  throw new Error(`不支援的 Office 本地提取格式：${normExt}`);
}

/** 瀏覽器端無損提取 DOCX / PPTX 內嵌原圖並免壓縮打包成 ZIP（0% VPS 算力與零上傳流量）。 */
export async function extractOfficeMediaToZipLocally(file, zipMod = null) {
  const zm = zipMod || (await import("./zip-reader.js?v=3"));
  const ab = await file.arrayBuffer();
  const info = zm.inspectZipArchive(ab);
  const mediaEntries = info.entries.filter((e) => {
    if (e.isDir || e.encrypted || e.suspicious) return false;
    const norm = e.name.replace(/\\/g, "/").toLowerCase();
    return norm.startsWith("word/media/") || norm.startsWith("ppt/media/");
  });
  if (!mediaEntries.length) {
    throw new Error("此 Word / PowerPoint 檔案中沒有包含任何嵌入圖片或媒體。");
  }

  const MAX_FILES = 120;
  const MAX_TOTAL_BYTES = 80 * 1024 * 1024;
  const outFiles = [];
  const usedNames = new Set();
  let totalMediaBytes = 0;

  for (const entry of mediaEntries) {
    if (outFiles.length >= MAX_FILES) break;
    if (entry.uncompressedSize > 25 * 1024 * 1024 || totalMediaBytes + entry.uncompressedSize > MAX_TOTAL_BYTES) {
      continue;
    }
    const bytes = await zm.extractZipEntryBytes(ab, entry);
    if (totalMediaBytes + bytes.byteLength > MAX_TOTAL_BYTES) continue;

    const base = zm.safeZipEntryBasename(entry.name);
    let name = base;
    let dup = 2;
    while (usedNames.has(name.toLowerCase())) {
      const dot = base.lastIndexOf(".");
      name = dot > 0 ? `${base.slice(0, dot)}_${dup}${base.slice(dot)}` : `${base}_${dup}`;
      dup += 1;
    }
    usedNames.add(name.toLowerCase());
    outFiles.push({ name, bytes });
    totalMediaBytes += bytes.byteLength;
  }

  if (!outFiles.length) {
    throw new Error("未能提取有效媒體檔案（檔案可能受保護或超過瀏覽器安全上限）。");
  }
  const blob = await buildZipStoredBlob(outFiles);
  return { blob, extractedCount: outFiles.length, totalMediaBytes };
}

// === 純瀏覽器零 VPS 算力 DOCX / PPTX 內嵌媒體智慧瘦身引擎（XML 原壓縮串流位元級直拷、僅壓縮過大媒體） ===
const OOXML_LOCAL_PRESETS = {
  high: { maxDim: 1920, quality: 0.84, pngColors: 0 },
  balanced: { maxDim: 1440, quality: 0.72, pngColors: 256 },
  small: { maxDim: 1080, quality: 0.56, pngColors: 128 },
};

async function _recompressOoxmlImageInBrowser(rawBytes, ext, cfg, caps) {
  const mimeMap = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp" };
  const inMime = mimeMap[ext];
  if (!inMime) return null;
  const srcBlob = new Blob([rawBytes], { type: inMime });
  let canvas = null;
  try {
    const rendered = await renderImageToCanvas(srcBlob, {
      maxDim: cfg.maxDim,
      fillBg: ext === "jpg" || ext === "jpeg" ? "#ffffff" : null,
    });
    canvas = rendered.canvas;
    let outBlob = null;
    if (ext === "jpg" || ext === "jpeg") {
      outBlob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", cfg.quality));
    } else if (ext === "webp") {
      if (!caps?.canvasWebp) return null;
      outBlob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", cfg.quality));
      if (!outBlob || outBlob.type !== "image/webp") return null;
    } else if (ext === "png") {
      if (cfg.pngColors > 0 && caps?.compressionStream) {
        try {
          outBlob = await encodeCanvasToPng8(canvas, cfg.pngColors);
        } catch {
          outBlob = null;
        }
      }
      if (!outBlob) {
        outBlob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      }
    }
    if (!outBlob || outBlob.size <= 0) return null;
    return new Uint8Array(await outBlob.arrayBuffer());
  } catch {
    return null;
  } finally {
    releaseCanvas(canvas);
  }
}

/**
 * 於瀏覽器端對 DOCX / PPTX 執行無損排版結構壓縮：
 * - 所有 XML / .rels / 主題 / 字型與非圖片元件直接原樣複製壓縮串流（0% 解壓重壓損耗與 0% 排版變動）
 * - 僅對 > 16 KB 之 word/media/* 與 ppt/media/* 圖片縮圖重編碼，且僅在實際體積小於原檔時替換
 */
export async function compressOoxmlArchiveBytes(archiveBytes, presetKey = "balanced", opts = {}) {
  const srcBytes = archiveBytes instanceof Uint8Array ? archiveBytes : new Uint8Array(archiveBytes);
  const zm = opts.zipMod || (await import("./zip-reader.js?v=3"));
  const cfg = OOXML_LOCAL_PRESETS[presetKey] || OOXML_LOCAL_PRESETS.balanced;
  const recompressMedia =
    typeof opts.recompressMedia === "function"
      ? opts.recompressMedia
      : (raw, ext) => _recompressOoxmlImageInBrowser(raw, ext, cfg, opts.caps || {});

  const info = zm.inspectZipArchive(srcBytes);
  if (info.entries.length > 5000 || info.hasSuspicious || info.totalUncompressed > 200 * 1024 * 1024) {
    throw new Error("此 Office 檔案內部項目過多或解壓體積過大，將交由安全上限規則處理。");
  }

  const view = new DataView(srcBytes.buffer, srcBytes.byteOffset, srcBytes.byteLength);
  const outEntries = [];
  let mediaCompressed = 0;

  for (const entry of info.entries) {
    const norm = entry.name.replace(/\\/g, "/");
    if (norm.startsWith("/") || norm.split("/").includes("..")) {
      throw new Error("偵測到異常封裝路徑，已中止處理。");
    }
    if (entry.encrypted) {
      throw new Error("檔案內部受密碼加密，無法於瀏覽器本地壓縮。");
    }
    if (!entry.isDir && entry.method !== 0 && entry.method !== 8) {
      throw new Error(`封裝採用不支援的壓縮演算法 (method=${entry.method})。`);
    }

    if (entry.isDir) {
      outEntries.push({
        name: entry.name,
        data: new Uint8Array(0),
        uncompressedSize: 0,
        crc32: 0,
        method: 0,
      });
      continue;
    }

    const lfhOff = entry.localHeaderOff;
    if (lfhOff + 30 > srcBytes.byteLength || view.getUint32(lfhOff, true) !== 0x04034b50) {
      throw new Error("ZIP 區域標頭異常，檔案可能已損毀。");
    }
    const lfhNameLen = view.getUint16(lfhOff + 26, true);
    const lfhExtraLen = view.getUint16(lfhOff + 28, true);
    const dataStart = lfhOff + 30 + lfhNameLen + lfhExtraLen;
    if (dataStart + entry.compressedSize > srcBytes.byteLength) {
      throw new Error("ZIP 項目位元組區間超出檔案長度。");
    }
    const rawCompressedSlice = srcBytes.subarray(dataStart, dataStart + entry.compressedSize);

    const low = norm.toLowerCase();
    const isMedia = low.startsWith("word/media/") || low.startsWith("ppt/media/");
    const ext = low.includes(".") ? low.slice(low.lastIndexOf(".") + 1) : "";
    let replaced = false;

    if (
      isMedia &&
      ["jpg", "jpeg", "png", "webp"].includes(ext) &&
      entry.uncompressedSize > 16 * 1024 &&
      entry.uncompressedSize <= 25 * 1024 * 1024
    ) {
      try {
        const origImgBytes = await zm.extractZipEntryBytes(srcBytes, entry);
        const shrunk = await recompressMedia(origImgBytes, ext, cfg);
        if (shrunk && shrunk.byteLength > 0 && shrunk.byteLength < entry.compressedSize) {
          outEntries.push({
            name: entry.name,
            data: shrunk,
            uncompressedSize: shrunk.byteLength,
            crc32: crc32(shrunk),
            method: 0,
          });
          mediaCompressed += 1;
          replaced = true;
        }
      } catch {
        // 單張內嵌圖片解碼異常時原樣保留原始串流，確保文件零毀損
      }
    }

    if (!replaced) {
      outEntries.push({
        name: entry.name,
        data: rawCompressedSlice,
        uncompressedSize: entry.uncompressedSize,
        crc32: entry.crc32,
        method: entry.method,
      });
    }
  }

  if (mediaCompressed === 0) {
    return { outBytes: srcBytes, mediaCompressed: 0, keptOriginal: true };
  }

  const repacked = buildZipMixedBytes(outEntries);
  if (repacked.byteLength >= srcBytes.byteLength) {
    return { outBytes: srcBytes, mediaCompressed: 0, keptOriginal: true };
  }
  return { outBytes: repacked, mediaCompressed, keptOriginal: false };
}

export async function processTextDocumentLocally(item, caps = {}, onProgress = null) {
  const targetExt = item.action === "compress" ? item.normExt : item.target;
  onProgress?.(15, "正在讀取文件緩衝區…");
  await _yieldUiTick();
  const rawBytes = new Uint8Array(await item.file.arrayBuffer());
  onProgress?.(45, "正在瀏覽器本地解析與處理文件…");
  await _yieldUiTick();

  // 優先處理純瀏覽器 DOCX / PPTX 內嵌媒體智慧壓縮（0% VPS 算力，失敗自動退回伺服器）
  if (item.action === "compress" && (item.normExt === "docx" || item.normExt === "pptx") && targetExt === item.normExt) {
    try {
      const res = await compressOoxmlArchiveBytes(rawBytes, item.preset || "balanced", { caps });
      const mime =
        item.normExt === "pptx"
          ? "application/vnd.openxmlformats-officedocument.presentationml.presentation"
          : "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
      const outBlob = res.keptOriginal ? item.file : new Blob([res.outBytes], { type: mime });
      const stem = item.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}_compressed.${item.normExt}`;
      const blobUrl = URL.createObjectURL(outBlob);
      const deltaPct =
        item.file.size > 0 ? Number((((outBlob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
      recordLocalSavings(item.file.size);
      const note = res.keptOriginal
        ? "檔案內圖片不多或已相當精簡，自動保留最小原始版本 · 零上傳不扣額度"
        : `已於瀏覽器瘦身 ${res.mediaCompressed} 張內嵌圖片並完整保留原始排版 XML · 零上傳不扣額度`;
      return {
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "document",
        action: item.action,
        original_filename: item.name,
        source_ext: item.normExt,
        target_ext: item.normExt,
        original_size: item.file.size,
        output_filename: outName,
        output_size: outBlob.size,
        delta_pct: deltaPct,
        engine_used: `瀏覽器純 JS ${item.normExt.toUpperCase()} 媒體瘦身引擎（本地零上傳）`,
        note,
        created_at: Date.now() / 1000,
        blobUrl,
        blob: outBlob,
        previewType: null,
      };
    } catch {
      return null;
    }
  }

  // 優先處理純瀏覽器 DOCX / PPTX → TXT 提取（0% VPS 算力，失敗自動退回伺服器）
  if (item.action === "convert" && (item.normExt === "docx" || item.normExt === "pptx") && targetExt === "txt") {
    try {
      const extracted = await extractTextFromOfficeArchiveBytes(rawBytes, item.normExt);
      const outBlob = new Blob([extracted || "（此檔案未包含可讀取的純文字內容）\n"], {
        type: "text/plain;charset=utf-8",
      });
      const stem = item.name.replace(/\.[^.]+$/, "");
      const outName = `${stem}.txt`;
      const blobUrl = URL.createObjectURL(outBlob);
      const deltaPct =
        item.file.size > 0 ? Number((((outBlob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
      recordLocalSavings(item.file.size);
      return {
        id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
        isLocal: true,
        status: "done",
        category: "document",
        action: item.action,
        original_filename: item.name,
        source_ext: item.normExt,
        target_ext: "txt",
        original_size: item.file.size,
        output_filename: outName,
        output_size: outBlob.size,
        delta_pct: deltaPct,
        engine_used: `瀏覽器純 JS ${item.normExt.toUpperCase()} 純文字提取引擎（本地零上傳）`,
        note: "已於瀏覽器直接解析 OOXML 抽出純文字 · 零上傳不扣額度",
        created_at: Date.now() / 1000,
        blobUrl,
        blob: outBlob,
        previewType: null,
      };
    } catch {
      return null;
    }
  }

  const raw = decodeTextBytesSmart(rawBytes);
  let outBlob = null;
  let engineLabel = "瀏覽器純文字精簡引擎（本地零上傳）";
  let note = "已於本地正規化 UTF-8 並清除多餘空白 · 零上傳不扣額度";

  const DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

  if (item.normExt === "txt" && targetExt === "docx") {
    const docxBytes = buildDocxBytesFromText(raw);
    outBlob = new Blob([docxBytes], { type: DOCX_MIME });
    engineLabel = "瀏覽器純 JS OOXML Word 引擎（本地零上傳）";
    note = "已於瀏覽器原生成立繁中友善 Word (.DOCX) · 零上傳不扣額度";
  } else if (item.normExt === "csv" && targetExt === "docx") {
    const docxBytes = buildDocxBytesFromCsv(raw);
    outBlob = new Blob([docxBytes], { type: DOCX_MIME });
    engineLabel = "瀏覽器純 JS CSV → Word 表格引擎（本地零上傳）";
    note = "已自動辨識編碼並產出帶表頭樣式 Word 表格 (.DOCX) · 零上傳不扣額度";
  } else if (item.normExt === "html" && targetExt === "docx") {
    const docxBytes = buildDocxBytesFromHtml(raw);
    outBlob = new Blob([docxBytes], { type: DOCX_MIME });
    engineLabel = "瀏覽器純 JS HTML → Word 結構化引擎（本地零上傳）";
    note = "已於瀏覽器解析標題、段落、清單與表格並封裝為 .DOCX · 零上傳不扣額度";
  } else if (item.normExt === "html" && targetExt === "txt") {
    outBlob = new Blob([extractPlainTextFromHtml(raw)], { type: "text/plain;charset=utf-8" });
    engineLabel = "瀏覽器 HTML → 純文字提取（本地零上傳）";
    note = "已於瀏覽器移除標籤與腳本並保留段落結構 · 零上傳不扣額度";
  } else if (item.normExt === "csv" && targetExt === "txt") {
    outBlob = new Blob([normalizeTextDocument(raw)], { type: "text/plain;charset=utf-8" });
    engineLabel = "瀏覽器 CSV → 純文字轉換（本地零上傳）";
    note = "已自動辨識 UTF-8/Big5 並轉為純文字 · 零上傳不扣額度";
  } else if (item.action === "compress" && item.normExt === "html") {
    outBlob = new Blob([minifyHtmlSafe(raw)], { type: "text/html;charset=utf-8" });
    engineLabel = "瀏覽器 HTML 安全精簡引擎（本地零上傳）";
    note = "已安全移除註解與冗餘空白（完整保留 pre/script/style）· 零上傳不扣額度";
  } else if (item.action === "compress" && ["txt", "csv"].includes(item.normExt)) {
    const mime = item.normExt === "csv" ? "text/csv;charset=utf-8" : "text/plain;charset=utf-8";
    outBlob = new Blob([normalizeTextDocument(raw)], { type: mime });
  } else {
    return null;
  }

  if (item.action === "compress" && targetExt === item.normExt && outBlob.size >= item.file.size) {
    outBlob = item.file;
    note = "原始文字檔已相當精簡，自動保留最小版本 · 零上傳不扣額度";
  }

  const stem = item.name.replace(/\.[^.]+$/, "");
  const suffix = item.action === "compress" && targetExt === item.normExt ? "_compressed" : "";
  const outName = `${stem}${suffix}.${targetExt}`;
  const blobUrl = URL.createObjectURL(outBlob);
  const deltaPct = item.file.size > 0 ? Number((((outBlob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;
  recordLocalSavings(item.file.size);

  return {
    id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
    isLocal: true,
    status: "done",
    category: "document",
    action: item.action,
    original_filename: item.name,
    source_ext: item.normExt,
    target_ext: targetExt,
    original_size: item.file.size,
    output_filename: outName,
    output_size: outBlob.size,
    delta_pct: deltaPct,
    engine_used: engineLabel,
    note,
    created_at: Date.now() / 1000,
    blobUrl,
    blob: outBlob,
    previewType: null,
  };
}

// === 純 JS 影片 3×3 分鏡縮圖海報（0% VPS CPU、免上傳數十 MB 影片，支援剪輯區間） ===
export function computeStoryboardTimestamps(durationSec, count = 9, startSec = 0, endSec = 0) {
  const n = Math.max(1, Math.min(16, Math.round(Number(count) || 9)));
  const dur = Number(durationSec);
  if (!Number.isFinite(dur) || dur <= 0.1) {
    return Array.from({ length: n }, () => 0);
  }
  const safeMax = Math.max(0.05, dur - 0.08);
  const s0 = Math.max(0, Math.min(safeMax - 0.05, Number(startSec) || 0));
  const rawEnd = Number(endSec) || 0;
  const s1 = rawEnd > s0 + 0.05 ? Math.min(safeMax, rawEnd) : safeMax;
  const span = Math.max(0.05, s1 - s0);
  const stamps = [];
  for (let i = 0; i < n; i++) {
    const t = s0 + ((i + 0.5) / n) * span;
    stamps.push(Number(Math.max(s0, Math.min(s1, t)).toFixed(3)));
  }
  return stamps;
}

function _fmtStamp(sec) {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

const _VIDEO_ASPECT_MAP = {
  "9:16": [9, 16],
  "1:1": [1, 1],
  "16:9": [16, 9],
  "4:3": [4, 3],
};

/**
 * 計算影片空間變換（先旋轉 90/180/270° → 鏡像翻轉 → 目標比例置中裁切 → 雙向安全縮放）
 * 的完整像素幾何計畫（與後端 FFmpeg video_conv.py 順序 100% 一致，可零 DOM 驗證）。
 */
export function computeVideoSpatialPlan(vw, vh, opts = {}) {
  const srcW = Math.max(16, Math.round(Number(vw) || 0));
  const srcH = Math.max(16, Math.round(Number(vh) || 0));
  const rawRot = ((Math.round(Number(opts.rotateDeg) || 0) % 360) + 360) % 360;
  const rotateDeg = [0, 90, 180, 270].includes(rawRot) ? rawRot : 0;
  const flip = opts.flip === "hflip" || opts.flip === "vflip" ? opts.flip : "";
  const aspect = _VIDEO_ASPECT_MAP[opts.aspect] ? opts.aspect : "";

  // 旋轉後之中繼畫布尺寸
  const stageW = rotateDeg === 90 || rotateDeg === 270 ? srcH : srcW;
  const stageH = rotateDeg === 90 || rotateDeg === 270 ? srcW : srcH;

  // 比例裁切（於旋轉翻轉後的座標系中置中裁切）
  let crop = { sx: 0, sy: 0, sw: stageW, sh: stageH };
  if (aspect) {
    const [rw, rh] = _VIDEO_ASPECT_MAP[aspect];
    const c = computeAspectCropRect(stageW, stageH, rw, rh, 50, 50);
    crop = { sx: c.x, sy: c.y, sw: c.w, sh: c.h };
  }

  const maxWidth = Math.max(0, Math.round(Number(opts.maxWidth) || 0));
  const maxHeight = Math.max(0, Math.round(Number(opts.maxHeight) || 0));
  let scale = 1;
  if (maxWidth > 0 && crop.sw > maxWidth) scale = Math.min(scale, maxWidth / crop.sw);
  if (maxHeight > 0 && crop.sh > maxHeight) scale = Math.min(scale, maxHeight / crop.sh);
  const clamped = clampCanvasDimensions(
    Math.max(16, Math.round(crop.sw * scale)),
    Math.max(16, Math.round(crop.sh * scale))
  );

  return {
    srcW,
    srcH,
    rotateDeg,
    flip,
    aspect,
    stageW,
    stageH,
    crop,
    outWidth: clamped.width,
    outHeight: clamped.height,
    needsStage: rotateDeg !== 0 || Boolean(flip),
  };
}

/**
 * 計算圓形／圓角頭像與貼紙外環裁切幾何（0% VPS，支援縮放與中心位移，保證不露黑邊）。
 */
export function computeAvatarCropMetrics(srcW, srcH, opts = {}) {
  const w = Math.max(1, Math.round(Number(srcW) || 1));
  const h = Math.max(1, Math.round(Number(srcH) || 1));
  const outSize = Math.max(128, Math.min(2048, Math.round(Number(opts.size) || 512)));
  const zoom = Math.max(1.0, Math.min(3.0, Number(opts.zoom) || 1.0));
  const offXPct = Math.max(0, Math.min(100, Number(opts.offsetXPct ?? 50))) / 100;
  const offYPct = Math.max(0, Math.min(100, Number(opts.offsetYPct ?? 50))) / 100;
  const radiusPct = Math.max(0, Math.min(50, Number(opts.radiusPct ?? 50)));
  const ringWidth = Math.max(0, Math.min(Math.round(outSize * 0.12), Math.round(Number(opts.ringWidth) || 0)));

  const baseSide = Math.min(w, h);
  const cropSide = Math.max(1, Math.round(baseSide / zoom));
  const maxSx = Math.max(0, w - cropSide);
  const maxSy = Math.max(0, h - cropSide);
  const sx = Math.round(maxSx * offXPct);
  const sy = Math.round(maxSy * offYPct);
  const cornerRadiusPx = Number(((outSize * radiusPct) / 100).toFixed(2));
  return {
    outSize,
    sx,
    sy,
    sw: cropSide,
    sh: cropSide,
    radiusPct,
    cornerRadiusPx,
    ringWidth,
    innerSize: Math.max(16, outSize - ringWidth * 2),
  };
}

/**
 * 計算垂直長截圖／條漫智慧切片矩形清單（支援依目標比例如 4:5 / 1:1 / 9:16 切片或固定等分 N 張，上限 30 片）。
 */
export function computeVerticalSliceRects(srcW, srcH, opts = {}) {
  const w = Math.max(1, Math.round(Number(srcW) || 1));
  const h = Math.max(1, Math.round(Number(srcH) || 1));
  const mode = opts.mode === "by_ratio" ? "by_ratio" : "by_count";
  const maxSlices = 30;
  const rects = [];

  if (mode === "by_count") {
    const count = Math.max(2, Math.min(maxSlices, Math.round(Number(opts.count) || 3)));
    const baseH = Math.floor(h / count);
    if (baseH < 8) {
      throw new Error("原圖高度過小，無法切成指定張數。");
    }
    for (let i = 0; i < count; i++) {
      const sy = i * baseH;
      const sh = i === count - 1 ? h - sy : baseH;
      rects.push({ index: i + 1, sx: 0, sy, sw: w, sh });
    }
    return rects;
  }

  // by_ratio：依目標寬高比（例如 4:5 -> 每片高度 = w * 5 / 4）由上往下無縫切分
  const ratioMap = {
    "1:1": [1, 1],
    "4:5": [4, 5],
    "3:4": [3, 4],
    "9:16": [9, 16],
  };
  const [rw, rh] = ratioMap[opts.ratio] || [4, 5];
  const sliceH = Math.max(16, Math.round((w * rh) / rw));
  let y = 0;
  let idx = 1;
  while (y < h && rects.length < maxSlices) {
    const remaining = h - y;
    // 若最末段只剩極小尾數（< 切片高 12%）且已有前片，併入最後一片避免切出細長碎條
    if (rects.length > 0 && remaining < sliceH * 0.12) {
      rects[rects.length - 1].sh += remaining;
      break;
    }
    const sh = Math.min(sliceH, remaining);
    rects.push({ index: idx++, sx: 0, sy: y, sw: w, sh });
    y += sh;
  }
  return rects;
}

function _drawVideoFrameWithPlan(dstCtx, video, plan, dx, dy, dw, dh, stageCanvas) {
  if (!plan.needsStage) {
    dstCtx.drawImage(video, plan.crop.sx, plan.crop.sy, plan.crop.sw, plan.crop.sh, dx, dy, dw, dh);
    return;
  }
  const sCtx = stageCanvas.getContext("2d");
  sCtx.save();
  sCtx.setTransform(1, 0, 0, 1, 0, 0);
  sCtx.clearRect(0, 0, plan.stageW, plan.stageH);
  sCtx.translate(plan.stageW / 2, plan.stageH / 2);
  if (plan.flip === "hflip") sCtx.scale(-1, 1);
  else if (plan.flip === "vflip") sCtx.scale(1, -1);
  if (plan.rotateDeg) sCtx.rotate((plan.rotateDeg * Math.PI) / 180);
  sCtx.drawImage(video, -plan.srcW / 2, -plan.srcH / 2, plan.srcW, plan.srcH);
  sCtx.restore();
  dstCtx.drawImage(stageCanvas, plan.crop.sx, plan.crop.sy, plan.crop.sw, plan.crop.sh, dx, dy, dw, dh);
}

async function _seekVideoSafe(video, targetSec) {
  const ts = Math.max(0, Number(targetSec) || 0);
  // 防止 Safari/WebKit 在 currentTime 已等於目標時間點（如首幀 0s）時不觸發 onseeked 導致 8 秒逾時
  if (video.readyState >= 2 && Math.abs((video.currentTime || 0) - ts) < 0.002) {
    return;
  }
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("抽幀逾時")), 8000);
    video.onseeked = () => {
      clearTimeout(timer);
      resolve();
    };
    video.onerror = () => {
      clearTimeout(timer);
      reject(new Error("抽幀解碼失敗"));
    };
    video.currentTime = ts;
  });
}

export async function createVideoStoryboardLocally(file, options = {}) {
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";

  const cols = 3;
  const rows = 3;
  const count = cols * rows;
  const quality = Math.max(0.55, Math.min(0.95, Number(options.quality) || 0.86));

  let canvas = null;
  let stageCanvas = null;
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("影片載入逾時")), 12000);
      video.onloadedmetadata = () => {
        clearTimeout(timer);
        resolve();
      };
      video.onerror = () => {
        clearTimeout(timer);
        reject(new Error("瀏覽器不支援此影片編碼"));
      };
      video.src = url;
    });

    const vw = video.videoWidth || 0;
    const vh = video.videoHeight || 0;
    const dur = Number(video.duration) || 0;
    if (vw < 16 || vh < 16 || !Number.isFinite(dur) || dur <= 0) {
      throw new Error("無法讀取影片影像軌");
    }

    const plan = computeVideoSpatialPlan(vw, vh, {
      rotateDeg: options.rotateDeg,
      flip: options.flip,
      aspect: options.aspect,
      maxWidth: 400,
      maxHeight: 540,
    });
    const pad = 14;
    const gap = 8;
    const headerH = 44;
    const cellW = plan.outWidth;
    const cellH = Math.max(120, plan.outHeight);
    const totalW = pad * 2 + cols * cellW + (cols - 1) * gap;
    const totalH = headerH + pad * 2 + rows * cellH + (rows - 1) * gap;

    canvas = document.createElement("canvas");
    canvas.width = totalW;
    canvas.height = totalH;
    if (plan.needsStage) {
      stageCanvas = document.createElement("canvas");
      stageCanvas.width = plan.stageW;
      stageCanvas.height = plan.stageH;
    }
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, totalW, totalH);

    // 頂部資訊列
    ctx.fillStyle = "#f1f5f9";
    ctx.font = '600 16px "PingFang TC", "Noto Sans TC", system-ui, sans-serif';
    const title = String(file.name || "video").slice(0, 48);
    ctx.fillText(title, pad, 28);
    ctx.fillStyle = "#94a3b8";
    ctx.font = '500 13px "SF Mono", Menlo, monospace';
    ctx.textAlign = "right";
    const spatialTag = [
      plan.rotateDeg ? `${plan.rotateDeg}°` : "",
      plan.flip === "hflip" ? "鏡像" : plan.flip === "vflip" ? "翻轉" : "",
      plan.aspect || "",
    ]
      .filter(Boolean)
      .join(" ");
    ctx.fillText(`${vw}×${vh} · ${_fmtStamp(dur)} · 3×3 分鏡${spatialTag ? ` (${spatialTag})` : ""}`, totalW - pad, 28);
    ctx.textAlign = "left";

    const stamps = computeStoryboardTimestamps(dur, count, options.startSec || 0, options.endSec || 0);
    for (let i = 0; i < stamps.length; i++) {
      await _seekVideoSafe(video, stamps[i]);
      options.onProgress?.(
        Math.min(92, Math.max(10, Math.round(((i + 1) / stamps.length) * 90))),
        `正在擷取第 ${i + 1} / ${stamps.length} 格分鏡…`
      );

      const r = Math.floor(i / cols);
      const c = i % cols;
      const x = pad + c * (cellW + gap);
      const y = headerH + pad + r * (cellH + gap);
      _drawVideoFrameWithPlan(ctx, video, plan, x, y, cellW, cellH, stageCanvas);

      // 單格時間戳微章
      const label = _fmtStamp(stamps[i]);
      ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
      ctx.fillRect(x + cellW - 56, y + cellH - 24, 50, 18);
      ctx.fillStyle = "#ffffff";
      ctx.font = '600 11px "SF Mono", Menlo, monospace';
      ctx.fillText(label, x + cellW - 49, y + cellH - 11);
    }

    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (!blob) throw new Error("瀏覽器無法編碼分鏡 JPG");
    recordLocalSavings(file.size);
    return { blob, width: totalW, height: totalH, videoWidth: vw, videoHeight: vh, duration: dur };
  } finally {
    releaseCanvas(stageCanvas);
    releaseCanvas(canvas);
    video.removeAttribute("src");
    video.load?.();
    URL.revokeObjectURL(url);
  }
}

export function parseClientTimecodeSec(raw) {
  const s = String(raw ?? "").trim();
  if (!s) return null;
  const m = /^(?:(\d{1,2}):)?(?:(\d{1,2}):)?(\d+(?:\.\d+)?)$/.exec(s);
  if (!m) return null;
  let sec = 0;
  if (m[1] !== undefined && m[2] !== undefined) sec = Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]);
  else if (m[1] !== undefined) sec = Number(m[1]) * 60 + Number(m[3]);
  else sec = Number(m[3]);
  return Number.isFinite(sec) && sec >= 0 ? sec : null;
}

/**
 * 判斷影片待處理項目是否符合瀏覽器本地 WebM 零上傳壓縮資格（純函式，與 computeLocalVideoEncodePlan 口徑完全一致）：
 * - 支援長片（> 60s）剪輯出 ≤ 60 秒片段，或透過加速（最高 2.0×）將輸出片長縮至 ≤ 60.5 秒
 * - 慢動作（0.5×）若導致輸出片長 > 60.5 秒則自動退回伺服器處理，避免執行時才失敗
 * - 尚未探測片長前允許勾選（若已明確填寫起迄區間則即時驗證）
 */
export function canOfferLocalWebmClip(item, hasVideoRecorder = true) {
  if (!hasVideoRecorder || !item || item.category !== "video") return false;
  const effTarget = String(item.action === "compress" ? item.normExt : item.target || "").toLowerCase();
  if (effTarget !== "webm") return false;
  const rawSpeed = Number(item.videoSpeed);
  const speed = Number.isFinite(rawSpeed) && rawSpeed > 0 ? Math.max(0.5, Math.min(2.0, rawSpeed)) : 1.0;
  const parsedStart = parseClientTimecodeSec(item.trimStart);
  const parsedEnd = parseClientTimecodeSec(item.trimEnd);
  const probedDur = Number(item.mediaMeta?.duration || 0);
  if (!Number.isFinite(probedDur) || probedDur <= 0) {
    if (parsedEnd !== null && parsedEnd > (parsedStart || 0) + 0.1) {
      return (parsedEnd - (parsedStart || 0)) / speed <= 60.5;
    }
    return true;
  }
  const startSec = Math.max(0, Math.min(Math.max(0, probedDur - 0.1), parsedStart || 0));
  const endSec = parsedEnd !== null && parsedEnd > startSec + 0.1 ? Math.min(probedDur, parsedEnd) : probedDur;
  const clipDur = Math.max(0.1, endSec - startSec);
  return clipDur / speed <= 60.5;
}

export function computeVideoGifSchedule(duration, options = {}) {
  const dur = Math.max(0.2, Number(duration) || 0);
  const speed = Math.max(0.5, Math.min(2.0, Number(options.speed) || 1));
  const startRaw = options.startSec != null ? Number(options.startSec) : 0;
  const start = Math.max(0, Math.min(Math.max(0, dur - 0.1), Number.isFinite(startRaw) ? startRaw : 0));
  const endRaw = options.endSec != null && Number(options.endSec) > 0 ? Number(options.endSec) : dur;
  const end = Math.max(start + 0.1, Math.min(dur, Number.isFinite(endRaw) ? endRaw : dur));
  const span = Math.max(0.1, end - start);
  const outSpan = span / speed;
  const reqFps = Math.max(5, Math.min(15, Math.round(Number(options.fps) || 10)));
  const maxFrames = Math.max(4, Math.min(120, Math.round(Number(options.maxFrames) || 96)));
  const count = Math.max(4, Math.min(maxFrames, Math.round(outSpan * reqFps)));
  const effFps = count / outSpan;
  const delayMs = Math.max(40, Math.min(1000, Math.round(1000 / effFps)));
  const timestamps = [];
  for (let i = 0; i < count; i++) {
    const t = start + (span * i) / Math.max(1, count);
    timestamps.push(Number(Math.min(end - 0.02, Math.max(start, t)).toFixed(3)));
  }
  return { start, end, span, outSpan, fps: Number(effFps.toFixed(2)), delayMs, timestamps };
}

/** 瀏覽器零上傳短片轉動態 GIF（≤ 12 秒，搭配純 JS LZW 編碼器，0% VPS CPU）。 */
export async function createVideoGifLocally(file, options = {}) {
  const encodeFn = options.encodeFramesToGifBlob;
  if (typeof encodeFn !== "function") throw new Error("缺少本地 GIF 編碼器。");
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  let canvas = null;
  let stageCanvas = null;

  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("影片載入逾時")), 12000);
      video.onloadedmetadata = () => {
        clearTimeout(timer);
        resolve();
      };
      video.onerror = () => {
        clearTimeout(timer);
        reject(new Error("瀏覽器不支援此影片編碼"));
      };
      video.src = url;
    });

    const vw = video.videoWidth || 0;
    const vh = video.videoHeight || 0;
    const dur = Number(video.duration) || 0;
    if (vw < 16 || vh < 16 || !Number.isFinite(dur) || dur <= 0) {
      throw new Error("無法讀取影片影像軌");
    }

    const sched = computeVideoGifSchedule(dur, {
      startSec: options.startSec,
      endSec: options.endSec,
      speed: options.speed,
      fps: options.fps || 10,
      maxFrames: options.maxFrames || 90,
    });
    if (sched.span > 12.5) {
      throw new Error("片段超過本地極速轉 GIF 上限（12 秒），改交伺服器處理");
    }

    const maxW = Math.max(180, Math.min(540, Number(options.maxWidth) || 400));
    const maxH = Math.min(720, Math.round(maxW * 1.5));
    const plan = computeVideoSpatialPlan(vw, vh, {
      rotateDeg: options.rotateDeg,
      flip: options.flip,
      aspect: options.aspect,
      maxWidth: maxW,
      maxHeight: maxH,
    });

    canvas = document.createElement("canvas");
    canvas.width = plan.outWidth;
    canvas.height = plan.outHeight;
    if (plan.needsStage) {
      stageCanvas = document.createElement("canvas");
      stageCanvas.width = plan.stageW;
      stageCanvas.height = plan.stageH;
    }
    const ctx = canvas.getContext("2d", { willReadFrequently: true });

    const frames = [];
    for (let fi = 0; fi < sched.timestamps.length; fi++) {
      const ts = sched.timestamps[fi];
      await _seekVideoSafe(video, ts);
      _drawVideoFrameWithPlan(ctx, video, plan, 0, 0, plan.outWidth, plan.outHeight, stageCanvas);
      const rgba = new Uint8ClampedArray(ctx.getImageData(0, 0, plan.outWidth, plan.outHeight).data);
      frames.push({ rgba, delayMs: sched.delayMs });
      if (fi % 2 === 0 || fi === sched.timestamps.length - 1) {
        options.onProgress?.(
          Math.min(86, Math.max(8, Math.round(((fi + 1) / sched.timestamps.length) * 85))),
          `正在擷取動態幀 ${fi + 1} / ${sched.timestamps.length}…`
        );
      }
    }

    options.onProgress?.(92, "正在以純 JS LZW 編碼動態 GIF…");
    await _yieldUiTick();
    const blob = encodeFn(frames, {
      width: plan.outWidth,
      height: plan.outHeight,
      delayMs: sched.delayMs,
      loop: 0,
      dither: true,
    });
    recordLocalSavings(file.size);
    return {
      blob,
      width: plan.outWidth,
      height: plan.outHeight,
      frameCount: frames.length,
      fps: sched.fps,
      duration: sched.outSpan,
    };
  } finally {
    releaseCanvas(stageCanvas);
    releaseCanvas(canvas);
    video.removeAttribute("src");
    video.load?.();
    URL.revokeObjectURL(url);
  }
}

// === 純瀏覽器端對端 AES-256-GCM 檔案加密保險箱（LBXV1 格式，PBKDF2-SHA256 200,000 次迭代 + Header AAD） ===
export const VAULT_MAGIC_BYTES = new Uint8Array([0x4c, 0x42, 0x58, 0x56, 0x31]); // "LBXV1"
export const VAULT_HEADER_LEN = 34; // 5B magic + 1B flags + 16B salt + 12B iv
export const VAULT_PBKDF2_ITERATIONS = 200_000;

function _utf8Encode(str) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(str);
  const enc = unescape(encodeURIComponent(str));
  const out = new Uint8Array(enc.length);
  for (let i = 0; i < enc.length; i++) out[i] = enc.charCodeAt(i);
  return out;
}

function _utf8Decode(u8) {
  if (typeof TextDecoder !== "undefined") return new TextDecoder("utf-8").decode(u8);
  let bin = "";
  for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]);
  return decodeURIComponent(escape(bin));
}

export function packVaultPayload(fileName, mimeType, fileBytes) {
  const bytes = fileBytes instanceof Uint8Array ? fileBytes : new Uint8Array(fileBytes);
  const metaJson = JSON.stringify({
    name: String(fileName || "file").slice(0, 240),
    type: String(mimeType || "application/octet-stream").slice(0, 120),
  });
  const metaBytes = _utf8Encode(metaJson);
  const out = new Uint8Array(4 + metaBytes.length + bytes.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, metaBytes.length, false);
  out.set(metaBytes, 4);
  out.set(bytes, 4 + metaBytes.length);
  return out;
}

function _sanitizeVaultFilename(rawName) {
  const cleaned = String(rawName || "")
    .replace(/\\/g, "/")
    .replace(/[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "");
  const parts = cleaned.split("/").filter((p) => p && p !== "." && p !== "..");
  let base = (parts[parts.length - 1] || "")
    .replace(/[:*?"<>|]/g, "_")
    .trim()
    .replace(/[. ]+$/g, "");
  if (!base || /^\.+$/.test(base)) return "decrypted_file";
  return base.slice(0, 180);
}

function _sanitizeVaultMime(rawMime) {
  const clean = String(rawMime || "").split(";")[0].trim().toLowerCase();
  if (
    !clean ||
    !/^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(clean) ||
    clean === "text/html" ||
    clean === "application/xhtml+xml" ||
    clean === "image/svg+xml" ||
    clean.includes("javascript") ||
    clean.includes("ecmascript")
  ) {
    return "application/octet-stream";
  }
  return clean;
}

export function unpackVaultPayload(payloadBytes) {
  const u8 = payloadBytes instanceof Uint8Array ? payloadBytes : new Uint8Array(payloadBytes);
  if (u8.length < 6) throw new Error("解密後的檔案結構損毀或長度異常。");
  const view = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  const metaLen = view.getUint32(0, false);
  if (metaLen < 2 || metaLen > 4096 || 4 + metaLen > u8.length) {
    throw new Error("解密後的中繼資料長度異常，檔案可能已損毀。");
  }
  let meta;
  try {
    meta = JSON.parse(_utf8Decode(u8.subarray(4, 4 + metaLen)));
  } catch {
    throw new Error("解密後的中繼資料格式損毀，無法還原檔案資訊。");
  }
  return {
    filename: _sanitizeVaultFilename(meta?.name),
    mimeType: _sanitizeVaultMime(meta?.type),
    bytes: u8.subarray(4 + metaLen),
  };
}

export function packVaultEnvelope(salt, iv, ciphertextBytes, flags = 1) {
  const s = salt instanceof Uint8Array ? salt : new Uint8Array(salt);
  const v = iv instanceof Uint8Array ? iv : new Uint8Array(iv);
  const ct = ciphertextBytes instanceof Uint8Array ? ciphertextBytes : new Uint8Array(ciphertextBytes);
  if (s.length !== 16) throw new Error("Salt 長度須為 16 bytes。");
  if (v.length !== 12) throw new Error("IV 長度須為 12 bytes。");
  const out = new Uint8Array(VAULT_HEADER_LEN + ct.length);
  out.set(VAULT_MAGIC_BYTES, 0);
  out[5] = flags & 0xff;
  out.set(s, 6);
  out.set(v, 22);
  out.set(ct, VAULT_HEADER_LEN);
  return out;
}

export function unpackVaultEnvelope(envelopeBytes) {
  const u8 = envelopeBytes instanceof Uint8Array ? envelopeBytes : new Uint8Array(envelopeBytes);
  if (u8.length < VAULT_HEADER_LEN + 16) {
    throw new Error("此檔案不是有效的輕匣加密檔（.lbxenc），長度過短。");
  }
  for (let i = 0; i < VAULT_MAGIC_BYTES.length; i++) {
    if (u8[i] !== VAULT_MAGIC_BYTES[i]) {
      throw new Error("此檔案不是有效的輕匣加密檔（缺少 LBXV1 標頭）。");
    }
  }
  const flags = u8[5];
  if (flags !== 1) {
    throw new Error(`不支援的加密封裝版本（flags=${flags}）。`);
  }
  return {
    header: u8.subarray(0, VAULT_HEADER_LEN),
    flags,
    salt: u8.subarray(6, 22),
    iv: u8.subarray(22, 34),
    ciphertext: u8.subarray(VAULT_HEADER_LEN),
  };
}

async function _deriveVaultAesKey(password, salt, usage) {
  if (!globalThis.crypto?.subtle) {
    throw new Error("目前連線環境不支援 Web Crypto API（請使用 HTTPS 或 localhost 開啟）。");
  }
  const baseKey = await crypto.subtle.importKey(
    "raw",
    _utf8Encode(password),
    "PBKDF2",
    false,
    ["deriveKey"]
  );
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: VAULT_PBKDF2_ITERATIONS, hash: "SHA-256" },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    [usage]
  );
}

export async function encryptFileVaultLocally(file, password) {
  const pw = String(password || "");
  if (pw.length < 4) throw new Error("加密密碼請至少輸入 4 個字元。");
  if (file.size > 150 * 1024 * 1024) throw new Error("單檔上限 150 MB，以避免超出瀏覽器記憶體上限。");
  const rawBytes = new Uint8Array(await file.arrayBuffer());
  const payload = packVaultPayload(file.name, file.type, rawBytes);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const header = new Uint8Array(VAULT_HEADER_LEN);
  header.set(VAULT_MAGIC_BYTES, 0);
  header[5] = 1;
  header.set(salt, 6);
  header.set(iv, 22);
  const key = await _deriveVaultAesKey(pw, salt, "encrypt");
  const cipherBuf = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: header },
    key,
    payload
  );
  const envelope = packVaultEnvelope(salt, iv, new Uint8Array(cipherBuf), 1);
  recordLocalSavings(file.size);
  return {
    blob: new Blob([envelope], { type: "application/octet-stream" }),
    filename: `${file.name}.lbxenc`,
    size: envelope.length,
  };
}

export async function decryptFileVaultLocally(file, password) {
  const pw = String(password || "");
  if (!pw) throw new Error("請輸入解密密碼。");
  if (file.size > 160 * 1024 * 1024) throw new Error("檔案超過瀏覽器安全解密上限（160 MB）。");
  const rawBytes = new Uint8Array(await file.arrayBuffer());
  const env = unpackVaultEnvelope(rawBytes);
  const key = await _deriveVaultAesKey(pw, env.salt, "decrypt");
  let plainBuf;
  try {
    plainBuf = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: env.iv, additionalData: env.header },
      key,
      env.ciphertext
    );
  } catch {
    throw new Error("解密失敗：密碼不正確，或加密檔案曾遭竄改／損毀。");
  }
  const unpacked = unpackVaultPayload(new Uint8Array(plainBuf));
  recordLocalSavings(file.size);
  return {
    blob: new Blob([unpacked.bytes], { type: unpacked.mimeType }),
    filename: unpacked.filename,
    mimeType: unpacked.mimeType,
    size: unpacked.bytes.length,
  };
}

// === 純 JS 社群多尺寸置中覆蓋裁切幾何計算（Social Kit，0% VPS CPU、零 DOM 可測試） ===
export const SOCIAL_KIT_PRESETS = [
  { id: "yt-16x9", label: "YouTube / 橫幅 16:9", width: 1280, height: 720, suffix: "1280x720_16x9" },
  { id: "ig-1x1", label: "IG / 貼文方圖 1:1", width: 1080, height: 1080, suffix: "1080x1080_1x1" },
  { id: "ig-4x5", label: "IG 直式貼文 4:5", width: 1080, height: 1350, suffix: "1080x1350_4x5" },
  { id: "reels-9x16", label: "Reels / Shorts 9:16", width: 1080, height: 1920, suffix: "1080x1920_9x16" },
  { id: "og-cover", label: "OG / LINE / FB 分享圖", width: 1200, height: 630, suffix: "1200x630_og" },
  { id: "avatar-512", label: "頭像方圖 512×512", width: 512, height: 512, suffix: "512x512_avatar" },
];

export function computeCoverCropRect(srcW, srcH, dstW, dstH) {
  const sw = Math.max(1, Number(srcW) || 1);
  const sh = Math.max(1, Number(srcH) || 1);
  const dw = Math.max(1, Number(dstW) || 1);
  const dh = Math.max(1, Number(dstH) || 1);
  const srcRatio = sw / sh;
  const dstRatio = dw / dh;
  let cropW = sw;
  let cropH = sh;
  if (srcRatio > dstRatio) {
    cropW = Math.max(1, Math.round(sh * dstRatio));
  } else {
    cropH = Math.max(1, Math.round(sw / dstRatio));
  }
  const sx = Math.max(0, Math.floor((sw - cropW) / 2));
  const sy = Math.max(0, Math.floor((sh - cropH) / 2));
  return { sx, sy, sw: Math.min(cropW, sw - sx), sh: Math.min(cropH, sh - sy), dw: Math.round(dw), dh: Math.round(dh) };
}

/** 無裁切等比置中補邊相框幾何計算（0% VPS，支援留白比例與拍立得底部簽名區）。 */
export function computeLetterboxLayout(srcW, srcH, dstW, dstH, padRatio = 0.06, polaroidExtraBottom = 0) {
  const sw = Math.max(1, Number(srcW) || 1);
  const sh = Math.max(1, Number(srcH) || 1);
  const cw = Math.max(64, Math.round(Number(dstW) || 1080));
  const ch = Math.max(64, Math.round(Number(dstH) || 1080));
  const pad = Math.max(0, Math.min(0.25, Number(padRatio) || 0));
  const padX = Math.round(cw * pad);
  const padTop = Math.round(ch * pad);
  const extraBot = Math.max(0, Math.min(Math.round(ch * 0.25), Math.round(Number(polaroidExtraBottom) || 0)));
  const padBot = padTop + extraBot;
  const availW = Math.max(16, cw - padX * 2);
  const availH = Math.max(16, ch - padTop - padBot);
  const scale = Math.min(availW / sw, availH / sh);
  const dw = Math.max(1, Math.round(sw * scale));
  const dh = Math.max(1, Math.round(sh * scale));
  const dx = Math.round((cw - dw) / 2);
  const dy = Math.round(padTop + (availH - dh) / 2);
  return { dx, dy, dw, dh, canvasW: cw, canvasH: ch, captionY: dy + dh + Math.round((ch - (dy + dh)) / 2) };
}

/** 前後對比圖（Before / After）雙格拼圖幾何運算（支援左右並排與上下對比，0% VPS）。 */
export function computeAbCompareLayout(outW, outH, mode = "side", gap = 6) {
  const cw = Math.max(120, Math.round(Number(outW) || 1440));
  const ch = Math.max(120, Math.round(Number(outH) || 900));
  const g = Math.max(0, Math.min(32, Math.round(Number(gap) || 0)));
  if (mode === "stack") {
    const h1 = Math.floor((ch - g) / 2);
    const h2 = ch - g - h1;
    return {
      canvasW: cw,
      canvasH: ch,
      a: { x: 0, y: 0, w: cw, h: h1 },
      b: { x: 0, y: h1 + g, w: cw, h: h2 },
      divider: { x: 0, y: h1, w: cw, h: g },
    };
  }
  const w1 = Math.floor((cw - g) / 2);
  const w2 = cw - g - w1;
  return {
    canvasW: cw,
    canvasH: ch,
    a: { x: 0, y: 0, w: w1, h: ch },
    b: { x: w1 + g, y: 0, w: w2, h: ch },
    divider: { x: w1, y: 0, w: g, h: ch },
  };
}

/**
 * 工具 43：電子私章／圓形核准章／橫式日期章純幾何排版計算器（零 DOM，0% VPS CPU）。
 * 傳統方形私章遵循中文右起直排習慣（如「王小明印」：右行 王/小、左行 明/印）。
 */
export function computeSealLayout(rawText, style = "square", dateText = "") {
  const clean = String(rawText || "").replace(/\s+/g, "").slice(0, 12);
  if (!clean) throw new Error("請輸入印章文字（1–12 字）。");
  const chars = Array.from(clean);
  const kind = ["square", "round", "rect"].includes(style) ? style : "square";
  const dateStr = String(dateText || "").trim().slice(0, 18);

  if (kind === "square") {
    const size = 360;
    let grid = chars.slice(0, 4);
    if (grid.length === 3) grid = [...grid, "印"];
    const cells = [];
    if (grid.length === 1) {
      cells.push({ ch: grid[0], cx: size / 2, cy: size / 2, fontSize: 190 });
    } else if (grid.length === 2) {
      cells.push({ ch: grid[0], cx: size / 2, cy: 118, fontSize: 122 });
      cells.push({ ch: grid[1], cx: size / 2, cy: 244, fontSize: 122 });
    } else {
      // 標準 2×2 右起直排：[0]右上、[1]右下、[2]左上、[3]左下
      cells.push({ ch: grid[0], cx: 242, cy: 118, fontSize: 112 });
      cells.push({ ch: grid[1], cx: 242, cy: 242, fontSize: 112 });
      cells.push({ ch: grid[2], cx: 118, cy: 118, fontSize: 112 });
      cells.push({ ch: grid[3], cx: 118, cy: 242, fontSize: 112 });
    }
    return { style: kind, width: size, height: size, cells, text: grid.join(""), dateText: "" };
  }

  if (kind === "round") {
    const size = 360;
    return {
      style: kind,
      width: size,
      height: size,
      radius: 158,
      text: chars.slice(0, 10).join(""),
      dateText: dateStr,
      cells: [],
    };
  }

  return {
    style: "rect",
    width: 440,
    height: dateStr ? 210 : 156,
    text: chars.slice(0, 12).join(""),
    dateText: dateStr,
    cells: [],
  };
}
