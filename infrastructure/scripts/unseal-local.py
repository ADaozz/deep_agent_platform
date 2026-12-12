"""Single-user development only. Never install this local key arrangement in production."""

import json
import time
from http.client import HTTPConnection
from pathlib import Path

key_file = Path.home() / ".local/share/deep-agent-platform/config/openbao-init.json"


def request(path, data=None):
    client = HTTPConnection("127.0.0.1", 28200, timeout=60)
    try:
        client.request("GET" if data is None else "PUT", "/v1/sys/" + path, None if data is None else json.dumps(data))
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"OpenBao {path} returned {response.status}")
        return json.load(response)
    finally:
        client.close()


for _ in range(60):
    try:
        state = request("seal-status")
        break
    except ConnectionError:
        time.sleep(0.5)
else:
    raise RuntimeError("OpenBao did not start")

if not state["initialized"]:
    with key_file.open("x", encoding="utf-8") as out:
        key_file.chmod(0o600)
        json.dump(request("init", {"secret_shares": 1, "secret_threshold": 1}), out)
if state["sealed"]:
    key = json.loads(key_file.read_text())["keys_base64"][0]
    if request("unseal", {"key": key})["sealed"]:
        raise RuntimeError("OpenBao remains sealed")
