"""Fixed-FIB all-pairs and exhaustive hub-placement follow-up on n8/d4."""

import argparse
import collections
import json
import statistics
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/n8-granularity"))
import run as gran

c, p, stats = gran.c, gran.p, gran.stats
sha = gran.sha
COUNTS = [1, 4, 16, 64]
FIELDS = ["graph", "endpoints", "flows", "demand_scale"]


def treatments():
    return [
        {"traffic": traffic, "hub": hub, "flow_count": count}
        for traffic, hubs in [("all-pairs", [None]), ("hub", range(8))]
        for hub in hubs
        for count in COUNTS
    ]


def expected_pairs(hub):
    return {
        (a, b)
        for a in range(8)
        for b in range(8)
        if a != b and (hub is None or a == hub or b == hub)
    }


def validate_case(case, treatment):
    count, hub = treatment["flow_count"], treatment["hub"]
    if treatment["traffic"] != ("all-pairs" if hub is None else "hub"):
        raise ValueError("invalid traffic/hub labels")
    if count not in COUNTS or hub is not None and hub not in range(8):
        raise ValueError("invalid count/hub")
    if sorted(case["endpoints"]) != list(range(8)):
        raise ValueError("wrong endpoints")
    pairs = expected_pairs(hub)
    actual = collections.Counter((f["src"], f["dst"]) for f in case["flows"])
    if actual != {pair: count for pair in pairs}:
        raise ValueError("wrong endpoint pairs/counts")
    if [f["flow_id"] for f in case["flows"]] != list(range(len(case["flows"]))):
        raise ValueError("flow IDs differ from original generator")
    if any(f["demand"] != 1 for f in case["flows"]):
        raise ValueError("unequal flows")
    demands = gran.pair_demands(case)
    if set(demands.values()) != {Fraction(8, len(pairs))}:
        raise ValueError("pair/total demand changed")


def traffic(out, oracle, graph, pattern, count, seed):
    # Singletons give the frozen Rust schedule indices 6 (ECMP all-pairs),
    # 7 (ECMP hub). Only workload fields are installed into archived cases.
    request = {
        "version": 1,
        "graph": graph,
        "routing_seeds": [0],
        "traffic_seeds": [seed],
        "flow_seeds": [0],
        "flow_counts": [count],
        "include_construction": False,
    }
    index = 6 if pattern == "all-pairs" else 7
    identity = {"request": request, "index": index}
    path = out / "traffic" / f"{p.digest(identity)}.json.gz"
    if not path.exists():
        case = c.invoke(oracle, "allocation-case", request, index)
        c.write(path, identity | {"case": case})
    saved = c.read(path)
    if (
        saved["request"] != request
        or saved["index"] != index
        or saved["case"]["graph"] != graph
    ):
        raise ValueError("traffic cache identity mismatch")
    return saved["case"]


def sources(campaign):
    result = gran.sources(campaign)
    for path in [Path(__file__), ROOT / "docs/sweeps/n8-granularity-v1/plan.json"]:
        result[str(path.relative_to(ROOT))] = sha(path)
    return result


