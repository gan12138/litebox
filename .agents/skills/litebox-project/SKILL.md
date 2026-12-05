---
name: litebox-project
description: >-
  Complete codebase orientation, fast file-lookup map, architecture invariants,
  1C1G VPS constraints, 3-tier auth & owner-only admin console, shared queue
  scheduling, conversion pipelines, and testing runbook for the LiteBox (輕匣)
  self-hosted document/image/audio converter & compressor project. Use this skill
  whenever working on any feature, bugfix, UI update, auth/quota/admin change,
  shared queue tuning, PDF-to-Word/OCR/Vision-LLM adjustment, or Docker/VPS
  deployment change inside this workspace, even if the user only mentions a
  specific format, timeout, upload UX, or frontend tweak.
---

# LiteBox（輕匣 v3.5）專案開發與維護指南

**輕匣 LiteBox** 是專為 **1 vCPU / 1 GB RAM（1C1G）低階 VPS** 打造的輕量自架 PWA 全能檔案轉換、壓縮與 **100 項工具** 零算力瀏覽器工作站：
- **核心轉檔**：文件與文字（`PDF/DOC/DOCX/PPT/PPTX/TXT/CSV/HTML`）、照片（Apple `HEIC`/`AVIF`/`WebP`/`BMP`/`ICO`/`SVG`、自動去白邊、掃描增強、轉 `.pdf`/`.docx`）、語音（`CAF`/`M4A`/`Opus`/`MP3`）、影片（`MP4`/`MOV`/`MKV`/`WebM`/`AVI`/`TS`/`3GP`，支援 `-c copy` 無損換殼、單核壓縮、GIF/WebP 動圖、3×3 分鏡、剪輯、倍速、靜音與抽音軌）。
- **100 項專業工具（40 項 PDF 瑞士刀＋60 項純前端零算力百寶箱）**：40 項 PyMuPDF PDF 工具（合併／拆分／分檔／旋轉／浮水印／簽名蓋章／塗黑／深色模式／表格抽 CSV／貝茨編號／縮圖總覽／小冊子／加解密／差異比對等）＋ 60 項 100% 客戶端延遲載入工具（AES-256-GCM 檔案保險箱 `.lbxenc`、ZIP 免上傳瀏覽器、零上傳 PDF 快檢、OOXML ≤35MB 本地壓縮與抽圖、長片剪輯/倍速 ≤60s 本地 WebM、純 JS QR/TOTP/發票/Markdown/Diff/波形剪輯等）。
- **三層身分、安全強化與擁有者管理後台**：安全標頭＋HSTS（含 RFC 7239 `Forwarded`）＋CSRF 同源＋反代理偽造 IP＋BYOK SSRF 防護（防十進位／十六進位／八進位／縮寫 IP 混淆）＋ZIP 炸彈與符號連結防禦＋下載可執行 MIME 降級＋500 筆滾動審計日誌＋1C1G 即時健康度遙測＋執行中任務強制中止與自動退額。

> **語言規範**：所有使用者介面文案、錯誤訊息與說明文件一律使用**繁體中文（臺灣用語）**。

---

## 1. 快速導覽：要改什麼、先看哪裡？

