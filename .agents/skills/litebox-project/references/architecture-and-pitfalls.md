# LiteBox v3.5 進階架構、API 契約與技術避坑參考

本文件供後續 AI 在修改特定子系統（三層認證與 SQLite、共用排隊進程、管理控制台、轉檔引擎、PDF→Word、HTML→OOXML、外部 LLM 或 1C1G 部署）時按需查閱。

---

## 1. SQLite 資料模型與加密機制（`app/db.py`、`app/runtime_config.py`）

- 連線設定：`PRAGMA journal_mode=WAL; synchronous=NORMAL; busy_timeout=5000; foreign_keys=ON; cache_size=-2000;`（嚴格壓制 SQLite 快取於 ~2 MB 內，配合 `threading.RLock()` 保障線程安全）。
- 密碼雜湊：`pbkdf2_sha256$260000$<salt_hex>$<dk_hex>`（標準庫 `hashlib.pbkdf2_hmac`，零記憶體尖峰）。
- 金鑰靜態加密：`enc1$<nonce_hex>$<ct_hex>$<mac_hex>`（標準庫 Encrypt-then-MAC：HMAC-SHA256 CTR 金鑰流 + HMAC-SHA256 完整性驗證），以 `APP_SECRET_KEY`（未設定時自動持久化於 `<db_dir>/.secret_key`，權限 `0600`）衍生金鑰。

| 資料表 | 核心欄位與設計要點 |
| --- | --- |
| `users` | `id`, `username` (UNIQUE NOCASE), `email` (UNIQUE NOCASE, 可為空), `email_verified` (預留日後郵件驗證), `password_hash`, `role` (`user`\|`admin`), `is_active`, `can_use_preset_llm`, `custom_max_file_size_mb`, `custom_daily_jobs_limit`, `custom_daily_llm_limit`, `custom_daily_llm_pages_limit`, `session_version` (改密／停權時遞增，舊 Cookie 立即失效), `created_at`, `last_login_at`, `note` |
| `system_settings` | `key` (PK), `value` (JSON 字串或 `enc1$` 加密密文), `updated_at`；底線開頭鍵（如 `_bootstrap_admin_fp`）為內部控制元資料 |
| `invite_codes` | `code` (PK NOCASE), `max_uses` (0=無限), `used_count`, `is_active`, `note`, `created_by`, `created_at`, `expires_at` |
| `daily_usage` | `(day, actor_key)` 複合主鍵，`server_jobs`, `llm_jobs`, `llm_pages`, `bytes_uploaded`；於單一 `BEGIN IMMEDIATE` 交易內執行 `try_consume_quota` 原子扣減；背景每 6 小時與啟動時清除 30 天前舊紀錄 |

### 執行期動態設定優先順序（`app/runtime_config.py`）
1. 基礎預設值由 `.env`（`app/config.py`）載入。
2. 管理端在 `system_settings` 寫入的欄位即時覆寫（免重啟生效）；`llm_api_key` 區分「資料庫未設 → 回退 `.env`」與「管理端主動清除 → 存空加密值」。
3. 權限計算 `policy_for_actor(user)`：
   - **Guest**：套用 `guest_*`（預設 10 MB、3 次/日、僅 `image`/`document`、關 OCR、關 BYOK、不可用預設 LLM、同時最多排隊 1 筆）。
   - **Member**：套用 `user_*`（預設 100 MB、50 次/日、全分類、開 OCR、開 BYOK、同時最多排隊 4 筆、預設 LLM 受 `can_use_preset_llm` 與每日次數／頁數＋全站頁數熔斷控管）；若有個別 `custom_*` 欄位則優先覆寫。
   - **Admin**：單檔上限 `max(user_max_file_size_mb, 200)` MB，次數與同時排隊不限，優先權最高（`priority=0`）。

---

## 2. HTTP API 介面契約一覽（`app/main.py`）

### A. 公開／認證／主工作台 API

