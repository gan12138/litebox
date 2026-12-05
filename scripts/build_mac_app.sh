#!/usr/bin/env bash
set -euo pipefail

# 打包 macOS 雙擊桌面啟動應用：dist/輕匣 LiteBox.app
# 特性：體積極小（< 100 KB），直接沿用本機 .venv/bin/litebox，雙擊自動背景啟動並開瀏覽器。

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
APP_NAME="輕匣 LiteBox.app"
DIST_DIR="${PROJECT_DIR}/dist"
APP_DIR="${DIST_DIR}/${APP_NAME}"
CONTENTS_DIR="${APP_DIR}/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
RESOURCES_DIR="${CONTENTS_DIR}/Resources"

if [ ! -x "${PROJECT_DIR}/.venv/bin/litebox" ]; then
  echo "找不到 ${PROJECT_DIR}/.venv/bin/litebox，請先執行：uv sync"
  exit 1
fi

rm -rf "${APP_DIR}"
mkdir -p "${MACOS_DIR}" "${RESOURCES_DIR}"

# 1. 由 static/icon.svg 直接透過 PyMuPDF + Pillow 原生編碼為多解析度 macOS .icns 圖示
"${PROJECT_DIR}/.venv/bin/python" - "${PROJECT_DIR}/static/icon.svg" "${RESOURCES_DIR}/AppIcon.icns" <<'PY'
import io
import sys
from pathlib import Path
import pymupdf
from PIL import Image

svg_path = Path(sys.argv[1])
icns_path = Path(sys.argv[2])
doc = pymupdf.open(str(svg_path))
page = doc[0]
scale = 1024.0 / max(1.0, page.rect.width)
pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
base_img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")
doc.close()

base_img.save(
    str(icns_path),
    format="ICNS",
    sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)],
)
PY

# 2. 寫入 macOS Info.plist
cat > "${CONTENTS_DIR}/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_TW</string>
  <key>CFBundleDisplayName</key>
  <string>輕匣 LiteBox</string>
  <key>CFBundleExecutable</key>
  <string>LiteBox</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>local.litebox.desktop</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>輕匣 LiteBox</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>3.5.0</string>
  <key>CFBundleVersion</key>
  <string>3.5.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
PLIST

# 3. 寫入啟動腳本（若服務已在執行就直接開網頁，否則背景啟動並等健康檢查就緒後開網頁）
cat > "${MACOS_DIR}/LiteBox" <<EOF
#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR}"
PORT="8000"
if [ -f "\${PROJECT_DIR}/.env" ]; then
  ENV_PORT=\$(grep -E '^PORT=' "\${PROJECT_DIR}/.env" | tail -n 1 | cut -d '=' -f2 | cut -d '#' -f1 | tr -d '[:space:]"'\''' || true)
  if [[ "\${ENV_PORT}" =~ ^[0-9]+$ ]]; then
    PORT="\${ENV_PORT}"
  fi
fi

URL="http://127.0.0.1:\${PORT}"
HEALTH_URL="\${URL}/api/health"
LOG_DIR="\${PROJECT_DIR}/data"
PID_FILE="\${LOG_DIR}/litebox.pid"
LOG_FILE="\${LOG_DIR}/litebox.log"
mkdir -p "\${LOG_DIR}"

# 若本機服務已在監聽，直接開啟瀏覽器
if curl -fsS --max-time 1 "\${HEALTH_URL}" >/dev/null 2>&1; then
  open "\${URL}"
  exit 0
fi

cd "\${PROJECT_DIR}"
nohup "\${PROJECT_DIR}/.venv/bin/litebox" serve --host 127.0.0.1 --port "\${PORT}" --no-open >>"\${LOG_FILE}" 2>&1 &
echo \$! > "\${PID_FILE}"

# 等待服務啟動就緒後自動開瀏覽器
for _ in \$(seq 1 40); do
  if curl -fsS --max-time 1 "\${HEALTH_URL}" >/dev/null 2>&1; then
    open "\${URL}"
    exit 0
  fi
  sleep 0.25
done

osascript -e 'display notification "啟動逾時，請查看 data/litebox.log" with title "輕匣 LiteBox"' >/dev/null 2>&1 || true
exit 1
EOF

chmod +x "${MACOS_DIR}/LiteBox"
echo "已成功打包 macOS 應用程式：${APP_DIR}"
echo "你可直接雙擊開啟，或拖進 /Applications 資料夾使用。"