| 修改需求 | 優先檢視檔案 |
| --- | --- |
| 訪客／會員權限規則、動態設定欄位與預設值 | `app/runtime_config.py`、`app/config.py` |
| 帳號註冊、登入、邀請碼、SQLite 結構、API Key 靜態加密、原子配額 | `app/db.py`、`app/auth.py` |
| 共用排隊模式（`priority`/`fifo`）、單人排隊上限、ETA、匿名快照、任務隔離 | `app/queue_manager.py`、`app/main.py` |
| 新增／修改 HTTP API 端點或管理端 API | `app/main.py` |
| 暫存防爆、分塊上傳大小限制、TTL 背景清理 | `app/storage.py` |
| 語音與影片轉檔逾時、無損換殼、FFmpeg 低配加速與即時進度 | `app/converters/audio_conv.py`、`app/converters/video_conv.py` |
| Office／PDF／TXT／CSV／HTML 轉檔壓縮與 PDF 瑞士刀工具箱 | `app/converters/doc_conv.py`、`app/converters/pdf_tools.py` |
| PDF 轉 Word（智慧混合／版面／離線 OCR／AI 視覺）與 OCR 權限攔截 | `app/converters/pdf_word.py`、`app/converters/ocr_worker.py` |
| 外部 Vision LLM 協議（OpenAI / Gemini / Anthropic）、BYOK 防洩密、HTML→OOXML 公式 | `app/converters/llm_vision.py`、`app/converters/html_docx.py`、`app/converters/omml_math.py` |
| 圖片轉檔、HEIC/EXIF 校正、PNG 調色盤壓縮、照片轉 Word | `app/converters/image_conv.py` |
| 主工作台 UI（登入註冊、配額列、共用排隊列、XHR 上傳進度、瀏覽器本地轉圖） | `static/index.html`、`static/app.js`、`static/styles.css`、`static/sw.js` |
| 擁有者專屬管理控制台 UI（5 分頁、即時佇列監控、會員與邀請碼管理） | `static/admin.html`、`static/admin.js`、`static/styles.css` |
| 1C1G Docker 映像、持久化 Volume、VPS 腳本與 GitHub Actions CI/GHCR | `Dockerfile`、`docker-compose*.yml`、`.env.example`、`deploy/vps-setup.sh`、`.github/workflows/ci-and-docker.yml` |
| 瀏覽器客戶端零上傳分流引擎、GIF89a、ZIP 讀取器與 60 項百寶箱 | `static/local-engines.js`、`static/toolbox.js`、`static/text-tools.js`、`static/gif-encoder.js`、`static/zip-reader.js`、`static/qr.js` |
| CLI 維運指令（`check`/`doctor`/`stats`/`db-backup`/`db-restore`）與 1C1G 遙測 | `app/cli.py`、`app/system_health.py`、`app/db.py` |
| 全量自動化回歸、JSC 純函式、AST 靜態守護與冷啟動記憶體測試（390+ 項） | `tests/`（含永久守護：`test_stage115` 快取同步、`test_stage122` 零漏 await、`test_stage136` 全後端 AST NameError、`test_stage137` 前端語法/ESM/DOM ID） |

> 需要深入查閱**完整 HTTP API 契約、SQLite 資料表結構、PDF→Word 精細管線與歷史技術避坑清單**，請閱讀 [references/architecture-and-pitfalls.md](./references/architecture-and-pitfalls.md)。

---

## 2. 產品範圍與硬性約束

- **支援格式**：
  - **文件**：`pdf`, `doc`, `docx`, `ppt`, `pptx` 互轉與壓縮。
  - **照片**：`heic`, `heif`, `jpg`, `jpeg`, `png`, `webp`, `avif`, `gif`, `bmp`, `tiff`, `tif`, `ico` 互轉壓縮；另支援轉 `.docx`（離線 OCR 或 Vision LLM）。
  - **語音**：`m4a`, `caf`, `aac`, `aiff`, `mp3`, `wav`, `ogg`, `opus`, `flac`, `amr`, `wma`, `webm`, `3gp` 互轉與單聲道語音壓縮。
- **刻意排除**：`zip` 與 `md`（Markdown）不支援，上傳固定回傳 HTTP `400`（受自動化測試保護）。
- **1C1G 硬體目標**：容器上限 `mem_limit: 850m`、`cpus: 0.90`（搭配主機 1.5 GB Swap），嚴格單一 Uvicorn Worker（`--workers 1`），零額外資料庫容器（純標準庫 SQLite WAL，限制快取 2 MB）。

---

## 3. 修改程式碼時務必守住的核心不變量（不可退化）

1. **待機超低記憶體（~44.5 MB，零重型預載）**：絕不在主 FastAPI 行程冷啟動、`/api/info`、`validate_llm_base_url`、被拒 `/api/pdf-tools` 或 `litebox doctor` 期間載入 `PIL`/`pillow_heif`/`pymupdf`/`fitz`/`pdf2docx`/`rapidocr`/`onnxruntime`/`numpy`/`cv2`/`docx`/`pptx`；能力偵測一律用 `importlib.util.find_spec`＋60s TTL 快取，`VALID_PDF_TOOLS` 集中定義於輕量 `app/converters/__init__.py`；OCR 辨識必須以子行程呼叫 `python -m app.converters.ocr_worker`；保留 `Det.limit_type="max"`、`Det.limit_side_len=1280`、`Rec.rec_batch_num=1`、`ORT_ENABLE_BASIC`、`enable_cpu_mem_arena=False`。
2. **零重型外部依賴**：資料庫用內建 `sqlite3`、密碼雜湊用內建 `PBKDF2-HMAC-SHA256`（避免 scrypt/argon2 記憶體尖峰）、資料庫密鑰加密用內建 Encrypt-then-MAC、外部 LLM 直接用 `httpx`；`Dockerfile` 用系統 `ffmpeg` 與 `fonts-wqy-*`。
3. **嚴格多使用者與同 IP 訪客隱私隔離**：
   - 每筆 `JobRecord` 必須綁定 `owner_id`（`user:<id>` 或簽章 Cookie `guest:<id>`）；`GET /api/jobs`、`/api/jobs/{id}`、`/download`、`DELETE` 僅允許擁有者或管理員存取（他人一律回 `404`）。
   - 非管理員呼叫 `/api/queue` 或 `get_queue_stats()` **絕不可暴露其他使用者的 `job_id`、`current_job_id`、`original_filename` 或 `owner_label`**。
   - 非管理員呼叫 `/api/storage/purge` 僅清除自己名下的閒置任務（`purge_for_owner`）。
