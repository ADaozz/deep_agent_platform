#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync --locked --python 3.12
uv run --no-sync python -m pytest -q tests/unit tests/contract

# An explicit URI must point at a disposable test database. Never remove a pre-existing container.
if [[ -z ${TEST_POSTGRES_URI:-} ]]; then
  password=$(openssl rand -hex 20)
  container=$(docker run -d --rm -e POSTGRES_PASSWORD="$password" -e POSTGRES_DB=phase0db \
    -p 127.0.0.1::5432 postgres:17)
  trap 'docker rm -f "$container" >/dev/null' EXIT
  for _ in {1..30}; do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -d phase0db >/dev/null; then
      break
    fi
    sleep 1
  done
  address=$(docker port "$container" 5432/tcp)
  export TEST_POSTGRES_URI="postgresql://postgres:$password@$address/phase0db"
fi
uv run --no-sync python -m pytest -q tests/integration/test_phase0_spikes.py
bash scripts/verify_oci_bwrap.sh
