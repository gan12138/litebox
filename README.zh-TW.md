# 輕匣 LiteBox

[English](./README.md) | 繁體中文

**專為 1 vCPU / 1 GB RAM（1C1G）低階 VPS 與個人日常打造的全能輕量檔案轉檔、壓縮與零算力瀏覽器工具箱（v3.5）。**  
一站式處理 **文件與文字**（`PDF`、`DOC/X`、`PPT/X`、`TXT`、`CSV`、`HTML`）、**照片**（Apple `HEIC`/`HEIF`、`AVIF`、`WebP`、`JPG`、`PNG`、`BMP`、`ICO`、`SVG`、轉 `PDF`/`DOCX`）、**語音**（Apple `CAF`、`M4A`、`MP3`、`WAV`、`Opus`、`FLAC`）與 **影片**（`MP4`、`MOV`、`MKV`、`WebM`、`AVI`、`TS`、`3GP`，支援近零 CPU 無損換殼、壓縮、剪輯、倍速、動態 `GIF`/`WebP`、3×3 分鏡海報與抽音軌）——內建 **100 項專業工具（40 項低耗能 PDF 瑞士刀＋60 項 100% 瀏覽器零算力百寶箱）**、三層帳號管理後台（含 1C1G 系統資源即時健康度、500 筆安全審計日誌與 SQLite 熱備份）及選配外部 Vision LLM 高還原轉 Word 模式。

> 本專案為個人自用工具（未附加開源授權條款）。

---

## 快速開始（一鍵部署指令）

### 方式一：1C1G VPS 單行 Docker 啟動（直接拉取 GHCR 預建映像，免編譯最快！）
```bash
docker run -d --name litebox --restart unless-stopped \
  -p 8000:8000 \
  -v litebox_db:/app/data/db \
  -e ADMIN_ENABLED=true \
  -e ADMIN_USERNAME="admin" \
  -e ADMIN_PASSWORD="請改成你的管理員密碼" \
  --memory=850m --memory-swap=1700m --cpus=0.9 \
  --log-opt max-size=5m --log-opt max-file=2 \
  ghcr.io/gan12138/litebox:latest
```
> **私有倉庫提醒**：若倉庫為 Private，先在 VPS 登入一次 GHCR（需具備 `read:packages` 權限的 Token）：
> ```bash
> echo "<你的GITHUB_PAT>" | docker login ghcr.io -u gan12138 --password-stdin
> ```
> 啟動後開啟瀏覽器前往 `http://<你的VPS_IP>:8000` 即可使用。

### 方式二：1C1G VPS 一鍵引導腳本（自動配 1.5 GB Swap ＋ `.env` 密碼 ＋ 建置啟動）
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && chmod +x deploy/vps-setup.sh && sudo ./deploy/vps-setup.sh
```

### 方式三：1C1G VPS 使用 Docker Compose 拉取預建 GHCR 映像
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && cp .env.example .env
# 編輯 .env，填入 ADMIN_PASSWORD 與 LITEBOX_IMAGE=ghcr.io/gan12138/litebox:latest
docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d
```

### 方式四：macOS / Linux 本機一鍵執行（使用 `uv`）
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && uv sync && uv run litebox
```
* 啟動後自動開啟 `http://127.0.0.1:8000`。
* 執行 `uv run litebox check`、`uv run litebox doctor`（9 項自動化 1C1G 體檢）與 `uv run litebox stats` 可快速巡檢環境與資源。
* 內建資料庫維運命令：`uv run litebox db-backup` 與 `uv run litebox db-restore`（完整支援唯讀掛載備份目錄）。
* **macOS 雙擊桌面應用**：執行 `./scripts/build_mac_app.sh` 即可產生 `dist/輕匣 LiteBox.app`（可拖進 `/Applications` 雙擊即用；關閉背景服務執行 `./scripts/stop_litebox.sh`）。

---

## 一鍵更新指令（完整保留會員帳號、後台設定與資料庫）

> 所有更新方式皆不會動到持久化磁碟區 `litebox_db`（SQLite 資料庫與加密金鑰）與 `.env`。更新完成後請於瀏覽器按 `Ctrl+Shift+R`（macOS 按 `⌘+Shift+R`）強制重新整理載入最新前端快取。

### 通用自動腳本（推薦：自動備份資料庫 ＋ 偵測模式 ＋ 健檢 ＋ 清舊映像）
```bash
cd ~/litebox && git pull --ff-only && chmod +x deploy/vps-update.sh && ./deploy/vps-update.sh
```

