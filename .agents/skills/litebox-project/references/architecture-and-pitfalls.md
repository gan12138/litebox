# LiteBox 進階架構、API 契約與技術避坑參考

本文件供後續 AI 在修改特定子系統（轉檔引擎、PDF→Word、HTML→OOXML、外部 LLM 或 1C1G 部署）時按需查閱。

---

## 1. HTTP API 介面一覽（`app/main.py`）

除 `/api/health`、`/api/auth/*` 與靜態頁面外，其餘 `/api/*` 皆受 `require_auth` 保護（僅在 `.env` 設定 `APP_PASSWORD` 時啟用驗證）。

| 方法與路徑 | 用途 | 關鍵參數／回傳 |
| --- | --- | --- |
| `GET /api/health` | Docker 健康檢查 | 未登入時僅回傳 `{status, auth_enabled}`，登入後附 `storage` 與 `queue` |
| `GET /api/auth/status` | 查詢鎖定狀態 | `{auth_enabled, authenticated}` |
| `POST /api/auth/login` | 密碼解鎖 | JSON `{password}` → 寫入 30 天 HttpOnly `litebox_session` Cookie（每 IP 5 分鐘限錯 8 次） |
| `POST /api/auth/logout` | 登出上鎖 | 清除 Session Cookie |
| `GET /api/info` | 系統能力與限額 | 回傳 `capabilities.engines`、`formats`、`storage`、`queue`、`limits` 與 `llm`（**絕不暴露 `llm_api_key`**） |
| `POST /api/llm/test` | 測試外部 LLM 連線 | JSON `{provider, base_url, api_key, model}` → `{ok, provider, model, latency_ms, sample_reply}` |
| `POST /api/jobs` | 提交轉檔／壓縮（202） | `multipart/form-data`：`file`, `action` (`convert`\|`compress`), `target_format`, `preset`, `quality`, `max_dimension`, `strip_exif`, `bitrate`, `mono`, `compress_output`, `pdf_mode` (`auto`\|`llm`\|`layout`\|`ocr`), `llm_provider`, `llm_base_url`, `llm_api_key`, `llm_model` |
| `GET /api/jobs` / `GET /api/jobs/{id}` | 查詢任務清單與進度 | 回傳狀態（`queued`\|`processing`\|`done`\|`error`\|`expired`）、`delta_pct`、`remaining_seconds`、`engine_used`、`note` |
| `GET /api/jobs/{id}/download` | 下載成果檔 | Query `delete_after=true` 時透過 Starlette `BackgroundTask` 在串流結束後立即刪除目錄（閱後即焚）；`Content-Disposition` 採 RFC 5987 UTF-8 編碼相容繁中檔名 |
| `DELETE /api/jobs/{id}` | 刪除單筆暫存 | 僅刪除非執行中任務 |
| `POST /api/storage/purge` | 一鍵清空暫存 | 跳過執行中任務，清除所有閒置暫存目錄 |

---

## 2. PDF → Word 四種模式與精細管線

入口為 `app/converters/pdf_word.py` 的 `convert_pdf_to_docx(src, dst, work_dir, pdf_mode, llm_override)`：

1. **`auto`（智慧高精度・本地免費，預設）**：
   - 呼叫 `analyze_page_quality(page)` 逐頁判定為 `clean`（清晰原生）、`scan`（掃描圖／外框字，含「僅有頁碼浮水印但大圖覆蓋 ≥ 65%」的掃描頁）或 `garbled`（`\ufffd`、PUA 私用區 `U+E000..U+F8FF`、`(cid:...)` 或異常 Latin-1 亂碼）。
   - `clean` 頁走 PyMuPDF 結構化重建：
     - `CMEX`/`LMEX`/`EUEX` 字型槽位還原（`P`/`X` → `∑`、`Q`/`Y` → `∏`、`R`/`Z` → `∫` 等）。
     - `_attach_big_operator_limits`：將位於 `∑` 正上下方的上下限綁定回大算子，並以右側第一個正文主字元作為右圍籬，防止誤吞後續變數下標（如 $\sum_{j=1}^{n-1} a_j$ 的 $j$）。
     - `_cluster_spans_into_visual_lines`：**兩階段分群**（先用正常字級建立主文字行，再將小字上下標與大算子併入對應主行，避免高於正文的 `4th`/`4^{j-1}` 上標自己先開一行）。
     - 跨行／跨區塊假粗體去重、物理 X 間距補空白、依右邊界區分滿行軟換行與算式／條列硬換行、軟換行自動去除跨行連字號（`coun-` + `terexample.`）、過濾頁尾置中純數字頁碼。
   - `scan` 與 `garbled` 頁批次交給孤立子行程 `ocr_worker.py`（PP-OCRv6 small）。
