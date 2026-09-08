"""Bounded fixed-FIB replication, resumable by graph; no database mutations.

The Rust runner owns traffic generation, calculation and measurement. This file
records provenance, schedules the original panel, and summarizes matched rows.
"""

import argparse
import hashlib
import itertools
import json
import math
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAFFIC_SEEDS = [909, 910, 911, 912]
FLOW_SEEDS = [271828, 271829, 271830, 271831]
ROUTES = [("spraypoint", 1), ("spraypoint", 2), ("spf_ecmp", 1), ("spf_single", 1)]
FIELDS = [
    "routing",
    "h",
    "routing_seed",
    "traffic",
    "traffic_seed",
    "flow_seed",
    "flow_ids",
]


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def rows(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream]


def source_identity():
    paths = sorted((ROOT / "crates").rglob("*.rs"))
    paths += sorted((ROOT / "crates").rglob("Cargo.toml"))
    paths += [
        ROOT / p
        for p in [
            "Cargo.toml",
            "Cargo.lock",
            "flake.nix",
            "flake.lock",
            "analysis/allocation_replication.py",
            "analysis/allocation_scale.py",
        ]
    ]
    return {str(p.relative_to(ROOT)): sha(p) for p in paths}


def expected_keys(request):
    return {
        (route, h, seed, traffic, traffic_seed, flow_seed, count)
        for route, h in ROUTES
        for seed in request["routing_seeds"]
        for traffic in ["all-pairs", "hub", "permutation"]
        for traffic_seed in (
            request["traffic_seeds"][:1]
            if traffic == "all-pairs"
            else request["traffic_seeds"]
        )
        for flow_seed, count in itertools.product(
            request["flow_seeds"], request["flow_counts"]
        )
    }


def number(rational):
    return rational["numerator"] / rational["denominator"]


def validate(observations, request, graph_id):
    lookup, fibs, matrices = {}, defaultdict(set), defaultdict(set)
    for row in observations:
        t = row["treatment"]
        key = tuple(t[k] for k in FIELDS)
        if key in lookup or row["graph_digest"] != graph_id:
            raise ValueError("duplicate case or wrong graph")
        lookup[key] = row
        fibs[(t["routing"], t["h"], t["routing_seed"])].add(
            (row["forwarding_digest"], json.dumps(row["error"], sort_keys=True))
        )
        matrices[(t["traffic"], t["traffic_seed"], t["flow_ids"])].add(
            row["matrix_digest"]
        )
        m = row["metrics"]
        if m is None:
            if (
                t["routing"] != "spraypoint"
                or not row["error"]
                or row["forwarding_digest"] is not None
            ):
                raise ValueError("unexpected missing metrics")
        else:
            if row["error"] is not None or not row["forwarding_digest"]:
                raise ValueError("inconsistent success")
            if m["offered_demand"] != m["delivered_demand"] or number(
                m["offered_demand"]
            ) != len(request["graph"]["nodes"]):
                raise ValueError("unmatched demand or delivery failure")
            for value in [
                number(m["max_utilization"]),
                m["mean_hops"],
                m["mean_sampled_paths"],
                m["mean_permitted_paths"],
            ]:
                if not math.isfinite(value) or value <= 0:
                    raise ValueError("invalid metric")
    if set(lookup) != expected_keys(request):
        raise ValueError("schedule coverage mismatch")
    if any(len(v) != 1 for v in fibs.values()) or any(
        len(v) != 1 for v in matrices.values()
    ):
        raise ValueError("forwarding state or paired traffic changed")
    return lookup


