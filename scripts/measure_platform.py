"""Count platform production sources in a commit or in the working tree, including new files."""

import argparse
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = {".ts", ".tsx", ".py", ".css", ".js", ".mjs"}
EXCLUDE = ("packages/deep_agent_core/", "apps/web/src/__tests__/", "apps/web/src/test/")


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def measure(ref: str | None) -> Counter:
    listing = ("ls-tree", "-rz", "--name-only", ref) if ref else ("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    totals: Counter = Counter()
    for name in git(*listing, "--", "apps", "packages").decode().split("\0"):
        path = ROOT / name
        if path.suffix not in EXTENSIONS or name.startswith(EXCLUDE) or (not ref and not path.is_file()):
            continue
        body = git("show", f"{ref}:{name}") if ref else path.read_bytes()
        lines = body.decode().splitlines()
        totals.update(files=1, lines=len(lines), nonblank=sum(bool(line.strip()) for line in lines), bytes=len(body))
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="4fc87cc", help="revision before changes")
    args = parser.parse_args()
    before, after = measure(args.base), measure(None)
    print(f"{'metric':12}{args.base:>14}{'workspace':>14}{'delta':>14}{'change':>10}")
    for field in before:
        delta = after[field] - before[field]
        print(f"{field:12}{before[field]:14,}{after[field]:14,}{delta:+14,}{delta/before[field]:+10.2%}")
    print(f"50% target = {before['lines'] // 2:,} lines")