| 方法與路徑 | 權限 | 用途與關鍵契約 |
| --- | --- | --- |
| `GET /api/health` | 公開 | 健康檢查；一般回 `{status: "ok"}`，管理員登入時附加 `storage` 與 `queue` |
| `GET /api/auth/status` | 公開 | 回傳 `{authenticated, role, user, guest_enabled, registration_mode, require_email, admin_panel_url}`（`admin_panel_url` 僅對已登入管理員下發），匿名時自動發放簽章 `litebox_guest` Cookie |
| `POST /api/auth/register` | 依 `registration_mode` | `{username, password, email?, invite_code?}`；強制 `role='user'`、拒用保留字、每 IP 15 分鐘限 6 次；`closed` 回 403，`invite` 原子驗證並遞增邀請碼 |
| `POST /api/auth/login` | 公開 | `{username, password, admin_only?}`；支援帳號或 Email 登入，每 IP 5 分鐘限錯 8 次；寫入 30 天 HttpOnly `litebox_session`（含 `session_version`） |
| `POST /api/auth/logout` | 公開 | 清除 `litebox_session` Cookie |
| `POST /api/auth/change-password` | 登入會員／管理員 | `{current_password, new_password}`；遞增 `session_version` 並重新發放當前裝置 Cookie |
| `GET /api/info` | `require_portal_access` | 回傳 `capabilities`、`storage`、`queue`（不含他人 `current_job_id`）、`shared_queue`、`announcement`、`account`、`policy`、`usage`、`registration`、`limits`、`llm`（絕不暴露 `llm_api_key`） |
| `GET /api/queue` | `require_portal_access` | 輕量查詢全站共用排隊進程快照（非管理員對他人任務完全匿名化） |
| `POST /api/llm/test` | `require_portal_access` | 有個人 Key（BYOK）時檢查 `allow_byok_llm` 且 `allow_server_fallback=False`；留空測試預設模型時強制檢查 `can_use_preset_llm` 且忽略外部 `base_url` |
| `POST /api/jobs` | `require_portal_access` | `multipart/form-data`（202）；依序檢查分類、OCR/LLM 權限、單人同時排隊上限、全站佇列上限、磁碟水位、分塊串流單檔上限、PDF 頁數與原子配額扣減；回傳 `job`（含 `queue_position`、`estimated_wait_seconds`）與最新 `shared_queue`/`usage` |
| `GET /api/jobs` / `GET /api/jobs/{id}` | `require_portal_access` | 嚴格過濾 `owner_id == actor.owner_id`（他人任務回 `404`）；回傳 `progress_pct`、`progress_detail`、`elapsed_seconds`、`delta_pct`、`remaining_seconds` |
| `GET /api/jobs/{id}/download` | `require_portal_access` | 驗證 `owner_id`（或管理員）；`delete_after=true` 串流結束後閱後即焚；RFC 5987 UTF-8 `Content-Disposition` |
| `DELETE /api/jobs/{id}` | `require_portal_access` | 驗證 `owner_id`；若任務仍在 `queued` 狀態被取消，自動呼叫 `_refund_cancelled_job` 退還當日已扣配額 |
| `POST /api/storage/purge` | `require_portal_access` | 管理員清空全站閒置暫存（`scope: "global"`）；一般會員與訪客僅清除自己名下的閒置任務（`scope: "self"`） |

### B. 擁有者專屬管理端 API（全部受 `require_admin` 保護：`ADMIN_ENABLED=false` 回 `404`，非管理員回 `403`）

| 方法與路徑 | 用途 |
| --- | --- |
| `GET {ADMIN_PATH}`（預設 `/admin`） | 回傳 `static/admin.html`（`Cache-Control: no-store`）；關閉時 `404` |
| `GET /api/admin/overview` | 系統總覽（設定遮罩視圖、會員統計、今日全站用量、磁碟、引擎、含隱私細節的 `shared_queue`、DB 大小） |
| `PUT /api/admin/settings` | 批次更新動態設定（含加密儲存或清空 `llm_api_key`），更新後立即呼叫 `job_queue.reorder_pending()` 重排等待佇列 |
| `POST /api/admin/llm/test` | 測試預設或草稿設定中的外部 LLM 連線（允許管理員預覽未儲存的新 `base_url`） |
| `GET /api/admin/queue` | 即時取得含擁有者與檔名的完整共用排隊快照 |
| `POST /api/admin/queue/{job_id}/cancel` | 強制取消尚未執行的排隊任務並自動退還該使用者當日配額 |
| `GET/POST /api/admin/users`、`PATCH/DELETE /api/admin/users/{id}`、`POST /api/admin/users/{id}/reset-password` | 會員查詢、手動建號、啟用／停權、預設 LLM 權限開關、個別覆寫限額、重設密碼與刪除（防誤刪自己或最後一位管理員） |
| `GET/POST /api/admin/invites`、`PATCH/DELETE /api/admin/invites/{code}` | 產生（自訂或隨機 `LB-XXXX-XXXX`）、啟用／停用與刪除邀請碼 |
| `POST /api/admin/storage/purge` | 一鍵清空全站閒置暫存並清理過期 `daily_usage` 紀錄 |

---

## 3. 共用排隊引擎與轉換器低配最佳化

