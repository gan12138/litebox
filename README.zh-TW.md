# 輕匣 LiteBox

[English](./README.md) | 繁體中文

**專為 1 vCPU / 1 GB RAM（1C1G）低階 VPS 與個人日常打造的輕量檔案互轉與壓縮工具箱。**  
一站式處理 **文件**（`PDF`、`DOC`、`DOCX`、`PPT`、`PPTX`）、**照片**（含 Apple `HEIC`/`HEIF`、`AVIF`、`WebP`、`JPG`、`PNG`、`ICO`）與 **語音**（含 Apple `CAF`、`M4A`、`AAC`、`MP3`、`WAV`、`Opus`、`FLAC`）——支援瀏覽器本地零上傳分流、自動定時清暫存、私人密碼鎖，以及按需啟用的外部 Vision LLM 高還原轉 Word 模式。

> 本專案為個人自用工具（未附加開源授權條款）。

---

## 快速開始（一鍵部署指令）

### 方式一：1C1G VPS 單行 Docker 啟動（直接拉取 GHCR 預建映像，免編譯最快！）
```bash
docker run -d --name litebox --restart unless-stopped \
  -p 8000:8000 \
  -e APP_PASSWORD="請改成你的私人密碼" \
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
# 編輯 .env，填入 APP_PASSWORD 與 LITEBOX_IMAGE=ghcr.io/gan12138/litebox:latest
docker compose -f docker-compose.ghcr.yml pull && docker compose -f docker-compose.ghcr.yml up -d
```

### 方式四：macOS / Linux 本機一鍵執行（使用 `uv`）
```bash
git clone https://github.com/gan12138/litebox.git && cd litebox && uv sync && uv run litebox
```
* 啟動後自動開啟 `http://127.0.0.1:8000`。
* 執行 `uv run litebox check` 可檢查本機各轉檔引擎與上限設定。
* **macOS 雙擊桌面應用**：執行 `./scripts/build_mac_app.sh` 即可產生 `dist/輕匣 LiteBox.app`（可拖進 `/Applications` 雙擊即用；關閉背景服務執行 `./scripts/stop_litebox.sh`）。

---

## 支援格式與實際能力

| 類別 | 支援格式 | 核心功能 |
| --- | --- | --- |
| **文件互轉與壓縮** | `PDF`、`DOC`、`DOCX`、`PPT`、`PPTX` | 5 種格式全面互轉；PDF 深度瘦身（Ghostscript / PyMuPDF）；DOCX / PPTX 無損結構壓縮內嵌圖片；PDF 轉 PPTX 自動將原始文字附於簡報備忘稿 |
| **PDF 轉 Word** | `PDF` → `DOCX` / `DOC` | 4 種按需模式：**智慧高精度（本地免費）**（PyMuPDF＋逐頁自動偵測掃描／亂碼頁啟動離線 `PP-OCRv6`＋LaTeX `CMEX` 符號還原）、**AI 視覺高還原（外部 LLM）**（完整還原表單框線、巢狀格線、灰底表頭與 Word 原生 OMML 數學方程式）、**版面還原（`pdf2docx` 防裁切）**、**強制本地 OCR** |
| **照片轉換與壓縮** | `HEIC`、`HEIF`、`JPG`、`PNG`、`WebP`、`AVIF`、`GIF`、`BMP`、`TIFF`、`ICO` → 任意圖片或 `.DOCX` | 自動校正 iPhone 直拍 EXIF 旋轉、清除隱私 EXIF、自訂長邊縮放；常見 `JPG/PNG/WebP` 預設**於瀏覽器本地直接處理（零上傳、零 VPS 負擔）**；照片亦可直接 OCR 轉為可編輯 Word |
| **語音轉換與壓縮** | `M4A`、`CAF`、`AAC`、`AIFF`、`MP3`、`WAV`、`OGG`、`Opus`、`FLAC`、`AMR`、`WMA`、`WebM`、`3GP` | 完整支援 Apple 語音備忘錄（`CAF` / `M4A`）與常見音訊互轉；內建 `64k` / `32k` 單聲道語音極致壓縮（錄音檔通常可瘦身 80% 以上） |

---

## 1C1G 低階 VPS 省資源實測設計

* **待機記憶體僅 ~55 MB**：嚴格單一 Uvicorn Worker，主服務絕不載入 ONNX OCR。
* **嚴格單工排隊（Concurrency = 1）**：批次多檔排隊逐一處理；FFmpeg 鎖定 `-threads 1`；LibreOffice（僅裝無介面 `writer-nogui` + `impress-nogui` 與精簡中文字型）按需喚起、轉完立即退出；離線 `PP-OCRv6` 以孤立子行程運行（峰值 ~341 MB、結束 100% 歸零）。
* **四重防爆硬碟機制**：
  1. 轉檔完成**立即刪除原始上傳檔**（現省 50% 暫存空間）。
  2. 預設開啟**下載後閱後即焚**，頂部亦有一鍵**清空暫存**按鈕。
  3. 背景排程每 `60 秒` 巡檢刪除逾期檔（預設 TTL `20 分鐘`），服務啟動時自動清空殘留暫存。
  4. 上傳前檢查空間安全水位：硬碟剩餘 `< 500 MB`、暫存區 `> 512 MB` 或單檔 `> 100 MB` 即自動攔截。
* **日誌輪替保護**：`docker-compose.yml` 限制容器日誌最多 `5 MB × 2` 份，避免跑久塞爆小硬碟。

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
> 若前方改用 **Nginx**，請在 `server {}` 區塊內加上 `client_max_body_size 110m;`，以配合 100 MB 單檔上傳上限。

---

## 環境變數一覽（`.env`）

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `APP_PASSWORD` | 空（不鎖定） | 公網 VPS 務必設定的存取密碼／PIN 碼（30 天 HttpOnly Cookie＋防暴力限流） |
| `APP_SECRET_KEY` | 隨機產生 | 固定長隨機字串，避免容器重啟後需重新登入 |
| `PORT` | `8000` | 監聽埠號 |
| `MAX_FILE_SIZE_MB` | `100` | 單檔上傳上限（MB） |
| `MAX_TEMP_DIR_MB` | `512` | 暫存資料夾總容量上限（MB） |
| `MIN_FREE_DISK_MB` | `500` | 硬碟最低安全保留空間（MB） |
| `FILE_TTL_MINUTES` | `20` | 未下載檔案自動銷毀時限（分鐘） |
| `CLEANUP_INTERVAL_SECONDS` | `60` | 背景巡檢清理間隔（秒） |
| `JOB_TIMEOUT_SECONDS` | `180` | 單筆任務逾時中止秒數 |
| `MAX_QUEUE_SIZE` | `12` | 最大排隊任務上限 |
| `LLM_PROVIDER` | `openai` | 選配預設 LLM 協議：`openai`、`gemini` 或 `anthropic` |
| `LLM_BASE_URL` | 依協議預設 | 選配自訂中轉站／Ollama 位址 |
| `LLM_API_KEY` | 空（未啟用） | 選配伺服器端金鑰（絕不外洩至前端） |
| `LLM_MODEL` | 空 | 選配視覺模型 ID（如 `gpt-4.1-mini`、`gemini-2.5-flash`、`claude-opus-4-8`） |
| `LLM_MAX_PAGES` | `15` | AI 視覺模式單檔頁數上限（防誤刷 Token 帳單） |
| `LITEBOX_IMAGE` | — | 使用 `docker-compose.ghcr.yml` 時的映像位址（`ghcr.io/gan12138/litebox:latest`） |
