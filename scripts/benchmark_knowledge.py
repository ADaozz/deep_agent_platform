"""Benchmark full file ingestion and scoped retrieval on disposable local backing services."""

import argparse
import random
import statistics
from time import perf_counter

from tests.integration.test_workspace_lists import workspace


def document(size, varied):
    segment = "岛屿观测台记录降雨量和湿度。"
    if not varied:
        return (segment * 50 + "\n") * size
    rng = random.Random(793)
    samples = [f"{segment}{i:04d}" for i in range(1000)]
    return "".join("".join(rng.choices(samples, k=40)) + "\n" for _ in range(size))


def elapsed(times, label, op, *args, **kwargs):
    begin = perf_counter()
    result = op(*args, **kwargs)
    times.setdefault(label, []).append((perf_counter() - begin) * 1000)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=2000)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    print(vars(args))
    for varied in (False, True):
        times = {}
        content = document(args.size, varied)
        assert len(content.encode()) > 1024 * 1024, "Use a larger sample for line-addressed Markdown"
        for sample in range(args.repeats + 1):
            with workspace() as (client, _db, ctx, ws):
                index = client.app.state.container.knowledge_service.index
                space = client.post("/api/v1/knowledge/spaces", json={"name": "观测"}).raise_for_status().json()["space_id"]
                url = f"/api/v1/knowledge/spaces/{space}"
                token = f"END-{sample:04d}"
                payload = (content + "## 附录\n" + token + " 文末证据").encode()
                uploaded = elapsed(times, "ingest", client.post, url + "/uploads", data={"workspace_id": ws},
                                   files={"file": ("long.md", payload)}).raise_for_status().json()
                doc, = client.get(url + "/files").raise_for_status().json()
                assert doc["state"] == "ready" and doc["chunks"] == args.size + 2
                assert doc["file_id"] == uploaded["file_id"]
                hit, = elapsed(times, "literal", index.passages, ctx, space, exact=token)
                assert hit["location"] == f"附录 · 行 {args.size + 2}"
                around = elapsed(times, "anchor", index.passages, ctx, space, anchor=hit["source_id"])
                assert len(around) == 3 and around[-1] == hit
                ranked = elapsed(times, "rank", index.unembedded_candidates, ctx, space, [token.lower(), "降雨量"])
                assert ranked[0] == hit
        print("varied" if varied else "repeated", len(payload), "bytes")
        for name, samples in times.items():
            print(name, f"median_ms={statistics.median(samples[1:]):.3f}",
                  f"samples_ms={[round(t, 3) for t in samples[1:]]}")


if __name__ == "__main__":
    main()