### 共用排隊引擎（`app/queue_manager.py`）
- 採單一 `asyncio.Event` 喚醒與 `_pending_order: list[str]`（支援 `call_soon_threadsafe` 跨迴圈喚醒），完全取代舊版固定長度 `asyncio.Queue`，使管理端可即時切換：
  - `priority`（預設）：依 `(ROLE_PRIORITY[owner_role], created_at)` 排序（`admin=0 < user=1 < guest=2`）。
  - `fifo`：純依 `created_at` 先到先處理。
- 內建每分類最近 10 筆實際耗時 `deque` 估算等待秒數（ETA）；取消排隊任務透過 `on_cancel_queued` 回呼精準退還當日配額。

### 弱 CPU 語音／文件逾時與進度回報
- 預設 `JOB_TIMEOUT_SECONDS = 600`（管理端可調 `30–1800` 秒）。
- `audio_conv.py`、`doc_conv.py`、`pdf_word.py` 的子行程逾時統一讀取 `max(45|60, runtime_config.get().job_timeout_seconds - 10)`，確保外層中止前子行程已由 `proc.kill()` 乾淨回收。
- `audio_conv.py`：
  - `mp3` (`libmp3lame`) 套用 `-compression_level 7`（語音／單聲道）或 `5`（均衡／高音質），`opus` 與 `flac` 套用 `-compression_level 5`，低配單核提速約 2–3 倍。
  - 啟動前透過 `ffprobe`（或 `ffmpeg -i` 表頭備援）取得總秒數，搭配 `-nostats -progress pipe:1` 即時寫回 `job.progress_pct` 與 `job.progress_detail`。

---

## 4. PDF → Word 四種模式與精細管線（`app/converters/pdf_word.py`）

入口為 `convert_pdf_to_docx(src, dst, work_dir, pdf_mode, llm_override, *, allow_ocr=True, allow_server_llm=True)`：

1. **`auto`（智慧高精度・本地免費，預設）**：
   - `analyze_page_quality(page)` 逐頁判定 `clean`、`scan`（含大圖覆蓋 ≥ 65% 掃描頁）或 `garbled`（`\ufffd`、PUA 私用區、`(cid:...)` 或異常 Latin-1 亂碼）。
   - `clean` 頁走 PyMuPDF 結構化重建：`CMEX`/`LMEX`/`EUEX` 符號映射、`_attach_big_operator_limits` 右圍籬防誤吞、兩階段 `_cluster_spans_into_visual_lines` 上下標併行、假粗體去重、物理 X 間距補空、軟／硬換行與跨行連字號修復、頁尾純頁碼過濾。
   - `scan`/`garbled` 頁在 `allow_ocr=True` 時交給孤立子行程 `ocr_worker.py`；若 `allow_ocr=False`（如訪客未開 OCR）直接拋出 `PermissionError` 引導登入，絕不喚起 341 MB OCR 子行程。
2. **`llm`（AI 視覺高還原）**：
   - 逐頁 170 DPI JPEG（上限 `llm_max_pages`，預設 15 頁）＋原生頁文字層拼字參考，經 `html_docx.py` + `omml_math.py` 重建原生 Word 表格（合併儲存格、巢狀表格、灰底、欄寬百分比）與可雙擊編輯的 `<m:oMath>` / `<m:oMathPara>` 方程式。
3. **`layout`（本地 `pdf2docx`）**：解除表格列 `exact` 行高防裁切；掃描頁自動退回 OCR（受 `allow_ocr` 控制）。
4. **`ocr`（強制本地 OCR）**：全頁 220 DPI 送孤立子行程 `ocr_worker.py`。

---

## 5. 已踩過並已修復的關鍵技術地雷（切勿退化）

1. **FFmpeg 封裝 Apple `.caf` 與 `.opus` 限制**：
   - `.caf` 必須用 `-c:a alac -f caf`（拒絕 `aac`/`libopus`）；`.opus` 取樣率必須落在 `{8000, 12000, 16000, 24000, 48000}`。
2. **弱 CPU 大音檔超時與孤兒進程**：
   - 絕不可在子行程寫死 95s/100s 短逾時；必須連動 `runtime_config.get().job_timeout_seconds` 並在逾時時 `proc.kill()`。
3. **前端點擊轉換後大檔「消失」陷阱**：
   - `static/app.js` 不可在清空 `state.staged` 後用無進度回饋的 `fetch` 沉默上傳；必須立即建立 `state.uploadingJobs` 卡片並用 `XMLHttpRequest` 回報上傳百分比與提供取消按鈕。
