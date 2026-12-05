#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE_DIR="/usr/local/lib/vo-touchscreen"
STAGE_DIR="/tmp/vo-touchscreen-stage"
SERVICE_NAME="vo-touchscreen.service"
SERVICE_SRC="${REPO_ROOT}/installer/system/touchscreen/${SERVICE_NAME}"
QIDI_DROPIN="/etc/systemd/system/qidi-client.service.d/vo-touchscreen-disabled.conf"

usage() {
  cat <<USAGE
Usage: $(basename "$0") <install|update|status|uninstall> <user@host>

  install    Sync app to ${REMOTE_DIR}, disable qidi-client.service, enable & start ${SERVICE_NAME}
  update     Sync updated code to ${REMOTE_DIR} and restart ${SERVICE_NAME}
  status     Show live service status, CPU/memory limits, and backlight brightness
  uninstall  Remove ${SERVICE_NAME} and ${REMOTE_DIR}, restore qidi-client.service
USAGE
  exit 1
}

[[ $# -eq 2 ]] || usage
ACTION="$1"
TARGET="$2"

stage_payload() {
  echo "==> Uploading Valve Oil touchscreen payload to ${TARGET}:${STAGE_DIR}..."
  tar -C "${REPO_ROOT}" -cf - \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    installer/runtime \
    installer/system/vo_touchscreen.py \
    installer/system/touchscreen \
  | ssh "${TARGET}" "rm -rf '${STAGE_DIR}' && mkdir -p '${STAGE_DIR}' && tar -xf - -C '${STAGE_DIR}'"
}

case "${ACTION}" in
  install)
    [[ -f "${SERVICE_SRC}" ]] || { echo "Missing ${SERVICE_SRC}" >&2; exit 1; }
    stage_payload
    echo "==> Installing to ${REMOTE_DIR}, disabling qidi-client.service, and starting ${SERVICE_NAME}..."
    ssh -t "${TARGET}" "
      set -e
      sudo mkdir -p '${REMOTE_DIR}' /etc/systemd/system/qidi-client.service.d
      sudo cp -a '${STAGE_DIR}/.' '${REMOTE_DIR}/'
      rm -rf '${STAGE_DIR}'
      sudo install -m 0644 '${REMOTE_DIR}/installer/system/touchscreen/${SERVICE_NAME}' '/etc/systemd/system/${SERVICE_NAME}'
      printf '# vo:touchscreen-disable-qidi-client\n# Prevents qidi-client from running while Valve Oil touchscreen is installed.\n[Unit]\nConditionPathExists=!${REMOTE_DIR}/installer/system/vo_touchscreen.py\n' | sudo tee '${QIDI_DROPIN}' >/dev/null
      sudo systemctl stop qidi-client.service 2>/dev/null || true
      sudo systemctl disable qidi-client.service 2>/dev/null || true
      sudo systemctl daemon-reload
      sudo systemctl enable --now '${SERVICE_NAME}'
      sleep 1
      sudo systemctl --no-pager status '${SERVICE_NAME}' | head -n 20
    "
    ;;
  update)
    [[ -f "${SERVICE_SRC}" ]] || { echo "Missing ${SERVICE_SRC}" >&2; exit 1; }
    stage_payload
    echo "==> Updating ${REMOTE_DIR} and restarting ${SERVICE_NAME}..."
    ssh -t "${TARGET}" "
      set -e
      sudo mkdir -p '${REMOTE_DIR}'
      sudo cp -a '${STAGE_DIR}/.' '${REMOTE_DIR}/'
      rm -rf '${STAGE_DIR}'
      sudo install -m 0644 '${REMOTE_DIR}/installer/system/touchscreen/${SERVICE_NAME}' '/etc/systemd/system/${SERVICE_NAME}'
      sudo systemctl daemon-reload
      sudo systemctl restart '${SERVICE_NAME}'
      sleep 1
      sudo systemctl --no-pager status '${SERVICE_NAME}' | head -n 20
    "
    ;;
  status)
    ssh "${TARGET}" "
      systemctl --no-pager status '${SERVICE_NAME}' qidi-client.service 2>&1 || true
      echo '--- Resource limits & affinity ---'
      systemctl show '${SERVICE_NAME}' -p ActiveState,MainPID,MemoryCurrent,MemoryMax,CPUQuotaPerSecUSec,CPUAffinity,Nice
      echo '--- Backlight ---'
      head -n 1 /sys/class/backlight/backlight/brightness /sys/class/backlight/backlight/max_brightness 2>/dev/null || true
    "
    ;;
  uninstall)
    echo "==> Removing ${SERVICE_NAME} and restoring qidi-client.service..."
    ssh -t "${TARGET}" "
      set -e
      sudo systemctl disable --now '${SERVICE_NAME}' 2>/dev/null || true
      sudo rm -f '/etc/systemd/system/${SERVICE_NAME}' '${QIDI_DROPIN}'
      sudo rm -rf '${REMOTE_DIR}'
      sudo systemctl daemon-reload
      sudo systemctl unmask qidi-client.service 2>/dev/null || true
      sudo systemctl enable --now qidi-client.service
      sleep 1
      sudo systemctl --no-pager status qidi-client.service | head -n 20
    "
    ;;
  *)
    usage
    ;;
esac