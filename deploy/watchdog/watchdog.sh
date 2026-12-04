#!/usr/bin/env bash
set -euo pipefail

DUMP_DIR="/var/glpi/files/_dumps"
TMP_DIR="/var/glpi/files/_tmp"
BASELINE_FILE="${DUMP_DIR}/showcase_baseline.sql"
ACTIVITY_FILE="${TMP_DIR}/last_user_activity.ts"
RESET_MARKER="${TMP_DIR}/last_reset.ts"
MANUAL_TRIGGER="${DUMP_DIR}/reset_requested"

IDLE_MINUTES="${SANDBOX_RESET_IDLE_MINUTES:-30}"
CHECK_INTERVAL="${SANDBOX_CHECK_INTERVAL_SECONDS:-30}"
IDLE_SECONDS=$((IDLE_MINUTES * 60))

export MYSQL_PWD="${GLPI_DB_PASSWORD}"

mkdir -p "${DUMP_DIR}" "${TMP_DIR}"

echo "[Watchdog] Waiting for MySQL ${GLPI_DB_HOST}:${GLPI_DB_PORT}..."
until mysqladmin ping -h "${GLPI_DB_HOST}" -P "${GLPI_DB_PORT}" -u "${GLPI_DB_USER}" --silent; do
  sleep 2
done

if [ ! -f "${BASELINE_FILE}" ]; then
  echo "[Watchdog] Capturing initial golden database snapshot -> ${BASELINE_FILE}"
  mysqldump -h "${GLPI_DB_HOST}" -P "${GLPI_DB_PORT}" -u "${GLPI_DB_USER}" \
    --no-tablespaces --single-transaction --routines --triggers "${GLPI_DB_NAME}" > "${BASELINE_FILE}"
  echo "[Watchdog] Snapshot captured ($(du -h "${BASELINE_FILE}" | cut -f1))."
fi

now_ts="$(date +%s)"
if [ ! -f "${RESET_MARKER}" ]; then
  echo "${now_ts}" > "${RESET_MARKER}"
fi

restore_baseline() {
  local reason="$1"
  local start_ts
  start_ts="$(date +%s)"
  echo "[Watchdog] $(date '+%Y-%m-%d %H:%M:%S') Triggering database restore (${reason})..."
  mysql -h "${GLPI_DB_HOST}" -P "${GLPI_DB_PORT}" -u "${GLPI_DB_USER}" "${GLPI_DB_NAME}" < "${BASELINE_FILE}"
  rm -rf /var/glpi/files/_cache/* /var/glpi/files/_sessions/* 2>/dev/null || true
  rm -f "${MANUAL_TRIGGER}"
  if exec 3<>/dev/tcp/ai-sidecar/9000 2>/dev/null; then
    printf "POST /internal/reset HTTP/1.1\r\nHost: ai-sidecar:9000\r\nX-Internal-Token: %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" "${AI_INTERNAL_RESET_TOKEN:-}" >&3
    exec 3>&-
    echo "[Watchdog] AI Sidecar checkpoints & index reset triggered."
  fi
  local done_ts
  done_ts="$(date +%s)"
  echo "${done_ts}" > "${RESET_MARKER}"
  echo "[Watchdog] Restore completed in $((done_ts - start_ts))s. System returned to initial showcase state."
}

echo "[Watchdog] Active: idle timeout=${IDLE_MINUTES}m (${IDLE_SECONDS}s), check interval=${CHECK_INTERVAL}s."

while true; do
  sleep "${CHECK_INTERVAL}"

  if [ -f "${MANUAL_TRIGGER}" ]; then
    restore_baseline "manual reset requested"
    continue
  fi

  if [ ! -f "${ACTIVITY_FILE}" ]; then
    continue
  fi

  last_act="$(tr -dc '0-9' < "${ACTIVITY_FILE}" || echo 0)"
  last_rst="$(tr -dc '0-9' < "${RESET_MARKER}" || echo 0)"
  now_ts="$(date +%s)"

  if [ -z "${last_act}" ] || [ "${last_act}" -eq 0 ]; then
    continue
  fi

  if [ "${last_act}" -gt "${last_rst}" ]; then
    idle_for=$((now_ts - last_act))
    if [ "${idle_for}" -ge "${IDLE_SECONDS}" ]; then
      restore_baseline "inactive for ${idle_for}s >= ${IDLE_SECONDS}s"
    fi
  fi
done
