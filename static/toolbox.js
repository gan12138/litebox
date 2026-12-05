// 輕匣 LiteBox — 100% 客戶端零伺服器算力百寶箱（動態延遲載入，0% VPS CPU / RAM）
import { encodeFramesToGifBlob } from "./gif-encoder.js?v=2";
import {
  SOCIAL_KIT_PRESETS,
  applyGainAndFadeToChannels,
  buildImagesDocxBlob,
  buildImagesPdfBlob,
  buildZipStoredBlob,
  captureVideoFrameLocally,
  clampCanvasDimensions,
  computeAbCompareLayout,
  computeAspectCropRect,
  computeAutoTrimBounds,
  computeAvatarCropMetrics,
  computeCollageLayout,
  computeCoverCropRect,
  computeIdPhotoSheetLayout,
  computeLetterboxLayout,
  computeMockupFrameLayout,
  computeSealLayout,
  computeVerticalSliceRects,
  decodeImageBitmapSafe,
  decryptFileVaultLocally,
  drawWatermarkOnCanvas,
  encodeAudioBufferToWav,
  encodeCanvasToIco,
  encodeCanvasToPng8,
  encodePcmChannelsToWavBytes,
  encryptFileVaultLocally,
  enhanceDocumentScanRgba,
  extractDominantPaletteFromRgba,
  findNonSilentRange,
  mergePcmTracks,
  optimizeSvgText,
  pixelateRgbaRect,
  processAudioToWavLocally,
  recordLocalSavings,
  releaseCanvas,
  removeBackgroundRgba,
  renderImageToCanvas,
  renderSvgFileToCanvas,
} from "./local-engines.js?v=32";
import { encodeQrMatrix, renderQrToCanvas, renderQrToSvg } from "./qr.js?v=2";
import {
  UNIT_GROUPS,
  addBusinessDays,
  arabicToRoman,
  buildAsciiDirectoryTree,
  buildCssGradient,
  buildFaviconKitMeta,
  buildIcsEventText,
  buildInvoiceHtml,
  buildInvoicePlainText,
  buildLoanScheduleCsv,
  buildStandaloneMarkdownHtml,
  buildToolDeepLinkUrl,
  buildVcard3Text,
  calculateIpv4Cidr,
  cleanAndSortLines,
  computeBatchRenamePlan,
  computeChmodFromOctal,
  computeCompoundGrowth,
  computeDescriptiveStats,
  computeFluidClampCss,
  computeHmacSha256Pure,
  computeInvoiceTotals,
  computeLoanSchedule,
  computeMinSettlementTransfers,
  computeModularTypeScale,
  computePivotGroupSummary,
  computePrintSize,
  computeTextStats,
  computeTotp,
  computeVideoBitrateBudget,
  computeWcagContrast,
  convertConfigFormat,
  convertFullHalfWidth,
  convertIntegerBases,
  convertStorageBytes,
  convertTableToFormat,
  convertUnitAll,
  copyTextSafe,
  csvToJson,
  curlToFetchCode,
  curlToPythonHttpxCode,
  decodeJwtLocal,
  diffCalendarDates,
  diffJsonSemantic,
  diffLinesLcs,
  encodeBase32,
  encodeCode128B,
  encodeEan13,
  explainCronZh,
  flattenJsonPaths,
  formatCssSafe,
  formatSqlSafe,
  formatSubtitles,
  formatWorldClocks,
  formatXmlHtmlSafe,
  formatZhTypeset,
  generateNanoId,
  generateSecurePassword,
  generateUlid,
  generateUuidV4,
  generateUuidV7,
  hexToColorFormats,
  jsonToCsv,
  jsonToPythonDataclass,
  jsonToTypeScript,
  minifyCssSafe,
  minifySqlSafe,
  numberToEnFinancial,
  numberToZhFinancial,
  parseCurlCommand,
  parseDataUriMeta,
  parseDelimitedOrMarkdownTable,
  parseInvoiceItemLines,
  parseNumericSeries,
  parseSplitBillLines,
  parseSubtitles,
  parseUrlQuery,
  pivotSummaryToCsv,
  pivotSummaryToMarkdown,
  redactSensitiveText,
  renderBarcodeSvg,
  renderMarkdownSafeHtml,
  romanToArabic,
  safeTestRegex,
  searchHttpStatusRef,
  shiftSubtitles,
  smartJoinPdfLineBreaks,
  suggestAccessibleColor,
  sumDurationLines,
} from "./text-tools.js?v=30";
import { extractZipEntryBytes, inspectZipArchive } from "./zip-reader.js?v=2";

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
        <p class="auth-sub">以下 60 項工具 100% 於你的瀏覽器本機執行，檔案絕不離開裝置，消耗 0% VPS 算力且不扣每日次數。</p>
      </div>
      <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <button type="button" id="tb-copy-deeplink" class="btn btn-ghost btn-sm" title="複製目前本地工具的直達書籤連結">複製直達連結</button>
        <span class="badge badge-local">0% VPS CPU · 完全離線</span>
      </div>
    </div>

    <div class="tb-filter-bar" role="search" aria-label="篩選本地零算力工具">
      <input type="search" id="tb-tool-search" class="text-input tb-search-input" placeholder="快速搜尋 60 項工具（例：CSV 樞紐分組、CSS clamp 字級、UUID v7、HMAC 簽章、分帳拆帳、長截圖切圖）…" />
      <div class="tb-cat-pills" role="group" aria-label="工具分類篩選">
        <button type="button" class="chip-btn active" data-tb-filter="all" aria-pressed="true">全部 (60)</button>
        <button type="button" class="chip-btn" data-tb-filter="image" aria-pressed="false">圖片創作</button>
        <button type="button" class="chip-btn" data-tb-filter="media" aria-pressed="false">影音字幕</button>
        <button type="button" class="chip-btn" data-tb-filter="doc" aria-pressed="false">檔案文件</button>
        <button type="button" class="chip-btn" data-tb-filter="dev" aria-pressed="false">開發與隱私</button>
      </div>
    </div>

    <div id="tb-search-empty" class="empty-state hidden" style="margin-bottom:8px;">
      找不到符合關鍵字的本地工具。
      <button type="button" id="tb-search-reset" class="btn btn-ghost btn-sm" style="margin-left:8px;">清除篩選</button>
    </div>

    <div id="tb-recent-bar" class="scenario-row hidden" role="group" aria-label="最近使用的本地工具" style="margin-bottom:8px;"></div>

    <div class="tb-subtabs" role="tablist" aria-label="本地工具切換">
      <button type="button" class="tb-tab active" data-tb="img-bundle" data-tb-cat="image" data-tb-kw="pdf 長圖 拼接 合併 照片">多圖合 PDF / 長圖</button>
      <button type="button" class="tb-tab" data-tb="batch-zip" data-tb-cat="image" data-tb-kw="批次 壓縮 浮水印 縮放 zip">批次壓縮／浮水印 ZIP</button>
      <button type="button" class="tb-tab" data-tb="mockup" data-tb-cat="image" data-tb-kw="截圖 美化 漸層 陰影 macos 框 mockup">截圖美化框</button>
      <button type="button" class="tb-tab" data-tb="collage" data-tb-cat="image" data-tb-kw="拼圖 四宮格 2x2 並排 合照 collage">多圖拼圖合成</button>
      <button type="button" class="tb-tab" data-tb="id-photo" data-tb-cat="image" data-tb-kw="證件照 護照 大頭照 4x6 沖印 2吋 1吋">證件照 4×6 排版</button>
      <button type="button" class="tb-tab" data-tb="gif-maker" data-tb-cat="image" data-tb-kw="gif 動圖 動畫 lzw 影格">動態 GIF 製作</button>
      <button type="button" class="tb-tab" data-tb="squoosh" data-tb-cat="image" data-tb-kw="畫質 對比 壓縮 squoosh webp jpg">畫質即時對比</button>
      <button type="button" class="tb-tab" data-tb="photo-studio" data-tb-cat="image" data-tb-kw="調色 濾鏡 亮度 對比 飽和度 尺寸 寬高 resize 復古 灰階">調色濾鏡・改尺寸</button>
      <button type="button" class="tb-tab" data-tb="bg-remove" data-tb-cat="image" data-tb-kw="去背 透明 png 簽名 印章 白底 魔術棒 floodfill">智慧去背透明化</button>
      <button type="button" class="tb-tab" data-tb="mosaic" data-tb-cat="image" data-tb-kw="馬賽克 打碼 遮蔽 隱私 黑條 模糊">隱私馬賽克打碼</button>
      <button type="button" class="tb-tab" data-tb="crop-grid" data-tb-cat="image" data-tb-kw="裁切 九宮格 ig 色卡 配色 調色盤">裁切・九宮格・色卡</button>
      <button type="button" class="tb-tab" data-tb="svg-lab" data-tb-cat="image" data-tb-kw="svg 精簡 向量 png 轉圖">SVG 精簡／轉圖</button>
      <button type="button" class="tb-tab" data-tb="favicon-kit" data-tb-cat="image" data-tb-kw="favicon ico icon 網站 圖示 apple manifest">Favicon 全套圖示包</button>
      <button type="button" class="tb-tab" data-tb="social-kit" data-tb-cat="image" data-tb-kw="社群 封面 尺寸 裁切 youtube ig reels og 頭像 zip">社群多尺寸裁切包</button>
      <button type="button" class="tb-tab" data-tb="border-frame" data-tb-cat="image" data-tb-kw="相框 留白 補邊 無裁切 拍立得 polaroid 模糊 背景 ig 卡片">無裁切留白／拍立得相框</button>
      <button type="button" class="tb-tab" data-tb="ab-compare" data-tb-cat="image" data-tb-kw="對比 前後 before after 比較圖 拼圖 標籤 修改前 修改後">Before/After 前後對比圖</button>
      <button type="button" class="tb-tab" data-tb="sig-stamp" data-tb-cat="image" data-tb-kw="簽名 手寫 印章 紅章 電子章 私章 核准章 透明 png 合約">手寫透明簽名・電子紅章</button>
      <button type="button" class="tb-tab" data-tb="avatar-crop" data-tb-cat="image" data-tb-kw="圓形 圓角 頭像 大頭貼 貼紙 外框 漸層環 透明 png avatar line ig">圓形／圓角頭像・貼紙框</button>
      <button type="button" class="tb-tab" data-tb="img-slice" data-tb-cat="image" data-tb-kw="長圖 切圖 切片 分割 條漫 長截圖 ig 輪播 4:5 zip">長截圖智慧切圖 ZIP</button>
      <button type="button" class="tb-tab" data-tb="watermark" data-tb-cat="image" data-tb-kw="證件 浮水印 防盜 身分證 影本">證件防盜浮水印</button>
      <button type="button" class="tb-tab" data-tb="mic-rec" data-tb-cat="media" data-tb-kw="錄音 麥克風 語音 wav">本地語音錄音機</button>
      <button type="button" class="tb-tab" data-tb="audio-trim" data-tb-cat="media" data-tb-kw="音訊 波形 剪輯 靜音 wav mp3">音訊波形剪輯</button>
      <button type="button" class="tb-tab" data-tb="audio-merge" data-tb-cat="media" data-tb-kw="音訊 合併 串接 拼接 語音 podcast wav mp3">多段音訊合併</button>
      <button type="button" class="tb-tab" data-tb="video-frame" data-tb-cat="media" data-tb-kw="影片 封面 截圖 mp4 探測">影片封面截圖</button>
      <button type="button" class="tb-tab" data-tb="screen-rec" data-tb-cat="media" data-tb-kw="螢幕 錄影 錄屏 教學 畫面 webm 視窗">本地螢幕錄影機</button>
      <button type="button" class="tb-tab" data-tb="subtitle" data-tb-cat="media" data-tb-kw="字幕 srt vtt lrc 歌詞 時間軸 調軸">字幕轉檔與調軸</button>
      <button type="button" class="tb-tab" data-tb="zip-lab" data-tb-cat="doc" data-tb-kw="zip 壓縮 解壓 檢視 打包">ZIP 檢視與打包</button>
      <button type="button" class="tb-tab" data-tb="csv-diff" data-tb-cat="doc" data-tb-kw="csv json 文字 比對 diff 字數 統計">CSV / 文字比對</button>
      <button type="button" class="tb-tab" data-tb="table-forge" data-tb-cat="doc" data-tb-kw="表格 excel tsv csv markdown html sql insert 互轉 轉換 報表">萬用表格互轉工坊</button>
      <button type="button" class="tb-tab" data-tb="md-viewer" data-tb-cat="doc" data-tb-kw="markdown md 預覽 html 列印 文件">Markdown 預覽匯出</button>
      <button type="button" class="tb-tab" data-tb="text-clean" data-tb-cat="doc" data-tb-kw="pdf 斷行 修復 合併 全形 半形 去重 排序 文字 整理">斷行修復・去重排序</button>
      <button type="button" class="tb-tab" data-tb="zh-typeset" data-tb-cat="doc" data-tb-kw="盤古 排版 繁中 標點 校正 ai 貼文 markdown 清除 空格 line">繁中盤古排版・AI 淨化</button>
      <button type="button" class="tb-tab" data-tb="date-calc" data-tb-cat="doc" data-tb-kw="日期 工作天 倒數 排程 時區 timezone 工時 時間 加總 計算機">日期・工作天・時區・工時</button>
      <button type="button" class="tb-tab" data-tb="card-ics" data-tb-cat="doc" data-tb-kw="名片 vcard vcf 聯絡人 行事曆 行程 會議 邀請 ics ical 日曆">電子名片 VCF・行事曆 ICS</button>
      <button type="button" class="tb-tab" data-tb="invoice-gen" data-tb-cat="doc" data-tb-kw="報價單 請款單 收據 發票 營業稅 5% 列印 pdf html quotation invoice">離線報價／請款單列印</button>
      <button type="button" class="tb-tab" data-tb="zh-money" data-tb-cat="doc" data-tb-kw="支票 大寫 金額 財務 國字 壹貳參 英文 合約 羅馬數字 roman">金融大寫金額・羅馬數字</button>
      <button type="button" class="tb-tab" data-tb="data-stats" data-tb-cat="doc" data-tb-kw="統計 平均 中位數 標準差 p95 p99 iqr 離群值 直方圖 histogram 數據 分析">離線統計分析・直方圖</button>
      <button type="button" class="tb-tab" data-tb="unit-conv" data-tb-cat="doc" data-tb-kw="單位 換算 坪 平方公尺 臺斤 公斤 英吋 公分 攝氏 華氏 溫度 速度 加侖">萬用單位換算（坪／臺斤）</button>
      <button type="button" class="tb-tab" data-tb="loan-calc" data-tb-cat="doc" data-tb-kw="房貸 貸款 利率 寬限期 本息攤還 本金攤還 複利 定期定額 投資 儲蓄 csv">房貸攤還表・複利試算</button>
      <button type="button" class="tb-tab" data-tb="split-bill" data-tb-cat="doc" data-tb-kw="分帳 拆帳 聚餐 旅遊 AA 轉帳 結算 服務費 10% line 對帳單">多人分帳最小轉帳結算</button>
      <button type="button" class="tb-tab" data-tb="csv-pivot" data-tb-cat="doc" data-tb-kw="csv tsv excel 樞紐分析 pivot 分組 group by 彙總 加總 平均 佔比 報表">CSV／Excel 樞紐分組彙總</button>
      <button type="button" class="tb-tab" data-tb="data-uri" data-tb-cat="dev" data-tb-kw="base64 datauri 圖片 編碼 解碼 css html 內嵌">圖片 Base64 Data-URI</button>
      <button type="button" class="tb-tab" data-tb="hash-exif" data-tb-cat="dev" data-tb-kw="hash sha256 雜湊 exif gps 隱私">雜湊與 EXIF 隱私</button>
      <button type="button" class="tb-tab" data-tb="pii-mask" data-tb-cat="dev" data-tb-kw="個資 脫敏 遮蔽 隱私 log 日誌 api key 電話 email 身分證 pii">文字個資脫敏器</button>
      <button type="button" class="tb-tab" data-tb="file-vault" data-tb-cat="dev" data-tb-kw="aes 加密 解密 檔案 保險箱 密碼 隱私 lbxenc gcm">AES 檔案加密保險箱</button>
      <button type="button" class="tb-tab" data-tb="quick-util" data-tb-cat="dev" data-tb-kw="密碼 產生器 時間戳 timestamp 色碼 hex rgb hsl">密碼・時間・色碼</button>
      <button type="button" class="tb-tab" data-tb="unit-calc" data-tb-cat="dev" data-tb-kw="碼率 bitrate 檔案大小 容量 mb gb dpi 印刷 換算 傳輸">碼率・容量・DPI 換算</button>
      <button type="button" class="tb-tab" data-tb="dev-kit" data-tb-cat="dev" data-tb-kw="jwt token url 參數 cron 排程 regex 正規">JWT・URL・Cron・Regex</button>
      <button type="button" class="tb-tab" data-tb="config-conv" data-tb-cat="dev" data-tb-kw="env json yaml docker compose query 設定檔 互轉 排序">ENV / JSON / YAML 互轉</button>
      <button type="button" class="tb-tab" data-tb="json-studio" data-tb-cat="dev" data-tb-kw="json diff 比對 typescript interface python dataclass 型別 路徑 結構">JSON 語意 Diff・型別</button>
      <button type="button" class="tb-tab" data-tb="barcode-gen" data-tb-cat="dev" data-tb-kw="條碼 barcode code128 ean13 isbn 商品 物流 標籤 svg png">標準條碼產生器</button>
      <button type="button" class="tb-tab" data-tb="totp-auth" data-tb-cat="dev" data-tb-kw="2fa totp otp authenticator 驗證碼 兩步驟 base32 otpauth 安全">離線 2FA TOTP 驗證碼</button>
      <button type="button" class="tb-tab" data-tb="color-wcag" data-tb-cat="dev" data-tb-kw="wcag 色彩 對比度 無障礙 aa aaa 配色 漸層 css gradient 設計">WCAG 對比度・漸層工坊</button>
      <button type="button" class="tb-tab" data-tb="net-chmod" data-tb-cat="dev" data-tb-kw="ip cidr 子網路 遮罩 subnet chmod linux 權限 600 755 進制 hex bin">CIDR 子網路・chmod・進制</button>
      <button type="button" class="tb-tab" data-tb="tree-rename" data-tb-cat="dev" data-tb-kw="目錄樹 tree ascii 專案 結構 檔案 批次 改名 重命名 rename zip 流水號">目錄樹・批次改名打包</button>
      <button type="button" class="tb-tab" data-tb="http-curl" data-tb-cat="dev" data-tb-kw="curl fetch python httpx api 程式碼 轉換 http 狀態碼 413 429 502 503 速查">cURL 轉程式碼・HTTP 速查</button>
      <button type="button" class="tb-tab" data-tb="code-fmt" data-tb-cat="dev" data-tb-kw="sql xml html css 格式化 美化 縮排 壓縮 minify beautify 程式碼">SQL / XML / CSS 格式化</button>
      <button type="button" class="tb-tab" data-tb="id-hmac" data-tb-cat="dev" data-tb-kw="uuid v7 v4 ulid nanoid hmac sha256 webhook 金流 簽章 驗證 密鑰">UUID v7 / ULID・HMAC 簽章</button>
      <button type="button" class="tb-tab" data-tb="css-scale" data-tb-cat="dev" data-tb-kw="css clamp 流體 字級 響應式 rwd rem px pt 字階 黃金比例 排版 typography">CSS clamp() 流體字級・字階</button>
      <button type="button" class="tb-tab" data-tb="qr-dev" data-tb-cat="dev" data-tb-kw="qr qrcode 二維碼 wifi json base64">QR Code 與編碼</button>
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
          <option value="docx-a4">合併為標準 A4 Word (.DOCX，每圖一頁)</option>
          <option value="stitch-jpg">垂直拼接長圖 (.JPG)</option>
          <option value="stitch-png">垂直拼接無損長圖 (.PNG)</option>
        </select>
        <button type="button" id="tb-bundle-run" class="btn btn-primary btn-sm" disabled>立即於本地合成下載</button>
        <button type="button" id="tb-bundle-clear" class="btn btn-ghost btn-sm">清空</button>
      </div>
      <div id="tb-bundle-list" class="tb-mini-list empty-state">尚未選取圖片，可一次選多張並調整先後順序。</div>
    </div>

    <!-- 1.1 批次圖片縮放・浮水印・重新命名・壓縮單檔 ZIP（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="batch-zip">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇最多 40 張圖片批次處理
          <input type="file" id="tb-bz-input" accept="image/jpeg,image/png,image/webp,image/bmp" multiple hidden />
        </label>
        <select id="tb-bz-fmt" class="select-input select-sm">
          <option value="webp">統一轉 .WebP（體積最小推薦）</option>
          <option value="jpg">統一轉 .JPG（最高相容）</option>
          <option value="png8">統一轉 .PNG8（保留透明瘦身）</option>
        </select>
        <select id="tb-bz-dim" class="select-input select-sm">
          <option value="0">維持原尺寸</option>
          <option value="1920" selected>長邊 ≤ 1920px</option>
          <option value="1280">長邊 ≤ 1280px</option>
          <option value="800">長邊 ≤ 800px</option>
        </select>
        <button type="button" id="tb-bz-run" class="btn btn-primary btn-sm" disabled>批次壓縮並打包 ZIP</button>
      </div>
      <div class="form-grid" style="margin-top:8px;">
        <div class="form-field">
          <label class="field-label" for="tb-bz-wm">選填：批次統一浮水印文字（留空不加）</label>
          <input id="tb-bz-wm" type="text" class="text-input" maxlength="60" placeholder="例如：© 我的攝影集 / 僅供提案審閱" />
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-bz-prefix">選填：批次統一檔名前綴（留空保留原檔名）</label>
          <input id="tb-bz-prefix" type="text" class="text-input" maxlength="40" placeholder="例如：product → 產出 product_001.webp" />
        </div>
      </div>
      <div id="tb-bz-status" class="mono" style="font-size:12px; color:var(--ink-muted); margin-top:6px;">尚未選取圖片，全部處理均於你的電腦本地執行，0% VPS 算力。</div>
    </div>

    <!-- 1.15 證件大頭照 300 DPI 4×6 沖印排版器（ibon / 超商 6 元列印，人臉照片絕不離機） -->
    <div class="tb-pane hidden" data-tb-pane="id-photo">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇大頭照（絕不上傳）
          <input type="file" id="tb-id-input" accept="image/*" hidden />
        </label>
        <select id="tb-id-spec" class="select-input select-sm">
          <option value="tw_2inch_id" selected>臺灣 2 吋身分證／護照（35×45mm・8 張）</option>
          <option value="tw_2inch_half">臺灣 2 吋半身照（42×47mm・6 張）</option>
          <option value="tw_1inch">臺灣 1 吋證件照（28×35mm・10 張）</option>
          <option value="us_visa">美國簽證 50×50mm（6 張）</option>
        </select>
        <label class="inline-check"><input type="checkbox" id="tb-id-guides" checked /><span>虛線裁切格線</span></label>
        <button type="button" id="tb-id-dl-sheet" class="btn btn-primary btn-sm" disabled>下載 4×6 沖印版 (.JPG)</button>
        <button type="button" id="tb-id-dl-single" class="btn btn-subtle btn-sm" disabled>下載單張數位檔</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px;">
        <label class="field-label" style="margin:0;">縮放 <span id="tb-id-zoom-val" class="mono">100%</span></label>
        <input id="tb-id-zoom" type="range" min="100" max="200" value="100" style="width:100px;" />
        <label class="field-label" style="margin:0;">水平 <span id="tb-id-ox-val" class="mono">50%</span></label>
        <input id="tb-id-ox" type="range" min="0" max="100" value="50" style="width:90px;" />
        <label class="field-label" style="margin:0;">垂直 <span id="tb-id-oy-val" class="mono">35%</span></label>
        <input id="tb-id-oy" type="range" min="0" max="100" value="35" style="width:90px;" />
        <span id="tb-id-meta" class="mono" style="font-size:12px; color:var(--ink-muted);">標準 300 DPI（1800×1200 px）直接超商沖印 4×6 相片</span>
      </div>
      <div id="tb-id-wrap" class="tb-preview-box hidden" style="margin-top:8px;">
        <canvas id="tb-id-canvas" class="tb-preview-canvas"></canvas>
      </div>
    </div>

    <!-- 1.2 純瀏覽器端動態 GIF89a 製作器（多圖輪播 或 短片轉動圖，0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="gif-maker">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇多張圖片（2–30 張）
          <input type="file" id="tb-gif-imgs" accept="image/jpeg,image/png,image/webp,image/bmp" multiple hidden />
        </label>
        <label class="btn btn-ghost btn-sm" style="cursor:pointer;">
          或選短片轉 GIF
          <input type="file" id="tb-gif-vid" accept="video/mp4,video/webm,video/quicktime" hidden />
        </label>
        <select id="tb-gif-width" class="select-input select-sm">
          <option value="320">寬度 320px（最省空間）</option>
          <option value="480" selected>寬度 480px（均衡推薦）</option>
          <option value="640">寬度 640px（高清晰）</option>
        </select>
        <label class="field-label" style="margin:0;">每格 <span id="tb-gif-ms-val" class="mono">350ms</span></label>
        <input id="tb-gif-ms" type="range" min="80" max="1500" step="20" value="350" style="width:110px;" />
        <label class="inline-check"><input type="checkbox" id="tb-gif-dither" checked /><span>平滑抖動</span></label>
        <button type="button" id="tb-gif-run" class="btn btn-primary btn-sm" disabled>於本地編碼動態 GIF</button>
        <button type="button" id="tb-gif-dl" class="btn btn-subtle btn-sm hidden">下載 .GIF</button>
      </div>
      <div id="tb-gif-status" class="mono" style="font-size:12px; color:var(--ink-muted); margin:6px 0;">可選 2–30 張連拍照片製作輪播動圖，或選短片自動抽幀編碼 GIF（純 JS LZW，0% VPS 算力）。</div>
      <div id="tb-gif-preview-box" class="tb-preview-box hidden">
        <img id="tb-gif-preview-img" alt="動態 GIF 預覽" style="max-height:260px; max-width:100%;" />
      </div>
    </div>

    <!-- 1.5 Squoosh-Lite 畫質與體積即時壓縮對比器 -->
    <div class="tb-pane hidden" data-tb-pane="squoosh">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇圖片即時調校畫質
          <input type="file" id="tb-sq-input" accept="image/jpeg,image/png,image/webp,image/avif,image/bmp" hidden />
        </label>
        <select id="tb-sq-fmt" class="select-input select-sm">
          <option value="webp">WebP（網頁高壓縮推薦）</option>
          <option value="jpg">JPG（通用高相容）</option>
          <option value="png8">PNG8 索引色（保留透明大幅瘦身）</option>
          <option value="avif">AVIF（極致壓縮・視瀏覽器支援）</option>
        </select>
        <select id="tb-sq-maxdim" class="select-input select-sm">
          <option value="0">維持原解析度</option>
          <option value="1920">長邊 ≤ 1920px</option>
          <option value="1280">長邊 ≤ 1280px</option>
          <option value="800">長邊 ≤ 800px</option>
        </select>
        <button type="button" id="tb-sq-dl" class="btn btn-primary btn-sm" disabled>下載壓縮結果</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px;">
        <label class="field-label" for="tb-sq-q" style="margin:0;">品質／色數：<span id="tb-sq-q-val" class="mono">78%</span></label>
        <input id="tb-sq-q" type="range" min="15" max="98" value="78" style="flex:1; min-width:140px;" />
        <span id="tb-sq-stats" class="mono" style="font-size:12px; color:var(--ink-muted);">請選擇圖片開始即時對比</span>
      </div>
      <div id="tb-sq-preview" class="tb-compare-grid hidden">
        <div class="tb-compare-card">
          <div class="tb-compare-head"><strong>原圖</strong><span id="tb-sq-orig-info" class="mono"></span></div>
          <img id="tb-sq-orig-img" alt="原圖預覽" />
        </div>
        <div class="tb-compare-card">
          <div class="tb-compare-head"><strong>壓縮預覽</strong><span id="tb-sq-out-info" class="mono"></span></div>
          <img id="tb-sq-out-img" alt="壓縮後預覽" />
        </div>
      </div>
    </div>

    <!-- 1.6 敏感個資隱私馬賽克／塗黑打碼器 -->
    <div class="tb-pane hidden" data-tb-pane="mosaic">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇截圖／證件照打碼
          <input type="file" id="tb-ms-input" accept="image/*" hidden />
        </label>
        <select id="tb-ms-mode" class="select-input select-sm">
          <option value="mosaic">像素馬賽克</option>
          <option value="blackout">深色實心遮條</option>
        </select>
        <label class="field-label" style="margin:0;">格度 <span id="tb-ms-size-val" class="mono">14px</span></label>
        <input id="tb-ms-size" type="range" min="6" max="36" value="14" style="width:100px;" />
        <button type="button" id="tb-ms-undo" class="btn btn-ghost btn-sm" disabled>復原一步</button>
        <button type="button" id="tb-ms-reset" class="btn btn-ghost btn-sm" disabled>還原原圖</button>
        <select id="tb-ms-fmt" class="select-input select-sm">
          <option value="png">下載 .PNG</option>
          <option value="jpg">下載 .JPG</option>
          <option value="webp">下載 .WebP</option>
        </select>
        <button type="button" id="tb-ms-dl" class="btn btn-primary btn-sm" disabled>下載打碼圖</button>
      </div>
      <p id="tb-ms-hint" style="font-size:12px; color:var(--ink-muted); margin:6px 0;">在下方預覽圖上以滑鼠或手指拖曳框選敏感區域（個資、帳號、車牌、頭像），全程不離本機。</p>
      <div id="tb-ms-wrap" class="tb-preview-box hidden">
        <canvas id="tb-ms-canvas" class="tb-preview-canvas" style="cursor:crosshair; touch-action:none;"></canvas>
      </div>
    </div>

    <!-- 1.7 社群比例智慧裁切・IG 3x3 九宮格打包 ZIP・品牌主色調色卡 -->
    <div class="tb-pane hidden" data-tb-pane="crop-grid">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇圖片（裁切／九宮格／色卡）
          <input type="file" id="tb-cg-input" accept="image/*" hidden />
        </label>
        <select id="tb-cg-ratio" class="select-input select-sm">
          <option value="1:1">1:1（IG 方圖 / 頭像）</option>
          <option value="16:9">16:9（YouTube / 簡報）</option>
          <option value="9:16">9:16（限動 / Reels）</option>
          <option value="4:3">4:3（經典比例）</option>
          <option value="3:4">3:4（直式貼文）</option>
          <option value="0:0">維持原圖比例</option>
        </select>
        <button type="button" id="tb-cg-dl" class="btn btn-primary btn-sm" disabled>下載裁切圖</button>
        <button type="button" id="tb-cg-zip" class="btn btn-subtle btn-sm" disabled>切 3×3 九宮格 ZIP</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px;">
        <label class="field-label" style="margin:0;">水平位置 <span id="tb-cg-ox-val" class="mono">50%</span></label>
        <input id="tb-cg-ox" type="range" min="0" max="100" value="50" style="flex:1; min-width:90px;" />
        <label class="field-label" style="margin:0;">垂直位置 <span id="tb-cg-oy-val" class="mono">50%</span></label>
        <input id="tb-cg-oy" type="range" min="0" max="100" value="50" style="flex:1; min-width:90px;" />
        <span id="tb-cg-meta" class="mono" style="font-size:12px; color:var(--ink-muted);"></span>
      </div>
      <div id="tb-cg-palette" style="display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;"></div>
      <div id="tb-cg-wrap" class="tb-preview-box hidden" style="margin-top:8px;">
        <canvas id="tb-cg-canvas" class="tb-preview-canvas"></canvas>
      </div>
    </div>

    <!-- 1.8 純本地 SVG 安全精簡與高倍率光柵化 -->
    <div class="tb-pane hidden" data-tb-pane="svg-lab">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 載入 .SVG 檔案
          <input type="file" id="tb-svg-input" accept=".svg,image/svg+xml" hidden />
        </label>
        <button type="button" id="tb-svg-minify" class="btn btn-subtle btn-sm">安全清理並精簡 SVG</button>
        <select id="tb-svg-scale" class="select-input select-sm">
          <option value="1">1x 原尺寸</option>
          <option value="2" selected>2x Retina 高清</option>
          <option value="3">3x 超清</option>
          <option value="4">4x 印刷級</option>
        </select>
        <select id="tb-svg-fmt" class="select-input select-sm">
          <option value="png">匯出 .PNG（透明）</option>
          <option value="webp">匯出 .WebP</option>
          <option value="jpg">匯出 .JPG（白底）</option>
          <option value="ico">匯出多尺寸 .ICO</option>
          <option value="svg">下載精簡 .SVG</option>
        </select>
        <button type="button" id="tb-svg-export" class="btn btn-primary btn-sm">立即匯出</button>
      </div>
      <div id="tb-svg-stats" class="mono" style="font-size:12px; color:var(--ink-muted); margin:6px 0;">貼上或上傳 SVG 原始碼，自動剝除 script／事件屬性防 XSS。</div>
      <textarea id="tb-svg-code" rows="4" class="text-input mono" style="width:100%; resize:vertical;" placeholder='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120"><rect width="120" height="120" rx="24" fill="#1D4ED8"/><circle cx="60" cy="60" r="32" fill="#FFFFFF"/></svg>'></textarea>
      <div id="tb-svg-preview-box" class="tb-preview-box hidden" style="margin-top:8px;">
        <img id="tb-svg-preview-img" alt="SVG 安全預覽" style="max-height:200px; max-width:100%;" />
      </div>
    </div>

    <!-- 2. 圖片證件防盜浮水印即時預覽 -->
    <div class="tb-pane hidden" data-tb-pane="watermark">
      <div class="form-grid">
        <div class="form-field full">
          <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
            ＋ 選擇浮水印圖片
            <input type="file" id="tb-wm-input" accept="image/*" hidden />
          </label>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-text">浮水印文字</label>
          <input id="tb-wm-text" type="text" class="text-input" value="僅供核驗身分使用・他用無效" maxlength="60" />
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-wm-tiled">排版與旋轉</label>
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

    <!-- 2.5 瀏覽器本地即時語音錄音機（Web Audio 音量表 + 匯出 WAV，0% VPS 算力） -->
    <div class="tb-pane hidden" data-tb-pane="mic-rec">
      <div class="tb-controls-row">
        <button type="button" id="tb-mic-start" class="btn btn-primary btn-sm">● 開始錄音</button>
        <button type="button" id="tb-mic-stop" class="btn btn-danger-ghost btn-sm" disabled>■ 停止並封裝 .WAV</button>
        <button type="button" id="tb-mic-dl" class="btn btn-subtle btn-sm hidden">下載錄音檔</button>
        <span id="tb-mic-timer" class="mono" style="font-size:13px; font-weight:700;">00:00</span>
        <span id="tb-mic-status" style="font-size:12px; color:var(--ink-muted);">點擊開始錄音（需 HTTPS 或本機 localhost 並允許麥克風權限，錄音全程不離裝置）</span>
      </div>
      <div class="meter-track" style="height:10px; margin-top:10px;">
        <div id="tb-mic-level" class="meter-fill" style="width:0%; transition:width 60ms linear;"></div>
      </div>
      <audio id="tb-mic-player" controls class="hidden" style="width:100%; margin-top:10px; height:36px;"></audio>
    </div>

    <!-- 3. 本地音訊波形剪輯與 WAV 匯出 -->
    <div class="tb-pane hidden" data-tb-pane="audio-trim">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇音檔（MP3 / M4A / WAV）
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
              <label class="toggle-item" title="自動切除開頭與結尾低於 -38dB 的靜音空白"><input type="checkbox" id="tb-aud-trim-sil" /><span>去前後靜音</span></label>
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

    <!-- 4.5 字幕檔（SRT / WebVTT / LRC）互轉與時間軸平移 -->
    <div class="tb-pane hidden" data-tb-pane="subtitle">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 載入字幕檔（.SRT / .VTT / .LRC）
          <input type="file" id="tb-sub-file" accept=".srt,.vtt,.lrc,.txt" hidden />
        </label>
        <label class="field-label" style="margin:0;">時間軸平移（秒）</label>
        <input id="tb-sub-shift" type="number" step="0.1" value="0" class="text-input mono" style="width:88px;" title="正數延後、負數提前（例如 1.5 或 -0.8）" />
        <select id="tb-sub-fmt" class="select-input select-sm">
          <option value="srt">輸出 .SRT（通用字幕）</option>
          <option value="vtt">輸出 .VTT（網頁 WebVTT）</option>
          <option value="lrc">輸出 .LRC（音樂歌詞）</option>
          <option value="txt">輸出純文字逐字稿 (.TXT)</option>
        </select>
        <button type="button" id="tb-sub-run" class="btn btn-primary btn-sm">轉換／套用平移</button>
        <button type="button" id="tb-sub-dl" class="btn btn-subtle btn-sm">下載結果</button>
      </div>
      <div id="tb-sub-meta" class="mono" style="font-size:12px; color:var(--ink-muted); margin:6px 0;">修正影音字幕不同步或轉換 SRT / WebVTT / LRC，100% 本地即時完成。</div>
      <textarea id="tb-sub-text" rows="6" class="text-input mono" style="width:100%; resize:vertical;" placeholder="1&#10;00:00:01,000 --> 00:00:04,000&#10;歡迎使用輕匣 LiteBox 本地字幕工具"></textarea>
    </div>

    <!-- 4.8 純瀏覽器端 ZIP 安全檢視、選擇性解壓與多檔打包（絕不上傳至 VPS） -->
    <div class="tb-pane hidden" data-tb-pane="zip-lab">
      <div class="admin-grid-2">
        <div class="sub-panel" style="margin-bottom:0;">
          <div class="tb-controls-row" style="margin-bottom:8px;">
            <strong style="font-size:13px;">安全檢視與單檔解壓 .ZIP（免上傳）</strong>
            <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
              ＋ 開啟 .ZIP 檔
              <input type="file" id="tb-zr-input" accept=".zip,application/zip" hidden />
            </label>
          </div>
          <div id="tb-zr-meta" class="mono" style="font-size:12px; color:var(--ink-muted); margin-bottom:6px;">免解壓先預覽 ZIP 內容清單與膨脹比（防壓縮炸彈），按需抽出單一檔案。</div>
          <div id="tb-zr-list" class="tb-mini-list empty-state">尚未載入 ZIP 檔案。</div>
        </div>

        <div class="sub-panel" style="margin-bottom:0;">
          <div class="tb-controls-row" style="margin-bottom:8px;">
            <strong style="font-size:13px;">多檔零耗能本地打包 .ZIP</strong>
            <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
              ＋ 加入任意檔案
              <input type="file" id="tb-zw-input" multiple hidden />
            </label>
            <button type="button" id="tb-zw-run" class="btn btn-primary btn-sm" disabled>立即打包下載 .ZIP</button>
          </div>
          <div id="tb-zw-list" class="tb-mini-list empty-state">可一次選多個檔案直接於瀏覽器打包成標準 UTF-8 ZIP（支援繁中檔名）。</div>
        </div>
      </div>
    </div>

    <!-- 5. 檔案雜湊校驗與 JPEG EXIF/GPS 隱私檢查器 -->
    <div class="tb-pane hidden" data-tb-pane="hash-exif">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇檔案（SHA-256 / EXIF 檢查）
          <input type="file" id="tb-hx-input" hidden />
        </label>
        <input id="tb-hx-expect" type="text" class="text-input mono" style="flex:1; min-width:0; width:100%;" placeholder="選填：貼上官方 SHA-256 比對" />
      </div>
      <div id="tb-hx-result" class="tb-result-card hidden"></div>
    </div>

    <!-- 5.5 CSV ↔ JSON 雙向轉換與文字 LCS 差異比對 -->
    <div class="tb-pane hidden" data-tb-pane="csv-diff">
      <div class="sub-panel" style="margin-bottom:12px;">
        <div class="tb-controls-row" style="margin-bottom:8px;">
          <strong style="font-size:13px;">CSV ↔ JSON 雙向轉換與即時表格預覽</strong>
          <label class="btn btn-ghost btn-sm" style="cursor:pointer;">
            載入 CSV/JSON 檔
            <input type="file" id="tb-cd-file" accept=".csv,.json,.txt" hidden />
          </label>
          <button type="button" id="tb-cd-c2j" class="btn btn-primary btn-sm">CSV → JSON</button>
          <button type="button" id="tb-cd-j2c" class="btn btn-subtle btn-sm">JSON → CSV</button>
          <button type="button" id="tb-cd-dl" class="btn btn-ghost btn-sm">下載結果</button>
        </div>
        <textarea id="tb-cd-text" rows="4" class="text-input mono" style="width:100%; resize:vertical;" placeholder="姓名,部門,備註&#10;王小明,研發,&quot;1C1G, 穩定&quot;&#10;陳小美,設計,繁體中文"></textarea>
        <div id="tb-cd-table-wrap" class="tb-table-wrap hidden"></div>
      </div>

      <div class="sub-panel" style="margin-bottom:0;">
        <div class="tb-controls-row" style="margin-bottom:8px;">
          <strong style="font-size:13px;">文字差異比對（LCS Diff）與中英字數統計</strong>
          <button type="button" id="tb-diff-run" class="btn btn-primary btn-sm">比對兩段差異</button>
          <button type="button" id="tb-diff-swap" class="btn btn-ghost btn-sm">左右互換</button>
          <span id="tb-diff-stats" class="mono" style="font-size:12px; color:var(--ink-muted);"></span>
        </div>
        <div class="admin-grid-2">
          <div class="form-field">
            <label class="field-label" for="tb-diff-a">原文 A <span id="tb-stat-a" class="mono"></span></label>
            <textarea id="tb-diff-a" rows="4" class="text-input mono" style="width:100%; resize:vertical;" placeholder="貼上舊版文字…"></textarea>
          </div>
          <div class="form-field">
            <label class="field-label" for="tb-diff-b">新版 B <span id="tb-stat-b" class="mono"></span></label>
            <textarea id="tb-diff-b" rows="4" class="text-input mono" style="width:100%; resize:vertical;" placeholder="貼上新版文字…"></textarea>
          </div>
        </div>
        <div id="tb-diff-out" class="diff-box hidden"></div>
      </div>
    </div>

    <!-- 5.8 Web Crypto 密碼產生器・Unix 時間戳・色碼換算 -->
    <div class="tb-pane hidden" data-tb-pane="quick-util">
      <div class="admin-grid-2">
        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">高強度隨機密碼（Web Crypto 無偏差）</strong>
          <div class="tb-controls-row" style="margin-top:8px;">
            <input id="tb-pw-out" type="text" class="text-input mono" readonly style="flex:1; min-width:0; font-weight:600;" />
            <button type="button" id="tb-pw-gen" class="btn btn-primary btn-sm">重新產生</button>
            <button type="button" id="tb-pw-copy" class="btn btn-subtle btn-sm">複製</button>
          </div>
          <div class="tb-controls-row" style="margin-top:8px;">
            <label class="field-label" style="margin:0;">長度 <span id="tb-pw-len-val" class="mono">18</span></label>
            <input id="tb-pw-len" type="range" min="8" max="48" value="18" style="flex:1; min-width:100px;" />
            <span id="tb-pw-strength" class="badge badge-local">極強</span>
          </div>
          <div style="display:flex; gap:10px; flex-wrap:wrap; margin-top:8px; font-size:12px;">
            <label class="inline-check"><input type="checkbox" id="tb-pw-upper" checked /><span>大寫</span></label>
            <label class="inline-check"><input type="checkbox" id="tb-pw-lower" checked /><span>小寫</span></label>
            <label class="inline-check"><input type="checkbox" id="tb-pw-digits" checked /><span>數字</span></label>
            <label class="inline-check"><input type="checkbox" id="tb-pw-sym" checked /><span>符號</span></label>
            <label class="inline-check"><input type="checkbox" id="tb-pw-noamb" checked /><span>避開易混淆字 (0O1lI)</span></label>
          </div>
        </div>

        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">Unix 時間戳 ↔ 臺灣時間 ＆ 色碼換算</strong>
          <div class="tb-controls-row" style="margin-top:8px;">
            <input id="tb-ts-input" type="text" class="text-input mono" style="flex:1; min-width:0;" placeholder="Unix 秒/毫秒 或 2026-12-05 10:00:00" />
            <button type="button" id="tb-ts-now" class="btn btn-subtle btn-sm">現在</button>
            <button type="button" id="tb-ts-conv" class="btn btn-primary btn-sm">轉換</button>
          </div>
          <div id="tb-ts-out" class="mono" style="font-size:12px; color:var(--ink-secondary); margin-top:6px; word-break:break-all;"></div>
          <div class="divider-line" style="margin:10px 0;"></div>
          <div class="tb-controls-row">
            <input id="tb-clr-pick" type="color" value="#1D4ED8" style="width:42px; height:32px; border:1px solid var(--border-crisp); border-radius:6px; cursor:pointer;" />
            <input id="tb-clr-hex" type="text" class="text-input mono" value="#1D4ED8" style="width:104px;" />
            <span id="tb-clr-out" class="mono" style="font-size:12px; color:var(--ink-secondary); flex:1; min-width:0; word-break:break-word;"></span>
          </div>
        </div>
      </div>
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

    <!-- 19. 截圖美化框（Mockup Framer，0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="mockup">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇截圖（PNG / JPG / WebP）
          <input type="file" id="tb-mockup-input" accept="image/png,image/jpeg,image/webp,image/bmp" hidden />
        </label>
        <select id="tb-mockup-bg" class="select-input select-sm" aria-label="背景風格">
          <option value="cobalt">湛藍科技漸層</option>
          <option value="sunset">日落紫霞漸層</option>
          <option value="aurora">極光翡翠漸層</option>
          <option value="warm">暖陽蜜桃漸層</option>
          <option value="minimal">極簡淺灰白</option>
          <option value="midnight">深邃暗夜灰</option>
        </select>
        <label class="inline-check">
          <input type="checkbox" id="tb-mockup-winbar" checked />
          <span>macOS 視窗列</span>
        </label>
        <label class="inline-check">
          <input type="checkbox" id="tb-mockup-shadow" checked />
          <span>柔化陰影</span>
        </label>
        <select id="tb-mockup-fmt" class="select-input select-sm" aria-label="輸出格式">
          <option value="png">無損 PNG</option>
          <option value="webp">高壓縮 WebP</option>
          <option value="jpg">相容 JPG</option>
        </select>
        <button type="button" id="tb-mockup-dl" class="btn btn-primary btn-sm" disabled>下載美化圖</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px;">
        <label style="font-size:12px; color:var(--ink-muted);">
          外距 <span id="tb-mockup-pad-val" class="mono">64</span>px
          <input type="range" id="tb-mockup-pad" min="16" max="160" value="64" step="8" style="vertical-align:middle;" />
        </label>
        <label style="font-size:12px; color:var(--ink-muted);">
          圓角 <span id="tb-mockup-rad-val" class="mono">16</span>px
          <input type="range" id="tb-mockup-rad" min="0" max="40" value="16" step="2" style="vertical-align:middle;" />
        </label>
        <span id="tb-mockup-status" class="tb-hint" style="margin:0;">選擇截圖後即時預覽，適合技術文章、簡報與社群分享（0% VPS）。</span>
      </div>
      <div class="tb-canvas-wrap" style="margin-top:10px; text-align:center;">
        <canvas id="tb-mockup-canvas" class="hidden" style="max-width:100%; max-height:420px; border-radius:8px;"></canvas>
      </div>
    </div>

    <!-- 20. 多圖拼圖合成器（Photo Collage，0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="collage">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇 2–4 張照片
          <input type="file" id="tb-collage-input" accept="image/jpeg,image/png,image/webp,image/bmp" multiple hidden />
        </label>
        <select id="tb-collage-layout" class="select-input select-sm" aria-label="拼圖版型">
          <option value="2x2">2×2 四宮格（1600×1600）</option>
          <option value="2x1">2×1 左右並排（1600×900）</option>
          <option value="1x2">1×2 上下拼接（1080×1440）</option>
          <option value="3x1">3×1 三聯橫幅（1800×800）</option>
          <option value="1x3">1×3 三格長貼（1080×1920）</option>
        </select>
        <label style="font-size:12px; color:var(--ink-muted);">
          間距 <span id="tb-collage-gap-val" class="mono">16</span>px
          <input type="range" id="tb-collage-gap" min="0" max="48" value="16" step="4" style="vertical-align:middle;" />
        </label>
        <label style="font-size:12px; color:var(--ink-muted);">
          圓角 <span id="tb-collage-rad-val" class="mono">12</span>px
          <input type="range" id="tb-collage-rad" min="0" max="36" value="12" step="2" style="vertical-align:middle;" />
        </label>
        <label style="font-size:12px; color:var(--ink-muted);">
          底色
          <input type="color" id="tb-collage-bg" value="#ffffff" style="width:30px; height:24px; border:none; vertical-align:middle; cursor:pointer;" />
        </label>
        <button type="button" id="tb-collage-dl-jpg" class="btn btn-primary btn-sm" disabled>下載 JPG</button>
        <button type="button" id="tb-collage-dl-png" class="btn btn-subtle btn-sm" disabled>下載 PNG</button>
        <button type="button" id="tb-collage-clear" class="btn btn-ghost btn-sm">清空</button>
      </div>
      <div id="tb-collage-status" class="tb-hint">請選取 2–4 張照片，自動置中裁切無變形合成，全程不離開瀏覽器。</div>
      <div class="tb-canvas-wrap" style="margin-top:8px; text-align:center;">
        <canvas id="tb-collage-canvas" class="hidden" style="max-width:100%; max-height:420px; border-radius:8px; border:1px solid var(--border-crisp);"></canvas>
      </div>
    </div>

    <!-- 21. 離線開發者瑞士刀：JWT 解碼 / URL 參數解析 / Cron 繁中解釋 / Regex 測試（0% VPS） -->
    <div class="tb-pane hidden" data-tb-pane="dev-kit">
      <div class="admin-grid-2">
        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">離線 JWT Token 解碼檢視（絕不上傳）</strong>
          <textarea id="tb-jwt-in" rows="3" class="text-input mono" style="width:100%; margin-top:8px;" placeholder="貼上 eyJhbGci...（僅本地解碼 Header / Payload 與過期時間，不驗簽）"></textarea>
          <div style="display:flex; gap:6px; margin-top:6px;">
            <button type="button" id="tb-jwt-run" class="btn btn-primary btn-sm">解碼檢視</button>
            <button type="button" id="tb-jwt-sample" class="btn btn-ghost btn-sm">載入範例</button>
          </div>
          <pre id="tb-jwt-out" class="mono" style="margin-top:8px; font-size:12px; white-space:pre-wrap; word-break:break-all; color:var(--ink-muted);"></pre>
        </div>

        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">Cron 排程繁中解釋器（標準 5 欄）</strong>
          <div style="display:flex; gap:6px; margin-top:8px;">
            <input id="tb-cron-in" type="text" class="text-input mono" value="0 9 * * 1-5" placeholder="例如 */5 * * * * 或 30 2 1 * *" />
            <button type="button" id="tb-cron-run" class="btn btn-primary btn-sm">解釋</button>
          </div>
          <div style="display:flex; gap:5px; flex-wrap:wrap; margin-top:6px;">
            <button type="button" class="chip-btn tb-cron-preset" data-cron="*/5 * * * *">每 5 分</button>
            <button type="button" class="chip-btn tb-cron-preset" data-cron="0 9 * * 1-5">平日 09:00</button>
            <button type="button" class="chip-btn tb-cron-preset" data-cron="30 2 1 * *">每月 1 號 02:30</button>
          </div>
          <div id="tb-cron-out" class="tb-hint" style="margin-top:8px;"></div>

          <hr style="border:none; border-top:1px solid var(--border-crisp); margin:12px 0;" />
          <strong style="font-size:13px;">URL 查詢參數解析</strong>
          <div style="display:flex; gap:6px; margin-top:6px;">
            <input id="tb-url-in" type="text" class="text-input mono" placeholder="https://example.com/search?q=輕匣&page=2" />
            <button type="button" id="tb-url-run" class="btn btn-subtle btn-sm">解析</button>
          </div>
          <pre id="tb-url-out" class="mono" style="margin-top:6px; font-size:12px; white-space:pre-wrap; word-break:break-all; color:var(--ink-muted);"></pre>
        </div>
      </div>

      <div class="sub-panel" style="margin-top:10px; margin-bottom:0;">
        <strong style="font-size:13px;">Regex 正規表達式即時測試</strong>
        <div class="tb-controls-row" style="margin-top:8px;">
          <input id="tb-re-pat" type="text" class="text-input mono" style="flex:2; min-width:180px;" value="\\b\\d{4}-\\d{2}-\\d{2}\\b" placeholder="正規表達式（Pattern）" />
          <input id="tb-re-flags" type="text" class="text-input mono" style="width:72px;" value="g" placeholder="gi" aria-label="旗標" />
          <button type="button" id="tb-re-run" class="btn btn-primary btn-sm">比對測試</button>
        </div>
        <textarea id="tb-re-text" rows="3" class="text-input mono" style="width:100%; margin-top:6px;" placeholder="輸入要測試的文字內容">發佈日期 2026-12-05，下次維護 2027-01-15。</textarea>
        <pre id="tb-re-out" class="mono" style="margin-top:6px; font-size:12px; white-space:pre-wrap; color:var(--ink-muted);"></pre>
      </div>
    </div>

    <!-- 22. 離線 Markdown 安全預覽與獨立 HTML 匯出器（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="md-viewer">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 載入 .MD 檔
          <input type="file" id="tb-md-file" accept=".md,.markdown,.txt,text/markdown,text/plain" hidden />
        </label>
        <input id="tb-md-title" type="text" class="text-input" style="max-width:200px;" value="輕匣文件預覽" placeholder="匯出頁面標題" />
        <button type="button" id="tb-md-dl-html" class="btn btn-primary btn-sm">下載獨立 HTML</button>
        <button type="button" id="tb-md-copy-html" class="btn btn-ghost btn-sm">複製安全 HTML</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-md-input" rows="12" class="text-input mono" style="width:100%; resize:vertical;" placeholder="貼上 Markdown 內容…"># 輕匣離線 Markdown 預覽

> 100% 於瀏覽器端即時渲染，**嚴格過濾腳本防 XSS**，不消耗 VPS 資源。

- 支援標題、粗斜體、\`行內程式碼\` 與表格
- 一鍵匯出含列印樣式的獨立 \`.html\`

| 項目 | 說明 |
| --- | --- |
| 運算位置 | 本機瀏覽器 |
| VPS 耗能 | 0% |</textarea>
        <div id="tb-md-preview" class="sub-panel" style="margin:0; max-height:340px; overflow:auto; font-size:13px; line-height:1.65;"></div>
      </div>
    </div>

    <!-- 23. 網站 Favicon 全套圖示包 ZIP 生成器（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="favicon-kit">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇網站 Logo（PNG / JPG / WebP / SVG）
          <input type="file" id="tb-fav-input" accept="image/png,image/jpeg,image/webp,image/svg+xml" hidden />
        </label>
        <select id="tb-fav-shape" class="select-input select-sm" aria-label="外框形狀">
          <option value="rounded">App 圓角（18%）</option>
          <option value="square">保留原方形</option>
          <option value="circle">圓形頭像遮罩</option>
        </select>
        <input id="tb-fav-name" type="text" class="text-input" style="max-width:150px;" value="My Web App" placeholder="網站名稱" />
        <label style="font-size:12px; color:var(--ink-muted);">
          主題色
          <input type="color" id="tb-fav-color" value="#1d4ed8" style="width:30px; height:24px; border:none; vertical-align:middle; cursor:pointer;" />
        </label>
        <button type="button" id="tb-fav-build" class="btn btn-primary btn-sm" disabled>打包下載 Favicon 全套 ZIP</button>
      </div>
      <div id="tb-fav-status" class="tb-hint">將一次產生 favicon.ico、16/32/180/192/512 PNG、site.webmanifest 與 HTML 標籤片段（零上傳）。</div>
      <div id="tb-fav-preview" class="hidden" style="display:flex; gap:14px; align-items:center; flex-wrap:wrap; margin-top:8px;">
        <canvas id="tb-fav-c64" width="64" height="64" style="border-radius:10px; border:1px solid var(--border-crisp);"></canvas>
        <canvas id="tb-fav-c32" width="32" height="32" style="border-radius:6px; border:1px solid var(--border-crisp);"></canvas>
        <canvas id="tb-fav-c16" width="16" height="16" style="border-radius:3px; border:1px solid var(--border-crisp);"></canvas>
        <pre id="tb-fav-snippet" class="mono" style="margin:0; font-size:11px; color:var(--ink-muted); white-space:pre-wrap;"></pre>
      </div>
    </div>

    <!-- 24. 相片調色・濾鏡・精準改尺寸工作坊（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="photo-studio">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇相片（JPG / PNG / WebP）
          <input type="file" id="tb-ps-input" accept="image/jpeg,image/png,image/webp,image/bmp" hidden />
        </label>
        <label style="font-size:12px;">寬 <input id="tb-ps-w" type="number" min="16" max="6000" class="text-input mono" style="width:76px;" placeholder="寬 px" /></label>
        <label style="font-size:12px;">高 <input id="tb-ps-h" type="number" min="16" max="6000" class="text-input mono" style="width:76px;" placeholder="高 px" /></label>
        <label class="inline-check"><input type="checkbox" id="tb-ps-lock" checked /><span>鎖定比例</span></label>
        <select id="tb-ps-fmt" class="select-input select-sm" aria-label="輸出格式">
          <option value="jpg">JPG (90%)</option>
          <option value="webp">WebP (88%)</option>
          <option value="png">無損 PNG</option>
        </select>
        <button type="button" id="tb-ps-reset" class="btn btn-ghost btn-sm">重設參數</button>
        <button type="button" id="tb-ps-dl" class="btn btn-primary btn-sm" disabled>下載成果</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px;">
        <label style="font-size:12px; color:var(--ink-muted);">亮度 <span id="tb-ps-b-val" class="mono">100</span>% <input type="range" id="tb-ps-bright" min="50" max="160" value="100" style="vertical-align:middle;" /></label>
        <label style="font-size:12px; color:var(--ink-muted);">對比 <span id="tb-ps-c-val" class="mono">100</span>% <input type="range" id="tb-ps-contrast" min="50" max="180" value="100" style="vertical-align:middle;" /></label>
        <label style="font-size:12px; color:var(--ink-muted);">飽和 <span id="tb-ps-s-val" class="mono">100</span>% <input type="range" id="tb-ps-sat" min="0" max="200" value="100" style="vertical-align:middle;" /></label>
        <label style="font-size:12px; color:var(--ink-muted);">復古 <span id="tb-ps-sep-val" class="mono">0</span>% <input type="range" id="tb-ps-sepia" min="0" max="100" value="0" style="vertical-align:middle;" /></label>
        <label class="inline-check"><input type="checkbox" id="tb-ps-gray" /><span>黑白</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-ps-invert" /><span>反相</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-ps-trim" /><span>去白邊</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-ps-scan" /><span>掃描增強</span></label>
      </div>
      <div id="tb-ps-status" class="tb-hint">本機即時渲染調色與精準像素縮放（0% VPS CPU）。</div>
      <div class="tb-canvas-wrap" style="margin-top:8px; text-align:center;">
        <canvas id="tb-ps-canvas" class="hidden" style="max-width:100%; max-height:400px; border-radius:8px; border:1px solid var(--border-crisp);"></canvas>
      </div>
    </div>

    <!-- 25. 多段音訊無縫合併串接（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="audio-merge">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 加入音檔（MP3 / M4A / WAV，2–10 段）
          <input type="file" id="tb-am-input" accept="audio/*" multiple hidden />
        </label>
        <select id="tb-am-rate" class="select-input select-sm" aria-label="取樣率">
          <option value="24000" selected>24 kHz（語音清晰省空間）</option>
          <option value="44100">44.1 kHz（標準音樂）</option>
          <option value="16000">16 kHz（極致瘦身）</option>
        </select>
        <select id="tb-am-gap" class="select-input select-sm" aria-label="段落間隔">
          <option value="0">無間隔直接相接</option>
          <option value="0.5" selected>段間留白 0.5 秒</option>
          <option value="1">段間留白 1.0 秒</option>
          <option value="2">段間留白 2.0 秒</option>
        </select>
        <label class="inline-check"><input type="checkbox" id="tb-am-mono" checked /><span>單聲道</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-am-trim" /><span>每段去靜音</span></label>
        <button type="button" id="tb-am-run" class="btn btn-primary btn-sm" disabled>於本地合併下載 .WAV</button>
        <button type="button" id="tb-am-clear" class="btn btn-ghost btn-sm">清空</button>
      </div>
      <div id="tb-am-list" class="tb-mini-list empty-state" style="margin-top:8px;">尚未加入音檔，可一次選多段錄音並調整先後順序（0% VPS CPU）。</div>
      <audio id="tb-am-player" controls class="hidden" style="width:100%; margin-top:8px; height:36px;"></audio>
    </div>

    <!-- 26. 純文字／日誌個資與 API Key 一鍵脫敏器（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="pii-mask">
      <div class="tb-controls-row">
        <label class="inline-check"><input type="checkbox" id="tb-pii-sec" checked /><span>API Key / Bearer</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-pii-email" checked /><span>Email</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-pii-phone" checked /><span>臺灣手機／市話</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-pii-twid" checked /><span>身分證字號</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-pii-card" checked /><span>信用卡號</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-pii-ip" /><span>IPv4 位址</span></label>
      </div>
      <div class="tb-controls-row" style="margin-top:6px;">
        <input id="tb-pii-custom" type="text" class="text-input" style="flex:1; min-width:200px;" placeholder="選填：自訂敏感詞（逗號分隔，例：王小明, 機密專案代號）" />
        <button type="button" id="tb-pii-run" class="btn btn-primary btn-sm">一鍵本地脫敏</button>
        <button type="button" id="tb-pii-copy" class="btn btn-subtle btn-sm">複製脫敏結果</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-pii-in" rows="8" class="text-input mono" style="width:100%; resize:vertical;" placeholder="貼上要丟給 AI 或外部分享的日誌／合約／客戶資料（全程不離開本機瀏覽器）…">聯絡人：王小明，手機 0912-345-678，Email：ming@example.com，身分證 A123456789，金鑰 sk-proj-AbCdEf1234567890XYZ</textarea>
        <textarea id="tb-pii-out" rows="8" class="text-input mono" style="width:100%; resize:vertical;" readonly placeholder="脫敏後的安全文字將顯示於此…"></textarea>
      </div>
      <div id="tb-pii-status" class="tb-hint" style="margin-top:6px;">貼上後點擊「一鍵本地脫敏」，適合在丟給 AI 或提交錯誤回報前快速遮蔽個資與金鑰（0% VPS）。</div>
    </div>

    <!-- 27. 圖片／檔案 Base64 Data-URI 雙向互轉（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="data-uri">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 檔案轉 Data-URI（圖片 / SVG / 字型，≤ 5 MB）
          <input type="file" id="tb-du-file" hidden />
        </label>
        <button type="button" id="tb-du-copy" class="btn btn-primary btn-sm">複製 Data-URI</button>
        <button type="button" id="tb-du-decode" class="btn btn-subtle btn-sm">Data-URI 還原下載</button>
        <span id="tb-du-meta" class="mono" style="font-size:12px; color:var(--ink-muted);">0% VPS · 適合 CSS / HTML 內嵌小圖示</span>
      </div>
      <textarea id="tb-du-text" rows="6" class="text-input mono" style="width:100%; margin-top:8px; resize:vertical;" placeholder="選檔自動產出 data:image/png;base64,... ，或貼上 Data-URI 點擊「還原下載」"></textarea>
      <div id="tb-du-img-wrap" class="hidden" style="margin-top:8px; text-align:center;">
        <img id="tb-du-img" alt="Data-URI 預覽" style="max-width:100%; max-height:220px; border-radius:6px; border:1px solid var(--border-crisp);" />
      </div>
    </div>

    <!-- 28. PDF 斷行智慧修復・全半形轉換・行去重排序（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="text-clean">
      <div class="tb-controls-row">
        <button type="button" id="tb-tc-join" class="btn btn-primary btn-sm">智慧修復 PDF 斷行</button>
        <button type="button" id="tb-tc-half" class="btn btn-subtle btn-sm">全形英數 → 半形</button>
        <button type="button" id="tb-tc-full" class="btn btn-subtle btn-sm">半形英數 → 全形</button>
        <button type="button" id="tb-tc-dedupe" class="btn btn-subtle btn-sm">去除重複行</button>
        <button type="button" id="tb-tc-sort-asc" class="btn btn-ghost btn-sm">排序 A→Z</button>
        <button type="button" id="tb-tc-sort-desc" class="btn btn-ghost btn-sm">排序 Z→A</button>
        <button type="button" id="tb-tc-copy" class="btn btn-ghost btn-sm">複製結果</button>
      </div>
      <textarea id="tb-tc-text" rows="10" class="text-input" style="width:100%; margin-top:8px; resize:vertical;" placeholder="貼上從 PDF 複製而出現多餘換行的文字，或要進行行去重／全半形整理的名單…"></textarea>
      <div id="tb-tc-status" class="tb-hint" style="margin-top:6px;">支援中文無縫接合、英文跨行連字號癒合與保留空行段落（0% VPS）。</div>
    </div>

    <!-- 29. 影音碼率・儲存容量・印刷 DPI 換算機（0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="unit-calc">
      <div class="admin-grid-2">
        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">影片目標體積碼率估算器</strong>
          <div class="form-grid" style="margin-top:8px;">
            <label class="field-label">片長（秒）<input id="tb-uc-dur" type="number" min="1" value="120" class="text-input mono" /></label>
            <label class="field-label">目標大小（MB）<input id="tb-uc-mb" type="number" min="1" step="0.5" value="25" class="text-input mono" /></label>
            <label class="field-label">音訊碼率（kbps）<input id="tb-uc-aud" type="number" min="0" max="320" value="96" class="text-input mono" /></label>
          </div>
          <div id="tb-uc-vid-out" class="tb-hint mono" style="margin-top:8px;"></div>
        </div>
        <div class="sub-panel" style="margin-bottom:0;">
          <strong style="font-size:13px;">像素 ↔ 印刷尺寸（DPI）與容量換算</strong>
          <div class="form-grid" style="margin-top:8px;">
            <label class="field-label">寬 (px)<input id="tb-uc-pxw" type="number" min="1" value="2480" class="text-input mono" /></label>
            <label class="field-label">高 (px)<input id="tb-uc-pxh" type="number" min="1" value="3508" class="text-input mono" /></label>
            <label class="field-label">DPI<input id="tb-uc-dpi" type="number" min="72" max="1200" value="300" class="text-input mono" /></label>
          </div>
          <div id="tb-uc-dpi-out" class="tb-hint mono" style="margin-top:8px;"></div>
          <div style="display:flex; gap:6px; align-items:center; margin-top:10px;">
            <input id="tb-uc-size" type="number" min="0" value="100" class="text-input mono" style="width:110px;" />
            <select id="tb-uc-unit" class="select-input select-sm">
              <option value="1048576" selected>MiB (MB)</option>
              <option value="1073741824">GiB (GB)</option>
              <option value="1024">KiB (KB)</option>
              <option value="1">Bytes</option>
            </select>
          </div>
          <div id="tb-uc-cap-out" class="tb-hint mono" style="margin-top:6px;"></div>
        </div>
      </div>
    </div>

    <!-- 30. 智慧純色去背透明化魔術棒（BFS 連通去背／印章簽名秒變透明 PNG，0% VPS CPU） -->
    <div class="tb-pane hidden" data-tb-pane="bg-remove">
      <div class="tb-controls-row">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇圖片（白底簽名／印章／Logo）
          <input type="file" id="tb-bg-input" accept="image/png,image/jpeg,image/webp,image/bmp" hidden />
        </label>
        <label style="font-size:12px; color:var(--ink-muted);">
          去背色 <input type="color" id="tb-bg-color" value="#ffffff" style="width:30px; height:24px; border:none; vertical-align:middle; cursor:pointer;" />
        </label>
        <select id="tb-bg-mode" class="select-input select-sm" aria-label="去背模式">
          <option value="flood" selected>邊緣連通（保護主體內部白色）</option>
          <option value="global">全圖同色（適合簽名／紅印章內圈）</option>
        </select>
        <label style="font-size:12px; color:var(--ink-muted);">
          容差 <span id="tb-bg-tol-val" class="mono">34</span>
          <input type="range" id="tb-bg-tol" min="4" max="120" value="34" style="vertical-align:middle;" />
        </label>
        <label style="font-size:12px; color:var(--ink-muted);">
          羽化 <span id="tb-bg-fea-val" class="mono">14</span>
          <input type="range" id="tb-bg-fea" min="0" max="40" value="14" style="vertical-align:middle;" />
        </label>
        <button type="button" id="tb-bg-dl" class="btn btn-primary btn-sm" disabled>下載透明 .PNG</button>
      </div>
      <div id="tb-bg-status" class="tb-hint">提示：點擊下方預覽圖任意背景像素即可吸取目標去背色，適合白紙拍簽名／印章秒做透明 PNG（0% VPS）。</div>
      <div class="tb-canvas-wrap" style="margin-top:8px; text-align:center;">
        <canvas id="tb-bg-canvas" class="hidden tb-checkerboard-canvas" style="max-width:100%; max-height:420px; border-radius:8px; cursor:crosshair; border:1px solid var(--border-crisp);"></canvas>
      </div>
    </div>

    <!-- 31. 本地 AES-256-GCM 端對端檔案加密／解密保險箱 -->
    <div class="tb-pane hidden" data-tb-pane="file-vault">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇檔案（任意格式或 .lbxenc）
          <input type="file" id="tb-vault-input" hidden />
        </label>
        <input type="password" id="tb-vault-pw" class="text-input" placeholder="輸入加密／解密密碼（至少 4 字元）" autocomplete="new-password" style="flex:1 1 200px; min-width:0;" />
        <button type="button" id="tb-vault-enc" class="btn btn-primary btn-sm" disabled>AES-256 加密 (.lbxenc)</button>
        <button type="button" id="tb-vault-dec" class="btn btn-subtle btn-sm" disabled>解密還原原檔</button>
      </div>
      <div id="tb-vault-status" class="tb-hint">採用瀏覽器原生 Web Crypto（PBKDF2-SHA256 20 萬次迭代＋AES-256-GCM 含標頭驗證），檔案與密碼絕不離開裝置（0% VPS）。</div>
    </div>

    <!-- 32. 本地零上傳螢幕／視窗錄影機 -->
    <div class="tb-pane hidden" data-tb-pane="screen-rec">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="inline-check">
          <input type="checkbox" id="tb-srec-audio" />
          <span>同時錄製分頁／系統音訊</span>
        </label>
        <button type="button" id="tb-srec-start" class="btn btn-primary btn-sm">開始錄製螢幕</button>
        <button type="button" id="tb-srec-stop" class="btn btn-danger btn-sm" disabled>停止錄製</button>
        <button type="button" id="tb-srec-dl" class="btn btn-subtle btn-sm" disabled>下載錄影 (.WEBM)</button>
        <span id="tb-srec-timer" class="mono" style="font-size:13px; color:var(--ink-secondary);">00:00</span>
      </div>
      <div id="tb-srec-status" class="tb-hint">免裝 OBS 直接於瀏覽器錄製螢幕／視窗／分頁示範影片（0% VPS），錄完可下載或拉至主工作台轉 MP4／GIF。</div>
      <video id="tb-srec-video" class="hidden" controls playsinline style="margin-top:8px; max-width:100%; max-height:360px; border-radius:8px; border:1px solid var(--border-crisp);"></video>
    </div>

    <!-- 33. 社群／電商多尺寸一鍵裁切打包（Social Kit ZIP） -->
    <div class="tb-pane hidden" data-tb-pane="social-kit">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇 1 張主視覺原圖
          <input type="file" id="tb-sk-input" accept="image/*" hidden />
        </label>
        <select id="tb-sk-fmt" class="select-input select-sm">
          <option value="jpg" selected>輸出 JPG（高相容）</option>
          <option value="webp">輸出 WebP（更輕量）</option>
          <option value="png">輸出 PNG（無損）</option>
        </select>
        <button type="button" id="tb-sk-run" class="btn btn-primary btn-sm" disabled>一鍵裁切並打包 .ZIP</button>
      </div>
      <div id="tb-sk-checks" class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap;"></div>
      <div id="tb-sk-status" class="tb-hint">選取 1 張照片即可自動置中無變形裁切為 YouTube / IG / Reels / OG 分享圖與頭像，一次打包下載（0% VPS）。</div>
    </div>

    <!-- 34. .env / JSON / Docker YAML / Query 設定檔離線互轉 -->
    <div class="tb-pane hidden" data-tb-pane="config-conv">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <select id="tb-cfg-from" class="select-input select-sm" aria-label="來源設定格式">
          <option value="env" selected>來源：.env（KEY=VALUE）</option>
          <option value="json">來源：JSON 物件</option>
          <option value="yaml-env">來源：Docker Compose YAML</option>
          <option value="query">來源：URL Query（a=1&amp;b=2）</option>
        </select>
        <span style="color:var(--ink-muted);">→</span>
        <select id="tb-cfg-to" class="select-input select-sm" aria-label="目標設定格式">
          <option value="json" selected>輸出：JSON 物件</option>
          <option value="env">輸出：.env（KEY=VALUE）</option>
          <option value="yaml-env">輸出：Docker Compose YAML</option>
          <option value="query">輸出：URL Query</option>
        </select>
        <label class="inline-check">
          <input type="checkbox" id="tb-cfg-sort" />
          <span>按鍵名 A→Z 排序</span>
        </label>
        <button type="button" id="tb-cfg-run" class="btn btn-primary btn-sm">立即轉換</button>
        <button type="button" id="tb-cfg-copy" class="btn btn-ghost btn-sm">複製結果</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-cfg-in" rows="7" class="text-input mono" placeholder="PORT=8000&#10;ADMIN_ENABLED=true&#10;APP_SECRET_KEY=my-secret-value"></textarea>
        <textarea id="tb-cfg-out" rows="7" class="text-input mono" readonly placeholder="轉換結果顯示於此（100% 本機執行，絕不傳送機密 .env 至伺服器）"></textarea>
      </div>
      <div id="tb-cfg-status" class="tb-hint">專為開發者與自架管理員設計：離線轉換 .env、JSON、Docker Compose environment 與 Query 參數（0% VPS）。</div>
    </div>

    <!-- 35. 離線標準條碼產生器（Code 128-B / EAN-13，純向量 SVG + 高解析 PNG） -->
    <div class="tb-pane hidden" data-tb-pane="barcode-gen">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <select id="tb-bc-type" class="select-input select-sm" aria-label="條碼標準">
          <option value="code128" selected>Code 128-B（物流單號／SKU／資產編號）</option>
          <option value="ean13">EAN-13（商品國際條碼／ISBN-13）</option>
        </select>
        <input type="text" id="tb-bc-val" class="text-input mono" style="flex:1; min-width:200px;" value="LITEBOX-2026" placeholder="輸入英數編號或 12/13 位 EAN 數字" />
        <select id="tb-bc-scale" class="select-input select-sm" aria-label="條碼粗細倍數">
          <option value="2" selected>標準寬度 2x</option>
          <option value="3">高清列印 3x</option>
          <option value="4">超大標籤 4x</option>
        </select>
        <label class="inline-check">
          <input type="checkbox" id="tb-bc-showtext" checked />
          <span>顯示底部文字</span>
        </label>
        <button type="button" id="tb-bc-dl-svg" class="btn btn-subtle btn-sm">下載 .SVG</button>
        <button type="button" id="tb-bc-dl-png" class="btn btn-primary btn-sm">下載高清 .PNG</button>
      </div>
      <div id="tb-bc-preview" style="margin-top:10px; padding:16px; background:#ffffff; border:1px solid var(--border-crisp); border-radius:8px; text-align:center; overflow-x:auto;"></div>
      <div id="tb-bc-status" class="tb-hint">依循 ISO/IEC 15417（Code 128）與 ISO/IEC 15420（EAN-13）純瀏覽器即時產生，自動補算 EAN 檢核碼（0% VPS）。</div>
    </div>

    <!-- 36. JSON 深度語意比對（忽略鍵序）與 TypeScript / Python 型別產生器 -->
    <div class="tb-pane hidden" data-tb-pane="json-studio">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <button type="button" id="tb-js-diff" class="btn btn-primary btn-sm">語意比對（左右 JSON）</button>
        <button type="button" id="tb-js-ts" class="btn btn-subtle btn-sm">左側 → TypeScript Interface</button>
        <button type="button" id="tb-js-py" class="btn btn-subtle btn-sm">左側 → Python Dataclass</button>
        <button type="button" id="tb-js-paths" class="btn btn-subtle btn-sm">左側 → 扁平化路徑</button>
        <input type="text" id="tb-js-root" class="text-input mono" style="width:140px;" value="ApiPayload" placeholder="根型別名稱" aria-label="根型別名稱" />
        <button type="button" id="tb-js-copy" class="btn btn-ghost btn-sm">複製輸出</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-js-left" rows="6" class="text-input mono" placeholder='左側（舊版／來源 JSON），例：{"id":1,"name":"LiteBox","tags":["pdf","local"]}'></textarea>
        <textarea id="tb-js-right" rows="6" class="text-input mono" placeholder='右側（新版 JSON，比對時填寫；忽略鍵序與縮排差異）'></textarea>
      </div>
      <textarea id="tb-js-out" rows="7" class="text-input mono" style="margin-top:8px;" readonly placeholder="語意差異報告、TypeScript interface、Python @dataclass 或 JSON 扁平路徑將顯示於此（0% VPS）。"></textarea>
      <div id="tb-js-status" class="tb-hint">即使 JSON 鍵順序顛倒或壓成單行也能精準比出新增／刪除／變更欄位，私密 API 回應絕不外傳（0% VPS）。</div>
    </div>

    <!-- 37. 萬用表格互轉工坊（Excel TSV / CSV / Markdown 表格 / HTML / JSON / SQL INSERT） -->
    <div class="tb-pane hidden" data-tb-pane="table-forge">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <select id="tb-tf-to" class="select-input select-sm" aria-label="表格輸出格式">
          <option value="markdown" selected>轉為 Markdown 表格（GitHub / Notion）</option>
          <option value="json">轉為 JSON 物件陣列（自動辨識數字）</option>
          <option value="html">轉為乾淨 HTML 表格</option>
          <option value="sql">轉為 SQL INSERT 語句</option>
          <option value="csv">轉為標準 CSV（含 Excel UTF-8 BOM 下載）</option>
          <option value="tsv">轉為 Excel 貼上用 TSV</option>
        </select>
        <input type="text" id="tb-tf-sqlname" class="text-input mono" style="width:130px;" value="records" placeholder="SQL 資料表名" aria-label="SQL 資料表名稱" />
        <button type="button" id="tb-tf-run" class="btn btn-primary btn-sm">自動偵測並轉換</button>
        <button type="button" id="tb-tf-copy" class="btn btn-ghost btn-sm">複製結果</button>
        <button type="button" id="tb-tf-dl" class="btn btn-subtle btn-sm">下載檔案</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-tf-in" rows="7" class="text-input mono" placeholder="直接從 Excel / Google Sheets 複製貼上，或貼上 CSV / Markdown 表格：&#10;品名,單價,數量&#10;美式咖啡,95,2&#10;拿鐵,120,1"></textarea>
        <textarea id="tb-tf-out" rows="7" class="text-input mono" readonly placeholder="轉換結果顯示於此（100% 離線本機處理，不傳送公司報表至伺服器）"></textarea>
      </div>
      <div id="tb-tf-status" class="tb-hint">支援從 Excel 複製貼上 TSV、標準 CSV 與 Markdown 表格雙向互轉，下載 CSV 自動補上 UTF-8 BOM 確保臺灣 Excel 零亂碼（0% VPS）。</div>
    </div>

    <!-- 38. 照片無裁切補邊相框／模糊延伸背景／拍立得卡片 -->
    <div class="tb-pane hidden" data-tb-pane="border-frame">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇 1 張照片
          <input type="file" id="tb-bf-input" accept="image/*" hidden />
        </label>
        <select id="tb-bf-ratio" class="select-input select-sm" aria-label="相框畫布比例">
          <option value="1080x1080" selected>IG 正方形 1:1（1080×1080）</option>
          <option value="1080x1350">IG 直式 4:5（1080×1350）</option>
          <option value="1080x1440">拍立得卡片 3:4（1080×1440）</option>
          <option value="1920x1080">寬螢幕 16:9（1920×1080）</option>
        </select>
        <select id="tb-bf-bg" class="select-input select-sm" aria-label="背景風格">
          <option value="white" selected>純白藝廊相框</option>
          <option value="cream">暖米白拍立得相紙</option>
          <option value="dark">極致霧黑相框</option>
          <option value="blur">原圖高斯模糊延伸背景</option>
        </select>
        <select id="tb-bf-pad" class="select-input select-sm" aria-label="留白寬度">
          <option value="0.04">窄邊 4%</option>
          <option value="0.08" selected>標準留白 8%</option>
          <option value="0.14">大氣藝廊 14%</option>
        </select>
        <input type="text" id="tb-bf-caption" class="text-input" style="min-width:170px; flex:1;" maxlength="60" placeholder="底部拍立得字幕（選填，如 Taipei · 2026）" />
        <button type="button" id="tb-bf-dl" class="btn btn-primary btn-sm" disabled>下載無裁切卡片 (.JPG)</button>
      </div>
      <div style="margin-top:10px; text-align:center;">
        <canvas id="tb-bf-canvas" class="hidden" style="max-width:100%; max-height:420px; border-radius:8px; border:1px solid var(--border-crisp);"></canvas>
      </div>
      <div id="tb-bf-status" class="tb-hint">完整保留整張照片不裁掉邊角，自動以純色／暖白相紙或高斯模糊延伸填滿目標社群比例（0% VPS）。</div>
    </div>

    <!-- 39. 繁中盤古之白・全形標點校正・AI 貼文淨化排版器 -->
    <div class="tb-pane hidden" data-tb-pane="zh-typeset">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="inline-check"><input type="checkbox" id="tb-zh-pangu" checked /><span>中英數間補盤古空白</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-zh-punct" checked /><span>半形標點轉繁中全形（護網址／小數）</span></label>
        <label class="inline-check"><input type="checkbox" id="tb-zh-stripmd" checked /><span>清除 AI Markdown 記號（適合貼 LINE/Word）</span></label>
        <button type="button" id="tb-zh-run" class="btn btn-primary btn-sm">一鍵自動排版</button>
        <button type="button" id="tb-zh-copy" class="btn btn-ghost btn-sm">複製乾淨貼文</button>
      </div>
      <div class="admin-grid-2" style="margin-top:8px;">
        <textarea id="tb-zh-in" rows="7" class="text-input" placeholder="貼上從 ChatGPT / Gemini / Claude 或網頁複製的中文草稿：&#10;### 使用LiteBox指南&#10;- 支援**PDF轉Word**,速度很快(實測3.14秒)!&#10;- 網址: https://example.com/a?x=1"></textarea>
        <textarea id="tb-zh-out" rows="7" class="text-input" readonly placeholder="自動整理好的繁體中文乾淨文字將顯示於此（100% 離線不傳送草稿）"></textarea>
      </div>
      <div id="tb-zh-status" class="tb-hint">自動保護網址與數字小數點，一鍵將中英夾雜與 AI Markdown 草稿整理成出版級繁中排版（0% VPS）。</div>
    </div>

    <!-- 40. Before / After 前後對比圖產生器 -->
    <div class="tb-pane hidden" data-tb-pane="ab-compare">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇 Before 圖（修改前）
          <input type="file" id="tb-ab-a" accept="image/*" hidden />
        </label>
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇 After 圖（修改後）
          <input type="file" id="tb-ab-b" accept="image/*" hidden />
        </label>
        <select id="tb-ab-mode" class="select-input select-sm" aria-label="對比版型">
          <option value="side" selected>左右並排（1440×900）</option>
          <option value="stack">上下對比（1080×1350）</option>
        </select>
        <input type="text" id="tb-ab-la" class="text-input" style="width:105px;" value="修改前" maxlength="20" aria-label="第一張標籤" />
        <input type="text" id="tb-ab-lb" class="text-input" style="width:105px;" value="修改後" maxlength="20" aria-label="第二張標籤" />
        <button type="button" id="tb-ab-dl" class="btn btn-primary btn-sm" disabled>下載對比圖 (.JPG)</button>
      </div>
      <div style="margin-top:10px; text-align:center;">
        <canvas id="tb-ab-canvas" class="hidden" style="max-width:100%; max-height:420px; border-radius:8px; border:1px solid var(--border-crisp);"></canvas>
      </div>
      <div id="tb-ab-status" class="tb-hint">挑選前後兩張照片即可自動等比置中對齊、加上清晰膠囊標籤與分隔線，適合修圖／裝潢／產品改版展示（0% VPS）。</div>
    </div>

    <!-- 41. 離線 2FA TOTP 驗證碼計算／除錯器 -->
    <div class="tb-pane hidden" data-tb-pane="totp-auth">
      <div class="tb-controls-row" style="flex-wrap:wrap;">
        <input type="text" id="tb-totp-secret" class="text-input mono" style="flex:1; min-width:240px;" placeholder="貼入 Base32 密鑰（如 JBSWY3DPEHPK3PXP）或 otpauth://totp/... 連結" aria-label="TOTP 密鑰或 otpauth 連結" autocomplete="off" spellcheck="false" />
        <select id="tb-totp-digits" class="select-input select-sm" aria-label="驗證碼位數">
          <option value="6" selected>6 位數（標準）</option>
          <option value="8">8 位數</option>
        </select>
        <select id="tb-totp-period" class="select-input select-sm" aria-label="更新週期">
          <option value="30" selected>每 30 秒</option>
          <option value="60">每 60 秒</option>
        </select>
        <button type="button" id="tb-totp-gen" class="btn btn-subtle btn-sm">隨機測試密鑰</button>
      </div>
      <div style="margin-top:12px; padding:16px; border:1px solid var(--border-crisp); border-radius:10px; background:var(--bg-recessed); display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px;">
        <div>
          <div style="font-size:12px; color:var(--ink-muted);" id="tb-totp-meta">請貼入密鑰或按「隨機測試密鑰」體驗即時倒數計算</div>
          <div id="tb-totp-code" class="mono" style="font-size:32px; font-weight:700; letter-spacing:4px; margin-top:4px; color:var(--ink-primary);">--- ---</div>
          <div id="tb-totp-next" class="mono" style="font-size:12px; color:var(--ink-muted); margin-top:4px;"></div>
        </div>
        <div style="display:flex; flex-direction:column; align-items:flex-end; gap:8px;">
          <span id="tb-totp-countdown" class="badge badge-local mono">-- s</span>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button type="button" id="tb-totp-copy" class="btn btn-primary btn-sm" disabled>複製驗證碼</button>
            <button type="button" id="tb-totp-copy-uri" class="btn btn-subtle btn-sm" disabled>複製 otpauth URI</button>
          </div>
        </div>
      </div>
      <div id="tb-totp-status" class="tb-hint">純前端實作 RFC 6238 HMAC-SHA1，內網 HTTP 亦完全可用，2FA 密鑰絕不傳送至任何伺服器也不寫入 localStorage（0% VPS）。</div>
    </div>

    <!-- 42. WCAG 2.1 無障礙色彩對比度檢測・CSS 漸層工坊 -->
    <div class="tb-pane hidden" data-tb-pane="color-wcag">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px;">
          文字色
          <input type="color" id="tb-wcag-fg-pick" value="#1d4ed8" aria-label="文字色選擇器" style="width:36px; height:32px; border:1px solid var(--border-crisp); border-radius:6px; padding:2px; cursor:pointer;" />
          <input type="text" id="tb-wcag-fg" class="text-input mono" value="#1d4ed8" style="width:94px;" maxlength="7" aria-label="文字色 HEX" />
        </label>
        <button type="button" id="tb-wcag-swap" class="btn btn-subtle btn-sm">⇄ 互換</button>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px;">
          背景色
          <input type="color" id="tb-wcag-bg-pick" value="#ffffff" aria-label="背景色選擇器" style="width:36px; height:32px; border:1px solid var(--border-crisp); border-radius:6px; padding:2px; cursor:pointer;" />
          <input type="text" id="tb-wcag-bg" class="text-input mono" value="#ffffff" style="width:94px;" maxlength="7" aria-label="背景色 HEX" />
        </label>
        <button type="button" id="tb-wcag-fix" class="btn btn-primary btn-sm">一鍵修正至 AA (4.5:1)</button>
      </div>
      <div id="tb-wcag-preview" style="margin-top:10px; padding:16px 18px; border-radius:10px; border:1px solid var(--border-crisp); background:#ffffff; color:#1d4ed8;">
        <div style="font-size:20px; font-weight:700;">無障礙大字標題預覽（18pt / 14pt 粗體）</div>
        <div style="font-size:14px; margin-top:4px;">這是一段標準內文字級預覽：輕匣 LiteBox 協助你確認網頁按鈕與字體清晰可讀。</div>
      </div>
      <div id="tb-wcag-badges" class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; gap:8px;"></div>
      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:14px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">CSS 漸層工坊</strong>
        <select id="tb-grad-type" class="select-input select-sm" aria-label="漸層類型">
          <option value="linear" selected>線性漸層 linear</option>
          <option value="radial">放射漸層 radial</option>
        </select>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:12px;">
          角度 <span id="tb-grad-angle-val" class="mono">135°</span>
          <input type="range" id="tb-grad-angle" min="0" max="360" value="135" style="width:100px;" />
        </label>
        <input type="color" id="tb-grad-c1" value="#1d4ed8" aria-label="漸層色 1" style="width:34px; height:30px; border:1px solid var(--border-crisp); border-radius:6px; padding:2px;" />
        <input type="color" id="tb-grad-c2" value="#7c3aed" aria-label="漸層色 2" style="width:34px; height:30px; border:1px solid var(--border-crisp); border-radius:6px; padding:2px;" />
        <button type="button" id="tb-grad-copy" class="btn btn-subtle btn-sm">複製 CSS</button>
      </div>
      <div id="tb-grad-swatch" style="margin-top:8px; height:64px; border-radius:10px; border:1px solid var(--border-crisp);"></div>
      <div id="tb-grad-css" class="mono tb-hint" style="margin-top:6px;"></div>
    </div>

    <!-- 43. 離線手寫透明簽名板・傳統電子紅章工坊 -->
    <div class="tb-pane hidden" data-tb-pane="sig-stamp">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">手寫透明簽名板</strong>
        <select id="tb-sig-color" class="select-input select-sm" aria-label="筆墨顏色">
          <option value="#0f172a" selected>經典墨黑</option>
          <option value="#1d4ed8">鋼筆深藍</option>
          <option value="#b91c1c">朱砂紅墨</option>
        </select>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:12px;">
          筆寬 <input type="range" id="tb-sig-width" min="2" max="10" value="4" style="width:84px;" />
        </label>
        <button type="button" id="tb-sig-clear" class="btn btn-subtle btn-sm">清空重簽</button>
        <button type="button" id="tb-sig-dl" class="btn btn-primary btn-sm">裁切透明背景下載 (.PNG)</button>
      </div>
      <div style="margin-top:8px; border:1px dashed var(--border-strong); border-radius:10px; background:#ffffff; touch-action:none; overflow:hidden;">
        <canvas id="tb-sig-canvas" width="760" height="220" style="width:100%; height:190px; display:block; cursor:crosshair;"></canvas>
      </div>
      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:14px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">傳統電子紅章工坊</strong>
        <select id="tb-seal-style" class="select-input select-sm" aria-label="印章版型">
          <option value="square" selected>傳統方形私章（右起直排 2×2）</option>
          <option value="round">圓形公司／核准章</option>
          <option value="rect">橫式收訖／核准日期章</option>
        </select>
        <input type="text" id="tb-seal-text" class="text-input" style="width:150px;" value="王小明印" maxlength="12" aria-label="印章文字" />
        <input type="text" id="tb-seal-date" class="text-input mono" style="width:125px;" value="2026.12.05" maxlength="18" placeholder="選填日期" aria-label="印章日期" />
        <button type="button" id="tb-seal-dl" class="btn btn-primary btn-sm">下載透明紅章 (.PNG)</button>
      </div>
      <div style="margin-top:10px; display:flex; align-items:center; gap:14px; flex-wrap:wrap;">
        <canvas id="tb-seal-canvas" width="360" height="360" style="width:150px; height:auto; border:1px dashed var(--border-crisp); border-radius:8px; background:var(--bg-recessed);"></canvas>
        <div id="tb-seal-status" class="tb-hint" style="flex:1; min-width:200px;">透明底 PNG 簽名與電子紅章可直接匯入「PDF 工具箱 → 電子簽名／蓋章」或 Word 文件，筆跡絕不離開你的裝置（0% VPS）。</div>
      </div>
    </div>

    <!-- 44. 離線日期區間・工作天・全球時區・工時加總計算器 -->
    <div class="tb-pane hidden" data-tb-pane="date-calc">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px;">
          起日 <input type="date" id="tb-dc-start" class="text-input" style="width:150px;" />
        </label>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px;">
          迄日 <input type="date" id="tb-dc-end" class="text-input" style="width:150px;" />
        </label>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px;">
          起日加減工作天 <input type="number" id="tb-dc-bdays" class="text-input mono" style="width:84px;" value="15" min="-5000" max="5000" />
        </label>
        <button type="button" id="tb-dc-today" class="btn btn-subtle btn-sm">重設今天</button>
      </div>
      <div id="tb-dc-summary" style="margin-top:10px; padding:12px 14px; border-radius:10px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:13px; line-height:1.7;"></div>
      <div class="tb-controls-row" style="margin-top:12px; align-items:flex-start; flex-wrap:wrap;">
        <div style="flex:1; min-width:240px;">
          <label class="field-label" for="tb-dc-durations">工時／影片片長加總（每行一筆，支援 HH:MM:SS、MM:SS、1.5h、45m）</label>
          <textarea id="tb-dc-durations" class="text-input mono" rows="4" placeholder="01:25:30&#10;42:15&#10;1.5h&#10;35m">01:25:30
42:15
1.5h
35m</textarea>
          <div id="tb-dc-dur-out" class="tb-hint mono" style="margin-top:6px;"></div>
        </div>
        <div style="flex:1; min-width:240px;">
          <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:4px;">
            <span class="field-label" style="margin:0;">全球主要時區即時對照</span>
            <button type="button" id="tb-dc-copy-tz" class="btn btn-ghost btn-sm">複製時區表</button>
          </div>
          <div id="tb-dc-clocks" class="mono" style="padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>
        </div>
      </div>
    </div>

    <!-- 45. 離線電子名片 vCard (.VCF) 與行事曆邀請 (.ICS) 產生器 -->
    <div class="tb-pane hidden" data-tb-pane="card-ics">
      <div class="tb-controls-row" style="align-items:flex-start; flex-wrap:wrap; gap:14px;">
        <div style="flex:1; min-width:260px; padding:12px; border:1px solid var(--border-crisp); border-radius:10px; background:var(--bg-recessed);">
          <strong style="font-size:13px;">電子名片 vCard 3.0 (.VCF)</strong>
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-top:8px;">
            <input type="text" id="tb-vcf-name" class="text-input" placeholder="姓名（必填）" value="王小明" aria-label="聯絡人姓名" />
            <input type="text" id="tb-vcf-org" class="text-input" placeholder="公司／組織" value="輕匣科技" aria-label="公司名稱" />
            <input type="text" id="tb-vcf-title" class="text-input" placeholder="職稱" value="產品經理" aria-label="職稱" />
            <input type="text" id="tb-vcf-phone" class="text-input mono" placeholder="行動電話" value="+886-912-345-678" aria-label="電話" />
            <input type="email" id="tb-vcf-email" class="text-input mono" placeholder="Email" value="ming@example.com" aria-label="電子郵件" />
            <input type="url" id="tb-vcf-url" class="text-input mono" placeholder="網站連結" value="https://example.com" aria-label="網站連結" />
          </div>
          <div style="display:flex; gap:8px; margin-top:10px; flex-wrap:wrap;">
            <button type="button" id="tb-vcf-dl" class="btn btn-primary btn-sm">下載聯絡人名片 (.VCF)</button>
            <button type="button" id="tb-vcf-copy" class="btn btn-subtle btn-sm">複製 vCard 原始碼</button>
          </div>
        </div>

        <div style="flex:1; min-width:260px; padding:12px; border:1px solid var(--border-crisp); border-radius:10px; background:var(--bg-recessed);">
          <strong style="font-size:13px;">會議／活動行事曆邀請 (.ICS)</strong>
          <div style="display:flex; flex-direction:column; gap:8px; margin-top:8px;">
            <input type="text" id="tb-ics-title" class="text-input" placeholder="會議／活動標題（必填）" value="專案進度同步會議" aria-label="活動標題" />
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
              <input type="datetime-local" id="tb-ics-start" class="text-input mono" aria-label="開始時間" />
              <input type="datetime-local" id="tb-ics-end" class="text-input mono" aria-label="結束時間" />
            </div>
            <input type="text" id="tb-ics-loc" class="text-input" placeholder="地點或線上會議連結" value="線上會議室" aria-label="活動地點" />
            <input type="text" id="tb-ics-desc" class="text-input" placeholder="議程或備註" value="確認本季交付時程與重點項目" aria-label="活動備註" />
          </div>
          <div style="display:flex; gap:8px; margin-top:10px; flex-wrap:wrap;">
            <button type="button" id="tb-ics-dl" class="btn btn-primary btn-sm">下載行事曆檔 (.ICS)</button>
            <button type="button" id="tb-ics-copy" class="btn btn-subtle btn-sm">複製 ICS 原始碼</button>
          </div>
        </div>
      </div>
      <div class="tb-hint" style="margin-top:8px;">支援 iPhone / Android / Google Calendar / Apple 行事曆 / Outlook 雙擊匯入，私人聯絡資訊與會議行程絕不上傳伺服器（0% VPS）。</div>
    </div>

    <!-- 46. IPv4 CIDR 子網路・Linux chmod 權限・BigInt 大數進制計算器 -->
    <div class="tb-pane hidden" data-tb-pane="net-chmod">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">IPv4 CIDR 子網路</strong>
        <input type="text" id="tb-cidr-in" class="text-input mono" style="width:200px;" value="192.168.1.42/24" placeholder="例：10.0.0.1/22" aria-label="IPv4 CIDR 輸入" />
        <button type="button" id="tb-cidr-copy" class="btn btn-subtle btn-sm">複製網段摘要</button>
      </div>
      <div id="tb-cidr-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">Linux chmod 權限</strong>
        <input type="text" id="tb-chmod-oct" class="text-input mono" style="width:86px;" value="600" maxlength="4" aria-label="chmod 八進位數值" />
        <button type="button" class="chip-btn" data-chmod-preset="600">0600 密鑰/DB</button>
        <button type="button" class="chip-btn" data-chmod-preset="700">0700 私密目錄</button>
        <button type="button" class="chip-btn" data-chmod-preset="644">0644 一般檔案</button>
        <button type="button" class="chip-btn" data-chmod-preset="755">0755 可執行腳本</button>
        <button type="button" id="tb-chmod-copy" class="btn btn-subtle btn-sm">複製指令</button>
      </div>
      <div id="tb-chmod-out" class="mono tb-hint" style="margin-top:6px;"></div>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">BigInt 任意大整數進制互轉</strong>
        <select id="tb-base-from" class="select-input select-sm" aria-label="輸入進位制">
          <option value="10" selected>十進位 (DEC)</option>
          <option value="16">十六進位 (HEX)</option>
          <option value="2">二進位 (BIN)</option>
          <option value="8">八進位 (OCT)</option>
        </select>
        <input type="text" id="tb-base-in" class="text-input mono" style="flex:1; min-width:180px;" value="65535" aria-label="整數輸入" />
      </div>
      <div id="tb-base-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>
    </div>

    <!-- 47. 離線報價單／請款單純淨列印產生器 -->
    <div class="tb-pane hidden" data-tb-pane="invoice-gen">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <select id="tb-inv-type" class="select-input select-sm" aria-label="單據類型">
          <option value="報價單 Quotation" selected>報價單 Quotation</option>
          <option value="請款單 Invoice">請款單 Invoice</option>
          <option value="收據 Receipt">收據 Receipt</option>
        </select>
        <input type="text" id="tb-inv-no" class="text-input mono" style="width:155px;" placeholder="單號（例 Q-2026-001）" aria-label="單據編號" />
        <input type="date" id="tb-inv-date" class="text-input" style="width:148px;" aria-label="開立日期" />
        <input type="date" id="tb-inv-due" class="text-input" style="width:148px;" aria-label="有效或到期日" />
        <select id="tb-inv-cur" class="select-input select-sm" aria-label="幣別">
          <option value="NT$" selected>NT$ 新臺幣</option>
          <option value="US$">US$ 美元</option>
          <option value="HK$">HK$ 港幣</option>
          <option value="¥">¥ 日圓</option>
        </select>
      </div>
      <div class="form-grid" style="margin-top:8px;">
        <div class="form-field">
          <label class="field-label" for="tb-inv-seller">賣方 / 開立單位（名稱、統編、聯絡）</label>
          <input id="tb-inv-seller" type="text" class="text-input" value="輕匣數位工作室" placeholder="公司或個人工作室名稱" />
          <div style="display:flex; gap:6px; margin-top:6px;">
            <input id="tb-inv-seller-tax" type="text" class="text-input mono" style="width:130px;" placeholder="統一編號" />
            <input id="tb-inv-seller-contact" type="text" class="text-input" style="flex:1;" placeholder="電話 / Email / 地址" />
          </div>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-inv-buyer">買方 / 客戶資訊</label>
          <input id="tb-inv-buyer" type="text" class="text-input" placeholder="客戶公司或聯絡人名稱" />
          <div style="display:flex; gap:6px; margin-top:6px;">
            <input id="tb-inv-buyer-tax" type="text" class="text-input mono" style="width:130px;" placeholder="客戶統編（選填）" />
            <input id="tb-inv-buyer-contact" type="text" class="text-input" style="flex:1;" placeholder="客戶窗口 / Email" />
          </div>
        </div>
      </div>
      <div class="form-field" style="margin-top:8px;">
        <label class="field-label" for="tb-inv-items">明細項目（每行一筆，格式：<code>項目名稱 | 數量 | 單位 | 單價</code>，亦支援直接貼入 Excel Tab 分隔）</label>
        <textarea id="tb-inv-items" class="text-input mono" rows="4" style="font-size:12px;">網站首頁響應式切版設計 | 1 | 式 | 18000
後端 API 整合與壓測優化 | 12 | 小時 | 1500
SSL 憑證與 1C1G VPS 部署設定 | 1 | 式 | 4000</textarea>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <label class="field-label" style="margin:0;">稅率 (%)</label>
        <input id="tb-inv-tax" type="number" class="text-input mono" style="width:72px;" min="0" max="30" step="0.5" value="5" />
        <label class="inline-check"><input type="checkbox" id="tb-inv-tax-inc" /><span>金額已含稅</span></label>
        <label class="field-label" style="margin:0;">折扣折讓</label>
        <input id="tb-inv-disc" type="number" class="text-input mono" style="width:96px;" min="0" step="100" value="0" />
        <input id="tb-inv-notes" type="text" class="text-input" style="flex:1; min-width:180px;" placeholder="匯款帳號、有效期限或付款條款備註（選填）" />
      </div>
      <div id="tb-inv-summary" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.7;"></div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap;">
        <button type="button" id="tb-inv-print" class="btn btn-primary btn-sm">列印 / 另存純淨 A4 PDF</button>
        <button type="button" id="tb-inv-dl" class="btn btn-subtle btn-sm">下載獨立 .HTML 單據</button>
        <button type="button" id="tb-inv-copy" class="btn btn-ghost btn-sm">複製文字明細（貼 LINE / Email）</button>
      </div>
    </div>

    <!-- 48. 專案目錄樹 ASCII 產生器＋檔案批次改名打包 ZIP -->
    <div class="tb-pane hidden" data-tb-pane="tree-rename">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇資料夾
          <input type="file" id="tb-tr-dir" webkitdirectory directory multiple hidden />
        </label>
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇多個檔案
          <input type="file" id="tb-tr-files" multiple hidden />
        </label>
        <input type="text" id="tb-tr-root" class="text-input mono" style="width:140px;" value="project/" placeholder="根目錄名稱" aria-label="目錄樹根節點名稱" />
        <label class="inline-check"><input type="checkbox" id="tb-tr-noise" checked /><span>隱藏 .git / node_modules</span></label>
        <button type="button" id="tb-tr-copy-tree" class="btn btn-primary btn-sm">複製目錄樹</button>
        <button type="button" id="tb-tr-copy-md" class="btn btn-subtle btn-sm">複製 Markdown</button>
      </div>
      <div class="form-grid" style="margin-top:8px;">
        <div class="form-field">
          <label class="field-label" for="tb-tr-paths">路徑／檔名清單（可直接貼入，或點上方選取資料夾／多檔自動帶入）</label>
          <textarea id="tb-tr-paths" class="text-input mono" rows="6" style="font-size:12px;">app/main.py
app/auth.py
app/converters/image_conv.py
static/app.js
static/toolbox.js
README.md</textarea>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-tr-tree-out">ASCII 目錄樹預覽 <span id="tb-tr-tree-stats" class="mono" style="color:var(--ink-muted);"></span></label>
          <textarea id="tb-tr-tree-out" class="text-input mono" rows="6" style="font-size:12px;" readonly></textarea>
        </div>
      </div>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">批次改名規則預覽＋本機打包 ZIP</strong>
        <input type="text" id="tb-rn-prefix" class="text-input mono" style="width:110px;" placeholder="前綴（選填）" aria-label="檔名前綴" />
        <input type="text" id="tb-rn-suffix" class="text-input mono" style="width:110px;" placeholder="後綴（選填）" aria-label="主檔名後綴" />
        <input type="text" id="tb-rn-find" class="text-input mono" style="width:110px;" placeholder="尋找字串" aria-label="尋找字串" />
        <input type="text" id="tb-rn-rep" class="text-input mono" style="width:110px;" placeholder="取代為" aria-label="取代為" />
        <label class="inline-check"><input type="checkbox" id="tb-rn-regex" /><span>Regex</span></label>
      </div>
      <div class="tb-controls-row" style="margin-top:6px; flex-wrap:wrap; align-items:center;">
        <select id="tb-rn-case" class="select-input select-sm" aria-label="大小寫格式">
          <option value="keep" selected>保留原大小寫</option>
          <option value="lower">全部小寫</option>
          <option value="upper">全部大寫</option>
          <option value="snake">snake_case</option>
          <option value="kebab">kebab-case</option>
        </select>
        <label class="inline-check"><input type="checkbox" id="tb-rn-num" /><span>自動補零流水號</span></label>
        <input type="text" id="tb-rn-ext" class="text-input mono" style="width:105px;" placeholder="統一副檔名" aria-label="統一副檔名" />
        <button type="button" id="tb-rn-zip" class="btn btn-primary btn-sm" disabled>批次改名並打包 ZIP（0% VPS）</button>
      </div>
      <div id="tb-rn-preview" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; max-height:170px; overflow:auto; line-height:1.7;"></div>
    </div>

    <!-- 49. 支票合約繁中／英文金融大寫金額＋羅馬數字雙向換算 -->
    <div class="tb-pane hidden" data-tb-pane="zh-money">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">支票／合約金融大寫金額</strong>
        <input type="text" id="tb-mon-in" class="text-input mono" style="flex:1; min-width:190px;" value="123456.78" placeholder="輸入金額（例 10050 或 123,456.78）" aria-label="金融金額數字輸入" />
        <select id="tb-mon-en-cur" class="select-input select-sm" aria-label="英文幣別單位">
          <option value="DOLLARS" selected>DOLLARS（美元／新臺幣通用）</option>
          <option value="NEW TAIWAN DOLLARS">NEW TAIWAN DOLLARS</option>
          <option value="HONG KONG DOLLARS">HONG KONG DOLLARS</option>
        </select>
      </div>
      <div style="margin-top:8px; padding:12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); display:grid; gap:8px;">
        <div>
          <div style="font-size:11px; color:var(--ink-muted);">繁體中文金融大寫（銀行支票／合約標準）</div>
          <div id="tb-mon-zh-out" style="font-size:18px; font-weight:700; color:var(--ink-primary); margin-top:2px;"></div>
        </div>
        <div>
          <div style="font-size:11px; color:var(--ink-muted);">英文合約／支票大寫</div>
          <div id="tb-mon-en-out" class="mono" style="font-size:12px; color:var(--ink-primary); margin-top:2px; word-break:break-word;"></div>
        </div>
        <div class="tb-controls-row" style="flex-wrap:wrap;">
          <button type="button" id="tb-mon-copy-zh" class="btn btn-primary btn-sm">複製繁中大寫</button>
          <button type="button" id="tb-mon-copy-en" class="btn btn-subtle btn-sm">複製英文大寫</button>
        </div>
      </div>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">羅馬數字雙向換算（1–3999）</strong>
        <input type="number" id="tb-rom-num" class="text-input mono" style="width:120px;" min="1" max="3999" value="2026" aria-label="阿拉伯數字" />
        <span class="mono" style="color:var(--ink-muted);">⇄</span>
        <input type="text" id="tb-rom-str" class="text-input mono" style="width:160px;" value="MMXXVI" placeholder="例：MMXXVI" aria-label="羅馬數字" />
        <span id="tb-rom-status" class="mono" style="font-size:12px; color:var(--ink-muted);"></span>
      </div>
    </div>

    <!-- 50. 離線資料統計分析（Mean/Median/Std/P95/P99/IQR）＋高清直方圖 PNG -->
    <div class="tb-pane hidden" data-tb-pane="data-stats">
      <div class="form-field">
        <label class="field-label" for="tb-st-input">貼入數值清單（支援 Excel 欄位換行、逗號、空格、$ 與 %，資料絕不上傳）</label>
        <textarea id="tb-st-input" class="text-input mono" rows="4" style="font-size:12px;">42, 48, 51, 53, 55, 57, 58, 60, 61, 63, 64, 65, 68, 72, 75, 81, 128</textarea>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <label class="field-label" for="tb-st-bins" style="margin:0;">分箱數（0＝自動）</label>
        <input id="tb-st-bins" type="number" class="text-input mono" style="width:74px;" min="0" max="20" value="0" />
        <button type="button" id="tb-st-copy" class="btn btn-subtle btn-sm">複製統計摘要</button>
        <button type="button" id="tb-st-dl-png" class="btn btn-primary btn-sm">下載直方圖 (.PNG)</button>
      </div>
      <div id="tb-st-metrics" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>
      <div class="tb-preview-box" style="margin-top:8px; background:var(--bg-recessed);">
        <canvas id="tb-st-canvas" width="720" height="280" style="max-width:100%; height:auto; display:block;"></canvas>
      </div>
    </div>

    <!-- 51. 離線萬用單位換算器（含臺灣坪與臺斤，即時全量對照） -->
    <div class="tb-pane hidden" data-tb-pane="unit-conv">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <select id="tb-uconv-group" class="select-input select-sm" aria-label="單位分類">
          <option value="area" selected>面積（坪 / m² / ft² / 公頃）</option>
          <option value="weight">重量（臺斤 / kg / g / lb / oz）</option>
          <option value="length">長度（mm / cm / m / 臺尺 / inch / ft / mi）</option>
          <option value="temp">溫度（°C / °F / K）</option>
          <option value="speed">速度（km/h / m/s / mph / knot）</option>
          <option value="volume">體積容量（mL / L / cup / fl oz / gal）</option>
        </select>
        <input type="text" id="tb-uconv-val" class="text-input mono" style="width:140px;" value="30" aria-label="輸入數值" />
        <select id="tb-uconv-unit" class="select-input select-sm" aria-label="來源單位"></select>
        <button type="button" id="tb-uconv-copy" class="btn btn-subtle btn-sm">複製完整對照表</button>
      </div>
      <div id="tb-uconv-grid" class="mono" style="margin-top:10px; display:grid; grid-template-columns:repeat(auto-fill, minmax(210px, 1fr)); gap:8px;"></div>
    </div>

    <!-- 52. 離線 cURL 轉 JS fetch / Python httpx 程式碼＋HTTP 狀態碼速查 -->
    <div class="tb-pane hidden" data-tb-pane="http-curl">
      <div class="form-field">
        <label class="field-label" for="tb-curl-in">貼入 cURL 指令（內含 Authorization / Cookie 皆 100% 留在本機，絕不上傳）</label>
        <textarea id="tb-curl-in" class="text-input mono" rows="4" style="font-size:12px;">curl -X POST 'https://api.example.com/v1/jobs' \
  -H 'Authorization: Bearer demo-token' \
  -H 'Content-Type: application/json' \
  -d '{"action":"compress","quality":80}'</textarea>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <select id="tb-curl-lang" class="select-input select-sm" aria-label="目標語言">
          <option value="fetch" selected>JavaScript (fetch API)</option>
          <option value="httpx">Python (httpx)</option>
        </select>
        <button type="button" id="tb-curl-copy" class="btn btn-primary btn-sm">複製轉換程式碼</button>
        <span id="tb-curl-meta" class="mono" style="font-size:12px; color:var(--ink-muted);"></span>
      </div>
      <textarea id="tb-curl-out" class="text-input mono" rows="7" style="margin-top:8px; font-size:12px;" readonly></textarea>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">HTTP 狀態碼速查</strong>
        <input type="search" id="tb-http-q" class="text-input" style="flex:1; min-width:180px;" placeholder="輸入狀態碼或關鍵字（例：413、429、503、限流、快取）…" aria-label="搜尋 HTTP 狀態碼" />
      </div>
      <div id="tb-http-list" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; max-height:175px; overflow:auto; line-height:1.75;"></div>
    </div>

    <!-- 53. 離線房貸本息／本金攤還表（含寬限期 CSV）＋定期定額複利試算 -->
    <div class="tb-pane hidden" data-tb-pane="loan-calc">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">房貸／信貸攤還試算</strong>
        <label class="field-label" style="margin:0;">總額(萬)</label>
        <input id="tb-loan-wan" type="number" class="text-input mono" style="width:92px;" min="1" max="50000" step="10" value="1000" aria-label="貸款金額萬元" />
        <label class="field-label" style="margin:0;">年利率(%)</label>
        <input id="tb-loan-rate" type="number" class="text-input mono" style="width:76px;" min="0" max="30" step="0.05" value="2.2" aria-label="年利率百分比" />
        <label class="field-label" style="margin:0;">年期</label>
        <input id="tb-loan-yrs" type="number" class="text-input mono" style="width:66px;" min="1" max="40" value="30" aria-label="貸款年期" />
        <label class="field-label" style="margin:0;">寬限(年)</label>
        <input id="tb-loan-grace" type="number" class="text-input mono" style="width:62px;" min="0" max="5" value="3" aria-label="寬限期年數" />
        <select id="tb-loan-method" class="select-input select-sm" aria-label="攤還方式">
          <option value="equal_payment" selected>本息平均攤還（月付固定）</option>
          <option value="equal_principal">本金平均攤還（總息較省）</option>
        </select>
        <button type="button" id="tb-loan-csv" class="btn btn-primary btn-sm">下載完整攤還表 (.CSV)</button>
      </div>
      <div id="tb-loan-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">定期定額複利試算</strong>
        <label class="field-label" style="margin:0;">起始本金</label>
        <input id="tb-cmp-init" type="number" class="text-input mono" style="width:105px;" min="0" step="10000" value="100000" aria-label="起始本金" />
        <label class="field-label" style="margin:0;">每月投入</label>
        <input id="tb-cmp-add" type="number" class="text-input mono" style="width:96px;" min="0" step="1000" value="10000" aria-label="每月投入" />
        <label class="field-label" style="margin:0;">年化(%)</label>
        <input id="tb-cmp-rate" type="number" class="text-input mono" style="width:72px;" min="-20" max="60" step="0.5" value="7" aria-label="預期年化報酬率" />
        <label class="field-label" style="margin:0;">年數</label>
        <input id="tb-cmp-yrs" type="number" class="text-input mono" style="width:64px;" min="1" max="60" value="20" aria-label="複利年數" />
      </div>
      <div id="tb-cmp-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>
    </div>

    <!-- 54. 離線圓形／圓角頭像與貼紙外環裁切器（透明 PNG / WebP，自動去 EXIF） -->
    <div class="tb-pane hidden" data-tb-pane="avatar-crop">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇頭像照片（絕不上傳）
          <input type="file" id="tb-av-file" accept="image/*" hidden />
        </label>
        <select id="tb-av-size" class="select-input select-sm" aria-label="輸出像素尺寸">
          <option value="256">256×256 px</option>
          <option value="512" selected>512×512 px（通用頭像）</option>
          <option value="1024">1024×1024 px（高清貼紙）</option>
        </select>
        <select id="tb-av-ring-style" class="select-input select-sm" aria-label="外環樣式">
          <option value="none">無邊框</option>
          <option value="white" selected>純白貼紙邊框</option>
          <option value="cobalt">鈷藍品牌環</option>
          <option value="ig-grad">IG 限動彩虹漸層環</option>
        </select>
        <button type="button" id="tb-av-dl-png" class="btn btn-primary btn-sm" disabled>下載透明 .PNG</button>
        <button type="button" id="tb-av-dl-webp" class="btn btn-subtle btn-sm" disabled>下載 .WebP</button>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <label class="field-label" style="margin:0;">圓角 <span id="tb-av-rad-val" class="mono">50%</span></label>
        <input id="tb-av-rad" type="range" min="0" max="50" value="50" style="width:95px;" />
        <label class="field-label" style="margin:0;">環寬 <span id="tb-av-ring-val" class="mono">14px</span></label>
        <input id="tb-av-ring" type="range" min="0" max="48" value="14" style="width:90px;" />
        <label class="field-label" style="margin:0;">縮放 <span id="tb-av-zoom-val" class="mono">100%</span></label>
        <input id="tb-av-zoom" type="range" min="100" max="250" value="100" style="width:95px;" />
        <label class="field-label" style="margin:0;">左右</label>
        <input id="tb-av-ox" type="range" min="0" max="100" value="50" style="width:76px;" />
        <label class="field-label" style="margin:0;">上下</label>
        <input id="tb-av-oy" type="range" min="0" max="100" value="40" style="width:76px;" />
      </div>
      <div id="tb-av-box" class="tb-preview-box hidden" style="margin-top:8px; background:repeating-conic-gradient(rgba(148,163,184,0.18) 0% 25%, transparent 0% 50%) 50% / 14px 14px;">
        <canvas id="tb-av-canvas" width="320" height="320" style="max-width:260px; max-height:260px; display:block; margin:0 auto;"></canvas>
      </div>
    </div>

    <!-- 55. 離線長截圖／條漫智慧等高切圖打包 ZIP -->
    <div class="tb-pane hidden" data-tb-pane="img-slice">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 選擇長截圖或條漫（絕不上傳）
          <input type="file" id="tb-sl-file" accept="image/*" hidden />
        </label>
        <select id="tb-sl-mode" class="select-input select-sm" aria-label="切圖模式">
          <option value="by_ratio" selected>依社群比例無縫切分</option>
          <option value="by_count">固定垂直均分為 N 張</option>
        </select>
        <select id="tb-sl-ratio" class="select-input select-sm" aria-label="目標比例">
          <option value="4:5" selected>IG 滑動 4:5</option>
          <option value="1:1">正方形 1:1</option>
          <option value="3:4">小紅書／講義 3:4</option>
          <option value="9:16">限動全螢幕 9:16</option>
        </select>
        <input id="tb-sl-count" type="number" class="text-input mono hidden" style="width:74px;" min="2" max="20" value="4" aria-label="切片張數" />
        <select id="tb-sl-fmt" class="select-input select-sm" aria-label="輸出格式">
          <option value="jpg" selected>JPG（高清省空間）</option>
          <option value="png">PNG（文字銳利無損）</option>
          <option value="webp">WebP（網頁輕量）</option>
        </select>
        <button type="button" id="tb-sl-run" class="btn btn-primary btn-sm" disabled>本地切圖並打包 ZIP</button>
      </div>
      <div id="tb-sl-info" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; color:var(--ink-muted);">請選擇一張垂直長截圖或漫畫條圖，系統將於瀏覽器自動計算最佳切片並打包 ZIP（0% VPS）。</div>
    </div>

    <!-- 56. 離線 SQL / XML / HTML / CSS 格式化與安全壓縮器 -->
    <div class="tb-pane hidden" data-tb-pane="code-fmt">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <select id="tb-cf-lang" class="select-input select-sm" aria-label="程式碼語言">
          <option value="sql" selected>SQL 查詢語句</option>
          <option value="xml">XML / HTML / SVG 標籤</option>
          <option value="css">CSS 樣式表</option>
        </select>
        <button type="button" id="tb-cf-pretty" class="btn btn-primary btn-sm">美化縮排排版</button>
        <button type="button" id="tb-cf-mini" class="btn btn-subtle btn-sm">精簡單行壓縮</button>
        <button type="button" id="tb-cf-copy" class="btn btn-ghost btn-sm">複製結果</button>
        <span id="tb-cf-stats" class="mono" style="font-size:12px; color:var(--ink-muted);"></span>
      </div>
      <div class="form-grid" style="margin-top:8px;">
        <div class="form-field">
          <label class="field-label" for="tb-cf-in">輸入原始程式碼（機密查詢與樣式絕不離機）</label>
          <textarea id="tb-cf-in" class="text-input mono" rows="7" style="font-size:12px;">select u.id, u.username, count(j.id) as jobs from users u left join jobs j on u.id = j.user_id where u.is_active = 1 and u.note != 'do not split where clause' group by u.id order by jobs desc limit 20;</textarea>
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-cf-out">格式化／壓縮輸出</label>
          <textarea id="tb-cf-out" class="text-input mono" rows="7" style="font-size:12px;" readonly></textarea>
        </div>
      </div>
    </div>

    <!-- 57. RFC 9562 UUID v7 / v4 / ULID / NanoID 批次產生器＋純 JS HMAC-SHA256 Webhook 簽章驗證 -->
    <div class="tb-pane hidden" data-tb-pane="id-hmac">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <strong style="font-size:13px;">加密識別碼批次產生</strong>
        <select id="tb-idh-type" class="select-input select-sm" aria-label="識別碼格式">
          <option value="uuid7" selected>UUID v7（RFC 9562 時間遞增推薦）</option>
          <option value="uuid4">UUID v4（純隨機）</option>
          <option value="ulid">ULID（26 碼時間排序）</option>
          <option value="nanoid">NanoID（21 碼網址友善）</option>
        </select>
        <input id="tb-idh-cnt" type="number" class="text-input mono" style="width:74px;" min="1" max="50" value="5" aria-label="產生筆數" />
        <button type="button" id="tb-idh-gen" class="btn btn-primary btn-sm">立即產生</button>
        <button type="button" id="tb-idh-copy" class="btn btn-subtle btn-sm">複製全部</button>
      </div>
      <textarea id="tb-idh-out" class="text-input mono" rows="4" style="margin-top:8px; font-size:12px;" readonly></textarea>

      <hr style="border:0; border-top:1px solid var(--border-crisp); margin:12px 0;" />
      <div class="form-grid">
        <div class="form-field">
          <label class="field-label" for="tb-hmac-key">HMAC-SHA256 密鑰（Secret Key，純 JS 離線運算支援內網 HTTP）</label>
          <input id="tb-hmac-key" type="text" class="text-input mono" value="whsec_litebox_demo_key" placeholder="輸入 Webhook Secret" />
        </div>
        <div class="form-field">
          <label class="field-label" for="tb-hmac-expect">選填：貼入預期簽章值立即比對（支援 Hex / Base64）</label>
          <input id="tb-hmac-expect" type="text" class="text-input mono" placeholder="留空僅計算，填入則驗證是否相符" />
        </div>
      </div>
      <div class="form-field" style="margin-top:6px;">
        <label class="field-label" for="tb-hmac-msg">待簽章原始訊息 / Webhook Payload</label>
        <textarea id="tb-hmac-msg" class="text-input mono" rows="3" style="font-size:12px;">{"event":"payment.succeeded","amount":1280}</textarea>
      </div>
      <div id="tb-hmac-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8; word-break:break-all;"></div>
      <div class="tb-controls-row" style="margin-top:6px;">
        <button type="button" id="tb-hmac-copy-hex" class="btn btn-subtle btn-sm">複製 Hex 簽章</button>
        <button type="button" id="tb-hmac-copy-b64" class="btn btn-ghost btn-sm">複製 Base64 簽章</button>
      </div>
    </div>

    <!-- 58. 多人旅遊／聚餐最小轉帳路徑分帳結算神器 -->
    <div class="tb-pane hidden" data-tb-pane="split-bill">
      <div class="form-field">
        <label class="field-label" for="tb-sb-in">輸入每人墊付明細（每行 <code>姓名 | 金額 | 備註</code>，未墊付請填 0；同人多筆自動加總）</label>
        <textarea id="tb-sb-in" class="text-input mono" rows="5" style="font-size:12px;">小明 | 4800 | 民宿住宿
小華 | 1650 | 租車與油資
小美 | 950 | 晚餐聚餐
阿傑 | 0 | 未墊付</textarea>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <label class="field-label" for="tb-sb-fee" style="margin:0;">服務費加成 (%)</label>
        <input id="tb-sb-fee" type="number" class="text-input mono" style="width:74px;" min="0" max="30" step="1" value="0" />
        <button type="button" id="tb-sb-copy" class="btn btn-primary btn-sm">複製 LINE 群組對帳單</button>
      </div>
      <div id="tb-sb-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.8;"></div>
    </div>

    <!-- 59. 離線響應式流體字級 CSS clamp() 與模組化字階尺規 -->
    <div class="tb-pane hidden" data-tb-pane="css-scale">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label class="field-label" for="tb-cs-minpx" style="margin:0;">最小字級 (px)</label>
        <input id="tb-cs-minpx" type="number" class="text-input mono" style="width:74px;" min="8" max="200" step="1" value="18" />
        <label class="field-label" for="tb-cs-maxpx" style="margin:0;">最大字級 (px)</label>
        <input id="tb-cs-maxpx" type="number" class="text-input mono" style="width:74px;" min="8" max="200" step="1" value="36" />
        <label class="field-label" for="tb-cs-minvw" style="margin:0;">小螢幕 (px)</label>
        <input id="tb-cs-minvw" type="number" class="text-input mono" style="width:80px;" min="200" max="2400" step="10" value="375" />
        <label class="field-label" for="tb-cs-maxvw" style="margin:0;">大螢幕 (px)</label>
        <input id="tb-cs-maxvw" type="number" class="text-input mono" style="width:80px;" min="300" max="3840" step="10" value="1280" />
        <label class="field-label" for="tb-cs-root" style="margin:0;">1rem =</label>
        <input id="tb-cs-root" type="number" class="text-input mono" style="width:66px;" min="8" max="32" step="1" value="16" />
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap; align-items:center;">
        <button type="button" id="tb-cs-copy-clamp" class="btn btn-primary btn-sm">複製 CSS clamp()</button>
        <label class="field-label" for="tb-cs-ratio" style="margin:0;">模組化字階倍率</label>
        <select id="tb-cs-ratio" class="select-input select-sm">
          <option value="1.125">1.125 · Major Second（緊湊介面）</option>
          <option value="1.2">1.200 · Minor Third（資訊後台）</option>
          <option value="1.25" selected>1.250 · Major Third（通用網頁）</option>
          <option value="1.333">1.333 · Perfect Fourth（內容閱讀）</option>
          <option value="1.414">1.414 · Augmented Fourth（大標題）</option>
          <option value="1.618">1.618 · 黃金比例 Golden Ratio</option>
        </select>
        <button type="button" id="tb-cs-copy-vars" class="btn btn-subtle btn-sm">複製 :root 變數表</button>
      </div>
      <div id="tb-cs-clamp-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.7;"></div>
      <div id="tb-cs-scale-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.7; overflow-x:auto;"></div>
    </div>

    <!-- 60. 離線 CSV / TSV / Markdown 樞紐分組彙總器 -->
    <div class="tb-pane hidden" data-tb-pane="csv-pivot">
      <div class="tb-controls-row" style="flex-wrap:wrap; align-items:center;">
        <label class="btn btn-subtle btn-sm" style="cursor:pointer;">
          ＋ 載入本機 CSV / TSV 檔（不上傳）
          <input type="file" id="tb-piv-file" accept=".csv,.tsv,.txt,text/csv,text/tab-separated-values,text/plain" hidden />
        </label>
        <label class="field-label" for="tb-piv-group" style="margin:0;">分組欄位</label>
        <select id="tb-piv-group" class="select-input select-sm"></select>
        <label class="field-label" for="tb-piv-val" style="margin:0;">數值彙總欄</label>
        <select id="tb-piv-val" class="select-input select-sm"></select>
        <label class="field-label" for="tb-piv-sort" style="margin:0;">排序</label>
        <select id="tb-piv-sort" class="select-input select-sm">
          <option value="sum_desc" selected>總和由高到低</option>
          <option value="count_desc">筆數由高到低</option>
          <option value="avg_desc">平均由高到低</option>
          <option value="key_asc">分組名稱排序</option>
        </select>
      </div>
      <div class="form-field" style="margin-top:8px;">
        <label class="field-label" for="tb-piv-in">直接貼上 Excel 複製內容（TSV）、CSV 或 Markdown 表格（機密銷售／報銷表絕不離開瀏覽器）</label>
        <textarea id="tb-piv-in" class="text-input mono" rows="6" style="font-size:12px;">部門,類別,金額,備註
研發部,雲端主機,"NT$4,200",VPS 月費
行銷部,廣告投放,"NT$12,500",社群導流
研發部,網域與憑證,850,年度續約
營運部,辦公用品,"NT$1,600",文具耗材
行銷部,外包設計,"NT$6,800",活動主視覺
研發部,AI 額度,"NT$2,150",API 費用</textarea>
      </div>
      <div class="tb-controls-row" style="margin-top:8px; flex-wrap:wrap;">
        <button type="button" id="tb-piv-csv" class="btn btn-primary btn-sm">下載樞紐彙總 .CSV（Excel 相容）</button>
        <button type="button" id="tb-piv-md" class="btn btn-subtle btn-sm">複製 Markdown 摘要表</button>
      </div>
      <div id="tb-piv-out" class="mono" style="margin-top:8px; padding:10px 12px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed); font-size:12px; line-height:1.75; overflow-x:auto;"></div>
    </div>
  `;

  // 子分頁切換＋零耗能即時搜尋、分類計數、空狀態與無障礙鍵盤導覽
  let activeTbCat = "all";
  const tbSearchIn = container.querySelector("#tb-tool-search");
  const tbSearchEmpty = container.querySelector("#tb-search-empty");
  const tbSearchReset = container.querySelector("#tb-search-reset");
  const tbSubtabsEl = container.querySelector(".tb-subtabs");
  const tbTabsAll = [...container.querySelectorAll(".tb-tab")];
  const tbFilterPills = [...container.querySelectorAll("[data-tb-filter]")];

  // 動態計算各分類膠囊數量，確保永遠與實際工具數 100% 同步
  const tbCatCounts = { all: tbTabsAll.length };
  tbTabsAll.forEach((btn) => {
    const c = btn.dataset.tbCat || "other";
    tbCatCounts[c] = (tbCatCounts[c] || 0) + 1;
  });
  tbFilterPills.forEach((pill) => {
    const key = pill.dataset.tbFilter || "all";
    const baseLabel = pill.textContent.replace(/\s*\(\d+\)\s*$/, "").trim();
    const count = tbCatCounts[key] || 0;
    pill.textContent = `${baseLabel} (${count})`;
  });

  const applyTbFilter = () => {
    const q = (tbSearchIn?.value || "").trim().toLowerCase();
    let visibleCount = 0;
    tbTabsAll.forEach((btn) => {
      const catOk = activeTbCat === "all" || btn.dataset.tbCat === activeTbCat;
      const hay = `${btn.textContent} ${btn.dataset.tbKw || ""} ${btn.dataset.tb || ""}`.toLowerCase();
      const kwOk = !q || hay.includes(q);
      const show = catOk && kwOk;
      btn.classList.toggle("hidden", !show);
      if (show) visibleCount += 1;
    });
    tbSearchEmpty?.classList.toggle("hidden", visibleCount > 0);
  };
  tbSearchIn?.addEventListener("input", applyTbFilter);
  tbSearchReset?.addEventListener("click", () => {
    if (tbSearchIn) tbSearchIn.value = "";
    activeTbCat = "all";
    tbFilterPills.forEach((p) => {
      const on = p.dataset.tbFilter === "all";
      p.classList.toggle("active", on);
      p.setAttribute("aria-pressed", String(on));
    });
    applyTbFilter();
    tbSearchIn?.focus();
  });
  tbFilterPills.forEach((pill) => {
    pill.addEventListener("click", () => {
      activeTbCat = pill.dataset.tbFilter || "all";
      tbFilterPills.forEach((p) => {
        const on = p === pill;
        p.classList.toggle("active", on);
        p.setAttribute("aria-pressed", String(on));
      });
      applyTbFilter();
    });
  });

  container.querySelector("#tb-copy-deeplink")?.addEventListener("click", async () => {
    const activeBtn = tbTabsAll.find((b) => b.classList.contains("active")) || tbTabsAll[0];
    const toolId = activeBtn?.dataset.tb || "";
    const url = buildToolDeepLinkUrl(window.location.origin, window.location.pathname, "toolbox", toolId);
    const ok = await copyTextSafe(url);
    showToast(ok ? `已複製「${activeBtn?.textContent?.trim() || toolId}」直達連結` : "無法寫入剪貼簿", !ok);
  });

  // 無障礙鍵盤導覽（ArrowLeft / ArrowRight / Home / End 切換可見分頁）
  tbSubtabsEl?.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    const visible = tbTabsAll.filter((b) => !b.classList.contains("hidden"));
    if (!visible.length) return;
    const curIdx = visible.indexOf(document.activeElement);
    if (curIdx < 0) return;
    e.preventDefault();
    let nextIdx = curIdx;
    if (e.key === "ArrowRight") nextIdx = (curIdx + 1) % visible.length;
    else if (e.key === "ArrowLeft") nextIdx = (curIdx - 1 + visible.length) % visible.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = visible.length - 1;
    visible[nextIdx].focus();
    visible[nextIdx].click();
  });

  const tbRecentBar = container.querySelector("#tb-recent-bar");
  const renderTbRecentBar = () => {
    if (!tbRecentBar) return;
    let items = [];
    try {
      const raw = JSON.parse(localStorage.getItem("litebox_recent_tools_v1") || "[]");
      if (Array.isArray(raw)) items = raw.filter((r) => r && r.kind === "toolbox").slice(0, 6);
    } catch {
      items = [];
    }
    if (!items.length) {
      tbRecentBar.classList.add("hidden");
      return;
    }
    tbRecentBar.classList.remove("hidden");
    tbRecentBar.innerHTML =
      '<span class="scenario-label">最近使用</span>' +
      items
        .map(
          (r) =>
            `<button type="button" class="scenario-chip" data-tb-jump="${esc(r.target)}">${esc(r.title || r.target)}</button>`
        )
        .join("");
  };
  tbRecentBar?.addEventListener("click", (e) => {
    const jBtn = e.target.closest("[data-tb-jump]");
    if (!jBtn) return;
    const tabBtn = tbTabsAll.find((b) => b.dataset.tb === jBtn.dataset.tbJump);
    if (tabBtn) {
      if (tbSearchIn) tbSearchIn.value = "";
      activeTbCat = "all";
      applyTbFilter();
      tabBtn.click();
    }
  });
  renderTbRecentBar();

  tbTabsAll.forEach((btn) => {
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", String(btn.classList.contains("active")));
    btn.addEventListener("click", () => {
      const target = btn.dataset.tb;
      tbTabsAll.forEach((b) => {
        const on = b === btn;
        b.classList.toggle("active", on);
        b.setAttribute("aria-selected", String(on));
      });
      container.querySelectorAll(".tb-pane").forEach((p) => p.classList.toggle("hidden", p.dataset.tbPane !== target));
      if (typeof window.__liteboxRecordRecent === "function") {
        window.__liteboxRecordRecent("toolbox", target, btn.textContent.trim());
        renderTbRecentBar();
      }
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
      } else if (mode === "docx-a4") {
        const blob = await buildImagesDocxBlob(
          bundleFiles.map((file) => ({ file })),
          { quality: 0.88 }
        );
        downloadBlob(blob, `LiteBox_合成_${bundleFiles.length}頁.docx`);
        recordLocalSavings(totalBytes);
        onSavingsUpdate?.();
        showToast(`已於瀏覽器本地合成 ${bundleFiles.length} 頁 Word（${fmtBytes(blob.size)}，零上傳）`);
      } else {
        const bmps = [];
        try {
          for (const f of bundleFiles) bmps.push(await decodeImageBitmapSafe(f));
          const maxW = Math.min(2000, Math.max(...bmps.map((b) => b.width)));
          const gap = 8;
          const rawDims = bmps.map((b) => {
            const sc = b.width > maxW ? maxW / b.width : 1;
            return { w: Math.round(b.width * sc), h: Math.round(b.height * sc) };
          });
          const rawTotalH = rawDims.reduce((s, d, i) => s + d.h + (i > 0 ? gap : 0), 0);
          // 行動端／Safari 16MP 面積與 16384 高度防爆保護
          const clamped = clampCanvasDimensions(maxW, rawTotalH, 0);
          const scOut = clamped.scale;
          const outW = clamped.width;
          const outGap = Math.max(0, Math.round(gap * scOut));
          const dims = rawDims.map((d) => ({
            w: Math.max(1, Math.round(d.w * scOut)),
            h: Math.max(1, Math.round(d.h * scOut)),
          }));
          const outH = dims.reduce((s, d, i) => s + d.h + (i > 0 ? outGap : 0), 0);
          const canvas = document.createElement("canvas");
          canvas.width = outW;
          canvas.height = outH;
          try {
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, outW, outH);
            let y = 0;
            bmps.forEach((b, i) => {
              const x = Math.floor((outW - dims[i].w) / 2);
              ctx.drawImage(b, x, y, dims[i].w, dims[i].h);
              y += dims[i].h + outGap;
            });
            const isPng = mode === "stitch-png";
            const blob = await new Promise((res) => canvas.toBlob(res, isPng ? "image/png" : "image/jpeg", 0.88));
            if (!blob) throw new Error("瀏覽器畫布記憶體不足，請減少張數或改輸出 PDF");
            downloadBlob(blob, `LiteBox_拼接長圖.${isPng ? "png" : "jpg"}`);
            recordLocalSavings(totalBytes);
            onSavingsUpdate?.();
            const safeNote = clamped.cappedBySafeLimit ? "・已套用安全像素上限" : "";
            showToast(`已於本地拼接 ${bundleFiles.length} 張長圖（${outW}×${outH}${safeNote}，零上傳）`);
          } finally {
            releaseCanvas(canvas);
          }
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
      try {
        wmCanvas.width = rendered.width;
        wmCanvas.height = rendered.height;
        wmCanvas.getContext("2d").drawImage(rendered.canvas, 0, 0);
      } finally {
        releaseCanvas(rendered.canvas);
      }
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
        trimSilence: container.querySelector("#tb-aud-trim-sil").checked,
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
    const ok = await copyTextSafe(devInput.value);
    showToast(ok ? "已複製到剪貼簿" : "瀏覽器未允許存取剪貼簿", !ok);
  });

  // === 工具 7：Squoosh-Lite 畫質與體積即時對比器 ===
  let sqFile = null;
  let sqOrigUrl = "";
  let sqOutBlob = null;
  let sqOutUrl = "";
  let sqTimer = null;

  async function runSquooshPreview() {
    if (!sqFile) return;
    const fmt = container.querySelector("#tb-sq-fmt").value;
    const maxDim = Number(container.querySelector("#tb-sq-maxdim").value) || 0;
    const qVal = Number(container.querySelector("#tb-sq-q").value) || 78;
    const statsEl = container.querySelector("#tb-sq-stats");
    const qLabel = container.querySelector("#tb-sq-q-val");
    const dlBtn = container.querySelector("#tb-sq-dl");

    const pngColors = Math.max(16, Math.min(256, Math.round((qVal / 100) * 256)));
    qLabel.textContent = fmt === "png8" ? `${pngColors} 色` : `${qVal}%`;
    statsEl.textContent = "即時編碼對比中…";

    try {
      const rendered = await renderImageToCanvas(sqFile, {
        maxDim,
        fillWhite: fmt === "jpg",
      });
      let blob = null;
      try {
        if (fmt === "png8") {
          blob = await encodeCanvasToPng8(rendered.canvas, pngColors);
          if (!blob) {
            blob = await new Promise((res) => rendered.canvas.toBlob(res, "image/png"));
          }
        } else {
          const mime = fmt === "webp" ? "image/webp" : fmt === "avif" ? "image/avif" : "image/jpeg";
          blob = await new Promise((res) => rendered.canvas.toBlob(res, mime, qVal / 100));
        }
      } finally {
        releaseCanvas(rendered.canvas);
      }
      if (!blob) throw new Error("此瀏覽器不支援該格式編碼，請改選 WebP 或 JPG。");

      if (sqOutUrl) URL.revokeObjectURL(sqOutUrl);
      sqOutBlob = blob;
      sqOutUrl = URL.createObjectURL(blob);
      const pct = sqFile.size > 0 ? (((blob.size - sqFile.size) / sqFile.size) * 100).toFixed(1) : "0.0";
      const sign = Number(pct) <= 0 ? "" : "+";
      container.querySelector("#tb-sq-out-img").src = sqOutUrl;
      container.querySelector("#tb-sq-out-info").textContent = `${rendered.width}×${rendered.height} · ${fmtBytes(blob.size)} (${sign}${pct}%)`;
      statsEl.textContent = `原圖 ${fmtBytes(sqFile.size)} → 壓縮後 ${fmtBytes(blob.size)}（${sign}${pct}%・零上傳）`;
      dlBtn.disabled = false;
    } catch (err) {
      statsEl.textContent = err.message || "即時預覽失敗";
      dlBtn.disabled = true;
    }
  }

  function scheduleSquoosh() {
    clearTimeout(sqTimer);
    sqTimer = setTimeout(runSquooshPreview, 120);
  }

  container.querySelector("#tb-sq-input").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    sqFile = f;
    if (sqOrigUrl) URL.revokeObjectURL(sqOrigUrl);
    sqOrigUrl = URL.createObjectURL(f);
    container.querySelector("#tb-sq-orig-img").src = sqOrigUrl;
    container.querySelector("#tb-sq-orig-info").textContent = fmtBytes(f.size);
    container.querySelector("#tb-sq-preview").classList.remove("hidden");
    runSquooshPreview();
  });
  ["#tb-sq-fmt", "#tb-sq-maxdim"].forEach((sel) => container.querySelector(sel).addEventListener("change", runSquooshPreview));
  container.querySelector("#tb-sq-q").addEventListener("input", scheduleSquoosh);
  container.querySelector("#tb-sq-dl").addEventListener("click", () => {
    if (!sqOutBlob || !sqFile) return;
    const fmt = container.querySelector("#tb-sq-fmt").value;
    const ext = fmt === "png8" ? "png" : fmt;
    const stem = sqFile.name.replace(/\.[^.]+$/, "");
    downloadBlob(sqOutBlob, `${stem}_tuned.${ext}`);
    recordLocalSavings(sqFile.size);
    onSavingsUpdate?.();
    showToast("已於本地下載壓縮圖（0% VPS 流量）");
  });

  // === 工具 8：SVG 精簡與高倍率光柵化 ===
  let svgFilename = "vector";
  let svgPreviewUrl = "";
  const svgCodeEl = container.querySelector("#tb-svg-code");
  const svgStatsEl = container.querySelector("#tb-svg-stats");

  function refreshSvgPreview() {
    const raw = svgCodeEl.value.trim();
    const box = container.querySelector("#tb-svg-preview-box");
    if (!raw || !raw.includes("<svg")) {
      box.classList.add("hidden");
      return;
    }
    const clean = optimizeSvgText(raw);
    if (svgPreviewUrl) URL.revokeObjectURL(svgPreviewUrl);
    svgPreviewUrl = URL.createObjectURL(new Blob([clean], { type: "image/svg+xml;charset=utf-8" }));
    container.querySelector("#tb-svg-preview-img").src = svgPreviewUrl;
    box.classList.remove("hidden");
  }

  container.querySelector("#tb-svg-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    svgFilename = f.name.replace(/\.[^.]+$/, "");
    svgCodeEl.value = await f.text();
    svgStatsEl.textContent = `已載入 ${f.name}（${fmtBytes(f.size)}）`;
    refreshSvgPreview();
  });
  svgCodeEl.addEventListener("input", refreshSvgPreview);

  container.querySelector("#tb-svg-minify").addEventListener("click", () => {
    const raw = svgCodeEl.value.trim();
    if (!raw) return showToast("請先貼上或載入 SVG 內容", true);
    const before = new TextEncoder().encode(raw).length;
    const cleaned = optimizeSvgText(raw);
    const after = new TextEncoder().encode(cleaned).length;
    svgCodeEl.value = cleaned;
    const saved = before > 0 ? (((before - after) / before) * 100).toFixed(1) : "0.0";
    svgStatsEl.textContent = `已安全清理並精簡：${fmtBytes(before)} → ${fmtBytes(after)}（減少 ${saved}%）`;
    refreshSvgPreview();
    showToast("已完成 SVG 安全清理與精簡");
  });

  container.querySelector("#tb-svg-export").addEventListener("click", async () => {
    const raw = svgCodeEl.value.trim();
    if (!raw || !raw.includes("<svg")) return showToast("請先貼上或載入有效的 SVG", true);
    const fmt = container.querySelector("#tb-svg-fmt").value;
    const scale = Number(container.querySelector("#tb-svg-scale").value) || 2;
    try {
      const clean = optimizeSvgText(raw);
      const svgBlob = new Blob([clean], { type: "image/svg+xml;charset=utf-8" });
      if (fmt === "svg") {
        downloadBlob(svgBlob, `${svgFilename}_clean.svg`);
        recordLocalSavings(svgBlob.size);
        onSavingsUpdate?.();
        return showToast("已下載精簡安全版 .SVG");
      }
      const rendered = await renderSvgFileToCanvas(svgBlob, {
        scale,
        fillWhite: fmt === "jpg",
      });
      let outBlob = null;
      if (fmt === "ico") {
        outBlob = await encodeCanvasToIco(rendered.canvas);
      } else {
        const mime = fmt === "webp" ? "image/webp" : fmt === "jpg" ? "image/jpeg" : "image/png";
        outBlob = await new Promise((res) => rendered.canvas.toBlob(res, mime, 0.92));
      }
      if (!outBlob) throw new Error("匯出失敗，請換選 PNG 格式");
      downloadBlob(outBlob, `${svgFilename}_${rendered.width}x${rendered.height}.${fmt}`);
      recordLocalSavings(svgBlob.size);
      onSavingsUpdate?.();
      showToast(`已於本地匯出 ${rendered.width}×${rendered.height} .${fmt.toUpperCase()}`);
    } catch (err) {
      showToast(err.message || "SVG 匯出失敗", true);
    }
  });

  // === 工具 9：CSV ↔ JSON 轉換與文字 LCS Diff ===
  let lastCdExt = "json";
  const cdText = container.querySelector("#tb-cd-text");
  const cdWrap = container.querySelector("#tb-cd-table-wrap");

  function renderMiniTable(headers, rows) {
    if (!headers || headers.length === 0) {
      cdWrap.classList.add("hidden");
      return;
    }
    const previewRows = rows.slice(0, 20);
    const ths = headers.map((h) => `<th>${esc(h)}</th>`).join("");
    const trs = previewRows
      .map((r) => `<tr>${headers.map((_, idx) => `<td>${esc(r[idx] ?? "")}</td>`).join("")}</tr>`)
      .join("");
    cdWrap.innerHTML = `
      <table class="data-table">
        <thead><tr>${ths}</tr></thead>
        <tbody>${trs}</tbody>
      </table>
      ${rows.length > 20 ? `<div style="font-size:11px; color:var(--ink-muted); padding:6px;">僅預覽前 20 列（共 ${rows.length} 列）</div>` : ""}
    `;
    cdWrap.classList.remove("hidden");
  }

  container.querySelector("#tb-cd-file").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    cdText.value = await f.text();
    showToast(`已載入 ${f.name}`);
  });
  container.querySelector("#tb-cd-c2j").addEventListener("click", () => {
    try {
      const res = csvToJson(cdText.value);
      cdText.value = res.json;
      lastCdExt = "json";
      renderMiniTable(res.headers, res.rows);
      showToast(`已轉換 ${res.records.length} 筆資料為 JSON`);
    } catch (err) {
      showToast(err.message, true);
    }
  });
  container.querySelector("#tb-cd-j2c").addEventListener("click", () => {
    try {
      const res = jsonToCsv(cdText.value);
      cdText.value = res.csv;
      lastCdExt = "csv";
      renderMiniTable(res.headers, res.rows);
      showToast(`已轉換 ${res.rows.length} 列資料為 CSV`);
    } catch (err) {
      showToast(err.message, true);
    }
  });
  container.querySelector("#tb-cd-dl").addEventListener("click", () => {
    const val = cdText.value;
    if (!val.trim()) return showToast("目前沒有可下載的內容", true);
    const prefix = lastCdExt === "csv" ? "\uFEFF" : "";
    const mime = lastCdExt === "csv" ? "text/csv;charset=utf-8" : "application/json;charset=utf-8";
    downloadBlob(new Blob([prefix + val], { type: mime }), `litebox_converted.${lastCdExt}`);
  });

  const diffA = container.querySelector("#tb-diff-a");
  const diffB = container.querySelector("#tb-diff-b");
  const diffOut = container.querySelector("#tb-diff-out");

  function refreshTextStats() {
    const sa = computeTextStats(diffA.value);
    const sb = computeTextStats(diffB.value);
    container.querySelector("#tb-stat-a").textContent = sa.chars ? `（${sa.chars} 字・${sa.lines} 行・${fmtBytes(sa.utf8Bytes)}）` : "";
    container.querySelector("#tb-stat-b").textContent = sb.chars ? `（${sb.chars} 字・${sb.lines} 行・${fmtBytes(sb.utf8Bytes)}）` : "";
  }
  diffA.addEventListener("input", refreshTextStats);
  diffB.addEventListener("input", refreshTextStats);

  container.querySelector("#tb-diff-swap").addEventListener("click", () => {
    [diffA.value, diffB.value] = [diffB.value, diffA.value];
    refreshTextStats();
  });

  container.querySelector("#tb-diff-run").addEventListener("click", () => {
    const res = diffLinesLcs(diffA.value, diffB.value);
    container.querySelector("#tb-diff-stats").textContent =
      `+${res.added} 新增 · -${res.removed} 刪除 · ${res.unchanged} 相同${res.truncated ? "（僅比對前 600 行）" : ""}`;
    if (res.ops.length === 0) {
      diffOut.classList.add("hidden");
      return showToast("請在左右輸入框貼上要比較的文字");
    }
    diffOut.innerHTML = res.ops
      .map((op) => {
        const mark = op.type === "add" ? "+" : op.type === "del" ? "-" : " ";
        const ln = op.type === "add" ? ` ${op.newLine}` : op.type === "del" ? `${op.oldLine} ` : `${op.oldLine}`;
        return `<div class="diff-line ${op.type}"><span class="diff-ln">${ln}</span><span class="diff-mark">${mark}</span><span class="diff-txt">${esc(op.text)}</span></div>`;
      })
      .join("");
    diffOut.classList.remove("hidden");
  });

  // === 工具 10：Web Crypto 密碼・時間戳・色碼 ===
  function refreshPassword() {
    const len = Number(container.querySelector("#tb-pw-len").value) || 18;
    container.querySelector("#tb-pw-len-val").textContent = String(len);
    const res = generateSecurePassword({
      length: len,
      upper: container.querySelector("#tb-pw-upper").checked,
      lower: container.querySelector("#tb-pw-lower").checked,
      digits: container.querySelector("#tb-pw-digits").checked,
      symbols: container.querySelector("#tb-pw-sym").checked,
      excludeAmbiguous: container.querySelector("#tb-pw-noamb").checked,
    });
    container.querySelector("#tb-pw-out").value = res.password;
    const badge = container.querySelector("#tb-pw-strength");
    badge.textContent = `${res.strength}（${res.entropyBits} bits）`;
    badge.className = `badge ${res.entropyBits >= 65 ? "badge-local" : "badge-warn"}`;
  }
  container.querySelector("#tb-pw-gen").addEventListener("click", refreshPassword);
  container.querySelector("#tb-pw-len").addEventListener("input", refreshPassword);
  ["#tb-pw-upper", "#tb-pw-lower", "#tb-pw-digits", "#tb-pw-sym", "#tb-pw-noamb"].forEach((s) =>
    container.querySelector(s).addEventListener("change", refreshPassword)
  );
  container.querySelector("#tb-pw-copy").addEventListener("click", async () => {
    const ok = await copyTextSafe(container.querySelector("#tb-pw-out").value);
    showToast(ok ? "已複製隨機密碼到剪貼簿" : "瀏覽器未允許存取剪貼簿", !ok);
  });
  refreshPassword();

  function renderTimestamp(raw) {
    const out = container.querySelector("#tb-ts-out");
    const txt = String(raw || "").trim();
    if (!txt) return;
    let dateObj;
    if (/^-?\d{9,14}$/.test(txt)) {
      const n = Number(txt);
      dateObj = new Date(Math.abs(n) < 1e12 ? n * 1000 : n);
    } else {
      dateObj = new Date(txt.replace(" ", "T"));
    }
    if (Number.isNaN(dateObj.getTime())) {
      out.textContent = "無法解析時間格式，請輸入 Unix 秒數或 YYYY-MM-DD HH:mm:ss";
      return;
    }
    const sec = Math.floor(dateObj.getTime() / 1000);
    const ms = dateObj.getTime();
    const tw = dateObj.toLocaleString("zh-TW", { timeZone: "Asia/Taipei", hour12: false });
    out.textContent = `秒：${sec} ｜ 毫秒：${ms} ｜ 臺北：${tw} ｜ ISO：${dateObj.toISOString()}`;
  }
  container.querySelector("#tb-ts-now").addEventListener("click", () => {
    const nowSec = String(Math.floor(Date.now() / 1000));
    container.querySelector("#tb-ts-input").value = nowSec;
    renderTimestamp(nowSec);
  });
  container.querySelector("#tb-ts-conv").addEventListener("click", () => renderTimestamp(container.querySelector("#tb-ts-input").value));
  container.querySelector("#tb-ts-now").click();

  function refreshColor(raw) {
    try {
      const c = hexToColorFormats(raw);
      container.querySelector("#tb-clr-pick").value = c.hex;
      container.querySelector("#tb-clr-hex").value = c.hex;
      container.querySelector("#tb-clr-out").textContent = `${c.hex} · ${c.rgb} · ${c.hsl}`;
    } catch {
      container.querySelector("#tb-clr-out").textContent = "請輸入 6 碼 HEX 色碼";
    }
  }
  container.querySelector("#tb-clr-pick").addEventListener("input", (e) => refreshColor(e.target.value));
  container.querySelector("#tb-clr-hex").addEventListener("change", (e) => refreshColor(e.target.value));
  refreshColor("#1D4ED8");

  // === 工具 11：隱私馬賽克／實心遮條打碼器 ===
  let msFile = null;
  let msBaseCanvas = null;
  const msRects = [];
  let msDragStart = null;
  let msDragCur = null;
  const msCanvas = container.querySelector("#tb-ms-canvas");
  const msCtx = msCanvas.getContext("2d");

  function redrawMosaic() {
    if (!msBaseCanvas) return;
    msCanvas.width = msBaseCanvas.width;
    msCanvas.height = msBaseCanvas.height;
    msCtx.drawImage(msBaseCanvas, 0, 0);
    if (msRects.length > 0) {
      const imgData = msCtx.getImageData(0, 0, msCanvas.width, msCanvas.height);
      for (const r of msRects) {
        pixelateRgbaRect(imgData.data, msCanvas.width, msCanvas.height, r, {
          blockSize: r.blockSize,
          mode: r.mode,
        });
      }
      msCtx.putImageData(imgData, 0, 0);
    }
    if (msDragStart && msDragCur) {
      const x = Math.min(msDragStart.x, msDragCur.x);
      const y = Math.min(msDragStart.y, msDragCur.y);
      const w = Math.abs(msDragCur.x - msDragStart.x);
      const h = Math.abs(msDragCur.y - msDragStart.y);
      msCtx.save();
      msCtx.strokeStyle = "#2563eb";
      msCtx.lineWidth = Math.max(2, Math.round(msCanvas.width / 320));
      msCtx.setLineDash([6, 4]);
      msCtx.strokeRect(x, y, w, h);
      msCtx.restore();
    }
    container.querySelector("#tb-ms-undo").disabled = msRects.length === 0;
    container.querySelector("#tb-ms-reset").disabled = msRects.length === 0;
  }

  function canvasPoint(ev) {
    const bounds = msCanvas.getBoundingClientRect();
    const sx = msCanvas.width / Math.max(1, bounds.width);
    const sy = msCanvas.height / Math.max(1, bounds.height);
    return {
      x: Math.max(0, Math.min(msCanvas.width, (ev.clientX - bounds.left) * sx)),
      y: Math.max(0, Math.min(msCanvas.height, (ev.clientY - bounds.top) * sy)),
    };
  }

  container.querySelector("#tb-ms-size").addEventListener("input", (e) => {
    container.querySelector("#tb-ms-size-val").textContent = `${e.target.value}px`;
  });

  container.querySelector("#tb-ms-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const rendered = await renderImageToCanvas(f, { maxDim: 2200 });
      if (msBaseCanvas) releaseCanvas(msBaseCanvas);
      msFile = f;
      msBaseCanvas = rendered.canvas;
      msRects.length = 0;
      container.querySelector("#tb-ms-wrap").classList.remove("hidden");
      container.querySelector("#tb-ms-dl").disabled = false;
      redrawMosaic();
      showToast(`已載入 ${rendered.width}×${rendered.height}，直接拖曳框選要打碼的區域`);
    } catch (err) {
      showToast(err.message || "無法載入圖片", true);
    }
  });

  msCanvas.addEventListener("pointerdown", (ev) => {
    if (!msBaseCanvas) return;
    msCanvas.setPointerCapture(ev.pointerId);
    msDragStart = canvasPoint(ev);
    msDragCur = msDragStart;
    redrawMosaic();
  });
  msCanvas.addEventListener("pointermove", (ev) => {
    if (!msDragStart) return;
    msDragCur = canvasPoint(ev);
    redrawMosaic();
  });
  const finishMosaicDrag = () => {
    if (!msDragStart || !msDragCur) return;
    const x = Math.min(msDragStart.x, msDragCur.x);
    const y = Math.min(msDragStart.y, msDragCur.y);
    const w = Math.abs(msDragCur.x - msDragStart.x);
    const h = Math.abs(msDragCur.y - msDragStart.y);
    msDragStart = null;
    msDragCur = null;
    if (w >= 4 && h >= 4) {
      msRects.push({
        x,
        y,
        w,
        h,
        blockSize: Number(container.querySelector("#tb-ms-size").value) || 14,
        mode: container.querySelector("#tb-ms-mode").value,
      });
    }
    redrawMosaic();
  };
  msCanvas.addEventListener("pointerup", finishMosaicDrag);
  msCanvas.addEventListener("pointercancel", finishMosaicDrag);

  container.querySelector("#tb-ms-undo").addEventListener("click", () => {
    msRects.pop();
    redrawMosaic();
  });
  container.querySelector("#tb-ms-reset").addEventListener("click", () => {
    msRects.length = 0;
    redrawMosaic();
  });
  container.querySelector("#tb-ms-dl").addEventListener("click", () => {
    if (!msBaseCanvas || !msFile) return;
    const fmt = container.querySelector("#tb-ms-fmt").value;
    const mime = fmt === "webp" ? "image/webp" : fmt === "jpg" ? "image/jpeg" : "image/png";
    const stem = msFile.name.replace(/\.[^.]+$/, "");
    msCanvas.toBlob(
      (blob) => {
        if (!blob) return showToast("匯出失敗", true);
        downloadBlob(blob, `${stem}_redacted.${fmt}`);
        recordLocalSavings(msFile.size);
        onSavingsUpdate?.();
        showToast("已下載隱私打碼圖（0% VPS 流量）");
      },
      mime,
      0.92
    );
  });

  // === 工具 12：社群比例裁切・IG 3×3 九宮格打包 ZIP・主色調色卡 ===
  let cgFile = null;
  let cgBaseCanvas = null;
  const cgCanvas = container.querySelector("#tb-cg-canvas");
  const cgCtx = cgCanvas.getContext("2d");

  function getCgCrop() {
    if (!cgBaseCanvas) return null;
    const [rw, rh] = container.querySelector("#tb-cg-ratio").value.split(":").map(Number);
    const ox = Number(container.querySelector("#tb-cg-ox").value) || 0;
    const oy = Number(container.querySelector("#tb-cg-oy").value) || 0;
    container.querySelector("#tb-cg-ox-val").textContent = `${ox}%`;
    container.querySelector("#tb-cg-oy-val").textContent = `${oy}%`;
    return computeAspectCropRect(cgBaseCanvas.width, cgBaseCanvas.height, rw, rh, ox, oy);
  }

  function redrawCropPreview() {
    const rect = getCgCrop();
    if (!rect || !cgBaseCanvas) return;
    cgCanvas.width = rect.w;
    cgCanvas.height = rect.h;
    cgCtx.drawImage(cgBaseCanvas, rect.x, rect.y, rect.w, rect.h, 0, 0, rect.w, rect.h);
    container.querySelector("#tb-cg-meta").textContent = `裁切尺寸：${rect.w}×${rect.h}`;
  }

  container.querySelector("#tb-cg-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const rendered = await renderImageToCanvas(f, { maxDim: 2400 });
      if (cgBaseCanvas) releaseCanvas(cgBaseCanvas);
      cgFile = f;
      cgBaseCanvas = rendered.canvas;
      container.querySelector("#tb-cg-wrap").classList.remove("hidden");
      container.querySelector("#tb-cg-dl").disabled = false;
      container.querySelector("#tb-cg-zip").disabled = false;
      redrawCropPreview();

      // 同時抽取品牌主色調 6 色色卡（點擊即複製 HEX）
      const rgba = cgBaseCanvas.getContext("2d").getImageData(0, 0, cgBaseCanvas.width, cgBaseCanvas.height).data;
      const palette = extractDominantPaletteFromRgba(rgba, 6);
      const palBox = container.querySelector("#tb-cg-palette");
      palBox.innerHTML = palette
        .map(
          (c) =>
            `<button type="button" class="chip-btn" data-copy-hex="${c.hex}" title="點擊複製 ${c.hex}" style="display:inline-flex; align-items:center; gap:6px;">
              <span style="width:12px; height:12px; border-radius:3px; background:${c.hex}; border:1px solid rgba(0,0,0,0.2);"></span>
              <span class="mono">${c.hex}</span>
            </button>`
        )
        .join("");
    } catch (err) {
      showToast(err.message || "無法載入圖片", true);
    }
  });

  container.querySelector("#tb-cg-palette").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-copy-hex]");
    if (!btn) return;
    const ok = await copyTextSafe(btn.dataset.copyHex);
    showToast(ok ? `已複製色碼 ${btn.dataset.copyHex}` : btn.dataset.copyHex);
  });

  ["#tb-cg-ratio", "#tb-cg-ox", "#tb-cg-oy"].forEach((s) =>
    container.querySelector(s).addEventListener("input", redrawCropPreview)
  );

  container.querySelector("#tb-cg-dl").addEventListener("click", () => {
    if (!cgBaseCanvas || !cgFile) return;
    const stem = cgFile.name.replace(/\.[^.]+$/, "");
    cgCanvas.toBlob(
      (blob) => {
        if (!blob) return showToast("匯出失敗", true);
        downloadBlob(blob, `${stem}_cropped_${cgCanvas.width}x${cgCanvas.height}.jpg`);
        recordLocalSavings(cgFile.size);
        onSavingsUpdate?.();
        showToast("已下載裁切圖片（零上傳）");
      },
      "image/jpeg",
      0.92
    );
  });

  container.querySelector("#tb-cg-zip").addEventListener("click", async () => {
    if (!cgBaseCanvas || !cgFile) return;
    const tw = Math.floor(cgCanvas.width / 3);
    const th = Math.floor(cgCanvas.height / 3);
    if (tw < 16 || th < 16) return showToast("圖片尺寸過小，無法切分為 3×3 九宮格", true);
    try {
      const tileCanvas = document.createElement("canvas");
      tileCanvas.width = tw;
      tileCanvas.height = th;
      const tCtx = tileCanvas.getContext("2d");
      const entries = [];
      try {
        let idx = 1;
        for (let r = 0; r < 3; r++) {
          for (let c = 0; c < 3; c++) {
            tCtx.clearRect(0, 0, tw, th);
            tCtx.drawImage(cgCanvas, c * tw, r * th, tw, th, 0, 0, tw, th);
            const blob = await new Promise((res) => tileCanvas.toBlob(res, "image/jpeg", 0.92));
            if (blob) entries.push({ name: `grid_${idx}_r${r + 1}c${c + 1}.jpg`, blob });
            idx++;
          }
        }
      } finally {
        releaseCanvas(tileCanvas);
      }
      const zipBlob = await buildZipStoredBlob(entries);
      const stem = cgFile.name.replace(/\.[^.]+$/, "");
      downloadBlob(zipBlob, `${stem}_3x3_grid.zip`);
      recordLocalSavings(cgFile.size);
      onSavingsUpdate?.();
      showToast("已於本地完成 3×3 九宮格切圖並打包 ZIP！");
    } catch (err) {
      showToast(err.message || "九宮格打包失敗", true);
    }
  });

  // === 工具 13：純瀏覽器端動態 GIF89a (LZW) 製作器 ===
  let gifSourceMode = "images"; // "images" | "video"
  let gifImageFiles = [];
  let gifVideoFile = null;
  let gifResultBlob = null;
  let gifPreviewUrl = "";
  const gifStatus = container.querySelector("#tb-gif-status");
  const gifRunBtn = container.querySelector("#tb-gif-run");
  const gifDlBtn = container.querySelector("#tb-gif-dl");

  container.querySelector("#tb-gif-ms").addEventListener("input", (e) => {
    container.querySelector("#tb-gif-ms-val").textContent = `${e.target.value}ms`;
  });

  container.querySelector("#tb-gif-imgs").addEventListener("change", (e) => {
    const picked = Array.from(e.target.files || []).slice(0, 30);
    e.target.value = "";
    if (!picked.length) return;
    gifSourceMode = "images";
    gifImageFiles = picked;
    gifVideoFile = null;
    gifRunBtn.disabled = picked.length < 2;
    gifStatus.textContent = `已選取 ${picked.length} 張圖片（${picked.length < 2 ? "請至少選 2 張" : "可點擊編碼動態 GIF"}）`;
  });

  container.querySelector("#tb-gif-vid").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    gifSourceMode = "video";
    gifVideoFile = f;
    gifImageFiles = [];
    gifRunBtn.disabled = false;
    gifStatus.textContent = `已選取影片：${f.name}（${fmtBytes(f.size)}），將自動均勻抽取 18 幀本地編碼 GIF`;
  });

  gifRunBtn.addEventListener("click", async () => {
    const targetW = Number(container.querySelector("#tb-gif-width").value) || 480;
    const delayMs = Number(container.querySelector("#tb-gif-ms").value) || 350;
    const dither = container.querySelector("#tb-gif-dither").checked;
    gifRunBtn.disabled = true;
    gifStatus.textContent = "正在於瀏覽器本地解碼與 LZW 壓縮中（0% VPS 算力）…";

    try {
      const frames = [];
      let outW = targetW;
      let outH = Math.round(targetW * 0.75);
      let inputBytes = 0;

      if (gifSourceMode === "images") {
        const first = await decodeImageBitmapSafe(gifImageFiles[0]);
        outW = Math.min(targetW, first.width);
        outH = Math.max(16, Math.round((first.height * outW) / Math.max(1, first.width)));
        first.close?.();

        const c = document.createElement("canvas");
        c.width = outW;
        c.height = outH;
        const ctx = c.getContext("2d", { willReadFrequently: true });
        try {
          for (let i = 0; i < gifImageFiles.length; i++) {
            inputBytes += gifImageFiles[i].size;
            const bmp = await decodeImageBitmapSafe(gifImageFiles[i]);
            try {
              ctx.fillStyle = "#ffffff";
              ctx.fillRect(0, 0, outW, outH);
              const sc = Math.min(outW / bmp.width, outH / bmp.height);
              const dw = bmp.width * sc;
              const dh = bmp.height * sc;
              ctx.drawImage(bmp, (outW - dw) / 2, (outH - dh) / 2, dw, dh);
              frames.push({ rgba: new Uint8ClampedArray(ctx.getImageData(0, 0, outW, outH).data), delayMs });
            } finally {
              bmp.close?.();
            }
          }
        } finally {
          releaseCanvas(c);
        }
      } else if (gifVideoFile) {
        inputBytes = gifVideoFile.size;
        const url = URL.createObjectURL(gifVideoFile);
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.preload = "auto";
        try {
          await new Promise((resolve, reject) => {
            video.onloadedmetadata = resolve;
            video.onerror = () => reject(new Error("瀏覽器無法解碼此影片封裝，請改由主工作台 FFmpeg 轉換"));
            video.src = url;
          });
          const dur = Math.min(12, Math.max(0.5, video.duration || 3));
          const frameCount = Math.max(6, Math.min(20, Math.round((dur * 1000) / Math.max(120, delayMs))));
          outW = Math.min(targetW, video.videoWidth || targetW);
          outH = Math.max(16, Math.round(((video.videoHeight || 270) * outW) / Math.max(1, video.videoWidth || targetW)));
          const c = document.createElement("canvas");
          c.width = outW;
          c.height = outH;
          const ctx = c.getContext("2d", { willReadFrequently: true });
          const stepDelay = Math.round((dur * 1000) / frameCount);
          try {
            for (let i = 0; i < frameCount; i++) {
              const t = Math.min(Math.max(0, (i / frameCount) * dur), Math.max(0, (video.duration || dur) - 0.05));
              await new Promise((res) => {
                video.onseeked = res;
                video.currentTime = t;
              });
              ctx.drawImage(video, 0, 0, outW, outH);
              frames.push({ rgba: new Uint8ClampedArray(ctx.getImageData(0, 0, outW, outH).data), delayMs: stepDelay });
              gifStatus.textContent = `本地抽幀中 ${i + 1} / ${frameCount}…`;
            }
          } finally {
            releaseCanvas(c);
          }
        } finally {
          URL.revokeObjectURL(url);
        }
      }

      const blob = encodeFramesToGifBlob(frames, { width: outW, height: outH, delayMs, dither });
      if (gifPreviewUrl) URL.revokeObjectURL(gifPreviewUrl);
      gifResultBlob = blob;
      gifPreviewUrl = URL.createObjectURL(blob);
      container.querySelector("#tb-gif-preview-img").src = gifPreviewUrl;
      container.querySelector("#tb-gif-preview-box").classList.remove("hidden");
      gifDlBtn.classList.remove("hidden");
      gifStatus.textContent = `編碼完成：${outW}×${outH} · ${frames.length} 幀 · ${fmtBytes(blob.size)}（0% VPS 算力）`;
      recordLocalSavings(inputBytes);
      onSavingsUpdate?.();
      showToast("動態 GIF 已於瀏覽器本地編碼完成！");
    } catch (err) {
      gifStatus.textContent = err.message || "GIF 編碼失敗";
      showToast(err.message || "GIF 編碼失敗", true);
    } finally {
      gifRunBtn.disabled = false;
    }
  });

  gifDlBtn.addEventListener("click", () => {
    if (!gifResultBlob) return;
    downloadBlob(gifResultBlob, `litebox_anim_${Date.now().toString(36)}.gif`);
  });

  // === 工具 14：字幕檔（SRT / WebVTT / LRC）互轉與時間軸平移 ===
  const subText = container.querySelector("#tb-sub-text");
  const subMeta = container.querySelector("#tb-sub-meta");
  let subStem = "subtitles";
  let subLastExt = "srt";

  container.querySelector("#tb-sub-file").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    subStem = f.name.replace(/\.[^.]+$/, "");
    subText.value = await f.text();
    subMeta.textContent = `已載入 ${f.name}（${fmtBytes(f.size)}）`;
  });

  container.querySelector("#tb-sub-run").addEventListener("click", () => {
    try {
      const parsed = parseSubtitles(subText.value);
      const shiftSec = Number(container.querySelector("#tb-sub-shift").value) || 0;
      const targetFmt = container.querySelector("#tb-sub-fmt").value;
      const shifted = shiftSec !== 0 ? shiftSubtitles(parsed.cues, shiftSec * 1000) : parsed.cues;
      subText.value = formatSubtitles(shifted, targetFmt);
      subLastExt = targetFmt;
      const shiftLabel = shiftSec === 0 ? "未平移" : `已平移 ${shiftSec > 0 ? "+" : ""}${shiftSec}s`;
      subMeta.textContent = `來源 ${parsed.format.toUpperCase()}（共 ${shifted.length} 條字幕）→ 已輸出 .${targetFmt.toUpperCase()}（${shiftLabel}）`;
      showToast(`已完成字幕轉換（${shifted.length} 條）`);
    } catch (err) {
      showToast(err.message || "字幕解析失敗", true);
    }
  });

  container.querySelector("#tb-sub-dl").addEventListener("click", () => {
    if (!subText.value.trim()) return showToast("目前沒有可下載的字幕內容", true);
    downloadBlob(new Blob([subText.value], { type: "text/plain;charset=utf-8" }), `${subStem}_converted.${subLastExt}`);
  });

  // === 工具 15：批次圖片縮放・浮水印・重新命名・打包 ZIP ===
  let bzFiles = [];
  const bzRunBtn = container.querySelector("#tb-bz-run");
  const bzStatus = container.querySelector("#tb-bz-status");

  container.querySelector("#tb-bz-input").addEventListener("change", (e) => {
    bzFiles = Array.from(e.target.files || []).slice(0, 40);
    e.target.value = "";
    bzRunBtn.disabled = bzFiles.length === 0;
    const total = bzFiles.reduce((s, f) => s + f.size, 0);
    bzStatus.textContent = bzFiles.length
      ? `已選取 ${bzFiles.length} 張圖片（合計 ${fmtBytes(total)}），準備於本地批次壓縮打包`
      : "尚未選取圖片。";
  });

  bzRunBtn.addEventListener("click", async () => {
    if (!bzFiles.length) return;
    const fmt = container.querySelector("#tb-bz-fmt").value;
    const maxDim = Number(container.querySelector("#tb-bz-dim").value) || 0;
    const wmText = container.querySelector("#tb-bz-wm").value.trim();
    const prefix = container.querySelector("#tb-bz-prefix").value.trim().replace(/[\\/:*?"<>|]/g, "_");
    const outExt = fmt === "png8" ? "png" : fmt;

    bzRunBtn.disabled = true;
    try {
      const entries = [];
      let origTotal = 0;
      let outTotal = 0;
      for (let i = 0; i < bzFiles.length; i++) {
        const f = bzFiles[i];
        origTotal += f.size;
        bzStatus.textContent = `本地批次處理中 ${i + 1} / ${bzFiles.length}：${f.name}…`;
        const rendered = await renderImageToCanvas(f, {
          maxDim,
          fillWhite: fmt === "jpg",
          watermarkText: wmText,
          watermarkOpts: { tiled: true, opacity: 0.22 },
        });
        let blob = null;
        try {
          if (fmt === "png8") {
            blob = (await encodeCanvasToPng8(rendered.canvas, 192)) || (await new Promise((r) => rendered.canvas.toBlob(r, "image/png")));
          } else {
            const mime = fmt === "webp" ? "image/webp" : "image/jpeg";
            blob = await new Promise((r) => rendered.canvas.toBlob(r, mime, 0.8));
          }
        } finally {
          releaseCanvas(rendered.canvas);
        }
        if (blob) {
          outTotal += blob.size;
          const stem = prefix ? `${prefix}_${String(i + 1).padStart(3, "0")}` : f.name.replace(/\.[^.]+$/, "");
          entries.push({ name: `${stem}.${outExt}`, blob });
        }
      }
      if (!entries.length) throw new Error("沒有成功處理的圖片");
      const zipBlob = await buildZipStoredBlob(entries);
      downloadBlob(zipBlob, `LiteBox_批次處理_${entries.length}張.zip`);
      recordLocalSavings(origTotal);
      onSavingsUpdate?.();
      const savedPct = origTotal > 0 ? (((outTotal - origTotal) / origTotal) * 100).toFixed(1) : "0.0";
      bzStatus.textContent = `完成 ${entries.length} 張！原合計 ${fmtBytes(origTotal)} → 處理後 ${fmtBytes(outTotal)}（${Number(savedPct) <= 0 ? "" : "+"}${savedPct}%・0% VPS）`;
      showToast(`已於本地完成 ${entries.length} 張圖片批次打包下載！`);
    } catch (err) {
      bzStatus.textContent = err.message || "批次處理失敗";
      showToast(err.message || "批次處理失敗", true);
    } finally {
      bzRunBtn.disabled = bzFiles.length === 0;
    }
  });

  // === 工具 16：純瀏覽器端 ZIP 安全檢視／選擇性解壓與多檔打包 ===
  let zrBuffer = null;
  let zrEntries = [];
  const zrList = container.querySelector("#tb-zr-list");
  const zrMeta = container.querySelector("#tb-zr-meta");

  const loadZipArchiveFile = async (f) => {
    if (!f) return;
    try {
      zrBuffer = await f.arrayBuffer();
      const info = inspectZipArchive(zrBuffer);
      zrEntries = info.entries;
      const ratio = info.totalCompressed > 0 ? (info.totalUncompressed / info.totalCompressed).toFixed(1) : "1.0";
      zrMeta.textContent = `${f.name} · 共 ${info.fileCount} 個檔案 · 壓縮 ${fmtBytes(info.totalCompressed)} → 展開 ${fmtBytes(info.totalUncompressed)}（${ratio}x）${info.hasSuspicious ? " · ⚠ 含高風險膨脹項目" : ""}`;
      const filesOnly = info.entries.filter((en) => !en.isDir);
      if (filesOnly.length === 0) {
        zrList.className = "tb-mini-list empty-state";
        zrList.textContent = "此 ZIP 內沒有任何檔案項目。";
        return;
      }
      zrList.className = "tb-mini-list";
      zrList.innerHTML = filesOnly
        .slice(0, 120)
        .map(
          (en) => `
          <div class="tb-mini-row">
            <span class="file-name" title="${esc(en.name)}">${esc(en.name)}</span>
            <span class="mono file-size">${fmtBytes(en.uncompressedSize)} · ${esc(en.methodLabel)}</span>
            ${
              en.suspicious
                ? `<span class="badge badge-err" style="margin-left:auto;">高膨脹已攔截</span>`
                : en.encrypted
                ? `<span class="badge badge-warn" style="margin-left:auto;">已加密</span>`
                : `<button type="button" class="btn btn-subtle btn-sm" style="margin-left:auto;" data-zr-extract="${en.index}">抽出下載</button>`
            }
          </div>`
        )
        .join("");
    } catch (err) {
      zrBuffer = null;
      zrEntries = [];
      zrMeta.textContent = err.message || "無法解析此 ZIP 檔案";
      zrList.className = "tb-mini-list empty-state";
      zrList.textContent = "解析失敗。";
    }
  };

  container.querySelector("#tb-zr-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    await loadZipArchiveFile(f);
  });

  zrList.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-zr-extract]");
    if (!btn || !zrBuffer) return;
    const entry = zrEntries.find((en) => en.index === Number(btn.dataset.zrExtract));
    if (!entry) return;
    btn.disabled = true;
    try {
      const data = await extractZipEntryBytes(zrBuffer, entry);
      downloadBlob(new Blob([data], { type: "application/octet-stream" }), entry.safeName);
      showToast(`已於本地抽出 ${entry.safeName}`);
    } catch (err) {
      showToast(err.message || "抽出失敗", true);
    } finally {
      btn.disabled = false;
    }
  });

  const zwFiles = [];
  const zwList = container.querySelector("#tb-zw-list");
  const zwRun = container.querySelector("#tb-zw-run");

  function renderZwList() {
    zwRun.disabled = zwFiles.length === 0;
    if (zwFiles.length === 0) {
      zwList.className = "tb-mini-list empty-state";
      zwList.textContent = "可一次選多個檔案直接於瀏覽器打包成標準 UTF-8 ZIP（支援繁中檔名）。";
      return;
    }
    zwList.className = "tb-mini-list";
    zwList.innerHTML = zwFiles
      .map(
        (f, i) => `
        <div class="tb-mini-row">
          <span class="file-name">${esc(f.name)}</span>
          <span class="mono file-size">${fmtBytes(f.size)}</span>
          <button type="button" class="btn btn-ghost btn-icon" style="margin-left:auto;" data-zw-del="${i}">✕</button>
        </div>`
      )
      .join("");
  }
  container.querySelector("#tb-zw-input").addEventListener("change", (e) => {
    zwFiles.push(...Array.from(e.target.files || []).slice(0, 60));
    e.target.value = "";
    renderZwList();
  });
  zwList.addEventListener("click", (e) => {
    const del = e.target.closest("[data-zw-del]");
    if (!del) return;
    zwFiles.splice(Number(del.dataset.zwDel), 1);
    renderZwList();
  });
  zwRun.addEventListener("click", async () => {
    if (!zwFiles.length) return;
    zwRun.disabled = true;
    try {
      const total = zwFiles.reduce((s, f) => s + f.size, 0);
      const blob = await buildZipStoredBlob(zwFiles.map((f) => ({ name: f.name, blob: f })));
      downloadBlob(blob, `LiteBox_本地壓縮包_${zwFiles.length}檔.zip`);
      recordLocalSavings(total);
      onSavingsUpdate?.();
      showToast(`已於本地打包 ${zwFiles.length} 個檔案！`);
    } catch (err) {
      showToast(err.message || "打包失敗", true);
    } finally {
      zwRun.disabled = zwFiles.length === 0;
    }
  });

  // === 工具 17：證件大頭照 300 DPI 4×6 沖印排版器 ===
  let idFile = null;
  let idImg = null;
  const idCanvas = container.querySelector("#tb-id-canvas");
  const idCtx = idCanvas.getContext("2d");

  function renderSingleIdTile(layout) {
    const tile = document.createElement("canvas");
    tile.width = layout.tileW;
    tile.height = layout.tileH;
    const tctx = tile.getContext("2d");
    tctx.fillStyle = "#ffffff";
    tctx.fillRect(0, 0, tile.width, tile.height);

    const zoom = (Number(container.querySelector("#tb-id-zoom").value) || 100) / 100;
    const ox = Number(container.querySelector("#tb-id-ox").value) || 50;
    const oy = Number(container.querySelector("#tb-id-oy").value) || 35;
    container.querySelector("#tb-id-zoom-val").textContent = `${Math.round(zoom * 100)}%`;
    container.querySelector("#tb-id-ox-val").textContent = `${ox}%`;
    container.querySelector("#tb-id-oy-val").textContent = `${oy}%`;

    const baseRect = computeAspectCropRect(idImg.width, idImg.height, layout.tileW, layout.tileH, ox, oy);
    const zw = Math.max(1, Math.round(baseRect.w / zoom));
    const zh = Math.max(1, Math.round(baseRect.h / zoom));
    const zx = Math.max(0, Math.min(idImg.width - zw, Math.round(baseRect.x + (baseRect.w - zw) * (ox / 100))));
    const zy = Math.max(0, Math.min(idImg.height - zh, Math.round(baseRect.y + (baseRect.h - zh) * (oy / 100))));
    tctx.drawImage(idImg, zx, zy, zw, zh, 0, 0, tile.width, tile.height);
    return tile;
  }

  function redrawIdSheet() {
    if (!idImg) return;
    const specKey = container.querySelector("#tb-id-spec").value;
    const showGuides = container.querySelector("#tb-id-guides").checked;
    const layout = computeIdPhotoSheetLayout(specKey, 300);
    const singleTile = renderSingleIdTile(layout);
    try {
      idCanvas.width = layout.sheetW;
      idCanvas.height = layout.sheetH;
      idCtx.fillStyle = "#ffffff";
      idCtx.fillRect(0, 0, layout.sheetW, layout.sheetH);

      for (const t of layout.tiles) {
        idCtx.drawImage(singleTile, t.x, t.y, t.w, t.h);
        if (showGuides) {
          idCtx.save();
          idCtx.strokeStyle = "#cbd5e1";
          idCtx.lineWidth = 2;
          idCtx.setLineDash([8, 6]);
          idCtx.strokeRect(t.x, t.y, t.w, t.h);
          idCtx.restore();
        }
      }
    } finally {
      releaseCanvas(singleTile);
    }
    container.querySelector("#tb-id-meta").textContent = `${layout.label} · 4×6 相紙排滿 ${layout.count} 張（${layout.sheetW}×${layout.sheetH} px @300 DPI）`;
  }

  container.querySelector("#tb-id-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const rendered = await renderImageToCanvas(f, { maxDim: 3000 });
      if (idImg) releaseCanvas(idImg);
      idFile = f;
      idImg = rendered.canvas;
      container.querySelector("#tb-id-wrap").classList.remove("hidden");
      container.querySelector("#tb-id-dl-sheet").disabled = false;
      container.querySelector("#tb-id-dl-single").disabled = false;
      redrawIdSheet();
    } catch (err) {
      showToast(err.message || "無法載入照片", true);
    }
  });

  ["#tb-id-spec", "#tb-id-guides", "#tb-id-zoom", "#tb-id-ox", "#tb-id-oy"].forEach((s) =>
    container.querySelector(s).addEventListener("input", redrawIdSheet)
  );

  container.querySelector("#tb-id-dl-sheet").addEventListener("click", () => {
    if (!idImg || !idFile) return;
    const specKey = container.querySelector("#tb-id-spec").value;
    idCanvas.toBlob(
      (blob) => {
        if (!blob) return showToast("匯出失敗", true);
        downloadBlob(blob, `LiteBox_證件照4x6_${specKey}_300dpi.jpg`);
        recordLocalSavings(idFile.size);
        onSavingsUpdate?.();
        showToast("已下載 300 DPI 4×6 沖印排版檔（可直接至超商印出）");
      },
      "image/jpeg",
      0.95
    );
  });

  container.querySelector("#tb-id-dl-single").addEventListener("click", () => {
    if (!idImg || !idFile) return;
    const specKey = container.querySelector("#tb-id-spec").value;
    const layout = computeIdPhotoSheetLayout(specKey, 300);
    const single = renderSingleIdTile(layout);
    single.toBlob(
      (blob) => {
        if (!blob) return showToast("匯出失敗", true);
        downloadBlob(blob, `LiteBox_證件照單張_${specKey}_${layout.tileW}x${layout.tileH}.jpg`);
        recordLocalSavings(idFile.size);
        onSavingsUpdate?.();
        showToast("已下載單張標準尺寸數位證件照");
      },
      "image/jpeg",
      0.95
    );
  });

  // === 工具 18：瀏覽器本地即時語音錄音機（0% VPS 算力） ===
  let micStream = null;
  let micRecorder = null;
  let micChunks = [];
  let micTimerId = null;
  let micRafId = 0;
  let micStartAt = 0;
  let micResultBlob = null;
  let micResultExt = "wav";
  let micResultUrl = "";
  let micAudioCtx = null;

  const micStartBtn = container.querySelector("#tb-mic-start");
  const micStopBtn = container.querySelector("#tb-mic-stop");
  const micDlBtn = container.querySelector("#tb-mic-dl");
  const micTimerEl = container.querySelector("#tb-mic-timer");
  const micStatusEl = container.querySelector("#tb-mic-status");
  const micLevelEl = container.querySelector("#tb-mic-level");
  const micPlayer = container.querySelector("#tb-mic-player");

  function stopMicStream() {
    clearInterval(micTimerId);
    cancelAnimationFrame(micRafId);
    micLevelEl.style.width = "0%";
    if (micStream) {
      micStream.getTracks().forEach((t) => t.stop());
      micStream = null;
    }
    if (micAudioCtx) {
      micAudioCtx.close().catch(() => {});
      micAudioCtx = null;
    }
  }

  micStartBtn.addEventListener("click", async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      return showToast("此瀏覽器或非安全連線環境不支援麥克風錄音（請使用 HTTPS 或 localhost）", true);
    }
    try {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micChunks = [];
      micRecorder = new MediaRecorder(micStream);
      micRecorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) micChunks.push(ev.data);
      };
      micRecorder.onstop = async () => {
        stopMicStream();
        micStatusEl.textContent = "正在於本地轉存 16-bit PCM .WAV…";
        const rawBlob = new Blob(micChunks, { type: micRecorder.mimeType || "audio/webm" });
        try {
          const AC = window.AudioContext || window.webkitAudioContext;
          const ctx = new AC();
          try {
            const ab = await rawBlob.arrayBuffer();
            const decoded = await ctx.decodeAudioData(ab.slice(0));
            micResultBlob = encodeAudioBufferToWav(decoded);
            micResultExt = "wav";
          } finally {
            ctx.close().catch(() => {});
          }
        } catch {
          micResultBlob = rawBlob;
          micResultExt = rawBlob.type.includes("mp4") ? "m4a" : "webm";
        }
        if (micResultUrl) URL.revokeObjectURL(micResultUrl);
        micResultUrl = URL.createObjectURL(micResultBlob);
        micPlayer.src = micResultUrl;
        micPlayer.classList.remove("hidden");
        micDlBtn.classList.remove("hidden");
        micStatusEl.textContent = `錄音完成：${fmtBytes(micResultBlob.size)}（.${micResultExt.toUpperCase()}，0% VPS 流量）`;
        micStartBtn.disabled = false;
        micStopBtn.disabled = true;
      };

      // 即時音量表動畫
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        micAudioCtx = new AC();
        const src = micAudioCtx.createMediaStreamSource(micStream);
        const analyser = micAudioCtx.createAnalyser();
        analyser.fftSize = 256;
        src.connect(analyser);
        const freq = new Uint8Array(analyser.frequencyBinCount);
        const tickMeter = () => {
          if (!micStream) return;
          analyser.getByteTimeDomainData(freq);
          let peak = 0;
          for (let i = 0; i < freq.length; i++) {
            const v = Math.abs(freq[i] - 128) / 128;
            if (v > peak) peak = v;
          }
          micLevelEl.style.width = `${Math.min(100, Math.round(peak * 180))}%`;
          micRafId = requestAnimationFrame(tickMeter);
        };
        tickMeter();
      }

      micStartAt = Date.now();
      micTimerEl.textContent = "00:00";
      micTimerId = setInterval(() => {
        const s = Math.floor((Date.now() - micStartAt) / 1000);
        micTimerEl.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
      }, 250);

      micRecorder.start(250);
      micStartBtn.disabled = true;
      micStopBtn.disabled = false;
      micStatusEl.textContent = "錄音進行中（僅儲存於本機瀏覽器記憶體）…";
    } catch (err) {
      stopMicStream();
      showToast(err.message || "無法開啟麥克風權限", true);
    }
  });

  micStopBtn.addEventListener("click", () => {
    if (micRecorder && micRecorder.state !== "inactive") micRecorder.stop();
  });

  micDlBtn.addEventListener("click", () => {
    if (!micResultBlob) return;
    const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
    downloadBlob(micResultBlob, `LiteBox_錄音_${stamp}.${micResultExt}`);
  });

  // === 工具 19：截圖美化框（Screenshot Mockup Framer，0% VPS CPU） ===
  const MOCKUP_THEMES = {
    cobalt: ["#1e3a8a", "#2563eb", "#06b6d4"],
    sunset: ["#4c1d95", "#be185d", "#f97316"],
    aurora: ["#064e3b", "#059669", "#14b8a6"],
    warm: ["#ea580c", "#f59e0b", "#fde68a"],
    minimal: ["#f1f5f9", "#e2e8f0", "#cbd5e1"],
    midnight: ["#0f172a", "#1e293b", "#334155"],
  };
  let mockupBitmap = null;
  let mockupSourceName = "screenshot";
  let mockupSourceBytes = 0;

  const mockupInput = container.querySelector("#tb-mockup-input");
  const mockupBgSel = container.querySelector("#tb-mockup-bg");
  const mockupWinbarChk = container.querySelector("#tb-mockup-winbar");
  const mockupShadowChk = container.querySelector("#tb-mockup-shadow");
  const mockupFmtSel = container.querySelector("#tb-mockup-fmt");
  const mockupPadInput = container.querySelector("#tb-mockup-pad");
  const mockupPadVal = container.querySelector("#tb-mockup-pad-val");
  const mockupRadInput = container.querySelector("#tb-mockup-rad");
  const mockupRadVal = container.querySelector("#tb-mockup-rad-val");
  const mockupDlBtn = container.querySelector("#tb-mockup-dl");
  const mockupStatusEl = container.querySelector("#tb-mockup-status");
  const mockupCanvas = container.querySelector("#tb-mockup-canvas");

  function drawRoundedRectPath(ctx, x, y, w, h, r) {
    const rad = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x + rad, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.closePath();
  }

  function renderMockupPreview() {
    mockupPadVal.textContent = mockupPadInput.value;
    mockupRadVal.textContent = mockupRadInput.value;
    if (!mockupBitmap) return;

    const layout = computeMockupFrameLayout(mockupBitmap.width, mockupBitmap.height, {
      padding: Number(mockupPadInput.value),
      radius: Number(mockupRadInput.value),
      windowBar: mockupWinbarChk.checked,
    });

    mockupCanvas.width = layout.canvasW;
    mockupCanvas.height = layout.canvasH;
    const ctx = mockupCanvas.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";

    // 背景漸層
    const stops = MOCKUP_THEMES[mockupBgSel.value] || MOCKUP_THEMES.cobalt;
    const grad = ctx.createLinearGradient(0, 0, layout.canvasW, layout.canvasH);
    grad.addColorStop(0, stops[0]);
    grad.addColorStop(0.55, stops[1]);
    grad.addColorStop(1, stops[2]);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, layout.canvasW, layout.canvasH);

    // 卡片外陰影
    if (mockupShadowChk.checked) {
      ctx.save();
      ctx.shadowColor = "rgba(15, 23, 42, 0.36)";
      ctx.shadowBlur = Math.max(18, Math.round(layout.pad * 0.65));
      ctx.shadowOffsetY = Math.max(8, Math.round(layout.pad * 0.28));
      drawRoundedRectPath(ctx, layout.cardX, layout.cardY, layout.cardW, layout.cardH, layout.radius);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.restore();
    }

    // 圓角裁切卡片主體
    ctx.save();
    drawRoundedRectPath(ctx, layout.cardX, layout.cardY, layout.cardW, layout.cardH, layout.radius);
    ctx.clip();

    // 選配 macOS 視窗標題列
    if (layout.showWindowBar) {
      const darkBar = mockupBgSel.value === "midnight";
      ctx.fillStyle = darkBar ? "#1e293b" : "#f1f5f9";
      ctx.fillRect(layout.cardX, layout.cardY, layout.cardW, layout.titleBarH);
      const dotR = Math.max(4, Math.round(layout.titleBarH * 0.17));
      const cy = layout.cardY + layout.titleBarH / 2;
      const startX = layout.cardX + Math.round(layout.titleBarH * 0.55);
      const dotGap = Math.round(dotR * 3.1);
      ["#ef4444", "#f59e0b", "#22c55e"].forEach((color, idx) => {
        ctx.beginPath();
        ctx.arc(startX + idx * dotGap, cy, dotR, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
      });
    }

    // 繪製截圖本體
    ctx.drawImage(mockupBitmap, layout.imgX, layout.imgY, layout.imgW, layout.imgH);
    ctx.restore();

    // 細緻玻璃邊框線
    ctx.save();
    drawRoundedRectPath(ctx, layout.cardX, layout.cardY, layout.cardW, layout.cardH, layout.radius);
    ctx.strokeStyle = "rgba(255,255,255,0.28)";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.restore();

    mockupCanvas.classList.remove("hidden");
    mockupDlBtn.disabled = false;
    mockupStatusEl.textContent = `輸出尺寸 ${layout.canvasW}×${layout.canvasH} px（本機即時合成 · 0% VPS）`;
  }

  mockupInput.addEventListener("change", async () => {
    const file = mockupInput.files?.[0];
    if (!file) return;
    try {
      if (mockupBitmap) mockupBitmap.close();
      mockupBitmap = await decodeImageBitmapSafe(file);
      mockupSourceName = file.name.replace(/\.[^.]+$/, "");
      mockupSourceBytes = file.size;
      renderMockupPreview();
    } catch (err) {
      showToast(err.message || "無法讀取此圖片檔案", true);
    }
    mockupInput.value = "";
  });

  [mockupBgSel, mockupWinbarChk, mockupShadowChk, mockupPadInput, mockupRadInput].forEach((el) => {
    el.addEventListener("input", renderMockupPreview);
    el.addEventListener("change", renderMockupPreview);
  });

  mockupDlBtn.addEventListener("click", async () => {
    if (!mockupBitmap) return;
    const fmt = mockupFmtSel.value;
    const mime = fmt === "jpg" ? "image/jpeg" : fmt === "webp" ? "image/webp" : "image/png";
    const blob = await new Promise((resolve) => mockupCanvas.toBlob(resolve, mime, 0.92));
    if (!blob) {
      showToast("產生圖片失敗，請改選 PNG 或 JPG 格式。", true);
      return;
    }
    recordLocalSavings(mockupSourceBytes);
    onSavingsUpdate?.();
    downloadBlob(blob, `${mockupSourceName}_mockup.${fmt}`);
    showToast(`已於本地匯出截圖美化圖（${fmtBytes(blob.size)}）`);
  });

  // === 工具 20：多圖拼圖合成器（Photo Collage，0% VPS CPU） ===
  let collageEntries = []; // Array<{ bitmap, name, size }>
  const collageInput = container.querySelector("#tb-collage-input");
  const collageLayoutSel = container.querySelector("#tb-collage-layout");
  const collageGapInput = container.querySelector("#tb-collage-gap");
  const collageGapVal = container.querySelector("#tb-collage-gap-val");
  const collageRadInput = container.querySelector("#tb-collage-rad");
  const collageRadVal = container.querySelector("#tb-collage-rad-val");
  const collageBgInput = container.querySelector("#tb-collage-bg");
  const collageDlJpgBtn = container.querySelector("#tb-collage-dl-jpg");
  const collageDlPngBtn = container.querySelector("#tb-collage-dl-png");
  const collageClearBtn = container.querySelector("#tb-collage-clear");
  const collageStatusEl = container.querySelector("#tb-collage-status");
  const collageCanvas = container.querySelector("#tb-collage-canvas");

  function renderCollagePreview() {
    collageGapVal.textContent = collageGapInput.value;
    collageRadVal.textContent = collageRadInput.value;
    if (!collageEntries.length) {
      collageCanvas.classList.add("hidden");
      collageDlJpgBtn.disabled = true;
      collageDlPngBtn.disabled = true;
      return;
    }
    const layout = computeCollageLayout(collageLayoutSel.value, {
      gap: Number(collageGapInput.value),
      radius: Number(collageRadInput.value),
    });
    collageCanvas.width = layout.canvasW;
    collageCanvas.height = layout.canvasH;
    const ctx = collageCanvas.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.fillStyle = collageBgInput.value || "#ffffff";
    ctx.fillRect(0, 0, layout.canvasW, layout.canvasH);

    layout.cells.forEach((cell, idx) => {
      const entry = collageEntries[idx];
      ctx.save();
      drawRoundedRectPath(ctx, cell.x, cell.y, cell.w, cell.h, layout.radius);
      ctx.clip();
      if (entry && entry.bitmap) {
        const bmp = entry.bitmap;
        // 置中 cover 裁切避免圖片被拉扯變形
        const crop = computeAspectCropRect(bmp.width, bmp.height, cell.w / cell.h);
        ctx.drawImage(bmp, crop.sx, crop.sy, crop.sw, crop.sh, cell.x, cell.y, cell.w, cell.h);
      } else {
        ctx.fillStyle = "rgba(148, 163, 184, 0.18)";
        ctx.fillRect(cell.x, cell.y, cell.w, cell.h);
      }
      ctx.restore();
    });

    collageCanvas.classList.remove("hidden");
    collageDlJpgBtn.disabled = false;
    collageDlPngBtn.disabled = false;
    collageStatusEl.textContent = `已載入 ${collageEntries.length} 張照片 · ${layout.label}（${layout.canvasW}×${layout.canvasH} px · 0% VPS）`;
  }

  collageInput.addEventListener("change", async () => {
    const files = [...(collageInput.files || [])].slice(0, 4);
    if (!files.length) return;
    const decoded = [];
    try {
      for (const f of files) {
        const bitmap = await decodeImageBitmapSafe(f);
        decoded.push({ bitmap, name: f.name, size: f.size });
      }
      collageEntries.forEach((e) => e.bitmap?.close?.());
      collageEntries = decoded;
      // 依照片張數智慧預選最適版型
      if (collageEntries.length === 2 && collageLayoutSel.value === "2x2") collageLayoutSel.value = "2x1";
      else if (collageEntries.length === 3 && collageLayoutSel.value === "2x2") collageLayoutSel.value = "3x1";
      renderCollagePreview();
    } catch (err) {
      decoded.forEach((e) => e.bitmap?.close?.());
      showToast(err.message || "讀取照片失敗", true);
    }
    collageInput.value = "";
  });

  [collageLayoutSel, collageGapInput, collageRadInput, collageBgInput].forEach((el) => {
    el.addEventListener("input", renderCollagePreview);
    el.addEventListener("change", renderCollagePreview);
  });

  collageClearBtn.addEventListener("click", () => {
    collageEntries.forEach((e) => e.bitmap?.close?.());
    collageEntries = [];
    collageStatusEl.textContent = "請選取 2–4 張照片，自動置中裁切無變形合成，全程不離開瀏覽器。";
    renderCollagePreview();
  });

  const exportCollage = async (ext) => {
    if (!collageEntries.length) return;
    const mime = ext === "png" ? "image/png" : "image/jpeg";
    const blob = await new Promise((resolve) => collageCanvas.toBlob(resolve, mime, 0.9));
    if (!blob) return;
    const totalIn = collageEntries.reduce((acc, e) => acc + (e.size || 0), 0);
    recordLocalSavings(totalIn);
    onSavingsUpdate?.();
    downloadBlob(blob, `LiteBox_拼圖_${collageLayoutSel.value}.${ext}`);
    showToast(`已於本地合成拼圖（${fmtBytes(blob.size)}）`);
  };
  collageDlJpgBtn.addEventListener("click", () => exportCollage("jpg"));
  collageDlPngBtn.addEventListener("click", () => exportCollage("png"));

  // === 工具 21：離線開發者瑞士刀（JWT / Cron / URL / Regex，0% VPS CPU） ===
  const jwtIn = container.querySelector("#tb-jwt-in");
  const jwtOut = container.querySelector("#tb-jwt-out");
  const runJwt = () => {
    try {
      const res = decodeJwtLocal(jwtIn.value);
      const status =
        res.expired === null
          ? "無設定 exp 過期欄位"
          : res.expired
          ? `⚠ 已過期（${Math.abs(res.remainingSec)} 秒前）`
          : `✓ 有效期內（剩餘 ${res.remainingSec} 秒）`;
      jwtOut.textContent =
        `[狀態] ${status}（簽章長度 ${res.signatureLength} 字元 · 僅本地檢視未驗簽）\n` +
        `[Header]\n${JSON.stringify(res.header, null, 2)}\n` +
        `[Payload]\n${JSON.stringify(res.payload, null, 2)}` +
        (Object.keys(res.claims).length ? `\n[時間欄位 UTC]\n${JSON.stringify(res.claims, null, 2)}` : "");
    } catch (err) {
      jwtOut.textContent = `錯誤：${err.message}`;
    }
  };
  container.querySelector("#tb-jwt-run").addEventListener("click", runJwt);
  container.querySelector("#tb-jwt-sample").addEventListener("click", () => {
    jwtIn.value =
      "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJsaXRlYm94X3VzZXIiLCJyb2xlIjoibWVtYmVyIiwiaWF0IjoxNzAwMDAwMDAwLCJleHAiOjIwMDAwMDAwMDB9.demo_signature_only";
    runJwt();
  });

  const cronIn = container.querySelector("#tb-cron-in");
  const cronOut = container.querySelector("#tb-cron-out");
  const runCron = () => {
    try {
      const r = explainCronZh(cronIn.value);
      cronOut.textContent = `排程意義：${r.summary}（分：${r.fields.minute}｜時：${r.fields.hour}｜日：${r.fields.dayOfMonth}｜月：${r.fields.month}｜週：${r.fields.dayOfWeek}）`;
    } catch (err) {
      cronOut.textContent = `格式錯誤：${err.message}`;
    }
  };
  container.querySelector("#tb-cron-run").addEventListener("click", runCron);
  container.querySelectorAll(".tb-cron-preset").forEach((b) => {
    b.addEventListener("click", () => {
      cronIn.value = b.dataset.cron;
      runCron();
    });
  });
  runCron();

  const urlIn = container.querySelector("#tb-url-in");
  const urlOut = container.querySelector("#tb-url-out");
  container.querySelector("#tb-url-run").addEventListener("click", () => {
    try {
      const r = parseUrlQuery(urlIn.value);
      const lines = [];
      if (r.host) lines.push(`Host: ${r.protocol}//${r.host}${r.pathname}${r.hash}`);
      lines.push(`參數共 ${r.params.length} 項：`);
      r.params.forEach((p, idx) => lines.push(`  ${idx + 1}. ${p.key} = ${p.value}`));
      urlOut.textContent = lines.join("\n");
    } catch (err) {
      urlOut.textContent = `錯誤：${err.message}`;
    }
  });

  const rePat = container.querySelector("#tb-re-pat");
  const reFlags = container.querySelector("#tb-re-flags");
  const reText = container.querySelector("#tb-re-text");
  const reOut = container.querySelector("#tb-re-out");
  const runRe = () => {
    try {
      const r = safeTestRegex(rePat.value, reFlags.value, reText.value);
      if (r.count === 0) {
        reOut.textContent = "無符合項目（0 matches）。";
      } else {
        const preview = r.matches
          .slice(0, 25)
          .map((m, i) => `#${i + 1} @${m.index}: "${m.match}"${m.groups.length ? ` 群組=${JSON.stringify(m.groups)}` : ""}`)
          .join("\n");
        reOut.textContent = `共命中 ${r.count} 筆${r.truncated ? "（已達顯示上限）" : ""}：\n${preview}`;
      }
    } catch (err) {
      reOut.textContent = `錯誤：${err.message}`;
    }
  };
  container.querySelector("#tb-re-run").addEventListener("click", runRe);
  runRe();

  // === 工具 22：離線 Markdown 安全預覽與獨立 HTML 匯出（0% VPS CPU） ===
  const mdInput = container.querySelector("#tb-md-input");
  const mdPreview = container.querySelector("#tb-md-preview");
  const mdTitle = container.querySelector("#tb-md-title");
  const mdFile = container.querySelector("#tb-md-file");

  const renderMdLive = () => {
    mdPreview.innerHTML = renderMarkdownSafeHtml(mdInput.value);
  };
  mdInput.addEventListener("input", renderMdLive);
  renderMdLive();

  mdFile.addEventListener("change", async () => {
    const f = mdFile.files?.[0];
    if (!f) return;
    mdInput.value = await f.text();
    mdTitle.value = f.name.replace(/\.[^.]+$/, "");
    renderMdLive();
    mdFile.value = "";
  });

  container.querySelector("#tb-md-dl-html").addEventListener("click", () => {
    const title = (mdTitle.value || "document").trim();
    const html = buildStandaloneMarkdownHtml(mdInput.value, title);
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
    downloadBlob(blob, `${title.replace(/[\\/:*?"<>|]/g, "_")}.html`);
    showToast("已於本地匯出獨立列印版 HTML");
  });

  container.querySelector("#tb-md-copy-html").addEventListener("click", async () => {
    const html = renderMarkdownSafeHtml(mdInput.value);
    const ok = await copyTextSafe(html);
    showToast(ok ? "已複製安全 HTML 片段" : "無法寫入剪貼簿，請直接下載 HTML 檔案。", !ok);
  });

  // === 工具 23：網站 Favicon 全套圖示包 ZIP 生成器（0% VPS CPU） ===
  let favSourceCanvas = null;
  let favSourceBytes = 0;
  const favInput = container.querySelector("#tb-fav-input");
  const favShapeSel = container.querySelector("#tb-fav-shape");
  const favNameIn = container.querySelector("#tb-fav-name");
  const favColorIn = container.querySelector("#tb-fav-color");
  const favBuildBtn = container.querySelector("#tb-fav-build");
  const favStatusEl = container.querySelector("#tb-fav-status");
  const favPreviewBox = container.querySelector("#tb-fav-preview");
  const favSnippetEl = container.querySelector("#tb-fav-snippet");

  function drawFaviconToCanvas(srcCanvas, targetCanvas, shape) {
    const size = targetCanvas.width;
    const ctx = targetCanvas.getContext("2d");
    ctx.clearRect(0, 0, size, size);
    ctx.save();
    if (shape === "circle") {
      ctx.beginPath();
      ctx.arc(size / 2, size / 2, size / 2, 0, Math.PI * 2);
      ctx.closePath();
      ctx.clip();
    } else if (shape === "rounded") {
      drawRoundedRectPath(ctx, 0, 0, size, size, Math.round(size * 0.18));
      ctx.clip();
    }
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    const crop = computeAspectCropRect(srcCanvas.width, srcCanvas.height, 1);
    ctx.drawImage(srcCanvas, crop.sx, crop.sy, crop.sw, crop.sh, 0, 0, size, size);
    ctx.restore();
  }

  function updateFavPreview() {
    if (!favSourceCanvas) return;
    const shape = favShapeSel.value;
    drawFaviconToCanvas(favSourceCanvas, container.querySelector("#tb-fav-c64"), shape);
    drawFaviconToCanvas(favSourceCanvas, container.querySelector("#tb-fav-c32"), shape);
    drawFaviconToCanvas(favSourceCanvas, container.querySelector("#tb-fav-c16"), shape);
    const meta = buildFaviconKitMeta(favNameIn.value, favColorIn.value);
    favSnippetEl.textContent = meta.headHtml;
    favPreviewBox.classList.remove("hidden");
    favBuildBtn.disabled = false;
  }

  favInput.addEventListener("change", async () => {
    const f = favInput.files?.[0];
    if (!f) return;
    try {
      const rendered = await renderImageToCanvas(f, { maxDim: 1024 });
      if (favSourceCanvas) releaseCanvas(favSourceCanvas);
      favSourceCanvas = rendered.canvas;
      favSourceBytes = f.size;
      favStatusEl.textContent = `已載入 ${f.name}（${rendered.width}×${rendered.height}）· 可立即打包全套 Favicon ZIP`;
      updateFavPreview();
    } catch (err) {
      showToast(err.message || "無法讀取此圖片檔案", true);
    }
    favInput.value = "";
  });

  [favShapeSel, favNameIn, favColorIn].forEach((el) => {
    el.addEventListener("input", updateFavPreview);
    el.addEventListener("change", updateFavPreview);
  });

  favBuildBtn.addEventListener("click", async () => {
    if (!favSourceCanvas) return;
    favBuildBtn.disabled = true;
    try {
      const shape = favShapeSel.value;
      const entries = [];
      const specs = [
        { name: "favicon-16x16.png", size: 16 },
        { name: "favicon-32x32.png", size: 32 },
        { name: "apple-touch-icon.png", size: 180 },
        { name: "android-chrome-192x192.png", size: 192 },
        { name: "android-chrome-512x512.png", size: 512 },
      ];
      let c256 = null;
      const tempCanvases = [];
      try {
        for (const sp of specs) {
          const c = document.createElement("canvas");
          c.width = sp.size;
          c.height = sp.size;
          tempCanvases.push(c);
          drawFaviconToCanvas(favSourceCanvas, c, shape);
          if (sp.size === 512) c256 = c;
          const pngBlob = await new Promise((resolve) => c.toBlob(resolve, "image/png"));
          entries.push({ name: sp.name, bytes: new Uint8Array(await pngBlob.arrayBuffer()) });
        }
        const icoBlob = await encodeCanvasToIco(c256 || favSourceCanvas);
        entries.unshift({ name: "favicon.ico", bytes: new Uint8Array(await icoBlob.arrayBuffer()) });
      } finally {
        for (const c of tempCanvases) releaseCanvas(c);
      }

      const meta = buildFaviconKitMeta(favNameIn.value, favColorIn.value);
      const te = new TextEncoder();
      entries.push({ name: "site.webmanifest", bytes: te.encode(meta.manifestJson) });
      entries.push({ name: "head-snippet.html", bytes: te.encode(meta.headHtml + "\n") });

      const zipBlob = await buildZipStoredBlob(entries);
      recordLocalSavings(favSourceBytes);
      onSavingsUpdate?.();
      downloadBlob(zipBlob, "LiteBox_Favicon_Kit.zip");
      showToast(`已於本地打包 8 個 Favicon 圖示與設定檔（${fmtBytes(zipBlob.size)}）`);
    } catch (err) {
      showToast(err.message || "產生 Favicon 失敗", true);
    } finally {
      favBuildBtn.disabled = false;
    }
  });

  // === 工具 24：相片調色・濾鏡・精準改尺寸（0% VPS CPU） ===
  let psBitmap = null;
  let psName = "photo";
  let psBytes = 0;
  let psAspect = 1;
  const psInput = container.querySelector("#tb-ps-input");
  const psWIn = container.querySelector("#tb-ps-w");
  const psHIn = container.querySelector("#tb-ps-h");
  const psLockChk = container.querySelector("#tb-ps-lock");
  const psFmtSel = container.querySelector("#tb-ps-fmt");
  const psBrightIn = container.querySelector("#tb-ps-bright");
  const psContrastIn = container.querySelector("#tb-ps-contrast");
  const psSatIn = container.querySelector("#tb-ps-sat");
  const psSepiaIn = container.querySelector("#tb-ps-sepia");
  const psGrayChk = container.querySelector("#tb-ps-gray");
  const psInvertChk = container.querySelector("#tb-ps-invert");
  const psTrimChk = container.querySelector("#tb-ps-trim");
  const psScanChk = container.querySelector("#tb-ps-scan");
  const psCanvas = container.querySelector("#tb-ps-canvas");
  const psDlBtn = container.querySelector("#tb-ps-dl");
  const psStatusEl = container.querySelector("#tb-ps-status");

  function renderPhotoStudio() {
    container.querySelector("#tb-ps-b-val").textContent = psBrightIn.value;
    container.querySelector("#tb-ps-c-val").textContent = psContrastIn.value;
    container.querySelector("#tb-ps-s-val").textContent = psSatIn.value;
    container.querySelector("#tb-ps-sep-val").textContent = psSepiaIn.value;
    if (!psBitmap) return;

    const tw = Math.max(16, Math.min(6000, Number(psWIn.value) || psBitmap.width));
    const th = Math.max(16, Math.min(6000, Number(psHIn.value) || psBitmap.height));

    const work = document.createElement("canvas");
    work.width = tw;
    work.height = th;
    let tc = null;
    try {
      const wctx = work.getContext("2d");
      wctx.imageSmoothingEnabled = true;
      wctx.imageSmoothingQuality = "high";
      const filters = [
        `brightness(${psBrightIn.value}%)`,
        `contrast(${psContrastIn.value}%)`,
        `saturate(${psSatIn.value}%)`,
      ];
      if (Number(psSepiaIn.value) > 0) filters.push(`sepia(${psSepiaIn.value}%)`);
      if (psGrayChk.checked) filters.push("grayscale(100%)");
      if (psInvertChk.checked) filters.push("invert(100%)");
      wctx.filter = filters.join(" ");
      wctx.drawImage(psBitmap, 0, 0, tw, th);
      wctx.filter = "none";

      let outCvs = work;
      if (psTrimChk.checked && tw >= 16 && th >= 16) {
        const idata = work.getContext("2d").getImageData(0, 0, tw, th);
        const b = computeAutoTrimBounds(idata.data, tw, th, 18);
        if (b.trimmed) {
          tc = document.createElement("canvas");
          tc.width = b.w;
          tc.height = b.h;
          tc.getContext("2d").drawImage(work, b.x, b.y, b.w, b.h, 0, 0, b.w, b.h);
          outCvs = tc;
        }
      }
      if (psScanChk.checked) {
        const sctx = outCvs.getContext("2d");
        const idata = sctx.getImageData(0, 0, outCvs.width, outCvs.height);
        enhanceDocumentScanRgba(idata.data, outCvs.width, outCvs.height);
        sctx.putImageData(idata, 0, 0);
      }

      psCanvas.width = outCvs.width;
      psCanvas.height = outCvs.height;
      psCanvas.getContext("2d").drawImage(outCvs, 0, 0);
    } finally {
      if (tc) releaseCanvas(tc);
      releaseCanvas(work);
    }
    psCanvas.classList.remove("hidden");
    psDlBtn.disabled = false;
    psStatusEl.textContent = `即時預覽：${psCanvas.width}×${psCanvas.height} px（原圖 ${psBitmap.width}×${psBitmap.height} · 0% VPS）`;
  }

  psInput.addEventListener("change", async () => {
    const f = psInput.files?.[0];
    if (!f) return;
    try {
      if (psBitmap) psBitmap.close();
      psBitmap = await decodeImageBitmapSafe(f);
      psName = f.name.replace(/\.[^.]+$/, "");
      psBytes = f.size;
      psAspect = psBitmap.width / Math.max(1, psBitmap.height);
      psWIn.value = String(psBitmap.width);
      psHIn.value = String(psBitmap.height);
      renderPhotoStudio();
    } catch (err) {
      showToast(err.message || "無法載入相片", true);
    }
    psInput.value = "";
  });

  psWIn.addEventListener("input", () => {
    if (psLockChk.checked && psBitmap) {
      const w = Number(psWIn.value) || 0;
      if (w > 0) psHIn.value = String(Math.max(16, Math.round(w / psAspect)));
    }
    renderPhotoStudio();
  });
  psHIn.addEventListener("input", () => {
    if (psLockChk.checked && psBitmap) {
      const h = Number(psHIn.value) || 0;
      if (h > 0) psWIn.value = String(Math.max(16, Math.round(h * psAspect)));
    }
    renderPhotoStudio();
  });

  [psBrightIn, psContrastIn, psSatIn, psSepiaIn, psGrayChk, psInvertChk, psTrimChk, psScanChk].forEach((el) => {
    el.addEventListener("input", renderPhotoStudio);
    el.addEventListener("change", renderPhotoStudio);
  });

  container.querySelector("#tb-ps-reset").addEventListener("click", () => {
    psBrightIn.value = "100";
    psContrastIn.value = "100";
    psSatIn.value = "100";
    psSepiaIn.value = "0";
    psGrayChk.checked = false;
    psInvertChk.checked = false;
    psTrimChk.checked = false;
    psScanChk.checked = false;
    if (psBitmap) {
      psWIn.value = String(psBitmap.width);
      psHIn.value = String(psBitmap.height);
    }
    renderPhotoStudio();
  });

  psDlBtn.addEventListener("click", async () => {
    if (!psBitmap) return;
    const fmt = psFmtSel.value;
    const mime = fmt === "png" ? "image/png" : fmt === "webp" ? "image/webp" : "image/jpeg";
    const q = fmt === "webp" ? 0.88 : 0.9;
    const blob = await new Promise((resolve) => psCanvas.toBlob(resolve, mime, q));
    if (!blob) return;
    recordLocalSavings(psBytes);
    onSavingsUpdate?.();
    downloadBlob(blob, `${psName}_edited.${fmt}`);
    showToast(`已於本地匯出調色成品（${psCanvas.width}×${psCanvas.height} · ${fmtBytes(blob.size)}）`);
  });

  // === 工具 25：多段音訊合併串接器（0% VPS CPU） ===
  const amFiles = [];
  let amOutUrl = null;
  const amInput = container.querySelector("#tb-am-input");
  const amListEl = container.querySelector("#tb-am-list");
  const amRunBtn = container.querySelector("#tb-am-run");
  const amPlayer = container.querySelector("#tb-am-player");

  function renderAmList() {
    amRunBtn.disabled = amFiles.length < 2;
    if (!amFiles.length) {
      amListEl.className = "tb-mini-list empty-state";
      amListEl.textContent = "尚未加入音檔，可一次選多段錄音並調整先後順序（0% VPS CPU）。";
      return;
    }
    amListEl.className = "tb-mini-list";
    amListEl.innerHTML = amFiles
      .map(
        (f, idx) => `
        <div class="tb-mini-row">
          <span class="mono" style="font-size:12px; overflow:hidden; text-overflow:ellipsis;">${idx + 1}. ${esc(f.name)} (${fmtBytes(f.size)})</span>
          <div style="display:flex; gap:4px; flex-shrink:0;">
            <button type="button" class="btn btn-ghost btn-sm" data-am-up="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="btn btn-ghost btn-sm" data-am-dn="${idx}" ${idx === amFiles.length - 1 ? "disabled" : ""}>↓</button>
            <button type="button" class="btn btn-ghost btn-sm" data-am-del="${idx}">✕</button>
          </div>
        </div>`
      )
      .join("");
  }

  amInput.addEventListener("change", () => {
    const picked = [...(amInput.files || [])];
    for (const f of picked) {
      if (amFiles.length >= 10) break;
      amFiles.push(f);
    }
    amInput.value = "";
    renderAmList();
  });

  amListEl.addEventListener("click", (e) => {
    const up = e.target.closest("[data-am-up]");
    const dn = e.target.closest("[data-am-dn]");
    const del = e.target.closest("[data-am-del]");
    if (up) {
      const i = Number(up.dataset.amUp);
      if (i > 0) [amFiles[i - 1], amFiles[i]] = [amFiles[i], amFiles[i - 1]];
      renderAmList();
    } else if (dn) {
      const i = Number(dn.dataset.amDn);
      if (i < amFiles.length - 1) [amFiles[i], amFiles[i + 1]] = [amFiles[i + 1], amFiles[i]];
      renderAmList();
    } else if (del) {
      amFiles.splice(Number(del.dataset.amDel), 1);
      renderAmList();
    }
  });

  container.querySelector("#tb-am-clear").addEventListener("click", () => {
    amFiles.length = 0;
    amPlayer.classList.add("hidden");
    renderAmList();
  });

  amRunBtn.addEventListener("click", async () => {
    if (amFiles.length < 2) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    const OAC = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (!AC || !OAC) {
      showToast("目前瀏覽器不支援 Web Audio API", true);
      return;
    }
    amRunBtn.disabled = true;
    try {
      const targetRate = Number(container.querySelector("#tb-am-rate").value) || 24000;
      const gapSec = Number(container.querySelector("#tb-am-gap").value) || 0;
      const mono = container.querySelector("#tb-am-mono").checked;
      const doTrim = container.querySelector("#tb-am-trim").checked;
      const targetCh = mono ? 1 : 2;
      const tracks = [];
      let totalInBytes = 0;

      for (const f of amFiles) {
        totalInBytes += f.size || 0;
        const ab = await f.arrayBuffer();
        const dc = new AC();
        let dec;
        try {
          dec = await dc.decodeAudioData(ab.slice(0));
        } finally {
          dc.close().catch(() => {});
        }
        let sSec = 0;
        let eSec = dec.duration;
        if (doTrim) {
          const rawCh = [];
          for (let c = 0; c < dec.numberOfChannels; c++) rawCh.push(dec.getChannelData(c));
          const rng = findNonSilentRange(rawCh, dec.sampleRate, { thresholdDb: -38, padSec: 0.05 });
          if (rng.endFrame > rng.startFrame) {
            sSec = rng.startFrame / dec.sampleRate;
            eSec = Math.max(sSec + 0.05, rng.endFrame / dec.sampleRate);
          }
        }
        const dur = Math.max(0.05, eSec - sSec);
        const off = new OAC(targetCh, Math.max(1, Math.ceil(dur * targetRate)), targetRate);
        const src = off.createBufferSource();
        src.buffer = dec;
        src.connect(off.destination);
        src.start(0, sSec, dur);
        const rendered = await off.startRendering();
        const chs = [];
        for (let c = 0; c < rendered.numberOfChannels; c++) chs.push(new Float32Array(rendered.getChannelData(c)));
        // 每段結尾做 15ms 微淡入淡出避免拼接爆音
        applyGainAndFadeToChannels(chs, targetRate, { fadeSec: Math.min(0.05, dur * 0.1) });
        tracks.push(chs);
      }

      const merged = mergePcmTracks(tracks, targetRate, { mono, gapSec });
      const wavBytes = encodePcmChannelsToWavBytes(merged.channels, merged.sampleRate);
      const blob = new Blob([wavBytes], { type: "audio/wav" });
      if (amOutUrl) URL.revokeObjectURL(amOutUrl);
      amOutUrl = URL.createObjectURL(blob);
      amPlayer.src = amOutUrl;
      amPlayer.classList.remove("hidden");
      recordLocalSavings(totalInBytes);
      onSavingsUpdate?.();
      downloadBlob(blob, `LiteBox_合併音訊_${amFiles.length}段.wav`);
      showToast(`已於本地合併 ${amFiles.length} 段音訊（總長 ${merged.durationSec.toFixed(1)}s · ${fmtBytes(blob.size)}）`);
    } catch (err) {
      showToast(err.message || "本地音訊合併失敗", true);
    } finally {
      amRunBtn.disabled = amFiles.length < 2;
    }
  });

  // === 工具 26：純文字／日誌個資與 API Key 一鍵脫敏器（0% VPS CPU） ===
  const piiIn = container.querySelector("#tb-pii-in");
  const piiOut = container.querySelector("#tb-pii-out");
  const piiStatus = container.querySelector("#tb-pii-status");
  const runPiiMask = () => {
    const res = redactSensitiveText(piiIn.value, {
      secrets: container.querySelector("#tb-pii-sec").checked,
      email: container.querySelector("#tb-pii-email").checked,
      phone: container.querySelector("#tb-pii-phone").checked,
      twId: container.querySelector("#tb-pii-twid").checked,
      card: container.querySelector("#tb-pii-card").checked,
      ip: container.querySelector("#tb-pii-ip").checked,
      customTerms: container.querySelector("#tb-pii-custom").value,
    });
    piiOut.value = res.output;
    piiStatus.textContent = `已於本地遮蔽共 ${res.totalRedacted} 處敏感資訊（金鑰 ${res.counts.secrets} · Email ${res.counts.email} · 電話 ${res.counts.phone} · 身分證 ${res.counts.twId} · 卡號 ${res.counts.card} · IP ${res.counts.ip} · 自訂 ${res.counts.custom}）`;
  };
  container.querySelector("#tb-pii-run").addEventListener("click", runPiiMask);
  container.querySelector("#tb-pii-copy").addEventListener("click", async () => {
    if (!piiOut.value) runPiiMask();
    const ok = await copyTextSafe(piiOut.value);
    showToast(ok ? "已複製脫敏後的安全文字" : "無法寫入剪貼簿，請手動全選複製。", !ok);
  });
  runPiiMask();

  // === 工具 27：圖片／檔案 Base64 Data-URI 雙向互轉（0% VPS CPU） ===
  const duFile = container.querySelector("#tb-du-file");
  const duText = container.querySelector("#tb-du-text");
  const duMeta = container.querySelector("#tb-du-meta");
  const duImgWrap = container.querySelector("#tb-du-img-wrap");
  const duImg = container.querySelector("#tb-du-img");

  duFile.addEventListener("change", () => {
    const f = duFile.files?.[0];
    duFile.value = "";
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) {
      showToast("Data-URI 建議僅用於 5 MB 以下檔案，避免瀏覽器文字框卡頓。", true);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const uri = String(reader.result || "");
      duText.value = uri;
      duMeta.textContent = `${f.name} · 原始 ${fmtBytes(f.size)} → Base64 字串 ${uri.length.toLocaleString()} 字元`;
      if (f.type.startsWith("image/")) {
        duImg.src = uri;
        duImgWrap.classList.remove("hidden");
      } else {
        duImgWrap.classList.add("hidden");
      }
      recordLocalSavings(f.size);
      onSavingsUpdate?.();
    };
    reader.readAsDataURL(f);
  });

  container.querySelector("#tb-du-copy").addEventListener("click", async () => {
    if (!duText.value.trim()) return;
    const ok = await copyTextSafe(duText.value.trim());
    showToast(ok ? "已複製 Data-URI 字串" : "無法寫入剪貼簿，請手動全選複製。", !ok);
  });

  container.querySelector("#tb-du-decode").addEventListener("click", async () => {
    try {
      const info = parseDataUriMeta(duText.value);
      const res = await fetch(duText.value.trim());
      const blob = await res.blob();
      if (info.mime.startsWith("image/")) {
        duImg.src = duText.value.trim();
        duImgWrap.classList.remove("hidden");
      }
      duMeta.textContent = `解析成功：${info.mime}（約 ${fmtBytes(blob.size)}）`;
      downloadBlob(blob, `LiteBox_decoded.${info.ext}`);
      showToast(`已於本地還原下載 .${info.ext.toUpperCase()}（${fmtBytes(blob.size)}）`);
    } catch (err) {
      showToast(err.message || "Data-URI 解析失敗", true);
    }
  });

  // === 工具 28：PDF 斷行修復・全半形・行去重排序（0% VPS CPU） ===
  const tcText = container.querySelector("#tb-tc-text");
  const tcStatus = container.querySelector("#tb-tc-status");
  container.querySelector("#tb-tc-join").addEventListener("click", () => {
    tcText.value = smartJoinPdfLineBreaks(tcText.value);
    tcStatus.textContent = "已智慧合併 PDF 異常硬斷行並保留段落結構。";
  });
  container.querySelector("#tb-tc-half").addEventListener("click", () => {
    tcText.value = convertFullHalfWidth(tcText.value, "toHalf");
    tcStatus.textContent = "已將全形英數與全形空白轉為半形。";
  });
  container.querySelector("#tb-tc-full").addEventListener("click", () => {
    tcText.value = convertFullHalfWidth(tcText.value, "toFull");
    tcStatus.textContent = "已將半形英數轉為全形。";
  });
  container.querySelector("#tb-tc-dedupe").addEventListener("click", () => {
    const r = cleanAndSortLines(tcText.value, { dedupe: true });
    tcText.value = r.output;
    tcStatus.textContent = `去重完成：原 ${r.beforeCount} 行 → 保留 ${r.afterCount} 行（移除 ${r.removedCount} 行重複）。`;
  });
  container.querySelector("#tb-tc-sort-asc").addEventListener("click", () => {
    const r = cleanAndSortLines(tcText.value, { sort: "asc" });
    tcText.value = r.output;
    tcStatus.textContent = `已依 A→Z 升冪排序（共 ${r.afterCount} 行）。`;
  });
  container.querySelector("#tb-tc-sort-desc").addEventListener("click", () => {
    const r = cleanAndSortLines(tcText.value, { sort: "desc" });
    tcText.value = r.output;
    tcStatus.textContent = `已依 Z→A 降冪排序（共 ${r.afterCount} 行）。`;
  });
  container.querySelector("#tb-tc-copy").addEventListener("click", async () => {
    const ok = await copyTextSafe(tcText.value);
    showToast(ok ? "已複製整理後文字" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 29：影音碼率・容量・印刷 DPI 換算機（0% VPS CPU） ===
  const updateUnitCalc = () => {
    const vb = computeVideoBitrateBudget(
      container.querySelector("#tb-uc-dur").value,
      container.querySelector("#tb-uc-mb").value,
      container.querySelector("#tb-uc-aud").value
    );
    container.querySelector("#tb-uc-vid-out").textContent =
      `總碼率約 ${vb.totalKbps} kbps → 建議視訊碼率 ${vb.videoKbps} kbps（音訊 ${vb.audioKbps} kbps · 推薦解析度 ${vb.recommendedRes}）`;

    const ps = computePrintSize(
      container.querySelector("#tb-uc-pxw").value,
      container.querySelector("#tb-uc-pxh").value,
      container.querySelector("#tb-uc-dpi").value
    );
    container.querySelector("#tb-uc-dpi-out").textContent =
      `印刷尺寸 ${ps.mmW}×${ps.mmH} mm（${ps.inchW}×${ps.inchH} 吋 @ ${ps.dpi} DPI · ${ps.megapixels} MP）`;

    const rawBytes = (Number(container.querySelector("#tb-uc-size").value) || 0) * (Number(container.querySelector("#tb-uc-unit").value) || 1);
    const cs = convertStorageBytes(rawBytes);
    container.querySelector("#tb-uc-cap-out").textContent =
      `= ${cs.mib} MiB（${cs.mb} MB / ${cs.gib} GiB）｜傳輸預估：10M 約 ${cs.secAt10Mbps}s · 100M 約 ${cs.secAt100Mbps}s · 1G 約 ${cs.secAt1Gbps}s`;
  };
  ["#tb-uc-dur", "#tb-uc-mb", "#tb-uc-aud", "#tb-uc-pxw", "#tb-uc-pxh", "#tb-uc-dpi", "#tb-uc-size", "#tb-uc-unit"].forEach((sel) => {
    const el = container.querySelector(sel);
    el?.addEventListener("input", updateUnitCalc);
    el?.addEventListener("change", updateUnitCalc);
  });
  updateUnitCalc();

  // === 工具 30：智慧純色去背透明化魔術棒（BFS 連通去背，0% VPS CPU） ===
  let bgSrcCanvas = null;
  let bgName = "cutout";
  let bgBytes = 0;
  const bgInput = container.querySelector("#tb-bg-input");
  const bgColorIn = container.querySelector("#tb-bg-color");
  const bgModeSel = container.querySelector("#tb-bg-mode");
  const bgTolIn = container.querySelector("#tb-bg-tol");
  const bgFeaIn = container.querySelector("#tb-bg-fea");
  const bgCanvas = container.querySelector("#tb-bg-canvas");
  const bgDlBtn = container.querySelector("#tb-bg-dl");
  const bgStatusEl = container.querySelector("#tb-bg-status");

  function hexToRgbTriplet(hex) {
    const h = String(hex || "#ffffff").replace("#", "");
    return [
      parseInt(h.slice(0, 2), 16) || 255,
      parseInt(h.slice(2, 4), 16) || 255,
      parseInt(h.slice(4, 6), 16) || 255,
    ];
  }

  function renderBgRemove() {
    container.querySelector("#tb-bg-tol-val").textContent = bgTolIn.value;
    container.querySelector("#tb-bg-fea-val").textContent = bgFeaIn.value;
    if (!bgSrcCanvas) return;

    const w = bgSrcCanvas.width;
    const h = bgSrcCanvas.height;
    bgCanvas.width = w;
    bgCanvas.height = h;
    const ctx = bgCanvas.getContext("2d");
    ctx.drawImage(bgSrcCanvas, 0, 0);
    const idata = ctx.getImageData(0, 0, w, h);
    const stats = removeBackgroundRgba(idata.data, w, h, {
      bgColor: hexToRgbTriplet(bgColorIn.value),
      tolerance: Number(bgTolIn.value),
      feather: Number(bgFeaIn.value),
      floodFill: bgModeSel.value === "flood",
    });
    ctx.putImageData(idata, 0, 0);
    bgCanvas.classList.remove("hidden");
    bgDlBtn.disabled = false;
    const pct = stats.totalPixels > 0 ? ((stats.clearedPixels / stats.totalPixels) * 100).toFixed(1) : "0";
    bgStatusEl.textContent = `已透明化 ${pct}% 背景像素（${w}×${h} · 點擊預覽圖可重吸目標去背色 · 0% VPS）`;
  }

  bgInput.addEventListener("change", async () => {
    const f = bgInput.files?.[0];
    bgInput.value = "";
    if (!f) return;
    try {
      const rendered = await renderImageToCanvas(f, { maxDim: 2200 });
      if (bgSrcCanvas) releaseCanvas(bgSrcCanvas);
      bgSrcCanvas = rendered.canvas;
      bgName = f.name.replace(/\.[^.]+$/, "");
      bgBytes = f.size;
      // 自動偵測左上角像素色作為初始去背色
      const p0 = bgSrcCanvas.getContext("2d").getImageData(0, 0, 1, 1).data;
      bgColorIn.value =
        "#" + [p0[0], p0[1], p0[2]].map((v) => v.toString(16).padStart(2, "0")).join("");
      renderBgRemove();
    } catch (err) {
      showToast(err.message || "無法讀取圖片", true);
    }
  });

  bgCanvas.addEventListener("click", (e) => {
    if (!bgSrcCanvas) return;
    const rect = bgCanvas.getBoundingClientRect();
    const x = Math.max(0, Math.min(bgSrcCanvas.width - 1, Math.floor(((e.clientX - rect.left) * bgSrcCanvas.width) / Math.max(1, rect.width))));
    const y = Math.max(0, Math.min(bgSrcCanvas.height - 1, Math.floor(((e.clientY - rect.top) * bgSrcCanvas.height) / Math.max(1, rect.height))));
    const px = bgSrcCanvas.getContext("2d").getImageData(x, y, 1, 1).data;
    bgColorIn.value = "#" + [px[0], px[1], px[2]].map((v) => v.toString(16).padStart(2, "0")).join("");
    renderBgRemove();
  });

  [bgColorIn, bgModeSel, bgTolIn, bgFeaIn].forEach((el) => {
    el.addEventListener("input", renderBgRemove);
    el.addEventListener("change", renderBgRemove);
  });

  bgDlBtn.addEventListener("click", async () => {
    if (!bgSrcCanvas) return;
    const blob = await new Promise((resolve) => bgCanvas.toBlob(resolve, "image/png"));
    if (!blob) return;
    recordLocalSavings(bgBytes);
    onSavingsUpdate?.();
    downloadBlob(blob, `${bgName}_transparent.png`);
    showToast(`已於本地匯出透明去背 PNG（${fmtBytes(blob.size)}）`);
  });

  // === 工具 31：AES-256-GCM 端對端檔案加密／解密保險箱（0% VPS） ===
  const vaultInput = container.querySelector("#tb-vault-input");
  const vaultPw = container.querySelector("#tb-vault-pw");
  const vaultEncBtn = container.querySelector("#tb-vault-enc");
  const vaultDecBtn = container.querySelector("#tb-vault-dec");
  const vaultStatus = container.querySelector("#tb-vault-status");
  let vaultFile = null;

  const syncVaultButtons = () => {
    const hasFile = Boolean(vaultFile);
    const hasPw = (vaultPw.value || "").length > 0;
    vaultEncBtn.disabled = !hasFile || (vaultPw.value || "").length < 4;
    vaultDecBtn.disabled = !hasFile || !hasPw;
  };

  const loadVaultFile = (f) => {
    vaultFile = f || null;
    if (!vaultFile) return;
    const isEnc = /\.lbxenc$/i.test(vaultFile.name);
    vaultStatus.textContent = `已選取「${vaultFile.name}」（${fmtBytes(vaultFile.size)}）— ${isEnc ? "偵測為 .lbxenc 加密檔，輸入密碼後點「解密還原原檔」" : "輸入至少 4 字元密碼後點「AES-256 加密」"}。`;
    syncVaultButtons();
  };

  vaultInput.addEventListener("change", () => {
    const f = vaultInput.files?.[0] || null;
    vaultInput.value = "";
    loadVaultFile(f);
  });
  vaultPw.addEventListener("input", syncVaultButtons);

  vaultEncBtn.addEventListener("click", async () => {
    if (!vaultFile) return;
    vaultEncBtn.disabled = true;
    vaultDecBtn.disabled = true;
    vaultStatus.textContent = "正在於瀏覽器執行 PBKDF2-SHA256 金鑰派生與 AES-256-GCM 加密…";
    try {
      const res = await encryptFileVaultLocally(vaultFile, vaultPw.value);
      downloadBlob(res.blob, res.filename);
      onSavingsUpdate?.();
      vaultStatus.textContent = `加密完成！已下載 ${res.filename}（${fmtBytes(res.size)} · 0% VPS）。請妥善保存密碼，忘記無法找回。`;
      showToast(`已於本地完成 AES-256 加密：${res.filename}`);
    } catch (err) {
      vaultStatus.textContent = `加密失敗：${err.message || "未知錯誤"}`;
      showToast(err.message || "加密失敗", true);
    } finally {
      syncVaultButtons();
    }
  });

  vaultDecBtn.addEventListener("click", async () => {
    if (!vaultFile) return;
    vaultEncBtn.disabled = true;
    vaultDecBtn.disabled = true;
    vaultStatus.textContent = "正在於瀏覽器驗證標頭與 AES-256-GCM 密文完整性…";
    try {
      const res = await decryptFileVaultLocally(vaultFile, vaultPw.value);
      downloadBlob(res.blob, res.filename);
      onSavingsUpdate?.();
      vaultStatus.textContent = `解密並驗證完整性通過！已還原原檔「${res.filename}」（${fmtBytes(res.size)} · 0% VPS）。`;
      showToast(`已解密還原：${res.filename}`);
    } catch (err) {
      vaultStatus.textContent = err.message || "解密失敗";
      showToast(err.message || "解密失敗", true);
    } finally {
      syncVaultButtons();
    }
  });

  // === 工具 32：本地零上傳螢幕／視窗錄影機（getDisplayMedia + MediaRecorder，0% VPS） ===
  const srecAudioChk = container.querySelector("#tb-srec-audio");
  const srecStartBtn = container.querySelector("#tb-srec-start");
  const srecStopBtn = container.querySelector("#tb-srec-stop");
  const srecDlBtn = container.querySelector("#tb-srec-dl");
  const srecTimerEl = container.querySelector("#tb-srec-timer");
  const srecStatusEl = container.querySelector("#tb-srec-status");
  const srecVideoEl = container.querySelector("#tb-srec-video");
  let srecStream = null;
  let srecRecorder = null;
  let srecChunks = [];
  let srecBlob = null;
  let srecUrl = null;
  let srecTicker = null;
  let srecStartedAt = 0;

  const stopScreenRecordingCleanup = () => {
    if (srecTicker) {
      clearInterval(srecTicker);
      srecTicker = null;
    }
    if (srecStream) {
      srecStream.getTracks().forEach((t) => t.stop());
      srecStream = null;
    }
    srecStartBtn.disabled = false;
    srecStopBtn.disabled = true;
  };

  srecStartBtn.addEventListener("click", async () => {
    if (!navigator.mediaDevices?.getDisplayMedia || typeof MediaRecorder === "undefined") {
      srecStatusEl.textContent = "此瀏覽器不支援螢幕錄製 API（建議改用桌面版 Chrome／Edge／Safari／Firefox）。";
      showToast("此瀏覽器不支援螢幕錄製", true);
      return;
    }
    try {
      srecStream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 30, max: 30 } },
        audio: Boolean(srecAudioChk.checked),
      });
      const mimeCandidates = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm"];
      const mimeType = mimeCandidates.find((m) => MediaRecorder.isTypeSupported(m)) || "";
      srecChunks = [];
      srecBlob = null;
      srecDlBtn.disabled = true;
      srecRecorder = mimeType
        ? new MediaRecorder(srecStream, { mimeType, videoBitsPerSecond: 2_000_000 })
        : new MediaRecorder(srecStream);

      srecRecorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) srecChunks.push(ev.data);
      };
      srecRecorder.onstop = () => {
        stopScreenRecordingCleanup();
        if (!srecChunks.length) return;
        srecBlob = new Blob(srecChunks, { type: srecRecorder.mimeType || "video/webm" });
        if (srecUrl) URL.revokeObjectURL(srecUrl);
        srecUrl = URL.createObjectURL(srecBlob);
        srecVideoEl.src = srecUrl;
        srecVideoEl.classList.remove("hidden");
        srecDlBtn.disabled = false;
        recordLocalSavings(srecBlob.size);
        onSavingsUpdate?.();
        srecStatusEl.textContent = `錄製完成（${fmtBytes(srecBlob.size)} · 0% VPS），可立即預覽或下載 .WEBM。`;
        showToast(`螢幕錄影完成（${fmtBytes(srecBlob.size)}）`);
      };

      // 若使用者從系統浮動條點選「停止分享」，自動收尾輸出
      srecStream.getVideoTracks().forEach((tr) => {
        tr.addEventListener("ended", () => {
          if (srecRecorder && srecRecorder.state !== "inactive") srecRecorder.stop();
        });
      });

      srecRecorder.start(500);
      srecStartedAt = Date.now();
      srecTimerEl.textContent = "00:00";
      srecTicker = setInterval(() => {
        const sec = Math.floor((Date.now() - srecStartedAt) / 1000);
        srecTimerEl.textContent = `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
      }, 500);
      srecStartBtn.disabled = true;
      srecStopBtn.disabled = false;
      srecStatusEl.textContent = "正在於本地錄製螢幕中（全程不連網上傳）…點「停止錄製」即可完成。";
    } catch (err) {
      stopScreenRecordingCleanup();
      srecStatusEl.textContent = err?.name === "NotAllowedError" ? "已取消螢幕分享授權。" : err?.message || "無法啟動螢幕錄製";
    }
  });

  srecStopBtn.addEventListener("click", () => {
    if (srecRecorder && srecRecorder.state !== "inactive") {
      srecRecorder.stop();
    } else {
      stopScreenRecordingCleanup();
    }
  });

  srecDlBtn.addEventListener("click", () => {
    if (!srecBlob) return;
    const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
    downloadBlob(srecBlob, `LiteBox_螢幕錄影_${stamp}.webm`);
  });

  // === 工具 33：社群多尺寸一鍵裁切打包（Social Kit ZIP，0% VPS） ===
  const skInput = container.querySelector("#tb-sk-input");
  const skFmtSel = container.querySelector("#tb-sk-fmt");
  const skRunBtn = container.querySelector("#tb-sk-run");
  const skChecksEl = container.querySelector("#tb-sk-checks");
  const skStatusEl = container.querySelector("#tb-sk-status");
  let skFile = null;

  skChecksEl.innerHTML = SOCIAL_KIT_PRESETS.map(
    (p) =>
      `<label class="inline-check"><input type="checkbox" data-sk-id="${p.id}" checked /><span>${esc(p.label)} <span class="mono" style="color:var(--ink-muted);">(${p.width}×${p.height})</span></span></label>`
  ).join("");

  skInput.addEventListener("change", () => {
    skFile = skInput.files?.[0] || null;
    skInput.value = "";
    if (!skFile) return;
    skRunBtn.disabled = false;
    skStatusEl.textContent = `已載入「${skFile.name}」（${fmtBytes(skFile.size)}），勾選所需社群尺寸後點擊一鍵裁切打包。`;
  });

  skRunBtn.addEventListener("click", async () => {
    if (!skFile) return;
    const pickedIds = new Set(
      [...skChecksEl.querySelectorAll("input[type='checkbox']:checked")].map((el) => el.dataset.skId)
    );
    const selected = SOCIAL_KIT_PRESETS.filter((p) => pickedIds.has(p.id));
    if (!selected.length) {
      showToast("請至少勾選 1 個社群輸出尺寸。", true);
      return;
    }
    skRunBtn.disabled = true;
    skStatusEl.textContent = `正在於瀏覽器本地裁切 ${selected.length} 種社群尺寸並打包 ZIP…`;
    const fmt = skFmtSel.value || "jpg";
    const mime = fmt === "png" ? "image/png" : fmt === "webp" ? "image/webp" : "image/jpeg";
    const stem = skFile.name.replace(/\.[^.]+$/, "");
    let bmp = null;
    try {
      bmp = await decodeImageBitmapSafe(skFile);
      const entries = [];
      for (const preset of selected) {
        const rect = computeCoverCropRect(bmp.width, bmp.height, preset.width, preset.height);
        const c = document.createElement("canvas");
        c.width = rect.dw;
        c.height = rect.dh;
        try {
          const ctx = c.getContext("2d");
          ctx.imageSmoothingEnabled = true;
          ctx.imageSmoothingQuality = "high";
          if (fmt === "jpg") {
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, rect.dw, rect.dh);
          }
          ctx.drawImage(bmp, rect.sx, rect.sy, rect.sw, rect.sh, 0, 0, rect.dw, rect.dh);
          const blob = await new Promise((resolve) => c.toBlob(resolve, mime, 0.9));
          if (blob) entries.push({ name: `${stem}_${preset.suffix}.${fmt}`, blob });
        } finally {
          releaseCanvas(c);
        }
      }
      if (!entries.length) throw new Error("瀏覽器無法編碼所選圖片格式。");
      const zipBlob = await buildZipStoredBlob(entries);
      downloadBlob(zipBlob, `${stem}_SocialKit_${entries.length}尺寸.zip`);
      recordLocalSavings(skFile.size);
      onSavingsUpdate?.();
      skStatusEl.textContent = `打包完成！已產出 ${entries.length} 張社群裁切圖（ZIP 共 ${fmtBytes(zipBlob.size)} · 0% VPS）。`;
      showToast(`已於本地打包 ${entries.length} 種社群尺寸 ZIP`);
    } catch (err) {
      skStatusEl.textContent = err.message || "社群裁切打包失敗";
      showToast(err.message || "社群裁切打包失敗", true);
    } finally {
      bmp?.close?.();
      skRunBtn.disabled = !skFile;
    }
  });

  // === 工具 34：.env / JSON / Docker YAML / Query 設定檔離線互轉（0% VPS） ===
  const cfgFrom = container.querySelector("#tb-cfg-from");
  const cfgTo = container.querySelector("#tb-cfg-to");
  const cfgSort = container.querySelector("#tb-cfg-sort");
  const cfgIn = container.querySelector("#tb-cfg-in");
  const cfgOut = container.querySelector("#tb-cfg-out");
  const cfgRunBtn = container.querySelector("#tb-cfg-run");
  const cfgCopyBtn = container.querySelector("#tb-cfg-copy");
  const cfgStatus = container.querySelector("#tb-cfg-status");

  const runConfigConv = () => {
    try {
      const res = convertConfigFormat(cfgIn.value, cfgFrom.value, cfgTo.value, { sortKeys: Boolean(cfgSort.checked) });
      cfgOut.value = res.output;
      cfgStatus.textContent = `已完成 ${cfgFrom.value.toUpperCase()} → ${cfgTo.value.toUpperCase()} 轉換（共 ${res.count} 組鍵值 · 0% VPS）。`;
    } catch (err) {
      cfgOut.value = "";
      cfgStatus.textContent = `轉換錯誤：${err.message || "格式不正確"}`;
    }
  };
  cfgRunBtn.addEventListener("click", runConfigConv);
  cfgCopyBtn.addEventListener("click", async () => {
    if (!cfgOut.value) return;
    const ok = await copyTextSafe(cfgOut.value);
    showToast(ok ? "已複製轉換結果" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 35：離線標準條碼產生器（Code 128-B / EAN-13，0% VPS） ===
  const bcType = container.querySelector("#tb-bc-type");
  const bcVal = container.querySelector("#tb-bc-val");
  const bcScale = container.querySelector("#tb-bc-scale");
  const bcShowText = container.querySelector("#tb-bc-showtext");
  const bcPreview = container.querySelector("#tb-bc-preview");
  const bcStatus = container.querySelector("#tb-bc-status");
  const bcDlSvg = container.querySelector("#tb-bc-dl-svg");
  const bcDlPng = container.querySelector("#tb-bc-dl-png");
  let lastBarcodeSvg = null;

  const updateBarcode = () => {
    try {
      const mode = bcType.value;
      const encoded = mode === "ean13" ? encodeEan13(bcVal.value) : encodeCode128B(bcVal.value);
      const rendered = renderBarcodeSvg(encoded, {
        barWidth: Number(bcScale.value) || 2,
        height: 86,
        showText: Boolean(bcShowText.checked),
      });
      lastBarcodeSvg = { ...rendered, encoded };
      bcPreview.innerHTML = rendered.svg;
      bcStatus.textContent =
        mode === "ean13"
          ? `EAN-13 有效（完整 13 碼：${encoded.fullDigits}，檢核碼 ${encoded.checkDigit} · ${rendered.width}×${rendered.height}px · 0% VPS）。`
          : `Code 128-B 已產生（校驗值 ${encoded.checksum} · ${rendered.width}×${rendered.height}px · 0% VPS）。`;
    } catch (err) {
      lastBarcodeSvg = null;
      bcPreview.innerHTML = `<span style="color:#b91c1c; font-size:13px;">${esc(err.message || "條碼內容不合法")}</span>`;
      bcStatus.textContent = err.message || "條碼產生失敗";
    }
  };

  bcType.addEventListener("change", () => {
    if (bcType.value === "ean13" && !/^\d{12,13}$/.test(bcVal.value.replace(/[\s-]/g, ""))) {
      bcVal.value = "471008841234";
    } else if (bcType.value === "code128" && /^\d{12,13}$/.test(bcVal.value.trim())) {
      bcVal.value = "LITEBOX-2026";
    }
    updateBarcode();
  });
  bcVal.addEventListener("input", updateBarcode);
  bcScale.addEventListener("change", updateBarcode);
  bcShowText.addEventListener("change", updateBarcode);
  updateBarcode();

  bcDlSvg.addEventListener("click", () => {
    if (!lastBarcodeSvg) return;
    const blob = new Blob([lastBarcodeSvg.svg], { type: "image/svg+xml;charset=utf-8" });
    downloadBlob(blob, `barcode_${lastBarcodeSvg.encoded.format.toLowerCase()}.svg`);
    showToast("已下載向量條碼 .SVG");
  });

  bcDlPng.addEventListener("click", async () => {
    if (!lastBarcodeSvg) return;
    const svgBlob = new Blob([lastBarcodeSvg.svg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(svgBlob);
    try {
      const img = new Image();
      await new Promise((resolve, reject) => {
        img.onload = resolve;
        img.onerror = () => reject(new Error("瀏覽器無法光柵化條碼 SVG"));
        img.src = url;
      });
      const c = document.createElement("canvas");
      const safeDim = clampCanvasDimensions(lastBarcodeSvg.width * 2, lastBarcodeSvg.height * 2);
      c.width = safeDim.width;
      c.height = safeDim.height;
      try {
        const ctx = c.getContext("2d");
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.drawImage(img, 0, 0, c.width, c.height);
        const pngBlob = await new Promise((resolve) => c.toBlob(resolve, "image/png"));
        if (pngBlob) {
          downloadBlob(pngBlob, `barcode_${lastBarcodeSvg.encoded.format.toLowerCase()}.png`);
          showToast("已下載高清條碼 .PNG（0% VPS）");
        }
      } finally {
        releaseCanvas(c);
      }
    } catch (err) {
      showToast(err.message || "條碼匯出 PNG 失敗", true);
    } finally {
      URL.revokeObjectURL(url);
    }
  });

  // === 工具 36：JSON 深度語意比對與 TS / Python 型別產生器（0% VPS） ===
  const jsLeft = container.querySelector("#tb-js-left");
  const jsRight = container.querySelector("#tb-js-right");
  const jsOut = container.querySelector("#tb-js-out");
  const jsRoot = container.querySelector("#tb-js-root");
  const jsStatus = container.querySelector("#tb-js-status");

  const parseLeftJson = () => {
    const raw = (jsLeft.value || "").trim();
    if (!raw) throw new Error("請先於左側貼上合法的 JSON 資料。");
    return JSON.parse(raw);
  };

  container.querySelector("#tb-js-diff").addEventListener("click", () => {
    try {
      const a = parseLeftJson();
      const rawR = (jsRight.value || "").trim();
      if (!rawR) throw new Error("請於右側貼上要比對的新版 JSON。");
      const b = JSON.parse(rawR);
      const res = diffJsonSemantic(a, b);
      if (res.stats.equal) {
        jsOut.value = "兩份 JSON 語意完全一致（忽略鍵順序與空白差異）。";
        jsStatus.textContent = "比對完成：0 項差異（語意完全一致 · 0% VPS）。";
        return;
      }
      const lines = res.changes.map((ch) => {
        if (ch.type === "added") return `[+ 新增] ${ch.path} = ${JSON.stringify(ch.after)}`;
        if (ch.type === "removed") return `[- 移除] ${ch.path} (原為 ${JSON.stringify(ch.before)})`;
        return `[~ 變更] ${ch.path}: ${JSON.stringify(ch.before)} -> ${JSON.stringify(ch.after)}`;
      });
      if (res.truncated) lines.push("…（差異超過 400 筆已截斷顯示）");
      jsOut.value = lines.join("\n");
      jsStatus.textContent = `比對完成：新增 ${res.stats.added}、移除 ${res.stats.removed}、變更 ${res.stats.changed}（0% VPS）。`;
    } catch (err) {
      jsOut.value = "";
      jsStatus.textContent = `JSON 解析或比對失敗：${err.message}`;
    }
  });

  container.querySelector("#tb-js-ts").addEventListener("click", () => {
    try {
      const data = parseLeftJson();
      jsOut.value = jsonToTypeScript(data, jsRoot.value || "ApiPayload");
      jsStatus.textContent = "已由左側 JSON 產生 TypeScript Interface 定義（0% VPS）。";
    } catch (err) {
      jsStatus.textContent = `解析失敗：${err.message}`;
    }
  });

  container.querySelector("#tb-js-py").addEventListener("click", () => {
    try {
      const data = parseLeftJson();
      jsOut.value = jsonToPythonDataclass(data, jsRoot.value || "ApiPayload");
      jsStatus.textContent = "已由左側 JSON 產生 Python @dataclass 定義（0% VPS）。";
    } catch (err) {
      jsStatus.textContent = `解析失敗：${err.message}`;
    }
  });

  container.querySelector("#tb-js-paths").addEventListener("click", () => {
    try {
      const data = parseLeftJson();
      const lines = flattenJsonPaths(data);
      jsOut.value = lines.join("\n");
      jsStatus.textContent = `已展開 ${lines.length} 條 JSON 扁平化鍵值路徑（0% VPS）。`;
    } catch (err) {
      jsStatus.textContent = `解析失敗：${err.message}`;
    }
  });

  container.querySelector("#tb-js-copy").addEventListener("click", async () => {
    if (!jsOut.value) return;
    const ok = await copyTextSafe(jsOut.value);
    showToast(ok ? "已複製 JSON 工具輸出" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 37：萬用表格互轉工坊（Excel TSV / CSV / Markdown / HTML / JSON / SQL，0% VPS） ===
  const tfTo = container.querySelector("#tb-tf-to");
  const tfSqlName = container.querySelector("#tb-tf-sqlname");
  const tfIn = container.querySelector("#tb-tf-in");
  const tfOut = container.querySelector("#tb-tf-out");
  const tfStatus = container.querySelector("#tb-tf-status");

  const runTableForge = () => {
    try {
      const parsed = parseDelimitedOrMarkdownTable(tfIn.value);
      const out = convertTableToFormat(parsed, tfTo.value, { tableName: tfSqlName.value || "records" });
      tfOut.value = out;
      tfStatus.textContent = `已偵測來源為 ${parsed.detectedFormat.toUpperCase()}（${parsed.headers.length} 欄 × ${parsed.rows.length} 列）→ ${tfTo.value.toUpperCase()}（0% VPS）。`;
    } catch (err) {
      tfOut.value = "";
      tfStatus.textContent = `轉換失敗：${err.message}`;
    }
  };
  container.querySelector("#tb-tf-run").addEventListener("click", runTableForge);
  container.querySelector("#tb-tf-copy").addEventListener("click", async () => {
    if (!tfOut.value) runTableForge();
    if (!tfOut.value) return;
    const ok = await copyTextSafe(tfOut.value);
    showToast(ok ? "已複製表格轉換結果" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-tf-dl").addEventListener("click", () => {
    if (!tfOut.value) runTableForge();
    if (!tfOut.value) return;
    const fmt = tfTo.value;
    const extMap = { markdown: "md", json: "json", html: "html", sql: "sql", csv: "csv", tsv: "tsv" };
    const ext = extMap[fmt] || "txt";
    const prefix = fmt === "csv" ? "\uFEFF" : "";
    const blob = new Blob([prefix + tfOut.value], { type: "text/plain;charset=utf-8" });
    downloadBlob(blob, `litebox_table.${ext}`);
    showToast(`已於本地下載 .${ext.toUpperCase()} 檔案`);
  });

  // === 工具 38：照片無裁切補邊相框／模糊延伸背景／拍立得卡片（0% VPS） ===
  const bfInput = container.querySelector("#tb-bf-input");
  const bfRatio = container.querySelector("#tb-bf-ratio");
  const bfBg = container.querySelector("#tb-bf-bg");
  const bfPad = container.querySelector("#tb-bf-pad");
  const bfCaption = container.querySelector("#tb-bf-caption");
  const bfDlBtn = container.querySelector("#tb-bf-dl");
  const bfCanvas = container.querySelector("#tb-bf-canvas");
  const bfStatus = container.querySelector("#tb-bf-status");
  let bfFile = null;
  let bfBmp = null;

  const renderBorderFrame = () => {
    if (!bfBmp) return;
    const [rw, rh] = (bfRatio.value || "1080x1080").split("x").map(Number);
    const safeDim = clampCanvasDimensions(rw || 1080, rh || 1080);
    const caption = (bfCaption.value || "").trim();
    const extraBot = caption ? Math.round(safeDim.height * 0.11) : 0;
    const layout = computeLetterboxLayout(
      bfBmp.width,
      bfBmp.height,
      safeDim.width,
      safeDim.height,
      Number(bfPad.value) || 0.08,
      extraBot
    );
    bfCanvas.width = layout.canvasW;
    bfCanvas.height = layout.canvasH;
    const ctx = bfCanvas.getContext("2d");
    const bgMode = bfBg.value || "white";

    if (bgMode === "blur") {
      const cover = computeCoverCropRect(bfBmp.width, bfBmp.height, layout.canvasW, layout.canvasH);
      ctx.save();
      ctx.filter = "blur(28px) brightness(0.88)";
      ctx.drawImage(bfBmp, cover.sx, cover.sy, cover.sw, cover.sh, -36, -36, layout.canvasW + 72, layout.canvasH + 72);
      ctx.restore();
    } else {
      ctx.fillStyle = bgMode === "dark" ? "#0f172a" : bgMode === "cream" ? "#faf6ee" : "#ffffff";
      ctx.fillRect(0, 0, layout.canvasW, layout.canvasH);
    }

    ctx.save();
    ctx.shadowColor = bgMode === "dark" ? "rgba(0,0,0,0.45)" : "rgba(15,23,42,0.16)";
    ctx.shadowBlur = Math.round(layout.canvasW * 0.022);
    ctx.shadowOffsetY = Math.round(layout.canvasW * 0.008);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bfBmp, layout.dx, layout.dy, layout.dw, layout.dh);
    ctx.restore();

    if (caption) {
      ctx.save();
      ctx.fillStyle = bgMode === "dark" || bgMode === "blur" ? "#f8fafc" : "#334155";
      ctx.font = `600 ${Math.max(20, Math.round(layout.canvasW * 0.028))}px "PingFang TC", "Noto Sans TC", system-ui, sans-serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      if (bgMode === "blur") {
        ctx.shadowColor = "rgba(0,0,0,0.55)";
        ctx.shadowBlur = 8;
      }
      ctx.fillText(caption, Math.round(layout.canvasW / 2), layout.captionY, Math.round(layout.canvasW * 0.86));
      ctx.restore();
    }

    bfCanvas.classList.remove("hidden");
    bfDlBtn.disabled = false;
    bfStatus.textContent = `已無裁切排入 ${layout.canvasW}×${layout.canvasH}（照片區 ${layout.dw}×${layout.dh} · 0% VPS）。`;
  };

  bfInput.addEventListener("change", async () => {
    const f = bfInput.files?.[0];
    bfInput.value = "";
    if (!f) return;
    try {
      const nextBmp = await decodeImageBitmapSafe(f);
      bfBmp?.close?.();
      bfFile = f;
      bfBmp = nextBmp;
      renderBorderFrame();
    } catch (err) {
      showToast(err.message || "無法讀取圖片", true);
    }
  });
  [bfRatio, bfBg, bfPad].forEach((el) => el.addEventListener("change", renderBorderFrame));
  bfCaption.addEventListener("input", renderBorderFrame);

  bfDlBtn.addEventListener("click", async () => {
    if (!bfFile || !bfBmp) return;
    const blob = await new Promise((resolve) => bfCanvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!blob) return;
    const stem = bfFile.name.replace(/\.[^.]+$/, "");
    downloadBlob(blob, `${stem}_framed.jpg`);
    recordLocalSavings(bfFile.size);
    onSavingsUpdate?.();
    showToast("已於本地匯出無裁切相框卡片 (.JPG)");
  });

  // === 工具 39：繁中盤古之白・標點校正・AI 輸出淨化（0% VPS） ===
  const zhPangu = container.querySelector("#tb-zh-pangu");
  const zhPunct = container.querySelector("#tb-zh-punct");
  const zhStripMd = container.querySelector("#tb-zh-stripmd");
  const zhIn = container.querySelector("#tb-zh-in");
  const zhOut = container.querySelector("#tb-zh-out");
  const zhStatus = container.querySelector("#tb-zh-status");

  const runZhTypeset = () => {
    const res = formatZhTypeset(zhIn.value, {
      panguSpace: Boolean(zhPangu.checked),
      zhPunct: Boolean(zhPunct.checked),
      stripAiMarkdown: Boolean(zhStripMd.checked),
      tidyBlankLines: true,
    });
    zhOut.value = res.output;
    zhStatus.textContent = `排版完成（共 ${res.stats.chars} 字 · 補盤古空白 ${res.stats.spacesAdded} 處 · 標點校正 ${res.stats.punctFixed} 處 · 0% VPS）。`;
  };
  container.querySelector("#tb-zh-run").addEventListener("click", runZhTypeset);
  container.querySelector("#tb-zh-copy").addEventListener("click", async () => {
    if (!zhOut.value && zhIn.value.trim()) runZhTypeset();
    if (!zhOut.value) return;
    const ok = await copyTextSafe(zhOut.value);
    showToast(ok ? "已複製乾淨繁中貼文" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 40：Before / After 前後對比圖產生器（0% VPS） ===
  const abInA = container.querySelector("#tb-ab-a");
  const abInB = container.querySelector("#tb-ab-b");
  const abMode = container.querySelector("#tb-ab-mode");
  const abLa = container.querySelector("#tb-ab-la");
  const abLb = container.querySelector("#tb-ab-lb");
  const abDl = container.querySelector("#tb-ab-dl");
  const abCanvas = container.querySelector("#tb-ab-canvas");
  const abStatus = container.querySelector("#tb-ab-status");
  let abBmpA = null;
  let abBmpB = null;

  const drawBadge = (ctx, text, x, y) => {
    const label = String(text || "").trim();
    if (!label) return;
    ctx.save();
    ctx.font = '700 22px "PingFang TC", "Noto Sans TC", system-ui, sans-serif';
    const tw = Math.ceil(ctx.measureText(label).width);
    const pw = tw + 26;
    const ph = 38;
    ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, pw, ph, 19);
    else ctx.rect(x, y, pw, ph);
    ctx.fill();
    ctx.fillStyle = "#ffffff";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x + 13, y + ph / 2);
    ctx.restore();
  };

  const renderAbCompare = () => {
    if (!abBmpA || !abBmpB) return;
    const mode = abMode.value || "side";
    const targetW = mode === "stack" ? 1080 : 1440;
    const targetH = mode === "stack" ? 1350 : 900;
    const safeDim = clampCanvasDimensions(targetW, targetH);
    const layout = computeAbCompareLayout(safeDim.width, safeDim.height, mode, 6);
    abCanvas.width = layout.canvasW;
    abCanvas.height = layout.canvasH;
    const ctx = abCanvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, layout.canvasW, layout.canvasH);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";

    const cropA = computeCoverCropRect(abBmpA.width, abBmpA.height, layout.a.w, layout.a.h);
    ctx.drawImage(abBmpA, cropA.sx, cropA.sy, cropA.sw, cropA.sh, layout.a.x, layout.a.y, layout.a.w, layout.a.h);
    const cropB = computeCoverCropRect(abBmpB.width, abBmpB.height, layout.b.w, layout.b.h);
    ctx.drawImage(abBmpB, cropB.sx, cropB.sy, cropB.sw, cropB.sh, layout.b.x, layout.b.y, layout.b.w, layout.b.h);

    ctx.fillStyle = "#ffffff";
    ctx.fillRect(layout.divider.x, layout.divider.y, layout.divider.w, layout.divider.h);
    drawBadge(ctx, abLa.value, layout.a.x + 18, layout.a.y + 18);
    drawBadge(ctx, abLb.value, layout.b.x + 18, layout.b.y + 18);

    abCanvas.classList.remove("hidden");
    abDl.disabled = false;
    abStatus.textContent = `已即時合成前後對比圖（${layout.canvasW}×${layout.canvasH} · 0% VPS）。`;
  };

  abInA.addEventListener("change", async () => {
    const f = abInA.files?.[0];
    abInA.value = "";
    if (!f) return;
    try {
      const next = await decodeImageBitmapSafe(f);
      abBmpA?.close?.();
      abBmpA = next;
      if (abBmpB) renderAbCompare();
      else abStatus.textContent = `已載入 Before 圖「${f.name}」，請再選取 After 圖。`;
    } catch (err) {
      showToast(err.message || "無法讀取 Before 圖", true);
    }
  });
  abInB.addEventListener("change", async () => {
    const f = abInB.files?.[0];
    abInB.value = "";
    if (!f) return;
    try {
      const next = await decodeImageBitmapSafe(f);
      abBmpB?.close?.();
      abBmpB = next;
      if (abBmpA) renderAbCompare();
      else abStatus.textContent = `已載入 After 圖「${f.name}」，請再選取 Before 圖。`;
    } catch (err) {
      showToast(err.message || "無法讀取 After 圖", true);
    }
  });
  [abMode, abLa, abLb].forEach((el) => el.addEventListener("input", renderAbCompare));
  abMode.addEventListener("change", renderAbCompare);

  abDl.addEventListener("click", async () => {
    if (!abBmpA || !abBmpB) return;
    const blob = await new Promise((resolve) => abCanvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!blob) return;
    downloadBlob(blob, "litebox_before_after.jpg");
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
    showToast("已於本地下載前後對比圖 (.JPG)");
  });

  // === 工具 41：離線 2FA TOTP 驗證碼計算／除錯器（0% VPS） ===
  const totpIn = container.querySelector("#tb-totp-secret");
  const totpPane = totpIn.closest(".tb-pane");
  const totpDigits = container.querySelector("#tb-totp-digits");
  const totpPeriod = container.querySelector("#tb-totp-period");
  const totpCodeEl = container.querySelector("#tb-totp-code");
  const totpNextEl = container.querySelector("#tb-totp-next");
  const totpMetaEl = container.querySelector("#tb-totp-meta");
  const totpCdEl = container.querySelector("#tb-totp-countdown");
  const totpCopyBtn = container.querySelector("#tb-totp-copy");
  const totpUriBtn = container.querySelector("#tb-totp-copy-uri");
  let lastTotp = null;

  const formatOtpCode = (c) => (c.length === 8 ? `${c.slice(0, 4)} ${c.slice(4)}` : `${c.slice(0, 3)} ${c.slice(3)}`);

  const renderTotp = () => {
    const raw = totpIn.value.trim();
    if (!raw) {
      lastTotp = null;
      totpCodeEl.textContent = "--- ---";
      totpNextEl.textContent = "";
      totpCdEl.textContent = "-- s";
      totpMetaEl.textContent = "請貼入密鑰或按「隨機測試密鑰」體驗即時倒數計算";
      totpCopyBtn.disabled = true;
      totpUriBtn.disabled = true;
      return;
    }
    try {
      const res = computeTotp(raw, Date.now(), {
        digits: Number(totpDigits.value) === 8 ? 8 : 6,
        period: Number(totpPeriod.value) || 30,
      });
      lastTotp = res;
      totpCodeEl.textContent = formatOtpCode(res.code);
      totpNextEl.textContent = `下一組預覽：${formatOtpCode(res.nextCode)}`;
      totpCdEl.textContent = `剩餘 ${res.remainingSec}s / ${res.period}s`;
      const tag = res.label || res.issuer || "Base32 密鑰";
      totpMetaEl.textContent = `${tag} · ${res.digits} 位數 · SHA-1（純本機即時計算）`;
      totpCopyBtn.disabled = false;
      totpUriBtn.disabled = false;
    } catch (err) {
      lastTotp = null;
      totpCodeEl.textContent = "格式錯誤";
      totpNextEl.textContent = "";
      totpCdEl.textContent = "-- s";
      totpMetaEl.textContent = err.message || "無法解析密鑰";
      totpCopyBtn.disabled = true;
      totpUriBtn.disabled = true;
    }
  };

  [totpIn, totpDigits, totpPeriod].forEach((el) => {
    el.addEventListener("input", renderTotp);
    el.addEventListener("change", renderTotp);
  });
  container.querySelector("#tb-totp-gen").addEventListener("click", () => {
    const rand = new Uint8Array(20);
    if (typeof crypto !== "undefined" && crypto.getRandomValues) crypto.getRandomValues(rand);
    else for (let i = 0; i < rand.length; i++) rand[i] = Math.floor(Math.random() * 256);
    totpIn.value = encodeBase32(rand);
    renderTotp();
    showToast("已於本機產生 160-bit 隨機 Base32 測試密鑰");
  });
  totpCopyBtn.addEventListener("click", async () => {
    if (!lastTotp) return;
    const ok = await copyTextSafe(lastTotp.code);
    showToast(ok ? `已複製驗證碼 ${lastTotp.code}` : "無法寫入剪貼簿", !ok);
  });
  totpUriBtn.addEventListener("click", async () => {
    if (!lastTotp) return;
    const ok = await copyTextSafe(lastTotp.otpauthUri);
    showToast(ok ? "已複製 otpauth:// URI（可直接貼至 QR Code 工具產生掃描碼）" : "無法寫入剪貼簿", !ok);
  });
  const totpTimerId = setInterval(() => {
    if (!document.hidden && totpPane && !totpPane.classList.contains("hidden") && totpIn.value.trim()) {
      renderTotp();
    }
  }, 1000);

  // === 工具 42：WCAG 2.1 無障礙色彩對比度檢測與 CSS 漸層工坊（0% VPS） ===
  const wcagFgPick = container.querySelector("#tb-wcag-fg-pick");
  const wcagFg = container.querySelector("#tb-wcag-fg");
  const wcagBgPick = container.querySelector("#tb-wcag-bg-pick");
  const wcagBg = container.querySelector("#tb-wcag-bg");
  const wcagPreview = container.querySelector("#tb-wcag-preview");
  const wcagBadges = container.querySelector("#tb-wcag-badges");

  const renderWcag = () => {
    try {
      const res = computeWcagContrast(wcagFg.value, wcagBg.value);
      wcagFgPick.value = res.fg;
      wcagBgPick.value = res.bg;
      wcagPreview.style.color = res.fg;
      wcagPreview.style.background = res.bg;
      const badge = (label, ok) =>
        `<span class="badge ${ok ? "badge-local" : "badge-server"}" style="font-size:12px;">${ok ? "✓" : "✕"} ${label}</span>`;
      wcagBadges.innerHTML =
        `<span class="badge badge-local mono" style="font-size:13px;">對比度 ${res.ratio}:1（${esc(res.grade)}）</span>` +
        badge("AA 內文 ≥4.5", res.aaNormal) +
        badge("AA 大字 ≥3.0", res.aaLarge) +
        badge("AAA 內文 ≥7.0", res.aaaNormal);
    } catch (err) {
      wcagBadges.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  wcagFgPick.addEventListener("input", () => {
    wcagFg.value = wcagFgPick.value;
    renderWcag();
  });
  wcagBgPick.addEventListener("input", () => {
    wcagBg.value = wcagBgPick.value;
    renderWcag();
  });
  wcagFg.addEventListener("input", renderWcag);
  wcagBg.addEventListener("input", renderWcag);
  container.querySelector("#tb-wcag-swap").addEventListener("click", () => {
    const tmp = wcagFg.value;
    wcagFg.value = wcagBg.value;
    wcagBg.value = tmp;
    renderWcag();
  });
  container.querySelector("#tb-wcag-fix").addEventListener("click", () => {
    try {
      const fixed = suggestAccessibleColor(wcagFg.value, wcagBg.value, 4.5);
      wcagFg.value = fixed.hex;
      renderWcag();
      showToast(fixed.changed ? `已將文字色微調為 ${fixed.hex}（對比度 ${fixed.ratio}:1）` : "目前配色已通過 WCAG AA 標準");
    } catch (err) {
      showToast(err.message || "色碼格式不正確", true);
    }
  });
  renderWcag();

  const gradType = container.querySelector("#tb-grad-type");
  const gradAngle = container.querySelector("#tb-grad-angle");
  const gradAngleVal = container.querySelector("#tb-grad-angle-val");
  const gradC1 = container.querySelector("#tb-grad-c1");
  const gradC2 = container.querySelector("#tb-grad-c2");
  const gradSwatch = container.querySelector("#tb-grad-swatch");
  const gradCssEl = container.querySelector("#tb-grad-css");
  let lastGradCss = "";

  const renderGrad = () => {
    gradAngleVal.textContent = `${gradAngle.value}°`;
    try {
      const g = buildCssGradient(gradType.value, Number(gradAngle.value), [gradC1.value, gradC2.value]);
      lastGradCss = g.css;
      gradSwatch.style.background = g.value;
      gradCssEl.textContent = g.css;
    } catch {
      lastGradCss = "";
    }
  };
  [gradType, gradAngle, gradC1, gradC2].forEach((el) => {
    el.addEventListener("input", renderGrad);
    el.addEventListener("change", renderGrad);
  });
  container.querySelector("#tb-grad-copy").addEventListener("click", async () => {
    if (!lastGradCss) return;
    const ok = await copyTextSafe(lastGradCss);
    showToast(ok ? "已複製 CSS 漸層樣式" : "無法寫入剪貼簿", !ok);
  });
  renderGrad();

  // === 工具 43：離線手寫透明簽名板・傳統電子紅章工坊（0% VPS） ===
  const sigCanvas = container.querySelector("#tb-sig-canvas");
  const sigCtx = sigCanvas.getContext("2d");
  const sigColor = container.querySelector("#tb-sig-color");
  const sigWidth = container.querySelector("#tb-sig-width");
  let sigDrawing = false;
  let sigHasInk = false;

  const sigPos = (ev) => {
    const r = sigCanvas.getBoundingClientRect();
    return {
      x: ((ev.clientX - r.left) / Math.max(1, r.width)) * sigCanvas.width,
      y: ((ev.clientY - r.top) / Math.max(1, r.height)) * sigCanvas.height,
    };
  };
  sigCanvas.addEventListener("pointerdown", (ev) => {
    sigDrawing = true;
    sigHasInk = true;
    sigCanvas.setPointerCapture?.(ev.pointerId);
    const p = sigPos(ev);
    sigCtx.beginPath();
    sigCtx.moveTo(p.x, p.y);
    sigCtx.strokeStyle = sigColor.value || "#0f172a";
    sigCtx.lineWidth = Number(sigWidth.value) || 4;
    sigCtx.lineCap = "round";
    sigCtx.lineJoin = "round";
  });
  sigCanvas.addEventListener("pointermove", (ev) => {
    if (!sigDrawing) return;
    const p = sigPos(ev);
    sigCtx.lineTo(p.x, p.y);
    sigCtx.stroke();
  });
  const endSigDraw = () => {
    sigDrawing = false;
  };
  sigCanvas.addEventListener("pointerup", endSigDraw);
  sigCanvas.addEventListener("pointercancel", endSigDraw);

  container.querySelector("#tb-sig-clear").addEventListener("click", () => {
    sigCtx.clearRect(0, 0, sigCanvas.width, sigCanvas.height);
    sigHasInk = false;
  });

  container.querySelector("#tb-sig-dl").addEventListener("click", async () => {
    if (!sigHasInk) {
      showToast("請先在畫布上簽寫筆跡", true);
      return;
    }
    const { width, height } = sigCanvas;
    const data = sigCtx.getImageData(0, 0, width, height).data;
    let minX = width, minY = height, maxX = 0, maxY = 0;
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (data[(y * width + x) * 4 + 3] > 8) {
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x > maxX) maxX = x;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX <= minX || maxY <= minY) {
      showToast("未偵測到有效簽名筆跡", true);
      return;
    }
    const pad = 16;
    const tw = Math.min(width, maxX - minX + 1 + pad * 2);
    const th = Math.min(height, maxY - minY + 1 + pad * 2);
    const out = document.createElement("canvas");
    out.width = tw;
    out.height = th;
    try {
      const octx = out.getContext("2d");
      octx.drawImage(sigCanvas, minX, minY, maxX - minX + 1, maxY - minY + 1, pad, pad, maxX - minX + 1, maxY - minY + 1);
      const blob = await new Promise((resolve) => out.toBlob(resolve, "image/png"));
      if (blob) {
        downloadBlob(blob, "litebox_signature.png");
        recordLocalSavings(blob.size);
        onSavingsUpdate?.();
        showToast(`已下載透明底簽名檔 (${tw}×${th} PNG)`);
      }
    } finally {
      releaseCanvas(out);
    }
  });

  const sealStyle = container.querySelector("#tb-seal-style");
  const sealText = container.querySelector("#tb-seal-text");
  const sealDate = container.querySelector("#tb-seal-date");
  const sealCanvas = container.querySelector("#tb-seal-canvas");
  const sealStatus = container.querySelector("#tb-seal-status");

  const renderSeal = () => {
    try {
      const layout = computeSealLayout(sealText.value, sealStyle.value, sealDate.value);
      sealCanvas.width = layout.width;
      sealCanvas.height = layout.height;
      const ctx = sealCanvas.getContext("2d");
      ctx.clearRect(0, 0, layout.width, layout.height);
      const red = "#c81e1e";
      ctx.strokeStyle = red;
      ctx.fillStyle = red;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const serifFont = '"Songti TC", "PMingLiU", "Noto Serif TC", "PingFang TC", serif';

      if (layout.style === "square") {
        ctx.lineWidth = 14;
        ctx.strokeRect(22, 22, layout.width - 44, layout.height - 44);
        ctx.lineWidth = 3;
        ctx.strokeRect(36, 36, layout.width - 72, layout.height - 72);
        for (const cell of layout.cells) {
          ctx.font = `700 ${cell.fontSize}px ${serifFont}`;
          ctx.fillText(cell.ch, cell.cx, cell.cy + 4);
        }
      } else if (layout.style === "round") {
        const cx = layout.width / 2;
        const cy = layout.height / 2;
        ctx.lineWidth = 10;
        ctx.beginPath();
        ctx.arc(cx, cy, layout.radius, 0, Math.PI * 2);
        ctx.stroke();
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.arc(cx, cy, layout.radius - 13, 0, Math.PI * 2);
        ctx.stroke();
        const chars = Array.from(layout.text);
        if (chars.length <= 4) {
          ctx.font = `700 54px ${serifFont}`;
          ctx.fillText(layout.text, cx, layout.dateText ? cy - 26 : cy);
        } else {
          const arcSpan = Math.min(Math.PI * 1.35, chars.length * 0.34);
          const startAng = -Math.PI / 2 - arcSpan / 2;
          const step = chars.length > 1 ? arcSpan / (chars.length - 1) : 0;
          ctx.font = `700 34px ${serifFont}`;
          chars.forEach((ch, i) => {
            const ang = startAng + i * step;
            ctx.save();
            ctx.translate(cx + Math.cos(ang) * (layout.radius - 42), cy + Math.sin(ang) * (layout.radius - 42));
            ctx.rotate(ang + Math.PI / 2);
            ctx.fillText(ch, 0, 0);
            ctx.restore();
          });
          ctx.font = `700 44px ${serifFont}`;
          ctx.fillText("★", cx, cy - 8);
        }
        if (layout.dateText) {
          ctx.font = '700 26px "SF Mono", Menlo, monospace';
          ctx.fillText(layout.dateText, cx, cy + 56);
        }
      } else {
        ctx.lineWidth = 10;
        ctx.strokeRect(14, 14, layout.width - 28, layout.height - 28);
        ctx.lineWidth = 2.5;
        ctx.strokeRect(26, 26, layout.width - 52, layout.height - 52);
        const fSize = layout.text.length > 6 ? 38 : 52;
        ctx.font = `700 ${fSize}px ${serifFont}`;
        ctx.fillText(layout.text, layout.width / 2, layout.dateText ? 76 : layout.height / 2);
        if (layout.dateText) {
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(42, 122);
          ctx.lineTo(layout.width - 42, 122);
          ctx.stroke();
          ctx.font = '700 28px "SF Mono", Menlo, monospace';
          ctx.fillText(layout.dateText, layout.width / 2, 156);
        }
      }
      sealStatus.textContent = `即時預覽「${layout.text}」透明底紅章（${layout.width}×${layout.height} PNG · 0% VPS）。`;
    } catch (err) {
      sealStatus.textContent = err.message || "請輸入印章文字";
    }
  };
  [sealStyle, sealText, sealDate].forEach((el) => {
    el.addEventListener("input", renderSeal);
    el.addEventListener("change", renderSeal);
  });
  renderSeal();

  container.querySelector("#tb-seal-dl").addEventListener("click", async () => {
    const blob = await new Promise((resolve) => sealCanvas.toBlob(resolve, "image/png"));
    if (!blob) return;
    downloadBlob(blob, `litebox_seal_${sealStyle.value}.png`);
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
    showToast("已下載透明底電子紅章 (.PNG)");
  });

  // === 工具 44：離線日期區間・工作天・全球時區・工時加總計算器（0% VPS） ===
  const dcStart = container.querySelector("#tb-dc-start");
  const dcEnd = container.querySelector("#tb-dc-end");
  const dcBdays = container.querySelector("#tb-dc-bdays");
  const dcSummary = container.querySelector("#tb-dc-summary");
  const dcDurIn = container.querySelector("#tb-dc-durations");
  const dcDurOut = container.querySelector("#tb-dc-dur-out");
  const dcClocks = container.querySelector("#tb-dc-clocks");

  const todayIsoLocal = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };
  const setDefaultDates = () => {
    const today = todayIsoLocal();
    dcStart.value = today;
    const next30 = new Date(Date.now() + 30 * 86400000);
    dcEnd.value = `${next30.getFullYear()}-${String(next30.getMonth() + 1).padStart(2, "0")}-${String(next30.getDate()).padStart(2, "0")}`;
  };

  const renderDateCalc = () => {
    try {
      const diff = diffCalendarDates(dcStart.value, dcEnd.value);
      const bAdd = addBusinessDays(dcStart.value, Number(dcBdays.value || 0));
      const dirLabel = diff.direction >= 0 ? "往後" : "往前";
      dcSummary.innerHTML =
        `<div><strong>自然日差（${esc(diff.start)} ${esc(diff.startWeekday)} → ${esc(diff.end)} ${esc(diff.endWeekday)}）：</strong>` +
        `<span class="mono">${dirLabel} ${diff.totalDays} 天</span>（${diff.years} 年 ${diff.months} 月 ${diff.days} 日 · ${diff.weeks} 週又 ${diff.remDays} 天）</div>` +
        `<div><strong>工作日拆解（週一～週五）：</strong><span class="mono">${diff.businessDays} 個工作天</span> ＋ <span class="mono">${diff.weekendDays} 天週末</span></div>` +
        `<div><strong>工作天推算（起日 ${bAdd.businessDelta >= 0 ? "+" : ""}${bAdd.businessDelta} 個工作天）：</strong>` +
        `<span class="mono" style="font-weight:700;">${esc(bAdd.date)}（${esc(bAdd.weekday)}）</span>（跨 ${Math.abs(bAdd.calendarDelta)} 個日曆天）</div>`;
    } catch (err) {
      dcSummary.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };

  const renderDurSum = () => {
    const s = sumDurationLines(dcDurIn.value);
    dcDurOut.textContent = `合計 ${s.count} 筆：${s.hms}（共 ${s.decimalHours} 小時 / ${s.totalMinutes} 分鐘）${s.skipped.length ? ` · 略過 ${s.skipped.length} 筆無法解析` : ""}`;
  };

  let lastClocksText = "";
  const renderClocks = () => {
    const rows = formatWorldClocks(Date.now());
    lastClocksText = rows.map((r) => `${r.label}: ${r.time}`).join("\n");
    dcClocks.innerHTML = rows
      .map((r) => `<div style="display:flex; justify-content:space-between; gap:8px;"><span>${esc(r.label)}</span><strong>${esc(r.time)}</strong></div>`)
      .join("");
  };

  setDefaultDates();
  renderDateCalc();
  renderDurSum();
  renderClocks();

  [dcStart, dcEnd, dcBdays].forEach((el) => {
    el.addEventListener("input", renderDateCalc);
    el.addEventListener("change", renderDateCalc);
  });
  dcDurIn.addEventListener("input", renderDurSum);
  container.querySelector("#tb-dc-today").addEventListener("click", () => {
    setDefaultDates();
    renderDateCalc();
    renderClocks();
  });
  container.querySelector("#tb-dc-copy-tz").addEventListener("click", async () => {
    renderClocks();
    const ok = await copyTextSafe(lastClocksText);
    showToast(ok ? "已複製全球時區對照表" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 45：離線電子名片 vCard (.VCF) 與行事曆邀請 (.ICS) 產生器（0% VPS） ===
  const getVcardText = () =>
    buildVcard3Text({
      fullName: container.querySelector("#tb-vcf-name").value,
      org: container.querySelector("#tb-vcf-org").value,
      title: container.querySelector("#tb-vcf-title").value,
      phone: container.querySelector("#tb-vcf-phone").value,
      email: container.querySelector("#tb-vcf-email").value,
      url: container.querySelector("#tb-vcf-url").value,
    });

  container.querySelector("#tb-vcf-dl").addEventListener("click", () => {
    try {
      const txt = getVcardText();
      const blob = new Blob([txt], { type: "text/vcard;charset=utf-8" });
      downloadBlob(blob, "contact_litebox.vcf");
      recordLocalSavings(blob.size);
      onSavingsUpdate?.();
      showToast("已於本地下載電子名片 (.VCF)");
    } catch (err) {
      showToast(err.message || "名片欄位不完整", true);
    }
  });
  container.querySelector("#tb-vcf-copy").addEventListener("click", async () => {
    try {
      const ok = await copyTextSafe(getVcardText());
      showToast(ok ? "已複製 vCard 原始碼（可貼入 QR Code 產生掃描名片）" : "無法寫入剪貼簿", !ok);
    } catch (err) {
      showToast(err.message || "名片欄位不完整", true);
    }
  });

  const icsStart = container.querySelector("#tb-ics-start");
  const icsEnd = container.querySelector("#tb-ics-end");
  const pad2 = (n) => String(n).padStart(2, "0");
  const fmtDtLocal = (d) =>
    `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const nowD = new Date();
  nowD.setMinutes(0, 0, 0);
  const startD = new Date(nowD.getTime() + 3600000);
  const endD = new Date(startD.getTime() + 3600000);
  icsStart.value = fmtDtLocal(startD);
  icsEnd.value = fmtDtLocal(endD);

  const getIcsText = () =>
    buildIcsEventText({
      summary: container.querySelector("#tb-ics-title").value,
      startLocal: icsStart.value,
      endLocal: icsEnd.value,
      location: container.querySelector("#tb-ics-loc").value,
      description: container.querySelector("#tb-ics-desc").value,
    });

  container.querySelector("#tb-ics-dl").addEventListener("click", () => {
    try {
      const txt = getIcsText();
      const blob = new Blob([txt], { type: "text/calendar;charset=utf-8" });
      downloadBlob(blob, "event_litebox.ics");
      recordLocalSavings(blob.size);
      onSavingsUpdate?.();
      showToast("已於本地下載行事曆邀請 (.ICS)");
    } catch (err) {
      showToast(err.message || "活動時間欄位不正確", true);
    }
  });
  container.querySelector("#tb-ics-copy").addEventListener("click", async () => {
    try {
      const ok = await copyTextSafe(getIcsText());
      showToast(ok ? "已複製 ICS 行事曆原始碼" : "無法寫入剪貼簿", !ok);
    } catch (err) {
      showToast(err.message || "活動時間欄位不正確", true);
    }
  });

  // === 工具 46：IPv4 CIDR 子網路・Linux chmod 權限・BigInt 大數進制計算器（0% VPS） ===
  const cidrIn = container.querySelector("#tb-cidr-in");
  const cidrOut = container.querySelector("#tb-cidr-out");
  let lastCidrSummary = "";
  const renderCidr = () => {
    try {
      const c = calculateIpv4Cidr(cidrIn.value);
      lastCidrSummary =
        `CIDR: ${c.cidr} (${c.scope})\n網路位址: ${c.network} | 廣播位址: ${c.broadcast}\n` +
        `子網路遮罩: ${c.mask} | Wildcard: ${c.wildcard}\n可用主機範圍: ${c.firstHost} ～ ${c.lastHost}（共 ${c.usableHosts.toLocaleString()} 台）`;
      cidrOut.innerHTML =
        `<div><strong>網段：</strong>${esc(c.cidr)} · <span class="badge badge-local">${esc(c.scope)}</span></div>` +
        `<div>網路：${esc(c.network)} · 廣播：${esc(c.broadcast)} · 遮罩：${esc(c.mask)} · Wildcard：${esc(c.wildcard)}</div>` +
        `<div>可用範圍：<strong>${esc(c.firstHost)} ～ ${esc(c.lastHost)}</strong>（可用主機 ${c.usableHosts.toLocaleString()} / 總位址 ${c.totalAddresses.toLocaleString()}）</div>`;
    } catch (err) {
      lastCidrSummary = "";
      cidrOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  cidrIn.addEventListener("input", renderCidr);
  container.querySelector("#tb-cidr-copy").addEventListener("click", async () => {
    if (!lastCidrSummary) return;
    const ok = await copyTextSafe(lastCidrSummary);
    showToast(ok ? "已複製 CIDR 子網路摘要" : "無法寫入剪貼簿", !ok);
  });
  renderCidr();

  const chmodIn = container.querySelector("#tb-chmod-oct");
  const chmodOut = container.querySelector("#tb-chmod-out");
  let lastChmodCmd = "";
  const renderChmod = () => {
    try {
      const m = computeChmodFromOctal(chmodIn.value);
      lastChmodCmd = m.command;
      chmodOut.textContent = `八進位 ${m.padded} · 符號權限 -${m.symbolic} · 指令：${m.command} <檔案>`;
    } catch (err) {
      lastChmodCmd = "";
      chmodOut.textContent = err.message || "請輸入 3 碼 0–7 權限值";
    }
  };
  chmodIn.addEventListener("input", renderChmod);
  container.querySelectorAll("[data-chmod-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      chmodIn.value = btn.dataset.chmodPreset;
      renderChmod();
    });
  });
  container.querySelector("#tb-chmod-copy").addEventListener("click", async () => {
    if (!lastChmodCmd) return;
    const ok = await copyTextSafe(lastChmodCmd);
    showToast(ok ? `已複製 ${lastChmodCmd}` : "無法寫入剪貼簿", !ok);
  });
  renderChmod();

  const baseFrom = container.querySelector("#tb-base-from");
  const baseIn = container.querySelector("#tb-base-in");
  const baseOut = container.querySelector("#tb-base-out");
  const renderBase = () => {
    try {
      const b = convertIntegerBases(baseIn.value, Number(baseFrom.value));
      baseOut.innerHTML =
        `<div>DEC (10): <strong>${esc(b.dec)}</strong>（${b.bitLength} bits）</div>` +
        `<div>HEX (16): <strong>0x${esc(b.hex)}</strong> · OCT (8): <strong>0o${esc(b.oct)}</strong></div>` +
        `<div style="word-break:break-all;">BIN (2): <strong>0b${esc(b.bin)}</strong></div>`;
    } catch (err) {
      baseOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  baseFrom.addEventListener("change", renderBase);
  baseIn.addEventListener("input", renderBase);
  renderBase();

  // === 工具 47：離線報價單／請款單純淨列印產生器（0% VPS） ===
  let invPrintUrl = null;
  const invDate = container.querySelector("#tb-inv-date");
  const invDue = container.querySelector("#tb-inv-due");
  const invNo = container.querySelector("#tb-inv-no");
  const todayIso = new Date().toISOString().slice(0, 10);
  const dueIso = new Date(Date.now() + 14 * 86400000).toISOString().slice(0, 10);
  invDate.value = todayIso;
  invDue.value = dueIso;
  invNo.value = `Q-${todayIso.replace(/-/g, "")}-01`;

  const collectInvoiceData = () => ({
    docTitle: container.querySelector("#tb-inv-type").value,
    docNo: invNo.value.trim(),
    issueDate: invDate.value,
    dueDate: invDue.value,
    currency: container.querySelector("#tb-inv-cur").value,
    sellerName: container.querySelector("#tb-inv-seller").value.trim(),
    sellerTaxId: container.querySelector("#tb-inv-seller-tax").value.trim(),
    sellerContact: container.querySelector("#tb-inv-seller-contact").value.trim(),
    buyerName: container.querySelector("#tb-inv-buyer").value.trim(),
    buyerTaxId: container.querySelector("#tb-inv-buyer-tax").value.trim(),
    buyerContact: container.querySelector("#tb-inv-buyer-contact").value.trim(),
    items: parseInvoiceItemLines(container.querySelector("#tb-inv-items").value),
    taxRate: Number(container.querySelector("#tb-inv-tax").value || 0),
    taxIncluded: container.querySelector("#tb-inv-tax-inc").checked,
    discount: Number(container.querySelector("#tb-inv-disc").value || 0),
    notes: container.querySelector("#tb-inv-notes").value,
  });

  const invSummaryEl = container.querySelector("#tb-inv-summary");
  const renderInvoiceSummary = () => {
    const data = collectInvoiceData();
    const cur = data.currency || "NT$";
    const dec = cur === "US$" ? 2 : 0;
    const t = computeInvoiceTotals(data.items, {
      taxRate: data.taxRate,
      taxIncluded: data.taxIncluded,
      discount: data.discount,
      decimals: dec,
    });
    const fmt = (v) => `${cur} ${Number(v).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;
    invSummaryEl.innerHTML =
      `<div>共 <strong>${t.items.length}</strong> 項明細 · 小計 ${esc(fmt(t.subtotal))}` +
      `${t.discount > 0 ? ` · 折扣 -${esc(fmt(t.discount))}` : ""}` +
      `${t.taxRate > 0 ? ` · ${t.taxIncluded ? "內含" : "營業"}稅(${t.taxRate}%) ${esc(fmt(t.taxAmount))}` : ""}</div>` +
      `<div style="font-size:14px; color:var(--ink-primary);"><strong>合計總金額：${esc(fmt(t.grandTotal))}</strong></div>`;
  };
  [
    "#tb-inv-type",
    "#tb-inv-no",
    "#tb-inv-date",
    "#tb-inv-due",
    "#tb-inv-cur",
    "#tb-inv-items",
    "#tb-inv-tax",
    "#tb-inv-tax-inc",
    "#tb-inv-disc",
  ].forEach((sel) => {
    const el = container.querySelector(sel);
    el.addEventListener("input", renderInvoiceSummary);
    el.addEventListener("change", renderInvoiceSummary);
  });
  renderInvoiceSummary();

  container.querySelector("#tb-inv-dl").addEventListener("click", () => {
    const data = collectInvoiceData();
    const { html } = buildInvoiceHtml(data);
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const safeNo = (data.docNo || "litebox").replace(/[^a-zA-Z0-9_-]+/g, "_");
    downloadBlob(blob, `單據_${safeNo}.html`);
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
    showToast("已於本地產生並下載純淨 A4 單據 (.HTML)");
  });

  container.querySelector("#tb-inv-print").addEventListener("click", () => {
    const data = collectInvoiceData();
    const { html } = buildInvoiceHtml(data);
    if (invPrintUrl) {
      try { URL.revokeObjectURL(invPrintUrl); } catch {}
    }
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    invPrintUrl = URL.createObjectURL(blob);
    const iframe = document.createElement("iframe");
    iframe.style.position = "fixed";
    iframe.style.width = "0";
    iframe.style.height = "0";
    iframe.style.border = "0";
    iframe.style.opacity = "0";
    iframe.src = invPrintUrl;
    iframe.addEventListener("load", () => {
      try {
        iframe.contentWindow?.focus();
        iframe.contentWindow?.print();
      } catch {
        showToast("瀏覽器限制自動列印，已改為下載 HTML 後可開啟列印", true);
        downloadBlob(blob, "單據_litebox.html");
      }
      setTimeout(() => iframe.remove(), 60000);
    });
    document.body.appendChild(iframe);
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
  });

  container.querySelector("#tb-inv-copy").addEventListener("click", async () => {
    const txt = buildInvoicePlainText(collectInvoiceData());
    const ok = await copyTextSafe(txt);
    showToast(ok ? "已複製報價／請款單純文字明細" : "無法寫入剪貼簿", !ok);
  });

  // === 工具 48：專案目錄樹 ASCII 產生器＋檔案批次改名打包 ZIP（0% VPS） ===
  let trSelectedFiles = [];
  const trPathsEl = container.querySelector("#tb-tr-paths");
  const trRootEl = container.querySelector("#tb-tr-root");
  const trNoiseEl = container.querySelector("#tb-tr-noise");
  const trTreeOut = container.querySelector("#tb-tr-tree-out");
  const trStatsEl = container.querySelector("#tb-tr-tree-stats");
  const rnPreviewEl = container.querySelector("#tb-rn-preview");
  const rnZipBtn = container.querySelector("#tb-rn-zip");
  let lastTreeRes = null;
  let lastRenamePlan = [];

  const renderTreeAndRename = () => {
    const rawLines = trPathsEl.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    lastTreeRes = buildAsciiDirectoryTree(rawLines, {
      rootName: trRootEl.value.trim() || ".",
      ignoreNoise: trNoiseEl.checked,
    });
    trTreeOut.value = lastTreeRes.tree;
    trStatsEl.textContent = `（${lastTreeRes.dirCount} 目錄 · ${lastTreeRes.fileCount} 檔案${lastTreeRes.skippedNoise ? ` · 已略過 ${lastTreeRes.skippedNoise} 噪音項` : ""}）`;

    const names = trSelectedFiles.length ? trSelectedFiles.map((f) => f.name) : rawLines;
    try {
      const res = computeBatchRenamePlan(names, {
        prefix: container.querySelector("#tb-rn-prefix").value,
        suffix: container.querySelector("#tb-rn-suffix").value,
        find: container.querySelector("#tb-rn-find").value,
        replace: container.querySelector("#tb-rn-rep").value,
        useRegex: container.querySelector("#tb-rn-regex").checked,
        caseMode: container.querySelector("#tb-rn-case").value,
        numbering: container.querySelector("#tb-rn-num").checked,
        newExt: container.querySelector("#tb-rn-ext").value,
      });
      lastRenamePlan = res.plan;
      rnZipBtn.disabled = trSelectedFiles.length === 0 || res.plan.length === 0;
      if (!res.plan.length) {
        rnPreviewEl.textContent = "尚無檔名可預覽。";
      } else {
        const head = `<div style="margin-bottom:4px; color:var(--ink-muted);">共 ${res.plan.length} 筆 · 異動 ${res.changedCount} 筆${res.collisionCount ? ` · 自動去重 ${res.collisionCount} 筆` : ""}${trSelectedFiles.length ? "（已載入本機檔案，可直接打包改名 ZIP）" : "（純文字預覽模式；選取上方多檔即可一鍵下載改名 ZIP）"}</div>`;
        const rows = res.plan
          .slice(0, 80)
          .map(
            (r) =>
              `<div>${esc(r.original)} → <strong>${esc(r.renamed)}</strong>${r.deduped ? ' <span class="badge badge-local">自動去重</span>' : ""}</div>`
          )
          .join("");
        const more = res.plan.length > 80 ? `<div style="color:var(--ink-muted);">…其餘 ${res.plan.length - 80} 筆已略過顯示</div>` : "";
        rnPreviewEl.innerHTML = head + rows + more;
      }
    } catch (err) {
      lastRenamePlan = [];
      rnZipBtn.disabled = true;
      rnPreviewEl.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };

  const loadPickedFilesForTree = (fileList) => {
    const arr = Array.from(fileList || []);
    if (!arr.length) return;
    trSelectedFiles = arr;
    const rels = arr.map((f) => f.webkitRelativePath || f.name);
    if (arr[0]?.webkitRelativePath && arr[0].webkitRelativePath.includes("/")) {
      trRootEl.value = `${arr[0].webkitRelativePath.split("/")[0]}/`;
      trPathsEl.value = rels.map((p) => p.replace(/^[^/]+\//, "")).join("\n");
    } else {
      trPathsEl.value = rels.join("\n");
    }
    renderTreeAndRename();
    showToast(`已載入 ${arr.length} 個本機檔案（純本地處理，絕不上傳）`);
  };
  container.querySelector("#tb-tr-dir").addEventListener("change", (e) => {
    loadPickedFilesForTree(e.target.files);
    e.target.value = "";
  });
  container.querySelector("#tb-tr-files").addEventListener("change", (e) => {
    loadPickedFilesForTree(e.target.files);
    e.target.value = "";
  });
  [
    "#tb-tr-paths",
    "#tb-tr-root",
    "#tb-tr-noise",
    "#tb-rn-prefix",
    "#tb-rn-suffix",
    "#tb-rn-find",
    "#tb-rn-rep",
    "#tb-rn-regex",
    "#tb-rn-case",
    "#tb-rn-num",
    "#tb-rn-ext",
  ].forEach((sel) => {
    const el = container.querySelector(sel);
    el.addEventListener("input", () => {
      if (sel === "#tb-tr-paths") trSelectedFiles = [];
      renderTreeAndRename();
    });
    el.addEventListener("change", renderTreeAndRename);
  });
  container.querySelector("#tb-tr-copy-tree").addEventListener("click", async () => {
    if (!lastTreeRes) return;
    const ok = await copyTextSafe(lastTreeRes.tree);
    showToast(ok ? "已複製 ASCII 目錄樹" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-tr-copy-md").addEventListener("click", async () => {
    if (!lastTreeRes) return;
    const ok = await copyTextSafe(lastTreeRes.markdown);
    showToast(ok ? "已複製 Markdown 目錄樹程式碼區塊" : "無法寫入剪貼簿", !ok);
  });
  rnZipBtn.addEventListener("click", async () => {
    if (!trSelectedFiles.length || lastRenamePlan.length !== trSelectedFiles.length) return;
    rnZipBtn.disabled = true;
    try {
      const entries = [];
      let totalBytes = 0;
      for (let i = 0; i < trSelectedFiles.length; i++) {
        const f = trSelectedFiles[i];
        const buf = new Uint8Array(await f.arrayBuffer());
        totalBytes += buf.byteLength;
        entries.push({ name: lastRenamePlan[i].renamed, bytes: buf });
      }
      const zipBlob = await buildZipStoredBlob(entries);
      downloadBlob(zipBlob, `LiteBox_批次改名_${entries.length}檔.zip`);
      recordLocalSavings(totalBytes);
      onSavingsUpdate?.();
      showToast(`已於本地完成 ${entries.length} 個檔案改名並打包下載 ZIP`);
    } catch (err) {
      showToast(err.message || "批次改名打包失敗", true);
    } finally {
      rnZipBtn.disabled = trSelectedFiles.length === 0;
    }
  });
  renderTreeAndRename();

  // === 工具 49：支票合約繁中／英文大寫金額＋羅馬數字雙向換算（0% VPS） ===
  const monIn = container.querySelector("#tb-mon-in");
  const monCur = container.querySelector("#tb-mon-en-cur");
  const monZhOut = container.querySelector("#tb-mon-zh-out");
  const monEnOut = container.querySelector("#tb-mon-en-out");
  let lastZhMoney = "";
  let lastEnMoney = "";
  const renderMoney = () => {
    try {
      lastZhMoney = numberToZhFinancial(monIn.value);
      lastEnMoney = numberToEnFinancial(monIn.value, monCur.value);
      monZhOut.textContent = lastZhMoney;
      monEnOut.textContent = lastEnMoney;
    } catch (err) {
      lastZhMoney = "";
      lastEnMoney = "";
      monZhOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
      monEnOut.textContent = "";
    }
  };
  monIn.addEventListener("input", renderMoney);
  monCur.addEventListener("change", renderMoney);
  container.querySelector("#tb-mon-copy-zh").addEventListener("click", async () => {
    if (!lastZhMoney) return;
    const ok = await copyTextSafe(lastZhMoney);
    showToast(ok ? "已複製繁中金融大寫金額" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-mon-copy-en").addEventListener("click", async () => {
    if (!lastEnMoney) return;
    const ok = await copyTextSafe(lastEnMoney);
    showToast(ok ? "已複製英文合約大寫金額" : "無法寫入剪貼簿", !ok);
  });
  renderMoney();

  const romNum = container.querySelector("#tb-rom-num");
  const romStr = container.querySelector("#tb-rom-str");
  const romStatus = container.querySelector("#tb-rom-status");
  romNum.addEventListener("input", () => {
    try {
      romStr.value = arabicToRoman(romNum.value);
      romStatus.textContent = "已轉換為標準羅馬數字";
    } catch (err) {
      romStatus.textContent = err.message || "無效整數";
    }
  });
  romStr.addEventListener("input", () => {
    try {
      romNum.value = String(romanToArabic(romStr.value));
      romStatus.textContent = "已轉換為阿拉伯數字";
    } catch (err) {
      romStatus.textContent = err.message || "無效羅馬數字";
    }
  });

  // === 工具 50：離線資料統計分析＋直方圖 PNG 匯出（0% VPS） ===
  const stInput = container.querySelector("#tb-st-input");
  const stBins = container.querySelector("#tb-st-bins");
  const stMetrics = container.querySelector("#tb-st-metrics");
  const stCanvas = container.querySelector("#tb-st-canvas");
  let lastStatsSummary = "";
  const fmtStat = (v) => (Number.isInteger(v) ? String(v) : Number(v).toFixed(4).replace(/\.?0+$/, ""));

  const drawHistogram = (stats) => {
    const ctx = stCanvas.getContext("2d");
    const W = stCanvas.width;
    const H = stCanvas.height;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, W, H);

    const padL = 48;
    const padR = 20;
    const padT = 26;
    const padB = 46;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxCnt = Math.max(1, ...stats.bins.map((b) => b.count));

    // 水平參考網格
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.font = "11px monospace";
    ctx.fillStyle = "#475569";
    for (let g = 0; g <= 4; g++) {
      const y = padT + plotH - (plotH * g) / 4;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      const val = Math.round((maxCnt * g) / 4);
      ctx.textAlign = "right";
      ctx.fillText(String(val), padL - 6, y + 4);
    }

    // 柱狀體
    const gap = 4;
    const barW = Math.max(8, (plotW - gap * (stats.bins.length - 1)) / stats.bins.length);
    stats.bins.forEach((b, i) => {
      const x = padL + i * (barW + gap);
      const bh = (b.count / maxCnt) * plotH;
      const y = padT + plotH - bh;
      ctx.fillStyle = "#2563eb";
      ctx.fillRect(x, y, barW, bh);
      if (b.count > 0) {
        ctx.fillStyle = "#0f172a";
        ctx.textAlign = "center";
        ctx.fillText(String(b.count), x + barW / 2, Math.max(14, y - 5));
      }
      ctx.fillStyle = "#475569";
      ctx.textAlign = "center";
      if (stats.bins.length <= 10 || i % 2 === 0 || i === stats.bins.length - 1) {
        ctx.fillText(fmtStat(b.start), x + barW / 2, H - 16);
      }
    });

    // 標題註記
    ctx.fillStyle = "#0f172a";
    ctx.textAlign = "left";
    ctx.font = "bold 12px sans-serif";
    ctx.fillText(
      `頻率分布直方圖 (N=${stats.count}, Mean=${fmtStat(stats.mean)}, Median=${fmtStat(stats.median)}, P95=${fmtStat(stats.p95)})`,
      padL,
      16
    );
  };

  const renderStats = () => {
    try {
      const { values, skipped } = parseNumericSeries(stInput.value);
      const s = computeDescriptiveStats(values, Number(stBins.value || 0));
      const modeStr = s.modes.length ? `${s.modes.map(fmtStat).join(", ")}（各 ${s.modeFreq} 次）` : "無重複眾數";
      const outStr = s.outliers.length ? s.outliers.map(fmtStat).join(", ") : "無（1.5×IQR 內）";
      lastStatsSummary =
        `樣本數 N=${s.count} | 總和=${fmtStat(s.sum)} | 平均 Mean=${fmtStat(s.mean)} | 中位數 Median=${fmtStat(s.median)}\n` +
        `樣本標準差 s=${fmtStat(s.stdSample)} | 母體標準差 σ=${fmtStat(s.stdPop)} | 最小=${fmtStat(s.min)} | 最大=${fmtStat(s.max)}\n` +
        `Q1=${fmtStat(s.q1)} | Q3=${fmtStat(s.q3)} | IQR=${fmtStat(s.iqr)} | P90=${fmtStat(s.p90)} | P95=${fmtStat(s.p95)} | P99=${fmtStat(s.p99)}\n` +
        `眾數=${modeStr} | 離群值=${outStr}`;
      stMetrics.innerHTML =
        `<div><strong>N = ${s.count}</strong>${skipped ? `（已略過 ${skipped} 筆非數值）` : ""} · 總和 <strong>${fmtStat(s.sum)}</strong> · 平均 <strong>${fmtStat(s.mean)}</strong> · 中位數 <strong>${fmtStat(s.median)}</strong></div>` +
        `<div>最小 ${fmtStat(s.min)} · 最大 ${fmtStat(s.max)} · 全距 ${fmtStat(s.range)} · 樣本標準差 s=${fmtStat(s.stdSample)} · 母體 σ=${fmtStat(s.stdPop)}</div>` +
        `<div>Q1=${fmtStat(s.q1)} · Q3=${fmtStat(s.q3)} · IQR=${fmtStat(s.iqr)} · <strong>P90=${fmtStat(s.p90)} · P95=${fmtStat(s.p95)} · P99=${fmtStat(s.p99)}</strong></div>` +
        `<div>眾數：${esc(modeStr)} · 離群值（1.5×IQR）：${esc(outStr)}</div>`;
      drawHistogram(s);
    } catch (err) {
      lastStatsSummary = "";
      stMetrics.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  stInput.addEventListener("input", renderStats);
  stBins.addEventListener("input", renderStats);
  container.querySelector("#tb-st-copy").addEventListener("click", async () => {
    if (!lastStatsSummary) return;
    const ok = await copyTextSafe(lastStatsSummary);
    showToast(ok ? "已複製統計分析摘要" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-st-dl-png").addEventListener("click", () => {
    stCanvas.toBlob((blob) => {
      if (!blob) return;
      downloadBlob(blob, "LiteBox_統計直方圖.png");
      recordLocalSavings(blob.size);
      onSavingsUpdate?.();
      showToast("已於本地下載高清統計直方圖 (.PNG)");
    }, "image/png");
  });
  renderStats();

  // === 工具 51：離線萬用單位換算器（含臺灣坪與臺斤，0% VPS） ===
  const ucGroup = container.querySelector("#tb-uconv-group");
  const ucVal = container.querySelector("#tb-uconv-val");
  const ucUnit = container.querySelector("#tb-uconv-unit");
  const ucGrid = container.querySelector("#tb-uconv-grid");
  let lastUcSummary = "";

  const populateUnitOptions = () => {
    const grp = UNIT_GROUPS[ucGroup.value] || UNIT_GROUPS.area;
    ucUnit.innerHTML = grp.units
      .map((u, i) => `<option value="${esc(u.id)}"${i === 1 ? " selected" : ""}>${esc(u.name)}</option>`)
      .join("");
  };
  const renderUnitConv = () => {
    try {
      const rows = convertUnitAll(ucGroup.value, ucUnit.value, ucVal.value);
      lastUcSummary = rows.map((r) => `${r.name}: ${r.value}`).join("\n");
      ucGrid.innerHTML = rows
        .map(
          (r) =>
            `<div style="padding:9px 11px; border-radius:8px; border:1px solid var(--border-crisp); background:var(--bg-recessed);">` +
            `<div style="font-size:11px; color:var(--ink-muted);">${esc(r.name)}</div>` +
            `<div style="font-size:15px; font-weight:700; color:var(--ink-primary); margin-top:2px;">${esc(r.value)}</div></div>`
        )
        .join("");
    } catch (err) {
      lastUcSummary = "";
      ucGrid.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  populateUnitOptions();
  ucGroup.addEventListener("change", () => {
    populateUnitOptions();
    renderUnitConv();
  });
  ucVal.addEventListener("input", renderUnitConv);
  ucUnit.addEventListener("change", renderUnitConv);
  container.querySelector("#tb-uconv-copy").addEventListener("click", async () => {
    if (!lastUcSummary) return;
    const ok = await copyTextSafe(lastUcSummary);
    showToast(ok ? "已複製單位換算對照表" : "無法寫入剪貼簿", !ok);
  });
  renderUnitConv();

  // === 工具 52：離線 cURL 轉 JS fetch / Python httpx＋HTTP 狀態碼速查（0% VPS） ===
  const curlIn = container.querySelector("#tb-curl-in");
  const curlLang = container.querySelector("#tb-curl-lang");
  const curlOut = container.querySelector("#tb-curl-out");
  const curlMeta = container.querySelector("#tb-curl-meta");
  const renderCurlConv = () => {
    try {
      const parsed = parseCurlCommand(curlIn.value);
      curlOut.value = curlLang.value === "httpx" ? curlToPythonHttpxCode(parsed) : curlToFetchCode(parsed);
      const hCnt = Object.keys(parsed.headers).length;
      curlMeta.textContent = `${parsed.method} · ${hCnt} 個標頭${parsed.jsonBody !== null ? " · JSON Body" : parsed.body !== null ? " · Raw Body" : ""}`;
    } catch (err) {
      curlOut.value = `// ${err.message || "無法解析 cURL 指令"}`;
      curlMeta.textContent = "";
    }
  };
  curlIn.addEventListener("input", renderCurlConv);
  curlLang.addEventListener("change", renderCurlConv);
  container.querySelector("#tb-curl-copy").addEventListener("click", async () => {
    const ok = await copyTextSafe(curlOut.value);
    showToast(ok ? "已複製轉換後程式碼" : "無法寫入剪貼簿", !ok);
  });
  renderCurlConv();

  const httpQ = container.querySelector("#tb-http-q");
  const httpList = container.querySelector("#tb-http-list");
  const renderHttpRef = () => {
    const hits = searchHttpStatusRef(httpQ.value);
    httpList.innerHTML = hits.length
      ? hits.map((h) => `<div><strong>${esc(h.code)} ${esc(h.title)}</strong> — ${esc(h.desc)}</div>`).join("")
      : `<span style="color:var(--ink-muted);">查無相符的 HTTP 狀態碼。</span>`;
  };
  httpQ.addEventListener("input", renderHttpRef);
  renderHttpRef();

  // === 工具 53：離線房貸本息／本金攤還表＋定期定額複利試算（0% VPS） ===
  const loanOut = container.querySelector("#tb-loan-out");
  let lastLoanRes = null;
  const fmtTwInt = (n) => `NT$ ${Math.round(n).toLocaleString("en-US")}`;
  const renderLoan = () => {
    try {
      const wan = Number(container.querySelector("#tb-loan-wan").value || 0);
      const rate = Number(container.querySelector("#tb-loan-rate").value || 0);
      const yrs = Number(container.querySelector("#tb-loan-yrs").value || 0);
      const grace = Number(container.querySelector("#tb-loan-grace").value || 0);
      const method = container.querySelector("#tb-loan-method").value;
      const res = computeLoanSchedule({ principal: wan * 10000, annualRatePct: rate, years: yrs, graceYears: grace, method });
      const alt = computeLoanSchedule({
        principal: wan * 10000,
        annualRatePct: rate,
        years: yrs,
        graceYears: grace,
        method: method === "equal_payment" ? "equal_principal" : "equal_payment",
      });
      lastLoanRes = res;
      const diffInt = Math.abs(res.totalInterest - alt.totalInterest);
      const diffNote =
        res.totalInterest < alt.totalInterest
          ? `較另一攤還法省息 ${fmtTwInt(diffInt)}`
          : res.totalInterest > alt.totalInterest
          ? `若改「本金平均」可省息 ${fmtTwInt(diffInt)}`
          : "兩種方式利息相同";
      loanOut.innerHTML =
        `<div>${res.graceMonths > 0 ? `寬限期月繳（前 ${res.graceMonths} 期）：<strong>${fmtTwInt(res.graceMonthly)}</strong> · ` : ""}` +
        `還款首月：<strong>${fmtTwInt(res.firstRepayMonthly)}</strong>${res.method === "equal_principal" ? ` → 末月 ${fmtTwInt(res.lastRepayMonthly)}` : "（固定月付）"}</div>` +
        `<div>總支付利息：<strong>${fmtTwInt(res.totalInterest)}</strong> · 本息總還款：<strong>${fmtTwInt(res.totalPaid)}</strong>（${esc(diffNote)}）</div>`;
    } catch (err) {
      lastLoanRes = null;
      loanOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  ["#tb-loan-wan", "#tb-loan-rate", "#tb-loan-yrs", "#tb-loan-grace", "#tb-loan-method"].forEach((sel) => {
    const el = container.querySelector(sel);
    el.addEventListener("input", renderLoan);
    el.addEventListener("change", renderLoan);
  });
  container.querySelector("#tb-loan-csv").addEventListener("click", () => {
    if (!lastLoanRes) return;
    const csvTxt = buildLoanScheduleCsv(lastLoanRes);
    const blob = new Blob([csvTxt], { type: "text/csv;charset=utf-8" });
    downloadBlob(blob, `LiteBox_貸款攤還表_${lastLoanRes.totalMonths}期.csv`);
    recordLocalSavings(blob.size);
    onSavingsUpdate?.();
    showToast("已於本地下載完整攤還表 (.CSV，Excel 直開無亂碼)");
  });
  renderLoan();

  const cmpOut = container.querySelector("#tb-cmp-out");
  const renderCompound = () => {
    try {
      const c = computeCompoundGrowth({
        initial: Number(container.querySelector("#tb-cmp-init").value || 0),
        monthlyAdd: Number(container.querySelector("#tb-cmp-add").value || 0),
        annualRatePct: Number(container.querySelector("#tb-cmp-rate").value || 0),
        years: Number(container.querySelector("#tb-cmp-yrs").value || 0),
      });
      cmpOut.innerHTML =
        `<div>${c.years} 年後預估總資產：<strong style="font-size:14px; color:var(--ink-primary);">${fmtTwInt(c.finalAmount)}</strong></div>` +
        `<div>累計投入本金：${fmtTwInt(c.totalContributed)} · 複利淨收益：<strong>${fmtTwInt(c.totalGain)}</strong>（累計報酬率 ${c.roiPct}%）</div>`;
    } catch (err) {
      cmpOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  ["#tb-cmp-init", "#tb-cmp-add", "#tb-cmp-rate", "#tb-cmp-yrs"].forEach((sel) => {
    container.querySelector(sel).addEventListener("input", renderCompound);
  });
  renderCompound();

  // === 工具 54：離線圓形／圓角頭像與貼紙外環裁切器（0% VPS） ===
  let avBmp = null;
  const avCanvas = container.querySelector("#tb-av-canvas");
  const avBox = container.querySelector("#tb-av-box");
  const avDlPng = container.querySelector("#tb-av-dl-png");
  const avDlWebp = container.querySelector("#tb-av-dl-webp");

  const drawRoundedPath = (ctx, x, y, w, h, r) => {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  };

  const drawAvatarOnCanvas = (canvas, outSize) => {
    if (!avBmp) return;
    const style = container.querySelector("#tb-av-ring-style").value;
    const ringRaw = style === "none" ? 0 : Number(container.querySelector("#tb-av-ring").value || 0);
    const scaledRing = Math.round((ringRaw * outSize) / 512);
    const m = computeAvatarCropMetrics(avBmp.width, avBmp.height, {
      size: outSize,
      zoom: Number(container.querySelector("#tb-av-zoom").value || 100) / 100,
      offsetXPct: Number(container.querySelector("#tb-av-ox").value || 50),
      offsetYPct: Number(container.querySelector("#tb-av-oy").value || 40),
      radiusPct: Number(container.querySelector("#tb-av-rad").value || 50),
      ringWidth: scaledRing,
    });
    canvas.width = m.outSize;
    canvas.height = m.outSize;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, m.outSize, m.outSize);

    // 外環填色（若啟用）
    if (m.ringWidth > 0) {
      ctx.save();
      drawRoundedPath(ctx, 0, 0, m.outSize, m.outSize, m.cornerRadiusPx);
      if (style === "white") {
        ctx.fillStyle = "#ffffff";
      } else if (style === "cobalt") {
        ctx.fillStyle = "#1d4ed8";
      } else {
        const g = ctx.createLinearGradient(0, m.outSize, m.outSize, 0);
        g.addColorStop(0, "#f59e0b");
        g.addColorStop(0.5, "#ec4899");
        g.addColorStop(1, "#7c3aed");
        ctx.fillStyle = g;
      }
      ctx.fill();
      ctx.restore();
    }

    // 內層圓角裁切貼圖
    const pad = m.ringWidth;
    const innerR = Math.max(0, m.cornerRadiusPx - pad * 0.75);
    ctx.save();
    drawRoundedPath(ctx, pad, pad, m.innerSize, m.innerSize, innerR);
    ctx.clip();
    ctx.drawImage(avBmp, m.sx, m.sy, m.sw, m.sh, pad, pad, m.innerSize, m.innerSize);
    ctx.restore();
  };

  const renderAvatarPreview = () => {
    container.querySelector("#tb-av-rad-val").textContent = `${container.querySelector("#tb-av-rad").value}%`;
    container.querySelector("#tb-av-ring-val").textContent = `${container.querySelector("#tb-av-ring").value}px`;
    container.querySelector("#tb-av-zoom-val").textContent = `${container.querySelector("#tb-av-zoom").value}%`;
    if (!avBmp) return;
    drawAvatarOnCanvas(avCanvas, 320);
  };

  container.querySelector("#tb-av-file").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      try { avBmp?.close?.(); } catch {}
      avBmp = await decodeImageBitmapSafe(f);
      avBox.classList.remove("hidden");
      avDlPng.disabled = false;
      avDlWebp.disabled = false;
      renderAvatarPreview();
    } catch (err) {
      showToast(err.message || "無法讀取圖片", true);
    }
  });
  ["#tb-av-rad", "#tb-av-ring", "#tb-av-zoom", "#tb-av-ox", "#tb-av-oy", "#tb-av-ring-style"].forEach((sel) => {
    const el = container.querySelector(sel);
    el.addEventListener("input", renderAvatarPreview);
    el.addEventListener("change", renderAvatarPreview);
  });

  const exportAvatar = (mime, ext) => {
    if (!avBmp) return;
    const outSize = Number(container.querySelector("#tb-av-size").value || 512);
    const tmp = document.createElement("canvas");
    try {
      drawAvatarOnCanvas(tmp, outSize);
      tmp.toBlob((blob) => {
        releaseCanvas(tmp);
        if (!blob) return showToast("瀏覽器無法輸出該格式", true);
        downloadBlob(blob, `LiteBox_avatar_${outSize}px.${ext}`);
        recordLocalSavings(blob.size);
        onSavingsUpdate?.();
        showToast(`已於本地下載 ${outSize}×${outSize} 透明頭像 (.${ext.toUpperCase()}，已清除 EXIF)`);
      }, mime, 0.92);
    } catch {
      releaseCanvas(tmp);
    }
  };
  avDlPng.addEventListener("click", () => exportAvatar("image/png", "png"));
  avDlWebp.addEventListener("click", () => exportAvatar("image/webp", "webp"));

  // === 工具 55：離線長截圖智慧切圖打包 ZIP（0% VPS） ===
  let slFile = null;
  let slMeta = null;
  const slMode = container.querySelector("#tb-sl-mode");
  const slRatio = container.querySelector("#tb-sl-ratio");
  const slCount = container.querySelector("#tb-sl-count");
  const slFmt = container.querySelector("#tb-sl-fmt");
  const slRun = container.querySelector("#tb-sl-run");
  const slInfo = container.querySelector("#tb-sl-info");

  const updateSlicePreviewInfo = () => {
    const isCount = slMode.value === "by_count";
    slRatio.classList.toggle("hidden", isCount);
    slCount.classList.toggle("hidden", !isCount);
    if (!slMeta) return;
    try {
      const rects = computeVerticalSliceRects(slMeta.w, slMeta.h, {
        mode: slMode.value,
        ratio: slRatio.value,
        count: Number(slCount.value || 4),
      });
      slRun.disabled = false;
      slInfo.textContent = `原圖：${slMeta.name}（${slMeta.w}×${slMeta.h} px）→ 將無縫切分為 ${rects.length} 張（每片約 ${rects[0].sw}×${rects[0].sh} px）並免上傳打包 ZIP。`;
    } catch (err) {
      slRun.disabled = true;
      slInfo.textContent = err.message || "無法計算切片";
    }
  };
  container.querySelector("#tb-sl-file").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      const bmp = await decodeImageBitmapSafe(f);
      slFile = f;
      slMeta = { name: f.name, w: bmp.width, h: bmp.height };
      bmp.close();
      updateSlicePreviewInfo();
    } catch (err) {
      showToast(err.message || "無法讀取圖片", true);
    }
  });
  [slMode, slRatio, slCount].forEach((el) => {
    el.addEventListener("change", updateSlicePreviewInfo);
    el.addEventListener("input", updateSlicePreviewInfo);
  });
  slRun.addEventListener("click", async () => {
    if (!slFile || !slMeta) return;
    slRun.disabled = true;
    try {
      const bmp = await decodeImageBitmapSafe(slFile);
      try {
        const rects = computeVerticalSliceRects(bmp.width, bmp.height, {
          mode: slMode.value,
          ratio: slRatio.value,
          count: Number(slCount.value || 4),
        });
        const ext = slFmt.value;
        const mime = ext === "png" ? "image/png" : ext === "webp" ? "image/webp" : "image/jpeg";
        const stem = slFile.name.replace(/\.[^.]+$/, "");
        const entries = [];
        for (const r of rects) {
          const c = document.createElement("canvas");
          c.width = r.sw;
          c.height = r.sh;
          try {
            const ctx = c.getContext("2d");
            if (ext === "jpg") {
              ctx.fillStyle = "#ffffff";
              ctx.fillRect(0, 0, r.sw, r.sh);
            }
            ctx.drawImage(bmp, r.sx, r.sy, r.sw, r.sh, 0, 0, r.sw, r.sh);
            const blob = await new Promise((res) => c.toBlob(res, mime, 0.9));
            if (!blob) throw new Error("切片編碼失敗");
            const bytes = new Uint8Array(await blob.arrayBuffer());
            entries.push({ name: `${stem}_slice_${String(r.index).padStart(2, "0")}.${ext}`, bytes });
          } finally {
            releaseCanvas(c);
          }
        }
        const zipBlob = await buildZipStoredBlob(entries);
        downloadBlob(zipBlob, `${stem}_${entries.length}片切圖.zip`);
        recordLocalSavings(slFile.size);
        onSavingsUpdate?.();
        showToast(`已於本地完成 ${entries.length} 張無縫切圖並打包下載 ZIP`);
      } finally {
        bmp.close();
      }
    } catch (err) {
      showToast(err.message || "長截圖切分失敗", true);
    } finally {
      slRun.disabled = !slFile;
    }
  });

  // === 工具 56：離線 SQL / XML / HTML / CSS 格式化與安全壓縮器（0% VPS） ===
  const cfLang = container.querySelector("#tb-cf-lang");
  const cfIn = container.querySelector("#tb-cf-in");
  const cfOut = container.querySelector("#tb-cf-out");
  const cfStats = container.querySelector("#tb-cf-stats");

  const runCodeFmt = (mode) => {
    const raw = cfIn.value;
    let out = "";
    if (cfLang.value === "sql") {
      out = mode === "mini" ? minifySqlSafe(raw) : formatSqlSafe(raw);
    } else if (cfLang.value === "css") {
      out = mode === "mini" ? minifyCssSafe(raw) : formatCssSafe(raw);
    } else {
      out = mode === "mini" ? raw.replace(/<!--[\s\S]*?-->/g, "").replace(/>\s+</g, "><").trim() : formatXmlHtmlSafe(raw, 2);
    }
    cfOut.value = out;
    cfStats.textContent = `${raw.length} → ${out.length} 字元`;
  };
  container.querySelector("#tb-cf-pretty").addEventListener("click", () => runCodeFmt("pretty"));
  container.querySelector("#tb-cf-mini").addEventListener("click", () => runCodeFmt("mini"));
  container.querySelector("#tb-cf-copy").addEventListener("click", async () => {
    const ok = await copyTextSafe(cfOut.value);
    showToast(ok ? "已複製格式化程式碼" : "無法寫入剪貼簿", !ok);
  });
  runCodeFmt("pretty");

  // === 工具 57：UUID v7 / v4 / ULID / NanoID 批次產生器＋純 JS HMAC-SHA256（0% VPS） ===
  const idhType = container.querySelector("#tb-idh-type");
  const idhCnt = container.querySelector("#tb-idh-cnt");
  const idhOut = container.querySelector("#tb-idh-out");
  const genIds = () => {
    const n = Math.max(1, Math.min(50, Number(idhCnt.value || 5)));
    const mode = idhType.value;
    const now = Date.now();
    const arr = [];
    for (let i = 0; i < n; i++) {
      if (mode === "uuid7") arr.push(generateUuidV7(now + i));
      else if (mode === "uuid4") arr.push(generateUuidV4());
      else if (mode === "ulid") arr.push(generateUlid(now + i));
      else arr.push(generateNanoId(21));
    }
    idhOut.value = arr.join("\n");
  };
  container.querySelector("#tb-idh-gen").addEventListener("click", genIds);
  idhType.addEventListener("change", genIds);
  container.querySelector("#tb-idh-copy").addEventListener("click", async () => {
    const ok = await copyTextSafe(idhOut.value);
    showToast(ok ? "已複製產生的識別碼清單" : "無法寫入剪貼簿", !ok);
  });
  genIds();

  const hmacKey = container.querySelector("#tb-hmac-key");
  const hmacMsg = container.querySelector("#tb-hmac-msg");
  const hmacExpect = container.querySelector("#tb-hmac-expect");
  const hmacOut = container.querySelector("#tb-hmac-out");
  let lastHmac = { hex: "", base64: "" };
  const renderHmac = () => {
    const res = computeHmacSha256Pure(hmacKey.value, hmacMsg.value);
    lastHmac = res;
    const exp = hmacExpect.value.trim();
    let verifyHtml = "";
    if (exp) {
      const cleanExp = exp.replace(/^sha256=/i, "");
      const ok = cleanExp.toLowerCase() === res.hex.toLowerCase() || cleanExp === res.base64;
      verifyHtml = ok
        ? `<div><span class="badge badge-local">簽章比對一致 ✓</span></div>`
        : `<div><span class="badge badge-err">簽章不相符 ✕</span></div>`;
    }
    hmacOut.innerHTML =
      `${verifyHtml}<div><strong>Hex：</strong>${esc(res.hex)}</div>` +
      `<div><strong>Base64：</strong>${esc(res.base64)}</div>`;
  };
  [hmacKey, hmacMsg, hmacExpect].forEach((el) => el.addEventListener("input", renderHmac));
  container.querySelector("#tb-hmac-copy-hex").addEventListener("click", async () => {
    const ok = await copyTextSafe(lastHmac.hex);
    showToast(ok ? "已複製 HMAC-SHA256 (Hex)" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-hmac-copy-b64").addEventListener("click", async () => {
    const ok = await copyTextSafe(lastHmac.base64);
    showToast(ok ? "已複製 HMAC-SHA256 (Base64)" : "無法寫入剪貼簿", !ok);
  });
  renderHmac();

  // === 工具 58：多人旅遊／聚餐最小轉帳路徑分帳結算神器（0% VPS） ===
  const sbIn = container.querySelector("#tb-sb-in");
  const sbFee = container.querySelector("#tb-sb-fee");
  const sbOut = container.querySelector("#tb-sb-out");
  let lastSbText = "";
  const renderSplitBill = () => {
    try {
      const recs = parseSplitBillLines(sbIn.value);
      const res = computeMinSettlementTransfers(recs, { serviceFeePct: Number(sbFee.value || 0) });
      const transferLines = res.transfers.length
        ? res.transfers.map((t, i) => `${i + 1}. ${t.from} → 轉帳給 ${t.to}：$${t.amount.toLocaleString("en-US")}`)
        : ["所有人墊付金額剛好一致，無須轉帳！"];
      const balLines = res.balances.map(
        (b) => `・${b.name}：已墊 $${b.paid.toLocaleString("en-US")}（${b.net >= 0 ? `應收 +$${b.net}` : `應付 -$${Math.abs(b.net)}`}）`
      );
      lastSbText = [
        `【分帳結算清單（共 ${res.peopleCount} 人）】`,
        `總支出：$${res.totalAmount.toLocaleString("en-US")}${res.serviceFeePct ? `（含 ${res.serviceFeePct}% 服務費）` : ""} ｜ 每人平均：$${res.perPerson.toLocaleString("en-US")}`,
        "",
        "最少轉帳結清方式：",
        ...transferLines,
        "",
        "每人墊付明細：",
        ...balLines,
      ].join("\n");
      sbOut.innerHTML =
        `<div>共 <strong>${res.peopleCount}</strong> 人 · 總消費 <strong>$${res.totalAmount.toLocaleString("en-US")}</strong> · 每人平均 <strong>$${res.perPerson.toLocaleString("en-US")}</strong></div>` +
        `<div style="margin-top:6px;"><strong>最少轉帳方案（僅需 ${res.transfers.length} 筆）：</strong></div>` +
        transferLines.map((l) => `<div>${esc(l)}</div>`).join("") +
        `<div style="margin-top:6px; color:var(--ink-muted);">${balLines.map((l) => `<div>${esc(l)}</div>`).join("")}</div>`;
    } catch (err) {
      lastSbText = "";
      sbOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  sbIn.addEventListener("input", renderSplitBill);
  sbFee.addEventListener("input", renderSplitBill);
  container.querySelector("#tb-sb-copy").addEventListener("click", async () => {
    if (!lastSbText) return;
    const ok = await copyTextSafe(lastSbText);
    showToast(ok ? "已複製分帳對帳單（可直接貼到 LINE 群組）" : "無法寫入剪貼簿", !ok);
  });
  renderSplitBill();

  // === 工具 59：離線響應式流體字級 CSS clamp() 與模組化字階尺規（0% VPS） ===
  const csMinPx = container.querySelector("#tb-cs-minpx");
  const csMaxPx = container.querySelector("#tb-cs-maxpx");
  const csMinVw = container.querySelector("#tb-cs-minvw");
  const csMaxVw = container.querySelector("#tb-cs-maxvw");
  const csRoot = container.querySelector("#tb-cs-root");
  const csRatio = container.querySelector("#tb-cs-ratio");
  const csClampOut = container.querySelector("#tb-cs-clamp-out");
  const csScaleOut = container.querySelector("#tb-cs-scale-out");
  let lastClampDecl = "";
  let lastScaleVars = "";
  const renderCssScale = () => {
    try {
      const rootPx = Number(csRoot.value || 16);
      const clampRes = computeFluidClampCss({
        minPx: Number(csMinPx.value),
        maxPx: Number(csMaxPx.value),
        minVw: Number(csMinVw.value),
        maxVw: Number(csMaxVw.value),
        rootPx,
      });
      lastClampDecl = clampRes.declaration;
      const pvText = clampRes.previews.map((p) => `${p.vw}px → ${p.px}px (${p.rem}rem)`).join(" ｜ ");
      csClampOut.innerHTML =
        `<div><strong>${esc(clampRes.declaration)}</strong></div>` +
        `<div style="margin-top:4px; color:var(--ink-muted);">各斷點實算字級：${esc(pvText)}</div>`;

      const scaleRes = computeModularTypeScale({
        basePx: rootPx,
        ratio: Number(csRatio.value || 1.25),
        rootPx,
      });
      lastScaleVars = scaleRes.cssVars;
      const rowsHtml = scaleRes.steps
        .map(
          (s) =>
            `<div><code>--text-${esc(s.name)}</code>：<strong>${s.px}px</strong> · ${s.rem}rem · ${s.pt}pt · 建議行高 ${s.lineHeight}</div>`
        )
        .join("");
      csScaleOut.innerHTML = `<div style="margin-bottom:4px;"><strong>模組化字階尺規（基準 ${scaleRes.basePx}px · 倍率 ${scaleRes.ratio}）：</strong></div>${rowsHtml}`;
    } catch (err) {
      lastClampDecl = "";
      csClampOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };
  [csMinPx, csMaxPx, csMinVw, csMaxVw, csRoot, csRatio].forEach((el) => {
    el.addEventListener("input", renderCssScale);
    el.addEventListener("change", renderCssScale);
  });
  container.querySelector("#tb-cs-copy-clamp").addEventListener("click", async () => {
    if (!lastClampDecl) return;
    const ok = await copyTextSafe(lastClampDecl);
    showToast(ok ? "已複製 CSS clamp() 宣告" : "無法寫入剪貼簿", !ok);
  });
  container.querySelector("#tb-cs-copy-vars").addEventListener("click", async () => {
    if (!lastScaleVars) return;
    const ok = await copyTextSafe(lastScaleVars);
    showToast(ok ? "已複製 :root 字階 CSS 變數表" : "無法寫入剪貼簿", !ok);
  });
  renderCssScale();

  // === 工具 60：離線 CSV / TSV / Markdown 樞紐分組彙總器（0% VPS） ===
  const pivFile = container.querySelector("#tb-piv-file");
  const pivIn = container.querySelector("#tb-piv-in");
  const pivGroup = container.querySelector("#tb-piv-group");
  const pivVal = container.querySelector("#tb-piv-val");
  const pivSort = container.querySelector("#tb-piv-sort");
  const pivOut = container.querySelector("#tb-piv-out");
  let lastPivotSummary = null;
  let lastPivotHeadersKey = "";

  const renderCsvPivot = (forceRefreshCols = false) => {
    try {
      const table = parseDelimitedOrMarkdownTable(pivIn.value);
      const hKey = table.headers.join("\u0001");
      if (forceRefreshCols || hKey !== lastPivotHeadersKey) {
        const prevGroup = Number(pivGroup.value);
        const prevVal = Number(pivVal.value);
        pivGroup.innerHTML = table.headers
          .map((h, idx) => `<option value="${idx}">${esc(h)}</option>`)
          .join("");
        // 預設自動偵測第一個含數值的欄位作為彙總欄
        let autoValIdx = -1;
        for (let ci = 0; ci < table.headers.length; ci++) {
          const sampleNumHits = table.rows.slice(0, 12).filter((r) => {
            const c = String(r[ci] ?? "").trim().replace(/^(?:NT\$|US\$|HK\$|\$|￥|¥)/i, "").replace(/,/g, "").replace(/%$/, "");
            return c !== "" && Number.isFinite(Number(c));
          }).length;
          if (sampleNumHits > 0) {
            autoValIdx = ci;
            break;
          }
        }
        pivVal.innerHTML =
          `<option value="-1">（僅統計筆數）</option>` +
          table.headers.map((h, idx) => `<option value="${idx}">${esc(h)}</option>`).join("");
        pivGroup.value = Number.isInteger(prevGroup) && prevGroup >= 0 && prevGroup < table.headers.length ? String(prevGroup) : "0";
        pivVal.value =
          !forceRefreshCols && Number.isInteger(prevVal) && prevVal >= -1 && prevVal < table.headers.length
            ? String(prevVal)
            : String(autoValIdx);
        lastPivotHeadersKey = hKey;
      }

      const summary = computePivotGroupSummary(table, {
        groupColIndex: Number(pivGroup.value || 0),
        valueColIndex: Number(pivVal.value ?? -1),
        sortBy: pivSort.value,
      });
      lastPivotSummary = summary;
      const hasVal = summary.valueColIndex >= 0;
      const headerHtml = hasVal
        ? `<div>共 <strong>${summary.totalRows}</strong> 筆資料 → <strong>${summary.totalGroups}</strong> 個分組 · 總計（${esc(summary.valueHeader)}）<strong>${summary.grandSum.toLocaleString("en-US")}</strong> · 總平均 <strong>${summary.grandAvg.toLocaleString("en-US")}</strong></div>`
        : `<div>共 <strong>${summary.totalRows}</strong> 筆資料 → <strong>${summary.totalGroups}</strong> 個分組（純筆數統計）</div>`;
      const rowsHtml = summary.groups
        .map((g) => {
          const barW = Math.max(2, Math.min(100, Math.round(Math.abs(g.sharePct))));
          const detail = hasVal
            ? `${g.rowCount} 筆 ｜ 總和 <strong>${g.sum.toLocaleString("en-US")}</strong> ｜ 均 ${g.avg.toLocaleString("en-US")} ｜ 範圍 ${g.min ?? "-"} ~ ${g.max ?? "-"} ｜ <strong>${g.sharePct}%</strong>`
            : `${g.rowCount} 筆 ｜ 佔比 <strong>${g.sharePct}%</strong>`;
          return (
            `<div style="margin-top:6px;">` +
            `<div><strong>${esc(g.key)}</strong>：${detail}</div>` +
            `<div style="height:5px; width:${barW}%; max-width:100%; background:var(--accent-cobalt); border-radius:999px; opacity:0.75; margin-top:2px;"></div>` +
            `</div>`
          );
        })
        .join("");
      pivOut.innerHTML = headerHtml + rowsHtml;
    } catch (err) {
      lastPivotSummary = null;
      pivOut.innerHTML = `<span class="form-error">${esc(err.message)}</span>`;
    }
  };

  pivFile.addEventListener("change", async () => {
    const f = pivFile.files?.[0];
    if (!f) return;
    if (f.size > 15 * 1024 * 1024) {
      showToast("本機 CSV/TSV 檔案請小於 15 MB，以維持瀏覽器流暢度。", true);
      return;
    }
    try {
      pivIn.value = await f.text();
      renderCsvPivot(true);
      recordLocalSavings(f.size);
      onSavingsUpdate?.();
      showToast(`已於本機載入「${f.name}」（0% VPS 流量）`);
    } catch {
      showToast("無法讀取該文字表格檔案。", true);
    }
  });
  pivIn.addEventListener("input", () => renderCsvPivot(false));
  [pivGroup, pivVal, pivSort].forEach((el) => el.addEventListener("change", () => renderCsvPivot(false)));
  container.querySelector("#tb-piv-csv").addEventListener("click", () => {
    if (!lastPivotSummary) return;
    const csv = pivotSummaryToCsv(lastPivotSummary);
    downloadBlob(new Blob([csv], { type: "text/csv;charset=utf-8" }), "litebox-pivot-summary.csv");
    recordLocalSavings(csv.length);
    onSavingsUpdate?.();
    showToast("已匯出 Excel 相容 UTF-8 BOM 樞紐彙總 CSV");
  });
  container.querySelector("#tb-piv-md").addEventListener("click", async () => {
    if (!lastPivotSummary) return;
    const ok = await copyTextSafe(pivotSummaryToMarkdown(lastPivotSummary));
    showToast(ok ? "已複製 Markdown 樞紐摘要表" : "無法寫入剪貼簿", !ok);
  });
  renderCsvPivot(true);

  // 接收來自主工作台拖放直達的二進位本機檔案（.zip / .lbxenc），免重複點選檔案選擇器
  container.addEventListener("litebox:drop-file", (ev) => {
    const { fileInputId, file } = ev.detail || {};
    if (!file) return;
    if (fileInputId === "tb-zr-input") {
      loadZipArchiveFile(file);
    } else if (fileInputId === "tb-vault-input") {
      loadVaultFile(file);
    }
  });

  // 離頁時統一回收百寶箱全部計時器、錄音/錄屏串流、預覽 Blob URL、離屏 ImageBitmap 與暫存 Canvas，杜絕長期使用記憶體洩漏
  window.addEventListener("pagehide", () => {
    zrBuffer = null;
    zrEntries = [];
    vaultFile = null;
    try { clearInterval(totpTimerId); } catch {}
    try { stopMicStream(); } catch {}
    try { stopScreenRecordingCleanup(); } catch {}
    for (const u of [
      audPreviewUrl,
      vfUrl,
      sqOutUrl,
      sqOrigUrl,
      svgPreviewUrl,
      gifPreviewUrl,
      micResultUrl,
      amOutUrl,
      srecUrl,
      invPrintUrl,
    ]) {
      if (u) {
        try { URL.revokeObjectURL(u); } catch {}
      }
    }
    for (const bmp of [abBmpA, abBmpB, avBmp, mockupBitmap, psBitmap, bfBmp]) {
      try { bmp?.close?.(); } catch {}
    }
    try { collageEntries.forEach((e) => e.bitmap?.close?.()); } catch {}
    for (const cvs of [msBaseCanvas, cgBaseCanvas, idImg, favSourceCanvas, bgSrcCanvas]) {
      if (cvs) {
        try { releaseCanvas(cvs); } catch {}
      }
    }
  });
}
