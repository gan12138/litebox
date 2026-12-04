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

