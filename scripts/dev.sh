#!/usr/bin/env bash
# Start, stop and look at the local api and worker.
#   scripts/dev.sh start     start one api (port 8000) and one worker; logs go to .dev/
#   scripts/dev.sh stop      stop what was started, then any worker or api left over
#   scripts/dev.sh status    list the api and worker processes that are running
# The engine comes from the environment, for example: ANSWER_ENGINE=vertex_gemini scripts/dev.sh start
# Check `status` before a real diagnosis: exactly one worker must run, or an old worker with old code can take the job.

set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN="$ROOT/.dev"
BACKEND="$ROOT/backend"
PYTHON="$BACKEND/venv/bin/python"
# Both spellings, because macOS shows the framework binary as "Python".
API_PATTERN='uvicorn api.main:app'
WORKER_PATTERN='[Pp]ython -m worker'

pids_of() { pgrep -f "$1" 2>/dev/null || true; }

status() {
  local api worker
  api="$(pids_of "$API_PATTERN")"
  worker="$(pids_of "$WORKER_PATTERN")"
  echo "api:    ${api:-none}" | tr '\n' ' '; echo
  echo "worker: ${worker:-none}" | tr '\n' ' '; echo
  local count
  count="$(echo -n "$worker" | grep -c . || true)"
  if [ "$count" -gt 1 ]; then echo "WARNING: $count workers are running. Stop them and start again."; fi
}

stop_one() {
  # $1 = name of the pid file, $2 = pattern to sweep up leftovers
  if [ -f "$RUN/$1.pid" ]; then
    kill "$(cat "$RUN/$1.pid")" 2>/dev/null || true
    rm -f "$RUN/$1.pid"
  fi
  local left
  left="$(pids_of "$2")"
  if [ -n "$left" ]; then kill $left 2>/dev/null || true; fi
}

wait_gone() {
  for _ in $(seq 1 40); do
    [ -z "$(pids_of "$1")" ] && return 0
    sleep 1
  done
  return 1
}

stop() {
  stop_one api "$API_PATTERN"
  stop_one worker "$WORKER_PATTERN"
  # A worker finishes the step it is on before it stops, so wait for it.
  wait_gone "$WORKER_PATTERN" || { echo "A worker is still finishing its step. Run stop again in a moment."; return 1; }
  wait_gone "$API_PATTERN" || true
  echo "stopped"
}

start() {
  if [ -n "$(pids_of "$API_PATTERN")$(pids_of "$WORKER_PATTERN")" ]; then
    echo "An api or a worker is already running:"; status
    echo "Run: scripts/dev.sh stop"; return 1
  fi
  mkdir -p "$RUN"
  ( cd "$BACKEND" && nohup "$BACKEND/venv/bin/uvicorn" api.main:app --port 8000 >"$RUN/api.log" 2>&1 & echo $! >"$RUN/api.pid" )
  ( cd "$BACKEND" && nohup "$PYTHON" -m worker >"$RUN/worker.log" 2>&1 & echo $! >"$RUN/worker.pid" )
  sleep 3
  status
  echo "logs: $RUN/api.log and $RUN/worker.log"
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "Usage: scripts/dev.sh start|stop|status"; exit 2 ;;
esac
