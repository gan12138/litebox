# 輕匣 LiteBox 自主演進迭代日誌（v2.0.0 → v3.0.0）

本文件記錄每次演進階段的設計目標、實作細節、發現並修復的 Bug、自動化驗證結果與對應 Git 備份分支。
原始穩定基準線保留於 `main` 分支（`8a5e45f`，LiteBox v2.0.0），所有迭代皆在 `feat/litebox-v3-evolution` 進行並於各階段建立獨立備份分支 `backup/stage-*`。

---

## Stage 1：安全性、穩定性與 1C1G 系統可觀測性硬化
- **狀態**：已完成（22/22 測試全數通過）
- **備份分支**：`backup/stage-1-security-stability`
- **目標**：在不增加任何第三方依賴與記憶體負擔的前提下，補強公網部署安全、反濫用、防 ZIP 炸彈、防 SSRF、執行中任務強制中止與即時 1C1G 資源遙測。
- **測試發現與修復**：
  - 發現 Python 3.12 的 `ipaddress.IPv4Address.is_private` 會將 RFC 5737 測試網段（如 `198.51.100.0/24`）與部分非 RFC1918 網段納入，導致信任代理判定過寬；已改為嚴格比對明確白名單網段（`127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `::1/128`, `fc00::/7`, `fe80::/10`）。
- **核心變更**：
  1. **HTTP 安全標頭與跨站 CSRF 檢查（`app/main.py`）**：為全站加入 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`、`Permissions-Policy` 與 `Content-Security-Policy`；對所有可變 `/api/*` 請求檢查 `Origin` 與 `Host` 一致性，阻擋跨站請求偽造。
  2. **防公網偽造代理標頭（`app/auth.py`, `app/config.py`）**：新增 `TRUST_PROXY_HEADERS`（預設 `auto`），僅在連線來源屬於本機／明確 RFC1918 內網／Docker 網段或測試客戶端時信任 `X-Forwarded-For` / `X-Real-IP`，阻斷公網直接連入時偽造 IP 繞過登入防爆破與訪客配額；同時替記憶體內限流表加入自動上限裁剪防 OOM，並為 `/api/llm/test` 加入限流。
  3. **BYOK LLM SSRF 防護（`app/converters/llm_vision.py`）**：永久封鎖雲端中繼資料位址（`169.254.169.254`、`100.100.100.200`、`metadata.google.internal` 等）與重導向（`follow_redirects=False`）；非管理員 BYOK 預設禁止連往本機與內網位址（可透過 `ALLOW_LOCAL_BYOK_LLM=true` 顯式放行）。
  4. **上傳前置保護與 OOXML ZIP 炸彈防禦（`app/storage.py`, `app/converters/doc_conv.py`, `app/main.py`）**：上傳前先以 `Content-Length` 攔截超大檔案回 `413`；串流落盤後以輕量魔術字檢驗攔截偽裝成文件的可執行檔／HTML 腳本；`_compress_ooxml` 加入項目上限（5000）與解壓總量上限（256 MB）及路徑穿越檢驗。
  5. **執行中任務即時中止與孤兒行程樹清理（`app/queue_manager.py`, `app/converters/audio_conv.py`, `app/converters/doc_conv.py`）**：改用 `start_new_session=True` + `os.killpg` 確保逾時或取消時整組子行程徹底回收；`audio_conv.py` 改以非阻塞 `select` 讀取 FFmpeg 進度，避免異常串流死鎖；新增 `POST /api/jobs/{id}/cancel` 並讓管理端 `/api/admin/queue/{id}/cancel` 可直接中止執行中的任務。
  6. **零依賴 1C1G 系統資源遙測與 SQLite WAL 定期收斂（`app/system_health.py`, `app/db.py`）**：純標準庫回報主行程 RSS、容器 cgroup/系統 RAM、Swap、CPU Loadavg 與 OCR 子行程隔離狀態；背景排程與清空暫存時執行 `PRAGMA wal_checkpoint(TRUNCATE)`。

---

## Stage 2：影片轉換、壓縮、無損換殼與音軌提取引擎（1C1G 低載最佳化）
- **狀態**：已完成（24/24 測試全數通過）
- **備份分支**：`backup/stage-2-video-engine`
- **自我審查發現與修復**：
  - 發現上傳舊封裝（如 `.avi`/`.flv`/`.3gp` 或 `.amr`/`.wma` 音檔）並選擇「僅壓縮」時，因來源副檔名不在輸出白名單而報錯；已於 `video_conv.py` 與 `audio_conv.py` 改為自動升級輸出高相容 `.mp4` / `.m4a` 並附註提示。
  - 新增無聲影片提取音軌前的前置偵測，回傳明確繁體中文提示；並為同格式無結構編輯的壓縮加入「不越壓越大」保護。
- **目標**：讓輕匣正式支援常見影片格式互轉、壓縮、剪輯、動態 GIF/WebP 製作與影片抽音軌，同時透過極速無損換殼與單核低優先權排程守住 1C1G 效能上限。
- **核心變更**：
  1. **影片引擎 `app/converters/video_conv.py`**：
     - 支援輸入：`mp4`, `mov`, `mkv`, `webm`, `avi`, `m4v`, `flv`, `wmv`, `ts`, `mpeg`, `mpg`, `3gp`。
     - 支援輸出：影片封裝（`mp4`, `webm`, `mov`, `mkv`）、動圖（高品質自適應調色盤 `gif`、體積減 60–80% 的動態 `webp`）、音軌直接提取（`mp3`, `m4a`, `opus`, `wav`）。
     - **無損極速換殼（`-c copy`）**：自動透過輕量探測判定編碼與封裝相容性，僅改外殼時幾乎 0% CPU 完成轉換，不相容時自動無縫退回轉碼。
     - **1C1G 友善轉碼設定**：嚴格 `-threads 1` + `os.nice(12)` + `yuv420p` + 偶數解析度對齊；WebM 採用 VP8 realtime (`-cpu-used 6`) 避免單核卡死；提供 `remux` / `high (1080p)` / `balanced (720p)` / `small (480p)` / `tiny (360p)` 五檔預設。
     - **附加功能與保護**：毫秒級 `-ss`/`-t` 剪輯、一鍵靜音（`-an`）、自訂高度/FPS 上限、動態 GIF 60 秒與重編碼最長片長守衛（`video_max_duration_seconds`，預設 600 秒，無損換殼與抽音軌放寬至 3600 秒）、即時進度含轉碼倍率（如 `1.8x`）及 0.5 秒響應強制中止。
  2. **三層權限與佇列整合（`app/runtime_config.py`, `app/queue_manager.py`, `app/main.py`）**：
     - 新增 `video` 分類：預設對註冊會員與管理員開放，未登入訪客預設關閉（管理員可熱切換），保護低階 VPS 免遭匿名影片轉碼濫用。
     - 新增管理端動態設定 `video_max_duration_seconds`，並擴充 `/api/jobs` 接收 `max_height`、`trim_start`、`trim_end`、`mute_video`、`video_fps`。

---

## Stage 3：瀏覽器客戶端極限分流引擎（零外部 CDN・零 VPS 算力）
- **狀態**：已完成（25/25 測試全數通過，並將於 Stage 6 進行真實瀏覽器端對端驗證）
- **備份分支**：`backup/stage-3-client-side-offload`
- **目標**：盡可能將日常照片、語音、影片探測與封面截圖移至用戶端瀏覽器原生執行，大幅降低 1C1G VPS 頻寬、CPU 與記憶體負擔。
- **核心變更**：
  1. **獨立純原生前端引擎模組 `static/local-engines.js`**：
     - **動態能力探測**：啟動時一次性偵測瀏覽器原生 `WebP` / `AVIF` 編碼、`Web Audio API`、`MediaRecorder` 與 `Web Crypto API` 支援度。
     - **大幅擴充本地照片分流**：除原本 JPG/WebP 外，新增純 JS 二進位編碼器支援 **24-bit BMP**、**多尺寸 PNG-in-ICO**、**標準多頁 PDF 1.4（直接嵌入 JPEG `/DCTDecode` 串流）**，並於瀏覽器支援時直接本地編碼 **AVIF**；新增 90°/180°/270° 旋轉、翻轉與平鋪浮水印；新增「不越壓越大」保護與 EXIF 保留時自動轉後端邏輯。
     - **Web Audio 本地音訊引擎**：支援瀏覽器解碼常見音檔後直接本地重取樣（44.1k/24k/16k）、單聲道混縮、剪輯起迄、音量正規化並輸出標準 PCM16 `.wav`。
     - **客戶端媒體探測與影片截圖／短片本地壓縮**：上傳前毫秒級探測影片片長與解析度、100% 本地擷取高解析封面圖（JPG/PNG/WebP），並提供選配 Canvas + MediaRecorder 60 秒內短片本地 WebM 壓縮。
     - **本地省流節算力累計器**：透過 `localStorage` 記錄本地已處理檔案數與免上傳流量，於主工作台呈現節省統計。
  2. **後端對齊補齊（`app/converters/image_conv.py`, `app/main.py`）**：
     - 圖片輸出新增 `.pdf` 與 `rotate_deg` 順時針旋轉，確保 Apple HEIC 等需由伺服器解碼的格式亦享有完整一致體驗。

---

## Stage 4：低耗能多功能 PDF 瑞士刀工具箱（純 PyMuPDF）
- **狀態**：已完成（27/27 測試全數通過，全套 9 項 PDF 操作合計僅 0.93 秒）
- **備份分支**：`backup/stage-4-pdf-toolkit`
- **目標**：運用現有 PyMuPDF 零額外依賴特性，提供高實用性的日常 PDF 編修工具，全部納入現有單工排隊、配額、隱私隔離與閱後即焚安全體系。
- **核心變更**：
  1. **PDF 工具引擎 `app/converters/pdf_tools.py`**：
     - 支援 9 大操作：`merge`（多份合併）、`split`（頁碼表達式如 `1-3, 5, odd, even, reverse, !2` 擷取與刪除）、`rotate`（指定頁無損旋轉）、`watermark`（繁體中文／英文半透明平鋪斜向向量浮水印）、`encrypt`（AES-256 加密）、`decrypt`（移除密碼）、`strip_meta`（清除作者與 XMP 中繼資料）、`to_image`（最多 15 頁垂直拼接高清晰長圖並具高度保護上限）、`images_to_pdf`（支援 Apple HEIC 等多圖自動依橫直向封裝為 A4 PDF）。
  2. **統一 API 與敏感資訊即時銷毀（`app/main.py`, `app/queue_manager.py`, `app/converters/__init__.py`）**：
     - 新增 `POST /api/pdf-tools`（支援 1–20 檔分塊串流、魔術字驗證、批次容量上限與單工排隊）。
     - 任務完成 `finally` 階段立即從記憶體抹除 `pdf_password` 並刪除所有多檔原始輸入檔，維持 50% 以上暫存節約與零密碼殘留。

---

## Stage 5：純前端 0% VPS 算力實用百寶箱（離線 PWA 可用）
- **狀態**：已完成（QR Version 1–10 矩陣與容量表經數學驗證 100% 符合 ISO/IEC 18004）
- **備份分支**：`backup/stage-5-zero-cpu-toolbox`
- **目標**：在不增加 1 位元組 VPS 記憶體或任何 CPU 負擔的前提下，大幅擴充網頁工具實用性，且所有模組採動態延遲載入（點擊時才下載）。
- **核心變更**：
  1. **純 JS QR Code 編碼模組 `static/qr.js`**：零外部依賴實作 ISO/IEC 18004（UTF-8 Byte 模式、ECC Level M、Version 1–10、GF(256) Reed-Solomon 與 8 掩碼懲罰評分最佳化），直接輸出清晰 SVG 與高解析 PNG。
  2. **6 合 1 本地百寶箱 `static/toolbox.js`**：
     - **多圖合 PDF / 垂直拼接長圖**（支援排序、A4/原圖比例 PDF 與 JPG/PNG 長圖拼接）。
     - **證件／圖片防盜浮水印即時預覽**（斜向平鋪／角落模式、透明度、顏色、旋轉、即時 Canvas 預覽下載）。
     - **Web Audio 本地音訊波形剪輯**（繪製波形、設起迄秒數、降採樣／單聲道／音量正規化並匯出 `.wav`）。
     - **影片資訊探測與高解析封面截圖**（顯示解析度／片長／碼率估算，逐幀同步擷取 JPG/PNG/WebP）。
     - **檔案 SHA-256 / SHA-1 雜湊校驗與 JPEG EXIF/GPS 隱私掃描器**（內建輕量 TIFF/IFD 解析器，主動警示相片是否內含 GPS 定位座標）。
     - **離線 QR Code 產生器（含 Wi-Fi 一鍵範本）＋ JSON 美化壓縮與 UTF-8 Base64 編解碼**。

---

## Stage 6：前後端全功能 UI 整合、管理端升級與真實瀏覽器端對端除錯
- **狀態**：已完成（27/27 後端測試＋實機瀏覽器桌面／`390×844` 手機版驗證全數通過，0 Console 錯誤、0 網路錯誤）
- **備份分支**：`backup/stage-6-ui-e2e-polish`
- **核心變更**：
  1. **主工作台 7 頁籤整合（`static/index.html`, `static/app.js`, `static/styles.css`, `static/sw.js`）**：
     - 新增「影片轉換壓縮」、「PDF 工具箱」、「本地百寶箱（零算力）」三個專屬入口。
     - 支援全域 `Ctrl/Cmd+V` 直接貼上剪貼簿截圖、上傳前客戶端毫秒級音／影片探測（片長與解析度）、影片剪輯／解析度／靜音與選配瀏覽器本地 WebM 壓縮控制項、照片順時針旋轉、執行中任務「中止處理」按鈕、本地完成卡片即時圖／音／影預覽，以及本地累計省流省算力徽章。
     - PDF 工具箱整合 9 種工具並於純 JPG/PNG/WebP 多圖合 PDF 時自動走瀏覽器本地零上傳合成；同步遞增靜態資源快取版本（`?v=9` 與 `litebox-shell-v11`）。
  2. **管理控制台升級（`static/admin.html`, `static/admin.js`）**：
     - 總覽頁新增 1C1G 即時系統健康度橫條（主行程 RSS、容器/系統 RAM、CPU Loadavg、運行時間、OCR 子行程隔離狀態）。
     - 訪客與會員限額新增 `video` 分類權限核取方塊、新增 `video_max_duration_seconds` 熱修改欄位，並於即時佇列監控新增執行中任務「強制中止」按鈕。
  3. **實機瀏覽器除錯發現與修復**：
     - 在 `390×844` 手機版測試中發現本地百寶箱「雜湊與 EXIF 隱私」上傳按鈕因 `.btn` 的 `white-space: nowrap` 溢出卡片右緣約 10px，且部分長選項 `<select>` 與 `.toggle-item` 在窄螢幕容易撐寬容器；已為按鈕、表單控制項、`.toggle-item`、`.tb-controls-row` 與 `.panel` 補齊響應式換行與 `min-width: 0` / `max-width: 100%` 約束，複測確認 `390px <= 390px` 零溢位。

---

## Stage 7：高實用度低耗能擴充、公平退額與安全審計日誌
- **狀態**：已完成（31/31 測試全數通過）
- **備份分支**：`backup/stage-7-advanced-tools-and-audit`
- **目標**：在不增加任何外部套件與伺服器負載前提下，補齊日常文件文字提取、掃描件強化、免壓縮批次打包與管理端安全審計能見度。
- **核心變更**：
  1. **TXT / CSV / HTML 低耗能互轉與文字提取（`app/converters/doc_conv.py`, `app/converters/__init__.py`, `app/storage.py`）**：
     - 新增支援 `txt`, `csv`, `html`, `htm` 轉為 `pdf` / `docx` / `txt`（CSV 自動建立原生 Word 表格，HTML 安全濾除 `<script>`/`<style>`/`<iframe>` 標籤）；同時支援 PDF / DOCX / DOC / PPTX 一鍵毫秒級提取純文字 `.txt`（依舊嚴格排除 `.zip` 與 `.md` 上傳）。
  2. **照片自動去白邊與文件掃描增強（`app/converters/image_conv.py`, `app/main.py`, `static/app.js`）**：
     - 新增 `auto_trim`（自動裁切均勻白邊與邊框）與 `doc_enhance`（手機拍收據／文件強化為高對比灰階掃描件，體積減少 40–65%）。
  3. **免壓縮零 CPU 批次打包下載（`POST /api/jobs/download-batch`）**：
     - 以 `ZIP_STORED`（不重壓縮、近 0% CPU）將自己名下最多 20 筆已完成任務打包成單一 `.zip` 下載，嚴格校驗 `owner_id` 隔離、自動去重檔名並支援閱後即焚。
  4. **非 LLM 失敗任務公平自動退額（`app/queue_manager.py`, `app/main.py`）**：
     - 非外部付費 Vision LLM 任務於處理中發生錯誤、損毀或手動中止時，自動退還當日 `server_jobs` 配額，不讓使用者因壞檔白白扣減次數。
  5. **自動滾動安全審計日誌（`app/db.py`, `app/main.py`, `static/admin.html`, `static/admin.js`）**：
     - SQLite 新增 `audit_logs` 資料表（嚴格上限 500 筆、< 100 KB），記錄登入失敗、管理員登入、設定異動、佇列強制取消與清空暫存，並於管理控制台新增「安全與操作日誌」分頁（同步快取版本至 `?v=10`、`admin.js?v=4`、`litebox-shell-v12`）。
- **測試發現與修復**：
  - 發現 `auto_trim` 預設殘留面積安全下限 `12%` 會略過置中較小的收據／圖示（約佔原圖 10%）；已調優為 `new_w >= 16, new_h >= 16 且面積 >= 2%`，兼顧防單點雜訊與準確去白邊。

---

## Stage 8：壓力與記憶體不變量測試、v3.0.0 版本升級與部署文件同步
- **狀態**：已完成（34/34 測試全數通過、零新增第三方依賴）
- **備份分支**：`backup/stage-8-final-v3.0.0`
- **核心變更**：
  1. **壓力、並發與子行程防孤兒測試套件（`tests/test_stress_and_memory.py`）**：
     - 驗證主 FastAPI 行程歷經所有能力偵測與轉換後始終未載入 `rapidocr` / `onnxruntime`（守住 ~55 MB 待機記憶體不變量）。
     - 驗證 6 執行緒瞬間併發提交時，單工佇列尖峰併發數恆為 `1` 且閱後即焚後零殘留暫存目錄。
     - 驗證對真實執行中的 FFmpeg 影片轉碼子行程送出取消請求後，2.5 秒內徹底終止且無任何孤兒進程殘留。
     - 驗證連續寫入 540 筆安全審計日誌後，SQLite 紀錄數嚴格裁切於 `<= 500` 筆。
  2. **v3.0.0 版本與部署同步**：
     - 同步升級版本至 `3.0.0`（`pyproject.toml`、`app/cli.py`、`app/main.py`）。
     - 更新 `.github/workflows/ci-and-docker.yml` 使 GitHub Actions 執行全部 34 項測試（`uv run pytest -v tests/`）。
     - 同步更新 `.env.example`（新增 `TRUST_PROXY_HEADERS` 與 `ALLOW_LOCAL_BYOK_LLM`）、`README.md`、`README.zh-TW.md` 與 `.agents/skills/litebox-project/SKILL.md`。
- **階段備份分支總覽（隨時可切回任一階段或原始 `main` v2.0.0）**：
  - `main`：原始 v2.0.0 乾淨回滾點（`8a5e45f`）
  - `backup/stage-1-security-stability`
  - `backup/stage-2-video-engine`
  - `backup/stage-3-client-side-offload`
  - `backup/stage-4-pdf-toolkit`
  - `backup/stage-5-zero-cpu-toolbox`
  - `backup/stage-6-ui-e2e-polish`
  - `backup/stage-7-advanced-tools-and-audit`
  - `backup/stage-8-final-v3.0.0`
  - `backup/stage-9-png8-local-zip-svg`
  - `feat/litebox-v3-evolution`：當前所在整合分支（可直接啟動或合併至 `main`）

---

## Stage 9：純瀏覽器端 PNG8 量化壓縮、本地 ZIP 批次打包、SVG 零後端光柵化與 JSC 跨語言測試

- **時間**：2026-12-05 03:27 (+08:00)
- **備份分支**：`backup/stage-9-png8-local-zip-svg`
- **目標**：再進一步將高頻圖片壓縮與批次下載留在瀏覽器端執行（0% VPS CPU／頻寬），並建立免瀏覽器彈窗的 JavaScriptCore 跨語言二進位實測。
- **核心變更**：
  1. **純 JS Median-Cut 索引色 PNG8 壓縮器（`static/local-engines.js`）**：內建 RGB 色彩量化、自動透明索引 `tRNS`、`PLTE`/`IDAT`/`IEND` 區塊封裝與瀏覽器原生 `CompressionStream('deflate')`，圖片壓縮模式選 PNG 時直接於客戶端瘦身（零上傳）。
  2. **純 JS `ZIP_STORED` 批次打包與 CRC32（`static/local-engines.js`, `static/app.js`）**：支援 UTF-8 繁中檔名與同名自動編號去重，2 筆以上本地完成任務點擊「全部下載」時可單檔 ZIP 瞬間匯出。
  3. **SVG 100% 客戶端安全光柵化與精簡（`static/local-engines.js`, `static/app.js`）**：自動剝除 `<script>` / `on*` / `javascript:` 惡意向量後以高解析度 Canvas 轉出 PNG / JPG / WebP / AVIF / BMP / ICO / PDF，絕不消耗 VPS 資源。
  4. **JavaScriptCore 跨語言自動化測試（`tests/test_client_js_engines.py`）**：無需啟動瀏覽器即可對全部 `static/*.js` 驗證 ES 語法，並以 Python `zipfile`、`Pillow`、`PyMuPDF` 嚴格解碼驗證 JS 產出的二進位 ZIP、24-bit BMP、Median-Cut PNG8（含透明通道）、PDF 1.4 與多版本 QR 矩陣。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **36/36 通過**（22.31s），靜態快取版本號已同步至 `litebox-shell-v13`。

---

## Stage 10：影音專業進階引擎（無損音訊剪輯／響度均衡／倍速、影片目標大小 VBV／旋轉／倍速／分鏡海報＋舊封裝壓縮修補）

- **時間**：2026-12-05 03:33 (+08:00)
- **備份分支**：`backup/stage-10-media-pro`
- **目標**：在維持 1C1G 單執行緒低載前提下，補齊音訊與影片日常高頻剪輯／壓縮需求，並修補潛在舊封裝影片壓縮 Bug。
- **核心變更**：
  1. **修補舊封裝影片壓縮 Bug（`app/converters/video_conv.py`）**：修正 `.avi`/`.flv`/`.3gp`/`.wmv`/`.ts` 選擇「僅壓縮」時 `is_compress` 變數於賦值前存取導致 `UnboundLocalError` 的隱藏缺陷，現已穩定自動升格輸出高相容 `.mp4`。
  2. **音訊無損剪輯、響度均衡與變速（`app/converters/audio_conv.py`, `static/local-engines.js`）**：
     - 新增 `copy` 預設（「無損剪輯／不重編碼（近零 CPU）」），同格式剪輯直接 `-c:a copy` 毫秒完成並支援失敗自動退回重編碼。
     - 新增 `audio_normalize`（單通 `dynaudnorm` 動態響度均衡）與 `audio_speed`（0.5x–2.0x `atempo` 原音高變速）。
     - 同步升級瀏覽器本地 `processAudioJobLocally`，轉 `.wav` 並啟用剪輯／音量均衡時一樣 100% 本地完成、不扣 VPS 額度。
  3. **影片目標大小 VBV、旋轉、倍速與 3×3 分鏡縮圖海報（`app/converters/video_conv.py`, `app/converters/__init__.py`）**：
     - 新增 `target_size_mb`（如 ≤ 8 MB Discord / ≤ 25 MB Email），採單通 VBV 碼率預算＋低碼率自適應縮放，免耗時雙通即可精準控檔。
     - 新增 `video_rotate`（90°/180°/270° 修正直拍倒置）、`video_speed`（0.5x–2.0x 慢動作／縮時，內建無聲影片防護避免 `-af` 報錯）。
     - 新增影片轉 `.jpg` 產出 3×3 分鏡九宮格縮圖海報（1200px 寬，單次掃描低耗能）。
  4. **前後端與測試串接（`app/main.py`, `static/app.js`, `tests/test_stage10_media_pro.py`）**：工作台補齊精簡控制項並同步快取版本至 `litebox-shell-v14`。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **38/38 通過**（23.72s）。

---

## Stage 11：PDF 瑞士刀工具箱 v2（加頁碼、逐頁轉圖 ZIP、無損抽原圖、DOCX/PPTX 抽圖與零額度體檢）

- **時間**：2026-12-05 03:36 (+08:00)
- **備份分支**：`backup/stage-11-pdf-toolkit-v2`
- **目標**：進一步榨乾既有零額外依賴的 PyMuPDF 與標準庫 `zipfile` 能力，在毫秒級、低記憶體消耗下補齊 5 項日常超高頻文件處理工具。
- **核心變更**：
  1. **零配額 PDF 結構體檢 API（`POST /api/pdf-tools/inspect`, `app/converters/pdf_tools.py`, `app/auth.py`）**：選取 PDF 後立即回傳總頁數、紙張尺寸（如 A4 直向）、是否含可選文字層、內嵌原圖數、作者／建立軟體中繼資料與加密狀態，檢視完即刻刪除暫存且不扣每日額度；同時於 `AuthManager` 新增通用有界速率限制 `check_rate_limit()` 防止濫用。
  2. **4 項新工具（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - `page_numbers`：底部左／中／右自動加頁碼（支援 `1 / N`、純數字、`第 1 頁 / 共 N 頁` 與自訂起始編號）。
     - `to_images_zip`：逐頁渲染並即時釋放 Pixmap，以零 CPU `ZIP_STORED` 打包最多 40 頁獨立 JPG/PNG/WebP（維持 ~20 MB 記憶體）。
     - `extract_images`：零重編碼抽離 PDF 所有內嵌原始點陣圖片（自動依 `xref` 去重）。
     - `extract_office_media`：零 CPU 從 `.docx` / `.pptx` 直接提取 `word/media/*` 與 `ppt/media/*` 原圖，內建 ZIP 炸彈與路徑穿越安全攔截。
  3. **快取版本同步與自動化測試（`tests/test_stage11_pdf_v2.py`）**：同步更新 `app.js?v=13` 與 `litebox-shell-v15`，完整驗證 5 項新工具與惡意路徑穿越 DOCX 防護。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **39/39 通過**。

---

## Stage 12：0% VPS CPU 本地百寶箱 v2（6 項擴增至 10 項離線實用工具）

- **時間**：2026-12-05 03:40 (+08:00)
- **備份分支**：`backup/stage-12-toolbox-v2`
- **目標**：零伺服器算力成本擴充日常超高頻開發與辦公工具，讓輕匣成為可離線使用的全能網頁工具台。
- **核心變更**：
  1. **純 JS 無 DOM 資料與文字引擎（`static/text-tools.js`）**：實作 RFC 4180 CSV 解析與序列化（支援 UTF-8 BOM、引號逗號、跳脫 `""`）、CSV ↔ JSON 雙向轉換、LCS 逐行文字差異比對器（前後相同行預剝離加速）、中英文字數／UTF-8 位元組統計、Web Crypto 拒絕取樣無偏差高強度密碼產生器與 HEX/RGB/HSL 色碼換算。
  2. **本地百寶箱擴充至 10 大離線工具（`static/toolbox.js`, `static/styles.css`）**：
     - **畫質即時對比（Squoosh-Lite）**：支援 WebP / JPG / AVIF / PNG8 調色盤即時調品質、尺寸與並排比較體積瘦身比例並一鍵下載。
     - **SVG 精簡與高倍率光柵化**：自動剝除 `<script>` / `on*` 並精簡體積，支援 1x–4x 輸出 PNG / WebP / JPG / 多尺寸 ICO。
     - **CSV ↔ JSON 與文字 Diff**：內建前 20 列即時表格預覽與綠／紅行級差異視圖。
     - **密碼・Unix 時間戳・色碼速查**：支援秒／毫秒 ↔ 臺北時間雙向轉換與即時密碼熵值強度徽章。
  3. **JSC 單元測試與快取同步（`tests/test_client_js_engines.py`, `static/sw.js`）**：新增 `test_js_text_tools_csv_diff_stats_password_and_color` 驗證全部純 JS 演算法，並同步靜態資源版本至 `litebox-shell-v16`。
- **驗證結果**：JSC 跨語言與靜態測試全數通過（0.59s），所有 JS 模組語法零錯誤。

---

## Stage 13：高質感 UX 升級（CSP 零閃爍深色模式、全視窗拖曳遮罩、偏好持久化與工作匣狀態篩選）

- **時間**：2026-12-05 03:41 (+08:00)
- **備份分支**：`backup/stage-13-ux-darkmode`
- **目標**：全面提升前後台日間／夜間操作質感、拖曳便利性與多檔工作流效率，且 100% 維持零外部依賴與嚴格 CSP。
- **核心變更**：
  1. **零閃爍三段式深色模式（`static/theme.js`, `static/styles.css`, `static/index.html`, `static/admin.html`）**：採用符合 `script-src 'self'` CSP 的極輕量外部同步腳本，於首幀繪製前即套用 `自動（跟隨系統）／深色／淺色` 主題與 `theme-color`，並精調深色卡片、Diff 視圖與表格對比度（QR 區塊維持白底確保掃描成功率）。
  2. **全視窗拖曳遮罩（`static/index.html`, `static/app.js`, `static/styles.css`）**：在主工作台任何位置拖入檔案皆會顯示清晰半透明提示遮罩，放開立即入列，並以深度計數器杜絕滑過子元件時閃爍。
  3. **偏好持久化與本地省流統計管理（`static/app.js`）**：自動記憶「閱後即焚」與「瀏覽器本地優先處理」開關狀態；點擊省流統計徽章可隨時歸零本機紀錄。
  4. **工作匣多狀態篩選條（`static/index.html`, `static/app.js`）**：2 筆以上任務自動顯示 `全部 / 進行中 / 已完成 / 本地零上傳 / 失敗／中止` 即時篩選計數膠囊。
  5. **快取版本與 JSC 驗證（`static/sw.js`, `tests/test_client_js_engines.py`）**：將 `theme.js` 納入 JSC 語法自動驗證並同步 PWA 快取至 `litebox-shell-v17`。
- **驗證結果**：18/18 測試通過（3.98s），全部 JS 模組語法與安全標頭零異常。

---

## Stage 14：企業級 1C1G 韌性、GZip 頻寬優化、版本化靜態快取與 SQLite 線上熱備份

- **時間**：2026-12-05 03:45 (+08:00)
- **備份分支**：`backup/stage-14-resilience-backup`
- **目標**：進一步降低低配 VPS 出站頻寬與 OOM 風險，並賦予網站擁有者無痛線上備份與運維監控能力。
- **核心變更**：
  1. **主動 OOM 記憶體壓力守衛（`app/system_health.py`, `app/main.py`）**：於 `POST /api/jobs` 與 `POST /api/pdf-tools` 入列前偵測容器／主機記憶體水位；偏高時先觸發 `gc.collect()` 即時回收，若仍達臨界（≥95% 或剩餘 <48 MB）則優雅回傳 HTTP `503`，杜絕 Linux OOM Killer 強殺服務。
  2. **GZip 壓縮、長效快取與零 Traceback 外洩（`app/main.py`）**：
     - 啟用 `GZipMiddleware(minimum_size=1024, compresslevel=5)`，節省 70–80% JS/CSS/JSON 出站流量。
     - 版本化 `/static/*?v=...` 套用 `public, max-age=31536000, immutable`；`/api/admin/*` 與管理端強制 `no-store`；根頁面與 SW 採 `no-cache`。
     - 新增全域未預期例外處理器，僅記錄於伺服器端日誌並回傳統一繁中錯誤 JSON。
  3. **SQLite WAL 線上原子熱備份、設定匯出還原與 7 日趨勢（`app/db.py`, `app/runtime_config.py`, `app/main.py`, `static/admin.html`, `static/admin.js`）**：
     - `GET /api/admin/db/backup`：透過 `sqlite3.Connection.backup()` 產出 WAL 一致性 `.db` 快照下載並於傳輸完成後立刻清除暫存。
     - `GET /api/admin/settings/export`（嚴格不匯出明文 `llm_api_key`）與 `POST /api/admin/settings/reset-defaults`（預設保留加密金鑰）。
     - `GET /api/admin/usage/trend?days=7`：直接彙總既有 `daily_usage` 渲染管理端 7 日長條趨勢圖，並全數寫入審計日誌。
  4. **自動化驗證（`tests/test_stage14_resilience.py`）**：完整測試 GZip、快取標頭、模擬 97% OOM 守衛、SQLite 熱備份還原讀取、金鑰零外洩匯出與 7 日趨勢 API。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **42/42 通過**。

---

## Stage 15：對抗性模糊測試、高併發競態壓測與 3 項真實缺陷獵捕修補

- **時間**：2026-12-05 03:47 (+08:00)
- **備份分支**：`backup/stage-15-fuzz-hardening`
- **目標**：模擬惡意攻擊與極端邊界輸入主動攻防，實戰找出潛在資安與崩潰弱點並徹底修補。
- **發現並修補的 3 項真實缺陷**：
  1. **Windows 反斜線路徑穿越與超長 UTF-8 位元組（`app/storage.py::sanitize_filename`）**：POSIX 上 `Path.name` 未先正規化反斜線 `\`，導致 `..\..\windows\win.txt` 殘留 `..`；現已雙斜線正規化、循環消除 `..`、剔除 Null Byte，並改依 UTF-8 位元組（≤ 150 bytes）安全截斷以杜絕多字節 Emoji 觸發 Linux ext4 `ENAMETOOLONG`。
  2. **SVG 清理遺漏 `javascript:` / `data:text/html` 連結向量（`static/local-engines.js::sanitizeSvgText`）**：補齊剝除 `(?:xlink:)?href="javascript:..."`、`vbscript:`、`data:text/html` 及 `<iframe>`/`<object>`/`<embed>` 標籤。
  3. **SVG 光柵化倍率參數鍵名不一致（`static/local-engines.js::renderSvgFileToCanvas`）**：修正同時相容 `options.svgScale` 與 `options.scale`，使百寶箱 1x–4x 高清光柵化倍率確實生效。
- **壓測與模糊測試覆蓋（`tests/test_stage15_fuzz_and_races.py`）**：
  - 20 執行緒同時撞擊每日 3 次配額（精準僅 3 成功、17 攔截）；10 執行緒同時搶單次邀請碼（精準僅 1 成功、9 拒絕）。
  - 偽造／竄改 Cookie、SQLi 注入載荷、0-byte 空檔、截斷損毀 PDF/PNG/JPG/MP4/偽 DOCX、路徑穿越／Null Byte／超長 Emoji 檔名、惡意指令注入剪輯字串與異常頁碼。
  - JavaScriptCore 壓測 1×1 全透明畫布 BMP/PNG8、4-byte Emoji 於 QR/ZIP/Diff/字數統計、空 CSV/Diff 與 SVG XSS 過濾。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **45/45 通過**，快取版本同步至 `litebox-shell-v18`。

---

## Stage 16：0% VPS CPU 影像進階本地工具（隱私馬賽克打碼、社群比例裁切、IG 3×3 九宮格 ZIP 與主色調色卡）

- **時間**：2026-12-05 03:49 (+08:00)
- **備份分支**：`backup/stage-16-mosaic-crop-palette`
- **目標**：將日常最敏感（證件／截圖個資遮蔽）與最高頻（社群圖片裁切、九宮格切圖、取色）影像需求 100% 留在瀏覽器完成，消耗 0% VPS 算力且絕不上傳原圖。
- **核心變更**：
  1. **純 JS 無 DOM 影像演算法（`static/local-engines.js`）**：新增 `pixelateRgbaRect`（原地區塊平均馬賽克與實心遮條，零額外大陣列分配）、`computeAspectCropRect`（精準比例＋偏移百分比裁切）、`extractDominantPaletteFromRgba`（快速量化抽取去重品牌主色調 6 色）。
  2. **本地百寶箱升級至 12 項工具（`static/toolbox.js`）**：
     - **隱私馬賽克打碼器**：支援滑鼠與觸控（Pointer Capture）即時框選打碼／實心遮條、格度可調（6–36px）、多步復原／還原與 PNG/JPG/WebP 匯出。
     - **社群比例裁切・IG 3×3 九宮格 ZIP・主色調色卡**：一鍵切換 `1:1` / `16:9` / `9:16` / `4:3` / `3:4` 並即時微調水平／垂直位置，可單張下載或直接於本地切出 9 格以 `buildZipStoredBlob` 打包 ZIP；同時顯示可點擊複製 HEX 的主色調色卡。
  3. **JSC 自動化實測與快取同步（`tests/test_client_js_engines.py`, `static/sw.js`）**：新增 `test_js_stage16_mosaic_crop_and_palette_extractor` 驗證像素平均精準度、遮條與裁切座標，並同步靜態資源版本至 `litebox-shell-v19`。
- **驗證結果**：7/7 測試通過（1.19s），所有 JS 模組語法零錯誤。

---

## Stage 17：PDF 瑞士刀工具箱 v3（多頁合一向量講義縮印、自動移除空白頁、無損切白邊與灰階省墨列印）

- **時間**：2026-12-05 03:51 (+08:00)
- **備份分支**：`backup/stage-17-pdf-toolkit-v3`
- **目標**：零額外依賴擴充至 17 項 PDF／Office 工具，滿足學生講義縮印、掃描檔自動去白頁、平板切邊閱讀與省墨黑白列印需求。
- **核心變更**：
  1. **4 項純 PyMuPDF 低載新工具（`app/converters/pdf_tools.py`, `app/main.py`）**：
     - `nup`：透過 `show_pdf_page` 向量縮印 2合1（A4 橫向）、4合1（A4 直向 2×2）與 6合1（A4 橫向 3×2），畫質 100% 無損清晰。
     - `remove_blank`：先檢文字再以 36 DPI 灰階抽樣（單頁僅 ~10 KB 記憶體）偵測非白像素低於 0.4% 的全白掃描頁並自動刪除（全白檔案友善攔截）。
     - `crop_margins`：彙整文字區塊、圖片外框與非背景向量繪圖計算緊密外框並無損調整 `CropBox`。
     - `grayscale`：逐頁渲染 `csGRAY` 並即刻釋放 Pixmap，產出黑白省墨 PDF（上限 60 頁保護 1C1G）。
  2. **前後端整合與實測（`static/index.html`, `static/app.js`, `static/sw.js`, `tests/test_stage17_pdf_v3.py`）**：補齊工具卡片與版型選單，同步快取至 `litebox-shell-v20`，並以 PyMuPDF＋Pillow 實測驗證向量保留、頁數減少、CropBox 縮小與像素純灰階。
- **驗證結果**：8/8 測試通過（1.75s）。

---

## Stage 18：0% VPS CPU 純 JS LZW 動態 GIF89a 編碼器與字幕檔（SRT/VTT/LRC）互轉調軸引擎

- **時間**：2026-12-05 03:54 (+08:00)
- **備份分支**：`backup/stage-18-local-gif-subtitles`
- **目標**：進一步把動圖製作與字幕處理完全留在瀏覽器端執行（0% VPS CPU／頻寬），零第三方套件打造標準 GIF89a 動畫編碼器。
- **核心變更**：
  1. **純 JS 無依賴 GIF89a LZW 動畫編碼器（`static/gif-encoder.js`）**：內建 6×7×6 感知全局調色盤＋4×4 Bayer 有序抖動＋定長雜湊表加速變長 LZW（9–12 bit 自動重置字典）＋`NETSCAPE2.0` 無限循環與逐幀延遲擴充。
  2. **主工作台圖片轉 `.gif` 本地分流（`static/local-engines.js`, `static/app.js`）**：透過依賴注入讓靜態圖片轉 `.gif` 亦 100% 於瀏覽器端完成。
  3. **純 JS 字幕轉檔與時間軸平移引擎（`static/text-tools.js`）**：支援自動偵測並解析 `.srt` / `.vtt` (WebVTT) / `.lrc`（歌詞），提供精準毫秒平移（正數延後／負數提前且下限夾 0）與互轉為 SRT / VTT / LRC / 純文字逐字稿。
  4. **本地百寶箱升級至 14 項零算力工具（`static/toolbox.js`, `static/sw.js`）**：新增「動態 GIF 製作器」（支援 2–30 張連拍照片或本地短片自動抽幀編碼）與「字幕轉檔與調軸」，並同步 PWA 快取至 `litebox-shell-v21`。
  5. **JavaScriptCore → Pillow 跨語言逐幀實測（`tests/test_client_js_engines.py`）**：實測純 JS 編碼的 3 幀動態 GIF 經由 Python Pillow 完整解碼驗證 `is_animated`、幀數、每幀 RGB 像素與延遲毫秒數 100% 精準。
- **驗證結果**：`tests/test_client_js_engines.py` 5/5 通過（0.19s）。

---

## Stage 19：0% VPS CPU 瀏覽器端 ZIP 安全檢視／解壓／打包與批次圖片浮水印壓縮工作流

- **時間**：2026-12-05 03:55 (+08:00)
- **備份分支**：`backup/stage-19-local-zip-batch`
- **目標**：在後端嚴守 `POST /api/jobs` 拒收 `.zip`（HTTP 400）保護 1C1G 硬碟的紅線下，改於瀏覽器端提供安全、零上傳的 ZIP 檢視／解壓／打包與 40 張批次圖片處理工作流。
- **核心變更**：
  1. **純 JS 零依賴 ZIP 檢視與選擇性解壓引擎（`static/zip-reader.js`）**：手寫標準 EOCD／中央目錄／本機標頭解析器，支援 `STORE (0)` 與瀏覽器原生 `DecompressionStream('deflate-raw')` (`DEFLATE (8)`)、UTF-8 繁中檔名、路徑穿越淨化，並內建膨脹比（> 120x）與超大容量（> 256 MB）壓縮炸彈攔截機制。
  2. **本地百寶箱升級至 16 項工具（`static/toolbox.js`, `static/sw.js`）**：
     - **批次壓縮／浮水印 ZIP**：一次選最多 40 張照片，統一縮放、轉 WebP/JPG/PNG8、批次加浮水印與流水號命名，直接打包單一 ZIP 下載（0% VPS 算力／頻寬）。
     - **ZIP 安全檢視與打包**：免解壓即時預覽 ZIP 內容清單與壓縮膨脹比、按需抽出單檔，並支援多檔直接本地打包 UTF-8 ZIP。
  3. **Python → JavaScriptCore 跨語言測試（`tests/test_client_js_engines.py`）**：由 Python `zipfile` 建構含繁中路徑、路徑穿越與 10 MB 高膨脹比炸彈的 ZIP，驗證 `zip-reader.js` 正確解壓並精準攔截高膨脹項目；同步快取至 `litebox-shell-v22`。
- **驗證結果**：8/8 測試通過（0.65s），後端 `test_reject_excluded_formats` 紅線完整保留。

---

## Stage 20：深度資安速率限制、審計日誌搜尋篩選、`litebox check` 1C1G 健康診斷與實測基準

- **時間**：2026-12-05 03:58 (+08:00)
- **備份分支**：`backup/stage-20-audit-cli-bench`
- **目標**：全面檢視高風險端點速率限制、升級管理端審計日誌查詢與 CLI 健康自檢，並以真實數據驗證 1C1G 待機記憶體與零孤兒暫存不變量。
- **核心變更**：
  1. **高敏端點速率限制補強與密碼變更審計（`app/main.py`）**：為 `POST /api/auth/change-password`（5 分鐘 10 次防爆破舊密碼並寫入 `password_changed` 審計紀錄）、`POST /api/jobs/download-batch`（每分鐘 30 次）與 `POST /api/storage/purge`（每分鐘 20 次）加上有界速率限制。
  2. **審計日誌關鍵字與事件類型篩選（`app/db.py`, `app/main.py`, `static/admin.html`, `static/admin.js`）**：`GET /api/admin/audit` 新增參數化 `q` 與 `action` 篩選條件，管理端支援即時防抖關鍵字搜尋與下拉分類過濾（`admin.js?v=6`）。
  3. **`litebox check` 1C1G 深度自檢升級（`app/cli.py`）**：即時回報主行程 RSS、OCR 記憶體隔離狀態、系統／容器記憶體概況、可用磁碟空間與 SQLite 主檔／WAL 大小。
  4. **實測基準與自動化驗證（`tests/test_stage20_audit_and_bench.py`）**：實測主行程待機 RSS **48.2 MB**（優於原 55 MB 紅線）、OCR 100% 獨立隔離、清空暫存後零孤兒目錄殘留、改密第 11 次精準回 `429`。
- **驗證結果**：`tests/test_stage20_audit_and_bench.py` 2/2 與 `uv run litebox check` 全數通過。

---

## Stage 21：動態 GIF↔WebP 逐幀保留、Big5/UTF-8 寬表格 CSV→PDF 與 Docker 1C1G 生產級調優

- **時間**：2026-12-05 04:00 (+08:00)
- **備份分支**：`backup/stage-21-anim-csv-docker`
- **目標**：修復動圖轉換遺失動畫幀的體驗痛點、升級 CSV 轉 PDF 表格排版品質，並強化 Linux 容器長期運行記憶體抗碎片能力。
- **核心變更**：
  1. **動態圖片逐幀無損保留（`app/converters/image_conv.py`, `static/app.js`）**：偵測多幀動態 GIF / 動態 WebP，透過 `ImageSequence` 完整保留每幀動畫、延遲時間、循環與旋轉縮放（安全上限 180 幀並依比例調整影格間隔以維持播放速度）；前端同步將 `.gif → .webp/.gif` 導向伺服器動畫管線，避免瀏覽器 Canvas 僅擷取首幀。
  2. **CSV 表格化 A4 PDF 引擎（`app/converters/doc_conv.py`）**：實作 `_render_csv_table_to_pdf`，超過 5 欄自動切換橫向 A4，具淡藍表頭底色、跨頁自動重複表頭與斑馬紋格線，並完整相容臺灣 Windows Excel Big5 (CP950) 與 UTF-8 繁中。
  3. **Docker 1C1G 生產調優與安全強化（`Dockerfile`, `docker-compose.yml`）**：加入 `MALLOC_ARENA_MAX=2`（大幅抑制 glibc 長期運行記憶體碎片膨脹）、`OMP_NUM_THREADS=1`、`OPENBLAS_NUM_THREADS=1`、`ORT_INTRA_OP_NUM_THREADS=1` 及 `security_opt: [no-new-privileges:true]`。
  4. **自動化驗證與快取同步（`tests/test_stage21_anim_csv_docker.py`, `static/sw.js`）**：同步快取至 `litebox-shell-v23`，實測動態 4 幀 GIF↔WebP 互轉（含旋轉）、45 列 Big5 7 欄 CSV 跨頁重複表頭 PDF 與 Docker 安全不變量。
- **驗證結果**：`.venv/bin/pytest -v tests/` 全部 **53/53 通過**。

---

## Stage 22：0% VPS CPU 證件照 4×6 沖印排版器與瀏覽器本地語音錄音機

- **時間**：2026-12-05 04:02 (+08:00)
- **備份分支**：`backup/stage-22-idphoto-mic-recorder`
- **目標**：將極高隱私敏感度的證件大頭照排版與語音錄製完全留在瀏覽器端執行（0% VPS 算力／頻寬、檔案絕不離機）。
- **核心變更**：
  1. **證件照 300 DPI 4×6 沖印排版幾何引擎（`static/local-engines.js`, `static/toolbox.js`）**：內建臺灣 2 吋身分證／護照（35×45mm・8 張）、2 吋半身照（42×47mm・6 張）、1 吋證件照（28×35mm・10 張）與美簽 50×50mm（6 張）規格，自動計算無重疊置中座標並可加虛線剪裁格線，同時支援下載單張數位檔與 300 DPI 1800×1200 超商 4×6 沖印版。
  2. **本地即時語音錄音機（`static/toolbox.js`, `app/main.py`）**：結合 `MediaRecorder` 與 Web Audio `AnalyserNode` 即時音量表，錄畢自動於本機轉存 16-bit PCM `.WAV`；同步將 `Permissions-Policy` 調整為 `microphone=(self)`（其餘 `camera=(), geolocation=()` 維持全面封鎖），確保安全同源麥克風授權。
  3. **JSC 幾何無重疊驗證與快取同步（`tests/test_client_js_engines.py`, `static/sw.js`）**：驗證全部 4 種證件照規格於 1800×1200 相紙上零越界、零重疊；本地零算力百寶箱擴充至 **18 項工具**，快取同步至 `litebox-shell-v24`。
- **驗證結果**：12/12 測試通過（2.26s）。

---

## Stage 23：PDF 瑞士刀工具箱 v4（合併自動分檔書籤 TOC、AES-256 禁印禁複製權限與雙檔文字差異比對）

- **時間**：2026-12-05 04:04 (+08:00)
- **備份分支**：`backup/stage-23-pdf-toolkit-v4`
- **目標**：進一步提升商業合約／論文審閱與合輯整理的實用性，零額外依賴擴充至 18 項 PDF／Office 工具。
- **核心變更**：
  1. **合併 PDF 自動建立分檔書籤目錄（`app/converters/pdf_tools.py::_tool_merge`）**：自動依上傳檔名建立一級章節書籤，並保留原本各檔子書籤自動縮排一階。
  2. **AES-256 加密細緻權限控制（`app/converters/pdf_tools.py::_tool_encrypt`, `app/main.py`）**：支援選擇性停用「允許列印」與「允許複製文字」，並自動分離 `owner_pw` 確保檢視器確實執行權限保護。
  3. **雙份 PDF 逐頁文字差異對照報告（`compare_diff`）**：透過 PyMuPDF 與標準庫 `difflib.unified_diff` 產出繁中結構化 `.txt` 差異報告（標註變動頁數與每行 `+`/`-` 增刪，上限 200 頁保護 1C1G）。
  4. **前後端整合與實測（`static/index.html`, `static/app.js`, `static/sw.js`, `tests/test_stage23_pdf_v4.py`）**：同步快取至 `litebox-shell-v25`，完整實測書籤 TOC、禁止列印／複製權限位元與雙檔差異報告。
- **驗證結果**：12/12 測試通過（1.96s）。

---

## Stage 24：結構化繁中 HTML→PDF 排版引擎、PDF/OOXML 壓縮即時進度與智慧省 CPU 封裝

- **時間**：2026-12-05 04:06 (+08:00)
- **備份分支**：`backup/stage-24-doc-engine-pro`
- **目標**：全面提升繁中網頁檔轉 PDF 的專業排版品質，並為文件壓縮管線補齊逐頁進度、即時中止與低 CPU 重封裝最佳化。
- **核心變更**：
  1. **結構化繁中 HTML → PDF 排版引擎（`app/converters/doc_conv.py`）**：實作 `_HtmlBlockParser` 與 `_render_structured_html_to_pdf`，完整呈現 `<h1>`–`<h3>` 標題層級（含主標題鈷藍底線）、項目符號清單 `<li>`、鈷藍左線引用區塊 `<blockquote>`、`<hr>` 分隔線與帶淡藍表頭＋斑馬紋的 `<table>` 原生格線表格。
  2. **PDF 與 OOXML 壓縮即時進度＋中止支援（`app/converters/doc_conv.py`）**：於 `_compress_pdf_pymupdf` 與 `_compress_ooxml` 逐頁／逐項更新 `job.progress_pct` / `progress_detail` 並監聽 `job.is_cancelled()`。
  3. **OOXML 智慧壓縮層級（`app/converters/doc_conv.py`）**：重封裝 `ZipInfo` 時對 XML／文字使用 `DEFLATED level 9`、對已壓縮圖片媒體改用 `ZIP_STORED`，節省 1C1G 無效重複壓縮 CPU。
  4. **自動化驗證（`tests/test_stage24_doc_engine.py`）**：驗證 HTML 結構向量繪圖與防 XSS 剔除、DOCX 壓縮後體積縮減、ZIP 完整性與分層壓縮類型。
- **驗證結果**：7/7 測試通過（2.35s）。

---

## Stage 25：PWA 快捷啟動捷徑、全域鍵盤快捷鍵系統與失敗上傳一鍵重試

- **時間**：2026-12-05 04:07 (+08:00)
- **備份分支**：`backup/stage-25-pwa-shortcuts-kbd`
- **目標**：進一步打磨桌面與 PWA 操作手感，提升批次處理與故障恢復效率，完全零後端額外開銷。
- **核心變更**：
  1. **PWA 桌面捷徑與 `?tab=` 深度連結（`static/manifest.json`, `static/app.js`）**：於 `manifest.json` 加入 4 項常用快捷入口（PDF 瑞士刀、18 項本地百寶箱、影片轉換壓縮、照片瘦身），啟動時自動依 URL `?tab=` 切至目標分頁。
  2. **全域鍵盤快捷鍵與說明彈窗（`static/index.html`, `static/app.js`）**：支援 `1–7` 切分頁、`O` 快速選檔、`Ctrl/⌘+Enter` 開始處理、`D` 循環深淺主題、`?` 開啟快捷鍵清單與 `Esc` 關閉所有彈窗（輸入框聚焦時自動靜默防誤觸）。
  3. **失敗上傳一鍵重試與複製錯誤（`static/app.js`）**：保留待處理項目快照，若因短暫斷線或 503 保護導致上傳失敗，點擊「重試」即可立即退回待處理佇列免重選檔與設定；所有失敗卡片同步提供「複製錯誤」按鈕。
  4. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v26`。
- **驗證結果**：8/8 測試與 `manifest.json` 驗證全數通過（0.64s）。

---

## Stage 26：營運級觀測性、SQLite 完整性體檢與 Graceful Shutdown 防殭屍進程

- **時間**：2026-12-05 04:11 (+08:00)
- **備份分支**：`backup/stage-26-ops-resilience`
- **目標**：強化 1C1G VPS 長期營運與重啟時的安全性、可追蹤性與進程回收保證，徹底杜絕子行程殘留。
- **核心變更**：
  1. **請求追蹤碼 `X-Request-ID`（`app/main.py`）**：每個回應皆附加經正規驗證（防 CRLF／標頭注入）或自動生成的 12 碼追蹤編號，並同步帶入全域 500 錯誤回覆便於排錯。
  2. **SQLite 完整性檢查與關機 WAL Checkpoint（`app/db.py`, `app/main.py`, `app/cli.py`）**：新增 `db.quick_check()`（`PRAGMA quick_check`），於啟動、`/api/health` 與 `litebox check` 自動體檢；異常時 `/api/health` 回傳 `503`，關機自動執行 `db.checkpoint_wal()`。
  3. **Graceful Shutdown 防殭屍回收（`app/queue_manager.py`）**：`stop()` 關機時立刻對執行中子行程群組送出 `os.killpg(..., SIGKILL)` 並呼叫 `proc.wait(timeout=0.5)` 即時回收避免 `<defunct>` 殭屍進程，同時退還所有仍在排隊中的任務配額與清理暫存目錄。
  4. **自動化驗證（`tests/test_stage26_ops_resilience.py`）**：實測子行程殺除與零殭屍殘留、排隊任務退額、追蹤碼消毒與健康檢查權限分級。
- **驗證結果**：全套 58/58 測試通過（27.82s），`litebox check` 實測主行程 RSS 49.2 MB、OCR 記憶體隔離正常、資料庫健康。

---

## Stage 27：1C1G 長時零記憶體洩漏上限、擴充檔頭安全檢驗與自動化架構守衛套件

- **時間**：2026-12-05 04:14 (+08:00)
- **備份分支**：`backup/stage-27-endurance-and-guards`
- **目標**：杜絕 24/7 長時營運下的記憶體字典緩慢增長、提前零算力攔截偽裝多媒體檔案，並建立永久自動化安全與快取版本守衛測試。
- **核心變更**：
  1. **O(1) 有界任務元資料回收（`app/queue_manager.py`）**：升級 `_prune_old_metadata(keep_max=60, hard_max=240)`，即時將逾時 `done`/`error` 任務標記為 `expired` 並清理暫存目錄，同時加入 `240` 硬上限淘汰最舊非活躍紀錄，確保極端暴量衝擊下記憶體永不外溢。
  2. **擴充檔頭魔術位元驗證（`app/storage.py`）**：在既有 PDF／OOXML／PNG／JPG／GIF 之外，新增 `webp`、`bmp`、`wav`、`flac`、`ogg`、`webm`、`mkv`、`mp4`、`m4a`、`mov`、`heic`、`avif` 檔頭驗證（僅讀前 1 KB），於進入 Pillow／FFmpeg 之前就零算力攔截偽造與損毀檔。
  3. **永久架構守衛與耐久測試（`tests/test_stage27_endurance_and_guards.py`）**：
     - 靜態掃描 `index.html`、`admin.html`、`sw.js` 與全體 JS，嚴格保證零內嵌 `<script>` 且所有 `?v=N` 與 `SHELL_ASSETS` 100% 同步；
     - 程式化遍歷 `app.routes` 內所有 `/api/admin/*` 路由，逐一驗證皆具 `require_admin` 依賴並拒絕訪客與普通會員；
     - 驗證 320 筆任務衝擊下記憶體硬頂收斂，並連發 12 筆真實混合轉檔＋一鍵清空確認零目錄殘留。
- **驗證結果**：全套 62/62 測試通過（28.42s）。

---

## Stage 28：圖片指定體積上限壓縮（前後端雙引擎）＋零算力百寶箱擴充至 20 項（截圖美化框、多圖拼圖合成）

- **時間**：2026-12-05 04:18 (+08:00)
- **備份分支**：`backup/stage-28-target-kb-mockup-collage`
- **目標**：解決政府報稅／證件照／表單常見的「單檔須小於 200 KB／500 KB／1 MB」痛點（優先於瀏覽器端零耗能完成），並擴充本地視覺創作工具至 20 項。
- **核心變更**：
  1. **圖片指定體積上限壓縮 `target_kb`（`app/converters/image_conv.py`, `app/main.py`, `static/local-engines.js`, `static/app.js`）**：
     - 實作前後端雙引擎二分搜尋畫質壓縮（最多 6 輪收斂，若最低品質仍超標自動溫和 `0.78×` 等比微縮），支援 `JPG / WebP / AVIF`；
     - 瀏覽器可直解格式（PNG/JPG/WebP/BMP）直接在用戶端 `encodeCanvasToTargetKb` 完成（0% VPS CPU），HEIC／伺服器模式則由後端 `_save_to_target_kb` 處理。
  2. **本地零算力百寶箱升級 20 項（`static/toolbox.js`, `static/local-engines.js`, `static/manifest.json`）**：
     - **#19 截圖美化框（Mockup Framer）**：6 款精選漸層／極簡／暗夜背景、可調外距與圓角、柔化陰影、選配 macOS 視窗列，即時 Canvas 預覽匯出 PNG/WebP/JPG；
     - **#20 多圖拼圖合成器（Photo Collage）**：支援 2–4 張照片自動智慧套用 `2×1`、`1×2`、`2×2`、`3×1`、`1×3` 版型、置中無變形裁切、可調間距／圓角／底色並匯出 JPG/PNG。
  3. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v27`（`app.js?v=25`, `local-engines.js?v=8`, `toolbox.js?v=9`）。
  4. **自動化驗證（`tests/test_stage28_target_kb_and_visual_tools.py`）**：實測高頻雜訊照片壓縮嚴格達標 `≤ 60 KB` / `≤ 50 KB`，並於 JSC 驗證美化框、5 種拼圖零重疊與本地二分收斂。
- **驗證結果**：13/13 測試通過（2.33s），快取守衛與全體 JS 語法全數通過。

---

## Stage 29：影音實戰升級（影片社群比例裁切 9:16/1:1、音訊淡入淡出與增益、瀏覽器端自動去前後靜音）

- **時間**：2026-12-05 04:21 (+08:00)
- **備份分支**：`backup/stage-29-media-aspect-fade-silence`
- **目標**：以近零額外 CPU 濾鏡強化影音創作實戰力（直式短影音／IG 正方形裁切、Podcast 淡入淡出與音量增益），並將音訊去前後靜音完全下放至用戶端 Web Audio 零算力執行。
- **核心變更**：
  1. **影片社群比例自動置中裁切（`app/converters/video_conv.py`, `app/main.py`, `static/app.js`）**：新增 `video_aspect`（`9:16` 直式短影音、`1:1` 社群正方形、`16:9` 寬螢幕、`4:3`），透過 `trunc(.../2)*2` 保證偶數解析度相容 x264，同步支援 MP4/MOV/MKV/WebM/GIF/WebP 輸出並自動停用 `remux` 避免靜默略過。
  2. **音訊淡入淡出與音量增益（`app/converters/audio_conv.py`, `app/main.py`, `static/app.js`）**：新增 `audio_fade`（`0–10s` 自動偵測片長套用 `afade` 淡入＋淡出）與 `audio_gain_db`（`-20 ~ +20 dB` 增益濾鏡），與現有單核低載管線無縫整合。
  3. **瀏覽器端純 JS 自動切除前後靜音（`static/local-engines.js`, `static/toolbox.js`）**：新增零 DOM 可測演算法 `findNonSilentRange`（預設 `-38 dB` 門檻＋`60ms` 緩衝、全靜音自動防呆），整合進 `processAudioToWavLocally` 與百寶箱「音訊波形剪輯」勾選項目（0% VPS CPU）。
  4. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v28`（`app.js?v=26`, `local-engines.js?v=9`, `toolbox.js?v=10`）。
  5. **自動化驗證（`tests/test_stage29_media_aspect_fade_silence.py`）**：透過真實 FFmpeg 編碼驗證 9:16／1:1 解析度比例、淡入淡出與增益，並於 JSC 驗證去前後靜音演算法。
- **驗證結果**：17/17 測試通過（3.44s）。

---

## Stage 30：PDF 瑞士刀 20 項（騎馬釘小冊子、純文字提取）＋零算力百寶箱 21 項（JWT / URL / Cron / Regex）

- **時間**：2026-12-05 04:24 (+08:00)
- **備份分支**：`backup/stage-30-pdf-booklet-devkit`
- **目標**：補齊辦公室雙面印刷與 AI 前處理高頻需求（騎馬釘小冊子拼版、PDF 純文字提取），並在瀏覽器端零耗能百寶箱新增常用開發與營運工具。
- **核心變更**：
  1. **PDF 瑞士刀擴充至 20 項（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - **#19 `booklet`（騎馬釘小冊子拼版）**：自動補齊 4 的倍數頁，依 `(M,1) / (2,M-1)…` 雙面短邊翻轉順序排入橫向 A4 並繪製中央摺線，100% 純向量零光柵化；
     - **#20 `flatten_text`（純文字全文提取 `.txt`）**：逐頁匯出乾淨 UTF-8 文字稿（支援頁碼篩選），便於 AI 摘要或翻譯。
  2. **本地零算力百寶箱擴充至 21 項（`static/text-tools.js`, `static/toolbox.js`, `static/manifest.json`）**：
     - 新增純 JS 無 DOM 離線引擎 `decodeJwtLocal`（含繁中 UTF-8 Base64URL 解碼與過期判定）、`parseUrlQuery`（RFC 3986＋UTF-8 參數解析）、`explainCronZh`（標準 5 欄 Cron 繁中語意解釋）、`safeTestRegex`（附 50K 字元與零寬防無窮迴圈保護），整合至第 21 項「JWT・URL・Cron・Regex」分頁（0% VPS CPU）。
  3. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v29`（`app.js?v=27`, `toolbox.js?v=11`, `text-tools.js?v=3`）。
  4. **自動化驗證（`tests/test_stage30_pdf_booklet_and_devkit.py`）**：實測 5 頁 PDF 騎馬釘精準補白為 4 面並驗證每面頁序、頁碼篩選純文字提取，以及 JSC 驗證 4 項開發者引擎。
- **驗證結果**：15/15 測試通過（2.04s）。

---

## Stage 31：管理控制台營運神器（SQLite VACUUM 壓實、防公式注入審計 CSV 匯出、脫敏系統診斷包）

- **時間**：2026-12-05 04:26 (+08:00)
- **備份分支**：`backup/stage-31-admin-ops-tools`
- **目標**：補齊站長在 1C1G VPS 長期維運必備的資料庫壓實維護、稽核紀錄匯出與一鍵脫敏診斷工具，全面維持 `require_admin` 權限與零重依賴。
- **核心變更**：
  1. **SQLite 壓實與查詢最佳化（`app/db.py`, `app/main.py`）**：新增 `db.optimize_and_vacuum()` 與 `POST /api/admin/db/optimize`，交易外執行 `PRAGMA optimize`、`wal_checkpoint(TRUNCATE)`、`VACUUM` 與 `quick_check`，回報壓實前後位元組與回收空間。
  2. **審計日誌防公式注入 CSV 匯出（`app/main.py`）**：新增 `GET /api/admin/audit/export`（同步套用關鍵字與事件篩選、輸出 UTF-8 BOM 與 `Cache-Control: no-store`），並以 `_csv_safe_cell()` 中和 `= + - @` 開頭的試算表公式注入風險。
  3. **一鍵脫敏系統診斷包（`app/main.py`）**：新增 `GET /api/admin/diagnostics`，彙整版本、DB 體檢與 WAL 體積、1C1G 記憶體／負載、可用引擎、佇列與統計計數（絕不輸出任何密碼與 API Key）。
  4. **管理後台介面整合（`static/admin.html`, `static/admin.js?v=7`）**：於總覽區加入「壓實最佳化資料庫」、「複製診斷報告」按鈕，於日誌分頁加入「匯出 CSV」與新增事件類型篩選。
  5. **自動化驗證（`tests/test_stage31_admin_ops_tools.py`）**：實測訪客與會員 403 攔截、`VACUUM` 完整性、`=CMD` 公式注入中和及診斷包脫敏。
- **驗證結果**：12/12 測試通過（1.35s）。

---

## Stage 32：本地零算力百寶箱擴充至 23 項（安全 Markdown 預覽匯出＋Favicon 全套圖示 ZIP 生成器）

- **時間**：2026-12-05 04:28 (+08:00)
- **備份分支**：`backup/stage-32-markdown-favicon-kit`
- **目標**：進一步擴充高頻開發與寫作工具，全程 100% 於瀏覽器端完成（0% VPS CPU、零上傳），同時嚴格維持後端 `/api/jobs` 拒絕 `.md`/`.zip` 的產品不變量。
- **核心變更**：
  1. **#22 離線 Markdown 安全預覽與獨立列印 HTML 匯出器（`static/text-tools.js`, `static/toolbox.js`）**：手寫零依賴防 XSS 轉換器 `renderMarkdownSafeHtml`（支援標題、圍欄程式碼、引用、表格、清單、含括號網址，嚴格轉義原始 HTML 與攔截 `javascript:` 協議），支援即時雙欄預覽與下載含列印樣式的獨立 `.html`。
  2. **#23 網站 Favicon 全套圖示包 ZIP 生成器（`static/text-tools.js`, `static/toolbox.js`）**：載入單張 Logo（PNG/JPG/WebP/SVG）並選擇方形／App 圓角／圓形遮罩，一鍵於本地打包輸出 `favicon.ico`、16/32/180/192/512 PNG、`site.webmanifest` 與 `head-snippet.html`（共 8 檔）。
  3. **快取版本同步（`static/sw.js`, `static/manifest.json`）**：更新至 `litebox-shell-v30`（`app.js?v=28`, `toolbox.js?v=12`, `text-tools.js?v=4`）。
  4. **自動化驗證（`tests/test_stage32_markdown_and_favicon.py`）**：於 JSC 驗證 XSS 攻擊向量完全中和、括號網址配對與 Favicon manifest 結構，並驗證後端 `/api/jobs` 仍嚴格以 400 拒絕 `.md`/`.zip`。
- **驗證結果**：13/13 測試通過（1.33s）。

---

## Stage 33：批次打包 1C1G 磁碟保護、跨使用者隱私全端點稽核與 23＋20 項工具即時分類搜尋

- **時間**：2026-12-05 04:31 (+08:00)
- **備份分支**：`backup/stage-33-privacy-disk-ux-filters`
- **目標**：修補批次打包下載寫入暫存 ZIP 前缺少磁碟容量檢查的 1C1G 風險，建立永久跨使用者隱私隔離測試，並解決 23 項百寶箱與 20 項 PDF 工具快速檢索體驗。
- **核心變更**：
  1. **1C1G 批次打包容量與上限閘道（`app/main.py`）**：`POST /api/jobs/download-batch` 寫入暫存 ZIP 前累計總大小（單次上限 300 MB）並通過 `storage_manager.check_capacity()` 檢查，磁碟緊繃時安全回傳 HTTP `507` 避免寫爆暫存區。
  2. **零算力即時搜尋與分類篩選列（`static/toolbox.js`, `static/index.html`, `static/app.js`, `static/styles.css`）**：
     - 23 項本地百寶箱加入關鍵字搜尋框＋ 5 組分類膠囊（全部／圖片創作／影音字幕／檔案文件／開發與隱私）；
     - 20 項 PDF 瑞士刀加入 5 組分類膠囊（全部／合併與頁序／排版與列印／安全與隱私／轉圖與提取），嚴守手機 `390×844` 零橫向捲軸。
  3. **快取版本同步（`static/sw.js`, `static/admin.html`）**：更新至 `litebox-shell-v31`（`styles.css?v=12`, `app.js?v=29`, `toolbox.js?v=13`）。
  4. **自動化驗證（`tests/test_stage33_privacy_and_ux_guards.py`）**：實測會員 A／會員 B／訪客跨端點隔離（含混合夾帶攻擊 `job_ids=[B, A]` 與 `/api/queue/shared` 零洩漏），並驗證磁碟滿載時批次下載正確回傳 `507`。
- **驗證結果**：13/13 測試通過（1.62s）。

---

## Stage 34：全管線防殭屍即時中止統一化（PP-OCRv6／LibreOffice／Ghostscript／PDF→PPTX）＋ Vision LLM 退避重試與逐頁中止

- **時間**：2026-12-05 04:35 (+08:00)
- **備份分支**：`backup/stage-34-unified-cancel-llm-retry`
- **目標**：補齊所有剩餘重運算子行程（PP-OCRv6、LibreOffice、Ghostscript、textutil）與外部多模態 Vision LLM 的即時中止、進度回報與暫時性限流恢復能力。
- **核心變更**：
  1. **離線 PP-OCRv6 子行程防殭屍即時中止（`app/converters/pdf_word.py`）**：將阻塞式 `subprocess.run()` 升級為 `Popen(start_new_session=True, preexec_fn=os.nice(12))` ＋ `job.register_process(proc)` ＋ `0.4s` 輪詢中止與 `os.killpg(..., SIGKILL)` 即時回收，並於 Word 組裝迴圈加入逐頁進度與取消檢查。
  2. **Office / Ghostscript / PDF→PPTX 全程貫穿 `job`（`app/converters/doc_conv.py`, `app/converters/image_conv.py`）**：修復 `_run_libreoffice`、`_run_textutil`、`_compress_pdf_ghostscript` 漏傳 `job` 的問題，並於實測時順手抓出並修復「`SIGKILL` 殺除後 `proc.communicate()` 立刻回傳 `-9` 跳過取消檢查」的真實競態 Bug。
  3. **Vision LLM 429/502/503/504 退避重試與逐頁省 Token 中止（`app/converters/llm_vision.py`）**：對短暫限流或上游 5xx 自動執行最多 2 次可中止退避重試（遵循 `Retry-After`、401/403/404 永久錯誤立即失敗不浪費重試），並於多頁 PDF 逐頁回報進度與即時中止避免空燒 API 費用。
  4. **自動化驗證（`tests/test_stage34_cancel_and_llm_retry.py`）**：實測子行程 `< 2s` 即時殺除、429 恢復／401 不重試與多頁 PDF 中止後嚴格停止後續頁面呼叫。
- **驗證結果**：全套 78/78 測試通過（31.46s）。

---

## Stage 35：圖片去白邊與掃描增強全面下放瀏覽器零算力＋16-bit PNG 全白修復＋百寶箱 24 項（調色濾鏡・改尺寸）

- **時間**：2026-12-05 04:38 (+08:00)
- **備份分支**：`backup/stage-35-client-image-dsp-16bit`
- **目標**：再將原需上傳 VPS 的「自動去白邊」與「掃描增強」徹底下放瀏覽器端零耗能執行，修復 16-bit 灰階 PNG 轉換全白 Bug，並擴充本地百寶箱至 24 項。
- **核心變更**：
  1. **16-bit 灰階 PNG 全白截斷修復（`app/converters/image_conv.py`）**：新增 `_normalize_high_bit_depth()` 以仿射縮放 `p * (1/256)` 還原 `I;16` / `I` / `F` 高位元深影像，避免 `convert("RGB")` 直接截斷成純白 `(255,255,255)`。
  2. **去白邊與掃描增強 100% 下放瀏覽器端（`static/local-engines.js`, `static/app.js`）**：實作純 JS 無 DOM 像素演算法 `computeAutoTrimBounds`（含純色防呆與 2px 呼吸邊距）與 `enhanceDocumentScanRgba`（2%–98% 直方圖自動色階＋1.28× 對比增強），解除 `canRunInBrowser` 對 `autoTrim`/`docEnhance` 的後端分流限制，進一步降低 1C1G VPS 負擔。
  3. **本地百寶箱第 24 項「調色濾鏡・精準改尺寸」（`static/toolbox.js`, `static/manifest.json`）**：即時調整亮度／對比／飽和度／復古／黑白／反相、鎖定比例精準輸入像素寬高，並可一鍵套用去白邊與掃描增強（0% VPS CPU）。
  4. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v32`（`app.js?v=30`, `local-engines.js?v=10`, `toolbox.js?v=14`）。
  5. **自動化驗證（`tests/test_stage35_client_image_dsp.py`）**：實測 `I;16` 中灰 `32768` 正確轉為 `~128`，並於 JSC 驗證去白邊座標精準度、純色不誤裁與掃描增強高對比拉伸。
- **驗證結果**：13/13 測試通過（1.42s）。

---

## Stage 36：音訊增益／淡入淡出下放瀏覽器零算力＋零算力百寶箱第 25 項（多段音訊合併串接）

- **時間**：2026-12-05 04:40 (+08:00)
- **備份分支**：`backup/stage-36-client-audio-merge`
- **目標**：進一步擴大客戶端零 VPS 分流範圍（讓帶音量增益與淡入淡出的音訊轉 WAV 也在瀏覽器端零耗能完成），並補上日常高頻的多段錄音串接合併工具。
- **核心變更**：
  1. **瀏覽器端音訊增益與淡入淡出引擎（`static/local-engines.js`, `static/app.js`）**：新增無 DOM 純 JS 演算法 `applyGainAndFadeToChannels`（`-20 ~ +20 dB` 含削波保護與線性淡入淡出），整合至 `processAudioToWavLocally` / `processAudioJobLocally` 並解除 `canRunInBrowser` 對 `audioFade`/`audioGainDb` 的後端分流限制。
  2. **本地百寶箱第 25 項「多段音訊合併串接」（`static/local-engines.js`, `static/toolbox.js`, `static/manifest.json`）**：新增 `mergePcmTracks` 與無 DOM PCM16 WAV 編碼器 `encodePcmChannelsToWavBytes`，支援 2–10 段音檔拖曳排序、每段自動去靜音、段間留白（`0 / 0.5 / 1 / 2s`）、15ms 防爆音微淡入淡出，本機直接試聽與下載 `.WAV`（0% VPS CPU）。
  3. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v33`（`app.js?v=31`, `local-engines.js?v=11`, `toolbox.js?v=15`）。
  4. **跨語言驗證（`tests/test_stage36_client_audio_dsp_and_merge.py`）**：於 JSC 套用 `+6 dB` 增益、0.1s 淡入淡出與 0.5s 間隔合併兩段音軌並輸出 WAV，由 Python `wave` 逐樣本驗證精確長度、振幅與靜音區段。
- **驗證結果**：12/12 測試通過（1.30s）。

---

## Stage 37：縱深安全加固（CSRF `Origin: null`／`Sec-Fetch-Site`／`Referer`、COOP/CORP/HSTS 與 SQLite `0600` 檔案權限）

- **時間**：2026-12-05 04:42 (+08:00)
- **備份分支**：`backup/stage-37-security-defense-in-depth`
- **目標**：補齊直連與代理部署環境的 CSRF 邊界防禦、跨源資源隔離與多用戶主機資料庫磁碟權限收緊，零 CPU／RAM 額外消耗。
- **核心變更**：
  1. **縱深 CSRF 防護（`app/main.py`, `app/auth.py`）**：修補 `Origin: null`（沙箱 iframe 攻擊）因 `netloc` 為空被略過之缺口，新增 `Sec-Fetch-Site: cross-site` 與跨站 `Referer` 阻擋，並將 `X-Forwarded-Host` 限定僅於受信任反向代理來源（`auth_manager.is_trusted_proxy_request`）才採信。
  2. **跨源隔離與 HSTS 標頭（`app/main.py`）**：全域加上 `Cross-Origin-Opener-Policy: same-origin`、`Cross-Origin-Resource-Policy: same-origin`，並於 HTTPS 或受信任代理 `X-Forwarded-Proto: https` 環境自動啟用 `Strict-Transport-Security`。
  3. **SQLite 擁有者專屬權限（`app/db.py`）**：初始化與 `VACUUM` 後於 POSIX 環境自動收緊資料庫目錄 `0700` 與主檔／WAL／SHM `0600`，防範旁路讀取密文 API Key 與密碼雜湊。
  4. **自動化驗證（`tests/test_stage37_security_defense_in_depth.py`）**：實測 `Origin: null`、`Sec-Fetch-Site: cross-site`、跨站 `Referer` 全數 403，驗證 COOP/CORP/HSTS 與 `0700`/`0600` 權限。
- **驗證結果**：11/11 測試通過（2.16s）。

---

## Stage 38：PDF 瑞士刀第 21 項「手寫電子簽名／透明圖章蓋印（`sign_stamp`）」

- **時間**：2026-12-05 04:44 (+08:00)
- **備份分支**：`backup/stage-38-pdf-sign-stamp`
- **目標**：解決合約、報帳與表單簽署高頻痛點，結合零耗能前端透明手寫簽名板與後端純 PyMuPDF 毫秒級無損向量蓋印。
- **核心變更**：
  1. **向量簽名蓋印引擎（`app/converters/pdf_tools.py`, `app/main.py`）**：新增 `sign_stamp` 工具，自動裁切簽名／圖章四周透明留白、保持長寬比與 Alpha 透明度，留空頁碼預設蓋印於最後一頁（支援 `all` 或任意頁碼表達式），並提供 6 種定位與 3 段比例。
  2. **零耗能 HTML5 透明手寫簽名板（`static/index.html`, `static/app.js`）**：內建 Pointer Events 畫板（相容滑鼠與手機觸控、黑／藍／紅三色筆跡、清除重簽、可於本地單獨下載透明 `.PNG` 簽名檔），亦支援直接上傳既有公司章／透明圖章。
  3. **快取版本同步（`static/sw.js`, `static/manifest.json`）**：更新至 `litebox-shell-v34`（`app.js?v=32`）。
  4. **自動化驗證（`tests/test_stage38_pdf_sign_stamp.py`）**：實測透明留白簽名自動裁切、預設僅蓋最後一頁（前頁零改動、保留向量文字）、`all` 全頁蓋印與非法檔案型別 400 攔截。
- **驗證結果**：12/12 測試通過（1.49s）。

---

## Stage 39：PDF 敏感字詞永久塗黑銷毀（第 22 項）＋零算力文字／API Key 個資脫敏器（第 26 項）

- **時間**：2026-12-05 04:46 (+08:00)
- **備份分支**：`backup/stage-39-pdf-redact-pii-mask`
- **目標**：打造跨文件與文字的雙重隱私防線——真正從 PDF 底層串流銷毀敏感字元（杜絕黑框蓋字仍可複製的常見外洩風險），並提供零上傳 AI 提問前文字／日誌個資脫敏工具。
- **核心變更**：
  1. **PDF 瑞士刀第 22 項「敏感字詞塗黑（`redact_text`）」（`app/converters/pdf_tools.py`, `app/main.py`, `app/queue_manager.py`, `static/index.html`, `static/app.js`）**：支援自訂最多 30 組關鍵字與一鍵自動偵測臺灣手機／Email／身分證字號，呼叫 PyMuPDF `add_redact_annot` ＋ `apply_redactions(images=PDF_REDACT_IMAGE_NONE)` 永久移除底層字元並覆蓋黑條；任務結束立即從記憶體抹除 `redact_terms`。
  2. **本地百寶箱第 26 項「文字個資脫敏器（`pii-mask`）」（`static/text-tools.js`, `static/toolbox.js`）**：純 JS 零上傳即時遮蔽 OpenAI / Google / GitHub / AWS API Key、Bearer Token、Email、臺灣手機與市話、身分證字號、信用卡號、IPv4 與自訂敏感詞（0% VPS CPU）。
  3. **快取版本同步（`static/sw.js`, `static/manifest.json`）**：更新至 `litebox-shell-v35`（`app.js?v=33`, `toolbox.js?v=16`, `text-tools.js?v=5`）。
  4. **自動化驗證（`tests/test_stage39_pdf_redaction_and_pii_mask.py`）**：實測 PDF 塗黑後底層 `get_text` 徹底查無敏感字元且記憶體已清空，並於 JSC 驗證 8 類個資與金鑰零洩漏遮蔽。
- **驗證結果**：13/13 測試通過（1.46s）。

---

## Stage 40：Linux 1C1G Docker 生產記憶體調優（cgroup Working-Set 防誤判 503＋`malloc_trim(0)`＋tini PID 1）

- **時間**：2026-12-05 04:48 (+08:00)
- **備份分支**：`backup/stage-40-linux-1c1g-memory`
- **目標**：解決真實 Linux Docker 1C1G VPS 運行時 `inactive_file` 檔案頁快取導致虛報 OOM 503 的風險，強化任務後堆積歸還與容器殭屍回收。
- **核心變更**：
  1. **cgroup v2 / v1 Working-Set 精準計算（`app/system_health.py`）**：比照 Kubernetes 記憶體計量公式，在 cgroup v2 扣除 `memory.stat` 的 `inactive_file`、cgroup v1 扣除 `total_inactive_file`，避免上傳大檔後頁快取觸發誤判 503，同時在真實記憶體逼近上限時仍精準保護不 OOM。
  2. **Linux glibc `malloc_trim(0)` 主動歸還堆積（`app/system_health.py`, `app/queue_manager.py`）**：新增跨平台安全函式 `trim_process_memory()`，於每筆任務結束與記憶體警戒檢查時在 Linux glibc 主動呼叫 `malloc_trim(0)` 釋放閒置 arena 回核心。
  3. **容器韌性強化（`Dockerfile`, `docker-compose.yml`）**：啟用 `init: true`（tini PID 1 回收孤兒進程），並於 Uvicorn 加上 `--timeout-keep-alive 5 --timeout-graceful-shutdown 10` 加速釋放低併發連線。
  4. **自動化驗證（`tests/test_stage40_linux_1c1g_memory.py`）**：模擬 cgroup v2/v1 數據驗證 Working-Set 與真假高壓判斷，並驗證 Docker 1C1G 參數完整保留。
- **驗證結果**：全套 89/89 測試通過（31.91s）。

---

## Stage 41：PDF 書目中繼資料編輯器（第 23 項）＋百寶箱 28 項（Base64 Data-URI 互轉＋PDF 斷行智慧修復／去重排序）

- **時間**：2026-12-05 04:50 (+08:00)
- **備份分支**：`backup/stage-41-pdf-meta-text-clean`
- **目標**：解決送審／履歷 PDF 殘留異常標題作者的痛點，並於本地零算力百寶箱補齊「PDF 複製斷行修復」與「圖片／檔案 Base64 Data-URI 互轉」兩大高頻實用工具。
- **核心變更**：
  1. **PDF 瑞士刀第 23 項「編輯書目資訊（`edit_meta`）」（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：無損寫入繁中／多語系標題、作者、主題與關鍵字，不重編碼頁面內容，毫秒級完成。
  2. **本地百寶箱第 27、28 項（`static/text-tools.js`, `static/toolbox.js`, `static/manifest.json`）**：
     - **#27 圖片／檔案 Base64 Data-URI 雙向互轉**：≤ 5 MB 檔案秒轉 `data:<mime>;base64,...` 供 CSS/HTML 內嵌，並支援貼上 Data-URI 即時預覽與還原下載；
     - **#28 PDF 斷行智慧修復・全半形・行去重排序**：中文字無縫接合、英文跨行連字號癒合、自動保留段落與清單，搭配全半形互轉與行去重／升降冪排序（0% VPS CPU）。
  3. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v36`（`app.js?v=34`, `toolbox.js?v=17`, `text-tools.js?v=6`）。
  4. **自動化驗證（`tests/test_stage41_pdf_meta_and_text_clean.py`）**：實測繁中 PDF 書目無損寫入，並於 JSC 驗證斷行修復、全半形、去重排序與 Data-URI 位元組估算。
- **驗證結果**：13/13 測試通過（1.47s）。

---

## Stage 42：達成「24 項 PDF 瑞士刀＋30 項零算力百寶箱」里程碑（智慧 BFS 去背、影片鏡像翻轉、PDF 無損修復清理、碼率／DPI 換算）

- **時間**：2026-12-05 04:53 (+08:00)
- **備份分支**：`backup/stage-42-bg-remove-flip-repair`
- **目標**：補齊最後一塊高實用工具拼圖——手機前鏡頭影片鏡像修正、PDF 無損結構修復清理、拍白紙簽名／印章秒變透明 PNG 的迭代 BFS 魔術去背，以及影音碼率／印刷 DPI 換算機。
- **核心變更**：
  1. **影片左右鏡像與上下翻轉（`app/converters/video_conv.py`, `app/main.py`, `static/app.js`）**：新增 `video_flip`（`hflip` / `vflip`）支援 MP4/MOV/MKV/WebM/GIF/WebP 與分鏡海報，自動停用 remux 防靜默略過。
  2. **PDF 瑞士刀第 24 項「無損修復清理（`repair_clean`）」（`app/converters/pdf_tools.py`, `static/index.html`）**：以 `garbage=4, deflate=True, clean=True` 重建受損交叉參照表並剔除重複字型與歷史孤兒物件，畫質零重壓縮損失。
  3. **本地零算力百寶箱第 29、30 項（`static/local-engines.js`, `static/text-tools.js`, `static/toolbox.js`, `static/manifest.json`）**：
     - **#29 影音碼率・容量・印刷 DPI 換算機**：秒算影片目標 MB 建議碼率與解析度、像素 ↔ A4 印刷毫米尺寸、二進位／十進位容量與頻寬傳輸時間；
     - **#30 智慧去背透明化魔術棒（`removeBackgroundRgba`）**：提供無遞迴迭代 BFS 邊緣連通去背（保護主體封閉內部白色）與全圖同色去背（適用簽名／印章內圈）、可調容差／邊緣羽化與點擊畫布滴管吸色（0% VPS CPU）。
  4. **快取版本同步（`static/sw.js`）**：更新至 `litebox-shell-v37`（`app.js?v=35`, `local-engines.js?v=12`, `toolbox.js?v=18`, `text-tools.js?v=7`）。
  5. **自動化驗證（`tests/test_stage42_bg_remove_flip_repair.py`）**：實測真實 FFmpeg `hflip`、PDF 無損修復、JSC 驗證 BFS 保護封閉環內部白色與全圖去背、A4 300 DPI 精確換算。
- **驗證結果**：13/13 測試通過（1.59s）。

---

## Stage 43：全端靜態稽核修復（未定義 CSS Token、無障礙標籤）＋永久全端一致性防呆守衛

- **時間**：2026-12-05 04:58 (+08:00)
- **備份分支**：`backup/stage-43-fullstack-integrity`
- **目標**：針對全專案前端與後端進行自動化靜態稽核，修復亮／暗主題下真實視覺缺漏與無障礙標籤錯配，並建立永久回歸測試守衛。
- **核心變更**：
  1. **修復未定義 CSS Custom Properties（`static/styles.css`, `static/index.html`, `static/toolbox.js`）**：
     - 修正 `.tb-cat-pills .chip-btn.active` 誤用未定義 `var(--accent)` 導致亮色模式分類篩選鈕出現白字透明底之真實視覺缺陷，改為 `var(--accent-cobalt)` 並補上深色模式 `#2563eb` 高對比覆寫；
     - 全面將 `index.html` 與 `toolbox.js` 內 26 處 `var(--border)` / `var(--text-muted)` 統一對應至真實設計 Token `var(--border-crisp)` / `var(--ink-muted)`。
  2. **無障礙表單修正（`static/toolbox.js`）**：修正浮水印設定 `<label for="tb-wm-style">` 指向不存在 ID 的錯誤，對接至 `for="tb-wm-tiled"`。
  3. **永久全端一致性守衛（`tests/test_stage43_fullstack_integrity.py`）**：新增 6 項自動化防線，永久檢查全站零未定義 CSS `var(--...)`、零重複 DOM `id`、零失效 `<label for>`、JS 靜態 `#id` 選擇器 100% 對應 DOM、24 項 PDF 工具與 30 項百寶箱頁籤／面板一對一對齊、前端 `/api/*` 路由皆存在於 FastAPI，以及後端 Python AST 零裸 `except:` 與零可變預設參數。
  4. **快取版本同步（`static/sw.js`, `static/index.html`, `static/admin.html`, `static/app.js`）**：同步升級至 `litebox-shell-v38`（`styles.css?v=13`, `app.js?v=36`, `toolbox.js?v=19`）。
- **驗證結果**：全套 99/99 測試通過（32.61s）。

---

## Stage 44：深色模式高對比修復（終結白底白字隱形通知／格式徽章）＋手機 390×844 吐司與無障礙 WAI-ARIA 精修

- **時間**：2026-12-05 05:00 (+08:00)
- **備份分支**：`backup/stage-44-darkmode-a11y-mobile`
- **目標**：全面根除深色模式下的隱形白底白字與刺眼亮色卡片，強化鍵盤焦點指示與螢幕閱讀器狀態同步。
- **核心變更**：
  1. **深色模式 13 處高對比修復（`static/styles.css`, `static/toolbox.js`）**：
     - 修復 `.toast` 通知氣泡與 `.route-pill` 轉檔格式徽章原本沿用 `background: var(--ink-primary); color: #ffffff` 而在深色模式變成「白底白字」完全不可讀之嚴重缺陷；
     - 修復 `.shared-queue-bar.is-busy`、`.admin-queue-row.is-running`、`.announcement-banner`、`.badge-admin`、`.btn-danger`、`.btn-subtle`、`.tb-tab.active` 與去背畫布棋盤格 `.tb-checkerboard-canvas` 的深色模式配色；
     - 清除所有結構邊框與進度軌殘留之硬編碼淺色 `#e7edf4`/`#dce5f0`/`#dbe4ee`/`#e2e8f0`，全面統一使用 `var(--border-crisp)`。
  2. **行動端與無障礙補強（`static/styles.css`, `static/index.html`, `static/app.js`, `static/toolbox.js`）**：
     - 於 `@media (max-width: 720px)` 新增 `.toast-container` 全寬左右對齊與 `.tb-search-input`/`.tb-pane pre`/`input[type="range"]` 防溢出保護；
     - 擴充 `:focus-visible` 涵蓋 `textarea`、`a`、`[tabindex]`，並於 PDF 工具切換（`role="radio"` / `aria-checked`）、百寶箱分頁（`role="tab"` / `aria-selected`）與分類篩選鈕（`aria-pressed`）即時同步 WAI-ARIA 狀態。
  3. **快取版本同步（`static/sw.js`, `static/index.html`, `static/admin.html`, `static/app.js`）**：同步升級至 `litebox-shell-v39`（`styles.css?v=14`, `app.js?v=37`, `toolbox.js?v=20`）。
  4. **自動化驗證（`tests/test_stage44_darkmode_a11y_mobile.py`）**：新增深色模式覆寫守衛、零淺色硬編碼邊框檢查、ARIA 狀態與行動版媒體查詢檢查，並以 JSC 驗證全站 10 份 JS 零語法錯誤。
- **驗證結果**：14/14 測試通過（1.27s），10/10 JS 語法檢核通過。

---

## Stage 45：1C1G VPS 命令列維運工具組（`doctor`、`check --json`、原子 `db-backup` 輪替、`db-optimize`）

- **時間**：2026-12-05 05:03 (+08:00)
- **備份分支**：`backup/stage-45-cli-ops-superpowers`
- **目標**：讓 1C1G VPS 自架管理員能直接透過 SSH／Cron／監控探針執行線上熱備份、排程壓實、JSON 健康檢查與安全深度診斷，零額外相依與超低記憶體執行。
- **核心變更**：
  1. **SQLite 原子熱備份強化（`app/db.py`）**：升級 `backup_to_path()` 為先寫入 `.tmp.<pid>`、以 `PRAGMA quick_check` 驗證備份完整性、套用 `0600` 檔案權限後再以 `os.replace()` 原子置換，杜絕中途斷電殘留損毀備份檔。
  2. **四項零相依 VPS 維運 CLI 指令（`app/cli.py`）**：
     - `litebox check --json`：輸出結構化引擎／RSS／磁碟／資料庫健康 JSON，若資料庫異常或 ONNX 洩漏回傳 exit code `1`；
     - `litebox doctor [--json]`：檢查 SQLite 完整性、POSIX `0600` 權限、OCR 記憶體隔離、主行程 RSS、Linux `/proc/meminfo` Swap 配置、磁碟可用空間、FFmpeg、繁中字型與管理密碼強度（以純標準函式庫偵測字型，實測 CLI RSS 僅 **45.6 MB**）；
     - `litebox db-backup [--out PATH] [--keep N] [--json]`：線上 WAL 安全熱備份，省略 `--out` 時自動寫入 `data/backups/` 並自動輪替清理逾額舊檔（預設保留最新 7 份）防止 1C1G 硬碟爆滿；
     - `litebox db-optimize [--json]`：從排程直接執行 `PRAGMA optimize` ＋ WAL 截斷 ＋ `VACUUM`。
  3. **自動化驗證（`tests/test_stage45_cli_ops.py`）**：實測 `check --json`、`doctor`、`db-backup`（含 `0600` 權限、零 `.tmp` 殘留、`PRAGMA quick_check`、`--keep 2` 輪替）與 `db-optimize --json`。
- **驗證結果**：11/11 測試通過（0.41s），`litebox doctor` 7/7 正常且主行程 RSS 僅 45.6 MB。

---

## Stage 46：深度邊界壓測與異常強化（杜絕伺服器暫存路徑外洩、BiDi/RTL 偽裝檔名清除、空白透明簽名防誤蓋）

- **時間**：2026-12-05 05:11 (+08:00)
- **備份分支**：`backup/stage-46-deep-edge-cases`
- **目標**：針對全站文件、PDF、影像、影音與儲存層發動惡意／極端檔案壓測，修補所有原始英文例外、伺服器內部路徑外洩與隱蔽邏輯缺陷。
- **核心變更**：
  1. **Unicode BiDi / RTL 偽裝檔名清除（`app/storage.py`）**：強化 `sanitize_filename()` 過濾 `\u202a–\u202e`、`\u2066–\u2069`、`\u200e/\u200f` 與 C1 控制字元（`\x7f–\x9f`），封殺右至左覆寫副檔名偽裝攻擊。
  2. **PDF 安全開啟與實戰缺陷修補（`app/converters/pdf_tools.py`, `app/main.py`）**：
     - 新增 `_safe_open_pdf()` 統一攔截 `fitz.FileDataError` 與損毀檔，讓 `inspect_pdf_file`、`_open_pdf_unlocked`、`_tool_decrypt` 與 `POST /api/pdf-tools/inspect` 均回傳乾淨繁中錯誤，絕不外洩 `/tmp` 或 `/var/folders` 路徑；
     - 修補 `sign_stamp` 在使用者未落筆、送出全透明畫布時因 `rgba.getbbox() is None` 未被攔截而誤蓋透明空白圖的真實 Bug，並攔截損毀印章圖檔；
     - 讓 `merge` 轉傳選填 `pdf_password` 支援合併自備密碼之加密 PDF；並於 `edit_meta` 清除控制字元。
  3. **截斷圖檔與損毀 OOXML 翻譯防護（`app/converters/image_conv.py`, `app/converters/doc_conv.py`）**：於解碼階段主動 `load()` 捕獲 `UnidentifiedImageError`／`OSError` 與 `PackageNotFoundError`／`BadZipFile`，統一回報繁中提示並妥善釋放 `Image` 資源。
  4. **佇列錯誤訊息縱深防禦（`app/queue_manager.py`）**：新增 `_sanitize_job_error()` 自動剝離任何意外出現的 `job_dir`、`temp_dir` 或系統暫存路徑。
  5. **自動化壓測驗證（`tests/test_stage46_deep_edge_cases.py`）**：涵蓋 RTL 偽裝、損毀 PDF/PNG/DOCX 零路徑外洩、加密 PDF 阻擋與帶密碼合併、全透明空白簽名攔截、極端尺寸／色彩模式（`1×1`、`2000×4`、`P+tRNS`、`CMYK`）與靜音影片變速＋翻轉＋裁切。
- **驗證結果**：全套 117/117 測試通過（32.92s）。

---

## Stage 47：前端本地引擎防爆記憶體與 iOS Safari 16MP 畫布防閃退保護

- **時間**：2026-12-05 05:15 (+08:00)
- **備份分支**：`backup/stage-47-client-memory-safari-guard`
- **目標**：杜絕行動端（特別是 iPhone Safari 16.7 MP 畫布天花板）在處理 48MP 照片、多張超長截圖拼接或批次轉檔時的空白輸出與 GPU 記憶體洩漏閃退。
- **核心變更**：
  1. **16MP 面積＋16384 單邊雙重安全上限（`static/local-engines.js`）**：新增零 DOM 純函式 `clampCanvasDimensions()` 與 `releaseCanvas()`，自動等比縮放超規畫布並於結果備註標示；於 `renderImageToCanvas`、`processImageLocally`、`buildImagesPdfBlob`、`encodeCanvasToTargetKb`、`encodeCanvasToIco` 與去白邊替換路徑全面以 `try...finally { releaseCanvas(...) }` 即時歸零釋放暫存 GPU 緩衝。
  2. **百寶箱長圖拼接／GIF／拼圖韌性升級（`static/toolbox.js`）**：長圖拼接套用安全像素與高度上限（防止 10 張長截圖超過 32,767 px 導致 `toBlob` 回傳 `null`），並為 GIF 多圖／影片抽幀與拼圖解碼補齊中途異常的 `ImageBitmap.close()` 與 `releaseCanvas()` 釋放。
  3. **快取版本同步（`static/sw.js`, `static/index.html`, `static/app.js`）**：同步升級至 `litebox-shell-v40`（`app.js?v=38`, `local-engines.js?v=13`, `toolbox.js?v=21`）。
  4. **自動化驗證（`tests/test_stage47_client_memory_and_safari_guard.py`）**：透過 JSC 實測 48MP 照片與 `2000×40000` 超長拼接縮放精準度、`releaseCanvas` 歸零行為，並新增全站 10 份 JS 模組永久語法防呆檢查。
- **驗證結果**：17/17 測試通過（1.45s）。

---

## Stage 48：FastAPI 冷啟動記憶體直降 37.7%（76.2 → 47.5 MB）＋永久閒置 RSS 回歸守衛與 CI 強化

- **時間**：2026-12-05 05:18 (+08:00)
- **備份分支**：`backup/stage-48-idle-rss-and-ci`
- **目標**：清查後端冷啟動重型模組載入與檔案控點關閉守則，鎖定極致 1C1G VPS 閒置記憶體紅線，並同步強化 GitHub Actions CI。
- **核心變更**：
  1. **解除 `app/main.py` 頂層 `import pymupdf` 瓶頸（`app/main.py`）**：將全檔僅在預設 LLM 探測 PDF 頁數時使用的 `pymupdf` 改為延遲載入並套用 `_safe_open_pdf()`（一併消除路徑外洩風險），使獨立子行程冷啟動 `import app.main` 之主行程 RSS 由 **76.2 MB 直降為 47.5 MB**（省下 **28.7 MB / -37.7%**），冷啟動時間由 234 ms 降至 189 ms，開機零載入 PyMuPDF／Pillow／docx／pptx／ONNX／NumPy！
  2. **永久閒置 RSS 與重型匯入隔離回歸測試（`tests/test_stage48_rss_and_isolation.py`）**：每次 pytest 均啟動乾淨獨立 Python 子行程驗證 `import app.main` 符合 `ocr_isolated == True`、`heavy_loaded == []`、且 `process_rss_mb < 75.0 MB`，同時驗證 `python -m app check --json` 與 `doctor --json` 維持極輕量。
  3. **CI 流水線強化（`.github/workflows/ci-and-docker.yml`）**：於自動化測試階段補入 `litebox check --json` 與 `litebox doctor` 健檢關卡。
- **驗證結果**：9/9 測試通過（1.07s），實測 FastAPI 冷啟動 RSS 47.5 MB。

---

## Stage 49：零算力用戶端分流再擴容（影片 3×3 分鏡海報、影片提取 WAV 音軌、HTML/CSV/TXT 本地轉換）

- **時間**：2026-12-05 05:21 (+08:00)
- **備份分支**：`backup/stage-49-client-offload-expansion`
- **目標**：進一步把高頻大檔與輕量文字轉換自 1C1G VPS 卸載至用戶端瀏覽器（0% VPS CPU、0 MB 上傳頻寬、不扣每日次數），並維持瀏覽器不相容編碼時自動無縫退回後端 FFmpeg。
- **核心變更**：
  1. **瀏覽器 3×3 影片分鏡海報引擎（`static/local-engines.js`, `static/app.js`）**：新增 `computeStoryboardTimestamps()` 與 `createVideoStoryboardLocally()`，MP4/MOV/WebM 轉 `.JPG` 分鏡海報免上傳數十 MB 影片，直接在瀏覽器等距抽取 9 格繪製附時間戳與解析度資訊之高畫質總覽圖，完成後立刻呼叫 `releaseCanvas()` 與 `URL.revokeObjectURL()`。
  2. **影片音軌提取至 `.WAV` 本地化（`static/local-engines.js`, `static/app.js`）**：≤ 80 MB 之 MP4/MOV/WebM 轉 `.WAV` 自動透過瀏覽器 Web Audio 原生解碼並輸出 WAV（含剪輯／音量正規化／淡入淡出），無聲或特殊編碼影片失敗時無縫退回 VPS FFmpeg。
  3. **文字／HTML／CSV 零上傳引擎（`static/local-engines.js`, `static/app.js`）**：新增零 DOM 純函式 `extractPlainTextFromHtml()`（清除 `<script>/<style>` 與註解、轉譯常見與數值 HTML 實體、保留段落與表格 Tab）與 `normalizeTextDocument()`，將 `HTML → TXT`、`CSV → TXT` 與 `TXT/CSV/HTML` 精簡壓縮完全下放至瀏覽器本地。
  4. **快取版本同步（`static/sw.js`, `static/index.html`, `static/app.js`, `static/toolbox.js`）**：同步升級至 `litebox-shell-v41`（`app.js?v=39`, `local-engines.js?v=14`, `toolbox.js?v=22`）。
  5. **自動化驗證（`tests/test_stage49_client_offload_expansion.py`）**：透過 JSC 驗證 HTML 實體解碼／腳本剝離、換行正規化、9 格等距分鏡時間點與主工作台分流接線。
- **驗證結果**：15/15 測試通過（1.32s）。

---

## Stage 50：驗證資安與併發硬化（消弭帳號枚舉計時側通道、分散式跨 IP 帳號鎖定、PBKDF2 移出資料庫鎖）

- **時間**：2026-12-05 05:23 (+08:00)
- **備份分支**：`backup/stage-50-auth-security-hardening`
- **目標**：補齊企業級登入資安防線並消除高併發登入期間的 SQLite 鎖競爭瓶頸，維持 1C1G 低階 VPS 穩定不卡頓。
- **核心變更**：
  1. **常數時間防帳號枚舉＋無鎖 PBKDF2 驗密（`app/db.py`）**：改造 `authenticate_user()` 先短暫持鎖讀取帳號快照、釋放全域 `self._lock` 後再於鎖外執行 260,000 次 PBKDF2 比對；帳號不存在時改與同迭代次數虛擬雜湊 `_DUMMY_PASSWORD_HASH` 比對，徹底阻斷靠回應毫秒差枚舉管理員／會員帳號之計時側通道，且爆破期間絕不阻塞其他配額查詢。
  2. **IP＋目標帳號雙重防爆破與 RFC 6585 `Retry-After`（`app/auth.py`, `app/main.py`）**：`check_login_rate_limit()` 同時追蹤來源 IP（8 次／5 分鐘）與目標帳號 `acct:<username>`（跨 IP 合計 12 次／5 分鐘即暫時鎖定），阻斷多 IP 輪轉撞庫攻擊；所有 HTTP `429` 均補上標準 `Retry-After` 秒數標頭。
  3. **受信任代理限定版 `_is_https()`（`app/auth.py`）**：僅於 `is_trusted_proxy_request()` 為真時採信 `X-Forwarded-Proto` 首個協定值，防止公網直連請求偽造標頭操弄 Cookie `Secure` 屬性。
  4. **自動化驗證（`tests/test_stage50_auth_security_hardening.py`）**：實測不存在帳號仍執行 260,000 次 PBKDF2、12 個不同 IP 輪番撞庫第 13 IP 即遭 `429 + Retry-After` 攔截、公網偽造 `X-Forwarded-Proto` 無效，以及千次隨機 IP 洪流下限流表嚴格受限於 `_MAX_RATE_BUCKETS`。
- **驗證結果**：9/9 測試通過（1.37s）。

---

## Stage 51：零算力百寶箱推升至 32 項（#31 Web Crypto AES-256-GCM 檔案加密保險箱＋#32 本地螢幕錄影機）

- **時間**：2026-12-05 05:26 (+08:00)
- **備份分支**：`backup/stage-51-file-vault-screen-rec`
- **目標**：進一步擴展 0% VPS 算力的隱私與生產力場景——讓使用者免上傳即可為任意機密檔案加上端對端 AES-256-GCM 密碼鎖，並免裝軟體直接於瀏覽器錄製螢幕示範影片。
- **核心變更**：
  1. **#31 本地端對端 AES-256-GCM 檔案加密／解密保險箱（`static/local-engines.js`, `static/toolbox.js`）**：
     - 設計 `LBXV1` 驗證加密二進位格式（5B 魔數 `"LBXV1"`＋1B 版本旗標＋16B 隨機 Salt＋12B 隨機 IV＋34B 標頭 AAD＋AES-256-GCM 密文與 128-bit 驗證標籤），採用瀏覽器原生 Web Crypto `PBKDF2-SHA256`（200,000 次迭代），支援任意檔案加密為 `.lbxenc` 並於解密時精準還原原始繁中檔名與 MIME 類型，密碼錯誤或遭竄改立即拒絕；
     - 同步優化工具 #30 智慧去背替換原圖時即時 `releaseCanvas(bgSrcCanvas)`。
  2. **#32 本地零上傳螢幕／視窗錄影機（`static/toolbox.js`）**：以 `navigator.mediaDevices.getDisplayMedia`＋`MediaRecorder`（WebM VP9/VP8）錄製螢幕／視窗／分頁與選配系統音訊，內建即時碼錶、停止分享自動收尾、內嵌播放器預覽與一鍵下載 `.webm`，0% VPS 資源。
  3. **快取與 PWA 資訊同步（`static/sw.js`, `static/index.html`, `static/app.js`, `static/manifest.json`）**：升級至 `litebox-shell-v42`（`app.js?v=40`, `local-engines.js?v=15`, `toolbox.js?v=23`），PWA 捷徑同步更新為 32 項工具。
  4. **自動化驗證（`tests/test_stage51_file_vault_and_screen_rec.py`）**：於 JSC 驗證 `LBXV1` 繁中檔名＋256-byte 二進位往返無損、截斷／魔數竄改／非法版本／異常中繼資料長度全數攔截，並確認 32 項頁籤與面板一對一對齊。
- **驗證結果**：19/19 測試通過（1.35s）。

---

## Stage 52：PDF 瑞士刀推升至 26 項（#25 雙面掃描奇偶交錯合併＋#26 無損向量統一標準 A4／Letter）

- **時間**：2026-12-05 05:29 (+08:00)
- **備份分支**：`backup/stage-52-pdf-interleave-normalize`
- **目標**：解決單面送紙掃描器掃雙面文件後的組頁惡夢，以及多份不同尺寸 PDF（簡報＋收據＋A4）合併後無法整齊列印的高頻痛點，全程採純 PyMuPDF 向量無損引擎。
- **核心變更**：
  1. **#25 雙面掃描奇偶交錯合併（`interleave`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：上傳奇數頁正面 PDF 與偶數頁背面 PDF，預設自動反轉背面頁序（支援奇數總頁數如正面 3 頁＋背面 2 頁交錯成 1–5 頁），毫秒級無損組頁並支援 `↑↓` 快速對調兩檔順序。
  2. **#26 無損向量統一標準紙張 A4／Letter（`normalize_a4`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：透過 PyMuPDF `show_pdf_page(..., keep_proportion=True)` 無損置中縮放至 A4／US Letter（支援依原頁自動直橫向或強制統一縱向裝訂），完整保留可選取向量文字清晰度。
  3. **快取與 PWA 資訊同步（`static/sw.js`, `static/index.html`, `static/manifest.json`）**：升級至 `litebox-shell-v43`（`app.js?v=41`），更新清單至「26 項 PDF 瑞士刀與 32 項本地零算力百寶箱」。
  4. **自動化驗證（`tests/test_stage52_pdf_interleave_and_normalize.py`）**：端對端透過 `TestClient` 驗證 5 頁奇偶交錯反轉精確排序 `PAGE_1..PAGE_5`、單檔 400 攔截、以及寬投影片＋長收據統一為 `a4-auto` 與 `a4-portrait` 且向量文字零失真。
- **驗證結果**：15/15 測試通過（1.52s）。

---

## Stage 53：FFmpeg 影音管線邊界強化（剪輯區間夾緊、分鏡比例裁切、奇數寬高偶數化與損毀檔友善轉譯）

- **時間**：2026-12-05 05:31 (+08:00)
- **備份分支**：`backup/stage-53-media-pipeline-hardening`
- **目標**：杜絕影音剪輯超時造成 0 位元組空檔、目標大小碼率誤算或淡出失效，並補齊分鏡比例裁切與損毀影音友善繁中錯誤提示。
- **核心變更**：
  1. **影片／音訊剪輯區間防呆與夾緊（`app/converters/video_conv.py`, `app/converters/audio_conv.py`）**：
     - 當 `trim_start >= duration - 0.05s` 時於啟動 FFmpeg 前即回傳明確繁中 `ValueError`（顯示起點與檔案總長），避免浪費 CPU 產出 0 影格空檔；
     - 當 `trim_end > duration` 時自動夾緊至實際片長，確保 `target_size_mb` 碼率預算、進度條與 `afade=t=out` 淡出起點 100% 準確。
  2. **分鏡海報比例裁切同步（`app/converters/video_conv.py`）**：補上 `if crop_filter: vf_chain.append(crop_filter)`，讓 3×3 分鏡縮圖海報同樣支援 1:1／9:16／16:9 比例裁切。
  3. **零位元組產物防護與損毀影音繁中轉譯（`app/converters/video_conv.py`, `app/converters/audio_conv.py`）**：補上音訊輸出 `st_size == 0` 檢查，並攔截 FFmpeg `moov atom not found`／`Invalid data found` 轉譯為友善繁中提示，不再透漏原始英文與暫存路徑。
  4. **自動化驗證（`tests/test_stage53_media_pipeline_hardening.py`）**：以真實 FFmpeg 實測超長起點攔截、超長終點夾緊、1:1 正方形分鏡、奇數寬高 `321×241` WebM 自動轉為偶數 `320×240` H.264 MP4，以及損毀 MP4/WAV 繁中報錯。
- **驗證結果**：3/3 測試通過（0.69s）。

---

## Stage 54：零算力全站快速指令面板（`⌘K` / `Ctrl+K` Command Palette，秒搜直達 60+ 功能）

- **時間**：2026-12-05 05:33 (+08:00)
- **備份分支**：`backup/stage-54-command-palette`
- **目標**：在全站累積主工作台 5 模式＋26 項 PDF 瑞士刀＋32 項本地百寶箱後，提供極速全鍵盤模糊搜尋入口，讓使用者 2 秒直達任意工具，消耗 0% VPS 算力。
- **核心變更**：
  1. **純函式多關鍵字評分引擎（`static/text-tools.js`）**：新增零 DOM `searchCommandItems()`，支援中英文混合多詞查詢（如 `pdf 簽名`、`aes 加密`），依標題精確命中＞前綴命中＞標題包含＞關鍵字包含排序。
  2. **全站 `⌘K` / `Ctrl+K` 面板與直達跳轉（`static/index.html`, `static/styles.css`, `static/app.js`）**：
     - 頂部導覽列新增「搜尋工具 ⌘K」快捷鈕，並於快捷鍵彈窗補齊說明；
     - 自動收錄 5 大工作台模式、從 DOM 動態掃描全部 26 項 PDF 工具、全部 32 項本地零算力百寶箱工具（首次點選即自動延遲載入 `toolbox.js` 並切換至該子工具）、以及外觀／AI 引擎／快捷鍵指令；
     - 完整支援 `⌘K` / `Ctrl+K` 任意位置喚起、`↑`/`↓` 循環高亮、`Enter` 直達執行、`Esc` 關閉與亮／暗雙主題高對比樣式。
  3. **快取版本同步（`static/sw.js`, `static/index.html`, `static/admin.html`, `static/app.js`, `static/toolbox.js`）**：同步升級至 `litebox-shell-v44`（`styles.css?v=15`, `app.js?v=42`, `toolbox.js?v=24`, `text-tools.js?v=8`）。
  4. **自動化驗證（`tests/test_stage54_command_palette.py`）**：於 JSC 實測多詞搜尋與前綴權重排序，並永久守衛 `CMDK_LOCAL_TOOLS` 與 32 項百寶箱工具 100% 同步。
- **驗證結果**：19/19 測試通過（1.34s）。

---

## Stage 55：Vision LLM 進階 SSRF 繞過封堵（IPv4-mapped／6to4／CGNAT）與 4 MB 串流防爆記憶體

- **時間**：2026-12-05 05:36 (+08:00)
- **備份分支**：`backup/stage-55-llm-ssrf-oom-guard`
- **目標**：封堵針對 1C1G 雲端主機的進階 SSRF 繞過手法，並杜絕惡意自訂 BYOK 端點以無限串流回應撐爆伺服器記憶體或丟出未處理例外。
- **核心變更**：
  1. **封堵 IPv4-mapped IPv6／6to4／Teredo 與 CGNAT SSRF 繞過（`app/converters/llm_vision.py`）**：
     - 於 `_is_forbidden_ip()` 展開 `ipv4_mapped`、`sixtofour` 與 `teredo` 內嵌位址，實測徹底封鎖原本可繞過檢核的阿里雲中繼資料位址 `http://[::ffff:100.100.100.200]/` 與 `2002:a9fe:a9fe::`；
     - 針對非管理員 BYOK 一併封鎖 RFC 6598 CGNAT 雲端私網段（`100.64.0.0/10`），並全面禁止 URL 內嵌 `user:pass@host` 憑證。
  2. **統一安全 JSON 串流客戶端 `_post_llm_json()`（`app/converters/llm_vision.py`）**：
     - 正式環境使用 `httpx.Client.stream("POST", ...)` 施加 **4 MB 回應體積硬上限**（超標即中止讀取，防惡意端點 OOM）；
     - 明確拒絕 HTTP `3xx` 重導向（不讓 302 跌入 JSON 解析），並將非 JSON 200 網頁回應轉譯為友善繁中錯誤提示，同時 100% 相容既有測試 Mock。
  3. **自動化驗證（`tests/test_stage55_llm_ssrf_and_oom_guard.py`）**：實測封鎖 `::ffff:100.100.100.200`、`::ffff:169.254.169.254`、`2002:a9fe:a9fe::1`、CGNAT、URL 內嵌憑證、`file://`，以及 302 重導向、HTML 200 與 6 MB 惡意串流截斷。
- **驗證結果**：9/9 相關整合與安全測試通過（2.54s）。

---

## Stage 56：管理後台一鍵設定安全匯入遷移＋精確主機比對與非阻塞熱備份

- **時間**：2026-12-05 05:38 (+08:00)
- **備份分支**：`backup/stage-56-admin-settings-import`
- **目標**：補齊管理端「匯出設定 (.json) ↔ 匯入還原設定 (.json)」換機遷移閉環，並收緊管理端 `llm_base_url` 儲存檢核與非阻塞熱備份。
- **核心變更**：
  1. **設定快照安全匯入（`app/main.py`, `static/admin.html`, `static/admin.js`）**：
     - 新增 `POST /api/admin/settings/import`（受 `require_admin` 保護），嚴格過濾 `llm_api_key`／`clear_llm_api_key` 等機密欄位確保既有機密金鑰永不被覆蓋或清空，所有欄位皆經由 `runtime_config.update()` 邊界檢核並寫入 `settings_imported` 稽核日誌；
     - 管理控制台概覽區補上「匯入設定 (.json)」按鈕（前端限 ≤ 512 KB 並附確認對話框），同時修正 `admin.js` 的單引號 HTML 跳脫、`aria-selected` 分頁狀態與 Anthropic 預設模型名稱。
  2. **精確本機主機檢查與儲存期 SSRF 防呆（`app/runtime_config.py`, `app/main.py`）**：
     - 修正 `_is_local_llm_url()` 改用 `urlparse().hostname` 精確比對（防 `evil-localhost.com` 誤判並支援 IPv6 `::1`）；
     - 儲存 `llm_base_url` 時延遲呼叫 `validate_llm_base_url(..., allow_private_hosts=True)`，即刻封殺雲端中繼資料位址同時維持 47.5 MB 閒置冷啟動 RSS；
     - 將 `GET /api/admin/db/backup` 的 `db.backup_to_path()` 移入 `asyncio.to_thread` 避免阻塞事件迴圈。
  3. **自動化驗證（`tests/test_stage56_admin_settings_import_and_bounds.py`）**：實測 `_is_local_llm_url`、管理端拒絕雲端中繼資料 URL、完整匯出→竄改密鑰欄位→匯入還原（既有加密金鑰零變動）與未授權攔截。
- **驗證結果**：18/18 測試通過（2.19s）。

---

## Stage 57：突破 60 項專精工具里程碑（#33 社群多尺寸一鍵裁切包 ZIP＋#34 `.env` / JSON / Docker YAML 離線互轉）

- **時間**：2026-12-05 05:41 (+08:00)
- **備份分支**：`backup/stage-57-social-kit-config-conv`
- **目標**：將本地零算力百寶箱推升至 **34 項**（合計 26 項 PDF 瑞士刀＋34 項零算力百寶箱＝**60 項專精工具**），滿足自媒體多平台切圖與開發者離線設定檔轉換兩大高頻需求，0% VPS 負擔。
- **核心變更**：
  1. **#33 社群／電商多尺寸一鍵裁切打包（`social-kit`）（`static/local-engines.js`, `static/toolbox.js`）**：新增零 DOM `computeCoverCropRect()` 與 6 組標準社群規格（YouTube 16:9 `1280×720`、IG 1:1 `1080×1080`、IG 4:5 `1080×1350`、Reels/Shorts 9:16 `1080×1920`、OG/FB/LINE `1200×630`、頭像 `512×512`），支援 JPG/WebP/PNG 輸出並於瀏覽器免壓縮打包 ZIP，逐張畫布即時 `releaseCanvas()`。
  2. **#34 `.env` / JSON / Docker YAML / Query 設定檔離線互轉（`config-conv`）（`static/text-tools.js`, `static/toolbox.js`）**：新增純函式 `parseEnvText()`、`objectToEnvText()`、`objectToYamlEnvText()` 與 `convertConfigFormat()`，完整支援註解、`export ` 前綴、含 `=` 的 Base64 值、引號內換行與 A→Z 鍵名排序，機密 `.env` 永不離開瀏覽器。
  3. **⌘K 指令清單與快取版本同步（`static/app.js`, `static/index.html`, `static/sw.js`, `static/manifest.json`）**：補齊 `CMDK_LOCAL_TOOLS` 至 34 項同步，升級至 `litebox-shell-v45`（`app.js?v=43`, `local-engines.js?v=16`, `toolbox.js?v=25`, `text-tools.js?v=9`）。
  4. **自動化驗證（`tests/test_stage57_social_kit_and_config_conv.py`）**：於 JSC 實測橫圖／直圖多比例置中裁切座標，以及 `.env → JSON → Docker YAML → .env` 與 `JSON → Query → JSON` 無損往返；同時由 Stage 47 JSC 語法防線即時攔截並修正模板反引號瑕疵。
- **驗證結果**：19/19 測試通過（1.38s）。

---

## Stage 58：文件轉換管線加密／損毀 PDF 前置攔截與全套 147 項測試檢查點

- **時間**：2026-12-05 05:44 (+08:00)
- **備份分支**：`backup/stage-58-doc-pipeline-hardening`
- **目標**：解決加密 PDF 進入壓縮／轉 Word／轉 PPTX／轉純文字／Vision LLM 時拋出原始英文 `document closed or encrypted` 與浪費 Ghostscript/OCR 算力的問題，並完成全系統回歸檢查點。
- **核心變更**：
  1. **統一安全 PDF 開啟預檢（`app/converters/doc_conv.py`, `app/converters/pdf_word.py`, `app/converters/llm_vision.py`）**：
     - 新增 `_open_unlocked_pdf()` 並套用於 `_compress_pdf`（啟動 Ghostscript 之前即攔截省下 100% 無效 CPU）、`_compress_pdf_pymupdf`、`_pdf_to_pptx`、`_extract_to_txt`、`convert_pdf_to_docx` 與 `convert_pdf_to_docx_via_llm`；
     - 加密 PDF 統一回傳繁中操作引導（「請先至『PDF 工具箱 → 解除密碼』移除密碼後再轉換或壓縮」），損毀 PDF 則安全攔截且零伺服器路徑外洩。
  2. **自動化驗證（`tests/test_stage58_doc_pipeline_hardening.py`）**：實測加密 PDF 在全部 5 條文件轉換路徑均正確攔截、損毀 PDF 零路徑外洩、臺灣 Excel Big5 編碼 CSV 無亂碼轉 TXT/DOCX/PDF，以及含 `<script>/<style>` 的 HTML 轉 Word 零程式碼殘留。
- **驗證結果**：全套 **147/147 測試通過**（35.65s）。

---

## Stage 59：PDF 瑞士刀擴充至 28 項（#27 每 N 頁批次拆檔打包 ZIP＋#28 專業頁首／頁尾向量標註）

- **時間**：2026-12-05 05:46 (+08:00)
- **備份分支**：`backup/stage-59-pdf-chunks-header-footer`
- **目標**：補足長份合約／成績單按固定頁數批次切檔打包，以及公文／簡報加上專業頁首頁尾與動態變數的高頻需求，維持純 PyMuPDF 毫秒級超低負載。
- **核心變更**：
  1. **#27 每 N 頁批次拆檔打包 ZIP（`split_chunks`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：按 1–200 頁固定步長無損切分多份 PDF（命名 `_p001-002.pdf`）並以 `ZIP_STORED` 近零 CPU 打包，內建單次上限 100 份防爆碟提示。
  2. **#28 專業繁中頁首／頁尾標註（`header_footer`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：支援繁中文字、`{page}`、`{total}`、`{date}` 動態變數與頂／底部微細向量分隔線，自動適配頁碼表達式與 `⌘K` 動態指令索引。
  3. **快取與 PWA 資訊同步（`static/sw.js`, `static/index.html`, `static/manifest.json`）**：升級至 `litebox-shell-v46`（`app.js?v=44`），同步為「28 項 PDF 瑞士刀＋34 項本地零算力百寶箱」。
  4. **自動化驗證（`tests/test_stage59_pdf_chunks_and_header_footer.py`）**：實測 5 頁每 2 頁拆分出 3 份無損 PDF ZIP、105 頁超百檔防爆碟攔截、動態日期／頁碼變數展開與空內容攔截。
- **驗證結果**：15/15 測試通過（1.63s）。

---

## Stage 60：HTTP 傳輸效能最佳化（SmartGZip 略過二進位下載、HEAD 健康檢查與隱藏 `NameError` 修復）

- **時間**：2026-12-05 05:49 (+08:00)
- **備份分支**：`backup/stage-60-http-perf-and-health`
- **目標**：消除 1C1G VPS 對已壓縮檔案下載重複 GZip 的 CPU 浪費、補齊監控探針標準 `HEAD /api/health`、封堵隱藏崩潰缺陷並把前置 `Content-Length` 防護推廣至 PDF 端點。
- **核心變更**：
  1. **智慧 GZip 中介層 `SmartGZipMiddleware`（`app/main.py`）**：保留對 JS / CSS / JSON / HTML / SVG 的 70–80% 出站壓縮，自動略過 `/api/jobs/{id}/download`、`/api/jobs/download-batch`、`/api/admin/db/backup` 與常見已壓縮二進位副檔名，徹底免去對 MP4/ZIP/PDF/JPG 白費 1C1G CPU，同時保留精確 `Content-Length` 下載進度條。
  2. **修復 `POST /api/jobs` 隱藏 `NameError` 缺陷（`app/main.py`）**：移除 `create_job()` 中重複的第二次 `check_memory_pressure()` 區塊（其內誤呼叫不存在的 `_close_all()`）。
  3. **監控探針與快取／權限標頭補齊（`app/main.py`）**：
     - `/api/health` 升級支援 `GET` 與 `HEAD`（`HEAD` 零序列化回應 200/503，完整相容 Uptime Kuma / Nginx / Caddy / Docker），並加上 `Cache-Control: no-store`；
     - `/icon.svg` 補上 `Cache-Control: public, max-age=86400`；
     - `Permissions-Policy` 補上 `display-capture=(self)` 以明確允許同源本地螢幕錄影（Tool #32）。
  4. **前置 `Content-Length` 413 攔截與非阻塞批次打包（`app/main.py`）**：`POST /api/pdf-tools` 與 `POST /api/pdf-tools/inspect` 於建立暫存目錄前即依 `Content-Length` 拒收超大請求；`POST /api/jobs/download-batch` 的 `ZIP_STORED` 封裝移入 `asyncio.to_thread()` 避免阻塞單一 Uvicorn 事件迴圈。
  5. **自動化驗證（`tests/test_stage60_http_perf_and_health.py`）**：實測 `HEAD`/`GET /api/health`、`no-store`、`display-capture=(self)`、`SmartGZipMiddleware` 文字壓縮＋二進位免壓縮與 `Content-Length` 保留、超大標頭前置 413，以及記憶體守衛單次呼叫回歸。
- **驗證結果**：17/17 測試通過（1.87s），冷啟動 RSS 與靜態完整度零退化。

---

## Stage 61：主工作台智慧拖放導流、重複檔略過與一鍵實戰情境預設（0% VPS 算力）

- **時間**：2026-12-05 05:51 (+08:00)
- **備份分支**：`backup/stage-61-smart-drop-and-presets`
- **目標**：讓日常最頻繁的轉檔情境一鍵到位、把原本拖入主工作台被拒收的純本地格式直接轉化為零上傳本地工具直達體驗，並杜絕重複拖入同一檔案浪費頻寬與配額。
- **核心變更**：
  1. **智慧拖放零算力導流 `resolveLocalDropRoute()`（`static/text-tools.js`, `static/app.js`）**：
     - 拖入 `.zip`、`.md`/`.markdown`、`.lbxenc`（輕匣 AES 加密檔）、`.srt`/`.vtt`/`.lrc`（字幕）、`.json`/`.env`/`.yaml`/`.yml` 至主拖放區時，不再只跳紅字錯誤，而是自動跳轉開啟對應的本地零算力百寶箱工具（`zip-lab` / `md-viewer` / `file-vault` / `subtitle` / `config-conv`）；
     - 同時 100% 維持後端 `POST /api/jobs` 對 `.zip` 與 `.md` 嚴格回傳 HTTP `400` 的產品不變量。
  2. **待處理區重複檔案略過（`static/app.js`）**：依檔名＋位元組大小＋最後修改時間比對，避免重複拖放同一檔案白費 VPS 頻寬與每日次數。
  3. **一鍵實戰情境預設列（`static/text-tools.js`, `static/app.js`, `static/styles.css`）**：
     - 照片（證件 ≤200KB／網頁 WebP／文件白底掃描／轉單頁 PDF）、影片（LINE/Discord ≤10MB／9:16 社群直片／純抽 MP3／轉動圖 GIF）、語音（會議語音極小／標準響度 MP3／免上傳轉 WAV）、PDF（Email 極致瘦身／轉可編輯 Word／抽純文字 TXT）共 14 組一鍵情境按鈕，主動引導走瀏覽器零算力路線並支援亮／暗雙主題。
  4. **快取版本同步（`static/sw.js`, `static/index.html`, `static/admin.html`, `static/app.js`, `static/toolbox.js`）**：升級至 `litebox-shell-v47`（`styles.css?v=16`, `app.js?v=45`, `toolbox.js?v=26`, `text-tools.js?v=10`）。
  5. **自動化驗證（`tests/test_stage61_smart_drop_and_presets.py`）**：於 JSC 實測全部 11 種本地格式導流與 14 組情境參數套用（含 `MOV → MP4` 切換與音訊本地 WAV 濾鏡歸零），並驗證後端 `.zip`/`.md` 仍回 400。
- **驗證結果**：22/22 測試通過（1.39s）。

---

## Stage 62：文件／OCR／數學方程式管線 OOM／遞迴崩潰防護與 Word 表格千倍效能修復

- **時間**：2026-12-05 06:13 (+08:00)
- **備份分支**：`backup/stage-62-doc-ocr-math-resilience`
- **目標**：針對 `html_docx.py`、`omml_math.py`、`ocr_worker.py`、`pdf_word.py` 與 `doc_conv.py` 執行深度邊界與爆記憶體（OOM / DoS）稽核，根除實戰中會讓 1C1G VPS 卡死或崩潰的隱患。
- **核心變更**：
  1. **根除 `python-docx` 巨型表格 $O(N^2)$ CPU 凍結缺陷（`app/converters/html_docx.py`, `app/converters/pdf_word.py`, `app/converters/doc_conv.py`）**：
     - 實測揭露 `tbl.cell(r, c)` 每次存取皆重掃整張表 XML，導致大表耗時高達 **18 分 39 秒（1,119s）**；
     - 全面改為一次性快取 `row.cells` 格線（$O(N)$），實測將 200×24 HTML 表格與 500×10 CSV 轉 Word 縮短至 **< 1 秒（超過千倍加速）**，並對單一 HTML 表格加上 `200 列 × 24 欄` 防爆記憶體上限。
  2. **XML 非法控制字元淨化與樣式邊界夾緊（`app/converters/html_docx.py`, `app/converters/omml_math.py`, `app/converters/doc_conv.py`）**：
     - 統一剝除 `\x00-\x08\x0b\x0c\x0e-\x1f\x7f`，杜絕畸形 TXT/CSV/HTML/LaTeX 觸發 `lxml` `ValueError: All strings must be XML compatible`；
     - 夾緊 `h1`–`h4` 字級（`6–36pt`）、負邊距與首行縮排，杜絕負值 OOXML 屬性。
  3. **防惡意深層巢狀 `RecursionError`（`app/converters/html_docx.py`, `app/converters/omml_math.py`）**：
     - DOM 解析樹限制最大深度 `48`，OMML LaTeX 解析器限制最大深度 `32` 與 `8,000` Token 上限，實測 800 層 `<div>` 與 500 層 `{{...}}` 皆安全通過不崩潰。
  4. **OCR 超大工程海報 DPI 自適應與單次頁數上限（`app/converters/ocr_worker.py`, `app/converters/pdf_word.py`）**：
     - 新增 `compute_safe_ocr_dpi()`（最長邊 ≤ 2800 px、總像素 ≤ 600 萬），標準 A4 維持 210 DPI 不降質，超大圖紙自動降算防單頁 >600 MB OOM；
     - 限制單次離線 OCR 最多 60 頁並提供「PDF 工具箱 → 每 N 頁拆檔」繁中引導，並將 `_ocr_result.json` 刪除移入 `finally` 確保零殘留。
  5. **自動化驗證（`tests/test_stage62_doc_ocr_math_resilience.py`）**：實測 XML 控制字元、800 層 HTML、500 層 LaTeX、200×24 HTML 表格與 500×10 CSV 表格 < 5s 效能回歸、海報 DPI 夾緊與 65 頁 OCR 攔截。
- **驗證結果**：18/18 測試通過（2.79s）。

---

## Stage 63：零算力百寶箱擴充至 36 項（#35 ISO 標準條碼產生器＋#36 JSON 語意 Diff 與 TS / Python 型別產生）

- **時間**：2026-12-05 06:16 (+08:00)
- **備份分支**：`backup/stage-63-barcode-and-json-studio`
- **目標**：將本地零算力百寶箱推進至 **36 項**（全站累積 28 項 PDF 瑞士刀＋36 項零算力百寶箱＝**64 項專精工具**），滿足物流／零售／書碼標籤印製與 API 開發者離線結構比對與型別產出需求，消耗 0% VPS 資源。
- **核心變更**：
  1. **#35 離線標準條碼產生器（`barcode-gen`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 純原生實作 ISO/IEC 15417（Code 128-B，全 ASCII 物流單號／SKU／資產編號）與 ISO/IEC 15420（EAN-13，12 位自動補算檢核碼／13 位即時檢核，含長短護欄線）；
     - 支援即時純向量 `.SVG` 與 2x 高清白底 `.PNG` 匯出（套用 `clampCanvasDimensions` 與 `releaseCanvas` 安全釋放）。
  2. **#36 JSON 深度語意比對與型別產生器（`json-studio`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - `diffJsonSemantic()` 忽略物件鍵順序與空白縮排，遞迴精準找出新增／移除／變更路徑；
     - 一鍵由私密 API 回應離線產生巢狀 TypeScript `export interface`、Python 3.12 `@dataclass` 與扁平化點記路徑（資料絕不離機）。
  3. **⌘K 指令清單與快取版本同步（`static/app.js`, `static/index.html`, `static/sw.js`, `static/manifest.json`）**：同步 `CMDK_LOCAL_TOOLS` 至 36 項，升級至 `litebox-shell-v48`（`app.js?v=46`, `toolbox.js?v=27`, `text-tools.js?v=11`）。
  4. **自動化驗證（`tests/test_stage63_barcode_and_json_studio.py`）**：於 JSC 數學驗證全部 107 組 Code 128 碼表與真實 ISBN-13 `978-0-14-300723-4`，驗證 JSON 語意 Diff 與 TypeScript 輸出，並以 Python `ast.parse()` 驗證生成的 Python `@dataclass` 語法完全合法。
- **驗證結果**：24/24 測試通過（1.46s）。

---

## Stage 64：多使用者併發佇列、原子防重複退額、取消期機密抹除與 SQLite WAL 壓測

- **時間**：2026-12-05 06:18 (+08:00)
- **備份分支**：`backup/stage-64-concurrency-and-soak`
- **目標**：封堵多使用者併發排程下的取消競態、重複退額與排隊取消殘留記憶體機密風險，並以 8 執行緒壓測驗證 SQLite WAL 與暫存目錄零殘留。
- **核心變更**：
  1. **原子單次退額鎖 `JobRecord.claim_refund_charge()`（`app/queue_manager.py`, `app/main.py`）**：以鎖保護 `_quota_refunded` 旗標，確保任何取消／逾時／失敗／關機競態下同一筆任務最多退還一次每日配額。
  2. **排隊取消即時抹除記憶體機密 `JobRecord.scrub_secrets()`（`app/queue_manager.py`）**：於 `delete_job()`、`stop()` 與 `_worker_loop_run()` `finally:` 皆立即抹除 `llm_config`、`pdf_password` 與 `redact_terms`。
  3. **執行中臨界取消競態防護（`app/queue_manager.py`）**：在 `_executor_fn` 返回後立刻二次檢查 `job.is_cancelled()`，避免剛完成瞬間取消仍錯誤標為 `done` 且殘留暫存檔。
  4. **多執行緒併發壓測（`tests/test_stage64_stress_and_soak.py`）**：實測多身分（`admin > user > guest`）插隊排序與跨身分匿名隱私隔離、臨界取消與排隊取消零殘留、8 執行緒 45 次併發搶 30 筆配額精準放行 30 筆零鎖死錯誤，以及 `PRAGMA quick_check`。
- **驗證結果**：17/17 測試通過（2.48s）。

---

## Stage 65：Service Worker 版號資產 Cache-First、圖片解壓炸彈／長圖上限防護與容器安全加固

- **時間**：2026-12-05 06:19 (+08:00)
- **備份分支**：`backup/stage-65-image-sw-container`
- **目標**：進一步降低 1C1G VPS 靜態檔重驗證負載並完善 PWA 捷徑離線啟動、補齊圖片解壓炸彈與超長截圖規範上限防護，並收緊 Docker 容器權限與行程上限。
- **核心變更**：
  1. **Service Worker Cache-First 與 PWA 離線捷徑回退（`static/sw.js`）**：
     - 升級至 `litebox-shell-v49`，帶 `?v=` 版號的不可變靜態資產全面改採 **Cache-First**（0 ms 秒開、每次重新整理免去 10+ 次 VPS HTTP 請求）；
     - 導覽請求（含 PWA 捷徑 `/?tab=toolbox` 等）離線自動回退快取主殼 `/`，並直接放行跨網域請求。
  2. **圖片解壓炸彈繁中防護與長圖格式上限夾緊（`app/converters/image_conv.py`）**：
     - 全路徑捕獲 `Image.DecompressionBombError`（含 OCR 轉 Word 路徑）轉譯為友善繁中錯誤提示，不外洩 Pillow 英文訊息；
     - 超過 `16383 px` 的超長拼接圖轉 `.webp` 時自動等比縮放符合 WebP 硬上限；轉 `.pdf` 時自動符合 PDF 1.7 MediaBox `14400 pt` 上限。
  3. **Docker / Compose 安全隔離與極輕量探針（`Dockerfile`, `docker-compose.yml`）**：
     - 健康檢查改用 Stage 60 新增的零序列化 `HEAD /api/health`；
     - `docker-compose.yml` 加上 `cap_drop: [ALL]` 與 `pids_limit: 128` 防止容器內任何失控分支。
  4. **自動化驗證（`tests/test_stage65_image_sw_and_container.py`）**：實測解壓炸彈繁中攔截、`8×20000` 超長圖轉 WebP / PDF 自動合規夾緊，以及 SW 與容器安全組態守衛。
- **驗證結果**：16/16 測試通過（1.37s）。

---

## Stage 66：PDF 瑞士刀突破 30 項（#29 一鍵頁序倒轉＋#30 智慧插入筆記空白頁）與全套 171 項回歸檢查點

- **時間**：2026-12-05 06:23 (+08:00)
- **備份分支**：`backup/stage-66-pdf-reverse-and-blank`
- **目標**：將 PDF 瑞士刀推進至 **30 項**（全站累積 30 項 PDF 瑞士刀＋36 項零算力百寶箱＝**66 項專精工具**），並補齊 `ocr_worker.py` 延遲匯入與整包測試隔離，確保全套 171 項測試 100% 通過。
- **核心變更**：
  1. **#29 一鍵頁序倒轉（`reverse_pages`）（`app/converters/pdf_tools.py`, `static/index.html`, `static/app.js`）**：純 PyMuPDF 無損整份反轉排序，拯救反向送紙掃描或簡報倒序，毫秒級完成、零畫質損耗。
  2. **#30 智慧插入筆記空白頁（`insert_blank`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：支援三種模式——每頁後插白紙（`after_each`，iPad／GoodNotes 講義筆記神器）、奇數頁檔尾自動補偶（`pad_even`，雙面列印防串頁）、指定頁碼後插入（`after_selected`）；插入空白頁自動繼承前頁直／橫向尺寸，內建 600 頁防爆上限。
  3. **OCR 子行程延遲匯入與測試隔離修復（`app/converters/ocr_worker.py`, `tests/test_stage59*.py`, `tests/test_stage60*.py`）**：將 `rapidocr`／`onnxruntime`／`numpy`／`PIL`／`pymupdf` 移入函式內延遲匯入，確保主行程匯入輔助函式永不汙染 `sys.modules`；補齊 Stage 59/60 管理員測試認證隔離避免串跑撞訪客 3 次/天真實配額。
  4. **快取版本同步（`static/sw.js`, `static/index.html`, `static/manifest.json`）**：升級至 `litebox-shell-v50`（`app.js?v=47`），同步為「30 項 PDF 瑞士刀＋36 項本地零算力百寶箱」。
  5. **自動化驗證（`tests/test_stage66_pdf_reverse_and_blank.py` + 全套 `tests/`）**：實測 `reverse_pages` 與三種 `insert_blank` 模式（含橫向 842×595 尺寸繼承），並跑完完整測試套件。
- **驗證結果**：全套 **171/171 測試通過**（37.93s）。

---

## Stage 67：自架內網 HTTP 剪貼簿降級相容層與瀏覽器 Blob URL 自動回收防護

- **時間**：2026-12-05 06:25 (+08:00)
- **備份分支**：`backup/stage-67-lan-http-clipboard-and-blobs`
- **目標**：解決自架使用者以內網純 HTTP IP（如 `http://192.168.x.x:8000`）開啟 LiteBox 時，瀏覽器禁用 `navigator.clipboard` 導致全站 11 處複製按鈕失效的問題，並杜絕長時間本地批次轉檔造成瀏覽器 Blob URL 記憶體洩漏。
- **核心變更**：
  1. **統一跨協議安全複製層 `copyTextSafe()`（`static/text-tools.js`, `static/toolbox.js`, `static/app.js`, `static/admin.js`）**：
     - 優先使用 `navigator.clipboard.writeText()`，於非 HTTPS 內網或權限受限環境自動無縫降級為隱藏 `<textarea>`＋`document.execCommand("copy")` 並清理 DOM；
     - 全數替換 `toolbox.js`（9 處）、`app.js`（錯誤訊息複製）與 `admin.js`（邀請碼與診斷 JSON 複製）共 11 處裸剪貼簿呼叫。
  2. **本地任務 Blob URL 上限淘汰與離頁釋放（`static/app.js`）**：
     - 新增 `pushLocalJob()` 限制記憶體內 `state.localJobs` 上限 40 筆，超過時自動 `URL.revokeObjectURL()` 釋放最舊本地產物；
     - 掛載 `pagehide` 事件於離頁時釋放所有剩餘 `blobUrl`，並為本地多圖合 PDF 補上 `blob` 參照使其可參與本地 ZIP 批次打包。
  3. **快取版本同步（`static/sw.js`, `static/index.html`, `static/admin.html`）**：升級至 `litebox-shell-v51`（`app.js?v=48`, `admin.js?v=9`, `toolbox.js?v=28`, `text-tools.js?v=12`）。
  4. **永久回歸守衛（`tests/test_stage67_http_clipboard_and_blob_lifecycle.py`）**：於 JSC 模擬無 `navigator.clipboard` 內網環境實測降級複製，並永久守衛 `app.js` 與 `toolbox.js` 零裸呼叫。
- **驗證結果**：17/17 測試通過（1.38s）。

---

## Stage 68：認證安全深化（`X-Forwarded-For` 右向防偽、限流表抗洪水淘汰與超大 Cookie 攔截）

- **時間**：2026-12-05 06:27 (+08:00)
- **備份分支**：`backup/stage-68-auth-xff-hardening`
- **目標**：封堵反向代理後方透過偽造最左端 `X-Forwarded-For` 繞過訪客限額與暴力破解封鎖的漏洞、強化限流表滿載時抗洪水淘汰邏輯，並補齊登出 Cookie 安全屬性與超大 Token 前置攔截。
- **核心變更**：
  1. **標準由右至左 `X-Forwarded-For` 防偽解析（`app/auth.py`）**：受信任代理後方先以 `ipaddress.ip_address()` 嚴格驗證每一段 IP（濾除 XSS／非法字串），再由右至左略過受信任私網代理取第一個真實客戶端 IP，徹底阻斷偽造最左端假 IP 繞過訪客配額與防爆破，同時完整相容多層私網代理與純 LAN 自架環境。
  2. **抗單次假 IP 洪水淘汰策略（`app/auth.py`）**：限流桶超過 512 筆時改依 `(失敗次數, 最後時間)` 排序，優先淘汰單次探測鍵，杜絕攻擊者以隨機假 IP 洪水把自己已鎖定的高頻暴力破解紀錄擠出快取。
  3. **超大 Cookie 前置 256 字元攔截與一致登出屬性（`app/auth.py`, `app/main.py`）**：`verify_token` / `verify_user_token` / `verify_guest_token` 於 HMAC 計算前即拒收超過 256 字元的異常 Token；`clear_session_cookie` 補齊 `httponly` / `samesite="lax"` / `secure` 一致屬性。
  4. **自動化驗證（`tests/test_stage68_auth_xff_and_bucket_hardening.py`）**：實測最左端偽造 XFF、多層私網代理、非法字串注入、LAN 回退、600 筆單次洪水壓測下保留真實暴力破解鎖定，以及 5 KB 惡意 Cookie 拒收。
- **驗證結果**：14/14 認證與安全測試全數通過（2.47s）。

---

## Stage 69：零算力百寶箱擴充至 38 項（#37 萬用表格互轉工坊＋#38 無裁切留白／拍立得相框）

- **時間**：2026-12-05 06:29 (+08:00)
- **備份分支**：`backup/stage-69-table-forge-and-border-frame`
- **目標**：將本地零算力百寶箱推進至 **38 項**（全站累積 30 項 PDF 瑞士刀＋38 項零算力百寶箱＝**68 項專精工具**），補足 Excel/Markdown/SQL 表格離線互轉與社群攝影無裁切相框兩大高頻需求，0% VPS 負載。
- **核心變更**：
  1. **#37 萬用表格互轉工坊（`table-forge`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - `parseDelimitedOrMarkdownTable()` 自動辨識 Excel / Google Sheets 直接複製的 TSV、標準引號 CSV 與 Markdown 管線表格；
     - `convertTableToFormat()` 支援雙向轉出 Markdown、自動辨識數值／布林的 JSON、XSS 跳脫 HTML 表格、安全表名淨化與單引號跳脫的 SQL `INSERT INTO`、TSV 與補上 UTF-8 BOM 防臺灣 Excel 亂碼的 `.CSV` 下載。
  2. **#38 照片無裁切補邊相框／模糊延伸背景／拍立得卡片（`border-frame`）（`static/local-engines.js`, `static/toolbox.js`）**：
     - `computeLetterboxLayout()` 精算 IG 1:1 / 4:5、拍立得 3:4、寬螢幕 16:9 的零裁切置中排布；
     - 支援純白藝廊、暖米白相紙、霧黑相框與原圖高斯模糊延伸背景，並可加上底部拍立得字幕，全於瀏覽器 Canvas 匯出（0% VPS）。
  3. **⌘K 指令清單與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 38 項，升級至 `litebox-shell-v52`（`app.js?v=49`, `local-engines.js?v=17`, `toolbox.js?v=29`, `text-tools.js?v=13`）。
  4. **自動化驗證（`tests/test_stage69_table_forge_and_border_frame.py`）**：於 JSC 實測 TSV → Markdown → JSON / SQL 注入淨化 / HTML 跳脫 / CSV 含逗號往返，與橫直圖無裁切幾何驗算。
- **驗證結果**：24/24 測試通過（1.41s）。

---

## Stage 70：FFmpeg 影音管線升級（剪輯＋倍速輸入裁切修復、影片零重編碼直抽音軌與音訊壓縮防變大）

- **時間**：2026-12-05 06:31 (+08:00)
- **備份分支**：`backup/stage-70-ffmpeg-speed-trim-and-stream-copy`
- **目標**：修復剪輯搭配 0.5x 慢動作時被錯誤腰斬時長的隱藏缺陷、進一步為 1C1G 影片抽音軌啟用零重編碼直出，並補齊音訊壓縮防變大與中繼檔零殘留保護。
- **核心變更**：
  1. **剪輯＋倍速精準輸入裁切（`app/converters/video_conv.py`, `app/converters/audio_conv.py`）**：將 `-t` 移至 `-i` 前方作為輸入段長裁切，實測剪輯 1.5 秒並開 0.5x 慢動作完整輸出 3.0 秒（不再於 1.5 秒被腰斬），同時少解碼尾段多餘影格更省 CPU。
  2. **影片零重編碼直抽音軌 `-c:a copy`（`app/converters/video_conv.py`）**：當影片音軌編碼與目標格式一致（AAC→`.m4a`、MP3→`.mp3`、Opus→`.opus`）且無變速／單聲道需求時，直接走 `-vn -map 0:a:0 -c:a copy`（近 0% CPU、零音質損耗，相容性不足時自動無縫退回重編碼）。
  3. **明確串流映射與同路徑防呆（`app/converters/video_conv.py`, `app/converters/audio_conv.py`）**：標準轉碼明確指定 `-map 0:v:0 -map 0:a:0?` 避開內嵌封面圖／GoPro `gpmd`／iPhone `tmcd` 軌道干擾；新增同路徑輸入／輸出防碰撞保護。
  4. **音訊壓縮防越壓越大與 `afconvert` 中繼檔清理（`app/converters/audio_conv.py`）**：純同格式壓縮若輸出反大於原檔，自動保留最小原檔；將 macOS `afconvert` 暫存 WAV 刪除移入 `finally` 確保零殘留。
  5. **真實 FFmpeg 自動化驗證（`tests/test_stage70_ffmpeg_speed_trim_and_stream_copy.py`）**：以真實 FFmpeg 實測 0.5x 慢動作剪輯影片與音訊完整倍增片長、AAC→M4A 命中 `-c:a copy` 與 24k MP3 壓縮保底保留原檔。
- **驗證結果**：8/8 影音測試全數通過（2.73s）。

---

## Stage 71：突破 70 項專精工具里程碑（#39 繁中盤古之白與 AI 貼文淨化排版＋#40 Before/After 前後對比圖）

- **時間**：2026-12-05 06:33 (+08:00)
- **備份分支**：`backup/stage-71-zh-typeset-and-ab-compare`
- **目標**：將本地零算力百寶箱推升至 **40 項**（全站累積 **30 項 PDF 瑞士刀＋40 項零算力百寶箱＝70 項專精工具**），解決日常整理 AI 生成中文草稿與製作前後對比展示圖兩大高頻痛點，消耗 0% VPS 算力。
- **核心變更**：
  1. **#39 繁中盤古排版・AI 淨化器（`zh-typeset`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - `formatZhTypeset()` 實作完全冪等的中英數「盤古之白」補空、臺灣全形標點校正（含中英混排逗號與全形括號後標點，同時自動保護 URL、`3.14` 小數點與 `10:30` 時間戳不被誤傷），並可一鍵剝除 ChatGPT/Gemini/Claude 的 `###`／`**粗體**`／反引號與列表符號，直接貼至 LINE／Word／社群。
  2. **#40 Before / After 前後對比圖產生器（`ab-compare`）（`static/local-engines.js`, `static/toolbox.js`）**：
     - `computeAbCompareLayout()` 支援左右並排（`1440×900`）與上下對比（`1080×1350`）兩款展示版型，自動等比置中裁切對齊、繪製白線分隔與可自訂膠囊標籤（「修改前」／「修改後」），全於瀏覽器 Canvas 匯出高清 JPG（0% VPS）。
  3. **⌘K 指令清單與快取版本同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 40 項，升級至 `litebox-shell-v53`（`app.js?v=50`, `local-engines.js?v=18`, `toolbox.js?v=30`, `text-tools.js?v=14`）。
  4. **自動化驗證（`tests/test_stage71_zh_typeset_and_ab_compare.py`）**：於 JSC 實測盤古空白、URL／時間／小數保護、AI Markdown 淨化與重複執行冪等性，並以測試即時發現與補齊中英混排逗號與右括號後標點規則；驗證 `30 + 40 = 70` 工具完整同步。
- **驗證結果**：24/24 測試通過（1.46s）。

---

## Stage 72：瀏覽器短片本地轉動態 GIF 零算力分流＋全站 70 項工具「最近使用快捷列」

- **時間**：2026-12-05 06:36 (+08:00)
- **備份分支**：`backup/stage-72-local-gif-offload-and-recent-tools`
- **目標**：進一步把高耗能的短片轉 GIF 任務直接下放客戶端瀏覽器執行（0% VPS CPU／零上傳），並在全站達 70 項工具規模後提供「最近使用」一秒直達捷徑。
- **核心變更**：
  1. **瀏覽器短片轉動態 GIF 零算力引擎（`static/local-engines.js`, `static/app.js`）**：
     - 新增純函式 `parseClientTimecodeSec()`、`computeVideoGifSchedule()` 與 `createVideoGifLocally()`；
     - 主工作台對 `≤ 12 秒` 且 `≤ 40 MB` 的 MP4/MOV/WebM 轉 `.GIF`（支援剪輯區間與倍速）自動改由瀏覽器抽幀＋純 JS LZW `gif-encoder.js` 本機合成，免去 VPS 雙通道 FFmpeg `palettegen`/`paletteuse` 算力消耗，且解碼失敗時自動無縫退回伺服器。
  2. **全站 70 項工具「最近使用（LRU）」快捷列與 `⌘K` 置頂（`static/text-tools.js`, `static/app.js`, `static/toolbox.js`）**：
     - 新增 `recordRecentToolEntry()` 與 `prioritizeRecentCommands()`，於 `localStorage` 記錄最近 6 項常用 PDF 與本地百寶箱工具；
     - 開啟 `⌘K` 空搜尋時常用工具自動浮現最頂端（標記「最近使用」），本地百寶箱頂部同步呈現 `#tb-recent-bar` 一鍵直達列（使用安全物件比對免除選擇器注入）。
  3. **快取版本同步（`static/sw.js`, `static/index.html`）**：升級至 `litebox-shell-v54`（`app.js?v=51`, `local-engines.js?v=19`, `toolbox.js?v=31`, `text-tools.js?v=15`）。
  4. **自動化驗證（`tests/test_stage72_local_gif_offload_and_recent_tools.py`）**：於 JSC 實測時間碼解析、剪輯＋2x 倍速 GIF 影格排程與上限夾緊、LRU 去重淘汰與 `⌘K` 置頂排序。
- **驗證結果**：23/23 測試通過（1.44s）。

---

## Stage 73：管理後台全量安全審計軌跡、OWASP CSV 公式注入防禦與 `litebox stats` CLI

- **時間**：2026-12-05 06:37 (+08:00)
- **備份分支**：`backup/stage-73-admin-audit-and-cli-stats`
- **目標**：消除管理端帳號／邀請碼高權限操作的審計盲區、收緊 CSV 匯出公式注入防線，並為 1C1G VPS 站長提供免開瀏覽器的 SSH 用量與安全事件速查指令。
- **核心變更**：
  1. **補齊 7 項高權限管理端操作審計日誌與非阻塞密碼雜湊（`app/main.py`）**：
     - `admin_create_user`（`user_created`）、`admin_update_user`（`user_updated`）、`admin_reset_password`（`user_password_reset`）、`admin_delete_user`（`user_deleted`）、`admin_create_invite`（`invite_created`）、`admin_toggle_invite`（`invite_toggled`）與 `admin_delete_invite`（`invite_deleted`）全數寫入 `audit_logs`；
     - 將 `admin_create_user` 與 `admin_reset_password` 的 PBKDF2 26 萬次運算移入 `asyncio.to_thread()` 避免阻塞單一事件迴圈。
  2. **OWASP CSV 公式注入縱深防禦（`app/main.py`）**：強化 `_csv_safe_cell()` 同步攔截前導空白／換行後夾帶 `= + - @`（如 `"  =1+1"`、`"\n+SUM(...)"`）的惡意儲存格。
  3. **輕量終端營運摘要 `litebox stats [--days N] [--json]`（`app/cli.py`）**：純標準庫＋SQLite 輸出帳號數、邀請碼數、近 N 日後端任務／AI 頁數／上傳流量與最新 5 筆安全審計事件，支援文字與 JSON 雙模式。
  4. **自動化驗證（`tests/test_stage73_admin_audit_and_cli_stats.py`）**：實測 7 類帳號／邀請碼異動全數留痕、前導空白公式注入攔截與 `litebox stats --days 7 --json` 正常輸出。
- **驗證結果**：13/13 測試通過（1.48s）。

---

## Stage 74：PDF 瑞士刀擴充至 32 項（#31 掃描跨頁對半拆單頁＋#32 裝訂／康乃爾筆記擴邊留白）

- **時間**：2026-12-05 06:39 (+08:00)
- **備份分支**：`backup/stage-74-pdf-spread-and-margins`
- **目標**：補齊學生／研究者／列印族最常遇到的兩大 PDF 痛點——把掃描書橫向雙欄跨頁無損拆成單頁，以及幫講義／論文加上裝訂打孔留白或右側筆記欄（純 PyMuPDF 向量無損、毫秒級執行）。
- **核心變更**：
  1. **#31 跨頁對半拆單頁（`split_spread`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 以 `show_pdf_page(..., clip=...)` 無損向量將橫向雙頁跨頁（如 A3 掃描書頁）對半拆成 2 頁單頁，同時自動原樣保留直向封面／版權頁；
     - 完整支援「左→右（橫排書／論文）」與「右→左（臺灣直排書／漫畫）」閱讀順序，並內建 600 頁上限防護。
  2. **#32 裝訂／筆記擴邊留白（`add_margins`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 提供 4 種常用版型：左側裝訂打孔邊（`+22mm`）、右側康乃爾筆記留白欄（`+68mm` 附淡灰虛分隔線）、四邊防列印切邊（`+15mm` / `+25mm`），100% 向量無損保留可選文字且支援頁碼範圍套用。
  3. **快取與 PWA 資訊同步（`static/sw.js`, `static/index.html`, `static/manifest.json`）**：升級至 `litebox-shell-v55`（`app.js?v=52`），同步為「32 項 PDF 瑞士刀＋40 項瀏覽器本地零算力百寶箱」（合計 **72 項專精工具**）。
  4. **自動化驗證（`tests/test_stage74_pdf_spread_and_margins.py`）**：實測直向封面保留＋橫向跨頁左→右／右→左拆分精準分離文字與頁寬，以及右側筆記欄擴邊後可選文字完好且非範圍頁不受影響。
- **驗證結果**：19/19 測試通過（2.37s）。

---

## Stage 75：客戶端二進位引擎強化（ZIP 串流解壓防炸彈與 CRC-32 校驗＋離線 QR Code 擴容至 Version 14）

- **時間**：2026-12-05 06:44 (+08:00)
- **備份分支**：`backup/stage-75-zip-stream-and-qr-v14`
- **目標**：修補純瀏覽器 ZIP 解壓面對「偽造標頭壓縮炸彈」與大於 64 KB 背壓死鎖的隱患、補上提取期 CRC-32 完整性驗證與 BiDi 偽裝檔名防護，並將零依賴離線 QR Code 編碼器容量一口氣擴充 70%（213 B → 362 B）。
- **核心變更**：
  1. **ZIP 串流防炸彈／防背壓死鎖、CRC-32 與 BiDi 淨化（`static/zip-reader.js?v=2`）**：
     - 新增 `decompressDeflateRawBounded()` 採並行寫入＋逐塊 `reader.read()`，徹底根除超過內部緩衝區高水位時的 TransformStream 死鎖，且一旦串流輸出超過 `MAX_SAFE_ENTRY_BYTES` 或偽造標頭膨脹比超標即刻 `reader.cancel()`＋`writer.abort()`，不等整份載入 RAM；
     - 新增標準 IEEE 802.3 `computeCrc32()` 並於 `extractZipEntryBytes()` 自動校驗 STORE／DEFLATE 抽出資料，即時攔截損毀或竄改檔案；
     - 強化 `safeZipEntryBasename()` 剝除 Unicode BiDi/RTLO（`\u202e` 等副檔名偽裝控制碼）、C0/C1 控制字元與 Windows 非法字元，並為中央目錄讀取補上嚴格邊界檢查。
  2. **離線 QR Code Version 11–14 擴容（+70%）與掃描強化（`static/qr.js?v=2`）**：
     - 完整擴充 ISO/IEC 18004 ECC Level M 對齊圖樣與 Reed-Solomon 分塊規格至 Version 14（`73×73`，上限自 213 位元組提升至 **362 UTF-8 位元組**，長 Wi-Fi / vCard / UTM 連結皆可零上傳生成）；
     - 補上 ISO 18004 遮罩評分 Rule 3（避開資料區類定位圖樣提升高密度條碼掃描率）、無 `TextEncoder` 環境的純 JS UTF-8 編碼後備，以及 `renderQrToSvg()` 顏色屬性防注入消毒。
  3. **快取版本同步（`static/toolbox.js?v=32`, `static/app.js?v=53`, `static/index.html`, `static/sw.js`）**：同步升級至 `litebox-shell-v56`。
  4. **自動化驗證（`tests/test_stage75_zip_stream_and_qr_v14.py`）**：實測 `computeCrc32` 與 Python `zlib.crc32` 逐位一致、1-bit 竄改攔截、RTLO 檔名剝除、串流炸彈第 3 塊立即中止，並以獨立純 Python ISO/IEC 18004 解碼器對 JS 產出的 V1／V7／V10／V11／V12／V13／V14 QR 矩陣逐塊驗算全部 Reed-Solomon 症候群全為 0 且還原原始 UTF-8 中文與 Emoji 100% 無誤。
- **驗證結果**：25/25 測試通過（1.66s）。

---

## Stage 76：資料庫與組態深度安全加固（防設定重設覆寫管理員密碼、LIKE 跳脫、邀請碼併發競態與 `.secret_key` 原子權限）

- **時間**：2026-12-05 06:46 (+08:00)
- **備份分支**：`backup/stage-76-db-and-config-hardening`
- **目標**：逐行稽核 `app/db.py` 與 `app/config.py`，清除低階 VPS 長期自架與管理後台實戰中的 6 項邊界安全與資料一致性缺陷。
- **核心變更**：
  1. **防設定重設誤覆管理員密碼（`app/db.py`）**：修正 `clear_settings()` 永久保留以底線開頭的內部狀態鍵（如 `_bootstrap_admin_fp`），避免站長點擊「重設設定」後下次重啟被 `.env` 舊 `ADMIN_PASSWORD` 覆寫已變更的管理密碼。
  2. **最後一位啟用管理員刪除保護與 PBKDF2 迭代上限防護（`app/db.py`）**：修正 `delete_user()` 查詢條件補齊 `AND is_active = 1`（杜絕存在停用管理員時誤刪最後一位啟用管理員導致全站鎖死）；`verify_password()` 新增 `10,000–2,000,000` 迭代合理區間防護，避免異常雜湊值引發 CPU 拒絕服務。
  3. **SQL `LIKE` 萬用字元跳脫與審計動作索引（`app/db.py`）**：新增 `_escape_like()` 並為 `list_users(search=...)` 與 `list_audit_logs(q=...)` 加上 `ESCAPE '\'`，杜絕搜尋 `_` 或 `%` 誤配整張表；補上 `idx_audit_logs_action` 索引加速管理端依事件類型篩選。
  4. **熱備份零碰撞 0600 建檔（`app/db.py`）**：`backup_to_path()` 暫存檔加入隨機 Token 避免並發備份碰撞，且於寫入前即以 POSIX `0600` 建立，消除寫入期間短暫全域可讀視窗。
  5. **`.secret_key` 原子 0600 建檔與 `.env` 嚴謹解析（`app/config.py`）**：`_load_or_create_secret_key()` 改為 `0700` 目錄＋`os.open(..., 0o600)` 暫存檔原子取代（消除 `write_text + chmod` TOCTOU）；`_load_dotenv()` 支援 `export ` 前綴、成對引號匹配與行尾註解剝除，同時保留密碼中的 `P@ss#1234` 與未配對尾引號。
  6. **自動化驗證（`tests/test_stage76_db_and_config_hardening.py`）**：實測重設設定後管理員新密碼不受重啟影響、LIKE 跳脫、停用備用管理員存在時仍攔截刪除最後啟用管理員、8 執行緒同時搶註冊 `max_uses=1` 邀請碼精準放行 1 筆、4 執行緒並發 0600 熱備份與 `.env`/`.secret_key` 測試。
- **驗證結果**：23/23 測試通過（1.51s）。

---

## Stage 77：零算力百寶箱擴充至 42 項（#41 離線 RFC 6238 TOTP 2FA 驗證碼＋#42 WCAG 2.1 無障礙色彩對比度與漸層工坊）

- **時間**：2026-12-05 06:49 (+08:00)
- **備份分支**：`backup/stage-77-totp-and-wcag`
- **目標**：將本地零算力百寶箱推升至 **42 項**（全站累積 **32 項 PDF 瑞士刀＋42 項零算力百寶箱＝74 項專精工具**），提供自架族／開發者免把 2FA 密鑰貼上網的純本地 TOTP 驗證器與設計師高頻的無障礙色彩對比／CSS 漸層工作台（0% VPS 負擔）。
- **核心變更**：
  1. **#41 離線 2FA 動態驗證碼 TOTP 計算／除錯器（`totp-auth`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 純原生實作 RFC 4648 `decodeBase32`/`encodeBase32`、FIPS 180-4 `sha1Bytes`、RFC 2104 `hmacSha1Bytes` 與 RFC 6238 `computeTotp()`，不依賴 `crypto.subtle`，因此在內網純 HTTP（如 `http://192.168.x.x:8000`）同樣 100% 離線運作；
     - 支援貼入原始 Base32 密鑰或完整 `otpauth://totp/...` URI、即時顯示當前驗證碼／下一期預覽與倒數秒數（僅於該分頁顯示且頁面可見時才更新，切走零耗電）、一鍵複製驗證碼與 `otpauth://` URI（經由 `copyTextSafe()`），密鑰絕不傳送亦不寫入 `localStorage`。
  2. **#42 WCAG 2.1 無障礙色彩對比度檢測・CSS 漸層工坊（`color-wcag`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 新增 `computeWcagContrast()` 精準計算 sRGB 相對亮度與對比度（即時顯示 AA 內文 ≥4.5 / AA 大字 ≥3.0 / AAA ≥7.0 等級）；
     - 新增 `suggestAccessibleColor()` 以二分搜尋最小色偏自動修正文字色通過 AA 4.5:1，並內建線性／放射 CSS 漸層預覽與一鍵複製程式碼。
  3. **⌘K 指令清單、PWA 清單與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 42 項，升級至 `litebox-shell-v57`（`app.js?v=54`, `toolbox.js?v=33`, `text-tools.js?v=16`）。
  4. **自動化驗證（`tests/test_stage77_totp_and_wcag.py`）**：於 JSC 以 RFC 6238 Appendix B 全部 6 組官方 SHA-1 測試向量（`t=59` 至 `t=20000000000`）逐筆驗證 100% 一致，並實測 WCAG 淺／深背景自動修色與 74 項工具完整同步。
- **驗證結果**：20/20 測試通過（1.45s）。

---

## Stage 78：全站前端樣式／列印／無障礙與管理後台審計篩選 100% 一致性守衛

- **時間**：2026-12-05 06:51 (+08:00)
- **備份分支**：`backup/stage-78-admin-audit-and-css-guards`
- **目標**：補齊管理後台審計事件篩選器遺漏的 9 種後端事件、加上繁中事件標籤與列印／減少動態無障礙樣式，並建立跨檔 CSS 變數與前後端審計動作 AST 永久守衛。
- **核心變更**：
  1. **管理後台 20 種審計事件完整對齊（`static/admin.html`, `static/admin.js?v=10`）**：
     - `#audit-action-filter` 補齊全部 9 種漏列事件（`user_created`、`user_updated`、`user_password_reset`、`user_deleted`、`invite_created`、`invite_toggled`、`invite_deleted`、`settings_exported`、`settings_reset_defaults`）與無障礙 `aria-label`；
     - `admin.js` 新增 `AUDIT_ACTION_LABELS` 繁中語意對照表與 `AUDIT_DANGER_ACTIONS` 警示徽章（滑鼠懸停仍可檢視原始事件鍵）。
  2. **列印樣式、減少動態與雙主題系統控制項同步（`static/styles.css?v=17`）**：
     - 新增 `@media print` 潔淨列印樣式（自動隱藏導覽列、分頁與按鈕，專注呈現報表與文件內容）；
     - 擴大 `@media (prefers-reduced-motion: reduce)` 覆蓋所有過渡動畫，並於 `:root` 補齊 `color-scheme: light`。
  3. **快取版本同步（`static/index.html`, `static/admin.html`, `static/sw.js`）**：升級至 `litebox-shell-v58`。
  4. **永久靜態守衛（`tests/test_stage78_admin_audit_and_css_guards.py`）**：跨全站所有 `.html`/`.js`/`.css` 掃描 `var(--...)` 零未定義引用，並以 Python AST 自動解析全部 `db.log_audit()` 呼叫，永久強制與 `admin.html` 篩選選單及 `admin.js` 標籤表 100% 一致。
- **驗證結果**：22/22 測試通過（1.51s）。

---

## Stage 79：PDF 瑞士刀擴充至 34 項（#33 流水號／證物編號 Bates 印章＋#34 目錄書籤與超連結結構抽取）

- **時間**：2026-12-05 06:54 (+08:00)
- **備份分支**：`backup/stage-79-pdf-bates-and-toc-links`
- **目標**：將 PDF 瑞士刀推進至 **34 項**（全站累積 **34 項 PDF 瑞士刀＋42 項瀏覽器零算力百寶箱＝76 項專精工具**），滿足法務／會計／合約歸檔逐頁流水編號與長篇電子書／手冊目錄與超連結一秒彙整需求，純 PyMuPDF 毫秒級完成、近零 VPS 負擔。
- **核心變更**：
  1. **#33 流水號／證物編號印章（`bates_stamp`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 支援自訂前綴（含英文等寬 Courier 如 `EXH-` 與繁體中文 `china-t` 如 `證物-`）、自訂起始編號、3–6 位補零位數、四角位置與指定頁碼範圍；
     - 端到端測試即時捕獲 `insert_textbox` 14.8pt 框高導致 Courier 文字被靜默省略之缺陷，隨即將框高放大至 22pt 並補上 `rc < 0` 回退 `insert_text`，確保每頁編號 100% 清晰可見且可選取。
  2. **#34 目錄書籤與超連結總覽抽取（`extract_toc_links`）（`app/converters/pdf_tools.py`, `static/index.html`, `static/app.js`）**：
     - 毫秒級抽出 PDF 階層式目錄樹（TOC）、所有外部 `https://`／`mailto:` 連結與對應頁碼、不重複網址數與內部跳轉連結數，輸出通用 `.txt` 結構報告（內建 2,000 筆防爆上限）。
  3. **快取與 PWA 資訊同步（`static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v59`（`app.js?v=55`），同步為「34 項 PDF 瑞士刀＋42 項瀏覽器本地零算力百寶箱」。
  4. **自動化驗證（`tests/test_stage79_pdf_bates_and_toc_links.py`）**：透過真實 `TestClient` 端到端驗證 ASCII 選擇頁編號、繁中左上角編號與階層目錄／外部連結／內部跳轉完整抽取。
- **驗證結果**：18/18 測試通過（1.73s）。

---

## Stage 80：全套 210+ 測試里程碑檢點與儲存層檔頭安全縱深強化（BOM 繞過封堵、Mach-O 與全格式檢驗）

- **時間**：2026-12-05 06:56 (+08:00)
- **備份分支**：`backup/stage-80-storage-magic-hardening`
- **目標**：完成全套測試與 1C1G CLI 資源體檢里程碑（210/210 通過、`litebox doctor` 0 錯誤 0 警告、主行程 RSS 44.8 MB），並深度稽核 `app/storage.py` 修補上傳檔頭檢驗與跨平台檔名安全缺口。
- **核心變更**：
  1. **封堵 UTF-8 BOM 腳本標頭繞過與 Mach-O 執行檔（`app/storage.py`）**：
     - 於 `validate_file_magic()` 比對前先剝除 UTF-8 BOM（`\xef\xbb\xbf`），徹底阻斷以 BOM 前綴繞過 `<?php`／`<script` 上傳封鎖（同時正常放行含 BOM 的合法 `.html`/`.svg`）；
     - 除 Windows PE (`MZ`)、Linux ELF (`\x7fELF`) 與 Shebang (`#!`) 外，同步封鎖 macOS Mach-O 32/64/Fat 二進位執行檔標頭。
  2. **補齊全格式魔術位元組檢驗（`app/storage.py`）**：將讀頭視窗溫和擴至 4 KB（零記憶體負擔），補齊 `.tiff`/`.tif`、`.ico`、`.svg`（須含 `<svg`）、`.avi`、`.opus`、`.heif`、`.m4v`、`.3gp` 的精準檔頭驗證。
  3. **Windows 保留裝置檔名防護（`app/storage.py`）**：`sanitize_filename()` 自動為 `CON`/`PRN`/`AUX`/`NUL`/`COM1–9`/`LPT1–9` 補上前導 `_`，避免 Windows 使用者下載時發生異常。
  4. **自動化驗證（`tests/test_stage80_storage_magic_and_checkpoint.py`）**：完成全套 `pytest` 210/210＋Stage 80 新增 3 項安全回歸（合計 213 項）與 `litebox check`/`doctor`/`stats` 全綠驗證。
- **驗證結果**：10/10 測試通過（1.95s），全站冷啟動 RSS 維持 **44.8 MB**（OCR 100% 隔離）。

---

## Stage 81：擴大客戶端零算力分流（純 JS OOXML `.DOCX` 引擎、Big5 智慧解碼、HTML 安全精簡與剪輯區間分鏡）

- **時間**：2026-12-05 07:01 (+08:00)
- **備份分支**：`backup/stage-81-client-docx-and-offload`
- **目標**：將主工作台高頻的 `.TXT → .DOCX` 與 `.CSV → .DOCX` 轉換徹底下放客戶端瀏覽器執行（0% VPS CPU／零上傳／免扣每日次數），同步修復臺灣 Big5 編碼檔案於瀏覽器端亂碼與 HTML 本地壓縮效能，並放寬影片 3×3 分鏡海報支援剪輯區間。
- **核心變更**：
  1. **純 JS 零依賴 OOXML Word（`.docx`）封裝引擎（`static/local-engines.js?v=20`, `static/app.js?v=56`）**：
     - 抽出支援保留內部斜線路徑的同步 `buildZipStoredBytes()`，並實作 `buildDocxBytesFromText()` 與 `buildDocxBytesFromCsv()`（內建 RFC 4180 CSV 解析器與非法 XML 1.0 控制字元淨化）；
     - 完整遵循 ISO/IEC 29500 WordprocessingML 規範（含 `word/styles.xml` 繁中字型預設、`A4` 版面與 `<w:tblGrid>` 格線定義——跨語言 `python-docx` 測試即時捕獲並補齊 `<w:tblGrid>` 必備節點），讓 `≤ 4 MB` 的 `TXT`/`CSV` 轉 `.docx` 於 5 毫秒內在瀏覽器直接完成。
  2. **臺灣 Big5／GB18030／UTF-16 智慧編碼解碼與 HTML 安全精簡（`static/local-engines.js`）**：
     - 新增 `decodeTextBytesSmart()` 自動依序嘗試 UTF-16 BOM → UTF-8 (fatal) → Big5 (fatal) → GB18030 (fatal)，解決原 `file.text()` 導致臺灣 Excel Big5 `.csv` 變亂碼問題，並補齊無 `TextDecoder` 環境之純 JS UTF-8 解碼後備；
     - 新增 `minifyHtmlSafe()` 於本地壓縮 `.html` 時以安全佔位符保護 `<pre>`/`<script>`/`<style>`/`<textarea>` 原樣不動，同時移除註解與冗餘空白。
  3. **影片 3×3 分鏡縮圖海報支援本地剪輯區間（`static/local-engines.js`, `static/app.js`）**：擴充 `computeStoryboardTimestamps(dur, count, startSec, endSec)`，即使指定了影片剪輯起迄時間，轉 3×3 `.JPG` 分鏡海報依然 100% 走瀏覽器本地執行。
  4. **快取版本同步（`static/toolbox.js?v=34`, `static/index.html`, `static/sw.js`）**：升級至 `litebox-shell-v60`。
  5. **跨語言自動化驗證（`tests/test_stage81_client_docx_and_offload.py`）**：於 JSC 生成原始 `.docx` 位元組並跨語言交由 Python `python-docx` 實地開啟驗收繁中段落、XML 特殊字元／控制字元淨化與原生 Word 3×3 表格，同步驗證 HTML 安全精簡與剪輯區間分鏡時間戳。
- **驗證結果**：22/22 測試通過（1.58s）。

---

## Stage 82：純前端單圖／多圖直轉 Word（`.DOCX`）零算力分流引擎（0% VPS CPU）

- **時間**：2026-12-05 07:02 (+08:00)
- **備份分支**：`backup/stage-82-client-image-to-docx`
- **目標**：讓主工作台「照片／SVG → `.DOCX`」以及本地百寶箱 #1「多圖合併」全數在瀏覽器端完成標準 OOXML Word 封裝，免去將多張高解析照片上傳至 1C1G VPS 與占用 `python-docx` 記憶體。
- **核心變更**：
  1. **純 JS 零依賴圖片內嵌 OOXML 引擎（`static/local-engines.js?v=21`）**：
     - 新增 `buildImagesDocxBytes()` 與 `buildImagesDocxBlob()`，依 ISO/IEC 29500 DrawingML 規範封裝 `word/media/imageN.*`、關聯表與 `<wp:inline>`，依 96 DPI EMU 自動等比適配 A4 可列印範圍（`159×232 mm`），橫圖與長直圖皆不變形不裁切，多圖自動每圖獨立置中一頁並逐張 `releaseCanvas()`。
  2. **主工作台與本地百寶箱雙入口接通（`static/app.js?v=57`, `static/toolbox.js?v=35`）**：
     - `canRunInBrowser()` 與 `processImageLocally()` 全面接通一般照片與 SVG 轉 `.docx`（搭配去白邊／掃描增強／浮水印／旋轉全於本機一次完成）；
     - 本地百寶箱 #1「多圖合 PDF / 長圖」新增「合併為標準 A4 Word (.DOCX，每圖一頁)」選項。
  3. **快取版本同步（`static/index.html`, `static/sw.js`）**：升級至 `litebox-shell-v61`。
  4. **跨語言自動化驗證（`tests/test_stage82_client_image_to_docx.py`）**：以 Pillow 產出真實 JPEG/PNG 送入 JSC 產生多圖 `.docx` 位元組，再交由 Python `python-docx` 實地解析驗證 `inline_shapes` 數量、A4 EMU 邊界、16:9 與 9:16 長寬比精準吻合、媒體位元組逐位一致與分頁符。
- **驗證結果**：19/19 測試通過（1.64s）。

---

## Stage 83：後端文件管線串流防 ZIP 炸彈、PDF→PPTX 1C1G 防 OOM 與子行程中止傳遞加固

- **時間**：2026-12-05 07:05 (+08:00)
- **備份分支**：`backup/stage-83-doc-ooxml-bomb-and-pptx-oom`
- **目標**：逐行稽核 `app/converters/doc_conv.py` 與 `app/converters/pdf_tools.py` 的 Office 媒體抽取路徑，徹底消除 1C1G 低階 VPS 面對偽造標頭 OOXML 壓縮炸彈、超大海報／百頁 PDF 轉簡報 OOM 與子行程取消漏殺的隱患。
- **核心變更**：
  1. **64 KB 分塊串流 OOXML 防壓縮炸彈（`app/converters/doc_conv.py`, `app/converters/pdf_tools.py`）**：
     - 新增 `_read_zip_member_bounded()` 並套用於 `_compress_ooxml()`，同步改寫 `_tool_extract_office_media()` 採 64 KB 分塊串流讀取，超過預算即刻於中途終止，杜絕偽造 ZIP 標頭 `file_size` 繞過檢查一次展開撐爆 1C1G RAM。
  2. **`PDF → PPTX` 1C1G 防爆記憶體與 XML 淨化（`app/converters/doc_conv.py`）**：
     - 設單次上限 `120` 頁（附「PDF 工具箱 → 每 N 頁拆檔」繁中引導）；
     - 逐頁依頁面尺寸自動夾緊渲染長邊 `≤ 2048 px`，防 4000×3000 pt 超大工程海報單頁吃掉數百 MB 記憶體；
     - 寫入投影片備忘稿前剝除非合法 XML 1.0 控制字元，杜絕 `python-pptx`/`lxml` 例外崩潰。
  3. **Ghostscript 中繼檔 `finally` 清理、取消傳遞與超長 TXT 段落上限（`app/converters/doc_conv.py`）**：
     - `_compress_pdf()` 的 `_gs_out.pdf` 移入 `try ... finally` 確保中止／逾時零殘留；
     - 補齊 `_extract_to_txt()`（含每 10 頁 PDF 中止檢查與 `doc → txt` 子行程）與 `txt/csv/html → doc` 的 `job=job` 傳遞；
     - 限制 `_text_source_to_docx()` 單次純文字上限 `20,000` 行防惡意巨型純文字撐爆記憶體。
  4. **自動化驗證（`tests/test_stage83_doc_ooxml_bomb_and_pptx_oom.py`）**：實測 512 KB Deflate 炸彈於 128 KB 中途即時攔截、125 頁 PDF 轉 PPTX 前置拒收、4000×3000 pt 海報夾緊 `≤ 2048 px` 與含 `\x07\x0c` 備忘稿正常產出，以及純文字行數上限截斷。
- **驗證結果**：15/15 測試通過（2.38s）。

---

## Stage 84：零算力百寶箱擴充至 44 項（#43 手寫透明簽名・電子紅章工坊＋#44 日期／工作天／時區／工時加總計算器）

- **時間**：2026-12-05 07:07 (+08:00)
- **備份分支**：`backup/stage-84-sig-stamp-and-date-calc`
- **目標**：將本地零算力百寶箱推升至 **44 項**（全站累積 **34 項 PDF 瑞士刀＋44 項零算力百寶箱＝78 項專精工具**），補足日常辦公最高頻的「透明簽名／傳統私章電子化」與「合約工作天／跨時區／工時加總計算」兩大零上傳離線需求。
- **核心變更**：
  1. **#43 手寫透明簽名板・傳統電子紅章工坊（`sig-stamp`）（`static/local-engines.js?v=22`, `static/toolbox.js?v=36`）**：
     - 支援滑鼠／觸控／Apple Pencil 手寫簽名（墨黑／鋼筆深藍／朱砂紅、2–10px 筆寬），下載時自動精準裁切透明背景最小外接框並即時 `releaseCanvas()`；
     - 新增 `computeSealLayout()` 支援傳統中文右起直排 2×2 方形私章（3 字自動補「印」）、圓形公司／核准章與橫式收訖日期章，透明底 `.PNG` 可直接匯入「PDF 工具箱 → 電子簽名／蓋章」，個人筆跡絕不離機。
  2. **#44 日期區間・工作天・全球時區・工時加總計算器（`date-calc`）（`static/text-tools.js?v=17`, `static/toolbox.js?v=36`）**：
     - 新增 `diffCalendarDates()`（精算自然年月日、總天數、週一～週五工作天與週末天，免除夏令時偏移）、`addBusinessDays()`（雙向加減工作天推算目標日期與繁中星期）、`sumDurationLines()`（支援 `HH:MM:SS`／`MM:SS`／`1.5h`／`35m`／`45s` 多格式工時與片長加總）及 `formatWorldClocks()`（7 大城市即時對照與一鍵複製）。
  3. **⌘K 指令清單、PWA 清單與快取同步（`static/app.js?v=58`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v62`，全站 78 項工具 100% 同步索引。
  4. **自動化驗證（`tests/test_stage84_sig_stamp_and_date_calc.py`）**：於 JSC 實測傳統私章右起直排座標、閏年跨月、週五 +1 工作天跳週一、多格式片長加總與 78 項跨檔完整度守衛。
- **驗證結果**：23/23 測試通過（1.60s）。

---

## Stage 85：CLI 安全資料庫還原閉環（`litebox db-restore`）、密鑰熵值診斷與動態設定布林注入防禦

- **時間**：2026-12-05 07:09 (+08:00)
- **備份分支**：`backup/stage-85-cli-restore-and-runtime-bounds`
- **目標**：補齊 1C1G VPS 災難復原最後一哩路（安全無 WAL 損毀的 `litebox db-restore`），並修復 `RuntimeConfigManager` 的 Python `bool` 轉 `int` 隱藏邊界漏洞與控制字元淨化。
- **核心變更**：
  1. **安全 SQLite 還原指令 `litebox db-restore --from <path> [--json]`（`app/cli.py`）**：
     - 還原前先以唯讀模式驗證來源檔 `PRAGMA quick_check` 與 4 張輕匣核心表存在，拒收任意外來／損毀檔案；
     - 自動為作用中資料庫建立 `pre-restore-<timestamp>.db` 安全快照，再透過 SQLite `.backup()` 原子寫入 `0600` 暫存檔並主動清除舊 `-wal`/`-shm` 防止殘留 WAL 重播損毀資料；
     - 同步為 `litebox db-backup` 預設備份目錄加上 POSIX `0700` 權限收緊、`litebox doctor` 補齊 `.secret_key` 權限與 `APP_SECRET_KEY` 長度健檢，以及 `litebox serve --port` 合法範圍驗證（1–65535）。
  2. **動態設定防布林轉整數與控制字元淨化（`app/runtime_config.py`）**：
     - `_clamp_int()` 嚴格拒收 `bool`（防 JSON 傳入 `{"guest_daily_jobs": false}` 被轉為 `0` 導致訪客每日無上限）；
     - 新增 `_clean_text_field()` 清除 `site_announcement` 與 `llm_model` 中的控制碼與 BiDi 覆寫字元。
  3. **自動化驗證（`tests/test_stage85_cli_restore_and_runtime_bounds.py`）**：實測布林拒收、控制字元剝除、`db-backup → 寫入 WAL → 外來檔拒收 → db-restore（含 pre-restore 快照驗證與 0600 權限）`、弱密鑰警告與無效埠號攔截。
- **驗證結果**：11/11 測試通過（1.92s）。

---

## Stage 86：突破 80 項專精工具里程碑（#45 電子名片 VCF／行事曆 ICS 產生器＋#46 IPv4 CIDR／Linux `chmod`／BigInt 進制計算器）

- **時間**：2026-12-05 07:12 (+08:00)
- **備份分支**：`backup/stage-86-card-ics-and-net-chmod`
- **目標**：將本地零算力百寶箱推進至 **46 項**（全站正式達成 **34 項 PDF 瑞士刀＋46 項零算力百寶箱＝80 項專精工具**），滿足跨裝置匯入聯絡人／會議行程與 VPS 自架網路權限換算兩大高頻需求（0% VPS 負擔）。
- **核心變更**：
  1. **#45 離線電子名片 `.VCF` 與行事曆邀請 `.ICS` 產生器（`card-ics`）（`static/text-tools.js?v=18`, `static/toolbox.js?v=37`）**：
     - `buildVcard3Text()` 遵循 vCard 3.0 UTF-8 規範與標準 CRLF 換行／特殊字元跳脫，支援一鍵下載 `.vcf` 或複製原始碼直貼離線 QR Code；
     - `buildIcsEventText()` 遵循 RFC 5545 iCalendar 規範（內建結束時間防呆與多行備註轉義），支援 Apple 行事曆／Google Calendar／Outlook 雙擊匯入。
  2. **#46 IPv4 CIDR 子網路・Linux `chmod`・BigInt 大數進制計算器（`net-chmod`）（`static/text-tools.js?v=18`, `static/toolbox.js?v=37`）**：
     - `calculateIpv4Cidr()` 以無號 32-bit 位元運算精準拆解網路位址、廣播位址、遮罩、Wildcard、可用主機範圍（含 RFC 3021 `/31` 與 `/32` 特例）與 RFC 1918／Loopback／CGNAT／Link-Local／公網分類；
     - `computeChmodFromOctal()` 內建 1C1G 自架常用快捷鈕（`0600`/`0700`/`0644`/`0755`）與一鍵複製指令；
     - `convertIntegerBases()` 以原生 `BigInt` 實作突破 $2^{53}$ 的 2/8/10/16 進位無損互轉與位元長度顯示。
  3. **⌘K 指令清單、PWA 清單與快取同步（`static/app.js?v=59`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v63`，全站 80 項工具 100% 同步。
  4. **自動化驗證（`tests/test_stage86_card_ics_and_net_chmod.py`）**：於 JSC 實測 vCard/ICS 轉義與時間防呆、`/24`/`/31`/`/32`/`/28` CIDR 邊界、80-bit `BigInt` 進制無損互轉與 80 項工具完整度守衛。
- **驗證結果**：23/23 測試通過（1.64s）。

---

## Stage 87：HTTP 安全縱深強化（全站 `/api/*` `no-store`、中文下載檔名修正、畸形 Referer 攔截與 500 零暫存路徑外洩）

- **時間**：2026-12-05 07:13 (+08:00)
- **備份分支**：`backup/stage-87-http-security-and-headers`
- **目標**：深度稽核 `app/main.py` 安全中介層、下載標頭與錯誤路徑，封堵反向代理誤快取、純中文下載隱藏檔名與 HTTP 500 暫存路徑外洩。
- **核心變更**：
  1. **全站 `/api/*` 一律強制 `Cache-Control: no-store`（`app/main.py`）**：涵蓋 `/api/info`（內含訪客 Cookie `Set-Cookie`）、`/api/auth/*` 與 `/api/jobs*`，杜絕前置 CDN／公司代理伺服器誤快取個人狀態或配額資訊。
  2. **下載標頭 `_build_content_disposition()` 強化（`app/main.py`）**：先剝除 `\r`/`\n`/`\x00`、跳脫分號，並修正純中文檔名（如 `合約書.pdf`）在舊客戶端 ASCII 後備退化為隱藏檔 `.pdf` 的瑕疵，改為 `download.pdf`。
  3. **CSRF 畸形無主機 `Referer` 一致攔截（`app/main.py`）**：與 `Origin` 驗證邏輯對齊，收到 `Referer: javascript:...` 等無有效主機字串時直接回傳 HTTP `403`。
  4. **三處上傳與批次打包 HTTP 500 零路徑外洩（`app/main.py`）**：移除 `create_job`、`create_pdf_tool_job` 與 `download_jobs_batch` 的 `detail=f"...{exc}"` 裸例外回傳，改由伺服器日誌記錄完整堆疊並對前端回傳乾淨繁中提示，杜絕外洩 `/tmp/` 或磁碟路徑。
  5. **自動化驗證（`tests/test_stage87_http_security_and_headers.py`）**：採先紅後綠 TDD 實測四項修復全部落實。
- **驗證結果**：14/14 測試通過（1.56s）。

---

## Stage 88：客戶端 GIF 灰階精度修復、百寶箱離頁記憶體回收與跨分頁外觀同步

- **時間**：2026-12-05 07:15 (+08:00)
- **備份分支**：`backup/stage-88-gif-gray-and-lifecycle`
- **目標**：修復純前端 GIF89a 編碼器中 4 組專用中間灰階索引從未被啟用的畫質缺陷、補上百寶箱離頁統一釋放全部預覽 Blob URL 與離屏 ImageBitmap，並支援主工作台與管理後台跨分頁即時深淺色同步。
- **核心變更**：
  1. **GIF89a 精細中性灰階命中與無 DOM 位元組介面（`static/gif-encoder.js?v=2`）**：
     - 修復原 `quantizeRgbaToGifIndices()` 僅命中 0–251 立方體索引而使 252–255 專用中間灰階 `[48, 112, 176, 224]` 閒置之問題，對近中性灰階像素比對歐氏誤差並精準選用，消除深色／淺色 UI 截圖轉 GIF 時的綠／紫偏色；
     - 抽出 `encodeFramesToGifBytes()` 並加上 `rgba.length >= width * height * 4` 邊界檢核。
  2. **本地百寶箱離頁記憶體回收（`static/toolbox.js?v=38`）**：掛載 `pagehide` 事件統一回收全部 9 組預覽 Blob URL（`audPreviewUrl`、`vfUrl`、`sqOutUrl`、`sqOrigUrl`、`svgPreviewUrl`、`gifPreviewUrl`、`micResultUrl`、`amOutUrl`、`srecUrl`）與 `abBmpA`/`abBmpB`。
  3. **跨分頁外觀即時聯動（`static/theme.js?v=2`）**：監聽 `window` `storage` 事件，在任一分頁切換深色／淺色／跟隨系統時，已開啟的主工作台與管理後台立即同步更新。
  4. **快取版本同步（`static/app.js?v=60`, `static/index.html`, `static/admin.html`, `static/sw.js`）**：升級至 `litebox-shell-v64`。
  5. **跨語言自動化驗證（`tests/test_stage88_gif_gray_and_lifecycle.py`）**：於 JSC 驗證索引 252–255 精準命中，並由 Python Pillow 實地解碼雙幀動畫 GIF 驗收 `(48,48,48)` 與 `(224,224,224)` 零色偏。
- **驗證結果**：24/24 測試通過（1.63s）。

---

## Stage 89：PDF 瑞士刀擴充至 36 項（#35 智慧自動生成階層目錄書籤＋#36 表單欄位與註解永久扁平化鎖定）

- **時間**：2026-12-05 07:18 (+08:00)
- **備份分支**：`backup/stage-89-pdf-bookmarks-and-flatten`
- **目標**：解決無目錄長篇論文／手冊閱讀不易以及填寫完 PDF 表單／螢光筆寄出後跨裝置跑版或遭竄改兩大痛點，純 PyMuPDF 毫秒級無損完成，將全站推升至 **82 項專精工具（36 項 PDF＋46 項本地零算力）**。
- **核心變更**：
  1. **#35 智慧自動生成階層目錄書籤（`auto_bookmarks`）（`app/converters/pdf_tools.py`, `static/index.html`）**：
     - 掃描頁面文字層以字數加權中位數決定正文基準字級，結合大於正文 1.18× 字級與中英章節編號模式（`第X章`/`Chapter`/`1.1`），自動分群為 1–3 層可點選階層大綱並嚴格遵守 PDF 合法父子層級規則，無損寫入 `doc.set_toc()`（上限 500 頁／400 書籤）。
  2. **#36 表單欄位與註解永久扁平化鎖定（`flatten_annotations`）（`app/converters/pdf_tools.py`, `static/index.html`）**：
     - 呼叫 PyMuPDF 原生 `doc.bake(annots=True, widgets=True)` 將互動表單填寫值、螢光筆與手寫註解永久烙印進靜態向量頁流，零畫質損耗且於 Windows / macOS / iOS / Android 顯示 100% 一致不跑版、不可再竄改。
  3. **快取與 PWA 資訊同步（`static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v65`（`app.js?v=61`），同步為「36 項 PDF 瑞士刀＋46 項瀏覽器本地零算力百寶箱」。
  4. **自動化驗證（`tests/test_stage89_pdf_bookmarks_and_flatten.py`）**：透過真實 `TestClient` 端到端驗證 3 頁文件精準產出 4 項兩層目錄書籤，以及表單欄位＋螢光筆扁平化後 `widgets == 0`、`annots == 0` 且填寫文字永久保留；並於測試階段即時修正 `_open_pdf_unlocked` 函式名稱。
- **驗證結果**：18/18 測試通過（1.75s）。

---

## Stage 90：影像與音訊後端 1C1G 記憶體／邊界防護加固＋全套 242 項回歸檢查點

- **時間**：2026-12-05 07:26 (+08:00)
- **備份分支**：`backup/stage-90-image-audio-hardening`
- **目標**：針對 `image_conv.py` 與 `audio_conv.py` 執行 1C1G 記憶體與參數邊界深度稽核，封堵高解析動態圖 OOM、透明 PNG 轉靜態 GIF 黑底、NaN 浮點影像與極端取樣率／無音軌錯誤外洩等缺陷，並完成全系統回歸與健康檢查點。
- **核心變更**：
  1. **動態多幀圖片 1C1G 記憶體預算與即時取消防護（`app/converters/image_conv.py`）**：
     - 新增 `_compute_anim_safe_max_dim()` 以 80 MB RGBA 總預算限制動態 GIF/WebP 展開尺寸（防止 1920×1080×180 幀直接配置 ~1.5 GB RAM 撐爆 1C1G），同步落實 WebP `16383 px` 上限；
     - `_save_animated_sequence()` 逐幀檢查 `job.is_cancelled()` 立即中斷並正確釋放旋轉後影格與調色盤記憶體。
  2. **靜態透明 PNG 轉 GIF 白底無黑邊、浮點 NaN 防護與 OCR 資源收口（`app/converters/image_conv.py`）**：
     - 靜態圖轉 `.gif` 改先 `_flatten_to_rgb()` 再建立自適應調色盤並於 `finally` 釋放，消除透明 PNG 轉 GIF 出現黑底光暈；
     - `_normalize_high_bit_depth()` 針對含 `NaN`/`Inf` 的 32-bit `F` 模式 TIFF 改以安全濾除歸一化（修正 Pillow `F` 模式 `ImagePointTransform` 無法呼叫 `math.isfinite` 的實戰陷阱）；
     - 照片離線 OCR 轉 Word 預先將超大照片限縮至 `≤ 2800 px` 並把暫存 `pymupdf` `pdoc.close()` 移入 `finally`。
  3. **音訊取樣率夾緊、浮點 `NaN`/`bool` 攔截與錯誤路徑去識別化（`app/converters/audio_conv.py`）**：
     - 新增 `_clamp_sample_rate()` 限制取樣率於 `8000–48000 Hz`，並對 `_clamp_audio_speed`/`_clamp_audio_fade`/`_clamp_audio_gain_db` 補上 `math.isfinite()` 與 `bool` 守衛；
     - macOS `afconvert` 備援路徑補上取消檢查；無音軌檔案翻譯為友善繁中「此檔案不含有效的音訊軌，無法轉換」，一般 FFmpeg 失敗經 `_sanitize_ffmpeg_reason()` 清洗本機路徑防資訊外洩。
  4. **自動化驗證與全套回歸檢查點（`tests/test_stage90_image_audio_oom_and_bounds.py` + 修正 6 項舊測試前向相容斷言）**：
     - 全套 **242/242 測試通過**（41.57s，含真實 Pillow 與真實 FFmpeg 端到端測試）；
     - `litebox check` 正常、`litebox doctor` **0 fail / 0 warn**，冷啟動主行程 RSS **44.5 MB**、`ocr_isolated: true`。
- **驗證結果**：242/242 全套測試通過（41.57s）。

---

## Stage 91：零算力百寶箱擴充至 48 項（#47 離線報價／請款單純淨列印＋#48 目錄樹與批次改名 ZIP 打包）

- **時間**：2026-12-05 07:30 (+08:00)
- **備份分支**：`backup/stage-91-invoice-and-tree-rename`
- **目標**：將瀏覽器本地零算力百寶箱推進至 **48 項**（全站累積 **36 項 PDF 瑞士刀＋48 項零算力百寶箱＝84 項專精工具**），滿足自由工作者／中小企業離線產出含稅報價請款單，以及開發者／專案經理生成目錄樹與批次檔案改名打包需求，消耗 0% VPS 算力。
- **核心變更**：
  1. **#47 離線報價單／請款單純淨列印產生器（`invoice-gen`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `parseInvoiceItemLines()`（支援 `|`、Excel Tab 與逗號分隔貼入）、`computeInvoiceTotals()`（支援臺灣 5% 外加稅／內含稅回推、折扣折讓與多幣別小數精度）、`buildInvoiceHtml()`（100% XSS 安全跳脫、內建 A4 `@media print` 獨立樣式）與 `buildInvoicePlainText()`；
     - 提供「列印 / 另存純淨 A4 PDF」（安全隱藏 iframe `Blob URL` 並於 `pagehide` 自動回收）、「下載獨立 `.HTML`」與「複製純文字明細（貼 LINE / Email）」，機密報價絕不離機。
  2. **#48 專案目錄樹 ASCII 產生器＋檔案批次改名打包（`tree-rename`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `buildAsciiDirectoryTree()`，支援直接選取資料夾（`webkitdirectory`）、多檔或貼上路徑清單，自動濾除 `.git`/`node_modules`/`__pycache__`/`.DS_Store` 並阻斷 `..` 遍歷，產出標準 `├── / └──` ASCII 與 Markdown 程式碼區塊；
     - 實作 `computeBatchRenamePlan()`，支援前綴／後綴、純文字／Regex 尋找取代、大小寫與 `snake_case`/`kebab-case`、補零流水號、非法檔名字元淨化與重複檔名自動去重（`_2`/`_3`），並整合 `buildZipStoredBlob()` 一鍵在瀏覽器端完成改名打包下載 `.ZIP`（0% VPS）。
  3. **⌘K 指令清單與快取版號同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 48 項，升級至 `litebox-shell-v66`（`app.js?v=62`, `toolbox.js?v=39`, `text-tools.js?v=19`）。
  4. **自動化驗證（`tests/test_stage91_invoice_and_tree_rename.py`）**：於 JSC 實測外加／內含 5% 營業稅與美元精度計算、`<script>` XSS 跳脫、ASCII 目錄樹濾噪與批次改名碰撞自動去重，並同步通過 Stage 43/47/67/78 全站靜態與 CSS 變數守衛。
- **驗證結果**：20/20 測試通過（0.72s）。

---

## Stage 92：影片與 Vision LLM 管線 1C1G 記憶體保護、參數邊界與錯誤去敏加固

- **時間**：2026-12-05 07:32 (+08:00)
- **備份分支**：`backup/stage-92-video-and-llm-hardening`
- **目標**：針對 `video_conv.py` 與 `llm_vision.py` 完成全線邊界與 1C1G OOM 深度稽核，消除極端直片轉動圖與超大工程圖紙 PDF 渲染的爆記憶體風險、封堵浮點 `NaN`/`bool` 參數繞過與敏感 URL／本機路徑外洩。
- **核心變更**：
  1. **影片管線參數邊界、長直片動圖雙向限縮與路徑清洗（`app/converters/video_conv.py`）**：
     - `parse_timecode()` 改為同時相容字串與數值輸入，並與 `_clamp_video_speed()`、`_clamp_target_size_mb()`、`_clamp_video_rotate()`、`_safe_nonneg_int()` 一致攔截 `NaN` / `Inf` / `bool` 與無效字串；
     - 影片轉動態 GIF 與動態 WebP 改用 `force_original_aspect_ratio=decrease` 雙向限縮寬高（防極端窄長直向錄屏在 `palettegen` 撐爆 1C1G RAM）；
     - 快速換殼／音軌直抽退回重編碼前補上 `job.is_cancelled()` 檢查；FFmpeg 錯誤訊息經 `_sanitize_video_ffmpeg_reason()` 清洗本機暫存路徑並翻譯無效音視軌提示。
  2. **Vision LLM 超大圖紙安全 DPI、圖片解壓炸彈與連線錯誤去敏（`app/converters/llm_vision.py`）**：
     - 新增 `_compute_safe_vision_dpi()` 依頁面點數動態計算 1C1G 安全渲染 DPI（標準 A4 維持清晰 ~158 DPI，100 英吋工程藍圖自動降至 36 DPI 免配數百 MB pixmap），並於 `finally` 釋放暫存 `PIL.Image`；
     - `_encode_pil_for_vision()` 補齊透明調色盤 `P` 模式白底合成與暫時物件釋放；`convert_image_to_docx_via_llm()` 套用 8,000 萬像素上限、支援獨立載入 HEIC、攔截 `DecompressionBombError`／損毀圖檔並補齊取消前置檢查；
     - `httpx.RequestError` 錯誤訊息改僅顯示 `scheme://netloc`，絕不外洩 URL 查詢參數中的敏感金鑰。
  3. **自動化驗證（`tests/test_stage92_video_and_llm_hardening.py`）**：以真實 FFmpeg 實測 120×960 長直片轉 GIF 高度受控 `≤ 480px`，驗證 100 英吋圖紙安全 DPI、透明調色盤白底合成、損毀／取消攔截與 `?key=` 去敏，並確認主行程冷啟動 RSS 隔離零退化。
- **驗證結果**：10/10 測試通過（1.45s）。

---

## Stage 93：PDF 瑞士刀擴充至 38 項（#37 PDF 表格抽成 Excel CSV＋#38 護眼深色夜間閱讀版）

- **時間**：2026-12-05 07:34 (+08:00)
- **備份分支**：`backup/stage-93-pdf-tables-and-dark-mode`
- **目標**：將 PDF 瑞士刀推進至 **38 項**（全站累積 **38 項 PDF 瑞士刀＋48 項瀏覽器零算力百寶箱＝86 項專精工具**），以純 PyMuPDF 原生引擎極低資源滿足財報表格轉 Excel 與夜間護眼閱讀兩大剛需。
- **核心變更**：
  1. **#37 PDF 表格精準抽取轉 Excel CSV（`extract_tables_csv`）（`app/converters/pdf_tools.py`, `static/index.html`, `static/app.js`）**：
     - 呼叫 PyMuPDF 原生 `page.find_tables()` 毫秒級抽取框線表格（免 Java／OpenCV），支援頁碼範圍與單次 120 頁防爆保護；
     - 輸出帶 UTF-8 BOM 的 `_tables.csv`（臺灣 Excel 雙擊直接開啟零亂碼），並以 `_safe_csv_table_cell()` 防範 Excel 公式注入同時完整保留合法財務正負數（如 `-1250.5`、`+3.5%`）。
  2. **#38 護眼深色夜間閱讀模式轉換（`invert_dark_mode`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 依頁面物理尺寸動態計算安全渲染 DPI，以 C++ 層 `pix.invert_irect()` 與查表 LUT 提供「柔和深炭護眼模式（`soft_slate`，降低 OLED 刺眼反差）」與「純黑高對比反相模式（`pure_invert`）」；
     - 逐頁釋放暫存像素保護 1C1G 記憶體（單次上限 100 頁），全份轉換時完整繼承原始 PDF 目錄書籤。
  3. **快取與 PWA 資訊同步（`static/index.html`, `static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v67`（`app.js?v=63`），同步「全部 (38)」與 38 PDF + 48 本地說明。
  4. **自動化驗證（`tests/test_stage93_pdf_tables_and_dark_mode.py`）**：透過真實 `TestClient` 端到端實測 UTF-8 BOM CSV 抽取、負數保留與 `=SUM(...)` 公式跳脫、無表格友善繁中提示、以及 `soft_slate`／`pure_invert` 像素與目錄書籤繼承。
- **驗證結果**：18/18 測試通過（1.14s）。

---

## Stage 94：PWA 離線零算力模式感測、Docker CLI 入口與 1C1G 生產部署安全加固

- **時間**：2026-12-05 07:36 (+08:00)
- **備份分支**：`backup/stage-94-offline-and-deploy-hardening`
- **目標**：強化斷網或伺服器重啟期間的離線零算力體驗，並修補一鍵 VPS 部署腳本的強密碼與權限缺口，補齊容器內 CLI 與 1C1G 反向代理範本。
- **核心變更**：
  1. **PWA 離線零算力橫幅與安全 URL 分頁定位（`static/index.html`, `static/app.js`, `static/sw.js`）**：
     - 新增 `#offline-banner` 與「前往本地百寶箱」一鍵切換按鈕，監聽 `online`/`offline` 與 `bootWorkbench()` 連線失敗自動浮現提醒（48 項百寶箱與本地照片／純文字引擎仍 100% 離線可用），恢復連線自動重新同步；
     - 修正 `applyInitialTabFromUrl()` 改以 `el.dataset.mode === tab` 安全比對消除選擇器注入，同步升級至 `litebox-shell-v68`（`app.js?v=64`）。
  2. **Docker 容器內建零膨脹 `litebox` CLI（`Dockerfile`）**：
     - 透過 `/usr/local/bin/litebox` 輕量 Python 入口註冊 CLI（不需安裝 `hatchling`、不重複拷貝套件空間），支援直接執行 `docker exec litebox litebox doctor` / `stats` / `db-backup` / `db-restore`。
  3. **VPS 一鍵部署腳本安全修復與 1C1G 反代範本（`deploy/vps-setup.sh`, `deploy/Caddyfile.example`, `deploy/nginx.conf.example`）**：
     - 修復 `vps-setup.sh`：`read -r -s` 隱藏管理員密碼輸入、以 `umask 077`＋`chmod 600` 原子保護 `.env`、改用 `awk` `ENVIRON` 安全寫入鍵值杜絕強密碼含 `| & \ /` 被 `sed` 損毀，並將 `vm.swappiness=20` 持久化至 `/etc/sysctl.d/99-litebox-swap.conf`；
     - 新增 1C1G 生產級 `Caddyfile.example` 與 `nginx.conf.example`（220 MB 上傳上限、`620s` 長轉碼逾時、關閉反代緩衝省 RAM 與標準 `X-Forwarded-*` 標頭）。
  4. **自動化驗證（`tests/test_stage94_offline_and_deploy_hardening.py`）**：實測 `bash -n` 語法與強密碼 `P@ss|w0rd&123\test/ok$99` 寫入 `.env` 且鎖定 `0o600`，驗證反代範本、容器 CLI 與前端離線模式，同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：18/18 測試通過（0.69s）。

---

## Stage 95：純 JS `HTML → .DOCX` 零上傳分流＋本地百寶箱 50 項里程碑（#49 金融大寫金額／羅馬數字＋#50 離線統計分析與直方圖）

- **時間**：2026-12-05 07:39 (+08:00)
- **備份分支**：`backup/stage-95-html-docx-and-50-local-tools`
- **目標**：再把 `.html`/`.htm`（≤ 4 MB）轉 Word `.docx` 徹底下放至瀏覽器零算力執行，並正式把本地零算力百寶箱推進至 **50 項里程碑**（全站累積 **38 項 PDF 瑞士刀＋50 項零算力百寶箱＝88 項專精工具**）。
- **核心變更**：
  1. **瀏覽器純 JS `HTML → .DOCX` 結構化 OOXML 引擎（`static/local-engines.js`, `static/app.js`）**：
     - 新增 `buildDocxBytesFromHtml()`，免 DOM 即可剝除 `<script>/<style>/<noscript>`，依原文順序保留 `<h1>`–`<h4>` 字級、`<p>`、HTML 實體解碼、`<li>` 項目符號與原生 `<table>` 表格（含 `<w:tblGrid>`、`<w:tblHeader/>` 與表頭底色），接軌 `processTextDocumentLocally()`，使 `TXT`/`CSV`/`HTML` → `.DOCX` 全部 0% VPS 算力零上傳完成。
  2. **#49 金融大寫金額與羅馬數字雙向換算（`zh-money`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作字串級高精度 `numberToZhFinancial()`（臺灣銀行支票／合約標準「壹貳參…元整／角分」，最高千億級、精準處理跨萬億節連續零）、`numberToEnFinancial()` 英文合約大寫與正規 `arabicToRoman()` / `romanToArabic()`（1–3999，拒收 `IIII` 等非正規寫法）。
  3. **#50 離線資料統計分析與直方圖 PNG（`data-stats`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `parseNumericSeries()` 與 `computeDescriptiveStats()`，即時算出樣本數、總和、平均、中位數、眾數、樣本／母體標準差、Q1/Q3/IQR、`P90/P95/P99`、Tukey `1.5×IQR` 離群值與 Sturges 自動分箱，並於 Canvas 繪製高清頻率直方圖供一鍵下載 `.PNG`（0% VPS）。
  4. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 50 項，升級至 `litebox-shell-v69`（`app.js?v=65`, `local-engines.js?v=23`, `toolbox.js?v=40`, `text-tools.js?v=20`）。
  5. **跨語言自動化驗證（`tests/test_stage95_html_docx_and_50_tools_milestone.py`）**：以 Python `python-docx` 真正解析 JSC 產出的 HTML→DOCX 位元組驗證標題、實體、清單、表格與零腳本殘留，並驗證全部金融大寫邊界、離群值統計與 `50 + 38 = 88` 工具對齊。
- **驗證結果**：19/19 測試通過（0.76s）。

---

## Stage 96：突破 90 項專精工具里程碑（PDF 瑞士刀 40 項：#39 全文關鍵字定位搜尋報告＋#40 純向量縮圖總覽表）

- **時間**：2026-12-05 07:41 (+08:00)
- **備份分支**：`backup/stage-96-pdf-40-milestone-90-total`
- **目標**：將純 PyMuPDF 低耗能 PDF 瑞士刀推進至整數 **40 項里程碑**，搭配 50 項瀏覽器零算力百寶箱達成全站 **90 項專精工具**，以毫秒級極低記憶體滿足法務／研究檢索與簡報審稿縮圖總覽兩大高頻場景。
- **核心變更**：
  1. **#39 PDF 全文關鍵字定位搜尋報告（`search_text`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 支援逗號／換行輸入最多 20 組關鍵字與不分大小寫／嚴格比對，掃描指定頁碼（上限 500 頁），產出含「關鍵字頁次統計總覽」與「逐頁 ±45 字上下文定位明細」的 `_search_report.txt`。
  2. **#40 PDF 純向量縮圖總覽索引表（`contact_sheet`）（`app/converters/pdf_tools.py`, `app/main.py`, `static/index.html`, `static/app.js`）**：
     - 採用 `show_pdf_page()` 100% 純向量無損貼入（免光柵化、近零記憶體峰值），提供 `3×4`（每頁 12 格）與 `4×5`（每頁 20 格）直式 A4 索引表，每格附淡灰細邊框與 `P.X` 頁碼標註，支援最高 400 頁。
  3. **快取與 PWA 資訊同步（`static/index.html`, `static/manifest.json`, `static/sw.js`）**：升級至 `litebox-shell-v70`（`app.js?v=66`），同步「全部 (40)」與「40 項 PDF 瑞士刀＋50 項瀏覽器本地零算力百寶箱」。
  4. **自動化驗證（`tests/test_stage96_pdf_search_and_contact_sheet.py`）**：實測 14 頁多關鍵字不分大小寫定位報告、空詞友善攔截，以及 `3×4` 縮圖總覽精準產出 2 頁無損向量 A4 且保留可選文字與 `P.1`–`P.14` 頁碼標註。
- **驗證結果**：17/17 測試通過（1.06s）。

---

## Stage 97：核心儲存與佇列深度加固（修復 `.amr` 語音檔誤殺漏洞、補齊影音檔頭、`lstat` 與佇列去敏收口）

- **時間**：2026-12-05 07:43 (+08:00)
- **備份分支**：`backup/stage-97-storage-amr-and-queue-hardening`
- **目標**：針對系統核心層 `app/storage.py` 與 `app/queue_manager.py` 執行逐行稽核，修復實戰中會阻斷手機語音上傳的隱藏魔術位元組缺陷，並補齊符號連結防禦與任務收口一致性。
- **核心變更**：
  1. **修復 `.amr` 語音檔遭 `#!` Shebang 規則 100% 誤殺的重大隱藏缺陷（`app/storage.py`）**：
     - 合法 RFC 4867 Android／手機語音檔以 `#!AMR\n` / `#!AMR-WB\n` 開頭，先前與 Shell 腳本 `#!` 前綴衝突導致上傳即被誤報為腳本；修正為精準識別合法 AMR 檔頭放行，同時持續封殺偽裝成 `.amr` 的 `#!/bin/sh` 腳本與無效純文字；
     - 同步補齊 `caf`（`caff`）、`aiff`/`aif`（`FORM`+`AIFF`/`AIFC`）、`flv`（`FLV`）與 `wmv`（ASF GUID）魔術檔頭驗證；
     - `get_temp_usage_bytes()` 與 `sweep_expired()` 改以 `followlinks=False`＋`lstat()` 防範符號連結指向外部檔案造成容量誤算或越界。
  2. **佇列去敏強化與失敗／關機收口修正（`app/queue_manager.py`）**：
     - `_sanitize_job_error()` 同步涵蓋 `resolve()` 展開路徑與 Docker `/app/data/tmp`、`/Users`、`/home` 路徑清洗；
     - 失敗或取消的任務結束時將 `expires_at` 設為 `0.0`（`remaining_seconds == 0`），並限定 `_prune_old_metadata()` 僅將可下載的 `done` 任務到期轉為 `expired`（確保前端永遠正確顯示失敗狀態與錯誤原因）；
     - `stop()` 關機超時與 `purge_all_idle()` 補齊執行中／取消任務的 `scrub_secrets()`、暫存回收與原子單次退額。
  3. **自動化驗證（`tests/test_stage97_storage_amr_and_queue_hardening.py`）**：實測合法 AMR 上傳回 202、假 `.amr` Shell 腳本被攔截、5 類影音檔頭驗證、symlink 不計入暫存大小，以及失敗任務零路徑洩漏＋`remaining_seconds == 0`（並於實測階段攔截並根治失敗轉 `expired` 連鎖反應）。
- **驗證結果**：9/9 測試通過（0.69s）。

---

## Stage 98：管理控制台輪詢安全收口、1C1G Swap／記憶體高壓預警＋全套 268 項回歸檢查點

- **時間**：2026-12-05 07:45 (+08:00)
- **備份分支**：`backup/stage-98-admin-lifecycle-and-268-checkpoint`
- **目標**：修補管理控制台登出／會話失效後背景輪詢持續觸發 401 的連線資源洩漏、補齊 1C1G Swap 與記憶體壓力燈號及無障礙分頁屬性，並完成全套 268 項測試大檢查點。
- **核心變更**：
  1. **管理端輪詢定時器安全收口與鍵盤體驗（`static/admin.js`）**：
     - 新增 `stopQueuePolling()`，於 `showAdminLoginGate()`（登出或 401/403 踢回登入閘道）立即清空 `state.adminUser = null` 並停止每 3 秒 `/api/admin/queue` 輪詢，杜絕無效 401 迴圈；同步掛載 `pagehide` 回收與 `Escape` 關閉編輯／重設密碼彈窗。
  2. **1C1G 系統健康度條補齊 Swap 與高壓預警（`static/admin.js`）**：
     - `renderSystemHealth()` 新增顯示主機 Swap 已用／總量，並在記憶體水位達 `≥ 82%`／`≥ 92%` 時亮出醒目警告與臨界徽章。
  3. **無障礙分頁屬性與前後端模型清單一致化（`static/admin.html`, `static/app.js`, `static/index.html`, `static/sw.js`）**：
     - 6 個管理端分頁補齊 `role="tab"` 與初始 `aria-selected`；修正 `app.js` 筆誤 `claude-opus-4-8` 統一為 `["claude-sonnet-4-6", "claude-opus-4-6"]`；同步升級至 `admin.js?v=11`（不入 SW 快取）、`app.js?v=67` 與 `litebox-shell-v71`。
  4. **自動化驗證與全套回歸大檢查點（`tests/test_stage98_admin_lifecycle_and_health.py` + 全套 `tests/`）**：
     - 全套 **268/268 測試通過**（42.65s，0 失敗、0 略過）；
     - `litebox check` 正常、`litebox doctor` **0 fail / 0 warn**，冷啟動主行程 RSS **43.6 MB**、`ocr_isolated: true`。
- **驗證結果**：268/268 全套測試通過（42.65s）。

---

## Stage 99：瀏覽器影片空間變換零上傳下放（旋轉／鏡像／9:16 裁切分鏡＆短片 GIF）＋Safari 首幀防逾時

- **時間**：2026-12-05 07:48 (+08:00)
- **備份分支**：`backup/stage-99-client-video-spatial-offload`
- **目標**：讓啟用了順時針旋轉、左右／上下鏡像翻轉或 9:16 / 1:1 / 16:9 / 4:3 比例裁切的影片 3×3 分鏡海報與 ≤12 秒短片轉動態 GIF 亦全面於瀏覽器零上傳執行，進一步解放 1C1G VPS FFmpeg 負載，並消除 Safari 首幀抽幀逾時陷阱。
- **核心變更**：
  1. **統一影片空間變換純幾何引擎 `computeVideoSpatialPlan()`（`static/local-engines.js`）**：
     - 嚴格對齊後端 `video_conv.py` 順序（先旋轉 90°/180°/270° → 翻轉 → 比例置中裁切 → 寬高雙向安全縮放），杜絕超窄長直片轉 GIF 撐爆手機記憶體；
     - 單張可重用中繼 `stageCanvas` 於 `finally` 以 `releaseCanvas(stageCanvas)` 即時回收記憶體。
  2. **修正 Safari/WebKit 首幀 8 秒抽幀逾時陷阱（`static/local-engines.js`）**：
     - 新增 `_seekVideoSafe()`，當 `video.readyState >= 2` 且目標時間點已等於目前 `currentTime`（例如第 1 幀 `0s`）時直接繪製，避免 Safari 不觸發 `onseeked` 而白等 8 秒逾時。
  3. **主工作台解除空間編輯退回伺服器限制與快取同步（`static/app.js`, `static/toolbox.js`, `static/index.html`, `static/sw.js`）**：
     - 影片轉 `.JPG` 分鏡與 ≤12 秒轉 `.GIF` 全面放開旋轉／翻轉／比例裁切皆走本地零算力路徑，升級至 `litebox-shell-v72`（`app.js?v=68`, `local-engines.js?v=24`, `toolbox.js?v=41`）。
  4. **自動化驗證（`tests/test_stage99_client_video_spatial_offload.py`）**：於 JSC 實測 90° 旋轉＋9:16、1:1、長直片 240×2000 雙向限縮（並於測試當場攔截並修正 `computeAspectCropRect()` `{x,y,w,h}` 鍵名映射 bug），同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：17/17 測試通過（0.70s）。

---

## Stage 100：百階里程碑 — Linux 雙棧 IPv4-mapped IPv6 反代修復、動態 `Retry-After` 與 `litebox purge` CLI

- **時間**：2026-12-05 07:49 (+08:00)
- **備份分支**：`backup/stage-100-dualstack-auth-and-cli-purge`
- **目標**：修復 Linux 雙棧監聽下本機反代呈現 `::ffff:127.0.0.1` 導致 `TRUST_PROXY_HEADERS=auto` 失效的隱蔽生產漏洞，並補齊免啟服暫存清理 CLI `litebox purge` 與 URI 安全還原。
- **核心變更**：
  1. **雙棧 Linux IPv4-mapped IPv6 反代信任與 IP 歸一化（`app/auth.py`）**：
     - `_is_trusted_proxy_peer()` 展開 `IPv6Address.ipv4_mapped`，正確識別雙棧容器／本機反代（`::ffff:127.0.0.1`、`::ffff:172.18.0.1`），同時拒絕公網映射位址（`::ffff:8.8.8.8`）；
     - `_parse_valid_ip()` 將 `::ffff:x.x.x.x` 統一歸一化為標準 IPv4 並剝除 IPv6 `%zone` 後綴，杜絕交替表記繞過訪客限額與限流桶；
     - `check_login_rate_limit()` 改依視窗內最舊失敗紀錄計算精準動態 `Retry-After` 秒數。
  2. **新增 `litebox purge [--json]` 與 1C1G Uvicorn／URI 還原加固（`app/cli.py`）**：
     - 新增 `litebox purge`（支援 `--json`），免啟動 Web 伺服器即可清理全部閒置暫存並修剪 30 日前舊用量紀錄，方便 cron 或 SSH 維運；
     - `_cmd_db_restore()` 以 `urllib.parse.quote()` 編碼 SQLite 唯讀 URI，支援含 `#` / `%` / `?` 字元的備份檔路徑；
     - `litebox serve` 補上與 `Dockerfile` 一致的 `timeout_keep_alive=5` 與 `timeout_graceful_shutdown=10`。
  3. **自動化驗證（`tests/test_stage100_dualstack_auth_and_cli_purge.py`）**：實測雙棧反代解析真實客戶端 IP 與 HTTPS 判定、動態 `Retry-After`、`litebox purge --json` 釋放暫存空間，以及 `snap#1%test.db` 特殊字元路徑完整備份還原。
- **驗證結果**：13/13 測試通過（1.54s）。

---

## Stage 101：本地零算力百寶箱擴充至 52 項（#51 萬用單位換算含坪／臺斤＋#52 cURL 轉 JS fetch / Python httpx 與 HTTP 速查）

- **時間**：2026-12-05 07:52 (+08:00)
- **備份分支**：`backup/stage-101-unit-conv-and-http-curl`
- **目標**：將瀏覽器本地零算力百寶箱推進至 **52 項**（全站累積 **40 項 PDF 瑞士刀＋52 項零算力百寶箱＝92 項專精工具**），滿足臺灣日常面積（坪）／重量（臺斤）全量換算與開發者含敏感憑證 cURL 離線轉程式碼需求，0% VPS 負擔。
- **核心變更**：
  1. **#51 萬用單位換算器（`unit-conv`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `UNIT_GROUPS` 與 `convertUnitAll()`，涵蓋面積（含臺灣 `坪 = 400/121 m²`）、重量（含 `臺斤 = 0.6 kg`）、長度（含 `臺尺 = 10/33 m`）、溫度（含絕對零度 `-273.15°C` 驗證）、速度與體積容量，輸入即時輸出該類別全量對照表並可一鍵複製。
  2. **#52 離線 cURL 轉 JS `fetch()` / Python `httpx` 與 HTTP 狀態碼速查（`http-curl`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `parseCurlCommand()`（支援多行反斜線續行、單雙引號跳脫、`-H`/`-b`/`-u`/`-d`/`--data-raw`）、`curlToFetchCode()` 與 `curlToPythonHttpxCode()`（含敏感 Token／Cookie 絕不離機）；內建 18 組高頻 HTTP 狀態碼中英即時搜尋表（含 413/429/502/503/507）。
  3. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 52 項，升級至 `litebox-shell-v73`（`app.js?v=69`, `toolbox.js?v=42`, `text-tools.js?v=21`）。
  4. **自動化驗證（`tests/test_stage101_unit_conv_and_http_curl.py`）**：於 JSC 實測臺灣坪／臺斤／絕對零度換算、多行 cURL 解析與 `ast.parse()` 驗證生成的 Python `httpx` 語法合法，並由 Stage 43 重複 ID 守衛即時攔截並修正 `#tb-uc-unit` 撞名問題。
- **驗證結果**：18/18 測試通過（0.71s）。

---

## Stage 102：本地零算力百寶箱擴充至 54 項（#53 房貸攤還表 CSV 與複利試算＋#54 圓形／圓角頭像貼紙裁切器）

- **時間**：2026-12-05 07:54 (+08:00)
- **備份分支**：`backup/stage-102-loan-calc-and-avatar-crop`
- **目標**：將瀏覽器本地零算力百寶箱推進至 **54 項**（全站累積 **40 項 PDF 瑞士刀＋54 項零算力百寶箱＝94 項專精工具**），滿足私密房貸試算與社群圓形頭像／貼紙製作兩大高頻日常需求，0% VPS 算力。
- **核心變更**：
  1. **#53 離線房貸攤還表 CSV 與定期定額複利試算（`loan-calc`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `computeLoanSchedule()`（支援寬限期 0–5 年、本息平均 vs 本金平均即時省息差額對比與 0% 零利率分期）、`buildLoanScheduleCsv()`（UTF-8 BOM Excel 無亂碼完整每期明細匯出）與 `computeCompoundGrowth()` 定期定額複利成長試算。
  2. **#54 離線圓形／圓角頭像與貼紙外環裁切器（`avatar-crop`）（`static/local-engines.js`, `static/toolbox.js`）**：
     - 新增零 DOM 幾何函式 `computeAvatarCropMetrics()`，支援 0–50% 圓角、256/512/1024 px 輸出、縮放平移、貼紙純白／鈷藍／彩虹漸層外環，並於 `pagehide` 自動釋放 `ImageBitmap`、`releaseCanvas()` 回收離屏畫布，人臉照片絕不上傳且輸出自動抹除 EXIF。
  3. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 54 項，升級至 `litebox-shell-v74`（`app.js?v=70`, `local-engines.js?v=25`, `toolbox.js?v=43`, `text-tools.js?v=22`）。
  4. **自動化驗證（`tests/test_stage102_loan_calc_and_avatar_crop.py`）**：於 JSC 驗證 1000 萬／2.4%／3 年寬限期月息精準度、本金平均必低於本息平均總息、0% 利率與 UTF-8 BOM CSV、複利計算及圓角外環裁切幾何，同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：17/17 測試通過（0.71s）。

---

## Stage 103：本地零算力百寶箱擴充至 56 項（#55 長截圖智慧切圖打包 ZIP＋#56 離線 SQL/XML/HTML/CSS 格式化器）

- **時間**：2026-12-05 07:57 (+08:00)
- **備份分支**：`backup/stage-103-img-slice-and-code-fmt`
- **目標**：將瀏覽器本地零算力百寶箱推進至 **56 項**（全站累積 **40 項 PDF 瑞士刀＋56 項零算力百寶箱＝96 項專精工具**），補齊「多圖拼長圖 ↔ 長截圖切片」雙向影像閉環，並滿足開發者離線美化／壓縮 SQL、XML/HTML 與 CSS 的隱私需求。
- **核心變更**：
  1. **#55 長截圖／條漫智慧切圖打包 ZIP（`img-slice`）（`static/local-engines.js`, `static/toolbox.js`）**：
     - 實作 `computeVerticalSliceRects()`，支援依社群比例（IG 4:5 / 1:1 / 3:4 / 9:16）自動切分並智慧合併 `< 12%` 尾數碎條，以及固定垂直等分 2–20 張；每片繪完即時 `releaseCanvas()` 並呼叫 `buildZipStoredBlob()` 零算力打包下載 `.ZIP`。
  2. **#56 離線 SQL / XML / HTML / CSS 格式化與安全壓縮器（`code-fmt`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `formatSqlSafe()` / `minifySqlSafe()`、`formatXmlHtmlSafe()`、`formatCssSafe()` / `minifyCssSafe()`，以引號遮罩保護 SQL 字串常值（含 `''` 跳脫）與 CSS 引號空白，機密查詢與樣式表絕不離開瀏覽器。
  3. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 56 項，升級至 `litebox-shell-v75`（`app.js?v=71`, `local-engines.js?v=26`, `toolbox.js?v=44`, `text-tools.js?v=23`）。
  4. **自動化驗證（`tests/test_stage103_img_slice_and_code_fmt.py`）**：於 JSC 驗證 IG 4:5 無縫切分、碎尾自動併入與等分餘數覆蓋，驗證 SQL/XML/CSS 美化與壓縮不傷引號字串，同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：18/18 測試通過（0.76s）。
















## Stage 104 — 百寶箱突破 58 項（總計 98 項專精工具）：#57 純 JS SHA-256／HMAC-SHA256＋UUID v7／ULID／NanoID ＋ #58 多人旅遊最小轉帳路徑分帳結算（0% VPS）
- **備份分支**：`backup/stage-104-id-hmac-and-split-bill`
- **目標**：補齊內網純 HTTP 環境也能安全運作的離線加密簽章／時間序識別碼工具，以及多人出遊聚餐的高頻分帳最小轉帳引擎，全程 0% VPS 算力與零隱私上傳。
- **核心改動**：
  1. **#57 離線 UUID v7 / v4 / ULID / NanoID 與純 JS HMAC-SHA256 驗簽器（`id-hmac`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作零依賴 FIPS 180-4 `sha256BytesPure()` 與 RFC 2104 `computeHmacSha256Pure()`（支援 `> 64B` 長金鑰與 UTF-8，在非 HTTPS 區域網路無 `crypto.subtle` 時照樣精準運作），內建 `sha256=` 前綴相容驗簽與 Hex/Base64 複製。
     - 實作 RFC 9562 時間排序 `generateUuidV7()`、`generateUuidV4()`、26 碼 Crockford Base32 `generateUlid()` 與自訂長度 `generateNanoId()`，支援一鍵批次產生。
  2. **#58 多人旅遊／聚餐最小轉帳路徑分帳結算神器（`split-bill`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `parseSplitBillLines()`（相容 `|`、Tab、中英文逗號、幣別符號與 `#` 註解並自動彙總同人多筆墊付）與貪婪最小轉帳演算法 `computeMinSettlementTransfers()`（含 0–30% 服務費精算、保證轉帳筆數 ≤ N−1 與總帳守恆），一鍵複製 LINE 群組對帳單。
  3. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 `CMDK_LOCAL_TOOLS` 至 58 項，升級至 `litebox-shell-v76`（`app.js?v=72`, `toolbox.js?v=45`, `text-tools.js?v=24`）。
  4. **自動化驗證（`tests/test_stage104_id_hmac_and_split_bill.py`）**：以 Python `hashlib.sha256` 與 `hmac.new`（含 RFC 4231 測試向量與 131B 長金鑰）逐位元交叉驗證純 JS 實作，並驗證 UUID v7 單調排序、分帳總帳守恆與 Stage 43/47/65/78 全站守衛。
- **驗證結果**：19/19 測試通過（0.75s）。

## Stage 105 — 百項專精工具里程碑（40 PDF ＋ 60 本地零算力 = 100 工具）：#59 CSS clamp() 流體字級尺規 ＋ #60 離線 CSV／TSV／Markdown 樞紐分組彙總（0% VPS）
- **備份分支**：`backup/stage-105-milestone-100-tools`
- **目標**：補上最後 2 項高實用度 0% VPS 瀏覽器本地工具，正式突破 **100 項專精工具里程碑**（40 項 PDF 瑞士刀＋60 項本地零算力百寶箱），同時維持零後端資源成長。
- **核心改動**：
  1. **#59 離線響應式流體字級 CSS `clamp()` 與模組化字階尺規（`css-scale`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 實作 `computeFluidClampCss()`（精算斜率 `vw` 與截距 `rem`，即使 `minPx > maxPx` 反向字級也能自動維持合法 `clamp(low, preferred, high)`，附帶 375–1440px 斷點實算預覽）與 `computeModularTypeScale()`（1.125 至 1.618 黃金比例字階、`px`/`rem`/`pt`/建議行高與 `:root` CSS 變數一鍵複製）。
  2. **#60 離線 CSV／TSV／Markdown 樞紐分組彙總器（`csv-pivot`）（`static/text-tools.js`, `static/toolbox.js`）**：
     - 複用 `parseDelimitedOrMarkdownTable()` 直接解析 Excel 複製內容（TSV）、帶引號千分位 CSV 與 Markdown 管線表格，並支援以 `File.text()` 載入 ≤15 MB 本機檔（0% VPS 流量）。
     - 實作 `computePivotGroupSummary()`（自動偵測首個數值欄，計算分組筆數、有效數值筆數、總和、平均、最小、最大、佔比長條與純筆數模式）以及 `pivotSummaryToCsv()`（UTF-8 BOM Excel 相容＋防止 `=CMD` Excel 公式注入同時保留合法負數 `-200`）與 `pivotSummaryToMarkdown()`。
  3. **全棧守衛抓漏**：Stage 43/78 CSS 變數守衛即時攔截 `toolbox.js` 中誤寫的 `var(--accent)`，修正為正式設計 Token `var(--accent-cobalt)`；並將範例 CSV 中的 `NT$4,200` 補齊標準 RFC 4180 雙引號避免逗號拆欄。
  4. **⌘K 與快取同步（`static/app.js`, `static/index.html`, `static/manifest.json`, `static/sw.js`）**：同步 60 項 `CMDK_LOCAL_TOOLS` 與離線橫幅文案，升級至 `litebox-shell-v77`（`app.js?v=73`, `toolbox.js?v=46`, `text-tools.js?v=25`）。
  5. **自動化驗證（`tests/test_stage105_milestone_100_tools.py`）**：驗證 `clamp()` 線性插值精度與反向邊界、CSV/TSV 樞紐統計精度與防公式注入、以及 40 PDF + 60 本地 = 100 工具 Tab/Pane/⌘K 100% 同步。
- **驗證結果**：18/18 測試通過（0.74s）。

## Stage 106 — 後端深度資安與模糊稽核修補：超長密碼 PBKDF2 DoS 防護、NaN/Inf 浮點邊界清洗、BiDi 下載標頭過濾與多檔句柄回收
- **備份分支**：`backup/stage-106-security-fuzz-and-hardening`
- **目標**：針對全後端 HTTP 邊界與認證層進行對抗性稽核，消滅 1C1G VPS 潛在的 CPU/FD 耗盡與副檔名/標頭邊界缺陷。
- **核心改動**：
  1. **防超長密碼 PBKDF2 CPU DoS（`app/db.py`）**：`verify_password()` 原未限制輸入長度，惡意送入數 MB 密碼會觸發 26 萬次超大 PBKDF2 拖垮 1C1G CPU；新增 `len(password) > 256` 與 NUL 位元組即時拒絕防護（1 MB  payload < 20ms 立即攔截）。
  2. **Content-Disposition BiDi 雙向覆寫與控制字元過濾（`app/main.py`）**：強化 `_build_content_disposition()`，於 RFC 5987 `filename*=UTF-8''` 編碼前徹底清除 ASCII 控制碼與 Unicode BiDi 控制字元（`\u202e` RLO 等），阻斷下載檔名視覺偽裝。
  3. **HTTP 表單 `NaN`/`Inf` 浮點清洗（`app/main.py`）**：新增 `_safe_finite_float()`，對 `/api/jobs`（音訊／影片倍速、淡入淡出、增益、目標 MB）與 `/api/pdf-tools`（浮水印透明度、印章比例）所有浮點表單欄位強制過濾非有限數值並夾限合法區間。
  4. **精確本地 LLM 網域比對（`app/main.py`）**：以 `app.runtime_config._is_local_llm_url()` 取代 `/api/llm/test` 與 `/api/jobs` 的子字串比對，杜絕 `https://evil.example.com/?x=localhost` 偽裝成本機端點繞過空金鑰檢查。
  5. **PDF 工具初始 `target_ext` 修正與多檔 `UploadFile` 句柄回收（`app/main.py`）**：補齊 `extract_tables_csv`（`csv`）、`extract_toc_links`（`txt`）與 `search_text`（`txt`）入隊時 `JobRecord.target_ext` 一致性；為 `create_job`、`inspect_pdf_endpoint`、`create_pdf_tool_job` 加上 `finally` 強制關閉所有上傳檔案句柄，並限制 `/api/admin/settings/import` 單次最多 100 欄。
  6. **自動化驗證（`tests/test_stage106_security_fuzz_and_hardening.py`）**：驗證 1 MB 超長密碼毫秒級拒絕、BiDi RLO 標頭過濾、`NaN/Inf` 表單安全入隊、3 項 PDF 工具初始 `target_ext`、`.zip`/`.md`/0-byte/BOM-PHP 攔截與多檔失敗零孤兒暫存目錄。
- **驗證結果**：10/10 測試通過（0.87s）。

## Stage 107 — PDF 瑞士刀（全 40 項）與 Office 壓縮引擎邊界強化：防頁碼放大炸彈、防內嵌圖解壓炸彈、調色盤透明白底與全工具取消稽核
- **備份分支**：`backup/stage-107-pdf-and-doc-edge-hardening`
- **目標**：補齊 40 項 PDF 工具與 OOXML 壓縮引擎的惡意輸入與記憶體炸彈邊界，確保 1C1G VPS 不受重複頁碼放大或內嵌圖解壓炸彈影響。
- **核心改動**：
  1. **防頁碼表達式放大炸彈與友善錯誤（`app/converters/pdf_tools.py`）**：為 `parse_page_spec()` 增設最多 200 段（`MAX_PAGE_SPEC_TOKENS`）與輸出頁數上限（`max(1000, total_pages)`），阻斷 `1-100,1-100,...` 重複放大 OOM；修正 `_parse_single_range()` 遇到非數字範圍（如 `abc-def`）時改拋繁中 `ValueError`。
  2. **多圖轉 PDF 與 OOXML 壓縮防圖片解壓炸彈＋調色盤透明白底（`app/converters/pdf_tools.py`, `app/converters/doc_conv.py`）**：
     - `_tool_images_to_pdf()` 新增 80 MP 像素上限（`MAX_PDF_IMAGE_PIXELS`）、攔截 `Image.DecompressionBombError` 與損毀圖檔，並對 `P` 調色盤透明 PNG 以純白背景合成（不再出現黑底）。
     - `_compress_ooxml()` 於 `img.copy()` 前檢查 `MAX_OOXML_IMAGE_PIXELS`（40 MP）杜絕 DOCX/PPTX 內嵌小檔 PNG 炸彈 OOM，並統一攔截 `BadZipFile` / 加密封裝且清除殘留輸出檔。
  3. **Office 原圖提取異常清理與全 40 項 PDF 工具取消覆蓋（`app/converters/pdf_tools.py`）**：強化 `_tool_extract_office_media()` 的損毀／加密封裝錯誤與路徑正規化；為 `_tool_encrypt`、`_tool_decrypt`、`_tool_strip_meta`、`_tool_edit_meta`、`_tool_repair_clean` 補齊 `job.is_cancelled()` 檢查（達成全 40 項 100% 覆蓋）。
  4. **自動化驗證（`tests/test_stage107_pdf_and_doc_edge_hardening.py`）**：驗證頁碼炸彈攔截、透明調色盤 PNG 實算像素為純白、損毀 Office ZIP 零殘留與 AST 靜態稽核全 40 項工具 100% 具取消檢查與 `finally` 釋放。
- **驗證結果**：15/15 測試通過（1.20s）。

## Stage 108 — 百項工具導覽與無障礙大升級：全 100 項工具直達深層連結、PDF 40 工具即時搜尋、動態分類計數與方向鍵無障礙導覽
- **備份分支**：`backup/stage-108-deeplink-search-and-a11y`
- **目標**：讓 40 項 PDF 瑞士刀與 60 項本地百寶箱在大規模工具清單下依然秒速直達、好搜好鍵盤操作，並可將任一工具直接書籤或分享直達連結（支援離線 PWA）。
- **核心改動**：
  1. **防注入深層連結引擎（`static/text-tools.js`, `static/app.js`）**：
     - 實作純 JS `parseDeepLinkTarget()` 與 `buildToolDeepLinkUrl()`，支援 `?tab=toolbox&tool=<id>`、`?tab=pdf-tools&tool=<id>` 及短別名 `pdf`/`local`/`tools`，嚴格以 `/^[a-z0-9][a-z0-9_-]{0,39}$/` 阻擋任何選擇器／XSS 注入字元；`jumpToToolboxTool()` 改以安全 `dataset.tb === toolId` 比對避免字串拼貼選擇器。
  2. **40 項 PDF 瑞士刀即時搜尋＋分類計數＋直達連結（`static/index.html`, `static/app.js`）**：
     - 新增 `#pdf-tool-search` 即時關鍵字搜尋框、空搜尋提示與一鍵重設（`#pdf-search-empty` / `#pdf-search-reset`）、動態顯示各分類工具數量膠囊、全 40 顆按鈕 `role="radio"` / `aria-checked` 初始化與上下左右方向鍵無障礙切換，以及 `#pdf-copy-deeplink` 一鍵複製直達書籤連結。
  3. **60 項本地百寶箱動態分類計數＋方向鍵導覽＋直達連結（`static/toolbox.js`）**：
     - 動態計算各分類膠囊數量、補齊 `#tb-search-empty` / `#tb-search-reset` 空白搜尋引導、`ArrowLeft`/`ArrowRight`/`Home`/`End` 鍵盤切換可見分頁與 `#tb-copy-deeplink` 一鍵複製工具直達連結。
  4. **快取版本與測試（`static/sw.js`, `tests/test_stage108_deeplink_search_and_a11y.py`）**：升級至 `litebox-shell-v78`（`app.js?v=74`, `toolbox.js?v=47`, `text-tools.js?v=26`），於 JSC 驗證深層連結防注入解析與組裝，並同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：17/17 測試通過（0.68s）。

## Stage 109 — 客戶端極限算力下放再突破：純瀏覽器零 VPS 算力 DOCX／PPTX → TXT 純文字提取 ＋ Office 內嵌原圖無損提取打包 ZIP
- **備份分支**：`backup/stage-109-client-office-offload`
- **目標**：進一步消除 1C1G VPS 的 Office 檔案上傳流量與 `python-docx`/`python-pptx` 記憶體消耗，將高頻的 `DOCX → TXT`、`PPTX → TXT` 與 `extract_office_media`（提取 Word/PPT 原始嵌入圖片打包 ZIP）全面下放至瀏覽器本機執行。
- **核心改動**：
  1. **瀏覽器純 JS OOXML 純文字與媒體提取引擎（`static/local-engines.js`）**：
     - `detectClientCapabilities()` 新增 `decompressionStream` 偵測。
     - 實作純 JS `decodeXmlEntitiesBasic()`、`extractPlainTextFromDocxXml()`（保留段落換行與表格 Tab 欄位，且自動濾除 `<w:del>`/`<w:delText>` 追蹤修訂刪除內容以防機密外洩）、`extractPlainTextFromPptxSlideXml()`（依投影片數字序 `1 → 2 → 10` 輸出）與 `extractTextFromOfficeArchiveBytes()`（複用 `zip-reader.js?v=2` 延遲動態載入，維持頂層零依賴與 JSC 完整可測）。
     - 實作 `extractOfficeMediaToZipLocally()`，於本機無損抽離 `word/media/*` 與 `ppt/media/*` 原圖、淨化去重檔名並打包成免壓縮 ZIP（上限 120 檔／80 MB，與後端一致）。
     - 測試中即時捕獲 `buildZipStoredBlob()` 漏寫 `await` 的真實缺陷並立刻修正。
  2. **主工作臺與 PDF 工具箱自動零上傳分流（`static/app.js`）**：
     - `canRunInBrowser()` 開放 `DOCX → TXT` 與 `PPTX → TXT`（≤ 15 MB）直接走本地零上傳；`#pt-run-btn` 針對 `extract_office_media`（≤ 40 MB）自動在瀏覽器本機完成提取，異常時平滑退回伺服器。
  3. **快取同步與自動化驗證（`static/toolbox.js`, `static/index.html`, `static/sw.js`, `tests/test_stage109_client_office_offload.py`）**：
     - 升級至 `litebox-shell-v79`（`app.js?v=75`, `local-engines.js?v=27`, `toolbox.js?v=48`）。
     - 以真實組裝的 DOCX（含表格、XML 實體、追蹤修訂刪除文字、同名圖片）與亂序 PPTX（slide10/slide2/slide1）於 JSC 完整驗證，同步通過 Stage 43/47/65/78 全站守衛。
- **驗證結果**：17/17 測試通過（0.71s）。

## Stage 110 — 303 項全站回歸總檢里程碑：跨用戶嚴格隱私隔離、10 輪混合轉檔壓力與零殘留驗證、`doctor` 暫存可寫檢查與測試模組隔離強化
- **備份分支**：`backup/stage-110-soak-isolation-and-303-checkpoint`
- **目標**：針對 Stages 99–109 的大規模功能擴充與客戶端下放執行全套 303 項回歸總檢，驗證跨會員隔離、多輪轉檔零殘留與全套維運 CLI 閉環。
- **核心改動**：
  1. **`litebox doctor` 暫存工作目錄權限診斷（`app/cli.py`）**：新增 `temp_dir_writable` 檢查，於 VPS Docker 掛載 UID/GID 權限異常時主動回報 `FAIL`，避免上線後首次上傳才發生 500。
  2. **跨測試模組訪客配額隔離（`tests/conftest.py`）**：全套測試首度揪出 `test_stage106`（按字母序先於 `test_stage52` 執行）耗盡 `guest_ip:*` 每日 3 次配額導致跨模組 429 干擾；新增不提前匯入重模組的模組級清理夾具（精準清理 `daily_usage.actor_key LIKE 'guest%'` 與限流桶）。
  3. **多維度整合壓力測試（`tests/test_stage110_soak_isolation_and_cli.py`）**：
     - 驗證會員 A 與會員 B 之間嚴格隔離（越權查詢、下載、批次打包、取消、刪除一律 `404`）。
     - 連續 10 輪混合轉檔（TXT→PDF、HTML→DOCX、PNG→WebP 與 7 項 PDF 瑞士刀）＋ `delete_after=true` ＋ `trim_process_memory()`，驗證暫存目錄 0 孤兒殘留且 `ocr_isolated == True`。
     - 驗證 5 項核心維運 CLI（`check`、`doctor`、`stats`、`db-optimize`、`purge`）JSON 閉環全通過。
- **驗證結果**：**全站 303/303 測試通過（45.56s）**，冷啟動 RSS **44.9–47.1 MB**，`heavy_loaded: []`，`litebox doctor` **8 項正常 / 0 建議 / 0 異常**。

## Stage 111 — 客戶端零算力重大突破：純瀏覽器 `.DOCX`／`.PPTX` 內嵌媒體智慧瘦身引擎（XML 原壓縮串流位元級直拷、≤ 35 MB 零上傳）
- **備份分支**：`backup/stage-111-client-ooxml-compressor`
- **目標**：將佔用大量上傳頻寬與 VPS 記憶體的 Word（`.docx`）與 PowerPoint（`.pptx`）壓縮瘦身徹底下放瀏覽器本機，不解壓重壓任何 XML 排版檔，100% 保真且消耗 0% VPS 算力。
- **核心改動**：
  1. **混合壓縮串流直拷封裝器與 OOXML 媒體瘦身引擎（`static/local-engines.js`）**：
     - 新增 `buildZipMixedBytes()`（標準 PKZIP APPNOTE 6.3，支援同時封裝 `STORE=0` 與原樣 `DEFLATE=8` 串流，保留完整 OOXML 目錄路徑）。
     - 新增 `compressOoxmlArchiveBytes()` 與 `_recompressOoxmlImageInBrowser()`：所有 `.xml`／`.rels`／主題／字型與非圖片元件直接原壓縮串流位元級直拷（零解壓重壓、零膨脹、零排版變動）；僅對 `> 16 KB` 之 `word/media/*` 與 `ppt/media/*` 圖片（JPG/PNG/WebP）依檔位（1920/1440/1080px + JPEG/PNG8/WebP）縮圖重編碼，僅在實際體積小於原檔時替換，否則保留最小原檔。
     - 順帶修正 Stage 109 `extractTextFromOfficeArchiveBytes()` 與 `extractOfficeMediaToZipLocally()` 中誤將 `zip-reader.js` 欄位寫成 `uncompSize` 的缺陷，統一修正為正確屬性 `uncompressedSize`。
  2. **主工作臺自動分流與平滑退回（`static/app.js`）**：`canRunInBrowser()` 開放 `DOCX`/`PPTX` 壓縮（≤ 35 MB、瀏覽器支援 `DecompressionStream`）直接於本機執行，加密或特殊封裝時自動退回伺服器。
  3. **快取同步與雙重交叉驗證（`static/toolbox.js`, `static/index.html`, `static/sw.js`, `tests/test_stage111_client_ooxml_compressor.py`）**：
     - 升級至 `litebox-shell-v80`（`app.js?v=76`, `local-engines.js?v=28`, `toolbox.js?v=49`）。
     - 以 `python-docx` 建立含真實 `ZIP_DEFLATED` XML、繁中表格與大張 JPEG 的 `.docx`，經 JSC 執行壓縮後由 Python `zipfile.ZipFile.testzip()` 與 `python-docx.Document()` 雙重驗證通過，同步通過 Stage 43/47/65/78/109 守衛。
- **驗證結果**：19/19 測試通過（0.99s）。

## Stage 112 — 瀏覽器零 VPS 影片編修壓縮全面進化：長片截短、旋轉／翻轉／比例裁切、倍速、目標 MB 控量、靜默保留音軌與資源洩漏修補
- **備份分支**：`backup/stage-112-client-video-editor-offload`
- **目標**：將瀏覽器本地 WebM 壓縮從原本「僅限 ≤ 60s 原始靜音短片」升級為完整的零 VPS 短片編修壓縮器，並徹底修補 Canvas／MediaStream／`onended` 資源洩漏與掛死隱患。
- **核心改動**：
  1. **純函式本地影片編碼計畫 `computeLocalVideoEncodePlan()`（`static/local-engines.js`）**：
     - 改依「剪輯後輸出片長 `clipDur / speed ≤ 60s`」判定，支援從數百 MB 長片直接本機擷取 ≤ 60 秒片段。
     - 整合 `computeVideoSpatialPlan()` 支援 90/180/270° 旋轉、鏡像翻轉與 9:16/1:1/16:9/4:3 裁切並強制偶數像素對齊；支援 0.5×–2.0× 倍速、12–30 fps 與目標 MB（如 Discord 8 MB / LINE 20 MB）精算碼率。
  2. **音軌靜默保留與零洩漏資源生命週期（`static/local-engines.js`）**：
     - 非靜音模式下透過 Web Audio `createMediaElementSource` → `createMediaStreamDestination` 保留原片音軌（不接喇叭完全靜默壓縮），並加入安全逾時保護（`outDur + 15s`）與 `finally` 完整釋放 `canvas`/`stageCanvas`/`MediaStream` 軌道/`AudioContext`/`rAF`。
  3. **主工作臺分流與快取同步（`static/app.js`, `static/toolbox.js`, `static/index.html`, `static/sw.js`）**：解除 `canRunInBrowser()` 對空間編修／倍速／目標 MB 的封鎖並移除多餘變數，升級至 `litebox-shell-v81`（`app.js?v=77`, `local-engines.js?v=29`, `toolbox.js?v=50`）。
  4. **自動化驗證（`tests/test_stage112_client_video_editor_offload.py`）**：於 JSC 驗證 5 分鐘長片截 20 秒＋2× 加速＋90° 旋轉＋9:16 裁切偶數對齊與目標 MB 碼率計算，並靜態驗證所有資源釋放與逾時守衛。
- **驗證結果**：19/19 測試通過（0.77s）。

## Stage 113 — OCR 隔離工作器、PDF→Word 與 HTML→DOCX 1C1G 韌性硬化：巨幅工程圖矩陣上限、OOM 訊號友善回報與非有限 CSS 防溢位
- **備份分支**：`backup/stage-113-ocr-math-html-docx-hardening`
- **目標**：針對 1C1G VPS 最容易觸發 OOM 的離線 OCR 光柵化、子行程訊號處理與 AI HTML→Word 重建路徑進行深度邊界加固。
- **核心改動**：
  1. **巨幅工程圖 OCR 矩陣上限與即時緩衝區釋放（`app/converters/ocr_worker.py`）**：
     - 新增 `compute_safe_ocr_matrix_scale()` 並改以 `pymupdf.Matrix(zoom, zoom)` 光柵化，即便遇到 `8500×5670 pt`（3 公尺寬）超巨幅工程圖仍嚴格保證單頁 `≤ 2800px` 且 `≤ 6 MP`（保留 `compute_safe_ocr_dpi()` 完全向後相容）。
     - 在 `_preprocess_for_ocr()` 與 `_ocr_page_items()` 的 `finally` 中立即關閉中繼 PIL 影像並回傳獨立 numpy 拷貝，並對無效 DPI 參數與 `0×0` 空頁加上防呆；維持頂層 100% 延遲匯入。
  2. **OCR 子行程 OOM 訊號辨識、路徑脫敏與全路徑暫存回收（`app/converters/pdf_word.py`）**：
     - 偵測子行程退出碼 `-9`/`137`（Linux OOM Killer）時輸出繁體中文記憶體處理指引；其餘錯誤皆遮蔽 `/app|/Users|/home|/tmp` 等內部路徑，且於異常路徑立即清理 `_ocr_result.json`。
  3. **非有限 CSS 數值防溢位（`app/converters/html_docx.py`）**：`_parse_css_pt()` 與 `_parse_css_pct()` 加入 `math.isfinite()` 與 `abs(val) <= 10000` 守衛，杜絕超大 CSS 長度引發 `OverflowError`。
  4. **自動化驗證（`tests/test_stage113_ocr_math_and_html_docx_hardening.py`）**：驗證 3 公尺藍圖 OCR 像素不超標、`ocr_worker` 延遲匯入不變量、OOM `-9` 友善訊息與路徑遮蔽、畸形 CSS／超大 `colspan`/`rowspan`／45 層巢狀 LaTeX 皆可產出合法 `.docx`。
- **驗證結果**：16/16 測試通過（1.87s）。

## Stage 114 — 智慧拖放自動預填與全類型一鍵零 VPS 情境快捷大擴充（18 種格式拖放即用＋Office/純文字/影片零算力情境）
- **備份分支**：`backup/stage-114-smart-drop-and-scenarios`
- **目標**：將近期新增的瀏覽器零 VPS 算力能力（DOCX/PPTX 本機瘦身、Office 抽純文字、HTML/CSV/TXT 轉 Word、本機 WebM 壓縮、3×3 分鏡與 60 項百寶箱）無縫接上主工作臺的一鍵情境與拖放體驗。
- **核心改動**：
  1. **18 種智慧拖放零算力路由與自動預填編輯區（`static/text-tools.js`, `static/app.js`）**：
     - 擴充 `LOCAL_DROP_ROUTES` 新增 `.tsv`（→ `csv-pivot`）、`.sql`/`.xml`/`.css`（→ `code-fmt` 並自動切換語言選單）、`.log`（→ `pii-mask`）與 `.ics`/`.vcf`（→ `card-ics`）。
     - 拖放純文字類檔案（≤ 2 MB）至主工作臺時，除自動切換至對應零算力工具外，直接於本機 `file.text()` 預填編輯區並即時觸發運算結果，同時計入本地節省流量。
  2. **補齊全類型一鍵零 VPS 實戰情境（`static/text-tools.js`）**：
     - 補齊 `document_office`（`.docx`/`.pptx`：本機瘦身 0% VPS / 轉正式 PDF / 本機抽純文字 0% VPS）與 `document_text`（`.txt`/`.csv`/`.html`：本機轉 Word 0% VPS / 排版轉 PDF / 本機精簡瘦身 0% VPS）。
     - 影片新增「本機 0% VPS 壓 WebM（≤ 8 MB）」與「本機 3×3 分鏡圖」快捷；語音 `aud-wav-local` 預設啟用本地響度峰值正規化。
  3. **快取同步與自動化驗證（`static/toolbox.js`, `static/index.html`, `static/sw.js`, `tests/test_stage114_smart_drop_and_scenarios.py`）**：
     - 升級至 `litebox-shell-v82`（`app.js?v=78`, `toolbox.js?v=51`, `text-tools.js?v=27`）。
     - 驗證全部 18 種智慧拖放路由的工具 ID、預填輸入框 ID 與語言下拉 ID 100% 對應真實 `toolbox.js` DOM，並驗證全部新情境參數與 Stage 43/47/65/78 全站守衛。
- **驗證結果**：17/17 測試通過（0.72s）。

## Stage 115 — 百項工具響應式人因排版強化、暗色棋盤格、無障礙焦點外框與全站 `?v=N` 快取自動同步守衛
- **備份分支**：`backup/stage-115-css-ergonomics-and-cache-sync`
- **目標**：解決 40 項 PDF 卡片與 60 項本地百寶箱按鈕在手機／窄螢幕展開過高導致操作面板被推離可視區的問題，並固化全站靜態資源版本同步檢驗。
- **核心改動**：
  1. **百項工具限高捲動托盤（`static/styles.css`）**：為 `.pdf-tool-grid`（桌面 `276px`／手機 `224px`）與 `.tb-subtabs`（桌面 `210px`／手機 `168px`）加上 `overflow-y: auto`、`overscroll-behavior: contain` 與細捲軸，使手機端垂直捲動距離從 1,100–1,400px 銳減逾 80%，點選任意工具後下方操作介面即刻可見。
  2. **暗色主題透明棋盤格、無障礙焦點外框與列印淨化（`static/styles.css`）**：新增 `:root[data-theme="dark"] .tb-checkerboard-canvas` 柔和深色棋盤格；補齊 `.tb-tab` / `.pdf-tool-btn` / `.chip-btn` / `.mode-tab` 之 `:focus-visible` 高對比外框；`@media print` 自動隱藏離線橫幅與最近使用列。
  3. **全站快取版本同步與自動化守衛（`static/index.html`, `static/admin.html`, `static/sw.js`, `tests/test_stage115_css_ergonomics_and_cache_sync.py`）**：同步升級至 `styles.css?v=18` 與 `litebox-shell-v83`，並新增自動化守衛確保 `index.html`/`admin.html`/`app.js`/`toolbox.js` 所有 `?v=N` 資源與 `sw.js` 100% 同步（且 `admin.js` 嚴禁進入 SW 快取）。
- **驗證結果**：17/17 測試通過（0.70s）。

## Stage 116 — 1C1G VPS 節能輪詢狀態機、防雙擊批次打包與離線純本地零請求優化
- **備份分支**：`backup/stage-116-vps-polling-and-batch-resilience`
- **目標**：進一步消除 1C1G VPS 的閒置 HTTP 雜訊與重複打包競態，確保使用者在離線或使用 60 項純本地工具時完全零請求打向後端。
- **核心改動**：
  1. **純函式 1C1G 節能輪詢狀態機 `decideServerPollAction()`（`static/text-tools.js`, `static/app.js`）**：
     - 當分頁隱藏、裝置離線或停留在純本地百寶箱（且無自己的進行中伺服器任務）時，完全停止 `/api/queue` 與 `/api/jobs` 輪詢（砍掉 >90% 閒置請求）。
     - 新增 `stopPolling()` 並掛載至 `pagehide` 與 `offline` 事件，杜絕 bfcache 計時器殘留；`countdownTimer` 亦在隱藏／離線時靜默節電。
  2. **防雙擊批次打包與純本地清空零後端請求（`static/app.js`）**：
     - `#download-all-btn` 加入按鈕防重複鎖定與 `"打包中…"` 提示，防止連點同時觸發兩次 `/api/jobs/download-batch` 與 `delete_after=true` 互相刪除競爭。
     - `#clear-done-btn` 在離線或僅有本地任務（`state.serverJobs.length === 0`）時略過 `/api/storage/purge` 與 `refreshServerJobs()`；`runPdfQuickInspect()` 於離線時直接顯示清晰提示。
  3. **快取同步與驗證（`static/toolbox.js`, `static/index.html`, `static/sw.js`, `tests/test_stage116_vps_polling_and_batch_resilience.py`）**：升級至 `litebox-shell-v84`（`app.js?v=79`, `toolbox.js?v=52`, `text-tools.js?v=28`），驗證 8 種輪詢情境與全站守衛。
- **驗證結果**：19/19 測試通過（0.70s）。

## Stage 117 — SQLite 1C1G WAL 截斷與寫鎖優化、審計日誌控制字元淨化與 Windows BOM `.env`／埠號邊界加固
- **備份分支**：`backup/stage-117-db-and-config-resilience`
- **目標**：進一步壓低 SQLite 在 1C1G 低階 VPS 長期運行時的磁碟 WAL 膨脹與寫鎖爭用，並封堵審計日誌偽造與 `.env` 常見部屬陷阱。
- **核心改動**：
  1. **SQLite 1C1G WAL 自動截斷與連線零寫鎖（`app/db.py`）**：
     - 將持久化 `PRAGMA journal_mode=WAL;` 移至 `init_schema()` 單次執行，消除每次讀取連線的不必要寫鎖探測；`_connect()` 補上 `PRAGMA wal_autocheckpoint=200;`（約 800 KB WAL 自動截斷）與 `PRAGMA temp_store=MEMORY;`（避免佔用 `/tmp`）。
  2. **審計日誌控制字元與 BiDi 清洗（`app/db.py`）**：`log_audit()` 寫入前全面濾除 ASCII 控制碼（`\r\n\x00\x07`）與 Unicode BiDi 控制字元，阻斷偽造多行審計紀錄與 CSV 匯出異常。
  3. **`.env` UTF-8 BOM 與管理路徑／埠號邊界防呆（`app/config.py`）**：
     - `_load_dotenv()` 改採 `encoding="utf-8-sig"`，解決 Windows Notepad 編輯 `.env` 帶 BOM 導致首行環境變數靜默失效的常見部屬地雷。
     - `_normalize_admin_path()` 額外攔截雙斜線 `//` 與保留系統路徑（`/health`, `/docs`, `/redoc`, `/openapi.json`）；`_env_int()` 支援 `maximum` 並將 `PORT` 夾限 `1–65535`。
  4. **自動化驗證（`tests/test_stage117_db_and_config_resilience.py`）**：驗證全部 SQLite PRAGMA、審計日誌控制字元淨化、BOM `.env` 載入、管理路徑保留字保護與 `PORT` 夾限。
- **驗證結果**：15/15 測試通過（0.90s）。

## Stage 118 — 瀏覽器零 VPS 引擎即時透明清單、Escape 彈窗無障礙關閉與管理端離線停表／方向鍵分頁切換
- **備份分支**：`backup/stage-118-engine-transparency-and-admin-a11y`
- **目標**：讓使用者一眼看清目前瀏覽器啟用的全部零 VPS 本地引擎，同時為管理端補齊離線停表與無障礙鍵盤分頁操作。
- **核心改動**：
  1. **主頁引擎狀態彈窗升級（`static/app.js`）**：`updateEnginePopover()` 除呈現 7 項伺服器引擎外，即時列出 5 大「瀏覽器零 VPS 本地引擎」能力狀態（影像 WebP/AVIF/PNG8/PDF、Office 瘦身／抽字／原圖提取、短片編修 WebM/GIF/分鏡、Web Audio→WAV、60 項本地百寶箱＋40 項 PDF = 100 工具），並於 `detectClientCapabilities()` 解析後即時刷新、支援按 `Escape` 關閉並同步 `aria-expanded`。
  2. **管理控制台離線停表與無障礙導覽（`static/admin.js`, `static/admin.html`）**：`refreshAdminQueueOnly()` 新增 `navigator.onLine === false` 檢查，掛載 `offline` 立即停表與 `online` 自動恢復，切回總覽分頁即刻刷新佇列，並為 6 顆管理導覽分頁加上 `ArrowLeft`/`ArrowRight`/`Home`/`End` 鍵盤切換。
  3. **快取同步與驗證（`static/index.html`, `static/sw.js`, `tests/test_stage118_engine_transparency_and_admin_a11y.py`）**：升級至 `litebox-shell-v85`（`app.js?v=80`、`admin.js?v=12` 嚴格排除於 SW 快取外），通過全套守衛測試。
- **驗證結果**：21/21 測試通過（0.71s）。

## Stage 119 — 根治 FFmpeg 影音子行程 64 KB `stderr` 管線死鎖漏洞與超寬全景影片雙向縮放上限
- **備份分支**：`backup/stage-119-ffmpeg-pipe-deadlock-fix`
- **目標**：消除實戰手機 VFR／損毀影格影片在 Linux 1C1G VPS 觸發大量 FFmpeg `stderr` 警告時填滿 64 KB 系統管線緩衝、導致任務永久卡死至 600 秒逾時的潛在生產地雷，並限制超寬全景影片記憶體消耗。
- **核心改動**：
  1. **影音雙引擎有界背景抽排 `stderr`（`app/converters/video_conv.py`, `app/converters/audio_conv.py`）**：
     - `_run_ffmpeg_video()` 與 `_run_ffmpeg_with_progress()` 啟動後立即以輕量 daemon 執行緒即時抽排 `proc.stderr` 至 `collections.deque(maxlen=60)`（每行截斷 400 字、常駐上限 < 24 KB），徹底消除 64 KB POSIX pipe 阻塞死鎖與大量警告造成的 RAM 膨脹，並於 `finally` 完整關閉 `stdout`/`stderr` 與回收執行緒。
  2. **超寬全景影片雙向限縮（`app/converters/video_conv.py`）**：`build_video_ffmpeg_cmd()` 以 `scale='min(eff_max_w,iw)':'min(eff_max_h,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2` 取代單向高度縮放，阻擋 `4096×600` 超寬影片撐爆 1C1G x264 記憶體，同時確保長寬嚴格偶數對齊。
  3. **自動化驗證（`tests/test_stage119_ffmpeg_pipe_deadlock_fix.py`）**：以真實子行程向 `stderr` 傾倒 250 KB（逾 3 倍系統管線緩衝）實測影音兩大執行器於秒內結束且僅保留尾端 60 行，並以真實 FFmpeg 編碼 `2400×300` 超寬影片驗證輸出 `≤ 1920` 且偶數對齊。
- **驗證結果**：20/20 測試通過（1.31s）。

## Stage 120 — 全後端 `subprocess` 管線 FD 清理守衛與生產部署範本防火牆／反代安全強化
- **備份分支**：`backup/stage-120-deploy-and-subprocess-fd-hardening`
- **目標**：完成全專案所有子行程管線句柄防洩漏閉環，並修補 Docker/Nginx 反代部署常見的防火牆暴露與非標準埠 CSRF 問題。
- **核心改動**：
  1. **全後端 `subprocess.Popen` 管線關閉閉環（`app/converters/doc_conv.py`, `app/converters/pdf_word.py`）**：為 LibreOffice/Ghostscript（`_run_cmd`）與隔離 OCR（`_run_ocr_subprocess`）的 `finally` 補齊 `stdout`/`stderr` 關閉，與 Stage 119 影音引擎達成全站 4 處子行程 100% 零 FD 洩漏。
  2. **Docker 防火牆本機綁定與 Nginx 反代強化（`docker-compose.yml`, `.env.example`, `deploy/nginx.conf.example`, `.dockerignore`）**：
     - `docker-compose.yml` 支援 `${BIND_HOST:-0.0.0.0}:${PORT:-8000}:8000`，VPS 前置 Caddy/Nginx 時可設 `BIND_HOST=127.0.0.1` 避免 Docker 繞過 UFW 直接暴露 8000 埠。
     - `deploy/nginx.conf.example` 升級 `Host $http_host` 與 `X-Forwarded-Host $http_host`，確保非標準埠反代與 CSRF Origin 檢驗完全相容；`.dockerignore` 額外排除 `docs/` 與 `deploy/` 進一步縮減建置上下文。
  3. **自動化驗證（`tests/test_stage120_deploy_and_subprocess_fd_hardening.py`）**：靜態稽核全後端 4 處子行程管線清理、實測 `_run_cmd()` 0.25 秒內取消中止不殘留，並驗證 Docker/Nginx/`.dockerignore` 安全規則。
- **驗證結果**：15/15 測試通過（1.13s）。

## Stage 121 — 修正照片轉 Word（OCR／AI／本機嵌圖）路由劫持與 SVG 壓縮淨化安全強化
- **備份分支**：`backup/stage-121-img-docx-routing-and-svg-security`
- **目標**：修復一般照片選擇轉 `.DOCX`（OCR 或 AI 視覺高還原）時被瀏覽器本地嵌圖靜默劫持導致無法產出可編輯文字的嚴重缺陷，並封堵 SVG 壓縮在未縮小體積時退回未淨化原檔的 XSS 隱患。
- **核心改動**：
  1. **照片轉 Word 三模式精準分流（`static/local-engines.js?v=30`, `static/app.js?v=81`）**：
     - 新增純函式 `shouldRunImageToDocxLocally()`：僅當來源為 `svg` 或使用者選用 `embed`（本機直接嵌圖進 Word・0% VPS・免登入）時於本地封裝；若選 `ocr`（PP-OCRv6）或 `llm`（AI 視覺高還原），`canRunInBrowser()` 與 `processImageLocally()` 皆明確交回伺服器辨識，不再靜默覆蓋成不可編輯圖片。
     - 同步升級 `canRunInBrowser()`：即使取消「優先本地處理」，SVG 仍永遠強制瀏覽器沙箱本地處理，杜絕伺服器端 XXE/SSRF 風險；訪客點選照片轉 Word 則自動預設為零 VPS 的 `embed` 模式免遇 403。
  2. **SVG 淨化器多層防繞過與永不回退原檔（`static/local-engines.js?v=30`）**：
     - 修正 SVG 壓縮流程永遠輸出經 `optimizeSvgText()` 淨化後的 `outBlob`，杜絕因輸出體積未縮減而把未淨化的含腳本原檔直接回傳。
     - 強化 `sanitizeSvgText()`：新增 `<!DOCTYPE>`／`<!ENTITY>` XXE 過濾、內層迭代剝除成對 `<script>`/`<foreignObject>`/`<iframe>`（防堵 `<scr<script></script>ipt>` 嵌套混淆）、`<svg/onload=...>` 斜線事件處理器正規化清除，以及 `data:image/svg+xml` 危險連結移除，同時完整保留合法 `href` 與 `#id` 漸層參考。
  3. **快取同步與自動化驗證（`static/toolbox.js?v=53`, `static/index.html`, `static/sw.js` → `litebox-shell-v86`, `tests/test_stage121_img_docx_routing_and_svg_security.py`）**：透過 JSC 驗證路由矩陣、嵌套腳本／XXE／斜線 XSS 與原檔回退阻擋。
- **驗證結果**：22/22 測試通過（0.79s）。

## Stage 122 — 根治百寶箱 3 項 ZIP 工具漏 `await`／欄位錯配崩潰、圖片縮放／白底參數失效與 10+ 處 Canvas／計時器記憶體洩漏
- **備份分支**：`backup/stage-122-toolbox-async-and-memory-hygiene`
- **目標**：系統性稽核 60 項本地百寶箱（`static/toolbox.js`）與本地引擎（`static/local-engines.js`）的非同步呼叫、參數合約、離屏 Canvas 與背景計時器生命週期，根治執行期崩潰與行動端 OOM 風險。
- **核心改動**：
  1. **修復 3 項本地 ZIP 工具真實執行期崩潰（`static/toolbox.js?v=54`, `static/local-engines.js?v=31`）**：
     - 修復工具 23（Favicon 套件 ZIP）、工具 48（批次改名 ZIP）與工具 55（長截圖無縫切分 ZIP）呼叫非同步 `buildZipStoredBlob()` 遺漏 `await`（原本會將 `Promise` 直接傳給 `URL.createObjectURL` 拋出 `TypeError`）以及工具 48／55 傳入 `data` 而非 `bytes` 導致 `.blob.arrayBuffer()` 崩潰的嚴重 Bug。
     - 同步升級 `buildZipStoredBlob()` 同時安全相容 `bytes`、`data` 與 `blob` 三種欄位並於缺料時回報友善繁中錯誤。
  2. **修復 5 項百寶箱工具縮圖尺寸與 2 處白底參數靜默失效（`static/local-engines.js?v=31`, `static/toolbox.js?v=54`）**：
     - 新增純函式 `normalizeRenderCanvasOptions()` 並接線至 `renderImageToCanvas()` 與 `renderSvgFileToCanvas()`，統一支援 `maxDim`/`maxDimension`、`fillWhite`/`fillBg`/`fillBackground` 與浮水印別名；原本視覺壓縮對比、隱私打碼、九宮格、批次縮圖 ZIP、證件照的長邊縮放與透明 PNG 嵌圖白底即日起全面生效。
  3. **全面補齊 Canvas／ImageBitmap／計時器回收閉環（`static/toolbox.js?v=54`, `static/local-engines.js?v=31`）**：
     - 為浮水印預覽、視覺壓縮對比、隱私打碼、3×3 九宮格、批次縮圖 ZIP 迴圈、證件照 4×6、Favicon 生成、相片調色工坊與影片單幀擷取（`captureVideoFrameLocally`）全面補上 `try ... finally { releaseCanvas(...); }` 及替換舊畫布前釋放，消除拖拉滑桿或批次處理 50 張照片時的行動端記憶體暴漲。
     - 追蹤 TOTP 每秒 `setInterval`（`totpTimerId`）並於 `pagehide` 統一清理計時器、停止麥克風／螢幕錄製串流、關閉 7 組 `ImageBitmap` 與釋放 5 組暫存底圖 Canvas。
  4. **永久防線與快取同步（`static/app.js?v=82`, `static/index.html`, `static/sw.js` → `litebox-shell-v87`, `tests/test_stage122_toolbox_async_and_memory_hygiene.py`）**：新增全站靜態掃描測試，確保未來任何 `export async function` 呼叫皆永不遺漏 `await`，並以 Python `zipfile.testzip()` 交叉驗證 UTF-8 重名去重 ZIP。
- **驗證結果**：23/23 測試通過（1.05s）。

## Stage 123 — 零重型套件載入之引擎能力偵測＋TTL 快取、反代 HTTPS Cookie 偵測與佇列清理強化
- **備份分支**：`backup/stage-123-zero-import-caps-and-proxy-auth`
- **目標**：消除首次 `GET /api/info` 即迫使 1C1G VPS 載入 `PIL` 與 `pillow_heif`（+5–18 MB RSS）以及每次輪詢重複掃描系統執行檔的熱路徑浪費，並補齊反代 HTTPS Cookie 與佇列機密清理細節。
- **核心改動**：
  1. **零載入引擎偵測＋60 秒 TTL 快取（`app/converters/__init__.py`, `app/main.py`）**：
     - 將 `detect_capabilities()` 改為全量 `importlib.util.find_spec()` 搭配 `PIL` 套件目錄 `_webp*`/`_avif*` 原生擴充掃描（若 `PIL.features` 已載入則沿用精確檢查），並以真實 `find_spec` 取代原本寫死的 `pymupdf: True`/`pdf2docx: True`。
     - 實測獨立子行程連打 5 次 `/api/info` 後，`PIL`、`pillow_heif`、`pymupdf`、`fitz`、`pdf2docx`、`rapidocr`、`onnxruntime`、`numpy`、`cv2`、`docx`、`pptx` 全數 0 載入，並新增執行緒安全 60 秒 TTL 快取＋防外部污染複本回傳；管理端 `/api/admin/diagnostics` 傳入 `force_refresh=True` 保持即時偵測。
  2. **反代 HTTPS 判定升級（`app/auth.py`）**：`AuthManager._is_https()` 於受信任反代來源時同步支援 `X-Forwarded-Proto`、`X-Forwarded-Scheme` 與 RFC 7239 `Forwarded: ...;proto=https`，公網未受信任來源偽造標頭一律拒絕，確保 Caddy／Nginx／Traefik／Cloudflare Tunnel 下 `Secure` Cookie 正確生效。
  3. **佇列清理與路徑安全強化（`app/queue_manager.py`）**：`purge_for_owner()` 補齊 `job.scrub_secrets()` 與 `expires_at = 0.0`；`_prune_old_metadata()` 逾期轉狀態時同步歸零 `expires_at`；完成後刪除原始上傳檔時改採 `resolve()` 安全比對防符號連結誤刪。
  4. **自動化驗證（`tests/test_stage123_zero_import_caps_and_proxy_auth.py`）**：獨立子行程實測 `/api/info` 零重型模組載入、TTL 快取與防竄改測試、反代標頭與公網防偽測試、以及 `purge_for_owner` 機密抹除隔離測試。
- **驗證結果**：13/13 測試通過（2.61s）。

## Stage 124 — 瀏覽器端零上傳 PDF 結構即時體檢引擎、多圖合 PDF 支援 SVG 與 Web Audio 記憶體釋放
- **備份分支**：`backup/stage-124-client-pdf-inspect-and-media-fixes`
- **目標**：將 PDF 工具箱選檔即自動觸發的「PDF 結構體檢」由整檔上傳至 VPS 下放至瀏覽器本地零上傳解析，並修復多圖合 PDF 遇到 `.svg` 崩潰與音訊轉 WAV 殘留解碼緩衝區的問題。
- **核心改動**：
  1. **純 JS 零上傳 PDF 結構即時體檢（`static/local-engines.js?v=32`, `static/app.js?v=83`）**：
     - 新增 `inspectPdfBytesLocally()` 與切片式 `inspectPdfFileLocally()`（大檔僅讀頭尾各 1.5 MB 防爆行動端 RAM），於毫秒內辨識 PDF 版本、密碼加密（`/Encrypt`）、根樹總頁數（`/Type /Pages /Count`）、紙張規格（A4/A3/A5/Letter 直橫向與自訂 mm）、文字字型層、書籤目錄、互動表單與內嵌影像，完全不消耗 VPS CPU／頻寬且離線可用。
     - 若遇高度壓縮 PDF 1.5+ `ObjStm` 無法在明文判讀頁數時，誠實回傳 `confident: false` 並於連線狀態無縫退回 `/api/pdf-tools/inspect`。
  2. **多圖合 PDF 支援 SVG 與沙箱強制分流（`static/local-engines.js?v=32`, `static/app.js?v=83`）**：
     - `buildImagesPdfBlob()` 改經 `renderImageToCanvas(entry.file, { maxDim, fillWhite: true })`，解決傳入 `.svg` 時直接呼叫 `createImageBitmap` 拋出 `InvalidStateError` 的崩潰，同時保留 EXIF 自動擺正、白底去透明與 16MP 安全上限；`images_to_pdf` 若包含 `.svg` 亦強制於瀏覽器本地沙箱完成。
  3. **Web Audio 記憶體釋放與 `MM:SS` 時間碼相容（`static/local-engines.js?v=32`）**：`processAudioToWavLocally()` 不再回傳全站無人取用的大型未壓縮 `decodedBuffer`（立即回收數十 MB Float32 PCM），並支援直接傳入 `"01:15"` 等時間碼字串。
  4. **快取同步與跨引擎實測（`static/toolbox.js?v=55`, `static/index.html`, `static/sw.js` → `litebox-shell-v88`, `tests/test_stage124_client_pdf_inspect_and_media_fixes.py`）**：以 PyMuPDF 產生真實多頁 A4 直／橫向、Letter、書籤與 AES-256 加密 PDF 送入 JSC 驗證 100% 吻合。
- **驗證結果**：21/21 測試通過（0.97s）。

## Stage 125 — LLM 模組零重型預載、混淆 IP／模型路徑／CRLF SSRF 防護與暫存符號連結安全清理
- **備份分支**：`backup/stage-125-llm-ssrf-lazy-and-storage-symlinks`
- **目標**：防止管理端儲存或測試外部 AI 設定時連帶把 PyMuPDF／PIL／python-docx（約 25 MB）載入常駐記憶體，封堵十進位／十六進位／八進位／簡寫 IP 混淆與模型名稱注入，並確保暫存清理絕不跟隨目錄符號連結。
- **核心改動**：
  1. **`app/converters/llm_vision.py` 延遲載入與縱深 SSRF／注入防護**：
     - 將 `pymupdf`、`PIL`、`docx`、`html_docx`、`pdf_word` 全數移至實際執行轉換函式內延遲匯入，獨立子行程驗證呼叫 `validate_llm_base_url()` 載入 0 項重型模組。
     - `validate_llm_base_url()` 攔截十進位（`2852039166`）、十六進位（`0x7f000001`）、八進位（`0177.0.0.1`）與簡寫 IPv4（`127.1`）混淆繞過、剝除 DNS 回傳的 IPv6 `%zone` 尾碼防止漏檢 `fe80::1%eth0`，並阻斷 URL／API Key 的 CRLF 換行標頭注入與 `model` 路徑穿越／查詢注入（`..`、`?`、`#`、空白）。
     - `_encode_pil_for_vision()` 於 `finally` 主動關閉所有中繼影像副本降低峰值記憶體。
  2. **`app/storage.py` 符號連結安全隔離**：`purge_all()` 與 `sweep_expired()` 嚴格區分真實目錄與目錄符號連結（僅 `unlink` 符號連結本身，絕不觸動指向的外部目錄），並以 `os.walk(..., followlinks=False)` 取代 `rglob("*")` 防止遞迴追蹤連結。
  3. **`app/runtime_config.py`**：管理端更新 `llm_base_url`／`llm_api_key` 時同步過濾控制與換行字元。
  4. **自動化驗證（`tests/test_stage125_llm_ssrf_lazy_and_storage_symlinks.py`）**：獨立子行程零載入驗證、6 種混淆 IP/CRLF 參數化測試、IPv6 zone ID DNS 模擬、模型注入阻擋與外部目錄符號連結安全清理測試。
- **驗證結果**：26/26 測試通過（3.02s）。

## Stage 126 — `.ZIP`／`.LBXENC` 二進位拖放直達自動載入與待處理區零 VPS 分流摘要
- **備份分支**：`backup/stage-126-binary-drop-and-staging-split`
- **目標**：補齊拖放 `.zip` 與 `.lbxenc` 到主工作台時仍須手動重新選檔的體驗斷點，並在待處理區即時顯示本機零上傳與伺服器佇列分流筆數，讓隱私與省流效益一目了然。
- **核心改動**：
  1. **二進位檔案拖放直達百寶箱自動載入（`static/text-tools.js?v=29`, `static/app.js?v=84`, `static/toolbox.js?v=56`）**：
     - 為 `LOCAL_DROP_ROUTES` 中的 `zip`（`tb-zr-input`）與 `lbxenc`（`tb-vault-input`）新增 `fileInputId`，主工作台透過 `CustomEvent("litebox:drop-file")` 無縫將拖放檔案直送百寶箱內部的 `loadZipArchiveFile()` 與 `loadVaultFile()` 立即解析／備妥解密，完全不觸碰後端伺服器（後端 `POST /api/jobs` 仍嚴格以 HTTP 400 拒收 `.zip`/`.md`），並於 `pagehide` 釋放 `zrBuffer`/`vaultFile`。
  2. **待處理區零 VPS 即時分流摘要（`static/text-tools.js?v=29`, `static/app.js?v=84`, `static/index.html`）**：
     - 新增純函式 `summarizeStagingSplit()` 計算本地零上傳 vs 伺服器佇列檔數與容量，即時渲染 `#staging-split-pill`（如 `⚡ 全數 3 檔本機零上傳（0% VPS・不扣額度）`）並動態調整主按鈕文案（`⚡ 本機零上傳處理（3 個檔案）`）。
  3. **快取同步與自動化驗證（`static/sw.js` → `litebox-shell-v89`, `tests/test_stage126_binary_drop_and_staging_split.py`）**：驗證四種佇列分流情境、二進位路由 DOM 對應以及後端 `.zip`/`.md` HTTP 400 鐵律。
- **驗證結果**：23/23 測試通過（1.15s）。

## Stage 127 — 統一反代 HSTS、管理端帳號停用／刪除即時清暫存與受控 SQLite 熱備份隔離
- **備份分支**：`backup/stage-127-admin-lifecycle-and-hsts`
- **目標**：補齊管理端帳號生命週期（停用／刪除／自重設密碼）、SQLite 線上備份暫存檔歸屬與反代 HSTS 一致性，徹底消除公用 `/tmp` 孤兒備份與已停用帳號暫存殘留。
- **核心改動**：
  1. **統一反代 HTTPS 判定（`app/auth.py`, `app/main.py`）**：將 `AuthManager.is_https_request()` 公開供 `Strict-Transport-Security` 中介層與 Cookie `Secure` 共用，確保在 RFC 7239 `Forwarded: proto=https` 與 `X-Forwarded-Scheme: https` 反代環境下安全標頭與 Cookie 行為 100% 一致。
  2. **管理端停用／刪除會員即時清暫存（`app/main.py`）**：於 `PATCH /api/admin/users/{user_id}`（`is_active=False`）與 `DELETE /api/admin/users/{user_id}` 立即呼叫 `job_queue.purge_for_owner(f"user:{user_id}")`，即時清空磁碟暫存目錄並抹除機密選項；同時在管理員重設自己密碼時自動續簽當前 Cookie（其餘舊工作階段依舊因 `session_version` 遞增立即失效）。
  3. **SQLite 線上熱備份收斂至受控暫存區（`app/main.py`）**：`/api/admin/db/backup` 改寫入 `storage_manager.temp_dir` 並設權限 `0o600`（取代公用 `/tmp`），即使遭遇異常重啟亦會被啟動清空與 TTL 巡檢自動掃除；同步為 `/api/admin/users` 與 `/api/admin/audit/export` 查詢參數補上 `max_length` 上限。
  4. **自動化驗證（`tests/test_stage127_admin_lifecycle_and_hsts.py`）**：端對端實測 RFC 7239 HSTS、停用→即時清暫存→重設密碼舊 Cookie 失效→刪除即時清暫存、受控熱備份零殘留與查詢參數超長 422 守衛。
- **驗證結果**：13/13 測試通過（2.95s）。

## Stage 128 — 影音／圖片三大媒體引擎 `Inf`/`NaN` 防護、目標體積即時取消、AVIF/HEIC 8192px 上限與中繼影像釋放
- **備份分支**：`backup/stage-128-media-converters-hardening`
- **目標**：補齊圖片、音訊、影片三引擎的 `Inf`/`NaN` `OverflowError` 邊界缺口，避免 AVIF/HEIC 超長拼接圖在 1C1G 上撐爆編碼器記憶體，並於圖片管線每一步驟立即釋放中繼 PIL 影像。
- **核心改動**：
  1. **三引擎 `math.isfinite`／`OverflowError` 防護（`app/converters/image_conv.py`, `app/converters/audio_conv.py`, `app/converters/video_conv.py`）**：修復 `_safe_int()`、`_clamp_sample_rate()` 與 `_clamp_video_rotate()` 傳入 `"inf"`/`"nan"` 時 `int(float(...))` 拋出未捕獲 `OverflowError` 的問題。
  2. **圖片管線 1C1G 峰值記憶體壓低與即時取消（`app/converters/image_conv.py`）**：
     - `_save_to_target_kb()` 支援 `job.is_cancelled()` 即時中止（停止多輪 AVIF 編碼），並在縮圖迴圈與 `finally` 立即釋放舊縮圖。
     - `exif_transpose` 僅在未旋轉時才複製，杜絕直拍大圖在記憶體同時存在雙倍 48MP 點陣；旋轉、去白邊、文件掃描增強、白底合成、ICO 生成與各格式輸出皆於 `finally` 立即關閉中繼影像。
     - 為 AVIF 與 HEIC 補上 8192px 1C1G 安全邊長等比上限，防止 `libaom`/`libx265` OOM。
  3. **自動化驗證（`tests/test_stage128_media_converters_hardening.py`）**：驗證 `Inf`/`NaN` 參數、旋轉＋去白邊＋掃描增強＋目標體積／ICO／PDF 完整管線、目標體積預取消立即中止，以及 `32×9000` 超長圖轉 AVIF 自動縮放至 `≤ 8192px`。
- **驗證結果**：14/14 測試通過（0.62s）。

## Stage 129 — 363 項全站回歸檢查點與防禦式子行程管線關閉統一
- **備份分支**：`backup/stage-129-full-363-checkpoint`
- **目標**：在持續迭代進入最後一小時前執行全站所有 128 階段完整回歸測試，即時清除任何跨階段累積的相容性落差，並驗證 1C1G 常駐記憶體水位。
- **核心改動**：
  1. **四大子行程 `finally` 防禦式管線關閉（`app/converters/audio_conv.py`, `doc_conv.py`, `pdf_word.py`, `video_conv.py`）**：全面改為 `for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):`，即使遇無管線子行程或精簡 Mock 物件亦絕不拋出 `AttributeError`，並同步升級 `tests/test_stage120_deploy_and_subprocess_fd_hardening.py` 靜態守門檢查。
  2. **情境預設回歸對齊（`tests/test_stage61_smart_drop_and_presets.py`）**：更新早期固定筆數與 `aud-wav-local` 舊斷言，吻合 Stage 114 擴充後的 6 組影片情境、3 組純文字情境與本地 Web Audio 峰值正規化能力。
- **驗證結果**：**363/363 測試 100% 通過**（49.16s）；`litebox doctor` **8 項正常 / 0 項建議 / 0 項異常**，主行程冷啟動實測 RSS 僅 **44.2 MB**（OCR 100% 隔離未載入）。

## Stage 130 — 唯讀掛載 SQLite 備份安全還原、`doctor` 零預載引擎檢查與 Service Worker 自訂後台隔離
- **備份分支**：`backup/stage-130-cli-ro-restore-and-sw-isolation`
- **目標**：解決從唯讀備份掛載（Docker `:ro`／唯讀 NAS 目錄）執行 `litebox db-restore` 時因 SQLite WAL 標頭試圖寫入 `-shm` 而失敗的真實維運陷阱，並補齊 `doctor` 重型引擎隔離檢查與 Service Worker 自訂隱藏 `ADMIN_PATH` 保護。
- **核心改動**：
  1. **`litebox db-restore` 唯讀備份掛載相容（`app/cli.py`）**：新增 `_open_ro_backup()`，來源靜態備份檔無 `-wal` 副檔時自動以 `?mode=ro&immutable=1` 開啟（遇唯讀目錄錯誤亦安全回退），在 `0500` 唯讀目錄＋`0400` 唯讀備份檔實測完整還原並通過 `PRAGMA quick_check`。
  2. **`litebox doctor` 新增 `lazy_heavy_isolation` 檢查（`app/cli.py`）**：即時驗證主行程冷啟動未預載 `PIL`/`pillow_heif`/`pymupdf`/`pdf2docx`/`rapidocr`/`onnxruntime` 等重型套件（實測 9 項正常 / 0 建議 / 0 異常，RSS 44.5 MB），並補齊 `--json` 說明中的 `purge`。
  3. **Service Worker 隱藏管理路徑隔離與離線容錯（`static/sw.js` → `litebox-shell-v90`）**：明確排除 `admin.html`/`admin.js`，將離線主殼回退限縮至根路徑 `/`（保留 `/?tab=...&tool=...` 離線秒開且絕不將自訂隱藏 `ADMIN_PATH` 導向公開首頁），並為離線快取未命中回傳乾淨 `503 Offline` 回應。
  4. **自動化驗證（`tests/test_stage130_cli_ro_restore_and_sw_isolation.py`）**：實測 `0500`＋`0400` 唯讀備份還原、獨立行程 `doctor --json` 與 `sw.js` 隔離規則。
- **驗證結果**：14/14 測試通過（2.51s）。

## Stage 131 — 全前端 XSS 稽核：修復 Markdown 查詢參數雙重跳脫、封堵協定相對跳轉與離線匯出 HTML CSP 防護
- **備份分支**：`backup/stage-131-markdown-url-and-html-export-csp`
- **目標**：對 `app.js`、`toolbox.js`、`admin.js` 與 `text-tools.js` 所有 `.innerHTML` 與 HTML 生成器執行系統性 XSS 稽核，修復 Markdown 連結網址雙重跳脫 Bug 並為離線匯出檔案加上瀏覽器級 CSP 防護。
- **核心改動**：
  1. **Markdown 安全渲染器 3 項修復（`static/text-tools.js?v=30`）**：
     - 修復 `_safeHref()` 對已跳脫的 `&amp;` 二次跳脫成 `&amp;amp;` 導致所有含查詢參數（`?a=1&b=2`）連結損壞的 Bug，並將相對路徑嚴格限制為 `^\/(?!\/)` 封堵 `//evil.com` 協定相對外部跳轉。
     - `_renderInlineMd()` 先剝除 `\u0000` 消除行內程式碼佔位符碰撞風險；段落掃描迴圈遇到 `---`/`***`/`___` 分隔線即時分段不再吞併。
  2. **離線匯出獨立 HTML 內嵌 CSP 標頭（`static/text-tools.js?v=30`）**：為 `buildStandaloneMarkdownHtml()` 與 `buildInvoiceHtml()` 加上 `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;" />`，即使使用者於本機 `file://` 開啟亦具備縱深腳本阻擋防護。
  3. **快取同步與自動化驗證（`static/app.js?v=85`, `static/toolbox.js?v=57`, `static/index.html`, `static/sw.js` → `litebox-shell-v91`, `tests/test_stage131_markdown_url_and_html_export_csp.py`）**：以 JSC 實測查詢網址、`//evil.com`、`javascript:`/`data:`、NUL 碰撞、段落接 `---` 與離線 HTML CSP。
- **驗證結果**：20/20 測試通過（1.03s）。

## Stage 132 — 檔案保險箱檔名／MIME 安全淨化、瀏覽器 OOXML Word XML 1.0 合規強化與 HTML 壓縮防碰撞
- **備份分支**：`backup/stage-132-vault-and-ooxml-xml10-hardening`
- **目標**：補齊 `.lbxenc` 解密後中繼檔名與危險腳本 MIME 的安全淨化、消除孤立 UTF-16 代理字元造成 Word／`python-docx` 無法開啟 `.docx` 的隱藏缺陷，並讓 `minifyHtmlSafe()` 免疫佔位符碰撞。
- **核心改動**：
  1. **AES-256-GCM 保險箱解封淨化（`static/local-engines.js?v=33`）**：`unpackVaultPayload()` 新增 `_sanitizeVaultFilename()`（剝除 `../`、斜線、控制字元與 BiDi RTLO 副檔名偽裝）與 `_sanitizeVaultMime()`（將 `text/html`/`image/svg+xml`/`javascript` 等可執行型 MIME 安全降級為 `application/octet-stream`），並攔截損毀 JSON 回報友善繁中錯誤。
  2. **OOXML Word 產生器 XML 1.0 嚴格合規（`static/local-engines.js?v=33`）**：`_xmlEscapeClean()` 新增 O(n) `_stripLoneSurrogates()` 剝除未配對 UTF-16 代理碼位與 `\uFFFE`/`\uFFFF`（同時完整保留合法四位元組 Emoji 與罕用中文字），確保瀏覽器生成之 `.docx` 100% 通過 `zipfile.testzip()` 與 `python-docx` 嚴格解析。
  3. **HTML 壓縮器動態防碰撞哨兵（`static/local-engines.js?v=33`）**：`minifyHtmlSafe()` 動態避讓原文內容，杜絕私用區或字面哨兵字串被誤替換。
  4. **快取同步與跨引擎驗證（`static/app.js?v=86`, `static/toolbox.js?v=58`, `static/index.html`, `static/sw.js` → `litebox-shell-v92`, `tests/test_stage132_vault_and_ooxml_xml10_hardening.py`）**：以 JSC 搭配 Python `python-docx` 與 `zipfile` 交叉驗證。
- **驗證結果**：21/21 測試通過（1.12s）。

## Stage 133 — 離線百寶箱深層連結 0ms 秒開、PDF `⌘/Ctrl+Enter` 送出、100 工具搜尋文案統一與 GIF 編碼 `NaN` 防呆
- **備份分支**：`backup/stage-133-offline-deeplink-shortcuts-and-gif-guard`
- **目標**：讓離線或弱網開啟 `/?tab=toolbox&tool=...` 零算力直達連結無須等待 `/api/info` 逾時即刻秒開，補齊 PDF 工具箱快捷送出與彈窗防誤觸，同步更新 100 項工具搜尋提示文案並加固 GIF89a 編碼參數邊界。
- **核心改動**：
  1. **離線零延遲百寶箱深層連結（`static/app.js?v=87`）**：若網址直指 `tab=toolbox`，不等 `bootWorkbench()` 網路請求完成即於 0ms 展開目標離線工具；同時在背景非同步啟動系統狀態同步。
  2. **鍵盤快捷鍵與彈窗防誤觸（`static/app.js?v=87`, `static/index.html`）**：
     - `Ctrl / ⌘ + Enter` 新增對「PDF 瑞士刀」分頁的即時送出支援；單鍵快捷鍵（`1–7`、`O`、`D`、`?`）於 `contentEditable` 或任何彈窗（登入／帳號／AI／⌘K）開啟時自動略過防誤觸背景。
     - 將 `static/index.html` 3 處舊版「60+ 工具」全面更新為「100+ 項工具」，並新增永久自動化測試驗證 60 項本地百寶箱與 `CMDK_LOCAL_TOOLS` 100% 一致、40 項 PDF 瑞士刀完全對齊。
  3. **GIF89a 編碼器 `NaN` 防呆（`static/gif-encoder.js?v=3`, `static/toolbox.js?v=59`, `static/sw.js` → `litebox-shell-v93`）**：`encodeFramesToGifBytes()` 對 `options.delayMs`、`options.loop` 與 `frame.delayMs` 套用 `Number.isFinite` 保護，並透過 JSC＋Pillow 交叉解碼驗證 2 幀動態 GIF 輸出。
- **驗證結果**：20/20 測試通過（1.04s）。

## Stage 134 — 長片剪輯／倍速瀏覽器本地 WebM 零上傳判定對齊、LINE 10MB 目標大小選單補齊與剪輯即時重繪
- **備份分支**：`backup/stage-134-video-clip-offload-and-staging-sync`
- **目標**：打通長片剪輯（> 60s 原片擷取 ≤ 60s 片段）與倍速壓縮在待處理列表的瀏覽器本地 WebM 零上傳卸載入口，消除慢動作 0.5× 誤放行，並修正快速情境「LINE / Discord ≤ 10MB」下拉顯示錯位與輸入剪輯時間碼未即時更新分流標籤的體驗缺口。
- **核心改動**：
  1. **純函式本地 WebM 資格判定（`static/local-engines.js?v=34`）**：新增並匯出 `canOfferLocalWebmClip(item, hasVideoRecorder)`，計算口徑與 `computeLocalVideoEncodePlan()` 完全對齊：
     - 原片 > 60 秒時，若設定 `trimStart`／`trimEnd` 或加速（最高 `2.0×`）使輸出片長 `≤ 60.5s`，即開放勾選瀏覽器零上傳 WebM 編修；
     - 慢動作 `0.5×` 導致輸出片長 `> 60.5s` 時自動退回 VPS 引擎，杜絕執行階段才報錯；
     - 尚未探測片長前允許勾選，若已填入明確起迄區間則即時驗證。
  2. **待處理列分流同步與 10MB 選單補齊（`static/app.js?v=88`, `static/toolbox.js?v=60`, `static/index.html`, `static/sw.js` → `litebox-shell-v94`）**：
     - `canRunInBrowser()` 與 `renderStaging()` 全面統一呼叫 `canOfferLocalWebmClip()`；
     - `<select data-field="targetSizeMb">` 補上 `<option value="10">壓至 ≤ 10 MB（LINE / Discord）</option>`，與 `text-tools.js` 快速情境 100% 同步；
     - 移除 `trimStart`／`trimEnd` `change` 監聽器提早 `return;`，使編輯完時間碼後立刻刷新本地卸載勾選、零上傳標籤與 `#staging-split-pill`。
  3. **JSC 交叉驗證與靜態守護（`tests/test_stage134_video_clip_offload_and_staging_sync.py`）**：以 macOS JSC 跑完 12 組邊界矩陣並與 `computeLocalVideoEncodePlan()` 逐一驗證口徑 100% 一致，同時守護 `targetSizeMb` 選單與快速情境完全對齊。
- **驗證結果**：29/29 測試通過（1.26s）。

## Stage 135 — 文件與 PDF→Word 引擎 XML 1.0 非法字元淨化、1C1G 頁數／像素炸彈上限與 PIL 記憶體釋放
- **備份分支**：`backup/stage-135-doc-xml10-and-1c1g-bounds`
- **目標**：杜絕含 `\ufffe`/`\uffff`/孤立代理字元的 TXT／CSV／HTML／PDF 在生成 Word 時觸發 `python-docx`/`lxml` 崩潰，補齊 1C1G VPS 記憶體保護上限（PDF 轉 Word 頁數上限、純文字／HTML／CSV 轉 PDF 頁數上限、PDF 內嵌影像像素炸彈防護）與中繼 PIL 影像釋放。
- **核心改動**：
  1. **XML 1.0 嚴格字元淨化（`app/converters/doc_conv.py`, `app/converters/html_docx.py`, `app/converters/pdf_word.py`）**：將三處 XML 過濾正規式全面升級為 `[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]`，清除控制字元、孤立 UTF-16 代理碼位與 `U+FFFE`/`U+FFFF` 非字元，同時完整保留合法 4 位元組 Emoji 與繁體中文。
  2. **1C1G 渲染頁數上限與取消檢查（`app/converters/doc_conv.py`）**：
     - 新增 `MAX_RENDER_PDF_PAGES = 200` 與 `MAX_TXT_TO_PDF_LINES = 15_000`，套用於 `fitz.Story`（非 CJK HTML 與備援 DOCX→PDF）、繁中結構化 HTML→PDF、CSV 表格→PDF 與純文字→PDF，並加入週期性 `job.is_cancelled()` 立即中止檢查。
     - `_compress_pdf_pymupdf()` 補上 `MAX_OOXML_IMAGE_PIXELS` 像素炸彈檢查與中繼 `rgb.close()`；`_compress_ooxml()` 以 `finally:` 關閉所有中繼 PIL 影像（`work`／`rgba`／`bg`／`quantize`）消除多圖簡報記憶體峰值。
  3. **PDF → Word 安全頁數與內嵌大圖上限（`app/converters/pdf_word.py`）**：新增 `MAX_PDF_TO_DOCX_PAGES = 250`、`MAX_PDF_TO_DOCX_LAYOUT_PAGES = 120` 與 `MAX_NATIVE_EMBED_IMAGE_BYTES = 8 MB`，並於頁質預掃描迴圈支援即時取消中止。
  4. **自動化回歸測試（`tests/test_stage135_doc_xml10_and_1c1g_bounds.py`）**：實測 TXT/CSV/HTML 含非法 XML 1.0 字元轉 Word、4 種文字來源轉 PDF 上限與取消、PDF→Word 頁數上限與取消、以及 OOXML／PyMuPDF 像素防護。
- **驗證結果**：31/31 測試通過（2.58s）。

## Stage 136 — 修復 PDF 瑞士刀 4 項工具頁碼範圍 `NameError`、巨幅海報防 OOM、數值防呆與全後端 AST 守護
- **備份分支**：`backup/stage-136-pdf-tools-range-and-1c1g-guards`
- **目標**：徹底修復 4 項 PDF 進階工具在填入指定頁碼範圍時引發 `NameError` 的高嚴重度缺陷、防禦 200 英吋級巨幅工程圖／海報 PDF 渲染 OOM、消除 PIL 影像洩漏與 `NaN`/`inf` 數值崩潰，並建立全後端永久 AST 未定義名稱防線。
- **核心改動**：
  1. **修復 4 處真實 `NameError`（`app/converters/pdf_tools.py`）**：將 `_tool_extract_tables_csv`、`_tool_invert_dark_mode`、`_tool_search_text` 與 `_tool_contact_sheet` 中不存在的 `parse_page_range(...)` 全面更正為 `parse_page_spec(...)`。
  2. **巨幅海報 PDF 動態縮放夾緊防 OOM（`app/converters/pdf_tools.py`）**：新增 `_safe_page_matrix()` 並導入 `_tool_to_image`（3200 px）、`_tool_to_images_zip`（3200 px）與 `_tool_grayscale`（2600 px），即使上傳 14,400×14,400 pt 巨幅海報亦不會配置 GB 級 Pixmap 撐爆 1C1G RAM。
  3. **PIL 影像資源清理與像素炸彈防禦（`app/converters/pdf_tools.py`）**：
     - `_tool_to_image()` 提前擷取 `out_w, out_h` 再關閉 `canvas`，並在 `finally:` 確保中止或例外時關閉所有已渲染 `rendered` 影像；
     - `_tool_sign_stamp()` 補齊 `MAX_PDF_IMAGE_PIXELS`（8,000 萬像素）上限與 `DecompressionBombError` 防護，並與 `_tool_images_to_pdf()` 同步以 `finally:` 關閉所有中繼 PIL 影像。
  4. **防 `NaN`/`inf` 數值安全轉換與全後端 AST 守護（`app/converters/pdf_tools.py`, `tests/test_stage136_pdf_tools_range_and_1c1g_guards.py`）**：新增 `_safe_int()`／`_safe_float()` 套用於 `process_pdf_tool()` 與子工具；於測試加入全體 `app/**/*.py` AST 未定義名稱永久守護。
- **驗證結果**：18/18 測試通過（1.15s）。

## Stage 137 — 全體前端語法／ESM／DOM ID 永久守護與管理後台防連點／例外隔離／生命週期強化
- **備份分支**：`backup/stage-137-frontend-integrity-and-admin-ux`
- **目標**：建立覆蓋全部 10 支前端 JS 的自動化語法、ESM 匯入匯出一致度與零懸空 DOM ID 永久守護測試，並補強站長後台表單防連點送出、例外處理與分頁前景即時刷新。
- **核心改動**：
  1. **站長後台防連點與例外保護（`static/admin.js?v=13`, `static/admin.html`）**：
     - 新增 `withSubmitLock(formEl, fn)` 套用於全部 7 張後台表單（系統設定、訪客／會員規則、預設大模型、建立／編輯帳號、重設密碼、建立邀請碼），杜絕高延遲環境下連點送出重複寫入；
     - 為 `loadUsers()`、`loadInvites()`、`#admin-refresh-btn` 與 `#admin-logout-btn` 補上完整 `try/catch` 與行內錯誤提示，消除工作階段逾時或斷網時的未處理 Promise 拒絕；
     - 同步管理員自改密碼提示文案（「目前連線已自動續期，其他裝置已登出」）、補上編輯／改密彈窗遮罩點擊關閉、將 `auditSearchTimer` 納入 `state` 並於 `stopQueuePolling()`／`pagehide` 釋放，以及切回前景（`visibilitychange`）立即更新佇列狀態。
  2. **全體前端永久靜態防線（`tests/test_stage137_frontend_integrity_and_admin_ux.py`）**：以 macOS JSC 驗證全部 10 支 `static/*.js` 語法正確、驗證全部具名 ESM 匯入與目標匯出 100% 匹配，並驗證 `app.js`/`toolbox.js`/`admin.js` 零懸空 DOM `#id` 查詢。
- **驗證結果**：18/18 測試通過（1.73s）。

## Stage 138 — PDF 路由零重型誤載入、下載端點可執行 MIME 降級、HTML/CSV 同格式精簡修復與符號連結計數隔離
- **備份分支**：`backup/stage-138-lazy-pdf-routes-and-download-mime`
- **目標**：杜絕無效或遭拒的 `/api/pdf-tools` 與 `/api/pdf-tools/inspect` 請求提早將 PyMuPDF／Pillow 載入常駐記憶體、消除 `inspect` 阻塞事件迴圈、在檔案下載端點對可執行型 MIME 套用同源縱深防禦，並打通 `HTML`/`CSV` 同格式精簡死碼分支。
- **核心改動**：
  1. **PDF 路由零重型誤載入與非阻塞探測（`app/converters/__init__.py`, `app/converters/pdf_tools.py`, `app/main.py`）**：
     - 將 40 項 `VALID_PDF_TOOLS` 常數移至輕量 `app/converters/__init__.py`（於 `pdf_tools.py` 重匯出維持相容），使 `POST /api/pdf-tools` 請求驗證完全不匯入 PyMuPDF／Pillow；
     - `POST /api/pdf-tools/inspect` 延後至副檔名／容量／魔術位元組全部通過後才載入 `inspect_pdf_file` 並以 `asyncio.to_thread()` 執行，不阻塞 FastAPI 事件迴圈。
  2. **檔案下載可執行 MIME 安全降級（`app/main.py`）**：`GET /api/jobs/{job_id}/download` 對 `text/html`、`application/xhtml+xml`、`image/svg+xml` 與 JavaScript 類 MIME 強制降級為 `application/octet-stream`，搭配 `Content-Disposition: attachment` 與 `X-Content-Type-Options: nosniff` 達成雙重同源防護。
  3. **打通 `HTML`/`CSV` 同格式精簡死碼分支與符號連結計數防護（`app/converters/doc_conv.py`, `app/storage.py`）**：`process_document()` 放行 `is_compress` 下 `csv`/`html`/`txt` 同格式精簡；`TempStorageManager.get_dir_count()` 排除符號連結，與 `purge_all()`／`sweep_expired()` 保持一致。
  4. **獨立子行程與整合驗證（`tests/test_stage138_lazy_pdf_routes_and_download_mime.py`）**：以全新冷啟動子行程驗證無效 PDF 請求載入 0 個重型模組，並實測 `.html`/`.svg` 下載降級與符號連結計數。
- **驗證結果**：25/25 測試通過（2.34s）。

## Stage 139 — 限流跨視窗安全淘汰、精準 `Retry-After` 與佇列終止態機密／進度清理對齊
- **備份分支**：`backup/stage-139-auth-ratelimit-and-queue-terminals`
- **目標**：防止共用限流桶在短視窗全局淘汰時誤清長視窗限流紀錄、對齊 RFC 6585 剩餘秒數 `Retry-After`，並讓佇列所有終止態（`expired`、`deleted`、逾時與異常失敗）一致清除 `expires_at`、`progress_detail` 與記憶體敏感資訊。
- **核心改動**：
  1. **限流跨視窗淘汰保護與精準 `Retry-After`（`app/auth.py`）**：
     - `_prune_window()` 支援獨立 `global_sweep_window`，於 `check_rate_limit()` 採用 `max(window_seconds, 900)` 防止 60s 探測誤清 300s/600s 長視窗封鎖桶；
     - 新增 `_calc_retry_after()` 統一套用於註冊、AI 測試與通用限流，回傳真實剩餘等待秒數而非固定整段視窗。
  2. **佇列終止態一致化清理（`app/queue_manager.py`）**：
     - `mark_expired()` 與 `delete_job()` 統一歸零 `expires_at = 0.0`、清空 `progress_detail = None` 並呼叫 `scrub_secrets()`；
     - `asyncio.TimeoutError` 與一般例外分支同步清空 `progress_detail = None`，避免前端卡片殘留舊百分比字串。
  3. **自動化驗證（`tests/test_stage139_auth_ratelimit_and_queue_terminals.py`）**：驗證跨視窗淘汰保留、剩餘秒數計算、逾期／刪除歸零抹密與逾時／失敗清空進度。
- **驗證結果**：13/13 測試通過（3.63s）。

## Stage 140 — `v3.5.0` 版本一致升級、中英文文件與專案 Skill 全面同步與 398 項全量回歸驗收
- **備份分支**：`backup/stage-140-release-v3.5.0-and-full-398-verified`（同步標記 `backup/stage-final-v3.5.0`）
- **目標**：將專案版本一致升級至 `3.5.0`，全面同步中英文 README 與 `.agents/skills/litebox-project/` 架構指南至最新的 100 項工具與 44.5 MB 零預載架構，並執行完整 CLI 體檢與 398 項全量測試驗收。
- **核心改動**：
  1. **版本一致升版至 `3.5.0`（`pyproject.toml`, `app/cli.py`, `app/main.py`）**：同步套件版號、CLI `--version`、FastAPI app 版號與 `GET /api/info` 回傳版號。
  2. **文件與專案技能同步（`README.zh-TW.md`, `README.md`, `.agents/skills/litebox-project/SKILL.md`, `.agents/skills/litebox-project/references/architecture-and-pitfalls.md`）**：
     - 完整更新為 100 項專業工具（40 項 PDF 瑞士刀＋60 項零算力瀏覽器百寶箱）、最新瀏覽器零上傳卸載引擎、44.5 MB 冷啟動待機實測數據、`litebox doctor`/`stats`/`db-backup`/`db-restore` 維運命令、`BIND_HOST` 與 Nginx `$http_host` 提醒；
     - 於專案 Skill 避坑手冊補齊 XML 1.0 非法字元、唯讀掛載 `immutable=1`、巨幅海報 Pixmap 防護與永久 AST/ESM/DOM 守護清單。
  3. **最終版本與冷啟動守護（`tests/test_stage140_release_v350_parity.py`, `tests/test_stage118_engine_transparency_and_admin_a11y.py`）**：新增版號一致、CLI `doctor` 與冷啟動零重型載入＋RSS 驗證測試，並將 Stage 118 的 `admin.js?v=12` 斷言升級為 `>= 12`。
- **驗證結果**：
  - `litebox --version` → `輕匣 LiteBox 3.5.0`
  - `litebox check` → 主行程 RSS **43.9 MB**，OCR 隔離正常
  - `litebox doctor` → **9 項正常 / 0 項建議 / 0 項異常**（RSS **44.8 MB**，0 重型模組預載）
  - `.venv/bin/pytest -q tests/` → **398 / 398 全部通過（53.69s）**。

## Stage 141 — Linux GitHub Actions CI 跨平台測試防爆與 GHCR Docker Compose 安全強化對齊
- **備份分支**：`backup/stage-141-ci-portability-and-ghcr-hardening`
- **目標**：修復 17 支舊版／新版 JSC 測試在 Linux CI（`ubuntu-latest`）缺少 macOS `JavaScriptCore` 時直接拋出 `AssertionError`／`FileNotFoundError` 導致 CI 與 GHCR 發佈中斷的重大隱患，並將 `docker-compose.ghcr.yml` 安全隔離設定與 `docker-compose.yml` 全面對齊。
- **核心改動**：
  1. **17 支 JSC 測試跨平台保護（`tests/test_stage28..42`, `test_stage61..72`, `test_stage134`, `test_stage137`）**：於 macOS 維持完整執行、於無 `jsc` 之 Linux CI 自動 `pytest.skip`，同時於 `tests/test_stage141_ci_portability_and_ghcr_hardening.py` 新增永久守護規則杜絕日後再次寫入未防護的 macOS 路徑斷言。
  2. **GHCR 部署檔 1C1G 安全對齊（`docker-compose.ghcr.yml`, `Dockerfile`）**：補齊 `init: true`（防殭屍子行程）、`${BIND_HOST:-0.0.0.0}` 監聽位址隔離、`pids_limit: 128`、`cap_drop: [ALL]`、`security_opt: [no-new-privileges:true]` 與低負擔 `HEAD /api/health` 健康檢查，並更新 `Dockerfile` 待機記憶體說明為 `~45 MB`。
- **驗證結果**：44/44 測試通過（3.84s）。

## Stage 142 — `RuntimeConfig` 數值／模型名驗證強化與全體 Shell 維運腳本安全檢查
- **備份分支**：`backup/stage-142-runtime-config-and-shell-scripts`
- **目標**：杜絕動態設定整數夾緊遇 `±Inf`/`NaN` 拋出 `OverflowError`、提前於儲存階段攔截惡意模型路徑／查詢注入，並強化 macOS 打包與停止腳本避免 PID 複用誤殺其他程序。
- **核心改動**：
  1. **動態設定邊界強化（`app/runtime_config.py`）**：
     - `_clamp_int()` 加入 `math.isfinite()` 與 `OverflowError` 捕捉，對 `±Inf`/`NaN`/`bool` 安全回退預設值；
     - `RuntimeConfigManager.update()` 對 `llm_model` 拒絕 `?`/`#`/`..` 與空白字元，同時保留 OpenRouter 等合法單斜線模型 ID（如 `openai/gpt-4.1-mini`）。
  2. **Shell 腳本安全與版號同步（`scripts/build_mac_app.sh`, `scripts/stop_litebox.sh`）**：
     - `build_mac_app.sh` 同步 macOS App `Info.plist` 版本為 `3.5.0`，修正 `.env` 讀取 `PORT` 時剝除行尾註解與引號並驗證純數字；
     - `stop_litebox.sh` 執行 `kill` 前檢查 PID 格式與 `ps -o command=` 是否屬於 `litebox|uvicorn`，徹底消除陳舊 PID 檔誤殺無關系統程序的風險。
  3. **自動化驗證（`tests/test_stage142_runtime_config_and_shell_scripts.py`）**：實測 `_clamp_int`、`llm_model` 過濾，並以 `bash -n` 檢查全倉庫 3 支 Shell 腳本語法。
- **驗證結果**：18/18 測試通過（1.17s）。

## Stage 143 — SQLite 審計單交易減半 WAL 寫入、熱備份暫存回收與 OCR 子行程頁碼去重／畸形框防護
- **備份分支**：`backup/stage-143-db-atomic-and-ocr-worker-hardening`
- **目標**：進一步降低 SQLite 在 1C1G 低階磁碟的 WAL 寫入頻次、防範熱備份替換失敗遺留 `.tmp` 檔，並避免離線 OCR 子行程重複辨識相同頁碼或因單一畸形座標框中斷整份文件。
- **核心改動**：
  1. **SQLite 審計與備份原子強化（`app/db.py`）**：`log_audit()` 將 `INSERT` 與滾動上限 `DELETE` 合併於單一 `BEGIN IMMEDIATE` / `COMMIT` 交易（失敗安全 `ROLLBACK`）；`backup_to_path()` 於 `os.replace()` 失敗時自動清除 `.tmp.*` 殘檔。
  2. **離線 OCR 子行程防呆強化（`app/converters/ocr_worker.py`）**：對 `pages_csv` 執行保序去重（`dict.fromkeys`）避免重複消耗 340 MB ONNX 算力；針對 `pts.ndim != 2` 或空座標框安全略過防單框崩潰；結果 JSON 改採暫存檔＋`os.replace()` 原子寫入。
  3. **自動化驗證（`tests/test_stage143_db_atomic_and_ocr_worker_hardening.py`）**：實測 65 筆滾動審計上限、備份目標衝突回收暫存與 OCR 重複頁碼／畸形框處理。
- **驗證結果**：12/12 測試通過（2.02s）。

## Stage 144 — OMML 數學公式防深層 `\sum` 遞迴崩潰、XML 1.0 全屬性淨化與瀏覽器 ZIP 目錄筆數防卡頓上限
- **備份分支**：`backup/stage-144-omml-recursion-and-zip-entry-cap`
- **目標**：封堵 LaTeX 連續大算子（`\sum` × 1500）繞過 `_MAX_MATH_DEPTH` 觸發 `RecursionError` 的解析器漏洞、補齊 OMML 數學 XML 1.0 淨化，並為瀏覽器免上傳 ZIP 檢視器加上萬筆目錄項目防卡頓上限。
- **核心改動**：
  1. **OMML 數學解析器遞迴與 XML 1.0 防護（`app/converters/omml_math.py`）**：
     - `_OMML_CTRL_RE` 升級為 `[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]`，並同時淨化 `\left`/`\right` 伸縮括號屬性 `begChr`/`endChr`；
     - `_parse_summand_term()` 納入 `_depth >= _MAX_MATH_DEPTH` 遞迴深度計數與 `prev_pos` 防原地卡死保護，徹底免疫惡意連續 `\sum`/`\prod`/`\int` 炸彈。
  2. **瀏覽器免上傳 ZIP 萬筆目錄防凍結上限（`static/zip-reader.js?v=3`, `static/local-engines.js?v=35`, `static/toolbox.js?v=61`, `static/app.js?v=89`, `static/index.html`, `static/sw.js` → `litebox-shell-v95`）**：`inspectZipArchive()` 新增 `MAX_INSPECT_ENTRIES = 10000` 上限與 `truncated`/`totalEntriesDeclared` 標記，避免萬筆空項目惡意 ZIP 卡死瀏覽器頁籤。
  3. **自動化驗證（`tests/test_stage144_omml_recursion_and_zip_entry_cap.py`）**：實測 `\sum` × 1500、非法 XML 1.0 字元與 `\left\x00`/`\right\uffff`，並以 JSC 搭配 Python `zipfile` 驗證目錄上限截斷。
- **驗證結果**：26/26 測試通過（2.97s）。

## Stage 145 — 純 JS 離線 QR SVG 水平連程合併精簡 50%、`NaN` 防呆與 CSS／HTML／CSP 設計系統永久守護
- **備份分支**：`backup/stage-145-qr-runlength-svg-and-design-tokens`
- **目標**：最佳化離線 QR Code SVG 匯出結構（消除相鄰模組子像素白縫並大幅縮減檔案大小）、補強 `quietZone`/`pixelSize` 數值與色彩防呆，並將 CSS 變數零懸空、HTML 唯一 ID 與零行內腳本（CSP `script-src 'self'`）納入永久自動化防線。
- **核心改動**：
  1. **QR Code 水平連程合併與參數防呆（`static/qr.js?v=3`, `static/toolbox.js?v=62`, `static/app.js?v=90`, `static/index.html`, `static/sw.js` → `litebox-shell-v96`）**：
     - `renderQrToSvg()` 將每列連續深色模組壓併為單一 `<rect width="runLen" height="1"/>`，節點數與 SVG 體積大幅縮減且逐像素與原矩陣 100% 等價；
     - `renderQrToSvg()` 與 `renderQrToCanvas()` 同步補上 `Number.isFinite` 靜默邊距／畫布尺寸防呆與 `safeSvgColor()` 色彩白名單。
  2. **設計系統與 CSP 永久守護（`tests/test_stage145_qr_runlength_svg_and_design_tokens.py`）**：JSC 逐像素驗證連程合併 SVG 與 `NaN`/負數邊界，並永久驗證全部 24 項 CSS 自訂變數零懸空、326 個 HTML ID 零重複及兩頁 HTML 零行內 `<script>`。
- **驗證結果**：23/23 測試通過（0.66s）。

## Stage 146 — 最終 `v3.5.0` 簽核、設定金鑰原子清理與全倉庫 414 項測試全綠驗收
- **備份分支**：`backup/stage-146-final-v3.5.0-signoff`（同步更新 `backup/stage-final-v3.5.0`）
- **目標**：完成 `.secret_key` 寫入替換失敗暫存回收與 `.env`／`ADMIN_PATH` 邊界防禦、驗證全套文件相對連結零斷鏈，並完成全倉庫 414 項自動化回歸測試驗收。
- **核心改動**：
  1. **設定與金鑰原子清理（`app/config.py`）**：將 `os.replace(tmp_key, key_file)` 納入 `try/except` 保護，避免替換失敗時遺留 `.secret_key.tmp.*` 暫存檔。
  2. **最終簽核測試（`tests/test_stage146_final_v350_signoff.py`）**：驗證 `_normalize_admin_path` 攔截保留與畸形路徑、`_load_dotenv` 保留含 `#` 密碼同時剝除行尾註解，並確認中英文 README 與專案 Skill 文件零斷鏈。
- **驗證結果**：`.venv/bin/pytest -q tests/` **414 / 414 全部通過（55.69s）**。

## Stage 147 — 管理後台脫敏診斷遙測升級（重型模組追蹤＋100 項工具統計＋無 TOCTOU 檔案大小檢核）
- **備份分支**：`backup/stage-147-admin-diagnostics-telemetry`（同步推進 `backup/stage-final-v3.5.0`）
- **目標**：讓站長從 `/api/admin/diagnostics` 脫敏 JSON 即可一眼確認 1C1G 主行程目前是否零載入重型引擎與 100 項工具統計，並消除 `-wal` 檢查期間的 `exists()`/`stat()` TOCTOU 競態。
- **核心改動**：
  1. **診斷端點與 CLI 強化（`app/main.py`, `app/cli.py`）**：
     - `/api/admin/diagnostics` 新增 `heavy_modules_loaded` 即時偵測清單與 `tools_summary`（40 項 PDF 瑞士刀＋60 項瀏覽器零算力百寶箱＝100 項），並以 `_safe_stat_size()` 取代非原子 `exists()`→`stat()` 呼叫；
     - `litebox check` 同步套用 `try/except OSError` 安全讀取主庫與 WAL 檔案大小。
  2. **獨立冷啟動診斷驗證（`tests/test_stage147_admin_diagnostics_telemetry.py`）**：驗證管理員登入取得診斷 JSON 時 `heavy_modules_loaded == []`、絕不外洩 API Key 或密碼、且回報 `app_version == "3.5.0"` 與 100 項工具摘要。
- **驗證結果**：`.venv/bin/pytest -q tests/` **415 / 415 全部通過（55.03s）**。

## Stage 148 — CLI JSON 監控契約驗收與 8 小時自主迭代最終收尾（`v3.5.0`）
- **備份分支**：`backup/stage-148-cli-json-final-signoff`（同步更新 `backup/stage-final-v3.5.0`）
- **目標**：驗證 `litebox check --json`、`litebox doctor --json` 與 `litebox stats --json` 三大監控自動化輸出契約，並完成全倉庫 416 項測試最終綠燈收尾（抵達 10:00 HKT 時限）。
- **核心改動**：
  1. **CLI JSON 契約測試（`tests/test_stage148_cli_json_outputs_and_final_audit.py`）**：驗證三大 `--json` 指令皆回傳合法 JSON、`version == "3.5.0"`、`healthy/ok == True`、`fail_count == 0` 與 `ocr_isolated == True`。
- **驗證結果**：`.venv/bin/pytest -q tests/` **416 / 416 全部通過（57.09s）**。


## Stage 149 — 修復本地零上傳（含音／影片轉 `.WAV`）即時進度條與開始轉換卡片短暫消失問題
- **備份分支**：`backup/stage-149-local-job-progress-and-no-vanish`（同步更新 `backup/stage-final-v3.5.0`）
- **目標**：解決使用者點擊「開始處理」將音訊／影片於本地轉成 `.WAV`（及其他零上傳本地任務）時，因未即時建立任務卡片與缺乏分階段進度回報而造成卡片短暫消失、看不到進度條與回退上傳進度的問題，並根治背景輪詢 `GET /api/jobs` 舊快照覆寫剛提交任務的競態。
- **核心改動**：
  1. **點擊瞬間 100% 保留即時卡片＋本地解碼失敗原地切換伺服器上傳（`static/app.js?v=91`, `static/styles.css?v=19`）**：
     - `#start-btn` 無論 `localCandidate` 為真或偽，皆在清空待處理區當下立刻建立 `state.uploadingJobs` 即時卡片（`local_queued` → `local_processing` 或 `upload_queued` → `uploading`），若篩選器停在「已完成」或「失敗」自動切回「全部」並在需要時平滑捲動至工作匣；
     - 新增 `updateLocalJobProgress()` 即時更新 `[data-local-bar]` / `[data-local-text]`，並替 `.progress-determinate.is-local` / `.is-upload` 補上流動漸層光影；
     - 本地解碼失敗改交伺服器時，保留同一張卡片原地切換為 XHR 上傳進度並顯示清楚提示；
     - 為 `refreshServerJobs()` 補上序號與異動紀元（`serverJobsFetchSeq` / `serverJobsAppliedSeq` / `serverJobsMutEpoch` / `recentServerJobIds`），徹底杜絕過期輪詢把剛提交的新任務覆寫掉。
  2. **全本地引擎分階段即時進度回報與記憶體減半（`static/local-engines.js?v=36`, `static/toolbox.js?v=63`）**：
     - `processAudioToWavLocally()` 依序回報 `8%`（讀取本機檔）→ `25%`（Web Audio 解碼音軌）→ `55%`（分析片段與參數）→ `72%`（本地混音與重取樣）→ `88%`（封裝 16-bit WAV）→ `98%`（即將完成），並於各階段透過 `_yieldUiTick()`（16ms）讓瀏覽器穩定繪製畫面、同時移除多餘 `arrayBuf.slice(0)` 節省一半大檔峰值記憶體；
     - 同步串接本地圖片、純文字／Office、影片 3×3 分鏡、短片 GIF 與 WebM 壓縮進度回報。
  3. **快取同步與回歸測試（`static/index.html`, `static/admin.html`, `static/sw.js` → `litebox-shell-v97`, `tests/test_stage149_local_job_progress_and_no_vanish.py`）**：驗證無條件即時建卡、本地 WAV 多階段回報、防過期輪詢競態與 JSC 實機行為。
- **驗證結果**：43/43 相關回歸與前端永久守衛測試通過（2.64s）。

## Stage 150 — Linux CI 全綠修復（`/proc/self/status` 真實冷啟動 RSS）＋ 1C1G VPS 一鍵安全更新腳本與雙語文件
- **備份分支**：`backup/stage-150-vps-update-and-linux-ci-green`（同步更新 `backup/stage-final-v3.5.0`）
- **目標**：修復 GitHub Actions Linux CI 兩項失敗以順利建置並推送 `v3.5.0` GHCR 映像，並提供可直接複製貼上的 VPS／本機一鍵安全更新腳本與單行指令。
- **核心改動**：
  1. **Linux CI 兩項修復（`tests/test_stage111_client_ooxml_compressor.py`, `tests/test_stage140_release_v350_parity.py`）**：
     - 放寬 `test_stage111` 呼叫簽名比對，相容 Stage 149 新增的進度回呼參數 `report`；
     - 修正 `test_stage140` 在 Linux 呼叫 `resource.getrusage().ru_maxrss` 受核心 `fork()+exec()` 繼承父行程 `pytest` 峰值 RSS（~357 MB）誤判的問題，於 Linux 優先讀取 `/proc/self/status` `VmHWM`/`VmRSS` 量測獨立子行程真實冷啟動記憶體。
  2. **一鍵安全更新腳本（`deploy/vps-update.sh`）**：
     - 支援 `--mode auto|ghcr|build|local` 自動偵測部署方式、更新前自動執行 SQLite 熱備份（`litebox db-backup`，完整保留會員帳號與設定）、純快轉 `git pull --ff-only`、拉取最新 GHCR 映像或重建容器、輪詢等待 `/api/health` 200 OK、執行 `litebox doctor` 健檢，並自動 `docker image prune -f` 回收舊映像省 1C1G 硬碟空間。
  3. **中英文 README 更新與回歸測試（`README.zh-TW.md`, `README.md`, `tests/test_stage150_vps_update_script_and_docs.py`）**：
     - 新增完整「一鍵更新指令」專節（含通用自動腳本與 4 種部署模式對應單行更新指令，純 `docker run` 更新省略 `ADMIN_PASSWORD` 避免誤覆蓋 `litebox_db` 既有管理員密碼），順手修正兩處舊文件筆誤（`APP_PASSWORD` → `ADMIN_PASSWORD`、`claude-opus-4-8` → `claude-opus-4-6`）。
- **驗證結果**：相關測試與全套回歸測試全部通過，並推送 GitHub 驗證 CI 與 GHCR 映像建置全綠。
