#!/usr/bin/env bash
# Runs backup.sh once a day at BACKUP_HOUR_UTC (default 03:10 UTC). One loop, so two runs never overlap. A failed run is logged and the
# next day it tries again; the health check shows "backup is too old" after BACKUP_MAX_AGE_HOURS.
set -u
HOUR="${BACKUP_HOUR_UTC:-03:10}"
if [ "${1:-}" = "--now" ]; then exec /usr/local/bin/backup.sh; fi
while true; do
  now=$(date -u +%s)
  next=$(date -u -d "today $HOUR" +%s)
  [ "$next" -le "$now" ] && next=$(date -u -d "tomorrow $HOUR" +%s)
  echo "$(date -u +%FT%TZ) backup next run at $(date -u -d @"$next" +%FT%TZ)"
  sleep $((next - now))
  /usr/local/bin/backup.sh || echo "$(date -u +%FT%TZ) backup run failed, see the lines above"
done
