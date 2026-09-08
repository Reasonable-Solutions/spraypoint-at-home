"""Descriptive tiny-graph exemplars from verified cached observations; no simulations."""

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import parameter_surface as surface

ANCHOR = (2, 2, 1)
BASELINES = ("spf_ecmp", "spf_single")
WITNESSES = {
    "construction_failure": "a6b8408929c89117d2b64319d36117de6cd37eb0d1c6c4f4084e34d92581e734",
    "construction_counterpart": "61afb16fcd3108924979f571c12f39767d8b7c5098b00b6a33497ad28e09d009",
}


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(encoded(value))


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def summarize(values):
    return {
        "count": len(values),
        "mean": statistics.fmean(values) if values else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "wins": sum(v < 1 - 1e-9 for v in values),
    }


def cells(rows, lookup, seeds):
    grouped = defaultdict(list)
    for row in rows:
        if row["routing"] == "spraypoint":
            grouped[
                (
                    row["graph_id"],
                    row["p"],
                    row["h"],
                    row["ell"],
                    row["traffic"],
                    row["flow_ids"],
                )
            ].append(row)
    result = []
    for key, values in sorted(grouped.items()):
        values.sort(key=lambda r: r["seed"])
        if [r["seed"] for r in values] != sorted(seeds):
            raise ValueError("missing or duplicate seed in cell")
        graph_id, p, h, ell, traffic, flow_ids = key
        supported = [r for r in values if surface.success(r)]
        comparisons = {}
        for baseline in BASELINES:
            metrics = [
                surface.paired_metrics(r, lookup[surface.baseline_key(r, baseline)])
                for r in supported
            ]
            comparisons[baseline] = {
                "peak_ratio": summarize([m["utilization_ratio"] for m in metrics]),
                "mean_hop_ratio": surface.mean(m["hop_ratio"] for m in metrics),
            }
        common = []
        for r in supported:
            anchor = lookup.get(
                (graph_id, "spraypoint", r["seed"], *ANCHOR, traffic, flow_ids)
            )
            if anchor is not None and surface.success(anchor):
                common.append(r["max_utilization"] / anchor["max_utilization"])
        result.append(
            {
                "graph_id": graph_id,
                "params": [p, h, ell],
                "traffic": traffic,
                "flow_ids": flow_ids,
                "requested_seeds": sorted(seeds),
                "supported_seeds": [r["seed"] for r in supported],
                "unsupported_seeds": [
                    r["seed"] for r in values if not surface.success(r)
                ],
                "baselines": comparisons,
                "matched_anchor_peak_ratio": summarize(common),
                "mean_sampled_paths": surface.mean(
                    r["mean_sampled_paths"] for r in supported
                ),
                "mean_permitted_paths": surface.mean(
                    r["mean_permitted_paths"] for r in supported
                ),
                "mean_permitted_stretch": surface.mean(
                    r["mean_permitted_stretch"] for r in supported
                ),
            }
        )
    return result


def select(cell_rows, graphs):
    """Post-hoc descriptive ranks, with complete-seed support and stable ID ties."""
    eligible = {}
    for cell in cell_rows:
        if (
            tuple(cell["params"]) != ANCHOR
            or cell["flow_ids"] != 16
            or cell["unsupported_seeds"]
        ):
            continue
        eligible.setdefault(cell["graph_id"], {})[cell["traffic"]] = cell
    candidates = sorted(
        g for g, v in eligible.items() if set(v) == set(surface.TRAFFIC)
    )
    if not candidates:
        raise ValueError("no complete anchor candidates")

    def ratio(g, traffic):
        return eligible[g][traffic]["baselines"]["spf_ecmp"]["peak_ratio"]["mean"]

    roles = {}

    def pick(role, pool, score, description):
        if not pool:
            roles[role] = {"graph_id": None, "rule": description, "candidates": 0}
            return
        chosen = min(pool, key=lambda g: (score(g), g))
        roles[role] = {
            "graph_id": chosen,
            "rule": description,
            "candidates": len(pool),
            "ranking_score": score(chosen),
        }

    pick(
        "permutation_winner",
        [g for g in candidates if ratio(g, "permutation") < 1],
        lambda g: ratio(g, "permutation"),
        "Minimum mean permutation/16-ID peak ratio vs ECMP at (2,2,1), all four seeds supported across all three traffic models; ID breaks ties.",
    )
    pick(
        "all_pairs_loser",
        [g for g in candidates if ratio(g, "all-pairs") > 1],
        lambda g: -ratio(g, "all-pairs"),
        "Maximum mean all-pairs/16-ID peak ratio vs ECMP under the same complete anchor screen; ID breaks ties.",
    )
    pick(
        "traffic_reversal",
        [g for g in candidates if ratio(g, "permutation") < 1 < ratio(g, "all-pairs")],
        lambda g: -(ratio(g, "all-pairs") - ratio(g, "permutation")),
        "Largest all-pairs minus permutation mean-ratio gap, requiring a win/loss reversal and complete anchor support; ID breaks ties.",
    )
    pick(
        "degree_capped_permutation_winner",
        [
            g
            for g in candidates
            if 2 * graphs[g]["m"] / graphs[g]["n"] <= 4 and ratio(g, "permutation") < 1
        ],
        lambda g: ratio(g, "permutation"),
        "Minimum permutation mean ratio among complete anchor candidates with mean degree <=4; no regularity requirement; ID breaks ties.",
    )
    pick(
        "eight_node_low_link_winner",
        [
            g
            for g in candidates
            if graphs[g]["n"] == 8
            and graphs[g]["m"] <= 16
            and ratio(g, "permutation") < 1
        ],
        lambda g: ratio(g, "permutation"),
        "Minimum permutation mean ratio among complete anchor candidates with exactly eight nodes and at most 16 links; no regularity requirement; ID breaks ties. Added after the degree-cap screen selected the complete five-node graph, to avoid conflating low degree with low density.",
    )
    two = sorted(g for g, row in graphs.items() if row["n"] == 2)
    if len(two) != 1:
        raise ValueError("expected unique two-router census graph")
    roles["two_router_reference"] = {
        "graph_id": two[0],
        "rule": "Fixed unique connected two-node graph, not outcome-selected.",
    }
    for role, g in WITNESSES.items():
        roles[role] = {
            "graph_id": g,
            "rule": "Previously archived matched construction witness at (1,1,1), original labels and seeds; not reselected.",
        }
    return roles, len(candidates)


