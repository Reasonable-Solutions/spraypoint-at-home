"""Read-only, post-hoc n8/d4 control analysis; never calculate routes or traffic."""

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STRATA = ["n8-d4-long-switch", "n8-d4-short-switch"]
PROFILES = ["primary", "uniform", "derangement", "sixteen", "elephant80"]
STATES = ["intact", "edge-after", "node-before", "node-after"]
KEY = ("graph", "state", "routing_seed", "workload", "profile")
METRICS = ("hash_ratio", "reference_ratio", "expected_ratio")


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def summary(values):
    return {
        "count": len(values),
        "mean": statistics.fmean(values) if values else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "below_one": sum(v < 1 - 1e-9 for v in values),
    }


def validate(rows):
    seen = set()
    for row in rows:
        key = tuple(row[k] for k in KEY)
        if key in seen:
            raise ValueError("duplicate measurement cell")
        seen.add(key)
        if row["profile"] not in PROFILES or row["state"] not in STATES:
            raise ValueError("unexpected profile/state")
        values = [row[k] for k in METRICS]
        if row["status"] == "supported":
            if any(v is None or not math.isfinite(v) or v <= 0 for v in values):
                raise ValueError("invalid supported ratio")
        elif any(v is not None for v in values):
            raise ValueError("unsupported row has ratios")


def aggregate(rows, dimensions):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in dimensions)].append(row)
    result = []
    for key, group in sorted(groups.items()):
        supported = [r for r in group if r["status"] == "supported"]
        result.append(
            dict(zip(dimensions, key))
            | {
                "requested_rows": len(group),
                "supported_rows": len(supported),
                "graph_slots": sorted({r["graph"] for r in group}),
                "parent_shapes": sorted({r["shape"] for r in group}),
                "heldout_eligible_slots": sorted(
                    {r["graph"] for r in group if r["heldout_eligible"]}
                ),
                **{k: summary([r[k] for r in supported]) for k in METRICS},
            }
        )
    return result


def contrasts(rows):
    """Pair experimental indices, not identical demands across profiles."""
    primary = {
        tuple(r[k] for k in KEY[:-1]): r for r in rows if r["profile"] == "primary"
    }
    groups = defaultdict(list)
    for row in rows:
        if row["profile"] == "primary":
            continue
        other = primary.get(tuple(row[k] for k in KEY[:-1]))
        if other is None:
            raise ValueError("missing matched primary cell")
        groups[(row["stratum"], row["profile"], row["state"])].append((other, row))
    return [
        {
            "stratum": k[0],
            "profile": k[1],
            "state": k[2],
            "requested_pairs": len(pairs),
            "supported_pairs": len(
                valid := [
                    (a, b)
                    for a, b in pairs
                    if a["status"] == b["status"] == "supported"
                ]
            ),
            "mean_hash_ratio_change": statistics.fmean(
                b["hash_ratio"] - a["hash_ratio"] for a, b in valid
            )
            if valid
            else None,
            "primary_win_control_loss": sum(
                a["hash_ratio"] < 1 - 1e-9 and b["hash_ratio"] > 1 + 1e-9
                for a, b in valid
            ),
        }
        for k, pairs in sorted(groups.items())
    ]


def load(campaign):
    import pyarrow.parquet as pq

    manifest_path = campaign / "parquet/manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    hashes = {"parquet/manifest.json": sha(manifest_path)}
    rows = []
    for name in ["surface", "controls"]:
        path = campaign / "parquet" / f"{name}.parquet"
        digest = sha(path)
        if digest != manifest["files"][path.name]["sha256"]:
            raise ValueError("Parquet checksum mismatch")
        hashes[str(path.relative_to(campaign))] = digest
        rows.extend(
            pq.read_table(
                path,
                filters=[
                    ("stratum", "in", STRATA),
                    ("cohort", "=", "validation"),
                    ("routing", "=", "spraypoint"),
                    ("parameter", "=", "p2-h2-l1"),
                ],
                use_threads=False,
            ).to_pylist()
        )
    rows.sort(key=lambda r: tuple(r[k] for k in KEY))
    validate(rows)
    # Frozen panel coverage, including failures: 8 slots × 4 states × 4 routing
    # seeds × 4 workloads × 5 profiles. Do not silently summarize a partial panel.
    expected = {(s, p, t) for s in STRATA for p in PROFILES for t in STATES}
    groups = aggregate(rows, ("stratum", "profile", "state"))
    if {(g["stratum"], g["profile"], g["state"]) for g in groups} != expected or any(
        g["requested_rows"] != 64 for g in groups
    ):
        raise ValueError("incomplete frozen panel")
    return rows, hashes, manifest


