#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PID_FILE="${PROJECT_DIR}/data/litebox.pid"

if [ -f "${PID_FILE}" ]; then
  PID="$(tr -d '[:space:]' < "${PID_FILE}")"
  if [[ "${PID}" =~ ^[0-9]+$ ]] && kill -0 "${PID}" >/dev/null 2>&1; then
    CMDLINE="$(ps -p "${PID}" -o command= 2>/dev/null || true)"
    if echo "${CMDLINE}" | grep -qiE "litebox|uvicorn"; then
      kill "${PID}"
      echo "已停止輕匣 LiteBox 背景服務（PID ${PID}）。"
    else
      echo "紀錄中的 PID ${PID} 已被其他非 LiteBox 程序複用，略過中止以保安全。"
    fi
  else
    echo "紀錄中的程序（PID ${PID:-無效}）已不在執行中。"
  fi
  rm -f "${PID_FILE}"
else
  echo "目前找不到 data/litebox.pid（若在終端機手動執行，直接按 Ctrl+C 即可停止）。"
fi
