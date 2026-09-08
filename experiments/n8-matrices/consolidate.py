"""Compact evidence for the findings synthesis; read existing reports only."""

import argparse
import gzip
import hashlib
import json
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build():
    paths = {
        "regime": "target/regime-v1/report.json.gz",
        "regime_protocol": "analysis/regime-v1.json",
        "regime_export_manifest": "target/regime-v1/parquet/manifest.json",
        "granularity": "docs/sweeps/n8-granularity-v1/report.json",
        "granularity_verification": "docs/sweeps/n8-granularity-v1/verification.json",
        "matrices": "docs/sweeps/n8-matrices-v1/report.json",
        "matrices_verification": "docs/sweeps/n8-matrices-v1/verification.json",
    }
    sources = {k: read(ROOT / name) for k, name in paths.items()}
    for name in ["granularity", "matrices"]:
        receipt = sources[name + "_verification"]
        if (
            not receipt["exact_report_replay"]
            or sha(ROOT / paths[name]) != receipt["report_sha256"]
        ):
            raise ValueError("unverified small-panel report")
    regime = sources["regime"]
    robust = []
    for name, modes in sorted(regime["regimes"].items()):
        for mode, row in sorted(modes.items()):
            if row.get("robust"):
                b = row["bootstrap"]
                robust.append(
                    {
                        "stratum": name,
                        "mode": mode,
                        "parameter": row["parameter"],
                        "mean_ratio": statistics.fmean(b["ratios"]),
                        "worst_ratio": max(b["ratios"]),
                        "maximum_simultaneous_upper": max(b["upper"]),
                        "cells": len(b["ratios"]),
                    }
                )
    older = [
        "small-v1/witnesses",
        "small-v1/parameters",
        "tiny-exemplars-v1",
        "edge-ensemble-v1",
        "allocation-bound-v1",
        "unsplittable-oracle-v1",
        "joint-maximum-v1",
        "maximum-holdout-v1",
        "failure-demand-placement-v1",
    ]
    hashes = {name: sha(ROOT / name) for name in paths.values()}
    hashes.update(
        {
            f"docs/sweeps/{name}/README.md": sha(ROOT / f"docs/sweeps/{name}/README.md")
            for name in older
        }
    )
    return {
        "version": 1,
        "date": "2026-09-25",
        "source_sha256": hashes,
        "extractor_sha256": sha(Path(__file__)),
        "semantics": "No pooled estimator across studies. Regime uses its previously verified archived report; full campaign verification is not rerun. Small-panel reports match exact-replay receipts. Older claims cite source write-ups, not newly recomputed models.",
        "regime": {
            "strata": len(regime["regimes"]),
            "classification_counts": {
                mode: dict(
                    sorted(
                        Counter(
                            r[mode]["classification"]
                            for r in regime["regimes"].values()
                        ).items()
                    )
                )
                for mode in ["selected", "anchor"]
            },
            "robust_regions": robust,
            "feature_rmse": {
                k: v["heldout_lineage_rmse"]
                for k, v in regime["feature_comparisons"].items()
            },
        },
        "n8_granularity": {
            "coverage": sources["granularity"]["coverage"],
            "groups": sources["granularity"]["by_family_skew_count"],
        },
        "n8_matrices": {
            "coverage": sources["matrices"]["coverage"],
            "groups": sources["matrices"]["by_family_traffic_count"],
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = (
        json.dumps(build(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode()
    if args.check:
        if args.output.read_bytes() != raw:
            raise ValueError("evidence replay differs")
        print("Exact synthesis evidence replay passed.")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as stream:
            stream.write(raw)
