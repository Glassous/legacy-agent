#!/usr/bin/env bash
set -euo pipefail
touch /var/glpi/files/_dumps/reset_requested
echo "[Watchdog] Manual reset queued; restore will execute within ${SANDBOX_CHECK_INTERVAL_SECONDS:-30}s."