2. **`llm`（AI 視覺高還原・外部 LLM，按需選用）**：
   - 逐頁渲染 170 DPI JPEG（上限 `LLM_MAX_PAGES`，預設 15 頁）並於原生頁附上文字層作拼字參考，要求 Vision LLM 輸出乾淨語意 HTML＋標準 LaTeX `<math>`。
   - 經 `html_docx.py` + `omml_math.py` 轉為原生 Word 表格（支援 `colspan`/`rowspan` 2D 佔用矩陣、儲存格內嵌子表格、`w:shd` 底色、`w:tcW` 欄寬百分比）、獨立段落縮排與可雙擊編輯的 `<m:oMath>` / `<m:oMathPara>` 數學方程式。
3. **`layout`（版面還原・本地）**：
   - 以繁中調優參數跑 `pdf2docx`（`parse_stream_table=False`, `line_overlap_threshold=0.98`, `line_separate_threshold=8.0`），並透過 `_postprocess_docx_layout` 將所有表格列 `w:trHeight w:hRule="exact"` 放寬為 `"atLeast"` 防止文字裁切；若偵測為掃描／亂碼頁則自動改走 OCR 救援。
4. **`ocr`（強制本地 OCR）**：
   - 全頁 220 DPI 送孤立子行程 PP-OCRv6 辨識。

---

## 3. 已踩過並已修復的關鍵技術地雷（切勿退化）

1. **FFmpeg 封裝 Apple `.caf` 的編碼限制**：
   - FFmpeg 的 CAF muxer 會拒絕 `aac` 與 `libopus`（回傳 Conversion failed）；輸出 `.caf` 必須使用 `-c:a alac -f caf`（Apple Lossless，跨 macOS/Linux 100% 穩定且原生相容 Apple 裝置）。
   - 輸出 `.opus` 時取樣率必須限制在 `{8000, 12000, 16000, 24000, 48000}`（傳 `44100` 會直接失敗）。
2. **iPhone HEIC 直拍方向與透明圖層**：
   - 處理任何圖片前務必先執行 `ImageOps.exif_transpose(img)`，再決定是否移除 EXIF，否則 iPhone 直拍照片會橫躺。
   - 轉 `jpg`/`bmp` 前必須將 `RGBA`/`LA`/`P+transparency` 合成至純白背景，避免黑底。
3. **OOXML（DOCX/PPTX）媒體壓縮安全原則**：
   - 壓縮 `word/media/` 與 `ppt/media/` 內圖片時**絕對不可更改副檔名**（例如把 `.png` 改成 `.jpg`），否則未同步改寫 `[Content_Types].xml` 與 `.rels` 會導致檔案損毀無法開啟。
4. **暫存清理刪除順序陷阱（`app/storage.py`）**：
   - `sweep_expired` 必須在刪除目錄**前**記錄 `was_dir = entry.is_dir()`，不可在 `shutil.rmtree` 之後檢查 `entry.is_dir()`（已刪除路徑永遠為 `False`）。
5. **瀏覽器本地照片分流邊界（`static/app.js`）**：
   - 僅針對 `jpg/jpeg/png/webp/bmp` → `jpg/webp`（或有縮放時的 `png`）走瀏覽器 Canvas 本地零上傳；`heic/avif/tiff/ico` 與不縮放的 `png` 壓縮一律送後端處理（後端具 `pillow-heif` 與 `FASTOCTREE` 調色盤壓縮）；`canvas.toBlob` 若實際輸出 MIME 與目標不符（如舊版 Safari）須自動退回後端。
6. **HTML → Word 換行與 `<math>` 跳脫（`app/converters/html_docx.py`）**：
   - Vision LLM 偶爾會在同一個 `<p>` 內以 `<br>` 或 `\n&nbsp;&nbsp;&nbsp;&nbsp;` 做換行縮排；`_split_inline_nodes_by_breaks` 會將其拆成獨立 Word 段落並把行首連續 `&nbsp;` 轉為 `left_indent`。
   - 送進 `HTMLParser` 前必須先呼叫 `_escape_lt_inside_math`，避免 `<math>0 < x < 1</math>` 中的 `<` 被誤解析成 HTML 標籤吃掉公式。
7. **外部 LLM 憑證安全**：
   - Gemini 原生 API 金鑰固定走 `x-goog-api-key` Header，不可拼進 URL Query String。
   - `VISION_SYSTEM_PROMPT` 必須使用 Python raw string（`r"""..."""`），避免 LaTeX 反斜線觸發 `SyntaxWarning` 或被轉譯。
8. **1C1G 實測記憶體數據參考**：
   - FastAPI + Uvicorn（`--workers 1`）待機約 **55 MB**。
   - 孤立子行程 `PP-OCRv6 small` 經 `Det.limit_type="max"` + `ORT_ENABLE_BASIC` 調優後單頁耗時 ~0.74s、峰值 **~341 MB**，結束即歸零。
   - `docker-compose.yml` 設有 `max-size: "5m"`, `max-file: "2"` 防止容器日誌撐爆小硬碟。
