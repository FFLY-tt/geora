#!/usr/bin/env bash
# Put the code that is checked out on the server into use. One command, safe to run again.
#   deploy/deploy.sh               build, back up, migrate, restart
#   deploy/deploy.sh --no-migrate  build and restart only (for a rollback to older code)
# Run it on the server, from anywhere inside the repository. It stops at the first problem and tells you which step.
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_FILE="deploy/.env.production"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f deploy/docker-compose.prod.yml)
MIGRATE=1
[ "${1:-}" = "--no-migrate" ] && MIGRATE=0

step() { echo; echo "==> $*"; }
[ -f "$ENV_FILE" ] || { echo "$ENV_FILE is missing. Copy deploy/.env.production.example and fill it in." >&2; exit 1; }
sa_file="$(grep -E '^VERTEX_SA_FILE=' "$ENV_FILE" | cut -d= -f2- || true)"
[ -n "$sa_file" ] && [ -f "$sa_file" ] || { echo "VERTEX_SA_FILE in $ENV_FILE must name the service account file on this server (deploy/README.md, section 11)." >&2; exit 1; }
# The containers run as user 10001, not root. A file that only root can read makes every diagnosis fail at the first Gemini call.
[ "$(stat -c %u "$sa_file")" = 10001 ] || { echo "$sa_file must belong to user 10001. Run: sudo chown 10001:10001 $sa_file && sudo chmod 600 $sa_file (deploy/README.md, section 11)." >&2; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "There are changes on the server that are not in git. Stop." >&2; exit 1; }
export GEORA_TAG="$(git rev-parse --short=10 HEAD)"
echo "Code version: $GEORA_TAG"

step "1/5 Build the images"
"${COMPOSE[@]}" build api caddy backup

step "2/5 Start the databases"
"${COMPOSE[@]}" up -d postgres mariadb
"${COMPOSE[@]}" up -d --wait postgres mariadb
# WordPress fills its volume the first time it starts, and the backup reads that volume. On a first deploy it has never started yet.
"${COMPOSE[@]}" up -d wordpress
for i in $(seq 1 30); do
  "${COMPOSE[@]}" exec -T wordpress test -f /var/www/html/wp-config.php 2>/dev/null && break
  [ "$i" = 30 ] && { echo "WordPress did not make its files after 2 minutes. Look at: deploy/dc.sh logs --tail 100 wordpress" >&2; exit 1; }
  sleep 4
done

FIRST_DEPLOY=0
if [ "$MIGRATE" = 1 ]; then
  step "3/5 Back up first"
  # A first deploy has no tables yet: there is nothing to save, and the backup table does not exist.
  if "${COMPOSE[@]}" exec -T postgres psql -U geora_app -d geora -tAc "SELECT to_regclass('public.diagnosis_jobs')" | grep -q diagnosis_jobs; then
    "${COMPOSE[@]}" run --rm backup /usr/local/bin/backup.sh
  else
    echo "No tables yet. Skipped."
    FIRST_DEPLOY=1
  fi
  step "4/5 Migrate the database"
  "${COMPOSE[@]}" run --rm migrate
  if [ "$FIRST_DEPLOY" = 1 ]; then
    # The health check fails while there is no good backup, so the first one is made now that the table exists.
    echo "First deploy: the first backup, so that the health check can say ok."
    "${COMPOSE[@]}" run --rm backup /usr/local/bin/backup.sh
  fi
else
  step "3/5 and 4/5 Skipped: --no-migrate"
fi

step "5/5 Start everything"
"${COMPOSE[@]}" up -d --remove-orphans
for i in $(seq 1 30); do
  if "${COMPOSE[@]}" exec -T api python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5).status == 200 else 1)" 2>/dev/null; then
    echo "The health check says ok. Version $GEORA_TAG is running."
    exit 0
  fi
  sleep 4
done
echo "The health check did not say ok after 2 minutes. Look at: docker compose --env-file $ENV_FILE -f deploy/docker-compose.prod.yml logs --tail 100 api" >&2
exit 1
