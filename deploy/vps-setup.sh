#!/usr/bin/env bash
set -euo pipefail

echo "=== 輕匣 LiteBox — 1C1G 低階 VPS 一鍵部署助手 ==="

# 1. 檢查並建議配置 1.5GB Swap（對 1C1G 跑 LibreOffice 非常關鍵）
MEM_MB=$(free -m | awk '/^Mem:/{print $2}')
SWAP_MB=$(free -m | awk '/^Swap:/{print $2}')
echo "目前系統記憶體：${MEM_MB} MB，Swap：${SWAP_MB} MB"

if [ "${MEM_MB}" -le 1200 ] && [ "${SWAP_MB}" -lt 1000 ]; then
  echo "偵測到為 1GB 左右低階 VPS 且 Swap 不足，建議建立 1.5GB Swap 以防止大型簡報/Word 轉檔 OOM。"
  if [ "$(id -u)" -eq 0 ] && [ ! -f /swapfile ]; then
    read -r -p "是否立即建立 1.5GB /swapfile？[Y/n] " ans
    if [[ "${ans:-Y}" =~ ^[Yy]$ ]]; then
      fallocate -l 1536M /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1536
      chmod 600 /swapfile
      mkswap /swapfile
      swapon /swapfile
      grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
      sysctl -w vm.swappiness=20 >/dev/null 2>&1 || true
      if [ -d /etc/sysctl.d ]; then
        echo "vm.swappiness=20" > /etc/sysctl.d/99-litebox-swap.conf
      fi
      echo "已啟用 1.5GB Swap（vm.swappiness=20 已持久化）。"
    fi
  else
    echo "提示：若以 root 執行本腳本可自動建立 1.5GB /swapfile。"
  fi
fi

# 安全更新 .env 鍵值（不使用 sed 字串替換，避免密碼含 | & / \ 等強密碼字元時損毀設定）
set_env_kv() {
  local key="$1"
  local val="$2"
  local file="$3"
  local tmp
  tmp=$(mktemp "${file}.tmp.XXXXXX")
  chmod 600 "$tmp"
  KEY="$key" VAL="$val" awk '
    BEGIN { k = ENVIRON["KEY"]; v = ENVIRON["VAL"]; done = 0 }
    index($0, k "=") == 1 { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$file" > "$tmp"
  mv "$tmp" "$file"
  chmod 600 "$file"
}

# 2. 初始化 .env 與擁有者管理員帳號（原子 0600 權限防機密外洩）
if [ ! -f .env ]; then
  (umask 077 && cp .env.example .env)
  chmod 600 .env
  RAND_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  set_env_kv "APP_SECRET_KEY" "${RAND_SECRET}" ".env"

  read -r -p "請設定管理員帳號（預設 admin）：" ADMIN_USER
  ADMIN_USER="${ADMIN_USER:-admin}"
  set_env_kv "ADMIN_USERNAME" "${ADMIN_USER}" ".env"

  read -r -s -p "請設定管理員密碼（至少 6 碼，輸入不顯示；留空暫停管理端）：" ADMIN_PW
  echo ""
  if [ -n "${ADMIN_PW}" ]; then
    set_env_kv "ADMIN_ENABLED" "true" ".env"
    set_env_kv "ADMIN_PASSWORD" "${ADMIN_PW}" ".env"
  else
    set_env_kv "ADMIN_ENABLED" "false" ".env"
  fi
  echo "已安全產生 .env 設定檔（權限 0600）。"
fi

# 3. 建置並啟動 Docker 容器
if ! command -v docker >/dev/null 2>&1; then
  echo "錯誤：尚未安裝 Docker，請先執行 curl -fsSL https://get.docker.com | sh"
  exit 1
fi

docker compose up -d --build
echo ""
echo "部署完成！請透過瀏覽器開啟：http://<你的VPS_IP>:8000"
echo "管理控制台網址：http://<你的VPS_IP>:8000/admin（可在 .env 調整 ADMIN_PATH 或設 ADMIN_ENABLED=false 關閉）"
echo "日常巡檢指令：docker exec litebox litebox doctor"
echo "建議在前方搭配 deploy/Caddyfile.example 或 deploy/nginx.conf.example 啟用 HTTPS 與 PWA。"
