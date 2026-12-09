#!/usr/bin/env bash
# One backup run: the geora database, the WordPress database and the files of WordPress. Each is compressed, encrypted with the PUBLIC key
# BACKUP_AGE_PUBLIC_KEY (the private key is not on the server), sent to BACKUP_REMOTE and checked there. Files older than
# BACKUP_KEEP_DAYS are deleted. The result is written to the table backup_runs, which the health check reads.
#
# Settings (names only, see deploy/.env.production.example): BACKUP_REMOTE, BACKUP_AGE_PUBLIC_KEY, BACKUP_KEEP_DAYS,
# and the usual PG* and MYSQL_* variables. BACKUP_REMOTE is an rclone path such as r2:bucket/geora, or a folder for a drill.
set -uo pipefail

KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup $*"; }

record() { # record ok|fail "short sentence"
  local ok="false"; [ "$1" = "ok" ] && ok="true"
  # psql does not fill in :'name' inside -c, so the statement goes in on stdin.
  echo "INSERT INTO backup_runs (started_at, finished_at, ok, detail) VALUES (:'started', now(), :'ok', :'detail')" \
    | psql -v ON_ERROR_STOP=1 -q -v ok="$ok" -v detail="$2" -v started="$STARTED" \
    || log "could not write the result to the database"
}

fail() {
  log "FAILED: $1"
  record fail "$1"
  exit 1
}

[ -n "${BACKUP_REMOTE:-}" ] || fail "BACKUP_REMOTE is not set"
[ -n "${BACKUP_AGE_PUBLIC_KEY:-}" ] || fail "BACKUP_AGE_PUBLIC_KEY is not set"
case "$BACKUP_AGE_PUBLIC_KEY" in age1*) ;; *) fail "BACKUP_AGE_PUBLIC_KEY is not an age public key" ;; esac

log "start $STAMP"

# 1. geora database. -Fc is already compressed. The custom format restores into any new database with pg_restore.
pg_dump -Fc --no-owner --no-privileges | age -r "$BACKUP_AGE_PUBLIC_KEY" > "$WORK/geora-$STAMP.dump.age" \
  || fail "the dump of the geora database failed"

# 2. WordPress database. --single-transaction gives one consistent picture without locking the site.
[ -n "${MYSQL_HOST:-}" ] || fail "MYSQL_HOST is not set"
[ -d /wordpress/wp-content ] || fail "the files of WordPress are not mounted"
if true; then
  mariadb-dump --host="$MYSQL_HOST" --user=root --single-transaction --routines --databases wordpress \
    | gzip -9 | age -r "$BACKUP_AGE_PUBLIC_KEY" > "$WORK/wordpress-db-$STAMP.sql.gz.age" \
    || fail "the dump of the WordPress database failed"
fi

# 3. The files of WordPress: uploads, plugins and themes (not the core, which comes from the image).
if true; then
  tar -C /wordpress -czf - wp-content wp-config.php | age -r "$BACKUP_AGE_PUBLIC_KEY" > "$WORK/wordpress-files-$STAMP.tar.gz.age" \
    || fail "the archive of the WordPress files failed"
fi

# An empty file would mean a dump that did nothing.
for file in "$WORK"/*.age; do
  [ "$(wc -c < "$file")" -gt 200 ] || fail "$(basename "$file") is empty"
done

# 4. Send, then check that every file is there with the same size.
rclone copy "$WORK" "$BACKUP_REMOTE" --include "*.age" --retries 3 --low-level-retries 5 --contimeout 20s --timeout 120s \
  || fail "the upload failed"
for file in "$WORK"/*.age; do
  name="$(basename "$file")"
  local_size="$(wc -c < "$file" | tr -d ' ')"
  remote_size="$(rclone size "$BACKUP_REMOTE/$name" --json 2>/dev/null | sed -n 's/.*"bytes":\([0-9]*\).*/\1/p')"
  [ "$local_size" = "${remote_size:-x}" ] || fail "$name is not in the storage with the same size"
done

# 5. Keep the last days only. A failure here is logged and does not make the backup count as failed, the new files are safe.
rclone delete "$BACKUP_REMOTE" --include "*.age" --min-age "${KEEP_DAYS}d" --retries 3 \
  || log "WARNING: old files could not be deleted"

log "done $STAMP"
record ok "done $STAMP"
