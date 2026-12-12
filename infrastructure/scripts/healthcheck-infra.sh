#!/usr/bin/env bash
set -euo pipefail

if systemctl --user cat deep-agent-platform-s3.service >/dev/null 2>&1; then
  cd "$(dirname "$0")/../.."
  export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
  exec .venv/bin/python infrastructure/scripts/check-native.py
fi

echo "=== systemd --user unit status ==="
for unit in \
  deep-agent-platform-postgres.service \
  deep-agent-platform-minio.service \
  deep-agent-platform-redis.service \
  deep-agent-platform-openbao.service \
  deep-agent-platform-temporal.service; do
  printf "%-40s : %s (%s)\n" \
    "$unit" \
    "$(systemctl --user is-active "$unit" || true)" \
    "$(systemctl --user is-enabled "$unit" || true)"
done

echo "=== Service endpoint probes ==="
docker exec dap-postgres pg_isready -U dap_admin -d deep_agent_platform
redis-cli -h 127.0.0.1 -p 26379 ping | grep -q PONG && echo "Redis 7 (127.0.0.1:26379): PONG"
curl -fsS http://127.0.0.1:29000/minio/health/live && echo "MinIO S3 (127.0.0.1:29000): LIVE"
curl -fsS http://127.0.0.1:28200/v1/sys/health >/dev/null && echo "OpenBao Vault (127.0.0.1:28200): UNSEALED & ACTIVE"
python3 -c "import socket; s=socket.create_connection(('127.0.0.1', 27233), timeout=3); s.close(); print('Temporal gRPC (127.0.0.1:27233): OPEN')"