### 各部署方式對應單行更新指令
* **方式一（純 `docker run` 拉取 GHCR，免 Git 倉庫，直接延用既有 `litebox_db` 帳號密碼無須重填密碼）**：
  ```bash
  docker pull ghcr.io/gan12138/litebox:latest && docker rm -f litebox && docker run -d --name litebox --init --restart unless-stopped -p 8000:8000 -v litebox_db:/app/data/db -e ADMIN_ENABLED=true --memory=850m --memory-swap=1700m --cpus=0.9 --pids-limit=128 --cap-drop=ALL --security-opt=no-new-privileges:true --log-opt max-size=5m --log-opt max-file=2 ghcr.io/gan12138/litebox:latest && docker image prune -f && docker exec litebox litebox doctor
  ```
* **方式二（`vps-setup.sh` / 本機 `docker-compose.yml` 建置）**：
  ```bash
  cd ~/litebox && git pull --ff-only && docker compose up -d --build --remove-orphans && docker image prune -f && docker exec litebox litebox doctor
  ```
* **方式三（`docker-compose.ghcr.yml` 拉取 GHCR 預建映像，1C1G 最快免編譯）**：
  ```bash
  cd ~/litebox && git pull --ff-only && docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d --remove-orphans && docker image prune -f && docker exec litebox litebox doctor
  ```
* **方式四（macOS / Linux 本機 `uv`）**：
  ```bash
  cd ~/litebox && git pull --ff-only && uv sync && uv run litebox doctor
  ```

---

## 支援格式與實際能力

| 類別 | 支援格式 | 核心功能 |
| --- | --- | --- |
| **文件與文字互轉** | `PDF`、`DOC/X`、`PPT/X`、`TXT`、`CSV`、`HTML` | 全面互轉與毫秒級純文字 `.TXT` 擷取；**DOCX/PPTX 轉 TXT、≤ 35 MB OOXML 媒體壓縮與 Office 圖片抽取預設於瀏覽器零上傳完成**；PDF 深度瘦身；防 ZIP 炸彈與 XML 1.0 嚴格合規；CSV 轉 Word 原生表格；HTML 安全濾除腳本；PDF 轉 PPTX 附備忘稿 |
| **PDF 瑞士刀（40 項）** | `PDF`、Office 與多張圖片 | **40 項極低耗能 PyMuPDF 工具（單次 < 1 秒）**：合併／拆頁／批次分檔、旋轉／反序／插入空白頁／對開頁裁切／加裝訂邊、中文斜向浮水印／貝茨編號／頁首頁尾／頁碼、電子簽名蓋章、關鍵字／個資塗黑、表格抽 CSV、護眼深色夜間模式、縮圖總覽／小冊子／多合一排版、自動書籤、AES-256 加解密、清／編中繼資料、無損修復、差異比對與 **瀏覽器零上傳 PDF 結構快檢** |
| **PDF 轉 Word** | `PDF` → `DOCX` / `DOC` | 4 種按需模式：**智慧高精度（本地免費）**（PyMuPDF＋自動逐頁離線 `PP-OCRv6`＋LaTeX `CMEX` 符號還原）、**AI 視覺高還原（外部 LLM）**（框線、巢狀格、Word 原生 OMML 方程式）、**版面還原（`pdf2docx`）**、**強制本地 OCR** |
| **照片轉換與壓縮** | `HEIC`、`HEIF`、`JPG`、`PNG`、`WebP`、`AVIF`、`GIF`、`BMP`、`TIFF`、`ICO`、`SVG` → 圖片／`.PDF`／`.DOCX` | EXIF 旋轉校正與清除、旋轉、**自動去白邊**、**文件掃描高對比增強**、全域 `Ctrl/Cmd+V` 貼上截圖；**JPG/PNG/WebP/AVIF/BMP/ICO/SVG 安全淨化／轉 PDF 預設於瀏覽器本地完成（零上傳、零 VPS 算力）**；照片轉 Word 支援三模式（AI 視覺／離線 OCR／本地純嵌圖） |
| **語音轉換與壓縮** | `M4A`、`CAF`、`AAC`、`AIFF`、`MP3`、`WAV`、`OGG`、`Opus`、`FLAC`、`AMR`、`WMA` | 完整支援 Apple `CAF`/`M4A` 與 `64k`/`32k` 單聲道語音壓縮（瘦身 80%+）；**音訊剪輯、淡入淡出、倍速、人聲降噪與轉 WAV 自動於瀏覽器 Web Audio 本地處理** |
| **影片轉換與壓縮** | `MP4`、`MOV`、`MKV`、`WebM`、`AVI`、`M4V`、`FLV`、`WMV`、`TS`、`3GP` → `MP4`/`WebM`/`MOV`/`MKV`/`GIF`/`WebP`/`JPG`/音軌 | **極速無損換殼（`-c copy` 近零 CPU）**、1C1G 單執行緒 H.264/VP8 壓縮（`1080p`–`360p`、控量 `≤8/10/15/25/50 MB`）、剪輯／旋轉／9:16 社群裁切／倍速與執行中強制中止；**長片剪輯／倍速 ≤ 60 秒 WebM、≤ 12 秒動態 GIF、3×3 分鏡海報與 ≤ 80 MB 抽 WAV 音軌可直接於瀏覽器零上傳完成** |
| **本地零算力百寶箱（60 項）** | 100% 瀏覽器離線執行（0% VPS CPU） | 延遲載入離線 PWA 套件（支援 `⌘/Ctrl+K` 秒搜與 `/?tab=toolbox&tool=...` 離線 0ms 秒開）：**AES-256-GCM 檔案保險箱（`.lbxenc`）**、**ZIP 免上傳瀏覽器**（拖曳 `.zip`/`.lbxenc` 自動載入）、多圖合 PDF／長圖拼接／長截圖切片、證件防盜浮水印、Web Audio 波形剪輯／人聲降噪、影片封面與 GIF 合成、SHA-256／JPEG EXIF GPS 隱私清除、離線 QR Code、TOTP 驗證器、發票與報價單 HTML 產生器、Markdown 安全預覽、文字差異比對、CSV/JSON/Regex/Base64/色彩／單位等共 60 項工具 |

