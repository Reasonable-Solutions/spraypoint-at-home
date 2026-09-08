"""Read-only, bounded profiling of the original selection loop (no campaign writes)."""

import argparse
import cProfile
import io
import itertools
import json
import pstats
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import regime_campaign as original


def panel(config, catalog, count):
    jobs = []
    for n in [16, 64, 256]:
        key = next(
            k
            for k, r in sorted(catalog.items())
            if r["status"] == "generated"
            and r["cohort"] == "discovery"
            and r["n"] == n
            and r["degree"] == 6
            and r["family"] == "long-switch"
        )
        jobs.extend(
            itertools.islice(
                (
                    j
                    for j in original.jobs(config, {key: catalog[key]}, "discovery")
                    if j["routing"] == "spraypoint"
                ),
                count,
            )
        )
    return jobs


def reference(out, jobs):
    rows = []
    for job in jobs:
        a = original.expanded(out, original.get_job(out, job))
        b = original.expanded(out, original.get_job(out, original.baseline_job(job)))
        rows.append(
            {
                "cohort": "discovery",
                "parameter": job["parameter"],
                "state": job["state"],
                "ratios": original.stats.comparison(a, b),
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-graph", type=int, default=256)
    args = parser.parse_args()
    config, catalog = original.frozen(
        args.campaign, args.campaign / "bin/spraypoint-experiments"
    )
    jobs = panel(config, catalog, args.per_graph)
    original.measurement_summary.cache_clear()
    profiler = cProfile.Profile()
    start = time.monotonic()
    rows = profiler.runcall(reference, args.campaign, jobs)
    elapsed = time.monotonic() - start
    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(30)
    report = {
        "version": 1,
        "jobs": len(jobs),
        "seconds_profiled": elapsed,
        "cache": original.measurement_summary.cache_info()._asdict(),
        "profile": stream.getvalue(),
        "rows_digest": original.protocol.digest(rows),
    }
    args.output.mkdir(parents=True, exist_ok=False)
    original.write(args.output / "report.json", report)
    original.write(args.output / "panel.json.gz", {"jobs": jobs, "rows": rows})
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