4. **擁有者專屬管理端與憑證安全**：
   - `ADMIN_ENABLED=false` 時 `/admin`（或 `ADMIN_PATH`）與所有 `/api/admin/*` 必須回 `404`；非管理員一律 `403`。
   - 伺服器預設 `llm_api_key` 絕不以明文回傳前端（僅回傳遮罩）；BYOK 模式必須設定 `allow_server_fallback=False`，且使用伺服器金鑰時**絕不可套用使用者提交的 `base_url`**（防 SSRF 竊取金鑰）；任務結束 `finally` 必須 `job.options.pop("llm_config", None)` 並立即刪除 `input_path`。
5. **動態逾時與低配轉碼防超時**：
   - `audio_conv.py`、`doc_conv.py`、`pdf_word.py` 的子行程逾時**不可寫死短秒數**，必須動態連動 `runtime_config.get().job_timeout_seconds`（預設 `600s`，管理端最高 `1800s`），逾時務必終止子行程防止孤兒進程佔滿 1C1G CPU。
6. **大檔上傳零消失體驗**：
   - 前端送出任務時必須立即建立 `state.uploadingJobs` 卡片並以 `XMLHttpRequest` 回報真實上傳進度，不可在收到 `202` 前讓檔案從畫面消失。
7. **前端靜態資源快取與響應式保護**：
   - 凡修改 `static/styles.css`、`static/app.js` 或 `static/admin.js`，**必須同步遞增** `static/index.html`、`static/admin.html` 的 `?v=N` 與 `static/sw.js` 的 `CACHE_NAME`；`static/sw.js` 絕不可快取 `/api/*`、`/admin*` 或 `no-store` 回應。
   - `.form-grid` 與 `.form-field` 須保留 `min-width: 0` 與 `minmax(0, 1fr)`，避免長選項文字在 390px 手機版造成水平溢位。
8. **Docker 持久化分離**：
   - SQLite 與 `.secret_key` 固定置於獨立命名 Volume（`litebox_db:/app/data/db`），與每次重啟自動清空的暫存目錄（`TEMP_DIR=/app/data/tmp`）完全分離。

---

## 4. 常用開發、啟動與驗證指令

```bash
# 安裝／同步依賴（本機 macOS 使用 uv + Python 3.12）
uv sync --extra dev --python 3.12

# 執行完整 CI 體檢與全量自動化測試（390+ 項，應 100% 通過）
.venv/bin/litebox --version
.venv/bin/litebox check
.venv/bin/litebox doctor
.venv/bin/pytest -q tests/

# 本機啟動含專屬管理後台的開發伺服器（資料存於 gitignored 的 ./data/db/）
ADMIN_ENABLED=true ADMIN_USERNAME=admin ADMIN_PASSWORD=admin123456 \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### 變更後驗證檢查清單
- 執行 `uv run litebox check` 與 `.venv/bin/pytest -v tests/test_suite.py`（確認 17 項以上全過，新功能務必補測試；測試頂部已隔離臨時 `DB_PATH` 與 `TEMP_DIR`，絕不汙染工作目錄）。
- 若改動前端 `static/*`，確認 `?v=N` 與 `sw.js` 版本已遞增，並在瀏覽器確認主頁 `/` 與 `/admin` 零主控台錯誤且 `390×844` 無水平溢位。
- 若改動依賴、環境變數或部署方式，同步更新 `pyproject.toml`、`Dockerfile`、`docker-compose*.yml`、`.env.example`、`README.md` 與 `README.zh-TW.md`。