---

## 1C1G 低階 VPS 省資源實測設計

* **待機記憶體實測僅 ~44.5 MB**：嚴格單一 Uvicorn Worker，全重型套件（`PIL`/`pillow_heif`/`pymupdf`/`pdf2docx`/`rapidocr`/`onnxruntime`/`docx`/`pptx`）全面零預載（Zero-Import 能力偵測＋60 秒 TTL 快取），`/api/info`、`/api/pdf-tools` 預檢與 `litebox doctor` 均維持 **0 個重型模組常駐**。
* **待處理零算力即時分流**：送出前即在介面顯示「本地零算力 vs 伺服器佇列」即時拆分，將照片、SVG、短片 WebM/GIF/分鏡、Web Audio、DOCX/PPTX 文字與媒體壓縮、PDF 快檢全數留在用戶瀏覽器，大幅降低 VPS 負擔。
* **嚴格單工排隊（Concurrency = 1）**：批次多檔排隊逐一處理；FFmpeg 鎖定 `-threads 1`；LibreOffice（僅裝無介面 `writer-nogui` + `impress-nogui` 與精簡中文字型）按需喚起、轉完立即退出；離線 `PP-OCRv6` 以孤立子行程運行（峰值 ~341 MB、結束 100% 歸零）。
* **四重防爆硬碟機制**：
  1. 轉檔完成**立即刪除原始上傳檔**（現省 50% 暫存空間）。
  2. 預設開啟**下載後閱後即焚**，頂部亦有一鍵**清空暫存**按鈕。
  3. 背景排程每 `60 秒` 巡檢刪除逾期檔（預設 TTL `20 分鐘`），服務啟動時自動清空殘留暫存。
  4. 上傳前檢查空間安全水位：硬碟剩餘 `< 500 MB`、暫存區 `> 512 MB` 或單檔 `> 100 MB` 即自動攔截。
* **日誌輪替保護**：`docker-compose.yml` 限制容器日誌最多 `5 MB × 2` 份，避免跑久塞爆小硬碟。

---

## 註冊登入分級與擁有者專屬管理控制台

* **三層身分管理（內建 SQLite WAL，限制快取 ~2 MB，零額外資料庫容器）**：
  * **未登入訪客（Guest）**：可設定較低的單檔上限（預設 `10 MB`）、每日後端次數上限（預設 `3 次/天`）與開放分類（預設照片＋文件基礎轉換），離線 OCR 與預設大模型預設關閉；常見圖片瀏覽器本地處理仍不耗 VPS 算力。
  * **註冊會員（User）**：享有更高單檔上限（預設 `100 MB`）、更高日配額、全部分類與離線 OCR，並可在無需看到 API Key 的情況下使用伺服器**預設 Vision LLM**（含每人每日與全站每日頁數熔斷保護）。支援開放註冊、邀請碼註冊或關閉註冊（並預留選填／必填 Email 欄位供未來郵件驗證）。
  * **擁有者專屬管理後台（`/admin` 或自訂 `ADMIN_PATH`）**：完全由 VPS `.env` 的 `ADMIN_ENABLED=true` 與 `ADMIN_USERNAME`/`ADMIN_PASSWORD` 控制（關閉時直接回傳 `404`，非管理員回傳 `403`）。可免重啟即時調整所有訪客／會員限額、預設大模型設定（API Key 加密落盤）、會員個別覆寫與停權、邀請碼產生與 1C1G 系統保護參數。