def prepare(campaign, out):
    parent = c.read(ROOT / "docs/sweeps/n8-granularity-v1/plan.json")
    jobs, catalog = parent["jobs"], parent["graph_slots"]
    for name, digest in parent["source_sha256"].items():
        if sha(ROOT / name) != digest:
            raise ValueError(f"parent source changed: {name}")
    oracle = campaign / "bin/spraypoint-experiments"
    flat = campaign / "executors/flat-cpu-v1/spraypoint-flat-cpu"
    receipt = c.read(campaign / "executors/flat-cpu-v1/activation.json")
    if sha(oracle) != receipt["oracle_sha256"] or sha(flat) != receipt["binary_sha256"]:
        raise ValueError("executor identity changed")
    # Outcome-independent search using only the workload generator, no routing.
    # First seed yielding each hub; all slots have the same endpoint IDs 0..7.
    first = c.get_job(campaign, jobs[0])
    graph = c.read(campaign / first["construction"])["case"]["graph"]
    seeds = {}
    for seed in range(4096):
        case = traffic(out, oracle, graph, "hub", 1, seed)
        pairs = set(gran.pair_demands(case))
        hubs = [h for h in range(8) if pairs == expected_pairs(h)]
        if len(hubs) != 1:
            raise ValueError("Rust hub semantics changed")
        seeds.setdefault(str(hubs[0]), seed)
        if len(seeds) == 8:
            break
    if len(seeds) != 8:
        raise ValueError("hub coverage search exhausted")
    plan = {
        "version": 1,
        "campaign": str(campaign.resolve().relative_to(ROOT)),
        "source_sha256": sources(campaign),
        "jobs": jobs,
        "graph_slots": catalog,
        "treatments": treatments(),
        "hub_seeds": seeds,
        "all_pairs_seed": 0,
        "hub_rule": "lowest integer seed in 0..4095 yielding each hub through archived Rust allocation-case; exhaustive eight placements, not independent random matrices",
        "semantics": "Intact bounded-small-v1 (2,2,1), original FIBs and 128 hash + 128 independent draws; uniform directed pair demand, total eight. One all-pairs matrix, all eight bidirectional hubs. Post-hoc aliased panel, no held-out claim.",
        "exclusions": [
            "failures",
            "new parameters",
            "new graphs",
            "weight optimization",
            "flowlets",
            "packets",
        ],
    }
    c.write(out / "plan.json", plan)
    return oracle, flat, plan


def run_job(campaign, out, oracle, flat, plan, job, reference=False):
    key = p.digest(job)
    checkpoint = out / "batches" / f"{key}.json.gz"
    if checkpoint.exists():
        return
    original = c.get_job(campaign, job)
    if original["status"] != "supported":
        raise ValueError("unsupported archived anchor")
    case = c.read(campaign / original["construction"])["case"]
    sampling = c.read(campaign / original["measurement"])["sampling"]
    if {s["mode"]: len(s["seeds"]) for s in sampling} != {
        "hash": 128,
        "independent": 128,
    }:
        raise ValueError("wrong draw coverage")
    requests = []
    for t in treatments():
        seed = (
            plan["all_pairs_seed"]
            if t["hub"] is None
            else plan["hub_seeds"][str(t["hub"])]
        )
        generated = traffic(
            out, oracle, case["graph"], t["traffic"], t["flow_count"], seed
        )
        validate_case(generated, t)
        requests.append(
            {
                "version": 1,
                "case": case | {k: generated[k] for k in FIELDS},
                "sampling": sampling,
            }
        )
    batch = {"version": 1, "compact": True, "requests": requests}
    c.write(out / "requests" / f"{key}.json.gz", batch)
    records = c.invoke(flat, "realization-batch", batch, lines=True)
    summaries = c.compact_summary(records, requests)
    if any(
        s["header"]["forwarding_digest"] != original["forwarding_digest"]
        for s in summaries
    ):
        raise ValueError("matrix changed archived FIB")
    if reference and records != c.invoke(
        oracle, "realization-batch", batch, lines=True
    ):
        raise ValueError("original interpreter differential failed")
    inputs = [
        c.job_path(campaign, job),
        campaign / original["construction"],
        campaign / original["measurement"],
    ]
    saved = {
        "job": job,
        "reference_equal": reference,
        "forwarding_digest": original["forwarding_digest"],
        "batch_digest": p.digest(batch),
        "records_digest": p.digest(records),
        "source_artifact_sha256": {
            str(path.relative_to(campaign)): sha(path) for path in inputs
        },
        "workload_digests": [
            p.digest({k: r["case"][k] for k in FIELDS}) for r in requests
        ],
        "summaries": summaries,
    }
    c.write(out / "records" / f"{key}.json.gz", records)
    c.write(checkpoint, saved)


