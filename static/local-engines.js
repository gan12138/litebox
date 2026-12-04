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
    const sctx = sq.getContext("2d");
    sctx.imageSmoothingEnabled = true;
    sctx.imageSmoothingQuality = "high";

    const scale = Math.min(side / srcCanvas.width, side / srcCanvas.height);
    const dw = Math.max(1, Math.round(srcCanvas.width * scale));
    const dh = Math.max(1, Math.round(srcCanvas.height * scale));
    const dx = Math.floor((side - dw) / 2);
    const dy = Math.floor((side - dh) / 2);
    sctx.drawImage(srcCanvas, dx, dy, dw, dh);

    const pngBlob = await new Promise((resolve) => sq.toBlob(resolve, "image/png"));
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
      if (!canvas && entry.file) {
        const bmp = await decodeImageBitmapSafe(entry.file);
        try {
          let w = bmp.width;
          let h = bmp.height;
          if (maxDim > 0 && Math.max(w, h) > maxDim) {
            const sc = maxDim / Math.max(w, h);
            w = Math.max(1, Math.round(w * sc));
            h = Math.max(1, Math.round(h * sc));
          }
          canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.fillStyle = "#FFFFFF";
          ctx.fillRect(0, 0, w, h);
          ctx.drawImage(bmp, 0, 0, w, h);
        } finally {
          bmp.close();
        }
      }
      if (!canvas) continue;
      pxW = canvas.width;
      pxH = canvas.height;
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", jpegQuality));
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

/** 渲染來源圖片至 Canvas（支援等比縮放、旋轉 90/180/270、水平/垂直翻轉、浮水印）。 */
export async function renderImageToCanvas(file, options = {}) {
  const bitmap = await decodeImageBitmapSafe(file);
  try {
    const rotate = ((Number(options.rotateDeg) || 0) % 360 + 360) % 360;
    const swapWH = rotate === 90 || rotate === 270;
    let w = swapWH ? bitmap.height : bitmap.width;
    let h = swapWH ? bitmap.width : bitmap.height;

    const maxDim = Number(options.maxDim) || 0;
    if (maxDim > 0 && Math.max(w, h) > maxDim) {
      const scale = maxDim / Math.max(w, h);
      w = Math.max(1, Math.round(w * scale));
      h = Math.max(1, Math.round(h * scale));
    }

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";

    if (options.fillWhite) {
      ctx.fillStyle = "#FFFFFF";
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
      drawWatermarkOnCanvas(ctx, w, h, options.watermarkText, options.watermarkOpts);
    }

    return { canvas, width: w, height: h, origWidth: bitmap.width, origHeight: bitmap.height };
  } finally {
    bitmap.close();
  }
}

/**
 * 瀏覽器本地照片全能轉換與壓縮（支援輸出 JPG / WebP / AVIF / PNG / BMP / ICO / PDF）。
 * 回傳 null 表示此格式需交由 VPS 後端處理（例如 Apple HEIC 或需要保留原始 EXIF 時）。
 */
export async function processImageLocally(item, caps) {
  const targetExt = item.action === "compress" ? item.normExt : item.target;
  const quality = QUALITY_MAP[item.preset] ?? 0.75;
  const needsWhite = targetExt === "jpg" || targetExt === "bmp" || targetExt === "pdf";

  const rendered = await renderImageToCanvas(item.file, {
    maxDim: item.maxDim || 0,
    rotateDeg: item.rotateDeg || 0,
    fillWhite: needsWhite,
    watermarkText: item.watermarkText || "",
  });

  const { canvas, width: w, height: h } = rendered;
  let blob = null;
  let engineLabel = "瀏覽器 Canvas（本地零上傳）";
  const notes = [];

  if (targetExt === "jpg") {
    blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (!blob || blob.type !== "image/jpeg") return null;
  } else if (targetExt === "webp") {
    if (!caps?.canvasWebp) return null;
    blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", quality));
    if (!blob || blob.type !== "image/webp") return null;
  } else if (targetExt === "avif") {
    if (!caps?.canvasAvif) return null;
    blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/avif", quality));
    if (!blob || blob.type !== "image/avif") return null;
    engineLabel = "瀏覽器原生 AVIF（本地零上傳）";
  } else if (targetExt === "png") {
    blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob || blob.type !== "image/png") return null;
    // 若使用者要求壓縮同格式 PNG 且瀏覽器輸出反大於原檔，退回伺服器由 Pillow 調色盤量化壓縮
    if (item.action === "compress" && item.normExt === "png" && !item.rotateDeg && !item.watermarkText && blob.size >= item.file.size) {
      return null;
    }
  } else if (targetExt === "bmp") {
    blob = encodeCanvasToBmp(canvas);
    engineLabel = "瀏覽器 BMP 編碼器（本地零上傳）";
  } else if (targetExt === "ico") {
    blob = await encodeCanvasToIco(canvas);
    engineLabel = "瀏覽器多尺寸 ICO 編碼器（本地零上傳）";
    notes.push("已產生多尺寸透明正方形 ICO");
  } else if (targetExt === "pdf") {
    blob = await buildImagesPdfBlob([{ canvas }], { pageMode: "a4", quality });
    engineLabel = "瀏覽器 PDF 產生器（本地零上傳）";
    notes.push("已封裝為標準 A4 PDF");
  } else {
    return null;
  }

  // 若為單純壓縮且無旋轉／縮放／浮水印，結果反而大於原檔則直接保留原檔
  if (
    item.action === "compress" &&
    targetExt === item.normExt &&
    !item.maxDim &&
    !item.rotateDeg &&
    !item.watermarkText &&
    blob.size >= item.file.size
  ) {
    blob = item.file;
    notes.push("原圖已相當精簡，保留最小版本");
  }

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

