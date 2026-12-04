---
name: litebox-project
description: >-
  Complete codebase orientation, architecture invariants, 1C1G VPS constraints,
  conversion pipelines, and testing runbook for the LiteBox (輕匣) self-hosted
  document/image/audio converter & compressor project. Use this skill whenever
  working on any feature, bugfix, UI update, PDF-to-Word/OCR/Vision-LLM tuning,
  or Docker deployment change inside this workspace, even if the user only
  mentions a specific file format, conversion issue, or frontend tweak.
---

# LiteBox（輕匣）專案開發與維護指南

**輕匣 LiteBox** 是專為 **1 vCPU / 1 GB RAM（1C1G）低階 VPS** 與個人日常使用打造的輕量自架 PWA 網頁應用，支援文件、照片（含 Apple HEIC）與語音（含 Apple CAF/M4A）互轉與壓縮，並內建防爆暫存自動清理、瀏覽器本地分流與選配外部多模態 Vision LLM 高還原模式。

> **語言規範**：所有使用者介面文案、錯誤訊息與說明文件一律使用**繁體中文（臺灣用語）**。

---

## 1. 產品範圍與硬性約束

- **支援格式**：
  - **文件**：`pdf`, `doc`, `docx`, `ppt`, `pptx` 互轉與壓縮。
  - **照片**：`heic`, `heif`, `jpg`, `jpeg`, `png`, `webp`, `avif`, `gif`, `bmp`, `tiff`, `tif`, `ico` 互轉壓縮；另支援輸出 `.docx`（透過本地 OCR 或外部 Vision LLM 轉為可編輯 Word）。
  - **語音**：`m4a`, `caf`, `aac`, `aiff`, `mp3`, `wav`, `ogg`, `opus`, `flac`, `amr`, `wma`, `webm`, `3gp` 互轉與單聲道語音壓縮。
- **刻意排除**：`zip` 與 `md`（Markdown）不支援，上傳時固定回傳 HTTP `400`（受自動化測試保護）。
- **硬體目標**：1C1G 低階 VPS（容器上限 `mem_limit: 850m`、`cpus: 0.90`，搭配單工佇列與主機 1.5 GB Swap）；本機 macOS 開發環境使用 `uv` + Python 3.12（無須安裝 Homebrew 或 Docker 即可跑全套測試）。

---

## 2. 專案檔案地圖

| 路徑 | 職責 |
| --- | --- |
| `app/main.py` | FastAPI 入口、啟動清暫存＋背景 TTL 巡檢 lifespan、所有 `/api/*` 端點與靜態 PWA 路由 |
| `app/config.py` | 純 Python `.env` 載入與集中設定（含 `APP_PASSWORD`、`FILE_TTL_MINUTES`、`LLM_*`） |
| `app/auth.py` | 選配單人存取密碼鎖（HMAC-SHA256 HttpOnly Cookie、防暴力破解限流） |
| `app/storage.py` | 分塊串流上傳（256 KB chunk）、磁碟安全水位檢查、TTL 逾期目錄清理與防路徑穿越 |
| `app/queue_manager.py` | 單工序列佇列（`concurrency=1`）、逾時保護、轉完即刪原檔、立即清除記憶體中的 LLM 金鑰與 `gc.collect()` |
| `app/converters/__init__.py` | 副檔名分類、系統能力偵測（`detect_capabilities`）與任務派發 |
| `app/converters/image_conv.py` | Pillow + `pillow-heif` 圖片轉檔壓縮（EXIF 方向校正、PNG 調色盤瘦身、多尺寸 ICO、照片 OCR/LLM 轉 `.docx`） |
| `app/converters/audio_conv.py` | FFmpeg 單執行緒（`-threads 1`）語音轉壓縮、Apple CAF（ALAC）與 macOS `afconvert` 備援 |
| `app/converters/doc_conv.py` | Office ↔ PDF（按需喚起 LibreOffice Headless / PyMuPDF 備援）、Ghostscript + PyMuPDF PDF 壓縮、OOXML 內嵌圖片壓縮、PDF → PPTX（文字寫入備忘稿） |
| `app/converters/pdf_word.py` | PDF → Word 四模式（`auto` / `llm` / `layout` / `ocr`）、逐頁掃描與亂碼字型偵測、TeX `CMEX` 符號映射、兩階段上下標視覺行分群與假粗體去重 |
| `app/converters/ocr_worker.py` | 孤立子行程離線 `PP-OCRv6 small` ONNX 辨識器（跑完退出由 OS 100% 回收記憶體） |
| `app/converters/llm_vision.py` | 純 `httpx` 多供應商 Vision LLM 客戶端（`openai` / `gemini` / `anthropic`）、連線測試與 PDF／照片視覺還原管線 |
| `app/converters/html_docx.py` | 純 Python 語意 HTML + `<math>` → 原生 Word OOXML 重建器（合併儲存格、巢狀表格、底色、欄寬、縮排與真換行） |
| `app/converters/omml_math.py` | 純 Python LaTeX → Word 原生數學方程式（`<m:oMath>` / `<m:oMathPara>`）轉換器 |
| `static/` | 零建置原生 PWA 前端（`index.html`, `styles.css`, `app.js`, `sw.js`, `manifest.json`, `icon.svg`），含常見圖片瀏覽器 Canvas 本地零上傳分流與「AI 引擎」設定彈窗 |
| `app/cli.py`, `app/__main__.py` | `litebox` CLI 入口（`litebox` 一鍵啟動開瀏覽器、`litebox check` 自檢） |
| `scripts/build_mac_app.sh`, `scripts/stop_litebox.sh` | 產出 macOS 雙擊桌面應用 `dist/輕匣 LiteBox.app`（含 `.icns` 圖示）與停止腳本 |
| `.github/workflows/ci-and-docker.yml`, `docker-compose.ghcr.yml` | GitHub Actions 自動測試並推送 1C1G 映像至 GHCR，VPS 免編譯直拉 |
| `Dockerfile`, `docker-compose.yml`, `deploy/vps-setup.sh` | 1C1G 精簡 Debian 容器映像、日誌輪替防爆設定與 Swap 引導腳本 |
| `tests/test_suite.py` | 涵蓋全格式轉檔壓縮、OCR、LaTeX 數學、原生 Word 方程式、三大 LLM 協議與清理機制的 11 項自動化測試 |

