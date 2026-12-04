// 輕匣 LiteBox — 100% 客戶端零伺服器算力百寶箱（動態延遲載入，0% VPS CPU / RAM）
import {
  buildImagesPdfBlob,
  captureVideoFrameLocally,
  decodeImageBitmapSafe,
  drawWatermarkOnCanvas,
  processAudioToWavLocally,
  recordLocalSavings,
  renderImageToCanvas,
} from "./local-engines.js?v=1";
import { encodeQrMatrix, renderQrToCanvas, renderQrToSvg } from "./qr.js?v=1";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtBytes(bytes) {
  if (bytes == null || Number.isNaN(bytes)) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1048576).toFixed(2)} MB`;
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

// === 純 JS 輕量 JPEG EXIF / GPS 隱私掃描器（免第三方套件） ===
function inspectJpegExif(arrayBuffer) {
  const view = new DataView(arrayBuffer);
  if (view.byteLength < 12 || view.getUint16(0, false) !== 0xffd8) {
    return { isJpeg: false, hasExif: false, hasGps: false, tags: {} };
  }
  let offset = 2;
  while (offset + 4 < view.byteLength) {
    const marker = view.getUint16(offset, false);
    offset += 2;
    if (marker === 0xffda || marker === 0xffd9) break;
    const segLen = view.getUint16(offset, false);
    if (segLen < 2 || offset + segLen > view.byteLength) break;

    // APP1 EXIF segment
    if (marker === 0xffe1 && segLen > 14) {
      const exifMagic =
        view.getUint8(offset + 2) === 0x45 &&
        view.getUint8(offset + 3) === 0x78 &&
        view.getUint8(offset + 4) === 0x69 &&
        view.getUint8(offset + 5) === 0x66;
      if (exifMagic) {
        const tiffStart = offset + 8;
        const little = view.getUint16(tiffStart, false) === 0x4949;
        const firstIfdOff = view.getUint32(tiffStart + 4, little);
        const ifdPos = tiffStart + firstIfdOff;
        if (ifdPos + 2 <= view.byteLength) {
          const entries = view.getUint16(ifdPos, little);
          const tags = {};
          let hasGps = false;
          const wanted = {
            0x010f: "相機廠牌",
            0x0110: "裝置型號",
            0x0131: "編輯軟體",
            0x0132: "拍攝時間",
            0x0112: "方向標記",
          };
          for (let i = 0; i < entries; i++) {
            const ent = ifdPos + 2 + i * 12;
            if (ent + 12 > view.byteLength) break;
            const tag = view.getUint16(ent, little);
            const type = view.getUint16(ent + 2, little);
            const count = view.getUint32(ent + 4, little);
            if (tag === 0x8825) {
              hasGps = true;
              continue;
            }
            if (wanted[tag]) {
              if (type === 2 && count > 0 && count < 120) {
                const valOff = count <= 4 ? ent + 8 : tiffStart + view.getUint32(ent + 8, little);
                if (valOff + count <= view.byteLength) {
                  let str = "";
                  for (let k = 0; k < count; k++) {
                    const ch = view.getUint8(valOff + k);
                    if (ch === 0) break;
                    str += String.fromCharCode(ch);
                  }
                  if (str.trim()) tags[wanted[tag]] = str.trim();
                }
              } else if (type === 3 && count === 1) {
                tags[wanted[tag]] = String(view.getUint16(ent + 8, little));
              }
            }
          }
          return { isJpeg: true, hasExif: true, hasGps, tags };
        }
      }
    }
    offset += segLen;
  }
  return { isJpeg: true, hasExif: false, hasGps: false, tags: {} };
}

function bufToHex(buf) {
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** 掛載零算力百寶箱 UI 到指定容器（僅初始化一次）。 */
export function mountLocalToolbox(container, { showToast, onSavingsUpdate }) {
  if (container.dataset.mounted === "1") return;
  container.dataset.mounted = "1";

  container.innerHTML = `
    <div class="toolbox-head">
      <div>
        <h3>本地零算力百寶箱</h3>
        <p class="auth-sub">以下 6 項工具 100% 於你的瀏覽器本機執行，檔案絕不離開裝置，消耗 0% VPS 算力且不扣每日次數。</p>
      </div>
      <span class="badge badge-local">0% VPS CPU · 完全離線</span>
    </div>

    <div class="tb-subtabs" role="tablist" aria-label="本地工具切換">
      <button type="button" class="tb-tab active" data-tb="img-bundle">多圖合 PDF / 長圖</button>
      <button type="button" class="tb-tab" data-tb="watermark">證件防盜浮水印</button>
      <button type="button" class="tb-tab" data-tb="audio-trim">音訊波形剪輯</button>
      <button type="button" class="tb-tab" data-tb="video-frame">影片封面截圖</button>
      <button type="button" class="tb-tab" data-tb="hash-exif">雜湊與 EXIF 隱私</button>
      <button type="button" class="tb-tab" data-tb="qr-dev">QR Code 與編碼</button>
    </div>

    <!-- 1. 多圖合併轉 PDF / 垂直長圖拼接 -->
    <div class="tb-pane" data-tb-pane="img-bundle">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇多張圖片（JPG / PNG / WebP）
          <input type="file" id="tb-bundle-input" accept="image/jpeg,image/png,image/webp,image/bmp" multiple hidden />
        </label>
        <select id="tb-bundle-mode" class="select-input select-sm">
          <option value="pdf-a4">合併為標準 A4 PDF（自動橫直向）</option>
          <option value="pdf-fit">合併為原圖比例 PDF</option>
          <option value="stitch-jpg">垂直拼接長圖 (.JPG)</option>
          <option value="stitch-png">垂直拼接無損長圖 (.PNG)</option>
        </select>
        <button type="button" id="tb-bundle-run" class="btn btn-primary btn-sm" disabled>立即於本地合成下載</button>
        <button type="button" id="tb-bundle-clear" class="btn btn-ghost btn-sm">清空</button>
      </div>
      <div id="tb-bundle-list" class="tb-mini-list empty-state">尚未選取圖片，可一次選多張並調整先後順序。</div>
    </div>

    <!-- 2. 圖片證件防盜浮水印即時預覽 -->
    <div class="tb-pane hidden" data-tb-pane="watermark">
      <div class="form-grid">
        <div class="form-field full">
          <label class="btn btn-subtle btn-sm" style="cursor:pointer; width:fit-content;">
            選擇要加浮水印的圖片（證件／合約／作品）
            <input type="file" id="tb-wm-input" accept="image/*" hidden />
          </label>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-text">浮水印文字</label>
          <input id="tb-wm-text" type="text" class="text-input" value="僅供核驗身分使用・他用無效" maxlength="60" />
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-style">排版與旋轉</label>
          <div style="display:flex; gap:6px;">
            <select id="tb-wm-tiled" class="select-input select-sm" style="flex:1;">
              <option value="1">全圖斜向平鋪防盜</option>
              <option value="0">右下角單處浮水印</option>
            </select>
            <select id="tb-wm-rot" class="select-input select-sm">
              <option value="0">0°</option>
              <option value="90">轉 90°</option>
              <option value="180">轉 180°</option>
              <option value="270">轉 270°</option>
            </select>
          </div>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-opacity">透明度：<span id="tb-wm-op-val" class="mono">24%</span></label>
          <input id="tb-wm-opacity" type="range" min="8" max="70" value="24" />
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-color">浮水印顏色與輸出格式</label>
          <div style="display:flex; gap:8px; align-items:center;">
            <input id="tb-wm-color" type="color" value="#0f172a" style="width:42px; height:32px; border:1px solid var(--border-crisp); border-radius:6px; cursor:pointer;" />
            <select id="tb-wm-fmt" class="select-input select-sm" style="flex:1;">
              <option value="jpg">下載 .JPG（省空間）</option>
              <option value="webp">下載 .WebP</option>
              <option value="png">下載 .PNG（無損）</option>
            </select>
            <button type="button" id="tb-wm-download" class="btn btn-primary btn-sm" disabled>下載浮水印圖</button>
          </div>
        </div>
      </div>
      <div id="tb-wm-preview-wrap" class="tb-preview-box hidden">
        <canvas id="tb-wm-canvas" class="tb-preview-canvas"></canvas>
      </div>
    </div>

    <!-- 3. 本地音訊波形剪輯與 WAV 匯出 -->
    <div class="tb-pane hidden" data-tb-pane="audio-trim">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          選擇音檔（MP3 / M4A / WAV / OGG / FLAC）
          <input type="file" id="tb-aud-input" accept="audio/*" hidden />
        </label>
        <span id="tb-aud-meta" class="mono" style="font-size:12px; color:var(--ink-muted);">尚未載入音檔</span>
      </div>
      <div id="tb-aud-workspace" class="hidden" style="margin-top:10px;">
        <canvas id="tb-aud-wave" width="760" height="96" class="tb-wave-canvas"></canvas>
        <div class="form-grid" style="margin-top:10px;">
          <div class="form-field">
            <label class="field-label" for="tb-aud-start">開始秒數 (s)</label>
            <input id="tb-aud-start" type="number" min="0" step="0.1" value="0" class="text-input mono" />
          </div>
          <div class="form-field">
            <label class="field-label" for="tb-aud-end">結束秒數 (s)</label>
            <input id="tb-aud-end" type="number" min="0.1" step="0.1" value="10" class="text-input mono" />
          </div>
          <div class="form-field">
            <label class="field-label" for="tb-aud-rate">輸出取樣率</label>
            <select id="tb-aud-rate" class="select-input">
              <option value="44100">44.1 kHz（標準音樂）</option>
              <option value="24000" selected>24 kHz（語音清晰省空間）</option>
              <option value="16000">16 kHz（極致語音瘦身）</option>
            </select>
          </div>
          <div class="form-field" style="justify-content:flex-end;">
            <div style="display:flex; gap:12px; flex-wrap:wrap; align-items:center;">
              <label class="toggle-item"><input type="checkbox" id="tb-aud-mono" checked /><span>單聲道</span></label>
              <label class="toggle-item"><input type="checkbox" id="tb-aud-norm" /><span>音量正規化</span></label>
              <button type="button" id="tb-aud-export" class="btn btn-primary btn-sm">剪輯並下載 .WAV</button>
            </div>
          </div>
        </div>
        <audio id="tb-aud-player" controls style="width:100%; margin-top:10px; height:36px;"></audio>
      </div>
    </div>

    <!-- 4. 影片資訊探測與高畫質封面截圖 -->
    <div class="tb-pane hidden" data-tb-pane="video-frame">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          選擇影片（MP4 / MOV / WebM）
          <input type="file" id="tb-vf-input" accept="video/*" hidden />
        </label>
        <span id="tb-vf-meta" class="mono" style="font-size:12px; color:var(--ink-muted);">免上傳直接探測解析度、片長並逐幀截圖</span>
      </div>
      <div id="tb-vf-workspace" class="hidden" style="margin-top:10px;">
        <video id="tb-vf-video" controls muted playsinline class="tb-preview-video"></video>
        <div class="tb-controls-row" style="margin-top:10px;">
          <label class="field-label" for="tb-vf-time">擷取時間點（秒）：</label>
          <input id="tb-vf-time" type="number" min="0" step="0.1" value="0.5" class="text-input mono" style="width:100px;" />
          <select id="tb-vf-fmt" class="select-input select-sm">
            <option value="jpg">輸出 .JPG</option>
            <option value="png">輸出 .PNG（無損）</option>
            <option value="webp">輸出 .WebP</option>
          </select>
          <button type="button" id="tb-vf-sync" class="btn btn-ghost btn-sm">同步目前播放畫面</button>
          <button type="button" id="tb-vf-capture" class="btn btn-primary btn-sm">擷取高解析封面圖</button>
        </div>
      </div>
    </div>

    <!-- 5. 檔案雜湊校驗與 JPEG EXIF/GPS 隱私檢查器 -->
    <div class="tb-pane hidden" data-tb-pane="hash-exif">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          選擇任意檔案（計算 SHA-256 / 檢查照片 GPS 隱私）
          <input type="file" id="tb-hx-input" hidden />
        </label>
        <input id="tb-hx-expect" type="text" class="text-input mono" style="flex:1; min-width:200px;" placeholder="選填：貼上官方 SHA-256 比對是否一致" />
      </div>
      <div id="tb-hx-result" class="tb-result-card hidden"></div>
    </div>

    <!-- 6. 離線 QR Code 產生器與 JSON / Base64 -->
    <div class="tb-pane hidden" data-tb-pane="qr-dev">
      <div class="admin-grid-2">
        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">離線 QR Code 產生器（UTF-8 / 網址 / Wi-Fi）</strong>
          <div class="form-field" style="margin-top:8px;">
            <label class="field-label" for="tb-qr-text">文字或網址（或點下方快速帶入 Wi-Fi 格式）</label>
            <input id="tb-qr-text" type="text" class="text-input mono" placeholder="https://example.com 或任意文字" value="https://github.com" />
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;">
            <button type="button" id="tb-qr-wifi-tpl" class="chip-btn">帶入 Wi-Fi 範本</button>
            <button type="button" id="tb-qr-gen" class="btn btn-primary btn-sm">產生 QR Code</button>
            <button type="button" id="tb-qr-dl-png" class="btn btn-subtle btn-sm">下載 PNG</button>
            <button type="button" id="tb-qr-dl-svg" class="btn btn-ghost btn-sm">下載 SVG</button>
          </div>
          <div id="tb-qr-preview" class="tb-qr-box"></div>
        </div>

        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">JSON 格式化 / Base64 編解碼（純本地）</strong>
          <textarea id="tb-dev-input" rows="5" class="text-input mono" style="width:100%; margin-top:8px; resize:vertical;" placeholder='貼上 JSON 或純文字，例如 {"app":"LiteBox","cpu":"1C1G"}'></textarea>
          <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;">
            <button type="button" id="tb-json-pretty" class="btn btn-subtle btn-sm">美化 JSON</button>
            <button type="button" id="tb-json-min" class="btn btn-ghost btn-sm">壓縮 JSON</button>
            <button type="button" id="tb-b64-enc" class="btn btn-ghost btn-sm">Base64 編碼</button>
            <button type="button" id="tb-b64-dec" class="btn btn-ghost btn-sm">Base64 解碼</button>
            <button type="button" id="tb-dev-copy" class="btn btn-ghost btn-sm">複製結果</button>
          </div>
        </div>
      </div>
    </div>
  `;

  // 子分頁切換
  container.querySelectorAll(".tb-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tb;
      container.querySelectorAll(".tb-tab").forEach((b) => b.classList.toggle("active", b === btn));
      container.querySelectorAll(".tb-pane").forEach((p) => p.classList.toggle("hidden", p.dataset.tbPane !== target));
    });
  });

  // === 工具 1：多圖合 PDF / 垂直長圖 ===
  const bundleFiles = [];
  const bundleListEl = container.querySelector("#tb-bundle-list");
  const bundleRunBtn = container.querySelector("#tb-bundle-run");

  function renderBundleList() {
    bundleRunBtn.disabled = bundleFiles.length === 0;
    if (bundleFiles.length === 0) {
      bundleListEl.className = "tb-mini-list empty-state";
      bundleListEl.textContent = "尚未選取圖片，可一次選多張並調整先後順序。";
      return;
    }
    bundleListEl.className = "tb-mini-list";
    bundleListEl.innerHTML = bundleFiles
      .map(
        (f, i) => `
        <div class="tb-mini-row">
          <span class="mono" style="color:var(--ink-muted);">#${i + 1}</span>
          <span class="file-name">${esc(f.name)}</span>
          <span class="mono file-size">${fmtBytes(f.size)}</span>
          <div class="inline-actions" style="margin-left:auto;">
            <button type="button" class="btn btn-ghost btn-sm" data-b-up="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="btn btn-ghost btn-sm" data-b-down="${i}" ${i === bundleFiles.length - 1 ? "disabled" : ""}>↓</button>
            <button type="button" class="btn btn-ghost btn-icon" data-b-del="${i}">✕</button>
          </div>
        </div>`
      )
      .join("");
  }

  container.querySelector("#tb-bundle-input").addEventListener("change", (e) => {
    for (const f of Array.from(e.target.files || [])) bundleFiles.push(f);
    e.target.value = "";
    renderBundleList();
  });

  bundleListEl.addEventListener("click", (e) => {
    const up = e.target.closest("[data-b-up]");
    const down = e.target.closest("[data-b-down]");
    const del = e.target.closest("[data-b-del]");
    if (up) {
      const i = Number(up.dataset.bUp);
      if (i > 0) [bundleFiles[i - 1], bundleFiles[i]] = [bundleFiles[i], bundleFiles[i - 1]];
      renderBundleList();
    } else if (down) {
      const i = Number(down.dataset.bDown);
      if (i < bundleFiles.length - 1) [bundleFiles[i + 1], bundleFiles[i]] = [bundleFiles[i], bundleFiles[i + 1]];
      renderBundleList();
    } else if (del) {
      bundleFiles.splice(Number(del.dataset.bDel), 1);
      renderBundleList();
    }
  });

  container.querySelector("#tb-bundle-clear").addEventListener("click", () => {
    bundleFiles.length = 0;
    renderBundleList();
  });

  bundleRunBtn.addEventListener("click", async () => {
    if (!bundleFiles.length) return;
    bundleRunBtn.disabled = true;
    const mode = container.querySelector("#tb-bundle-mode").value;
    try {
      const totalBytes = bundleFiles.reduce((s, f) => s + f.size, 0);
      if (mode.startsWith("pdf-")) {
        const pageMode = mode === "pdf-fit" ? "fit" : "a4";
        const blob = await buildImagesPdfBlob(
          bundleFiles.map((file) => ({ file })),
          { pageMode, quality: 0.86 }
        );
        downloadBlob(blob, `LiteBox_合成_${bundleFiles.length}頁.pdf`);
        recordLocalSavings(totalBytes);
        onSavingsUpdate?.();
        showToast(`已於瀏覽器本地合成 ${bundleFiles.length} 頁 PDF（${fmtBytes(blob.size)}，零上傳）`);
      } else {
        const bmps = [];
        try {
          for (const f of bundleFiles) bmps.push(await decodeImageBitmapSafe(f));
          const maxW = Math.min(2000, Math.max(...bmps.map((b) => b.width)));
          const gap = 8;
          const dims = bmps.map((b) => {
            const sc = b.width > maxW ? maxW / b.width : 1;
            return { w: Math.round(b.width * sc), h: Math.round(b.height * sc) };
          });
          const totalH = dims.reduce((s, d, i) => s + d.h + (i > 0 ? gap : 0), 0);
          const canvas = document.createElement("canvas");
          canvas.width = maxW;
          canvas.height = totalH;
          const ctx = canvas.getContext("2d");
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, 0, maxW, totalH);
          let y = 0;
          bmps.forEach((b, i) => {
            const x = Math.floor((maxW - dims[i].w) / 2);
            ctx.drawImage(b, x, y, dims[i].w, dims[i].h);
            y += dims[i].h + gap;
          });
          const isPng = mode === "stitch-png";
          const blob = await new Promise((res) => canvas.toBlob(res, isPng ? "image/png" : "image/jpeg", 0.88));
          downloadBlob(blob, `LiteBox_拼接長圖.${isPng ? "png" : "jpg"}`);
          recordLocalSavings(totalBytes);
          onSavingsUpdate?.();
          showToast(`已於本地拼接 ${bundleFiles.length} 張長圖（${maxW}×${totalH}，零上傳）`);
        } finally {
          bmps.forEach((b) => b.close());
        }
      }
    } catch (err) {
      showToast(err.message || "本地合成失敗", true);
    } finally {
      bundleRunBtn.disabled = bundleFiles.length === 0;
    }
  });

  // === 工具 2：證件防盜浮水印即時預覽 ===
  let wmFile = null;
  const wmCanvas = container.querySelector("#tb-wm-canvas");
  const wmWrap = container.querySelector("#tb-wm-preview-wrap");
  const wmDlBtn = container.querySelector("#tb-wm-download");

  async function paintWatermarkPreview() {
    if (!wmFile) return;
    const opacity = Number(container.querySelector("#tb-wm-opacity").value) / 100;
    container.querySelector("#tb-wm-op-val").textContent = `${Math.round(opacity * 100)}%`;
    try {
      const rendered = await renderImageToCanvas(wmFile, {
        maxDim: 1600,
        rotateDeg: Number(container.querySelector("#tb-wm-rot").value) || 0,
        fillWhite: true,
        watermarkText: container.querySelector("#tb-wm-text").value,
        watermarkOpts: {
          opacity,
          color: container.querySelector("#tb-wm-color").value,
          tiled: container.querySelector("#tb-wm-tiled").value === "1",
        },
      });
      wmCanvas.width = rendered.width;
      wmCanvas.height = rendered.height;
      wmCanvas.getContext("2d").drawImage(rendered.canvas, 0, 0);
      wmWrap.classList.remove("hidden");
      wmDlBtn.disabled = false;
    } catch (err) {
      showToast(`無法預覽此圖片：${err.message}`, true);
    }
  }

  container.querySelector("#tb-wm-input").addEventListener("change", (e) => {
    wmFile = e.target.files?.[0] || null;
    e.target.value = "";
    paintWatermarkPreview();
  });
  ["#tb-wm-text", "#tb-wm-tiled", "#tb-wm-rot", "#tb-wm-opacity", "#tb-wm-color"].forEach((sel) => {
    container.querySelector(sel).addEventListener("input", paintWatermarkPreview);
    container.querySelector(sel).addEventListener("change", paintWatermarkPreview);
  });

  wmDlBtn.addEventListener("click", async () => {
    if (!wmFile) return;
    const fmt = container.querySelector("#tb-wm-fmt").value;
    const mime = fmt === "png" ? "image/png" : fmt === "webp" ? "image/webp" : "image/jpeg";
    const blob = await new Promise((res) => wmCanvas.toBlob(res, mime, 0.9));
    const stem = wmFile.name.replace(/\.[^.]+$/, "");
    downloadBlob(blob, `${stem}_watermark.${fmt}`);
    recordLocalSavings(wmFile.size);
    onSavingsUpdate?.();
    showToast("已下載防盜浮水印圖片（全程未離開本機）");
  });

  // === 工具 3：本地音訊波形剪輯 ===
  let audFile = null;
  let audPreviewUrl = null;
  container.querySelector("#tb-aud-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    audFile = f;
    container.querySelector("#tb-aud-meta").textContent = "正在解碼波形…";
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      let decoded;
      try {
        decoded = await ctx.decodeAudioData((await f.arrayBuffer()).slice(0));
      } finally {
        ctx.close().catch(() => {});
      }
      container.querySelector("#tb-aud-meta").textContent =
        `${f.name} · ${decoded.duration.toFixed(1)}s · ${decoded.sampleRate}Hz · ${decoded.numberOfChannels} 聲道`;
      container.querySelector("#tb-aud-start").value = "0";
      container.querySelector("#tb-aud-end").value = decoded.duration.toFixed(1);
      container.querySelector("#tb-aud-end").max = decoded.duration.toFixed(1);

      // 繪製輕量波形預覽
      const waveCanvas = container.querySelector("#tb-aud-wave");
      const wctx = waveCanvas.getContext("2d");
      const cw = waveCanvas.width;
      const ch = waveCanvas.height;
      wctx.fillStyle = "#f5f7fa";
      wctx.fillRect(0, 0, cw, ch);
      const chData = decoded.getChannelData(0);
      const step = Math.max(1, Math.floor(chData.length / cw));
      wctx.fillStyle = "#1d4ed8";
      for (let x = 0; x < cw; x++) {
        let peak = 0;
        const base = x * step;
        for (let k = 0; k < step && base + k < chData.length; k += Math.max(1, Math.floor(step / 32))) {
          const v = Math.abs(chData[base + k]);
          if (v > peak) peak = v;
        }
        const barH = Math.max(2, peak * (ch - 12));
        wctx.fillRect(x, (ch - barH) / 2, 1, barH);
      }

      if (audPreviewUrl) URL.revokeObjectURL(audPreviewUrl);
      audPreviewUrl = URL.createObjectURL(f);
      container.querySelector("#tb-aud-player").src = audPreviewUrl;
      container.querySelector("#tb-aud-workspace").classList.remove("hidden");
    } catch {
      container.querySelector("#tb-aud-meta").textContent = "瀏覽器無法解碼此音檔格式（請改用上方 VPS 語音引擎）。";
      showToast("瀏覽器不支援解碼此音訊格式，建議使用主工作台 VPS 引擎", true);
    }
  });

  container.querySelector("#tb-aud-export").addEventListener("click", async () => {
    if (!audFile) return;
    const btn = container.querySelector("#tb-aud-export");
    btn.disabled = true;
    try {
      const res = await processAudioToWavLocally(audFile, {
        trimStart: Number(container.querySelector("#tb-aud-start").value) || 0,
        trimEnd: Number(container.querySelector("#tb-aud-end").value),
        sampleRate: Number(container.querySelector("#tb-aud-rate").value) || 24000,
        mono: container.querySelector("#tb-aud-mono").checked,
        normalize: container.querySelector("#tb-aud-norm").checked,
      });
      const stem = audFile.name.replace(/\.[^.]+$/, "");
      downloadBlob(res.blob, `${stem}_clip.wav`);
      recordLocalSavings(audFile.size);
      onSavingsUpdate?.();
      showToast(`已於本地剪輯匯出 WAV（${res.duration.toFixed(1)}s · ${fmtBytes(res.blob.size)}）`);
    } catch (err) {
      showToast(err.message || "本地音訊剪輯失敗", true);
    } finally {
      btn.disabled = false;
    }
  });

  // === 工具 4：影片封面截圖 ===
  let vfFile = null;
  let vfUrl = null;
  const vfVideo = container.querySelector("#tb-vf-video");

  container.querySelector("#tb-vf-input").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    vfFile = f;
    if (vfUrl) URL.revokeObjectURL(vfUrl);
    vfUrl = URL.createObjectURL(f);
    vfVideo.src = vfUrl;
    vfVideo.onloadedmetadata = () => {
      const kbps = vfVideo.duration > 0 ? Math.round((f.size * 8) / vfVideo.duration / 1000) : 0;
      container.querySelector("#tb-vf-meta").textContent =
        `${f.name} · ${vfVideo.videoWidth}×${vfVideo.videoHeight} · ${vfVideo.duration.toFixed(1)}s · 約 ${kbps} kbps · ${fmtBytes(f.size)}`;
      container.querySelector("#tb-vf-time").value = Math.min(0.5, vfVideo.duration / 2).toFixed(1);
      container.querySelector("#tb-vf-workspace").classList.remove("hidden");
    };
  });

  container.querySelector("#tb-vf-sync").addEventListener("click", () => {
    if (!vfVideo.src) return;
    container.querySelector("#tb-vf-time").value = (vfVideo.currentTime || 0).toFixed(2);
  });

  container.querySelector("#tb-vf-capture").addEventListener("click", async () => {
    if (!vfFile) return;
    const fmt = container.querySelector("#tb-vf-fmt").value;
    const t = Number(container.querySelector("#tb-vf-time").value) || 0;
    try {
      const res = await captureVideoFrameLocally(vfFile, t, fmt, 0.9);
      const stem = vfFile.name.replace(/\.[^.]+$/, "");
      downloadBlob(res.blob, `${stem}_frame_${t.toFixed(1)}s.${fmt}`);
      recordLocalSavings(vfFile.size);
      onSavingsUpdate?.();
      showToast(`已擷取 ${res.width}×${res.height} 封面圖（零上傳）`);
    } catch (err) {
      showToast(err.message || "截圖失敗", true);
    }
  });

  // === 工具 5：雜湊校驗與 EXIF 隱私檢查器 ===
  let lastSha256 = "";
  const hxBox = container.querySelector("#tb-hx-result");

  function renderHashMatch() {
    const badge = hxBox.querySelector("#tb-hx-match");
    if (!badge || !lastSha256) return;
    const expected = container.querySelector("#tb-hx-expect").value.trim().toLowerCase();
    if (!expected) {
      badge.textContent = "";
      badge.className = "";
      return;
    }
    const ok = expected === lastSha256;
    badge.className = `badge ${ok ? "badge-local" : "badge-err"}`;
    badge.textContent = ok ? "SHA-256 比對完全一致 ✓" : "SHA-256 不一致 ✕";
  }

  container.querySelector("#tb-hx-expect").addEventListener("input", renderHashMatch);

  container.querySelector("#tb-hx-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    hxBox.classList.remove("hidden");
    hxBox.textContent = "正在於本地計算密碼學雜湊與掃描中繼資料…";
    try {
      const buf = await f.arrayBuffer();
      const [sha256Buf, sha1Buf] = await Promise.all([
        crypto.subtle.digest("SHA-256", buf),
        crypto.subtle.digest("SHA-1", buf),
      ]);
      lastSha256 = bufToHex(sha256Buf);
      const sha1Hex = bufToHex(sha1Buf);
      const exif = inspectJpegExif(buf);

      let exifHtml = "";
      if (exif.isJpeg) {
        const gpsAlert = exif.hasGps
          ? `<span class="badge badge-err">警告：偵測到 GPS 定位座標，建議先清除 EXIF 再分享！</span>`
          : `<span class="badge badge-local">未偵測到 GPS 座標</span>`;
        const tagRows = Object.entries(exif.tags)
          .map(([k, v]) => `<div><span style="color:var(--ink-muted);">${esc(k)}：</span><span class="mono">${esc(v)}</span></div>`)
          .join("");
        exifHtml = `
          <div class="divider-line" style="margin:8px 0;"></div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:6px;">
            <strong>JPEG EXIF 隱私掃描</strong>
            ${gpsAlert}
          </div>
          ${tagRows || '<div style="font-size:12px; color:var(--ink-muted);">未檢出相機廠牌或拍攝時間資訊。</div>'}
        `;
      }

      hxBox.innerHTML = `
        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin-bottom:6px;">
          <strong>${esc(f.name)}</strong>
          <span class="mono" style="font-size:12px; color:var(--ink-muted);">${fmtBytes(f.size)}</span>
          <span id="tb-hx-match"></span>
        </div>
        <div style="font-size:12px; word-break:break-all;">
          <div><strong>SHA-256：</strong><span class="mono">${lastSha256}</span></div>
          <div style="margin-top:4px;"><strong>SHA-1：</strong><span class="mono">${sha1Hex}</span></div>
        </div>
        ${exifHtml}
      `;
      renderHashMatch();
    } catch (err) {
      hxBox.textContent = `計算失敗：${err.message}`;
    }
  });

  // === 工具 6：離線 QR Code + JSON / Base64 ===
  let lastQr = null;
  function updateQr() {
    const val = container.querySelector("#tb-qr-text").value.trim();
    const box = container.querySelector("#tb-qr-preview");
    if (!val) {
      box.innerHTML = `<span style="font-size:12px; color:var(--ink-muted);">請輸入文字或網址</span>`;
      lastQr = null;
      return;
    }
    try {
      lastQr = encodeQrMatrix(val);
      const svg = renderQrToSvg(lastQr);
      box.innerHTML = `${svg}<div class="mono" style="font-size:11px; color:var(--ink-muted); margin-top:4px;">QR v${lastQr.version} (${lastQr.size}×${lastQr.size}) · ECC M</div>`;
    } catch (err) {
      lastQr = null;
      box.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  }

  container.querySelector("#tb-qr-gen").addEventListener("click", updateQr);
  container.querySelector("#tb-qr-text").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      updateQr();
    }
  });
  container.querySelector("#tb-qr-wifi-tpl").addEventListener("click", () => {
    container.querySelector("#tb-qr-text").value = "WIFI:T:WPA;S:MyWiFiName;P:MyPassword;;";
    updateQr();
  });
  container.querySelector("#tb-qr-dl-svg").addEventListener("click", () => {
    if (!lastQr) updateQr();
    if (!lastQr) return;
    downloadBlob(new Blob([renderQrToSvg(lastQr)], { type: "image/svg+xml" }), "litebox_qrcode.svg");
  });
  container.querySelector("#tb-qr-dl-png").addEventListener("click", () => {
    if (!lastQr) updateQr();
    if (!lastQr) return;
    const canvas = renderQrToCanvas(lastQr, 480);
    canvas.toBlob((blob) => {
      if (blob) downloadBlob(blob, "litebox_qrcode.png");
    }, "image/png");
  });
  updateQr();

  const devInput = container.querySelector("#tb-dev-input");
  container.querySelector("#tb-json-pretty").addEventListener("click", () => {
    try {
      devInput.value = JSON.stringify(JSON.parse(devInput.value), null, 2);
      showToast("已完成 JSON 美化");
    } catch (err) {
      showToast(`JSON 語法錯誤：${err.message}`, true);
    }
  });
  container.querySelector("#tb-json-min").addEventListener("click", () => {
    try {
      devInput.value = JSON.stringify(JSON.parse(devInput.value));
      showToast("已完成 JSON 壓縮");
    } catch (err) {
      showToast(`JSON 語法錯誤：${err.message}`, true);
    }
  });
  container.querySelector("#tb-b64-enc").addEventListener("click", () => {
    try {
      const bytes = new TextEncoder().encode(devInput.value);
      let bin = "";
      for (const b of bytes) bin += String.fromCharCode(b);
      devInput.value = btoa(bin);
      showToast("已完成 UTF-8 Base64 編碼");
    } catch (err) {
      showToast(`編碼失敗：${err.message}`, true);
    }
  });
  container.querySelector("#tb-b64-dec").addEventListener("click", () => {
    try {
      const bin = atob(devInput.value.trim());
      const bytes = Uint8Array.from(bin, (ch) => ch.charCodeAt(0));
      devInput.value = new TextDecoder().decode(bytes);
      showToast("已完成 Base64 解碼");
    } catch {
      showToast("Base64 字串格式不正確", true);
    }
  });
  container.querySelector("#tb-dev-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(devInput.value);
      showToast("已複製到剪貼簿");
    } catch {
      showToast("瀏覽器未允許存取剪貼簿", true);
    }
  });
}
