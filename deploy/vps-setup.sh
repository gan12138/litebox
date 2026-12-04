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
      echo "已啟用 1.5GB Swap。"
    fi
  else
    echo "提示：若以 root 執行本腳本可自動建立 1.5GB /swapfile。"
  fi
fi

# 2. 初始化 .env 與擁有者管理員帳號
if [ ! -f .env ]; then
  cp .env.example .env
  RAND_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  sed -i.bak "s|^APP_SECRET_KEY=.*|APP_SECRET_KEY=${RAND_SECRET}|" .env && rm -f .env.bak

  read -r -p "請設定管理員帳號（預設 admin）：" ADMIN_USER
  ADMIN_USER="${ADMIN_USER:-admin}"
  sed -i.bak "s|^ADMIN_USERNAME=.*|ADMIN_USERNAME=${ADMIN_USER}|" .env && rm -f .env.bak

  read -r -p "請設定管理員密碼（至少 6 碼，用於登入專屬管理控制台）：" ADMIN_PW
  if [ -n "${ADMIN_PW}" ]; then
    sed -i.bak "s|^ADMIN_ENABLED=.*|ADMIN_ENABLED=true|" .env && rm -f .env.bak
    sed -i.bak "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=${ADMIN_PW}|" .env && rm -f .env.bak
  else
    sed -i.bak "s|^ADMIN_ENABLED=.*|ADMIN_ENABLED=false|" .env && rm -f .env.bak
  fi
  echo "已產生 .env 設定檔。"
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
echo "建議在前方搭配 Caddy 或 Nginx 加上 HTTPS，手機與電腦即可安裝為 PWA 桌面應用。"
