#!/usr/bin/env bash
# Linux rootless OCI smoke test. Build a disposable rootfs from just two system binaries.
set -euo pipefail
if (( EUID == 0 )); then
  echo "Run as a non-root user" >&2
  exit 1
fi
bundle=$(mktemp -d)
trap 'rm -rf -- "$bundle"' EXIT
cd "$bundle"
mkdir -p rootfs/{usr/bin,tmp}
runc spec --rootless
for binary in /usr/bin/{bwrap,echo}; do
  cp --parents "$binary" rootfs
  while read -r library; do
    cp -L --parents "$library" rootfs
  done < <(ldd "$binary" | awk '$2 == "=>" && $3 ~ /^\// { print $3 } $1 ~ /^\// { print $1 }')
done
python3 - <<'PY'
import json
from pathlib import Path

path = Path("config.json")
spec = json.loads(path.read_text())
proc = spec["process"]
proc["terminal"] = False
# Mapping namespace root into a nested user namespace requires SETFCAP in the parent.
proc["capabilities"] = {key: ["CAP_SETFCAP"] for key in ("bounding", "effective", "permitted")}
proc["args"] = ["/usr/bin/bwrap", "--unshare-all"]
for directory in ("/usr", "/lib", "/lib64"):
    if Path("rootfs" + directory).exists():
        proc["args"].extend(["--ro-bind", directory, directory])
proc["args"].extend(["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                     "--", "/usr/bin/echo", "OCI_CONTAINER_BWRAP_OK"])
namespaces = spec["linux"]["namespaces"]
if not any(ns["type"] == "network" for ns in namespaces):
    namespaces.append({"type": "network"})
spec["mounts"] = [m for m in spec["mounts"] if not m["destination"].startswith("/sys")]
path.write_text(json.dumps(spec))
PY
runc --root "$bundle/state" run phase0
