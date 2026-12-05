#!/usr/bin/env bash
set -euo pipefail

# 輕匣 LiteBox — 1C1G VPS / 本機一鍵安全更新腳本
# 特色：更新前自動熱備份 SQLite（保留帳號、管理設定與加密金鑰）、自動偵測 GHCR／Compose／uv 部署模式、
#      等待 /api/health 就緒、清理舊版懸空映像省硬碟，並執行 litebox doctor 健檢。

MODE="auto"
SKIP_BACKUP="0"
SKIP_PRUNE="0"

usage() {
  cat <<'EOF'
用法：./deploy/vps-update.sh [選項]
  --mode auto|ghcr|build|local   指定更新模式（預設 auto 自動偵測）
  --skip-backup                  略過更新前 SQLite 熱備份
  --skip-prune                   略過更新後清理舊版懸空 Docker 映像
  -h, --help                     顯示說明
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mode)
      MODE="${2:-}"
      shift 2
      ;;
    --skip-backup)
      SKIP_BACKUP="1"
      shift
      ;;
    --skip-prune)
      SKIP_PRUNE="1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知參數：$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "${MODE}" in
  auto|ghcr|build|local) ;;
  *)
    echo "不支援的 --mode：${MODE}（僅支援 auto / ghcr / build / local）" >&2
    exit 2
    ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

echo "=== 輕匣 LiteBox 一鍵安全更新 ==="
echo "工作目錄：${ROOT_DIR}"

# 讀取 .env 中的 PORT / LITEBOX_IMAGE（純文字安全讀取，不執行 shell 指令）
read_env_val() {
  local key="$1"
  local file="${2:-.env}"
  [ -f "${file}" ] || return 0
  KEY="${key}" awk '
    BEGIN { k = ENVIRON["KEY"] "="; n = length(k) }
    /^[[:space:]]*#/ { next }
    {
      line = $0
      sub(/^[[:space:]]*export[[:space:]]+/, "", line)
      if (index(line, k) == 1) {
        val = substr(line, n + 1)
        sub(/[[:space:]]+#.*$/, "", val)
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
        if ((substr(val, 1, 1) == "\"" && substr(val, length(val), 1) == "\"") ||
            (substr(val, 1, 1) == "'"'"'" && substr(val, length(val), 1) == "'"'"'")) {
          val = substr(val, 2, length(val) - 2)
        }
        out = val
      }
    }
    END { if (out != "") print out }
  ' "${file}"
}

PORT="$(read_env_val PORT .env)"
PORT="${PORT:-8000}"
LITEBOX_IMAGE="$(read_env_val LITEBOX_IMAGE .env)"

# 自動偵測部署模式
if [ "${MODE}" = "auto" ]; then
  if command -v docker >/dev/null 2>&1 && [ -f docker-compose.ghcr.yml ] && [ -n "${LITEBOX_IMAGE}" ]; then
    MODE="ghcr"
  elif command -v docker >/dev/null 2>&1 && [ -f docker-compose.yml ] && (docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx 'litebox' || [ -f .env ]); then
    MODE="build"
  elif command -v uv >/dev/null 2>&1 && [ -f pyproject.toml ]; then
    MODE="local"
  elif command -v docker >/dev/null 2>&1 && [ -f docker-compose.yml ]; then
    MODE="build"
  else
    echo "錯誤：無法自動判斷部署模式，請確認位於 litebox 專案目錄並已安裝 Docker 或 uv。" >&2
    exit 1
  fi
fi

echo "偵測更新模式：${MODE}"

# 1. 更新前自動熱備份 SQLite 資料庫（資料位於持久化 volume litebox_db，升級不遺失）
STAMP="$(date +%Y%m%d_%H%M%S)"
if [ "${SKIP_BACKUP}" != "1" ]; then
  if [ "${MODE}" = "ghcr" ] || [ "${MODE}" = "build" ]; then
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx 'litebox'; then
      echo "1/4 更新前自動熱備份容器內資料庫..."
      if docker exec litebox litebox db-backup "/app/data/db/backups/pre_update_${STAMP}.db" >/dev/null 2>&1; then
        echo "    已完成熱備份：/app/data/db/backups/pre_update_${STAMP}.db"
      else
        echo "    提示：舊版容器尚未內建 litebox CLI，將維持既有 litebox_db 持久化磁碟區無損升級。"
      fi
    else
      echo "1/4 容器目前未運行，略過線上熱備份（既有 litebox_db 磁碟區不受影響）。"
    fi
  else
    echo "1/4 更新前自動熱備份本機資料庫..."
    if uv run litebox db-backup "./data/db/backups/pre_update_${STAMP}.db" >/dev/null 2>&1; then
      echo "    已完成熱備份：./data/db/backups/pre_update_${STAMP}.db"
    else
      echo "    提示：略過備份（可能尚未初始化資料庫）。"
    fi
  fi
fi

# 2. 拉取最新 Git 程式碼（純快轉，避免覆蓋本機未提交改動）
if [ -d .git ] && command -v git >/dev/null 2>&1; then
  echo "2/4 拉取 GitHub 最新程式碼..."
  git pull --ff-only
else
  echo "2/4 目前目錄非 Git 倉庫，略過 git pull。"
fi

# 3. 依部署模式更新並重啟服務
if [ "${MODE}" = "ghcr" ]; then
  echo "3/4 拉取最新 GHCR 預建映像並重建容器（免本機編譯）..."
  docker compose -f docker-compose.ghcr.yml pull
  docker compose -f docker-compose.ghcr.yml up -d --remove-orphans
elif [ "${MODE}" = "build" ]; then
  echo "3/4 本機建置最新 1C1G 映像並重建容器..."
  docker compose up -d --build --remove-orphans
else
  echo "3/4 同步 Python 套件環境（uv sync）..."
  uv sync
fi

# 4. 健康檢查、巡檢與清理舊映像（保護 1C1G 硬碟空間）
if [ "${MODE}" = "ghcr" ] || [ "${MODE}" = "build" ]; then
  echo "4/4 等待服務就緒並執行 1C1G 體檢..."
  READY="0"
  for _ in $(seq 1 20); do
    if docker exec litebox python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)" >/dev/null 2>&1; then
      READY="1"
      break
    fi
    sleep 1.5
  done

  if [ "${READY}" = "1" ]; then
    echo "    健康檢查通過（/api/health 200 OK）"
  else
    echo "    警告：服務啟動較慢，請稍後執行 docker logs --tail 40 litebox 查看狀態。" >&2
  fi

  docker exec litebox litebox --version || true
  docker exec litebox litebox doctor || true

  if [ "${SKIP_PRUNE}" != "1" ]; then
    echo "清理過期懸空映像釋放 VPS 硬碟空間..."
    docker image prune -f >/dev/null 2>&1 || true
  fi
else
  echo "4/4 執行本機環境體檢..."
  uv run litebox --version
  uv run litebox doctor
  echo "提示：如本機正運行背景服務，可執行 ./scripts/stop_litebox.sh 後再執行 uv run litebox 重新啟動。"
fi

echo ""
echo "輕匣 LiteBox 更新完成！請於瀏覽器按 Ctrl+Shift+R（macOS 按 Cmd+Shift+R）強制重新整理載入最新前端。"
