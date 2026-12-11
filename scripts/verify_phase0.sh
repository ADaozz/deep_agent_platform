#!/usr/bin/env bash
set -euo pipefail

cd /home/neo/project/deep_agent_platform

echo "=== 1. Contract Tests ==="
uv run pytest tests/contract -v

echo "=== 2. Start Ephemeral PostgreSQL 17 Container ==="
docker rm -f phase0-pg17 >/dev/null 2>&1 || true
docker run -d --name phase0-pg17 \
  -e POSTGRES_PASSWORD=phase0pass \
  -e POSTGRES_DB=phase0db \
  -p 127.0.0.1:25432:5432 \
  docker.m.daocloud.io/library/postgres:17 >/dev/null

cleanup() {
  docker rm -f phase0-pg17 >/dev/null 2>&1 || true
}
trap cleanup EXIT

for _ in $(seq 1 30); do
  if docker exec phase0-pg17 pg_isready -U postgres -d phase0db >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "=== 3. Integration Spikes: PostgreSQL 17 PostgresSaver + Temporal SDK ==="
TEST_POSTGRES_URI="postgresql://postgres:phase0pass@127.0.0.1:25432/phase0db" \
  uv run pytest tests/integration -v

echo "=== 4. Bubblewrap inside OCI Container Verification ==="
docker run --rm --network=host \
  --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined \
  docker.m.daocloud.io/library/postgres:17 \
  bash -c 'DEBIAN_FRONTEND=noninteractive apt-get update -qq && apt-get install -y -qq bubblewrap >/dev/null && bwrap --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /bin /bin --proc /proc --dev /dev --tmpfs /tmp --unshare-user --unshare-pid -- /bin/echo OCI_CONTAINER_BWRAP_OK'