4. **BYOK 與伺服器預設 LLM 隔離陷阱**：
   - `resolve_llm_config` 必須嚴格區分 `allow_server_fallback`；若使用伺服器預設 API Key，絕不允許請求端自填 `base_url`（防止攻擊者把伺服器金鑰轉發到自建域名）。
5. **多使用者與同 IP 訪客隱私細節**：
   - 同 Wi-Fi 不同訪客依賴各自簽章 `litebox_guest` Cookie 隔離任務，配額則依 IP 雜湊防清 Cookie 繞過；公開 `/api/info`、`/api/jobs` 的 `queue` 欄位不可包含 `current_job_id`。
6. **iPhone HEIC 方向與透明圖層**：
   - 圖片處理前必須先 `ImageOps.exif_transpose(img)` 再清 EXIF；轉 `jpg`/`bmp` 前將透明通道合成純白背景。
7. **OOXML（DOCX/PPTX）媒體壓縮安全**：
   - 壓縮 `word/media/` 與 `ppt/media/` 內圖片時絕不可改副檔名，避免破壞 `[Content_Types].xml` 與 `.rels`。
8. **暫存清理刪除順序陷阱（`app/storage.py`）**：
   - `sweep_expired` 須在 `shutil.rmtree` 之前記錄 `was_dir = entry.is_dir()`。
9. **HTML → Word 換行與 `<math>` 跳脫（`app/converters/html_docx.py`）**：
   - 進 `HTMLParser` 前必須先 `_escape_lt_inside_math` 避免 `<math>0 < x < 1</math>` 被誤當標籤；`_split_inline_nodes_by_breaks` 負責拆分 `<br>` 與 `\n&nbsp;&nbsp;&nbsp;&nbsp;` 為獨立縮排段落。
10. **CSS Grid 手機版 390px 水平溢位**：
    - `.form-grid` 須用 `minmax(0, 1fr)`、`.form-field` 須加 `min-width: 0`，否則長文字 `<select>` 會撐破 390px 卡片寬度。
11. **Docker 持久化權限**：
    - `docker-compose*.yml` 使用命名 Volume `litebox_db:/app/data/db`，自動繼承 `Dockerfile` 中 `litebox` (uid 1000) 目錄權限，避免 host bind mount 產生 `root:root` 導致 SQLite 唯讀錯誤。
12. **多 `TestClient` 跨事件迴圈測試與隔離**：
    - `tests/test_suite.py` 必須在 `import app.main` 前將 `DB_PATH` 與 `TEMP_DIR` 指向 `tempfile.mkdtemp`，避免測試汙染專案 `./data/`。
13. **XML 1.0 非法字元與孤立代理字元陷阱（後端 `python-docx` 與前端 OOXML）**：
    - `doc_conv.py`、`html_docx.py`、`pdf_word.py` 的控制字元過濾必須包含 `[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]`；前端 `local-engines.js` 須透過 `_stripLoneSurrogates()` 濾除未配對 UTF-16 代理碼位與 `U+FFFE`/`U+FFFF`（同時保留合法四位元組 Emoji）。
14. **子行程 `finally` 管道安全關閉與防 Mock 相容**：
    - 4 支後端轉換器（`audio_conv.py`、`doc_conv.py`、`pdf_word.py`、`video_conv.py`）關閉 `stdout`/`stderr` 時必須用 `for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):` 避免測試輕量 `_FakeProc` 報 `AttributeError`。
15. **唯讀掛載備份目錄 `litebox db-restore`**：
    - 若備份 `.db` 具備 WAL 標頭卻無同目錄 `-wal` 檔且處於唯讀掛載（`0500`/`0400`），SQLite `?mode=ro` 會嘗試建立 `-shm` 失敗；必須改以 `?mode=ro&immutable=1` 開啟唯讀快照。
16. **40 項 PDF 瑞士刀巨幅海報防 OOM 與頁碼規格函式**：
    - 渲染 Pixmap 必須統一經 `_safe_page_matrix()` 夾緊長邊像素（3200/2600 px），避免 14,400 pt 工程海報爆出 GB 級 Pixmap；所有頁碼解析統一呼叫 `parse_page_spec()`（由 `test_stage136` 全後端 AST 永久守護零未定義名稱）。
17. **前後端零退化永久守護測試**：
    - `test_stage115`（快取 `?v=N` 與 `sw.js` 排除 `admin.js`/`admin.html`）、`test_stage122`（全前端零漏 `await` 與 Canvas 釋放）、`test_stage136`（全後端 AST 零 `NameError`）、`test_stage137`（全前端 10 支 JS JSC 語法、ESM 匯入匯出一致與零懸空 DOM ID）。
