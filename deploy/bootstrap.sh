#!/usr/bin/env bash
# Prepare a fresh Ubuntu 24.04 server for geora. Safe to run again.
#   sudo deploy/bootstrap.sh            security settings, docker, the code in /opt/geora
#   sudo deploy/bootstrap.sh --check    only show what is already in place, change nothing
# It does NOT write any secret and does NOT start geora: fill deploy/.env.production and put the Vertex file in place first,
# then run deploy/deploy.sh (deploy/README.md, section 3).
set -euo pipefail

REPO_URL="${GEORA_REPO_URL:-https://github.com/FFLY-tt/geora.git}"
APP_DIR="/opt/geora"
SECRETS_DIR="/opt/geora-secrets"
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

step() { echo; echo "==> $*"; }
[ "$(id -u)" = 0 ] || { echo "Run this as root: sudo $0" >&2; exit 1; }
. /etc/os-release
[ "${ID:-}" = ubuntu ] || { echo "This script is for Ubuntu. This server is: ${ID:-unknown}" >&2; exit 1; }

if [ "$CHECK_ONLY" = 1 ]; then
  step "Check only"
  echo "ufw:               $(ufw status 2>/dev/null | head -1)"
  echo "fail2ban:          $(systemctl is-active fail2ban 2>/dev/null || true)"
  echo "unattended-upgrades: $(systemctl is-active unattended-upgrades 2>/dev/null || true)"
  echo "docker:            $(docker --version 2>/dev/null || echo missing)"
  if [ -f "$SECRETS_DIR/vertex-sa.json" ]; then
    echo "vertex-sa.json:    owner $(stat -c %u "$SECRETS_DIR/vertex-sa.json") (must be 10001), mode $(stat -c %a "$SECRETS_DIR/vertex-sa.json") (must be 600)"
  else
    echo "vertex-sa.json:    not there yet (README section 11)"
  fi
  echo "password login:    $(sshd -T 2>/dev/null | grep -i '^passwordauthentication' || true)"
  echo "root login:        $(sshd -T 2>/dev/null | grep -i '^permitrootlogin' || true)"
  echo "code:              $([ -d "$APP_DIR/.git" ] && git -C "$APP_DIR" rev-parse --short HEAD || echo missing)"
  exit 0
fi

step "1/6 Packages and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl git ufw fail2ban unattended-upgrades
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF
systemctl enable --now unattended-upgrades

step "2/6 SSH: keys only, no password, no root with a password"
# Refuse to lock the door if no key is in place yet: that would shut you out of your own server.
if ! grep -qs '^ssh-' /root/.ssh/authorized_keys; then
  echo "No SSH key was found in /root/.ssh/authorized_keys. Stop: add your key first." >&2
  exit 1
fi
cat > /etc/ssh/sshd_config.d/10-geora.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
CONF
sshd -t
systemctl reload ssh

step "3/6 Firewall: only 22, 80 and 443"
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable
# Docker publishes ports around ufw, so geora publishes only 80 and 443 itself (deploy/docker-compose.prod.yml).

step "4/6 fail2ban for SSH"
cat > /etc/fail2ban/jail.d/geora.local <<'CONF'
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
CONF
systemctl enable --now fail2ban
systemctl restart fail2ban

step "5/6 Docker"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
docker --version
docker compose version

step "6/6 The code in $APP_DIR and the secrets folder"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  git clone "$REPO_URL" "$APP_DIR"
fi
install -d -m 700 "$SECRETS_DIR"
echo
echo "Done. Next: deploy/README.md, section 3 (the settings file, the Vertex file, then deploy/deploy.sh)."