def run(args):
    binary = args.binary.resolve()
    output = args.output
    if not output.exists():
        manifest = json.loads((ROOT / "docs/sweeps/small-v1/manifest.json").read_text())
        catalog_path = args.campaign / "catalog.jsonl"
        if sha(catalog_path) != manifest["sha256"]["catalog.jsonl"]:
            raise ValueError("source catalog checksum mismatch")
        panel = sorted(
            (r for r in rows(catalog_path) if r["deep"]), key=lambda r: r["id"]
        )
        if len(panel) != manifest["plan"]["deep_graphs"]:
            raise ValueError("panel coverage mismatch")
        output.mkdir(parents=True)
        (output / "requests").mkdir()
        (output / "observations").mkdir()
        write(output / "panel.json", panel)
        request_hashes = {}
        for graph in panel:
            request = {
                "version": 1,
                "graph": graph["graph"],
                "routing_seeds": manifest["plan"]["config"]["routing_seeds"],
                "traffic_seeds": TRAFFIC_SEEDS,
                "flow_seeds": FLOW_SEEDS,
                "flow_counts": [1, 16],
            }
            path = output / "requests" / f"{graph['id']}.json"
            write(path, request)
            request_hashes[path.name] = sha(path)
        write(
            output / "plan.json",
            {
                "version": 1,
                "policy": "bounded-small-v1",
                "p": 2,
                "ell": 1,
                "requested_observations": sum(
                    len(
                        expected_keys(
                            json.loads((output / "requests" / name).read_text())
                        )
                    )
                    for name in request_hashes
                ),
                "source_manifest": manifest,
                "source_sha256": source_identity(),
                "binary_sha256": sha(binary),
                "panel_sha256": sha(output / "panel.json"),
                "request_sha256": request_hashes,
                "revision": subprocess.check_output(
                    [
                        "jj",
                        "log",
                        "--no-graph",
                        "-r",
                        "@",
                        "-T",
                        'change_id ++ " " ++ commit_id',
                    ],
                    cwd=ROOT,
                    text=True,
                ),
            },
        )
    plan = json.loads((output / "plan.json").read_text())
    if plan["source_sha256"] != source_identity() or plan["binary_sha256"] != sha(
        binary
    ):
        raise ValueError("implementation changed: use a new campaign directory")
    if plan["panel_sha256"] != sha(output / "panel.json"):
        raise ValueError("panel changed")
    completed = 0
    for name, digest in sorted(plan["request_sha256"].items()):
        request_path = output / "requests" / name
        if sha(request_path) != digest:
            raise ValueError("request changed")
        graph_id = request_path.stem
        data_path = output / "observations" / f"{graph_id}.jsonl"
        marker = data_path.with_suffix(".done.json")
        if marker.exists():
            if json.loads(marker.read_text())["sha256"] != sha(data_path):
                raise ValueError("completed checkpoint changed")
            continue
        if args.limit_graphs is not None and completed >= args.limit_graphs:
            break
        # Exclusive creation preserves partial/error evidence instead of
        # silently overwriting it. Use a fresh output after a failed checkpoint.
        with data_path.open("xb") as stream:
            subprocess.run(
                [str(binary), "allocation-replicate", str(request_path)],
                stdout=stream,
                check=True,
            )
        observations = rows(data_path)
        validate(observations, json.loads(request_path.read_text()), graph_id)
        write(marker, {"sha256": sha(data_path), "observations": len(observations)})
        completed += 1
        print(
            f"completed {graph_id[:12]}: {len(observations)} observations", flush=True
        )
    print(f"completed {completed} new graph checkpoints", flush=True)


def mean(values):
    values = list(values)
    return statistics.fmean(values) if values else None


def balanced(records):
    """Mean replicate/routing-seed contrasts per graph, then equal graphs."""
    graphs = defaultdict(list)
    for graph, values in records:
        graphs[graph].append(values)
    supported = {
        g: [v for v in values if v is not None] for g, values in graphs.items()
    }
    metrics = [
        "load_ratio",
        "hop_ratio",
        "sampled_paths_ratio",
        "ecmp_h1",
        "ecmp_h2",
        "spf_single_h1",
        "spf_single_h2",
    ]
    return {
        "requested_graphs": len(graphs),
        "requested_pairs": sum(map(len, graphs.values())),
        "supported_graphs": sum(bool(v) for v in supported.values()),
        "supported_pairs": sum(map(len, supported.values())),
        **{
            metric: mean(
                mean(v[metric] for v in values)
                for values in supported.values()
                if values
            )
            for metric in metrics
        },
        "fraction_graphs_lower_load": mean(
            mean(v["load_ratio"] for v in values) < 1 - 1e-9
            for values in supported.values()
            if values
        ),
    }


def compare(a, b, ecmp, single):
    if len({r["matrix_digest"] for r in [a, b, ecmp, single]}) != 1:
        raise ValueError("unpaired matrices")
    if a["metrics"] is None or b["metrics"] is None:
        return None
    am, bm, em, sm = [r["metrics"] for r in [a, b, ecmp, single]]
    if (
        len({json.dumps(m["offered_demand"], sort_keys=True) for m in [am, bm, em, sm]})
        != 1
    ):
        raise ValueError("unpaired offered demand")
    av, bv, ev, sv = [number(m["max_utilization"]) for m in [am, bm, em, sm]]
    return {
        "load_ratio": bv / av,
        "hop_ratio": bm["mean_hops"] / am["mean_hops"],
        "sampled_paths_ratio": bm["mean_sampled_paths"] / am["mean_sampled_paths"],
        "ecmp_h1": av / ev,
        "ecmp_h2": bv / ev,
        "spf_single_h1": av / sv,
        "spf_single_h2": bv / sv,
    }