def load_inputs(cache, dataset):
    manifest = read(ROOT / "docs/sweeps/small-v1/manifest.json")
    meta = read(cache / "inputs.json")
    if meta["source_manifest"] != manifest:
        raise ValueError("cache/source manifest mismatch")
    for name, digest in meta["sha256"].items():
        if sha(cache / name) != digest:
            raise ValueError(f"cached input changed: {name}")
    for name in ["catalog.jsonl", "config.json", "plan.json"]:
        if sha(dataset / name) != manifest["sha256"][name]:
            raise ValueError(f"source input changed: {name}")
    data = {
        name: read(cache / f"{name}.json")
        for name in ["graphs", "census", "measurements"]
    }
    graphs = {g["graph_id"]: g for g in data["graphs"]}
    seeds = manifest["plan"]["config"]["routing_seeds"]
    lookup, fingerprints = surface.validate(
        data["measurements"], graphs, seeds, data["census"], manifest
    )
    return manifest, meta, data, graphs, seeds, lookup, fingerprints


def fixture_records(dataset, graph_id):
    construction = []
    path = dataset / "chunks" / f"{graph_id}.jsonl"
    with path.open() as stream:
        for index, line in enumerate(stream):
            row = json.loads(line)
            task = row["scheduled"]
            if task["traffic"] is not None:
                # The frozen schedule emits the complete construction prefix
                # before any traffic/failure cases. Do not decode the latter.
                break
            if row["graph_id"] != graph_id or task["failures"]:
                raise ValueError("construction source mismatch")
            construction.append({"task_index": index, **row})
    if not construction:
        raise ValueError("missing construction observations")
    return construction, sha(path)


def archived_task(dataset, graph_id, params, traffic):
    with (dataset / "chunks" / f"{graph_id}.jsonl").open() as stream:
        for index, line in enumerate(stream):
            row = json.loads(line)
            s = row["scheduled"]
            if (
                s["routing"] == "spraypoint"
                and s["seed"] == 0
                and not s["failures"]
                and s["traffic"] == traffic
                and s["flow_ids"] == (16 if traffic else 0)
                and tuple(s["params"][k] for k in ["p", "h", "levels"]) == params
            ):
                return index, row
    raise ValueError(f"missing representative task for {graph_id}")


def export_case(binary, dataset, catalog, task_index, observation):
    case = json.loads(
        subprocess.check_output(
            [str(binary), "export-case", str(dataset), catalog["id"], str(task_index)]
        )
    )
    s = observation["scheduled"]
    config = read(dataset / "config.json")
    if (
        case["graph"] != catalog["graph"]
        or case["params"] != s["params"]
        or case["routing_seed"] != s["seed"]
        or case["flow_seed"] != config["flow_seed"]
        or case["routing"] != s["routing"]
        or case["failures"] != s["failures"]
        or case["policy"] != "bounded-small-v1"
    ):
        raise ValueError("exported case does not match archived schedule")
    return case


