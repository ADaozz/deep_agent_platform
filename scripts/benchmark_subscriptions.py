"""Measure group-list latency in one Uvicorn process with real idle SSE connections."""

import argparse
import statistics
import time
from contextlib import ExitStack

import httpx

from apps.api.main import create_app
from tests.integration.live_api import live_api
from tests.integration.test_knowledge import login


def measure(client, count, repeats):
    samples = []
    for _ in range(repeats):
        begin = time.perf_counter()
        groups = client.get("/api/v1/groups").raise_for_status().json()
        samples.append(round((time.perf_counter() - begin) * 1000, 2))
        assert len(groups) == 1 and groups[0]["name"] == "订阅"
    print(f"streams={count} median_ms={statistics.median(samples)} samples_ms={samples}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connections", type=int, default=40)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    with live_api(create_app()) as origin, httpx.Client(base_url=origin, timeout=45) as client, ExitStack() as channels:
        login(client)
        group = client.post("/api/v1/groups", json={"name": "订阅"}).raise_for_status().json()
        path = f"/api/v1/groups/{group['group_id']}/events"
        for _ in range(3):
            client.get("/api/v1/groups").raise_for_status()
        measure(client, 0, args.repeats)
        for _ in range(args.connections):
            stream = channels.enter_context(client.stream("GET", path))
            stream.raise_for_status()
            lines = stream.iter_lines()
            assert next(lines) == "event: connected"
            assert next(lines).startswith("data:")
            channels.callback(lines.close)
        time.sleep(0.1)
        measure(client, args.connections, args.repeats)


if __name__ == "__main__":
    main()
