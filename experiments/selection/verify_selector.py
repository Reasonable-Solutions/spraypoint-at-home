"""Bounded differential and timing checks without touching the running campaign."""

import argparse
import json
import time
from pathlib import Path

import profile_selector
import selector

original = selector.original


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.campaign.resolve()
    config, catalog = original.frozen(out, out / "bin/spraypoint-experiments")
    args.output.mkdir(parents=True, exist_ok=False)
    jobs = profile_selector.panel(config, catalog, 256)
    timings = []
    for order in [["reference", "cold"], ["warm", "reference"], ["reference", "warm"]]:
        rows = {}
        for mode in order:
            original.measurement_summary.cache_clear()
            start = time.monotonic()
            if mode == "reference":
                value = profile_selector.reference(out, jobs)
            else:
                store = selector.Store(out, args.output / "panel.sqlite")
                try:
                    value = store.rows(jobs)
                finally:
                    store.close()
            timings.append({"mode": mode, "seconds": time.monotonic() - start})
            rows[mode] = value
        if original.encoded(rows[order[0]]) != original.encoded(rows[order[1]]):
            raise ValueError("panel comparison bytes differ")
        print(json.dumps({"panel_equal": True, "timings": timings[-2:]}), flush=True)
    # A complete stratum: selection, eligibility, tie breaking and discovery digest.
    subset = {
        k: r
        for k, r in catalog.items()
        if r["n"] == 16 and r["degree"] == 3 and r["family"] == "long-switch"
    }
    start = time.monotonic()
    original.measurement_summary.cache_clear()
    reference = original.selection(out, config, subset)
    reference_seconds = time.monotonic() - start
    original.write(args.output / "reference-stratum.json", reference)
    checks = []
    for workers in [1, 2]:
        start = time.monotonic()
        actual, evidence = selector.select(
            out, config, subset, args.output / "stratum.sqlite", workers
        )
        if original.encoded(actual) != original.encoded(reference):
            raise ValueError("complete stratum selection bytes differ")
        checks.append(
            {
                "workers": workers,
                "seconds": time.monotonic() - start,
                "exact": True,
                "counts": evidence["counts"],
            }
        )
    report = {
        "version": 1,
        "sources": selector.identity(),
        "panel_jobs": len(jobs),
        "panel_timings": timings,
        "panel_byte_equal": True,
        "stratum_reference_seconds": reference_seconds,
        "stratum_checks": checks,
        "selection_digest": original.protocol.digest(reference),
    }
    original.write(args.output / "verification.json", report)
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
