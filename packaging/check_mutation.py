#!/usr/bin/env python3
"""Validate mutmut stats against a versioned baseline and write a summary."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED_FIELDS = ("killed", "survived", "total", "no_tests", "timeout")


def load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ERROR: cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"ERROR: {path} must contain a JSON object")
    return data


def mutation_score(stats: dict) -> float:
    total = int(stats.get("total", 0) or 0)
    if total <= 0:
        return 0.0
    return 100.0 * int(stats.get("killed", 0) or 0) / total


def summarize(stats: dict, baseline: dict | None, max_drop: float) -> tuple[bool, str]:
    total = int(stats.get("total", 0) or 0)
    killed = int(stats.get("killed", 0) or 0)
    survived = int(stats.get("survived", 0) or 0)
    no_tests = int(stats.get("no_tests", 0) or 0)
    timeout = int(stats.get("timeout", 0) or 0)
    score = mutation_score(stats)
    baseline_score = float(baseline.get("score", 0.0)) if baseline else 0.0
    delta = score - baseline_score
    ok = score >= baseline_score - max_drop
    lines = [
        "## Mutation testing",
        "",
        "| Metric | Current | Baseline |",
        "|---|---:|---:|",
        f"| Total mutants | {total} | {baseline.get('total', '-') if baseline else '-'} |",
        f"| Killed | {killed} | {baseline.get('killed', '-') if baseline else '-'} |",
        f"| Survived | {survived} | {baseline.get('survived', '-') if baseline else '-'} |",
        f"| No tests | {no_tests} | {baseline.get('no_tests', '-') if baseline else '-'} |",
        f"| Timeout | {timeout} | {baseline.get('timeout', '-') if baseline else '-'} |",
        f"| Score | {score:.2f}% | {baseline_score:.2f}% |",
        f"| Delta | {delta:+.2f} pp | allowed drop: {max_drop:.2f} pp |",
        "",
        (
            "OK: mutation score meets the baseline."
            if ok
            else "FAIL: mutation score regressed below the baseline."
        ),
    ]
    return ok, "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stats", type=Path, help="mutmut-cicd-stats.json")
    parser.add_argument("--baseline", type=Path, default=Path("mutation-baseline.json"))
    parser.add_argument("--max-drop", type=float, default=0.5, help="Allowed score drop in points")
    parser.add_argument(
        "--summary", type=Path, default=None, help="Write the Markdown summary here"
    )
    args = parser.parse_args(argv)

    stats = load_json(args.stats)
    missing = [field for field in REQUIRED_FIELDS if field not in stats]
    if missing:
        print(f"ERROR: mutation stats missing fields: {', '.join(missing)}", file=sys.stderr)
        return 2
    baseline = load_json(args.baseline) if args.baseline.exists() else None
    ok, summary = summarize(stats, baseline, args.max_drop)
    print(summary, end="")
    if args.summary is not None:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(summary, encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