def build(args):
    manifest, meta, data, graphs, seeds, lookup, fingerprints = load_inputs(
        args.cache, args.dataset
    )
    all_cells = cells(data["measurements"], lookup, seeds)
    roles, candidates = select(all_cells, graphs)
    selected = sorted({r["graph_id"] for r in roles.values() if r["graph_id"]})
    catalogs = {}
    with (args.dataset / "catalog.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["id"] in selected:
                catalogs[row["id"]] = row
    if set(catalogs) != set(selected):
        raise ValueError("missing graph fixtures")
    args.output.mkdir(parents=True, exist_ok=False)
    summary = []
    for g in selected:
        folder = args.output / "graphs" / g
        construction, chunk_hash = fixture_records(args.dataset, g)
        expected = {
            (seed, p, 1, ell)
            for seed in seeds
            for p in range(1, graphs[g]["max_degree"] + 1)
            for ell in range(graphs[g]["n"])
        }
        observed = {
            (
                r["scheduled"]["seed"],
                r["scheduled"]["params"]["p"],
                r["scheduled"]["params"]["h"],
                r["scheduled"]["params"]["levels"],
            )
            for r in construction
        }
        if observed != expected or len(construction) != len(expected):
            raise ValueError("construction census prefix is incomplete or duplicated")
        rows = [r for r in data["measurements"] if r["graph_id"] == g]
        graph_cells = [r for r in all_cells if r["graph_id"] == g]
        write(folder / "catalog.json", catalogs[g])
        write(folder / "measurements.json", rows)
        write(folder / "construction.json", construction)
        write(folder / "sensitivity.json", graph_cells)
        graph_roles = [role for role, r in roles.items() if r["graph_id"] == g]
        params = (
            (1, 1, 1)
            if g in WITNESSES.values()
            else (1, 1, 0)
            if graphs[g]["n"] == 2
            else ANCHOR
        )
        traffic = (
            None
            if g in WITNESSES.values()
            else "all-pairs"
            if "all_pairs_loser" in graph_roles
            else "permutation"
        )
        index, observation = archived_task(args.dataset, g, params, traffic)
        write(folder / "representative-observation.json", observation)
        write(
            folder / "case.json",
            export_case(args.binary, args.dataset, catalogs[g], index, observation),
        )
        focus = [r for r in graph_cells if tuple(r["params"]) == params]
        summary.append(
            {
                "graph_id": g,
                "roles": graph_roles,
                "graph": graphs[g],
                "shape": catalogs[g]["shape"],
                "focus_params": list(params),
                "focus": focus,
                "measurement_rows": len(rows),
                "construction_rows": len(construction),
                "source_chunk_sha256": chunk_hash,
                "representative_task_index": index,
                "representative_case_id": observation["case_id"],
                "representative_status": observation["status"],
                "coverage_gaps": [
                    "No independent held-out claim: exemplars are deliberately outcome-selected or previously inspected.",
                    "Construction census tests h=1 only; no seed probability estimate beyond recorded seeds.",
                    "No new traffic/flow-hash seeds or relabelings in this extraction.",
                    "No failure measurements included here; existing failure panel is separate and must not be inferred from intact scores.",
                ]
                + (
                    [
                        "No traffic measurements for this graph in the 130-graph panel; missing performance is not zero."
                    ]
                    if not rows
                    else [
                        "Traffic covers only p,h in {1,min(2,d),d}, levels {0,1,min(2,n-1)}; intermediate fanouts and deeper traffic levels are unmeasured.",
                        "Only all-pairs/hub/permutation at 1 and 16 IDs; heterogeneous capacities, flowlets and real packet performance are outside this archive.",
                    ]
                ),
            }
        )
        print(
            json.dumps(
                {"extracted": g, "roles": graph_roles, "cells": len(graph_cells)}
            ),
            flush=True,
        )
    report = {
        "version": 1,
        "policy": "bounded-small-v1",
        "new_routing_or_traffic_runs": 0,
        "selection": {
            "anchor": list(ANCHOR),
            "flows": 16,
            "complete_candidates": candidates,
            "roles": roles,
            "semantics": "Post-hoc descriptive examples, not a population estimator, optimizer or new validation cohort.",
        },
        "coverage": {
            "catalog_graphs": len(graphs),
            "traffic_panel_graphs": sum(bool(g["deep"]) for g in graphs.values()),
            "intact_rows_checked": len(data["measurements"]),
            "construction_fingerprints": fingerprints,
        },
        "semantics": "Seed-paired per-case peak ratios averaged equally across supported seeds; unsupported stays in denominator and has null performance. Same traffic seed 909 and flow hash seed 271828 across models. Not throughput or held-out robustness. Matched-anchor comparisons use only seeds successful in both treatments.",
        "source_manifest": manifest,
        "cached_input_sha256": meta["sha256"],
        "source_sha256": {
            str(p.relative_to(ROOT)): sha(p)
            for p in [Path(__file__).resolve(), ROOT / "analysis/parameter_surface.py"]
        },
        "export_binary_sha256": sha(args.binary),
        "examples": summary,
    }
    write(args.output / "report.json", report)
    write(
        args.output / "manifest.json",
        {
            "version": 1,
            "files": {
                str(p.relative_to(args.output)): sha(p)
                for p in sorted(args.output.rglob("*.json"))
            },
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--cache", type=Path, default=ROOT / "target/parameter-surface-v1"
    )
    parser.add_argument("--dataset", type=Path, default=ROOT / "target/small-v1")
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    build(parser.parse_args())
