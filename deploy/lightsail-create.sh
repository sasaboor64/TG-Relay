#!/usr/bin/env bash
# Create a fresh Lightsail instance for the relay (run on YOUR machine, needs AWS CLI v2
# configured with an account that can use Lightsail).
#
#   bash deploy/lightsail-create.sh [instance-name] [region] [bundle]
#
# Defaults: tg-relay, us-east-1, nano_3_0 (512 MB, cheapest; plenty with the swap file).
set -euo pipefail

NAME=${1:-tg-relay}
REGION=${2:-us-east-1}
BUNDLE=${3:-nano_3_0}
KEY_NAME="${NAME}-key"
KEY_FILE="$HOME/.ssh/${KEY_NAME}.pem"
AZ="${REGION}a"
LS=(aws lightsail --region "$REGION")

if [[ ! -f "$KEY_FILE" ]]; then
  echo "==> Creating SSH key pair $KEY_NAME -> $KEY_FILE"
  mkdir -p ~/.ssh
  "${LS[@]}" create-key-pair --key-pair-name "$KEY_NAME" \
    --query privateKeyBase64 --output text > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
fi

echo "==> Creating instance $NAME ($BUNDLE, Ubuntu 24.04, $AZ)"
"${LS[@]}" create-instances \
  --instance-names "$NAME" \
  --availability-zone "$AZ" \
  --blueprint-id ubuntu_24_04 \
  --bundle-id "$BUNDLE" \
  --key-pair-name "$KEY_NAME" \
  --tags key=app,value=tg-relay >/dev/null

echo "==> Waiting for instance to run"
until [[ "$("${LS[@]}" get-instance-state --instance-name "$NAME" --query state.name --output text)" == running ]]; do
  sleep 5
done

echo "==> Static IP"
"${LS[@]}" allocate-static-ip --static-ip-name "${NAME}-ip" >/dev/null 2>&1 || true
"${LS[@]}" attach-static-ip --static-ip-name "${NAME}-ip" --instance-name "$NAME" >/dev/null
IP=$("${LS[@]}" get-static-ip --static-ip-name "${NAME}-ip" --query staticIp.ipAddress --output text)

# The relay only makes outbound connections: close everything except SSH.
echo "==> Firewall: SSH only"
"${LS[@]}" put-instance-public-ports --instance-name "$NAME" \
  --port-infos fromPort=22,toPort=22,protocol=tcp >/dev/null

echo "==> Automatic daily snapshots"
"${LS[@]}" enable-add-on --resource-name "$NAME" \
  --add-on-request 'addOnType=AutoSnapshot,autoSnapshotAddOnRequest={snapshotTimeOfDay=06:00}' \
  >/dev/null || echo "   (auto snapshots not enabled; optional)"

cat <<EOF

Instance ready: $NAME  ip=$IP
SSH:     ssh -i $KEY_FILE ubuntu@$IP
Deploy:  bash deploy/push.sh ubuntu@$IP $KEY_FILE
EOF
