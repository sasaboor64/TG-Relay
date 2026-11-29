#!/usr/bin/env bash
# Server-side install/upgrade. Run from the project checkout on the server:
#   sudo bash deploy/bootstrap.sh
# Idempotent: safe to re-run after every code update.
set -euo pipefail

APP_DIR=/opt/tg-relay
APP_USER=tgrelay
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }

echo "==> System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip rsync unattended-upgrades >/dev/null

# Small Lightsail plans have little RAM; a swap file keeps pip / Telethon comfortable.
if ! swapon --show | grep -q . && [[ ! -f /swapfile ]]; then
  echo "==> Adding 1G swap"
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Journald: cap disk usage so logs never fill the disk.
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=200M\n' > /etc/systemd/journald.conf.d/tg-relay.conf
systemctl restart systemd-journald

# Accurate clock matters for Telegram MTProto.
timedatectl set-ntp true || true

echo "==> App user and files"
id "$APP_USER" &>/dev/null || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR/data"
if [[ "$SRC_DIR" != "$APP_DIR" ]]; then
  rsync -a --delete \
    --exclude '.git' --exclude '.env' --exclude 'data/' --exclude 'venv/' \
    --exclude '__pycache__' --exclude '*.session*' \
    "$SRC_DIR/" "$APP_DIR/"
fi

if [[ ! -f "$APP_DIR/.env" ]]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  NEW_ENV=1
fi
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"
chmod 700 "$APP_DIR/data"

echo "==> Python venv"
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/venv"
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "==> systemd service"
install -m 644 "$APP_DIR/deploy/tg-relay.service" /etc/systemd/system/tg-relay.service
install -m 755 "$APP_DIR/deploy/relayctl" /usr/local/bin/relayctl
systemctl daemon-reload
systemctl enable tg-relay >/dev/null

if [[ -n "${NEW_ENV:-}" ]] || ! ls "$APP_DIR"/data/*.session &>/dev/null; then
  cat <<EOF

==================================================================
 Installed. Two one-time steps remain:
   1) sudo relayctl edit      # fill in your credentials
   2) sudo relayctl login     # Telegram login code (+ 2FA password)
 then:
      sudo relayctl check     # verify everything
      sudo relayctl start
==================================================================
EOF
else
  systemctl restart tg-relay
  sleep 3
  systemctl --no-pager --lines=15 status tg-relay || true
fi