def report(out, plan):
    rows = []
    for job in plan["jobs"]:
        if job["routing"] != "spraypoint":
            continue
        a = c.read(out / "batches" / f"{p.digest(job)}.json.gz")
        b = c.read(out / "batches" / f"{p.digest(c.baseline_job(job))}.json.gz")
        for i, t in enumerate(treatments()):
            sa, sb = a["summaries"][i], b["summaries"][i]
            ratio = stats.comparison(
                *[
                    {
                        "status": "supported",
                        "workload_digests": [v["workload_digests"][i]],
                        "workloads": [v["summaries"][i]],
                    }
                    for v in [a, b]
                ]
            )[0]
            rows.append(
                t
                | {
                    "graph": job["graph"],
                    "stratum": job["stratum"],
                    "shape": plan["graph_slots"][job["graph"]]["shape"],
                    "routing_seed": job["routing_seed"],
                    "hash_ratio": ratio["ratios"]["hash"],
                    "independent_ratio": ratio["ratios"]["independent"],
                    **{
                        k: ratio[k]
                        for k in ["expected_ratio", "cost_ratio", "concentration_ratio"]
                    },
                    "spraypoint_hash_peak": statistics.fmean(sa["hash"]["peaks"]),
                    "ecmp_hash_peak": statistics.fmean(sb["hash"]["peaks"]),
                }
            )
    groups = collections.defaultdict(list)
    for row in rows:
        groups[(row["stratum"], row["traffic"], row["flow_count"])].append(row)
    metrics = [
        "hash_ratio",
        "independent_ratio",
        "expected_ratio",
        "cost_ratio",
        "concentration_ratio",
    ]
    grouped = [
        {
            "stratum": k[0],
            "traffic": k[1],
            "flow_count": k[2],
            **{m: gran.summarize([r[m] for r in rs]) for m in metrics},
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
        "by_family_traffic_count": grouped,
        "artifacts": artifacts,
        "coverage": {
            "routing_batches": 40,
            "workload_requests": 1440,
            "realizations": 368640,
            "comparison_cells": len(rows),
            "reference_batches": 1,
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
    checked = {}
    references = 0
    for job in plan["jobs"]:
        key = p.digest(job)
        batch = c.read(out / "requests" / f"{key}.json.gz")
        records = c.read(out / "records" / f"{key}.json.gz")
        saved = c.read(out / "batches" / f"{key}.json.gz")
        references += saved["reference_equal"]
        for name, digest in saved["source_artifact_sha256"].items():
            if name not in checked:
                checked[name] = sha(ROOT / plan["campaign"] / name)
            if checked[name] != digest:
                raise ValueError("source artifact changed")
        if len(batch["requests"]) != len(treatments()):
            raise ValueError("missing treatment")
        for request, t in zip(batch["requests"], treatments()):
            validate_case(request["case"], t)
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
            raise ValueError("FIB identity differs")
        if [
            p.digest({k: r["case"][k] for k in FIELDS}) for r in batch["requests"]
        ] != saved["workload_digests"]:
            raise ValueError("workload identity differs")
    if references != 1 or report(out, plan) != saved_report:
        raise ValueError("report/differential verification failed")
    return {
        "version": 1,
        "exact_report_replay": True,
        "report_sha256": sha(out / "report.json"),
        "coverage": saved_report["coverage"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "verify"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--campaign", type=Path, default=ROOT / "target/regime-v1")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.command == "verify":
        result = verify(args.directory)
        c.write(args.directory / "verification.json", result)
        print(json.dumps(result))
        return
    oracle, flat, plan = prepare(args.campaign, args.directory)
    reference = next(j for j in plan["jobs"] if j["routing"] == "spraypoint")
    for i, job in enumerate(plan["jobs"][: args.limit]):
        run_job(
            args.campaign, args.directory, oracle, flat, plan, job, job == reference
        )
        print(
            json.dumps(
                {
                    "complete": i + 1,
                    "total": 40,
                    "graph": job["graph"],
                    "routing": job["routing"],
                }
            ),
            flush=True,
        )
    if sources(args.campaign) != plan["source_sha256"]:
        raise ValueError("sources changed during execution")
    if args.limit is None or args.limit >= 40:
        c.write(args.directory / "report.json", report(args.directory, plan))


if __name__ == "__main__":
    main()
