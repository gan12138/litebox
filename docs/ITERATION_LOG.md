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
