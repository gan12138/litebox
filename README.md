# 輕匣 LiteBox — 專為 1C1G 低階 VPS 與個人日常打造的轉檔與壓縮工具箱

> 本專案為個人自用工具（未附加開源授權條款，建議存放於私有 GitHub 倉庫）。

**輕匣（LiteBox）** 是一套專為個人日常使用與 **1 vCPU / 1 GB RAM 低階 VPS** 設計的輕量自架網頁與桌面啟動應用（支援 PWA 安裝至桌面與手機），整合三大高頻檔案處理能力：

| 類別 | 支援格式 | 壓縮與特色 |
| --- | --- | --- |
| **文件** | `PDF`、`DOC`、`DOCX`、`PPT`、`PPTX` 全面互轉 | PDF 轉 Word 支援**智慧高精度（本地免費：PyMuPDF＋PP-OCRv6）**、**AI 視覺高還原（選配外部 LLM：精準還原框線、合併儲存格、巢狀格線、灰底表頭、原生 Word OMML 數學方程式與複雜 OCR）**、版面還原與強制 OCR 四種按需模式；PDF／DOCX／PPTX 深度壓縮 |
| **照片** | Apple `HEIC / HEIF`、`JPG`、`PNG`、`WebP`、`AVIF`、`GIF`、`BMP`、`TIFF`、`ICO`（並支援直接 OCR 轉 `.DOCX`） | 自動校正 iPhone 直拍 EXIF 旋轉、清除 EXIF 隱私資訊、自訂長邊縮放；常見照片支援瀏覽器本地零上傳處理；亦可直接將照片透過本地 OCR 或外部 Vision LLM 轉為可編輯 Word |
| **語音** | Apple `M4A`、`CAF`、`AAC`、`AIFF`、`MP3`、`WAV`、`OGG`、`Opus`、`FLAC`、`AMR`、`WMA`、`WebM` | 內建 64k / 32k 單聲道「語音極致壓縮」，錄音備忘錄可輕鬆瘦身 80% 以上 |

---

## 為何能在 1C1G VPS 穩穩跑？

1. **前端本地分流（Hybrid Offload）**：常見照片轉換與壓縮直接在瀏覽器 Canvas 完成，零上傳、零 VPS CPU 與硬碟開銷。
2. **嚴格單工排隊佇列（Concurrency = 1）**：批次多檔上傳時一次只處理 1 個檔案，FFmpeg 強制單執行緒（`-threads 1`），離線 PP-OCRv6 採孤立子行程（峰值 ~341 MB、結束 100% 退還記憶體），LibreOffice 採按需喚起，待機僅約 **55 MB**。
3. **四道防爆硬碟防線**：
   - 轉檔完成**立即刪除原始上傳檔**（現省 50% 暫存空間）。
   - 預設開啟**下載後閱後即焚**，並提供頂部一鍵**清空暫存**。
   - 背景排程每 60 秒巡檢清除超過 `FILE_TTL_MINUTES`（預設 20 分鐘）的檔案；服務啟動自動清空殘留檔；上傳前檢查硬碟剩餘水位與暫存區上限。
   - 容器日誌限制 `max-size: 5m`（最多 2 份），杜絕日誌塞爆硬碟。
4. **單人存取密碼鎖**：設定 `APP_PASSWORD` 後，未授權訪客無法使用（支援 30 天 HttpOnly Cookie 記住登入與防暴力破解限流）。

---

## 本機使用方式（CLI 指令與 macOS 雙擊應用程式）

### 方式一：指令列程序（`litebox`）
```bash
# 安裝依賴與註冊 litebox 指令
uv sync

# 檢查轉檔引擎就緒狀態
uv run litebox check

# 一鍵啟動並自動開啟瀏覽器（預設 http://127.0.0.1:8000）
uv run litebox

# 若需安裝為全域工具指令（任何目錄直接打 litebox）
uv tool install .
```