export async function processAudioToWavLocally(file, options = {}) {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!AudioCtx || !OfflineCtx) throw new Error("此瀏覽器不支援 Web Audio API");

  const arrayBuf = await file.arrayBuffer();
  const decodeCtx = new AudioCtx();
  let decoded;
  try {
    decoded = await decodeCtx.decodeAudioData(arrayBuf.slice(0));
  } finally {
    decodeCtx.close().catch(() => {});
  }

  const totalDur = decoded.duration;
  const startSec = Math.max(0, Math.min(totalDur, Number(options.trimStart) || 0));
  const rawEnd = options.trimEnd != null && options.trimEnd !== "" ? Number(options.trimEnd) : totalDur;
  const endSec = Math.max(startSec + 0.05, Math.min(totalDur, Number.isFinite(rawEnd) ? rawEnd : totalDur));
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
  const rendered = await offline.startRendering();
  const blob = encodeAudioBufferToWav(rendered);

  return {
    blob,
    duration: clipDur,
    origDuration: totalDur,
    sampleRate: targetRate,
    channels: targetChannels,
    decodedBuffer: decoded,
  };
}

/** 主工作台語音轉 WAV 本地分流（零 VPS 負擔）。 */
export async function processAudioJobLocally(item) {
  const preset = AUDIO_PRESET_LOCAL[item.preset] || AUDIO_PRESET_LOCAL.balanced;
  const res = await processAudioToWavLocally(item.file, {
    sampleRate: preset.sampleRate,
    mono: preset.mono,
  });

  const stem = item.name.replace(/\.[^.]+$/, "");
  const suffix = item.action === "compress" && item.normExt === "wav" ? "_compressed" : "";
  const outName = `${stem}${suffix}.wav`;
  const blobUrl = URL.createObjectURL(res.blob);
  const deltaPct = item.file.size > 0 ? Number((((res.blob.size - item.file.size) / item.file.size) * 100).toFixed(1)) : 0;

  recordLocalSavings(item.file.size);

  return {
    id: `local_${Date.now()}_${Math.random().toString(16).slice(2, 7)}`,
    isLocal: true,
    status: "done",
    category: "audio",
    action: item.action,
    original_filename: item.name,
    source_ext: item.normExt,
    target_ext: "wav",
    original_size: item.file.size,
    output_filename: outName,
    output_size: res.blob.size,
    delta_pct: deltaPct,
    engine_used: "瀏覽器 Web Audio（本地零上傳）",
    note: `${preset.label} · 片長 ${res.duration.toFixed(1)}s · 零上傳不扣額度`,
    created_at: Date.now() / 1000,
    blobUrl,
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
      try {
        const w = video.videoWidth;
        const h = video.videoHeight;
        if (!w || !h) throw new Error("無法取得有效影片畫面尺寸。");
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(video, 0, 0, w, h);
        const mime = format === "png" ? "image/png" : format === "webp" ? "image/webp" : "image/jpeg";
        canvas.toBlob(
          (blob) => {
            cleanup();
            if (!blob) reject(new Error("擷取畫面失敗。"));
            else resolve({ blob, width: w, height: h, duration: video.duration, timestamp: video.currentTime });
          },
          mime,
          quality
        );
      } catch (err) {
        cleanup();
        reject(err);
      }
    };

    video.src = url;
  });
}

// === 選配：瀏覽器本地短片壓縮為 WebM（Canvas + MediaRecorder，零 VPS 算力） ===
export async function compressVideoLocallyWebm(file, options = {}, onProgress = null) {
  const caps = await detectClientCapabilities();
  if (!caps.videoRecorderMime) {
    throw new Error("此瀏覽器不支援本地影片錄製壓縮，將改交伺服器處理。");
  }

  const maxHeight = Number(options.maxHeight) || 480;
  const videoBps = Number(options.videoBitsPerSecond) || 700_000;
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";

  const cleanup = () => {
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

    const dur = video.duration || 0;
    if (!dur || dur > 60) {
      throw new Error("瀏覽器本地壓縮建議用於 60 秒內短片，較長影片請使用 VPS 單工極速引擎。");
    }

    let w = video.videoWidth;
    let h = video.videoHeight;
    if (maxHeight > 0 && h > maxHeight) {
      const sc = maxHeight / h;
      w = Math.max(2, Math.round((w * sc) / 2) * 2);
      h = Math.max(2, Math.round((h * sc) / 2) * 2);
    }

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");

    const stream = canvas.captureStream(24);
    const recorder = new MediaRecorder(stream, {
      mimeType: caps.videoRecorderMime,
      videoBitsPerSecond: videoBps,
    });
    const parts = [];
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) parts.push(ev.data);
    };

    const donePromise = new Promise((resolve) => {
      recorder.onstop = () => resolve(new Blob(parts, { type: caps.videoRecorderMime }));
    });

    recorder.start(250);
    await video.play();

    const drawLoop = () => {
      if (video.paused || video.ended) return;
      ctx.drawImage(video, 0, 0, w, h);
      if (onProgress && dur > 0) {
        onProgress(Math.min(99, Math.round((video.currentTime / dur) * 100)));
      }
      requestAnimationFrame(drawLoop);
    };
    requestAnimationFrame(drawLoop);

    await new Promise((resolve) => {
      video.onended = resolve;
    });
    recorder.stop();
    const outBlob = await donePromise;
    recordLocalSavings(file.size);
    return { blob: outBlob, width: w, height: h, duration: dur };
  } finally {
    cleanup();
  }
}
