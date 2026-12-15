"""Keep the acceptance totals tied to the evidence rows."""

import re
from collections import Counter
from pathlib import Path


def test_requirement_traceability_summary_matches_each_unique_row():
    report = (Path(__file__).resolve().parents[2] / "docs/product/requirement-traceability-matrix.md").read_text()
    rows = [line.split("|") for line in report.splitlines() if re.match(r"\| [A-Z]+-\d+ ", line)]
    summary = {s: int(n) for s, n in re.findall(r"^\| ([A-Z]+) \| (\d+) \|$", report, re.MULTILINE)}
    assert len(rows) == len({r[1].strip() for r in rows}) > 0
    assert Counter(r[7].strip() for r in rows) == Counter(summary)
    assert f"| **合计** | **{len(rows)}** |" in report
