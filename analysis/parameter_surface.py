"""Read-only parameter surfaces from existing ClickHouse observations.

No fitted optimizer, new routing calculation, or traffic simulation. Seeds are
averaged within graphs before equally weighting graphs. Unsupported cases stay
in support denominators; performance means explicitly condition on success.
"""

import argparse
import hashlib
import itertools
import json
import math
import shutil
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "clickhouse"))
from load import ClickHouse

GRID = list(itertools.product([1, 2], [1, 2], [0, 1, 2]))
TRAFFIC = ["all-pairs", "hub", "permutation"]
METRICS = [
    "utilization_ratio",
    "hop_ratio",
    "sampled_paths",
    "permitted_paths",
    "edge_disjoint",
    "permitted_stretch",
    "better_load",
    "shortened",
    "early_stop",
]


def write(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def mean(values):
    values = list(values)
    return statistics.fmean(values) if values else None


def success(row):
    return row["status"] == "success"


def key(row):
    return tuple(
        row[k]
        for k in ("graph_id", "routing", "seed", "p", "h", "ell", "traffic", "flow_ids")
    )


def baseline_key(row, routing):
    return (
        row["graph_id"],
        routing,
        row["seed"],
        1,
        1,
        0,
        row["traffic"],
        row["flow_ids"],
    )


def paired_metrics(row, baseline):
    if not success(baseline) or row["reachable_demand"] != baseline["reachable_demand"]:
        raise ValueError("invalid baseline or demand mismatch")
    return {
        "utilization_ratio": row["max_utilization"] / baseline["max_utilization"],
        "hop_ratio": row["mean_delivered_hops"] / baseline["mean_delivered_hops"],
        "sampled_paths": row["mean_sampled_paths"],
        "permitted_paths": row["mean_permitted_paths"],
        "edge_disjoint": row["mean_permitted_edge_disjoint"],
        "permitted_stretch": row["mean_permitted_stretch"],
        "better_load": float(
            row["max_utilization"] < baseline["max_utilization"] - 1e-9
        ),
        "shortened": float(row["shortened_fanouts"] > 0),
        "early_stop": float(row["exhausted_frontiers"] > 0),
    }


def graph_balanced(records):
    """Input (graph ID, metrics-or-None); None is unsupported, not a zero."""
    by_graph = defaultdict(list)
    for graph_id, metrics in records:
        by_graph[graph_id].append(metrics)
    supported = {
        g: [m for m in values if m is not None] for g, values in by_graph.items()
    }
    return {
        "requested_graphs": len(by_graph),
        "requested_cases": sum(map(len, by_graph.values())),
        "supported_graphs": sum(bool(v) for v in supported.values()),
        "supported_cases": sum(map(len, supported.values())),
        "support_rate": mean(len(supported[g]) / len(v) for g, v in by_graph.items()),
        **{
            name: mean(
                mean(m[name] for m in values) for values in supported.values() if values
            )
            for name in METRICS
        },
    }


def validate(rows, graphs, seeds, census, manifest):
    lookup = {}
    fingerprints = defaultdict(set)
    for row in rows:
        k = key(row)
        if k in lookup:
            raise ValueError("duplicate measurement key")
        lookup[k] = row
        if row["status"] not in ["success", "unsupported_construction"]:
            raise ValueError("unexpected status")
        if row["routing"] != "spraypoint" and not success(row):
            raise ValueError("unsupported shortest-path baseline")
        if success(row):
            for metric in [
                "max_utilization",
                "mean_delivered_hops",
                "mean_sampled_paths",
                "mean_permitted_paths",
                "mean_permitted_edge_disjoint",
                "mean_permitted_stretch",
            ]:
                if (
                    row[metric] is None
                    or not math.isfinite(row[metric])
                    or row[metric] <= 0
                ):
                    raise ValueError(
                        f"undefined/nonpositive intact measurement {metric}"
                    )
            if (
                row["reachable_demand"] != row["delivered_demand"]
                or row["truncated_pairs"]
                or row["disjoint_unavailable_pairs"]
            ):
                raise ValueError("incomplete measurement")
        if row["routing"] == "spraypoint":
            # Compare across all tested h, traffic profiles, and flow counts.
            fingerprints[(row["graph_id"], row["seed"], row["p"], row["ell"])].add(
                (
                    row["status"],
                    tuple(row["achieved_levels"]),
                    row["shortened_fanouts"],
                    row["exhausted_frontiers"],
                )
            )
    expected = set()
    for g in graphs.values():
        if not g["deep"]:
            continue
        degree = g["max_degree"]
        values = sorted({1, min(2, degree), degree})
        cells = list(
            itertools.product(values, values, sorted({0, 1, min(2, g["n"] - 1)}))
        )
        for seed, traffic, flows in itertools.product(seeds, TRAFFIC, [1, 16]):
            for p, h, ell in cells:
                expected.add(
                    (g["graph_id"], "spraypoint", seed, p, h, ell, traffic, flows)
                )
            for baseline in ["spf_single", "spf_ecmp"]:
                expected.add((g["graph_id"], baseline, seed, 1, 1, 0, traffic, flows))
    if set(lookup) != expected:
        raise ValueError("measurement schedule coverage mismatch")
    if any(len(v) != 1 for v in fingerprints.values()):
        raise ValueError("construction changed with h/traffic/flow count")
    if (
        sum(r["requested"] for r in census) != manifest["plan"]["construction_cases"]
        or sum(r["supported"] for r in census)
        != manifest["coverage"]["construction_success"]
    ):
        raise ValueError("census total mismatch")
    if any(
        r["requested"] != r["graphs"] * len(seeds)
        or not (1 <= r["p"] <= r["max_degree"] and 0 <= r["ell"] < r["n"])
        for r in census
    ):
        raise ValueError("census cell coverage mismatch")
    return lookup, len(fingerprints)


def analyze(data, manifest):
    graphs = {g["graph_id"]: g for g in data["graphs"]}
    seeds = manifest["plan"]["config"]["routing_seeds"]
    rows = data["measurements"]
    lookup, fingerprints = validate(rows, graphs, seeds, data["census"], manifest)
    spray = [r for r in rows if r["routing"] == "spraypoint"]
    common = set()
    for g in graphs.values():
        if not g["deep"] or g["max_degree"] < 2 or g["n"] < 3:
            continue
        for seed in seeds:
            if all(
                success(
                    lookup[
                        (g["graph_id"], "spraypoint", seed, p, h, ell, "all-pairs", 16)
                    ]
                )
                for p, h, ell in GRID
            ):
                common.add((g["graph_id"], seed))
    surfaces = defaultdict(list)
    for row in spray:
        g = graphs[row["graph_id"]]
        family = (
            "tree"
            if g["m"] == g["n"] - 1
            else "unicyclic"
            if g["m"] == g["n"]
            else "multicyclic"
        )
        cohorts = [
            "conditional_all",
            f"n={g['n']}",
            f"max_degree={g['max_degree']}",
            family,
        ]
        if (row["graph_id"], row["seed"]) in common and (
            row["p"],
            row["h"],
            row["ell"],
        ) in GRID:
            cohorts.append("common_12_cell_success")
        for baseline in ["spf_ecmp", "spf_single"]:
            metrics = (
                paired_metrics(row, lookup[baseline_key(row, baseline)])
                if success(row)
                else None
            )
            for cohort in cohorts:
                group = (
                    cohort,
                    baseline,
                    row["traffic"],
                    row["flow_ids"],
                    row["p"],
                    row["h"],
                    row["ell"],
                )
                surfaces[group].append((row["graph_id"], metrics))
    surface_rows = [
        dict(
            zip(["cohort", "baseline", "traffic", "flow_ids", "p", "h", "ell"], group),
            **graph_balanced(records),
        )
        for group, records in sorted(surfaces.items())
    ]
    contrasts = []
    for before in GRID:
        for axis, name in enumerate(["p", "h", "ell"]):
            after = tuple(v + 1 if i == axis else v for i, v in enumerate(before))
            if after not in GRID:
                continue
            for traffic, flows in itertools.product(TRAFFIC, [1, 16]):
                paired = defaultdict(list)
                transitions = defaultdict(int)
                for g in graphs.values():
                    if not g["deep"] or g["max_degree"] < 2 or g["n"] < 3:
                        continue
                    for seed in seeds:
                        a = lookup[
                            (g["graph_id"], "spraypoint", seed, *before, traffic, flows)
                        ]
                        b = lookup[
                            (g["graph_id"], "spraypoint", seed, *after, traffic, flows)
                        ]
                        transitions[f"{int(success(a))}_to_{int(success(b))}"] += 1
                        if success(a) and success(b):
                            paired[g["graph_id"]].append(
                                {
                                    "load_after_over_before": b["max_utilization"]
                                    / a["max_utilization"],
                                    "hops_after_over_before": b["mean_delivered_hops"]
                                    / a["mean_delivered_hops"],
                                    "sampled_paths_after_over_before": b[
                                        "mean_sampled_paths"
                                    ]
                                    / a["mean_sampled_paths"],
                                    "permitted_stretch_after_over_before": b[
                                        "mean_permitted_stretch"
                                    ]
                                    / a["mean_permitted_stretch"],
                                }
                            )
                names = [
                    "load_after_over_before",
                    "hops_after_over_before",
                    "sampled_paths_after_over_before",
                    "permitted_stretch_after_over_before",
                ]
                contrasts.append(
                    {
                        "axis": name,
                        "before": before,
                        "after": after,
                        "traffic": traffic,
                        "flow_ids": flows,
                        "transitions": dict(transitions),
                        "common_success_graphs": len(paired),
                        "common_success_cases": sum(map(len, paired.values())),
                        **{
                            metric: mean(
                                mean(t[metric] for t in trials)
                                for trials in paired.values()
                            )
                            for metric in names
                        },
                    }
                )
    census_rows = []
    census_groups = defaultdict(list)
    for row in data["census"]:
        census_groups[(row["n"], row["p"], row["ell"])].append(row)
    for (n, p, ell), cells in sorted(census_groups.items()):
        total = sum(c["requested"] for c in cells)
        supported = sum(c["supported"] for c in cells)
        census_rows.append(
            {
                "n": n,
                "p": p,
                "h": 1,
                "ell": ell,
                "graphs": sum(c["graphs"] for c in cells),
                "requested": total,
                "supported": supported,
                "support_rate": supported / total,
                "early_stop_given_success": sum(c["early_stop"] for c in cells)
                / supported
                if supported
                else None,
            }
        )
    return {
        "validation": {
            "intact_measurements": len(rows),
            "construction_fingerprints_invariant_to_h_traffic_flow_count": fingerprints,
            "common_12_cell_graphs": len({g for g, s in common}),
            "common_12_cell_graph_seeds": len(common),
        },
        "census": census_rows,
        "surfaces": surface_rows,
        "contrasts": contrasts,
    }


def main(args):
    root = Path(__file__).resolve().parents[1]
    queries = root / "analysis/clickhouse/surface_queries"
    manifest = json.loads((root / "docs/sweeps/small-v1/manifest.json").read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    if args.cached:
        metadata = json.loads((args.cached / "inputs.json").read_text())
        if metadata["source_manifest"] != manifest:
            raise ValueError("cached provenance mismatch")
        for name, digest in metadata["sha256"].items():
            if sha(args.cached / name) != digest:
                raise ValueError(f"cached input changed: {name}")
            shutil.copyfile(args.cached / name, args.output / name)
        inputs = args.output
    else:
        client = ClickHouse(args.database)
        if json.loads(client.rows("SELECT raw FROM provenance")[0]["raw"]) != manifest:
            raise ValueError("ClickHouse/source provenance mismatch")
        metadata = {
            "database": args.database,
            "clickhouse_version": client.rows("SELECT version() AS version")[0][
                "version"
            ],
            "source_manifest": manifest,
            "queries": {},
            "sha256": {},
        }
        for path in sorted(queries.glob("*.sql")):
            sql = path.read_text()
            rows = client.rows(sql)
            write(args.output / f"{path.stem}.json", rows)
            metadata["queries"][path.stem] = sql
            metadata["sha256"][f"{path.stem}.json"] = sha(
                args.output / f"{path.stem}.json"
            )
            print(f"fetched {path.stem}: {len(rows)} rows", flush=True)
        inputs = args.output
    write(args.output / "inputs.json", metadata)
    data = {
        name: json.loads((inputs / f"{name}.json").read_text())
        for name in ["graphs", "coverage", "census", "measurements"]
    }
    result = analyze(data, manifest)
    for name in ["census", "surfaces", "contrasts"]:
        write(args.output / f"{name}-results.json", result[name])
    report = {
        "version": 1,
        "policy": "bounded-small-v1",
        "new_experiments": 0,
        "source_manifest": manifest,
        "validation": result["validation"],
        "coverage": data["coverage"],
        "input_sha256": metadata["sha256"],
        "queries": metadata["queries"],
        "result_sha256": {
            f"{name}-results.json": sha(args.output / f"{name}-results.json")
            for name in ["census", "surfaces", "contrasts"]
        },
        "analysis_sha256": sha(Path(__file__)),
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
            cwd=root,
            text=True,
        ),
    }
    write(args.output / "report.json", report)
    print(json.dumps(result["validation"], sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", default="spraypoint_small_v1")
    parser.add_argument(
        "--cached",
        type=Path,
        help="Reuse a previous run's verified query inputs; no database access",
    )
    main(parser.parse_args())
