"""Bounded intact n8/d4 pair-skew × flow-count experiment, with immutable checkpoints."""

import argparse
import collections
import hashlib
import json
import statistics
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import regime_campaign as c
import regime_protocol as p
import regime_statistics as stats

COUNTS = [1, 4, 16, 64]
SKEWS = ["uniform", "pair80"]
STRATA = ["n8-d4-long-switch", "n8-d4-short-switch"]
OVERLAP = {
    ("uniform", 4): "uniform",
    ("pair80", 4): "primary",
    ("pair80", 16): "sixteen",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def treatments():
    return [(skew, count, w) for skew in SKEWS for count in COUNTS for w in range(4)]


def pair_demands(case):
    pairs = collections.defaultdict(Fraction)
    scale = Fraction(**case["demand_scale"])
    for flow in case["flows"]:
        pairs[(flow["src"], flow["dst"])] += flow["demand"] * scale
    return dict(pairs)


def validate_demands(cases):
    expected = treatments()
    if len(cases) != len(expected):
        raise ValueError("incomplete treatment batch")
    demands = {}
    mappings = {}
    graph = cases[0]["graph"]
    for (skew, count, w), case in zip(expected, cases):
        pairs = pair_demands(case)
        flows = case["flows"]
        if case["graph"] != graph or len(pairs) != 8 or sum(pairs.values()) != 8:
            raise ValueError("topology or offered demand changed")
        if collections.Counter((f["src"], f["dst"]) for f in flows) != {
            pair: count for pair in pairs
        }:
            raise ValueError("flow count differs")
        if len({f["flow_id"] for f in flows}) != len(flows) or any(
            f["demand"] <= 0 for f in flows
        ):
            raise ValueError("invalid flow IDs/demand")
        if any(
            len({f["demand"] for f in flows if (f["src"], f["dst"]) == pair}) != 1
            for pair in pairs
        ):
            raise ValueError("flows not equal within pair")
        if demands.setdefault((skew, w), pairs) != pairs:
            raise ValueError("flow-count treatment changed pair demand")
        if mappings.setdefault(w, set(pairs)) != set(pairs):
            raise ValueError("skew treatment changed mapping")
        target = (
            [Fraction(1)] * 8
            if skew == "uniform"
            else [Fraction(8, 35)] * 7 + [Fraction(32, 5)]
        )
        if sorted(pairs.values()) != sorted(target):
            raise ValueError("wrong pair-skew distribution")


def sources(campaign):
    paths = [Path(__file__), ROOT / "analysis/regime-v1.json"]
    paths += [
        ROOT / f"analysis/{name}.py"
        for name in [
            "regime_campaign",
            "regime_protocol",
            "regime_statistics",
            "joint_maximum_campaign",
            "allocation_replication",
        ]
    ]
    paths += [
        campaign / f
        for f in [
            "catalog.json.gz",
            "plan.json",
            "bin/spraypoint-experiments",
            "executors/flat-cpu-v1/activation.json",
            "executors/flat-cpu-v1/spraypoint-flat-cpu",
        ]
    ]
    return {str(path.resolve().relative_to(ROOT)): sha(path) for path in paths}


def prepare(campaign, out):
    config = c.read(ROOT / "analysis/regime-v1.json")
    catalog = {
        k: v
        for k, v in c.read(campaign / "catalog.json.gz").items()
        if v["cohort"] == "validation" and v["stratum"] in STRATA
    }
    if len(catalog) != 8 or any(v["status"] != "generated" for v in catalog.values()):
        raise ValueError("unexpected graph panel")
    jobs = [
        j
        for j in c.jobs(config, catalog, "validation")
        if j["state"] == "intact"
        and (
            j["routing"] == "spf_ecmp"
            or j["routing"] == "spraypoint"
            and j["parameter"] == "p2-h2-l1"
        )
    ]
    if len(jobs) != 40:
        raise ValueError("unexpected routing panel")
    oracle = campaign / "bin/spraypoint-experiments"
    flat = campaign / "executors/flat-cpu-v1/spraypoint-flat-cpu"
    receipt = c.read(campaign / "executors/flat-cpu-v1/activation.json")
    if sha(oracle) != receipt["oracle_sha256"] or sha(flat) != receipt["binary_sha256"]:
        raise ValueError("archived executor identity differs")
    plan = {
        "campaign": str(campaign.resolve().relative_to(ROOT)),
        "version": 1,
        "counts": COUNTS,
        "skews": SKEWS,
        "workloads": 4,
        "draws_per_mode": 128,
        "states": ["intact"],
        "jobs": jobs,
        "graph_slots": catalog,
        "source_sha256": sources(campaign),
        "interpretation": "Post-hoc mechanistic experiment on 8 aliased slots/3 shapes; no held-out or population robustness claim. Equal flows within pairs. Fixed routing, traffic mappings and schedules; flow IDs use the original generator and are not nested across counts.",
        "comparisons": "SprayPoint/SPF-ECMP mean realized directional peak; independent-choice reference and max expected edge load reported separately.",
        "exclusions": [
            "failures",
            "elephant-within-pair",
            "all-pairs",
            "hub",
            "parameter search",
            "new graphs",
        ],
    }
    c.write(out / "plan.json", plan)
    return config, catalog, jobs, oracle, flat, plan


def run_job(campaign, out, config, oracle, flat, job, reference=False):
    key = p.digest(job)
    checkpoint = out / "batches" / f"{key}.json.gz"
    if checkpoint.exists():
        return c.read(checkpoint)
    archived = c.get_job(campaign, job)
    if archived["status"] != "supported":
        raise ValueError("anchor was not supported")
    construction = c.read(campaign / archived["construction"])["case"]
    saved = c.read(campaign / archived["measurement"])
    sampling = saved["sampling"]
    if {s["mode"]: len(s["seeds"]) for s in sampling} != {
        "hash": 128,
        "independent": 128,
    }:
        raise ValueError("wrong realization coverage")
    cases = []
    for skew, count, w in treatments():
        request = p.traffic_request(
            config,
            construction["graph"],
            "validation",
            w,
            "uniform" if skew == "uniform" else "primary",
        ) | {"flow_ids": count}
        path = out / "traffic" / f"{p.digest(request)}.json.gz"
        if not path.exists():
            traffic = c.invoke(oracle, "regime-traffic", request)
            p.validate_traffic(traffic, request)
            c.write(path, {"request": request, "case": traffic})
        cached = c.read(path)
        if cached["request"] != request:
            raise ValueError("traffic cache key differs")
        p.validate_traffic(cached["case"], request)
        cases.append(
            construction
            | {
                k: cached["case"][k]
                for k in ["graph", "flows", "endpoints", "demand_scale"]
            }
        )
    validate_demands(cases)
    requests = [{"version": 1, "case": case, "sampling": sampling} for case in cases]
    batch = {"version": 1, "compact": True, "requests": requests}
    c.write(out / "requests" / f"{key}.json.gz", batch)
    records = c.invoke(flat, "realization-batch", batch, lines=True)
    summaries = c.compact_summary(records, requests)
    if any(
        s["header"]["forwarding_digest"] != archived["forwarding_digest"]
        for s in summaries
    ):
        raise ValueError("traffic treatment changed forwarding")
    if reference and records != c.invoke(
        oracle, "realization-batch", batch, lines=True
    ):
        raise ValueError("flat/reference differential mismatch")
    overlapping = []
    input_hashes = {}
    for path in [
        c.job_path(campaign, job),
        campaign / archived["construction"],
        campaign / archived["measurement"],
    ]:
        input_hashes[str(path.relative_to(campaign))] = sha(path)
    for (skew, count), profile in OVERLAP.items():
        old = c.get_job(campaign, job | {"profile": profile})
        old_path = campaign / old["measurement"]
        old_saved = c.read(old_path)
        indices = [i for i, t in enumerate(treatments()) if t[:2] == (skew, count)]
        remap = {index: w for w, index in enumerate(indices)}
        subset = [
            r | {"request": remap[r["request"]]}
            for r in records
            if r["request"] in remap
        ]
        demands = [
            {k: cases[i][k] for k in ["graph", "endpoints", "flows", "demand_scale"]}
            for i in indices
        ]
        projected = c.measurement_artifact(
            archived["forwarding_digest"], demands, sampling, subset
        )
        if projected != old_saved:
            raise ValueError(f"archive overlap differs: {profile}")
        overlapping.append(profile)
        for path in [c.job_path(campaign, job | {"profile": profile}), old_path]:
            input_hashes[str(path.relative_to(campaign))] = sha(path)
    result = {
        "job": job,
        "batch_digest": p.digest(batch),
        "records_digest": p.digest(records),
        "forwarding_digest": archived["forwarding_digest"],
        "summaries": summaries,
        "reference_equal": reference,
        "archive_equal_profiles": overlapping,
        "source_artifact_sha256": input_hashes,
        "workload_digests": [
            p.digest(
                {k: case[k] for k in ["graph", "endpoints", "flows", "demand_scale"]}
            )
            for case in cases
        ],
    }
    c.write(out / "records" / f"{key}.json.gz", records)
    c.write(checkpoint, result)
    return result


def summarize(values):
    return {
        "count": len(values),
        "mean": statistics.fmean(values),
        "min": min(values),
        "max": max(values),
        "wins": sum(x < 1 - 1e-9 for x in values),
    }


def report(out, catalog, jobs):
    rows = []
    for job in jobs:
        if job["routing"] != "spraypoint":
            continue
        a = c.read(out / "batches" / f"{p.digest(job)}.json.gz")
        b = c.read(out / "batches" / f"{p.digest(c.baseline_job(job))}.json.gz")
        for i, (skew, count, w) in enumerate(treatments()):
            sa, sb = a["summaries"][i], b["summaries"][i]
            ra = {
                "status": "supported",
                "workload_digests": [a["workload_digests"][i]],
                "workloads": [sa],
            }
            rb = {
                "status": "supported",
                "workload_digests": [b["workload_digests"][i]],
                "workloads": [sb],
            }
            ratio = stats.comparison(ra, rb)[0]
            rows.append(
                {
                    "graph": job["graph"],
                    "stratum": job["stratum"],
                    "shape": catalog[job["graph"]]["shape"],
                    "routing_seed": job["routing_seed"],
                    "workload": w,
                    "skew": skew,
                    "flow_count": count,
                    "hash_ratio": ratio["ratios"]["hash"],
                    "independent_ratio": ratio["ratios"]["independent"],
                    "expected_ratio": ratio["expected_ratio"],
                    "spraypoint_hash_peak": statistics.fmean(sa["hash"]["peaks"]),
                    "ecmp_hash_peak": statistics.fmean(sb["hash"]["peaks"]),
                }
            )
    groups = collections.defaultdict(list)
    for row in rows:
        groups[(row["stratum"], row["skew"], row["flow_count"])].append(row)
    grouped = [
        {
            "stratum": k[0],
            "skew": k[1],
            "flow_count": k[2],
            **{
                metric: summarize([r[metric] for r in rs])
                for metric in ["hash_ratio", "independent_ratio", "expected_ratio"]
            },
        }
        for k, rs in sorted(groups.items())
    ]
    artifacts = {
        str(path.relative_to(out)): sha(path)
        for folder in ["batches", "requests", "records", "traffic"]
        for path in sorted((out / folder).glob("*.json.gz"))
    }
    return {
        "version": 1,
        "plan_sha256": sha(out / "plan.json"),
        "rows": rows,
        "by_family_skew_count": grouped,
        "artifacts": artifacts,
        "coverage": {
            "routing_batches": len(jobs),
            "workload_requests": len(jobs) * 32,
            "realizations": len(jobs) * 32 * 256,
            "comparison_cells": len(rows),
            "archive_overlap_workloads": len(jobs) * 12,
            "original_reference_batches": 1,
        },
    }


def verify(out):
    plan = c.read(out / "plan.json")
    for name, digest in plan["source_sha256"].items():
        if sha(ROOT / name) != digest:
            raise ValueError(f"source changed: {name}")
    saved_report = c.read(out / "report.json")
    for name, digest in saved_report["artifacts"].items():
        if sha(out / name) != digest:
            raise ValueError(f"artifact changed: {name}")
    checked_sources = {}
    reference_batches = 0
    for job in plan["jobs"]:
        key = p.digest(job)
        batch = c.read(out / "requests" / f"{key}.json.gz")
        records = c.read(out / "records" / f"{key}.json.gz")
        saved = c.read(out / "batches" / f"{key}.json.gz")
        reference_batches += saved["reference_equal"]
        if saved["archive_equal_profiles"] != list(OVERLAP.values()):
            raise ValueError("missing archive differential")
        for name, digest in saved["source_artifact_sha256"].items():
            if name not in checked_sources:
                checked_sources[name] = sha(ROOT / plan["campaign"] / name)
            if checked_sources[name] != digest:
                raise ValueError("source artifact changed")
        validate_demands([r["case"] for r in batch["requests"]])
        if (
            p.digest(batch) != saved["batch_digest"]
            or p.digest(records) != saved["records_digest"]
            or c.compact_summary(records, batch["requests"]) != saved["summaries"]
        ):
            raise ValueError("checkpoint replay differs")
        if any(
            s["header"]["forwarding_digest"] != saved["forwarding_digest"]
            for s in saved["summaries"]
        ):
            raise ValueError("forwarding identity changed")
        actual_demands = [
            p.digest(
                {
                    k: req["case"][k]
                    for k in ["graph", "endpoints", "flows", "demand_scale"]
                }
            )
            for req in batch["requests"]
        ]
        if actual_demands != saved["workload_digests"]:
            raise ValueError("workload identity changed")
    if reference_batches != 1:
        raise ValueError("missing original-interpreter differential")
    if report(out, plan["graph_slots"], plan["jobs"]) != saved_report:
        raise ValueError("report replay differs")
    return {
        "version": 1,
        "exact_report_replay": True,
        "coverage": saved_report["coverage"],
        "report_sha256": sha(out / "report.json"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "verify"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--campaign", type=Path, default=ROOT / "target/regime-v1")
    parser.add_argument(
        "--limit",
        type=int,
        help="Stop after this many routing batches (pilot); resume with no limit",
    )
    args = parser.parse_args()
    if args.command == "verify":
        result = verify(args.directory)
        c.write(args.directory / "verification.json", result)
        print(json.dumps(result))
        return
    config, catalog, jobs, oracle, flat, plan = prepare(args.campaign, args.directory)
    # First SprayPoint job, chosen before outcomes, gets full original-interpreter differential.
    reference_job = next(j for j in jobs if j["routing"] == "spraypoint")
    for index, job in enumerate(jobs[: args.limit]):
        run_job(
            args.campaign,
            args.directory,
            config,
            oracle,
            flat,
            job,
            reference=job == reference_job,
        )
        print(
            json.dumps(
                {
                    "completed": index + 1,
                    "total": len(jobs),
                    "graph": job["graph"],
                    "routing": job["routing"],
                }
            ),
            flush=True,
        )
    if sources(args.campaign) != plan["source_sha256"]:
        raise ValueError("sources changed during execution")
    if args.limit is None or args.limit >= len(jobs):
        c.write(args.directory / "report.json", report(args.directory, catalog, jobs))
        print("Complete; run verify for exact artifact/report replay.", flush=True)


if __name__ == "__main__":
    main()