* **多使用者嚴格檔案隔離與共用排隊進程**：每筆任務皆綁定擁有者（會員 ID 或訪客簽章 Cookie），每人僅能檢視、下載與刪除自己的任務；全站共用單一後端排隊進程，管理端可即時切換「**會員優先排隊**（管理員 > 會員 > 訪客）」或「**先到先處理 FIFO**」，支援單人同時排隊上限防佔隊、主工作台匿名即時排隊預估等待時間，以及排隊取消自動退還配額。

---

## 選配：外部 Vision LLM 高級還原與 OCR（零 VPS 算力）

遇到複雜外框表單、巢狀字元格（如 `C|C|I|T|4|0|2|1`）、灰底合併儲存格、高階數學公式（直接生成微軟 Word 原生可編輯 `<m:oMath>` 方程式）或模糊掃描件時：

1. 點擊網頁右上角 **`AI 引擎`**（或直接寫在 VPS 的 `.env`，瀏覽器免填金鑰）。
2. 支援三大協議：**OpenAI 相容介面**（OpenAI / OpenRouter / Qwen-VL / NewAPI 中轉站 / Ollama）、**Google Gemini 原生 API**、**Anthropic Claude 原生 API**。
3. 填入 Base URL、視覺模型名稱與 API Key 後點 **測試連線** 確認即可。
4. 僅在你手動選擇 **「AI 視覺高還原」** 模式時才呼叫；前端帶入的金鑰絕不寫入 VPS 硬碟，任務完成當下即自記憶體抹除。

---

## HTTPS 反向代理範例（Caddy — 讓手機與電腦可安裝成 PWA）

```caddyfile
convert.yourdomain.com {
    reverse_proxy 127.0.0.1:8000
}
```
> 若前方改用 **Nginx**，請在 `server {}` 區塊內加上 `client_max_body_size 110m;` 與 `proxy_set_header Host $http_host;`，以配合 100 MB 單檔上傳與非標準埠 CSRF Origin 檢驗。

---

## 環境變數一覽（`.env`）

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `ADMIN_ENABLED` | `false`（有設 `ADMIN_PASSWORD` 時自動 `true`） | 擁有者專屬管理後台總開關（設 `false` 徹底關閉並回傳 `404`） |
| `ADMIN_USERNAME` | `admin` | 擁有者管理員帳號 |
| `ADMIN_PASSWORD` | 空 | 初始管理員密碼（至少 6 碼） |
| `ADMIN_PATH` | `/admin` | 選配自訂管理後台網址路徑（如 `/console-9527`） |
| `APP_SECRET_KEY` | 自動持久化 | Cookie 簽章與加密資料庫 API Key 用之主密鑰 |
| `DB_PATH` | `./data/db/litebox.db` | SQLite 資料庫路徑（Docker 請掛載 `litebox_db:/app/data/db`） |
| `BIND_HOST` | `127.0.0.1`（Docker 內預設 `0.0.0.0`） | 服務監聽位址（可改為內網介面強化安全） |
| `PORT` | `8000` | 監聽埠號 |
| `MAX_FILE_SIZE_MB` | `100` | 註冊會員預設單檔上限（MB，可在管理後台即時調整） |
| `MAX_TEMP_DIR_MB` | `512` | 暫存資料夾總容量上限（MB，可在管理後台即時調整） |
| `MIN_FREE_DISK_MB` | `500` | 硬碟最低安全保留空間（MB，可在管理後台即時調整） |
| `FILE_TTL_MINUTES` | `20` | 未下載檔案自動銷毀時限（分鐘，可在管理後台即時調整） |
| `CLEANUP_INTERVAL_SECONDS` | `60` | 背景巡檢清理間隔（秒） |
| `JOB_TIMEOUT_SECONDS` | `600` | 單筆任務逾時中止秒數（可在管理後台即時調整，最高 1800 秒） |
| `MAX_QUEUE_SIZE` | `12` | 最大排隊任務上限（可在管理後台即時調整） |
| `LLM_PROVIDER` | `openai` | 選配預設 LLM 協議：`openai`、`gemini` 或 `anthropic` |
| `LLM_BASE_URL` | 依協議預設 | 選配自訂中轉站／Ollama 位址 |
| `LLM_API_KEY` | 空（未啟用） | 選配伺服器端金鑰（亦可於管理後台加密配置，絕不外洩至前端） |
| `LLM_MODEL` | 空 | 選配視覺模型 ID（如 `gpt-4.1-mini`、`gemini-2.5-flash`、`claude-opus-4-6`） |
| `LLM_MAX_PAGES` | `15` | AI 視覺模式單檔頁數上限（防誤刷 Token 帳單） |
| `LITEBOX_IMAGE` | — | 使用 `docker-compose.ghcr.yml` 時的映像位址（`ghcr.io/gan12138/litebox:latest`） |