def replay(campaign, rows):
    """Recalculate ratios from saved peaks; no route/flow simulation."""
    sys.path.insert(0, str(ROOT / "analysis"))
    import regime_campaign as c
    import regime_statistics as stats

    catalog_path = campaign / "catalog.json.gz"
    catalog = c.read(catalog_path)
    artifacts = {"catalog.json.gz": sha(catalog_path)}
    jobs = {}
    for row in rows:
        job = {
            k: row[k]
            for k in (
                "cohort",
                "graph",
                "parameter",
                "profile",
                "routing",
                "state",
                "stratum",
            )
        }
        job |= {"params": [2, 2, 1], "routing_seed": int(row["routing_seed"])}
        key = encoded(job)
        if key not in jobs:
            results = []
            for request in [job, c.baseline_job(job)]:
                path = c.job_path(campaign, request)
                stored = c.get_job(campaign, request)
                for source in [
                    path,
                    *(
                        [campaign / stored["measurement"]]
                        if stored["status"] == "supported"
                        else []
                    ),
                ]:
                    relative = str(source.relative_to(campaign))
                    if relative not in artifacts:
                        artifacts[relative] = sha(source)
                results.append(c.expanded(campaign, stored))
            jobs[key] = (results[0]["status"], stats.comparison(*results))
        status, ratios = jobs[key]
        spec = catalog[row["graph"]]
        if status != row["status"] or any(
            row[k] != spec[k] for k in ("lineage", "shape", "heldout_eligible")
        ):
            raise ValueError("archive metadata differs")
        if ratios is not None:
            ratio = ratios[row["workload"]]
            expected = (
                ratio["ratios"]["hash"],
                ratio["ratios"]["independent"],
                ratio["expected_ratio"],
            )
            if tuple(row[k] for k in METRICS) != expected:
                raise ValueError("archive ratio replay differs")
    return {
        "jobs": len(jobs),
        "rows": len(rows),
        "exact_ratio_replay": True,
        "artifact_sha256": artifacts,
    }


def run(campaign):
    rows, hashes, manifest = load(campaign)
    checked = replay(campaign, rows)
    return {
        "version": 1,
        "parameter": [2, 2, 1],
        "cohort": "validation",
        "interpretation": "Post-hoc descriptive panel; graph slots are not independent shapes. Ratios are SprayPoint/SPF-ECMP means of 128 per-draw maximum directional utilizations. Summaries equally weight cells, not shapes. Shape labels refer to intact parents, including after failures. No confidence or robustness claim.",
        "missing_traffic_models": ["all-pairs", "hub"],
        "new_routing_or_traffic_runs": 0,
        "source_manifest": manifest,
        "source_sha256": hashes,
        "analysis_sha256": sha(Path(__file__)),
        "archive_replay": checked,
        "coverage": {
            "rows": len(rows),
            "graph_slots": sorted({r["graph"] for r in rows}),
            "parent_shapes": sorted({r["shape"] for r in rows}),
            "heldout_eligible_slots": sorted(
                {r["graph"] for r in rows if r["heldout_eligible"]}
            ),
        },
        "by_family_profile_state": aggregate(rows, ("stratum", "profile", "state")),
        "by_parent_shape_profile_state": aggregate(rows, ("shape", "profile", "state")),
        "matched_profile_contrasts": contrasts(rows),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = run(args.campaign)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as stream:
        stream.write(encoded(report))
    print(
        json.dumps(
            {
                "coverage": report["coverage"],
                "report_sha256": sha(args.output),
                "exact_archive_replay": True,
            }
        )
    )