需要深入查詢 API 介面規格、轉檔矩陣細節或已知技術避坑清單時，請閱讀 [references/architecture-and-pitfalls.md](./references/architecture-and-pitfalls.md)。

---

## 3. 修改程式碼時務必守住的核心不變量

1. **絕不在主 FastAPI 行程 `import rapidocr` 或 `onnxruntime`**：能力檢查一律用 `importlib.util.find_spec`，實際辨識只能透過 `subprocess` 呼叫 `python -m app.converters.ocr_worker`，確保主服務待機記憶體維持在 ~55 MB。
2. **保留 `ocr_worker.py` 的低記憶體參數**：務必維持 `Det.limit_type="max"`、`Det.limit_side_len=1280`、`Rec.rec_batch_num=1`、`ORT_ENABLE_BASIC` 與 `enable_cpu_mem_arena=False`（實測將峰值從 860 MB 壓降至 ~341 MB）。
3. **單工與零殘留**：維持 `SerialJobQueue` 單工執行（`--workers 1`）；轉檔後立即刪除 `input_path`；`job.options.pop("llm_config", None)` 必須留在 `finally` 確保外部 API Key 絕不殘留於記憶體或落盤。
4. **修改前端靜態檔必須同步更新快取版本**：凡修改 `static/styles.css` 或 `static/app.js`，請一併遞增 `static/index.html` 的 `?v=N` 查詢參數與 `static/sw.js` 的 `CACHE_NAME`，否則已註冊的 Service Worker 會繼續回傳舊 JS 造成新按鈕點擊無反應。
5. **保持精簡與零重型依賴**：外部 LLM 協議直接以 `httpx` 呼叫原生 REST API，不額外引入各家大型 SDK；`Dockerfile` 使用系統 `ffmpeg` 而不裝 `imageio-ffmpeg`（省約 70 MB），中文字型採 `fonts-wqy-zenhei` + `fonts-wqy-microhei`（省約 130 MB）。

---

## 4. 常用開發、啟動與驗證指令

```bash
# 安裝／同步依賴（本機 macOS 使用 uv + Python 3.12）
uv sync --extra dev --python 3.12

# 執行完整自動化測試（目前共 11 項，應全數通過）
.venv/bin/pytest -v tests/test_suite.py

# 本機啟動開發伺服器（若要實測真實雲端外部 LLM API，需於具外網權限的環境執行）
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### 變更後驗證檢查清單
- 執行 `.venv/bin/pytest -v tests/test_suite.py` 確認全部通過，若有新增功能請於 `tests/test_suite.py` 補上回歸測試。
- 若改動前端 `static/*`，確認 `?v=N` 與 `sw.js` 版本已遞增，且在瀏覽器檢查零主控台錯誤與手機版寬度（390px）無水平溢位。
- 若改動依賴或環境變數，請同步更新 `pyproject.toml`、`Dockerfile`、`.env.example` 與 `README.md`。
