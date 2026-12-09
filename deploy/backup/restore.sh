#!/usr/bin/env bash
# Put a backup into a NEW, empty database. It never writes into the live databases.
#   restore.sh list                                   the files in the storage, newest last
#   restore.sh geora <file> <new database name>       a dump of the geora database
#   restore.sh wordpress <file> <new database name>   a dump of the WordPress database
# The private key is read from the file BACKUP_AGE_KEY_FILE (default /restore/age.key). It is kept on your Mac, never on the server.
set -euo pipefail
KEY="${BACKUP_AGE_KEY_FILE:-/restore/age.key}"
mode="${1:-}"

if [ "$mode" = "list" ]; then
  rclone lsl "${BACKUP_REMOTE:?BACKUP_REMOTE is not set}" --include "*.age" | sort -k2,3
  exit 0
fi

file="${2:?Give the file name from the list}"
target="${3:?Give the name of the new database}"
case "$target" in *[!a-zA-Z0-9_]*|"") echo "The database name may only have letters, numbers and _" >&2; exit 2 ;; esac
[ -r "$KEY" ] || { echo "The private key file $KEY cannot be read" >&2; exit 2; }
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
rclone copyto "${BACKUP_REMOTE:?BACKUP_REMOTE is not set}/$file" "$work/in.age"
age -d -i "$KEY" -o "$work/plain" "$work/in.age"

case "$mode" in
  geora)
    if psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$target'" | grep -q 1; then
      echo "The database $target already exists. Choose a new name." >&2; exit 2
    fi
    createdb "$target"
    pg_restore --no-owner --no-privileges --exit-on-error -d "$target" "$work/plain"
    echo "Restored into the database $target. Tables: $(psql -d "$target" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")"
    ;;
  wordpress)
    mariadb --host="${MYSQL_HOST:?MYSQL_HOST is not set}" --user=root -e "CREATE DATABASE \`$target\`"
    gunzip -c "$work/plain" | sed "s/^USE \`wordpress\`;/USE \`$target\`;/; s/^CREATE DATABASE .*wordpress.*;//" | mariadb --host="$MYSQL_HOST" --user=root "$target"
    echo "Restored into the database $target."
    ;;
  *) echo "Use: list, geora or wordpress" >&2; exit 2 ;;
esac