### 方式二：macOS 雙擊桌面應用（`輕匣 LiteBox.app`）
```bash
# 產生 dist/輕匣 LiteBox.app（含原生 .icns 圖示，可直接雙擊啟動或拖進 /Applications）
./scripts/build_mac_app.sh

# 需要關閉背景服務時執行
./scripts/stop_litebox.sh
```

---

## 部署至 1C1G 低階 VPS（支援免編譯直拉 GHCR 映像）

### 方式 A（最省 1C1G 資源，推薦）：由 GitHub Actions 自動打包，VPS 免編譯直接拉取
推送至你的私有 GitHub 倉庫後，`.github/workflows/ci-and-docker.yml` 會自動跑完測試並建置 1C1G 映像檔推送到 **GHCR（GitHub Container Registry）**：

```bash
# 1. 在 VPS 上登入私有 GHCR（使用具備 read:packages 權限的 GitHub Token）
echo "<YOUR_GITHUB_PAT>" | docker login ghcr.io -u <你的GitHub帳號> --password-stdin

# 2. 準備 .env（設定 APP_PASSWORD 與 LITEBOX_IMAGE=ghcr.io/<帳號>/<倉庫名>:latest）
cp .env.example .env
nano .env

# 3. 直接拉取啟動（完全不需在 1C1G VPS 上編譯！）
docker compose -f docker-compose.ghcr.yml pull
docker compose -f docker-compose.ghcr.yml up -d
```

### 方式 B：在 VPS 本機建置啟動
```bash
chmod +x deploy/vps-setup.sh
sudo ./deploy/vps-setup.sh
```
腳本會協助檢查／配置 **1.5 GB Swap**、產生 `.env` 與存取密碼，並執行 `docker compose up -d --build`。

> 建議在前方搭配 **Caddy**（自動申請 HTTPS）反向代理至 `localhost:8000`，開啟 HTTPS 後在 iPhone Safari「加入主畫面」或 Chrome「安裝應用程式」即可當原生小軟體使用。

---

## 環境變數說明（`.env`）

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `APP_PASSWORD` | 空（不鎖定） | 公網 VPS 務必設定的存取密碼或 PIN 碼 |
| `APP_SECRET_KEY` | 隨機產生 | Cookie 簽章密鑰（設定固定長字串可避免重啟後需重登） |
| `FILE_TTL_MINUTES` | `20` | 檔案最長保存分鐘數，逾期由背景排程自動清除 |
| `CLEANUP_INTERVAL_SECONDS` | `60` | 背景巡檢清理間隔（秒） |
| `MAX_FILE_SIZE_MB` | `100` | 單檔上傳大小上限（MB，若前方使用 Nginx 反向代理請同步設定 `client_max_body_size 110m;`） |
| `MAX_TEMP_DIR_MB` | `512` | 暫存資料夾總容量上限（MB） |
| `MIN_FREE_DISK_MB` | `500` | 硬碟最低安全保留空間（MB），低於此值停止接收上傳 |
| `JOB_TIMEOUT_SECONDS` | `180` | 單一任務逾時中止秒數 |
| `MAX_QUEUE_SIZE` | `12` | 最大同時排隊等候檔案數 |
| `LLM_PROVIDER` | `openai` | 選配外部 LLM 協議：`openai`（相容中轉站／Ollama）、`gemini`、`anthropic` |
| `LLM_BASE_URL` | 依協議預設 | 選配自訂外部 LLM API Base URL |
| `LLM_API_KEY` | 空（未啟用） | 選配伺服器端外部 LLM 金鑰（不會外洩至前端；未設定時亦可於網頁右上角「AI 引擎」按需填入） |
| `LLM_MODEL` | 空 | 選配支援視覺的模型 ID（如 `gpt-4.1-mini`、`gemini-2.5-flash`、`claude-opus-4-8`） |
| `LLM_MAX_PAGES` | `15` | AI 視覺高還原模式單檔最大頁數防呆上限 |
| `LITEBOX_IMAGE` | （GHCR 專用） | 使用 `docker-compose.ghcr.yml` 時的映像檔路徑（`ghcr.io/<帳號>/<倉庫名>:latest`） |
