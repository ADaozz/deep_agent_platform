"""Measure projection of ordered Level-1 step starts and finishes, without I/O."""

import argparse
import statistics
import time

from packages.contracts.runtime import PresentationEvent, PresentationEventType
from packages.runtime_adapter.event_projector import project_run_trace


def events_for(count):
    for i in range(count):
        for n, active in enumerate([True, False]):
            sequence = i * 2 + n + 1
            yield PresentationEvent(
                str(sequence), sequence, "1.0", "tenant", "conversation", "branch", "run",
                PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                {"step_id": f"step_{i}", "summary": "正在读取文件" if active else "已读取文件", "active": active},
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, nargs="+", default=[25, 250, 2500, 5000])
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    for size in args.steps:
        events = list(events_for(size))
        samples = []
        for _ in range(1 + args.repeats):
            start = time.perf_counter()
            trace = project_run_trace(events)
            samples.append((time.perf_counter() - start) * 1000)
            assert len(trace) == size
            assert all(not item["active"] and item["sequence"] == i * 2 + 1 and item["summary"] == "已读取文件"
                       for i, item in enumerate(trace))
        print(f"steps={size} median_ms={statistics.median(samples[1:]):.3f} samples={[round(x,3) for x in samples[1:]]}")


if __name__ == "__main__":
    main()
