#!/usr/bin/env bash
# Run the local workspace against the existing development infrastructure.
set -euo pipefail
cd "$(dirname "$0")/.."
export DAP_QWEN_ROOT="${DAP_QWEN_ROOT:-$HOME/.local/share/deep-agent-platform/qwen3}"
export DAP_API_ORIGIN=http://127.0.0.1:28000
pids=()
stop_workspace() {
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait || true
}
trap stop_workspace EXIT
trap 'exit 0' TERM INT
"$DAP_QWEN_ROOT/.venv/bin/python" -m uvicorn apps.retrieval.main:app --host 127.0.0.1 --port 39141 &
pids+=($!)
.venv/bin/python -m uvicorn apps.api.main:app --host 127.0.0.1 --port 28000 &
pids+=($!)
.venv/bin/python -m apps.agent_worker.main &
pids+=($!)
(cd apps/web && exec node_modules/.bin/next dev --hostname 127.0.0.1 --port 23000) &
pids+=($!)
wait -n
