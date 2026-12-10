#!/usr/bin/env bash
# docker compose for the server, with the settings file and the image tag of the code that is checked out.
# Use it in place of the long docker compose command:  deploy/dc.sh ps   deploy/dc.sh logs --tail 100 api
set -euo pipefail
cd "$(dirname "$0")/.."
export GEORA_TAG="$(git rev-parse --short=10 HEAD)"
exec docker compose --env-file deploy/.env.production -f deploy/docker-compose.prod.yml "$@"
