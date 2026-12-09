#!/usr/bin/env bash
# A local WordPress with the geora connector, for development (dev/wordpress/docker-compose.yml). Needs Docker.
#   scripts/wp-dev.sh up      start it. The first time it installs WordPress, turns the plugin on and makes an admin
#   scripts/wp-dev.sh down    stop it and keep its data
#   scripts/wp-dev.sh reset   delete its data and start again, with new passwords
# The admin password and the application password are shown once, only in a terminal, and are not saved anywhere.

set -eu
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.dev/wp.env"
SITE="http://127.0.0.1:8081"
ADMIN="geora_admin"

compose() { docker compose --progress quiet --env-file "$ENV_FILE" -f "$ROOT/dev/wordpress/docker-compose.yml" "$@"; }
wp() { compose run --rm -T cli wp "$@"; }
secret() { openssl rand -hex 16; }

make_env() {
  [ -f "$ENV_FILE" ] && return 0
  mkdir -p "$ROOT/.dev"
  ( umask 077; echo "WP_DB_PASSWORD=$(secret)" >"$ENV_FILE" )
}

wait_for_files() {
  # The wordpress container copies the site into the shared folder on its first start.
  for _ in $(seq 1 60); do
    compose exec -T wordpress test -f /var/www/html/wp-config.php 2>/dev/null && return 0
    sleep 2
  done
  echo "WordPress did not start. See: docker compose -p geora-wp logs wordpress"; return 1
}

up() {
  command -v docker >/dev/null || { echo "Docker is not installed. Install OrbStack from https://orbstack.dev and open it once."; exit 1; }
  make_env
  compose up -d db wordpress
  wait_for_files
  if wp core is-installed 2>/dev/null; then
    echo "WordPress is running at $SITE"
    return 0
  fi
  local password
  password="$(secret)"
  # The password goes in through standard input, never on a command line.
  echo "$password" | wp core install --url="$SITE" --title="Acme Demo" --admin_user="$ADMIN" --admin_email="admin@example.com" --skip-email --prompt=admin_password >/dev/null
  wp rewrite structure '/%postname%/' >/dev/null
  wp plugin activate geora-connector
  echo "WordPress is installed and running at $SITE with the geora connector turned on."
  if [ -t 1 ]; then
    echo
    echo "Shown once. Copy what you need now."
    echo "  admin user:           $ADMIN"
    echo "  admin password:       $password"
    echo "  application password: $(wp user application-password create "$ADMIN" geora --porcelain)"
  else
    echo "No password is shown, because this is not a terminal. Run scripts/wp-dev.sh reset in a terminal to get them."
  fi
}

case "${1:-}" in
  up) up ;;
  down) make_env; compose --profile tools down ;;
  reset) make_env; compose --profile tools down -v; up ;;
  *) echo "Usage: scripts/wp-dev.sh up|down|reset"; exit 2 ;;
esac
