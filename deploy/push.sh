#!/usr/bin/env bash
# Copy this checkout to the server and run the installer (first deploy and every update).
#
#   bash deploy/push.sh ubuntu@<ip> [path/to/key.pem]
set -euo pipefail
HOST=${1:?usage: push.sh user@host [key.pem]}
KEY=${2:-}
SSH=(ssh -o StrictHostKeyChecking=accept-new)
[[ -n "$KEY" ]] && SSH+=(-i "$KEY")
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> Waiting for SSH on $HOST"
until "${SSH[@]}" -o ConnectTimeout=5 "$HOST" true 2>/dev/null; do sleep 5; done
# Fresh Ubuntu images run apt on first boot; wait for cloud-init to finish.
"${SSH[@]}" "$HOST" 'cloud-init status --wait >/dev/null 2>&1 || true'

echo "==> Uploading code"
rsync -az --delete -e "${SSH[*]}" \
  --exclude '.git' --exclude '.env' --exclude 'data/' --exclude 'venv/' --exclude '.venv/' \
  --exclude '__pycache__' --exclude '*.session*' --exclude '.pytest_cache' \
  "$ROOT/" "$HOST:~/tg-relay-src/"

echo "==> Installing"
"${SSH[@]}" -t "$HOST" 'sudo bash ~/tg-relay-src/deploy/bootstrap.sh'