def analyze(args):
    directory = args.output
    plan = json.loads((directory / "plan.json").read_text())
    if sha(directory / "panel.json") != plan["panel_sha256"]:
        raise ValueError("panel changed")
    groups, interactions, matrix_counts = defaultdict(list), defaultdict(list), []
    totals, status, checksums = 0, defaultdict(int), {}
    graph_rows = []
    controls = []
    for name, digest in sorted(plan["request_sha256"].items()):
        request_path = directory / "requests" / name
        if sha(request_path) != digest:
            raise ValueError("request changed")
        req = json.loads(request_path.read_text())
        graph = request_path.stem
        path = directory / "observations" / f"{graph}.jsonl"
        checksum = sha(path)
        if json.loads(path.with_suffix(".done.json").read_text())["sha256"] != checksum:
            raise ValueError("checkpoint changed")
        checksums[path.name] = checksum
        observations = rows(path)
        lookup = validate(observations, req, graph)
        totals += len(observations)
        for row in observations:
            status["success" if row["metrics"] else "unsupported"] += 1
        for traffic in ["all-pairs", "hub", "permutation"]:
            distinct = {
                r["matrix_digest"]
                for r in observations
                if r["treatment"]["traffic"] == traffic
                and r["treatment"]["flow_ids"] == 1
            }
            matrix_counts.append(
                {
                    "graph_id": graph,
                    "traffic": traffic,
                    "distinct_matrices": len(distinct),
                }
            )
        if len(req["graph"]["nodes"]) == 2:
            # Keep the degenerate control, but match the prior eligible n>=3
            # parameter-contrast cohort for the primary replication estimate.
            if any(
                r["metrics"] is None
                or r["metrics"]["mean_hops"] != 1
                or r["metrics"]["mean_sampled_paths"] != 1
                for r in observations
            ):
                raise ValueError("two-node control failed")
            controls.append(
                {
                    "graph_id": graph,
                    "observations": len(observations),
                    "one_hop_one_path": True,
                }
            )
            continue
        local = defaultdict(list)
        for key, a in lookup.items():
            route, h, seed, traffic, ts, fs, count = key
            if route != "spraypoint" or h != 1:
                continue

            def get(
                route, h, count=count, lookup=lookup, fixed=(seed, traffic, ts, fs)
            ):
                return lookup[(route, h, *fixed, count)]

            b = get("spraypoint", 2)
            if (a["metrics"] is None) != (b["metrics"] is None):
                raise ValueError("h changed construction support")
            values = compare(a, b, get("spf_ecmp", 1), get("spf_single", 1))
            scopes = ["all", "original" if (ts, fs) == (909, 271828) else "replication"]
            for scope in scopes:
                groups[(traffic, count, scope, None, None)].append((graph, values))
                local[(traffic, count, scope)].append((graph, values))
            groups[(traffic, count, "seed_cell", ts, fs)].append((graph, values))
            if count == 1 and values is not None:
                v16 = compare(
                    get("spraypoint", 1, 16),
                    get("spraypoint", 2, 16),
                    get("spf_ecmp", 1, 16),
                    get("spf_single", 1, 16),
                )
                interaction = v16["load_ratio"] / values["load_ratio"]
                for scope in scopes:
                    interactions[(traffic, scope)].append((graph, interaction))
        for (traffic, count, scope), records in sorted(local.items()):
            graph_rows.append(
                {
                    "graph_id": graph,
                    "traffic": traffic,
                    "flow_ids": count,
                    "scope": scope,
                    **balanced(records),
                }
            )
    if totals != plan["requested_observations"]:
        raise ValueError("incomplete campaign")
    surfaces = [
        {
            "traffic": t,
            "flow_ids": c,
            "scope": s,
            "traffic_seed": ts,
            "flow_seed": fs,
            **balanced(records),
        }
        for (t, c, s, ts, fs), records in sorted(groups.items())
    ]
    interaction_rows = []
    for (traffic, scope), records in sorted(interactions.items()):
        per_graph = defaultdict(list)
        for g, value in records:
            per_graph[g].append(value)
        interaction_rows.append(
            {
                "traffic": traffic,
                "scope": scope,
                "graphs": len(per_graph),
                "cases": len(records),
                "ratio_of_h_load_ratios_16_over_1": mean(
                    mean(v) for v in per_graph.values()
                ),
            }
        )
    result = {
        "version": 1,
        "policy": "bounded-small-v1",
        "p": 2,
        "ell": 1,
        "plan_sha256": sha(directory / "plan.json"),
        "observation_sha256": checksums,
        "analysis_sha256": sha(Path(__file__)),
        "observations": totals,
        "statuses": dict(status),
        "surfaces": surfaces,
        "interactions": interaction_rows,
        "matrix_counts": matrix_counts,
        "graphs": graph_rows,
        "primary_cohort": plan.get(
            "cohort_description",
            "original panel with n>=3; two-node graph retained as separate control",
        ),
        "controls": controls,
    }
    write(args.result, result)
    for row in surfaces:
        if row["scope"] in ["original", "replication"]:
            print(json.dumps(row, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    runner = sub.add_parser("run")
    runner.add_argument("output", type=Path)
    runner.add_argument("--campaign", type=Path, default=ROOT / "target/small-v1")
    runner.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    runner.add_argument("--limit-graphs", type=int)
    analyzer = sub.add_parser("analyze")
    analyzer.add_argument("output", type=Path)
    analyzer.add_argument("result", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        run(args)
    else:
        analyze(args)
