#!/usr/bin/env bash
# Make deploy/.env.production on the server from the example. Run it once, on the server, from the repository.
#   deploy/init-env.sh --turnstile-site-key KEY --vertex-project ID --age-public-key age1... --r2-endpoint URL
# It makes the random values itself (database passwords, the salt, the encryption key). The secrets that come from other websites are
# asked for one by one with the typing hidden: they are not shown, not kept in the shell history and not printed.
# It refuses to run when the file already exists, because the salt and the encryption key must never change.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="deploy/.env.production"
[ ! -e "$OUT" ] || { echo "$OUT already exists. Stop: the salt and the encryption key inside must never change." >&2; exit 1; }

site_key=""; vertex_project=""; age_key=""; r2_endpoint=""; bucket="geora-backups"
while [ $# -gt 0 ]; do
  case "$1" in
    --turnstile-site-key) site_key="$2"; shift 2 ;;
    --vertex-project) vertex_project="$2"; shift 2 ;;
    --age-public-key) age_key="$2"; shift 2 ;;
    --r2-endpoint) r2_endpoint="$2"; shift 2 ;;
    --r2-bucket) bucket="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done
for v in site_key vertex_project age_key r2_endpoint; do [ -n "${!v}" ] || { echo "Missing --${v//_/-}" >&2; exit 1; }; done
case "$age_key" in age1*) ;; *) echo "--age-public-key must start with age1" >&2; exit 1 ;; esac
case "$age_key" in age1pq*) echo "A post-quantum key (age1pq...) is not supported by the age in the backup image. Make a classic key: age-keygen -pq=false" >&2; exit 1 ;; esac

# The answers come from the keyboard. GEORA_INIT_INPUT names a file instead, for the test only.
exec 3<"${GEORA_INIT_INPUT:-/dev/tty}"
ask() { # ask NAME PROMPT  (hidden)
  local value=""
  while [ -z "$value" ]; do
    read -r -s -u 3 -p "$2: " value; echo
  done
  printf -v "$1" '%s' "$value"
}
ask_plain() { local value=""; while [ -z "$value" ]; do read -r -u 3 -p "$2: " value; done; printf -v "$1" '%s' "$value"; }

ask turnstile_secret "Turnstile Secret Key"
ask deepseek_key "DeepSeek API key"
ask google_id "Google sign in: Client ID"
ask google_secret "Google sign in: Client secret"
ask r2_key_id "R2 Access Key ID"
ask r2_secret "R2 Secret Access Key"
ask_plain owner_emails "Email that opens /admin (your Google account)"

secret_hex() { openssl rand -hex "$1"; }
fernet_key() { openssl rand -base64 32 | tr '+/' '-_'; }

cp deploy/.env.production.example "$OUT"
chmod 600 "$OUT"
export OUT
GEN_POSTGRES_PASSWORD="$(secret_hex 24)" GEN_WORDPRESS_DB_PASSWORD="$(secret_hex 24)" GEN_MARIADB_ROOT_PASSWORD="$(secret_hex 24)" \
GEN_IP_HASH_SALT="$(secret_hex 32)" GEN_SECRETS_KEY="$(fernet_key)" \
V_DEEPSEEK_API_KEY="$deepseek_key" V_TURNSTILE_SITE_KEY="$site_key" V_TURNSTILE_SECRET_KEY="$turnstile_secret" V_GOOGLE_OAUTH_CLIENT_ID="$google_id" \
V_GOOGLE_OAUTH_CLIENT_SECRET="$google_secret" V_OWNER_EMAILS="$owner_emails" V_VERTEX_PROJECT_ID="$vertex_project" \
V_BACKUP_AGE_PUBLIC_KEY="$age_key" V_RCLONE_CONFIG_R2_ENDPOINT="$r2_endpoint" V_RCLONE_CONFIG_R2_ACCESS_KEY_ID="$r2_key_id" \
V_RCLONE_CONFIG_R2_SECRET_ACCESS_KEY="$r2_secret" V_BACKUP_REMOTE="r2:$bucket/geora" \
python3 - <<'PY'
import os
values = {
    "SITE_DOMAIN": "getgeora.com", "APP_DOMAIN": "app.getgeora.com",
    "OAUTH_REDIRECT_URL": "https://app.getgeora.com/api/auth/callback",
    "CONTACT_URL": "mailto:hello@getgeora.com",
    "VERTEX_SA_FILE": "/opt/geora-secrets/vertex-sa.json",
    "POSTGRES_PASSWORD": os.environ["GEN_POSTGRES_PASSWORD"], "WORDPRESS_DB_PASSWORD": os.environ["GEN_WORDPRESS_DB_PASSWORD"],
    "MARIADB_ROOT_PASSWORD": os.environ["GEN_MARIADB_ROOT_PASSWORD"], "IP_HASH_SALT": os.environ["GEN_IP_HASH_SALT"],
    "SECRETS_KEY": os.environ["GEN_SECRETS_KEY"],
}
for key, value in os.environ.items():
    if key.startswith("V_"):
        values[key[2:]] = value
path = os.environ["OUT"]
lines = open(path).read().split("\n")
done = set()
for i, line in enumerate(lines):
    name = line.split("=", 1)[0]
    if "=" in line and not line.startswith("#") and name in values:
        lines[i] = f"{name}={values[name]}"
        done.add(name)
missing = set(values) - done
if missing:
    raise SystemExit("These names are not in the example file: " + ", ".join(sorted(missing)))
open(path, "w").write("\n".join(lines))
PY
echo
echo "Made $OUT (mode 600). These names are still empty:"
grep -E '^[A-Z0-9_]+=$' "$OUT" | cut -d= -f1 | sed 's/^/  /'
