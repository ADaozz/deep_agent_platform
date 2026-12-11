#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="/home/neo/project/deep_agent_platform"
DATA_DIR="$REPO_ROOT/.platform/data"
SECRETS_DIR="$REPO_ROOT/.platform/secrets"
LOCAL_BIN="$HOME/.local/bin"
USER_SYSTEMD_DIR="$HOME/.config/systemd/user"

mkdir -p "$DATA_DIR"/{postgres,minio,redis,openbao,temporal} "$SECRETS_DIR" "$LOCAL_BIN" "$USER_SYSTEMD_DIR"
chmod 700 "$SECRETS_DIR"

echo "=== 1. Install OpenBao binary (if missing) ==="
if [ ! -x "$LOCAL_BIN/bao" ]; then
  BAO_URL=$(curl -fsSL https://api.github.com/repos/openbao/openbao/releases/latest | python3 -c "import json,sys; d=json.load(sys.stdin); print(next(a['browser_download_url'] for a in d['assets'] if 'linux' in a['name'].lower() and ('amd64' in a['name'].lower() or 'x86_64' in a['name'].lower()) and a['name'].endswith('.tar.gz')))")
  echo "Downloading OpenBao from ${BAO_URL}..."
  curl -fsSL "$BAO_URL" | tar -xz -C "$LOCAL_BIN" bao
  chmod +x "$LOCAL_BIN/bao"
fi
"$LOCAL_BIN/bao" version

echo "=== 2. Install Temporal CLI binary (if missing) ==="
if [ ! -x "$LOCAL_BIN/temporal" ]; then
  echo "Downloading Temporal CLI..."
  curl -fsSL "https://temporal.download/cli/archive/latest?platform=linux&arch=amd64" | tar -xz -C "$LOCAL_BIN" temporal
  chmod +x "$LOCAL_BIN/temporal"
fi
"$LOCAL_BIN/temporal" --version

echo "=== 3. Build PostgreSQL 17 + pgvector image ==="
docker build --network=host -t deep-agent-platform/postgres:17-pgvector "$REPO_ROOT/infrastructure/postgres"

echo "=== 4. Install and enable systemctl --user persistent units ==="
cp "$REPO_ROOT/infrastructure/systemd/"*.service "$USER_SYSTEMD_DIR/"
cp "$REPO_ROOT/infrastructure/systemd/"*.target "$USER_SYSTEMD_DIR/"
systemctl --user daemon-reload

for unit in \
  deep-agent-platform-postgres.service \
  deep-agent-platform-minio.service \
  deep-agent-platform-redis.service \
  deep-agent-platform-openbao.service \
  deep-agent-platform-temporal.service \
  deep-agent-platform-infra.target; do
  systemctl --user enable "$unit"
done

systemctl --user start deep-agent-platform-infra.target

echo "=== 5. Wait for PostgreSQL 17 + pgvector ==="
for _ in $(seq 1 30); do
  if docker exec dap-postgres pg_isready -U dap_admin -d deep_agent_platform >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
docker exec dap-postgres psql -U dap_admin -d deep_agent_platform -c "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pgcrypto');"

echo "=== 6. Initialize & Unseal OpenBao ==="
export BAO_ADDR="http://127.0.0.1:28200"
for _ in $(seq 1 20); do
  if curl -s "$BAO_ADDR/v1/sys/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

INIT_FILE="$SECRETS_DIR/openbao-init.json"
INIT_STATE=$(curl -s "$BAO_ADDR/v1/sys/init" | python3 -c "import json,sys; print(json.load(sys.stdin).get('initialized', False))")
if [ "$INIT_STATE" = "False" ]; then
  "$LOCAL_BIN/bao" operator init -key-shares=1 -key-threshold=1 -format=json > "$INIT_FILE"
  chmod 600 "$INIT_FILE"
fi

if [ -f "$INIT_FILE" ]; then
  SEALED=$(curl -s "$BAO_ADDR/v1/sys/seal-status" | python3 -c "import json,sys; print(json.load(sys.stdin).get('sealed', True))")
  if [ "$SEALED" = "True" ]; then
    UNSEAL_KEY=$(python3 -c "import json; print(json.load(open('$INIT_FILE'))['unseal_keys_b64'][0])")
    "$LOCAL_BIN/bao" operator unseal "$UNSEAL_KEY" >/dev/null
  fi
  ROOT_TOKEN=$(python3 -c "import json; print(json.load(open('$INIT_FILE'))['root_token'])")
  export BAO_TOKEN="$ROOT_TOKEN"
  "$LOCAL_BIN/bao" secrets list -format=json | grep -q '"secret/"' || "$LOCAL_BIN/bao" secrets enable -path=secret kv-v2
  "$LOCAL_BIN/bao" secrets list -format=json | grep -q '"transit/"' || "$LOCAL_BIN/bao" secrets enable transit
fi

echo "=== 7. Ensure MinIO bucket dap-objects exists ==="
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:29000/minio/health/live >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
docker run --rm --network=host --entrypoint /bin/sh minio/mc:RELEASE.2024-09-22T00-34-01Z \
  -c "mc alias set dap http://127.0.0.1:29000 dap_minio dap_minio_dev_pass >/dev/null && mc mb --ignore-existing dap/dap-objects >/dev/null"

echo "=== 8. Run healthcheck ==="
bash "$REPO_ROOT/infrastructure/scripts/healthcheck-infra.sh"
